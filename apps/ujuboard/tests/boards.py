"""테스트가 여는 작은 모델과 작업 폴더입니다."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx2
import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient

from uju import config as uju_config
from ujuboard.runtime import recent, snapshot, viewfile
from ujuboard.runtime.board import BoardRuntime
from ujuboard.runtime.tables.edits import edits_folder
from ujuboard.server.app import create_app

#: 테스트 모델의 패키지 이름입니다. `conftest.py` 가 테스트마다 이 패키지를 메모리에서 내립니다.
PACKAGE = "boardmodel"

#: 표 `tbl` 을 읽는 모델입니다. `{a}` 를 바꾸면 `a` 의 소스가 달라집니다.
MODEL = """\
from uju import Uju

__version__ = "1.0"


class Model(Uju):
    @property
    def rate(self) -> float:
        return float(self.table_lookup("tbl", 2, "VAL"))

    def a(self, t: int) -> float:
        return {a}

    def b(self, t: int) -> float:
        return self.a(t) * self.rate
"""

#: 상품이 둘이고 축이 하나인 모델입니다. 계약 파일의 이름이 상품을 정합니다.
PRODUCT_MODEL = """\
from enum import StrEnum

from uju import ModelSpec, Uju, case, run_axis

__version__ = "1.0"

NUM_FUNDS = run_axis("NUM_FUNDS", 3)


class Product(StrEnum):
    TL = "TL"
    UL = "UL"


class Model(Uju):
    uju_spec = ModelSpec(products=Product, product_files={"TL_FILE": Product.TL, "UL_FILE": Product.UL})

    @property
    def width(self) -> float:
        return float(NUM_FUNDS)

    @case(Product.TL)
    def bonus(self, t: int) -> float:
        return self.width + 1.0

    @case(Product.UL)
    def bonus(self, t: int) -> float:
        return self.width * 100.0

    @case(Product.UL)
    def only_ul(self, t: int) -> float:
        return 2.0
"""


class Board(TestClient):
    """보드 하나에 요청을 보냅니다."""

    def model(self) -> dict[str, Any]:
        return self.get("/api/model").json()

    def compute(self, **inputs: Any) -> dict[str, Any]:
        """「계산」을 누릅니다. 보내지 않은 입력은 지금 값을 씁니다."""
        response = self.post("/api/model/compute", json=inputs)
        assert response.status_code == 200, response.json()
        return response.json()

    def value(self, name: str, **params: Any) -> dict[str, Any]:
        response = self.get(f"/api/variables/{name}/value", params=params)
        assert response.status_code == 200, response.json()
        return response.json()

    def table(self, name: str = "tbl") -> Table:
        return Table(self, name)


class Table:
    """보드에서 고치는 표 하나입니다."""

    def __init__(self, board: Board, name: str) -> None:
        self.board = board
        self.path = f"/api/tables/{name}"

    def entry(self) -> dict[str, Any]:
        """표 목록에서 이 표의 항목입니다."""
        name = self.path.rpartition("/")[2]
        (entry,) = (entry for entry in self.board.get("/api/tables").json()["tables"] if entry["name"] == name)
        return entry

    def page(self, **params: Any) -> dict[str, Any]:
        response = self.board.get(self.path, params=params)
        assert response.status_code == 200, response.json()
        return response.json()

    def values(self) -> list[Any]:
        """화면에 보이는 첫 값 열입니다."""
        return [row["values"][0] for row in self.page()["rows"]]

    def edit(self, *edits: tuple[int, int, str]) -> httpx2.Response:
        """`(행, 열, 글자)` 들을 한 번에 고칩니다."""
        body = [{"row": row, "col": column, "value": value} for row, column, value in edits]
        return self.board.post(f"{self.path}/cells", json={"edits": body})

    def post(self, action: str, **params: Any) -> httpx2.Response:
        """`undo`, `redo`, `save`, `apply` 가운데 하나를 합니다."""
        return self.board.post(f"{self.path}/{action}", params=params)


class WorkFolder:
    """`uju.toml`, 모델 폴더 `model/`, 표 폴더 `tables/` 가 있는 작업 폴더입니다."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.model_dir = root / "model"
        self.model_file = self.model_dir / PACKAGE / "__init__.py"
        self.tables = root / "tables"

    # ---- 파일 -------------------------------------------------------------------------------------

    def write_model(self, source: str = MODEL, *, a: str = "1.0") -> None:
        self.model_file.parent.mkdir(parents=True, exist_ok=True)
        self.model_file.write_text(source.replace("{a}", a), encoding="utf-8", newline="\n")

    def write_config(self, text: str) -> None:
        """`uju.toml` 을 쓰고, 보드를 새로 시작한 것처럼 다시 읽습니다. 모델 폴더는 언제나 적습니다."""
        (self.root / "uju.toml").write_text(f'[model]\npath = "model"\n\n{text}', encoding="utf-8")
        uju_config.reload()

    def write_table(self, *values: float, folder: Path | None = None) -> Path:
        """표 `tbl` 을 씁니다. `values` 는 숫자 열 `VAL` 의 값 셋입니다."""
        path = (folder or self.tables) / "tbl.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        columns = {"KEY": [1, 2, 3], "VAL": values, "COUNT": [10, 20, 30], "NAME": ["a", "b", "c"]}
        pd.DataFrame(columns).set_index("KEY").to_parquet(path)
        return path

    def write_policies(self, name: str = "policies", **columns: list) -> Path:
        path = self.root / "policies" / f"{name}.parquet"
        path.parent.mkdir(exist_ok=True)
        pd.DataFrame(columns).to_parquet(path)
        return path

    def write_view(self, name: str = "case", **changes: Any) -> Path:
        """이 모델의 보기 파일을 씁니다. `changes` 는 `ViewFile` 의 필드입니다."""
        path = self.root / f"{name}{viewfile.SUFFIX}"
        path.write_text(viewfile.render(self.view(**changes)), encoding="utf-8")
        return path

    def view(self, **changes: Any) -> viewfile.ViewFile:
        model = snapshot.prepare(self.model_dir)
        fields = {"model": model.model_dir, "package": model.package, "digest": model.digest, "version": model.version}
        return viewfile.ViewFile(**{**fields, **changes})

    @property
    def memory(self) -> Path:
        """실행 탭에서 고친 값을 기억하는 파일입니다."""
        return recent.path_for(self.model_dir, self.root)

    @property
    def edits(self) -> Path:
        """고친 표 폴더입니다."""
        return edits_folder(self.model_dir)

    # ---- 보드 -------------------------------------------------------------------------------------

    def runtime(self, view: viewfile.ViewFile | None = None) -> BoardRuntime:
        """서버 없이 연 보드입니다."""
        return BoardRuntime(snapshot.prepare(self.model_dir), view=view, recent_path=self.memory, edits_dir=self.edits)

    def app(self, **options: Any) -> FastAPI:
        """`options` 는 `create_app` 의 인자입니다."""
        return create_app(snapshot.prepare(self.model_dir), **{"prewarm": False, **options})

    def open(self, **options: Any) -> Board:
        return Board(self.app(**options))
