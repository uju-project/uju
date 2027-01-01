"""진단 도구가 함께 쓰는 인자와, 작업 폴더의 모델과 계약을 여는 함수입니다."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, NamedTuple

from uju import config
from uju.cli import target
from uju.modelload import load_model
from uju.run import job as runjob
from uju.run import policytrace
from uju.run.slices import locate, policy_files, policy_row_counts
from uju.spec import model_spec, product_of_file


def add_model_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-C",
        "--dir",
        dest="app_dir",
        metavar="DIR",
        help="작업 폴더. 생략하면 실행 위치에서 위로 올라가며 uju.toml 을 찾습니다.",
    )
    parser.add_argument(
        "--model", metavar="DIR", help="모델 패키지 폴더. 생략하면 [model] path, 없으면 작업 폴더 바로 아래."
    )


def add_run_arguments(parser: argparse.ArgumentParser) -> None:
    add_model_arguments(parser)
    parser.add_argument("--policy-dir", metavar="DIR", help="계약 폴더. 생략하면 [run] policy_dir.")
    parser.add_argument("--run-id", type=int, metavar="N", help="run_id. 생략하면 [run] run_ids 의 첫 값.")
    parser.add_argument(
        "--product",
        metavar="NAME",
        help="계약 파일이 상품을 정하지 않는 모델의 상품. 생략하면 [build] products 의 첫 값.",
    )


def open_model(args: argparse.Namespace) -> type:
    """작업 폴더를 정하고 모델 클래스를 불러옵니다."""
    if args.app_dir is not None:
        config.set_app_root(args.app_dir)
    package_dir = target.resolve_package_dir(args.model, "diag")
    _module, model_cls = load_model(package_dir.name, root=package_dir.parent)
    return model_cls


def numbers(text: str) -> list[int]:
    """쉼표로 이은 정수입니다."""
    return [int(item) for item in text.split(",")]


def names(text: str) -> list[str]:
    """쉼표로 이은 이름입니다."""
    return [item.strip() for item in text.split(",")]


class Policy(NamedTuple):
    """계산할 계약 하나입니다."""

    product: Any
    #: 모든 계약 파일을 이어 센 번호와, 파일 안의 행입니다.
    number: int
    path: Path
    row: int

    def __str__(self) -> str:
        return f"상품 {self.product}, 계약 {self.number} ({self.path.stem} 행 {self.row})"


class RunInputs:
    """작업 폴더의 `[run]` 에 적힌 표와 계약입니다."""

    def __init__(self, args: argparse.Namespace, model_cls: type) -> None:
        job = runjob.root_job()
        if args.policy_dir:
            job["policy_dir"] = str(Path(args.policy_dir).resolve())
        if missing := [key for key in policytrace.REQUIRED_JOB_KEYS if key not in job]:
            raise SystemExit(f"실행 입력이 없습니다: {', '.join(missing)}. uju.toml 의 [run] 에 적으세요.")
        self._model_cls = model_cls
        try:
            self._kwargs = policytrace.model_kwargs(job, args.run_id)
            self._product = policytrace.bind_product(model_cls, args.product)
        except ValueError as error:
            raise SystemExit(str(error)) from None
        self._folder = Path(job["policy_dir"])
        self._files = policy_row_counts(policy_files(self._folder))

    def policy(self, number: int) -> Policy:
        stem, row = locate(self._files, number)
        path = self._folder / f"{stem}.parquet"
        by_file = model_spec(self._model_cls).product_files
        return Policy(product_of_file(self._model_cls, path) if by_file else self._product, number, path, row)

    def sample(self, count: int) -> list[Policy]:
        """상품마다 `count` 건을 고릅니다. 그 상품의 첫 계약 파일에서 처음, 가운데, 마지막 행의 순서입니다."""
        chosen: dict[Any, list[Policy]] = {}
        start = 0
        for _stem, rows in self._files:
            if rows:
                picks = dict.fromkeys((0, rows // 2, rows - 1))
                policies = [self.policy(start + row) for row in list(picks)[:count]]
                chosen.setdefault(policies[0].product, policies)
            start += rows
        return [policy for policies in chosen.values() for policy in policies]

    def instance(self, policy: Policy, scenario: int | None = None) -> Any:
        model = self._model_cls(**self._kwargs)
        model._set_policy_filepath(policy.path)
        model.policy_id = policy.row
        if scenario is not None:
            model.scenario_id = scenario
        return model
