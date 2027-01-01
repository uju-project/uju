"""`uju merge` 와 `uju retry` 가 실행 입력의 내용이 다른 샤드를 거절하는지 확인합니다.

평가 연월, 표, 계약 파일의 내용은 커널에 넣지 않으므로 달라도 `build_digest` 가 같습니다. 그래서 샤드 기록에 따로 적고
비교합니다. 재시도는 평가 연월만 비교합니다. `uju compare` 는 이전 버전의 기록도 읽습니다(`test_compare_old_format.py`).
"""

from __future__ import annotations

import json

import pandas as pd
import pytest
from modelfolder import write_work_folder

from uju import cacheroot
from uju import config as uju_config
from uju.run.job import assemble_job
from uju.run.manifest import Manifest, read_manifest
from uju.run.plan import plan_merge
from uju.run.slices import FileShare
from uju.tables.signatures import file_signatures, table_content_digest, table_files_digest, table_signatures

MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    def out(self, t: int) -> float:
        return self.valuation_month * 1000.0 + self.premium
"""


def _table(value: float) -> pd.DataFrame:
    return pd.DataFrame({"V": [value]}, index=pd.Index(["A"], name="KEY"))


def _shard(policies, **inputs) -> Manifest:
    """계약 파일 둘(A 4건, B 4건)을 읽은 샤드의 기록입니다."""
    shares = (
        FileShare("A", 4, max(0, min(4, policies[0])), max(0, min(4, policies[1]))),
        FileShare("B", 4, max(0, min(4, policies[0] - 4)), max(0, min(4, policies[1] - 4))),
    )
    fields = {
        "valuation_year": 2026,
        "valuation_month": 1,
        "table_content_digest": "t1",
        "policy_digests": tuple((share.stem, "same") for share in shares if not share.empty),
        **inputs,
    }
    return Manifest(
        num_scenarios=1,
        projection_months=12,
        run_ids=(1,),
        policies=policies,
        scenarios=(0, 1),
        files=shares,
        build_digest="b",
        **fields,
    )


def test_shards_with_the_same_inputs_merge_and_keep_them() -> None:
    plan = plan_merge([_shard((0, 2)), _shard((2, 8))])
    merged = plan.manifest
    assert (merged.valuation_year, merged.valuation_month, merged.table_content_digest) == (2026, 1, "t1")
    assert merged.policy_digests == (("A", "same"), ("B", "same"))


@pytest.mark.parametrize(
    ("changed", "label"),
    [
        ({"valuation_month": 2}, "valuation year and month"),
        ({"table_content_digest": "t2"}, "table file fingerprints"),
        ({"policy_digests": (("A", "other"), ("B", "same"))}, "The fingerprint of policy file A differs"),
    ],
)
def test_a_shard_with_other_input_contents_is_refused(changed, label) -> None:
    with pytest.raises(ValueError, match=label) as caught:
        plan_merge([_shard((0, 2)), _shard((2, 8), **changed)])
    assert "Run all shards again with the same inputs" in str(caught.value)


def test_policy_files_that_only_one_shard_covers_are_not_compared() -> None:
    """샤드가 계산하지 않은 계약 파일의 내용은 비교하지 않습니다."""
    left = _shard((0, 4), policy_digests=(("A", "a1"),))
    right = _shard((4, 8), policy_digests=(("B", "b1"),))
    assert plan_merge([left, right]).manifest.policy_digests == (("A", "a1"), ("B", "b1"))


def test_two_later_shards_disagreeing_on_a_file_the_head_does_not_cover_are_refused() -> None:
    """첫 샤드가 계산하지 않은 파일 B 를 뒤의 두 샤드가 다른 내용으로 계산했으면 거절합니다."""
    head = _shard((0, 4), policy_digests=(("A", "a1"),))
    left = _shard((4, 6), policy_digests=(("B", "b1"),))
    right = _shard((6, 8), policy_digests=(("B", "b2"),))
    with pytest.raises(ValueError, match="The fingerprint of policy file B differs"):
        plan_merge([head, left, right])


def test_the_record_round_trips_the_input_contents(tmp_path) -> None:
    _shard((0, 8)).write(tmp_path)
    document = json.loads((tmp_path / "shard.json").read_text(encoding="utf-8"))
    assert document["valuation_year"] == 2026 and document["policy_digests"] == {"A": "same", "B": "same"}
    loaded = read_manifest(tmp_path)
    assert loaded.table_content_digest == "t1" and loaded.policy_digests == (("A", "same"), ("B", "same"))


def test_the_run_inputs_carry_the_fingerprints_of_the_covered_files(tmp_path, monkeypatch) -> None:
    """실행 입력에는 표의 지문과, 이번에 계산할 계약 파일의 지문만 들어갑니다."""
    premium = {"PREMIUM": [1.0]}
    work = write_work_folder(
        tmp_path, MODEL_SOURCE, vars={"out": [0]}, policies=dict.fromkeys("ABC", premium), tables={"dummy": _table(1.0)}
    )
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(work.cache))
    uju_config.set_app_root(tmp_path)

    job = assemble_job(tmp_path / "build", {"policies": (0, 2)})

    policies = tmp_path / "policies"
    signatures = file_signatures(sorted(policies.glob("*.parquet")))
    assert job["policy_digests"] == {stem: signatures[policies / f"{stem}.parquet"] for stem in ("A", "B")}
    assert job["table_content_digest"] == table_content_digest(table_signatures([tmp_path / "tables"]))


def test_the_table_content_digest_ignores_the_folder_path(tmp_path) -> None:
    """같은 표를 다른 폴더에서 연 샤드는 병합할 수 있습니다."""

    def content(folder) -> str:
        return table_content_digest(table_signatures([folder]))

    first, second = tmp_path / "x" / "tables", tmp_path / "y" / "tables"
    for folder in (first, second):
        folder.mkdir(parents=True)
        pd.DataFrame({"V": [1.0]}).to_parquet(folder / "dummy.parquet")
    assert content(first) == content(second)
    assert table_files_digest([first]) != table_files_digest([second])
    pd.DataFrame({"V": [5.0]}).to_parquet(second / "dummy.parquet")
    assert content(first) != content(second)


def test_the_tables_each_shard_read_are_merged_and_round_trip(tmp_path) -> None:
    """샤드마다 읽은 표가 다릅니다. 병합한 기록에는 합집합을 적고, 파일로 저장했다가 읽어도 같습니다."""
    left = _shard((0, 4), tables_read=(("RATES", "r1"), ("CURVES", "s1")))
    right = _shard((4, 8), tables_read=(("LAPSE", "l1"), ("RATES", "r1")))
    merged = plan_merge([left, right]).manifest
    assert merged.tables_read == (("CURVES", "s1"), ("LAPSE", "l1"), ("RATES", "r1"))
    merged.write(tmp_path)
    assert read_manifest(tmp_path).tables_read == merged.tables_read


# =============================================================================
# 실행한 샤드의 병합
# =============================================================================
@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """빌드한 작업 폴더입니다. 입력은 테스트마다 :func:`work` 가 다시 씁니다."""
    root = tmp_path_factory.mktemp("mergeinputs")
    folder = write_work_folder(root, MODEL_SOURCE, vars={"out": [0]}, policies={})
    folder.uju("build")
    return folder


@pytest.fixture()
def work(built):
    built.configure()
    built.write_policies("P", {"PREMIUM": [100.0, 250.0]})
    built.write_table("dummy", _table(1.0))
    return built


def _run(work, policies: str, out: str) -> None:
    work.uju("run", "--build-dir", str(work.root / "build"), "--policies", policies, "--out", str(work.root / out))


@pytest.mark.slow
@pytest.mark.parametrize(
    ("change", "label"),
    [
        (lambda work: work.configure(valuation_month=2), "valuation year and month"),
        (lambda work: work.write_table("dummy", _table(5.0)), "table file fingerprints"),
        (lambda work: work.write_policies("P", {"PREMIUM": [100.0, 999.0]}), "fingerprint of policy file"),
    ],
    ids=["valuation", "table", "policy"],
)
def test_merge_refuses_shards_run_with_other_input_contents(work, change, label) -> None:
    """두 샤드 사이에 평가 연월, 표, 계약 파일이 바뀌면 `uju merge` 가 종료 코드 1 로 거절합니다."""
    _run(work, "0:1", "first")
    change(work)
    _run(work, "1:2", "second")

    merged = work.uju(
        "merge", str(work.root / "first"), str(work.root / "second"), "--out", str(work.root / "x"), code=1
    )
    assert label in merged.stdout + merged.stderr


@pytest.mark.slow
def test_merge_accepts_shards_run_with_the_same_inputs(work) -> None:
    _run(work, "0:1", "first")
    _run(work, "1:2", "second")

    work.uju("merge", str(work.root / "first"), str(work.root / "second"), "--out", str(work.root / "merged"))
    assert work.output("by_policy", out="merged")["out"].tolist() == [1100.0, 1250.0]
