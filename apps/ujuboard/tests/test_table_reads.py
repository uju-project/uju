"""「이 변수의 표」는 소스에 이름이 적힌 표와, 계산하면서 읽은 표를 보입니다."""

from __future__ import annotations

import pandas as pd
from boards import Board, WorkFolder

from ujuboard.runtime.tables.reads import names_in_source

#: 표 이름이 계산 중에 정해지는 모델입니다.
_COMPUTED_NAMES = """\
from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return float(self.table_lookup("tbl", 2, "VAL"))

    @property
    def total(self) -> float:
        return float(self.table_lookup("O" + "THER", 1, "A")) + self.rate

    def step(self, t: int) -> float:
        return float(self.table_lookup("o" + "ther", 1, "A")) * t
"""


def _tables(board: Board, variable: str) -> list[dict]:
    return board.get(f"/api/variables/{variable}/tables").json()


def test_names_in_the_source_are_shown_before_a_compute(board: Board) -> None:
    assert _tables(board, "rate") == [{"name": "tbl", "in_code": True, "read": False}]
    board.compute()
    assert _tables(board, "rate") == [{"name": "tbl", "in_code": True, "read": True}]
    assert _tables(board, "b") == []
    assert board.get("/api/variables/none/tables").status_code == 404


def test_tables_named_while_computing_are_shown_after_it(work: WorkFolder) -> None:
    """변수가 부른 다른 변수가 읽은 표는 그 다른 변수의 표입니다."""
    work.write_model(_COMPUTED_NAMES)
    pd.DataFrame({"K": [1], "A": [7.0]}).set_index("K").to_parquet(work.tables / "other.parquet")
    board = work.open()
    assert _tables(board, "total") == []

    board.compute()

    assert _tables(board, "total") == [{"name": "other", "in_code": False, "read": True}]
    assert _tables(board, "step") == [{"name": "other", "in_code": False, "read": True}]
    assert _tables(board, "rate") == [{"name": "tbl", "in_code": True, "read": True}]


def test_names_are_found_in_string_constants() -> None:
    source = 'x = self.table_lookup("Tbl", 1) + self.table_lookup(\'other\', 2) + self.table_lookup("tbl", 3)'
    assert names_in_source(source, ["tbl", "other", "unused"]) == ["tbl", "other"]
