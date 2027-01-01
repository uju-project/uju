"""다른 창에서 이 창으로 돌아오면 화면이 모델 정보를 다시 읽습니다. 그 창에서 한 「계산」이 이 창에도 보입니다.

화면에는 테스트 실행기가 없으므로 `frontend/src/lib/windowFocus.ts` 만 Node 로 불러 확인합니다. Node 는 22.18 부터 `.ts`
를 바로 읽습니다.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

_SOURCE = Path(__file__).resolve().parents[1] / "frontend" / "src"

#: 창이 받은 이벤트마다 알린 횟수를 출력합니다. 마지막 이벤트는 등록을 해제한 뒤의 것입니다.
_SCRIPT = """
import { listenWindowFocus } from "%s";
const window = new EventTarget();
const counts = [];
let calls = 0;
const stop = listenWindowFocus(() => { calls += 1; }, window);
for (const event of ["focus", "visibilitychange"]) {
  window.dispatchEvent(new Event(event));
  counts.push(calls);
}
stop();
window.dispatchEvent(new Event("focus"));
console.log(JSON.stringify([...counts, calls]));
"""


def _node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node 가 없습니다")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout
    if tuple(map(int, re.findall(r"\d+", version)[:2])) < (22, 18):
        pytest.skip(f"Node {version.strip()} 는 .ts 를 바로 읽지 못합니다")
    return node


def test_the_focus_and_the_visibility_of_the_window_are_heard() -> None:
    script = _SCRIPT % (_SOURCE / "lib" / "windowFocus.ts").as_uri()
    command = [_node(), "--input-type=module", "-e", script]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    assert result.stdout.strip() == "[1,2,2]", result.stderr


def test_the_queries_use_the_window_focus() -> None:
    assert "focusManager.setEventListener(listenWindowFocus)" in (_SOURCE / "main.tsx").read_text(encoding="utf-8")
