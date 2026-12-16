"""Podsumowanie AI ofert (DeepSeek): zagregowane dane → prompt → podsumowanie."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from view_tracker_ai_1 import analytics, storage
from view_tracker_ai_1.config import (
    DEFAULT_DEEPSEEK_BASE_URL,
    DEFAULT_DEEPSEEK_MODEL,
    Config,
)
from view_tracker_ai_1.deepseek import DeepSeekClient
from view_tracker_ai_1.errors import AIError
from view_tracker_ai_1.models import METRICS, Metric, Series
from view_tracker_ai_1.text import range_label

SYSTEM_PROMPT = (
    "Jesteś analitykiem sprzedaży na Allegro. Dostajesz wyłącznie zagregowane liczby "
    "ze śledzenia ofert: liczniki wyświetleń (visits) i obserwujących (watchers). "
    "Nie wymyślaj danych ani zdarzeń, których nie ma w danych. Liczby z danych są "
    "faktami, a prognozy to szacunki — wyraźnie je oznaczaj. Odpowiadaj po polsku, "
    "w Markdown, zwięźle i konkretnie."
)


class CompletionClient(Protocol):
    """Minimalny interfejs klienta czatu (łatwy do podmiany w testach)."""

    def complete(self, messages: Sequence[Mapping[str, str]]) -> str: ...


@dataclass(frozen=True, slots=True)
class MetricDigest:
    level: int
    gained: int
    previous_gained: int | None
    change_pct: float | None
    slope_per_day: float
    trend: str
    coverage: float
    points: int
    drops: int


@dataclass(frozen=True, slots=True)
class OfferDigest:
    offer_id: str
    name: str
    status: str | None
    source: str
    snapshots: int
    first_seen_at: datetime
    last_seen_at: datetime
    last_captured_at: datetime | None
    visits: MetricDigest
    watchers: MetricDigest


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    summary: str
    model: str
    digests: tuple[OfferDigest, ...]
    created_at: datetime


def _previous_gained(series: Series, *, range_key: str, now: datetime) -> int | None:
    duration = analytics.range_duration(range_key)
    if duration is None:
        return None
    previous_points = analytics.select_between(
        series.points, now - 2 * duration, now - duration
    )
    return analytics.gained_total(previous_points)


def _metric_digest(
    series: Series, *, range_key: str, now: datetime
) -> MetricDigest:
    selected = analytics.select_points(series.points, range_key, now)
    summary = analytics.summarize(series, range_key=range_key, now=now)
    previous = _previous_gained(series, range_key=range_key, now=now)
    change_pct: float | None = None
    if previous is not None and previous > 0:
        change_pct = (summary.gained_total - previous) / previous * 100.0
    level = selected[-1].value if selected else (series.points[-1].value if series.points else 0)
    return MetricDigest(
        level=level,
        gained=summary.gained_total,
        previous_gained=previous,
        change_pct=change_pct,
        slope_per_day=summary.slope_per_day,
        trend=summary.trend_label,
        coverage=summary.coverage,
        points=summary.n_points,
        drops=len(summary.anomalies),
    )


def offer_digests(
    conn: sqlite3.Connection,
    *,
    range_key: str = "30d",
    now: datetime,
) -> tuple[OfferDigest, ...]:
    """Zbierz zagregowane statystyki wszystkich ofert z bazy (bez surowych snapshotów)."""
    digests: list[OfferDigest] = []
    for offer in storage.list_offers(conn):
        snapshots = storage.get_series(conn, offer.offer_id)
        source = snapshots[0].source if snapshots else "api"
        series_by_metric: dict[Metric, Series] = {
            metric: analytics.build_series(
                snapshots, offer_id=offer.offer_id, metric=metric, source=source
            )
            for metric in METRICS
        }
        digests.append(
            OfferDigest(
                offer_id=offer.offer_id,
                name=offer.name,
                status=offer.status,
                source=source,
                snapshots=len(snapshots),
                first_seen_at=offer.first_seen_at,
                last_seen_at=offer.last_seen_at,
                last_captured_at=(
                    series_by_metric["visits"].points[-1].captured_at
                    if series_by_metric["visits"].points
                    else None
                ),
                visits=_metric_digest(series_by_metric["visits"], range_key=range_key, now=now),
                watchers=_metric_digest(
                    series_by_metric["watchers"], range_key=range_key, now=now
                ),
            )
        )
    digests.sort(
        key=lambda digest: (-digest.visits.gained, digest.name.casefold(), digest.offer_id)
    )
    return tuple(digests)


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(UTC).isoformat()


def _metric_payload(metric: MetricDigest) -> dict[str, Any]:
    return {
        "level": metric.level,
        "gained": metric.gained,
        "previous_gained": metric.previous_gained,
        "change_pct": None if metric.change_pct is None else round(metric.change_pct, 1),
        "slope_per_day": round(metric.slope_per_day, 2),
        "trend": metric.trend,
        "coverage": round(metric.coverage, 3),
        "points": metric.points,
        "drops": metric.drops,
    }


def _digest_payload(digest: OfferDigest) -> dict[str, Any]:
    return {
        "offer_id": digest.offer_id,
        "name": digest.name,
        "status": digest.status,
        "source": digest.source,
        "snapshots": digest.snapshots,
        "first_seen_at": _iso(digest.first_seen_at),
        "last_seen_at": _iso(digest.last_seen_at),
        "last_captured_at": _iso(digest.last_captured_at),
        "visits": _metric_payload(digest.visits),
        "watchers": _metric_payload(digest.watchers),
    }


def build_messages(
    digests: Sequence[OfferDigest],
    *,
    range_key: str,
    now: datetime,
) -> tuple[dict[str, str], ...]:
    """Zbuduj wiadomości systemową i użytkownika z zagregowanymi danymi ofert."""
    start = analytics.window_start(range_key, now)
    lines = [
        json.dumps(_digest_payload(digest), ensure_ascii=False, separators=(",", ":"))
        for digest in digests
    ]
    user = "\n".join(
        [
            f"Zakres analizy: {range_label(range_key)}, od {_iso(start) or 'początek danych'} "
            f"do {_iso(now)} (UTC).",
            "Dane ofert — po jednym obiekcie JSON na linię, posortowane po przyroście "
            "wyświetleń malejąco:",
            *lines,
            "",
            "Opis pól: visits/watchers: level (ostatni poziom licznika), gained (suma "
            "dodatnich przyrostów w oknie), previous_gained (to samo w poprzednim oknie "
            "tej samej długości; null gdy brak), change_pct (zmiana przyrostu vs poprzedni "
            "okres w %; null gdy brak porównania), slope_per_day (nachylenie trendu na "
            "dzień), trend (rosnący/malejący/stabilny/brak danych), coverage (udział "
            "godzin z danymi 0..1), points (liczba snapshotów w oknie), drops (liczba "
            "spadków licznika); status oferty z Allegro; source=api|synthetic.",
            "Uwaga: licznik wyświetleń bywa oknem kroczącym — spadki są możliwe, a gained "
            "pomija spadki. Dane syntetyczne oznaczaj jako demo.",
            "",
            "Przygotuj podsumowanie w następujących sekcjach (dokładnie te nagłówki):",
            "## Dobrze radzące sobie oferty",
            "## Słabo radzące sobie oferty",
            "## Oferty do rozważenia usunięcia",
            "## Prognoza wyświetleń na najbliższe 7 dni",
            "",
            "Wymagania:",
            "- W każdej sekcji wymieniaj konkretne oferty z nazwą i ID, uzasadniaj liczbami: "
            "poziom, przyrost, trend, porównanie z poprzednim okresem, pokrycie danych.",
            "- „Dobrze/słabo” oceń na tle pozostałych ofert z tego zestawu; uwzględnij oba "
            "liczniki (wyświetlenia i obserwujących).",
            "- W sekcji usunięcia wskaż oferty, które warto rozważyć do usunięcia: przede "
            "wszystkim status inny niż ACTIVE (np. ENDED/INACTIVE) oraz oferty z bardzo "
            "słabym trendem i niskim przyrostem. To rekomendacja do decyzji, nie automatyczne "
            "usunięcie; jeśli żadna się nie kwalifikuje, napisz to wyraźnie.",
            "- W prognozie podaj przewidywany poziom wyświetleń za 7 dni dla najważniejszych "
            "ofert oraz sumę katalogu, jeśli da się ją oszacować; opieraj się na slope_per_day "
            "i przyrostach, wskaż założenia i niepewność (krótka historia, małe pokrycie, "
            "spadki licznika, dane syntetyczne). Zaznacz, że prognoza to szacunek, nie "
            "gwarancja.",
            "- Jeśli dane są syntetyczne (source=synthetic), zaznacz to w podsumowaniu.",
            "- Maksymalnie ok. 600 słów; bez ogólnikowych porad poza danymi.",
        ]
    )
    return (
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    )


def summarize_offers(
    conn: sqlite3.Connection,
    config: Config,
    *,
    range_key: str = "30d",
    now: datetime,
    client: CompletionClient | None = None,
) -> AnalysisResult:
    """Zbierz dane ofert, wyślij do DeepSeek i zwróć podsumowanie."""
    model = config.deepseek_model or DEFAULT_DEEPSEEK_MODEL
    if client is None:
        api_key = config.require_deepseek_api_key()
        client = DeepSeekClient(
            api_key,
            model=model,
            base_url=config.deepseek_base_url or DEFAULT_DEEPSEEK_BASE_URL,
        )
    digests = offer_digests(conn, range_key=range_key, now=now)
    if not digests:
        raise AIError("Brak ofert do analizy — najpierw zbierz dane albo wygeneruj dane demo.")
    messages = build_messages(digests, range_key=range_key, now=now)
    text = client.complete(messages)
    summary = text.strip() if isinstance(text, str) else ""
    if not summary:
        raise AIError("Model zwrócił pustą odpowiedź.")
    return AnalysisResult(summary=summary, model=model, digests=digests, created_at=now)
