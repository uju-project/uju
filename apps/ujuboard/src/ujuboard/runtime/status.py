"""보드의 상태 줄에 보일 문구와, 화면이 이어서 할 일이 정해져 있는 실패들입니다."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from ..errors import BoardError


@dataclass(frozen=True)
class RuntimeStatus:
    """상태 줄에 보일 문구입니다."""

    level: Literal["success", "info", "warning", "error"]
    title: str
    detail: str = ""


def computed_status(notes: Sequence[str]) -> RuntimeStatus:
    """「계산」이 성공한 상태입니다. `notes` 는 계산이 알리는 문구입니다(`BoardRuntime.compute`)."""
    return RuntimeStatus("success", "Computed.", "\n".join(notes))


def view_status(differences: Sequence[str], notes: Sequence[str]) -> RuntimeStatus:
    """보기 파일을 열어 계산한 상태입니다. `differences` 는 보기 파일을 저장한 때와 다른 점입니다."""
    if differences:
        return RuntimeStatus("warning", "Some values differ from the view file.", "\n".join([*differences, *notes]))
    return RuntimeStatus("success", "Computed with the settings in the view file.", "\n".join(notes))


class NothingToComputeError(BoardError):
    """「계산할 변수」가 비어 있거나, 고른 변수가 모두 지금 상품에 없습니다."""


class RecomputedError(BoardError):
    """값을 요청한 화면이 읽은 계산과 지금 계산이 다릅니다.

    서버는 모델 하나와 계산 하나를 모든 탭이 함께 씁니다. 다른 탭에서 다시 계산하거나 실행 탭의 값을 적용하면 앞의
    계산은 없어집니다. 화면은 모델 정보를 다시 읽고 나서 값을 요청합니다.
    """


class InputsError(BoardError):
    """실행 탭의 값을 모델에 적용할 수 없습니다. 사용자가 실행 탭에서 그 값을 고칩니다.

    범위를 벗어난 `policy_id`, 0 이하의 `projection_months`, 상품을 알 수 없는 계약 파일 같은 실패입니다. 모델 코드의
    실패가 아니므로 「문제」로 보이지 않습니다.
    """
