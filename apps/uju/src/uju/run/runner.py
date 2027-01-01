"""실행기입니다. 빌드 폴더의 아티팩트로 계약을 계산해 세 산출물과 샤드 기록을 씁니다.

생성 `main.py` 가 빌드의 사실을 적은 리터럴과 함께 :func:`main` 을 부릅니다(`uju.build.engine`). 실행 입력은 stdin 으로
받는 JSON 이고, 산출물은 `<out>/<run_id>/<계약 파일>.by_*.parquet` 입니다. `--worker` 로 시작하면 stdin 으로 샤드를
하나씩 받아 계산하고, 끝낼 때마다 stdout 에 결과를 JSON 한 줄로 보냅니다.

계약 하나는 세 단계로 계산합니다.

1. 호스트(`uju.compiler.kernel.host`)가 커널이 읽는 계약 상수를 준비 프로그램과 해석기로 계산합니다.
2. 커널(`uju.compiler.kernel.artifact`)이 시간 루프를 시나리오 묶음마다 계산합니다.
3. 집계(`uju.run.aggregate`)가 기록 변수를 읽어 산출물에 더합니다.

계약 하나가 실패하면 그 계약만 건너뜁니다. `by_policy` 의 행은 NaN 이고, 합계에는 넣지 않으며, 샤드 기록의
`failed_policies` 에 이유를 적습니다.
"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
import pickle
import signal
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Self

from uju.axes import resolve_axes, set_axes
from uju.build.layout import ENGINE_DIRNAME, BuildFacts
from uju.build.vars import OutputSpec, record_names
from uju.compiler.kernel.artifact import Artifact
from uju.compiler.kernel.host import Frame, Host
from uju.compiler.prep.layout import PrepLayout
from uju.compiler.prep.runner import PrepRunner
from uju.lanes import set_lane_axis
from uju.modelpackage import MODEL_ATTRIBUTE
from uju.params import resolve_params
from uju.policyfields import PolicyFileError
from uju.spec import product_of_file, resolve_product
from uju.tables.pool import TablePool
from uju.tables.poolcache import current_file_signatures

from . import runlog
from .aggregate import Aggregator, Selection, Totals
from .failures import FailureLog, describe_failure
from .groups import GroupTable
from .manifest import EXIT_PARTIAL, FailedPolicy, Manifest, clear_manifest
from .runlog import seconds
from .slices import FileShare, Slice, format_slice, plan_shares, policy_files, policy_row_counts, total_rows
from .workers import WorkerStats

logger = logging.getLogger(__name__)

#: 이 모듈을 import 한 시각입니다. 생성 `main.py` 가 가장 먼저 import 하므로 프로세스를 시작한 시각에 가깝습니다.
_PROCESS_START = time.perf_counter()

#: 계약 파일 하나를 계산하는 동안 콘솔에 내는 진행 상황의 줄 수입니다.
_PROGRESS_LINES = 20


class BuildMismatchError(ValueError):
    """이 빌드로는 받은 실행 입력을 계산할 수 없습니다. 다시 빌드해야 하므로 traceback 없이 메시지만 적습니다."""


# =============================================================================
# 실행 입력
# =============================================================================
def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="uju model run", allow_abbrev=False)
    parser.add_argument(
        "--worker",
        metavar="INDEX",
        type=int,
        default=None,
        help=(
            "Run as a shard worker: the first line of stdin is the run inputs, and each later line is a shard to "
            "take. One JSON line is written to stdout per finished shard, and the worker ends when stdin closes. Logs "
            "go to stderr."
        ),
    )
    return parser.parse_args(argv)


def _read_job(*, one_line: bool) -> dict[str, Any]:
    """실행 입력을 stdin 에서 읽습니다. 워커는 첫 줄만 읽고, 나머지 줄은 샤드로 읽습니다."""
    raw = sys.stdin.readline() if one_line else sys.stdin.read()
    if not raw.strip():
        raise SystemExit("There are no run inputs (stdin is empty). Run it with `uv run uju run`.")
    return json.loads(raw)


@dataclass(frozen=True)
class Inputs:
    """이번 실행의 입력입니다. 워커가 받는 샤드는 모두 이 입력의 일부입니다."""

    #: 부모가 기본값까지 채운 실행 입력입니다(:func:`uju.run.job.assemble_job`).
    job: dict[str, Any]
    policy_files: list[Path]
    #: 계약 파일마다의 (이름, 행 수)입니다.
    row_counts: list[tuple[str, int]]
    grouping: GroupTable

    @classmethod
    def of(cls, job: dict[str, Any]) -> Self:
        files = policy_files(job["policy_dir"])
        return cls(job, files, policy_row_counts(files), GroupTable.from_job(job))

    @property
    def run_ids(self) -> list[int]:
        return self.job["run_ids"]

    def log(self, worker: int | None) -> None:
        logger.info("=" * 60)
        logger.info("uju model run")
        logger.info("=" * 60)
        logger.info("policy_dir  : %s", self.job["policy_dir"])
        logger.info("out_dir     : %s", self.job["out_dir"])
        logger.info("run_ids     : %s", self.run_ids)
        logger.info("policies    : all %d (%d files)", total_rows(self.row_counts), len(self.policy_files))
        if worker is not None:
            logger.info("workers     : %d; shards arrive on stdin, one per line", worker)
        if self.grouping.columns:
            logger.info("agg groups  : %s", self.grouping.describe())


def _selection(job: Mapping[str, Any], outputs: Sequence[str]) -> Selection:
    """기록할 변수와 시점을 실행 입력에서 읽습니다. `outputs` 는 아티팩트가 계산하는 이름입니다."""
    variables = [OutputSpec(name, time_index) for name, time_index in job["vars"]]
    month_names = record_names(variables)
    unknown = [name for name in month_names if name not in outputs]
    if unknown:
        raise BuildMismatchError(
            f"This build does not compute recorded variables {', '.join(unknown)}; outputs it computes: "
            f"{', '.join(outputs)}\n"
            "  → When `uju run` chooses the model of [model] path from the build cache, it builds names outside "
            "the list once and uses them. With `--build-dir`, run `uju build` again with those names."
        )
    return Selection(tuple(variables), tuple(month_names), job["num_scenarios"], job["projection_months"])


# =============================================================================
# 모델과 아티팩트
# =============================================================================
class Program:
    """상품 하나의 아티팩트와 호스트입니다. IR 이 모델을 참조하므로 모델 패키지를 import 한 뒤에 만듭니다."""

    def __init__(self, engine_dir: Path, files: Mapping[str, str], selection: Selection) -> None:
        payload = pickle.loads((engine_dir / files["host"]).read_bytes())
        layout = payload["layout"]
        self.host = Host(payload["model_ir"], layout)
        self.aggregator = Aggregator(Artifact(engine_dir / files["library"], layout), selection)
        #: 모델 인스턴스가 캐시를 비울 때 쓰는 사실입니다(`uju.analysis.facts.runtime_facts`).
        self.runtime_facts: dict[str, Any] = payload["runtime_facts"]
        self._axes: dict[str, int] = payload["axes"]
        self._num_scenarios: int = payload["num_scenarios"]
        self._prep_library = engine_dir / files["prep"]
        self._prep_layout: PrepLayout = payload["prep"]
        self._prep: PrepRunner | None = None

    @property
    def reads_table_pool(self) -> bool:
        """평평한 표 풀을 읽는지 반환합니다."""
        return self.host.reads_grids or self._prep_layout.uses_tables

    def check_inputs(self, product: str, axes: Mapping[str, int], num_scenarios: int) -> None:
        """빌드할 때 정한 축 폭과 시나리오 수가 이번 실행과 같은지 확인합니다."""
        artifact = f"The artifact ({product})" if product else "The artifact"
        built = {name: value for name, value in sorted(self._axes.items()) if name in axes}
        given = {name: axes[name] for name in built}
        if built != given:
            raise BuildMismatchError(
                f"{artifact} was built with [run.axes] {_assignments(built)}; this run has {_assignments(given)}. The "
                "engine fixes axis values in the build, so build again with these values (`uju run` chooses the model "
                "of [model] path from the build cache)."
            )
        if self._num_scenarios != num_scenarios:
            raise BuildMismatchError(
                f"{artifact} was built with {self._num_scenarios} scenarios; this run has [run] num_scenarios = "
                f"{num_scenarios}. The engine fixes the scenario count in the build, so build again with this value "
                "(`uju run` chooses the model of [model] path from the build cache). To run only some scenarios, keep "
                "num_scenarios and give the range with [run] scenarios."
            )

    def prep_runner(self, product: Any) -> PrepRunner:
        """이 상품의 준비 프로그램을 반환합니다. 처음 부를 때 라이브러리를 엽니다."""
        if self._prep is None:
            self._prep = PrepRunner(self._prep_library, self._prep_layout, self.host.model_ir.view(product))
        return self._prep


def _assignments(values: Mapping[str, int]) -> str:
    return ", ".join(f"{name}={value}" for name, value in values.items())


class Runtime:
    """프로세스 하나가 모든 샤드에 함께 쓰는 모델 인스턴스와 상품마다의 프로그램입니다."""

    def __init__(self, folder: Path, programs: Mapping[str, Mapping[str, str]], job: dict[str, Any]) -> None:
        started = time.perf_counter()
        self.facts = BuildFacts.of(folder)
        self.selection = _selection(job, self.facts.outputs)
        info = self.facts.build_info
        self._has_calc_end = info.get("calc_end") is not None
        self._has_products = bool(self.facts.build_products)

        sys.path.insert(0, str(folder))
        self.model_cls = getattr(importlib.import_module(str(info["model_package"])), MODEL_ATTRIBUTE)
        self.programs = {
            product: Program(folder / ENGINE_DIRNAME, files, self.selection) for product, files in programs.items()
        }
        for product, program in self.programs.items():
            program.check_inputs(product, job["axes"], self.selection.num_scenarios)
        self._facts_product: str | None = None
        if len(self.programs) == 1:
            # 상품이 하나인 빌드는 상품을 알 수 없는 계약 파일도 그 상품으로 계산합니다.
            (product,) = self.programs
            if product:
                self.model_cls._uju_build_product = resolve_product(self.model_cls, product)
            self._use_facts(product)
        self.model = self.model_cls(
            valuation_year=job["valuation_year"],
            valuation_month=job["valuation_month"],
            projection_months=self.selection.projection_months,
            global_table_name=job.get("global_table_name"),
            table_dirs=job["table_dirs"],
            run_params=job["params"],
            table_digest=job["table_digest"],
        )
        if any(program.reads_table_pool for program in self.programs.values()):
            # 표 풀 캐시의 지문에는 그때까지 읽은 문자열이 들어갑니다(`uju.tables.poolcache.pool_fingerprint`). 첫
            # 계약을 계산하기 전에 풀을 열어야, 첫 계약이 서로 다른 워커도 같은 캐시를 씁니다.
            self.model._get_flat_tables()
        self.failure_log = FailureLog()
        #: 이 프로세스가 끝낸 계약마다의 (계약 번호, 초)입니다. 워커 기록에 씁니다.
        self.policy_seconds: list[tuple[int, float]] = []
        logger.info(
            "model instance and artifacts ready: elapsed=%s, %d products",
            seconds(time.perf_counter() - started),
            len(self.programs),
        )

    def _use_facts(self, product: str) -> None:
        """모델 클래스의 실행 사실을 그 상품의 것으로 바꿉니다."""
        if product != self._facts_product and product in self.programs:
            self.model_cls._set_runtime_facts(self.programs[product].runtime_facts)
            self._facts_product = product

    def open_policy_file(self, policy_file: Path, rows: int) -> tuple[Program, PrepRunner]:
        """계약 파일을 모델에 연결하고 그 상품의 프로그램을 반환합니다. `rows` 는 계획할 때 센 행 수입니다."""
        if self._has_products:
            product = product_of_file(self.model_cls, policy_file) or self.model_cls._uju_build_product
            # 계약 파일을 바꾸면 모델이 캐시를 비우므로, 새 상품의 사실을 먼저 둡니다.
            self._use_facts(str(product))
        model = self.model
        model._set_policy_filepath(policy_file)
        found = len(model._get_policies())
        if found != rows:
            raise ValueError(
                f"The row count of the policy file differs from the plan: {policy_file.name} ({found} != {rows})"
            )
        product = model.product if self._has_products else None
        program = self.programs.get("" if product is None else str(product))
        if program is None:
            raise ValueError(
                f"The product of policy file {policy_file.name} is {product}, but this build has only "
                f"{sorted(self.programs)}; add that product to [build] products"
            )
        return program, program.prep_runner(product)

    def cuts(self, frame: Frame) -> tuple[bool, bool]:
        """계약이 투영 지평선에서 잘렸는지와 시간 배열에서 잘렸는지를 반환합니다.

        `calc_end_max` 가 없으면 시간 배열의 길이는 `projection_months` 입니다. 그때 `calc_origin` 이 있으면 저장 시점 k
        의 인덱스 origin + k 가 배열을 벗어날 수 있습니다. 계산 끝보다 앞인데 배열 밖인 시점은 계산하지 못한 0 이므로
        배열에서 잘린 것으로 셉니다. `calc_end_max` 가 있어도 `calc_end` 가 없는 모델은 계약이 끝난 시점을 모릅니다. 그때
        평가 시점이 배열 밖인 계약은 저장 시점이 모두 배열 밖이므로 배열에서 잘린 것으로 셉니다.
        """
        span, projection = frame.span, self.selection.projection_months
        if (time_axis := self.facts.time_axis) is not None:
            outside = time_axis < span.calc_end if self._has_calc_end else span.length <= span.origin
            return span.origin + projection < span.full_end, outside
        end = span.calc_end if self._has_calc_end else span.origin + projection
        lost = any(span.length <= span.origin + spec.time_index < end for spec in self.selection.snapshots)
        return self._has_calc_end and projection < span.calc_end, lost


# =============================================================================
# 샤드
# =============================================================================
def _rows_to_retry(policy_rows: Mapping[str, Sequence[int]], shares: Sequence[FileShare]) -> dict[str, list[int]]:
    """재시도할 행을 계약 파일마다 정렬해 반환합니다. 이 샤드의 구간을 벗어난 행이 있으면 중단합니다."""
    by_stem = {share.stem: share for share in shares}
    checked: dict[str, list[int]] = {}
    for stem, rows in policy_rows.items():
        share = by_stem.get(stem)
        if share is None:
            raise ValueError(f"A policy file in policy_rows is not in policy_dir: {stem}")
        outside = [row for row in sorted(rows) if not share.start <= row < share.stop]
        if outside:
            raise ValueError(
                f"Policies in policy_rows are outside the share of this shard: {outside[:5]} of {stem} "
                f"(share {format_slice((share.start, share.stop))})"
            )
        if rows:
            checked[stem] = sorted(set(rows))
    if not checked:
        raise ValueError("policy_rows is empty; there are no policies to rerun")
    return checked


class Shard:
    """샤드 하나를 계산합니다. `policy_rows` 를 주면 구간 안에서 계약 파일마다 그 행만 계산합니다(`uju retry`)."""

    def __init__(
        self,
        runtime: Runtime,
        inputs: Inputs,
        out_dir: Path,
        policies: Slice,
        scenarios: Slice,
        policy_rows: Mapping[str, Sequence[int]] | None = None,
    ) -> None:
        self.runtime, self.inputs, self.out_dir = runtime, inputs, out_dir
        self.policies, self.scenarios = policies, scenarios
        self.shares = plan_shares(inputs.row_counts, policies)
        logger.info(
            "shard       : policies %s/%d, scenarios %s/%d -> %s",
            format_slice(policies),
            total_rows(inputs.row_counts),
            format_slice(scenarios),
            runtime.selection.num_scenarios,
            out_dir,
        )
        self.retried = {} if policy_rows is None else _rows_to_retry(policy_rows, self.shares)
        if policy_rows is None and clear_manifest(out_dir):
            logger.info("removed the last shard record; a new one is written when this run ends: %s", out_dir)

        self.failed: list[FailedPolicy] = []
        self.horizon_cut = 0
        self.axis_cut = 0
        #: 산출물에 무한대나 NaN 이 나온 계약의 번호입니다.
        self.nonfinite: list[int] = []

    def _files(self) -> list[tuple[Path, FileShare, Sequence[int]]]:
        """계산할 계약 파일과 그 행입니다."""
        pairs = zip(self.inputs.policy_files, self.shares, strict=True)
        if self.retried:
            return [(path, share, self.retried[share.stem]) for path, share in pairs if share.stem in self.retried]
        return [(path, share, range(share.start, share.stop)) for path, share in pairs if not share.empty]

    def run(self) -> WorkerStats:
        """run_id 마다 산출물을 쓰고 샤드 기록을 남깁니다. 이 프로세스의 누적 기록을 반환합니다."""
        files, run_ids = self._files(), self.inputs.run_ids
        for index, run_id in enumerate(run_ids, start=1):
            started = time.perf_counter()
            folder = self.out_dir / str(run_id)
            with runlog.also_in(folder):
                logger.info("-" * 60)
                logger.info("[run_id %s] started (%d/%d) -> %s", run_id, index, len(run_ids), folder)
                self.runtime.model.run_id = run_id
                for file_index, (path, share, rows) in enumerate(files, start=1):
                    self._compute_file(run_id, folder, path, share, rows, f"{file_index}/{len(files)}")
                elapsed = seconds(time.perf_counter() - started)
                logger.info("[run_id %s] done (%d/%d), elapsed=%s", run_id, index, len(run_ids), elapsed)
        worker = WorkerStats.measure(time.perf_counter() - _PROCESS_START, self.runtime.policy_seconds)
        self._write_manifest(worker)
        logger.info("worker record: %s", worker.describe())
        self._log_notes()
        return worker

    def _compute_file(
        self, run_id: int, folder: Path, path: Path, share: FileShare, rows: Sequence[int], position: str
    ) -> None:
        """계약 파일 하나를 계산해 세 산출물을 씁니다."""
        started = time.perf_counter()
        logger.info("[%s] started (%s), policies %d:%d/%d", path.name, position, share.start, share.stop, share.rows)
        grouping = self.inputs.grouping
        program, prep = self.runtime.open_policy_file(path, share.rows)
        groups = grouping.positions(path, rows)
        totals = program.aggregator.totals(len(rows), grouping.count)
        failed_before = len(self.failed)
        progress_step = max(1, len(rows) // _PROGRESS_LINES)
        for row, (policy_id, group) in enumerate(zip(rows, groups.tolist(), strict=True)):
            self._compute_policy(run_id, path, program, prep, totals, policy_id, row, group)
            if (row + 1) % progress_step == 0 or row + 1 == len(rows):
                logger.info(
                    "progress %d/%d policies, %d failed, elapsed %s",
                    row + 1,
                    len(rows),
                    len(self.failed) - failed_before,
                    seconds(time.perf_counter() - started),
                )
        if failed := len(self.failed) - failed_before:
            logger.warning(
                "[%s] skipped %d failed policies; their rows are NaN and left out of the aggregates", path.name, failed
            )
        if fallbacks := prep.fallbacks():
            top = sorted(fallbacks.items(), key=lambda item: -item[1])[:10]
            logger.info(
                "prep programs that fell back to the interpreter (total for this process): %s",
                ", ".join(f"{name} {count}" for name, count in top),
                extra=runlog.FILE_ONLY,
            )
        policy_index = grouping.index(groups, rows, "policy_id")
        totals.write(folder, path.stem, grouping, policy_index)
        elapsed = seconds(time.perf_counter() - started)
        logger.info("[%s] done (%s), policies=%d, elapsed=%s", path.name, position, len(rows), elapsed)

    def _compute_policy(
        self,
        run_id: int,
        path: Path,
        program: Program,
        prep: PrepRunner,
        totals: Totals,
        policy_id: int,
        row: int,
        group: int,
    ) -> None:
        """계약 하나를 계산해 더합니다. 실패하면 이유를 적고 넘어갑니다."""
        model, position = self.runtime.model, f"{row + 1}/{len(totals.by_policy)}"
        started = time.perf_counter()
        try:
            model.policy_id = policy_id
            frame = program.host.frame(model, prep)
            host_done = time.perf_counter()
            program.aggregator.add_policy(frame, range(*self.scenarios), totals, row, group)
        except MemoryError:
            raise
        except Exception as error:
            reason, detail = describe_failure(error, model)
            self.runtime.failure_log.write(policy_id, position, path, reason)
            self.failed.append(FailedPolicy(policy_id, path.stem, reason[:300], detail, run_id, self.scenarios))
            totals.mark_failed(row)
            return
        done = time.perf_counter()
        self.runtime.policy_seconds.append((policy_id, done - started))
        horizon_cut, axis_cut = self.runtime.cuts(frame)
        self.horizon_cut += horizon_cut
        self.axis_cut += axis_cut
        if not totals.is_finite(row):
            self.nonfinite.append(policy_id)
        logger.info(
            "policy_id=%d (%s) done, elapsed=%s (host=%s, kernel=%s)",
            policy_id,
            position,
            seconds(done - started),
            seconds(host_done - started),
            seconds(done - host_done),
            extra=runlog.FILE_ONLY,
        )

    def _write_manifest(self, worker: WorkerStats) -> None:
        facts, selection, job = self.runtime.facts, self.runtime.selection, self.inputs.job
        info, grouping = facts.build_info, self.inputs.grouping
        covered = {share.stem for share in self.shares if not share.empty}
        path = Manifest(
            num_scenarios=selection.num_scenarios,
            projection_months=selection.projection_months,
            run_ids=tuple(job["run_ids"]),
            policies=self.policies,
            scenarios=self.scenarios,
            files=self.shares,
            build_digest=facts.build_digest,
            model_version=str(info.get("model_version", "")),
            model_digest=str(info.get("model_digest", "")),
            vars=selection.snapshots,
            failed=tuple(self.failed),
            horizon_cut=self.horizon_cut,
            axis_cut=self.axis_cut,
            nonfinite_policies=len(self.nonfinite),
            axes=tuple(sorted(job["axes"].items())),
            params=tuple(sorted(job["params"].items())),
            group_by=grouping.columns,
            groups=grouping.rows,
            valuation_year=job["valuation_year"],
            valuation_month=job["valuation_month"],
            table_content_digest=job["table_content_digest"],
            policy_digests=tuple(sorted(item for item in job["policy_digests"].items() if item[0] in covered)),
            tables_read=_tables_read(self.runtime.model._get_table_pool()),
            worker=worker,
            policy_rows=tuple((stem, tuple(rows)) for stem, rows in sorted(self.retried.items())),
        ).write(self.out_dir)
        logger.info("shard record: %s", path)

    def _log_notes(self) -> None:
        """값을 읽는 사람이 알아야 할 일을 로그에 적습니다."""
        projection = self.runtime.selection.projection_months
        if self.horizon_cut:
            logger.info(
                "the projection horizon (valuation date + projection_months=%d) is before maturity for %d policies; "
                "the recorded variables that `uju check` lists as horizon-dependent can differ from the values "
                "computed to maturity.",
                projection,
                self.horizon_cut,
            )
        if self.axis_cut:
            logger.warning(
                "the computation end or a save time exceeds the time array (length %d) for %d policies; cells outside "
                "the array are uncomputed zeros. See axis_cut in the shard record",
                self.runtime.facts.time_axis or projection,
                self.axis_cut,
            )
        if self.nonfinite:
            logger.warning(
                "%d policies produced non-finite values (inf, nan) in the outputs (for example policy_id %s); the "
                "aggregates become non-finite too. See nonfinite_policies in the shard record",
                len(self.nonfinite),
                ", ".join(map(str, self.nonfinite[:3])),
            )
        if self.failed:
            logger.warning(
                "skipped %d failed policies and ran to the end; the list is failed_policies in the shard record",
                len(self.failed),
            )


def _tables_read(pool: TablePool) -> tuple[tuple[str, str], ...]:
    """모델이 읽은 표마다의 (이름, 내용 지문)입니다.

    이 프로세스가 파일을 읽었으면 그때 읽은 내용의 지문을 씁니다. 표 풀의 캐시로만 읽은 표는 지문을 캐시에서 찾습니다.
    """
    digests = pool.signatures()
    tables = pool.tables_read()
    digests |= current_file_signatures([path for path in tables.values() if path not in digests])
    return tuple((name, digests[path]) for name, path in tables.items())


def _serve(runtime: Runtime, inputs: Inputs, worker: int) -> bool:
    """stdin 의 줄마다 샤드 하나를 계산하고 stdout 에 결과를 한 줄씩 씁니다. 실패한 계약이 있었는지 반환합니다."""
    any_failed = False
    served = 0
    waiting_since = time.perf_counter()
    for line in iter(sys.stdin.readline, ""):
        if not line.strip():
            continue
        request = json.loads(line)
        started = time.perf_counter()
        if not served:
            logger.info(
                "[worker %d] from start to first shard: elapsed=%s (of which waiting on stdin %s)",
                worker,
                seconds(started - _PROCESS_START),
                seconds(started - waiting_since),
            )
        logger.info("=" * 60)
        logger.info("[worker %d] shard %s started", worker, request["slice"])
        shard = Shard(
            runtime, inputs, Path(request["out_dir"]), tuple(request["policies"]), tuple(request["scenarios"])
        )
        stats = shard.run()
        served += 1
        any_failed |= bool(shard.failed)
        print(json.dumps({"slice": request["slice"], "failed": len(shard.failed), "worker": asdict(stats)}), flush=True)
        elapsed = seconds(time.perf_counter() - started)
        logger.info("[worker %d] shard %s done, elapsed=%s", worker, request["slice"], elapsed)
    logger.info("[worker %d] finished %d shards; stdin closed, exiting", worker, served)
    return any_failed


# =============================================================================
# 진입점
# =============================================================================
def end_on_interrupt() -> None:
    """Ctrl-C(SIGINT)를 받으면 SIGTERM 을 받은 것처럼 바로 끝나게 합니다.

    터미널의 Ctrl-C 는 `uju run` 과 그 자식인 이 프로세스에 함께 전달됩니다. 자식을 정리하고 중단을 알리는 일은 부모가
    하므로, 이 프로세스는 `KeyboardInterrupt` 의 traceback 을 남기지 않고 끝나야 합니다.

    파이썬의 기본 처리기일 때만 바꿉니다. SIGINT 를 무시하도록 시작한 프로세스(예: 셸의 `uju run … &`)는 부모와 같이
    계속 무시합니다.
    """
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)


def main(folder: Path, programs: Mapping[str, Mapping[str, str]], argv: Sequence[str] | None = None) -> int:
    """생성 `main.py` 의 진입점입니다. 종료 코드는 0(완료), 3(실패한 계약이 있음), 1(실행 실패)입니다."""
    end_on_interrupt()
    started = time.perf_counter()
    worker: int | None = parse_args(argv).worker
    job = _read_job(one_line=worker is not None)
    facts = BuildFacts.of(folder)
    job["axes"] = resolve_axes(job["axes"], facts.axes_defaults)
    job["params"] = resolve_params(job["params"], facts.params_defaults)
    # 모델을 import 하기 전에 정해야 합니다. 모델의 배열 모양이 이 값을 읽습니다.
    set_lane_axis(job["num_scenarios"])
    set_axes(job["axes"])

    out_dir = Path(job["out_dir"])
    if worker is None:
        runlog.setup(out_dir, sys.stdout, quiet=job.get("quiet", False))
    else:
        runlog.setup(out_dir, sys.stderr, quiet=False)
    inputs = Inputs.of(job)
    inputs.log(worker)
    try:
        runtime = Runtime(folder, programs, job)
        if worker is None:
            shard = Shard(
                runtime, inputs, out_dir, tuple(job["policies"]), tuple(job["scenarios"]), job.get("policy_rows")
            )
            shard.run()
            failed = bool(shard.failed)
        else:
            failed = _serve(runtime, inputs, worker)
    except (BuildMismatchError, PolicyFileError) as error:
        logger.error("%s", error)
        return 1
    except Exception:
        logger.exception("Unhandled exception during the run")
        return 1
    logger.info("=" * 60)
    logger.info("all done: run_ids=%s, elapsed=%s", inputs.run_ids, seconds(time.perf_counter() - started))
    logger.info("=" * 60)
    if not failed:
        return 0
    logger.warning(
        "skipped failed policies and ran to the end; exit code %d, the list is failed_policies in the shard record",
        EXIT_PARTIAL,
    )
    return EXIT_PARTIAL
