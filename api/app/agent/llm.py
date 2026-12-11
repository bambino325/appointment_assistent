"""LLM klijent za bilo koji OpenAI-kompatibilan API (lokalno Ollama), bez SDK-a provajdera."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import Settings, get_settings

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_THINK_OPEN = "<think>"

# Prima novi deo odgovora čim stigne od modela.
TextCallback = Callable[[str], None]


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
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: TextCallback | None = None,
    ) -> LLMReply: ...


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

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: TextCallback | None = None,
    ) -> LLMReply:
        """Sa `on_text` odgovor se strimuje; vraćeni `LLMReply` je isti u oba slučaja."""
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": on_text is not None,
        }
        if tools:
            body["tools"] = tools
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            if on_text is None:
                response = await self._http.post(self.url, json=body, headers=headers)
                response.raise_for_status()
                message = response.json()["choices"][0]["message"]
            else:
                message = await self._stream(body, headers, on_text)
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"LLM poziv nije uspeo: {exc!r}") from exc
        return parse_message(message)

    async def _stream(
        self, body: dict[str, Any], headers: dict[str, str], on_text: TextCallback
    ) -> dict[str, Any]:
        """Čita SSE delove i sklapa ih u poruku istog oblika kao bez strimovanja."""
        content = sent = ""
        calls: list[dict[str, Any]] = []
        by_index: dict[int, dict[str, Any]] = {}
        finished = False
        async with self._http.stream("POST", self.url, json=body, headers=headers) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line.removeprefix("data:").strip()
                if data == "[DONE]":
                    finished = True
                    break
                chunk = json.loads(data)
                if "error" in chunk:
                    raise LLMError(f"LLM poziv nije uspeo: {chunk['error']}")
                if not chunk.get("choices"):  # npr. završni deo samo sa statistikom
                    continue
                choice = chunk["choices"][0]
                finished = finished or bool(choice.get("finish_reason"))
                delta = choice.get("delta") or {}
                for part in delta.get("tool_calls") or []:
                    _merge_tool_call(calls, by_index, part)
                if delta.get("content"):
                    content += delta["content"]
                    visible = _visible(content)
                    if len(visible) > len(sent):
                        on_text(visible[len(sent) :])
                        sent = visible
        if not finished:
            raise LLMError("LLM je prekinuo odgovor pre kraja")
        return {"content": content, "tool_calls": calls}

    async def aclose(self) -> None:
        await self._http.aclose()


def _visible(raw: str) -> str:
    """Deo dosad primljenog teksta koji sme da se prikaže (bez <think> blokova)."""
    text = _THINK_RE.sub("", raw).split(_THINK_OPEN, 1)[0]
    # Kraj teksta koji tek možda postaje "<think>" čeka sledeći deo.
    for size in range(len(_THINK_OPEN) - 1, 0, -1):
        if text.endswith(_THINK_OPEN[:size]):
            text = text[:-size]
            break
    return text.lstrip()


def _merge_tool_call(
    calls: list[dict[str, Any]], by_index: dict[int, dict[str, Any]], part: dict[str, Any]
) -> None:
    """Poziv alata stiže ceo ili u delovima; neki serveri svim pozivima daju isti `index`."""
    index = part.get("index", len(calls))
    call = by_index.get(index)
    if call is None or (part.get("id") and call["id"] and part["id"] != call["id"]):
        call = {"id": "", "function": {"name": "", "arguments": ""}}
        by_index[index] = call
        calls.append(call)
    call["id"] = part.get("id") or call["id"]
    function = part.get("function") or {}
    call["function"]["name"] = function.get("name") or call["function"]["name"]
    arguments = function.get("arguments") or ""
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments, ensure_ascii=False)
    call["function"]["arguments"] += arguments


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
