"""명령들의 `--json` 출력을 확인합니다.

stdout 전체가 JSON 문서 하나이고, 정한 키가 있고, 종료 코드가 사람이 읽는 출력과 같아야 합니다. 문서를 만들지 못하고
중단하면 stdout 은 비어 있어야 합니다.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from modelfolder import json_document, write_config, write_work_folder

from uju.cli.main import main

STATUSES = {"ok", "info", "warning", "error"}


# =============================================================================
# uju check --json
# =============================================================================
PACKAGE = "jsonmodel"
MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def age(self) -> float:
        return float(self.policy_field("ISSUE_AGE", default=0))

    def out(self, t: int) -> float:
        return self.age + t
"""


@pytest.fixture
def project(tmp_path):
    """계약의 필드 하나를 읽는 모델의 작업 폴더입니다. 계약 파일은 테스트마다 :func:`_policies` 로 씁니다."""
    return write_work_folder(tmp_path / PACKAGE, MODEL_SOURCE, vars={"out": [0]}, policies={}).root


def _policies(root: Path, **columns: object) -> None:
    pd.DataFrame({name: [value] for name, value in columns.items()}).to_parquet(root / "policies" / "a.parquet")


def _check(root: Path, capsys, *extra: str) -> tuple[int, str, str]:
    status = main(["-C", str(root), "check", *extra])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_check_json_is_one_document_with_named_items(project, capsys) -> None:
    _policies(project, ISSUE_AGE=30)

    human, _out, _err = _check(project, capsys)
    status, out, err = _check(project, capsys, "--json")

    assert status == human == 0
    document = json_document(out)
    assert document["passed"] is True and document["exit_code"] == 0
    assert document["model"]["package"] == PACKAGE and document["model"]["attributes"] == 2
    assert Path(document["config_path"]) == project / "uju.toml"
    names = {item["name"] for item in document["items"]}
    assert {"config_file", "framework_name_bindings", "call_forms", "policy_fields", "file_duplicates"} <= names
    assert all(item["status"] in STATUSES and item["message"] for item in document["items"])
    (fields,) = [item for item in document["items"] if item["name"] == "policy_fields"]
    assert fields["status"] == "ok" and fields["fields"] == ["ISSUE_AGE"] and fields["files"] == ["a.parquet"]
    # 사람이 읽는 줄은 stderr 에 있습니다.
    assert "[ok] 1 policy field is in 1 policy file" in err


def test_check_json_keeps_the_gate_exit_code_and_places_the_error(project, capsys) -> None:
    """실행 입력이 빠지면 종료 코드 1 이고, 없는 계약 필드는 같은 문서에 `warning` 으로 있습니다."""
    _policies(project, age=30)
    text = (project / "uju.toml").read_text(encoding="utf-8")
    (project / "uju.toml").write_text(text.replace("valuation_year = 2026\n", ""), encoding="utf-8")

    human, _out, _err = _check(project, capsys)
    status, out, _err = _check(project, capsys, "--json")

    assert status == human == 1
    document = json_document(out)
    assert document["passed"] is False and document["exit_code"] == 1
    (error,) = [item for item in document["items"] if item["status"] == "error"]
    assert error["name"] == "run_inputs" and error["key"] == "run.valuation_year"
    (warning,) = [item for item in document["items"] if item["name"] == "policy_fields" and item["status"] == "warning"]
    assert warning["file"] == "a.parquet" and warning["missing_fields"] == {"ISSUE_AGE": ["age"]}
    assert warning["on_read"] == "default" and warning["defaults"] == {"ISSUE_AGE": ["0"]}


def test_check_uses_only_the_standard_tags_unused_is_info_and_duplicate_is_warning(project, capsys) -> None:
    """쓰지 않는 정의는 stdout 의 `[info]`, 겹친 정의는 stderr 의 `[warning]` 입니다.

    `--json` 의 `status` 도 같습니다.
    """
    from uju.cli import output as cli_output

    assert set(cli_output.TAGS.values()) <= {cli_output.OK, cli_output.INFO, cli_output.WARN, cli_output.ERROR}
    _policies(project, ISSUE_AGE=30)
    (project / PACKAGE / "enums.py").write_text(
        "from enum import IntEnum\n\n\nclass Color(IntEnum):\n    RED = 0\n", encoding="utf-8"
    )
    (project / PACKAGE / "sizes.py").write_text("N_TWICE = 1\nN_TWICE = 2\n", encoding="utf-8")

    status, out, err = _check(project, capsys)

    assert status == 0  # 미사용·중복 정의는 게이트가 아닙니다
    assert "[WARN]" not in out + err
    assert "  [info] unused: Color" in out and "unused: Color" not in err
    assert "  [warning] duplicate: N_TWICE" in err and "duplicate: N_TWICE" not in out

    status, out, _err = _check(project, capsys, "--json")
    statuses = {(item["name"], item["kind"]): item["status"] for item in json_document(out)["items"] if "kind" in item}
    assert statuses[("enums", "unused_enum")] == "info"
    assert statuses[("constants", "duplicate_constant")] == "warning"


