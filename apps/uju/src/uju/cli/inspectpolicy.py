"""`uju inspect policy POLICY[,POLICY]` 입니다. 계약을 파이썬으로 계산해 엔진이 멈춘 원인을 보여 줍니다.

계산은 :mod:`uju.run.policytrace` 가 하고, 이 모듈은 인자를 읽고 결과를 출력합니다. 표, 계약 폴더, 시나리오 수는 작업
폴더 `uju.toml` 의 `[run]` 에서 읽습니다. 추적한 계약에 예외가 하나라도 있으면 종료 코드가 1 입니다.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

from uju import config, modelload
from uju.build import vars as build_vars
from uju.configcheck import require_known_entries
from uju.plural import counted
from uju.run import policytrace
from uju.run.policytrace import EvaluationFailure, PolicyTrace
from uju.run.slices import (
    OPEN_END,
    locate,
    parse_slice,
    policy_files,
    policy_row_counts,
    resolve_slice,
)
from uju.spec import model_spec, product_of_file
from uju.tables.files import first_table_files

from . import args as cli_args
from . import output as cli_output
from . import target
from .cellvalues import display, json_value


# =============================================================================
# 인자
# =============================================================================
def parse_policy_ids(text: str) -> list[int]:
    """`POLICY[,POLICY]` 를 읽습니다. 같은 번호는 한 번만 남깁니다."""
    items = cli_args.split_names(text)
    if not items:
        raise ValueError(
            "There are no policy numbers to trace; write a comma-separated list, as in `uju inspect policy 12,345`."
        )
    if ":" in text:
        raise ValueError(
            f"Policy numbers are accepted only as a comma-separated list: {text!r}. A range (START:STOP) is the syntax "
            "of the shard for `uju run --policies`. Write the policies to trace one by one (for example 0,1,2)."
        )
    try:
        return list(dict.fromkeys(map(int, items)))
    except ValueError:
        raise ValueError(f"A policy number is not an integer: {text!r}") from None


class TimeRange(NamedTuple):
    """`--times` 의 구간입니다."""

    start: int
    stop: int
    step: int


def parse_times(text: str) -> TimeRange:
    """`START:STOP[:STEP]` 을 읽습니다. `START:STOP` 의 문법은 `--policies` 와 같습니다."""
    bounds, step_text = text.rsplit(":", 1) if text.count(":") == 2 else (text, "")
    start, stop = parse_slice(bounds, "--times")
    try:
        step = int(step_text) if step_text.strip() else 1
    except ValueError:
        raise ValueError(f"--times has a STEP that is not an integer: {text!r}") from None
    if step < 1:
        raise ValueError(f"--times needs a STEP of 1 or above: {step}")
    return TimeRange(start, stop, step)


def resolve_times(given: TimeRange, projection_months: int) -> tuple[int, ...]:
    """구간의 시점들입니다. 투영 기간을 넘는 끝은 자르고 알립니다."""
    if given.start >= projection_months:
        raise ValueError(
            f"The start {given.start} of --times is outside the projection horizon: [run] projection_months = "
            f"{projection_months} (time is 0 to {projection_months - 1})."
        )
    if given.stop != OPEN_END and given.stop > projection_months:
        cli_output.info(
            f"The end of --times was cut at the projection horizon {projection_months} ([run] projection_months)"
        )
    start, stop = resolve_slice((given.start, given.stop), projection_months, "--times")
    return tuple(range(start, stop, given.step))


def _times(text: str | None, job: dict[str, Any]) -> tuple[int, ...]:
    if text is None:
        return ()
    given = parse_times(text)
    if "projection_months" not in job:
        raise ValueError(
            "--times needs [run] projection_months: the projection horizon is the upper bound of the times."
        )
    return resolve_times(given, job["projection_months"])


def _scenario(requested: int | None, job: dict[str, Any]) -> int:
    scenario = requested or 0
    total = job.get("num_scenarios")
    if scenario < 0 or (total is not None and scenario >= total):
        allowed = f"0 ~ {total - 1} ([run] num_scenarios = {total})" if total else "0 or more"
        raise ValueError(f"Scenario number {scenario} is out of range: {allowed}.")
    return scenario


class PolicyPlace(NamedTuple):
    """전역 계약 번호가 가리키는 파일과 행입니다."""

    policy_id: int
    path: Path
    row: int


def _locate_policies(policy_dir: Path, policy_ids: Sequence[int]) -> list[PolicyPlace]:
    counts = policy_row_counts(policy_files(policy_dir))
    if not counts:
        raise ValueError(f"The policy folder has no parquet files: {policy_dir}")
    places = []
    for policy_id in policy_ids:
        stem, row = locate(counts, policy_id)
        places.append(PolicyPlace(policy_id, policy_dir / f"{stem}.parquet", row))
    return places


# =============================================================================
# 실행
# =============================================================================
def inspect_policies(args: argparse.Namespace) -> int:
    """계약들을 추적하고 종료 코드를 반환합니다. 인자의 오류는 모델을 임포트하기 전에 알립니다."""
    policy_ids = parse_policy_ids(args.subject)
    require_known_entries()
    job = policytrace.run_job()
    run_id = policytrace.resolve_run_id(job, args.run_id)
    scenario = _scenario(args.scenario, job)
    times = _times(args.times, job)
    names = build_vars.record_names(build_vars.configured_vars(args.vars))
    package_dir = target.resolve_package_dir(None, "inspect")
    print(f"  Config: {config.config_path()}")
    for directory in job["table_dirs"]:
        print(f"  Table folder: {directory}")
    # 표 폴더를 고쳐야 하는 오류는 표를 읽는 변수마다 적지 않고 여기서 한 번 알립니다.
    first_table_files(job["table_dirs"])
    print(f"  Policy folder: {job['policy_dir']}")
    print(f"  run_id: {run_id}")
    places = _locate_policies(Path(job["policy_dir"]), policy_ids)

    _module, model_cls = modelload.load_model(package_dir.name, root=package_dir.parent)
    product = policytrace.bind_product(model_cls, args.product)
    _report_product(model_cls, product, args.product)
    ctor = policytrace.model_kwargs(job, run_id)
    if unknown := policytrace.unknown_variables(model_cls, ctor, names):
        raise ValueError(
            f"Variables not in the model: {', '.join(unknown)}; check the names in --vars or [[run.vars]]."
        )
    print("  The first policy takes long because the static analysis of the model is built.")

    tracer = policytrace.Tracer(model_cls, ctor, package_dir, names, scenario, times)
    traces: list[PolicyTrace] = []
    for place in places:
        print(f"\n{_policy_header(place, model_cls, scenario)}")
        traces.append(tracer.trace(*place))
        _report(traces[-1])
    print()
    status = _conclude(traces, names)
    if args.json:
        cli_output.emit_json(
            {
                "target": "policy",
                "config_path": str(config.config_path()),
                "model": {"package": package_dir.name, "path": str(package_dir)},
                "product": product,
                "table_dirs": job["table_dirs"],
                "policy_dir": job["policy_dir"],
                "run_id": run_id,
                "scenario": scenario,
                "variables": names,
                "times": list(times),
                "policies": [_policy_document(trace) for trace in traces],
                "failed_policy_count": sum(trace.failed for trace in traces),
                "exit_code": status,
            }
        )
    return status


def _report_product(model_cls: type, product: str | None, requested: str | None) -> None:
    if product is not None:
        print(f"  Product: {product}")
    elif model_spec(model_cls).product_files:
        print("  Product: decided by the policy file name (uju_spec.product_files)")
    elif requested:
        cli_output.warn(f"The model declares no products, so --product {requested} is not used")


def _policy_header(place: PolicyPlace, model_cls: type, scenario: int) -> str:
    by_file = model_spec(model_cls).product_files
    product = f", product {product_of_file(model_cls, place.path)}" if by_file else ""
    return f"== policy {place.policy_id} → {place.path.name} row {place.row}{product}, scenario {scenario} =="


# =============================================================================
# 사람이 읽는 출력
# =============================================================================
def _report(trace: PolicyTrace) -> None:
    for value in trace.values:
        print(f"  {value.name} = {display(value.value)}  ({value.seconds:.1f}s)")
    for error in trace.errors:
        cli_output.error(_error_line(error))
    if trace.times and trace.series:
        _print_monthly(trace)
    _report_engine(trace.engine)
    _report_tables(trace)


def _error_line(error: EvaluationFailure) -> str:
    place = f"   @ {error.frame}" if error.frame else ""
    return f"{error.attribute}: {error.type}: {error.message}{place}"


def _print_monthly(trace: PolicyTrace) -> None:
    """`--times` 로 고른 시점을 행으로, 변수를 컬럼으로 하는 표를 출력합니다."""
    rows = [["time", *trace.series]]
    rows += [
        [str(time), *(display(values[index]) for values in trace.series.values())]
        for index, time in enumerate(trace.times)
    ]
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    print(f"  Monthly values (time = months after the valuation date, {counted(len(trace.times), 'row')}):")
    for row in rows:
        print("    " + "  ".join(cell.rjust(width) for cell, width in zip(row, widths, strict=True)))


def _report_engine(engine: policytrace.EngineCheck) -> None:
    """엔진이 계산하는 프로퍼티의 예외를 출력합니다."""
    # 기록 변수의 시간 메서드는 `compute` 가 모델 객체 밖에서 계산하므로, 그때 쓰인 프로퍼티가 몇 개인지는 알 수 없습니다.
    print(
        f"  Engine comparison: the engine computes {counted(engine.properties, 'property', 'properties')} for every "
        "policy; each of them was evaluated as a Python property too"
    )
    if engine.errors:
        for error in engine.errors:
            cli_output.error(_error_line(error))
        print(
            f"    → {len(engine.errors)} properties Python did not use raised an exception; the engine "
            "computes them for every policy, so this policy stops only in the engine"
        )
    elif engine.failed:
        cli_output.error(
            f"{engine.failed} properties the engine computes raised an exception in Python. The error lines "
            "above name them; the engine computes them for every policy, so this policy stops in the engine too",
            failed=engine.failed,
        )
    else:
        cli_output.ok("every property the engine computes is evaluated in Python without an exception")


def _report_tables(trace: PolicyTrace) -> None:
    missing = [use.name for use in trace.tables if not use.found]
    print(
        f"  {counted(len(trace.tables), 'table')} asked for, {len(missing)} missing  (search path: {trace.search_dirs})"
    )
    for name in missing:
        # 표 이름을 만들지 못한 결과인 빈 이름도 보이도록 따옴표로 감쌉니다.
        cli_output.info(f"missing table: {name!r}")
    for use in trace.tables:
        if use.found:
            routes = "" if use.routes == [policytrace.ROUTE_LOOKUP] else f"  ({', '.join(use.routes)})"
            print(f"    {use.name}{routes}")


def _conclude(traces: Sequence[PolicyTrace], names: Sequence[str]) -> int:
    failed = [trace for trace in traces if trace.failed]
    if not failed:
        cli_output.done(
            f"{counted(len(traces), 'policy')}, all {counted(len(names), 'variable')} computed, no exception in "
            f"engine-only properties"
        )
        return 0
    in_variables = sum(len(trace.errors) for trace in traces)
    in_engine = sum(len(trace.engine.errors) for trace in traces)
    details = []
    if in_variables:
        details.append(counted(in_variables, "variable exception"))
    if in_engine:
        details.append(
            counted(in_engine, "exception in engine-only properties", "exceptions in engine-only properties")
        )
    cli_output.fail(
        f"{len(failed)} of {len(traces)} policies ({', '.join(str(trace.policy_id) for trace in failed)}) "
        f"diverged: {', '.join(details)} (see the [error] lines above)"
    )
    return 1


# =============================================================================
# `--json` 문서
# =============================================================================
def _policy_document(trace: PolicyTrace) -> dict[str, Any]:
    engine = trace.engine
    return {
        "policy_id": trace.policy_id,
        "file": trace.path.name,
        "path": str(trace.path),
        "row": trace.row,
        "scenario": trace.scenario,
        "failed": trace.failed,
        "values": [
            {"variable": value.name, "value": json_value(value.value), "seconds": round(value.seconds, 3)}
            for value in trace.values
        ],
        "errors": [_error_document("variable", error) for error in trace.errors],
        "times": list(trace.times),
        "rows": [
            {"time": time, **{name: json_value(values[index]) for name, values in trace.series.items()}}
            for index, time in enumerate(trace.times)
        ],
        "engine": {
            "properties": engine.properties,
            "python_used": engine.python_used,
            "evaluated_unused": engine.properties - engine.python_used,
            "failed": engine.failed,
        },
        "engine_only_errors": [_error_document("attribute", error) for error in engine.errors],
        "search_dirs": trace.search_dirs,
        "tables": [{"name": use.name, "found": use.found, "routes": use.routes} for use in trace.tables],
        "lookups": [
            {
                "table": lookup.table,
                "keys": [json_value(key) for key in lookup.keys],
                "found": lookup.found,
                "row": lookup.row,
                "column": lookup.column,
            }
            for lookup in trace.lookups
        ],
    }


def _error_document(key: str, error: EvaluationFailure) -> dict[str, str | None]:
    return {key: error.attribute, "type": error.type, "message": error.message, "frame": error.frame or None}
