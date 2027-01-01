"""모델이 읽는 계약 필드가 계약 파일에 있는지 확인합니다.

`self.policy_field("이름", default=기본값)` 은 파일에 그 컬럼이 없으면 기본값을 씁니다. 기본값이 없거나 NaN 이면 그
필드를 읽은 계약이 `KeyError` 로 실패합니다.

분석기가 기록 변수의 계산에 쓰이는 필드와 기본값을 모으고(`ModelAnalyzer.policy_field_reads`), 빌드가 `main.py` 의
`POLICY_FIELDS` 로 씁니다. `uju check` 와 `uju run` 의 실행 전 점검이 `[run] policy_dir` 의 parquet 컬럼과 비교해, 없는
필드를 `[warning]` 으로 적고 계속합니다. 원래 없는 필드는 모델의 `uju_spec.optional_policy_fields` 에 적으며, 이때는
`[info]` 입니다.
"""

from __future__ import annotations

import ast
import json
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju import ModelSpec, Uju, case
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.info import (
    DEFAULT_UNKNOWN,
    FAILS_WHEN_READ,
    NAN_DEFAULT,
    NO_DEFAULT,
    USES_DEFAULT,
    PolicyFieldReads,
    PolicyFields,
    missing_field_class,
)
from uju.analysis.policyreads import scan_policy_reads
from uju.build.layout import BuildFacts
from uju.cli import gate
from uju.policyfields import dataframe_to_structured_array, has_policy_field, policy_value, record_field_names
from uju.run import preflight
from uju.spec import model_spec
from uju.tables.messages import missing_field_message


class _Shim:
    """필드 이름을 인자로 받는 도우미 클래스입니다. `Uju` 를 상속하지 않습니다."""

    def read_field(self, name: str) -> float:
        return float(self.policy_field(name, default=0.0))


class FieldModel(Uju, _Shim):
    uju_spec = ModelSpec(optional_policy_fields=("BONUS_RATE",))

    @property
    def age(self) -> float:
        return float(self.policy_field("ISSUE_AGE", default=0))

    @property
    def term(self) -> float:
        return float(self.policy_field("TERM_YEARS", default=0)) * 12.0

    @property
    def bonus(self) -> float:
        """원래 없는 필드입니다. `uju_spec.optional_policy_fields` 에 있습니다."""
        return float(self.policy_field("BONUS_RATE", default=0.0))

    @property
    def fund1(self) -> float:
        """배열 필드입니다. `FUND_SHARE(1)`, `FUND_SHARE(2)` 컬럼이 배열 `FUND_SHARE` 로 묶입니다."""
        return float(self.policy_field("FUND_SHARE(1)", default=0.0))

    @property
    def shimmed(self) -> float:
        """도우미로 읽습니다. 필드의 이름은 호출부에 있습니다."""
        return self.read_field("SEX")

    @property
    def dynamic(self) -> float:
        """이름을 실행 중에 만듭니다. 앞부분만 정적으로 알 수 있습니다."""
        return float(self.policy_field("X_" + str(int(self.age)), default=0.0))

    @property
    def column_name(self) -> str:
        return "SEX"

    @property
    def opaque(self) -> float:
        """이름이 다른 속성의 값입니다. 정적으로 알 수 없습니다."""
        return float(self.policy_field(self.column_name, default=0.0))

    @property
    def unused(self) -> float:
        """기록 변수의 계산에 쓰이지 않으므로 세지 않습니다."""
        return float(self.policy_field("NOT_IN_CLOSURE", default=0))

    def out(self, t: int) -> float:
        return self.age + self.term + self.bonus + self.fund1 + self.shimmed + self.dynamic + self.opaque + t


class SimpleModel(Uju):
    """이름이 모두 리터럴인 모델입니다."""

    uju_spec = ModelSpec(optional_policy_fields=("BONUS_RATE",))

    @property
    def age(self) -> float:
        return float(self.policy_field("ISSUE_AGE", default=0))

    @property
    def bonus(self) -> float:
        return float(self.policy_field("BONUS_RATE", default=0.0))

    def out(self, t: int) -> float:
        return self.age + self.bonus + t