def test_check_finds_a_constant_nothing_reads(project, capsys) -> None:
    """아무도 읽지 않는 상수는 `[info] unused: …` 이고 `--json` 의 `unused_constant` 입니다.

    다른 상수의 정의(`N_DERIVED = N_USED + 1`)와 모델 코드가 읽으면 쓰는 것입니다. 이름이 문자열에만 있으면 쓰지 않는
    것입니다.
    """
    _policies(project, ISSUE_AGE=30)
    (project / PACKAGE / "sizes.py").write_text(
        'N_USED = 2\nN_UNUSED = 3\nN_DERIVED = N_USED + 1\nLABEL = "N_UNUSED"\n', encoding="utf-8"
    )
    (project / PACKAGE / "__init__.py").write_text(
        "from uju import Uju\n\n"
        "from .sizes import LABEL, N_DERIVED\n\n\n"
        "class Model(Uju):\n"
        "    @property\n"
        "    def age(self) -> float:\n"
        '        return float(self.policy_field("ISSUE_AGE", default=0))\n\n'
        "    def out(self, t: int) -> float:\n"
        "        return self.age + t + N_DERIVED + len(LABEL)\n",
        encoding="utf-8",
    )

    status, out, _err = _check(project, capsys)

    assert status == 0  # 미사용 정의는 게이트가 아닙니다
    assert "  [info] unused: N_UNUSED" in out
    for used in ("N_USED", "N_DERIVED", "LABEL"):
        assert f"unused: {used}\n" not in out

    status, out, _err = _check(project, capsys, "--json")
    unused = [item for item in json_document(out)["items"] if item.get("kind") == "unused_constant"]
    assert [(item["status"], item["constant"]) for item in unused] == [("info", "N_UNUSED")]


def test_check_warns_about_an_unread_constant_named_after_a_spec_field(project, capsys) -> None:
    """`sizes.py` 에 읽는 곳이 없는 `CALC_ORIGIN` 이 있으면 `[warning]` 입니다.

    `uju_spec` 에 적을 값을 상수로 적은 것입니다.
    """
    _policies(project, ISSUE_AGE=30)
    (project / PACKAGE / "sizes.py").write_text('CALC_ORIGIN = "START"\nN_UNUSED = 3\n', encoding="utf-8")

    status, out, err = _check(project, capsys)

    assert status == 0  # 미사용 정의는 게이트가 아닙니다
    assert "  [warning] Nothing reads a constant named like a model contract entry: CALC_ORIGIN" in err
    assert "ModelSpec(calc_origin=…)" in err and "unused: CALC_ORIGIN" not in out
    assert "  [info] unused: N_UNUSED" in out

    status, out, _err = _check(project, capsys, "--json")
    kinds = {
        item["constant"]: (item["kind"], item["status"]) for item in json_document(out)["items"] if "constant" in item
    }
    assert kinds == {"CALC_ORIGIN": ("unused_spec_constant", "warning"), "N_UNUSED": ("unused_constant", "info")}


def test_check_does_not_count_a_docstring_example_as_a_constant(project, capsys) -> None:
    """docstring 안의 예시는 상수의 정의로 세지 않습니다.

    `uju init` 의 sizes.py 에는 `NUM_FUNDS = …` 가 예시로 있습니다.
    """
    from uju.cli.projectfiles import template

    _policies(project, ISSUE_AGE=30)
    (project / PACKAGE / "records.py").write_text(template("model/records.py").template, encoding="utf-8")
    (project / PACKAGE / "sizes.py").write_text(
        template("model/sizes.py").template + "NUM_FUNDS = 8\n", encoding="utf-8"
    )

    status, out, err = _check(project, capsys)

    assert status == 0
    assert "duplicate: NUM_FUNDS" not in out + err
    assert "  [info] unused: NUM_FUNDS" in out

    status, out, _err = _check(project, capsys, "--json")
    kinds = [(item["name"], item.get("kind"), item.get("constant")) for item in json_document(out)["items"]]
    assert ("constants", "duplicate_constant", "NUM_FUNDS") not in kinds
    assert ("constants", "unused_constant", "NUM_FUNDS") in kinds


def test_check_json_writes_nothing_to_stdout_when_it_cannot_find_the_model(tmp_path, capsys) -> None:
    write_config(tmp_path, "[run]\nnum_scenarios = 1\n")

    human_status, human_out, human_err = _check(tmp_path, capsys)
    machine_status, machine_out, machine_err = _check(tmp_path, capsys, "--json")

    assert "[ok]" in human_out  # 사람용은 설정 점검 줄을 찍은 뒤 중단합니다
    assert machine_out == ""
    # 오류 문구와 종료 코드는 `--json` 과 무관하게 같습니다.
    assert human_status == machine_status == 1
    assert human_err.startswith("[failed] ") and "model package" in human_err
    assert machine_err.endswith(human_err)


