"""샤드 기록들이 같은 계산에서 나왔는지 봅니다.

다른 계산의 산출물을 더하면 틀린 값이 오류 없이 나옵니다. 그래서 샤드를 합치거나 재시도의 결과를 반영하기 전에 실행
입력, 모델, 빌드를 비교합니다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .manifest import Manifest


def require_same_run(one: Manifest, other: Manifest, claim: str, hint: str) -> None:
    """두 기록의 실행 입력이 같은지 봅니다. 다르면 `ValueError` 입니다.

    표와 계약 파일의 내용은 비교하지 않습니다. 재시도는 자료를 고친 뒤에 다시 계산하는 명령이라 내용이 다를 수 있습니다.
    `claim` 과 `hint` 는 오류 메시지의 첫머리와 다음에 할 일입니다.
    """
    theirs = _run_inputs(other)
    for label, value in _run_inputs(one).items():
        if value != theirs[label]:
            raise ValueError(
                f"{claim} in {label}.\n  {one.path}: {value!r}\n  {other.path}: {theirs[label]!r}\n  → {hint}"
            )


def _run_inputs(manifest: Manifest) -> dict[str, Any]:
    """비교할 실행 입력입니다. 키는 오류 메시지에 적는 이름입니다."""
    return {
        "num_scenarios": manifest.num_scenarios,
        "projection_months": manifest.projection_months,
        "run_ids": manifest.run_ids,
        "valuation year and month": (manifest.valuation_year, manifest.valuation_month),
        "recorded variables (vars)": manifest.vars,
        "axes": dict(manifest.axes),
        "run parameters (params)": dict(manifest.params),
        "aggregation groups (group_by)": manifest.group_by,
        "aggregation groups (groups)": manifest.groups,
        "policy file list": [(share.stem, share.rows) for share in manifest.files],
    }


def require_same_build(manifests: Sequence[Manifest], hint: str) -> None:
    """기록들이 같은 모델과 같은 빌드에서 나왔는지 봅니다. 아니면 `ValueError` 입니다.

    노드마다 모델 사본, uju 버전, `[build]` 설정이 다르면 빌드가 다릅니다. 모델이 다르면 빌드도 다르므로 모델을 먼저
    비교해 원인을 알립니다. 모델의 지문이 없는 기록은 건너뜁니다. 빌드의 지문이 없으면 비교할 수 없으므로 오류입니다.
    """
    if unknown := [manifest for manifest in manifests if not manifest.build_digest]:
        raise ValueError(
            "A shard record has no build fingerprint (build_digest), so it cannot be told which build it belongs to.\n"
            + "\n".join(f"  {manifest.path}" for manifest in unknown)
            + "\n  → Run that shard again with the current uju (`uju run`)."
        )
    for label, attribute in (("models", "model_digest"), ("builds", "build_digest")):
        paths: dict[str, list[str]] = {}
        for manifest in manifests:
            if digest := getattr(manifest, attribute):
                paths.setdefault(digest, []).append(str(manifest.path))
        if len(paths) > 1:
            listed = "\n".join(f"  {digest}: {', '.join(found)}" for digest, found in sorted(paths.items()))
            raise ValueError(
                f"The shard records are not of the same computation: the {label} differ.\n{listed}\n  → {hint}"
            )
