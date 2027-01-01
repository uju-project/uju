"""`uju_spec` 에 모델에 없는 이름을 적으면 분석을 중단합니다."""

from __future__ import annotations

import pytest

from uju import ModelSpec
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.findings import GateError
from uju.core import Uju


class SoundModel(Uju):
    uju_spec = ModelSpec(carry_across_policies=("rate",), optional_policy_fields=("BONUS",))

    @property
    def rate(self) -> float:
        return self.policy_field("BONUS", default=0.0)

    def cash(self, t: int) -> float:
        return self.rate * float(t)


class UnknownCarryModel(Uju):
    uju_spec = ModelSpec(carry_across_policies=("NOPE",))

    @property
    def rate(self) -> float:
        return 0.03

    def cash(self, t: int) -> float:
        return self.rate * float(t)


class UnknownOptionalFieldModel(Uju):
    uju_spec = ModelSpec(optional_policy_fields=("NOPE",))

    @property
    def rate(self) -> float:
        return self.policy_field("BONUS", default=0.0)

    def cash(self, t: int) -> float:
        return self.rate * float(t)


class OpaqueReadModel(Uju):
    """필드 이름을 실행 중에 만드므로 `NOPE` 를 읽는지 알 수 없습니다."""

    uju_spec = ModelSpec(optional_policy_fields=("NOPE",))

    @property
    def name(self) -> str:
        return "BONUS"

    @property
    def rate(self) -> float:
        return float(self.policy[self.name])

    def cash(self, t: int) -> float:
        return self.rate * float(t)


@pytest.mark.parametrize("model_cls", [SoundModel, OpaqueReadModel])
def test_names_that_are_or_may_be_in_the_model_pass(model_cls) -> None:
    ModelAnalyzer(model_cls)


@pytest.mark.parametrize(
    ("model_cls", "field"),
    [(UnknownCarryModel, "carry_across_policies"), (UnknownOptionalFieldModel, "optional_policy_fields")],
)
def test_an_unknown_name_stops_the_analyzer(model_cls, field) -> None:
    with pytest.raises(GateError, match=f"uju_spec.{field} is not in the model: NOPE") as caught:
        ModelAnalyzer(model_cls)

    assert caught.value.check == "spec_names"
    assert [found.fields for found in caught.value.findings] == [{"spec_field": field, "spec_name": "NOPE"}]


CARRY_TYPO_PACKAGE = '''"""`carry_across_policies` 에 없는 이름을 적은 모델입니다."""
from uju import ModelSpec, Uju


class Model(Uju):
    uju_spec = ModelSpec(carry_across_policies=("NOPE",))

    @property
    def rate(self) -> float:
        return 0.03

    def cash(self, t: int) -> float:
        return self.rate * float(t)
'''


def test_check_reports_the_name_and_exits_one(load_package, capsys) -> None:
    from uju.cli import output as cli_output
    from uju.cli.check.model import check_model

    module, model_cls = load_package("specnametypo", CARRY_TYPO_PACKAGE)

    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)
    captured = capsys.readouterr()

    assert status == 1
    assert "[error] A name in uju_spec.carry_across_policies is not in the model: NOPE" in captured.err
    [item] = [item for item in report.items if item["status"] == "error"]
    assert item["name"] == "spec_names"
    assert item["spec_field"] == "carry_across_policies"
    assert item["spec_name"] == "NOPE"
