"""Ocena zapisanych prognoz licznika w widoku raportów i pojedynczej oferty."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import streamlit as st

from view_tracker_ai_1 import forecast_evaluation
from view_tracker_ai_1.text import format_datetime, format_decimal, format_number

METHOD_LABELS = {
    "trend": "Odporny trend liniowy",
    "naive": "Ostatni odczyt",
    "weekly": "Sezonowość tygodniowa",
}
RESULT_LABELS = {
    "evaluated": "Oceniona",
    "pending": "Oczekuje na pomiar",
    "unverifiable": "Brak pomiaru w terminie",
}


def method_label(method: str) -> str:
    return METHOD_LABELS.get(method, method)


def render(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    source: str,
    key: str,
    offer_id: str | None = None,
) -> None:
    with st.expander("Skuteczność zapisanych prognoz"):
        if not st.checkbox("Pokaż ocenę prognoz", key=f"forecast-results:{key}"):
            return
        try:
            result = forecast_evaluation.evaluate(conn, now=now, source=source, offer_id=offer_id)
        except sqlite3.Error:
            st.error("Nie udało się odczytać oceny prognoz z bazy.")
            return
        sample = "dane syntetyczne" if source == "synthetic" else "dane z API"
        st.caption(
            f"Źródło: {sample}. Każdą prognozę porównujemy z pierwszym pomiarem od terminu "
            "do 48 godzin po nim. MAPE pomija pomiary, w których licznik wyniósł zero."
        )
        if not result.rows:
            st.info("Brak zapisanych prognoz. Wygeneruj raport lub zapisz prognozę z karty oferty.")
            return
        count, mae, mape = st.columns(3)
        count.metric("Ocenione prognozy", format_number(result.evaluated_count))
        mae.metric(
            "MAE (błąd w jednostkach licznika)",
            "—" if result.mae is None else format_decimal(result.mae),
        )
        mape.metric(
            "MAPE (błąd procentowy)",
            "—" if result.mape is None else f"{format_decimal(result.mape)}%",
        )
        st.caption(
            f"Oczekujące: {result.pending_count} · bez pomiaru w terminie: "
            f"{result.unverifiable_count} · uwzględnione w MAPE: {result.mape_count}."
        )
        st.dataframe(
            [
                {
                    "ID oferty": row.forecast.offer_id,
                    "Metoda": method_label(row.forecast.method),
                    "Termin": format_datetime(row.forecast.target_at),
                    "Prognoza": row.forecast.estimate,
                    "Pomiar": row.actual,
                    "Kiedy zmierzono": format_datetime(row.actual_at),
                    "Błąd bezwzględny": (
                        None if row.actual is None else abs(row.actual - row.forecast.estimate)
                    ),
                    "Stan": RESULT_LABELS[row.status],
                }
                for row in result.rows[:20]
            ],
            hide_index=True,
        )
        if len(result.rows) > 20:
            st.caption("Tabela pokazuje 20 ostatnich prognoz; miary uwzględniają wszystkie.")
