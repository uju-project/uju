"""`build_frontend.py` 가 만든 zip 으로 ujuboard 와 ujucluster 의 `static/` 을 바꿉니다.

npm 이 없는 컴퓨터에서 화면만 바꿀 때 씁니다. 두 앱을 언제나 함께 바꿉니다.

    uv run python tools/repo/unpack_static.py                               # dist/static-boards.zip
    uv run python tools/repo/unpack_static.py --zip D:\\in\\static-boards.zip
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from static_zip import DEFAULT_ZIP, StaticZipError, replace_static, static_dirs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="zip 으로 두 앱의 static/ 을 바꿉니다.")
    parser.add_argument("--zip", type=Path, default=DEFAULT_ZIP, help="읽을 zip (기본: dist/static-boards.zip)")
    args = parser.parse_args(argv)
    targets = static_dirs()
    try:
        counts = replace_static(args.zip, targets)
    except StaticZipError as error:
        print(f"[오류] {error}", file=sys.stderr)
        return 1
    for app, count in counts.items():
        print(f"[완료] {targets[app]}: 파일 {count}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
