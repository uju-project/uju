"""보드가 계산하는 모델입니다. 모델 클래스, 실행 탭의 값을 적용한 인스턴스, 상품마다의 분석기를 가집니다."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

from uju.analysis.analyzer import ModelAnalyzer
from uju.compute import ComputeSession
from uju.core import Uju, use_static_analyzers
from uju.run.job import CTOR_KEYS
from uju.spec import model_spec, resolve_product
from uju.tables.signatures import Stamp, folder_stamps

from ..graph.computed import Computed
from . import modelload
from .inputs import POST_KEYS
from .tables.reads import TableReads


class LiveModel:
    """모델 사본 하나에서 import 한 모델입니다.

    `load` 로 import 하고, `apply` 로 실행 탭의 값을 적용한 뒤 `compute` 로 계산합니다. 모델 코드를 고치면 새
    `LiveModel` 을 만듭니다.
    """

    #: 모델 클래스와 지금 계산하는 인스턴스입니다. `load` 가 정합니다.
    model_cls: type[Uju]
    instance: Uju

    def __init__(
        self, folder: Path, package: str, *, edits_dir: Path | None = None, reuse: Iterable[ModelAnalyzer] = ()
    ) -> None:
        """`edits_dir` 는 보드에서 고친 표를 둔 폴더이고, `reuse` 는 같은 모델을 앞서 분석한 분석기입니다."""
        self.folder = folder
        self.package = package
        self.is_loaded = False
        #: 값을 주지 않은 실행 입력에 모델이 쓰는 값입니다.
        self.defaults: dict[str, Any] = {}
        #: 마지막 계산에서 변수마다 읽은 표입니다. 아직 계산하지 않았으면 `None` 입니다.
        self.table_reads: TableReads | None = None
        self._edits_dir = edits_dir
        #: 상품마다 가장 최근의 분석기입니다. 다음에 분석할 때 소스가 같은 정의의 결과를 다시 씁니다.
        self._analyzers = {_product_name(analyzer.product): analyzer for analyzer in reuse}
        self._arguments: dict[str, Any] = {}
        self._files: list[tuple[Path, Stamp]] = []
        self._session: ComputeSession | None = None

    # ---- import 와 분석 ---------------------------------------------------------------------------

    def load(self, num_scenarios: int | None, axes: Mapping[str, int] | None, product: str | None) -> None:
        """시나리오 폭과 축을 정하고 모델을 import 합니다.

        `product` 는 계약 파일이 상품을 정하지 않을 때 쓸 상품입니다.
        """
        modelload.apply_import_axes(num_scenarios, axes)
        self.model_cls = modelload.load_model(self.folder, self.package)
        # 인스턴스를 만들 때 분석기를 쓰므로 그 전에 정합니다.
        use_static_analyzers(self.model_cls, self._build_analyzer)
        self.bind_product(product)
        self.instance = self.model_cls()
        given = {key: modelload.read_input(self.instance, key) for key in (*CTOR_KEYS, *POST_KEYS)}
        self.defaults = {key: value for key, value in given.items() if value is not None}
        self.is_loaded = True

    def unload(self) -> None:
        modelload.unload_model(self.folder, self.package)

    def analyzer(self) -> ModelAnalyzer:
        """지금 상품의 분석기입니다."""
        return self.instance._get_static_analyzer()

    @property
    def analyzers(self) -> list[ModelAnalyzer]:
        return list(self._analyzers.values())

    def _build_analyzer(self, product: Any) -> ModelAnalyzer:
        """모델 클래스가 상품의 분석기를 처음 찾을 때 만듭니다. 파이썬 경로로 계산하므로 모델 검사는 하지 않습니다."""
        name = _product_name(product)
        previous = self._analyzers.get(name) or next(iter(self._analyzers.values()), None)
        found = ModelAnalyzer(self.model_cls, product=product, gates=False, reuse=previous)
        self._analyzers[name] = found
        return found

    # ---- 상품 -------------------------------------------------------------------------------------

    def bind_product(self, name: str | None) -> None:
        """계약 파일이 상품을 정하지 않을 때 쓸 상품을 정합니다. `uju run` 에서는 빌드가 만든 `main.py` 가 정합니다."""
        self.model_cls._uju_build_product = self.product_named(name) if name else None
        self._session = None

    def product_named(self, name: str) -> Any:
        return resolve_product(self.model_cls, name)

    def file_product(self) -> Any:
        """계약 파일이 정한 상품입니다. 계약 파일이 없거나 파일로 상품을 정하지 않는 모델이면 `None` 입니다."""
        if not model_spec(self.model_cls).product_files or self.instance._get_policy_filepath() is None:
            return None
        return self.instance.product

    # ---- 실행 탭의 값 -----------------------------------------------------------------------------

    def apply(self, values: Mapping[str, Any]) -> bool:
        """실행 탭의 값을 적용합니다. 바뀐 표 파일이나 계약 파일을 다시 읽게 했으면 참을 반환합니다.

        비운 값은 모델의 기본값입니다. 번호가 범위를 벗어났으면 인스턴스를 바꾸지 않고 `ValueError` 를 발생시킵니다.
        다음 `compute` 는 처음부터 다시 계산합니다.
        """
        given = {key: value for key, value in values.items() if value is not None}
        position = {key: given.get(key, self.defaults.get(key)) for key in POST_KEYS}
        modelload.check_position(**position)
        arguments = {key: given[key] for key in CTOR_KEYS if key in given}
        if self._edits_dir is not None and arguments.get("table_dirs"):
            # 표 풀은 이름이 같은 표 가운데 앞 폴더의 것을 읽으므로 고친 표를 원본보다 먼저 읽습니다.
            arguments["table_dirs"] = [str(self._edits_dir), *arguments["table_dirs"]]
        # 인스턴스는 읽은 표를 다시 읽지 않습니다. 파일이 바뀌었으면 인스턴스를 새로 만듭니다.
        files_changed = arguments == self._arguments and _input_files(self.instance) != self._files
        # 계약 파일을 비우면 그 파일이 정한 상품도 없어야 합니다.
        file_cleared = position["policy_filepath"] is None and self.instance._get_policy_filepath() is not None
        instance = self.instance
        if arguments != self._arguments or files_changed or file_cleared:
            instance = self.model_cls(**arguments)
        for key, value in position.items():
            modelload.set_post_input(instance, key, value)
        instance.run_params = given.get("params")
        self.instance = instance
        self._arguments = arguments
        self._files = _input_files(instance)
        self._session = None
        return files_changed

    # ---- 계산 -------------------------------------------------------------------------------------

    def compute(self, names: list[str] | None) -> Computed:
        """변수와 그것이 의존하는 변수를 계산합니다. 앞서 계산한 값은 다시 씁니다. `None` 이면 모든 변수입니다."""
        if self._session is None:
            self._session = ComputeSession(self.instance)
            self.table_reads = TableReads(self.instance, self._session.evaluator.view.definitions)
        return Computed.of(self._session.compute(names), self.analyzer())


def _product_name(product: Any) -> Any:
    """상품을 구별하는 값입니다. 모델을 다시 import 하면 상품 enum 도 새 클래스가 되므로 값으로 비교합니다."""
    return getattr(product, "value", product)


def _input_files(model: Uju) -> list[tuple[Path, Stamp]]:
    """모델이 읽는 표 파일과 계약 파일마다의 크기와 수정 시각입니다."""
    found = [
        (Path(folder, name), stamp)
        for folder in model.table_dirs
        for name, stamp in sorted(folder_stamps(folder).items())
        if name.endswith(".parquet")
    ]
    if policies := model._get_policy_filepath():
        with suppress(OSError):
            found.append((policies, Stamp.of(policies)))
    return found
