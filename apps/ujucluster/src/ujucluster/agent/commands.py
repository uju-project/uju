"""태스크의 명세를 명령행으로 바꾸는 고정 템플릿입니다. 에이전트는 이 모듈이 만드는 명령만 실행합니다.

조정자는 태스크의 종류와 값(작업 폴더, 구간, 빌드 폴더, 병렬 수)만 보냅니다. 실행 파일의 경로는 노드의
설정(`[agent] uju_exe`)이 정하고, 값은 여기서 검사하고, 명령행은 셸을 거치지 않는 인자 목록입니다. 침해된 조정자도
노드에서 다른 명령을 실행시키지 못하게 하기 위해서입니다(README 「Security boundary」).

모든 명령은 실행 래퍼 :mod:`ujucluster.agent.taskrun` 으로 감쌉니다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .. import paths
from ..errors import ClusterError

_WRAPPER = "ujucluster.agent.taskrun"


@dataclass(frozen=True)
class Programs:
    """명령행에 쓰는 이 노드의 실행 파일입니다."""

    #: 노드의 uju 입니다. 실행, 병합, 다시 계산 태스크가 씁니다.
    uju: str
    #: 에이전트의 파이썬입니다. 실행 래퍼를 실행합니다.
    python: str


class Spec:
    """조정자가 보낸 태스크 명세입니다. 값을 읽을 때 검사하고, 템플릿에 맞지 않으면 `ClusterError` 를 발생시킵니다."""

    def __init__(self, values: dict, *, require_unc: bool = True) -> None:
        self._values = values
        self._require_unc = require_unc

    def path(self, name: str) -> str:
        """절대 경로입니다. `[coordinator] require_unc` 이면 UNC 경로만 받습니다."""
        value = self._values.get(name)
        if not isinstance(value, str) or not value or "\0" in value or "\n" in value:
            raise ClusterError(f"{name} in the task spec is not a valid path: {value!r}")
        if not paths.is_absolute(value):
            raise ClusterError(f"{name} in the task spec is not an absolute path: {value}")
        if self._require_unc and not paths.is_unc(value):
            raise ClusterError(f"{name} in the task spec is not a UNC path: {value}")
        return value

    def number(self, name: str, *, minimum: int = 0) -> int:
        return _checked_number(self._values.get(name), name, minimum)

    def span(self, name: str) -> str:
        """구간 `[시작, 끝]` 을 명령 인자의 `시작:끝` 으로 바꿉니다."""
        value = self._values.get(name)
        if not isinstance(value, list) or len(value) != 2:
            raise ClusterError(f"{name} in the task spec is not [start, end]: {value!r}")
        start = _checked_number(value[0], f"{name} start", 0)
        return f"{start}:{_checked_number(value[1], f'{name} end', start + 1)}"

    def choice(self, name: str, *allowed: str) -> str:
        value = self._values.get(name)
        if value not in allowed:
            raise ClusterError(f"{name} in the task spec is not one of {', '.join(allowed)}: {value!r}")
        return value

    def has(self, name: str) -> bool:
        """값이 있는지 확인합니다. 빈 문자열과 거짓은 없는 것으로 봅니다."""
        return bool(self._values.get(name))


def _checked_number(value: object, label: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ClusterError(f"{label} in the task spec is not an integer of {minimum} or above: {value!r}")
    return value


def build(spec: Spec, programs: Programs) -> list[str]:
    """명세의 태스크를 실행할 명령행입니다.

    작업 폴더를 현재 폴더로 정하지 않습니다. 사용자에게 그 폴더의 권한이 없으면 프로세스를 만들 때 이유를 알기 어려운
    오류로 실패합니다. `uju` 는 `-C` 로 작업 폴더를 받습니다.
    """
    kind = spec.choice("kind", *_TEMPLATES)
    log = paths.task_log(spec.path("out_dir"), kind, spec.number("index"))
    return [programs.python, "-m", _WRAPPER, "exec", "--log", log, "--", *_TEMPLATES[kind](spec, programs)]


def _plan(spec: Spec, programs: Programs) -> list[str]:
    command = [programs.python, "-m", _WRAPPER, "plan", spec.path("work_dir"), "--out", spec.path("out_dir")]
    command += ["--pieces", str(spec.number("pieces", minimum=1)), "--job", str(spec.number("job_id", minimum=1))]
    command += ["--uju-exe", programs.uju]
    return [*command, "--force"] if spec.has("force") else command


def _run(spec: Spec, programs: Programs) -> list[str]:
    axis = spec.choice("axis", "policies", "scenarios")
    command = [programs.uju, "-C", spec.path("work_dir"), "run", f"--{axis}", spec.span("slice")]
    command += ["--out", paths.part_dir(spec.path("out_dir"), spec.number("index"))]
    command += ["--build-dir", spec.path("build_dir")]
    jobs = spec.number("jobs")
    # 0 이면 노드의 uju 가 코어 수와 메모리로 정합니다.
    return [*command, "-j", str(jobs)] if jobs else [*command, "-j"]


def _merge(spec: Spec, programs: Programs) -> list[str]:
    out_dir = spec.path("out_dir")
    parts = [paths.part_dir(out_dir, index) for index in range(spec.number("pieces", minimum=1))]
    # 합칠 구간을 적지 않으면 `uju merge` 는 모든 계약과 시나리오가 있어야 한다고 봅니다.
    window = ["--policies", spec.span("policies"), "--scenarios", spec.span("scenarios")]
    return [programs.uju, "merge", *parts, "--out", out_dir, *window]


def _retry(spec: Spec, programs: Programs) -> list[str]:
    folder = spec.path("out_dir")
    if spec.choice("retry_target", "merged", "part") == "part":
        folder = paths.part_dir(folder, spec.number("index"))
    return [programs.uju, "-C", spec.path("work_dir"), "retry", folder]


#: 에이전트가 실행하는 태스크의 종류와 그 템플릿입니다. 조정자의 `TaskKind` 를 쓰지 않습니다. 조정자가 바뀌어도 노드가
#: 실행하는 명령은 이 목록을 고칠 때만 바뀝니다.
_TEMPLATES: dict[str, Callable[[Spec, Programs], list[str]]] = {
    "plan": _plan,
    "run": _run,
    "merge": _merge,
    "retry": _retry,
}
