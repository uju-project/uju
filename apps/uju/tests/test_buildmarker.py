"""빌드 폴더의 완료 마커를 확인합니다. 완성되지 않은 빌드 폴더는 `uju run` 과 `uju retry` 가 거절합니다.

빌드는 쓰기 전에 마커를 지우고, 산출물을 모두 쓴 뒤 `build.done.json` 을 씁니다(`uju.build.marker`). 실행은 마커가 없는
폴더를 완성되지 않은 빌드로 거절합니다(`runner_script`).
"""

from __future__ import annotations

import json

import pytest
from modelfolder import write_work_folder

from uju import __version__ as UJU_VERSION
from uju import config as uju_config
from uju.build import builder, layout
from uju.build import cache as buildcache
from uju.build import engine as buildengine
from uju.build import marker as buildmarker
from uju.cli import run_cmd
from uju.fileformat import FORMAT_VERSION_KEY

STUB_MAIN = f"BUILD_INFO = {{'uju_version': {UJU_VERSION!r}, 'uju_source': {buildcache.uju_source_digest()!r}}}\n"


# =============================================================================
# 실행하는 쪽
# =============================================================================
def test_a_folder_with_main_but_no_marker_is_an_unfinished_build(tmp_path) -> None:
    (tmp_path / "main.py").write_text(STUB_MAIN, encoding="utf-8")

    with pytest.raises(SystemExit) as excinfo:
        run_cmd.runner_script(tmp_path)

    message = str(excinfo.value)
    assert "The build in this folder did not finish" in message and buildmarker.MARKER_FILENAME in message
    assert f"build {tmp_path} again" in message


def test_a_folder_that_stopped_before_main_is_also_unfinished_not_missing(tmp_path) -> None:
    """색인은 있고 `main.py` 가 없는 폴더도 완성되지 않은 빌드입니다."""
    (tmp_path / "index").mkdir()

    with pytest.raises(SystemExit, match="The build in this folder did not finish"):
        run_cmd.runner_script(tmp_path)


def test_an_empty_folder_still_says_main_is_missing(tmp_path) -> None:
    with pytest.raises(SystemExit, match="The build folder has no main.py"):
        run_cmd.runner_script(tmp_path)


def test_a_marked_folder_passes_and_a_wrong_format_version_does_not(tmp_path) -> None:
    (tmp_path / "main.py").write_text(STUB_MAIN, encoding="utf-8")
    buildmarker.write(tmp_path, {"package": "m"})

    assert run_cmd.runner_script(tmp_path) == tmp_path / "main.py"
    assert buildmarker.read(tmp_path)[FORMAT_VERSION_KEY] == buildmarker.MARKER_FORMAT_VERSION

    buildmarker.marker_path(tmp_path).write_text(json.dumps({FORMAT_VERSION_KEY: 99}), encoding="utf-8")
    with pytest.raises(SystemExit, match="The format version does not match"):
        run_cmd.runner_script(tmp_path)


def test_the_other_uju_gate_comes_first(tmp_path) -> None:
    """다른 uju 가 만든 폴더는 마커가 없어도 다시 빌드하라고 안내합니다."""
    (tmp_path / "main.py").write_text("BUILD_INFO = {'uju_version': '0.0.1'}\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="0.0.1"):
        run_cmd.runner_script(tmp_path)


def test_a_build_folder_is_recognized_by_the_marker_or_the_index(tmp_path) -> None:
    """모델 폴더가 아니라 빌드 폴더를 준 것인지 판정합니다. 마커나 색인 가운데 하나만 있어도 빌드 폴더입니다."""
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    assert not layout.looks_like_build_dir(tmp_path)

    buildmarker.write(tmp_path, {})
    assert layout.looks_like_build_dir(tmp_path)

    buildmarker.clear(tmp_path)
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "build.json").write_text("{}", encoding="utf-8")
    assert layout.looks_like_build_dir(tmp_path)


# =============================================================================
# 빌드하는 쪽
# =============================================================================
MODEL_SOURCE = '''"""계약의 필드 하나를 읽는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def seed(self) -> float:
        return self.policy_field("SEED", default=0.0)

    def out(self, t: int) -> float:
        return self.seed + t
'''


