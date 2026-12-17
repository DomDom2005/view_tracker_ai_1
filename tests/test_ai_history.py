"""Offline tests of the typed SQLite AI report history."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from view_tracker_ai_1 import storage

T0 = datetime(2026, 10, 27, 10, tzinfo=UTC)
CONTENT = '{\n  "summary": "Zażółć gęślą jaźń"\n}'


@pytest.fixture()
def conn() -> Iterator[sqlite3.Connection]:
    with closing(storage.connect(storage.MEMORY_DB)) as connection:
        storage.init_db(connection)
        yield connection


def _add_report(
    conn: sqlite3.Connection,
    *,
    offer_id: str | None = None,
    range_key: str = "7d",
    created_at: datetime = T0,
    content: str = CONTENT,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> storage.StoredAISummary:
    return storage.add_ai_summary(
        conn,
        offer_id=offer_id,
        range_key=range_key,
        model="example-model",
        prompt_version="v1",
        data_fingerprint="example-fingerprint",
        content=content,
        created_at=created_at,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


def test_history_round_trips_typed_fields_and_opaque_json(tmp_path: Path) -> None:
    path = tmp_path / "sandbox.db"
    with closing(storage.connect(path)) as conn:
        storage.init_db(conn)
        result = _add_report(
            conn,
            offer_id="42",
            created_at=T0.astimezone(timezone(timedelta(hours=2))),
            prompt_tokens=120,
            completion_tokens=0,
        )

    assert isinstance(result.id, int) and result.id > 0
    assert result == storage.StoredAISummary(
        id=result.id,
        offer_id="42",
        range_key="7d",
        model="example-model",
        prompt_version="v1",
        data_fingerprint="example-fingerprint",
        content=CONTENT,
        created_at=T0,
        prompt_tokens=120,
        completion_tokens=0,
    )
    assert result.created_at.tzinfo is UTC

    with closing(storage.connect(path)) as reopened:
        storage.init_db(reopened)
        assert storage.list_ai_summaries(reopened, offer_id="42", range_key="7d") == [result]


def test_history_matches_exact_offer_and_range_including_catalog_scope(
    conn: sqlite3.Connection,
) -> None:
    catalog = _add_report(conn)
    offer = _add_report(conn, offer_id="42")
    other_offer = _add_report(conn, offer_id="43")
    other_range = _add_report(conn, range_key="30d")
    other_offer_range = _add_report(conn, offer_id="42", range_key="30d")

    assert storage.list_ai_summaries(conn, offer_id=None, range_key="7d") == [catalog]
    assert storage.list_ai_summaries(conn, offer_id=None, range_key="30d") == [other_range]
    assert storage.list_ai_summaries(conn, offer_id="42", range_key="7d") == [offer]
    assert storage.list_ai_summaries(conn, offer_id="42", range_key="30d") == [other_offer_range]
    assert storage.list_ai_summaries(conn, offer_id="43", range_key="7d") == [other_offer]
    assert storage.list_ai_summaries(conn, offer_id="43", range_key="30d") == []
    assert catalog.offer_id is catalog.prompt_tokens is catalog.completion_tokens is None


def test_history_orders_by_time_then_id_and_applies_limit(conn: sqlite3.Connection) -> None:
    same_second = _add_report(conn)
    newest = _add_report(conn, created_at=T0 + timedelta(microseconds=1))
    later_insert_at_same_time = _add_report(conn)
    oldest = _add_report(conn, created_at=T0 - timedelta(hours=1))

    expected = [newest, later_insert_at_same_time, same_second, oldest]
    assert storage.list_ai_summaries(conn, offer_id=None, range_key="7d") == expected
    assert storage.list_ai_summaries(conn, offer_id=None, range_key="7d", limit=2) == expected[:2]
    assert storage.list_ai_summaries(conn, offer_id=None, range_key="7d", limit=0) == []


def test_history_defaults_to_twenty_reports(conn: sqlite3.Connection) -> None:
    reports = [_add_report(conn) for _ in range(22)]
    assert storage.list_ai_summaries(conn, offer_id=None, range_key="7d") == reports[::-1][:20]


def test_history_is_local_to_each_database_file(tmp_path: Path) -> None:
    with (
        closing(storage.connect(tmp_path / "sandbox.db")) as sandbox,
        closing(storage.connect(tmp_path / "demo.db")) as demo,
    ):
        storage.init_db(sandbox)
        storage.init_db(demo)
        sandbox_report = _add_report(sandbox, offer_id="42", content='{"summary":"sandbox"}')
        assert storage.list_ai_summaries(demo, offer_id="42", range_key="7d") == []
        demo_report = _add_report(demo, offer_id="42", content='{"summary":"demo"}')

        assert storage.list_ai_summaries(sandbox, offer_id="42", range_key="7d") == [sandbox_report]
        assert storage.list_ai_summaries(demo, offer_id="42", range_key="7d") == [demo_report]
