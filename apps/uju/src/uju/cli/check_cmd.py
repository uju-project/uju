"""`uju check` 입니다. 설정 파일과 모델을 차례로 점검합니다. 점검은 :mod:`uju.cli.check` 에 있습니다."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from uju.config import CONFIG_FILENAME, config_path, settings_problem
from uju.plural import counted

from . import args as cli_args
from . import config_cmd
from . import output as cli_output


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "check",
        help="Check the project: the config file and the model contract",
        description=(
            f"Checks in one go that {CONFIG_FILENAME} matches the current definition and that the model keeps the "
            "contract (duplicate attributes, consistency of records/enums). Nothing is changed, and the exit "
            "code is not 0 when something is off."
        ),
    )
    cli_args.add_json_argument(
        parser,
        "a result with the name, status, message, file and line of each check item (with pass or fail and the "
        "exit code)",
    )


def run(args: argparse.Namespace) -> int:
    """설정과 모델을 점검합니다. `[error]` 가 하나라도 있으면 종료 코드가 1 입니다.

    설정 파일에 틀린 항목이 있어도 모델을 점검합니다. 설정 값을 읽을 수 없을 때만 모델을 점검하지 않습니다.
    """
    with cli_output.tally() as counts:
        with cli_output.check_section("config_file"):
            config_cmd.check()
        package_dir = None if settings_problem() is not None else _check_model()
    status = 1 if counts["error"] else 0
    if report := cli_output.findings():
        cli_output.emit_json(
            {
                "passed": status == 0,
                "exit_code": status,
                "config_path": str(config_path()),
                "model": {
                    "package": package_dir.name if package_dir else None,
                    "path": str(package_dir) if package_dir else None,
                    **report.facts,
                },
                "items": report.items,
            }
        )
    _report_summary(counts, status)
    return status


def _check_model() -> Path:
    """실행 입력과 모델을 점검하고 모델 패키지의 폴더를 반환합니다."""
    # 분석기와 numpy 를 임포트하는 모듈들입니다. `uju --version` 이 느려지지 않게 여기서 임포트합니다.
    from uju import integrity, modelload

    from . import gate, target
    from .check import inputs as run_inputs
    from .check import model

    cli_output.narrate("")
    package_dir = target.resolve_package_dir(None, "check")
    inputs = run_inputs.RunInputs.read()
    with cli_output.check_section("publication"):
        run_inputs.report_publication(package_dir)
    run_inputs.report_missing_inputs(inputs)
    run_inputs.report_inputs(inputs)
    cli_output.narrate("")

    before = integrity.snapshot()
    module, model_cls = modelload.load_model(package_dir.name, root=package_dir.parent)
    with cli_output.check_section("framework_integrity"):
        # uju 의 객체를 바꾼 모델은 파이썬과 엔진의 계산이 달라지므로 더 점검하지 않습니다.
        if names := integrity.changed(before):
            cli_output.error(gate.framework_change_message(names), names=names)
            return package_dir
        cli_output.ok("framework intact; importing the model did not change uju's objects")
    model.check_model(module, model_cls, inputs)
    return package_dir


def _report_summary(counts: Counter[str], status: int) -> None:
    """점검 결과의 개수를 한 줄로 출력합니다. `-q` 로도 출력합니다."""
    total = sum(counts.values())
    if status:
        cli_output.fail(f"{counts['error']} of {total} checks failed; see the [error] lines above")
        return
    cli_output.done(
        f"{counted(total, 'check')}: {counts['ok']} ok, {counts['info']} info, {counts['warning']} warning, 0 failed"
    )
