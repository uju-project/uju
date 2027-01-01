"""샤드 기록(`shard.json`)입니다. 산출물 폴더마다 무엇을 어떤 입력으로 계산했는지 적습니다.

`uju merge`, `uju retry`, `uju compare`, `uju export` 는 산출물 파일을 추측하지 않고 이 기록을 읽습니다. 나누지 않은
실행도 전부를 계산했다는 기록을 남깁니다. 기록은 산출물을 모두 쓴 뒤 마지막에 쓰고, 다시 계산하기 전에 먼저
지웁니다(:func:`clear_manifest`). 그래서 도중에 중단된 폴더에는 기록이 없습니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Self

from uju.fileformat import check_format_version, write_document

from .slices import FileShare, Slice, covers, total_rows
from .workers import WorkerStats

MANIFEST_FILENAME = "shard.json"

#: 기록의 형식 버전입니다. 이 버전이 아닌 기록은 합치거나 고치지 않습니다.
MANIFEST_FORMAT_VERSION = 4

#: 계산을 끝냈지만 실패한 계약이 있을 때의 종료 코드입니다. 산출물을 합칠 수 있으므로 실행 실패(1)와 구별합니다.
EXIT_PARTIAL = 3

#: 이전 형식의 기록에 없는 항목의 기본값입니다. `uju compare` 만 그런 기록을 읽습니다.
_ABSENT: Mapping[str, Any] = {
    "build_digest": "",
    "model_version": "",
    "model_digest": "",
    "vars": [],
    "horizon_cut": 0,
    "axis_cut": 0,
    "nonfinite_policies": 0,
    "axes": {},
    "params": {},
    "group_by": [],
    "groups": [],
    "valuation_year": 0,
    "valuation_month": 0,
    "table_content_digest": "",
    "policy_digests": {},
    "tables_read": {},
    "worker": None,
    "policy_rows": {},
}


@dataclass(frozen=True)
class FailedPolicy:
    """계산하지 못한 계약 하나입니다.

    그 계약은 `by_policy` 의 행이 NaN 이고 `by_scenario` 와 `by_month` 의 합에서 빠집니다. 같은 계약이라도 run_id 나
    시나리오 구간에 따라 성공하기도 하므로 실패한 `run_id` 와 `scenarios` 를 함께 적습니다. 이 둘이 없으면 `uju retry`
    가 이미 더한 값을 한 번 더 더할 수 있습니다.
    """

    #: 계약 파일 안의 행 번호.
    policy_id: int
    stem: str
    #: 예외의 종류와 메시지.
    error: str
    #: 엔진의 오류 코드를 풀어 쓴 설명. 어느 표를 읽다 실패했는지 적습니다.
    detail: str = ""
    run_id: int = 0
    #: 실패한 샤드의 시나리오 구간.
    scenarios: Slice = (0, 0)

    @property
    def coordinate(self) -> tuple[str, int, int]:
        """계약 파일, 행 번호, run_id 입니다. 재시도는 이 단위로 다시 계산합니다."""
        return self.stem, self.policy_id, self.run_id

    @property
    def sort_key(self) -> tuple[int, str, int, Slice, str]:
        return self.policy_id, self.stem, self.run_id, self.scenarios, self.error

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "file": self.stem,
            "run_id": self.run_id,
            "scenarios": self.scenarios,
            "error": self.error,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> Self:
        return cls(
            policy_id=document["policy_id"],
            stem=document["file"],
            error=document["error"],
            detail=document["detail"],
            run_id=document["run_id"],
            scenarios=tuple(document["scenarios"]),
        )


@dataclass(frozen=True)
class Manifest:
    """산출물 폴더 하나의 샤드 기록입니다. 계약 수는 모두 이 샤드가 계산한 구간에서 센 수입니다."""

    num_scenarios: int
    projection_months: int
    run_ids: tuple[int, ...]
    policies: Slice
    scenarios: Slice
    files: tuple[FileShare, ...]
    #: 빌드의 지문(`BUILD_DIGEST`). 노드마다 빌드하면 서로 다를 수 있어 합칠 때 비교합니다.
    build_digest: str = ""
    #: 모델 패키지의 `__version__` 과 소스의 지문.
    model_version: str = ""
    model_digest: str = ""
    #: 기록 변수의 `(이름, 시점)`. 산출물의 컬럼 순서입니다.
    vars: tuple[tuple[str, int], ...] = ()
    failed: tuple[FailedPolicy, ...] = ()
    #: 투영 지평선 뒤에 만기가 있는 계약의 수. 현가처럼 뒤 시점을 읽는 변수는 지평선까지의 값입니다.
    horizon_cut: int = 0
    #: 계산 끝이 시간 배열의 길이(`calc_end_max`)를 넘은 계약의 수. 모델의 선언과 계약 자료가 맞지 않는다는 뜻입니다.
    axis_cut: int = 0
    #: 무한대나 NaN 이 나온 계약의 수. 실패한 계약은 세지 않습니다.
    nonfinite_policies: int = 0
    #: 실행 축과 실행 매개변수의 `(이름, 값)`. 이름 순서입니다.
    axes: tuple[tuple[str, int], ...] = ()
    params: tuple[tuple[str, int | float | str], ...] = ()
    #: 집계 그룹의 컬럼과 값의 표(`uju.run.groups`).
    group_by: tuple[str, ...] = ()
    groups: tuple[tuple[Any, ...], ...] = ()
    valuation_year: int = 0
    valuation_month: int = 0
    #: 표 파일들의 지문. 폴더 경로는 넣지 않으므로 다른 경로로 연 같은 표는 지문이 같습니다.
    table_content_digest: str = ""
    #: 이 샤드가 읽은 계약 파일의 `(이름, 내용 지문)`. 이름 순서입니다.
    policy_digests: tuple[tuple[str, str], ...] = ()
    #: 모델이 읽은 표의 `(이름, 내용 지문)`. 이름 순서입니다.
    tables_read: tuple[tuple[str, str], ...] = ()
    #: 이 샤드를 계산한 프로세스의 기록. 합친 기록에서는 `None` 입니다.
    worker: WorkerStats | None = None
    #: `uju retry` 가 다시 계산한 계약 파일마다의 행. 구간을 계산한 실행에서는 비어 있습니다.
    policy_rows: tuple[tuple[str, tuple[int, ...]], ...] = ()
    #: 읽은 파일의 경로. 오류 메시지에 씁니다.
    path: Path | None = None

    @property
    def whole(self) -> bool:
        """계약과 시나리오를 전부 계산한 기록인지 봅니다."""
        total = total_rows((share.stem, share.rows) for share in self.files)
        return self.policies == (0, total) and self.scenarios == (0, self.num_scenarios)

    @property
    def patch(self) -> bool:
        """`uju retry` 가 실패한 계약만 다시 계산한 기록인지 봅니다."""
        return bool(self.policy_rows)

    @property
    def partly_failed(self) -> tuple[tuple[str, int], ...]:
        """시나리오 구간의 일부에서만 실패한 계약의 `(계약 파일, 행 번호)` 입니다.

        실패한 구간의 NaN 을 더해 `by_policy` 는 NaN 이 되었지만, 성공한 구간의 값은 `by_scenario` 와 `by_month` 에 들어
        있습니다. 성공한 구간의 `by_policy` 가 남아 있지 않으므로 이 폴더만으로는 고칠 수 없습니다.
        """
        failed: dict[tuple[str, int, int], list[Slice]] = {}
        for item in self.failed:
            failed.setdefault(item.coordinate, []).append(item.scenarios)
        partly = {
            (stem, policy_id)
            for (stem, policy_id, _run_id), ranges in failed.items()
            if not covers(ranges, self.scenarios)
        }
        return tuple(sorted(partly))

    def share(self, stem: str) -> FileShare | None:
        return next((entry for entry in self.files if entry.stem == stem), None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "num_scenarios": self.num_scenarios,
            "projection_months": self.projection_months,
            "run_ids": self.run_ids,
            "policies": self.policies,
            "scenarios": self.scenarios,
            "build_digest": self.build_digest,
            "model_version": self.model_version,
            "model_digest": self.model_digest,
            "vars": self.vars,
            "horizon_cut": self.horizon_cut,
            "axis_cut": self.axis_cut,
            "nonfinite_policies": self.nonfinite_policies,
            "axes": dict(self.axes),
            "params": dict(self.params),
            "group_by": self.group_by,
            "groups": self.groups,
            "valuation_year": self.valuation_year,
            "valuation_month": self.valuation_month,
            "table_content_digest": self.table_content_digest,
            "policy_digests": dict(self.policy_digests),
            "tables_read": dict(self.tables_read),
            "worker": None if self.worker is None else asdict(self.worker),
            "files": [{"stem": one.stem, "rows": one.rows, "share": [one.start, one.stop]} for one in self.files],
            "policy_rows": dict(self.policy_rows),
            "failed_policies": [one.as_dict() for one in self.failed],
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any], path: Path) -> Self:
        return cls(
            num_scenarios=document["num_scenarios"],
            projection_months=document["projection_months"],
            run_ids=tuple(document["run_ids"]),
            policies=tuple(document["policies"]),
            scenarios=tuple(document["scenarios"]),
            files=tuple(FileShare(one["stem"], one["rows"], *one["share"]) for one in document["files"]),
            build_digest=document["build_digest"],
            model_version=document["model_version"],
            model_digest=document["model_digest"],
            vars=tuple((name, time) for name, time in document["vars"]),
            failed=tuple(FailedPolicy.from_dict(one) for one in document["failed_policies"]),
            horizon_cut=document["horizon_cut"],
            axis_cut=document["axis_cut"],
            nonfinite_policies=document["nonfinite_policies"],
            axes=tuple(sorted(document["axes"].items())),
            params=tuple(sorted(document["params"].items())),
            group_by=tuple(document["group_by"]),
            groups=tuple(tuple(row) for row in document["groups"]),
            valuation_year=document["valuation_year"],
            valuation_month=document["valuation_month"],
            table_content_digest=document["table_content_digest"],
            policy_digests=tuple(sorted(document["policy_digests"].items())),
            tables_read=tuple(sorted(document["tables_read"].items())),
            worker=None if document["worker"] is None else WorkerStats(**document["worker"]),
            policy_rows=tuple((stem, tuple(rows)) for stem, rows in sorted(document["policy_rows"].items())),
            path=path,
        )

    def write(self, out_dir: str | Path) -> Path:
        path = Path(out_dir) / MANIFEST_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        return write_document(path, MANIFEST_FORMAT_VERSION, self.as_dict())


def clear_manifest(out_dir: str | Path) -> bool:
    """산출물 폴더의 이전 기록을 지웁니다. 지웠으면 참입니다.

    첫 산출물을 쓰기 전에 부릅니다. 지우지 않으면 도중에 중단된 폴더가 이전 실행의 기록 때문에 끝난 것으로 보이고, 두
    실행의 산출물이 섞여도 알 수 없습니다. 실행 입력을 검사한 뒤에 불러야 시작하지 못한 실행이 이전 결과를 지우지
    않습니다.
    """
    path = Path(out_dir) / MANIFEST_FILENAME
    if not path.is_file():
        return False
    path.unlink()
    return True


def manifest_format_problem(out_dir: str | Path) -> str | None:
    """그 폴더의 기록이 다른 형식 버전이면 그 문제를 설명한 문구입니다. 기록이 없으면 `None` 입니다."""
    path = Path(out_dir) / MANIFEST_FILENAME
    if not path.is_file():
        return None
    return check_format_version(json.loads(path.read_text(encoding="utf-8")), MANIFEST_FORMAT_VERSION, path)


def read_manifest(out_dir: str | Path, *, strict: bool = True) -> Manifest:
    """산출물 폴더의 기록을 읽습니다. 기록이 없거나 형식 버전이 다르면 `ValueError` 입니다.

    `strict=False` 는 이전 버전의 기록도 읽습니다. `uju compare` 는 uju 를 올리기 전의 산출물과 값을 비교해야 하고,
    기록에서는 비교할 파일의 목록만 얻습니다.
    """
    path = Path(out_dir) / MANIFEST_FILENAME
    if not path.is_file():
        raise ValueError(
            f"Shard record not found: {path}\n  → `uju run` writes it to the output root when it ends. Check that this "
            "is the right folder and that the run was not interrupted before it ended."
        )
    document = json.loads(path.read_text(encoding="utf-8"))
    if strict and (problem := check_format_version(document, MANIFEST_FORMAT_VERSION, path)):
        raise ValueError(
            f"The shard record is not accepted: {problem}\n"
            "  → Run that shard again with the current uju (`uju run`). A record with another format version is "
            "neither merged (`uju merge`) nor repaired (`uju retry`)."
        )
    return Manifest.from_dict(document if strict else _with_defaults(document), path)


def _with_defaults(document: Mapping[str, Any]) -> dict[str, Any]:
    """이전 형식의 기록에 없는 항목을 기본값으로 채웁니다."""
    failed = {"detail": "", "run_id": 0, "scenarios": document["scenarios"]}
    return {
        **_ABSENT,
        **document,
        "failed_policies": [{**failed, **one} for one in document.get("failed_policies", [])],
    }
