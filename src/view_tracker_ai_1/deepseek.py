"""Klient DeepSeek do raportów JSON z ograniczoną liczbą ponowień."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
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


@dataclass(frozen=True, slots=True)
class Completion:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class DeepSeekClient:
    """Minimalny klient `POST {base_url}/chat/completions` (tryb JSON object)."""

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
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._timeout = timeout
        self._session = session if session is not None else requests
        self._sleep = sleep_fn

    def complete(self, messages: Sequence[Mapping[str, str]]) -> Completion:
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        payload = {
            "model": self._model,
            "messages": [dict(message) for message in messages],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
            "max_tokens": DEFAULT_MAX_TOKENS,
            "stream": False,
        }
        for attempt in range(MAX_ATTEMPTS):
            try:
                response = self._session.post(
                    self._url,
                    headers=headers,
                    json=payload,
                    timeout=(5, self._timeout),
                    allow_redirects=False,
                )
            except requests.RequestException:
                # Nie powtarzamy niepewnego, potencjalnie rozliczonego żądania.
                raise AIError("Nie udało się połączyć z API DeepSeek.") from None
            status = response.status_code
            if 200 <= status < 300:
                return _completion(response)
            if (status != 429 and not 500 <= status < 600) or attempt == MAX_ATTEMPTS - 1:
                raise AIError(_error_message(status))
            delay = _retry_delay(response.headers.get("Retry-After"), attempt)
            if delay > MAX_RETRY_DELAY:
                raise AIError(_error_message(status))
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
        raise AIError("API DeepSeek zwróciło pustą odpowiedź.")
    usage = data.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    return Completion(
        content.strip(),
        _tokens(usage.get("prompt_tokens")),
        _tokens(usage.get("completion_tokens")),
    )


def _tokens(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 10_000_000 else None


def _error_message(status: int) -> str:
    # Odpowiedź HTTP może zawierać dane wejściowe lub sekret. Nie pokazujemy jej treści.
    return {
        401: "API DeepSeek odrzuciło klucz — sprawdź DEEPSEEK_API_KEY (HTTP 401).",
        402: "API DeepSeek: brak środków na koncie (HTTP 402).",
        429: "API DeepSeek: limit zapytań — spróbuj ponownie za chwilę (HTTP 429).",
    }.get(status, f"API DeepSeek zwróciło błąd HTTP {status}.")
