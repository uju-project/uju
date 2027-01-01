"""샤드를 합치는 계획입니다. 샤드 기록만 보고 무엇을 어떤 순서로 더하고 이을지 정합니다.

:func:`plan_merge` 가 만든 계획을 :mod:`uju.run.merging` 이 실행합니다. CLI 가 파서를 만들 때 임포트하므로 numpy 와
pandas 를 임포트하지 않습니다.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from .identity import require_same_build, require_same_run
from .manifest import FailedPolicy, Manifest
from .slices import FileShare, Slice, format_slice, plan_shares, resolve_slice, total_rows

_RUN_AGAIN = (
    "Run all shards again with the same inputs, model copy, uju version and [build] settings, then merge. Nodes may "
    "have read different copies, or the inputs changed between shards."
)


@dataclass(frozen=True)
class PolicyGroup:
    """같은 계약 구간을 계산한 샤드들입니다.

    시나리오를 나눈 샤드들이라 `by_policy` 는 저마다 전체 평균의 일부입니다. 그룹 안에서는 더하고 그룹끼리는 계약 순서로
    잇습니다.
    """

    start: int
    stop: int
    #: 합칠 기록들에서의 위치. 시나리오 순서입니다.
    sources: tuple[int, ...]


@dataclass(frozen=True)
class StemPlan:
    """계약 파일 하나를 합치는 계획입니다."""

    stem: str
    rows: int
    #: 합친 `by_policy` 가 담을 행.
    share: Slice
    #: 계약 순서입니다. 합칠 구간에 이 파일의 계약이 없으면 비어 있습니다.
    groups: tuple[PolicyGroup, ...]

    @property
    def sources(self) -> tuple[int, ...]:
        """`by_scenario` 와 `by_month` 에 더할 샤드 전부입니다."""
        return tuple(source for group in self.groups for source in group.sources)


@dataclass(frozen=True)
class MergePlan:
    stems: tuple[StemPlan, ...]
    #: 합친 폴더에 쓸 기록.
    manifest: Manifest


def plan_merge(
    manifests: Sequence[Manifest], *, policies: Slice | None = None, scenarios: Slice | None = None
) -> MergePlan:
    """샤드들이 합칠 구간을 겹치지 않고 빈틈없이 덮는지 보고 계획을 만듭니다. 아니면 `ValueError` 입니다.

    `policies` 와 `scenarios` 를 주지 않으면 전체를 합칩니다. 일부만 합치려면 구간을 주어야 합니다. 빠진 샤드가 있는데
    그대로 합치면 합계가 작아져도 알 수 없기 때문입니다. 합친 기록에도 구간을 적으므로 결과를 다시 더 큰 구간으로 합칠
    수 있습니다.
    """
    _require_mergeable(manifests)
    head = manifests[0]
    files = [(share.stem, share.rows) for share in head.files]
    target_policies = resolve_slice(policies, total_rows(files), "target policy range")
    target_scenarios = resolve_slice(scenarios, head.num_scenarios, "target scenario range")
    shares = plan_shares(files, target_policies)
    policy_hint = _target_hint([one.policies for one in manifests], "--policies", policies is not None)
    stems = tuple(
        _plan_stem(share, manifests, target_scenarios, policy_hint, scenarios is not None) for share in shares
    )
    merged = replace(
        head,
        policies=target_policies,
        scenarios=target_scenarios,
        files=shares,
        model_version=_agreed(one.model_version for one in manifests),
        model_digest=_agreed(one.model_digest for one in manifests),
        policy_digests=_merged_policy_digests(manifests),
        tables_read=tuple(sorted({item for one in manifests for item in one.tables_read})),
        failed=_merged_failures(manifests),
        horizon_cut=_merged_count(manifests, "horizon_cut"),
        axis_cut=_merged_count(manifests, "axis_cut"),
        nonfinite_policies=_merged_count(manifests, "nonfinite_policies"),
        worker=None,
        path=None,
    )
    return MergePlan(stems, merged)


def _require_mergeable(manifests: Sequence[Manifest]) -> None:
    if not manifests:
        raise ValueError("There are no shards to merge.")
    for manifest in manifests:
        if manifest.patch:
            raise ValueError(
                f"A patch record cannot be merged: {manifest.path}\n"
                "  → It is the output of `uju retry` rerunning scattered policies. That command applies it in "
                "place to the target folder; it is not merged as a shard."
            )
    head = manifests[0]
    for other in manifests[1:]:
        require_same_run(head, other, "These are not shards of the same computation; they differ", _RUN_AGAIN)
        if other.table_content_digest != head.table_content_digest:
            raise ValueError(
                f"The table file fingerprints differ between shards.\n  {head.path}: {head.table_content_digest}\n"
                f"  {other.path}: {other.table_content_digest}\n  → {_RUN_AGAIN}"
            )
    require_same_build(manifests, _RUN_AGAIN)


# =============================================================================
# 구간
# =============================================================================
def _plan_stem(
    target: FileShare,
    manifests: Sequence[Manifest],
    scenarios: Slice,
    policy_hint: str,
    scenarios_given: bool,
) -> StemPlan:
    """계약 파일 하나에서 샤드들의 계약 구간과 시나리오 구간이 `target` 과 `scenarios` 를 덮는지 봅니다."""
    members: dict[Slice, list[int]] = {}
    for index, manifest in enumerate(manifests):
        share = manifest.share(target.stem)
        if share is not None and not share.empty:
            members.setdefault((share.start, share.stop), []).append(index)

    label = f"Policy file '{target.stem}'"
    paths = [one.path for one in manifests]
    _require_cover(sorted(members), (target.start, target.stop), f"{label}: policy", policy_hint, paths)
    groups = []
    for policies, indexes in sorted(members.items()):
        indexes.sort(key=lambda index: manifests[index].scenarios)
        ranges = [manifests[index].scenarios for index in indexes]
        _require_cover(
            ranges,
            scenarios,
            f"{label}, policies {format_slice(policies)}: scenario",
            _target_hint(ranges, "--scenarios", scenarios_given),
            [paths[index] for index in indexes],
        )
        groups.append(PolicyGroup(*policies, tuple(indexes)))
    return StemPlan(target.stem, target.rows, (target.start, target.stop), tuple(groups))


def _require_cover(ranges: Sequence[Slice], target: Slice, label: str, hint: str, paths: Sequence[Path | None]) -> None:
    """정렬한 구간들이 `target` 을 겹치지 않고 빈틈없이 덮는지 봅니다.

    `hint` 는 `target` 의 앞이나 뒤가 비었을 때만 적습니다. 가운데가 비면 합칠 구간을 바꾸어도 덮을 수 없습니다.
    """
    shards = "\n".join(f"  Shard: {path}" for path in dict.fromkeys(paths))
    start, stop = target
    covered = start
    for first, last in [*ranges, (stop, stop)]:
        if first < start or last > stop:
            raise ValueError(
                f"{label} ranges cover more than the target: {format_slice((first, last))} is outside "
                f"the target {format_slice(target)}.\n"
                f"  To merge more than the target, widen the target range by that much.\n{shards}"
            )
        if first < covered:
            raise ValueError(
                f"{label} ranges overlap; the overlap would be added twice.\n"
                f"  {format_slice((first, last))} overlaps the range before it (end {covered}).\n{shards}"
            )
        if first > covered:
            at_the_edge = covered == start or first == stop
            raise ValueError(
                f"{label} ranges have a gap: no shard covers {covered}:{first}.\n"
                + (f"{hint}\n" if at_the_edge and hint else "")
                + shards
            )
        covered = last


def _target_hint(ranges: Iterable[Slice], option: str, given: bool) -> str:
    """샤드들이 합칠 구간의 앞이나 뒤를 덮지 못할 때 할 일입니다. 샤드들이 이어지지 않으면 빈 문자열입니다."""
    distinct = sorted(set(ranges))
    if any(before[1] != after[0] for before, after in itertools.pairwise(distinct)):
        return ""
    covered = format_slice((distinct[0][0], distinct[-1][1]))
    if given:
        return (
            f"  → Add shards for the missing ranges, or narrow the target {option} to the range the shards cover "
            f"({covered})."
        )
    return f"  → To merge only part of the range, declare the target range to uju merge with {option} {covered}."


# =============================================================================
# 합친 기록
# =============================================================================
def _agreed(values: Iterable[str]) -> str:
    """모두 같으면 그 값이고, 다르거나 모르는 샤드가 있으면 빈 문자열입니다."""
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else ""


def _merged_policy_digests(manifests: Sequence[Manifest]) -> tuple[tuple[str, str], ...]:
    """샤드들이 읽은 계약 파일의 지문을 모읍니다. 같은 파일을 서로 다른 내용으로 읽었으면 `ValueError` 입니다."""
    found: dict[str, tuple[str, Path | None]] = {}
    for manifest in manifests:
        for stem, digest in manifest.policy_digests:
            known, path = found.setdefault(stem, (digest, manifest.path))
            if known != digest:
                raise ValueError(
                    f"The fingerprint of policy file {stem} differs between shards.\n"
                    f"  {path}: {known}\n  {manifest.path}: {digest}\n  → {_RUN_AGAIN}"
                )
    return tuple(sorted((stem, digest) for stem, (digest, _path) in found.items()))


def _merged_failures(manifests: Sequence[Manifest]) -> tuple[FailedPolicy, ...]:
    """샤드들의 실패 기록을 모읍니다. 같은 계약이 시나리오 샤드마다 실패했으면 모두 남깁니다."""
    distinct = {item.sort_key: item for manifest in manifests for item in manifest.failed}
    return tuple(distinct[key] for key in sorted(distinct))


def _merged_count(manifests: Sequence[Manifest], attribute: str) -> int:
    """계약의 수를 더합니다. 시나리오를 나눈 샤드들은 같은 계약을 세었으므로 계약 구간마다 가장 큰 수를 씁니다."""
    counts: dict[Slice, int] = {}
    for manifest in manifests:
        counts[manifest.policies] = max(counts.get(manifest.policies, 0), getattr(manifest, attribute))
    return sum(counts.values())
