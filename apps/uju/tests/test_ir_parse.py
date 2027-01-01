"""모델 문법입니다. 문법은 `uju.ir.parse` 의 docstring 에 있습니다.

문법에 있는 코드는 IR 노드가 됩니다. 문법에 없는 코드는 본문을 실행하지 않고, 위치와 바르게 쓰는 법을 적어 거절합니다.
"""

from __future__ import annotations

import ast

import pytest

from uju import Uju
from uju.ir import nodes as ir
from uju.ir import parse
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir

TABLE = {"a": 1.0}


class Reads(Uju):
    @property
    def p(self) -> float:
        return self.a(3) + self.q

    @property
    def q(self) -> float:
        return 1.0

    def a(self, t: int) -> float:
        return 0.5 * t

    def b(self, t: int) -> float:
        nxt = t + 1
        return (
            self.a(t)
            + self.a(t - 1)
            + self.a(int(t + 2))
            + self.a(max(t - 12, 0))
            + self.a(nxt)
            + self.a(0)
            + self.a(self.q)
            + self.p
        )


def _reads(definition: ir.Definition) -> list[tuple[str, ir.IndexForm, int | None]]:
    return [(node.name, node.form, node.offset) for node in ir.walk(definition.body) if isinstance(node, ir.ModelRead)]


def test_model_reads_carry_their_index_form() -> None:
    view = build_model_ir(Reads).view()
    form = ir.IndexForm
    assert _reads(view.definitions["b"]) == [
        ("a", form.T, 0),
        ("a", form.SHIFT, -1),
        ("a", form.SHIFT, 2),
        ("a", form.T_EXPR, None),
        ("a", form.T_EXPR, None),
        ("a", form.FIXED, None),
        ("a", form.FIXED, None),
        ("q", form.NONE, None),
        ("p", form.NONE, None),
    ]
    assert _reads(view.definitions["p"]) == [("a", form.FIXED, None), ("q", form.NONE, None)]
    assert view.definitions["b"].locals == frozenset({"t", "nxt"})


class Outside(Uju):
    """모델 문법에 없는 코드입니다."""

    def lambda_form(self, t: int) -> float:
        return min(t, lambda: 1)

    def comprehension(self, t: int) -> float:
        return sum([i for i in range(t)])

    def identity(self, t: int) -> bool:
        return t is None

    def global_dict(self, t: int) -> float:
        return TABLE["a"]

    def shift_assign(self, t: int) -> int:
        x = 1
        x <<= t
        return x

    def broad_except(self, t: int) -> float:
        try:
            return 1.0 / t
        except Exception:
            return 0.0

    def loop_over_list(self, t: int) -> float:
        total = 0.0
        for value in (1.0, 2.0):
            total += value
        return total

    def loop_over_self(self, t: int) -> float:
        for self in range(t):  # noqa: PLR1704
            pass
        return 0.0

    def pass_self(self, t: int) -> float:
        return abs(self)

    def import_form(self, t: int) -> float:
        import os

        return float(len(os.sep))

    def unknown_self(self, t: int) -> float:
        return self.nothing_here


@pytest.mark.parametrize(
    ("name", "form"),
    [
        ("lambda_form", "lambda"),
        ("comprehension", "form of sum"),
        ("identity", "comparison Is"),
        ("global_dict", "module global dict"),
        ("shift_assign", "augmented assignment LShift"),
        ("broad_except", "exception that cannot be caught Exception"),
        ("loop_over_list", "iteration over something other than range"),
        ("loop_over_self", "assignment to self"),
        ("pass_self", "passing self"),
        ("import_form", "import inside a definition"),
        ("unknown_self", "self.nothing_here"),
    ],
)
def test_forms_outside_the_grammar_are_rejected_with_a_location(name: str, form: str) -> None:
    definition = build_model_ir(Outside).view().definitions[name]
    rejection = definition.rejections[0]
    assert rejection.form.startswith(form), rejection.describe()
    assert rejection.path.endswith("test_ir_parse.py")
    assert rejection.line > definition.start_line
    assert rejection.hint


def test_a_rejected_definition_is_not_interpreted() -> None:
    evaluator = Evaluator(build_model_ir(Outside), Outside(projection_months=3))
    with pytest.raises(ValueError, match="form outside the spec"):
        evaluator.read_at("lambda_form", 0)


def test_the_grammar_is_documented_in_the_parser() -> None:
    for heading in ("정의", "문장", "식"):
        assert f"\n{heading}\n" in parse.__doc__


def test_module_functions_finds_every_function_definition(tmp_path) -> None:
    """함수를 찾을 때 식의 안쪽은 보지 않습니다. 그래도 `ast.walk` 로 찾은 것과 같아야 합니다."""
    source = tmp_path / "model.py"
    source.write_text(
        "import functools\n"
        "def top(x):\n"
        "    def inner(y):\n"
        "        return y\n"
        "    return inner(x)\n"
        "class Model:\n"
        "    @property\n"
        "    @functools.cache\n"
        "    def a(self):\n"
        "        return [lambda: 1 for _ in range(2)]\n"
        "    if True:\n"
        "        def b(self, t):\n"
        "            return t\n"
        "    else:\n"
        "        def c(self, t):\n"
        "            return t\n"
        "    try:\n"
        "        pass\n"
        "    except ValueError:\n"
        "        def d(self):\n"
        "            return 0\n"
        "    finally:\n"
        "        def e(self):\n"
        "            return 0\n"
        "    match 1:\n"
        "        case 1:\n"
        "            def f(self):\n"
        "                return 0\n"
        "    with open(__file__) as handle:\n"
        "        for _ in ():\n"
        "            while False:\n"
        "                def g(self):\n"
        "                    return 0\n"
        "    async def h(self):\n"
        "        return 0\n",
        encoding="utf-8",
    )
    found = parse._module_functions(str(source), source.stat().st_mtime)
    tree = ast.parse(source.read_text(encoding="utf-8"))
    walked = {
        min([node.lineno, *(d.lineno for d in node.decorator_list)]): node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }
    assert {line: node.name for line, node in found.items()} == walked
    assert sorted(walked.values()) == ["a", "b", "c", "d", "e", "f", "g", "inner", "top"]
