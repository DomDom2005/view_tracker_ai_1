"""Offline backtests against recorded views, not reconstructed forecasts."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone

import pytest

from view_tracker_ai_1 import forecast_evaluation, storage
from view_tracker_ai_1.models import Offer, Snapshot, Source

ISSUED = datetime(2026, 10, 25, 10, tzinfo=UTC)
TARGET = ISSUED + timedelta(days=7)
DEADLINE = TARGET + timedelta(hours=48)
ONE_US = timedelta(microseconds=1)


@pytest.fixture()
def conn() -> Iterator[sqlite3.Connection]:
    with closing(storage.connect(storage.MEMORY_DB)) as connection:
        storage.init_db(connection)
        for offer_id in ("a", "b", "c"):
            storage.upsert_offer(connection, Offer(offer_id, offer_id, "ACTIVE", ISSUED, ISSUED))
        yield connection


def _forecast(offer_id: str = "a", source: str = "api") -> storage.IssuedForecast:
    return storage.IssuedForecast(offer_id, source, TARGET, 10, 5, 15, "trend-v1")


def _snapshot(
    at: datetime, actual: int, *, offer_id: str = "a", source: Source = "api"
) -> Snapshot:
    return Snapshot(offer_id, at, actual, 123, source)


def test_first_same_source_reading_after_target_and_not_after_now(conn: sqlite3.Connection) -> None:
    forecast = _forecast()
    storage.record_forecasts(conn, (forecast,), issued_at=ISSUED)
    observed_at = TARGET + timedelta(minutes=5)
    storage.insert_snapshots(
        conn,
        [
            _snapshot(TARGET - ONE_US, 80),
            _snapshot(TARGET, 90, source="synthetic"),
            _snapshot(TARGET, 100, offer_id="b"),
            _snapshot(observed_at, 8),
            _snapshot(TARGET + timedelta(hours=2), 25),
        ],
    )

    before_issue = forecast_evaluation.evaluate(conn, now=ISSUED - ONE_US)
    assert before_issue.total_count == 0
    assert before_issue.rows == ()
    assert before_issue.mae is before_issue.mape is None

    for now in (ISSUED, TARGET, observed_at - ONE_US):
        pending = forecast_evaluation.evaluate(conn, now=now)
        assert pending.pending_count == 1
        assert pending.evaluated_count == pending.unverifiable_count == 0
        assert pending.rows[0].status == "pending"
        assert pending.rows[0].actual is pending.rows[0].actual_at is None

    observed_now = observed_at.astimezone(timezone(timedelta(hours=2)))
    matched = forecast_evaluation.evaluate(conn, now=observed_now)
    assert matched == forecast_evaluation.evaluate(conn, now=DEADLINE)
    assert matched.evaluated_count == matched.mape_count == 1
    assert matched.mae == 2.0
    assert matched.mape == 25.0
    (row,) = matched.rows
    assert row == forecast_evaluation.ForecastResult(
        forecast, ISSUED, None, "evaluated", observed_at, 8
    )


def test_deadline_is_inclusive_and_missing_observations_expire(conn: sqlite3.Connection) -> None:
    storage.record_forecasts(conn, (_forecast(), _forecast("b")), issued_at=ISSUED)
    storage.insert_snapshots(
        conn, [_snapshot(DEADLINE, 15), _snapshot(DEADLINE + ONE_US, 15, offer_id="b")]
    )

    before_deadline = forecast_evaluation.evaluate(conn, now=DEADLINE - ONE_US)
    assert before_deadline.pending_count == before_deadline.total_count == 2
    assert before_deadline.mae is before_deadline.mape is None

    result = forecast_evaluation.evaluate(conn, now=DEADLINE)
    assert result == forecast_evaluation.evaluate(conn, now=DEADLINE + timedelta(days=1))
    rows = {row.forecast.offer_id: row for row in result.rows}
    assert rows["a"].actual_at == DEADLINE
    assert rows["a"].status == "evaluated"
    assert rows["b"].actual_at is rows["b"].actual is None
    assert rows["b"].status == "unverifiable"
    assert (result.evaluated_count, result.pending_count, result.unverifiable_count) == (1, 0, 1)


def test_metrics_and_filters_keep_observations_source_specific(conn: sqlite3.Connection) -> None:
    storage.record_forecasts(
        conn,
        (_forecast(), _forecast("b"), _forecast("c"), _forecast(source="synthetic")),
        issued_at=ISSUED,
    )
    storage.insert_snapshots(
        conn,
        [
            _snapshot(TARGET, 8),
            _snapshot(TARGET, 20, offer_id="b"),
            _snapshot(TARGET, 0, offer_id="c"),
            _snapshot(TARGET + ONE_US, 40, source="synthetic"),
        ],
    )

    api = forecast_evaluation.evaluate(conn, now=DEADLINE, source="api")
    assert api.total_count == api.evaluated_count == 3
    assert api.mape_count == 2
    assert api.mae == pytest.approx((2 + 10 + 10) / 3)
    assert api.mape == 37.5

    demo = forecast_evaluation.evaluate(conn, now=DEADLINE, offer_id="a", source="synthetic")
    assert demo.evaluated_count == demo.mape_count == 1
    assert demo.mae == 30
    assert demo.mape == 75
    assert demo.rows[0].actual_at == TARGET + ONE_US

    zero = forecast_evaluation.evaluate(conn, now=DEADLINE, offer_id="c", source="api")
    assert zero.evaluated_count == 1
    assert zero.mape_count == 0
    assert zero.mae == 10
    assert zero.mape is None


def test_evaluation_does_not_create_forecasts_from_available_data(conn: sqlite3.Connection) -> None:
    storage.insert_snapshots(
        conn,
        [_snapshot(TARGET + timedelta(days=day), day + 10) for day in range(-9, 3)],
    )
    changes = conn.total_changes
    result = forecast_evaluation.evaluate(conn, now=DEADLINE)
    assert result == forecast_evaluation.Evaluation((), 0, 0, 0, 0, None, None)
    assert conn.total_changes == changes
