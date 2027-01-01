"""보드 하나의 상태입니다. 보드 프로세스 하나가 모델 하나를 열고, 모든 탭이 이 상태를 함께 씁니다.

- `model`: 모델 폴더와 그 사본입니다(`runtime/snapshot.py`).
- `view`: 지금 보는 상품의 그래프입니다(`graph/view.py`).
- `run_tab`: 실행 탭의 값입니다(`runtime/runtab.py`).
- `live`: import 한 모델과 계산 결과입니다(`runtime/livemodel.py`).
- `tables`: 보드에서 고친 표입니다(`runtime/tables/edits.py`).

「계산」을 누르거나 보기 파일을 열 때만 계산합니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

import uju.compute
from uju.analysis.analyzer import ModelAnalyzer
from uju.axes import resolve_axes
from uju.build.vars import VARS_FROM_CONFIG
from uju.config import CONFIG_FILENAME
from uju.plural import counted
from uju.run.job import CTOR_KEYS
from uju.tables.files import SameTableNameError

from .. import settings as board_settings
from ..artifacts.index import index_names, read_index
from ..errors import BoardError
from ..graph.computed import Computed
from ..graph.view import ProductView
from . import problems, recent, snapshot, viewfile
from .inputs import BOARD_KEYS, EXTRA_KEYS, IMPORT_KEYS, POST_KEYS, RUN_TAB_KEYS, config_inputs, view_inputs
from .livemodel import LiveModel
from .locking import locked
from .runtab import RunTab
from .snapshot import ModelSnapshot
from .status import (
    InputsError,
    NothingToComputeError,
    RecomputedError,
    RuntimeStatus,
    computed_status,
    view_status,
)
from .tables.edits import TableEdits, edited_tables, edits_folder
from .tables.reads import names_in_source
from .viewfile import ViewFile


@dataclasses.dataclass(frozen=True)
class VariableTable:
    """변수가 읽는 표입니다."""

    name: str
    #: 변수의 소스에 이름이 적혀 있습니다.
    in_code: bool
    #: 마지막 계산에서 변수가 읽었습니다.
    read: bool


def kept_on_this_pc(model: ModelSnapshot) -> tuple[list[str], list[str]]:
    """보드가 이 PC 에 둔 것의 이름입니다. 고친 표와, 실행 탭에서 고쳐 기억한 입력입니다.

    `ujuboard export` 는 둘 다 쓰지 않습니다. 설정과 원본 표만으로 계산해야 다른 PC 에서도 같은 값이 나옵니다.
    """
    remembered = recent.read(recent.path_for(model.model_dir, board_settings.work_dir()), model.package)
    return edited_tables(edits_folder(model.model_dir)), [key for key in RUN_TAB_KEYS if key in remembered]


class BoardRuntime:
    """모델 하나를 열고 계산합니다."""

    def __init__(
        self,
        model: ModelSnapshot,
        *,
        view: ViewFile | None = None,
        recent_path: Path | None = None,
        edits_dir: Path | None = None,
    ) -> None:
        """실행 입력은 작업 폴더의 `uju.toml` 에서 읽습니다. `view` 를 주면 그 보기 파일에서 읽습니다.

        `recent_path` 는 실행 탭에서 고친 값을 기억하는 파일이고, `edits_dir` 는 고친 표 폴더입니다. 주지 않으면
        기억하지 않고 표를 고칠 수 없습니다.
        """
        start = view_inputs(view) if view else config_inputs()
        self.lock = threading.RLock()
        self.model = model
        self.view = ProductView(read_index(model.folder, view.product if view else None))
        self.run_tab = RunTab(start, model.package, recent_path, remembers=view is None)
        self.tables = TableEdits(edits_dir, self._table_dirs, self.lock) if edits_dir else None
        self.live = self._live_model(model.analyzers)
        self.status = self._recalled_status()
        #: 마지막 「계산」이 실패한 이유입니다.
        self.problem: problems.Problem | None = None
        #: 마지막으로 계산한 실행 탭의 값입니다. 계산하지 않았거나 계산이 실패했으면 `None` 이고, 그동안 값을 보이지
        #: 않습니다.
        self.computed: dict[str, Any] | None = None
        #: `computed` 가 바뀔 때마다 1 씩 커집니다. 화면은 이 번호로 자기가 읽은 계산의 값인지 확인합니다. 시작한
        #: 시각에서 세므로, 보드를 다시 시작해도 열어 둔 화면이 앞서 받은 값을 새 계산의 값으로 보이지 않습니다.
        self.computed_id = int(time.time())
        #: 화면이 처음에 고를 변수입니다. 보기 파일이 정합니다.
        self.initial_variable = view.variable if view else None
        self._record_names = start.record_names
        self._load_at_start()

    # ---- 모델 -------------------------------------------------------------------------------------

    def _live_model(self, reuse: Iterable[ModelAnalyzer]) -> LiveModel:
        edits_dir = self.tables.folder if self.tables else None
        return LiveModel(self.model.folder, self.model.package, edits_dir=edits_dir, reuse=reuse)

    def _load(self) -> None:
        """아직 import 하지 않은 모델을 import 합니다."""
        if not self.live.is_loaded:
            values = self.run_tab.values
            self.live.load(values.get("num_scenarios"), values.get("axes"), self.view.index.product)
            self.run_tab.model_defaults = self.live.defaults

    def _load_at_start(self) -> None:
        """첫 「계산」이 빨라지도록 보드를 열 때 모델을 import 하고 처음 값을 적용합니다.

        모델 코드에 오류가 있어도 보드를 엽니다. 「계산」을 누르면 같은 오류를 「문제」로 보입니다.
        """
        with contextlib.suppress(Exception):
            self._load()
        if self.live.is_loaded:
            with contextlib.suppress(InputsError):
                self._apply(self.run_tab.values)

    def _refresh_code(self) -> list[str]:
        """모델 폴더의 코드가 바뀌었으면 새 사본으로 바꿉니다. 상태 줄에 알릴 문구를 반환합니다.

        새 사본을 만들다 실패하면 앞의 모델을 그대로 둡니다.
        """
        if not self.model.model_dir.is_dir():
            return [
                "The model folder is unreachable, so code changes were not checked and the code already read was used."
            ]
        if not snapshot.is_outdated(self.model):
            return []
        reuse = self.live.analyzers
        fresh = snapshot.prepare(self.model.model_dir, run_inputs=self.run_tab.values, previous=self.model, reuse=reuse)
        view = ProductView(read_index(fresh.folder, self.view.index.product))
        self.live.unload()
        self.model, self.view = fresh, view
        self.live = self._live_model(fresh.analyzers or reuse)
        self._load()
        # 사본이 캐시에 있었으면 색인을 만들지 않았으므로 지금 만든 분석기가 분석한 수입니다.
        analyzed = max(analyzer.reuse.analyzed for analyzer in fresh.analyzers or [self.live.analyzer()])
        return [f"The model code changed and was read again. Analyzed {counted(analyzed, 'definition')} again."]

    def prewarm(self) -> int:
        """「계산할 변수」의 본문을 미리 컴파일하고, 컴파일한 정의의 수를 반환합니다. 다른 스레드에서 부릅니다.

        실패하면 0 입니다. 「계산」이 같은 예외를 「문제」로 보입니다.
        """
        try:
            with self.lock:
                model, names = self.live.instance, self.compute_names()
                product = model.product
            # 컴파일에 몇 초가 걸리므로 잠금을 잡지 않습니다. 모델 클래스만 쓰므로 그동안 계산해도 됩니다.
            return uju.compute.prepare_bodies(type(model), product, names)
        except Exception:
            return 0

    # ---- 상품 -------------------------------------------------------------------------------------

    def _select_product(self, name: str | None) -> None:
        """보는 상품을 바꿉니다. 이 보드에 없는 상품이면 `BoardError` 입니다."""
        if name is not None and name != self.view.index.product:
            self.view = ProductView(read_index(self.model.folder, name))
            if self.live.is_loaded:
                self.live.bind_product(name)

    def _follow_file_product(self) -> None:
        """계약 파일이 정한 상품을 봅니다. 다른 상품의 그래프에는 그 계약이 쓰는 정의가 없습니다."""
        wanted = self.live.file_product()
        products = self.view.index.products
        if wanted is None or not products:
            return
        for name in products:
            if self.live.product_named(name) == wanted:
                self._select_product(name)
                return
        raise BoardError(
            f"The product of the policy file is not on this board: {wanted} (products on this board: "
            f"{', '.join(products)}). Choose a policy file of one of these products, or add that product to [build] "
            f"products in {CONFIG_FILENAME} and start the board again."
        )

    # ---- 실행 탭 ----------------------------------------------------------------------------------

    def _table_dirs(self) -> list[str]:
        return self.run_tab.shown()["table_dirs"] or []

    def _recalled_status(self) -> RuntimeStatus | None:
        """기억한 값으로 시작했음을 알리는 상태입니다."""
        if not self.run_tab.recalled:
            return None
        source = self.run_tab.source or "empty"
        return RuntimeStatus(
            "info",
            "Loaded the Run tab values from last time.",
            f"Fields remembered on this PC: {', '.join(self.run_tab.recalled)}. The other fields hold {source} values. "
            f"To go back to {source} values, press Reset on the Run tab.",
        )

    @locked
    def save_inputs(self, given: Mapping[str, Any]) -> None:
        """실행 탭의 값을 바꾸고 이 PC 에 기억합니다. 계산하지 않습니다."""
        self.run_tab.update(given)

    @locked
    def reset_inputs(self) -> None:
        """실행 탭의 값을 처음 값으로 되돌리고 기억한 값을 지웁니다. 계산하지 않습니다."""
        self.run_tab.reset()
        self.status = None

    def check_run_inputs(self) -> None:
        """`uju.toml` 의 축과 기록 변수가 모델에 없으면 `BoardError` 입니다. `uju run` 과 같은 검사입니다.

        축은 보드를 시작한 뒤 고칠 수 없으므로 시작할 때 검사합니다. 모델을 import 하지 못했으면 축은 검사하지 않습니다.
        """
        mistakes = []
        if self.live.is_loaded:
            try:
                resolve_axes(self.run_tab.values.get("axes"), self.live.analyzer().axis_defaults)
            except ValueError as error:
                mistakes.append(str(error))
        if unknown := self.unknown_names(self._record_names):
            mistakes.append(f"{VARS_FROM_CONFIG} has variable names the model does not know: {', '.join(unknown)}")
        if mistakes:
            lines = "\n".join(f"  - {mistake}" for mistake in mistakes)
            raise BoardError(
                f"The run inputs do not match the model, so nothing is computed (the same check as uju run):\n{lines}\n"
                "  → If it is a typo, fix the name and run again."
            )

    def unknown_names(self, names: Iterable[str]) -> list[str]:
        """어느 상품에도 없는 변수 이름입니다."""
        missing = [name for name in names if name not in self.view]
        known = index_names(self.model.folder) if missing else ()
        return [name for name in missing if name not in known]

    def unknown_compute_vars(self) -> list[str]:
        """「계산할 변수」 가운데 어느 상품에도 없는 이름입니다."""
        return self.unknown_names(self.run_tab.values.get("compute_vars") or ())

    def compute_names(self) -> list[str] | None:
        """「계산할 변수」 가운데 지금 상품에 있는 이름입니다. 실행 입력에 없으면 `None` 이고 모든 변수를 계산합니다."""
        chosen = self.run_tab.values.get("compute_vars")
        return None if chosen is None else [name for name in chosen if name in self.view]

    # ---- 계산 -------------------------------------------------------------------------------------

    @locked
    def compute(self, given: Mapping[str, Any] | None = None) -> list[str]:
        """실행 탭의 값을 적용하고 「계산할 변수」를 계산합니다. 상태 줄에 알릴 문구를 반환합니다.

        `given` 은 실행 탭에서 고친 값입니다. 적용한 뒤 이 PC 에 기억합니다. 바뀐 모델 코드와 표 파일은 다시 읽습니다.

        실패하면 이유를 `status` 에 적고 예외를 발생시킵니다. 실행 탭의 값이 틀렸으면 `InputsError`, 계산할 변수가
        없으면 `NothingToComputeError` 이고, 모델 코드의 예외는 `problem` 에도 적습니다.
        """
        given = given or {}
        self._set_computed(None)
        self.problem = None
        with self._reporting(problems.READ_CODE):
            notes = self._refresh_code()
            self._load()
        if self._apply({**self.run_tab.values, **given}):
            notes.append("A table file or policy file changed and was read again.")
        self.run_tab.update(given)
        names = self.compute_names()
        if names == []:
            raise self._nothing_to_compute()
        with self._reporting(problems.COMPUTE):
            self.live.compute(names)
        self._set_computed(self.run_tab.shown())
        notes += self._left_out()
        self.status = computed_status(notes)
        return notes

    def _apply(self, values: Mapping[str, Any]) -> bool:
        """실행 탭의 값을 모델에 적용합니다. 바뀐 표 파일이나 계약 파일을 다시 읽게 했으면 참을 반환합니다."""
        try:
            files_changed = self.live.apply(values)
            self._follow_file_product()
        except Exception as error:
            self.status = RuntimeStatus("error", "Could not apply the Run tab values.", str(error))
            raise InputsError(str(error)) from error
        return files_changed

    def _nothing_to_compute(self) -> NothingToComputeError:
        if self.run_tab.values["compute_vars"]:
            message = (
                'The chosen variables are not in the graph of the current product. Fix "Variables to compute" on the '
                "Run tab."
            )
        else:
            message = (
                'There are no variables to compute. Choose at least one under "Variables to compute" on the Run tab.'
            )
        self.status = RuntimeStatus("warning", message)
        return NothingToComputeError(message)

    def _left_out(self) -> list[str]:
        """계산에 쓴 고친 표와, 계산에 쓰지 않은 것을 알리는 문구입니다."""
        notes = []
        if unknown := self.unknown_compute_vars():
            notes.append(
                f"Variables not in the model were not computed: {', '.join(unknown)}. Remove them from "
                '"Variables to compute" on the Run tab.'
            )
        if self.tables and (edited := self.tables.edited()):
            notes.append(f"Computed with {counted(len(edited), 'edited table')}: {', '.join(edited)}")
        if self.tables and (unsaved := self.tables.unsaved()):
            notes.append(f"Edits in {counted(len(unsaved), 'unsaved table')} not used: {', '.join(unsaved)}")
        return notes

    def _set_computed(self, values: dict[str, Any] | None) -> None:
        self.computed = values
        self.computed_id += 1

    @contextlib.contextmanager
    def _reporting(self, stage: problems.Stage) -> Iterator[None]:
        """블록에서 난 예외를 「문제」로 적고 그대로 발생시킵니다. 표 폴더의 오류는 실행 탭 값의 오류로 바꿉니다."""
        try:
            yield
        except SameTableNameError as error:
            # 모델 코드가 아니라 표 폴더를 고쳐야 하는 오류입니다.
            self.status = RuntimeStatus("error", "Could not read the table folders.", str(error))
            raise InputsError(str(error)) from error
        except Exception as error:
            self.problem = self.describe(error, stage)
            self.status = RuntimeStatus("error", "Compute failed.", "See the Problem box on the Run tab.")
            raise

    def describe(self, error: BaseException, stage: problems.Stage = problems.COMPUTE) -> problems.Problem:
        """모델 코드의 예외를 「문제」로 바꿉니다."""
        files = problems.ModelFiles(self.model.package, self.model.model_dir, self.model.folder.parent)
        return problems.from_exception(error, stage=stage, files=files, variables=self.view)

    @locked
    def computed_values(self, names: list[str] | None, computed_id: int | None = None) -> Computed:
        """변수들의 값이 있는 계산 결과입니다. 계산하지 않은 변수는 지금 실행 탭의 값으로 계산합니다. `None` 이면 모든
        변수입니다.

        `computed_id` 는 화면이 읽은 계산의 번호입니다. 지금 번호와 다르면 `RecomputedError` 입니다.
        """
        if computed_id is not None and computed_id != self.computed_id:
            raise RecomputedError("Another tab or window computed again after this page read the values.")
        return self.live.compute(names)

    @locked
    def variable_tables(self, name: str) -> list[VariableTable]:
        """변수가 읽는 표입니다. 소스에 이름이 있는 표가 먼저입니다. 모르는 변수이면 `KeyError` 입니다."""
        listed = {table.casefold(): table for table in self.tables.names()} if self.tables else {}
        in_code = names_in_source(self.view.definition(name)["source"], listed.values())
        reads = self.live.table_reads.tables_of(name) if self.live.table_reads else []
        read = [listed[table.casefold()] for table in reads if table.casefold() in listed]
        return [VariableTable(table, table in in_code, table in read) for table in dict.fromkeys([*in_code, *read])]

    # ---- 보기 파일 --------------------------------------------------------------------------------

    @locked
    def view_file(self, variable: str | None = None) -> ViewFile:
        """지금 실행 탭의 값과 고른 변수로 만든 보기 파일입니다."""
        extras = {key: value for key in EXTRA_KEYS if (value := self.run_tab.values.get(key))}
        return ViewFile(
            model=self.model.model_dir,
            package=self.model.package,
            digest=self.model.digest,
            version=self.model.version,
            inputs=viewfile.absolute_inputs({**self.run_tab.shown(), **extras}),
            product=self.view.index.product,
            variable=variable,
        )

    @locked
    def open_view(self, view: ViewFile) -> None:
        """열려 있는 보드에 보기 파일을 적용하고 계산합니다.

        다른 모델의 파일이거나, 모델을 import 하기 전에 정하는 값이 다르면 `BoardError` 입니다. 그 파일은
        `ujuboard serve <파일>` 로 새 보드에서 엽니다.
        """
        if (view.package, view.digest) != (self.model.package, self.model.digest):
            raise BoardError(
                f"This view file was saved from another model: {view.model} ({view.version or 'no version'})\n"
                f"  → This board is {self.model.model_dir}. Start a new one with `ujuboard serve <view file>`."
            )
        inputs = view_inputs(view).values
        if changed := [
            key for key in IMPORT_KEYS if (inputs.get(key) or None) != (self.run_tab.values.get(key) or None)
        ]:
            raise BoardError(
                f"{', '.join(changed)} in the view file differs from this board. These values need the model to be "
                "imported again.\n"
                "  → Start a new board with `ujuboard serve <view file>`."
            )
        self._select_product(view.product)
        self.run_tab.stop_remembering()
        # 파일에 없는 모델 입력은 모델의 기본값입니다. 「계산할 변수」가 없으면 지금 값을 그대로 씁니다.
        model_inputs = {key: inputs.get(key) for key in (*CTOR_KEYS, *POST_KEYS, "params")}
        self.compute_view(view, model_inputs | {key: inputs[key] for key in BOARD_KEYS if key in inputs})

    @locked
    def compute_view(self, view: ViewFile, given: Mapping[str, Any] | None = None) -> None:
        """보기 파일의 값으로 계산하고, 파일을 저장한 때와 다른 점을 상태에 적습니다."""
        differences = self._view_differences(view)
        try:
            notes = self.compute(given)
        except NothingToComputeError as error:
            title = "Opened the view file. Choose the variables to compute."
            self.status = RuntimeStatus("info", title, "\n".join([str(error), *differences]))
        except Exception:
            # 이 PC 에 없는 경로가 실패한 이유일 수 있습니다.
            self.status = dataclasses.replace(self.status, detail="\n".join([self.status.detail, *differences]))
            raise
        else:
            self.status = view_status(differences, notes)

    def _view_differences(self, view: ViewFile) -> list[str]:
        differences = []
        if view.digest != self.model.digest:
            differences.append(
                "The model that saved the view file and the current model differ in content (the label of the same "
                f"folder {view.model} may have been replaced)."
            )
        differences += [f"Path not found on this PC: {path}" for path in viewfile.missing_paths(view.inputs)]
        return differences
