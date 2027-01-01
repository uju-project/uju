"""실행 탭에서 고친 값을 이 PC 에 기억합니다.

계약 번호나 시나리오 번호를 고친 뒤 보드를 종료했다가 같은 작업 폴더에서 같은 모델 폴더를 다시 열면 고친 값으로
시작합니다. 무엇이 고친 값인지는 `runtime/runtab.py` 가 정합니다.

파일은 사용자 폴더(`settings.state_root`)의 `recent/` 에 있는 JSON 이고, 모델 폴더와 작업 폴더의 쌍마다 하나입니다. 한
모델을 상품마다 다른 작업 폴더에서 열기 때문입니다. 모델 폴더마다 하나면 다른 작업 폴더에서 고른 계약 파일이 이 작업
폴더의 `uju.toml` 보다 앞서고, 그 계약 파일의 상품은 이 보드에 없을 수 있습니다.

`uju.toml` 에는 쓰지 않습니다. 여러 사람과 `uju run` 이 함께 읽는 파일이기 때문입니다. 브라우저 저장소도 쓰지 않습니다.
보드를 시작할 때마다 포트가 달라 브라우저가 다른 저장소로 다룹니다.

읽거나 쓰지 못해도 예외를 발생시키지 않습니다. 보드는 `uju.toml` 의 값으로 시작합니다.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .. import settings as board_settings

#: 파일의 형식 번호입니다. 번호가 다른 파일은 읽지 않습니다.
FORMAT = 1


def folder_key(name: str, *folders: Path) -> str:
    """폴더들의 전체 경로를 구별하는 짧은 이름입니다. `name` 뒤에 경로의 해시를 붙입니다."""
    paths = "\0".join(os.path.normcase(folder.resolve()) for folder in folders)
    return f"{name}-{hashlib.sha256(paths.encode('utf-8')).hexdigest()[:12]}"


def path_for(model_dir: Path, work_dir: Path) -> Path:
    """모델 폴더와 작업 폴더의 쌍에 딸린 파일입니다."""
    return board_settings.state_root() / "recent" / f"{folder_key(model_dir.name, model_dir, work_dir)}.json"


def read(path: Path, package: str) -> dict[str, Any]:
    """기억한 값입니다. 파일을 읽을 수 없거나, 형식 번호나 모델 패키지가 다르면 비어 있습니다."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if (document["format"], document["package"]) == (FORMAT, package):
            return dict(document["changed"])
    except (OSError, ValueError, LookupError, TypeError):
        pass
    return {}


def write(path: Path, package: str, changed: Mapping[str, Any]) -> None:
    """값을 기억합니다. `changed` 가 비어 있으면 파일을 지웁니다."""
    if not changed:
        forget(path)
        return
    text = json.dumps({"format": FORMAT, "package": package, "changed": dict(changed)}, ensure_ascii=False, indent=2)
    # 쓰는 중에 종료돼도 쓰다 만 파일이 남지 않게, 임시 파일에 쓴 뒤 이름을 바꿉니다.
    staging = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        staging.write_text(text + "\n", encoding="utf-8")
        staging.replace(path)


def forget(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