def _policies(folder, name: str, **columns) -> None:
    """행이 하나인 계약 파일을 씁니다."""
    folder.mkdir(exist_ok=True)
    pd.DataFrame({column: [value] for column, value in columns.items()}).to_parquet(folder / f"{name}.parquet")


FULL = {
    "ISSUE_AGE": 30,
    "TERM_YEARS": 20,
    "FUND_SHARE(1)": 0.5,
    "FUND_SHARE(2)": 0.5,
    "SEX": "M",
    "BONUS_RATE": 0.01,
}


# =============================================================================
# 필드 이름의 규칙
# =============================================================================
def test_record_field_names_groups_array_columns_like_the_loader() -> None:
    assert record_field_names(["A", "B(1)", "B(2)", "C(1, 2)", "D(x)"]) == ("A", "B", "C", "D(x)")


@pytest.mark.parametrize(
    "probe",
    [
        "ISSUE_AGE",
        "issue_age",
        "Fund_Share(1)",
        "FUND_SHARE",
        "FUND_SHARE(2)",
        "SEX",
        "MISSING",
        "NOPE(1)",
        "sex",
    ],
)
def test_has_policy_field_answers_like_policy_field(probe: str) -> None:
    """스키마의 이름만으로 낸 답이 실제 레코드에서 `policy_field` 가 기본값으로 빠지는지와 같습니다."""
    frame = pd.DataFrame({column: [value] for column, value in FULL.items() if column != "BONUS_RATE"})
    row = dataframe_to_structured_array(frame)[0]
    sentinel = object()

    found = policy_value(row, probe, sentinel) is not sentinel

    assert has_policy_field(record_field_names(frame.columns), probe) is found


# =============================================================================
# 분석기가 모으는 필드
# =============================================================================
def test_the_analyzer_collects_the_fields_of_the_output_closure() -> None:
    reads = ModelAnalyzer(FieldModel).policy_field_reads(["out"])

    assert reads.fields == {
        "ISSUE_AGE": ("age",),
        "FUND_SHARE(1)": ("fund1",),
        "BONUS_RATE": ("bonus",),
        "TERM_YEARS": ("term",),
        "SEX": ("shimmed",),
    }
    assert reads.prefixes == {"X_": ("dynamic",)}
    assert reads.opaque == ("opaque",)
    assert reads.unknown == ("dynamic", "opaque")


def test_without_names_every_attribute_counts() -> None:
    assert "NOT_IN_CLOSURE" in ModelAnalyzer(FieldModel).policy_field_reads().fields


def test_the_scanner_reads_the_policy_field_method() -> None:
    tree = ast.parse(
        "def x(self):\n"
        "    a = self.policy_field('AGE', default=0.0)\n"
        "    b = self.policy_field(f'FUND_SHARE({i})', default=0.0)\n"
        "    c = other.policy_field('NOT_A_POLICY_READ')\n"
        "    return a + b + c\n"
    )

    scan = scan_policy_reads(tree, set())

    assert scan.names == {"AGE"} and scan.prefixes == {"FUND_SHARE("} and not scan.opaque
    assert scan_policy_reads(ast.parse("def x(self):\n    return self.policy_field(*NAMES)\n"), set()).opaque


def test_a_missing_field_stops_unless_a_default_is_given() -> None:
    """기본값을 생략하거나 NaN 으로 적으면 없는 필드에서 실패합니다. `None` 은 평범한 기본값입니다."""
    row = dataframe_to_structured_array(pd.DataFrame({"ISSUE_AGE": [30]}))[0]

    with pytest.raises(KeyError, match="MISSING"):
        policy_value(row, "MISSING")
    with pytest.raises(KeyError) as stopped:
        policy_value(row, "MISSING", float("nan"))
    assert missing_field_message("MISSING") in str(stopped.value) and "ISSUE_AGE" in str(stopped.value)
    with pytest.raises(KeyError, match="MISSING"):
        policy_value(row, "MISSING", np.nan)
    assert policy_value(row, "MISSING", None) is None
    assert policy_value(row, "MISSING", 0.0) == 0.0
    assert policy_value(row, "MISSING", "") == ""
    assert policy_value(row, "ISSUE_AGE", float("nan")) == 30


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("self.policy_field('X', default=float('nan'))", (NAN_DEFAULT,)),
        ("self.policy_field('X', default=np.nan)", (NAN_DEFAULT,)),
        ("self.policy_field('X')", (NO_DEFAULT,)),
        ("self.policy['X']", (NO_DEFAULT,)),
        ("self.policy_field('X', default=0)", ("0",)),
        ("self.policy_field('X', default='')", ("''",)),
        ("self.policy_field('X', default=self.Y)", ("self.Y",)),
        ("self.policy_field('X', default=0) + self.policy_field('X', default=float('nan'))", ("0", NAN_DEFAULT)),
    ],
)
def test_the_scanner_records_the_default_of_each_read(source: str, expected: tuple[str, ...]) -> None:
    scan = scan_policy_reads(ast.parse(f"def x(self):\n    return {source}\n"), set())

    assert tuple(sorted(scan.defaults["X"])) == expected


