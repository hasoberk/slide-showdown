"""One small function per provider: send a prompt, get JSON text back."""

import json

import httpx

from .config import Settings

TIMEOUT = httpx.Timeout(180, connect=15)


class LLMError(Exception):
    """Has a message that is safe to show to the user."""


class LLMClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    async def json(self, system: str, user: str) -> dict:
        call = getattr(self, f"_{self.settings.provider}")
        try:
            text = await call(system, user)
        except httpx.HTTPStatusError as error:
            # The response body can repeat parts of the request, so only the status is shown.
            status = error.response.status_code
            hint = {401: "check LLM_API_KEY", 403: "check LLM_API_KEY", 404: "check LLM_MODEL",
                    429: "rate limit or no credit left"}.get(status, "try again")
            raise LLMError(f"The AI service answered with error {status} ({hint}).") from error
        except httpx.HTTPError as error:
            raise LLMError("The AI service could not be reached.") from error
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise LLMError("The AI service sent an unexpected answer.") from error
        return parse_json(text)

    async def _post(self, url: str, headers: dict, body: dict) -> dict:
        response = await self.http.post(url, headers=headers, json=body)
        response.raise_for_status()
        return response.json()

    async def _openai(self, system: str, user: str) -> str:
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
        )
        return data["choices"][0]["message"]["content"]

    async def _anthropic(self, system: str, user: str) -> str:
        data = await self._post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.settings.api_key, "anthropic-version": "2023-06-01"},
            {
                "model": self.settings.model,
                "max_tokens": 16000,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
        )
        return "".join(part["text"] for part in data["content"] if part["type"] == "text")

    async def _gemini(self, system: str, user: str) -> str:
        data = await self._post(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.model}:generateContent",
            {"x-goog-api-key": self.settings.api_key},
            {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
        )
        return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])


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
