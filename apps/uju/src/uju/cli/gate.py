"""실행 전 점검의 결과를 출력하고 종료 코드를 정합니다.

판정은 `uju.run.preflight` 와 `uju.integrity` 가 합니다. `uju run` 과 `uju retry` 는 :func:`gate` 를 부르고, `uju check`
는 `report_*` 를 하나씩 부르므로 같은 문제를 같은 문구로 보고합니다.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

from uju import integrity, machine
from uju.analysis.info import PolicyFields, TableReads
from uju.axes import resolve_axes
from uju.build.layout import BuildFacts
from uju.params import ParamValue, resolve_params
from uju.plural import counted, listed
from uju.run import job as runjob
from uju.run import preflight
from uju.run.slices import policy_files

from . import output as cli_output


def import_checked(load: Callable[[], tuple[ModuleType, type]]) -> tuple[ModuleType, type]:
    """`load` 로 모델을 임포트합니다. 모델이 uju 의 객체를 바꿨으면 중단합니다."""
    before = integrity.snapshot()
    module, model_cls = load()
    if names := integrity.changed(before):
        raise ValueError(framework_change_message(names))
    return module, model_cls


def framework_change_message(names: Sequence[str]) -> str:
    """모델이 uju 의 객체를 바꿨을 때의 문구입니다. `names` 는 바뀐 객체의 이름입니다(:func:`uju.integrity.changed`)."""
    return (
        f"The model changed the framework: {', '.join(names)}\n"
        "  → Delete the import-time assignments in the model module (`uju.at = …`, `uju.idioms.at = …`, "
        "`Uju.table_lookup = …`). The Python path uses the changed object and the C engine the original it was "
        "built from, so the two paths diverge."
    )


def unselected_products(model_cls: type, products: Sequence[str]) -> str | None:
    """상품을 선언한 모델인데 빌드할 상품을 고르지 않았으면 그 문제를 설명한 문구입니다.

    고르지 않고 분석하면 모든 상품의 정의가 섞인 그래프를 보게 되어, 설정이 아니라 모델 코드를 고치라는 오류가 납니다.
    """
    from uju.config import CONFIG_FILENAME
    from uju.spec import model_spec

    declared = model_spec(model_cls).products
    if not declared or any(name.strip() for name in products):
        return None
    candidates = ", ".join(str(product) for product in declared)
    return (
        f"Choose [build] products (candidates: {candidates}). Model '{model_cls.__name__}' declares products "
        "(uju_spec.products), and without a choice there is no program to build.\n"
        f'  → Write it under [build] in {CONFIG_FILENAME}, as in products = ["{declared[0]}"]. With several, '
        "comma-separated, each policy file is computed with the program of its product. `uju build` also takes "
        "--products."
    )


def undeclared_products(model_cls: type, products: Sequence[str]) -> str | None:
    """상품을 선언하지 않은 모델인데 빌드할 상품을 적었으면 그 문제를 설명한 문구입니다."""
    from uju.config import CONFIG_FILENAME
    from uju.spec import model_spec

    given = [name.strip() for name in products if name.strip()]
    if not given or model_spec(model_cls).products:
        return None
    return (
        f"Remove [build] products ({', '.join(given)}). Model '{model_cls.__name__}' declares no products "
        "(uju_spec.products), so there is nothing to choose.\n"
        f"  → Delete the products line under [build] in {CONFIG_FILENAME}. Drop --products from `uju build` too."
    )


def require_products(model_cls: type, products: Sequence[str]) -> None:
    """빌드할 상품이 모델의 상품 선언과 맞지 않으면 분석하기 전에 `ValueError` 를 일으킵니다."""
    problem = unselected_products(model_cls, products) or undeclared_products(model_cls, products)
    if problem:
        raise ValueError(problem)


def report_run_inputs(job: Mapping[str, Any], has_vars: bool, config_path: Path) -> bool:
    """`uju run` 을 실행할 실행 입력이 갖춰졌는지 보고, 부족한 항목마다 무엇을 적어야 하는지 출력합니다."""
    problems = [*preflight.missing_inputs(job, has_vars, config_path), *preflight.blocked_out_dir(job)]
    for problem in problems:
        cli_output.error(problem.message, key=problem.key, path=problem.path)
    if problems:
        print(
            "  → Fill in what is missing and run `uju check` again; once everything is there, `uju run` works.",
            file=sys.stderr,
        )
        return False
    cli_output.ok(
        f"Run inputs: valuation date {job['valuation_year']}-{job['valuation_month']:02d}, projection "
        f"{job['projection_months']} months, {counted(len(job['table_dirs']), 'table folder')}, "
        f"{counted(len(policy_files(job['policy_dir'])), 'policy file')}, [[run.vars]] set"
    )
    return True


def gate_output_times(outputs: Sequence[tuple[str, int]]) -> None:
    """저장 시점이 투영 지평선 밖이면 빌드하기 전에 종료합니다.

    실행 직전의 점검(:func:`gate`)도 같은 판정을 하지만 그때는 몇 분 걸리는 빌드가 끝난 뒤입니다. 시간 축의 길이는
    모델을 열어야 알 수 있어 여기서는 `[run] projection_months` 만 봅니다. 설정 파일을 읽지 못하는 오류는 실행 경로가
    보고합니다.
    """
    try:
        horizon = runjob.root_job().get("projection_months")
    except Exception:
        return
    if preflight.output_time_problem(outputs, horizon, None):
        report_output_times(outputs, horizon, None)
        cli_output.fail(
            "Save times of recorded variables are outside the projection horizon, so nothing is built or started"
        )
        raise SystemExit(1)


def report_output_times(
    outputs: Sequence[tuple[str, int]], projection_months: int | None, axis_length: int | None
) -> bool:
    """저장 시점이 계산 범위 안인지 보고합니다. 저장 시점이나 범위를 모르면 출력하지 않습니다."""
    bounds = {"projection_months": projection_months, "axis_length": axis_length}
    known = [value for value in bounds.values() if value is not None]
    if not known or not outputs:
        return True
    if problem := preflight.output_time_problem(outputs, projection_months, axis_length):
        late = [{"name": name, "time": time} for name, time in outputs if time >= min(known)]
        cli_output.error(problem, **bounds, late_outputs=late)
        return False
    latest = max(time for _, time in outputs)
    shown = [
        f"{label} {value}"
        for label, value in (("horizon", projection_months), ("time axis", axis_length))
        if value is not None
    ]
    # 기록 목록의 한 항목은 (변수, 시점) 쌍이라서 변수의 수와 따로 셉니다.
    saved = (
        f"{counted(len({name for name, _ in outputs}), 'recorded variable')} at "
        f"{counted(len(outputs), 'save point')} (latest save time {latest})"
    )
    cli_output.ok(
        ", ".join([*shown, saved]),
        **bounds,
        outputs=len(outputs),
        latest_time=latest,
    )
    return True


def _assignments(values: Mapping[str, object]) -> str:
    return ", ".join(f"{name}={value!r}" for name, value in sorted(values.items()))


def report_axes(given: Mapping[str, int], declared: Mapping[str, int]) -> bool:
    """`[run.axes]` 를 모델이 선언한 실행 축과 비교합니다."""
    return _report_declared(
        "Run axes", resolve_axes, given, declared, "[run.axes] overrides, and the engine builds once per value"
    )


def report_params(given: Mapping[str, ParamValue], declared: Mapping[str, ParamValue]) -> bool:
    """`[run.params]` 를 모델이 선언한 실행 매개변수와 비교합니다."""
    return _report_declared(
        "Run parameters", resolve_params, given, declared, "[run.params] overrides, and a new value needs no rebuild"
    )


def _report_declared(
    title: str, resolve: Callable[..., dict], given: Mapping[str, Any], declared: Mapping[str, Any], hint: str
) -> bool:
    if not given and not declared:
        return True
    try:
        values = resolve(given, declared)
    except ValueError as error:
        cli_output.error(str(error))
        return False
    cli_output.ok(
        f"{title} {_assignments(values)} (model declares {_assignments(declared)}; {hint})",
        values=dict(sorted(values.items())),
        declared=dict(sorted(declared.items())),
    )
    return True


def report_groups(memory: preflight.GroupMemory) -> bool:
    """집계 그룹의 수와 워커마다 쓰는 메모리를 보고합니다. 그룹이 없으면 출력하지 않습니다."""
    groups = memory.groups
    if not groups.columns:
        return True
    fields = {
        "columns": list(groups.columns),
        "count": groups.count,
        "per_worker_bytes": memory.size,
        "available_bytes": machine.available_memory_bytes(),
    }
    if problem := memory.problem:
        cli_output.error(problem, **fields)
        return False
    cli_output.ok(
        f"Aggregation groups {', '.join(groups.columns)}: {groups.count} groups, aggregation arrays per worker "
        f"{machine.human_bytes(memory.size)}",
        **fields,
    )
    return True


def report_policy_fields(files: Sequence[Path], fields: PolicyFields) -> None:
    """계약 파일마다 모델이 읽는 필드가 있는지 보고합니다. 없는 필드가 있어도 실행을 막지 않습니다."""
    if not files or not (any(fields.reads.values()) or fields.optional):
        return
    checks = {path.name: preflight.check_policy_file(path, fields) for path in files}
    for file, check in checks.items():
        _report_policy_file(file, check, fields)
    if fields.unknown:
        _report_unknown_fields(fields)
    if any(check.missing for check in checks.values()):
        print(
            "  → If a column name differs from the name the model reads, fix the policy file. If the data has no such "
            "field by design, list it in uju_spec = ModelSpec(optional_policy_fields=(…)) in the model to lower "
            "it to [info]. For a read without a default, policies that read the field still fail even when it is "
            "declared.",
            file=sys.stderr,
        )
        return
    required = sorted({name for product in fields.reads for name in fields.required(product)})
    products = [product for product in fields.reads if product]
    if not products:
        cli_output.ok(
            f"{counted(len(required), 'policy field is', 'policy fields are all')} in "
            f"{counted(len(files), 'policy file')}",
            fields=required,
            files=list(checks),
        )
        return
    matches = [f"{file} → {'/'.join(check.fitting)}" for file, check in checks.items()]
    cli_output.ok(
        f"{counted(len(required), 'policy field')} ({counted(len(products), 'product')}); "
        f"{counted(len(files), 'policy file has', 'policy files have')} all fields of the product: "
        f"{listed(matches, limit=6)}",
        fields=required,
        files={file: list(check.fitting) for file, check in checks.items()},
    )


def _report_policy_file(file: str, check: preflight.PolicyFileCheck, fields: PolicyFields) -> None:
    """계약 파일 하나의 자료형, float64 로 읽는 필드, 없는 필드를 보고합니다."""
    for item in check.mismatches:
        if item.kind == "number":
            shape = f"is a string ({item.dtype}) column, but the model reads it with a numeric default"
            consequence = (
                "a text value becomes a number only when a definition returns it as it is, and a policy holding a "
                'value that cannot be converted (a string such as "1,000.0") is then left as failed; arithmetic on '
                'the value before that works on the text ("20" * 12 repeats it), so store the column as a number'
            )
        else:
            shape = f"is a numeric ({item.dtype}) column, but the model reads it with a string default"
            consequence = "the value is read as a string and compared by its text form (`1.0`)"
        readers = fields.readers_of(item.name)
        cli_output.warn(
            f"{item.name} in policy file {file} {shape} (read by: {listed(readers)}); {consequence}",
            file=file,
            field=item.name,
            dtype=item.dtype,
            kind=item.kind,
            readers=list(readers),
        )
    for note in check.numeric_notes:
        report = cli_output.info if note.max_abs is None else cli_output.warn
        report(
            note.message,
            file=file,
            fields=note.fields,
            readers={name: list(fields.readers_of(name)) for name in note.fields},
            max_abs=note.max_abs,
        )
    for mixed in check.mixed:
        cli_output.warn(mixed.message, file=file, field=mixed.name, columns=mixed.columns)
    if check.absent_optional:
        cli_output.info(
            f"Optional fields (uju_spec.optional_policy_fields) not in policy file {file}: "
            f"{', '.join(check.absent_optional)}; they are read with their defaults.",
            file=file,
            optional_fields=list(check.absent_optional),
        )
    for item in check.missing:
        cli_output.warn(
            item.message,
            file=file,
            product=item.product or None,
            on_read=item.outcome,
            missing_fields={name: list(fields.reads[item.product][name]) for name in item.names},
            defaults={name: list(fields.defaults.get(name, ())) for name in item.names},
        )


def _report_unknown_fields(fields: PolicyFields) -> None:
    """필드 이름을 정적으로 알 수 없는 읽기가 있다고 알립니다. 점검은 이 읽기를 검사하지 못합니다."""
    prefixed = {reader for readers in fields.prefixes.values() for reader in readers}
    opaque = [reader for reader in fields.unknown if reader not in prefixed]
    parts = []
    if fields.prefixes:
        parts.append(f"{counted(len(fields.prefixes), 'read')} known only by prefix ({listed(list(fields.prefixes))})")
    if opaque:
        parts.append(
            f"{counted(len(opaque), 'attribute')} with reads whose name comes from elsewhere ({listed(opaque)})"
        )
    cli_output.info(
        f"{counted(len(fields.unknown), 'attribute has', 'attributes have')} policy reads whose field name is not "
        f"known statically; this check cannot count them: {', '.join(parts)}",
        readers=list(fields.unknown),
        prefixes={prefix: list(readers) for prefix, readers in fields.prefixes.items()},
    )


def report_table_reads(dirs: Sequence[str], reads: TableReads, num_scenarios: int | None) -> bool:
    """모델이 리터럴 이름으로 읽는 표마다 파일이 있고 키 수와 컬럼이 맞는지 보고합니다."""
    if not reads.tables:
        return True
    checks = {name: preflight.check_table(dirs, name, sites, num_scenarios) for name, sites in reads.tables.items()}
    for name, check in checks.items():
        for note in check.notes:
            cli_output.info(note, table=name, readers=check.readers)
        for warning in check.warnings:
            cli_output.warn(warning, table=name)
    if any(check.warnings for check in checks.values()):
        print(
            "  → If the run must read a table with too few scenarios, replace the table with one that has at least "
            "num_scenarios scenarios or lower [run] num_scenarios. For a table whose key count does not match, "
            "fix the key count of the scenario read or the key levels of the table.",
            file=sys.stderr,
        )
    for name, check in checks.items():
        for problem in check.problems:
            cli_output.error(problem, table=name, file=str(check.path) if check.path else None, readers=check.readers)
    if any(check.problems for check in checks.values()):
        print(
            "  → Put the table parquet under that name in a folder of [run] table_dirs, and declare the key columns "
            "with df.set_index([key columns…]).to_parquet(path) (a parquet file without declared keys cannot be "
            "looked up by key).",
            file=sys.stderr,
        )
        return False
    found = {name: str(check.path) for name, check in checks.items() if check.path}
    if found:
        cli_output.ok(
            f"{counted(len(found), 'table read by literal name is', 'tables read by literal name are')} in [run] "
            f"table_dirs, and the key level counts and columns match the calls: {listed(list(found), limit=6)}",
            tables=found,
        )
    return True


def report_product_files(
    files: Sequence[Path],
    product_files: Mapping[str, str],
    build_products: Sequence[str],
    *,
    report_unused: bool = False,
) -> bool:
    """계약 파일마다 그 상품이 빌드에 있는지 보고합니다. 상품을 쓰지 않는 모델이면 출력하지 않습니다.

    ``report_unused`` 이면 계약 파일이 없는 상품도 알립니다. 실행은 계약이 없는 상품을 계산하지 않을 뿐이라 `uju check`
    만 알립니다.
    """
    if not files or not product_files:
        return True
    check = preflight.check_product_files(files, product_files, build_products)
    built = ", ".join(build_products) or "(none)"
    for product, names in sorted(check.missing.items()):
        cli_output.error(
            f"{len(names)} policy files are product {product}, but the build has only {built}: {listed(names)}; "
            f"add {product} to [build] products.",
            product=product,
            files=names,
            build_products=list(build_products),
        )
    if check.unknown:
        cli_output.error(
            f"The product of {len(check.unknown)} policy files is unknown (names not in uju_spec.product_files): "
            f"{listed(check.unknown)}; add the product of those files to product_files in the model.",
            files=check.unknown,
        )
    if check.missing or check.unknown:
        return False
    unused = [product for product in build_products if product not in check.matched]
    if report_unused and unused:
        cli_output.info(
            f"Products to build that have no policy file: {', '.join(unused)}; they are not computed in this folder.",
            products=unused,
        )
    matched = dict(sorted(check.matched.items()))
    cli_output.ok(
        "the products of all policy files are in the build: "
        + ", ".join(f"{product} {len(names)}" for product, names in matched.items()),
        files=matched,
    )
    return True


def gate(job: Mapping[str, Any], facts: BuildFacts) -> None:
    """워커를 시작하기 전에 실행 입력을 빌드와 표와 계약 파일에 비교합니다. 맞지 않으면 모두 보고하고 종료합니다."""
    files = policy_files(job["policy_dir"])
    absent = [*preflight.missing_table_dirs(job), *preflight.blocked_out_dir(job)]
    for problem in absent:
        cli_output.error(problem.message, key=problem.key, path=problem.path)
    report_policy_fields(files, PolicyFields(**facts.policy_fields))
    passed = [
        not absent,
        report_product_files(files, facts.product_files, facts.build_products),
        report_table_reads(job["table_dirs"], TableReads.from_literal(facts.table_reads), job["num_scenarios"]),
        report_axes(job["axes"], facts.axes_defaults),
        report_params(job["params"], facts.params_defaults),
        report_output_times(job["vars"], job["projection_months"], facts.time_axis),
        report_groups(preflight.GroupMemory.of(job)),
    ]
    if not all(passed):
        cli_output.fail("The run inputs do not match the tables or recorded variables, so nothing is started")
        raise SystemExit(1)
