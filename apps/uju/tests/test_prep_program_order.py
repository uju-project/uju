"""C 소스가 프로세스마다 같은지 확인합니다.

집합의 순회 순서는 프로세스마다 다릅니다. 정의의 순서가 그 순서를 따르면 같은 모델의 C 소스가 매번 달라져, 컴파일한
라이브러리를 캐시에서 찾지 못합니다. 문자열 해시의 시드가 다른 프로세스 둘에서 만든 소스를 비교합니다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from uju.console import child_io_env

#: 레인 정의 `h_out` 은 이 프로퍼티들의 합을 문자로 바꿉니다. 문자는 커널에서 만들 수 없으므로 호스트가 계산하고, 그래서
#: 준비 프로그램에 이 프로퍼티들이 들어갑니다.
FIELDS = [f"K{index}" for index in range(10)]
MODEL_SOURCE = (
    """from typing import Annotated

from uju import Array, Shape, Uju, num_to_text, return_value, text_length


class Model(Uju):
    @property
    def scen_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "CURVES", "KRW")
        return out

    def interest_rate(self, t: int) -> float:
        month = self.valuation_year * 12 + self.valuation_month + t
        return self.grid_cell(self.scen_ref, self.scenario_id, month)

    @property
    def age(self) -> int:
        return self.policy_field("AGE", default=0)
"""
    + "".join(
        f"""
    @property
    def {name}(self) -> int:
        return self.age + {index}
"""
        for index, name in enumerate(FIELDS)
    )
    + f"""
    def h_out(self, t: int) -> float:
        return self.interest_rate(t) * text_length(num_to_text({" + ".join(f"self.{name}" for name in FIELDS)}, 0))
"""
)
#: `uju build` 처럼 두 C 소스를 만들어 JSON 으로 출력하는 코드입니다.
SCRIPT = """
import importlib.util
import json
import sys

from uju.build.engine import LANES, prep_program
from uju.compiler.plan import build_plan
from uju.compiler.kernel.program import Program
from uju.ir.model import build_model_ir
from uju.spec import model_spec

spec = importlib.util.spec_from_file_location("prep_order_model", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
spec = model_spec(module.Model)
plan = build_plan(build_model_ir(module.Model).view(), spec, ["h_out"])
kernel = Program(plan, lanes=LANES)
sources = {"kernel": kernel.source(), "prep": prep_program(plan, kernel.layout, spec).source()}
print(json.dumps(sources | {"reads": [trace.reads for trace in kernel.layout.traces]}))
"""


def _sources(model: Path, seed: str) -> dict[str, object]:
    completed = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(model)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=child_io_env({**os.environ, "PYTHONHASHSEED": seed}),
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return json.loads(completed.stdout)


def test_the_sources_do_not_depend_on_the_hash_seed(tmp_path: Path) -> None:
    model = tmp_path / "prep_order_model.py"
    model.write_text(MODEL_SOURCE, encoding="utf-8")
    first = _sources(model, "1")
    assert first["reads"] == [sorted(FIELDS)]
    assert first == _sources(model, "2")
