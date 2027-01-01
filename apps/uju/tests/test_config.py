from __future__ import annotations

import re
from pathlib import Path

import pytest

import uju
from uju import config as uju_config
from uju import configcheck, configfile, configmigrate
from uju.cli import config_cmd


@pytest.fixture()
def config_path(tmp_path):
    """임시 폴더의 `uju.toml` 을 쓰게 합니다."""
    path = tmp_path / "uju.toml"
    uju_config.set_config_path(path)
    return path


def test_template_slots_match_option_definitions() -> None:
    """템플릿의 항목과 `OPTIONS` 의 항목이 순서까지 같습니다."""
    slots = configfile.slots(configfile.template_text())

    assert slots == tuple(uju_config.split_key(path) for path in uju_config.OPTIONS)


def test_what_init_writes_is_already_current(config_path) -> None:
    """`uju init` 이 만든 설정은 지금 구조와 같습니다. 바로 점검해도 다르다고 나오지 않습니다."""
    config_path.write_text(config_cmd.render_config(), encoding="utf-8")
    uju_config.reload()

    assert config_cmd.check() == 0
    settings = uju_config.get_settings()
    assert (settings.build_dir, settings.run_out_dir) == ("build/default", "out")


def test_check_fails_when_file_missing(config_path) -> None:
    assert config_cmd.check() == 1