def test_a_build_that_stops_at_the_engine_leaves_no_marker(load_package, tmp_path, monkeypatch) -> None:
    """이미 완성된 폴더에 다시 빌드하다 중단하면, 이전 `main.py` 가 남아 있어도 마커가 없으므로 거절합니다."""
    module, model_cls = load_package("markermodel", MODEL_SOURCE)
    build_dir = tmp_path / "build"
    builder.run(module, model_cls, str(build_dir), outputs=["out"])
    assert buildmarker.incomplete_message(build_dir) is None

    def stop(*args, **kwargs):
        raise ValueError("C 컴파일러가 멈췄습니다")

    monkeypatch.setattr(buildengine, "compile_programs", stop)
    with pytest.raises(ValueError, match="C 컴파일러가 멈췄습니다"):
        builder.run(module, model_cls, str(build_dir), outputs=["out"])

    assert (build_dir / "main.py").is_file()
    with pytest.raises(SystemExit, match="The build in this folder did not finish"):
        run_cmd.runner_script(build_dir)


@pytest.fixture()
def work_dir(tmp_path):
    """`-C` 를 준 것처럼 작업 폴더를 정하고, 끝나면 되돌립니다."""
    work = tmp_path / "work"
    work.mkdir()
    uju_config.set_config_path(work / uju_config.CONFIG_FILENAME)
    return work


def test_the_build_hints_name_the_work_folder(load_package, tmp_path, work_dir, capsys) -> None:
    """빌드 결말의 실행 명령과 거절 문구의 빌드 명령은 작업 폴더(`-C`)를 담습니다.

    `uju -C <작업 폴더> build` 로 만든 사람이 같은 실행 위치에서 화면의 명령을 붙여 넣으면 `-C` 가 없어 `uju.toml` 을
    찾지 못하고 중단했습니다.
    """
    module, model_cls = load_package("markermodel", MODEL_SOURCE)
    build_dir = tmp_path / "build"
    builder.run(module, model_cls, str(build_dir), outputs=["out"])
    out = capsys.readouterr().out
    assert f"uv run uju -C {work_dir} run --build-dir {build_dir}" in out

    rebuild = f"uv run uju -C {work_dir} build {build_dir}"
    buildmarker.clear(build_dir)
    with pytest.raises(SystemExit, match="The build in this folder did not finish") as caught:
        run_cmd.runner_script(build_dir)
    assert rebuild in str(caught.value)
    (build_dir / "main.py").write_text("BUILD_INFO = {'uju_version': '0.0.1'}\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="0.0.1") as caught:
        run_cmd.runner_script(build_dir)
    assert rebuild in str(caught.value)
    missing = tmp_path / "missing"
    missing.mkdir()
    with pytest.raises(SystemExit) as caught:
        run_cmd.runner_script(missing)
    assert f"uv run uju -C {work_dir} build {missing}" in str(caught.value)


# =============================================================================
# 빌드할 수 없는 모델
# =============================================================================
NESTED_FUNCTION_MODEL = '''"""시간 메서드 안에서 함수를 정의하는 모델입니다. 엔진이 지원하지 않습니다."""
from uju import Uju


class Model(Uju):
    @property
    def seed(self) -> float:
        return self.policy_field("SEED", default=0.0)

    def loaded(self, t: int) -> float:
        def twice(x):
            return 2.0 * x

        return twice(self.seed)

    def out(self, t: int) -> float:
        return self.loaded(t) + t
'''


@pytest.mark.slow
def test_a_failed_build_is_refused_by_run_as_unfinished(tmp_path) -> None:
    folder = write_work_folder(tmp_path, NESTED_FUNCTION_MODEL, vars={"out": [0]}, policies={"P": {"SEED": [1.0]}})
    assert "def inside a definition" in folder.uju("build", code=1).stderr
    build = tmp_path / "build"
    assert build.is_dir()  # 색인을 쓴 뒤에 중단합니다

    refused = folder.uju("run", "--build-dir", str(build), code=1)
    assert "The build in this folder did not finish" in refused.stderr
    assert not (tmp_path / "out").exists()
