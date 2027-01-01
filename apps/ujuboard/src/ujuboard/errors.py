"""보드의 실패입니다."""

from __future__ import annotations


class BoardError(Exception):
    """사용자가 고칠 수 있는 이유로 요청이나 명령을 끝내지 못했습니다. 메시지는 화면이나 터미널에 그대로 보입니다."""
