"""빌드의 지문을 확인합니다.

빌드에 영향을 주는 것이 바뀌면 지문이 바뀌고, 실행 입력이 바뀌면 지문이 그대로여야 합니다. 지문에 빠진 것이 있으면 이전
빌드로 틀린 값을 계산합니다.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

from uju import modelpackage
from uju.build import cache as buildcache


@pytest.fixture()
def model_src(tmp_path):
    """`.py` 둘과 하위 패키지 하나가 있는 모델 패키지입니다."""
    package = tmp_path / "mymodel"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("class Model:\n    pass\n", encoding="utf-8")
    (package / "records.py").write_text("X = 1\n", encoding="utf-8")
    (package / "sub" / "leaf.py").write_text("Y = 2\n", encoding="utf-8")
    return package


def _key(model_src: Path, **overrides) -> buildcache.BuildKey:
    base = buildcache.BuildKey(
        package="mymodel",
        sources=modelpackage.hash_sources(model_src),
        products=("ul",),
        outputs=("LIABILITY",),
    )
    return replace(base, **overrides) if overrides else base


# =============================================================================
# 소스
# =============================================================================
def test_the_same_tree_gives_the_same_fingerprint(model_src) -> None:
    assert _key(model_src).fingerprint() == _key(model_src).fingerprint()


def test_one_changed_byte_changes_the_fingerprint(model_src) -> None:
    """모델 소스 한 글자를 바꾸면 지문이 바뀝니다."""
    before = _key(model_src).fingerprint()
    (model_src / "sub" / "leaf.py").write_text("Y = 3\n", encoding="utf-8")
    assert _key(model_src).fingerprint() != before


def test_a_touched_file_keeps_the_fingerprint(model_src) -> None:
    """파일의 수정 시각이 아니라 내용으로 계산합니다. 복사하면 수정 시각이 바뀝니다."""
    before = _key(model_src).fingerprint()
    target = model_src / "records.py"
    os.utime(target, (0, 0))
    assert _key(model_src).fingerprint() == before


def test_a_new_file_changes_the_fingerprint(model_src) -> None:
    before = _key(model_src).fingerprint()
    (model_src / "extra.py").write_text("Z = 0\n", encoding="utf-8")
    assert _key(model_src).fingerprint() != before


def test_caches_are_not_hashed(model_src) -> None:
    """`__pycache__` 는 복사되지 않으므로 빌드에 영향을 주지 않습니다."""
    before = _key(model_src).fingerprint()
    (model_src / "__pycache__").mkdir()
    (model_src / "__pycache__" / "x.pyc").write_bytes(b"junk")
    assert _key(model_src).fingerprint() == before


def test_a_subfolder_source_is_hashed(model_src) -> None:
    """하위 폴더의 소스는 모델의 것입니다."""
    before = _key(model_src).fingerprint()
    (model_src / "fast_ul").mkdir()
    (model_src / "fast_ul" / "helper.py").write_text("K = 1\n", encoding="utf-8")
    assert _key(model_src).fingerprint() != before


def test_the_relative_paths_are_posix(model_src) -> None:
    """경로를 `/` 로 적으므로 Windows 와 Linux 의 지문이 같습니다. 빌드를 노드에 복사할 수 있습니다."""
    names = [name for name, _ in modelpackage.hash_sources(model_src)]
    assert names == ["__init__.py", "records.py", "sub/leaf.py"]


# =============================================================================
# [build] 의 설정
# =============================================================================
@pytest.mark.parametrize(
    "overrides",
    [
        {"products": ("ul", "tl")},
        {"axes": (("NUM_FUNDS", 1),)},
        {"outputs": ("LIABILITY", "LIABILITY_STAT")},
        {
            "platform": "x86_64-windows-gnu:x86_64_v3"
            if "linux" in buildcache.platform_tag()
            else "x86_64-linux-gnu:x86_64_v3"
        },
        {"uju_version": "9.9.9"},
        {"uju_source": "0123456789abcdef"},
        {"package": "other"},
    ],
)
def test_every_build_knob_moves_the_fingerprint(model_src, overrides) -> None:
    """`[build]` 의 설정을 바꾸면 지문이 바뀝니다. 빠진 설정이 있으면 이전 빌드를 그대로 씁니다."""
    assert _key(model_src, **overrides).fingerprint() != _key(model_src).fingerprint()


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"products": ("ul", "tl")},
        {"axes": (("NUM_FUNDS", 1),)},
        {"outputs": ("LIABILITY", "LIABILITY_STAT")},
    ],
)
def test_the_payload_reads_back_into_the_same_key(model_src, overrides) -> None:
    """하위 빌드는 stdin 의 JSON 으로 키를 만듭니다. 같은 키와 같은 지문이어야 합니다."""
    import json

    key = _key(model_src, **overrides)
    again = buildcache.BuildKey.from_payload(json.loads(json.dumps(key.payload())))
    assert again == key
    assert again.fingerprint() == key.fingerprint()


def test_a_payload_missing_an_item_does_not_fall_back_to_a_default(model_src) -> None:
    """JSON 에 빠진 항목이 있으면 기본값으로 채우지 않고 중단합니다."""
    payload = _key(model_src, axes=(("NUM_FUNDS", 1),)).payload()
    del payload["axes"]
    with pytest.raises(KeyError):
        buildcache.BuildKey.from_payload(payload)


def test_the_outputs_are_a_set(model_src) -> None:
    """출력 이름의 순서와 중복은 지문을 바꾸지 않습니다. 기록하는 순서는 실행 입력 `vars` 가 정합니다."""
    a = _key(model_src).with_outputs(["A", "B"])
    b = _key(model_src).with_outputs(["B", "A", "B"])
    assert a == b
    assert a.outputs == ("A", "B")


def test_the_record_times_are_not_part_of_the_key() -> None:
    """기록할 시점은 지문에 들어가지 않습니다. 시점을 바꿔도 같은 빌드를 씁니다."""
    assert "variables" not in buildcache.BuildKey.__dataclass_fields__


def test_the_fingerprint_is_short_and_hex(model_src) -> None:
    """빌드 폴더의 경로가 길어지지 않도록 지문을 짧게 자릅니다."""
    value = _key(model_src).fingerprint()
    assert len(value) == buildcache.FINGERPRINT_LENGTH
    assert all(char in "0123456789abcdef" for char in value)


def test_the_uju_source_digest_is_the_default_and_short_hex() -> None:
    """uju 의 지문은 버전과 소스의 다이제스트로 계산합니다. 버전이 같아도 소스가 다르면 다릅니다."""
    value = buildcache.uju_source_digest()
    assert value == buildcache.uju_source_digest()
    assert len(value) == buildcache.FINGERPRINT_LENGTH
    assert all(char in "0123456789abcdef" for char in value)
    assert buildcache.BuildKey(package="m", sources=()).uju_source == value


def test_the_uju_source_digest_covers_the_whole_package_wherever_its_module_lives(monkeypatch) -> None:
    """지문은 `uju` 패키지의 모든 소스로 계산합니다. 지문을 계산하는 모듈의 위치와 무관합니다."""
    import uju

    root = Path(uju.__file__).resolve().parent
    monkeypatch.setattr(buildcache, "__file__", str(root / "build" / "cache.py"))
    assert buildcache.uju_package_dir() == root

    names = {name for name, _path in buildcache.uju_source_files()}
    # 최상위 모듈과 하위 패키지의 모듈이 모두 있어야 합니다.
    assert {"__init__.py", "fileformat.py", "build/cache.py", "build/vars.py", "cli/__init__.py"} <= names
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)


# =============================================================================
# 실행 입력은 지문에 없습니다
# =============================================================================
def test_run_inputs_are_not_part_of_the_key() -> None:
    """`BuildKey` 에는 실행 입력이 없습니다. 평가 시점, 표의 경로, 시나리오 구간을 바꿔도 같은 빌드를 씁니다.

    전체 시나리오 수는 C 코드의 메모리 배치를 정하므로 키에 있습니다(`BuildKey.num_scenarios`).
    """
    forbidden = {
        "valuation_year",
        "valuation_month",
        "projection_months",
        "global_table_name",
        "table_dirs",
        "run_ids",
        "policy_dir",
        "out_dir",
        "policies",
        "scenarios",
    }
    assert forbidden.isdisjoint(buildcache.BuildKey.__dataclass_fields__)


def test_the_payload_carries_no_absolute_paths(model_src) -> None:
    """지문이 캐시의 경로와 무관해야 빌드를 노드에 복사할 수 있습니다."""
    payload = _key(model_src).payload()
    for name, _digest in payload["sources"]:
        assert not Path(name).is_absolute()
        assert "\\" not in name
