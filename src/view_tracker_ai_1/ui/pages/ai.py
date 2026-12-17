"""Podsumowanie AI całego katalogu i historia raportów."""

from __future__ import annotations

from datetime import UTC, datetime

from view_tracker_ai_1.ui import ai_reports, components, forecast_results, state


def render() -> None:
    current = state.current_state()
    config = state.config_for(current)
    components.page_header(
        "Podsumowanie AI",
        f"Baza: {state.DATABASE_LABELS[current.database]}",
    )
    chosen_range = components.range_control(current)
    now = datetime.now(UTC)
    start = end = None
    if chosen_range == "custom":
        start, end = components.custom_range(current, now)
        if start is None:
            return
    if current.database == "demo":
        components.synthetic_badge()
    with components.connection(config) as conn:
        if conn is not None:
            ai_reports.render_reports(conn, config, current, now=now, start=start, end=end)
            forecast_results.render(
                conn,
                now=now,
                source="synthetic" if current.database == "demo" else "api",
                key=f"{current.database}:catalog",
            )
