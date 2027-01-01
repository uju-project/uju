"""조정자의 HTTP API 입니다. 요청을 확인한 계정과 함께 :class:`ujucluster.coordinator.service.Coordinator` 로 옮깁니다.

- `/api/...` 는 웹 화면, CLI 와 다른 프로그램이 씁니다.
- `/api/agent/...` 는 노드 에이전트만 씁니다. 컴퓨터 계정의 요청만 받습니다.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends

from .. import __version__
from ..coordinator.jobs import JobSpec
from ..coordinator.service import Coordinator
from .auth import Authenticator


def user_router(coordinator: Coordinator, authenticator: Authenticator) -> APIRouter:
    """사용자와 관리자가 쓰는 라우트입니다."""
    api = APIRouter(prefix="/api")
    account = Depends(authenticator.account)

    @api.get("/me")
    def me(user: str = account) -> dict:
        policy = coordinator.policy
        return {"account": user, "admin": policy.is_admin(user), "version": __version__, "notify": policy.notify}

    # ---- 작업 ------------------------------------------------------------------------------------

    @api.get("/jobs")
    def list_jobs(mine: bool = False, state: str = "", limit: int = 200, user: str = account) -> list[dict]:
        states = [value for value in state.split(",") if value]
        return coordinator.jobs.recent(owner=user if mine else "", states=states, limit=limit)

    @api.post("/jobs")
    def submit(spec: JobSpec, user: str = account) -> dict:
        return coordinator.jobs.submit(user, spec)

    @api.get("/jobs/{job_id}", dependencies=[account])
    def show_job(job_id: int) -> dict:
        return coordinator.jobs.get(job_id)

    @api.post("/jobs/{job_id}/cancel")
    def cancel(job_id: int, user: str = account) -> dict:
        return coordinator.jobs.cancel(user, job_id)

    @api.post("/jobs/{job_id}/requeue")
    def requeue(job_id: int, user: str = account) -> dict:
        return coordinator.jobs.requeue(user, job_id)

    @api.post("/jobs/{job_id}/retry")
    def retry(job_id: int, user: str = account) -> dict:
        return coordinator.jobs.retry(user, job_id)

    @api.post("/jobs/{job_id}/resubmit")
    def resubmit(job_id: int, out_dir: str = Body(""), force: bool = Body(False), user: str = account) -> dict:
        return coordinator.jobs.resubmit(user, job_id, out_dir=out_dir, force=force)

    @api.put("/jobs/{job_id}/priority")
    def set_priority(job_id: int, priority: str = Body(embed=True), user: str = account) -> dict:
        return coordinator.jobs.set_priority(user, job_id, priority)

    # ---- 노드 ------------------------------------------------------------------------------------

    @api.get("/nodes", dependencies=[account])
    def list_nodes() -> list[dict]:
        return coordinator.nodes.all()

    @api.put("/nodes/{name}/state")
    def set_node_state(name: str, state: str = Body(embed=True), user: str = account) -> dict:
        return coordinator.nodes.set_state(user, name, state)

    @api.post("/nodes/{name}/approve")
    def approve_node(name: str, user: str = account) -> dict:
        return coordinator.nodes.approve(user, name)

    @api.delete("/nodes/{name}")
    def remove_node(name: str, user: str = account) -> dict:
        coordinator.nodes.remove(user, name)
        return {"deleted": name.upper()}

    # ---- 자격 증명과 감사 기록 -------------------------------------------------------------------

    @api.get("/credentials")
    def credential_info(user: str = account) -> dict:
        return coordinator.credentials.info(user)

    @api.put("/credentials")
    def register_credential(password: str = Body(embed=True), user: str = account) -> dict:
        return coordinator.credentials.register(user, password)

    @api.delete("/credentials")
    def delete_credential(owner: str = "", user: str = account) -> dict:
        coordinator.credentials.delete(user, owner)
        return {"deleted": owner or user}

    @api.get("/audit-events")
    def audit_events(alerts: bool = False, limit: int = 200, user: str = account) -> list[dict]:
        return coordinator.audit_events(user, alerts_only=alerts, limit=limit)

    return api


def agent_router(coordinator: Coordinator, authenticator: Authenticator) -> APIRouter:
    """노드 에이전트가 쓰는 라우트입니다."""
    api = APIRouter(prefix="/api/agent")
    node = Depends(authenticator.node)

    @api.post("/enroll")
    def enroll(
        public_key: str = Body(), key_storage: str = Body(), oaep_hash: str = Body("sha256"), name: str = node
    ) -> dict:
        return coordinator.nodes.enroll(name, public_key=public_key, key_storage=key_storage, oaep_hash=oaep_hash)

    @api.post("/heartbeat")
    def heartbeat(report: dict, name: str = node) -> dict:
        return coordinator.agents.heartbeat(name, report)

    return api
