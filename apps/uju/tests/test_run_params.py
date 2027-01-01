"""실행 매개변수(`self.run_param("이름", 기본값)` 과 `[run.params]`)를 확인합니다.

모델이 이름과 기본값을 적고, 실행이 값을 주면 그 값을, 주지 않으면 기본값을 씁니다. 빌드가 선언을 `PARAMS_DEFAULTS` 로
쓰고, 실행 입력의 `params` 를 그것과 비교합니다. 모르는 이름과 다른 자료형은 거절합니다. 값은 커널에 상수로 넣지
않습니다.
"""

from __future__ import annotations

import ast
import textwrap

import pytest

from uju import Uju, params
from uju.analysis.analyzer import ModelAnalyzer
from uju.cli import gate
from uju.run.manifest import Manifest, read_manifest
from uju.run.plan import plan_merge
from uju.run.slices import plan_shares


class _Shims:
    """Uju 밖 헬퍼 믹스인(심). 선언이 여기 있어도 분석기가 봅니다."""

    def fiscal_year_end(self) -> int:
        return self.run_param("YEAR_END_MONTH", 12)


class ParamModel(Uju, _Shims):
    @property
    def year_end(self) -> int:
        """같은 이름을 도우미에서도 같은 기본값으로 읽습니다."""
        return self.run_param("YEAR_END_MONTH", 12)

    @property
    def rate(self) -> float:
        return self.run_param("RATE", 0.5)

    @property
    def label(self) -> str:
        return self.run_param("LABEL", "BASE")

    @property
    def floor(self) -> int:
        return self.run_param("FLOOR", -1)

    def out(self, t: int) -> float:
        return float(self.year_end) * t + self.rate + float(self.floor)


# =============================================================================
# 값의 검사(`uju.params`)
# =============================================================================
def test_resolve_fills_defaults_and_takes_given_values() -> None:
    declared = {"YEAR_END_MONTH": 12, "RATE": 0.5, "LABEL": "BASE"}
    assert params.resolve_params(None, declared) == declared
    assert params.resolve_params({"YEAR_END_MONTH": 3}, declared) == {"YEAR_END_MONTH": 3, "RATE": 0.5, "LABEL": "BASE"}


def test_resolve_rejects_an_undeclared_name() -> None:
    with pytest.raises(ValueError, match="does not declare this run parameter.*YEAR_END_MONTH"):
        params.resolve_params({"NOPE": 1}, {"YEAR_END_MONTH": 12})


def test_the_default_decides_the_kind() -> None:
    """기본값이 자료형을 정합니다.

    정수로 선언한 이름에 실수를 주면 거절하고, 실수로 선언한 이름은 정수를 실수로 바꿉니다.
    """
    with pytest.raises(ValueError, match="takes integer values, but float"):
        params.resolve_params({"YEAR_END_MONTH": 12.0}, {"YEAR_END_MONTH": 12})
    with pytest.raises(ValueError, match="takes string values, but integer"):
        params.resolve_params({"LABEL": 1}, {"LABEL": "BASE"})
    resolved = params.resolve_params({"RATE": 1}, {"RATE": 0.5})
    assert resolved == {"RATE": 1.0} and isinstance(resolved["RATE"], float)


def test_booleans_are_not_values_nor_defaults() -> None:
    with pytest.raises(ValueError, match="one integer, float or string"):
        params.resolve_params({"FLAG": True}, {"FLAG": 0})
    with pytest.raises(ValueError, match="must be (one|an) integer, float or string"):
        params.validate_default("FLAG", True)
    with pytest.raises(ValueError, match="identifier"):
        params.validate_values({"not a name": 1})


# =============================================================================
# 선언은 소스에서 읽습니다
# =============================================================================
def _declarations(source: str) -> dict:
    return params.declarations_in(ast.parse(textwrap.dedent(source)), where="X")


def test_declarations_are_literal_name_and_default() -> None:
    found = _declarations(
        """
        def x(self):
            a = self.run_param("A", 12)
            b = self.run_param("B", 0.5)
            c = self.run_param("C", "TEXT")
            d = self.run_param("D", -1)
            return a + b + d
        """
    )
    assert found == {"A": 12, "B": 0.5, "C": "TEXT", "D": -1}


@pytest.mark.parametrize(
    "call",
    [
        "self.run_param(NAME, 12)",
        "self.run_param('A', default)",
        "self.run_param('A', 1 + 2)",
        "self.run_param('A')",
        "self.run_param('A', default=1)",
        "self.run_param('A', True)",
        "self.run_param('A', None)",
    ],
)
def test_a_non_literal_declaration_stops(call: str) -> None:
    with pytest.raises(ValueError, match=r"run_param .*\(X\)"):
        _declarations(f"def x(self):\n    return {call}\n")


def test_the_same_name_needs_the_same_default() -> None:
    with pytest.raises(ValueError, match="declared twice"):
        _declarations("def x(self):\n    return self.run_param('A', 1) + self.run_param('A', 2)\n")
    with pytest.raises(ValueError, match="declared twice"):
        _declarations("def x(self):\n    return self.run_param('A', 1) + self.run_param('A', 1.0)\n")
    into = {"A": 1}
    params.merge_declarations(into, {"A": 1, "B": 2}, where="Y")
    assert into == {"A": 1, "B": 2}


# =============================================================================
# `Uju.run_param`
# =============================================================================
def test_the_model_reads_the_default_or_the_given_value() -> None:
    model = ParamModel()
    assert model.year_end == 12 and model.rate == 0.5 and model.label == "BASE" and model.floor == -1
    assert model.fiscal_year_end() == 12

    given = ParamModel(run_params={"YEAR_END_MONTH": 3, "RATE": 1})
    assert given.year_end == 3 and given.fiscal_year_end() == 3
    assert given.rate == 1.0 and isinstance(given.rate, float)
    assert given.run_params == {"YEAR_END_MONTH": 3, "RATE": 1}


