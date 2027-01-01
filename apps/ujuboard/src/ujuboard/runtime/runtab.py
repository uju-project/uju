"""실행 탭의 값입니다. 처음 값에서 시작하고, 사용자가 고친 값을 이 PC 에 기억합니다."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import recent, viewfile
from .inputs import RUN_TAB_KEYS, RunInputs


class RunTab:
    """실행 탭의 값과, 「되돌리기」로 돌아갈 처음 값입니다.

    처음 값은 작업 폴더 `uju.toml` 이나 보기 파일의 값이고, 거기 없는 값은 모델의 기본값입니다. 처음 값과 다른 값만
    기억합니다. 모두 기억하면 `uju.toml` 의 평가 시점이나 표 폴더를 고친 뒤 다시 연 보드가 옛 값으로 계산하고, 같은 작업
    폴더의 `uju run` 과 입력이 달라집니다.
    """

    def __init__(self, start: RunInputs, package: str, memory: Path | None = None, *, remembers: bool = True) -> None:
        """`memory` 는 고친 값을 기억하는 파일입니다(`recent.path_for`).

        `remembers` 가 거짓이면 그 파일을 읽지도 쓰지도 않습니다.
        """
        #: 처음 값을 읽은 곳입니다.
        self.source = start.source
        self._start = {key: value for key, value in start.values.items() if key in RUN_TAB_KEYS}
        #: 모델이 정하는 값입니다. 모델을 import 한 뒤에 채웁니다(`LiveModel.defaults`).
        self.model_defaults: dict[str, Any] = {}
        self._package = package
        self._memory = memory
        self._remembers = remembers and memory is not None
        remembered = recent.read(memory, package) if self._remembers else {}
        #: 기억해 둔 값으로 시작한 입력의 이름입니다.
        self.recalled = [key for key in RUN_TAB_KEYS if key in remembered]
        #: 지금 값입니다. 실행 탭에 없는 `num_scenarios`·`axes`·`params` 도 있습니다. 사용자가 비운 값은 `None` 입니다.
        self.values: dict[str, Any] = {**start.values, **{key: remembered[key] for key in self.recalled}}

    @property
    def defaults(self) -> dict[str, Any]:
        """「되돌리기」로 돌아갈 값입니다."""
        return {**self.model_defaults, **self._start}

    def shown(self) -> dict[str, Any]:
        """화면에 보일 값입니다. 적지 않은 값은 모델의 기본값입니다."""
        return _filled({**self.model_defaults, **self.values})

    def shown_defaults(self) -> dict[str, Any]:
        return _filled(self.defaults)

    def update(self, given: Mapping[str, Any]) -> None:
        self.values.update(given)
        self._remember()

    def reset(self) -> None:
        """처음 값으로 되돌리고 기억한 값을 지웁니다."""
        kept = {key: value for key, value in self.values.items() if key not in RUN_TAB_KEYS}
        self.values = {**kept, **self.defaults}
        if self._memory is not None:
            recent.forget(self._memory)

    def stop_remembering(self) -> None:
        """지금부터 고친 값을 기억하지 않습니다. 앞서 기억한 값은 지우지 않습니다.

        보기 파일을 열면 부릅니다. 그 파일의 값을 기억하면 다음에 연 보드가 `uju.toml` 대신 받은 파일의 값으로
        계산합니다.
        """
        self._remembers = False

    def _remember(self) -> None:
        if self._remembers:
            start = viewfile.absolute_inputs(self.defaults)
            now = viewfile.absolute_inputs(_filled(self.values))
            changed = {key: value for key, value in now.items() if value != start.get(key)}
            recent.write(self._memory, self._package, changed)


def _filled(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: values.get(key) for key in RUN_TAB_KEYS}
