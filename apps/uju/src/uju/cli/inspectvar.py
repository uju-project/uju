"""`uju inspect var NAME` 입니다. 변수 하나의 정의, 의존, 계산 여부를 보여 줍니다.

`--json` 문서를 먼저 만들고, 사람이 읽는 출력은 그 문서에서 만듭니다. 의존 간선은 `uju index` 와 같은 함수로 구합니다.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from collections.abc import Callable, Mapping
from typing import Any

from uju import config, modelload, nameorigin
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.info import AttributeInfo
from uju.analysis.varinfo import dependency_edges, docstring
from uju.build import vars as build_vars
from uju.definitions import DefinitionKind
from uju.graphs import reachable
from uju.spec import resolve_product

from . import output as cli_output
from . import target

#: 사람이 읽는 출력에 적는 이름입니다. `--json` 문서에는 키를 그대로 적습니다.
RETURN_LABELS = {"ndarray": "array"}
DIRECTION_LABELS = {"none": "time-independent"}

#: 계산 여부의 상태입니다.
COMPUTED = "computed"
NOT_COMPUTED = "not_computed"
UNKNOWN = "unknown"

#: 프레임워크가 쓰는 이름의 종류입니다. 앞에서부터 찾습니다.
FRAMEWORK_NAMES: tuple[tuple[str, Callable[[], frozenset[str]]], ...] = (
    ("method of Uju", nameorigin.framework_method_names),
    ("uju function", nameorigin.framework_function_names),
    ("public uju name", nameorigin.framework_public_names),
)


def inspect_var(args: argparse.Namespace) -> int:
    """변수 하나를 조회합니다. 모델의 변수가 아닌 이름이면 종료 코드가 1 입니다."""
    package_dir = target.resolve_package_dir(None, "inspect")
    _module, model_cls = modelload.load_model(package_dir.name, root=package_dir.parent)
    name = args.subject
    product = args.product or next(iter(config.get_settings().build_products), None)
    analyzer = ModelAnalyzer(model_cls, product=resolve_product(model_cls, product) if product else None)
    every_product = analyzer.for_product(None)
    if name not in every_product.attributes:
        _report_unknown_name(name, every_product, model_cls)
        return 1

    document: dict[str, Any] = {
        "target": "var",
        "product": product,
        "outputs": [],
        "name": name,
        "definition": None,
        "products": _definitions_by_product(every_product, name),
        "depends_on": None,
        "used_by": None,
        "closure": None,
        "computed": {"status": NOT_COMPUTED, "reason": "the chosen product has no definition"},
    }
    if info := analyzer.attributes.get(name):
        document |= {
            "definition": _definition(info),
            **_dependencies(analyzer, name),
            **_computed(analyzer, name, args),
        }
    if args.json:
        cli_output.emit_json(document)
    else:
        _print(document)
    return 0


def _report_unknown_name(name: str, analyzer: ModelAnalyzer, model_cls: type) -> None:
    """모델의 변수가 아닌 이름입니다. 프레임워크의 이름이면 그렇게 알리고, 아니면 비슷한 이름을 제안합니다."""
    if kind := next((kind for kind, names in FRAMEWORK_NAMES if name in names()), None):
        cli_output.fail(f"'{name}' is a framework name, not a model variable ({kind})", name=name, kind=kind)
        print(
            "  → A model cannot define a framework name again. This target answers about model variables.",
            file=sys.stderr,
        )
        return
    cli_output.fail(f"'{name}' is not a variable of model '{model_cls.__name__}'", name=name)
    if close := difflib.get_close_matches(name, sorted(analyzer.attributes)):
        print(f"  → Did you mean: {', '.join(close)}", file=sys.stderr)


# =============================================================================
# 문서
# =============================================================================
def _definition(info: AttributeInfo) -> dict[str, object]:
    summary, *_rest = docstring(info.full_code).splitlines() or [""]
    return_kind = info.return_kind.name.lower()
    return {
        "module": info.module,
        "class_name": info.class_name,
        "line": info.start_line,
        "kind": info.kind.value,
        "return_kind": return_kind,
        "record": getattr(info.return_type, "__name__", None) if return_kind == "record" else None,
        "time_direction": info.time_direction.name.lower(),
        "policy_dependent": info.is_policy_dependent,
        "scenario_dependent": info.is_scenario_dependent,
        "description": summary or None,
    }


def _definitions_by_product(analyzer: ModelAnalyzer, name: str) -> list[dict[str, object]]:
    """상품마다 쓰는 정의입니다. `default` 는 상품을 지정하지 않은 정의를 쓴다는 뜻입니다."""
    rows: list[dict[str, object]] = []
    for product in analyzer.products:
        info = analyzer.for_product(product).attributes.get(name)
        rows.append(
            {
                "product": str(getattr(product, "name", product)),
                "module": info.module if info else None,
                "line": info.start_line if info else None,
                "default": info is not None and info.products is None,
            }
        )
    return rows


def _dependencies(analyzer: ModelAnalyzer, name: str) -> dict[str, object]:
    edges = dependency_edges(analyzer)
    # 간접 의존은 강한 의존과 약한 의존을 함께 따라갑니다.
    every = {key: edges.strong[key] | edges.weak[key] for key in analyzer.attributes}
    every_user = {key: edges.strong_users[key] | edges.weak_users[key] for key in analyzer.attributes}
    return {
        "depends_on": {"strong": sorted(edges.strong[name]), "weak": sorted(edges.weak[name])},
        "used_by": {"strong": sorted(edges.strong_users[name]), "weak": sorted(edges.weak_users[name])},
        "closure": {"depends_on": len(reachable(every, name)), "used_by": len(reachable(every_user, name))},
    }


def _computed(analyzer: ModelAnalyzer, name: str, args: argparse.Namespace) -> dict[str, object]:
    """기록 변수를 계산할 때 이 변수도 계산하는지 알아봅니다. 기록 변수를 읽지 못하면 그 이유만 적습니다."""
    outputs: list[str] = []
    try:
        variables = build_vars.configured_vars(args.vars, required=False)
        outputs = [spec.label for spec in variables]
        if not variables:
            status = UNKNOWN
            reason = "There are no recorded variables; choose them with [[run.vars]] in uju.toml or --vars to see this"
        elif name in analyzer.computation_order(build_vars.record_names(variables)):
            status, reason = COMPUTED, "computed for the current recorded variables"
        else:
            status, reason = NOT_COMPUTED, "not computed for the current recorded variables"
    except (ValueError, KeyError) as error:
        status, reason = UNKNOWN, f"Could not resolve the recorded variables: {error}"
    return {"outputs": outputs, "computed": {"status": status, "reason": reason}}


# =============================================================================
# 사람이 읽는 출력
# =============================================================================
def _print(document: Mapping[str, Any]) -> None:
    print(f"[{document['product'] or 'no product'}] {document['name']}")
    definition = document["definition"]
    if definition is None:
        print(f"  Defined   none: {document['computed']['reason']}.")
        _print_products(document["products"])
        return
    print(f"  Defined   {definition['module']}:{definition['line']}  {definition['class_name']}")
    print(f"  Traits    {', '.join(_traits(definition))}")
    if definition["description"]:
        print(f"  Summary   {definition['description']}")
    _print_products(document["products"])
    print()
    closure = document["closure"]
    _print_edges("Depends on (what it reads)", document["depends_on"], closure["depends_on"])
    _print_edges("Used by (who reads it)", document["used_by"], closure["used_by"])
    print(f"\n  Computed  {document['computed']['reason']}")
    if document["outputs"]:
        print(f"    recorded variables: {', '.join(document['outputs'])}")


def _traits(definition: Mapping[str, Any]) -> list[str]:
    kind, record, returned = definition["kind"], definition["record"], definition["return_kind"]
    traits = [kind.replace("_", " "), f"Record {record}" if record else RETURN_LABELS.get(returned, returned)]
    if kind == DefinitionKind.TIME_METHOD.value:
        direction = definition["time_direction"]
        traits.append(DIRECTION_LABELS.get(direction, direction))
    if definition["policy_dependent"]:
        traits.append("policy-dependent")
    if definition["scenario_dependent"]:
        traits.append("scenario-dependent")
    return traits


def _print_products(products: list[dict[str, Any]]) -> None:
    if not products:
        print("\n  Definitions per product: no products")
        return
    print("\n  Definitions per product:")
    width = max(len(row["product"]) for row in products)
    for row in products:
        place = "no definition" if row["module"] is None else f"{row['module']}:{row['line']}"
        print(f"    {row['product']:<{width}}  {place}{'  (definition without a product)' if row['default'] else ''}")


def _print_edges(title: str, edges: Mapping[str, list[str]], transitive: int) -> None:
    print(f"  {title}: {len(edges['strong'])} strong, {len(edges['weak'])} weak; {transitive} transitive")
    for strength, names in edges.items():
        if names:
            print(f"    {strength}: {', '.join(names)}")
