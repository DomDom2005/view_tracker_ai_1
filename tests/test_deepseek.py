"""Testy klienta DeepSeek (chat completions) — offline, przez `responses`."""

from __future__ import annotations

import json

import pytest
import requests
import responses

from view_tracker_ai_1.deepseek import DeepSeekClient
from view_tracker_ai_1.errors import AIError

URL = "https://api.deepseek.com/chat/completions"


def make_client(**kwargs: object) -> DeepSeekClient:
    return DeepSeekClient("sk-test-0123456789abcdef", **kwargs)


@responses.activate
def test_complete_posts_messages_and_returns_content() -> None:
    responses.add(
        responses.POST,
        URL,
        json={"choices": [{"message": {"content": "  ## Podsumowanie  "}}]},
        status=200,
    )

    text = make_client().complete([{"role": "user", "content": "hej"}])

    assert text == "## Podsumowanie"
    request = responses.calls[0].request
    assert request.headers["Authorization"] == "Bearer sk-test-0123456789abcdef"
    body = json.loads(request.body)
    assert body["model"] == "deepseek-chat"
    assert body["messages"] == [{"role": "user", "content": "hej"}]
    assert body["stream"] is False


@responses.activate
def test_complete_uses_custom_base_url_and_model() -> None:
    responses.add(
        responses.POST,
        "https://proxy.example/v1/chat/completions",
        json={"choices": [{"message": {"content": "ok"}}]},
        status=200,
    )

    make_client(model="deepseek-reasoner", base_url="https://proxy.example/v1/").complete(
        [{"role": "user", "content": "x"}]
    )

    body = json.loads(responses.calls[0].request.body)
    assert body["model"] == "deepseek-reasoner"


@responses.activate
def test_complete_reports_401_without_leaking_key() -> None:
    responses.add(
        responses.POST,
        URL,
        json={"error": {"message": "Authentication Fails"}},
        status=401,
    )

    with pytest.raises(AIError) as caught:
        make_client().complete([{"role": "user", "content": "x"}])

    message = str(caught.value)
    assert "401" in message
    assert "DEEPSEEK_API_KEY" in message
    assert "sk-test-0123456789abcdef" not in message


@responses.activate
def test_complete_reports_402_and_429() -> None:
    for status, expected in ((402, "402"), (429, "429")):
        responses.add(responses.POST, URL, json={"error": {"message": "x"}}, status=status)
        with pytest.raises(AIError) as caught:
            make_client().complete([{"role": "user", "content": "x"}])
        assert expected in str(caught.value)


@responses.activate
def test_complete_wraps_connection_errors() -> None:
    responses.add(responses.POST, URL, body=requests.ConnectionError("boom"))

    with pytest.raises(AIError) as caught:
        make_client().complete([{"role": "user", "content": "x"}])

    assert "połączyć" in str(caught.value)


@responses.activate
def test_complete_rejects_malformed_payloads() -> None:
    for payload in ({"choices": []}, {"choices": [{"message": {"content": "   "}}]}, {"x": 1}):
        responses.add(responses.POST, URL, json=payload, status=200)
        with pytest.raises(AIError):
            make_client().complete([{"role": "user", "content": "x"}])


@responses.activate
def test_complete_rejects_non_json_response() -> None:
    responses.add(responses.POST, URL, body="<html>error</html>", status=200)

    with pytest.raises(AIError, match="odczytać"):
        make_client().complete([{"role": "user", "content": "x"}])
