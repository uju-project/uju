"""JSON 파일의 형식 버전을 검사하는 함수입니다. 버전이 다를 때 하는 일은 파일마다의 테스트가 확인합니다."""

from __future__ import annotations

import pytest

from uju.fileformat import FORMAT_VERSION_KEY, check_format_version


def test_the_expected_version_passes() -> None:
    assert check_format_version({FORMAT_VERSION_KEY: 1, "package": "mymodel"}, 1, "a/cache.entry.json") is None


@pytest.mark.parametrize(
    ("document", "shown"),
    [
        ({}, "missing"),
        ({"package": "mymodel"}, "missing"),
        ({"format_version": 2}, "2"),
        # 자료형도 검사합니다. 문자열 "1" 과 `true`(== 1)는 버전이 아닙니다.
        ({"format_version": "1"}, "'1'"),
        ({"format_version": True}, "True"),
        ({"format_version": None}, "None"),
        ([], "missing"),
    ],
)
def test_a_missing_or_unknown_version_names_the_path_the_value_and_the_expected_one(document, shown) -> None:
    message = check_format_version(document, 1, "out/shard.json")

    assert message is not None
    assert "out/shard.json" in message
    assert f"format_version {shown}" in message
    assert "this uju reads version 1" in message
