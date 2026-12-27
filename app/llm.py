"""One small function per provider: send a prompt, get JSON text back."""

import asyncio
import json
import logging
import random

import httpx

from .config import Settings

log = logging.getLogger(__name__)

TIMEOUT = 180
# Thinking counts towards this limit too. A higher value would need streaming, because
# networks can drop a connection that stays silent for many minutes.
ANTHROPIC_MAX_TOKENS = 16_000
# Busy services often recover within seconds. 529 is how Anthropic says "overloaded".
RETRY_STATUSES = {408, 429, 500, 502, 503, 504, 529}
RETRY_DELAYS = (1, 2, 4, 8)
OVERLOADED = "the model is overloaded, try again in a few minutes or change LLM_MODEL"


class LLMError(Exception):
    """Has a message that is safe to show to the user."""


class TruncatedError(LLMError):
    """The answer hit the length limit. `text` is the part that arrived, often half a JSON."""

    def __init__(self, text: str):
        super().__init__(
            "The AI reached its length limit before it finished. "
            "Try fewer questions, fewer PDFs or another model."
        )
        self.text = text


class LLMClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.http = httpx.AsyncClient(transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    async def json(self, system: str, user: str, timeout: float = TIMEOUT) -> dict:
        call = getattr(self, f"_{self.settings.provider}")
        try:
            text, truncated = await call(system, user, httpx.Timeout(timeout, connect=15))
        except httpx.HTTPStatusError as error:
            # The response body can repeat parts of the request, so only the status is shown.
            status = error.response.status_code
            hint = {401: "check LLM_API_KEY", 403: "check LLM_API_KEY", 404: "check LLM_MODEL",
                    429: "rate limit or no credit left",
                    503: OVERLOADED, 529: OVERLOADED}.get(status, "try again")
            raise LLMError(f"The AI service answered with error {status} ({hint}).") from error
        except httpx.ReadTimeout as error:
            raise LLMError("The AI service took too long to answer. Try fewer questions.") from error
        except httpx.HTTPError as error:
            raise LLMError("The AI service could not be reached.") from error
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise LLMError("The AI service sent an unexpected answer.") from error
        try:
            return parse_json(text)
        except LLMError as error:
            if truncated:
                raise TruncatedError(text) from error
            raise

    async def _post(self, url: str, headers: dict, body: dict, timeout: httpx.Timeout) -> dict:
        for delay in (*RETRY_DELAYS, None):
            response = await self.http.post(url, headers=headers, json=body, timeout=timeout)
            if delay is None or response.status_code not in RETRY_STATUSES:
                break
            log.warning("The AI service answered with error %d, trying again", response.status_code)
            # The random part keeps players who answered together from retrying together.
            await asyncio.sleep(delay * random.uniform(1, 1.5))
        response.raise_for_status()
        return response.json()

    async def _openai(self, system: str, user: str, timeout: httpx.Timeout) -> tuple[str, bool]:
        data = await self._post(
            "https://api.openai.com/v1/chat/completions",
            {"Authorization": f"Bearer {self.settings.api_key}"},
            {
                "model": self.settings.model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout,
        )
        choice = data["choices"][0]
        # The content is empty if the model spent the whole limit on reasoning.
        return choice["message"].get("content") or "", choice.get("finish_reason") == "length"

    async def _anthropic(self, system: str, user: str, timeout: httpx.Timeout) -> tuple[str, bool]:
        data = await self._post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.settings.api_key, "anthropic-version": "2023-06-01"},
            {
                "model": self.settings.model,
                "max_tokens": ANTHROPIC_MAX_TOKENS,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            timeout,
        )
        text = "".join(part["text"] for part in data["content"] if part["type"] == "text")
        return text, data.get("stop_reason") in ("max_tokens", "model_context_window_exceeded")

    async def _gemini(self, system: str, user: str, timeout: httpx.Timeout) -> tuple[str, bool]:
        data = await self._post(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.model}:generateContent",
            {"x-goog-api-key": self.settings.api_key},
            {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout,
        )
        candidate = data["candidates"][0]
        truncated = candidate.get("finishReason") == "MAX_TOKENS"
        # A cut-off answer can come without any parts. In every other case they must be there.
        parts = candidate.get("content", {}).get("parts", []) if truncated else candidate["content"]["parts"]
        return "".join(p.get("text", "") for p in parts), truncated


def parse_json(text: str) -> dict:
    # Some models wrap JSON in a Markdown fence or add a sentence around it.
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError as error:
        raise LLMError("The AI service did not return valid JSON.") from error
    if not isinstance(data, dict):
        raise LLMError("The AI service did not return a JSON object.")
    return data


def complete_items(text: str, key: str) -> list:
    """The finished entries of the list `key` in a JSON text that stops in the middle."""
    start = text.find("[", text.find(f'"{key}"')) if f'"{key}"' in text else -1
    if start < 0:
        return []
    items, position, decoder = [], start + 1, json.JSONDecoder()
    while True:
        while position < len(text) and text[position] in " \t\r\n,":
            position += 1
        try:
            item, position = decoder.raw_decode(text, position)
        except ValueError:  # the entry that was cut off, or the end of the list
            return items
        items.append(item)
