"""`uju doctor` 를 확인합니다. 이 PC 에서 uju 를 실행할 수 있는지 점검하는 명령입니다.

1. 실행할 수 없는 것이 확실할 때(캐시 루트에 쓸 수 없음)만 종료 코드 1 입니다. 컴파일러가 없거나 메모리, 디스크, 경로의
   여유가 적으면 알리고 0 입니다.
2. 스크립트는 점검을 `name` 으로 고르므로 이름을 바꾸지 않습니다.
"""

from __future__ import annotations

import json
import types

import pytest

from uju import cacheroot, doctor
from uju import machine as uju_machine
from uju.cli.main import main as cli_main
from uju.cli.output import JSON_FORMAT_VERSION
from uju.compiler import toolchain

#: 언제나 있는 점검입니다. 순서도 정해져 있습니다.
BASE_CHECKS = [
    "python",
    "uju",
    "compiler",
    "cache_root",
    "cache_root_length",
    "memory",
    "disk",
]


@pytest.fixture(autouse=True)
def no_ambient_env(monkeypatch):
    """이 PC 의 캐시 환경 변수를 지웁니다."""
    monkeypatch.delenv(cacheroot.CACHE_DIR_ENV, raising=False)


@pytest.fixture(autouse=True)
def isolated_user_cache(monkeypatch, tmp_path):
    """사용자 캐시를 임시 폴더로 바꿉니다."""
    monkeypatch.setattr(cacheroot, "_user_cache_dir", lambda: tmp_path / "user-cache")


def _names(report: doctor.Report) -> list[str]:
    return [check.name for check in report.checks]


def _by_name(report: doctor.Report, name: str) -> doctor.Check:
    return next(check for check in report.checks if check.name == name)


# =============================================================================
# 캐시 루트
# =============================================================================
def test_the_cache_root_is_the_one_run_uses(tmp_path, monkeypatch) -> None:
    """`uju run` 과 같은 순서로 고르고, 어느 것으로 정했는지 적습니다."""
    assert doctor.report().facts["cache_source"] == "user cache (default)"

    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "env"))
    assert doctor.report().facts["cache_source"] == cacheroot.CACHE_DIR_ENV

    facts = doctor.report(str(tmp_path / "flag")).facts
    assert facts["cache_source"] == "--cache-dir"
    assert facts["cache_root"] == str(tmp_path / "flag")


def test_the_table_pool_root_is_named_on_the_same_line(tmp_path) -> None:
    """표 풀은 캐시 루트 아래의 `pools/` 이므로 같은 점검에 경로를 적습니다."""
    report = doctor.report(str(tmp_path / "flag"))
    check = _by_name(report, "cache_root")
    assert check.status == doctor.OK
    assert check.fields["table_pool"] == str(tmp_path / "flag" / cacheroot.POOL_DIR)
    assert str(tmp_path / "flag" / cacheroot.POOL_DIR) in check.message


def test_a_root_that_cannot_be_written_fails(tmp_path, monkeypatch) -> None:
    """캐시 루트에 쓸 수 없으면 빌드할 수 없으므로 실패입니다."""
    monkeypatch.setattr(cacheroot, "_is_writable", lambda path: False)

    report = doctor.report()
    assert _by_name(report, "cache_root").status == doctor.ERROR
    assert report.exit_code == 1


def test_an_unusable_root_is_a_warning_not_a_failure(tmp_path, monkeypatch) -> None:
    """사용자가 정한 폴더를 쓸 수 없어 다음 폴더를 쓰면 이유를 적고 종료 코드 0 입니다."""
    blocked = tmp_path / "blocked"
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(blocked))
    monkeypatch.setattr(cacheroot, "_is_writable", lambda path: path != blocked)

    report = doctor.report()
    check = _by_name(report, "cache_root")
    assert check.status == doctor.WARNING
    assert str(blocked) in check.message
    assert report.exit_code == 0


# =============================================================================
# Windows 의 경로 길이 제한
# =============================================================================
def test_a_long_cache_root_warns_but_still_passes(monkeypatch) -> None:
    """경로가 길어질 수 있다는 것은 경고이고 종료 코드 0 입니다. 빌드에 실패한다고 정해진 것이 아닙니다."""
    monkeypatch.setattr(cacheroot, "long_path_warning", lambda root: "The cache root is long (180 characters). …")

    report = doctor.report()
    check = _by_name(report, "cache_root_length")
    assert check.status == doctor.WARNING
    assert "The cache root is long" in check.message
    assert report.exit_code == 0


def test_a_short_cache_root_passes(monkeypatch) -> None:
    monkeypatch.setattr(cacheroot, "long_path_warning", lambda root: "")
    assert _by_name(doctor.report(), "cache_root_length").status == doctor.OK


# =============================================================================
# 메모리
# =============================================================================
def test_memory_reports_the_jobs_the_machine_can_afford() -> None:
    report = doctor.report()
    check = _by_name(report, "memory")
    assert check.fields["default_jobs"] == report.facts["default_jobs"]
    assert check.fields["cores"] == report.facts["cores"]
    assert report.exit_code == 0


def test_memory_that_cannot_be_read_says_so(monkeypatch) -> None:
    """메모리를 읽지 못하는 플랫폼에서는 자동 `-j` 가 8 을 넘지 않습니다."""
    monkeypatch.setattr(uju_machine, "available_memory_bytes", lambda: None)

    report = doctor.report()
    check = _by_name(report, "memory")
    assert check.status == doctor.WARNING
    assert str(uju_machine.MAX_DEFAULT_JOBS) in check.message
    assert report.facts["available_bytes"] is None
    assert report.exit_code == 0


