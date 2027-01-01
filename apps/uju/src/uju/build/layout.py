"""빌드 폴더의 파일과 폴더 이름을 정의하고, 생성 `main.py` 에 적힌 빌드의 사실을 읽습니다.

<빌드 폴더>/
  build.done.json   완료 표식(`uju.build.marker`)
  main.py           빌드의 사실을 적은 리터럴과 실행기 호출(`uju.build.engine`)
  engine/           엔진 아티팩트
  <package>/        모델 패키지 복사본
  index/            보드가 읽는 색인(`uju.build.index`). 실행에는 쓰지 않습니다
  board/            보드가 색인에 더하는 좌표
"""

from __future__ import annotations

import ast
import contextlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Self

from uju import __version__ as UJU_VERSION

from . import cache, marker

RUNNER_FILENAME = "main.py"
ENGINE_DIRNAME = "engine"
INDEX_DIRNAME = "index"
#: 색인의 목차. 패키지 이름과 상품 목록이 있습니다.
INDEX_MANIFEST_FILENAME = "build.json"
BOARD_DIRNAME = "board"


def looks_like_build_dir(folder: Path) -> bool:
    """`uju build` 가 만든 폴더인지 봅니다. 모델 폴더를 받는 인자에 빌드 폴더를 준 실수를 찾을 때 씁니다."""
    markers = (folder / marker.MARKER_FILENAME, folder / INDEX_DIRNAME / INDEX_MANIFEST_FILENAME)
    return (folder / RUNNER_FILENAME).is_file() and any(path.is_file() for path in markers)


# =============================================================================
# 생성 main.py 의 리터럴
# =============================================================================
#: :class:`BuildFacts` 가 읽는 이름들입니다. 빌드가 적습니다(:func:`uju.build.engine.runner_literals`).
LITERAL_NAMES = (
    "BUILD_INFO",
    "BUILD_DIGEST",
    "BUILD_PRODUCTS",
    "OUTPUT_NAMES",
    "TIME_AXIS",
    "AXES_DEFAULTS",
    "PARAMS_DEFAULTS",
    "POLICY_FIELDS",
    "PRODUCT_FILES",
    "TABLE_READS",
    "ENGINE_STATE",
)


@lru_cache(maxsize=8)
def _read_literals(source: bytes) -> Mapping[str, Any]:
    """소스에서 :data:`LITERAL_NAMES` 에 대입한 값들입니다. 파싱할 수 없는 소스와 리터럴이 아닌 값은 빠집니다."""
    try:
        body = ast.parse(source).body
    except (SyntaxError, ValueError):
        return {}
    values: dict[str, Any] = {}
    for node in body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in LITERAL_NAMES:
                with contextlib.suppress(ValueError):
                    values[name] = ast.literal_eval(node.value)
    return values


