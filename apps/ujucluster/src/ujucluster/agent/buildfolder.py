r"""작업의 빌드를 두는 폴더 `<산출물 폴더>\build` 와 그 폴더를 만든 작업의 표시입니다.

`plan` 은 이 폴더에 빌드를 복사하고, 노드들이 그 빌드를 읽습니다. 복사하다 실패한 `plan`(디스크 부족, 취소, 노드 끊김)은
폴더를 남깁니다. 원인을 고친 뒤 같은 작업의 `plan` 을 다시 실행하면 남은 폴더를 그대로 이어서 써야 합니다. 그러나 같은
산출물 폴더로 제출한 다른 작업이 만든 폴더라면, 그 작업이 아직 복사하고 있거나 실행 태스크가 빌드를 읽는 중일 수
있습니다. 그래서 복사하기 전에 작업 번호를 적어 두고 자기 폴더만 이어서 씁니다.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from uju.build.cache import STAGING_NAME

#: 폴더의 이름입니다.
DIRNAME = "build"

#: 폴더를 만든 작업의 번호를 적는 파일입니다.
OWNER_FILENAME = "ujucluster-job.txt"


class BuildFolder:
    """작업 `job_id` 가 `out_dir` 에 만드는 빌드 폴더입니다."""

    def __init__(self, out_dir: Path, job_id: int) -> None:
        self.path = out_dir / DIRNAME
        self._owner = self.path / OWNER_FILENAME
        self._job_id = str(job_id)

    def is_usable(self) -> bool:
        """이 작업이 써도 되는 폴더인지 확인합니다. 없는 폴더, 빈 폴더, 이 작업이 만든 폴더입니다."""
        if not self.path.is_dir():
            return True
        try:
            return self._owner.read_text(encoding="utf-8").strip() == self._job_id
        except (OSError, UnicodeDecodeError):
            return not any(self.path.iterdir())

    def claim(self, *, force: bool) -> bool:
        """폴더에 이 작업의 번호를 적습니다.

        다른 작업이 먼저 적었으면 `force` 일 때만 덮어쓰고, 아니면 거짓을 반환합니다.
        """
        self.path.mkdir(parents=True, exist_ok=True)
        try:
            with self._owner.open("w" if force else "x", encoding="utf-8") as file:
                file.write(f"{self._job_id}\n")
        except FileExistsError:
            return self.is_usable()
        return True

    def remove_staging(self) -> None:
        """이 작업의 지난 `plan` 이 복사하다 남긴 임시 폴더를 지웁니다. 다른 작업의 폴더에서는 부르지 않습니다."""
        if not self.path.is_dir():
            return
        for folder in self.path.iterdir():
            if folder.is_dir() and STAGING_NAME.fullmatch(folder.name):
                shutil.rmtree(folder, ignore_errors=True)
