"""Smoke testy aplikacji Streamlit (SPEC-2.0 §12): start bez `.env`, strony, błędy."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from view_tracker_ai_1 import config as config_module
from view_tracker_ai_1 import storage
from view_tracker_ai_1.deepseek import Completion, DeepSeekClient
from view_tracker_ai_1.errors import AIError, AuthError
from view_tracker_ai_1.models import Offer, Snapshot
from view_tracker_ai_1.ui import state

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "view_tracker_ai_1" / "ui" / "app.py"
NOW = datetime.now(UTC).replace(microsecond=0)

ENVIRONMENT = (
    "ALLEGRO_ENV",
    "ALLEGRO_CLIENT_ID",
    "ALLEGRO_CLIENT_SECRET",
    "ALLEGRO_USER_AGENT",
    "DB_PATH",
    "LOG_LEVEL",
    "TOKEN_STORE_PATH",
    "ALLOW_PROD_WRITES",
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_MODEL",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_INPUT_USD_PER_MILLION",
    "DEEPSEEK_OUTPUT_USD_PER_MILLION",
)


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Brak `.env`, brak sekretów w env, baza UI w katalogu testu."""
    for name in ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config_module, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setattr(config_module, "_streamlit_secrets", dict)

    db_path = tmp_path / "ui.db"
    monkeypatch.setattr(state, "resolve_db_path", lambda name: db_path)
    original_config_for = state.config_for
    monkeypatch.setattr(
        state,
        "config_for",
        lambda current: original_config_for(current).with_overrides(
            token_store_path=tmp_path / "tokens.json"
        ),
    )
    return db_path


def seed(db_path: Path) -> None:
    conn = storage.connect(db_path)
    storage.init_db(conn)
    storage.save_collection(
        conn,
        offers=[
            Offer(
                offer_id="1",
                name="Suszarka",
                status="ACTIVE",
                first_seen_at=NOW,
                last_seen_at=NOW,
            ),
            Offer(
                offer_id="2",
                name="Lokówka",
                status="ENDED",
                first_seen_at=NOW,
                last_seen_at=NOW,
            ),
        ],
        snapshots=[
            Snapshot(
                offer_id="1",
                captured_at=NOW,
                visits_count=54,
                watchers_count=3,
            ),
            Snapshot(
                offer_id="2",
                captured_at=NOW,
                visits_count=30,
                watchers_count=1,
                source="synthetic",
            ),
        ],
    )
    conn.close()


def run_app() -> AppTest:
    at = AppTest.from_file(str(APP_PATH), default_timeout=30)
    at.run()
    return at


def run_page(script: str, *, db: str = "sandbox", **session: object) -> AppTest:
    at = AppTest.from_string(script, default_timeout=30)
    at.session_state["db"] = db
    for key, value in session.items():
        at.session_state[key] = value
    at.run()
    return at


# --- start aplikacji --------------------------------------------------------
def test_app_starts_without_env_and_shows_overview() -> None:
    at = run_app()

    assert not at.exception
    assert [title.value for title in at.title] == ["Przegląd"]
    assert [box.label for box in at.selectbox] == ["Baza danych"]
    assert any("nie ma jeszcze ofert" in info.value for info in at.info)


def test_app_shows_error_when_configuration_is_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLEGRO_ENV", "staging")

    at = run_app()

    assert not at.exception
    assert any("Błąd konfiguracji" in error.value for error in at.error)


def test_app_renders_metrics_when_database_has_data(isolated_environment: Path) -> None:
    seed(isolated_environment)

    at = run_app()

    assert not at.exception
    labels = [metric.label for metric in at.metric]
    assert "Obserwujący (razem)" in labels
    values = {metric.label: metric.value for metric in at.metric}
    assert values["Obserwujący (razem)"] in {"4", 4}
    assert len(at.dataframe) == 1


def test_database_selector_offers_sandbox_and_demo() -> None:
    at = run_app()
    selector = at.selectbox[0]
    assert selector.value == "sandbox"
    assert selector.options == [
        "Sandbox (API)",
        "Dane demo (syntetyczne)",
    ]


# --- strony -----------------------------------------------------------------
def test_offer_page_without_data_shows_guidance() -> None:
    at = run_page("from view_tracker_ai_1.ui.pages import offer\noffer.render()\n")

    assert not at.exception
    assert [title.value for title in at.title] == ["Oferta"]
    assert any("Brak ofert" in info.value for info in at.info)


