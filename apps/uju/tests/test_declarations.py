"""계약 필드의 선언(`X = policy_field(종류, …)`)이 손으로 쓴 프로퍼티와 같은지 봅니다.

IR 은 줄 번호만 달라야 하고, 파이썬 경로와 IR 해석기에서 값이 같아야 합니다.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju import Uju, exact_int, policy_field
from uju.ir import nodes as ir
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir


class Declared(Uju):
    age = policy_field(int, default=0, doc="Issue Age")
    premium = policy_field(float, doc="Premium")
    sex = policy_field(str, default="")
    load = policy_field(float, column="LOAD_PCT", default=0)
    flag = policy_field(bool, default=False)


class Written(Uju):
    @property
    def age(self) -> int:
        """Issue Age"""
        return exact_int(self.policy_field("age", default=0))

    @property
    def premium(self) -> float:
        """Premium"""
        return self.policy_field("premium", default=float("nan"))

    @property
    def sex(self) -> str:
        return self.policy_field("sex", default="")

    @property
    def load(self) -> float:
        return self.policy_field("LOAD_PCT", default=0)

    @property
    def flag(self) -> bool:
        return self.policy_field("flag", default=False) != 0


def _without_lines(node: object) -> object:
    """줄 번호를 0 으로 바꾼 노드입니다. 선언의 소스는 생성한 것이라 줄 번호가 손으로 쓴 것과 다릅니다."""
    if isinstance(node, ir.Node):
        changes = {f.name: _without_lines(getattr(node, f.name)) for f in dataclasses.fields(node)}
        changes["line"] = 0
        return dataclasses.replace(node, **changes)
    if isinstance(node, tuple):
        return tuple(_without_lines(item) for item in node)
    return node


@pytest.mark.parametrize("name", ["age", "premium", "sex", "load", "flag"])
def test_a_declaration_has_the_ir_of_the_written_property(name: str) -> None:
    declared = build_model_ir(Declared).groups[name].definitions[0]
    written = build_model_ir(Written).groups[name].definitions[0]
    assert declared.kind is ir.DefinitionKind.PROPERTY
    assert (declared.returns.shape, declared.returns.dtype) == (written.returns.shape, written.returns.dtype)
    assert _without_lines(declared.body) == _without_lines(written.body)


def test_the_declaration_keeps_its_doc_and_names_its_origin() -> None:
    getter = vars(Declared)["age"].func
    assert Declared.age.__doc__ == "Issue Age"
    assert "test_declarations.py:" in build_model_ir(Declared).groups["age"].definitions[0].path
    assert getter.__qualname__ == "Declared.age"


def _policies(tmp_path: Path, frame: pd.DataFrame) -> Path:
    path = tmp_path / "P.parquet"
    frame.to_parquet(path)
    return path


@pytest.mark.parametrize("model_cls", [Declared, Written])
def test_the_values_match_on_both_paths(model_cls: type, tmp_path: Path) -> None:
    path = _policies(
        tmp_path, pd.DataFrame({"age": [41], "premium": [100.5], "sex": ["m"], "LOAD_PCT": [0.25], "flag": [1]})
    )
    model = model_cls(policy_filepath=str(path))
    model.policy_id = 0
    evaluator = Evaluator(build_model_ir(model_cls), model)
    for name, expected in {"age": 41, "premium": 100.5, "sex": "M", "load": 0.25, "flag": True}.items():
        assert getattr(model, name) == expected
        assert evaluator.read(name) == expected


def test_a_missing_column_without_a_default_fails_the_read(tmp_path: Path) -> None:
    path = _policies(tmp_path, pd.DataFrame({"age": [41]}))
    model = Declared(policy_filepath=str(path))
    model.policy_id = 0
    with pytest.raises(KeyError, match="premium"):
        _ = model.premium
    assert model.load == 0


@pytest.mark.parametrize(
    ("kind", "default"),
    [
        (list, 0),
        (int, 0.5),
        (int, True),
        (float, "0"),
        (float, math.nan),
        (float, math.inf),
        (float, np.float64(0.5)),
        (str, 0),
        (bool, 1),
    ],
)
def test_a_wrong_kind_or_default_is_refused(kind: type, default: object) -> None:
    with pytest.raises(TypeError):
        policy_field(kind, default=default)
