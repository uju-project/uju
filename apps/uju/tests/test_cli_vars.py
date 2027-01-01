"""기록할 변수와 시점을 정하는 `--vars` 와 `[[run.vars]]` 를 확인합니다.

시점은 바로 앞의 이름 하나에만 적용합니다. 해석한 결과를 출력하므로 잘못 적은 것을 알 수 있습니다.
"""

from __future__ import annotations

import pytest

from uju import config as uju_config
from uju.build.vars import configured_vars, parse_vars


# =============================================================================
# 문법
# =============================================================================
def test_a_bare_name_is_the_valuation_date() -> None:
    """시점을 적지 않으면 0, 곧 평가 시점입니다."""
    assert parse_vars("LIABILITY") == [("LIABILITY", 0)]


def test_a_single_step_is_one_point_not_a_span() -> None:
    assert parse_vars("LIABILITY_STAT(12)") == [("LIABILITY_STAT", 12)]


def test_a_span_includes_both_ends() -> None:
    """`uju.toml` 의 `range = {start, end, step}` 처럼 양 끝을 포함합니다."""
    assert parse_vars("LIABILITY_STAT(0:120:12)") == [("LIABILITY_STAT", step) for step in range(0, 121, 12)]
    assert len(parse_vars("LIABILITY_STAT(0:120:12)")) == 11


def test_a_span_without_a_step_walks_by_one() -> None:
    assert parse_vars("A(3:6)") == [("A", 3), ("A", 4), ("A", 5), ("A", 6)]


def test_the_span_binds_to_the_name_right_before_it() -> None:
    """쉼표로 나눈 항목마다 시점을 따로 정합니다."""
    assert parse_vars("LIABILITY,LIABILITY_STAT(0:24:12)") == [
        ("LIABILITY", 0),
        ("LIABILITY_STAT", 0),
        ("LIABILITY_STAT", 12),
        ("LIABILITY_STAT", 24),
    ]


def test_duplicates_collapse_keeping_order() -> None:
    """같은 시점을 두 번 적으면 한 번만 기록합니다."""
    assert parse_vars("A,B,A,A(0)") == [("A", 0), ("B", 0)]


def test_nothing_given_is_an_empty_list() -> None:
    assert parse_vars(None) == []
    assert parse_vars("  ,  ") == []


@pytest.mark.parametrize(
    "text",
    ["A B", "A(", "A()", "1BAD", "A(-1)", "A(1:2:3:4)", "A(x:y)"],
)
def test_a_malformed_item_says_what_the_grammar_is(text: str) -> None:
    with pytest.raises(ValueError, match="NAME"):
        parse_vars(text)


def test_a_zero_step_is_refused(text: str = "A(0:10:0)") -> None:
    with pytest.raises(ValueError, match="step"):
        parse_vars(text)


def test_a_backwards_span_is_refused() -> None:
    with pytest.raises(ValueError, match="end"):
        parse_vars("A(10:0)")


# =============================================================================
# `--vars` 와 `uju.toml` 의 우선순위
# =============================================================================
@pytest.fixture()
def app_root(tmp_path):
    """`uju.toml` 이 있는 임시 작업 폴더입니다."""
    uju_config.set_config_path(tmp_path / "uju.toml")
    return tmp_path


def _write(app_root, text: str) -> None:
    (app_root / "uju.toml").write_text(text, encoding="utf-8")
    uju_config.reload()


def test_the_config_block_is_read(app_root) -> None:
    _write(app_root, '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n')
    specs = configured_vars()
    assert [(spec.name, spec.time_index) for spec in specs] == [("LIABILITY", 0)]


def test_the_cli_wins_over_the_config(app_root) -> None:
    """`--vars` 가 `[[run.vars]]` 보다 우선합니다. 설정 파일을 고치지 않고 다른 변수를 기록할 수 있습니다."""
    _write(app_root, '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n')
    specs = configured_vars("LIABILITY_STAT(0:24:12)")
    assert [(spec.name, spec.time_index) for spec in specs] == [
        ("LIABILITY_STAT", 0),
        ("LIABILITY_STAT", 12),
        ("LIABILITY_STAT", 24),
    ]


def test_nothing_anywhere_says_both_ways_to_fix_it(app_root) -> None:
    _write(app_root, "[build]\n")
    with pytest.raises(ValueError, match="--vars"):
        configured_vars()


def test_the_cli_and_the_toml_range_agree(app_root) -> None:
    """같은 변수와 시점은 `--vars` 로 적으나 `[[run.vars]]` 로 적으나 결과가 같습니다."""
    _write(
        app_root,
        '[[run.vars]]\nname = "LIABILITY_STAT"\nrange = { start = 0, end = 120, step = 12 }\n',
    )
    from_toml = configured_vars()
    from_cli = configured_vars("LIABILITY_STAT(0:120:12)")

    assert [(s.name, s.time_index) for s in from_toml] == [(s.name, s.time_index) for s in from_cli]


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("range = { start = 0, end = 12, step = 0 }", "run.vars[0].range.step in uju.toml must be 1 or more."),
        ("times = [0, -1]", "run.vars[0].times[1] in uju.toml must be"),
        ("range = { start = 5, end = 2 }", "run.vars[0].range.end in uju.toml must be start or more."),
    ],
)
def test_a_wrong_time_names_the_key_before_the_file(app_root, entry: str, message: str) -> None:
    """오류는 키의 전체 이름을 적고 그 뒤에 파일 이름을 적습니다."""
    _write(app_root, f'[[run.vars]]\nname = "X"\n{entry}\n')
    with pytest.raises(ValueError) as caught:
        configured_vars()
    assert message in str(caught.value)


def test_a_time_given_twice_in_the_config_is_kept_once(app_root) -> None:
    """한 변수의 블록 둘에서 시점이 겹치면 `--vars` 처럼 한 번만 남기고, 처음 적은 순서를 지킵니다."""
    _write(
        app_root,
        '[[run.vars]]\nname = "X"\ntime = 0\n\n'
        '[[run.vars]]\nname = "Y"\ntimes = [3, 3]\n\n'
        '[[run.vars]]\nname = "X"\nrange = { start = 0, end = 24, step = 12 }\n',
    )
    from_toml = configured_vars()
    from_cli = configured_vars("X(0),Y(3),Y(3),X(0:24:12)")

    assert [(s.name, s.time_index) for s in from_toml] == [("X", 0), ("Y", 3), ("X", 12), ("X", 24)]
    assert from_toml == from_cli