def test_too_little_memory_for_more_than_one_worker_warns(monkeypatch) -> None:
    monkeypatch.setattr(uju_machine, "available_memory_bytes", lambda: 256 * 1024**2)

    report = doctor.report()
    check = _by_name(report, "memory")
    if (report.facts["cores"] or 1) > 1:
        assert check.status == doctor.WARNING
        assert check.fields["default_jobs"] == 1
    assert report.exit_code == 0


# =============================================================================
# 디스크
# =============================================================================
def test_a_full_disk_warns_but_does_not_fail(monkeypatch) -> None:
    usage = types.SimpleNamespace(total=100 * 1024**3, used=99 * 1024**3, free=1024**3)
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda path: usage)

    report = doctor.report()
    check = _by_name(report, "disk")
    assert check.status == doctor.WARNING
    assert check.fields["free_bytes"] == 1024**3
    assert report.exit_code == 0


def test_a_roomy_disk_passes(monkeypatch) -> None:
    usage = types.SimpleNamespace(total=930 * 1024**3, used=100 * 1024**3, free=800 * 1024**3)
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda path: usage)

    assert _by_name(doctor.report(), "disk").status == doctor.OK


# =============================================================================
# 컴파일러
# =============================================================================
def test_a_missing_compiler_warns_but_does_not_fail(monkeypatch) -> None:
    """컴파일러가 없어도 이미 빌드한 것은 실행할 수 있으므로 `[warning]` 이고 종료 코드 0 입니다."""
    real = doctor.importlib.util.find_spec
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None if name == "ziglang" else real(name))

    report = doctor.report()
    check = _by_name(report, "compiler")
    assert check.status == doctor.WARNING
    assert "install uju again" in check.message
    assert report.facts["ziglang"] is None
    assert report.exit_code == 0


@pytest.mark.parametrize(
    ("module", "name", "value", "word"),
    [
        ("sys", "platform", "darwin", "platform: darwin"),
        ("sysconfig", "get_platform", lambda: "win-arm64", "Python: win-arm64"),
    ],
)
def test_a_machine_that_cannot_build_the_engine_fails(monkeypatch, module, name, value, word) -> None:
    """엔진을 빌드할 수 없는 운영체제나 Python 에서는 컴파일러가 설치돼 있어도 `[error]` 입니다."""
    monkeypatch.setattr(getattr(toolchain, module), name, value)

    report = doctor.report()
    check = _by_name(report, "compiler")
    assert check.status == doctor.ERROR
    assert word in check.message
    assert "Windows and Linux" in check.message
    assert report.exit_code == 1


# =============================================================================
# 점검의 이름
# =============================================================================
def test_the_check_names_are_fixed() -> None:
    assert _names(doctor.report()) == BASE_CHECKS


def test_every_check_carries_a_known_status_and_a_message() -> None:
    for check in doctor.report().checks:
        assert check.status in (doctor.OK, doctor.INFO, doctor.WARNING, doctor.ERROR)
        assert check.message.strip()


# =============================================================================
# 출력
# =============================================================================
def test_it_runs_where_there_is_no_configuration(tmp_path, monkeypatch, capsys) -> None:
    """`uju.toml` 이 없어도 실행합니다."""
    work = tmp_path / "nowhere"
    work.mkdir()
    monkeypatch.chdir(work)

    assert cli_main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Cache root:" in out
    assert "[done] " in out and " checks: " in out


def test_the_summary_line_says_it_failed_when_the_machine_cannot_work(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cacheroot, "_is_writable", lambda path: False)

    assert cli_main(["doctor"]) == 1
    assert "[failed]" in capsys.readouterr().err


def test_the_cache_dir_flag_picks_the_root_to_look_at(tmp_path, capsys) -> None:
    """`--cache-dir` 로 점검할 폴더를 고릅니다."""
    assert cli_main(["doctor", "--cache-dir", str(tmp_path / "elsewhere")]) == 0
    assert str(tmp_path / "elsewhere") in capsys.readouterr().out


def test_json_is_one_document_with_the_same_exit_code(tmp_path, capsys) -> None:
    code = cli_main(["doctor", "--json", "--cache-dir", str(tmp_path / "flag")])
    captured = capsys.readouterr()

    document = json.loads(captured.out)  # stdout 에는 JSON 문서만 있습니다
    assert next(iter(document)) == "format_version" and document["format_version"] == JSON_FORMAT_VERSION
    assert document["exit_code"] == code == 0
    assert document["passed"] is True
    assert [item["name"] for item in document["items"]] == BASE_CHECKS
    assert document["facts"]["cache_root"] == str(tmp_path / "flag")
    assert document["facts"]["cache_source"] == "--cache-dir"
    assert document["facts"]["numpy"]
    # 사람이 읽는 줄은 stderr 에 출력합니다.
    assert "[done]" in captured.err


def test_json_carries_the_exit_code_when_the_machine_is_broken(monkeypatch, capsys) -> None:
    """종료 코드는 `--json` 과 무관하게 같고 문서에도 있습니다."""
    monkeypatch.setattr(cacheroot, "_is_writable", lambda path: False)

    code = cli_main(["doctor", "--json"])
    document = json.loads(capsys.readouterr().out)

    assert code == 1
    assert document["exit_code"] == 1
    assert document["passed"] is False
    assert [item["status"] for item in document["items"] if item["name"] == "cache_root"] == ["error"]


def test_every_check_item_has_a_name_status_and_message(tmp_path, capsys) -> None:
    """점검마다 `name`, `status`, `message` 가 있습니다."""
    cli_main(["doctor", "--json", "--cache-dir", str(tmp_path / "flag")])
    document = json.loads(capsys.readouterr().out)

    for item in document["items"]:
        assert {"name", "status", "message"} <= set(item)
        assert item["status"] in ("ok", "info", "warning", "error")
