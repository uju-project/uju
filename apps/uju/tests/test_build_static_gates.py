"""`uju build` 는 `uju check` 를 건너뛴 모델에도 같은 점검을 하고, 문제가 있으면 빌드하지 않습니다."""

from __future__ import annotations

import pytest

from uju import Uju
from uju.analysis.staticgates import require_static_gates
from uju.cli.main import main


class _Clean(Uju):
    @property
    def prod(self) -> str:
        return "A"

    def out(self, t: int) -> float:
        return 2.0 if self.prod == "A" else 1.0


class _Broken(Uju):
    @property
    def prod(self) -> str:
        return "A"

    @property
    def scale(self) -> float:
        return 2.0 * t  # noqa: F821

    def out(self, t: int) -> float:
        t = t + 1
        return 2.0 if self.prod == "A" else float(t)


def test_a_clean_model_passes() -> None:
    require_static_gates(_Clean)


def test_the_error_lists_every_finding_with_its_check_name() -> None:
    with pytest.raises(ValueError, match=r"nothing is built \(2 findings\)") as caught:
        require_static_gates(_Broken)
    assert "  property_t: scale:" in str(caught.value)
    assert "  time_param_rebound: out:" in str(caught.value)


def test_build_stops_with_one_failed_line(tmp_path, capsys) -> None:
    root = tmp_path / "my-model"
    main(["init", str(root)])
    (root / "my_model" / "__init__.py").write_text(
        "from uju import Uju\n\n\nclass Model(Uju):\n"
        "    @property\n    def prod(self) -> str:\n        return 'A'\n\n"
        "    def out(self, t: int) -> float:\n"
        "        t = t + 1\n        return 2.0 if self.prod == 'A' else float(t)\n",
        encoding="utf-8",
    )
    config = root / "uju.toml"
    config.write_text(
        config.read_text(encoding="utf-8") + '\n[[run.vars]]\nname = "out"\ntime = 0\n',
        encoding="utf-8",
    )
    capsys.readouterr()
    status = main(["-C", str(root), "build"])
    captured = capsys.readouterr()

    assert status == 1
    assert "[failed] The model definitions break the contract, so nothing is built (1 findings)" in captured.err
    assert "time_param_rebound: out:" in captured.err
    assert "Traceback" not in captured.err
