"""`uju run --vars` 의 저장 시점이 투영 지평선 밖이면 빌드하기 전에 중단합니다.

`--vars` 와 `[run] projection_months` 만 있으면 알 수 있습니다. 큰 모델은 빌드에 몇 분이 걸립니다.
"""

from __future__ import annotations

from argparse import Namespace

import pytest

from uju import config as uju_config
from uju.cli import target

MODEL_SOURCE = '''\
"""예시 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.03

    def factor(self, t: int) -> float:
        if t <= 0:
            return 1.0
        return self.factor(t - 1) / (1.0 + self.rate / 12.0)
'''


@pytest.fixture()
def workspace(tmp_path):
    """지평선이 12 인 작업 폴더, 다른 곳에 있는 모델 폴더, 아직 없는 캐시 루트의 경로입니다."""
    caller = tmp_path / "work"
    caller.mkdir()
    (caller / "uju.toml").write_text("[run]\nprojection_months = 12\n", encoding="utf-8")
    uju_config.set_app_root(caller)

    deploy = tmp_path / "deploy"
    package = deploy / "mymodel"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(MODEL_SOURCE, encoding="utf-8")
    uju_config.set_model_dir(deploy)

    return {"caller": caller, "deploy": deploy, "cache": tmp_path / "cache"}


def _args(workspace, spec: str) -> Namespace:
    return Namespace(
        command="run",
        build_dir=None,
        vars=spec,
        cache_dir=str(workspace["cache"]),
        no_build=False,
    )


def test_a_storage_time_outside_the_horizon_stops_before_baking(workspace, capsys) -> None:
    """캐시에 빌드를 만들지 않고 종료 코드 1 로 중단합니다."""
    with pytest.raises(SystemExit) as failure:
        target.resolve_run_target(_args(workspace, "factor(12)"))

    assert failure.value.code == 1
    captured = capsys.readouterr()
    assert "outside the projection horizon" in captured.err
    assert captured.err.rstrip().endswith("so nothing is built or started")
    cache = workspace["cache"]
    assert not cache.exists() or list(cache.iterdir()) == []


def test_a_storage_time_inside_the_horizon_goes_on_to_find_a_build(workspace) -> None:
    """지평선 안의 시점이면 빌드를 찾는 단계로 갑니다. 이 테스트에서는 그 단계에서 중단합니다."""
    args = _args(workspace, "factor(11)")
    args.no_build = True

    with pytest.raises(SystemExit, match="The cache has no build"):
        target.resolve_run_target(args)


def test_without_a_horizon_there_is_nothing_to_compare(workspace) -> None:
    """`[run] projection_months` 가 없으면 이 점검을 하지 않습니다."""
    (workspace["caller"] / "uju.toml").write_text("[run]\n", encoding="utf-8")
    uju_config.reload()
    args = _args(workspace, "factor(12)")
    args.no_build = True

    with pytest.raises(SystemExit, match="The cache has no build"):
        target.resolve_run_target(args)