# =============================================================================
# uju merge --json
# =============================================================================
PART_STEM = "P"
PART_ROWS = 6
PART_SCENARIOS = 2
PART_MONTHS = 3
PART_RUN_ID = 7


def _write_part(out_dir: Path, policies: tuple[int, int], failed: tuple = ()) -> None:
    """샤드의 산출물과 기록을 씁니다. `uju merge` 는 이것만 읽으므로 모델이 필요하지 않습니다."""
    import numpy as np

    from uju.run.manifest import Manifest
    from uju.run.slices import plan_shares

    target = out_dir / str(PART_RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    count = policies[1] - policies[0]
    values = np.arange(policies[0], policies[1], dtype=np.float64)
    for item in failed:
        values[item.policy_id - policies[0]] = np.nan  # 건너뛴 계약의 행은 NaN
    pd.DataFrame({"V": values}).to_parquet(target / f"{PART_STEM}.by_policy.parquet")
    pd.DataFrame({"V": np.full(PART_SCENARIOS, float(count))}).to_parquet(target / f"{PART_STEM}.by_scenario.parquet")
    pd.DataFrame({"V": np.full(PART_MONTHS, float(count))}).to_parquet(target / f"{PART_STEM}.by_month.parquet")
    Manifest(
        num_scenarios=PART_SCENARIOS,
        projection_months=PART_MONTHS,
        run_ids=(PART_RUN_ID,),
        policies=policies,
        scenarios=(0, PART_SCENARIOS),
        files=plan_shares([(PART_STEM, PART_ROWS)], policies),
        build_digest="abc",
        failed=failed,
    ).write(out_dir)


def _merge(tmp_path: Path, capsys, *argv: str) -> tuple[int, str, str]:
    status = main(["merge", str(tmp_path / "a"), str(tmp_path / "b"), "--out", str(tmp_path / "all"), *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_merge_json_names_the_pieces_and_keeps_the_partial_code(tmp_path, capsys) -> None:
    from uju.run.manifest import EXIT_PARTIAL, MANIFEST_FILENAME, FailedPolicy

    failed = (FailedPolicy(5, PART_STEM, "RuntimeError: y", run_id=PART_RUN_ID, scenarios=(0, PART_SCENARIOS)),)
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, 6), failed)

    human, _out, _err = _merge(tmp_path, capsys)
    status, out, err = _merge(tmp_path, capsys, "--json")

    assert status == human == EXIT_PARTIAL
    document = json_document(out)
    assert document["exit_code"] == EXIT_PARTIAL and document["failed_policy_count"] == 1
    assert Path(document["out_dir"]) == tmp_path / "all"
    assert Path(document["manifest"]) == tmp_path / "all" / MANIFEST_FILENAME
    assert document["policies"] == [0, 6] and document["files_written"] > 0
    assert [
        (Path(item["path"]).name, item["policies"], item["failed_policy_count"]) for item in document["inputs"]
    ] == [
        ("a", [0, 3], 0),
        ("b", [3, 6], 1),
    ]
    assert "[warning] 1 failed policies" in err


def test_merge_json_exits_zero_and_writes_nothing_when_the_pieces_leave_a_hole(tmp_path, capsys) -> None:
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, 6))
    status, out, _err = _merge(tmp_path, capsys, "--json")
    assert status == 0 and json_document(out)["failed_policy_count"] == 0

    _write_part(tmp_path / "b", (4, 6))  # 계약 3 이 빠져 있습니다
    human_status, _human_out, human_err = _merge(tmp_path, capsys)
    machine_status, machine_out, machine_err = _merge(tmp_path, capsys, "--json")
    assert machine_out == ""
    # 문구를 담은 `SystemExit` 은 진입점이 `[failed]` 한 줄로 접고 종료 코드 1 을 냅니다.
    assert human_status == machine_status == 1
    assert machine_err == human_err and machine_err.startswith("[failed] ")


# =============================================================================
# uju config show --json
# =============================================================================
def test_config_show_json_names_every_option_with_its_source(tmp_path, capsys) -> None:
    from uju.config import OPTIONS

    assert main(["-C", str(tmp_path), "config", "show", "--json"]) == 0
    document = json_document(capsys.readouterr().out)
    assert document["exists"] is False and Path(document["path"]) == tmp_path / "uju.toml"
    assert list(document["settings"]) == list(OPTIONS)
    assert {entry["source"] for entry in document["settings"].values()} == {"default"}

    write_config(tmp_path, "[run]\nnum_scenarios = 7\n")
    assert main(["-C", str(tmp_path), "config", "show", "--json"]) == 0
    document = json_document(capsys.readouterr().out)
    assert document["exists"] is True
    assert document["settings"]["run.num_scenarios"] == {"value": 7, "source": "file"}

    assert main(["-C", str(tmp_path), "config", "show", "--raw", "--json"]) == 0
    document = json_document(capsys.readouterr().out)
    assert "num_scenarios = 7" in document["text"] and "settings" not in document
