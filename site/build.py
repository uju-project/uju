"""홈페이지를 빌드합니다. 영어는 `build/` 에, 한국어는 `build/ko/` 에 씁니다.

    python site/build.py
    python site/build.py --repo-url https://git.example.com/uju.git --site-url https://intranet.example.com/uju/

인터넷에 연결되지 않은 네트워크에서 사본을 서비스할 때는 두 주소를 바꿉니다. `--repo-url` 은 `git clone` 명령에 적힌
저장소 주소이고, `--site-url` 은 정규 링크와 사이트맵에 적힌 사이트 주소입니다. 빌드한 파일에서 바꾸므로 원본은
그대로입니다.

Zensical 을 `uvx` 로 실행하므로 설치할 것은 uv 뿐입니다.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

#: 버전을 고정합니다. 같은 원본이 언제나 같은 사이트가 됩니다.
ZENSICAL = "zensical@0.1.6"
#: 설정 파일과 빌드 옵션입니다. 영어가 `build/` 를 비우고 만든 뒤에 한국어가 그 안의 `ko/` 에 씁니다.
LANGUAGES = (("zensical.toml", "--clean"), ("zensical.ko.toml",))

#: 원본에 적힌 공개 저장소와 공개 사이트의 주소입니다. 한국어 사이트는 `ko/` 아래입니다.
PUBLIC_REPO_URL = "https://github.com/uju-project/uju"
PUBLIC_SITE_URL = "https://uju-project.github.io/uju/"
#: 주소가 적힌 파일입니다. 페이지, 검색 색인, 사이트맵입니다.
FILES_WITH_ADDRESSES = {".html", ".json", ".xml"}

SITE = Path(__file__).resolve().parent
BUILD = SITE / "build"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the uju website into site/build.")
    parser.add_argument("--repo-url", help=f"Repository address to show. Default: {PUBLIC_REPO_URL}.")
    parser.add_argument("--site-url", help=f"Site address, ending with '/'. Default: {PUBLIC_SITE_URL}.")
    args = parser.parse_args(argv)
    if args.site_url and not args.site_url.endswith("/"):
        parser.error("--site-url must end with '/', for example https://intranet.example.com/uju/")
    if shutil.which("uvx") is None:
        print("[failed] uvx was not found; install uv (https://docs.astral.sh/uv/)", file=sys.stderr)
        return 1

    for config, *options in LANGUAGES:
        command = ["uvx", ZENSICAL, "build", *options, "--config-file", config]
        code = subprocess.run(command, cwd=SITE, check=False).returncode
        if code:
            print(f"[failed] {' '.join(command)} ended with exit code {code}", file=sys.stderr)
            return 1

    addresses = {PUBLIC_REPO_URL: args.repo_url, PUBLIC_SITE_URL: args.site_url}
    if replacements := {old: new for old, new in addresses.items() if new}:
        print(f"[ok] Addresses replaced in {replace_addresses(BUILD, replacements)} files")
    print(f"[done] Built {BUILD}")
    return 0


def replace_addresses(folder: Path, replacements: Mapping[str, str]) -> int:
    """빌드한 파일에 적힌 주소를 바꾸고, 바뀐 파일의 수를 반환합니다."""
    changed = 0
    for path in folder.rglob("*"):
        if path.suffix in FILES_WITH_ADDRESSES and path.is_file():
            before = after = path.read_text(encoding="utf-8")
            for old, new in replacements.items():
                after = after.replace(old, new)
            if after != before:
                path.write_text(after, encoding="utf-8")
                changed += 1
    return changed


if __name__ == "__main__":
    sys.exit(main())
