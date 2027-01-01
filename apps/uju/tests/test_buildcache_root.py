"""캐시 루트를 고르는 순서를 확인합니다. `--cache-dir`, `UJU_CACHE_DIR`, 사용자 캐시의 순서입니다.

어느 것으로 정했는지도 함께 반환합니다. 캐시 폴더가 예상과 다르면 실행이 느려질 뿐 오류가 나지 않기 때문입니다.
"""

from __future__ import annotations

import json
import os

import pytest

from uju import cacheroot
from uju.build import cache as buildcache
from uju.cli import cache_cmd
from uju.cli.output import JSON_FORMAT_VERSION


@pytest.fixture(autouse=True)
def no_ambient_env(monkeypatch):
    """이 PC 의 `UJU_CACHE_DIR` 을 지웁니다."""
    monkeypatch.delenv(cacheroot.CACHE_DIR_ENV, raising=False)


@pytest.fixture(autouse=True)
def isolated_real_caches(monkeypatch, tmp_path):
    """사용자 캐시를 임시 폴더로 바꿉니다. 이 파일의 테스트들은 캐시를 지웁니다."""
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user-cache")


def test_the_explicit_flag_wins(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "env"))
    root = cacheroot.cache_root(tmp_path / "flag")
    assert root.path == tmp_path / "flag"
    assert root.source == "--cache-dir"


def test_the_environment_variable_comes_next(tmp_path, monkeypatch) -> None:
    """`--cache-dir` 다음은 환경 변수 `UJU_CACHE_DIR` 입니다."""
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "env"))
    root = cacheroot.cache_root(None)
    assert root.path == tmp_path / "env"
    assert root.source == cacheroot.CACHE_DIR_ENV


@pytest.mark.parametrize("source", ["--cache-dir", cacheroot.CACHE_DIR_ENV])
def test_a_relative_cache_dir_is_made_absolute_against_the_current_folder(tmp_path, monkeypatch, source) -> None:
    """상대 경로는 실행한 폴더 기준의 절대 경로로 바꿉니다.

    하위 빌드의 작업 디렉터리는 모델 폴더이므로, 상대 경로를 그대로 넘기면 다른 폴더에 씁니다.
    """
    (tmp_path / "cwd").mkdir()
    monkeypatch.chdir(tmp_path / "cwd")
    if source == "--cache-dir":
        root = cacheroot.cache_root("../rc")
    else:
        monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, "../rc")
        root = cacheroot.cache_root(None)

    assert root.source == source
    assert root.path.is_absolute() and root.path == tmp_path / "rc"
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, "")  # 내보낸 값은 테스트가 끝나면 되돌립니다
    cacheroot.export_root(root)
    assert os.environ[cacheroot.CACHE_DIR_ENV] == str(tmp_path / "rc")


def test_the_default_is_the_user_cache(monkeypatch, tmp_path) -> None:
    """아무것도 정하지 않으면 사용자 캐시를 씁니다."""
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user")
    root = cacheroot.cache_root(None)
    assert root.path == tmp_path / "user"
    assert root.source == "user cache (default)"
    assert root.fallback_reason == ""


def test_an_empty_environment_value_is_not_a_choice(monkeypatch, tmp_path) -> None:
    """환경 변수가 비어 있으면 정하지 않은 것으로 봅니다."""
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, "   ")
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user")
    assert cacheroot.cache_root(None).source == "user cache (default)"


def test_an_unusable_root_falls_back_to_the_next_and_says_why(monkeypatch, tmp_path) -> None:
    """쓸 수 없는 폴더면 다음 폴더를 쓰고 이유를 적습니다. 알리지 않으면 매번 다시 빌드하는 까닭을 알 수 없습니다."""
    blocked = tmp_path / "blocked"
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(blocked))
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user")
    monkeypatch.setattr(
        cacheroot,
        "_is_writable",
        lambda path: path != blocked,
    )

    root = cacheroot.cache_root(None)
    assert root.path == tmp_path / "user"
    assert root.source == "user cache (default)"
    assert str(blocked) in root.fallback_reason
    assert cacheroot.CACHE_DIR_ENV in root.fallback_reason


