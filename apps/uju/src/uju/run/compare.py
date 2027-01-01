"""두 산출물 폴더를 산출물마다 정한 규칙으로 비교합니다. `uju compare` 가 씁니다.

허용오차를 주지 않으면 산출물마다 다음 규칙을 씁니다.

- `by_policy` 는 바이트까지 같아야 합니다. 행 하나가 계약 하나의 계산이라 나눠 실행하거나 재시도해도 값이 같습니다.
  시나리오를 나눠 실행한 것만 예외입니다. 샤드의 값을 더하므로 마지막 자리가 다를 수 있습니다.
- `by_scenario` 와 `by_month` 는 상대 차이가 :data:`AGGREGATE_RTOL` 안이어야 합니다. 여러 계약의 값을 더하므로 더하는
  순서만 달라도 마지막 자리가 다릅니다.

허용오차의 식은 numpy `assert_allclose` 와 같은 `|A - B| <= atol + rtol * |B|` 입니다. NaN 은 NaN 하고만, 무한대는 같은
무한대하고만 같습니다.

비교할 산출물은 폴더가 아니라 두 샤드 기록에서 고릅니다. 같은 폴더에 여러 번 실행하면 이전 실행의 파일이 남아 있을 수
있기 때문입니다. 빌드나 모델이 다른 것은 알리기만 합니다. 서로 다른 빌드의 값을 비교하는 것이 이 명령의 주된 용도입니다.

파서가 이 모듈을 임포트하므로 numpy 와 pandas 를 쓰는 :mod:`uju.run.framediff` 는 함수 안에서 임포트합니다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .manifest import Manifest
from .outputs import BY_POLICY, declared_outputs, output_path, output_stems

if TYPE_CHECKING:
    from .framediff import FrameComparison

#: 규칙의 종류입니다. `--json` 의 `rule.kind` 에 적습니다.
RULE_BYTES = "bytes"
RULE_RELATIVE = "relative"
RULE_ABSOLUTE = "absolute"

#: `by_scenario` 와 `by_month` 의 상대 허용오차입니다.
#:
#: 더하는 순서만 다른 합계의 차이는 더한 값의 수(계약 × 시나리오)에 따라 커집니다. 시나리오가 하나이고 계약이 수십만
#: 건이면 1e-13 안쪽이고, 시나리오가 수만 개면 이 값을 넘습니다(그때는 `--rtol` 로 넓힙니다). 계산이 달라진 것은 계약
#: 하나만 달라져도 대개 이보다 큽니다. 합계가 0 에 가까우면 상대 차이가 커지는데, 값의 단위를 알 수 없으므로 절대
#: 허용오차는 사용자가 정합니다.
AGGREGATE_RTOL = 1e-12

#: 두 기록에서 이 항목이 다르면 산출물의 행이 서로 달라 비교할 수 없습니다.
ALIGNMENT_FIELDS = ("policies", "scenarios", "num_scenarios", "group_by", "groups")


@dataclass(frozen=True)
class Rule:
    """산출물 하나를 비교하는 규칙입니다."""

    kind: str
    rtol: float = 0.0
    atol: float = 0.0

    @property
    def exact(self) -> bool:
        """바이트까지 같아야 하는 규칙인지입니다."""
        return self.kind == RULE_BYTES

    def describe(self) -> str:
        if self.exact:
            return "byte-identical"
        pieces = [f"relative {self.rtol:g}"] if self.rtol else []
        if self.atol or not pieces:
            pieces.append(f"absolute {self.atol:g}")
        return " + ".join(pieces)

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "rtol": self.rtol, "atol": self.atol}


def default_rule(part: str) -> Rule:
    """허용오차를 주지 않았을 때 산출물 `part` 의 규칙입니다."""
    return Rule(RULE_BYTES) if part == BY_POLICY else Rule(RULE_RELATIVE, rtol=AGGREGATE_RTOL)


def choose_rule(part: str, rtol: float | None = None, atol: float | None = None) -> Rule:
    """산출물 `part` 의 규칙입니다. 허용오차를 하나라도 주면 모든 산출물이 그 규칙을 쓰고, 주지 않은 쪽은 0 입니다."""
    if rtol is None and atol is None:
        return default_rule(part)
    return Rule(RULE_RELATIVE if rtol else RULE_ABSOLUTE, rtol or 0.0, atol or 0.0)


# =============================================================================
# 샤드 기록
# =============================================================================
def identity(manifest: Manifest) -> dict[str, Any]:
    """산출물을 만든 빌드, 모델, 실행 입력을 나타내는 항목입니다. 사람에게 보여 줄 순서로 적습니다."""
    return {
        "build_digest": manifest.build_digest,
        "model_digest": manifest.model_digest,
        "model_version": manifest.model_version,
        "num_scenarios": manifest.num_scenarios,
        "projection_months": manifest.projection_months,
        "axes": dict(manifest.axes),
        "params": dict(manifest.params),
        "group_by": list(manifest.group_by),
        "groups": [list(row) for row in manifest.groups],
        "valuation": [manifest.valuation_year, manifest.valuation_month],
        "table_content_digest": manifest.table_content_digest,
        "tables_read": dict(manifest.tables_read),
        "policy_digests": dict(manifest.policy_digests),
        "policies": list(manifest.policies),
        "scenarios": list(manifest.scenarios),
        "run_ids": list(manifest.run_ids),
        "failed_policy_count": len(manifest.failed),
    }


def identity_diff(a: Manifest, b: Manifest) -> dict[str, list[Any]]:
    """:func:`identity` 에서 다른 항목만 `{이름: [A, B]}` 로 모읍니다."""
    right = identity(b)
    return {name: [value, right[name]] for name, value in identity(a).items() if value != right[name]}


def uneven_outputs(a: Manifest, b: Manifest) -> tuple[list[str], list[str]]:
    """한쪽 기록에만 있는 run_id 와 계약 파일을 `(A 에만, B 에만)` 으로 반환합니다."""

    def names(manifest: Manifest) -> list[str]:
        return [f"run_id {run_id}" for run_id in manifest.run_ids] + [
            f"policy file {stem}" for stem in output_stems(manifest)
        ]

    in_a, in_b = names(a), names(b)
    return [name for name in in_a if name not in in_b], [name for name in in_b if name not in in_a]


# =============================================================================
# 산출물
# =============================================================================
@dataclass(frozen=True)
class OutputResult:
    """산출물 파일 하나를 비교한 결과입니다."""

    run_id: int
    stem: str
    part: str
    rule: Rule
    comparison: FrameComparison

    @property
    def label(self) -> str:
        return f"{self.run_id}/{self.stem}.{self.part}"

    @property
    def passed(self) -> bool:
        return self.comparison.passed

    @property
    def rounding_only(self) -> bool:
        """바이트는 다르지만 차이가 모두 더하는 순서에서 생기는 크기인지입니다.

        시나리오를 나눠 실행한 `by_policy` 가 그렇습니다.
        """
        worst = self.comparison.worst
        if not self.rule.exact or not worst:
            return False
        # 차이가 큰 셀부터 있으므로, 첫 셀이 유한하면 NaN 이나 무한대와 다른 셀은 없습니다.
        return math.isfinite(worst[0].abs_diff) and self.comparison.max_rel <= AGGREGATE_RTOL

    def as_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "stem": self.stem,
            "kind": self.part,
            "rule": self.rule.as_dict(),
            **self.comparison.as_dict(),
        }


def compare_dirs(
    a_dir: Path,
    b_dir: Path,
    a: Manifest,
    b: Manifest,
    rtol: float | None = None,
    atol: float | None = None,
) -> list[OutputResult]:
    """두 기록에 모두 있는 산출물을 비교합니다. 한쪽 기록에만 있는 산출물은 :func:`uneven_outputs` 가 알려 줍니다."""
    in_b = set(declared_outputs(b))
    return [
        compare_output(a_dir, b_dir, run_id, stem, part, choose_rule(part, rtol, atol))
        for run_id, stem, part in declared_outputs(a)
        if (run_id, stem, part) in in_b
    ]


def compare_output(a_dir: Path, b_dir: Path, run_id: int, stem: str, part: str, rule: Rule) -> OutputResult:
    """산출물 파일 하나를 비교합니다."""
    from uju.tables.files import read_parquet_frame

    from .framediff import PROBLEM_MISSING, FrameComparison, compare_frames

    a_path, b_path = output_path(a_dir, run_id, stem, part), output_path(b_dir, run_id, stem, part)
    missing = [f"{label} {path}" for label, path in (("A", a_path), ("B", b_path)) if not path.is_file()]
    if missing:
        comparison = FrameComparison(PROBLEM_MISSING, f"file not found: {', '.join(missing)}")
    else:
        comparison = compare_frames(read_parquet_frame(a_path), read_parquet_frame(b_path), rule)
    return OutputResult(run_id, stem, part, rule, comparison)
