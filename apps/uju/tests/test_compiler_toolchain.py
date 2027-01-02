"""C 라이브러리의 이름과 캐시를 확인합니다. 빌드 폴더가 달라도 C 소스가 같으면 다시 컴파일하지 않습니다."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from uju.compiler import toolchain

_SOURCE = "int uju_answer(void) { return 42; }\n"


@pytest.mark.parametrize(
    ("system", "python", "machine", "tag"),
    [
        ("win32", "win-amd64", "", "x86_64-windows-gnu:x86_64_v3"),
        ("linux", "linux-x86_64", "", "x86_64-linux-gnu:x86_64_v3"),
        ("darwin", "macosx-11.0-universal2", "arm64", "aarch64-macos:apple_m1"),
        ("darwin", "macosx-11.0-universal2", "x86_64", "x86_64-macos:x86_64_v3"),
    ],
)
def test_the_target_follows_this_python(system, python, machine, tag, monkeypatch) -> None:
    """macOS 의 Python 은 두 아키텍처를 함께 담을 수 있어 실행 중인 아키텍처를 봅니다."""
    monkeypatch.setattr(toolchain.sys, "platform", system)
    monkeypatch.setattr(toolchain.sysconfig, "get_platform", lambda: python)
    monkeypatch.setattr(toolchain.platform, "machine", lambda: machine)
    assert toolchain.platform_tag() == tag


@pytest.mark.parametrize(("system", "python"), [("win32", "win-arm64"), ("linux", "linux-aarch64")])
def test_an_arm_python_has_a_target_on_macos_only(system, python, monkeypatch) -> None:
    monkeypatch.setattr(toolchain.sys, "platform", system)
    monkeypatch.setattr(toolchain.sysconfig, "get_platform", lambda: python)
    with pytest.raises(toolchain.ToolchainError, match=system):
        toolchain.host_target()
    assert toolchain.platform_tag().startswith(f"{system}:")


def test_a_second_build_folder_copies_the_artifact_from_the_shared_cache(tmp_path, monkeypatch) -> None:
    cache = tmp_path / "cache"
    first = toolchain.build_library(_SOURCE, tmp_path / "a", name="answer", cache_dir=cache)
    assert [path.name for path in cache.iterdir()] == [first.name.removeprefix("answer-")]

    def refuse(*_args, **_kwargs):
        raise AssertionError("캐시에 있는 라이브러리를 다시 컴파일했습니다")

    monkeypatch.setattr(subprocess, "run", refuse)
    second = toolchain.build_library(_SOURCE, tmp_path / "b", name="answer", cache_dir=cache)
    assert second.name == first.name
    assert second.read_bytes() == first.read_bytes()


def test_the_compiler_version_is_part_of_the_name(tmp_path, monkeypatch) -> None:
    first = toolchain.build_library(_SOURCE, tmp_path / "a", name="answer")
    monkeypatch.setattr(toolchain, "zig_version", lambda: "0.0.0")
    second = toolchain.build_library(_SOURCE, tmp_path / "a", name="answer")
    assert second.name != first.name


def test_the_install_folder_is_not_part_of_the_name(tmp_path, monkeypatch) -> None:
    """이름은 `BUILD_DIGEST` 에 들어갑니다. 설치 폴더에 따라 다르면 `uju merge` 가 두 컴퓨터의 결과를 거절합니다."""
    source = '#include "uju_rt.h"\nint uju_answer(void) { return 42; }\n'
    names = []
    for venv in ("venvA", "venvB"):
        runtime = shutil.copytree(toolchain.RUNTIME_DIR, tmp_path / venv / "runtime")
        monkeypatch.setattr(toolchain, "RUNTIME_DIR", runtime)
        names.append(toolchain.build_library(source, tmp_path / f"build-{venv}", name="answer").name)
    assert names[0] == names[1]


def test_the_contents_of_the_headers_are_part_of_the_name(tmp_path, monkeypatch) -> None:
    runtime = shutil.copytree(toolchain.RUNTIME_DIR, tmp_path / "runtime")
    monkeypatch.setattr(toolchain, "RUNTIME_DIR", runtime)
    first = toolchain.build_library(_SOURCE, tmp_path / "a", name="answer")
    header = runtime / "uju_rt.h"
    header.write_text(header.read_text(encoding="utf-8") + "\n/* 바뀐 헤더 */\n", encoding="utf-8")
    second = toolchain.build_library(_SOURCE, tmp_path / "a", name="answer")
    assert second.name != first.name


def test_a_library_that_another_process_made_first_is_used(tmp_path, monkeypatch) -> None:
    """Windows 는 다른 프로세스가 불러온 dll 을 바꾸면 `PermissionError` 를 냅니다. 이름이 같으면 내용도 같습니다."""
    out = tmp_path / "a"
    real_run, real_replace = subprocess.run, os.replace
    winner: list = []

    def compile_then_lose(command, **kwargs):
        result = real_run(command, **kwargs)
        target = command[command.index("-o") + 1]
        final = out / (os.path.basename(target).split(".")[0] + os.path.splitext(target)[1])
        shutil.copyfile(target, final)
        shutil.copyfile(command[-1], final.with_suffix(".c"))
        winner.append(final)
        return result

    def windows_replace(source, destination):
        if os.path.dirname(destination) == str(out) and os.path.exists(destination):
            raise PermissionError(5, "액세스가 거부되었습니다", str(destination))
        real_replace(source, destination)

    monkeypatch.setattr(subprocess, "run", compile_then_lose)
    monkeypatch.setattr(os, "replace", windows_replace)
    library = toolchain.build_library(_SOURCE, out, name="answer")

    assert library == winner[0]
    assert sorted(path.name for path in out.iterdir()) == sorted([library.name, library.with_suffix(".c").name])
