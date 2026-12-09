"""LLM klijent za bilo koji OpenAI-kompatibilan API (lokalno Ollama), bez SDK-a provajdera."""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import Settings, get_settings

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


class LLMError(Exception):
    """LLM nije dostupan ili je vratio neupotrebljiv odgovor."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON kao tekst, tačno kako ga je model napisao


@dataclass
class LLMReply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient(Protocol):
    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply: ...


class OpenAICompatClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        temperature: float = 0.2,
        reasoning_effort: str = "",
        timeout: float = 180.0,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self._http = http or httpx.AsyncClient(timeout=timeout)

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "OpenAICompatClient":
        s = settings or get_settings()
        return cls(
            s.llm_base_url,
            s.llm_model,
            s.llm_api_key,
            s.llm_temperature,
            s.llm_reasoning_effort,
            s.llm_timeout_seconds,
        )

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMReply:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            response = await self._http.post(self.url, json=body, headers=headers)
            response.raise_for_status()
            message = response.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"LLM poziv nije uspeo: {exc!r}") from exc
        return parse_message(message)

    async def aclose(self) -> None:
        await self._http.aclose()


def parse_message(message: dict[str, Any]) -> LLMReply:
    content = _THINK_RE.sub("", message.get("content") or "").strip()
    calls = []
    for i, raw in enumerate(message.get("tool_calls") or []):
        function = raw.get("function") or {}
        arguments = function.get("arguments", "")
        if not isinstance(arguments, str):  # neki serveri vraćaju objekat umesto teksta
            arguments = json.dumps(arguments, ensure_ascii=False)
        calls.append(ToolCall(raw.get("id") or f"call_{i}", function.get("name", ""), arguments))
    return LLMReply(content, calls)
