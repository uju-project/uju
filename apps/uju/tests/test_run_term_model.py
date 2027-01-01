"""정기보험 모델(`termmodel.py`)로 `uju run`, `uju merge`, `uju publish` 를 끝까지 실행합니다.

값이 파이썬 경로와 같은지, 나누어 실행해도 같은지, 어느 때에 다시 빌드하는지 확인합니다.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from modelfolder import WorkFolder
from termmodel import SCENARIO_RECORD, SCENARIOS, SOURCE, term_folder

from uju import cacheroot, config
from uju.cli.target import job_build
from uju.run.manifest import read_manifest
from uju.tables.signatures import file_signatures

pytestmark = pytest.mark.slow

MONTHS = range(24)


# =============================================================================
# 값
# =============================================================================
def test_the_engine_matches_the_python_path(tmp_path) -> None:
    folder = term_folder(tmp_path / "term", vars={"reserve": MONTHS, "pv_premium": MONTHS}, num_scenarios=SCENARIOS)
    folder.uju("run")
    values = folder.matches_python(scenarios=SCENARIOS)
    assert len(np.unique(values[:, 0, 0])) == SCENARIOS

    monthly = values.mean(axis=0).sum(axis=0).reshape(len(folder.vars), -1)
    by_month = folder.output("by_month")
    assert list(by_month.index) == list(MONTHS)
    np.testing.assert_allclose(by_month[list(folder.vars)].to_numpy().T, monthly, rtol=1e-12)


def test_the_groups_of_policies_are_summed_separately(tmp_path) -> None:
    folder = term_folder(tmp_path / "term", vars={"in_force": [0, 5]}, group_by=["PROD"], run_ids=[1, 2])
    folder.uju("run")
    for run_id in (1, 2):
        [values] = folder.python_values(run_id=run_id)
        by_scenario = folder.output("by_scenario", run_id=run_id)
        for product, rows in {"A": [0, 2], "B": [1, 3]}.items():
            np.testing.assert_allclose(
                by_scenario.loc[[product], folder.labels], [values[rows].sum(axis=0)], rtol=1e-12
            )


#: `main.py` 에서만 정적 분석기를 막는 `sitecustomize` 입니다. 부모인 `uju run` 에서는 막지 않습니다.
NO_ANALYZER = """
import sys

if sys.argv and sys.argv[0].endswith("main.py"):
    import uju.core

    def refuse(self):
        raise RuntimeError("main.py 가 모델을 분석했습니다")

    uju.core.Uju._get_static_analyzer = refuse
