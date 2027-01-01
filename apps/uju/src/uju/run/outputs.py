"""산출물 폴더 안의 파일입니다. 산출물 파일의 이름과 기록에 적힌 산출물의 목록을 정합니다."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from .manifest import MANIFEST_FILENAME, Manifest

BY_POLICY = "by_policy"

#: 계약 파일 하나에서 나오는 산출물의 종류입니다. `by_policy` 는 계약마다 한 행이고 나머지 둘은 계약을 더한 값입니다.
PARTS = (BY_POLICY, "by_scenario", "by_month")


def output_path(folder: Path, run_id: int, stem: str, part: str) -> Path:
    return folder / str(run_id) / f"{stem}.{part}.parquet"


def output_stems(manifest: Manifest) -> tuple[str, ...]:
    """이 기록의 실행이 산출물을 쓴 계약 파일들입니다."""
    if manifest.patch:
        return tuple(stem for stem, _rows in manifest.policy_rows)
    return tuple(share.stem for share in manifest.files if not share.empty)


def declared_outputs(manifest: Manifest) -> list[tuple[int, str, str]]:
    """이 기록의 실행이 쓴 산출물의 (run_id, 계약 파일, 종류)입니다."""
    return [(run_id, stem, part) for run_id in manifest.run_ids for stem in output_stems(manifest) for part in PARTS]


def stale_outputs(folder: Path, manifest: Manifest) -> list[Path]:
    """산출물 폴더에 있지만 기록에 없는 parquet 들입니다.

    계약 파일의 이름이나 `run_ids` 를 바꾸어 같은 폴더에 다시 실행하면 이전 산출물이 남습니다. 지우지 않고 알리기만
    합니다. `parts/` 와 `retry/` 의 산출물은 한 단계 더 아래에 있어 들어가지 않습니다.
    """
    declared = {output_path(folder, run_id, stem, part) for run_id, stem, part in declared_outputs(manifest)}
    return [path for path in sorted(folder.glob("*/*.parquet")) if path not in declared]


def clear_owned(folder: Path, owned: Callable[[Path], bool], label: str) -> None:
    """이전 실행이 만든 폴더를 지웁니다. `owned` 가 거짓인 항목이 하나라도 있으면 지우지 않고 `ValueError` 입니다."""
    if not folder.exists():
        return
    for child in folder.iterdir():
        if not owned(child):
            raise ValueError(
                f"{label} has an entry this command did not create: {child}\n  → Delete or move it and run again."
            )
    shutil.rmtree(folder)


def expand_inputs(paths: Iterable[Path]) -> list[Path]:
    """합칠 폴더들에서 샤드 폴더를 찾습니다.

    기록이 없는 폴더는 그 아래에서 기록이 있는 폴더들을 찾아 바꿉니다. `uju run --jobs --keep-parts` 가 남긴 `parts/` 를
    통째로 줄 수 있습니다. 아무것도 찾지 못한 폴더는 그대로 두어 :func:`uju.run.manifest.read_manifest` 가 오류를 내게
    합니다.
    """
    found: list[Path] = []
    for path in paths:
        found += sorted(_shard_folders(path), key=_numeric_order) or [path]
    return found


def _shard_folders(folder: Path) -> Iterator[Path]:
    """기록이 있는 폴더들입니다.

    기록을 찾은 폴더의 아래는 보지 않습니다. 거기 있는 샤드는 이미 그 폴더에 합쳐졌습니다.
    """
    if (folder / MANIFEST_FILENAME).is_file():
        yield folder
    elif folder.is_dir():
        for child in folder.iterdir():
            yield from _shard_folders(child)


def _numeric_order(path: Path) -> list[tuple[int, int | str]]:
    """`parts/10` 이 `parts/2` 뒤에 오게 하는 정렬 키입니다."""
    return [(0, int(part)) if part.isdigit() else (1, part) for part in path.parts]