def test_nothing_writable_is_reported_not_hidden(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user")
    monkeypatch.setattr(cacheroot, "_is_writable", lambda path: False)
    root = cacheroot.cache_root(None)
    assert root.writable is False
    assert root.fallback_reason


# =============================================================================
# uju cache show
# =============================================================================
def test_show_always_succeeds_even_with_no_cache(tmp_path, capsys) -> None:
    assert cache_cmd.show(cacheroot.cache_root(tmp_path / "empty")) == 0
    assert "Cache root" in capsys.readouterr().out


def test_show_says_where_the_root_came_from(tmp_path, capsys) -> None:
    cache_cmd.show(cacheroot.cache_root(tmp_path / "here"))
    assert "--cache-dir" in capsys.readouterr().out


def test_show_json_is_machine_readable(tmp_path, capsys) -> None:
    entry = tmp_path / "a1b2c3d4e5f60718"
    entry.mkdir()
    (entry / buildcache.ENTRY_MARKER).write_text(
        json.dumps(
            {
                "format_version": buildcache.ENTRY_FORMAT_VERSION,
                "package": "mymodel",
                "products": ["ul"],
                "variables": [["X", 0]],
            }
        ),
        encoding="utf-8",
    )

    cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True)
    payload = json.loads(capsys.readouterr().out)

    # 문서의 형식 버전은 다른 명령의 `--json` 과 같습니다.
    assert next(iter(payload)) == "format_version" and payload["format_version"] == JSON_FORMAT_VERSION
    assert payload["root"] == str(tmp_path)
    assert [item["fingerprint"] for item in payload["entries"]] == ["a1b2c3d4e5f60718"]
    assert payload["entries"][0]["complete"] is True


def test_an_entry_without_the_marker_is_incomplete(tmp_path, capsys) -> None:
    """완료 마커가 없는 항목은 완성되지 않은 것입니다."""
    (tmp_path / "a1b2c3d4e5f60718.tmp-4242").mkdir()
    cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["entries"][0]["complete"] is False


@pytest.mark.parametrize("marker", [{"package": "mymodel"}, {"format_version": 2, "package": "mymodel"}])
def test_an_entry_without_a_known_format_version_is_listed_incomplete_and_can_be_removed(tmp_path, capsys, marker):
    """마커의 형식 버전이 없거나 다르면 완성되지 않은 것으로 봅니다.

    `show` 는 목록에 보이고 `prune` 과 `clean` 은 지웁니다.
    """
    import os
    import time

    old = tmp_path / "old0000000000000"
    fresh = tmp_path / "new0000000000000"
    for folder, used_at in ((old, time.time() - 90 * 86400), (fresh, time.time())):
        folder.mkdir()
        path = folder / buildcache.ENTRY_MARKER
        path.write_text(json.dumps(marker), encoding="utf-8")
        os.utime(path, (used_at, used_at))
    assert not buildcache.is_complete(old) and not buildcache.is_complete(fresh)

    assert cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [(item["fingerprint"], item["complete"], item["package"]) for item in payload["entries"]] == [
        ("new0000000000000", False, "mymodel"),
        ("old0000000000000", False, "mymodel"),
    ]
    assert cache_cmd.show(cacheroot.cache_root(tmp_path)) == 0
    assert "[incomplete]" in capsys.readouterr().out

    assert cache_cmd.prune(cacheroot.cache_root(tmp_path), days=30) == 0
    assert not old.exists() and fresh.exists()
    assert cache_cmd.clean(cacheroot.cache_root(tmp_path), force=True) == 0
    assert not fresh.exists()


def test_an_entry_with_other_fields_is_skipped_when_the_outputs_are_looked_up(tmp_path) -> None:
    key = buildcache.BuildKey("mymodel", sources=(("core.py", "0" * 16),))
    catalog = {buildcache.CATALOG_FIELD: ["reserve"]}
    for name, field in (("a", {"axes": None}), ("b", {})):
        entry = tmp_path / name
        entry.mkdir()
        buildcache.write_marker(entry, key, {**catalog, **field})
    assert buildcache.known_catalog(tmp_path, key) == ("reserve",)
    assert buildcache.known_catalog(tmp_path, buildcache.BuildKey("other", sources=())) is None


# =============================================================================
# uju cache dir
# =============================================================================
def _cache_dir_stdout(capsys, argv: list[str]) -> str:
    """`uju cache dir …` 을 실행한 stdout 입니다. 종료 코드는 언제나 0 입니다."""
    from uju.cli import main as cli_module

    assert cli_module.main(["cache", "dir", *argv]) == 0
    return capsys.readouterr().out


def test_dir_prints_only_the_winning_root(tmp_path, monkeypatch, capsys) -> None:
    """스크립트가 `$(uju cache dir)` 로 쓰므로 경로 한 줄만 출력합니다. 고르는 순서는 `show` 와 같습니다."""
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user")
    assert _cache_dir_stdout(capsys, []) == f"{tmp_path / 'user'}\n"

    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "env"))
    assert _cache_dir_stdout(capsys, []) == f"{tmp_path / 'env'}\n"

    assert _cache_dir_stdout(capsys, ["--cache-dir", str(tmp_path / "flag")]) == f"{tmp_path / 'flag'}\n"


