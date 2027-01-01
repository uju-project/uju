"""표 화면은 보이는 행만 받고, 조건과 정렬은 서버가 합니다."""

from __future__ import annotations

import json

import pandas as pd
import pytest
from boards import Board, WorkFolder

from ujuboard.runtime.tables.cells import cell


def test_a_page_has_the_kinds_and_the_changed_cells(work: WorkFolder, board: Board) -> None:
    table = board.table()
    table.edit((2, 0, "1,234.5"), (0, 1, "11"), (1, 2, "z"))
    table.post("save")
    table.edit((1, 1, "21"))

    page = table.page(offset=1, limit=5)

    assert page["keys"] == ["KEY"]
    assert page["columns"] == [
        {"name": "VAL", "kind": "number"},
        {"name": "COUNT", "kind": "integer"},
        {"name": "NAME", "kind": "text"},
    ]
    assert page["rows"] == [
        {"row": 1, "keys": [2], "values": [2.0, 21, "z"]},
        {"row": 2, "keys": [3], "values": [1234.5, 30, "c"]},
    ]
    assert (page["offset"], page["total"], page["total_all"]) == (1, 3, 3)
    assert (page["edited_cells"], page["edited_total"]) == ([[1, 2], [2, 0]], 3)
    assert (page["unsaved_cells"], page["unsaved_total"]) == ([[1, 1]], 1)
    assert (page["edited"], page["unsaved"], page["stale"]) == (True, True, False)
    assert (page["can_undo"], page["can_redo"]) == (True, False)


def _shown(board: Board, sort: str | None = None, offset: int = 0, **filters: str) -> list[tuple[int, float]]:
    """보이는 행의 `(원본의 행 번호, 첫 값)` 입니다."""
    page = board.table().page(offset=offset, filter=json.dumps(filters), **({"sort": sort} if sort else {}))
    return [(row["row"], row["values"][0]) for row in page["rows"]]


@pytest.fixture
def shuffled(work: WorkFolder) -> Board:
    """값이 3, 1, 2 순서인 표를 읽는 보드입니다."""
    work.write_table(3.0, 1.0, 2.0)
    return work.open()


@pytest.mark.parametrize(
    ("sort", "rows"),
    [
        ("v0", [(1, 1.0), (2, 2.0), (0, 3.0)]),
        ("-v0", [(0, 3.0), (2, 2.0), (1, 1.0)]),
        ("-k0", [(2, 2.0), (1, 1.0), (0, 3.0)]),
        ("-v2", [(2, 2.0), (1, 1.0), (0, 3.0)]),
    ],
)
def test_sorted_rows_keep_their_numbers(shuffled: Board, sort, rows) -> None:
    assert _shown(shuffled, sort) == rows


@pytest.mark.parametrize(
    ("filters", "rows"),
    [
        ({"v0": ">=2"}, [0, 2]),
        ({"v0": "1..2"}, [1, 2]),
        ({"v0": "..1"}, [1]),
        ({"v0": "!=3"}, [1, 2]),
        ({"v0": "2"}, [2]),
        ({"k0": ">1", "v2": "C"}, [2]),
        ({"v2": "=b"}, [1]),
        ({"v2": "  "}, [0, 1, 2]),
    ],
)
def test_filtered_rows_keep_their_numbers(shuffled: Board, filters, rows) -> None:
    assert [row for row, _value in _shown(shuffled, **filters)] == rows


def test_a_page_is_cut_after_the_filter_and_the_sort(shuffled: Board) -> None:
    assert _shown(shuffled, "v0", offset=1, v0=">=2") == [(0, 3.0)]
    page = shuffled.table().page(filter='{"v0": ">=2"}', limit=1)
    assert (len(page["rows"]), page["total"], page["total_all"]) == (1, 2, 3)


def test_an_edited_row_stays_until_the_filter_changes(shuffled: Board) -> None:
    assert _shown(shuffled, v0="<=2") == [(1, 1.0), (2, 2.0)]
    shuffled.table().edit((2, 0, "9"))
    assert _shown(shuffled, v0="<=2") == [(1, 1.0), (2, 9.0)]
    assert _shown(shuffled, v0="<=2 ") == [(1, 1.0)]


@pytest.mark.parametrize("params", [{"filter": '{"v0": "abc"}'}, {"filter": "[1]"}, {"sort": "v9"}, {"sort": "x"}])
def test_a_wrong_filter_or_sort_is_refused(board: Board, params) -> None:
    assert board.get("/api/tables/tbl", params=params).status_code == 400


def test_large_integers_and_blank_cells_are_shown_as_they_are(work: WorkFolder, board: Board) -> None:
    """실수로 바꾸면 2의 53제곱보다 큰 정수는 값이 달라집니다."""
    frame = pd.DataFrame({"ID": [2**53 + 1, 7], "RATE": [float("nan"), 0.5], "NOTE": [None, "x"]})
    frame.to_parquet(work.tables / "ids.parquet")
    page = board.table("ids").page()
    assert page["keys"] == []
    assert [row["values"] for row in page["rows"]] == [[2**53 + 1, None, None], [7, 0.5, "x"]]


def test_columns_of_every_kind_are_compared_with_the_original(work: WorkFolder, board: Board) -> None:
    """빈칸이 있는 정수 열, 목록이 있는 열, 범주 열이 있어도 고친 값을 찾습니다."""
    frame = pd.DataFrame(
        {
            "COUNT": pd.array([1, None, None], dtype="Int64"),
            "PARTS": [[1, 2], [3], None],
            "GROUP": pd.Categorical(["a", "b", None]),
        }
    )
    frame.to_parquet(work.tables / "mixed.parquet")
    table = board.table("mixed")
    table.edit((1, 0, "5"))
    table.post("save")
    assert table.page()["edited_cells"] == [[1, 0]]


@pytest.mark.parametrize(("value", "shown"), [(float("nan"), None), (float("inf"), "inf"), (pd.NA, None), (True, True)])
def test_values_json_does_not_have_are_replaced(value, shown) -> None:
    assert cell(value) is shown or cell(value) == shown