def test_a_wrong_kind_stops_at_the_read() -> None:
    model = ParamModel(run_params={"YEAR_END_MONTH": 12.5})
    with pytest.raises(ValueError, match="takes integer values, but float"):
        _ = model.year_end


def test_changing_the_values_recomputes_the_properties() -> None:
    """값을 바꾸면 모델의 캐시를 모두 지웁니다."""
    model = ParamModel()
    assert model.year_end == 12
    model.run_params = {"YEAR_END_MONTH": 6}
    assert model.year_end == 6
    model.run_params = {"YEAR_END_MONTH": 6}  # 같은 값은 아무것도 하지 않습니다
    assert model.year_end == 6
    with pytest.raises(ValueError, match="one integer, float or string"):
        model.run_params = {"YEAR_END_MONTH": True}


# =============================================================================
# 분석기와 빌드
# =============================================================================
def test_the_analyzer_collects_declarations_from_attributes_and_helpers() -> None:
    analyzer = ModelAnalyzer(ParamModel)
    assert analyzer.param_defaults == {"YEAR_END_MONTH": 12, "FLOOR": -1, "LABEL": "BASE", "RATE": 0.5}
    # 매개변수를 읽는 프로퍼티는 계약과 무관해 계약 루프 앞의 런 상수입니다.
    for name in ("year_end", "rate", "label", "floor"):
        assert not analyzer.attributes[name].is_policy_dependent


def test_conflicting_declarations_stop_the_analysis() -> None:
    class Conflict(Uju):
        @property
        def a(self) -> int:
            return self.run_param("K", 1)

        @property
        def b(self) -> int:
            return self.run_param("K", 2)

    with pytest.raises(ValueError, match="K is declared twice"):
        _ = ModelAnalyzer(Conflict).param_defaults


# =============================================================================
# 실행 전 점검: 빌드에 적힌 선언과 실행 입력을 비교합니다
# =============================================================================
def test_the_report_shows_the_values_of_this_run_and_the_declared_defaults(capsys) -> None:
    assert gate.report_params({"YEAR_END_MONTH": 3}, {"YEAR_END_MONTH": 12, "RATE": 0.5})
    assert "Run parameters RATE=0.5, YEAR_END_MONTH=3 (model declares RATE=0.5, YEAR_END_MONTH=12" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize(
    ("given", "message"),
    [({"NOPE": 1}, "does not declare"), ({"YEAR_END_MONTH": "12"}, "takes integer values, but string")],
)
def test_the_report_stops_an_unknown_name_and_a_wrong_kind(capsys, given, message) -> None:
    assert not gate.report_params(given, {"YEAR_END_MONTH": 12})
    err = capsys.readouterr().err
    assert "[error]" in err and message in err


def test_the_report_is_quiet_when_there_is_nothing_to_compare(capsys) -> None:
    assert gate.report_params({}, {})
    assert capsys.readouterr() == ("", "")


def test_check_reports_the_values_and_stops_a_bad_table(tmp_path, capsys) -> None:
    """`uju check` 는 모델의 선언과 `[run.params]` 를 비교해 `[ok]` 나 `[error]` 한 줄을 적습니다."""
    from uju import config as uju_config
    from uju.cli.check.closure import Closure, report_run_params

    path = tmp_path / "uju.toml"
    uju_config.set_config_path(path)
    prepared = Closure.build(ModelAnalyzer(ParamModel))
    path.write_text("[run.params]\nYEAR_END_MONTH = 3\n", encoding="utf-8")
    uju_config.reload()
    assert report_run_params(prepared) is True
    out = capsys.readouterr().out
    assert "[ok]" in out and "YEAR_END_MONTH=3" in out and "RATE=0.5" in out

    path.write_text("[run.params]\nNOPE = 1\n", encoding="utf-8")
    uju_config.reload()
    assert report_run_params(prepared) is False
    assert "does not declare" in capsys.readouterr().err

    path.write_text('[run.params]\nYEAR_END_MONTH = "12"\n', encoding="utf-8")
    uju_config.reload()
    assert report_run_params(prepared) is False
    assert "takes integer values, but string" in capsys.readouterr().err


# =============================================================================
# 샤드 기록
# =============================================================================
def _manifest(policies, values) -> Manifest:
    files = [("a", 10), ("b", 20)]
    return Manifest(
        num_scenarios=2,
        projection_months=12,
        run_ids=(1,),
        policies=policies,
        scenarios=(0, 2),
        files=plan_shares(files, policies),
        build_digest="0123456789abcdef",
        params=tuple(sorted(values.items())),
    )


def test_the_manifest_carries_the_values(tmp_path) -> None:
    _manifest((0, 30), {"YEAR_END_MONTH": 3, "RATE": 0.5, "LABEL": "BASE"}).write(tmp_path)
    assert read_manifest(tmp_path).params == (("LABEL", "BASE"), ("RATE", 0.5), ("YEAR_END_MONTH", 3))


def test_merge_refuses_pieces_with_different_values() -> None:
    same = [_manifest((0, 15), {"YEAR_END_MONTH": 3}), _manifest((15, 30), {"YEAR_END_MONTH": 3})]
    assert plan_merge(same).manifest.params == (("YEAR_END_MONTH", 3),)

    with pytest.raises(ValueError, match=r"run parameters \(params\)"):
        plan_merge([_manifest((0, 15), {"YEAR_END_MONTH": 3}), _manifest((15, 30), {"YEAR_END_MONTH": 12})])
