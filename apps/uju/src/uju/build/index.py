"""빌드 폴더의 색인(`index/`)을 씁니다. 보드가 읽고, 실행은 읽지 않습니다.

- `build.json`: 패키지 이름, 상품 목록, uju 버전입니다. 읽는 쪽은 상품의 이름을 여기서 얻고 파일 이름을 나누어 알아내지
  않습니다.
- `<상품>.graph.jsonl`: 정의마다 한 행입니다. 타입, 시간 방향, 의존을 적습니다. 좌표는 보드가 따로 씁니다.
- `<상품>.variables.jsonl`: 정의마다 한 행입니다. 소스와 프레임워크 사용을 적습니다. 커서 그래프와 나눴습니다.
- `records.jsonl`, `enums.jsonl`: 모델의 표준 파일 `records.py` 와 `enums.py` 가 정의한 클래스입니다.

상품이 없는 모델의 파일 이름에는 `<상품>.` 을 붙이지 않습니다. 값이 `False` 이거나 빈 목록인 항목은 적지 않습니다.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import textwrap
from collections.abc import Sequence
from enum import IntEnum
from inspect import Signature
from pathlib import Path
from typing import Any

import numpy as np

from uju import __version__ as UJU_VERSION
from uju import modelpackage
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.info import AttributeInfo, ReturnKind
from uju.analysis.varinfo import dependency_edges, docstring
from uju.definitions import DefinitionKind
from uju.schema import Record, parse_annotated_type
from uju.timeaxis import Direction

from . import layout
from .files import write_text_if_changed

#: JSONL 의 한 행입니다.
Row = dict[str, Any]


def write_index(
    output_dir: Path, package_name: str, analyzers: Sequence[ModelAnalyzer], stems: Sequence[str | None]
) -> None:
    """`index/` 를 쓰고 이번에 쓰지 않은 상품의 파일을 지웁니다.

    `stems` 는 `analyzers` 와 같은 순서의 상품 이름입니다.
    """
    index_dir = output_dir / layout.INDEX_DIRNAME
    index_dir.mkdir(parents=True, exist_ok=True)

    records = _module_classes(f"{package_name}.{modelpackage.RECORD_MODULE}", Record)
    enums = _module_classes(f"{package_name}.{modelpackage.ENUM_MODULE}", IntEnum)
    contents = {
        f"{modelpackage.RECORD_MODULE}.jsonl": to_jsonl(_record_rows(records)),
        f"{modelpackage.ENUM_MODULE}.jsonl": to_jsonl(_enum_rows(enums)),
    }
    for analyzer, stem in zip(analyzers, stems, strict=True):
        prefix = f"{stem}." if stem else ""
        contents[f"{prefix}variables.jsonl"] = to_jsonl(variable_rows(analyzer))
        contents[f"{prefix}graph.jsonl"] = to_jsonl(graph_rows(analyzer))
    manifest = {
        "package": package_name,
        "products": [stem for stem in stems if stem],
        "uju_version": UJU_VERSION,
    }
    contents[layout.INDEX_MANIFEST_FILENAME] = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    for filename, content in contents.items():
        write_text_if_changed(index_dir / filename, content, "Index")
    for path in sorted(index_dir.glob("*.jsonl")):
        if path.name not in contents:
            path.unlink()
            print(f"  Removed an index of the last build: {path.name}")
    _remove_board_coordinates(output_dir / layout.BOARD_DIRNAME)


def _remove_board_coordinates(board_dir: Path) -> None:
    """보드가 이전 그래프로 계산한 좌표를 지웁니다. 남겨 두면 보드가 없어진 정의를 그립니다."""
    coordinates = list(board_dir.glob("*.graph.jsonl"))
    if not coordinates:
        return
    for path in coordinates:
        path.unlink()
    if not any(board_dir.iterdir()):
        board_dir.rmdir()
    print(f"  Removed old board coordinates: {len(coordinates)} (the board makes coordinates again in its own copy)")


def to_jsonl(rows: Sequence[Row]) -> str:
    return "".join(json.dumps(_compact(row), ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows)


def _compact(value: Any) -> Any:
    """`False` 와 빈 목록인 항목을 뺍니다. 0 과 빈 문자열은 값이므로 남깁니다."""
    if isinstance(value, dict):
        return {key: _compact(item) for key, item in value.items() if item is not False and item != []}
    if isinstance(value, list):
        return [_compact(item) for item in value]
    return value


# =============================================================================
# 정의
# =============================================================================
def graph_rows(analyzer: ModelAnalyzer) -> list[Row]:
    """`<상품>.graph.jsonl` 의 행입니다."""
    edges = dependency_edges(analyzer)
    rows: list[Row] = []
    for name, info in sorted(analyzer.attributes.items()):
        links = {
            "strong_depends_on": sorted(edges.strong[name]),
            "weak_depends_on": sorted(edges.weak[name]),
            "strong_used_by": sorted(edges.strong_users[name]),
            "weak_used_by": sorted(edges.weak_users[name]),
        }
        row: Row = {
            "name": name,
            "time_dependent": info.kind is DefinitionKind.TIME_METHOD,
            **_return_type(info),
            "scenario_dependent": info.is_scenario_dependent,
            "module": info.module,
            "start_line": info.start_line,
            **links,
            "degree": sum(map(len, links.values())),
        }
        if info.time_direction is not Direction.NONE:
            row["time_direction"] = info.time_direction.name.lower()
        if description := docstring(info.full_code):
            row["description"] = description
        rows.append(row)
    return rows


def variable_rows(analyzer: ModelAnalyzer) -> list[Row]:
    """`<상품>.variables.jsonl` 의 행입니다. 그래프의 행에 있는 항목은 다시 적지 않습니다."""
    return [
        {
            "name": name,
            "class_name": info.class_name,
            "uju_method_calls": sorted(info.uju_method_calls),
            "uju_property_reads": sorted(info.uju_property_reads),
            "uses_policy": "policy" in info.state_reads,
            "uses_policy_id": "policy_id" in info.state_reads,
            "uses_policy_file": "policy_file_stem" in info.state_reads,
            "uses_scenario_id": "scenario_id" in info.state_reads,
            "uses_run_id": "run_id" in info.state_reads,
            "uses_global_table_name": "global_table_name" in info.state_reads,
            "source": textwrap.dedent(info.full_code).rstrip(),
        }
        for name, info in sorted(analyzer.attributes.items())
    ]


def _return_type(info: AttributeInfo) -> Row:
    """반환 타입입니다. 레코드의 필드는 `records.jsonl` 에 있으므로 이름만 적습니다."""
    if info.return_kind is ReturnKind.RECORD:
        return {"data_kind": "record", "record": info.return_type.__name__}
    if info.return_type in (None, Signature.empty):
        return {"data_kind": info.return_kind.name.lower(), "dtype": ""}
    shape, dtype = parse_annotated_type(info.return_type)
    return _data_type(dtype, shape)


def _data_type(dtype: np.dtype, shape: tuple[int, ...]) -> Row:
    if dtype.fields is not None:
        return {"data_kind": "record", "dtype": str(dtype)}
    if shape:
        return {"data_kind": "array", "dtype": str(dtype), "shape": list(shape)}
    return {"data_kind": "scalar", "dtype": str(dtype)}


# =============================================================================
# 레코드와 열거형
# =============================================================================
def _module_classes(module_name: str, base: type) -> dict[str, type]:
    """모듈이 공개하는 `base` 의 서브클래스를 이름순으로 반환합니다. 모듈 파일이 없으면 비어 있습니다."""
    if importlib.util.find_spec(module_name) is None:
        return {}
    public = vars(importlib.import_module(module_name)).items()
    return {
        name: value
        for name, value in sorted(public)
        if not name.startswith("_") and isinstance(value, type) and issubclass(value, base) and value is not base
    }


def _record_rows(records: dict[str, type[Record]]) -> list[Row]:
    return [
        {
            "name": name,
            "module": record.__module__,
            "fields": [
                {"name": field, **_data_type(np.dtype(dtype), tuple(shape))}
                for field, (dtype, shape) in record._field_info.items()
            ],
        }
        for name, record in records.items()
    ]


def _enum_rows(enums: dict[str, type[IntEnum]]) -> list[Row]:
    return [
        {
            "name": name,
            "module": enum.__module__,
            "members": [{"name": member.name, "value": int(member.value)} for member in enum],
        }
        for name, enum in enums.items()
    ]
