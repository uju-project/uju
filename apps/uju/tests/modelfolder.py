"""모델이 있는 작업 폴더를 만들고, `uju` 를 별도 프로세스로 실행하고, 산출물을 파이썬 경로와 비교하는 도구입니다."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
import tomllib

from uju import Uju, cacheroot, configfile
from uju.cli.output import JSON_FORMAT_VERSION
from uju.config import option_keys
from uju.lanes import set_lane_axis

#: 모델이 따로 주지 않으면 쓰는 표준 파일입니다. `uju check` 가 이름으로 찾습니다.
_STANDARD_FILES = {
    "records.py": "from uju import Record  # noqa: F401\n",
    "enums.py": "from enum import IntEnum  # noqa: F401\n",
}
#: `uju.toml` 의 `[run]` 기본값입니다.
_RUN = {
    "valuation_year": 2026,
    "valuation_month": 1,
    "projection_months": 12,
    "num_scenarios": 1,
    "run_ids": [1],
    "policy_dir": "policies",
    "table_dirs": ["tables"],
    "out_dir": "out",
}


def write_package(root: Path, package: str, model: str | Mapping[str, str]) -> Path:
    """모델 패키지를 쓰고 그 폴더를 반환합니다.

    ``model`` 은 `__init__.py` 의 소스이거나, 파일이 여럿이면 `{파일 이름: 소스}` 입니다. 표준 파일(`records.py`,
    `enums.py`)은 주지 않아도 씁니다.
    """
    folder = root / package
    sources = {"__init__.py": model} if isinstance(model, str) else model
    for name, source in {**_STANDARD_FILES, **sources}.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return folder


def write_config(root: Path, text: str) -> None:
    """`uju.toml` 을 `uju config migrate` 가 쓰는 서식으로 씁니다. 그 서식이 아니면 `uju config check` 가 실패합니다."""
    rendered = configfile.render(configfile.active_values(text), option_keys(), configfile.array_blocks(text))
    (root / "uju.toml").write_text(rendered, encoding="utf-8")


def json_document(out: str) -> dict:
    """`--json` 의 stdout 을 읽습니다. 전체가 문서 하나가 아니면 실패합니다."""
    document = json.loads(out)
    assert document["format_version"] == JSON_FORMAT_VERSION
    return document


def forget_package(package: str) -> None:
    """import 한 모델 패키지를 `sys.modules` 에서 지웁니다. 다음 import 가 디스크의 소스를 다시 읽습니다."""
    for name in [name for name in sys.modules if name.split(".")[0] == package]:
        del sys.modules[name]


def write_work_folder(
    root: Path,
    model: str | Mapping[str, str],
    *,
    vars: Mapping[str, Sequence[int]],
    policies: Mapping[str, Mapping[str, Sequence]],
    tables: Mapping[str, pd.DataFrame] | None = None,
    **config: object,
) -> WorkFolder:
    """작업 폴더를 만듭니다.

    Args:
        root: 작업 폴더. 없으면 만듭니다. 모델 패키지의 이름도 이 폴더의 이름입니다.
        model: 모델의 소스(:func:`write_package`).
        vars: 기록 변수와 시점(`[[run.vars]]`).
        policies: 계약 파일의 이름과 컬럼.
        tables: 표의 이름과 내용. 키는 인덱스입니다.
        config: :meth:`WorkFolder.configure` 의 인자.
    """
    folder = WorkFolder(root, dict(vars))
    root.mkdir(exist_ok=True)
    write_package(root, folder.package, model)
    for name in ("policies", "tables"):
        (root / name).mkdir()
    for stem, columns in policies.items():
        folder.write_policies(stem, columns)
    for name, frame in (tables or {}).items():
        folder.write_table(name, frame)
    folder.configure(**config)
    return folder


@dataclass(frozen=True)
class WorkFolder:
    """모델 패키지, `uju.toml`, 계약 파일(`policies`), 표(`tables`)가 있는 작업 폴더입니다."""

    root: Path
    vars: dict[str, Sequence[int]]

    @property
    def package(self) -> str:
        return self.root.name

    @property
    def cache(self) -> Path:
        """이 폴더에서 실행하는 `uju` 의 캐시 루트입니다."""
        return self.root / "cache"

    @property
    def labels(self) -> list[str]:
        """산출물에서 기록 변수의 컬럼 이름입니다. 시점 0 은 변수 이름이고 나머지는 `이름(t)` 입니다."""
        return [name if t == 0 else f"{name}({t})" for name, times in self.vars.items() for t in times]

    # ---- 입력 ----------------------------------------------------------------------------------

    def configure(self, *, products: Sequence[str] = (), axes: Mapping[str, int] | None = None, **run: object) -> None:
        """`uju.toml` 을 씁니다. ``run`` 은 `[run]` 의 기본값을 바꿉니다."""
        build: dict[str, object] = {"dir": "build"}
        if products:
            build["products"] = list(products)
        sections = [("[build]", build)]
        sections += [("[[run.vars]]", {"name": name, "times": list(times)}) for name, times in self.vars.items()]
        sections += [("[run]", {**_RUN, **run}), ("[run.axes]", dict(axes or {}))]
        text = "\n".join(
            header + "\n" + "".join(f"{key} = {json.dumps(value)}\n" for key, value in body.items())
            for header, body in sections
        )
        write_config(self.root, text)

    def write_policies(self, stem: str, columns: Mapping[str, Sequence]) -> None:
        pd.DataFrame(columns).to_parquet(self.root / "policies" / f"{stem}.parquet", index=False)

    def write_table(self, name: str, frame: pd.DataFrame) -> None:
        frame.to_parquet(self.root / "tables" / f"{name}.parquet")

    # ---- 실행 ----------------------------------------------------------------------------------

    def uju(self, *argv: str, code: int = 0) -> subprocess.CompletedProcess[str]:
        """`uju -C <root> …` 를 별도 프로세스로 실행하고 종료 코드가 ``code`` 인지 확인합니다."""
        done = subprocess.run(
            [sys.executable, "-m", "uju", "-C", self.root, *argv],
            capture_output=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", cacheroot.CACHE_DIR_ENV: str(self.cache)},
            timeout=900,
            check=False,
        )
        assert done.returncode == code, done.stdout + done.stderr
        return done

    def output(self, part: str, stem: str = "P", *, run_id: int = 1, out: str = "out") -> pd.DataFrame:
        """산출물 하나를 읽습니다. ``part`` 는 `by_policy`, `by_scenario`, `by_month` 가운데 하나입니다."""
        return pd.read_parquet(self.root / out / str(run_id) / f"{stem}.{part}.parquet")

    # ---- 파이썬 경로 ---------------------------------------------------------------------------

    @property
    def run(self) -> dict:
        """`uju.toml` 의 `[run]` 입니다."""
        return tomllib.loads((self.root / "uju.toml").read_text(encoding="utf-8"))["run"]

    @property
    def model_class(self) -> type[Uju]:
        """import 한 모델입니다. `uju run` 처럼 import 하기 전에 시나리오 축의 길이를 정합니다."""
        set_lane_axis(self.run["num_scenarios"])
        sys.path.insert(0, str(self.root))
        try:
            return importlib.import_module(self.package).Model
        finally:
            sys.path.remove(str(self.root))

    def model(self, stem: str = "P", *, run_id: int = 1, policy_id: int = 0, scenario_id: int = 0) -> Uju:
        """`uju.toml` 의 값으로 만든 모델 인스턴스입니다."""
        run = self.run
        model = self.model_class(
            **{name: run[name] for name in ("valuation_year", "valuation_month", "projection_months")},
            run_id=run_id,
            policy_filepath=str(self.root / "policies" / f"{stem}.parquet"),
            table_dirs=[str(self.root / "tables")],
        )
        model.policy_id = policy_id
        model.scenario_id = scenario_id
        return model

    def python_values(
        self, stem: str = "P", *, run_id: int = 1, scenarios: int = 1, cache: Path | None = None
    ) -> np.ndarray:
        """기록 변수를 파이썬 경로로 계산합니다. 축은 (시나리오, 계약, :attr:`labels`) 입니다.

        앞 계약의 캐시가 값에 영향을 주지 않도록 계약과 시나리오마다 인스턴스를 새로 만듭니다.
        """
        policies = len(pd.read_parquet(self.root / "policies" / f"{stem}.parquet"))
        with mock.patch.dict(os.environ, {cacheroot.CACHE_DIR_ENV: str(cache or self.cache)}):
            return np.asarray(
                [
                    [
                        self._recorded(self.model(stem, run_id=run_id, policy_id=policy, scenario_id=scenario))
                        for policy in range(policies)
                    ]
                    for scenario in range(scenarios)
                ]
            )

    def _recorded(self, model: Uju) -> list[float]:
        origin = getattr(model, model.uju_spec.calc_origin) if model.uju_spec.calc_origin else 0
        return [float(getattr(model, name)(origin + t)) for name, times in self.vars.items() for t in times]

    def matches_python(self, stem: str = "P", *, run_id: int = 1, scenarios: int = 1, out: str = "out") -> np.ndarray:
        """산출물이 파이썬 경로와 같은지 확인하고, 파이썬 경로의 값을 반환합니다.

        `by_policy` 는 시나리오의 평균이고 `by_scenario` 는 계약의 합입니다. 시나리오가 하나면 `by_policy` 는 비트까지
        같아야 합니다. 여럿을 더한 값은 더하는 순서가 다를 수 있어 상대 차 1e-12 까지 허용합니다.
        """
        expected = self.python_values(stem, run_id=run_id, scenarios=scenarios)
        for part, axis, rtol in (("by_policy", 0, 0.0 if scenarios == 1 else 1e-12), ("by_scenario", 1, 1e-12)):
            frame = self.output(part, stem, run_id=run_id, out=out)
            values = expected.mean(axis=0) if axis == 0 else expected.sum(axis=1)
            np.testing.assert_allclose(frame[self.labels].to_numpy(), values, rtol=rtol, atol=0.0, err_msg=part)
        return expected
