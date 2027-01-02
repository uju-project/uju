"""라우트마다 응답의 상태 코드와 JSON 을 저장해 둔 파일과 비교합니다. 화면은 응답의 이름과 모양에 의존합니다."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, NamedTuple

from boards import Board, WorkFolder
from snapshotfile import assert_snapshot

from ujuboard.runtime.recent import folder_key

SNAPSHOT = Path(__file__).parent / "snapshots" / "api.json"

_RECORDS = '''\
"""모델의 Record 입니다."""

from uju import Record


class CashFlow(Record):
    premium: float
    claims: float
'''

#: 상품 둘, 표를 읽는 스칼라, 시계열, Record, 배열이 있는 모델입니다.
_MODEL = '''\
"""API 스냅샷의 모델입니다."""

from enum import StrEnum
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, case, return_value

from .records import CashFlow

__version__ = "1.0"


class Product(StrEnum):
    TL = "TL"
    UL = "UL"


class Model(Uju):
    uju_spec = ModelSpec(products=Product)

    @property
    def rate(self) -> float:
        """연 이율입니다."""
        return self.table_lookup("tbl", 1, "VAL") * 0.04

    def cash_flow(self, t: int) -> CashFlow:
        flow = return_value(CashFlow)
        flow.premium = 100.0
        flow.claims = 10.0 * t
        return flow

    @case(Product.TL)
    def bonus(self, t: int) -> float:
        return 1.0

    @case(Product.UL)
    def bonus(self, t: int) -> float:
        return 2.0

    def reserve(self, t: int) -> float:
        """책임준비금입니다."""
        if t == self.projection_months - 1:
            return 0.0
        flow = self.cash_flow(t)
        return (flow.claims - flow.premium + self.bonus(t) + self.reserve(t + 1)) / (1.0 + self.rate)

    def per_fund(self, t: int) -> Annotated[Array[float], Shape(2)]:
        funds = return_value()
        funds[0] = float(t)
        funds[1] = self.reserve(t)
        return funds
'''

_CONFIG = """\
[run]
valuation_year = 2026
valuation_month = 1
projection_months = 3
table_dirs = ["tables"]

[build]
products = ["TL", "UL"]

[[run.vars]]
name = "per_fund"
"""


class _Request(NamedTuple):
    name: str
    method: str
    path: str
    body: Any = None


#: 이 순서로 보냅니다. 앞 요청이 바꾼 서버의 상태도 다음 응답에 보입니다.
_REQUESTS = (
    _Request("me", "GET", "/me"),
    _Request("model", "GET", "/model"),
    _Request("graph", "GET", "/graph"),
    _Request("variables", "GET", "/variables"),
    _Request("dependencies", "GET", "/variables/reserve/dependencies"),
    _Request("source", "GET", "/variables/cash_flow/source"),
    _Request("variable_tables", "GET", "/variables/rate/tables"),
    _Request("missing_variable", "GET", "/variables/none/source"),
    _Request("value_before_compute", "GET", "/variables/reserve/value"),
    _Request("compute", "POST", "/model/compute", {}),
    _Request("fields", "GET", "/variables/cash_flow/fields"),
    _Request("value_scalar", "GET", "/variables/rate/value"),
    _Request("value_series", "GET", "/variables/reserve/value"),
    _Request("value_record", "GET", "/variables/cash_flow/value?field=claims"),
    _Request("value_array", "GET", "/variables/per_fund/value?dim=all"),
    _Request("table_cells", "POST", "/tables/tbl/cells", {"edits": [{"row": 0, "col": 0, "value": "1.5"}]}),
    _Request("table_save", "POST", "/tables/tbl/save"),
    _Request("tables", "GET", "/tables"),
    _Request("table", "GET", "/tables/tbl"),
    _Request("wrong_input", "POST", "/model/compute", {"policy_id": -1}),
    _Request("inputs", "POST", "/inputs", {"valuation_year": 2027, "projection_months": 2}),
    _Request("view_file", "GET", "/view-file?variable=reserve"),
    _Request("inputs_reset", "POST", "/inputs/reset"),
)


def _responses(board: Board, root: Path) -> dict[str, object]:
    """요청 이름마다의 상태 코드와 응답입니다."""
    documents = {}
    for name, method, path, body in _REQUESTS:
        response = board.request(method, f"/api{path}", json=body)
        documents[name] = {"status": response.status_code, "body": _portable(response.json(), root)}
    return documents


def _portable(value: Any, root: Path) -> Any:
    """실행할 때마다 다른 값을 바꿉니다. 작업 폴더는 `<ROOT>`, 고친 표 폴더의 이름은 `<MODEL>`, 계산 번호는 1 입니다.

    그래프의 좌표는 정수로 반올림합니다. 여러 번 되풀이해 계산하는 값이라 운영체제의 수학 라이브러리에 따라 소수점 아래가 다릅니다.
    """
    if isinstance(value, dict):
        if "degree" in value:
            value = {**value, "x": round(value["x"]), "y": round(value["y"])}
        return {key: 1 if key == "computed_id" and item else _portable(item, root) for key, item in value.items()}
    if isinstance(value, list):
        return [_portable(item, root) for item in value]
    if not isinstance(value, str):
        return value
    # Windows 의 경로는 `\` 로 나뉘고, 보기 파일(TOML)에는 `\\` 로 적힙니다.
    text = (
        value.replace("\\\\", "\\").replace(str(root), "<ROOT>").replace(folder_key("model", root / "model"), "<MODEL>")
    )
    return re.sub(r"<ROOT>[^\s\"']*", lambda path: path[0].replace("\\", "/"), text)


def test_the_responses_match_the_snapshot(work: WorkFolder, monkeypatch) -> None:
    monkeypatch.setattr("ujuboard.server.api.model.__version__", "1.0")
    work.write_model(_MODEL)
    work.model_file.with_name("records.py").write_text(_RECORDS, encoding="utf-8", newline="\n")
    work.write_config(_CONFIG)
    responses = _responses(work.open(), work.root)
    assert_snapshot(SNAPSHOT, json.dumps(responses, ensure_ascii=False, indent=2) + "\n")
