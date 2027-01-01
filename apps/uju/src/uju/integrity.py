"""모델을 임포트할 때 uju 의 객체가 바뀌었는지 확인합니다.

모델 모듈이 `uju.at = …` 이나 `Uju.table_lookup = …` 처럼 uju 의 객체를 바꾸면 파이썬 계산은 바뀐 객체를, 엔진은 빌드한
원본을 써서 값이 서로 달라집니다. 모델을 임포트하기 전에 :func:`snapshot` 을 만들고 임포트한 뒤 :func:`changed` 로
비교합니다. 모델 클래스 안에서 이름을 다시 정의하는 것은 :mod:`uju.frameworknames` 가 막습니다.
"""

from __future__ import annotations

from collections.abc import Mapping

import uju


def snapshot() -> dict[str, int]:
    """uju 의 공개 객체와 모델이 상속하는 클래스의 멤버를 `이름 → id` 로 모읍니다.

    이름은 모델이 쓰는 `uju.at`, `Uju.table_lookup` 과 같이 적습니다.
    """
    # `uju.core` 가 pandas 를 임포트하므로 여기서 임포트합니다.
    from .core import framework_classes

    members = {f"uju.{name}": getattr(uju, name) for name in uju.__all__ if name != "__version__"}
    for owner in reversed(framework_classes()):
        members |= {f"Uju.{name}": member for name, member in vars(owner).items()}
    return {name: id(member) for name, member in members.items()}


def changed(before: Mapping[str, int]) -> list[str]:
    """`before` 를 만든 뒤에 바뀌거나 생기거나 없어진 이름입니다."""
    after = snapshot()
    return sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
