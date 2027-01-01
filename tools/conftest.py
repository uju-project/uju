"""`tools` 의 테스트가 함께 쓰는 픽스처입니다."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from uju import config


@pytest.fixture(autouse=True)
def fresh_uju_settings() -> Iterator[None]:
    """uju 의 작업 폴더와 모델 폴더 설정을 비운 상태에서 테스트를 시작하고, 끝나면 다시 비웁니다.

    두 값은 프로세스 전체가 함께 씁니다. 같은 프로세스에서 먼저 실행된 테스트가 남긴 `--model` 이 있으면 도구가 그
    모델을 읽습니다.
    """
    config.set_app_root(None)
    config.set_model_dir(None)
    yield
    config.set_app_root(None)
    config.set_model_dir(None)
