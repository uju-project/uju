"""ujucluster 가 발생시키는 예외입니다.

HTTP 서버는 예외의 `status` 를 응답 코드로 쓰고, 명령줄은 메시지를 `[failed]` 로 출력한 뒤 종료 코드 1 로 끝냅니다.
"""

from __future__ import annotations


class ClusterError(Exception):
    """사용자가 고칠 수 있는 실패입니다. 메시지에 무엇이 잘못됐고 무엇을 하면 되는지 적습니다."""

    status = 400


class SettingsError(ClusterError):
    """설정 파일이 없거나 값이 틀렸습니다."""


class UnauthorizedError(ClusterError):
    """요청한 사람을 확인하지 못했습니다."""

    status = 401


class ForbiddenError(ClusterError):
    """요청한 사람에게 권한이 없습니다."""

    status = 403


class NotFoundError(ClusterError):
    """요청한 작업, 태스크, 노드가 없습니다."""

    status = 404


class ConflictError(ClusterError):
    """지금 상태에서는 할 수 없습니다. 실행 중인 작업을 다시 제출하는 경우 등입니다."""

    status = 409