@pytest.mark.parametrize(
    ("labels", "outcome"),
    [
        ((NAN_DEFAULT,), FAILS_WHEN_READ),
        ((NO_DEFAULT,), FAILS_WHEN_READ),
        (("0",), USES_DEFAULT),
        (("''", "0"), USES_DEFAULT),
        ((NAN_DEFAULT, "0"), FAILS_WHEN_READ),  # 두 종류로 읽으면 엄한 쪽
        ((), DEFAULT_UNKNOWN),
    ],
)
def test_the_missing_field_class_takes_the_stricter_reading(labels: tuple[str, ...], outcome: str) -> None:
    assert missing_field_class(labels) == outcome


def test_case_definitions_count_only_their_own_product() -> None:
    class Product(StrEnum):
        TL = "TL"
        UL = "UL"

    class CaseModel(Uju):
        uju_spec = ModelSpec(products=Product)

        @case(Product.TL)
        def rate(self, t: int) -> float:
            return float(self.policy_field("TL_ONLY", default=0)) + t

        @case(Product.UL)
        def rate(self, t: int) -> float:
            return float(self.policy_field("UL_ONLY", default=0)) + t

        def out(self, t: int) -> float:
            return self.rate(t)

    analyzer = ModelAnalyzer(CaseModel)
    assert analyzer.for_product(Product.TL).policy_field_reads(["out"]).fields == {"TL_ONLY": ("rate",)}
    assert analyzer.for_product(Product.UL).policy_field_reads(["out"]).fields == {"UL_ONLY": ("rate",)}
    merged = PolicyFieldReads.merge(
        [analyzer.for_product(product).policy_field_reads(["out"]) for product in Product],
    )
    assert merged.fields == {"TL_ONLY": ("rate",), "UL_ONLY": ("rate",)}


# =============================================================================
# `uju_spec.optional_policy_fields`
# =============================================================================
def test_the_optional_declaration_is_a_tuple_of_strings() -> None:
    assert model_spec(FieldModel).optional_policy_fields == ("BONUS_RATE",)
    assert model_spec(Uju).optional_policy_fields == ()

    with pytest.raises(TypeError, match="tuple"):
        ModelSpec(optional_policy_fields="BONUS_RATE")


# =============================================================================
# 실행 전 점검
# =============================================================================
FIELDS = {"": {"ISSUE_AGE": ("age",), "TERM_YEARS": ("term",), "FUND_SHARE(1)": ("fund1",), "SEX": ("shimmed",)}}
#: 필드마다 읽는 기본값의 표기입니다. `SEX` 는 도우미로 읽으므로 기본값을 모릅니다.
DEFAULTS = {"ISSUE_AGE": ("0",), "TERM_YEARS": (NAN_DEFAULT,), "FUND_SHARE(1)": ("0.0",)}


