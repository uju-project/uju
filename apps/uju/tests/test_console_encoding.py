"""uju 와 uju 가 시작한 하위 프로세스가 같은 인코딩으로 출력하는지 확인합니다. 기본값은 UTF-8 입니다.

하위 프로세스에 인코딩을 정해 주지 않으면 운영체제의 로캘을 따릅니다. 한 출력에 두 인코딩이 섞이면 읽을 수 없습니다.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from uju import console

#: 파이썬 하위 프로세스를 시작하는 모듈들입니다.
LAUNCH_SITES = ("run/launch.py", "cli/target.py")


def test_the_default_is_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(console.IO_ENCODING_ENV, raising=False)
    assert console.requested_io_encoding() is None
    assert console.child_io_env()[console.IO_ENCODING_ENV] == "utf-8"


def test_an_operator_choice_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """사용자가 정한 인코딩은 하위 프로세스에도 그대로 전달합니다."""
    monkeypatch.setenv(console.IO_ENCODING_ENV, "cp949:replace")
    assert console.requested_io_encoding() == "cp949:replace"
    assert console.child_io_env()[console.IO_ENCODING_ENV] == "cp949:replace"


def test_a_blank_value_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """`PYTHONIOENCODING=` 처럼 빈 값이면 정하지 않은 것으로 봅니다. 파이썬은 빈 값을 로캘로 해석합니다."""
    monkeypatch.setenv(console.IO_ENCODING_ENV, "")
    assert console.requested_io_encoding() is None
    assert console.child_io_env()[console.IO_ENCODING_ENV] == "utf-8"

    monkeypatch.setenv(console.IO_ENCODING_ENV, "   ")
    assert console.child_io_env()[console.IO_ENCODING_ENV] == "utf-8"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, {"encoding": "utf-8", "errors": "replace"}),
        # 인코딩만 정했으면 오류 처리는 `replace` 입니다. 파이썬의 기본값인 `strict` 면 cp949 에 없는 글자 하나로 출력이
        # 중단됩니다.
        ("cp949", {"errors": "replace"}),
        ("cp949:", {"errors": "replace"}),
        # 오류 처리까지 정했으면 바꾸지 않습니다.
        ("cp949:strict", None),
        ("cp949:replace", None),
    ],
)
def test_configure_console_keeps_the_operator_encoding(
    value: str | None, expected: dict[str, str] | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []

    class Stream:
        def reconfigure(self, **kwargs: object) -> None:
            seen.append(kwargs)

    monkeypatch.setattr(sys, "stdout", Stream())
    monkeypatch.setattr(sys, "stderr", Stream())
    if value is None:
        monkeypatch.delenv(console.IO_ENCODING_ENV, raising=False)
    else:
        monkeypatch.setenv(console.IO_ENCODING_ENV, value)

    console.configure_console()

    assert seen == ([] if expected is None else [expected] * 2)


def test_configure_console_survives_a_stream_without_reconfigure(monkeypatch: pytest.MonkeyPatch) -> None:
    """`reconfigure` 가 없는 스트림이어도 오류가 아닙니다."""
    monkeypatch.delenv(console.IO_ENCODING_ENV, raising=False)
    monkeypatch.setattr(sys, "stdout", object())
    monkeypatch.setattr(sys, "stderr", object())
    console.configure_console()  # 예외가 나지 않습니다


@pytest.mark.parametrize("relative", LAUNCH_SITES)
def test_every_launch_site_pins_the_child_encoding(relative: str) -> None:
    """파이썬 하위 프로세스를 시작하는 코드는 모두 `child_io_env()` 의 환경 변수를 넘깁니다."""
    path = Path(console.__file__).parent / relative
    tree = ast.parse(path.read_text(encoding="utf-8"))
    launches = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) in ("subprocess.run", "subprocess.Popen")
        and "sys.executable" in ast.unparse(node)
    ]

    assert launches, f"{relative}: 파이썬 하위 프로세스를 시작하는 코드가 없습니다"
    for call in launches:
        given = {keyword.arg: ast.unparse(keyword.value) for keyword in call.keywords}.get("env", "")
        assert given in ("child_io_env()", "console.child_io_env()", "runner_env()"), f"{relative}:{call.lineno}"
