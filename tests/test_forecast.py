"""Offline tests for the seven-day rolling visits counter forecast."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from view_tracker_ai_1.forecast import VisitsForecast, forecast_visits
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