"""


def test_the_runner_does_not_analyze_the_model(tmp_path, monkeypatch) -> None:
    """실행에 필요한 사실은 빌드가 저장합니다. 큰 모델의 분석은 수십 초 걸립니다."""
    (tmp_path / "sitecustomize.py").write_text(NO_ANALYZER, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    folder = term_folder(tmp_path / "term")
    folder.uju("run")
    folder.matches_python()


# =============================================================================
# 나누어 실행하기
# =============================================================================
@pytest.fixture(scope="module")
def whole(tmp_path_factory) -> WorkFolder:
    """시나리오 5개를 한 번에 실행한 폴더입니다."""
    folder = term_folder(tmp_path_factory.mktemp("shards") / "term", vars={"reserve": [0, 7]}, num_scenarios=5)
    folder.uju("run")
    return folder


@pytest.mark.parametrize(
    ("option", "slices"),
    [("--scenarios", ["0:2", "2:5"]), ("--policies", ["0:3", "3:4"])],
    ids=["scenarios", "policies"],
)
def test_merged_shards_equal_the_whole_run(whole: WorkFolder, option: str, slices: list[str]) -> None:
    shards = [str(whole.root / f"{option[2:]}-{index}") for index in range(len(slices))]
    for shard, piece in zip(shards, slices, strict=True):
        whole.uju("run", option, piece, "--out", shard)
    merged = f"{option[2:]}-merged"
    whole.uju("merge", *shards, "--out", str(whole.root / merged))
    _assert_same_outputs(whole, merged)


def test_worker_processes_equal_the_whole_run(whole: WorkFolder) -> None:
    whole.uju("run", "-j", "2", "--out", str(whole.root / "workers"))
    _assert_same_outputs(whole, "workers")


def _assert_same_outputs(folder: WorkFolder, out: str) -> None:
    for part in ("by_policy", "by_scenario", "by_month"):
        pd.testing.assert_frame_equal(folder.output(part, out=out), folder.output(part), rtol=1e-12, atol=0.0)


# =============================================================================
# 빌드를 다시 쓰는 범위
# =============================================================================
def test_a_build_belongs_to_one_number_of_scenarios(tmp_path) -> None:
    """시나리오 3개로 만든 빌드로 5개를 계산하지 않습니다. Record 의 필드 위치가 시나리오 수에 따라 다르기 때문입니다.

    `--build-dir` 없이 실행하면 5개로 다시 빌드하고, 앞 3개 시나리오의 값은 같습니다.
    """
    folder = term_folder(tmp_path / "term", SCENARIO_RECORD, vars={"fan_cf": [0, 5]}, num_scenarios=3)
    folder.uju("build")
    build = ("--build-dir", str(folder.root / "build"))
    folder.uju("run", *build)
    folder.matches_python(scenarios=3)
    before = folder.output("by_scenario")

    folder.configure(projection_months=len(MONTHS), num_scenarios=5)
    refused = folder.uju("run", *build, code=1).stdout
    assert "was built with 3 scenarios" in refused and "Traceback" not in refused
    folder.uju("run", "--out", str(folder.root / "five"))
    after = folder.output("by_scenario", out="five")
    assert list(after.index) == list(range(5))
    pd.testing.assert_frame_equal(after.head(3), before, check_exact=True)


def _with_outputs(source: str) -> str:
    """모델에 출력 목록 `ModelSpec(outputs=("reserve", "pv_premium"))` 을 적습니다."""
    spec = 'class Model(Uju):\n    uju_spec = ModelSpec(outputs=("reserve", "pv_premium"))\n'
    return "from uju import ModelSpec\n\n" + source.replace("class Model(Uju):\n", spec)


def _run(folder: WorkFolder, names: str, *options: str) -> tuple[str, pd.DataFrame]:
    """기록 변수 ``names`` 로 실행하고, 출력과 `by_policy` 를 반환합니다."""
    printed = folder.uju("run", "--vars", names, *options).stdout
    return printed, folder.output("by_policy")


def test_the_output_list_runs_any_selection_without_a_rebuild(tmp_path) -> None:
    """출력 목록 안의 변수를 고르면 다시 빌드하지 않습니다. 목록 밖의 변수를 고르면 한 번 더 빌드합니다.

    값은 고른 변수만 빌드한 결과와 비트까지 같습니다.
    """
    listed = term_folder(tmp_path / "listed", _with_outputs(SOURCE))
    plain = term_folder(tmp_path / "plain")
    for names, built in (
        ("reserve", True),
        ("pv_premium(0:2),reserve", False),
        ("claim_cf", True),
        ("claim_cf", False),
    ):
        printed, values = _run(listed, names)
        assert ("just built" in printed) == built, names
        assert ("outside the output list" in printed) == (names == "claim_cf" and built)
        pd.testing.assert_frame_equal(values, _run(plain, names)[1], check_exact=True)


def test_the_shard_lists_the_tables_the_run_read(tmp_path) -> None:
    """`tables_read` 는 실행이 읽은 표와 그 내용의 서명입니다. 읽지 않은 표 `UNUSED` 는 적지 않습니다."""
    folder = term_folder(tmp_path / "term")
    tables = folder.root / "tables"
    shutil.copy(tables / "rates.parquet", tables / "UNUSED.parquet")
    folder.uju("run")
    signatures = {path.stem: value for path, value in file_signatures(sorted(tables.glob("*.parquet"))).items()}
    assert dict(read_manifest(folder.root / "out").tables_read) == {
        name: signatures[name] for name in ("CURVES", "rates")
    }


# =============================================================================
# 발행한 모델
# =============================================================================
@pytest.fixture()
def published(tmp_path) -> tuple[WorkFolder, Path]:
    """개발 폴더와, 거기서 발행한 버전의 폴더입니다."""
    source = f'"""정기보험 모델입니다."""\n\n__version__ = "1.0.0"\n\n{_with_outputs(SOURCE)}'
    folder = term_folder(tmp_path / "term", source)
    (folder.root / "CHANGELOG.md").write_text("# 변경 기록\n\n## 1.0.0\n\n- 첫 발행\n", encoding="utf-8")
    folder.uju("publish", "--out", str(tmp_path / "releases"))
    return folder, tmp_path / "releases" / "1.0.0"


def test_a_published_model_is_built_on_its_first_run(published, tmp_path) -> None:
    """발행은 빌드하지 않습니다. 발행한 버전을 처음 실행할 때 한 번 빌드하고, 값은 개발 폴더의 값과 같습니다."""
    folder, version = published
    assert not (version / "build").exists()
    assert "artifact" not in json.loads((version / "publish.json").read_text(encoding="utf-8"))

    node = term_folder(tmp_path / "node")
    printed, values = _run(node, "pv_premium(0:2),reserve", "--model", str(version))
    assert f"Model: {version}  (--model)" in printed and "just built" in printed
    pd.testing.assert_frame_equal(values, _run(folder, "pv_premium(0:2),reserve")[1], check_exact=True)
    assert "cache hit" in _run(node, "reserve", "--model", str(version))[0]


def test_a_job_copies_the_build_of_the_node(published, tmp_path, monkeypatch, capsys) -> None:
    """여러 노드가 함께 쓸 빌드는 한 노드가 자기 캐시에 만들어 작업 폴더로 복사합니다. 다음 작업은 복사만 합니다."""
    folder, version = published
    settings = (folder.root / "uju.toml").read_text(encoding="utf-8")
    settings = settings.replace("[model]\n", f"[model]\npath = {json.dumps(str(version))}\n")
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "node-cache"))
    names = set()
    for job, built in (("a", True), ("b", False)):
        work = tmp_path / f"job-{job}"
        work.mkdir()
        shutil.copytree(folder.root / "policies", work / "policies")
        (work / "uju.toml").write_text(settings, encoding="utf-8")
        config.set_app_root(work)
        entry = job_build(str(work / "build"))
        assert entry.parent == work / "build" and (entry / "main.py").is_file()
        assert ("just built" in capsys.readouterr().out) == built
        names.add(entry.name)
    assert len(names) == 1
