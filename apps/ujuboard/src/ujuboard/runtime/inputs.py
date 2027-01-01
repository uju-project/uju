"""보드를 열 때의 실행 입력을 작업 폴더 `uju.toml` 이나 보기 파일에서 읽습니다.

`uju.toml` 은 `uju run` 과 같은 함수(`uju.run.job.root_job`)로 읽습니다. 그래서 보드와 `uju run` 이 같은 입력으로
계산합니다. 보드는 `uju.toml` 을 고치지 않습니다. 실행 탭에서 고친 값은 이 PC 에 기억하고(`runtime/recent.py`), 다른
사람에게 줄 때는 보기 파일(`runtime/viewfile.py`)에 적습니다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from uju import config as uju_config
from uju.configcheck import require_known_entries
from uju.run.job import CTOR_KEYS, root_job
from uju.run.preflight import missing_inputs
from uju.run.slices import policy_files

from .viewfile import ViewFile

#: 모델을 만든 뒤 정하는 입력입니다. 생성자 인자는 `uju.run.job.CTOR_KEYS` 입니다.
POST_KEYS: tuple[str, ...] = ("policy_filepath", "policy_id", "scenario_id")
#: 모델에 넘기지 않고 보드가 쓰는 입력입니다. 「계산할 변수」와, 계약 파일을 고를 폴더입니다.
BOARD_KEYS: tuple[str, ...] = ("compute_vars", "policy_dir")
#: 실행 탭이 보이고 고치는 입력입니다.
RUN_TAB_KEYS: tuple[str, ...] = (*CTOR_KEYS, *POST_KEYS, *BOARD_KEYS)

#: 모델을 import 하기 전에 정하는 입력입니다. 보드를 시작한 뒤에는 바꿀 수 없습니다.
IMPORT_KEYS: tuple[str, ...] = ("num_scenarios", "axes")
#: 실행 탭에는 없고 `uju.toml` 과 보기 파일에만 있는 입력입니다.
EXTRA_KEYS: tuple[str, ...] = (*IMPORT_KEYS, "params")


@dataclass(frozen=True)
class RunInputs:
    """보드를 열 때의 실행 입력입니다."""

    #: 입력의 값입니다. 적지 않은 입력은 없습니다. 키는 `RUN_TAB_KEYS` 와 `EXTRA_KEYS` 입니다.
    values: dict[str, Any] = field(default_factory=dict)
    #: 값을 읽은 곳입니다. 실행 탭의 「되돌리기」가 보입니다. 읽은 값이 없으면 `None` 입니다.
    source: str | None = None
    #: 작업 폴더 `uju.toml` 의 기록 변수(`[[run.vars]]`)입니다. 보기 파일로 열었으면 비어 있습니다.
    record_names: Sequence[str] = ()


def config_inputs() -> RunInputs:
    """작업 폴더 `uju.toml` 의 `[run]` 과 `[[run.vars]]` 입니다. 파일이 없으면 빈 입력입니다.

    보드는 한 건을 계산하므로 `run_ids` 의 첫 번호와 `policy_dir` 의 첫 파일로 시작합니다. 정의에 없는 항목이 있거나
    경로가 없으면 `ValueError` 입니다. `[run.axis]` 처럼 이름이 틀린 항목을 두면 그 값을 읽지 않은 계산 결과를 보이게
    됩니다.
    """
    path = uju_config.config_path()
    if not path.is_file():
        return RunInputs()
    require_known_entries()
    job = root_job()
    _require_input_paths(job, path)
    values = {key: job[key] for key in (*CTOR_KEYS, "policy_dir", *EXTRA_KEYS) if key in job}
    if run_ids := job.get("run_ids"):
        values["run_id"] = run_ids[0]
    if "policy_dir" in job and (files := policy_files(job["policy_dir"])):
        values["policy_filepath"] = str(files[0])
    names = _record_names()
    return RunInputs(_completed(values, names), uju_config.CONFIG_FILENAME if values else None, names)


def view_inputs(view: ViewFile) -> RunInputs:
    """보기 파일의 실행 입력입니다. 파일에 「계산할 변수」가 없으면 이 PC 의 `uju.toml` 의 기록 변수를 씁니다."""
    values = {key: value for key, value in view.inputs.items() if key in (*RUN_TAB_KEYS, *EXTRA_KEYS)}
    return RunInputs(_completed(values, _record_names()), "view file")


def _completed(values: dict[str, Any], record_names: Sequence[str]) -> dict[str, Any]:
    """보드가 쓰는 입력(`BOARD_KEYS`) 가운데 없는 것을 채우고, 표 폴더 하나는 목록으로 바꿉니다."""
    if record_names:
        values.setdefault("compute_vars", list(record_names))
    if values.get("policy_filepath"):
        values.setdefault("policy_dir", str(Path(values["policy_filepath"]).parent))
    if isinstance(values.get("table_dirs"), str):
        values["table_dirs"] = [values["table_dirs"]]
    return values


def _record_names() -> list[str]:
    """작업 폴더 `uju.toml` 의 기록 변수 이름입니다.

    항목의 내용은 `uju run` 이 검사하므로 이름이 없는 항목은 건너뜁니다.
    """
    entries = uju_config.run_vars() if uju_config.config_path().is_file() else []
    names = (entry.get("name") for entry in entries if isinstance(entry, dict))
    return list(dict.fromkeys(name for name in names if name and isinstance(name, str)))


def _require_input_paths(job: Mapping[str, Any], config_path: Path) -> None:
    """`uju.toml` 에 적은 표 폴더와 계약 폴더가 없으면 `ValueError` 입니다. 적지 않은 입력은 확인하지 않습니다."""
    missing = [problem for problem in missing_inputs(job, True, config_path) if problem.path]
    if missing:
        lines = "\n".join(f"  - {problem.message}" for problem in missing)
        raise ValueError(
            f"Run input paths in {config_path} do not exist (relative paths are resolved from that file's folder):\n"
            f"{lines}"
        )


def list_policy_files(folder: str | Path) -> tuple[Path, list[Path]]:
    """계약 폴더의 절대 경로와 그 안의 계약 파일입니다. 폴더가 없으면 `FileNotFoundError` 입니다.

    파일 순서는 `uju run` 이 계약 번호를 매기는 순서입니다. 상대 경로는 보드를 시작한 폴더를 기준으로 합니다.
    """
    found = Path(folder).expanduser().resolve()
    if not found.is_dir():
        raise FileNotFoundError(str(found))
    return found, policy_files(found)
