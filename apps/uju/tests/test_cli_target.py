"""`uju run` 이 실행할 대상을 고르는 순서와 빌드 캐시를 확인합니다.

1. `--build-dir`: 그 빌드 폴더를 그대로 씁니다.
2. `--model`, `[model] path`, 작업 폴더의 순서로 모델 폴더를 찾고, 지문으로 캐시에서 빌드를 찾습니다.

캐시에 있으면 모델을 import 하지 않습니다. 지문은 파일의 내용과 설정으로만 계산하고, 캐시에 없을 때만 하위 프로세스가
빌드합니다.
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from uju import cacheroot, modelpackage
from uju import config as uju_config
from uju.build import cache as buildcache
from uju.build import layout
from uju.build import target as buildtarget
from uju.build import vars as build_vars
from uju.build.layout import BuildFacts
from uju.cli import _bake, target
from uju.fileformat import write_document
from uju.publish import PublishError

MODEL_SOURCE = '''\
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
def workspace(tmp_path, monkeypatch):
    """사용자의 작업 폴더 하나와, 그 밖에 있는 모델 폴더 하나입니다."""
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "cache"))
    caller = tmp_path / "work"
    caller.mkdir()
    (caller / "uju.toml").write_text('[[run.vars]]\nname = "factor"\ntime = 0\n', encoding="utf-8")
    uju_config.set_app_root(caller)

    deploy = tmp_path / "deploy"
    package = deploy / "mymodel"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(MODEL_SOURCE, encoding="utf-8")
    (package / "records.py").write_text("from uju import Record  # noqa: F401\n", encoding="utf-8")
    (package / "enums.py").write_text("from enum import IntEnum  # noqa: F401\n", encoding="utf-8")

    return {"caller": caller, "deploy": deploy, "cache": tmp_path / "cache"}


def _find_build(model_root: Path, cache_dir: Path, **options) -> Path:
    """`uju --model <모델 폴더> run --vars factor` 가 실행할 빌드 폴더를 찾습니다."""
    uju_config.set_model_dir(model_root)
    arguments = _run_arguments(cache_dir=str(cache_dir), vars="factor(0)", **options)
    return target.resolve_run_target(arguments).build_dir


def _run_arguments(**given) -> argparse.Namespace:
    """`uju run` 과 `uju retry` 가 빌드를 고를 때 읽는 인자입니다."""
    return argparse.Namespace(**{"build_dir": None, "cache_dir": None, "no_build": False, "vars": None, **given})


# =============================================================================
# 우선순위
# =============================================================================
def test_the_build_dir_flag_wins_and_skips_the_cache(workspace, tmp_path, capsys) -> None:
    folder = tmp_path / "direct"
    chosen = target.resolve_run_target(_run_arguments(build_dir=str(folder)))
    assert chosen.build_dir == folder.resolve()
    out = capsys.readouterr().out
    assert f"Build: {folder.resolve()}  (--build-dir)" in out
    assert "Fingerprint" not in out


def test_the_build_dir_flag_names_the_build_it_ran(workspace, tmp_path, capsys) -> None:
    """캐시 항목을 복사한 빌드 폴더에는 마커가 있으므로 그 지문을 출력합니다.

    로그만 보고 어느 빌드인지 알 수 있습니다.
    """
    folder = tmp_path / "job-build"
    folder.mkdir()
    write_document(folder / buildcache.ENTRY_MARKER, buildcache.ENTRY_FORMAT_VERSION, {"fingerprint": "0123abcd"})
    target.resolve_run_target(_run_arguments(build_dir=str(folder)))
    out = capsys.readouterr().out
    assert f"Build: {folder.resolve()}" in out and "Fingerprint: 0123abcd  (--build-dir)" in out


@pytest.mark.parametrize("command", ["run", "retry"])
def test_without_a_model_or_a_build_folder_it_says_what_to_give(workspace, tmp_path, command) -> None:
    """모델을 고를 수 없으면 중단하고, 사용자가 실행한 명령에서 줄 수 있는 값을 모두 안내합니다.

    픽스처의 uju.toml 에는 `[model] path` 가 없고 작업 폴더 바로 아래에 패키지도 없습니다.
    """
    uju_config.reload()

    assert buildtarget.resolve_model_source() is None
    resolve = {"run": target.resolve_run_target, "retry": target.resolve_retry_target}[command]
    with pytest.raises(SystemExit) as failure:
        resolve(_run_arguments(out_dir=str(tmp_path)))

    message = str(failure.value)
    assert f"uju {command} --model MODEL_DIR" in message
    assert "[model] path" in message
    assert "a model package directly under" in message
    # `uju retry` 에는 `--build-dir` 이 없습니다.
    assert ("--build-dir BUILD_DIR" in message) is (command == "run")
    assert ("uju run" in message) is (command == "run")


def test_the_work_folder_model_is_the_last_choice(workspace, capsys) -> None:
    """작업 폴더 바로 아래에 모델 패키지가 있으면 작업 폴더가 모델 폴더입니다.

    `--model` 과 `[model] path` 가 모두 없을 때만 그렇습니다. 어느 것으로 정했는지는 `Model:` 줄에 적습니다.
    """
    deploy = workspace["deploy"]
    (deploy / "uju.toml").write_text('[[run.vars]]\nname = "factor"\ntime = 0\n', encoding="utf-8")
    uju_config.set_app_root(deploy)

    assert buildtarget.resolve_model_source() == (deploy, buildtarget.SOURCE_WORK_DIR)
    with pytest.raises(SystemExit, match="The cache has no build"):
        target.resolve_run_target(_run_arguments(cache_dir=str(workspace["cache"]), no_build=True))

    assert f"Model: {deploy}  ({buildtarget.SOURCE_WORK_DIR})" in capsys.readouterr().out


def test_the_option_and_the_config_win_over_the_work_folder(workspace) -> None:
    """작업 폴더에 패키지가 있어도 `--model` 과 `[model] path` 가 우선합니다."""
    caller, deploy = workspace["caller"], workspace["deploy"]
    package = caller / "localmodel"
    package.mkdir()
    (package / "__init__.py").write_text(MODEL_SOURCE, encoding="utf-8")
    uju_config.reload()

    assert buildtarget.resolve_model_source() == (caller, buildtarget.SOURCE_WORK_DIR)

    (caller / "uju.toml").write_text(f"[model]\npath = '{deploy.as_posix()}'\n", encoding="utf-8")
    uju_config.reload()
    assert buildtarget.resolve_model_source() == (deploy, buildtarget.SOURCE_CONFIG)

    uju_config.set_model_dir(caller)
    assert buildtarget.resolve_model_source() == (caller, buildtarget.SOURCE_OPTION)


def test_the_model_path_option_is_the_default_model(workspace) -> None:
    """`uju.toml` 에 모델을 적어 두면 명령에는 모델을 적지 않습니다."""
    caller, deploy = workspace["caller"], workspace["deploy"]
    (caller / "uju.toml").write_text(f"[model]\npath = '{deploy.as_posix()}'\n", encoding="utf-8")
    uju_config.reload()

    assert buildtarget.resolve_model_source() == (deploy, buildtarget.SOURCE_CONFIG)


def test_the_model_option_is_relative_to_where_it_was_typed(workspace, tmp_path, monkeypatch) -> None:
    """`--model` 의 상대 경로는 실행한 폴더가 기준이고 `[model] path` 는 작업 폴더가 기준입니다.

    `-C` 를 주어도 같습니다.
    """
    deploy = workspace["deploy"]
    monkeypatch.chdir(tmp_path)

    uju_config.set_model_dir("deploy")

    assert uju_config.model_dir_override() == deploy.resolve()
    assert buildtarget.resolve_model_source() == (deploy.resolve(), buildtarget.SOURCE_OPTION)


def test_a_missing_model_option_folder_stops_at_once(workspace, tmp_path) -> None:
    with pytest.raises(SystemExit, match="--model folder not found"):
        uju_config.set_model_dir(tmp_path / "nowhere")


def test_the_project_commands_skip_the_config_model(workspace) -> None:
    """`uju publish` 와 `uju format` 은 모델의 소스를 다루므로 `[model] path` 를 보지 않습니다."""
    caller, deploy = workspace["caller"], workspace["deploy"]
    (caller / "uju.toml").write_text(f"[model]\npath = '{deploy.as_posix()}'\n", encoding="utf-8")
    uju_config.reload()

    assert buildtarget.resolve_project_source() is None
    with pytest.raises(SystemExit, match="--model"):
        target.resolve_project_dir("publish")

    uju_config.set_model_dir(deploy)
    assert target.resolve_project_dir("publish") == deploy.resolve() / "mymodel"


def test_the_project_commands_refuse_a_published_version_folder(workspace) -> None:
    """발행한 버전 폴더는 바뀌지 않아야 하므로 발행하거나 정렬하지 않습니다."""
    deploy = workspace["deploy"]
    (deploy / "publish.json").write_text("{}", encoding="utf-8")
    uju_config.set_model_dir(deploy)

    with pytest.raises(SystemExit, match="published version folder"):
        target.resolve_project_dir("format")


# =============================================================================
# 모델 폴더 대신 빌드 폴더를 주었을 때
# =============================================================================
def test_a_build_folder_in_the_model_slot_fails_loudly(workspace, tmp_path) -> None:
    """빌드 폴더에는 모델 패키지의 사본이 있습니다. 모델 폴더로 받으면 그 사본을 다시 빌드하므로 거절합니다."""
    folder = tmp_path / "build"
    (folder / "index").mkdir(parents=True)
    (folder / "main.py").write_text("", encoding="utf-8")
    (folder / "index" / "build.json").write_text("{}", encoding="utf-8")
    package = folder / "mymodel"
    package.mkdir()
    (package / "__init__.py").write_text(MODEL_SOURCE, encoding="utf-8")

    assert layout.looks_like_build_dir(folder)
    with pytest.raises(SystemExit, match="This is a build folder"):
        buildtarget.package_dir_in(folder)


def test_a_folder_without_a_model_says_what_is_missing(tmp_path) -> None:
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit, match="Model"):
        buildtarget.package_dir_in(tmp_path / "empty")


def test_two_model_packages_stop_instead_of_guessing(tmp_path) -> None:
    for name in ("one", "two"):
        package = tmp_path / name
        package.mkdir()
        (package / "__init__.py").write_text(MODEL_SOURCE, encoding="utf-8")
    with pytest.raises(SystemExit, match="More than one model package"):
        buildtarget.package_dir_in(tmp_path)


# =============================================================================
# 지문
# =============================================================================
def test_the_key_takes_build_knobs_from_the_caller(workspace) -> None:
    """`[build]` 의 설정은 모델 폴더가 아니라 사용자의 작업 폴더에서 읽습니다."""
    caller, deploy = workspace["caller"], workspace["deploy"]
    (caller / "uju.toml").write_text("[build]\nproducts = ['ul']\n\n[run]\nnum_scenarios = 50\n", encoding="utf-8")
    uju_config.reload()

    key = buildtarget.build_key(deploy, ["factor"])

    assert key.products == ("ul",)
    assert key.package == "mymodel"


def test_the_scenario_count_moves_the_fingerprint_and_the_slice_does_not(workspace) -> None:
    """전체 시나리오 수가 다르면 다른 빌드이고, 계산할 구간만 다르면 같은 빌드입니다."""
    caller, deploy = workspace["caller"], workspace["deploy"]
    (caller / "uju.toml").write_text("[run]\nnum_scenarios = 4\n", encoding="utf-8")
    uju_config.reload()
    four = buildtarget.build_key(deploy, ["factor"])
    assert four.num_scenarios == 4
    assert buildtarget.bake_document(deploy, deploy / "staging", four)["key"]["num_scenarios"] == 4

    (caller / "uju.toml").write_text("[run]\nnum_scenarios = 4\nscenarios = [1, 3]\n", encoding="utf-8")
    uju_config.reload()
    assert buildtarget.build_key(deploy, ["factor"]).fingerprint() == four.fingerprint()

    (caller / "uju.toml").write_text("[run]\nnum_scenarios = 1000\n", encoding="utf-8")
    uju_config.reload()
    assert buildtarget.build_key(deploy, ["factor"]).fingerprint() != four.fingerprint()

    (caller / "uju.toml").write_text("", encoding="utf-8")
    uju_config.reload()
    assert buildtarget.build_key(deploy, ["factor"]).num_scenarios == 1


# =============================================================================
# 하위 빌드의 문서
# =============================================================================
def test_the_bake_document_is_the_resolved_key_and_the_two_folders(workspace) -> None:
    """하위 빌드에는 모델 폴더, 빌드 폴더, 키, 기록 변수의 출처만 넘깁니다. 키는 JSON 으로 바꿨다가 읽어도 같습니다.

    출처(`vars_source`)는 오류 문구가 `--vars` 인지 설정인지 적는 데만 쓰므로 지문에 넣지 않습니다.
    """
    caller, deploy = workspace["caller"], workspace["deploy"]
    (caller / "uju.toml").write_text(
        "[build]\nproducts = ['ul']\n\n[run]\nnum_scenarios = 50\n",
        encoding="utf-8",
    )
    uju_config.reload()
    key = buildtarget.build_key(deploy, ["factor", "rate"])

    document = json.loads(json.dumps(buildtarget.bake_document(deploy, deploy / "staging", key)))

    assert set(document) == {"model_root", "build_dir", "key", "vars_source"}
    assert document["model_root"] == str(deploy) and document["build_dir"] == str(deploy / "staging")
    assert buildcache.BuildKey.from_payload(document["key"]) == key
    assert document["vars_source"] == build_vars.VARS_FROM_EITHER  # 주지 않으면 두 출처를 모두 적습니다
    given = buildtarget.bake_document(deploy, deploy / "staging", key, build_vars.VARS_FROM_CLI)
    assert given["vars_source"] == "--vars"
    assert buildcache.BuildKey.from_payload(given["key"]) == key  # 출처는 지문에 넣지 않습니다


def test_a_miss_launches_the_bake_module_with_the_key_on_stdin(workspace, monkeypatch) -> None:
    """하위 빌드는 내부 모듈이 키를 stdin 으로 받아 실행합니다. 모델 폴더의 설정을 읽는 인자를 넘기지 않습니다."""
    deploy = workspace["deploy"]
    key = buildtarget.build_key(deploy, ["factor"])
    seen: dict[str, object] = {}

    def fake_run(argv, **kwargs):
        seen.update(argv=argv, **kwargs)
        (deploy / "staging").mkdir()
        (deploy / "staging" / "main.py").write_text(
            "BUILD_INFO = {'catalog': ['rate']}\nOUTPUT_NAMES = ['factor', 'rate']\n", encoding="utf-8"
        )
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(target.subprocess, "run", fake_run)
    built, extra = target._run_build(deploy, deploy / "staging", key)

    assert seen["argv"] == [sys.executable, "-m", target.BAKE_MODULE]
    assert json.loads(seen["input"].decode("utf-8")) == buildtarget.bake_document(deploy, deploy / "staging", key)
    assert seen["cwd"] == str(deploy)
    # 항목의 키에는 빌드한 출력 이름이 들어갑니다.
    assert built == key.with_outputs(["factor", "rate"])
    assert extra[buildcache.CATALOG_FIELD] == ["rate"]


def test_a_relative_cache_env_reaches_the_bake_as_the_folder_it_was_typed_in(workspace, monkeypatch) -> None:
    """`UJU_CACHE_DIR` 의 상대 경로는 하위 빌드에서도 처음 명령을 실행한 폴더가 기준입니다.

    하위 빌드의 작업 디렉터리는 모델 폴더입니다. 상대 경로를 그대로 넘기면 모델 폴더에 캐시를 만듭니다.
    """
    caller, deploy = workspace["caller"], workspace["deploy"]
    monkeypatch.chdir(caller)
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, "rc")
    seen: dict[str, str] = {}
    real_run = subprocess.run

    def fake_run(argv, **kwargs):
        # 하위 빌드와 같은 cwd 와 환경으로 자식 프로세스를 시작해 자식이 정하는 캐시 루트를 읽습니다.
        child = real_run(
            [sys.executable, "-c", "from uju import cacheroot; print(cacheroot.cache_root().path)"],
            cwd=kwargs["cwd"],
            env=kwargs["env"],
            capture_output=True,
            text=True,
            check=True,
        )
        seen["child_root"] = child.stdout.strip()
        staging = Path(json.loads(kwargs["input"].decode("utf-8"))["build_dir"])
        (staging / "main.py").write_text("BUILD_INFO = {'catalog': []}\nOUTPUT_NAMES = ['factor']\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(target.subprocess, "run", fake_run)
    uju_config.set_model_dir(deploy)
    chosen = target.resolve_run_target(_run_arguments())

    assert Path(seen["child_root"]) == caller / "rc"
    assert chosen.build_dir.parent == caller / "rc"
    assert not (deploy / "rc").exists()


def test_a_miss_for_a_model_outside_the_work_folder_bakes_from_the_key(workspace, monkeypatch, capsys) -> None:
    """하위 빌드는 키만으로 빌드하므로 모델 폴더에 `uju.toml` 이 없어도 됩니다."""
    caller, deploy, cache = workspace["caller"], workspace["deploy"], workspace["cache"]
    (caller / "uju.toml").write_text("[build]\nproducts = ['ul']\n", encoding="utf-8")
    uju_config.reload()
    baked: list[tuple[str, ...]] = []

    def fake_bake(model_root, staging, key, vars_source=""):
        baked.append(key.products)
        (staging / "main.py").write_text("# 빌드한 파일\n", encoding="utf-8")
        return key, {buildcache.CATALOG_FIELD: []}

    monkeypatch.setattr(target, "_run_build", fake_bake)
    entry = _find_build(deploy, cache)

    assert baked == [("ul",)]
    assert "(just built)" in capsys.readouterr().out and buildcache.is_complete(entry)
    assert buildcache.read_marker(entry)["products"] == ["ul"]


def test_the_bake_stops_when_the_model_changed_after_the_fingerprint(workspace) -> None:
    """지문을 계산한 뒤 모델의 소스가 바뀌면 빌드하기 전에 중단합니다. 그 지문의 빌드가 아니게 됩니다."""
    deploy = workspace["deploy"]
    key = buildtarget.build_key(deploy, ["factor"])
    (deploy / "mymodel" / "records.py").write_text("# 지문 뒤에 바뀜\n", encoding="utf-8")

    with pytest.raises(ValueError, match="differ from the conditions of this build: sources"):
        _bake.bake(buildtarget.bake_document(deploy, deploy / "staging", key))

    assert not [name for name in sys.modules if name.split(".")[0] == "mymodel"]


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"uju_source": "0123456789abcdef"}, "uju_source"),
        ({"uju_version": "0.0.0"}, "uju_version"),
        ({"platform": "elsewhere:x86_64_v3"}, "platform"),
    ],
)
def test_the_bake_refuses_a_key_it_cannot_bake_as_given(workspace, change, named) -> None:
    """다른 uju 나 다른 플랫폼이 계산한 지문이면 빌드하지 않습니다."""
    deploy = workspace["deploy"]
    key = replace(buildtarget.build_key(deploy, ["factor"]), **change)

    with pytest.raises(ValueError, match=f"this build: {named}"):
        _bake.bake(buildtarget.bake_document(deploy, deploy / "staging", key))


def test_the_bake_turns_the_run_hint_off(workspace, monkeypatch) -> None:
    """하위 빌드는 실행 방법을 안내하지 않습니다. 안내할 경로는 임시 폴더이고, 실행은 이 빌드를 시작한 `uju run` 이
    이어서 합니다.
    """
    deploy = workspace["deploy"]
    seen: dict[str, object] = {}

    def fake_run(module, model_cls, build_dir, **kwargs):
        seen.update(kwargs, build_dir=build_dir, package=module.__name__)

    monkeypatch.setattr(_bake.builder, "run", fake_run)
    _bake.bake(buildtarget.bake_document(deploy, deploy / "staging", buildtarget.build_key(deploy, ["factor"])))

    assert seen["usage_hint"] is False
    assert seen["build_dir"] == str(deploy / "staging") and seen["package"] == "mymodel"


def test_a_quiet_miss_hands_the_quiet_flag_to_the_bake(workspace, monkeypatch) -> None:
    """`uju -q run` 이 시작한 하위 빌드도 `-q` 로 실행합니다."""
    from uju.cli import output as cli_output

    deploy = workspace["deploy"]
    key = buildtarget.build_key(deploy, ["factor"])
    seen: dict[str, object] = {}

    def fake_run(argv, **kwargs):
        seen.update(argv=argv)
        (deploy / "staging").mkdir()
        (deploy / "staging" / "main.py").write_text("OUTPUT_NAMES = ['factor']\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(target.subprocess, "run", fake_run)
    cli_output.set_verbosity(cli_output.QUIET)
    target._run_build(deploy, deploy / "staging", key)

    assert seen["argv"] == [sys.executable, "-m", target.BAKE_MODULE, _bake.QUIET_FLAG]


@pytest.mark.parametrize(("argv", "folded"), [([], False), ([_bake.QUIET_FLAG], True)])
def test_the_quiet_bake_hides_the_build_progress_only(workspace, monkeypatch, capsys, argv, folded) -> None:
    """`-q` 를 받은 하위 빌드는 진행 상황을 출력하지 않습니다. stderr 의 줄은 그대로입니다."""
    deploy = workspace["deploy"]

    def fake_run(module, model_cls, build_dir, **kwargs):
        print("[0/3] Initializing...")
        print("[warning] build warning", file=sys.stderr)

    monkeypatch.setattr(_bake.builder, "run", fake_run)
    document = buildtarget.bake_document(deploy, deploy / "staging", buildtarget.build_key(deploy, ["factor"]))
    stdin = io.TextIOWrapper(io.BytesIO(json.dumps(document, ensure_ascii=False).encode("utf-8")))
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "argv", [target.BAKE_MODULE, *argv])
    assert _bake.main() == 0

    captured = capsys.readouterr()
    assert ("[0/3] Initializing..." in captured.out) is not folded
    assert "[warning] build warning" in captured.err


@pytest.mark.slow
def test_a_real_bake_ends_without_the_run_hint(workspace, capsys) -> None:
    """실제로 빌드해도 실행 방법을 안내하지 않습니다."""
    deploy = workspace["deploy"]
    _bake.bake(buildtarget.bake_document(deploy, deploy / "staging", buildtarget.build_key(deploy, ["factor"])))

    out = capsys.readouterr().out
    assert "Done!" in out and (deploy / "staging" / "main.py").is_file()
    assert "How to run" not in out and "--build-dir" not in out
    # 빌드한 임시 폴더의 경로도 출력하지 않습니다.
    ending = out.rsplit("Done!", 1)[1]
    assert str(deploy / "staging") not in ending and "Build time:" in ending


#: 모델 폴더에 있는 설정입니다. 모든 값이 호출자의 설정과 다릅니다. 하위 빌드가 이 파일을 읽으면 지문과 다른 빌드가
#: 됩니다.
MODEL_FOLDER_CONFIG = """[build]
dir = 'elsewhere'
products = ['nope']

