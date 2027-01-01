"""커널에서 계산할 수 없어 호스트가 계산하는 식과 정의를 찾습니다."""

from __future__ import annotations

from ..ir import nodes as ir
from ..ir.infer import TypeInference
from ..lanes import LaneWidth

#: 문자를 만들거나 C 에 대응하는 것이 없는 함수입니다.
_HOST_FUNCTIONS = frozenset(
    {
        "uju.text_at",
        "uju.num_to_text",
        "uju.text_array",
        "uju.text_to_num",
        "uju.text_left",
        "uju.text_mid",
        "uju.text_length",
        "uju.text_right",
        "calendar.monthrange",
    }
)
#: 값이 문자인 실행 스칼라입니다.
_TEXT_RUN_SCALARS = frozenset({"policy_file_stem"})
#: 커널이 직접 읽는 입력입니다. 시나리오마다 다른 표의 값을 읽습니다.
_KERNEL_INPUTS = frozenset({"grid_cell"})


def without_messages(body: tuple[ir.Node, ...]) -> list[ir.Node]:
    """본문의 노드에서 `raise` 의 메시지를 뺀 것입니다. C 는 실패한 곳의 번호만 남기므로 메시지를 계산하지 않습니다."""
    messages = {
        id(part)
        for node in ir.walk(body)
        if isinstance(node, ir.Fail) and node.message is not None
        for part in ir.walk(node.message)
    }
    return [node for node in ir.walk(body) if id(node) not in messages]


def makes_text(node: ir.Node, inference: TypeInference) -> bool:
    """문자를 만들거나 C 에 대응하는 것이 없는 식인지입니다."""
    match node:
        case ir.Call():
            return node.function in _HOST_FUNCTIONS
        case ir.RunScalar(name=name):
            return name in _TEXT_RUN_SCALARS
        case ir.Text():
            return True
        case ir.Binary():
            return inference.type_of(node).kind == "str"
        case ir.FunctionCall(function=function, args=args):
            inside = TypeInference(function, arguments=map(inference.type_of, args))
            return any(makes_text(part, inside) for part in without_messages(function.body))
    return False


def needs_host(node: ir.Node, inference: TypeInference) -> bool:
    """레인 정의에 있으면 호스트가 값을 계산해 넘겨야 하는 식인지입니다.

    인자가 모두 상수인 입력 읽기는 여기에 들지 않습니다. 계약마다 값이 하나이므로 호스트가 미리 읽어 둡니다.
    """
    if isinstance(node, ir.InputRead):
        return node.method not in _KERNEL_INPUTS and not constant_arguments(node)
    return makes_text(node, inference)


def host_reason(definition: ir.Definition, inference: TypeInference) -> str | None:
    """시나리오와 무관한 정의를 호스트가 계산해야 하는 이유입니다. 커널이 계산할 수 있으면 `None` 입니다."""
    for node in without_messages(definition.body):
        if isinstance(node, ir.InputRead):
            return "input"
        if isinstance(node, ir.Try):
            return "try"
        if makes_text(node, inference):
            return "text"
    if inference.returns.kind == "str":
        return "str"
    return "scenarios" if spans_scenarios(definition) else None


def spans_scenarios(definition: ir.Definition) -> bool:
    """정의가 시나리오 축 전체를 다루는지입니다. 반환값에 시나리오 축이 있거나 본문이 시나리오 수를 읽으면 참입니다.

    커널의 레인은 자기 시나리오만 계산합니다. 시나리오 축 전체를 담는 정의는 준비 프로그램이 계약마다 한 번 계산하고
    커널은 그 값을 읽기만 합니다.
    """
    if any(isinstance(node, ir.Global) and isinstance(node.value, LaneWidth) for node in ir.walk(definition.body)):
        return True
    returns = definition.returns
    if returns is None:
        return False
    shapes = [shape for _, shape in returns.record_cls._field_info.values()] if returns.is_record else [returns.shape]
    return any(isinstance(size, LaneWidth) for shape in shapes for size in shape)


def constant_arguments(read: ir.InputRead) -> bool:
    """입력 읽기의 인자가 모두 상수인지입니다."""
    return all(_is_constant(value) for value in _arguments(read))


def named_arguments(read: ir.InputRead) -> bool:
    """첫 인자만 계약마다 다르고 나머지는 상수인지입니다. 첫 인자는 필드의 이름입니다."""
    constant = [_is_constant(value) for value in _arguments(read)]
    return bool(read.args) and not constant[0] and all(constant[1:])


def _arguments(read: ir.InputRead) -> list[ir.Node]:
    return [*read.args, *(value for _, value in read.keywords)]


def _is_constant(value: ir.Node) -> bool:
    """상수, 모듈 상수, 그 둘의 연산과 `float(…)`, 상수만 든 f-string 입니다."""
    for part in ir.walk(value):
        match part:
            case ir.Call(function="builtins.float"):
                pass
            case ir.Const() | ir.Global() | ir.Unary() | ir.Binary() | ir.Text() | ir.Pack():
                pass
            case _:
                return False
    return True
