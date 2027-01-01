"""모델 점검이 찾은 문제와, 문제를 찾아 분석을 멈추는 예외입니다."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from typing import Any


@dataclasses.dataclass(frozen=True)
class Finding:
    """점검이 찾은 문제 하나입니다."""

    #: 명령이 출력하는 한 줄입니다.
    text: str
    #: `uju check --json` 이 항목에 적는 필드입니다.
    fields: Mapping[str, Any]

    @classmethod
    def at(cls, attribute: str, line: int, message: str, **fields: Any) -> Finding:
        """모델 정의의 한 줄에서 찾은 문제입니다. `line` 은 소스 파일의 줄 번호입니다."""
        return cls(f"{attribute}:{line}: {message}", {"attribute": attribute, "line": line, **fields})


def in_source_order(findings: Iterable[Finding]) -> list[Finding]:
    """:meth:`Finding.at` 으로 만든 문제들을 속성 이름과 줄 순서로 정렬합니다."""
    return sorted(findings, key=lambda found: (found.fields["attribute"], found.fields["line"], found.text))


class GateError(ValueError):
    """분석기의 검증이 문제를 찾아 멈췄습니다. `uju check` 는 이 예외를 받아 문제마다 `[error]` 한 줄을 출력합니다."""

    def __init__(self, check: str, summary: str, findings: Iterable[Finding], *, hint: str, next_step: str) -> None:
        #: `uju check --json` 이 항목의 `name` 으로 적는 점검 이름입니다.
        self.check = check
        self.findings = tuple(findings)
        self.hint = hint
        #: 고친 뒤 할 일을 알리는 문장입니다.
        self.next_step = next_step
        lines = "\n".join(f"  - {found.text}" for found in self.findings)
        super().__init__(f"{summary}:\n{lines}\n{hint}")
