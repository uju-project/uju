"""빌드 폴더에 파일을 씁니다. 내용이 같은 파일은 다시 쓰지 않습니다.

파이썬은 소스의 수정 시각이 바뀌면 바이트코드를 다시 만듭니다. 바뀌지 않은 파일의 수정 시각을 그대로 두면 다시 빌드한
폴더도 바뀐 모듈만 다시 컴파일합니다.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from uju import modelpackage


def write_text_if_changed(path: Path, content: str, label: str) -> None:
    """내용이 바뀌었을 때만 쓰고, 무엇을 했는지 한 줄 출력합니다. 줄 끝이 달라도 바뀐 것입니다."""
    encoded = content.encode("utf-8")
    previous = path.read_bytes() if path.exists() else None
    if previous == encoded:
        print(f"  {label} unchanged: {path}")
        return
    path.write_bytes(encoded)
    print(f"  {label} {'created' if previous is None else 'updated'}: {path}")


def copy_model_files(model_src: Path, output_dir: Path, package_name: str) -> modelpackage.Sources:
    """모델 패키지를 빌드 폴더에 복사하고 복사한 파일의 해시를 반환합니다. 사본이 원본과 다르면 중단합니다."""
    copy = output_dir / package_name
    if copy.is_dir():
        _remove_orphans(model_src, copy)
    shutil.copytree(
        model_src, copy, dirs_exist_ok=True, ignore=modelpackage.model_copy_ignore, copy_function=_copy_if_changed
    )
    sources = modelpackage.hash_sources(copy)
    if drift := modelpackage.diff_sources(modelpackage.hash_sources(model_src), sources):
        detail = "\n".join(f"  {line}" for line in drift[:20])
        raise RuntimeError(
            f"The copy of the model package in the build folder differs from the source: {copy}\n{detail}\n"
            "  → The source changed during the copy, or the old copy could not be deleted. Build again."
        )
    print(f"  Copied the model package: {copy}")
    return sources


def _copy_if_changed(source: str, target: str) -> None:
    before, after = Path(target), Path(source)
    if not before.is_file() or before.read_bytes() != after.read_bytes():
        shutil.copy2(source, target)


def _remove_orphans(model_src: Path, copy: Path) -> None:
    """사본에서 원본에 없는 파일과 폴더를 지웁니다.

    하위 패키지 `rates/` 를 모듈 `rates.py` 로 바꿨을 때 사본에 옛 폴더가 남으면, 파이썬은 모듈보다 패키지를 먼저
    임포트합니다.
    """
    for folder, subfolders, files in copy.walk():
        source = model_src / folder.relative_to(copy)
        skipped = modelpackage.model_copy_ignore(str(folder), [*subfolders, *files])
        for name in set(files) - skipped:
            if not (source / name).is_file():
                (folder / name).unlink()
        for name in set(subfolders) - skipped:
            if not (source / name).is_dir():
                shutil.rmtree(folder / name)
        subfolders[:] = [name for name in subfolders if name not in skipped and (source / name).is_dir()]