@dataclass(frozen=True)
class BuildFacts:
    """생성 `main.py` 에 적힌 빌드의 사실입니다. 임포트하지 않고 파싱해서 읽으므로 모델과 엔진이 열리지 않습니다.

    적히지 않은 사실은 빈 값입니다. 다른 uju 가 만든 빌드는 :func:`rejection` 이 먼저 거절합니다.
    """

    #: 읽은 `main.py` 의 경로.
    path: Path
    #: 리터럴 이름 → 값. 파일이 없으면 `None`.
    literals: Mapping[str, Any] | None

    @classmethod
    def of(cls, build_dir: str | Path) -> Self:
        """빌드 폴더의 사실을 읽습니다. 내용이 같은 파일은 한 번만 파싱합니다."""
        path = Path(build_dir) / RUNNER_FILENAME
        return cls(path, _read_literals(path.read_bytes()) if path.is_file() else None)

    def _get(self, name: str, default: Any = None) -> Any:
        return (self.literals or {}).get(name, default)

    @property
    def build_info(self) -> dict[str, Any]:
        """빌드의 출처(uju 버전, 소스 지문, 모델)입니다."""
        return self._get("BUILD_INFO", {})

    @property
    def build_digest(self) -> str:
        """빌드의 지문입니다. 샤드 기록에 적어 다른 빌드의 샤드와 섞이지 않게 합니다."""
        return self._get("BUILD_DIGEST", "")

    @property
    def outputs(self) -> tuple[str, ...]:
        """아티팩트가 계산하는 출력 이름들입니다. 실행 입력의 `vars` 는 이 가운데서 고릅니다."""
        return tuple(self._get("OUTPUT_NAMES", ()))

    @property
    def time_axis(self) -> int | None:
        """시간 배열의 길이(`uju_spec.calc_end_max`)입니다.

        모델이 적지 않았으면 `None` 이고 `projection_months` 를 씁니다.
        """
        return self._get("TIME_AXIS")

    @property
    def axes_defaults(self) -> dict[str, int]:
        """모델이 선언한 실행 축 → 기본 폭."""
        return self._get("AXES_DEFAULTS", {})

    @property
    def params_defaults(self) -> dict[str, int | float | str]:
        """모델이 선언한 실행 매개변수 → 기본값."""
        return self._get("PARAMS_DEFAULTS", {})

    @property
    def policy_fields(self) -> dict[str, Any]:
        """모델이 읽는 계약 필드(:class:`uju.analysis.info.PolicyFields` 의 필드들)입니다."""
        return self._get("POLICY_FIELDS", {"reads": {}})

    @property
    def product_files(self) -> dict[str, str]:
        """계약 파일 이름(대문자) → 상품. 상품을 쓰지 않는 빌드에서는 비어 있습니다."""
        return self._get("PRODUCT_FILES", {})

    @property
    def build_products(self) -> tuple[str, ...]:
        """빌드에 든 상품들입니다. 상품을 쓰지 않는 빌드에서는 비어 있습니다."""
        return tuple(self._get("BUILD_PRODUCTS", ()))

    @property
    def table_reads(self) -> dict[str, list[tuple]]:
        """모델이 리터럴 이름으로 읽는 표(:meth:`uju.analysis.info.TableReads.from_literal` 의 인자)입니다."""
        return self._get("TABLE_READS", {})

    @property
    def engine_state(self) -> dict[str, int]:
        """워커가 계약마다 쓰는 메모리입니다. `fixed` 바이트에 시간 축 길이만큼의 `per_step` 바이트를 더합니다."""
        return self._get("ENGINE_STATE", {"fixed": 0, "per_step": 0})


def rejection(build_dir: str | Path) -> str | None:
    """이 uju 로 실행할 수 없는 빌드 폴더이면 이유와 다음에 할 일을 적은 문구를, 실행할 수 있으면 `None` 을 반환합니다.

    빌드 폴더는 그 폴더를 만든 uju 로만 실행합니다. 버전이 같아도 소스가 다르면 다른 uju 로 봅니다. 빌드가 끝까지 가지
    못한 폴더도 거절합니다.
    """
    facts = BuildFacts.of(build_dir)
    if facts.literals is None:
        if (Path(build_dir) / INDEX_DIRNAME).exists():
            return marker.incomplete_message(build_dir)
        return (
            f"The build folder has no {RUNNER_FILENAME}: {Path(build_dir)}\n"
            f"  → Build first with {marker.build_command(build_dir)}."
        )
    built_with, built_from = facts.build_info.get("uju_version"), facts.build_info.get("uju_source")
    source = cache.uju_source_digest()
    if (built_with, built_from) != (UJU_VERSION, source):
        if built_with != UJU_VERSION:
            origin = f"uju {built_with}" if built_with else "an unknown uju"
        else:
            origin = (
                f"the same uju {UJU_VERSION} with a different source fingerprint ({built_from or 'no fingerprint'})"
            )
        return (
            f"This build was made by {origin} (now uju {UJU_VERSION}, source {source}): {facts.path}\n"
            f"  → Build again with {marker.build_command(build_dir)}."
        )
    return marker.incomplete_message(build_dir)
