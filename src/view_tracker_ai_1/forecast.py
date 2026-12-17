"""Deterministic seven-day forecast of the rolling visits counter level."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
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
_MIN_VALIDATION_FOLDS = 3
_WEEKLY_MIN_SPAN = 3 * _HORIZON.days
_WEEKLY_MIN_FOLD_SPAN = 2 * _HORIZON.days

_DailyLevel = tuple[date, datetime, int]


@dataclass(frozen=True, slots=True)
class VisitsForecast:
    """The latest observed level and a projected counter level with a residual band."""

    baseline_at: datetime
    baseline: int
    target_at: datetime
    estimate: int
    lower: int
    upper: int
    method: str = "trend"


@dataclass(frozen=True, slots=True)
class _Projection:
    estimate: int
    radius: int


def _as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.utcoffset() is None else moment.astimezone(UTC)


def _daily_levels(points: Sequence[SeriesPoint], now: datetime) -> list[_DailyLevel]:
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


def _observed_span(daily: Sequence[_DailyLevel]) -> int:
    return (daily[-1][0] - daily[0][0]).days + 1


def _trend(daily: Sequence[_DailyLevel], target: datetime) -> _Projection | None:
    _, baseline_at, baseline = daily[-1]
    # Center both coordinates on the actual baseline to reduce float rounding
    # on large absolute counter levels or timestamps.
    samples = [((at - baseline_at) / _DAY, value - baseline) for _, at, value in daily]
    try:
        slope = median((y2 - y1) / (x2 - x1) for (x1, y1), (x2, y2) in combinations(samples, 2))
        offsets = [y - slope * x for x, y in samples]
        intercept = median(offsets)
        projected_change = intercept + slope * ((target - baseline_at) / _DAY)
        residual = fmean(abs(offset - intercept) for offset in offsets)
    except OverflowError:
        return None
    if not isfinite(projected_change) or not isfinite(residual):
        return None

    return _Projection(max(0, baseline + round(projected_change)), ceil(residual))


def _naive(daily: Sequence[_DailyLevel]) -> _Projection:
    baseline = daily[-1][2]
    residual = Fraction(sum(abs(value - baseline) for _, _, value in daily), len(daily))
    return _Projection(baseline, ceil(residual))


def _weekly(daily: Sequence[_DailyLevel], target: datetime, *, min_span: int) -> _Projection | None:
    span = _observed_span(daily)
    if span < min_span or len(daily) * 5 < span * 4:  # At least 80% of dates observed.
        return None
    weekdays: list[list[int]] = [[] for _ in range(7)]
    for day, _, value in daily:
        weekdays[day.weekday()].append(value)
    if any(len(values) < 2 for values in weekdays):
        return None
    try:
        target_weekday = target.astimezone(_WARSAW).weekday()
    except (OverflowError, ValueError):
        return None

    # Exact medians and residuals keep integer levels precise even above 2**53.
    medians = []
    for values in weekdays:
        values.sort()
        middle = len(values) // 2
        medians.append(Fraction(values[(len(values) - 1) // 2] + values[middle], 2))
    residual = sum(abs(value - medians[day.weekday()]) for day, _, value in daily) / len(daily)
    return _Projection(round(medians[target_weekday]), ceil(residual))


def _rolling_errors(daily: Sequence[_DailyLevel], *, weekly: bool) -> list[dict[str, int]]:
    levels_by_day = {day.toordinal(): value for day, _, value in daily}
    errors = []
    for end in range(_MIN_DAYS, len(daily)):
        origin_day, origin_at, _ = daily[end - 1]
        actual = levels_by_day.get(origin_day.toordinal() + _HORIZON.days)
        if actual is None:
            continue  # Never impute a missing holdout or use a nearby date.
        train = daily[:end]
        if len(train) * 2 < _observed_span(train):
            continue
        # At a historical origin the latest reading is fresh. Use its Warsaw
        # clock time seven calendar days ahead, not the held-out capture time.
        target = _as_utc(origin_at.astimezone(_WARSAW) + _HORIZON)
        trend = _trend(train, target)
        if trend is None:
            continue
        fold = {
            "naive": abs(actual - _naive(train).estimate),
            "trend": abs(actual - trend.estimate),
        }
        if weekly:
            projection = _weekly(train, target, min_span=_WEEKLY_MIN_FOLD_SPAN)
            if projection is not None:
                fold["weekly"] = abs(actual - projection.estimate)
        errors.append(fold)
    return errors


def _select_method(daily: Sequence[_DailyLevel], *, weekly: bool) -> str:
    errors = _rolling_errors(daily, weekly=weekly)
    common = [fold for fold in errors if "weekly" in fold]
    if len(common) >= _MIN_VALIDATION_FOLDS:
        methods = ("naive", "trend", "weekly")
        errors = common
    elif len(errors) >= _MIN_VALIDATION_FOLDS:
        methods = ("naive", "trend")
    else:
        return "trend"
    # The fold count is identical for all candidates, so sums rank their MAE
    # without converting large counter differences to floats. Ties favor simplicity.
    return min(methods, key=lambda method: sum(fold[method] for fold in errors))


def forecast_visits(points: Sequence[SeriesPoint], *, now: datetime) -> VisitsForecast | None:
    """Project the counter level, not newly gained views; the level may decline.

    Use the last valid reading per Warsaw calendar day, for up to 28 days
    including today. Require at least five observed days, at least half the
    dates between the first and last readings, and a baseline at most 48 hours
    old. Future readings are ignored. Naive times are treated as UTC; the
    baseline is UTC and the target preserves ``now + timedelta(days=7)``.

    Compare last-level naive, elapsed-time Theil–Sen and weekday medians by
    absolute level errors at observed Warsaw dates seven days after each origin.
    The later snapshot is an approximation of the level at the target time.
    Weekly needs a three-week span with >=80% of dates and two readings per
    weekday; folds may fit weekly from two weeks. Drop weekly if it lacks three
    common folds; if even naive and trend lack three, retain the original trend.
    Ties prefer naive, then trend, then weekly. A failed numerical trend fit
    invalidates the final forecast or the affected fold.

    The band rounds up the chosen fit's mean absolute in-sample residuals;
    neither it nor the overlapping validation folds imply reliable coverage.
    Offer status and data source are the caller's responsibility.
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
    _, baseline_at, baseline = daily[-1]
    if len(daily) * 2 < _observed_span(daily) or now_utc - baseline_at > _MAX_AGE:
        return None

    trend = _trend(daily, target_utc)
    if trend is None:
        return None
    projections = {"trend": trend, "naive": _naive(daily)}
    weekly = _weekly(daily, target_utc, min_span=_WEEKLY_MIN_SPAN)
    if weekly is not None:
        projections["weekly"] = weekly
    method = _select_method(daily, weekly=weekly is not None)
    estimate, radius = projections[method].estimate, projections[method].radius
    return VisitsForecast(
        baseline_at=baseline_at,
        baseline=baseline,
        target_at=target_at,
        estimate=estimate,
        lower=max(0, estimate - radius),
        upper=estimate + radius,
        method=method,
    )
