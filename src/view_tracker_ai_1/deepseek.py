"""Klient API DeepSeek (chat completions, zgodny z OpenAI) do podsumowań AI."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import requests

from view_tracker_ai_1.config import (
    DEFAULT_DEEPSEEK_BASE_URL,
    DEFAULT_DEEPSEEK_MODEL,
    redact,
)
from view_tracker_ai_1.errors import AIError

DEFAULT_TIMEOUT = 60.0
DEFAULT_MAX_TOKENS = 1200


class DeepSeekClient:
    """Minimalny klient czatu: `POST {base_url}/chat/completions`."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_DEEPSEEK_MODEL,
        base_url: str = DEFAULT_DEEPSEEK_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        session: Any = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._session = session if session is not None else requests

    @property
    def model(self) -> str:
        return self._model

    def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str:
        """Wyślij rozmowę i zwróć treść odpowiedzi modelu."""
        url = f"{self._base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [dict(message) for message in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            response = self._session.post(url, headers=headers, json=payload, timeout=self._timeout)
        except requests.RequestException as exc:
            raise AIError(f"Nie mogę połączyć się z API DeepSeek: {exc}") from exc

        if response.status_code >= 400:
            raise AIError(_error_message(response))

        try:
            data = response.json()
        except ValueError as exc:
            raise AIError("API DeepSeek zwróciło odpowiedź, której nie mogę odczytać.") from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("API DeepSeek zwróciło odpowiedź bez treści.") from exc
        text = content.strip() if isinstance(content, str) else ""
        if not text:
            raise AIError("API DeepSeek zwróciło pustą odpowiedź.")
        return text


def _error_message(response: Any) -> str:
    status = int(response.status_code)
    base = {
        401: "API DeepSeek odrzuciło klucz — sprawdź DEEPSEEK_API_KEY (HTTP 401).",
        402: "API DeepSeek: brak środków na koncie (HTTP 402).",
        429: "API DeepSeek: limit zapytań — spróbuj ponownie za chwilę (HTTP 429).",
    }.get(status, f"API DeepSeek zwróciło błąd HTTP {status}.")
    detail = _response_detail(response)
    return f"{base} {detail}".strip() if detail else base


def _response_detail(response: Any) -> str:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and error.get("message"):
            return redact(str(error["message"])[:300])
        if isinstance(error, str):
            return redact(error[:300])
    text = (getattr(response, "text", "") or "").strip()
    return redact(text[:300])