def _files(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.parquet"))


def _check(folder: Path, name: str, fields: PolicyFields) -> preflight.PolicyFileCheck:
    return preflight.check_policy_file(folder / f"{name}.parquet", fields)


def test_every_field_present_passes(tmp_path, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", **FULL)
    _policies(folder, "b", **{key.lower(): value for key, value in FULL.items()})  # 대소문자는 가리지 않습니다

    fields = PolicyFields(FIELDS, ("BONUS_RATE",))

    for name in ("a", "b"):
        check = _check(folder, name, fields)
        assert check.fitting == ("",) and not check.missing and not check.absent_optional
    gate.report_policy_fields(_files(folder), fields)
    assert "[ok] 4 policy fields are all in 2 policy files" in capsys.readouterr().out


def test_a_missing_field_is_a_warning_by_what_reading_it_does(tmp_path, capsys) -> None:
    """없는 필드는 `[warning]` 이고 실행은 계속합니다.

    기본값이 없음, 리터럴 기본값, 알 수 없음을 각각 한 줄로 적습니다.
    """
    folder = tmp_path / "policies"
    _policies(folder, "a", **FULL)
    _policies(folder, "b", BONUS_RATE=0.01)

    fields = PolicyFields(FIELDS, ("BONUS_RATE",), defaults=DEFAULTS)

    assert _check(folder, "a", fields).fitting == ("",)
    check = _check(folder, "b", fields)
    assert check.fitting == ()
    assert [(item.outcome, item.names) for item in check.missing] == [
        (FAILS_WHEN_READ, ("TERM_YEARS",)),
        (USES_DEFAULT, ("ISSUE_AGE", "FUND_SHARE(1)")),
        (DEFAULT_UNKNOWN, ("SEX",)),
    ]
    gate.report_policy_fields(_files(folder), fields)
    captured = capsys.readouterr()
    err = captured.err
    assert (
        "[warning] 1 field is not in policy file b.parquet: TERM_YEARS (read by: term); a read without a default "
        "(default=float('nan') or omitted) leaves a policy that actually reads the field as failed"
    ) in err
    assert (
        "[warning] 2 fields are not in policy file b.parquet: ISSUE_AGE (default 0, read by: age), "
        "FUND_SHARE(1) (default 0.0, read by: fund1); a policy that reads the field is computed with the default at the place of the read"
    ) in err
    assert (
        "[warning] 1 field is not in policy file b.parquet: SEX (read by: shimmed); the reads go through a shim or an expression"
        in err
    )
    assert "optional_policy_fields" in err
    assert "[error]" not in err and "[ok]" not in captured.out


def test_a_declared_optional_field_is_only_a_note(tmp_path, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", **{key: value for key, value in FULL.items() if key != "BONUS_RATE"})

    fields = PolicyFields(
        {"": {**FIELDS[""], "BONUS_RATE": ("bonus",)}},
        optional=("BONUS_RATE",),
        prefixes={"X_": ("dynamic",)},
        unknown=("dynamic", "opaque"),
    )

    check = _check(folder, "a", fields)
    assert not check.missing and check.absent_optional == ("BONUS_RATE",)
    gate.report_policy_fields(_files(folder), fields)
    out = capsys.readouterr().out
    assert "[info] Optional fields (uju_spec.optional_policy_fields) not in policy file a.parquet: BONUS_RATE" in out
    assert "[info] 2 attributes have policy reads whose field name is not known statically" in out
    assert (
        "1 read known only by prefix (X_)" in out
        and "1 attribute with reads whose name comes from elsewhere (opaque)" in out
    )
    assert "[ok] 4 policy fields" in out


def test_a_file_passes_when_it_has_every_field_of_one_built_product(tmp_path, capsys) -> None:
    """계약 파일은 상품 단위입니다. 빌드한 상품 가운데 하나가 읽는 필드가 모두 있으면 통과합니다."""
    folder = tmp_path / "policies"
    _policies(folder, "tl", ISSUE_AGE=30, TL_ONLY=1)
    _policies(folder, "ul", ISSUE_AGE=30, UL_ONLY=1)
    fields = PolicyFields(
        {
            "TL": {"ISSUE_AGE": ("age",), "TL_ONLY": ("rate",)},
            "UL": {"ISSUE_AGE": ("age",), "UL_ONLY": ("rate",)},
        },
        defaults={"TL_ONLY": (NAN_DEFAULT,)},
    )

    assert _check(folder, "tl", fields).fitting == ("TL",)
    assert _check(folder, "ul", fields).fitting == ("UL",)
    gate.report_policy_fields(_files(folder), fields)
    assert (
        "[ok] 3 policy fields (2 products); 2 policy files have all fields of the product: tl.parquet → TL, ul.parquet → UL"
        in (capsys.readouterr().out)
    )

    _policies(folder, "ul", ISSUE_AGE=30)  # 모든 필드가 있는 상품이 없으면 가장 가까운 상품을 기준으로 적습니다
    [missing] = _check(folder, "ul", fields).missing
    assert (missing.product, missing.names) == ("TL", ("TL_ONLY",))
    gate.report_policy_fields(_files(folder), fields)
    assert (
        "[warning] 1 field is not in policy file ul.parquet (based on the closest product TL): TL_ONLY (read by: rate)"
        in (capsys.readouterr().err)
    )


def test_nothing_to_compare_is_quiet(tmp_path, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", **FULL)

    gate.report_policy_fields([], PolicyFields(FIELDS))
    gate.report_policy_fields(_files(folder), PolicyFields({}))

    assert capsys.readouterr() == ("", "")


def test_gate_warns_and_lets_run_launch(tmp_path, run_job, capsys) -> None:
    """계약 파일에 없는 필드는 경고만 합니다. 그 필드를 실제로 읽은 계약만 실패합니다."""
    folder = tmp_path / "policies"
    _policies(folder, "a", **{key: value for key, value in FULL.items() if key not in ("ISSUE_AGE", "SEX")})
    fields = {
        "reads": {"": {"ISSUE_AGE": ("age",), "SEX": ("S",), "BONUS_RATE": ("bonus",)}},
        "optional": ("BONUS_RATE",),
        "defaults": {"ISSUE_AGE": (NAN_DEFAULT,), "SEX": ("''",), "BONUS_RATE": ("0.0",)},
    }
    facts = BuildFacts(tmp_path / "main.py", {"POLICY_FIELDS": fields})
    job = run_job(policy_dir=str(folder))

    gate.gate(job, facts)
    captured = capsys.readouterr()
    assert "[warning] 1 field is not in policy file a.parquet: ISSUE_AGE (read by: age)" in captured.err
    assert "leaves a policy that actually reads the field as failed" in captured.err
    assert "[warning] 1 field is not in policy file a.parquet: SEX (default '', read by: S)" in captured.err
    assert "[failed]" not in captured.err and "[error]" not in captured.err

    _policies(folder, "a", **{key: value for key, value in FULL.items() if key != "BONUS_RATE"})
    gate.gate(job, facts)
    out = capsys.readouterr().out
    assert "[info] Optional fields (uju_spec.optional_policy_fields) not in policy file a.parquet: BONUS_RATE" in out
    assert "[ok] 2 policy fields are all in 1 policy file" in out


# =============================================================================
# `uju check`
# =============================================================================
def _uju_check(folder: Path, monkeypatch, capsys) -> tuple[str, str]:
    """`uju check` 의 계약 필드 점검이 stdout 과 stderr 에 적은 것입니다."""
    from uju.cli.check import closure
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"policy_dir": str(folder)})
    closure.report_policy_fields(closure.Closure.build(ModelAnalyzer(FieldModel), recorded=["out"]))
    captured = capsys.readouterr()
    return captured.out, captured.err


def test_check_passes_when_every_field_is_present(tmp_path, monkeypatch, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", **FULL)

    out, _err = _uju_check(folder, monkeypatch, capsys)

    assert "[ok] 4 policy fields are all in 1 policy file" in out
    assert "2 attributes have policy reads whose field name is not known statically" in out


def test_check_warns_on_a_missing_field(tmp_path, monkeypatch, capsys) -> None:
    """`uju check` 의 판정과 문구는 실행 전 점검과 같습니다."""
    folder = tmp_path / "policies"
    _policies(folder, "a", **{key: value for key, value in FULL.items() if key not in ("SEX", "TERM_YEARS")})

    _out, err = _uju_check(folder, monkeypatch, capsys)

    assert "[warning] 1 field is not in policy file a.parquet: TERM_YEARS (default 0, read by: term)" in err
    assert (
        "[warning] 1 field is not in policy file a.parquet: SEX (read by: shimmed); the reads go through a shim or an expression"
        in err
    )
    assert "[error]" not in err


def test_check_notes_a_declared_optional_field(tmp_path, monkeypatch, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", **{key: value for key, value in FULL.items() if key != "BONUS_RATE"})

    out, _err = _uju_check(folder, monkeypatch, capsys)

    assert "[info] Optional fields (uju_spec.optional_policy_fields) not in policy file a.parquet: BONUS_RATE" in out


def test_check_command_gates_a_small_package(tmp_path, monkeypatch, capsys) -> None:
    """작은 모델과 계약 파일로 `uju check` 전체를 실행합니다. 세 경우 모두 종료 코드 0 입니다."""
    from uju.cli import config_cmd
    from uju.cli.main import main

    package = tmp_path / "mymodel"
    package.mkdir()
    (package / "__init__.py").write_text(
        "from uju import Uju, ModelSpec\n\n\n"
        "class Model(Uju):\n"
        '    uju_spec = ModelSpec(optional_policy_fields=("BONUS_RATE",))\n\n'
        "    @property\n"
        "    def age(self) -> float:\n"
        '        return float(self.policy_field("ISSUE_AGE", default=float("nan")))\n\n'
        "    @property\n"
        "    def bonus(self) -> float:\n"
        '        return float(self.policy_field("BONUS_RATE", default=0.0))\n\n'
        "    def out(self, t: int) -> float:\n"
        "        return self.age + self.bonus + t\n",
        encoding="utf-8",
    )
    (package / "records.py").write_text("", encoding="utf-8")
    (package / "enums.py").write_text("", encoding="utf-8")
    folder = tmp_path / "policies"
    tables = tmp_path / "tables"
    tables.mkdir()
    # 실행 입력이 빠지면 `run_inputs` 점검이 실패하므로 모두 적습니다.
    (tmp_path / "uju.toml").write_text(
        "[run]\nvaluation_year = 2026\nvaluation_month = 1\nprojection_months = 12\n"
        f"table_dirs = ['{tables.as_posix()}']\npolicy_dir = '{folder.as_posix()}'\n\n"
        '[[run.vars]]\nname = "out"\ntime = 0\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(config_cmd, "check", lambda: 0)

    def run_check() -> tuple[int, str, str]:
        status = main(["-C", str(tmp_path), "check"])
        captured = capsys.readouterr()
        return status, captured.out, captured.err

    _policies(folder, "a", ISSUE_AGE=30, BONUS_RATE=0.01)
    status, out, _err = run_check()
    assert status == 0 and "[ok] 1 policy field is in 1 policy file" in out

    _policies(folder, "a", ISSUE_AGE=30)
    status, out, _err = run_check()
    assert (
        status == 0 and "[info] Optional fields (uju_spec.optional_policy_fields) not in policy file a.parquet" in out
    )

    _policies(folder, "a", age=30)
    status, _out, err = run_check()
    assert status == 0 and "[warning] 1 field is not in policy file a.parquet: ISSUE_AGE (read by: age)" in err
    assert "leaves a policy that actually reads the field as failed" in err

    assert main(["-C", str(tmp_path), "check", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    [item] = [item for item in document["items"] if item["name"] == "policy_fields" and item["status"] == "warning"]
    assert item["on_read"] == FAILS_WHEN_READ and item["missing_fields"] == {"ISSUE_AGE": ["age"]}
    assert item["defaults"] == {"ISSUE_AGE": [NAN_DEFAULT]}


def test_an_empty_policy_file_keeps_its_fields() -> None:
    frame = pd.DataFrame({"NAME": pd.Series([], dtype="string"), "V(1)": pd.Series([], dtype="float64")})
    policies = dataframe_to_structured_array(frame)
    assert len(policies) == 0
    assert policies.dtype.names == ("NAME", "V")


def test_array_columns_need_the_same_number_of_indices() -> None:
    with pytest.raises(ValueError, match=r"field V do not have the same number of indices: \['V\(1\)', 'V\(1,2\)'\]"):
        dataframe_to_structured_array(pd.DataFrame({"V(1)": [1.0], "V(1,2)": [2.0]}))
