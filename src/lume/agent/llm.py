"""Backends de LLM.

- build_backend(): escolhe o conector pelo .env (LLM_PROVIDER).
- OpenAICompatBackend (llm_openai.py): padrão OpenAI, usado com a Cerebras (padrão do projeto) ou a OpenAI.
- AnthropicBackend: Claude via SDK oficial (beta Messages, para fallback em recusa), streaming.
- ScriptedBackend: respostas roteirizadas para testes determinísticos — inclusive um "modelo adversário"
  que tenta burlar regras. Prova que os guardrails funcionam independentemente do modelo.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from lume.config import KEY_ENV, Settings, get_settings


class MissingLLMKey(RuntimeError):
    pass


def build_backend(settings: Settings | None = None) -> LLMBackend:
    """Conector do provedor configurado. Falta de chave é erro explícito (nunca cai em outro provedor)."""
    s = settings or get_settings()
    if s.llm_api_key is None:
        raise MissingLLMKey(f"{KEY_ENV[s.llm_provider]} não configurada no .env (LLM_PROVIDER={s.llm_provider})")
    if s.llm_provider == "anthropic":
        return AnthropicBackend(s)
    from lume.agent.llm_openai import OpenAICompatBackend

    return OpenAICompatBackend(s)


@dataclass
class LLMTurn:
    """Resultado final de uma chamada do especialista."""

    content: list[dict[str, Any]]  # blocos (text, tool_use, thinking...) já como dicts
    stop_reason: str
    model: str
    usage: dict[str, Any] = field(default_factory=dict)


class LLMStream(Protocol):
    def __aiter__(self) -> AsyncIterator[str]: ...  # deltas de texto
    async def final(self) -> LLMTurn: ...


class LLMBackend(Protocol):
    name: str

    async def route(self, system: str, user: str, schema: dict) -> tuple[dict, dict]: ...
    def stream(
        self, system: str, messages: list[dict], tools: list[dict], force_tool: str | None = None
    ) -> LLMStream: ...  # force_tool: a aplicação exige esta ferramenta na resposta (tool_choice)


# ------------------------------------------------------------------------------------------------
class _AnthropicStream:
    def __init__(
        self, backend: AnthropicBackend, system: str, messages: list[dict], tools: list[dict], force_tool: str | None
    ) -> None:
        self.b, self.system, self.messages, self.tools = backend, system, messages, tools
        self.force_tool = force_tool
        self._final: LLMTurn | None = None

    async def __aiter__(self) -> AsyncIterator[str]:
        s = self.b.settings
        async with self.b.client.beta.messages.stream(
            model=s.llm_specialist_model,
            max_tokens=2048,
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            tools=self.tools,
            messages=self.messages,
            **({"tool_choice": {"type": "tool", "name": self.force_tool}} if self.force_tool else {}),
            output_config={"effort": s.llm_effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            async for event in stream:
                if event.type == "text":
                    yield event.text
            msg = await stream.get_final_message()
        self._final = LLMTurn(
            content=[b.model_dump(mode="json", exclude_none=True) for b in msg.content],
            stop_reason=str(msg.stop_reason),
            model=msg.model,
            usage=msg.usage.model_dump(mode="json", exclude_none=True) if msg.usage else {},
        )

    async def final(self) -> LLMTurn:
        assert self._final is not None, "consuma o stream antes de pedir o final"
        return self._final


class AnthropicBackend:
    name = "anthropic"

    def __init__(self, settings: Settings | None = None) -> None:
        from anthropic import AsyncAnthropic

        self.settings = settings or get_settings()
        key = self.settings.anthropic_api_key
        self.client = AsyncAnthropic(
            api_key=key.get_secret_value() if key else None,
            timeout=self.settings.llm_timeout_s,
            max_retries=1,
        )

    async def route(self, system: str, user: str, schema: dict) -> tuple[dict, dict]:
        msg = await self.client.beta.messages.create(
            model=self.settings.llm_router_model,
            max_tokens=1024,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if msg.stop_reason == "refusal":
            raise RuntimeError("roteador recusou")
        text = next(b.text for b in msg.content if b.type == "text")
        return json.loads(text), {"model": msg.model, "usage": msg.usage.model_dump(mode="json", exclude_none=True)}

    def stream(self, system: str, messages: list[dict], tools: list[dict], force_tool: str | None = None) -> LLMStream:
        return _AnthropicStream(self, system, messages, tools, force_tool)


# ------------------------------------------------------------------------------------------------
Script = Callable[[str, list[dict]], dict]


class _ScriptedStream:
    def __init__(self, turn: dict) -> None:
        self.turn = turn

    async def __aiter__(self) -> AsyncIterator[str]:
        for block in self.turn["content"]:
            if block["type"] == "text":
                for piece in block["text"].split(" "):
                    yield piece + " "

    async def final(self) -> LLMTurn:
        content = self.turn["content"]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return LLMTurn(content=content, stop_reason=stop, model="scripted")


class ScriptedBackend:
    """`router(fala, estado) -> dict` e `specialist(system, messages) -> {'content': [...]}`."""

    name = "scripted"

    def __init__(self, router: Callable[[str], dict], specialist: Script) -> None:
        self._router = router
        self._specialist = specialist
        self.forced_tools: list[str | None] = []

    async def route(self, system: str, user: str, schema: dict) -> tuple[dict, dict]:
        return self._router(user), {"model": "scripted"}

    def stream(self, system: str, messages: list[dict], tools: list[dict], force_tool: str | None = None) -> LLMStream:
        self.forced_tools.append(force_tool)  # os testes conferem quando a aplicação exigiu uma ferramenta
        return _ScriptedStream(self._specialist(system, messages))
