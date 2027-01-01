"""ujuboard 와 ujucluster 의 화면을 빌드해 각 패키지의 `static/` 에 쓰고, 둘을 zip 하나로 묶습니다.

npm 이 있는 컴퓨터에서 실행합니다. `static/` 은 wheel 에 들어가고, zip 은 npm 이 없는 컴퓨터에서 화면만 바꿀 때 씁니다
(`unpack_static.py`).

두 앱은 공유 폴더 `web/board-ui` 를 함께 쓰므로 언제나 둘 다 빌드합니다. 개발 중에 한 앱만 빌드하려면
`npm run build --workspace apps/<app>/frontend` 를 실행합니다.

    uv run python tools/repo/build_frontend.py             # 빌드하고 dist/static-boards.zip 으로 묶기
    uv run python tools/repo/build_frontend.py --no-zip    # 빌드만
    uv run python tools/repo/build_frontend.py --install   # package-lock.json 도 갱신
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from repofiles import ROOT
from static_zip import DEFAULT_ZIP, StaticZipError, static_dirs, write_zip


def npm(*args: str) -> None:
    """저장소 루트에서 npm 을 실행합니다. 두 앱과 공유 폴더는 루트 `package.json` 의 workspaces 입니다."""
    command = shutil.which("npm")  # Windows 의 npm 은 npm.cmd 라서 전체 경로로 실행합니다.
    if command is None:
        raise StaticZipError("npm 이 없습니다. Node.js 를 설치하세요")
    print(f"$ npm {' '.join(args)}", flush=True)
    if (code := subprocess.run([command, *args], cwd=ROOT, check=False).returncode) != 0:
        raise StaticZipError(f"npm {' '.join(args)} 가 실패했습니다 (종료 코드 {code})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="두 앱의 화면을 빌드하고 zip 하나로 묶습니다.")
    parser.add_argument("--install", action="store_true", help="npm ci 대신 npm install 을 실행합니다")
    parser.add_argument("--zip", type=Path, default=DEFAULT_ZIP, help="쓸 zip (기본: dist/static-boards.zip)")
    parser.add_argument("--no-zip", action="store_true", help="zip 을 만들지 않습니다")
    args = parser.parse_args(argv)
    sources = static_dirs()
    try:
        npm("install" if args.install else "ci")
        for app in sources:
            npm("run", "build", "--workspace", f"apps/{app}/frontend")
    except StaticZipError as error:
        print(f"[오류] {error}", file=sys.stderr)
        return 1
    if not args.no_zip:
        count = write_zip(args.zip, sources)
        print(f"[완료] {args.zip}: 파일 {count}개, {args.zip.stat().st_size / 2**20:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
