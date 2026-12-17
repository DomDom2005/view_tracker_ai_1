"""Testy ofert, budżetu, schematu raportu i historii AI bez sieci."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import responses

from view_tracker_ai_1 import ai_summary, forecast_evaluation, storage
from view_tracker_ai_1.config import Config
from view_tracker_ai_1.deepseek import Completion
from view_tracker_ai_1.errors import AIError, ConfigError
from view_tracker_ai_1.models import Offer, OfferEvent, Snapshot

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def seed(conn: sqlite3.Connection, *, count: int = 2, days: int = 15) -> None:
    storage.save_collection(
        conn,
        offers=[
            Offer(str(i), f"Oferta {i}", "ACTIVE" if i % 2 else "ENDED", NOW, NOW)
            for i in range(1, count + 1)
        ],
        snapshots=[
            Snapshot(
                str(i),
                NOW - DAY * (days - j - 1),
                100 + i * j,
                4 + j,
                source="api" if i % 2 else "synthetic",
            )
            for i in range(1, count + 1)
            for j in range(days)
        ],
    )


@pytest.fixture
def conn(tmp_path: Path):
    with storage.connect(tmp_path / "test.db") as db:
        storage.init_db(db)
        yield db
    db.close()


class FakeClient:
    def __init__(self, *, raw: str | None = None, category: str = "strong") -> None:
        self.raw = raw
        self.category = category
        self.offers: list[dict] = []
        self.prompt = ""
        self.calls = 0

    def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        on_delta: Callable[[str], None] | None = None,
        json_mode: bool = True,
    ) -> Completion:
        self.calls += 1
        assert json_mode
        self.prompt = messages[1]["content"]
        self.offers = json.loads(self.prompt.splitlines()[-1])
        result = Completion(
            self.raw
            if self.raw is not None
            else json.dumps(
                {
                    "overview": "Raport ofert.",
                    "offers": [
                        {
                            "offer_id": row["offer_id"],
                            "category": self.category,
                            "confidence": "low",
                            "reason": "Uzasadnienie.",
                            "forecast_note": "Komentarz do prognozy.",
                        }
                        for row in self.offers
                    ],
                }
            ),
            prompt_tokens=400,
            completion_tokens=100,
        )
        if on_delta is not None:
            on_delta(result.content[:10])
            on_delta(result.content[10:])
        return result


def test_aggregates_both_metrics_and_forecasts_only_active_offers(conn) -> None:
    seed(conn)
    ended, active = ai_summary.offer_digests(conn, range_key="7d", now=NOW)
    assert ended.offer_id == "2" and ended.forecast is None and ended.source == "synthetic"
    assert active.offer_id == "1" and active.source == "api"
    assert active.visits.level == 114 and active.visits.gained == 7
    assert active.visits.previous_gained == 7 and active.visits.change_pct == 0
    assert active.visits.points == 8
    assert active.watchers.level == 18 and active.watchers.gained == 7
    assert active.forecast is not None
    assert (active.forecast.target_at, active.forecast.estimate) == (NOW + 7 * DAY, 121)


def test_all_range_and_custom_past_window(conn) -> None:
    seed(conn)
    active = ai_summary.offer_digests(conn, offer_id="1", range_key="all", now=NOW)[0]
    assert active.visits.previous_gained is None
    assert active.visits.gained == 14
    old = ai_summary.offer_digests(
        conn,
        offer_id="1",
        range_key="custom",
        start=NOW - 12 * DAY,
        end=NOW - 11 * DAY,
        now=NOW,
    )[0]
    assert old.visits.gained == 1 and old.forecast is None
    assert old.visits.level == 103


def test_summarize_uses_limited_local_context_and_persists_report(conn) -> None:
    seed(conn)
    storage.insert_events(
        conn,
        [
            OfferEvent("1", NOW - DAY, "OFFER_PRICE_CHANGED", '{"token":"do-not-send"}'),
            OfferEvent("1", NOW - 14 * DAY, "OUTSIDE_WINDOW"),
        ],
    )
    for i in range(5):
        storage.add_annotation(
            conn,
            offer_id="1",
            occurred_at=NOW - DAY * i,
            label=f"Etykieta {i}",
            note="private-note",
        )
    client = FakeClient()
    saved = ai_summary.summarize_offers(
        conn,
        Config(deepseek_input_usd_per_million=2, deepseek_output_usd_per_million=5),
        range_key="7d",
        now=NOW,
        client=client,
    )
    assert saved.prompt_version == ai_summary.PROMPT_VERSION
    assert len(saved.data_fingerprint) == 64
    assert storage.list_ai_summaries(conn, offer_id=None, range_key="7d") == [saved]
    report = ai_summary.read_report(saved)
    assert report.cost_usd == pytest.approx((400 * 2 + 100 * 5) / 1e6)
    active = next(entry for entry in report.entries if entry.offer_id == "1")
    assert active.forecast and active.forecast.estimate == 121
    payload = next(row for row in client.offers if row["offer_id"] == "1")
    assert [row["type"] for row in payload["events"]] == ["zmiana ceny"]
    assert [row["label"] for row in payload["annotations"]] == [
        "Etykieta 2",
        "Etykieta 1",
        "Etykieta 0",
    ]
    assert "do-not-send" not in client.prompt and "private-note" not in client.prompt
    assert "OUTSIDE_WINDOW" not in client.prompt
    assert "Etykieta 0" not in saved.content  # zapis wyniku, nie promptu
    assert saved.prompt_tokens == 400 and saved.completion_tokens == 100


def test_report_survives_prompt_changes_and_normalizes_invalid_unicode(conn) -> None:
    seed(conn)
    client = FakeClient(
        raw=json.dumps(
            {
                "overview": "Tekst\ud800nadal czytelny",
                "offers": [
                    {
                        "offer_id": "1",
                        "category": "strong",
                        "confidence": "high",
                        "reason": "Uzasadnienie",
                        "forecast_note": "Ocena prognozy",
                    }
                ],
            }
        )
    )
    saved = ai_summary.summarize_offers(conn, Config(), now=NOW, offer_id="1", client=client)
    report = ai_summary.read_report(replace(saved, prompt_version="earlier-prompt"))
    assert report.overview == "Tekst?nadal czytelny"


def test_catalog_sample_includes_top_and_bottom_and_reports_coverage(conn) -> None:
    seed(conn, count=17)
    client = FakeClient()
    saved = ai_summary.summarize_offers(conn, Config(), now=NOW, client=client)
    report = ai_summary.read_report(saved)
    assert report.catalog_size == report.eligible_count == 17
    assert len(report.entries) == ai_summary.MAX_OFFERS == 12
    assert [row["offer_id"] for row in client.offers] == [
        str(i) for i in (17, 16, 15, 14, 13, 12, 6, 5, 4, 3, 2, 1)
    ]


def test_single_offer_never_sends_other_offers_and_is_separate_from_catalog(conn) -> None:
    seed(conn)
    client = FakeClient(category="review_removal")
    saved = ai_summary.summarize_offers(conn, Config(), now=NOW, offer_id="1", client=client)
    assert [row["offer_id"] for row in client.offers] == ["1"]
    assert "Analiza jednej oferty" in client.prompt
    assert not storage.list_ai_summaries(conn, offer_id=None, range_key="30d")
    assert storage.list_ai_summaries(conn, offer_id="1", range_key="30d") == [saved]
    assert ai_summary.read_report(saved).entries[0].category != "review_removal"  # low confidence


@pytest.mark.parametrize(
    "raw",
    [
        "not JSON",
        "[]",
        '{"overview":"x","overview":"y","offers":[]}',
        '{"overview":"x","offers":[]}',
        '{"overview":"x","offers":[{"offer_id":"999","category":"strong",'
        '"confidence":"low","reason":"x","forecast_note":"x"}]}',
        '{"overview":"x","offers":[{"offer_id":"1","category":"invented",'
        '"confidence":"low","reason":"x","forecast_note":"x"}]}',
        '{"overview":"x","offers":[{"offer_id":"1","category":"strong",'
        '"confidence":"low","reason":"x","forecast_note":"x","estimate":42}]}',
    ],
)
def test_invalid_json_never_enters_history(conn, raw: str) -> None:
    seed(conn)
    with pytest.raises(AIError, match="formacie JSON"):
        ai_summary.summarize_offers(
            conn, Config(), now=NOW, offer_id="1", client=FakeClient(raw=raw)
        )
    assert not storage.list_ai_summaries(conn, offer_id="1", range_key="30d")
    assert forecast_evaluation.evaluate(conn, now=NOW).total_count == 0


def test_insufficient_data_is_not_treated_as_zero_gain(conn) -> None:
    seed(conn, days=1)
    digest = ai_summary.offer_digests(conn, range_key="7d", now=NOW)[0]
    assert digest.visits.gained is None and digest.visits.previous_gained is None
    saved = ai_summary.summarize_offers(conn, Config(), now=NOW, client=FakeClient())
    assert {row.category for row in ai_summary.read_report(saved).entries} == {"insufficient"}


def test_no_offers_or_no_in_window_measurements_no_api_request(conn) -> None:
    client = FakeClient()
    with pytest.raises(AIError, match="Brak ofert"):
        ai_summary.summarize_offers(conn, Config(), now=NOW, client=client)
    seed(conn)
    with pytest.raises(AIError, match="Brak pomiarów"):
        ai_summary.summarize_offers(
            conn, Config(), now=NOW + 10 * DAY, range_key="7d", client=client
        )
    assert client.calls == 0


def test_missing_key_and_prompt_size_guard(conn, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(conn)
    with pytest.raises(ConfigError, match="DEEPSEEK_API_KEY"):
        ai_summary.summarize_offers(conn, Config(), now=NOW)
    monkeypatch.setattr(ai_summary, "MAX_PROMPT_BYTES", 1)
    client = FakeClient()
    with pytest.raises(AIError, match="limit"):
        ai_summary.summarize_offers(conn, Config(), now=NOW, client=client)
    assert client.calls == 0


def test_anonymous_streamed_report_saves_names_only_locally_and_registers_forecast(conn) -> None:
    seed(conn)
    storage.add_annotation(conn, offer_id="1", occurred_at=NOW, label="Wzmianka: Oferta 1")
    storage.insert_events(
        conn,
        [
            OfferEvent("1", NOW, "Dodatkowa informacja Oferta 1"),
            OfferEvent("1", NOW, "OFFER_PRICE_CHANGED"),
        ],
    )
    client = FakeClient()
    deltas: list[str] = []
    saved = ai_summary.summarize_offers(
        conn,
        Config(deepseek_input_usd_per_million=2, deepseek_output_usd_per_million=5),
        now=NOW,
        model="deepseek-reasoner",
        offer_id="1",
        client=client,
        anonymize=True,
        on_delta=deltas.append,
    )
    assert saved.model == "deepseek-reasoner"
    assert deltas and json.loads("".join(deltas))["overview"] == "Raport ofert."
    assert "Oferta 1" not in client.prompt
    facts = client.offers[0]
    assert "name" not in facts and not facts["annotations"]
    assert [event["type"] for event in facts["events"]] == ["zmiana ceny"]
    report = ai_summary.read_report(saved)
    assert report.anonymized and report.entries[0].name == "Oferta 1"
    assert report.cost_usd is None  # stawki dotyczą tylko modelu z konfiguracji
    assert report.entries[0].metrics["watchers"]["level"] == 18
    pending = forecast_evaluation.evaluate(conn, now=NOW, source="api", offer_id="1")
    assert pending.pending_count == 1
    target = pending.rows[0].forecast.target_at
    storage.save_collection(conn, offers=[], snapshots=[Snapshot("1", target, 125, 19)])
    done = forecast_evaluation.evaluate(conn, now=target, offer_id="1")
    assert done.evaluated_count == 1 and done.mae == 4
    assert done.rows[0].report_id == saved.id


def test_read_report_accepts_pre_priority_two_records_without_backfilling(conn) -> None:
    seed(conn)
    fresh = ai_summary.summarize_offers(conn, Config(), now=NOW, offer_id="1", client=FakeClient())
    legacy = json.loads(fresh.content)
    del legacy["anonymized"]
    del legacy["period_start"]
    del legacy["period_end"]
    del legacy["entries"][0]["metrics"]
    del legacy["entries"][0]["forecast"]["method"]
    report = ai_summary.read_report(replace(fresh, content=json.dumps(legacy)))
    assert report.anonymized is False and report.entries[0].metrics is None
    assert report.entries[0].forecast.method == "trend"


@responses.activate
def test_truncated_sse_does_not_save_valid_json_or_forecasts(conn) -> None:
    seed(conn)
    customer_json = json.dumps(
        {
            "overview": "Kompletny tekst, ale strumień przerwany.",
            "offers": [
                {
                    "offer_id": "1",
                    "category": "strong",
                    "confidence": "high",
                    "reason": "Uzasadnienie",
                    "forecast_note": "Ocena prognozy",
                }
            ],
        }
    )
    frame = json.dumps(
        {"choices": [{"finish_reason": "stop", "delta": {"content": customer_json}}]}
    )
    responses.post(
        "https://api.deepseek.com/chat/completions",
        body=f"data: {frame}\n\n",
        content_type="text/event-stream",
    )
    received = []
    with pytest.raises(AIError, match="przerwało"):
        ai_summary.summarize_offers(
            conn,
            Config(deepseek_api_key="fake-test-key"),
            now=NOW,
            offer_id="1",
            on_delta=received.append,
        )
    assert received == [customer_json]
    assert not storage.list_ai_summaries(conn, offer_id="1", range_key="30d")
    assert forecast_evaluation.evaluate(conn, now=NOW).total_count == 0


class ChatClient:
    def complete(self, messages, *, on_delta=None, json_mode=True) -> Completion:
        assert not json_mode
        self.payload = json.loads(messages[-1]["content"])
        if on_delta is not None:
            on_delta("Tutaj ")
            on_delta("odpowiedź.")
        return Completion("Tutaj odpowiedź.")


def test_anonymous_followup_scopes_and_bounds_transcript(conn) -> None:
    seed(conn)
    saved = ai_summary.summarize_offers(
        conn,
        Config(),
        now=NOW,
        offer_id="1",
        anonymize=True,
        client=FakeClient(),
    )
    report = ai_summary.read_report(saved)
    client = ChatClient()
    preview: list[str] = []
    turn = ai_summary.ask_about_report(
        report,
        Config(),
        question="Dlaczego oferta 1 rośnie?",
        history=tuple(ai_summary.ChatTurn(f"Pytanie {i}", "O Oferta 1") for i in range(10)),
        client=client,
        on_preview=preview.append,
    )
    data = client.payload
    assert "oferta 1" not in json.dumps(data).lower()
    assert "overview" not in data and "reason" not in data["offers"][0]
    assert [row["offer_id"] for row in data["offers"]] == ["1"]
    assert [item["question"] for item in data["history"]] == ["Pytanie 7", "Pytanie 8", "Pytanie 9"]
    assert preview == ["Tutaj", "Tutaj odpowiedź."] and turn.answer == "Tutaj odpowiedź."


def test_chat_can_use_named_report_context_only_when_privacy_is_off(conn) -> None:
    seed(conn)
    report = ai_summary.read_report(
        ai_summary.summarize_offers(
            conn,
            Config(),
            now=NOW,
            offer_id="1",
            client=FakeClient(),
        )
    )
    client = ChatClient()
    ai_summary.ask_about_report(report, Config(), question="Dlaczego?", client=client)
    assert client.payload["offers"][0]["name"] == "Oferta 1"
    ai_summary.ask_about_report(
        report, Config(), question="Dlaczego?", anonymize=True, client=client
    )
    assert "name" not in client.payload["offers"][0]
    with pytest.raises(AIError, match="Wpisz pytanie"):
        ai_summary.ask_about_report(report, Config(), question=" " * 1000, client=client)
