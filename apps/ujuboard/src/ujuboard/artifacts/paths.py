"""모델 사본 폴더의 파일 경로입니다. 다른 모듈은 폴더와 파일의 이름을 직접 적지 않습니다.

`index/` 는 uju 의 색인이고 `board/` 는 보드가 정한 그래프의 좌표입니다. 상품마다 있는 파일의 이름은 상품으로
시작합니다.
"""

from __future__ import annotations

from pathlib import Path

from uju.build.layout import BOARD_DIRNAME, INDEX_DIRNAME, INDEX_MANIFEST_FILENAME


def manifest(folder: Path) -> Path:
    return folder / INDEX_DIRNAME / INDEX_MANIFEST_FILENAME


def graph(folder: Path, product: str | None) -> Path:
    return folder / INDEX_DIRNAME / _of_product(product, "graph.jsonl")


def definitions(folder: Path, product: str | None) -> Path:
    return folder / INDEX_DIRNAME / _of_product(product, "variables.jsonl")


def records(folder: Path) -> Path:
    return folder / INDEX_DIRNAME / "records.jsonl"


def enums(folder: Path) -> Path:
    return folder / INDEX_DIRNAME / "enums.jsonl"


def positions(folder: Path, product: str | None) -> Path:
    return folder / BOARD_DIRNAME / _of_product(product, "positions.jsonl")


def _of_product(product: str | None, filename: str) -> str:
    return f"{product}.{filename}" if product else filename
