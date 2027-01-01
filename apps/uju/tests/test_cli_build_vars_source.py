"""기록 변수가 잘못됐을 때 빌드의 오류가 고칠 곳을 알려 주는지 확인합니다."""

from __future__ import annotations

import subprocess

import pytest

from uju.build import builder
from uju.build import vars as build_vars
from uju.cli import target
from uju.compiler.failures import CompileError

MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def factor(self) -> float:
        return 2.0

    def out(self, t: int) -> float:
        return self.factor * t
"""


@pytest.fixture()
def model(load_package):
    return load_package("varsrcmodel", MODEL_SOURCE)


def test_the_vars_source_matches_the_one_that_reads_the_vars() -> None:
    """규칙이 다르면 오류가 엉뚱한 곳을 고치라고 합니다."""
    assert build_vars.vars_source("out") == build_vars.VARS_FROM_CLI
    assert build_vars.vars_source(None) == build_vars.VARS_FROM_CONFIG
    assert build_vars.vars_source("  ") == build_vars.VARS_FROM_CONFIG
    assert build_vars.VARS_FROM_CLI in build_vars.VARS_FROM_EITHER
    assert build_vars.VARS_FROM_CONFIG in build_vars.VARS_FROM_EITHER


@pytest.mark.parametrize(
    ("name", "needle"),
    [("NOPE", "has a variable name the model does not know"), ("factor", "is not a time method")],
)
def test_a_bad_var_name_blames_the_place_it_came_from(model, tmp_path, name, needle) -> None:
    module, model_cls = model
    build_dir = tmp_path / "build"

    for source in (build_vars.VARS_FROM_CLI, build_vars.VARS_FROM_CONFIG):
        with pytest.raises(ValueError) as caught:
            builder.run(
                module,
                model_cls,
                str(build_dir),
                outputs=[name],
                vars_source=source,
            )
        message = str(caught.value)
        assert message.startswith(source), message
        assert needle in message
        other = build_vars.VARS_FROM_CONFIG if source == build_vars.VARS_FROM_CLI else build_vars.VARS_FROM_CLI
        assert other not in message, message


def test_without_a_source_the_message_names_both_places(model, tmp_path) -> None:
    module, model_cls = model

    with pytest.raises(ValueError) as caught:
        builder.run(module, model_cls, str(tmp_path / "build"), outputs=["NOPE"])

    assert str(caught.value).startswith(build_vars.VARS_FROM_EITHER)


def test_a_failed_sub_build_does_not_name_the_staging_folder(tmp_path, monkeypatch) -> None:
    """그 폴더(`.tmp-…`)는 곧 지우므로 사용자가 찾을 수 없습니다."""
    from uju.build import cache as buildcache

    key = buildcache.BuildKey(package="mymodel", sources=(("__init__.py", "abc"),), outputs=("out",))
    staging = tmp_path / "cache" / "deadbeef.tmp-4242"
    monkeypatch.setattr(
        target.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1),
    )

    with pytest.raises(SystemExit) as caught:
        target._run_build(tmp_path / "model", staging, key)

    message = str(caught.value)
    assert "The build failed (exit code 1)" in message
    assert str(staging) not in message and ".tmp-" not in message
    assert key.fingerprint() in message


HOST_OUTPUT_SOURCE = """from uju import Uju


class Model(Uju):
    def rated_amount(self, t: int) -> float:
        return self.policy_field("FACE", default=0.0) * t
"""


@pytest.fixture()
def host_output_model(load_package):
    """기록 변수가 입력을 직접 읽는 모델입니다."""
    return load_package("hostoutputmodel", HOST_OUTPUT_SOURCE)


def test_a_recorded_variable_that_reads_an_input_says_how_to_fix_it(host_output_model, tmp_path) -> None:
    """`uju check` 는 이 문제를 찾지 않으므로, 빌드의 오류만 보고도 고칠 수 있어야 합니다."""
    module, model_cls = host_output_model

    with pytest.raises(CompileError) as caught:
        builder.run(module, model_cls, str(tmp_path / "build"), outputs=["rated_amount"])

    message = str(caught.value)
    assert "Recorded variable rated_amount is a definition computed by the host" in message
    assert "→" in message and "to a property and read" in message
