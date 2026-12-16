"""Podsumowanie AI ofert (DeepSeek): które radzą sobie dobrze, słabo, do usunięcia, prognoza."""

from __future__ import annotations

from datetime import UTC, datetime

import streamlit as st

from view_tracker_ai_1 import ai_summary, services
from view_tracker_ai_1.errors import AppError
from view_tracker_ai_1.text import format_datetime, format_number, range_label
from view_tracker_ai_1.ui import components, state

RESULT_KEY = "ai-summary-result"


def render() -> None:
    current = state.current_state()
    config = state.config_for(current)
    components.page_header(
        "Podsumowanie AI",
        f"Baza: {state.DATABASE_LABELS[current.database]} · model: {config.deepseek_model}",
    )

    with components.connection(config) as conn:
        if conn is None:
            return
        offers = services.list_offers(conn)
        if not offers:
            st.info(
                "Baza nie ma jeszcze ofert. Uruchom zbieranie (Sandbox) albo wygeneruj dane demo."
            )
            return

        chosen_range = components.range_control(current)
        signature = (current.database, chosen_range, services.data_version(conn))
        if current.database == "demo":
            components.synthetic_badge()
        st.caption(
            "Model dostaje wyłącznie zagregowane liczby ofert (poziomy, przyrosty, trendy, "
            "pokrycie) — bez tokenów i danych osobowych. Prognozy są szacunkiem opartym "
            "na historii."
        )

        if not config.deepseek_api_key:
            st.warning(
                "Brak `DEEPSEEK_API_KEY` — dodaj klucz w `.env` (lokalnie) albo w "
                "Settings → Secrets na Streamlit Community Cloud, potem odśwież stronę."
            )
        pressed = st.button(
            "Wygeneruj podsumowanie AI",
            type="primary",
            disabled=not bool(config.deepseek_api_key),
            help="Wysyła zagregowane dane ofert do API DeepSeek i pokazuje podsumowanie.",
        )
        if pressed:
            try:
                with st.spinner("DeepSeek analizuje oferty…"):
                    result = ai_summary.summarize_offers(
                        conn, config, range_key=chosen_range, now=datetime.now(UTC)
                    )
            except AppError as exc:
                st.session_state.pop(RESULT_KEY, None)
                st.error(f"Nie mogę wygenerować podsumowania: {exc}")
            else:
                st.session_state[RESULT_KEY] = (signature, result)
                st.success("Podsumowanie wygenerowane.")

        stored = st.session_state.get(RESULT_KEY)
        if stored is not None and stored[0] == signature:
            result = stored[1]
            st.caption(
                f"Zakres: {range_label(chosen_range)} · model: {result.model} · "
                f"wygenerowano: {format_datetime(result.created_at)}"
            )
            st.markdown(result.summary)
            with st.expander("Dane wejściowe (skrót)"):
                st.dataframe(
                    [
                        {
                            "Oferta": digest.name,
                            "ID": digest.offer_id,
                            "Status": digest.status or "—",
                            "Wyświetlenia": format_number(digest.visits.level),
                            "Przyrost wyświetleń": f"+{format_number(digest.visits.gained)}",
                            "Trend wyświetleń": digest.visits.trend,
                            "Obserwujący": format_number(digest.watchers.level),
                            "Trend obserwujących": digest.watchers.trend,
                            "Punkty": digest.visits.points,
                            "Źródło": "demo" if digest.source == "synthetic" else "API",
                        }
                        for digest in result.digests
                    ],
                    hide_index=True,
                    width="stretch",
                )
        elif not pressed:
            st.info("Kliknij **Wygeneruj podsumowanie AI**, żeby przeanalizować bieżące dane.")
