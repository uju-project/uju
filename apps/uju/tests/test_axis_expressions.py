"""`sizes.py` 에서 `NUM_FUNDS_0 = NUM_FUNDS + 3` 처럼 실행 축으로 계산한 폭을 쓰는 모델도 빌드됩니다."""

from __future__ import annotations

import textwrap

from uju.analysis.analyzer import ModelAnalyzer
from uju.build import builder

SIZES = textwrap.dedent(
    """
    from uju import lane_axis, run_axis

    SCENARIO_LANES = lane_axis()
    NUM_FUNDS = run_axis("NUM_FUNDS", 8)
    NUM_FUNDS_0 = NUM_FUNDS + 3
    NUM_FUNDS_CAP = min(NUM_FUNDS * 2, 12)
    """
)

MODEL = textwrap.dedent(
    """
    from uju import Uju

    from . import sizes


    class Model(Uju):
        def out(self, t: int) -> float:
            total = 0.0
            for i in range(sizes.NUM_FUNDS_0):
                total += 1.0 + i
            return total + float(sizes.NUM_FUNDS_CAP) + t
    """
)


def test_an_axis_is_found_when_the_model_imports_only_a_width_made_from_it(load_package) -> None:
    core = MODEL.replace("from . import sizes", "from .sizes import NUM_FUNDS_0, NUM_FUNDS_CAP").replace("sizes.N", "N")
    files = {"__init__.py": "from .core import Model\n", "core.py": core, "sizes.py": SIZES}
    _, model_cls = load_package("axisimport", files)
    assert ModelAnalyzer(model_cls).axis_defaults == {"NUM_FUNDS": 8}


def test_only_the_declared_axis_is_an_axis_and_the_model_builds(load_package, tmp_path) -> None:
    module, model_cls = load_package("axismodel", {"__init__.py": MODEL, "sizes.py": SIZES})
    assert ModelAnalyzer(model_cls).axis_defaults == {"NUM_FUNDS": 8}
    build_dir = tmp_path / "build"
    builder.run(module, model_cls, build_dir, outputs=["out"], usage_hint=False)
    runner = (build_dir / "main.py").read_text(encoding="utf-8")
    assert "AXES_DEFAULTS = {'NUM_FUNDS': 8}" in runner
