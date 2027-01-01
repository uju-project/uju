"""`policy_field('X', default=0.0)` 의 기본값과 계약 파일의 컬럼이 같은 종류의 자료형인지 확인합니다.

분석기가 `default=` 리터럴의 종류를 모으고(`PolicyFieldReads.kinds`), 빌드가 `POLICY_FIELDS["kinds"]` 로 적습니다.
`uju check` 와 실행 전 점검이 그것을 컬럼의 자료형과 비교합니다. 수를 기대하는 필드가 문자 컬럼이면 `[warning]` 입니다.
문자 `"100.0"` 은 수로 바꿀 수 있어 계산에 문제가 없을 수 있기 때문입니다. 바꿀 수 없는 값이 있는 계약은 실행할 때 그
계약만 실패합니다(`test_run_failed_policies.py`).
"""

from __future__ import annotations

import ast
import textwrap

import pandas as pd
import pyarrow as pa

from uju import Uju
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.info import PolicyFieldReads, PolicyFields
from uju.analysis.policyreads import scan_policy_reads
from uju.cli import gate
from uju.run.preflight.policyfields import KindMismatch, kind_mismatches


def _kinds(source: str) -> dict[str, str]:
    return scan_policy_reads(ast.parse(textwrap.dedent(source)), set()).kinds


# =============================================================================
# `default=` 리터럴의 종류
# =============================================================================
def test_the_scanner_records_the_kind_of_the_default_literal() -> None:
    kinds = _kinds(
        """
        def x(self):
            a = self.policy_field("PREMIUM", default=0.0)
            b = self.policy_field("TERM", default=0)
            c = self.policy_field("SEX", default="")
            d = self.policy_field("RATE", default=float("nan"))
            e = self.policy_field("FLAG", default=True)          # 불리언은 종류가 아닙니다
            f = self.policy_field("NAME", default=self.DEFAULT)  # 리터럴이 아니면 모릅니다
            g = self.policy_field("MUST")                        # 기본값이 없으면 모릅니다
            return a
        """
    )

    assert kinds == {"PREMIUM": "number", "TERM": "number", "SEX": "text", "RATE": "number"}


def test_a_field_read_as_two_kinds_is_not_compared() -> None:
    kinds = _kinds(
        """
        def x(self):
            return self.policy_field("CODE", default=0) if self.FLAG else self.policy_field("CODE", default="")
        """
    )

    assert kinds == {}


class KindModel(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def sex(self) -> str:
        return self.policy_field("SEX", default="")

    @property
    def code_a(self) -> float:
        return self.policy_field("CODE", default=0.0)

    @property
    def code_b(self) -> str:
        return self.policy_field("CODE", default="")

    def out(self, t: int) -> float:
        return self.premium + len(self.sex) + self.code_a + len(self.code_b) + t


def test_the_analyzer_merges_kinds_across_the_closure_and_drops_conflicts() -> None:
    reads = ModelAnalyzer(KindModel).policy_field_reads(["out"])

    assert reads.kinds == {"PREMIUM": "number", "SEX": "text"}  # CODE 는 두 종류로 읽어 뺍니다
    merged = PolicyFieldReads.merge([reads, PolicyFieldReads({}, {}, (), {"PREMIUM": "text", "AGE": "number"})])
    assert merged.kinds == {"AGE": "number", "SEX": "text"}


# =============================================================================
# 실행 전 점검: 컬럼의 자료형과 기본값의 종류
# =============================================================================
FIELDS = PolicyFields(
    {"": {"PREMIUM": ("premium",), "SEX": ("sex",)}},
    kinds={"PREMIUM": "number", "SEX": "text"},
)


def _policies(folder, name: str, frame: pd.DataFrame) -> None:
    folder.mkdir(exist_ok=True)
    frame.to_parquet(folder / f"{name}.parquet", index=False)


def test_dtype_mismatches_name_the_field_the_dtype_and_the_kind() -> None:
    schema = pa.schema(
        [
            ("PREMIUM", pa.string()),
            ("SEX", pa.float64()),
            ("age", pa.int64()),
            ("FUND_SHARE(1)", pa.string()),
            ("FUND_SHARE(2)", pa.string()),
            ("WHEN", pa.date32()),  # 문자도 수도 아닌 자료형은 비교하지 않습니다
        ]
    )
    kinds = {
        "PREMIUM": "number",
        "SEX": "text",
        "AGE": "number",
        "FUND_SHARE(1)": "number",
        "WHEN": "text",
        "NOPE": "number",
    }

    assert list(kind_mismatches(schema, kinds)) == [
        KindMismatch("FUND_SHARE(1)", "string", "number"),
        KindMismatch("PREMIUM", "string", "number"),
        KindMismatch("SEX", "double", "text"),
    ]


def test_a_text_column_read_with_a_number_default_is_a_warning_not_a_gate(tmp_path, capsys) -> None:
    """`PREMIUM` 이 문자 컬럼. 이름 대조는 통과하고 `[warning]` 한 줄이 stderr 로 갑니다(종료 코드에 없음)."""
    folder = tmp_path / "policies"
    _policies(folder, "pol", pd.DataFrame({"PREMIUM": ["100.0", "1,000.0"], "SEX": ["M", "F"]}))
    gate.report_policy_fields([folder / "pol.parquet"], FIELDS)

    captured = capsys.readouterr()
    assert (
        "[warning] PREMIUM in policy file pol.parquet is a string (string) column, but the model reads it with a numeric default (read by: premium)"
        in captured.err
    )
    # 문자 값은 정의가 그대로 돌려줄 때에만 수가 됩니다. 그 전의 계산은 문자를 계산합니다.
    assert 'arithmetic on the value before that works on the text ("20" * 12 repeats it)' in captured.err
    assert "[ok] 2 policy fields are all in 1 policy file" in captured.out


def test_a_number_column_read_with_a_text_default_is_the_other_warning(tmp_path, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "pol", pd.DataFrame({"SEX": [1, 2]}))

    gate.report_policy_fields([folder / "pol.parquet"], PolicyFields({"": {"SEX": ("sex",)}}, kinds={"SEX": "text"}))

    assert (
        "[warning] SEX in policy file pol.parquet is a numeric (int64) column, but the model reads it with a string default"
        in capsys.readouterr().err
    )


def test_matching_dtypes_say_nothing(tmp_path, capsys) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "pol", pd.DataFrame({"PREMIUM": [100.0], "SEX": ["M"]}))

    gate.report_policy_fields([folder / "pol.parquet"], FIELDS)

    assert "[warning]" not in capsys.readouterr().err


# =============================================================================
# 빌드와 `uju check`
# =============================================================================
class SimpleKindModel(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    def out(self, t: int) -> float:
        return self.premium + t


def test_check_warns_and_still_passes(tmp_path, monkeypatch, capsys) -> None:
    from uju.cli.check import closure
    from uju.run import job as runjob

    folder = tmp_path / "policies"
    _policies(folder, "pol", pd.DataFrame({"PREMIUM": ["1,000.0"]}))
    monkeypatch.setattr(runjob, "root_job", lambda: {"policy_dir": str(folder)})

    closure.report_policy_fields(closure.Closure.build(ModelAnalyzer(SimpleKindModel), recorded=["out"]))

    assert "[warning] PREMIUM in policy file pol.parquet is a string (string) column" in capsys.readouterr().err
