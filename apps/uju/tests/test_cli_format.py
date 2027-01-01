"""`uju format` 명령입니다. 정렬하는 규칙은 `test_sourcesort.py` 에서 봅니다."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from modelfolder import forget_package

from uju import config as uju_config
from uju.cli import format_cmd
from uju.cli import output as cli_output
from uju.cli.projectfiles import template
from uju.modelload import load_model

PACKAGE = "fmtmodel"

#: 정렬되지 않은 클래스입니다. `rate` 가 `factor` 앞에 있습니다.
UNSORTED = '''\
"""예시 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.03

    def factor(self, t: int) -> float:
        if t <= 0:
            return 1.0
        return self.factor(t - 1) / (1.0 + self.rate / 12.0)
'''


@pytest.fixture()
def model(tmp_path):
    """정렬되지 않은 모델이 있는 작업 폴더입니다."""
    root = tmp_path / "proj"
    package = root / PACKAGE
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(UNSORTED, encoding="utf-8")
    # `uju init` 이 만드는 파일입니다. docstring 으로 시작합니다.
    (package / "records.py").write_text(template("model/records.py").template, encoding="utf-8")
    (package / "enums.py").write_text(template("model/enums.py").template, encoding="utf-8")
    (package / "sizes.py").write_text(template("model/sizes.py").template, encoding="utf-8")
    uju_config.set_app_root(root)
    module, model_cls = load_model(PACKAGE, root=root)

    return {"root": root, "package": package, "module": module, "model": model_cls}


def test_a_missing_standard_file_is_skipped_not_fatal(model, capsys) -> None:
    """표준 파일이 없으면 `[skip]` 으로 적고 있는 것만 정렬합니다."""
    (model["package"] / "enums.py").unlink()
    (model["package"] / "sizes.py").unlink()

    assert format_cmd.sort_model(model["module"], model["model"]) == 0

    out = capsys.readouterr().out
    assert f"[skip] enums.py not found; the standard module file is {PACKAGE}/enums.py" in out
    assert f"[skip] sizes.py not found; the standard module file is {PACKAGE}/sizes.py" in out
    assert "[skip] records.py" not in out


def test_check_lists_the_files_and_fails_without_writing(model, capsys) -> None:
    init = model["package"] / "__init__.py"
    before = init.read_bytes()

    assert format_cmd.sort_model(model["module"], model["model"], check=True) == 1

    captured = capsys.readouterr()
    assert f"[error] Needs sorting: {init}" in captured.err
    assert "[failed] 1 file needs sorting" in captured.err
    assert init.read_bytes() == before


def test_format_rewrites_and_then_check_passes(model, capsys) -> None:
    import uju.core
    import uju.tablemethods

    init = model["package"] / "__init__.py"
    # 모델의 상위 클래스에는 `Uju` 와 `_TableReader` 도 있지만, 모델 패키지의 파일만 고칩니다.
    framework = {Path(module.__file__): Path(module.__file__).read_bytes() for module in (uju.core, uju.tablemethods)}
    standard = {path: path.read_bytes() for path in model["package"].glob("*.py") if path.name != "__init__.py"}

    assert format_cmd.sort_model(model["module"], model["model"]) == 0
    assert {path: path.read_bytes() for path in framework} == framework
    # `uju init` 이 만든 표준 파일은 이미 정렬되어 있으므로 바뀌지 않습니다.
    assert {path: path.read_bytes() for path in standard} == standard
    source = init.read_text(encoding="utf-8")
    assert source.index("def factor") < source.index("def rate")
    capsys.readouterr()

    # 명령은 실행할 때마다 새 프로세스입니다. 고친 소스를 다시 import 해야 줄 번호가 맞습니다.
    forget_package(PACKAGE)
    module, model_cls = load_model(PACKAGE, root=model["root"])
    assert format_cmd.sort_model(module, model_cls, check=True) == 0
    captured = capsys.readouterr()
    assert "[ok] No files need sorting" in captured.out
    assert captured.err == ""


def test_quiet_hides_the_progress_but_keeps_the_done_line(model, capsys) -> None:
    """`-q` 여도 마지막 `[done]` 줄은 출력합니다."""
    cli_output.set_verbosity(cli_output.QUIET)

    assert format_cmd.sort_model(model["module"], model["model"]) == 0

    captured = capsys.readouterr()
    assert captured.out == f"[done] Sorted: changed 1 Mixin files and 0 standard files: {model['package']}\n"
    assert captured.err == ""


def test_normal_verbosity_narrates_and_ends_with_done(model, capsys) -> None:
    assert format_cmd.sort_model(model["module"], model["model"]) == 0

    out = capsys.readouterr().out
    assert "[1/2] Sorting Mixin modules..." in out and "  changed: __init__.py" in out
    assert (
        out.rstrip("\n").splitlines()[-1]
        == f"[done] Sorted: changed 1 Mixin files and 0 standard files: {model['package']}"
    )


# =============================================================================
# 한 파일의 클래스 둘
# =============================================================================

#: 한 파일에 클래스가 둘인 모델입니다. 앞의 `Second` 는 정렬되지 않았고 머리가 여러 줄입니다. 뒤의 `First` 는 정렬되어
#: 있습니다. 모델의 MRO 에서는 `First` 가 나중입니다.
TWO_MIXINS = '''\
"""믹스인 둘이 한 파일에 삽니다."""
from uju import Uju


