"""한 인스턴스에서 실행 값(`run_id`, `global_table_name`, `table_dirs`)을 바꾸면 새 인스턴스와 같은 값을 계산합니다.

생성한 `main.py` 는 모델 인스턴스를 한 번 만들고 `run_ids` 의 번호마다 `model.run_id` 에 대입해 다시 씁니다. 실행 값이
바뀌면 정의의 캐시와 계약 사이에 이어 쓰는 값의 키를 모두 지웁니다(`Uju._set_run_value`). 전역 표의 실행 열도 표와
`run_id` 로 다시 찾습니다(`_TableReader._labeled_rows`). 여기서 보는 의존은 셋입니다.

- 전역 표(`global_value`)를 읽는 정의와, 그것에 의존하는 정의
- 시간 메서드(`self.rid(0)`)를 거쳐 `run_id` 를 읽는 프로퍼티
- 계약 사이에 이어 쓰는 값

`main.py` 와 같은 순서(`run_id`, 계약 파일, `policy_id` 0 부터)로 계산해 새 인스턴스의 값과 비교합니다.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from uju import ModelSpec, Uju
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.facts import runtime_facts
from uju.definitions import return_value
from uju.schema import Record

#: `run_id` 마다 다른 민감도 계수입니다.
SENS = {1: 10.0, 2: 20.0}


def sens_of(key: int) -> float:
    """`run_id` 의 민감도 계수입니다."""
    return SENS.get(key, 0.0)


class _Glob(Record):
    SHOCK: float
    OTHER: float


class Model(Uju):
    uju_spec = ModelSpec(carry_across_policies=("scale",))

    @property
    def prod(self) -> str:
        return self.policy_field("PROD", default="")

    @property
    def shock(self) -> float:
        return self.global_value("SHOCK", default=0.0)

    @property
    def glob(self) -> _Glob:
        rec = return_value(_Glob)
        rec.SHOCK = self.global_value("SHOCK", default=0.0)
        rec.OTHER = self.global_value("OTHER", default=0.0)
        return rec

    @property
    def scale(self) -> float:
        return (1.0 if self.prod == "A" else 2.0) + self.shock

    def rid(self, t: int) -> float:
        return float(self.run_id)

    @property
    def factor(self) -> float:
        return sens_of(int(self.rid(0)))


#: 계약의 상품입니다. 첫 계약과 마지막 계약의 이어 쓰기 키(PROD)가 같아, `run_id` 2 의 첫 계약이 `run_id` 1 의 마지막
#: 계약과 키가 같습니다.
PRODS = ["A", "B", "A"]


def _write_global(
    folder: Path, shock: tuple[float, float], other: tuple[float, float], name: str = "run_settings"
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame({"NAME": ["SHOCK", "OTHER"], "run_1": [shock[0], other[0]], "run_2": [shock[1], other[1]]})
    frame.set_index(["NAME"]).to_parquet(folder / f"{name}.parquet")


@pytest.fixture
def app(tmp_path: Path) -> Path:
    _write_global(tmp_path / "tables", shock=(0.0, 0.1), other=(5.0, 6.0))
    _write_global(tmp_path / "tables", shock=(0.3, 0.4), other=(7.0, 8.0), name="run_settings_b")
    _write_global(tmp_path / "tables_b", shock=(0.5, 0.6), other=(9.0, 10.0))
    (tmp_path / "policies").mkdir()
    pd.DataFrame({"PROD": PRODS}).to_parquet(tmp_path / "policies" / "P.parquet", index=False)
    return tmp_path


def _model_class(stamped: bool) -> type:
    """`stamped` 면 생성한 `main.py` 처럼 빌드의 사실을 저장한 하위 클래스입니다. 아니면 분석기를 쓰는 클래스입니다."""
    if not stamped:
        return Model
    cls = type("StampedModel", (Model,), {})
    cls._uju_runtime_facts = runtime_facts(ModelAnalyzer(Model))
    return cls


def _make(cls: type, app: Path, run_id: int, *, table: str = "run_settings", tables: str = "tables") -> Uju:
    return cls(
        valuation_year=2026,
        valuation_month=1,
        projection_months=12,
        global_table_name=table,
        run_id=run_id,
        table_dirs=[str(app / tables)],
        policy_filepath=str(app / "policies" / "P.parquet"),
    )


def _values(model: Uju) -> tuple:
    return (model.shock, model.glob.SHOCK, model.glob.OTHER, model.scale, model.factor)


def _fresh_values(cls: type, app: Path, run_id: int, policy_id: int, **kwargs) -> tuple:
    model = _make(cls, app, run_id, **kwargs)
    model.policy_id = policy_id
    return _values(model)


@pytest.mark.parametrize("stamped", [True, False], ids=["facts", "analyzer"])
def test_switching_the_run_id_matches_a_fresh_instance(app: Path, stamped: bool) -> None:
    """`run_id` 를 1 에서 2 로 바꾼 인스턴스의 값이 새로 만든 인스턴스의 값과 같습니다."""
    cls = _model_class(stamped)
    model = _make(cls, app, 1)
    for run_id in (1, 2):
        model.run_id = run_id
        model._set_policy_filepath(str(app / "policies" / "P.parquet"))
        for policy_id in range(len(PRODS)):
            model.policy_id = policy_id
            assert _values(model) == _fresh_values(cls, app, run_id, policy_id), (run_id, policy_id)
    # `run_id` 에 따라 값이 달라야 이 테스트에 의미가 있습니다.
    assert _fresh_values(cls, app, 1, 0) != _fresh_values(cls, app, 2, 0)


@pytest.mark.parametrize("stamped", [True, False], ids=["facts", "analyzer"])
def test_switching_the_global_table_reads_the_new_table(app: Path, stamped: bool) -> None:
    """`global_table_name` 을 바꾸면 전역 값이 새 표의 것입니다."""
    cls = _model_class(stamped)
    model = _make(cls, app, 2)
    model.policy_id = 0
    assert _values(model) == _fresh_values(cls, app, 2, 0)
    model.global_table_name = "run_settings_b"
    assert _values(model) == _fresh_values(cls, app, 2, 0, table="run_settings_b")
    assert model.shock == 0.4


@pytest.mark.parametrize("stamped", [True, False], ids=["facts", "analyzer"])
def test_switching_the_table_dirs_reads_the_new_global_table(app: Path, stamped: bool) -> None:
    """`table_dirs` 를 바꾸면 같은 이름의 전역 표라도 새 폴더의 것을 읽습니다."""
    cls = _model_class(stamped)
    model = _make(cls, app, 2)
    model.policy_id = 0
    assert _values(model) == _fresh_values(cls, app, 2, 0)
    model.table_dirs = [str(app / "tables_b")]
    assert _values(model) == _fresh_values(cls, app, 2, 0, tables="tables_b")
    assert model.glob.OTHER == 10.0
