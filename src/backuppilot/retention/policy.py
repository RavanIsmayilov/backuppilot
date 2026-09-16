from __future__ import annotations

from collections import OrderedDict
from datetime import timedelta

from backuppilot.common.errors import InvalidArgumentError
from backuppilot.common.time import parse_utc, utc_now
from backuppilot.domain.models import RetentionPlan, RetentionPolicy, Snapshot


def plan_retention(snapshots: list[Snapshot], policy: RetentionPolicy) -> RetentionPlan:
    if policy == RetentionPolicy(keep_named=False):
        raise InvalidArgumentError("empty retention policy is not allowed")
    if min(policy.keep_last, policy.keep_newer_days, policy.keep_daily, policy.keep_weekly, policy.keep_monthly) < 0:
        raise InvalidArgumentError("retention values must be non-negative")
    ordered = sorted(snapshots, key=lambda item: item.created_at, reverse=True)
    keep: OrderedDict[str, None] = OrderedDict()
    for snapshot in ordered[: policy.keep_last]:
        keep[snapshot.id] = None
    if policy.keep_named:
        for snapshot in ordered:
            if snapshot.name:
                keep[snapshot.id] = None
    if policy.keep_newer_days:
        cutoff = utc_now() - timedelta(days=policy.keep_newer_days)
        for snapshot in ordered:
            if parse_utc(snapshot.created_at) >= cutoff:
                keep[snapshot.id] = None
    _keep_buckets(ordered, keep, policy.keep_daily, "%Y-%m-%d")
    _keep_buckets(ordered, keep, policy.keep_weekly, "%G-W%V")
    _keep_buckets(ordered, keep, policy.keep_monthly, "%Y-%m")
    keep_set = frozenset(keep.keys())
    remove = tuple(snapshot.id for snapshot in ordered if snapshot.id not in keep_set)
    return RetentionPlan(keep_set, remove)


def _keep_buckets(
    snapshots: list[Snapshot],
    keep: OrderedDict[str, None],
    limit: int,
    date_format: str,
) -> None:
    seen: set[str] = set()
    for snapshot in snapshots:
        bucket = parse_utc(snapshot.created_at).strftime(date_format)
        if bucket in seen:
            continue
        seen.add(bucket)
        if len(seen) <= limit:
            keep[snapshot.id] = None