class Second(
    Uju,
):

    @property
    def zeta(self) -> float:
        return 3.0

    @property
    def gamma(self) -> float:
        return 4.0


class First(Uju):

    @property
    def alpha(self) -> float:
        return 1.0

    @property
    def beta(self) -> float:
        return 2.0
'''

TWO_MIXINS_INIT = '''\
"""믹스인 둘을 조합한 모델."""
from .mixins import First, Second


class Model(First, Second):
    pass
'''


@pytest.fixture()
def two_mixins(tmp_path):
    """믹스인 클래스 둘이 한 파일(`mixins.py`)에 있는 모델입니다."""
    root = tmp_path / "proj"
    package = root / PACKAGE
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(TWO_MIXINS_INIT, encoding="utf-8")
    (package / "mixins.py").write_text(TWO_MIXINS, encoding="utf-8")
    uju_config.set_app_root(root)
    module, model_cls = load_model(PACKAGE, root=root)

    return {"root": root, "package": package, "module": module, "model": model_cls}


def test_check_sees_the_unsorted_mixin_even_when_another_class_shares_its_file(two_mixins, capsys) -> None:
    """한 파일의 클래스가 여럿이면 정렬되지 않은 클래스가 하나라도 있을 때 `--check` 가 실패합니다."""
    mixins = two_mixins["package"] / "mixins.py"

    assert format_cmd.sort_model(two_mixins["module"], two_mixins["model"], check=True) == 1
    assert f"[error] Needs sorting: {mixins}" in capsys.readouterr().err


def test_format_sorts_every_mixin_in_a_file_and_keeps_its_lines(two_mixins, capsys) -> None:
    mixins = two_mixins["package"] / "mixins.py"

    assert format_cmd.sort_model(two_mixins["module"], two_mixins["model"]) == 0

    source = mixins.read_text(encoding="utf-8")
    assert source.index("def alpha") < source.index("def beta")
    assert source.index("def gamma") < source.index("def zeta")
    # 여러 줄인 클래스 머리는 바뀌지 않습니다.
    assert "class Second(\n    Uju,\n):\n" in source
    assert Counter(line for line in source.split("\n") if line.strip()) == Counter(
        line for line in TWO_MIXINS.split("\n") if line.strip()
    )
    capsys.readouterr()

    forget_package(PACKAGE)
    module, model_cls = load_model(PACKAGE, root=two_mixins["root"])
    assert format_cmd.sort_model(module, model_cls, check=True) == 0
