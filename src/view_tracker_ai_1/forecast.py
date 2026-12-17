"""Deterministic seven-day forecast of the rolling visits counter level."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from math import ceil, isfinite
from statistics import fmean, median
from zoneinfo import ZoneInfo

from view_tracker_ai_1.models import SeriesPoint

_WARSAW = ZoneInfo("Europe/Warsaw")
_DAY = timedelta(days=1)
_HORIZON = 7 * _DAY
LOOKBACK_DAYS = 28
_MIN_DAYS = 5
_MAX_AGE = 2 * _DAY


@dataclass(frozen=True, slots=True)
class VisitsForecast:
    """The latest observed level and a projected counter level with a residual band."""

    baseline_at: datetime
    baseline: int
    target_at: datetime
    estimate: int
    lower: int
    upper: int


def _as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.utcoffset() is None else moment.astimezone(UTC)


def _daily_levels(points: Sequence[SeriesPoint], now: datetime) -> list[tuple[date, datetime, int]]:
    today = now.astimezone(_WARSAW).date()
    daily: dict[date, tuple[datetime, int | None]] = {}
    for point in points:
        value = point.value
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            continue
        if not isinstance(point.captured_at, datetime):
            continue
        try:
            captured_at = _as_utc(point.captured_at)
            if captured_at > now:
                continue
            day = captured_at.astimezone(_WARSAW).date()
        except (OverflowError, ValueError):
            continue
        if (today - day).days >= LOOKBACK_DAYS:
            continue
        latest = daily.get(day)
        if latest is None or captured_at > latest[0]:
            daily[day] = (captured_at, value)
        elif captured_at == latest[0] and value != latest[1]:
            # Conflicting values at the same final instant make the day ambiguous.
            daily[day] = (captured_at, None)
    return [
        (day, captured_at, value)
        for day, (captured_at, value) in sorted(daily.items())
        if value is not None
    ]


def forecast_visits(points: Sequence[SeriesPoint], *, now: datetime) -> VisitsForecast | None:
    """Project the counter level, not newly gained views; the trend may decline.

    Use the last valid reading per Warsaw calendar day, for up to 28 days
    including today. Require at least five observed days, at least half the
    dates between the first and last readings, and a baseline at most 48 hours
    old. Future readings are ignored. Naive times are treated as UTC; the
    baseline is UTC and the target preserves ``now + timedelta(days=7)``.

    The median pairwise slope and median intercept use actual elapsed time.
    The band is based on mean absolute in-sample residuals, not a coverage
    guarantee. Offer status and data source are the caller's responsibility.
    """
    try:
        now_utc = _as_utc(now)
        target_at = now + _HORIZON
        target_utc = _as_utc(target_at)
    except (OverflowError, ValueError):
        return None

    daily = _daily_levels(points, now_utc)
    if len(daily) < _MIN_DAYS:
        return None
    last_day, baseline_at, baseline = daily[-1]
    span = (last_day - daily[0][0]).days + 1
    if len(daily) * 2 < span or now_utc - baseline_at > _MAX_AGE:
        return None

    # Center both coordinates on the actual baseline to avoid losing precision
    # on large absolute counter levels or timestamps.
    samples = [((at - baseline_at) / _DAY, value - baseline) for _, at, value in daily]
    try:
        slope = median((y2 - y1) / (x2 - x1) for (x1, y1), (x2, y2) in combinations(samples, 2))
        offsets = [y - slope * x for x, y in samples]
        intercept = median(offsets)
        projected_change = intercept + slope * ((target_utc - baseline_at) / _DAY)
        residual = fmean(abs(offset - intercept) for offset in offsets)
    except OverflowError:
        return None
    if not isfinite(projected_change) or not isfinite(residual):
        return None

    estimate = max(0, baseline + round(projected_change))
    radius = ceil(residual)
    return VisitsForecast(
        baseline_at=baseline_at,
        baseline=baseline,
        target_at=target_at,
        estimate=estimate,
        lower=max(0, estimate - radius),
        upper=estimate + radius,
    )