def test_dir_matches_what_show_reports(tmp_path, capsys) -> None:
    cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True)
    shown = json.loads(capsys.readouterr().out)["root"]

    assert cache_cmd.print_dir(cacheroot.cache_root(tmp_path)) == 0
    assert capsys.readouterr().out.strip() == shown


# =============================================================================
# prune · clean
# =============================================================================
def _entry(root, name: str, used_at: float) -> None:
    import os

    folder = root / name
    folder.mkdir(parents=True)
    marker = folder / buildcache.ENTRY_MARKER
    marker.write_text(json.dumps({"format_version": buildcache.ENTRY_FORMAT_VERSION}), encoding="utf-8")
    os.utime(marker, (used_at, used_at))


def _pools_of(root):
    """캐시 루트의 표 캐시 폴더입니다."""
    return root / cacheroot.POOL_DIR


def _pool_entry(root, name: str) -> None:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "pool.json").write_text("{}", encoding="utf-8")
    (folder / "numeric.npy").write_bytes(b"0" * 64)


def test_show_reports_the_table_pool_too(tmp_path, capsys) -> None:
    """`show` 는 같은 루트의 표 캐시(`pools/`)도 보입니다."""
    builds = tmp_path / "builds"
    _pool_entry(_pools_of(builds), "f" * 32)

    cache_cmd.show(cacheroot.cache_root(builds), as_json=True)
    payload = json.loads(capsys.readouterr().out)

    assert payload["table_pool"]["root"] == str(_pools_of(builds))
    assert payload["table_pool"]["source"] == "--cache-dir"
    names = [e["fingerprint"] for e in payload["table_pool"]["entries"]]
    assert names == ["f" * 32]
    assert payload["table_pool"]["entries"][0]["complete"] is True


def test_scan_skips_the_pool_folder_under_the_root(tmp_path, capsys) -> None:
    """`pools/` 는 빌드 항목이 아니므로 `[incomplete]` 로 적지 않습니다."""
    (_pools_of(tmp_path) / ("a" * 8)).mkdir(parents=True)

    cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["entries"] == []


def test_the_engine_artifact_cache_is_not_a_build_entry(tmp_path, capsys) -> None:
    """C 아티팩트의 캐시(`engine/`)는 빌드 항목이 아닙니다. `show` 는 따로 세고 `clean` 은 함께 지웁니다."""
    engine = tmp_path / cacheroot.ENGINE_DIR
    engine.mkdir()
    (engine / "0123456789abcdef0123.so").write_bytes(b"x" * 10)

    cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["entries"] == []
    assert [entry["fingerprint"] for entry in payload["engine_artifacts"]["entries"]] == ["0123456789abcdef0123.so"]

    cache_cmd.clean(cacheroot.cache_root(tmp_path), force=True)
    capsys.readouterr()
    assert not list(engine.iterdir())


def test_clean_covers_both_caches(tmp_path, monkeypatch, capsys) -> None:
    """옵션이 없는 `clean` 은 사용자 캐시의 빌드 항목과 `pools/` 를 함께 지웁니다."""
    import time

    builds = tmp_path / "builds"
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: builds)
    _pool_entry(_pools_of(builds), "e" * 32)
    _entry(builds, "bbb0000000000000", time.time())

    cache_cmd.clean(cacheroot.cache_root())
    capsys.readouterr()
    assert (_pools_of(builds) / ("e" * 32)).exists()  # `--force` 가 없으면 지우지 않습니다

    cache_cmd.clean(cacheroot.cache_root(), force=True)
    capsys.readouterr()
    assert not (_pools_of(builds) / ("e" * 32)).exists()
    assert not (builds / "bbb0000000000000").exists()


def test_clean_with_a_flag_stays_inside_that_root(tmp_path, monkeypatch, capsys) -> None:
    """`--cache-dir` 을 준 `clean` 은 그 폴더 밖을 지우지 않습니다."""
    import time

    user = tmp_path / "user"
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: user)
    _pool_entry(_pools_of(user), "e" * 32)

    builds = tmp_path / "builds"
    _entry(builds, "bbb0000000000000", time.time())
    _pool_entry(_pools_of(builds), "f" * 32)  # 같은 루트의 표 캐시입니다

    cache_cmd.clean(cacheroot.cache_root(builds), force=True)
    capsys.readouterr()

    assert (_pools_of(user) / ("e" * 32)).exists()  # 사용자 캐시는 그대로입니다
    assert not (_pools_of(builds) / ("f" * 32)).exists()  # 고른 루트의 표 캐시는 지웁니다
    assert not (builds / "bbb0000000000000").exists()


