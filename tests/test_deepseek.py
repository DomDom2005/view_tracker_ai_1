"""Testy offline klienta DeepSeek: JSON, strumień SSE i ponowienia."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import Mock

import pytest
import requests
import responses

from view_tracker_ai_1.deepseek import MAX_RESPONSE_CHARS, Completion, DeepSeekClient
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
    assert request.headers["Accept"] == "application/json"
    body = json.loads(request.body)
    assert body["model"] == "deepseek-chat"
    assert body["messages"] == MESSAGES
    assert body["response_format"] == {"type": "json_object"}
    assert not body["stream"]
    assert "stream_options" not in body
    assert body["temperature"] == 0
    assert body["max_tokens"] <= 3000


@responses.activate
def test_custom_base_url_model_and_missing_or_invalid_usage() -> None:
    responses.post(
        "https://proxy.example/v1/chat/completions",
        json=OK | {"usage": {"prompt_tokens": True, "completion_tokens": -1}},
    )
    client = DeepSeekClient(KEY, model="deepseek-reasoner", base_url="https://proxy.example/v1/")
    assert client.complete(MESSAGES) == Completion("{}")
    body = json.loads(responses.calls[0].request.body)
    assert body["model"] == "deepseek-reasoner"
    assert "temperature" not in body


@responses.activate
def test_plain_text_without_streaming() -> None:
    responses.post(URL, json={"choices": [{"message": {"content": " Odpowiedź "}}]})
    assert DeepSeekClient(KEY).complete(MESSAGES, json_mode=False) == Completion("Odpowiedź")
    body = json.loads(responses.calls[0].request.body)
    assert "response_format" not in body
    assert body["stream"] is False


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


def _event(data: dict) -> bytes:
    return b"data: " + json.dumps(data, ensure_ascii=False).encode() + b"\n\n"


def _chunk(content: str | None, reason: str | None = None) -> bytes:
    return _event({"choices": [{"delta": {"content": content}, "finish_reason": reason}]})


def _mock_response(*chunks: bytes, status: int = 200) -> Mock:
    response = Mock(spec=requests.Response)
    response.status_code = status
    response.headers = {}
    response.iter_content.return_value = iter(chunks)
    return response


_DONE = b"data: [DONE]\n\n"


def test_stream_emits_content_before_reading_following_chunks() -> None:
    deltas: list[str] = []
    role_and_reasoning = _event(
        {"choices": [{"delta": {"role": "assistant", "reasoning_content": KEY, "content": None}}]}
    )
    usage = _event({"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 12}})

    def chunks():
        yield b"\xef\xbb\xbf: keep-alive\r"
        yield b"\n\r\n" + role_and_reasoning
        # Wielowierszowe zdarzenie, podzielone CRLF oraz znak UTF-8 na granicy porcji HTTP.
        yield b'data: {"choices": [\r'
        yield b'\ndata: {"delta": {"content": "\xc5'
        yield b'\xbb\xc3\xb3\xc5\x82ty"}}]}\r\n\r\n'
        assert deltas == ["Żółty"]
        yield _chunk(" ") + _chunk("tekst")
        assert deltas == ["Żółty", " ", "tekst"]
        yield _chunk(None, "stop") + usage + _DONE
        pytest.fail("stream read after [DONE]")

    response = _mock_response()
    response.iter_content.return_value = chunks()
    session = Mock(spec=requests.Session)
    session.post.return_value = response
    result = DeepSeekClient(KEY, session=session).complete(
        MESSAGES, on_delta=deltas.append, json_mode=False
    )
    assert result == Completion("Żółty tekst", 30, 12)
    request = session.post.call_args.kwargs
    assert request["stream"] is True
    assert request["allow_redirects"] is False
    assert request["headers"]["Accept"] == "text/event-stream"
    assert request["json"] == {
        "model": "deepseek-chat",
        "messages": MESSAGES,
        "temperature": 0,
        "max_tokens": 3000,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    response.close.assert_called_once_with()


@pytest.mark.parametrize("model", ["deepseek-reasoner", "custom-chat-model"])
@responses.activate
def test_stream_can_request_json_from_custom_endpoint(model: str) -> None:
    proxy = "https://proxy.example/v1"
    sse = _chunk(" {} ", "stop") + _DONE
    responses.post(f"{proxy}/chat/completions", body=sse, content_type="text/event-stream")
    deltas: list[str] = []
    messages = [*MESSAGES, {"role": "assistant", "content": "OK", "reasoning_content": KEY}]
    result = DeepSeekClient(KEY, model=model, base_url=proxy).complete(
        messages, on_delta=deltas.append
    )
    assert result == Completion("{}")
    assert deltas == [" {} "]
    body = json.loads(responses.calls[0].request.body)
    assert body["response_format"] == {"type": "json_object"}
    assert "stream_options" not in body
    assert body["model"] == model
    assert body["messages"][-1] == {"role": "assistant", "content": "OK"}
    if model == "deepseek-reasoner":
        assert "temperature" not in body
    else:
        assert body["temperature"] == 0


def test_stream_retries_http_errors_before_reading_any_body() -> None:
    throttled = _mock_response(status=429)
    throttled.headers["Retry-After"] = "4"
    unavailable = _mock_response(status=503)
    success = _mock_response(_chunk("OK", "stop"), _DONE)
    session = Mock(spec=requests.Session)
    session.post.side_effect = [throttled, unavailable, success]
    pauses: list[float] = []

    def pause(seconds: float) -> None:
        previous = (throttled, unavailable)[len(pauses)]
        previous.close.assert_called_once_with()
        previous.iter_content.assert_not_called()
        pauses.append(seconds)

    deltas: list[str] = []
    client = DeepSeekClient(KEY, session=session, sleep_fn=pause)
    assert client.complete(MESSAGES, on_delta=deltas.append) == Completion("OK")
    assert deltas == ["OK"]
    assert pauses == [4, 2]
    assert session.post.call_count == 3
    success.close.assert_called_once_with()


@pytest.mark.parametrize(
    "remainder",
    [
        b"",  # Nagły koniec po treści.
        _DONE,  # Brak stop.
        _chunk(None, "stop"),  # Brak [DONE].
        _chunk(None, "stop") + _DONE.rstrip(),  # Niedomknięta ramka [DONE].
        _chunk(None, "length") + _DONE,
        _chunk(None, "content_filter") + _DONE,
        f"data: {KEY}\n\n".encode(),
        _event({"error": {"message": KEY}}),
        _event({"choices": [{"delta": {"content": {"secret": KEY}}}]}),
        _event({"choices": KEY}),
        _chunk(None, "stop") + _chunk(KEY) + _DONE,
    ],
)
def test_stream_rejects_incomplete_or_invalid_response_without_retry(remainder: bytes) -> None:
    response = _mock_response(_chunk("partial"), remainder)
    session = Mock(spec=requests.Session)
    session.post.return_value = response
    deltas: list[str] = []
    client = DeepSeekClient(
        KEY, session=session, sleep_fn=lambda _: pytest.fail("unexpected retry")
    )
    with pytest.raises(AIError) as caught:
        client.complete(MESSAGES, on_delta=deltas.append)
    assert KEY not in str(caught.value)
    assert deltas == ["partial"]
    session.post.assert_called_once()
    response.close.assert_called_once_with()


def test_stream_stops_at_aggregate_content_limit_and_closes_response() -> None:
    first = "ą" * (MAX_RESPONSE_CHARS // 2)
    second = "b" * (MAX_RESPONSE_CHARS - len(first))

    def chunks():
        yield _chunk(first)
        yield _chunk(second)
        yield _chunk("x")
        pytest.fail("stream read after exceeding aggregate content limit")

    response = _mock_response()
    response.iter_content.return_value = chunks()
    session = Mock(spec=requests.Session)
    session.post.return_value = response
    deltas: list[str] = []
    with pytest.raises(AIError, match="limit długości"):
        DeepSeekClient(KEY, session=session).complete(MESSAGES, on_delta=deltas.append)
    assert deltas == [first, second]
    session.post.assert_called_once()
    response.close.assert_called_once_with()


def test_stream_transport_failure_after_delta_is_redacted_and_not_retried() -> None:
    def interrupted():
        yield _chunk("partial")
        raise requests.exceptions.ChunkedEncodingError(KEY)

    response = _mock_response()
    response.iter_content.return_value = interrupted()
    session = Mock(spec=requests.Session)
    session.post.return_value = response
    deltas: list[str] = []
    client = DeepSeekClient(
        KEY, session=session, sleep_fn=lambda _: pytest.fail("unexpected retry")
    )
    with pytest.raises(AIError, match="przerwało") as caught:
        client.complete(MESSAGES, on_delta=deltas.append)
    assert KEY not in str(caught.value)
    assert caught.value.__suppress_context__
    assert deltas == ["partial"]
    session.post.assert_called_once()
    response.close.assert_called_once_with()


@responses.activate
def test_stream_without_visible_content_is_rejected() -> None:
    sse = _event({"choices": [{"delta": {"reasoning_content": KEY}}]})
    responses.post(URL, body=sse + _chunk(None, "stop") + _DONE, content_type="text/event-stream")
    with pytest.raises(AIError, match="pustą"):
        DeepSeekClient(KEY).complete(MESSAGES, on_delta=lambda _: pytest.fail("reasoning surfaced"))