@pytest.mark.parametrize(
    ("value", "mark"),
    [
        ('"data\\policies"', "Unescaped '\\'"),  # `\p` 는 이스케이프가 아닙니다
        ('"C:\\Users\\me\\data"', "Invalid hex value"),  # `\U` 를 유니코드 이스케이프로 읽습니다
    ],
)
def test_a_double_quoted_backslash_path_gets_the_single_quote_hint(config_path, capsys, value, mark) -> None:
    """큰따옴표 안의 Windows 경로는 TOML 의 이스케이프로 읽혀 오류가 납니다. 오류에 작은따옴표로 적으라고 안내합니다."""
    from uju.cli.main import main

    config_path.write_text(f"[run]\npolicy_dir = {value}\n", encoding="utf-8")
    uju_config.reload()

    with pytest.raises(ValueError) as caught:
        uju_config.load_config()
    message = str(caught.value)
    assert message.startswith(f"Cannot read the config file ({config_path}): {mark}")
    assert message.endswith(f"\n  → {uju_config.PATH_QUOTE_HINT}")

    # CLI 는 traceback 대신 `[failed]` 와 안내를 출력하고 종료 코드 1 로 끝납니다.
    assert main(["-C", str(config_path.parent), "check"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("[failed] Cannot read the config file")
    assert "→ Write path values in single quotes" in captured.err and "Traceback" not in captured.err


def test_other_toml_errors_do_not_get_the_path_hint(config_path) -> None:
    """경로와 무관한 구문 오류에는 작은따옴표를 안내하지 않습니다."""
    config_path.write_text("[run\nvaluation_year = 2026\n", encoding="utf-8")
    uju_config.reload()

    with pytest.raises(ValueError) as caught:
        uju_config.load_config()
    assert "single quotes" not in str(caught.value)


#: 설정 파일 맨 앞에 BOM 이 붙는 저장 방식입니다. UTF-8 BOM 은 PowerShell 5.1 의 `Set-Content -Encoding UTF8`·메모장의
#: 「UTF-8(BOM)」, UTF-16 은 PowerShell 5.1 의 `>` 출력입니다.
BOM_ENCODED = [
    pytest.param(b"\xef\xbb\xbf", "utf-8", "Not read because the config file starts with a UTF-8 BOM", id="utf-8-bom"),
    pytest.param(b"", "utf-16", "Not read because the config file is encoded in UTF-16", id="utf-16"),
]

BOM_CONFIG = "[model]\npath = 'models/demo'\n\n[run]\nvaluation_year = 2026\nnum_scenarios = 2\n"


@pytest.mark.parametrize(("prefix", "encoding", "message"), BOM_ENCODED)
def test_a_config_saved_with_a_bom_stops_with_the_path_and_the_save_hint(
    config_path, capsys, prefix, encoding, message
) -> None:
    """BOM 이 있는 설정이면 중단하고, 경로와 「BOM 없는 UTF-8 로 저장」 안내를 적습니다.

    TOML 파서의 오류는 틀린 데가 없는 첫 줄을 가리키고, UTF-16 의 오류에는 파일 이름이 없습니다.
    """
    from uju.cli.main import main

    config_path.write_bytes(prefix + BOM_CONFIG.encode(encoding))
    uju_config.reload()

    with pytest.raises(ValueError) as caught:
        uju_config.load_config()
    assert str(caught.value) == f"{message} ({config_path})\n  → {uju_config.UTF8_SAVE_HINT}"
    with pytest.raises(ValueError, match=message):
        configcheck.check_config_drift()

    assert main(["-C", str(config_path.parent), "config", "check"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith(f"[failed] {message} ({config_path})")
    assert "Save it again as UTF-8 without BOM" in captured.err and "Traceback" not in captured.err


def test_a_config_that_is_not_utf8_names_the_file(config_path) -> None:
    """BOM 없이 다른 인코딩(cp949)으로 저장한 설정도 파일 경로와 저장 안내를 붙여 중단합니다."""
    config_path.write_bytes("[run]\nout_dir = '결과'\n".encode("cp949"))
    uju_config.reload()

    with pytest.raises(ValueError) as caught:
        uju_config.load_config()
    message = str(caught.value)
    assert message.startswith(f"The config file is not UTF-8 ({config_path}): ")
    assert message.endswith(f"\n  → {uju_config.UTF8_SAVE_HINT}")


@pytest.mark.parametrize(("prefix", "encoding", "message"), BOM_ENCODED)
def test_migrate_leaves_a_config_saved_with_a_bom_untouched(config_path, capsys, prefix, encoding, message) -> None:
    """BOM 이 있는 설정은 `migrate` 가 고치지 않습니다."""
    from uju.cli.main import main

    original = prefix + BOM_CONFIG.encode(encoding)
    config_path.write_bytes(original)
    uju_config.reload()

    assert main(["-C", str(config_path.parent), "config", "migrate"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith(f"[failed] {message} ({config_path})")
    assert "[done]" not in captured.out
    assert config_path.read_bytes() == original
    assert not list(config_path.parent.glob("uju-*.toml"))


@pytest.mark.parametrize(
    "original",
    [
        pytest.param("[run]\nnum_scenarios = 4\nnum_scenarios = 8\n", id="duplicate-key"),
        pytest.param(
            "[run]\ntable_dirs = [\n  'x',\n  'y'\nrun_ids = [5]\n\n[[run.vars]]\nname = 'A'\n", id="unclosed-array"
        ),
        pytest.param('[run]\ntable_dirs = ["C:\\Users\\me\\tables"]\n', id="double-quoted-backslash"),
    ],
)
def test_migrate_refuses_a_config_that_toml_cannot_read(config_path, capsys, original) -> None:
    """TOML 로 읽을 수 없는 설정은 `migrate` 가 고치지 않고 종료 코드 1 입니다. 문구는 다른 명령과 같습니다.

    옮긴 값을 확인할 수 없습니다. 같은 키가 두 번 있으면 하나가 없어질 수 있습니다.
    """
    from uju.cli.main import main

    config_path.write_text(original, encoding="utf-8")
    uju_config.reload()
    with pytest.raises(ValueError) as caught:
        uju_config.load_config()

    assert main(["-C", str(config_path.parent), "config", "migrate"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith(f"[failed] {caught.value}")
    assert "[done]" not in captured.out
    assert config_path.read_text(encoding="utf-8") == original
    assert not list(config_path.parent.glob("uju-*.toml"))


#: 사용자가 직접 쓴 최소 설정입니다. 주석이 없어 템플릿과 서식이 다르지만 값은 모두 맞습니다.
HANDWRITTEN_CONFIG = """[build]
dir = 'build/default'

[run]
valuation_year = 2026
valuation_month = 1
projection_months = 12
table_dirs = ['data/tables']
policy_dir = 'data/policies'
out_dir = 'out'
num_scenarios = 1
run_ids = [1]

[[run.vars]]
name = "RESERVE"
times = [0, 6]
"""


def test_a_handwritten_config_passes_check_with_a_note_about_its_format(config_path, capsys) -> None:
    """서식이 템플릿과 달라도 값이 맞으면 `[info]` 를 출력하고 종료 코드 0 입니다.

    `uju config migrate` 로 다시 쓰면 `[ok]` 입니다.
    """
    config_path.write_text(HANDWRITTEN_CONFIG, encoding="utf-8")
    uju_config.reload()
    drift = configcheck.check_config_drift()
    assert drift.structure_changed and not drift.unknown

    assert config_cmd.check() == 0
    captured = capsys.readouterr()
    assert "[info]" in captured.out and "config migrate" in captured.out
    assert "[error]" not in captured.err and "[ok]" not in captured.out
    settings = uju_config.get_settings()
    assert (settings.run_valuation_year, settings.run_num_scenarios, settings.run_out_dir) == (2026, 1, "out")

    assert config_cmd.migrate() == 0
    capsys.readouterr()
    assert config_cmd.check() == 0
    assert "[ok]" in capsys.readouterr().out


def test_an_unknown_option_is_the_only_config_gate(config_path, capsys) -> None:
    """정의에 없는 항목은 아무도 읽지 않으므로 `[error]` 와 종료 코드 1 입니다."""
    config_path.write_text(
        HANDWRITTEN_CONFIG.replace("run_ids = [1]\n", "run_ids = [1]\nvaluation_yaer = 2026\n"), encoding="utf-8"
    )
    uju_config.reload()

    assert config_cmd.check() == 1
    captured = capsys.readouterr()
    assert "[error]" in captured.err and "[run] valuation_yaer" in captured.err
    assert "[info]" not in captured.out


@pytest.mark.parametrize(
    "command",
    [["run", "--policies", "0:2"], ["retry", "out"], ["inspect", "policy", "0"]],
    ids=["run", "retry", "inspect-policy"],
)
def test_commands_that_read_the_run_input_stop_on_an_unknown_option(config_path, capsys, command) -> None:
    """실행 입력을 읽는 명령은 계산하기 전에 `config check` 와 같은 목록으로 중단합니다.

    `num_scenarios` 를 `num_scenario` 로 잘못 적으면 그 값은 쓰이지 않고 시나리오 1개로 계산하게 됩니다.
    """
    from uju.cli.main import main

    config_path.write_text(
        HANDWRITTEN_CONFIG.replace("run_ids = [1]\n", "run_ids = [1]\nnum_scenario = 4\n"), encoding="utf-8"
    )
    uju_config.reload()

    assert main(["-C", str(config_path.parent), *command]) == 1
    err = capsys.readouterr().err
    assert f"[failed] The config file has entries that are not defined: {config_path}" in err
    assert "  - [run] num_scenario\n" in err


#: `[[run.vars]]` 와 그 `range` 에 정의에 없는 키가 있는 설정입니다. `stpe` 는 `step` 을 잘못 적은 것입니다.
VARS_TYPO_CONFIG = HANDWRITTEN_CONFIG.replace(
    'name = "RESERVE"\ntimes = [0, 6]\n',
    'name = "RESERVE"\nrange = { start = 0, end = 24, stpe = 12 }\ntme = 0\n',
)


def test_an_unknown_key_inside_run_vars_is_a_config_gate(config_path, capsys) -> None:
    """`[[run.vars]]` 안의 키도 정의에 없으면 `[error]` 와 종료 코드 1 입니다.

    `stpe = 12` 를 받으면 기본값 1 로 모든 시점을 기록하게 됩니다. `config migrate` 는 이 블록의 안을 고치지 않으므로
    권하지 않습니다.
    """
    config_path.write_text(VARS_TYPO_CONFIG, encoding="utf-8")
    uju_config.reload()

    assert configcheck.check_config_drift().unknown_vars == ("RESERVE: tme", "RESERVE: range.stpe")
    assert config_cmd.check() == 1
    err = capsys.readouterr().err
    assert "  - [[run.vars]] RESERVE: tme\n" in err and "  - [[run.vars]] RESERVE: range.stpe\n" in err
    assert "the keys of `range` are start, end, step" in err and "config migrate\n" not in err


def test_run_stops_on_an_unknown_key_inside_run_vars(config_path, capsys) -> None:
    """`uju run` 도 계산하기 전에 같은 목록으로 중단합니다."""
    from uju.cli.main import main

    config_path.write_text(VARS_TYPO_CONFIG, encoding="utf-8")
    uju_config.reload()

    assert main(["-C", str(config_path.parent), "run", "--policies", "0:2"]) == 1
    err = capsys.readouterr().err
    assert f"[failed] The config file has entries that are not defined: {config_path}" in err
    assert "  - [[run.vars]] RESERVE: range.stpe\n" in err


def test_the_run_vars_keys_are_the_ones_the_reader_reads(config_path) -> None:
    """`config check` 가 아는 키는 `uju.build.vars` 가 읽는 키와 같습니다."""
    from uju.build import vars as build_vars

    config_path.write_text(
        HANDWRITTEN_CONFIG.replace(
            "times = [0, 6]\n",
            'times = [0, 6]\n\n[[run.vars]]\nname = "A"\ntime = 1\n\n'
            '[[run.vars]]\nname = "B"\nrange = { start = 0, end = 4, step = 2 }\n',
        ),
        encoding="utf-8",
    )
    uju_config.reload()

    assert configcheck.check_config_drift().unknown_vars == ()
    assert build_vars.configured_vars() == [("RESERVE", 0), ("RESERVE", 6), ("A", 1), ("B", 0), ("B", 2), ("B", 4)]


def test_migrate_preserves_values_and_warns_about_unknown(config_path, capsys) -> None:
    config_path.write_text(
        '[build]\nmodel = "mymodel"\nold_key = "버려질 값"\n\n[run]\nvaluation_year = 2026\n',
        encoding="utf-8",
    )

    assert config_cmd.migrate() == 0

    settings = uju_config.get_settings()
    assert settings.run_valuation_year == 2026
    # 정의에 없는 항목은 옮기지 않고, 백업 파일에 남았다고 stderr 에 `[warning]` 으로 알립니다.
    assert "old_key" in capsys.readouterr().err
    assert "old_key" not in config_path.read_text(encoding="utf-8")
    assert list(config_path.parent.glob("uju-*.toml"))
    # 옮긴 설정은 지금 구조와 같으므로 점검을 통과합니다.
    assert config_cmd.check() == 0


def test_migrate_says_that_the_users_own_comments_live_only_in_the_backup(config_path, capsys) -> None:
    """`migrate` 는 값을 옮기고 주석은 템플릿의 것으로 바꿉니다. 사용자가 적은 주석이 백업에만 남는다고 알립니다."""
    config_path.write_text(
        "# 내가 단 메모: 검토용\n[run]\nvaluation_year = 2026  # 이 줄도 내 것\n",
        encoding="utf-8",
    )

    assert config_cmd.migrate() == 0

    out = capsys.readouterr().out
    assert "[info] 1 comment lines outside the template stay only in the backup" in out
    assert "내가 단 메모" not in config_path.read_text(encoding="utf-8")
    assert "내가 단 메모" in next(iter(config_path.parent.glob("uju-*.toml"))).read_text(encoding="utf-8")


def test_migrate_says_nothing_about_comments_when_none_were_lost(config_path, capsys) -> None:
    """템플릿의 주석만 있던 파일이면 알리지 않습니다."""
    config_path.write_text('[build]\nmodel = "mymodel"\n\n[run]\nvaluation_year = 2026\n', encoding="utf-8")

    assert config_cmd.migrate() == 0
    assert "outside the template" not in capsys.readouterr().out


def test_dropped_comments_counts_only_lines_the_new_body_lost() -> None:
    """위치만 바뀐 주석은 없어진 것으로 세지 않습니다."""
    assert configmigrate.lost_comment_lines("# 메모\nx = 1\n", "x = 1\n") == 1
    assert configmigrate.lost_comment_lines("# 메모\nx = 1\n", "y = 0\n  # 메모\nx = 1\n") == 0
    assert configmigrate.lost_comment_lines("x = 1\n", "# 새 주석\nx = 1\n") == 0


def test_migrate_without_file_points_at_init(config_path, capsys) -> None:
    """옮길 파일이 없으면 종료 코드 1 입니다. 2 는 argparse 의 사용법 오류에만 씁니다."""
    assert config_cmd.migrate() == 1
    captured = capsys.readouterr()
    assert "[error]" in captured.err and "config init" in captured.err
    assert "[error]" not in captured.out
    assert not config_path.exists()


def test_settings_reject_a_malformed_slice(config_path) -> None:
    """잘못된 구간은 설정을 읽을 때 중단합니다."""
    config_path.write_text("[run]\npolicies = [10, 10]\n", encoding="utf-8")

    with pytest.raises(ValueError, match="policies"):
        uju_config.get_settings()


def test_show_marks_value_source(config_path, capsys) -> None:
    config_path.write_text('[build]\ndir = "data/model"\n', encoding="utf-8")

    assert config_cmd.show() == 0

    lines = {line.split()[0]: line for line in capsys.readouterr().out.splitlines() if line.startswith("  ")}
    assert "uju.toml" in lines["dir"]
    assert "default" in lines["products"]


# =============================================================================
# 정의에 없는 `[build]` 항목
# =============================================================================
@pytest.mark.parametrize("name", ["engine", "fastmath", "boundscheck", "unit_kernels"])
def test_a_removed_engine_knob_is_not_carried_over_by_migrate(config_path, capsys, name) -> None:
    """`migrate` 는 정의에 없는 `[build]` 항목을 옮기지 않고 알립니다."""
    config_path.write_text(f'[build]\ndir = "data/model"\n{name} = 1\n', encoding="utf-8")
    uju_config.reload()

    assert config_cmd.migrate() == 0
    assert f"{name} =" not in config_path.read_text(encoding="utf-8")
    assert "not defined" in capsys.readouterr().err


VARS_TEXT = (
    '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n\n[[run.vars]]\nname = "LIABILITY_STAT"\ntimes = [0, 3, 6, 9, 12]\n'
)


def test_array_blocks_are_separated_from_scalar_values() -> None:
    """`[[...]]` 안의 키는 설정 항목이 아니라 블록의 원문으로만 읽습니다."""
    text = f'[model]\npackage = "mymodel"\n\n{VARS_TEXT}'

    assert configfile.active_values(text) == {("model", "package"): '"mymodel"'}

    blocks = configfile.array_blocks(text)
    assert [block.section for block in blocks] == ["run.vars", "run.vars"]
    assert blocks[0].text == '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n'
    assert "times = [0, 3, 6, 9, 12]" in blocks[1].text


def test_a_multi_line_array_keeps_its_shape(config_path) -> None:
    """항목마다 줄을 나눠 적은 배열은 `migrate` 가 그 모양 그대로 옮깁니다."""
    body = r"""table_dirs = [
    '\\server\data\tables',
    '\\server\data\scenarios',
]"""
    seeded = "table_dirs = [\n    'data/tables',\n    'data/scenarios',\n]"
    text = config_cmd.render_config()
    assert seeded in text
    config_path.write_text(text.replace(seeded, body), encoding="utf-8")
    uju_config.reload()

    # 작은따옴표 안의 백슬래시는 그대로 읽습니다.
    assert uju_config.get_settings().run_table_dirs == (
        r"\\server\data\tables",
        r"\\server\data\scenarios",
    )
    assert config_cmd.check() == 0
    # 옮긴 뒤에도 줄이 나뉘어 있습니다.
    config_cmd.migrate()
    assert body in config_path.read_text(encoding="utf-8")


def test_a_multi_line_array_does_not_swallow_the_next_option(config_path) -> None:
    """여러 줄 배열의 다음 항목도 읽습니다."""
    text = "[run]\ntable_dirs = [\n    'a',\n    'b',\n]\nnum_scenarios = 4\n"

    values = configfile.active_values(text)

    assert values[("run", "num_scenarios")] == "4"
    assert values[("run", "table_dirs")] == "[\n    'a',\n    'b',\n]"
    assert ("run", "num_scenarios") in configfile.slots(text)


def test_what_init_writes_uses_literal_strings_for_paths() -> None:
    """`uju init` 은 경로를 작은따옴표로 씁니다. 큰따옴표 안의 `\\\\server\\share` 는 잘못된 이스케이프입니다."""
    text = config_cmd.render_config()

    for line in ("dir = 'build/default'", "policy_dir = 'data/policies'", "out_dir = 'out'"):
        assert line in text
    assert "table_dirs = [\n    'data/tables',\n    'data/scenarios',\n]" in text


def test_template_example_blocks_are_not_scalar_slots() -> None:
    """템플릿의 주석인 `# [[run.vars]]` 예시는 설정 항목이 아닙니다."""
    text = configfile.template_text()

    assert ("build", "name") not in configfile.slots(text)
    # 주석이므로 블록도 아닙니다.
    assert configfile.array_blocks(text) == ()


def test_migrate_preserves_run_vars(config_path) -> None:
    """`migrate` 는 기록 변수를 원문 그대로 옮깁니다."""
    config_path.write_text(f'[build]\ndir = "data/model"\n\n{VARS_TEXT}', encoding="utf-8")

    assert config_cmd.migrate() == 0

    text = config_path.read_text(encoding="utf-8")
    # 템플릿에도 주석인 예시가 있으므로 주석이 아닌 블록만 비교합니다.
    assert [block.text for block in configfile.array_blocks(text)] == [
        '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n',
        '[[run.vars]]\nname = "LIABILITY_STAT"\ntimes = [0, 3, 6, 9, 12]\n',
    ]
    # 옮긴 설정은 지금 구조와 같으므로 점검을 통과합니다.
    assert config_cmd.check() == 0
    assert config_cmd.migrate() == 0

    assert [entry["name"] for entry in uju_config.run_vars()] == [
        "LIABILITY",
        "LIABILITY_STAT",
    ]


def test_the_old_build_vars_block_is_refused_with_the_fix(config_path) -> None:
    """`[[build.vars]]` 는 `[[run.vars]]` 로 바뀌었으므로 읽지 않고 중단합니다."""
    config_path.write_text('[[build.vars]]\nname = "LIABILITY"\ntime = 0\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"renamed to \[\[run\.vars\]\]"):
        uju_config.run_vars()


def test_migrate_renames_the_old_build_vars_block(config_path) -> None:
    """`uju config migrate` 가 `[[build.vars]]` 의 머리만 `[[run.vars]]` 로 고쳐 쓰고, 그 뒤 기록 변수를 읽습니다."""
    config_path.write_text('[[build.vars]]\nname = "LIABILITY"\ntime = 0\n', encoding="utf-8")
    assert config_cmd.check() == 1
    assert config_cmd.migrate() == 0
    blocks = configfile.array_blocks(config_path.read_text(encoding="utf-8"))
    assert [block.text for block in blocks] == ['[[run.vars]]\nname = "LIABILITY"\ntime = 0\n']
    assert config_cmd.check() == 0
    assert [entry["name"] for entry in uju_config.run_vars()] == ["LIABILITY"]


def test_the_old_build_vars_block_is_refused_with_what_migrate_does(config_path, capsys) -> None:
    """`[[build.vars]]` 의 안내에는 `migrate` 가 이름을 바꿔 쓴다고 적습니다."""
    config_path.write_text(
        '[run]\nnum_scenarios = 2\n\n[[build.vars]]\nname = "LIABILITY"\ntime = 0\n', encoding="utf-8"
    )
    uju_config.reload()

    with pytest.raises(ValueError) as caught:
        configcheck.require_known_entries()
    assert str(caught.value).splitlines()[1:] == [
        "  - [[build.vars]]; renamed to [[run.vars]] (migrate fixes it)",
        "  → `uv run uju config migrate` rewrites the block headers under the new name (entry contents unchanged).",
    ]

    assert config_cmd.check() == 1
    err = capsys.readouterr().err
    assert "stay only in the backup" not in err and "init --force" not in err
    assert (
        "  - Rewrite renamed blocks under their new names (entry contents unchanged): uv run uju config migrate" in err
    )


def test_a_renamed_block_and_an_unknown_entry_each_get_their_own_hint(config_path, capsys) -> None:
    """이름이 바뀐 블록과 정의에 없는 항목이 함께 있으면 안내를 따로 적습니다."""
    config_path.write_text(
        '[run]\nnum_scenario = 2\n\n[[build.vars]]\nname = "LIABILITY"\ntime = 0\n\n[[build.extra]]\nname = "X"\n',
        encoding="utf-8",
    )
    uju_config.reload()

    with pytest.raises(ValueError) as caught:
        configcheck.require_known_entries()
    assert str(caught.value).splitlines()[-2:] == [
        (
            "  → Fix the name if it is a typo, or delete the entry if it is unused. `uv run uju config migrate` keeps the "
            "values and drops undefined entries (they stay only in the backup)."
        ),
        "  → `uv run uju config migrate` rewrites the block headers under the new name (entry contents unchanged).",
    ]

    assert config_cmd.check() == 1
    err = capsys.readouterr().err
    assert (
        "  - Update to the current structure and keep the values (undefined entries stay only in the backup): uv run uju config migrate"
        in err
    )
    assert (
        "  - Rewrite renamed blocks under their new names (entry contents unchanged): uv run uju config migrate" in err
    )


def test_check_reports_an_array_block_outside_the_definition(config_path, capsys) -> None:
    """정의에 없는 `[[섹션]]` 도 `[error]` 로 알립니다."""
    config_path.write_text(
        '[build]\ndir = "data/model"\n\n[[build.extra]]\nname = "LIABILITY"\ntime = 0\n',
        encoding="utf-8",
    )
    uju_config.reload()

    assert config_cmd.check() == 1
    assert "[[build.extra]]" in capsys.readouterr().err

    # `migrate` 는 그 블록을 옮기지 않고 백업에 남았다고 알립니다.
    assert config_cmd.migrate() == 0
    assert "[[build.extra]]" in capsys.readouterr().err
    assert "build.extra" not in config_path.read_text(encoding="utf-8")
    assert config_cmd.check() == 0


# =============================================================================
# [run.axes]
# =============================================================================
def test_run_axes_is_a_free_table_outside_the_options(config_path) -> None:
    """키는 모델이 선언한 축의 이름이므로 `OPTIONS` 에 없습니다. `migrate` 는 원문 그대로 옮깁니다."""
    from uju.run import job as runjob

    config_path.write_text(
        '[build]\ndir = "data/model"\n\n[run]\nnum_scenarios = 2\n\n[run.axes]\nFUND_COUNT = 1\nOTHER = 3\n',
        encoding="utf-8",
    )
    uju_config.reload()

    assert uju_config.run_axes() == {"FUND_COUNT": 1, "OTHER": 3}
    assert runjob.root_job()["axes"] == {"FUND_COUNT": 1, "OTHER": 3}
    # 설정 항목으로 읽지 않으므로 정의에 없는 항목이 아닙니다.
    text = config_path.read_text(encoding="utf-8")
    assert ("run.axes", "FUND_COUNT") not in configfile.active_values(text)
    assert [block.section for block in configfile.array_blocks(text)] == ["run.axes"]


def test_migrate_preserves_run_axes(config_path) -> None:
    config_path.write_text(
        f'[build]\ndir = "data/model"\n\n[run]\nnum_scenarios = 2\n\n[run.axes]\nFUND_COUNT = 1\n\n{VARS_TEXT}',
        encoding="utf-8",
    )

    assert config_cmd.migrate() == 0

    text = config_path.read_text(encoding="utf-8")
    # 템플릿의 `# [run.axes]` 예시가 있는 곳에 쓰고 예시는 지웁니다.
    assert "# [run.axes]" not in text and "# NUM_FUNDS = 1\n" not in text
    assert text.index("[run.axes]\nFUND_COUNT = 1\n") < text.index("[[run.vars]]")
    assert [block.text for block in configfile.array_blocks(text)] == [
        "[run.axes]\nFUND_COUNT = 1\n",
        '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n',
        '[[run.vars]]\nname = "LIABILITY_STAT"\ntimes = [0, 3, 6, 9, 12]\n',
    ]
    assert config_cmd.check() == 0
    assert uju_config.run_axes() == {"FUND_COUNT": 1}
    assert uju_config.get_settings().run_num_scenarios == 2


def test_run_axes_without_the_table_is_empty(config_path) -> None:
    from uju.run import job as runjob

    config_path.write_text("[run]\nnum_scenarios = 2\n", encoding="utf-8")
    uju_config.reload()
    assert uju_config.run_axes() == {}
    assert "axes" not in runjob.root_job()


@pytest.mark.parametrize("bad", ["0", "-1", "true", "2.5", '"2"'])
def test_run_axes_rejects_a_bad_width(config_path, bad) -> None:
    config_path.write_text(f"[run.axes]\nFUND_COUNT = {bad}\n", encoding="utf-8")
    uju_config.reload()
    with pytest.raises(ValueError, match="an integer of 1 or more"):
        uju_config.run_axes()


@pytest.mark.parametrize("bad", ["0", "-1"])
def test_a_valuation_year_below_one_is_refused_with_the_file_name(config_path, bad) -> None:
    """0 이하의 연도는 설정을 읽을 때 거절합니다. 그러지 않으면 `uju check` 를 지나 실행에서 모델을 만들다 멈춥니다."""
    config_path.write_text(f"[run]\nvaluation_year = {bad}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[run\] valuation_year: .* \(expected an integer of 1 or more\)"):
        uju_config.reload()
        uju_config.get_settings()


@pytest.mark.parametrize("bad", ["tables/run_settings", "/abs/run_settings", ".", ".."])
def test_a_path_as_the_global_table_name_is_refused_with_the_file_name(config_path, bad) -> None:
    """표의 이름 자리에 경로를 적으면 설정을 읽을 때 거절합니다. 그러지 않으면 `uju check` 를 지나 실행에서 멈춥니다."""
    config_path.write_text(f"[run]\nglobal_table_name = '{bad}'\n", encoding="utf-8")
    with pytest.raises(
        ValueError, match=r"\[run\] global_table_name: .* \(expected a table name, not a folder or a path\)"
    ):
        uju_config.reload()
        uju_config.get_settings()


@pytest.mark.parametrize("name", ["run_settings", "run_settings.parquet", ""])
def test_a_global_table_name_is_read_as_written(config_path, name) -> None:
    config_path.write_text(f"[run]\nglobal_table_name = '{name}'\n", encoding="utf-8")
    uju_config.reload()
    assert uju_config.get_settings().run_global_table_name == name


def test_a_name_given_twice_in_a_list_is_kept_once(config_path) -> None:
    """문자 배열의 같은 값은 정수 배열(`run_ids`)처럼 한 번만 남깁니다. 집계 컬럼이 겹치면 산출물의 인덱스가 겹칩니다."""
    config_path.write_text("[run]\ngroup_by = ['plan', 'region', 'plan']\ntable_dirs = ['a', 'a']\n", encoding="utf-8")
    uju_config.reload()
    settings = uju_config.get_settings()
    assert settings.run_group_by == ("plan", "region")
    assert settings.run_table_dirs == ("a",)


# =============================================================================
# [run.params]
# =============================================================================
def test_run_params_is_a_free_table_outside_the_options(config_path) -> None:
    """키는 모델이 `run_param()` 으로 선언한 이름입니다. `[run.axes]` 처럼 원문 그대로 옮깁니다."""
    from uju.run import job as runjob

    config_path.write_text(
        '[run]\nnum_scenarios = 2\n\n[run.params]\nYEAR_END_MONTH = 3\nRATE = 0.5\nLABEL = "NB"\n',
        encoding="utf-8",
    )
    uju_config.reload()

    assert uju_config.run_params() == {"YEAR_END_MONTH": 3, "RATE": 0.5, "LABEL": "NB"}
    assert runjob.root_job()["params"] == {"YEAR_END_MONTH": 3, "RATE": 0.5, "LABEL": "NB"}
    text = config_path.read_text(encoding="utf-8")
    assert ("run.params", "YEAR_END_MONTH") not in configfile.active_values(text)
    assert [block.section for block in configfile.array_blocks(text)] == ["run.params"]


def test_migrate_preserves_run_params(config_path) -> None:
    config_path.write_text(
        f'[build]\ndir = "data/model"\n\n[run]\nnum_scenarios = 2\n\n[run.axes]\nFUND_COUNT = 1\n\n'
        f"[run.params]\nYEAR_END_MONTH = 3\n\n{VARS_TEXT}",
        encoding="utf-8",
    )

    assert config_cmd.migrate() == 0

    text = config_path.read_text(encoding="utf-8")
    # 템플릿의 `# [run.params]` 예시가 있는 곳에 쓰고 예시는 지웁니다.
    assert "# [run.params]" not in text and "# year_end_month = 12\n" not in text
    assert (
        text.index("[run.axes]\nFUND_COUNT = 1\n")
        < text.index("[run.params]\nYEAR_END_MONTH = 3\n")
        < text.index("[[run.vars]]")
    )
    assert config_cmd.check() == 0
    assert uju_config.run_params() == {"YEAR_END_MONTH": 3}
    assert uju_config.run_axes() == {"FUND_COUNT": 1}


def test_run_params_without_the_table_is_empty(config_path) -> None:
    from uju.run import job as runjob

    config_path.write_text("[run]\nnum_scenarios = 2\n", encoding="utf-8")
    uju_config.reload()
    assert uju_config.run_params() == {}
    assert "params" not in runjob.root_job()


@pytest.mark.parametrize("bad", ["true", "[1, 2]", "{ a = 1 }"])
def test_run_params_rejects_a_non_scalar_value(config_path, bad) -> None:
    config_path.write_text(f"[run.params]\nYEAR_END_MONTH = {bad}\n", encoding="utf-8")
    uju_config.reload()
    with pytest.raises(ValueError, match="one integer, float or string"):
        uju_config.run_params()


def test_template_params_example_is_not_a_scalar_slot() -> None:
    text = configfile.template_text()
    assert ("run.params", "year_end_month") not in configfile.slots(text)
    assert ("run", "year_end_month") not in configfile.slots(text)


def test_template_axes_example_is_not_a_scalar_slot() -> None:
    """템플릿의 주석인 `# [run.axes]` 예시 안의 `# NUM_FUNDS = 1` 은 설정 항목이 아닙니다."""
    text = configfile.template_text()
    assert ("run.axes", "NUM_FUNDS") not in configfile.slots(text)
    assert ("run", "NUM_FUNDS") not in configfile.slots(text)
    assert configfile.array_blocks(text) == ()


def test_a_block_ends_at_a_blank_line() -> None:
    """빈 줄 뒤의 주석은 블록에 넣지 않습니다.

    `[run.axes]` 다음에는 템플릿의 다음 절이 있습니다. 그 설명을 블록에 넣으면 `migrate` 할 때마다 설명이 늘어납니다.
    """
    text = (
        "[run]\nnum_scenarios = 2\n\n"
        "[run.axes]\nFUND_COUNT = 1\n# 표 안의 주석은 남습니다\n\n"
        '# 다음 절의 안내\n# [[run.vars]]\n# name = "X"\n'
    )
    assert [block.text for block in configfile.array_blocks(text)] == [
        "[run.axes]\nFUND_COUNT = 1\n# 표 안의 주석은 남습니다\n",
    ]


def test_render_puts_a_free_table_at_its_template_example() -> None:
    """`[run.axes]` 는 템플릿의 `# [run.axes]` 예시가 있는 곳에 씁니다. 예시가 없는 블록은 끝에 씁니다."""
    known = uju_config.option_keys()
    axes = configfile.Block("run.axes", "[run.axes]\nFUND_COUNT = 8\n")
    text = configfile.render({}, known, (axes,))
    assert "# [run.axes]" not in text and "# NUM_FUNDS = 1\n" not in text
    assert text.index("[run.axes]\nFUND_COUNT = 8\n") < text.index("# [[run.vars]]")

    var = configfile.Block("run.vars", '[[run.vars]]\nname = "X"\ntime = 0\n')
    text = configfile.render({}, known, (var,))
    assert text.endswith('[[run.vars]]\nname = "X"\ntime = 0\n')


def test_the_template_model_path_example_is_the_one_the_readme_shows() -> None:
    """템플릿의 `[model] path` 예시는 README 의 예시와 같은 버전 폴더입니다.

    `uju publish --out <폴더>` 는 `<폴더>\\<버전>\\` 을 만듭니다.
    """
    example = re.compile(r"^# path = '([^']+)'", re.MULTILINE)
    template = example.findall(configfile.template_text())
    readme_text = (Path(uju.__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
    readme = example.findall(readme_text)

    assert len(template) == 1 and readme, (template, readme)
    assert template[0] == readme[0]


# =============================================================================
# 같은 값을 다르게 적은 TOML
# =============================================================================
#: `range` 를 하위 표로 적은 기록 변수입니다. tomlkit 이 dict 를 이렇게 씁니다.
RANGE_SUBTABLE_CONFIG = HANDWRITTEN_CONFIG.replace(
    'name = "RESERVE"\ntimes = [0, 6]\n',
    'name = "RESERVE"\n[run.vars.range]\nstart = 0\nend = 12\nstep = 6\n',
)


def test_a_range_written_as_a_sub_table_is_not_an_unknown_entry(config_path, capsys) -> None:
    """`[[run.vars]]` 뒤의 `[run.vars.range]` 는 그 항목의 `range` 입니다."""
    from uju.build import vars as build_vars

    config_path.write_text(RANGE_SUBTABLE_CONFIG, encoding="utf-8")
    uju_config.reload()

    drift = configcheck.check_config_drift()
    assert (drift.unknown, drift.unknown_blocks, drift.unknown_vars) == ((), (), ())
    configcheck.require_known_entries()
    assert config_cmd.check() == 0
    assert build_vars.configured_vars() == [("RESERVE", 0), ("RESERVE", 6), ("RESERVE", 12)]

    # `migrate` 는 하위 표를 그 항목의 블록과 함께 옮깁니다.
    capsys.readouterr()
    assert config_cmd.migrate() == 0
    assert "not defined" not in capsys.readouterr().err
    uju_config.reload()
    assert uju_config.run_vars() == [{"name": "RESERVE", "range": {"start": 0, "end": 12, "step": 6}}]
    assert config_cmd.check() == 0


def test_a_sub_table_typo_inside_run_vars_is_still_reported(config_path) -> None:
    """하위 표 안의 잘못 적은 키도 정의에 없는 항목으로 알립니다."""
    config_path.write_text(RANGE_SUBTABLE_CONFIG.replace("step = 6", "stpe = 6"), encoding="utf-8")
    uju_config.reload()

    drift = configcheck.check_config_drift()
    assert (drift.unknown, drift.unknown_vars) == ((), ("RESERVE: range.stpe",))


def test_run_vars_written_inline_under_run_are_kept(config_path, capsys) -> None:
    """`[run]` 아래에 `vars = [...]` 로 적은 것은 `[[run.vars]]` 와 같습니다.

    점검을 통과하고, `migrate` 가 값을 옮깁니다.
    """
    config_path.write_text(
        HANDWRITTEN_CONFIG.split("\n[[run.vars]]")[0].replace(
            "run_ids = [1]\n",
            'run_ids = [1]\nvars = [{ name = "RESERVE", times = [0, 12] }, { name = "B", time = 1 }]\n',
        ),
        encoding="utf-8",
    )
    uju_config.reload()

    configcheck.require_known_entries()
    assert config_cmd.check() == 0

    capsys.readouterr()
    assert config_cmd.migrate() == 0
    assert "not defined" not in capsys.readouterr().err
    text = config_path.read_text(encoding="utf-8")
    assert text.endswith('[[run.vars]]\nname = "RESERVE"\ntimes = [0, 12]\n\n[[run.vars]]\nname = "B"\ntime = 1\n')
    uju_config.reload()
    assert uju_config.run_vars() == [{"name": "RESERVE", "times": [0, 12]}, {"name": "B", "time": 1}]
    assert config_cmd.check() == 0
    assert "[ok]" in capsys.readouterr().out


def test_run_axes_written_inline_under_run_go_to_the_template_example(config_path) -> None:
    """`[run]` 아래의 `axes = { ... }` 는 `[run.axes]` 와 같습니다.

    `migrate` 는 템플릿의 `# [run.axes]` 예시가 있는 곳에 표로 씁니다.
    """
    config_path.write_text("[run]\nnum_scenarios = 2\naxes = { FUND_COUNT = 1 }\n", encoding="utf-8")
    uju_config.reload()

    configcheck.require_known_entries()
    assert config_cmd.migrate() == 0
    text = config_path.read_text(encoding="utf-8")
    assert "[run.axes]\nFUND_COUNT = 1\n" in text and "# [run.axes]" not in text
    uju_config.reload()
    assert uju_config.run_axes() == {"FUND_COUNT": 1}
    assert config_cmd.check() == 0


def _template_with(after_example: str, line: str) -> str:
    """`uju init` 이 쓰는 본문의 주석 예시 줄 `after_example` 바로 아래에 활성 줄 `line` 을 넣습니다."""
    text = config_cmd.render_config()
    assert f"\n{after_example}\n" in text
    return text.replace(f"\n{after_example}\n", f"\n{after_example}\n{line}\n", 1)


def test_a_typo_below_a_commented_example_header_is_an_unknown_entry(config_path, capsys) -> None:
    """주석인 머리(`# [run.params]`) 아래의 줄은 `[run]` 의 키입니다. 잘못 적은 키면 정의에 없는 항목으로 알립니다."""
    config_path.write_text(_template_with("# year_end_month = 12", "num_scenario = 100"), encoding="utf-8")
    uju_config.reload()

    assert configcheck.check_config_drift().unknown == (("run", "num_scenario"),)
    assert config_cmd.check() == 1
    assert "  - [run] num_scenario\n" in capsys.readouterr().err


def test_an_axis_uncommented_below_its_example_header_is_refused(config_path) -> None:
    """`# [run.axes]` 아래에서 키 줄만 주석을 풀면 그 값은 `[run.axes]` 가 아니라 `[run] NUM_FUNDS` 입니다."""
    text = config_cmd.render_config().replace("\n# NUM_FUNDS = 1\n", "\nNUM_FUNDS = 1\n", 1)
    config_path.write_text(text, encoding="utf-8")
    uju_config.reload()

    assert uju_config.run_axes() == {}
    assert configcheck.check_config_drift().unknown == (("run", "NUM_FUNDS"),)
    with pytest.raises(ValueError, match="not defined"):
        configcheck.require_known_entries()


def test_migrate_keeps_a_value_written_below_a_commented_example_header(config_path, capsys) -> None:
    """`# [run.params]` 아래에 적은 `num_scenarios = 3` 은 `[run]` 의 값이므로 `migrate` 뒤에도 남습니다."""
    config_path.write_text(_template_with("# year_end_month = 12", "num_scenarios = 3"), encoding="utf-8")
    uju_config.reload()
    assert uju_config.get_settings().run_num_scenarios == 3

    assert config_cmd.migrate() == 0
    uju_config.reload()
    assert uju_config.get_settings().run_num_scenarios == 3
    assert config_cmd.check() == 0


def test_headers_with_a_trailing_comment_are_headers(config_path, capsys) -> None:
    """뒤에 주석이 있는 머리(`[[run.vars]]   # 기록 변수`)도 머리입니다."""
    config_path.write_text(
        "[run]          # 실행 입력\nvaluation_year = 2026\n\n[run.axes]\nFUND_COUNT = 1\n\n"
        '[[run.vars]]   # 기록 변수\nname = "LIABILITY"\ntime = 0\n',
        encoding="utf-8",
    )
    uju_config.reload()

    configcheck.require_known_entries()
    assert config_cmd.check() == 0
    assert config_cmd.migrate() == 0
    uju_config.reload()
    assert uju_config.get_settings().run_valuation_year == 2026
    assert uju_config.run_axes() == {"FUND_COUNT": 1}
    assert uju_config.run_vars() == [{"name": "LIABILITY", "time": 0}]


def test_keys_after_a_blank_line_stay_in_their_block() -> None:
    """빈 줄 뒤에 있는 키도 같은 블록의 항목으로 옮깁니다."""
    text = '[[run.vars]]\nname = "A"\n\n# 메모\ntime = 0\n\n# 다음 절의 안내\n'

    assert [block.text for block in configfile.array_blocks(text)] == ['[[run.vars]]\nname = "A"\n\n# 메모\ntime = 0\n']


def test_migrate_refuses_to_write_when_a_value_would_be_lost(config_path, capsys) -> None:
    """`migrate` 가 옮기지 못하는 값(점으로 이은 키)이 있으면 파일을 그대로 두고 종료 코드 1 입니다."""
    original = "[run]\nnum_scenarios = 2\naxes.FUND_COUNT = 1\n"
    config_path.write_text(original, encoding="utf-8")
    uju_config.reload()
    assert uju_config.run_axes() == {"FUND_COUNT": 1}

    assert config_cmd.migrate() == 1
    err = capsys.readouterr().err
    assert "[error] Migrating would lose or change some values, so" in err and "  - run.axes\n" in err
    assert config_path.read_text(encoding="utf-8") == original
    assert not list(config_path.parent.glob("uju-*.toml"))
