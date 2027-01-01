"""빌드 출처 기록(`BUILD_INFO`) 테스트.

생성물인 `main.py` 의 상수라 폴더와 함께 이동하고, 조사할 때 제일 먼저 여는 파일에 있습니다.
`uju_version`·`uju_source` 는 `uju run` 의 관문 재료입니다(`test_runconfig.py`).
"""

from __future__ import annotations

import ast

from uju import __version__ as UJU_VERSION
from uju.build import cache as buildcache
from uju.build.builder import build_info
from uju.spec import ModelSpec


def _names():
    return ["LIABILITY", "LIABILITY_STAT"]


def test_build_info_records_provenance() -> None:
    info = build_info("mymodel", "1.3.1", "0123456789abcdef", _names(), ModelSpec(outputs=("LIABILITY",)))

    assert info["uju_version"] == UJU_VERSION
    assert info["uju_source"] == buildcache.uju_source_digest()
    assert info["model_package"] == "mymodel"
    assert info["model_version"] == "1.3.1"
    # 소스의 다이제스트입니다. 발행 명세(`publish.json`)와 샤드 기록(`shard.json`)에 같은 값이 있습니다.
    assert info["model_digest"] == "0123456789abcdef"
    # 아티팩트가 계산하는 이름과 모델의 출력 목록입니다. 시점은 실행 입력이므로 빌드에 없습니다.
    assert info["outputs"] == ["LIABILITY", "LIABILITY_STAT"]
    assert info["catalog"] == ["LIABILITY"]


def test_build_info_round_trips_through_generated_source() -> None:
    """생성한 소스의 리터럴을 읽으면 원래 dict 입니다."""
    info = build_info("mymodel", "1.3.1", "0123456789abcdef", _names(), ModelSpec(outputs=("LIABILITY",)))
    rendered = "\n".join(f"    {key!r}: {value!r}," for key, value in info.items())

    assert ast.literal_eval("{\n" + rendered + "\n}") == info