def test_offer_page_with_data_renders_chart_and_summary(
    isolated_environment: Path,
) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import offer\noffer.render()\n",
        detail_offer="1",
    )

    assert not at.exception
    detail = [box for box in at.selectbox if box.label == "Oferta"][0]
    assert detail.value == "1"
    assert at.get("plotly_chart")
    labels = [metric.label for metric in at.metric]
    assert "Minimum" in labels
    assert "Trend" in labels
    assert [title.value for title in at.title] == ["Oferta"]
    markdown = "\n".join(element.value for element in at.markdown)
    assert "Co nowego od ostatniej wizyty" in markdown
    subheaders = [element.value for element in at.subheader]
    assert "Zdarzenia i adnotacje" in subheaders
    assert "Alerty progowe" in subheaders


@pytest.mark.parametrize("range_key", ["24h", "7d", "30d", "90d", "all"])
def test_offer_page_renders_every_preset(isolated_environment: Path, range_key: str) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import offer\noffer.render()\n",
        range=range_key,
    )

    assert not at.exception
    assert at.get("plotly_chart")


def test_offer_page_renders_custom_range(isolated_environment: Path) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import offer\noffer.render()\n",
        range="custom",
        date_from="2026-10-01",
        date_to="2026-11-02",
    )

    assert not at.exception
    assert at.get("plotly_chart")
    assert at.date_input


def test_overview_shows_ranking_and_comparison(
    isolated_environment: Path,
) -> None:
    seed(isolated_environment)

    at = run_app()

    assert not at.exception
    labels = [metric.label for metric in at.metric]
    assert "Przyrost w oknie" in labels
    assert "Mediana przyrostu" in labels
    assert "Oferty ze spadkiem" in labels
    assert at.dataframe
    columns = list(at.dataframe[0].value.columns)
    assert "Oferta" in columns
    assert "Otwórz" in columns


def test_comparison_page_renders_two_offers(
    isolated_environment: Path,
) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import comparison\ncomparison.render()\n",
        offer=("1", "2"),
    )

    assert not at.exception
    assert at.get("plotly_chart")
    assert at.dataframe
    assert [box.label for box in at.multiselect] == ["Oferty do porównania (2–5)"]


def test_settings_page_shows_versions_and_paths() -> None:
    at = run_page("from view_tracker_ai_1.ui.pages import settings\nsettings.render()\n")

    assert not at.exception
    assert [title.value for title in at.title] == ["Ustawienia"]
    markdown = "\n".join(element.value for element in at.markdown)
    assert "Schemat bazy" in markdown
    assert "Aplikacja" in markdown
    assert at.code


def test_data_page_renders_collector_controls() -> None:
    at = run_page("from view_tracker_ai_1.ui.pages import data\ndata.render()\n")

    assert not at.exception
    labels = [metric.label for metric in at.metric]
    assert "Snapshoty" in labels
    assert any("Brak zapisanych przebiegów" in info.value for info in at.info)
    buttons = [button.label for button in at.button]
    assert "Odśwież teraz" in buttons
    assert "Rozpocznij logowanie" in buttons
    assert [toggle.label for toggle in at.toggle] == ["Zbieraj cyklicznie, gdy aplikacja działa"]
    assert at.number_input
    assert at.number_input[0].value >= 300


