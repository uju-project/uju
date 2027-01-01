"""캐시에 없는 빌드를 만드는 하위 프로세스입니다. :mod:`uju.cli.target` 이 `python -m uju.cli._bake` 로 실행합니다.

무엇을 빌드할지는 stdin 의 JSON 문서로 받습니다(:func:`uju.build.target.bake_document`). 설정 파일을 읽지 않으므로, 모델
폴더에 다른 설정이 있어도 부모가 계산한 지문과 같은 빌드를 만듭니다. 별도의 프로세스이므로 모델과 분석기가 쓴 메모리는
실행 전에 모두 반환됩니다.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from uju import __version__ as UJU_VERSION
from uju import modelpackage
from uju.axes import set_axes
from uju.build import builder
from uju.build import cache as buildcache
from uju.compiler.toolchain import platform_tag
from uju.console import configure_console
from uju.lanes import set_lane_axis
from uju.modelload import import_model
from uju.run.runner import end_on_interrupt

from . import gate
from . import output as cli_output
from .build_cmd import builder_narration

#: 부모의 출력 수준입니다. 둘 가운데 하나만 줍니다.
VERBOSE_FLAG = "-v"
QUIET_FLAG = "-q"


def bake(document: Mapping[str, Any]) -> int:
    """문서가 정한 빌드를 만들고 종료 코드를 반환합니다."""
    model_root = Path(document["model_root"])
    key = buildcache.BuildKey.from_payload(document["key"])
    _require_same_conditions(model_root, key)
    # 엔진의 배열 크기가 두 값으로 정해지므로 모델을 임포트하기 전에 설정합니다.
    set_lane_axis(key.num_scenarios)
    set_axes(dict(key.axes))
    module, model_cls = gate.import_checked(lambda: import_model(key.package, root=model_root))
    gate.require_products(model_cls, key.products)
    with builder_narration():
        builder.run(
            module,
            model_cls,
            document["build_dir"],
            outputs=list(key.outputs),
            products=key.products,
            # 빌드 폴더는 곧 항목의 경로로 옮기므로, 폴더의 경로와 실행 방법을 출력하지 않습니다.
            usage_hint=False,
            vars_source=document["vars_source"],
        )
    return 0


def _require_same_conditions(model_root: Path, key: buildcache.BuildKey) -> None:
    """부모가 지문을 계산한 뒤 모델이 바뀌었거나 다른 uju 로 실행했으면 중단합니다.

    그대로 빌드하면 지문과 다른 빌드가 됩니다.
    """
    package_dir = model_root / key.package
    if not package_dir.is_dir():
        raise ValueError(f"Model package not found: {package_dir}")
    current = replace(
        key,
        sources=modelpackage.hash_sources(package_dir),
        uju_version=UJU_VERSION,
        uju_source=buildcache.uju_source_digest(),
        platform=platform_tag(),
    )
    names = ("sources", "uju_version", "uju_source", "platform")
    if differing := [name for name in names if getattr(current, name) != getattr(key, name)]:
        raise ValueError(
            "The conditions the fingerprint was computed with differ from the conditions of this build: "
            f"{', '.join(differing)}\n"
            f"  Model folder: {model_root}\n"
            "  → The model folder changed after the fingerprint was computed, or another uju is running. Run again."
        )


def main() -> int:
    # Ctrl-C 는 부모도 함께 받고, 중단했다는 줄은 부모가 출력합니다.
    end_on_interrupt()
    configure_console()
    if VERBOSE_FLAG in sys.argv[1:]:
        cli_output.set_verbosity(cli_output.VERBOSE)
    elif QUIET_FLAG in sys.argv[1:]:
        cli_output.set_verbosity(cli_output.QUIET)
    document = json.loads(sys.stdin.buffer.read())
    return cli_output.exit_code(lambda: bake(document))


if __name__ == "__main__":
    raise SystemExit(main())
