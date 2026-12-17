"""Klient DeepSeek do raportów JSON i rozmów z opcjonalnym strumieniem SSE."""

from __future__ import annotations

import json
from codecs import BOM_UTF8
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import sleep
from typing import Any

import requests

from view_tracker_ai_1.config import DEFAULT_DEEPSEEK_BASE_URL, DEFAULT_DEEPSEEK_MODEL
from view_tracker_ai_1.errors import AIError

MAX_ATTEMPTS = 3
MAX_RETRY_DELAY = 10.0
DEFAULT_MAX_TOKENS = 3000
MAX_RESPONSE_CHARS = 32_000
MAX_SSE_EVENT_BYTES = 1_048_576

_INVALID_STREAM = "API DeepSeek zwróciło nieprawidłowy strumień odpowiedzi."
_INCOMPLETE_STREAM = "API DeepSeek przerwało generowanie odpowiedzi."
_EMPTY_RESPONSE = "API DeepSeek zwróciło pustą odpowiedź."


@dataclass(frozen=True, slots=True)
class Completion:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class DeepSeekClient:
    """Klient `POST {base_url}/chat/completions`; domyślnie zwraca raport JSON."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_DEEPSEEK_MODEL,
        base_url: str = DEFAULT_DEEPSEEK_BASE_URL,
        timeout: float = 60.0,
        session: Any = None,
        sleep_fn: Callable[[float], None] = sleep,
    ) -> None:
        self._api_key = api_key
        self._model = model
        base_url = base_url.rstrip("/")
        self._url = f"{base_url}/chat/completions"
        self._official_endpoint = base_url in (
            DEFAULT_DEEPSEEK_BASE_URL,
            f"{DEFAULT_DEEPSEEK_BASE_URL}/v1",
        )
        self._timeout = timeout
        self._session = session if session is not None else requests
        self._sleep = sleep_fn

    def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        on_delta: Callable[[str], None] | None = None,
        json_mode: bool = True,
    ) -> Completion:
        """Przekazuje fragmenty do `on_delta`; wynik zwraca dopiero po zakończeniu SSE."""
        streaming = on_delta is not None
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "text/event-stream" if streaming else "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {key: value for key, value in message.items() if key != "reasoning_content"}
                for message in messages
            ],
            "max_tokens": DEFAULT_MAX_TOKENS,
            "stream": streaming,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self._model.casefold() != "deepseek-reasoner":
            payload["temperature"] = 0
        if streaming and self._official_endpoint:
            # Pośrednik może nie obsługiwać tej opcji; odczytujemy zużycie, jeśli je przekaże.
            payload["stream_options"] = {"include_usage": True}

        for attempt in range(MAX_ATTEMPTS):
            try:
                response = self._session.post(
                    self._url,
                    headers=headers,
                    json=payload,
                    timeout=(5, self._timeout),
                    allow_redirects=False,
                    stream=streaming,
                )
            except requests.RequestException:
                # Nie powtarzamy niepewnego, potencjalnie rozliczonego żądania.
                raise AIError("Nie udało się połączyć z API DeepSeek.") from None
            try:
                status = response.status_code
                if 200 <= status < 300:
                    if on_delta is not None:
                        return _stream_completion(response, on_delta)
                    return _completion(response)
                if (status != 429 and not 500 <= status < 600) or attempt == MAX_ATTEMPTS - 1:
                    raise AIError(_error_message(status))
                delay = _retry_delay(response.headers.get("Retry-After"), attempt)
                if delay > MAX_RETRY_DELAY:
                    raise AIError(_error_message(status))
            finally:
                response.close()
            self._sleep(delay)
        raise AssertionError("unreachable")


def _retry_delay(header: str | None, attempt: int) -> float:
    backoff = 2.0**attempt
    if header:
        try:
            if header.isdecimal():
                return max(backoff, float(header))
            retry_at = parsedate_to_datetime(header)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            return max(backoff, (retry_at - datetime.now(UTC)).total_seconds())
        except (ValueError, OverflowError):
            pass
    return backoff


def _completion(response: requests.Response) -> Completion:
    try:
        data = response.json()
    except ValueError:
        raise AIError("API DeepSeek zwróciło odpowiedź, której nie mogę odczytać.") from None
    try:
        choice = data["choices"][0]
        if choice.get("finish_reason") not in (None, "stop"):
            raise AIError("API DeepSeek przerwało generowanie raportu.")
        content = choice["message"]["content"]
    except (AttributeError, KeyError, IndexError, TypeError):
        raise AIError("API DeepSeek zwróciło odpowiedź bez treści.") from None
    if not isinstance(content, str) or not content.strip():
        raise AIError(_EMPTY_RESPONSE)
    usage = data.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    return Completion(
        content.strip(),
        _tokens(usage.get("prompt_tokens")),
        _tokens(usage.get("completion_tokens")),
    )


def _stream_completion(response: requests.Response, on_delta: Callable[[str], None]) -> Completion:
    parts: list[str] = []
    chars_received = 0
    usage: dict[str, int] = {}
    stopped = False
    for event in _sse_events(response):
        if event.strip() == b"[DONE]":
            if not stopped:
                raise AIError(_INCOMPLETE_STREAM)
            content = "".join(parts).strip()
            if not content:
                raise AIError(_EMPTY_RESPONSE)
            return Completion(content, usage.get("prompt_tokens"), usage.get("completion_tokens"))

        try:
            data = json.loads(event.decode("utf-8"))
        except (ValueError, RecursionError):
            raise AIError(_INVALID_STREAM) from None
        if not isinstance(data, dict) or "error" in data:
            raise AIError(_INVALID_STREAM)
        reported_usage = data.get("usage")
        if isinstance(reported_usage, dict):
            for key in ("prompt_tokens", "completion_tokens"):
                if (tokens := _tokens(reported_usage.get(key))) is not None:
                    usage[key] = tokens

        choices = data.get("choices", [] if isinstance(reported_usage, dict) else None)
        if not isinstance(choices, list) or len(choices) > 1:
            raise AIError(_INVALID_STREAM)
        if not choices:
            continue  # Osobna ramka statystyk nie zawiera odpowiedzi.
        choice = choices[0]
        if stopped or not isinstance(choice, dict):
            raise AIError(_INVALID_STREAM)
        reason = choice.get("finish_reason")
        if reason not in (None, "stop"):
            raise AIError(_INCOMPLETE_STREAM)
        delta = choice.get("delta")
        if delta is not None and not isinstance(delta, dict):
            raise AIError(_INVALID_STREAM)
        # Fragmenty `reasoning_content` nie są częścią odpowiedzi i nie trafiają do callbacka.
        content = delta.get("content") if delta is not None else None
        if content is not None and not isinstance(content, str):
            raise AIError(_INVALID_STREAM)
        if content:
            chars_received += len(content)
            if chars_received > MAX_RESPONSE_CHARS:
                raise AIError("Odpowiedź API DeepSeek przekroczyła limit długości.")
            parts.append(content)
            on_delta(content)
        stopped = reason == "stop"
    raise AIError(_INCOMPLETE_STREAM)


def _sse_events(response: requests.Response) -> Iterator[bytes]:
    data: list[bytes] = []
    size = 0
    for index, line in enumerate(_sse_lines(response)):
        if index == 0:
            line = line.removeprefix(BOM_UTF8)
        if not line:
            if data:
                yield b"\n".join(data)
                data.clear()
                size = 0
            continue
        field, _, value = line.partition(b":")
        if field == b"data":
            value = value.removeprefix(b" ")
            size += len(value) + 1
            if size > MAX_SSE_EVENT_BYTES:
                raise AIError(_INVALID_STREAM)
            data.append(value)
        # Komentarze (keep-alive) i inne pola SSE nie zawierają fragmentów odpowiedzi.


def _sse_lines(response: requests.Response) -> Iterator[bytes]:
    pending = bytearray()
    after_cr = False
    try:
        for chunk in response.iter_content(chunk_size=256):
            if not chunk:
                continue
            # CRLF może zostać przecięte na granicy dwóch porcji HTTP.
            if after_cr:
                chunk = chunk.removeprefix(b"\n")
            after_cr = chunk.endswith(b"\r")
            lines = chunk.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
            pending.extend(lines[0])
            if len(pending) > MAX_SSE_EVENT_BYTES:
                raise AIError(_INVALID_STREAM)
            if len(lines) > 1:
                yield bytes(pending)
                yield from lines[1:-1]
                pending = bytearray(lines[-1])
    except requests.RequestException:
        raise AIError(_INCOMPLETE_STREAM) from None
    # Niezamknięte linią odstępu zdarzenie nie jest pełną ramką SSE.


def _tokens(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 10_000_000 else None


def _error_message(status: int) -> str:
    # Odpowiedź HTTP może zawierać dane wejściowe lub sekret. Nie pokazujemy jej treści.
    return {
        401: "API DeepSeek odrzuciło klucz — sprawdź DEEPSEEK_API_KEY (HTTP 401).",
        402: "API DeepSeek: brak środków na koncie (HTTP 402).",
        429: "API DeepSeek: limit zapytań — spróbuj ponownie za chwilę (HTTP 429).",
    }.get(status, f"API DeepSeek zwróciło błąd HTTP {status}.")
