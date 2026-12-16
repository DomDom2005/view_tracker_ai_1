"""Testy podsumowania AI ofert: dane wejściowe, prompt, użycie klienta."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from view_tracker_ai_1 import ai_summary, storage
from view_tracker_ai_1.config import Config
from view_tracker_ai_1.errors import AIError, ConfigError
from view_tracker_ai_1.models import Offer, Snapshot

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def seed_db(source: str = "api") -> sqlite3.Connection:
    conn = storage.connect(":memory:")
    storage.init_db(conn)
    offers = [
        Offer(
            offer_id="1",
            name="Dobra oferta",
            status="ACTIVE",
            first_seen_at=NOW - timedelta(days=14),
            last_seen_at=NOW,
        ),
        Offer(
            offer_id="2",
            name="Słaba oferta",
            status="ENDED",
            first_seen_at=NOW - timedelta(days=14),
            last_seen_at=NOW,
        ),
    ]
    snapshots: list[Snapshot] = []
    for i in range(15):
        moment = NOW - timedelta(days=14 - i)
        snapshots.append(
            Snapshot(
                offer_id="1",
                captured_at=moment,
                visits_count=100 + 10 * i,
                watchers_count=5 + i,
                source=source,  # type: ignore[arg-type]
            )
        )
        snapshots.append(
            Snapshot(
                offer_id="2",
                captured_at=moment,
                visits_count=50,
                watchers_count=2,
                source=source,  # type: ignore[arg-type]
            )
        )
    storage.save_collection(conn, offers=offers, snapshots=snapshots)
    return conn


def test_offer_digests_aggregate_both_metrics() -> None:
    conn = seed_db()
    try:
        digests = ai_summary.offer_digests(conn, range_key="7d", now=NOW)
    finally:
        conn.close()

    assert [digest.offer_id for digest in digests] == ["1", "2"]

    good, bad = digests
    assert good.name == "Dobra oferta"
    assert good.status == "ACTIVE"
    assert good.source == "api"
    assert good.snapshots == 15
    assert good.visits.level == 240
    assert good.visits.gained == 70
    assert good.visits.previous_gained == 70
    assert good.visits.change_pct == pytest.approx(0.0)
    assert good.visits.trend == "rosnący"
    assert good.visits.points == 8
    assert good.watchers.level == 19
    assert good.watchers.gained == 7

    assert bad.status == "ENDED"
    assert bad.visits.gained == 0
    assert bad.visits.previous_gained == 0
    assert bad.visits.change_pct is None  # brak porównania: poprzednio 0
    assert bad.visits.trend == "stabilny"
    assert bad.visits.level == 50


def test_offer_digests_for_all_range_have_no_previous_period() -> None:
    conn = seed_db(source="synthetic")
    try:
        digests = ai_summary.offer_digests(conn, range_key="all", now=NOW)
    finally:
        conn.close()

    assert digests[0].source == "synthetic"
    assert digests[0].visits.previous_gained is None
    assert digests[0].visits.change_pct is None
    assert digests[0].visits.gained == 140


def test_offer_digests_on_empty_database() -> None:
    conn = storage.connect(":memory:")
    storage.init_db(conn)
    try:
        assert ai_summary.offer_digests(conn, range_key="30d", now=NOW) == ()
    finally:
        conn.close()


def test_build_messages_contains_digest_json_and_required_sections() -> None:
    conn = seed_db()
    try:
        digests = ai_summary.offer_digests(conn, range_key="7d", now=NOW)
    finally:
        conn.close()

    messages = ai_summary.build_messages(digests, range_key="7d", now=NOW)

    assert [message["role"] for message in messages] == ["system", "user"]
    user = messages[1]["content"]
    assert "Dobra oferta" in user
    assert "Słaba oferta" in user
    assert '"offer_id":"1"' in user
    for heading in (
        "Dobrze radzące sobie oferty",
        "Słabo radzące sobie oferty",
        "Oferty do rozważenia usunięcia",
        "Prognoza wyświetleń na najbliższe 7 dni",
    ):
        assert heading in user
    assert "dane syntetyczne" in user.lower() or "source=synthetic" in user
    # Każda linia danych to poprawny JSON
    json_lines = [line for line in user.splitlines() if line.startswith('{"offer_id"')]
    assert len(json_lines) == 2
    for line in json_lines:
        payload = json.loads(line)
        assert payload["visits"]["level"] > 0


class FakeClient:
    def __init__(self, text: str = "## Dobrze radzące sobie oferty\n- Dobra oferta") -> None:
        self.text = text
        self.messages: tuple[dict[str, str], ...] = ()

    def complete(self, messages: object) -> str:
        self.messages = tuple(messages)  # type: ignore[arg-type]
        return self.text


def test_summarize_offers_uses_injected_client() -> None:
    conn = seed_db()
    client = FakeClient()
    try:
        result = ai_summary.summarize_offers(
            conn, Config(), range_key="7d", now=NOW, client=client
        )
    finally:
        conn.close()

    assert result.summary.startswith("## Dobrze radzące sobie oferty")
    assert result.model == "deepseek-chat"
    assert len(result.digests) == 2
    assert result.created_at == NOW
    assert client.messages[0]["role"] == "system"


def test_summarize_offers_requires_api_key_without_injected_client() -> None:
    conn = seed_db()
    try:
        with pytest.raises(ConfigError, match="DEEPSEEK_API_KEY"):
            ai_summary.summarize_offers(conn, Config(), range_key="7d", now=NOW)
    finally:
        conn.close()


def test_summarize_offers_rejects_empty_model_response() -> None:
    conn = seed_db()
    try:
        with pytest.raises(AIError, match="pust"):
            ai_summary.summarize_offers(
                conn, Config(), range_key="7d", now=NOW, client=FakeClient("   ")
            )
    finally:
        conn.close()


def test_summarize_offers_rejects_empty_database() -> None:
    conn = storage.connect(":memory:")
    storage.init_db(conn)
    try:
        with pytest.raises(AIError, match="Brak ofert"):
            ai_summary.summarize_offers(
                conn, Config(), range_key="7d", now=NOW, client=FakeClient()
            )
    finally:
        conn.close()