def test_prune_only_removes_what_aged_out(tmp_path, capsys) -> None:
    import time

    _entry(tmp_path, "old0000000000000", time.time() - 90 * 86400)
    _entry(tmp_path, "new0000000000000", time.time())

    assert cache_cmd.prune(cacheroot.cache_root(tmp_path), days=30) == 0
    capsys.readouterr()

    assert not (tmp_path / "old0000000000000").exists()
    assert (tmp_path / "new0000000000000").exists()


def test_prune_keeps_the_folder_a_build_is_writing(tmp_path, capsys) -> None:
    """빌드는 마커를 맨 끝에 쓰므로 만드는 중인 폴더에는 마커가 없습니다. 이 폴더의 시각은 폴더의 수정 시각입니다.

    다른 프로세스가 빌드하는 동안 `prune` 이 그 폴더를 지우면 그 빌드가 실패합니다.
    """
    import time

    writing = tmp_path / "a1b2c3d4e5f60718.tmp-4242"
    left_behind = tmp_path / "b1b2c3d4e5f60718.tmp-4243"
    for folder in (writing, left_behind):
        (folder / "engine").mkdir(parents=True)
        (folder / "engine" / "model.c").write_text("int x;\n", encoding="utf-8")
    long_ago = time.time() - 90 * 86400
    os.utime(left_behind, (long_ago, long_ago))

    assert cache_cmd.prune(cacheroot.cache_root(tmp_path), days=30) == 0
    capsys.readouterr()

    assert (writing / "engine" / "model.c").is_file()
    assert not left_behind.exists()  # 프로세스가 도중에 끝나 남은 폴더는 기간이 지나면 지웁니다


def test_a_folder_that_is_not_an_entry_is_left_alone(tmp_path, capsys) -> None:
    """캐시 루트로 정한 폴더에 캐시가 아닌 폴더가 있으면 `show` 는 세지 않고 `prune` 과 `clean` 은 지우지 않습니다."""
    import time

    kept = tmp_path / "results" / "june.txt"
    kept.parent.mkdir()
    kept.write_text("keep\n", encoding="utf-8")
    long_ago = time.time() - 90 * 86400
    os.utime(kept.parent, (long_ago, long_ago))
    _entry(tmp_path, "a1b2c3d4e5f60718", long_ago)

    cache_cmd.show(cacheroot.cache_root(tmp_path), as_json=True)
    assert [item["fingerprint"] for item in json.loads(capsys.readouterr().out)["entries"]] == ["a1b2c3d4e5f60718"]

    assert cache_cmd.prune(cacheroot.cache_root(tmp_path), days=0) == 0
    assert cache_cmd.clean(cacheroot.cache_root(tmp_path), force=True) == 0
    capsys.readouterr()

    assert kept.is_file()
    assert not (tmp_path / "a1b2c3d4e5f60718").exists()


def test_prune_covers_the_pool_by_age(tmp_path, monkeypatch, capsys) -> None:
    """`prune` 은 표 캐시도 마지막으로 쓴 날짜로 지웁니다."""
    import os
    import time

    user = tmp_path / "user"
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: user)
    pool_root = _pools_of(user)
    _pool_entry(pool_root, "o" * 32)
    _pool_entry(pool_root, "n" * 32)
    old = time.time() - 90 * 86400
    os.utime(pool_root / ("o" * 32), (old, old))

    assert cache_cmd.prune(cacheroot.cache_root(), days=30) == 0
    capsys.readouterr()

    assert not (pool_root / ("o" * 32)).exists()
    assert (pool_root / ("n" * 32)).exists()


def test_prune_check_removes_nothing(tmp_path, capsys) -> None:
    import time

    _entry(tmp_path, "old0000000000000", time.time() - 90 * 86400)
    cache_cmd.prune(cacheroot.cache_root(tmp_path), days=30, check=True)
    capsys.readouterr()
    assert (tmp_path / "old0000000000000").exists()


def test_clean_needs_force(tmp_path, capsys) -> None:
    """`--force` 가 없으면 지울 것을 보이기만 합니다."""
    import time

    _entry(tmp_path, "aaa0000000000000", time.time())

    cache_cmd.clean(cacheroot.cache_root(tmp_path))
    capsys.readouterr()
    assert (tmp_path / "aaa0000000000000").exists()

    cache_cmd.clean(cacheroot.cache_root(tmp_path), force=True)
    capsys.readouterr()
    assert not (tmp_path / "aaa0000000000000").exists()
