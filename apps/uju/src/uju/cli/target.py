"""명령이 열 모델과 실행할 빌드를 정합니다. 모델 폴더를 고르는 순서는 :mod:`uju.build.target` 에 있습니다.

`uju run` 은 `--build-dir` 을 주면 그 빌드 폴더를 실행합니다. 주지 않으면 모델의 지문으로 빌드 캐시에서 찾고, 없으면
하위 프로세스로 빌드해 캐시에 추가합니다. 이 프로세스는 모델을 임포트하지 않습니다.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple

from uju import cacheroot, config, publish
from uju.build import cache as buildcache
from uju.build import layout
from uju.build import target as buildtarget
from uju.build import vars as build_vars
from uju.plural import counted
from uju.run.manifest import read_manifest

from .. import console
from . import gate
from . import output as cli_output

#: 캐시에 없는 빌드를 만드는 하위 프로세스의 모듈입니다. 사용자가 직접 실행하는 명령이 아닙니다.
BAKE_MODULE = "uju.cli._bake"

#: 기록 변수의 `(이름, 시점)` 목록입니다.
Variables = Sequence[tuple[str, int]]


class Target(NamedTuple):
    """실행할 빌드 폴더와 기록 변수입니다."""

    build_dir: Path
    variables: tuple[tuple[str, int], ...]


# =============================================================================
# 모델 패키지
# =============================================================================
def resolve_package_dir(given: str | None, command_name: str) -> Path:
    """명령이 임포트할 모델 패키지의 폴더입니다. `given` 은 CLI 가 아닌 스크립트가 `--model` 대신 넘기는 폴더입니다."""
    chosen = buildtarget.resolve_model_source(given)
    if chosen is None:
        raise SystemExit(_missing_package_message(command_name, f", {config.CONFIG_FILENAME} has no [model] path"))
    return _package_dir(*chosen)


def resolve_project_dir(command_name: str) -> Path:
    """`uju publish` 와 `uju format` 이 다룰 모델 패키지의 폴더입니다. 발행한 버전 폴더면 종료합니다."""
    chosen = buildtarget.resolve_project_source()
    if chosen is None:
        raise SystemExit(_missing_package_message(command_name))
    model_root, _source = chosen
    if (model_root / publish.MANIFEST_FILENAME).is_file():
        raise SystemExit(
            f"This is a published version folder: {model_root}\n"
            f"  → Run `uju {command_name}` in a model project (the folder with the source and "
            f"{publish.CHANGELOG_FILENAME}). A version folder is immutable."
        )
    return _package_dir(*chosen)


def _package_dir(model_root: Path, source: str) -> Path:
    package_dir = buildtarget.package_dir_in(model_root)
    cli_output.narrate(f"Model package: {package_dir.name} ({model_root}, {source})")
    return package_dir


def _missing_package_message(command_name: str, no_config_path: str = "") -> str:
    return (
        f"Cannot decide which model `uju {command_name}` opens: no --model was given{no_config_path}, and no package "
        "that exports Model is directly under the work folder.\n"
        f"  Work folder: {config.app_root()}\n"
        "  → Pass the folder that directly contains the model package with `--model <folder>`, or run in that folder."
    )


# =============================================================================
# 실행할 빌드
# =============================================================================
def resolve_run_target(args: argparse.Namespace) -> Target:
    """`uju run` 이 실행할 빌드와 기록 변수를 정합니다."""
    root = _share_cache_root(args.cache_dir)
    if not args.build_dir and buildtarget.resolve_model_source() is None:
        raise SystemExit(_missing_run_model_message())
    variables = build_vars.configured_vars(args.vars)
    # 시점의 오류는 빌드하기 전에 알립니다. 빌드에는 몇 분이 걸립니다.
    gate.gate_output_times(variables)
    if args.build_dir:
        build_dir = _given_build(args.build_dir)
    else:
        build_dir = find_build(
            variables, root, allow_build=not args.no_build, vars_source=build_vars.vars_source(args.vars)
        )
    return _report_target(build_dir, variables)


def resolve_retry_target(args: argparse.Namespace) -> Target:
    """`uju retry` 가 실행할 빌드와 기록 변수를 정합니다.

    기록 변수는 고칠 산출물의 샤드 기록에서 읽습니다. 빌드는 산출물을 만든 빌드와 같아야 하므로, 모델과 `[build]` 설정이
    그 실행과 같은 작업 폴더에서 재시도합니다. 다르면 :func:`uju.cli.retry_cmd.retry` 가 계산하기 전에 중단합니다.
    """
    root = _share_cache_root(args.cache_dir)
    if buildtarget.resolve_model_source() is None:
        raise SystemExit(_missing_retry_model_message())
    variables = read_manifest(Path(args.out_dir).expanduser().resolve()).vars
    gate.gate_output_times(variables)
    return _report_target(find_build(variables, root, allow_build=not args.no_build), variables)


def job_build(cache_dir: str) -> Path:
    """여러 노드가 함께 쓸 빌드를 `cache_dir` 에 두고 그 폴더를 반환합니다. 작업 폴더는 부르는 쪽이 먼저 정합니다.

    이 노드의 캐시에서 찾거나 빌드한 뒤 노드들이 읽는 공유 폴더로 복사합니다. 노드들은 그 폴더를 `--build-dir` 로 받아
    다시 빌드하지 않습니다.
    """
    variables = build_vars.configured_vars()
    gate.gate_output_times(variables)
    return buildcache.adopt_entry(Path(cache_dir), find_build(variables, cacheroot.cache_root()))


def _share_cache_root(cache_dir: str | None) -> cacheroot.CacheRoot:
    """캐시 루트를 정합니다. 사용자가 고른 루트는 하위 빌드와 `main.py` 도 쓰도록 환경 변수에 넣습니다."""
    root = cacheroot.cache_root(cache_dir)
    if cache_dir or os.environ.get(cacheroot.CACHE_DIR_ENV):
        cacheroot.export_root(root)
    return root


def _given_build(build_dir: str) -> Path:
    folder = Path(build_dir).expanduser().resolve()
    cli_output.narrate(f"  Build: {folder}  (--build-dir)")
    # 캐시 항목을 복사한 폴더에는 마커가 있습니다. 노드의 로그에서 어느 빌드로 실행했는지 알 수 있게 지문을 출력합니다.
    if fingerprint := buildcache.read_marker(folder).get("fingerprint"):
        cli_output.narrate(f"  Fingerprint: {fingerprint}  (--build-dir)")
    return folder


def find_build(
    variables: Variables,
    root: cacheroot.CacheRoot,
    *,
    allow_build: bool = True,
    vars_source: str = build_vars.VARS_FROM_EITHER,
) -> Path:
    """이 모델과 설정의 빌드를 캐시에서 찾습니다.

    없으면 빌드합니다. `allow_build` 가 거짓이면 빌드하지 않고 종료합니다.
    """
    chosen = buildtarget.resolve_model_source()
    if chosen is None:
        raise SystemExit(_missing_run_model_message())
    model_root, source = chosen
    _package, sources, publication = buildtarget.verified_sources(model_root)
    if not root.writable:
        raise SystemExit(
            f"Cannot write to the cache root: {root.path}\n"
            f"  {root.fallback_reason}\n"
            f"  → Pass another cache path with --cache-dir or {cacheroot.CACHE_DIR_ENV}."
        )
    version = f"  ({publication.describe()})" if publication else ""
    cli_output.narrate(f"  Model: {model_root}  ({source}){version}")
    cli_output.narrate(f"  Cache: {root.path}   ({root.source})")
    if root.fallback_reason:
        cli_output.warn(f"Fell back to the next entry in the cache precedence: {root.fallback_reason}")
    if long := cacheroot.long_path_warning(root.path):
        cli_output.warn(long)

    names = build_vars.record_names(variables)
    key = buildtarget.build_key(model_root, names, sources=sources)
    # 모델이 선언한 출력 목록을 더한 것이 항목의 키입니다. 같은 모델의 항목이 아직 없으면 목록을 알 수 없으므로 하위
    # 빌드가 읽습니다.
    catalog = buildcache.known_catalog(root.path, key)
    if catalog is not None:
        key = key.with_outputs({*catalog, *names})
        entry = buildcache.entry_path(root.path, key.fingerprint())
        if buildcache.is_complete(entry):
            cli_output.narrate(f"  Fingerprint: {entry.name}  (cache hit)")
            cli_output.detail(f"  Entry: {entry}")
            buildcache.touch_entry(entry)
            return entry

    if not allow_build:
        raise SystemExit(
            f"The cache has no build for this combination: "
            f"{key.fingerprint() if catalog is not None else '(no entry for this model)'}\n"
            f"  Cache: {root.path}\n"
            "  → Drop --no-build, or run `uju run` once with the same combination to build it into the cache."
        )
    outside = sorted(set(names) - set(catalog)) if catalog else []
    outside_note = f", outside the output list: {', '.join(outside)}" if outside else ""
    cli_output.info(
        "The cache has no build for this combination; building takes a few minutes.\n"
        f"       Cache {root.path}{outside_note}"
    )
    entry = buildcache.bake_entry(root.path, key, lambda staging: _run_build(model_root, staging, key, vars_source))
    cli_output.narrate(f"  Fingerprint: {entry.name}  (just built)")
    return entry


def _run_build(
    model_root: Path, staging: Path, key: buildcache.BuildKey, vars_source: str = build_vars.VARS_FROM_EITHER
) -> tuple[buildcache.BuildKey, dict[str, object]]:
    """하위 프로세스로 `staging` 에 빌드합니다. 완성된 빌드의 키와 마커에 더 적을 값을 반환합니다."""
    from ._bake import QUIET_FLAG, VERBOSE_FLAG

    document = json.dumps(buildtarget.bake_document(model_root, staging, key, vars_source), ensure_ascii=False)
    level = [VERBOSE_FLAG] if cli_output.is_verbose() else [QUIET_FLAG] if cli_output.is_quiet() else []
    sys.stdout.flush()
    completed = subprocess.run(
        [sys.executable, "-m", BAKE_MODULE, *level],
        input=document.encode("utf-8"),
        cwd=str(model_root),
        env=console.child_io_env(),
        check=False,
    )
    if completed.returncode != 0:
        # 이유는 하위 빌드가 이미 출력했습니다. 임시 폴더는 곧 지우므로 경로를 적지 않습니다.
        raise SystemExit(
            f"The build failed (exit code {completed.returncode}).\n  Model: {model_root}  Fingerprint: "
            f"{key.fingerprint()}"
        )
    facts = layout.BuildFacts.of(staging)
    if not facts.outputs:
        raise SystemExit(f"The child build finished without writing the output names (OUTPUT_NAMES): {facts.path}")
    catalog = list(facts.build_info.get("catalog", []))
    return key.with_outputs(facts.outputs), {"model_root": str(model_root), buildcache.CATALOG_FIELD: catalog}


def _report_target(build_dir: Path, variables: Iterable[tuple[str, int]]) -> Target:
    """기록할 변수와 설정 파일을 출력합니다.

    `--vars` 의 시점은 바로 앞의 이름에만 붙으므로 사용자가 결과를 확인할 수 있어야 합니다.
    """
    variables = tuple(variables)
    times: dict[str, list[int]] = {}
    for name, time_index in variables:
        times.setdefault(name, []).append(time_index)
    cli_output.narrate(f"  {counted(len(times), 'variable')} to record:")
    width = max(map(len, times), default=0) + 2
    for name, indices in times.items():
        cli_output.narrate(f"    {name:<{width}}{_times_text(indices)}")
    cli_output.narrate(f"  Config: {config.config_path()}")
    return Target(build_dir, variables)


def _times_text(indices: list[int]) -> str:
    if len(indices) == 1:
        return f"time {indices[0]}"
    if len(indices) <= 4:
        return ",".join(map(str, indices))
    return f"{','.join(map(str, indices[:3]))},…,{indices[-1]} ({len(indices)} times)"


def _missing_run_model_message() -> str:
    return (
        "Cannot decide which model `uju run` runs: neither a model folder nor a build folder was given, and no package "
        "that exports Model is directly under the work folder.\n"
        f"  Config: {config.config_path()}\n"
        "  → Give one of these four:\n"
        "    uju run --model MODEL_DIR         the folder that directly contains the model package (fingerprint → "
        "cache)\n"
        f"    [model] path in {config.CONFIG_FILENAME}      the same folder written in the config\n"
        f"    a model package directly under {config.app_root()}    the work folder is the model project (the layout "
        "uju init creates)\n"
        "    uju run --build-dir BUILD_DIR     a build folder made by uju build, as it is"
    )


def _missing_retry_model_message() -> str:
    return (
        "Cannot decide which model made the shard `uju retry` repairs: no --model was given, the work folder config "
        "has no [model] path, and no package that exports Model is directly under the work folder.\n"
        f"  Config: {config.config_path()}\n"
        "  → Give one of these three:\n"
        f"    [model] path in {config.CONFIG_FILENAME}      the model folder written in the config\n"
        "    uju retry --model MODEL_DIR                 the model folder that made the shard\n"
        f"    a model package directly under {config.app_root()}    the work folder is the model project\n"
        "  The model and [build] of the work folder must match the run that made the shard: "
        "a retry must reach the build that made the shard to pass the comparison with the record."
    )
