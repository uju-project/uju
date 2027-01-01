"""`apps/uju/README.md` 의 예시 코드를 그대로 실행합니다.

모델 예시(`class Model(Uju)`)와 파이썬 경로 예시(`model = Model(…)`)를 README 에서 읽어 `uju init` 이 만든 프로젝트에
넣습니다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import uju
from uju.cli.main import main
from uju.modelload import load_model

README = Path(uju.__file__).resolve().parents[2] / "README.md"

#: 프로젝트 폴더 `readme-model` 에서 `uju init` 이 정하는 패키지 이름입니다.
PACKAGE = "readme_model"

#: README 의 모델 예시가 읽지만 정의하지 않는 이름입니다.
SUPPORTING_MEMBERS = {
    "plan": '    @property\n    def plan(self) -> str:\n        return self.policy_field("plan", default="")\n',
    "sex": '    @property\n    def sex(self) -> str:\n        return self.policy_field("sex", default="")\n',
    "credit_rate": "    def credit_rate(self, t: int) -> float:\n        return 0.002\n",
    "rate": "    def rate(self, t: int) -> float:\n        return 0.003\n",
    "benefit": "    def benefit(self, t: int) -> float:\n        return 1.0 if t > 0 else 0.0\n",
}


def fenced_python_block(marker: str) -> str:
    """README 의 ```python 블록 가운데 ``marker`` 가 있는 첫 블록입니다."""
    text = README.read_text(encoding="utf-8")
    for match in re.finditer(r"```python\n(.*?)```", text, re.DOTALL):
        if marker in match.group(1):
            return match.group(1)
    raise AssertionError(f"README 에 {marker!r} 를 담은 python 블록이 없습니다: {README}")


@pytest.fixture
def readme_project(tmp_path):
    """`uju init` 이 만든 프로젝트에 README 의 모델 예시를 그대로 넣고 실행 입력(표·계약·설정)을 갖춘 작업 폴더."""
    root = tmp_path / "readme-model"
    assert main(["init", str(root)]) == 0
    snippet = fenced_python_block("class Model(Uju)")
    missing = "".join(body for name, body in SUPPORTING_MEMBERS.items() if not re.search(rf"\bdef {name}\(", snippet))
    (root / PACKAGE / "__init__.py").write_text(snippet.rstrip("\n") + "\n\n" + missing, encoding="utf-8")
    pd.DataFrame({"plan": ["A"], "sex": ["M"], "premium": [100.0]}).set_index(["plan", "sex"]).to_parquet(
        root / "data" / "tables" / "rates.parquet"
    )
    pd.DataFrame({"plan": ["A"], "sex": ["M"]}).to_parquet(root / "data" / "policies" / "pol.parquet", index=False)
    (root / "uju.toml").write_text(
        "[run]\nvaluation_year = 2026\nvaluation_month = 1\nprojection_months = 12\n"
        "table_dirs = ['data/tables']\npolicy_dir = 'data/policies'\nout_dir = 'out'\n\n"
        '[[run.vars]]\nname = "reserve"\ntimes = [0]\n',
        encoding="utf-8",
    )
    return root


def test_the_python_path_example_runs_as_written(readme_project, monkeypatch, capsys) -> None:
    """계약은 `policy_filepath=` 와 `policy_id` 로 고릅니다."""
    block = fenced_python_block("model = Model(")
    assert "policy_filepath=" in block and "model.policy_id = " in block
    monkeypatch.chdir(readme_project)
    _module, model_cls = load_model(PACKAGE, root=readme_project)
    namespace: dict[str, object] = {"Model": model_cls}

    exec(compile(block, str(README), "exec"), namespace)  # README 의 블록 그대로

    model, result = namespace["model"], namespace["result"]
    assert model.policy_id == 0 and model.projection_months == 120
    # 시간 메서드의 결과는 길이가 `projection_months` 인 배열입니다.
    assert result.reserve.shape == (120,) and np.isfinite(result.reserve).all()
    assert result.account_value.shape == (120,) and result.account_value[0] == 100.0  # rates 표의 premium
    assert "Traceback" not in capsys.readouterr().err


def test_the_model_example_passes_check_without_an_index_notice(readme_project, capsys) -> None:
    """README 의 모델 예시를 넣은 프로젝트가 `uju check` 를 통과합니다.

    예시가 시간 배열의 길이를 넘는 시점을 읽지 않으므로 `time_indices` 항목이 `ok` 입니다.
    """
    status = main(["-C", str(readme_project), "check", "--json"])
    captured = capsys.readouterr()

    document = json.loads(captured.out)
    assert status == 0 and document["passed"] is True and document["exit_code"] == 0
    indices = [item for item in document["items"] if item["name"] == "time_indices"]
    assert indices and [item["status"] for item in indices] == ["ok"]
    # 사람용 줄(`--json` 에서는 stderr)에도 `[ok]` 입니다.
    assert "no indexed read that surely exceeds" in captured.err