[[run.vars]]
name = "rate"
time = 3

[run]
num_scenarios = 9
projection_months = 5

[run.axes]
NB = 4
"""


def _generated(entry: Path) -> dict[str, bytes]:
    """캐시 항목의 생성물입니다. 모델 폴더의 경로가 들어 있는 완료 마커와, 컴파일한 폴더의 경로가 들어 있는 공유
    라이브러리는 뺍니다.

    공유 라이브러리가 같은지는 이름에 있는 키(C 소스, 플래그, 컴파일러 버전의 다이제스트)와 함께 저장한 C 소스로
    확인합니다.
    """
    return {
        path.relative_to(entry).as_posix(): path.read_bytes()
        for path in sorted(entry.rglob("*"))
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.name != buildcache.ENTRY_MARKER
        and path.suffix not in (".so", ".dll", ".dylib")
    }


@pytest.mark.slow
def test_a_miss_bakes_the_key_whatever_the_model_folder_config_says(workspace, tmp_path, capsys) -> None:
    """모델 폴더의 `uju.toml` 은 하위 빌드에 영향을 주지 않습니다.

    1. 호출자는 기본값이고 모델 폴더에는 다른 상품, 기록 변수, 실행 입력이 있습니다. 빌드 정보에는 호출자의 값이
       있습니다.
    2. 모델 폴더의 설정이 읽을 수 없는 TOML 이어도 같은 키로 빌드하고, 생성물이 1과 같습니다.
    3. 호출자가 시나리오 구간만 바꾸면 같은 항목을 씁니다. 빌드에는 전체 시나리오 수만 들어갑니다.
    """
    caller, deploy = workspace["caller"], workspace["deploy"]

    (deploy / "uju.toml").write_text(MODEL_FOLDER_CONFIG, encoding="utf-8")
    first = _find_build(deploy, tmp_path / "cache-a")
    key = buildtarget.build_key(deploy, ["factor"])
    assert "(just built)" in capsys.readouterr().out and first.name == key.fingerprint()
    info = BuildFacts.of(first).build_info
    assert info is not None
    assert info["outputs"] == ["factor"] and info["catalog"] == []
    manifest = json.loads((first / "index" / "build.json").read_text(encoding="utf-8"))
    assert manifest["products"] == []

    (deploy / "uju.toml").write_text("[build\nproducts = ", encoding="utf-8")
    second = _find_build(deploy, tmp_path / "cache-b")
    assert "(just built)" in capsys.readouterr().out and second.name == first.name
    assert _generated(second) == _generated(first)

    (caller / "uju.toml").write_text("[run]\nscenarios = [0, 1]\n", encoding="utf-8")
    uju_config.reload()
    assert _find_build(deploy, tmp_path / "cache-a") == first
    assert "(cache hit)" in capsys.readouterr().out


def test_the_key_reuses_sources_that_were_already_hashed(workspace) -> None:
    """발행 명세와 비교하느라 해시한 소스 목록을 지문에 다시 씁니다. 값은 새로 해시한 것과 같습니다."""
    deploy = workspace["deploy"]
    sources = modelpackage.hash_sources(deploy / "mymodel")

    assert buildtarget.build_key(deploy, ["factor"], sources=sources) == buildtarget.build_key(deploy, ["factor"])


# =============================================================================
# 발행 명세의 확인
# =============================================================================
def _published(workspace, tmp_path):
    from uju import publish

    package = workspace["deploy"] / "mymodel"
    manifest = publish.make_publication(
        package, "1.4.1", modelpackage.hash_sources(package), buildcache.uju_source_digest()
    )
    return publish.place(package, tmp_path / "published", manifest, "## 1.4.1\n\n- 표본\n")


def test_a_published_model_root_is_verified_and_named(workspace, tmp_path) -> None:
    version_dir = _published(workspace, tmp_path)

    package, sources, publication = buildtarget.verified_sources(version_dir)

    assert package == version_dir / "mymodel"
    assert publication is not None and publication.version == "1.4.1"
    assert sources == modelpackage.hash_sources(package)


def test_a_development_folder_has_no_publication_to_verify(workspace) -> None:
    _package, _sources, publication = buildtarget.verified_sources(workspace["deploy"])
    assert publication is None


def test_a_tampered_publication_stops_before_the_fingerprint(workspace, tmp_path) -> None:
    """발행한 폴더의 파일이 명세와 다르면 지문을 계산하기 전에 그 파일의 이름을 적고 중단합니다."""
    version_dir = _published(workspace, tmp_path)
    (version_dir / "mymodel" / "records.py").write_text("# edited after publish\n", encoding="utf-8")

    with pytest.raises(PublishError) as caught:
        buildtarget.verified_sources(version_dir)
    assert "changed  records.py" in str(caught.value)
    assert "1.4.1" in str(caught.value)


def test_changing_the_model_changes_the_fingerprint(workspace) -> None:
    deploy = workspace["deploy"]
    before = buildtarget.build_key(deploy, ["factor"]).fingerprint()
    (deploy / "mymodel" / "records.py").write_text("# 바뀜\n", encoding="utf-8")
    assert buildtarget.build_key(deploy, ["factor"]).fingerprint() != before


def test_changing_the_record_names_changes_the_fingerprint(workspace) -> None:
    """기록 변수의 이름은 계산할 변수의 범위를 정하므로 지문에 들어갑니다.

    기록할 시점은 실행 입력이라 들어가지 않습니다.
    """
    deploy = workspace["deploy"]
    assert (
        buildtarget.build_key(deploy, ["factor"]).fingerprint()
        != buildtarget.build_key(deploy, ["factor", "rate"]).fingerprint()
    )


# =============================================================================
# 캐시에 있을 때와 없을 때
# =============================================================================
def test_a_miss_with_no_build_stops_instead_of_baking(workspace) -> None:
    """`--no-build` 는 이미 빌드한 캐시만 씁니다. 캐시에 없으면 중단합니다."""
    with pytest.raises(SystemExit, match="The cache has no build"):
        _find_build(workspace["deploy"], workspace["cache"], no_build=True)


def test_an_unwritable_cache_root_stops_and_says_the_two_ways_out(workspace, monkeypatch) -> None:
    monkeypatch.setattr(cacheroot, "_is_writable", lambda path: False)
    with pytest.raises(SystemExit, match=cacheroot.CACHE_DIR_ENV):
        _find_build(workspace["deploy"], workspace["cache"])


@pytest.mark.slow
def test_a_miss_bakes_and_the_next_call_hits(workspace, capsys) -> None:
    """캐시에 없으면 빌드하고, 다음에는 그 빌드를 씁니다."""
    deploy, cache = workspace["deploy"], workspace["cache"]

    entry = _find_build(deploy, cache)
    assert "(just built)" in capsys.readouterr().out
    assert buildcache.is_complete(entry)
    assert (entry / "main.py").is_file()

    assert _find_build(deploy, cache) == entry
    assert "(cache hit)" in capsys.readouterr().out
    # 캐시에 있는 빌드를 쓸 때는 모델을 import 하지 않습니다.
    assert not [name for name in sys.modules if name.split(".")[0] == "mymodel"]


@pytest.mark.slow
def test_the_marker_is_written_last(workspace) -> None:
    """완료 마커는 마지막에 씁니다. 마커가 없는 폴더는 빌드가 끝나지 않은 것입니다."""
    deploy, cache = workspace["deploy"], workspace["cache"]
    entry = _find_build(deploy, cache)
    marker = buildcache.read_marker(entry)

    assert marker["fingerprint"] == entry.name
    assert marker["package"] == "mymodel"
    assert marker["outputs"] == ["factor"]
    assert marker[buildcache.CATALOG_FIELD] == []
    assert marker["model_root"] == str(deploy)


def test_a_half_built_entry_is_not_a_hit(workspace) -> None:
    """마커가 없는 폴더는 쓰지 않고 다시 빌드합니다."""
    cache = workspace["cache"]
    key = buildtarget.build_key(workspace["deploy"], ["factor"])
    stale = buildcache.entry_path(cache, key.fingerprint())
    stale.mkdir(parents=True)
    (stale / "main.py").write_text("# 반쯤\n", encoding="utf-8")

    assert not buildcache.is_complete(stale)
    with pytest.raises(SystemExit, match="The cache has no build"):
        _find_build(workspace["deploy"], cache, no_build=True)


def test_an_entry_whose_marker_has_no_format_version_is_a_miss_and_is_rebuilt(workspace) -> None:
    """마커에 형식 버전이 없는 항목은 완성된 것으로 보지 않고 지운 뒤 새로 빌드합니다."""
    cache = workspace["cache"]
    key = buildtarget.build_key(workspace["deploy"], ["factor"])
    old = buildcache.entry_path(cache, key.fingerprint())
    old.mkdir(parents=True)
    (old / "main.py").write_text("# 판 없는 항목\n", encoding="utf-8")
    marker = {**key.payload(), "fingerprint": key.fingerprint()}
    (old / buildcache.ENTRY_MARKER).write_text(json.dumps(marker), encoding="utf-8")

    assert not buildcache.is_complete(old)
    with pytest.raises(SystemExit, match="The cache has no build"):
        _find_build(workspace["deploy"], cache, no_build=True)

    def rebuild(staging: Path) -> tuple[buildcache.BuildKey, dict[str, object]]:
        (staging / "main.py").write_text("# 새 항목\n", encoding="utf-8")
        return key, {}

    entry = buildcache.bake_entry(cache, key, rebuild)

    assert entry == old
    assert entry.joinpath("main.py").read_text(encoding="utf-8") == "# 새 항목\n"
    assert buildcache.read_marker(entry)["format_version"] == buildcache.ENTRY_FORMAT_VERSION == 1
    assert buildcache.is_complete(entry)
    assert list(cache.glob("*.tmp-*")) == []


def test_a_failed_build_leaves_no_folder(workspace) -> None:
    """빌드에 실패하면 임시 폴더를 지웁니다."""
    cache = workspace["cache"]
    key = buildtarget.build_key(workspace["deploy"], ["factor"])

    def failing(_staging: Path) -> tuple[buildcache.BuildKey, dict[str, object]]:
        raise RuntimeError("빌드 실패")

    with pytest.raises(RuntimeError):
        buildcache.bake_entry(cache, key, failing)

    assert not buildcache.entry_path(cache, key.fingerprint()).exists()
    assert list(cache.glob("*.tmp-*")) == []


def test_losing_the_rename_race_uses_the_winners_entry(workspace) -> None:
    """같은 항목을 두 프로세스가 빌드하면 늦게 끝난 쪽은 `os.replace` 에 실패하고 먼저 만든 항목을 씁니다.

    잠금 파일이 없습니다.
    """
    cache = workspace["cache"]
    key = buildtarget.build_key(workspace["deploy"], ["factor"])
    winner = buildcache.entry_path(cache, key.fingerprint())

    def build_but_someone_else_wins(staging: Path) -> tuple[buildcache.BuildKey, dict[str, object]]:
        (staging / "main.py").write_text("# 진 쪽\n", encoding="utf-8")
        winner.mkdir(parents=True)
        (winner / "main.py").write_text("# 이긴 쪽\n", encoding="utf-8")
        buildcache.write_marker(winner, key, {})
        return key, {}

    entry = buildcache.bake_entry(cache, key, build_but_someone_else_wins)

    assert entry == winner
    assert entry.joinpath("main.py").read_text(encoding="utf-8") == "# 이긴 쪽\n"
    assert list(cache.glob("*.tmp-*")) == []
