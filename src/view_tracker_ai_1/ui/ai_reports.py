"""Wspólny panel generowania i historii raportów AI."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from urllib.parse import urlencode

import streamlit as st

from view_tracker_ai_1 import ai_summary, storage
from view_tracker_ai_1.config import Config
from view_tracker_ai_1.errors import AppError
from view_tracker_ai_1.text import format_datetime, format_number
from view_tracker_ai_1.ui import components
from view_tracker_ai_1.ui.state import UiState

CATEGORY_LABELS = {
    "strong": "Dobrze sobie radzi",
    "weak": "Słabo sobie radzi",
    "review_removal": "Do rozważenia usunięcia",
    "neutral": "Bez jednoznacznej oceny",
    "insufficient": "Niewystarczające dane",
}
CONFIDENCE_LABELS = {"low": "niska", "medium": "średnia", "high": "wysoka"}


def render_reports(
    conn: sqlite3.Connection,
    config: Config,
    current: UiState,
    *,
    now: datetime,
    offer_id: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> None:
    try:
        window = ai_summary.AnalysisWindow.resolve(current.range_key, now, start, end)
        history = storage.list_ai_summaries(conn, offer_id=offer_id, range_key=window.history_key)
    except AppError as exc:
        st.error(str(exc))
        return
    except sqlite3.Error:
        st.error("Nie udało się odczytać historii AI z bazy.")
        return

    scope = f"{current.database}:{offer_id or 'catalog'}:{window.history_key}"
    flash_key = f"ai-saved:{scope}"
    if st.session_state.pop(flash_key, False):
        st.success("Raport zapisany w historii.")
    st.caption(
        "Dopiero po kliknięciu do DeepSeek trafią nazwy i ID ofert, zagregowane statystyki, "
        "daty i typy zdarzeń oraz krótkie etykiety adnotacji. Treść notatek, dane kupujących "
        "i tokeny Allegro nie są wysyłane. AI nie zmienia i nie usuwa ofert."
    )
    if not config.deepseek_api_key:
        st.warning(
            "Brak DEEPSEEK_API_KEY — dodaj klucz w konfiguracji lokalnej lub w "
            "Settings → Secrets na Streamlit Community Cloud. Historia nadal jest dostępna."
        )
    button_label = (
        "Wyjaśnij tę ofertę (AI)" if offer_id is not None else "Wygeneruj podsumowanie AI"
    )
    if history:
        button_label = "Wygeneruj ponownie"
    if st.button(
        button_label,
        key=f"ai-generate:{scope}",
        type="primary",
        disabled=not bool(config.deepseek_api_key),
    ):
        try:
            with st.spinner("DeepSeek analizuje dane…"):
                ai_summary.summarize_offers(
                    conn,
                    config,
                    range_key=current.range_key,
                    now=now,
                    offer_id=offer_id,
                    start=start,
                    end=end,
                )
        except AppError as exc:
            st.error(f"Nie mogę wygenerować podsumowania: {exc}")
        except sqlite3.Error:
            st.error("Nie udało się zapisać raportu. Wcześniejsze raporty pozostają w historii.")
        else:
            st.session_state[flash_key] = True
            st.rerun()
    if not history:
        st.caption("Brak zapisanych raportów dla tego zakresu.")
        return

    labels = {
        row.id: f"{format_datetime(row.created_at)} · {row.model} · #{row.id}" for row in history
    }
    selected_id = st.selectbox(
        "Historia raportów (ostatnie 20)",
        list(labels),
        format_func=labels.__getitem__,
        key=f"ai-history:{scope}:{history[0].id}",
    )
    position = next(i for i, row in enumerate(history) if row.id == selected_id)
    selected = history[position]
    try:
        report = ai_summary.read_report(selected)
    except AppError as exc:
        st.error(str(exc))
        return
    st.caption("To zapis analizy z chwili wygenerowania. Nowe pomiary nie zmieniają raportu.")
    _render_usage(selected, report.cost_usd)
    if any(entry.source == "synthetic" for entry in report.entries):
        components.synthetic_badge()
    st.text(report.overview)
    if offer_id is None:
        _render_catalog(report, current, key=f"{scope}:{selected.id}")
    else:
        _render_entry(report.entries[0])
    if position + 1 < len(history):
        _render_comparison(report, history[position + 1])


def _render_usage(saved: storage.StoredAISummary, cost: float | None) -> None:
    def tokens(value: int | None) -> str:
        return "—" if value is None else format_number(value)

    amount = f"wejście {tokens(saved.prompt_tokens)} · wyjście {tokens(saved.completion_tokens)}"
    if cost is not None:
        cost_text = f"szacunkowy koszt odpowiedzi: {cost:.6f} USD (bez zniżek cache i ponowień)"
    else:
        cost_text = "brak szacunku kosztu (potrzebne stawki i dane o tokenach)"
    st.caption(f"Tokeny: {amount} · {cost_text}")


def _offer_link(current: UiState, offer_id: str) -> str:
    query = {
        "db": current.database,
        "detail": offer_id,
        "range": current.range_key,
        "metric": "visits",
    }
    if current.range_key == "custom" and current.date_from and current.date_to:
        query |= {"from": current.date_from, "to": current.date_to}
    return f"oferta?{urlencode(query)}"


def _render_catalog(report: ai_summary.AnalysisReport, current: UiState, *, key: str) -> None:
    st.caption(
        f"Oferty w raporcie: {len(report.entries)}/{report.catalog_size} · "
        f"z pomiarem w oknie: {report.eligible_count}."
    )
    if report.eligible_count > len(report.entries):
        st.info("Limit kosztu: AI ocenia próbkę ofert, nie cały katalog.")
    category = st.selectbox(
        "Filtr oceny",
        ["all", *CATEGORY_LABELS],
        key=f"ai-category:{key}",
        format_func=lambda value: CATEGORY_LABELS.get(value, "Wszystkie oceny"),
    )
    entries = [entry for entry in report.entries if category in ("all", entry.category)]
    if not entries:
        st.info("Brak ofert w tej kategorii.")
        return
    st.dataframe(
        [
            {
                "Oferta": entry.name,
                "Status": entry.status,
                "Ocena": CATEGORY_LABELS[entry.category],
                "Pewność AI": CONFIDENCE_LABELS[entry.confidence],
                "Uzasadnienie": entry.reason,
                "Przyrost wyświetleń": entry.gained,
                "Poziom za 7 dni": None if entry.forecast is None else entry.forecast.estimate,
                "Szacowany przedział": _interval(entry),
                "Dane": "demo" if entry.source == "synthetic" else "API",
                "Otwórz": _offer_link(current, entry.offer_id),
            }
            for entry in entries
        ],
        hide_index=True,
        column_config={"Otwórz": st.column_config.LinkColumn("Oferta", display_text="przejdź")},
    )
    by_id = {entry.offer_id: entry for entry in entries}
    detail = st.selectbox(
        "Szczegóły oferty z raportu",
        list(by_id),
        index=None,
        format_func=lambda key: f"{by_id[key].name} ({key})",
        key=f"ai-detail:{key}",
    )
    if detail is not None:
        _render_entry(by_id[detail])
    st.caption("Prognoza dotyczy poziomu licznika, nie liczby nowych wyświetleń.")


def _interval(entry: ai_summary.ReportEntry) -> str:
    forecast = entry.forecast
    if forecast is None:
        return "—"
    return f"{format_number(forecast.lower)}–{format_number(forecast.upper)}"


def _render_entry(entry: ai_summary.ReportEntry) -> None:
    st.caption(
        f"{CATEGORY_LABELS[entry.category]} · pewność AI: {CONFIDENCE_LABELS[entry.confidence]}"
    )
    st.text(entry.reason)
    forecast = entry.forecast
    if forecast is not None:
        st.metric("Szacowany poziom licznika za 7 dni", format_number(forecast.estimate))
        st.caption(
            f"Na {format_datetime(forecast.target_at)} · przedział orientacyjny: "
            f"{_interval(entry)}. To nie jest liczba nowych wyświetleń."
        )
    st.text(entry.forecast_note)


def _render_comparison(
    report: ai_summary.AnalysisReport,
    previous: storage.StoredAISummary,
) -> None:
    label = f"Zmiany względem poprzedniego raportu ({format_datetime(previous.created_at)})"
    with st.expander(label):
        try:
            before = ai_summary.read_report(previous)
        except AppError as exc:
            st.info(str(exc))
            return
        old = {entry.offer_id: entry for entry in before.entries}
        new = {entry.offer_id: entry for entry in report.entries}
        st.caption(
            "Porównanie obejmuje wspólne oferty. Różnice pokazują wyniki dwóch analiz, "
            "nie gwarantują zmiany kondycji oferty."
        )
        if old.keys() != new.keys():
            st.caption(
                f"Nowe w raporcie: {len(new.keys() - old.keys())} · "
                f"pominięte względem poprzedniego: {len(old.keys() - new.keys())}."
            )
        changes = [
            {
                "Oferta": entry.name,
                "Poprzednia ocena": CATEGORY_LABELS[old[key].category],
                "Aktualna ocena": CATEGORY_LABELS[entry.category],
                "Poprzedni przyrost": old[key].gained,
                "Aktualny przyrost": entry.gained,
            }
            for key, entry in new.items()
            if key in old and (entry.category, entry.gained) != (old[key].category, old[key].gained)
        ]
        if changes:
            st.dataframe(changes, hide_index=True)
        else:
            st.info("Brak zmian oceny lub przyrostów we wspólnej części raportów.")
