"""Read-only backtest of forecasts registered before their targets."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import fmean
from typing import Literal

from view_tracker_ai_1 import storage

OBSERVATION_WINDOW = timedelta(hours=48)


@dataclass(frozen=True, slots=True)
class ForecastResult:
    forecast: storage.IssuedForecast
    issued_at: datetime
    report_id: int | None
    status: Literal["evaluated", "pending", "unverifiable"]
    actual_at: datetime | None
    actual: int | None


@dataclass(frozen=True, slots=True)
class Evaluation:
    rows: tuple[ForecastResult, ...]
    evaluated_count: int
    pending_count: int
    unverifiable_count: int
    mape_count: int
    mae: float | None
    mape: float | None

    @property
    def total_count(self) -> int:
        return len(self.rows)


def evaluate(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    offer_id: str | None = None,
    source: str | None = None,
) -> Evaluation:
    """Use the first same-offer, same-source reading up to 48 hours after target.

    The target and deadline are inclusive; no forecast or reading from after
    `now` is visible. Without a reading, a row is pending until its deadline,
    then unverifiable. Rows are ordered newest issuance first. MAE is in views;
    MAPE is a percentage (e.g. 25.0 means 25%) over nonzero actuals only. An
    empty metric is None. Specify `source` for a source-specific aggregate.
    """
    now_utc = storage.from_iso(storage.to_iso(now))
    rows: list[ForecastResult] = []
    absolute_errors: list[int] = []
    relative_errors: list[float] = []
    pending = unverifiable = 0
    for observation in storage.list_forecast_observations(
        conn, now=now_utc, offer_id=offer_id, source=source
    ):
        forecast = observation.forecast
        actual_at = observation.actual_at
        actual = observation.actual
        status: Literal["evaluated", "pending", "unverifiable"]
        if (
            actual_at is not None
            and actual is not None
            and actual_at - forecast.target_at <= OBSERVATION_WINDOW
        ):
            status = "evaluated"
            error = abs(forecast.estimate - actual)
            absolute_errors.append(error)
            if actual != 0:
                relative_errors.append(error / actual)
        else:
            actual_at = actual = None
            if now_utc - forecast.target_at < OBSERVATION_WINDOW:
                status = "pending"
                pending += 1
            else:
                status = "unverifiable"
                unverifiable += 1
        rows.append(
            ForecastResult(
                forecast=forecast,
                issued_at=observation.issued_at,
                report_id=observation.report_id,
                status=status,
                actual_at=actual_at,
                actual=actual,
            )
        )
    return Evaluation(
        rows=tuple(rows),
        evaluated_count=len(absolute_errors),
        pending_count=pending,
        unverifiable_count=unverifiable,
        mape_count=len(relative_errors),
        mae=fmean(absolute_errors) if absolute_errors else None,
        mape=fmean(relative_errors) * 100 if relative_errors else None,
    )
