"""Offline tests for the seven-day rolling visits counter forecast."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from view_tracker_ai_1.forecast import (
    VisitsForecast,
    _daily_levels,
    _rolling_errors,
    forecast_visits,
)
from view_tracker_ai_1.models import SeriesPoint

NOW = datetime(2026, 10, 28, 12, tzinfo=UTC)
DAY = timedelta(days=1)


def daily(values: list[int], *, end: datetime = NOW) -> tuple[SeriesPoint, ...]:
    start = end - DAY * (len(values) - 1)
    return tuple(SeriesPoint(start + DAY * i, value) for i, value in enumerate(values))


@pytest.mark.parametrize(
    ("values", "estimate"),
    [
        ([80, 90, 100, 110, 120], 190),
        ([120, 115, 110, 105, 100], 65),
        ([80, 70, 60, 50, 40], 0),
        ([87] * 5, 87),
        ([0] * 5, 0),
        ([2**63 - 1] * 5, 2**63 - 1),
    ],
)
def test_clean_trends_forecast_the_level(values: list[int], estimate: int) -> None:
    assert forecast_visits(daily(values), now=NOW) == VisitsForecast(
        baseline_at=NOW,
        baseline=values[-1],
        target_at=NOW + 7 * DAY,
        estimate=estimate,
        lower=estimate,
        upper=estimate,
    )


def test_latest_outlier_increases_residual_band_without_driving_trend() -> None:
    forecast = forecast_visits(daily([100, 110, 120, 130, 400]), now=NOW)

    assert forecast is not None
    assert forecast.baseline == 400
    assert forecast.estimate == 210
    assert (forecast.lower, forecast.upper) == (158, 262)


def test_residual_band_does_not_go_below_zero() -> None:
    forecast = forecast_visits(daily([8, 6, 4, 2, 20]), now=NOW)

    assert forecast is not None
    assert forecast.lower == forecast.estimate == 0
    assert forecast.upper > forecast.estimate


def test_horizon_starts_at_now_but_trend_uses_time_since_baseline() -> None:
    end = NOW - 2 * DAY
    points = daily([80, 90, 100, 110, 120], end=end)
    forecast = forecast_visits(points, now=NOW)

    assert forecast is not None
    assert forecast.baseline_at == end
    assert forecast.target_at == NOW + 7 * DAY
    assert forecast.estimate == 210
    assert forecast_visits(points, now=NOW + timedelta(microseconds=1)) is None


@pytest.mark.parametrize(
    "points",
    [
        (),
        daily([100, 101, 102, 103]),
        tuple(SeriesPoint(NOW - timedelta(minutes=i), i) for i in range(60)),
        tuple(SeriesPoint(NOW - i * 5 * DAY, i) for i in range(5)),
        daily([100] * 8, end=NOW - 28 * DAY),
        daily([100] * 8, end=NOW + 5 * DAY),
    ],
    ids=["empty", "too-few-days", "single-day", "sparse", "outside-lookback", "not-yet-observed"],
)
def test_inadequate_history_does_not_produce_forecast(points: tuple[SeriesPoint, ...]) -> None:
    assert forecast_visits(points, now=NOW) is None


def test_latest_valid_daily_levels_ignore_old_future_and_earlier_same_day_points() -> None:
    levels = daily([80, 90, 100, 110, 120])
    extras = (
        SeriesPoint(NOW + timedelta(minutes=1), 10000),
        SeriesPoint(NOW - 28 * DAY, 10000),
        SeriesPoint(NOW, -10000),
        SeriesPoint(NOW, True),
        SeriesPoint(NOW, float("nan")),  # type: ignore[arg-type]
    )
    earlier_in_day = tuple(SeriesPoint(p.captured_at - timedelta(hours=2), 10000) for p in levels)

    expected = forecast_visits(levels, now=NOW)
    assert expected is not None
    assert forecast_visits(extras + tuple(reversed(levels + earlier_in_day)), now=NOW) == expected


def test_duplicate_timestamp_does_not_add_weight_and_conflict_is_order_independent() -> None:
    levels = daily([80, 90, 100, 110, 120, 130])
    conflict = SeriesPoint(NOW.replace(tzinfo=None), 900)
    forecast = forecast_visits(levels[:-1], now=NOW)

    assert forecast is not None
    assert forecast_visits(levels + (conflict, levels[-1]), now=NOW) == forecast
    assert forecast_visits((levels[-1], conflict, *reversed(levels)), now=NOW) == forecast


def test_warsaw_midnight_can_separate_readings_on_the_same_utc_date() -> None:
    end = datetime(2026, 10, 28, 23, tzinfo=UTC)
    hours_ago = [74, 50, 26, 2, 0]
    levels = tuple(SeriesPoint(end - timedelta(hours=h), 100 - h) for h in hours_ago)

    forecast = forecast_visits(levels, now=end)

    assert forecast is not None
    assert forecast.estimate == 268


def test_aware_target_preserves_local_time_across_dst_but_fits_elapsed_time() -> None:
    now = datetime(2026, 10, 22, 12, tzinfo=ZoneInfo("Europe/Warsaw"))
    levels = daily([48, 72, 96, 120, 144], end=now.astimezone(UTC))

    forecast = forecast_visits(levels, now=now)

    assert forecast is not None
    assert forecast.target_at == datetime(2026, 10, 29, 12, tzinfo=now.tzinfo)
    assert forecast.estimate == 313  # Seven local days include 169 elapsed hours.


def test_naive_now_is_treated_as_utc_without_changing_the_target_representation() -> None:
    now = NOW.replace(tzinfo=None)
    levels = daily([80, 90, 100, 110, 120], end=now)

    forecast = forecast_visits(levels, now=now)

    assert forecast is not None
    assert forecast.baseline_at == NOW
    assert forecast.target_at == now + 7 * DAY
    assert forecast.estimate == 190


def test_overflow_is_not_returned_as_a_forecast() -> None:
    assert forecast_visits(daily([1, 2, 3, 4, 10**400]), now=NOW) is None
    assert forecast_visits((), now=datetime.max.replace(tzinfo=UTC)) is None


def test_legacy_constructor_defaults_to_trend() -> None:
    assert VisitsForecast(NOW, 90, NOW + 7 * DAY, 100, 98, 102).method == "trend"


def test_too_few_folds_keep_legacy_trend_before_simpler_tie_break() -> None:
    for days, method in ((13, "trend"), (14, "naive")):
        forecast = forecast_visits(daily([100] * days), now=NOW)
        assert forecast is not None
        assert forecast.method == method
        assert forecast.lower == forecast.estimate == forecast.upper == 100


def test_validated_linear_history_prefers_trend() -> None:
    forecast = forecast_visits(daily(list(range(20, 160, 5))), now=NOW)

    assert forecast is not None
    assert forecast.method == "trend"
    assert forecast.lower == forecast.estimate == forecast.upper == 190


def test_validated_level_shift_can_prefer_naive() -> None:
    forecast = forecast_visits(daily([400] * 15 + [100] * 13), now=NOW)

    assert forecast is not None
    assert forecast.method == "naive"
    assert forecast.estimate == forecast.baseline == 100
    assert (forecast.lower, forecast.upper) == (0, 261)  # ceil(15 * 300 / 28)


@pytest.fixture
def seasonal_history() -> tuple[SeriesPoint, ...]:
    # The UTC date of every reading is the day before its Warsaw date.
    end = datetime(2026, 10, 27, 0, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
    weekday_levels = [35, 90, 10, 120, 45, 65, 20]
    dates = [end - (27 - i) * DAY for i in range(28)]
    return tuple(
        SeriesPoint(at, weekday_levels[at.weekday()] + (9 if i == 20 else 0))
        for i, at in enumerate(dates)
    )


@pytest.mark.parametrize("offset", [0, 2**63 - 1000])
def test_weekly_uses_target_warsaw_weekday_and_its_own_residuals(
    seasonal_history: tuple[SeriesPoint, ...], offset: int
) -> None:
    now = seasonal_history[-1].captured_at + DAY
    points = tuple(
        SeriesPoint(point.captured_at, point.value + offset) for point in seasonal_history
    )
    forecast = forecast_visits(points, now=now)

    assert forecast is not None
    assert forecast.method == "weekly"
    assert forecast.baseline == offset + 90  # Tuesday, the last observed Warsaw day.
    assert forecast.target_at == now + 7 * DAY
    assert forecast.estimate == offset + 10  # Wednesday in Warsaw, Tuesday in UTC.
    assert (forecast.lower, forecast.upper) == (offset + 9, offset + 11)  # ceil(9 / 27)
    assert forecast_visits(tuple(reversed(points)), now=now) == forecast


@pytest.mark.parametrize("reason", ["too-few-folds", "missing-weekday", "low-density"])
def test_weekly_requires_adequate_shared_folds_and_weekday_support(
    seasonal_history: tuple[SeriesPoint, ...], reason: str
) -> None:
    if reason == "too-few-folds":
        points = seasonal_history[-22:]
    elif reason == "missing-weekday":
        points = tuple(point for point in seasonal_history if point.captured_at.weekday() != 2)
    else:
        points = seasonal_history[:2] + seasonal_history[8:]

    forecast = forecast_visits(points, now=seasonal_history[-1].captured_at)

    assert forecast is not None
    assert forecast.method != "weekly"


def test_validation_compares_methods_on_the_same_folds() -> None:
    points = daily(list(range(5, 55, 5)) + [50] * 18)
    folds = _rolling_errors(_daily_levels(points, NOW), weekly=True)
    common = [fold for fold in folds if "weekly" in fold]
    # Comparing MAE on all naive folds against only the weekly-eligible folds
    # would favor weekly here. On the common folds naive is more accurate.
    weekly_mae = sum(fold["weekly"] for fold in common) / len(common)
    assert sum(fold["naive"] for fold in common) / len(common) < weekly_mae
    assert weekly_mae < sum(fold["naive"] for fold in folds) / len(folds)
    forecast = forecast_visits(points, now=NOW)
    assert forecast is not None
    assert forecast.method == "naive"


def test_validation_uses_only_origin_prefix_and_exact_seventh_local_day() -> None:
    end = NOW - 30 * DAY
    points = daily([100, 110, 120, 130, 140, 8000, 4000, 3000, 9000, 2000, 7777, 210], end=end)
    # The first eligible origin has five observations. A same-date holdout
    # captured earlier than its nominal forecast time only supplies the level.
    holdout = SeriesPoint(end - timedelta(hours=4), 210)
    daily_levels = _daily_levels(points[:-1] + (holdout,), end)

    assert _rolling_errors(daily_levels, weekly=False) == [{"naive": 70, "trend": 0}]
    assert _rolling_errors(daily_levels[:-1], weekly=False) == []