def test_login_section_starts_device_flow(
    isolated_environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from view_tracker_ai_1 import services
    from view_tracker_ai_1.auth import DeviceAuthorization

    class FakeAuth:
        def poll(self, authorization):  # noqa: ANN001, ANN202 - stub
            return None

    def fake_begin(config):  # noqa: ANN001, ANN202 - stub
        authorization = DeviceAuthorization(
            device_code="device",
            user_code="ABC-777",
            verification_uri="https://allegro.pl/skojarz-aplikacje",
            expires_in=600,
            interval=5,
        )
        return FakeAuth(), authorization

    monkeypatch.setattr(services, "begin_login", fake_begin)
    monkeypatch.setattr(services, "complete_login", lambda auth, authorization: None)
    at = run_page("from view_tracker_ai_1.ui.pages import data\ndata.render()\n")
    [button for button in at.button if button.label == "Rozpocznij logowanie"][0].click()
    at.run()
    at.run()

    assert not at.exception
    assert any("ABC-777" in info.value for info in at.info)


def test_login_error_is_shown_instead_of_waiting(
    isolated_environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Błąd zapisu tokenów (np. brak prawa zapisu) ma być widoczny, a nie udawać „czekam”."""
    from view_tracker_ai_1 import services
    from view_tracker_ai_1.auth import DeviceAuthorization

    def fake_begin(config):  # noqa: ANN001, ANN202 - stub
        authorization = DeviceAuthorization(
            device_code="device",
            user_code="ABC-888",
            verification_uri="https://allegro.pl/skojarz-aplikacje",
            expires_in=600,
            interval=5,
        )
        return object(), authorization

    monkeypatch.setattr(services, "begin_login", fake_begin)
    monkeypatch.setattr(
        services,
        "complete_login",
        lambda auth, authorization: (_ for _ in ()).throw(
            AuthError("Nie mogę zapisać tokenów w katalogu tokenów")
        ),
    )
    at = run_page("from view_tracker_ai_1.ui.pages import data\ndata.render()\n")
    [button for button in at.button if button.label == "Rozpocznij logowanie"][0].click()
    at.run()

    assert not at.exception
    assert any("Nie mogę zapisać tokenów" in error.value for error in at.error)


def test_refresh_button_reports_result(
    isolated_environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from view_tracker_ai_1 import services

    def fake_refresh(config, conn, **kwargs):  # noqa: ANN001, ANN003, ANN202
        return services.RefreshResult(
            run_id=1,
            offers=2,
            inserted=5,
            started_at=NOW,
            finished_at=NOW,
        )

    monkeypatch.setattr(services, "refresh_once", fake_refresh)

    at = run_page("from view_tracker_ai_1.ui.pages import data\ndata.render()\n")
    [button for button in at.button if button.label == "Odśwież teraz"][0].click().run()

    assert not at.exception
    assert any("Zapisano 5" in success.value for success in at.success)


def test_data_page_marks_demo_database_as_read_only() -> None:
    at = run_page(
        "from view_tracker_ai_1.ui.pages import data\ndata.render()\n",
        db="demo",
    )

    assert not at.exception
    assert any("syntetyczne" in info.value for info in at.info)


def test_comparison_page_needs_two_offers() -> None:
    at = run_page("from view_tracker_ai_1.ui.pages import comparison\ncomparison.render()\n")

    assert not at.exception
    assert any("co najmniej 2 oferty" in info.value for info in at.info)


# --- 2.0.1: filtry listy, obie osie, blokada demo ---------------------------
def test_offer_page_search_filters_the_list(isolated_environment: Path) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import offer\noffer.render()\n",
        offer_query="lok",
    )

    assert not at.exception
    detail = [box for box in at.selectbox if box.label == "Oferta"][0]
    assert detail.value == "2"


def test_offer_page_both_metrics_renders_single_chart(
    isolated_environment: Path,
) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import offer\noffer.render()\n",
        metric="both",
    )

    assert not at.exception
    assert len(at.get("plotly_chart")) == 1
    assert not at.tabs


def test_data_page_blocks_collection_on_demo(isolated_environment: Path) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import data\ndata.render()\n",
        db="demo",
    )

    assert not at.exception
    assert any("dane syntetyczne" in info.value for info in at.info)
    refresh = [button for button in at.button if button.label == "Odśwież teraz"][0]
    assert refresh.disabled is True
    markdown = "\n".join(element.value for element in at.markdown)
    assert "DANE SYNTETYCZNE" in markdown


def test_offer_page_disables_event_sync_on_demo(isolated_environment: Path) -> None:
    seed(isolated_environment)

    at = run_page(
        "from view_tracker_ai_1.ui.pages import offer\noffer.render()\n",
        db="demo",
    )

    assert not at.exception
    sync = [button for button in at.button if button.label == "Pobierz zdarzenia"][0]
    assert sync.disabled is True


# --- Podsumowanie AI --------------------------------------------------------
def test_ai_page_warns_without_deepseek_key(isolated_environment: Path) -> None:
    seed(isolated_environment)

    at = run_page("from view_tracker_ai_1.ui.pages import ai\nai.render()\n")

    assert not at.exception
    assert [title.value for title in at.title] == ["Podsumowanie AI"]
    assert any("DEEPSEEK_API_KEY" in warning.value for warning in at.warning)
    button = [button for button in at.button if "Wygeneruj" in button.label][0]
    assert button.disabled is True


AI_PAGE = "from view_tracker_ai_1.ui.pages import ai\nai.render()"
OFFER_PAGE = "from view_tracker_ai_1.ui.pages import offer\noffer.render()"


def mock_model(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    calls: list[list[str]] = []

    def complete(self, messages, *, on_delta=None, json_mode=True):
        assert on_delta is not None
        if not json_mode:
            data = json.loads(messages[1]["content"])
            assert data["question"]
            assert "name" not in data["offers"][0]
            on_delta("Testowa ")
            on_delta("odpowiedź.")
            return Completion("Testowa odpowiedź.")
        ids = [row["offer_id"] for row in json.loads(messages[1]["content"].splitlines()[-1])]
        calls.append(ids)
        content = json.dumps(
            {
                "overview": f"Testowy raport {len(calls)}",
                "offers": [
                    {
                        "offer_id": offer_id,
                        "category": "strong",
                        "confidence": "high",
                        "reason": "Uzasadnienie",
                        "forecast_note": "Ocena prognozy",
                    }
                    for offer_id in ids
                ],
            }
        )
        on_delta(content)
        return Completion(content, prompt_tokens=300, completion_tokens=100)

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    return calls


def test_catalog_report_persists_and_can_be_regenerated_and_compared(
    isolated_environment: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed(isolated_environment)
    calls = mock_model(monkeypatch)
    at = run_page(AI_PAGE)
    next(b for b in at.button if b.label == "Wygeneruj podsumowanie AI").click().run()
    assert not at.exception and calls == [["1", "2"]]
    assert any(text.value == "Testowy raport 1" for text in at.text)
    assert any("Tokeny:" in caption.value for caption in at.caption)
    table = next(frame.value for frame in at.dataframe if "Ocena" in frame.value.columns)
    assert "oferta?db=sandbox&detail=2&range=30d&metric=visits" in table["Otwórz"].to_list()

    next(b for b in at.button if b.label == "Wygeneruj ponownie").click().run()
    assert not at.exception and len(calls) == 2
    assert any("Zmiany względem poprzedniego" in item.label for item in at.expander)

    monkeypatch.delenv("DEEPSEEK_API_KEY")
    at = run_page(AI_PAGE)  # nowa sesja, bez klucza
    history = next(s for s in at.selectbox if s.label.startswith("Historia raportów"))
    assert len(history.options) == 2
    history.select_index(1).run()
    assert not at.exception and len(calls) == 2
    assert any(text.value == "Testowy raport 1" for text in at.text)
    assert next(b for b in at.button if b.label == "Wygeneruj ponownie").disabled


def test_single_offer_explanation_and_local_forecast_on_chart(
    isolated_environment: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed(isolated_environment)
    conn = storage.connect(isolated_environment)
    storage.save_collection(
        conn,
        offers=[],
        snapshots=[Snapshot("1", NOW - timedelta(days=i), 54 - i, 3) for i in range(1, 8)],
    )
    conn.close()
    calls = mock_model(monkeypatch)
    at = run_page(OFFER_PAGE, detail_offer="1")
    next(b for b in at.button if b.label == "Wyjaśnij tę ofertę (AI)").click().run()
    assert not at.exception and calls == [["1"]]
    figure = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert any(
        trace.get("line", {}).get("dash") == "dash" and trace["name"] == "Prognoza poziomu za 7 dni"
        for trace in figure["data"]
    )
    assert any(metric.label == "Szacowany poziom licznika za 7 dni" for metric in at.metric)


def test_failed_regeneration_keeps_old_report(
    isolated_environment: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed(isolated_environment)
    mock_model(monkeypatch)
    at = run_page(AI_PAGE)
    next(b for b in at.button if b.label == "Wygeneruj podsumowanie AI").click().run()

    def fail(*args, **kwargs):
        raise AIError("Testowy błąd API")

    monkeypatch.setattr(DeepSeekClient, "complete", fail)
    next(b for b in at.button if b.label == "Wygeneruj ponownie").click().run()
    assert not at.exception
    assert any("Testowy błąd API" in error.value for error in at.error)
    assert any(text.value == "Testowy raport 1" for text in at.text)


def test_model_selection_privacy_and_followup_in_report(
    isolated_environment: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed(isolated_environment)
    mock_model(monkeypatch)
    at = run_page(AI_PAGE)
    assert next(t for t in at.toggle if t.label == "Nie wysyłaj nazw ofert").value is True
    next(s for s in at.selectbox if s.label == "Model DeepSeek").select("deepseek-reasoner").run()
    next(b for b in at.button if b.label == "Wygeneruj podsumowanie AI").click().run()
    assert not at.exception
    assert any(
        "deepseek-reasoner" in option
        for selector in at.selectbox
        if selector.label.startswith("Historia raportów")
        for option in selector.options
    )
    assert any("bez wysyłania nazw" in item.value for item in at.caption)
    next(i for i in at.text_input if i.label == "Pytanie o raport").set_value("Dlaczego?")
    next(b for b in at.button if b.label == "Zapytaj").click().run()
    assert not at.exception
    assert any(item.value == "Testowa odpowiedź." for item in at.text)
    next(b for b in at.button if b.label == "Wyczyść rozmowę").click().run()
    assert not any(item.value == "Testowa odpowiedź." for item in at.text)


def test_manual_forecast_without_api_key_is_visible_as_pending(isolated_environment: Path) -> None:
    seed(isolated_environment)
    with storage.connect(isolated_environment) as conn:
        storage.save_collection(
            conn,
            offers=[],
            snapshots=[Snapshot("1", NOW - timedelta(days=i), 54 - i, 3) for i in range(1, 8)],
        )
    conn.close()
    at = run_page(OFFER_PAGE, detail_offer="1")
    next(b for b in at.button if b.label == "Zapisz prognozę do weryfikacji").click().run()
    assert not at.exception and any("Prognoza zapisana" in item.value for item in at.success)
    next(widget for widget in at.checkbox if widget.label == "Pokaż ocenę prognoz").check().run()
    assert not at.exception
    assert any("Oczekujące: 1" in caption.value for caption in at.caption)
