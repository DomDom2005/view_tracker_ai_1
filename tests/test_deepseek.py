"""Testy JSON i ponowień DeepSeek — offline przez responses."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest
import requests
import responses

from view_tracker_ai_1.deepseek import Completion, DeepSeekClient
from view_tracker_ai_1.errors import AIError

URL = "https://api.deepseek.com/chat/completions"
MESSAGES = [{"role": "user", "content": "Zwróć JSON"}]
KEY = "test-api-key"
OK = {"choices": [{"message": {"content": " {} "}, "finish_reason": "stop"}]}


@responses.activate
def test_complete_posts_json_mode_and_returns_usage() -> None:
    responses.post(URL, json=OK | {"usage": {"prompt_tokens": 30, "completion_tokens": 12}})
    completion = DeepSeekClient(KEY).complete(MESSAGES)
    assert completion == Completion("{}", 30, 12)
    request = responses.calls[0].request
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(request.body)
    assert body["model"] == "deepseek-chat"
    assert body["messages"] == MESSAGES
    assert body["response_format"] == {"type": "json_object"}
    assert not body["stream"]
    assert body["max_tokens"] <= 3000


@responses.activate
def test_custom_base_url_model_and_missing_or_invalid_usage() -> None:
    responses.post(
        "https://proxy.example/v1/chat/completions",
        json=OK | {"usage": {"prompt_tokens": True, "completion_tokens": -1}},
    )
    client = DeepSeekClient(KEY, model="deepseek-reasoner", base_url="https://proxy.example/v1/")
    assert client.complete(MESSAGES) == Completion("{}")
    assert json.loads(responses.calls[0].request.body)["model"] == "deepseek-reasoner"


@pytest.mark.parametrize("status", [400, 401, 402, 403])
@responses.activate
def test_nonretryable_errors_do_not_expose_upstream_details(status: int) -> None:
    responses.post(URL, json={"error": {"message": KEY}}, status=status)
    with pytest.raises(AIError, match=str(status)) as caught:
        DeepSeekClient(KEY, sleep_fn=lambda _: pytest.fail("unexpected retry")).complete(MESSAGES)
    assert KEY not in str(caught.value)
    assert len(responses.calls) == 1


@responses.activate
def test_429_and_server_error_backoff_then_success() -> None:
    responses.post(URL, status=429, headers={"Retry-After": "3"})
    responses.post(URL, status=503)
    responses.post(URL, json=OK)
    pauses: list[float] = []
    assert DeepSeekClient(KEY, sleep_fn=pauses.append).complete(MESSAGES) == Completion("{}")
    assert pauses == [3, 2]
    assert len(responses.calls) == 3


@responses.activate
def test_exhausted_retries() -> None:
    responses.post(URL, status=500)
    pauses: list[float] = []
    with pytest.raises(AIError, match="500"):
        DeepSeekClient(KEY, sleep_fn=pauses.append).complete(MESSAGES)
    assert pauses == [1, 2]
    assert len(responses.calls) == 3


@pytest.mark.parametrize(
    "retry_after", ["60", format_datetime(datetime.now(UTC) + timedelta(days=1))]
)
@responses.activate
def test_retry_after_above_budget_does_not_retry_early(retry_after: str) -> None:
    responses.post(URL, status=429, headers={"Retry-After": retry_after})
    with pytest.raises(AIError, match="429"):
        DeepSeekClient(KEY, sleep_fn=lambda _: pytest.fail("unexpected retry")).complete(MESSAGES)
    assert len(responses.calls) == 1


@responses.activate
def test_wraps_connection_errors_and_does_not_expose_exception() -> None:
    responses.post(URL, body=requests.ConnectionError(KEY))
    with pytest.raises(AIError, match="połączyć") as caught:
        DeepSeekClient(KEY).complete(MESSAGES)
    assert KEY not in str(caught.value)


@responses.activate
def test_does_not_follow_redirects() -> None:
    responses.post(URL, status=307, headers={"Location": "https://elsewhere.example/"})
    with pytest.raises(AIError, match="307"):
        DeepSeekClient(KEY).complete(MESSAGES)
    assert len(responses.calls) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"choices": []},
        {"choices": [{"message": {"content": "   "}}]},
        {"choices": [{"message": {"content": "{}"}, "finish_reason": "length"}]},
        {"x": 1},
    ],
)
@responses.activate
def test_rejects_malformed_or_truncated_response(payload: dict) -> None:
    responses.post(URL, json=payload)
    with pytest.raises(AIError):
        DeepSeekClient(KEY).complete(MESSAGES)


@responses.activate
def test_rejects_non_json_response() -> None:
    responses.post(URL, body="<html>error</html>")
    with pytest.raises(AIError, match="odczytać"):
        DeepSeekClient(KEY).complete(MESSAGES)
