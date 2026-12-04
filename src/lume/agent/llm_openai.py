"""Conector de LLM no padrão OpenAI (Chat Completions): Cerebras (padrão do projeto) ou OpenAI.

O orquestrador guarda o histórico em blocos (text, tool_use, tool_result, thinking). Este módulo só traduz:
  ida   : histórico em blocos  -> mensagens system/user/assistant/tool + tools "function" (strict)
  volta : deltas do streaming   -> texto (para a fala) + tool_use + thinking (raciocínio, só dentro do turno)

Nada de regra de negócio aqui: autorização, confirmação, validação de argumentos e guarda de saída continuam
no orquestrador, valendo para qualquer modelo.

Cerebras (inference-docs.cerebras.ai): base https://api.cerebras.ai/v1; `reasoning_effort` é parâmetro padrão;
`reasoning_format="parsed"` (via extra_body) devolve o raciocínio no campo `reasoning`, separado do texto, o que
garante que raciocínio nunca chega ao TTS.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from lume.agent.llm import LLMStream, LLMTurn
from lume.config import Settings, get_settings

SPECIALIST_MAX_TOKENS = 2048  # inclui tokens de raciocínio
ROUTER_MAX_TOKENS = 1024
EXTRA_BODY = {"reasoning_format": "parsed"}  # raciocínio separado do texto (nunca vai para a fala)


# ============================================================ conversão (funções puras, testadas offline)
def to_openai_tools(tools: list[dict]) -> list[dict]:
    """Definição de ferramenta (formato do projeto) -> "function" do padrão OpenAI, mantendo strict."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
                "strict": bool(t.get("strict", False)),
            },
        }
        for t in tools
    ]


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    """Histórico em blocos -> mensagens do Chat Completions.

    - assistant: blocos text viram `content`; tool_use viram `tool_calls`; thinking vira `reasoning`
      (só existe dentro do turno: o orquestrador apaga o raciocínio ao fechar cada turno).
    - user com tool_result: cada resultado vira uma mensagem role=tool, logo após o assistant que pediu.
    """
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            calls = [
                {
                    "id": b["id"],
                    "type": "function",
                    "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}), ensure_ascii=False)},
                }
                for b in content
                if b.get("type") == "tool_use"
            ]
            reasoning = "".join(b.get("thinking", "") for b in content if b.get("type") == "thinking")
            msg: dict[str, Any] = {"role": "assistant"}
            if text or not calls:
                msg["content"] = text or "(sem texto)"
            if calls:
                msg["tool_calls"] = calls
            if reasoning:
                msg["reasoning"] = reasoning
            out.append(msg)
            continue
        for b in content:  # user: resultados de ferramenta e/ou texto
            if b.get("type") == "tool_result":
                c = b.get("content", "")
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": b["tool_use_id"],
                        "content": c if isinstance(c, str) else json.dumps(c, ensure_ascii=False),
                    }
                )
            elif b.get("type") == "text":
                out.append({"role": "user", "content": b["text"]})
    return out


def parse_arguments(raw: str) -> dict:
    """Argumentos da ferramenta em JSON. Se vierem quebrados, devolve um campo que a validação da aplicação
    rejeita (o modelo recebe o erro e pode corrigir), em vez de derrubar o turno."""
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"argumentos_invalidos": raw[:200]}
    return value if isinstance(value, dict) else {"argumentos_invalidos": raw[:200]}


def stop_reason(finish_reason: str | None, has_tool_calls: bool) -> str:
    """finish_reason do padrão OpenAI -> stop_reason usado pelo orquestrador."""
    if has_tool_calls:
        return "tool_use"
    return {"length": "max_tokens", "content_filter": "refusal"}.get(finish_reason or "", "end_turn")


class ToolCallAccumulator:
    """Junta os pedaços de tool_calls que chegam no streaming (por índice)."""

    def __init__(self) -> None:
        self.slots: dict[int, dict[str, str]] = {}

    def add(self, tool_calls: list[Any] | None) -> None:
        for tc in tool_calls or []:
            slot = self.slots.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
            if tc.id:
                slot["id"] = tc.id
            fn = tc.function
            if fn is not None:
                slot["name"] += fn.name or ""
                slot["arguments"] += fn.arguments or ""

    def blocks(self) -> list[dict]:
        return [
            {
                "type": "tool_use",
                "id": s["id"] or f"call_{uuid.uuid4().hex[:12]}",
                "name": s["name"],
                "input": parse_arguments(s["arguments"]),
            }
            for _, s in sorted(self.slots.items())
        ]


def _usage(chunk: Any) -> dict:
    out: dict[str, Any] = {}
    if getattr(chunk, "usage", None):
        out = chunk.usage.model_dump(mode="json", exclude_none=True)
    time_info = (getattr(chunk, "model_extra", None) or {}).get("time_info")  # extensão da Cerebras
    if time_info:
        out["time_info"] = time_info
    return out


# ============================================================ backend
class _CompatStream:
    def __init__(
        self, backend: OpenAICompatBackend, system: str, messages: list[dict], tools: list[dict], force_tool: str | None
    ) -> None:
        self.b, self.system, self.messages, self.tools = backend, system, messages, tools
        self.force_tool = force_tool
        self._final: LLMTurn | None = None

    async def __aiter__(self) -> AsyncIterator[str]:
        s = self.b.settings
        kwargs: dict[str, Any] = {
            "model": s.llm_specialist_model,
            "messages": to_openai_messages(self.system, self.messages),
            "max_completion_tokens": SPECIALIST_MAX_TOKENS,
            "reasoning_effort": s.llm_effort,
            "stream": True,
            "extra_body": EXTRA_BODY,
        }
        if self.tools:
            kwargs["tools"] = to_openai_tools(self.tools)
            kwargs["parallel_tool_calls"] = False  # uma ação por vez: mais simples de validar e de explicar
            if self.force_tool:  # a aplicação exige a ferramenta (ex.: dado de fatura só com consultar_fatura)
                kwargs["tool_choice"] = {"type": "function", "function": {"name": self.force_tool}}
        text: list[str] = []
        reasoning: list[str] = []
        calls = ToolCallAccumulator()
        finish, model, usage = None, s.llm_specialist_model, {}
        stream = await self.b.client.chat.completions.create(**kwargs)
        try:
            async for chunk in stream:
                model = chunk.model or model
                usage = _usage(chunk) or usage
                for choice in chunk.choices:
                    delta = choice.delta
                    piece = getattr(delta, "reasoning", None)  # campo extra da Cerebras (reasoning_format=parsed)
                    if piece:
                        reasoning.append(piece)
                    calls.add(delta.tool_calls)
                    if choice.finish_reason:
                        finish = choice.finish_reason
                    if delta.content:
                        text.append(delta.content)
                        yield delta.content
        finally:
            await stream.close()  # interrupção/guarda: corta a geração no servidor
        tool_blocks = calls.blocks()
        content: list[dict] = []
        if reasoning:
            content.append({"type": "thinking", "thinking": "".join(reasoning)})
        if text:
            content.append({"type": "text", "text": "".join(text)})
        content.extend(tool_blocks)
        self._final = LLMTurn(
            content=content, stop_reason=stop_reason(finish, bool(tool_blocks)), model=model, usage=usage
        )

    async def final(self) -> LLMTurn:
        assert self._final is not None, "consuma o stream antes de pedir o final"
        return self._final


class OpenAICompatBackend:
    """Roteador (saída estruturada json_schema strict) e especialistas (tools strict + streaming)."""

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self.settings = settings or get_settings()
        self.name = self.settings.llm_provider
        if client is None:
            import httpx
            from openai import AsyncOpenAI

            key = self.settings.llm_api_key
            client = AsyncOpenAI(
                api_key=key.get_secret_value() if key else None,
                base_url=self.settings.llm_base_url,
                timeout=self.settings.llm_timeout_s,
                max_retries=1,
                # O padrão do httpx fecha a conexão ociosa depois de 5 s; entre dois turnos (10 a 15 s) a primeira
                # chamada do turno reabria TCP + TLS: 450 a 720 ms até o 1º token contra 280 a 310 ms com a
                # conexão mantida (medido na Cerebras em 04/12).
                http_client=httpx.AsyncClient(
                    timeout=self.settings.llm_timeout_s, limits=httpx.Limits(keepalive_expiry=120)
                ),
            )
        self.client = client

    async def route(self, system: str, user: str, schema: dict) -> tuple[dict, dict]:
        s = self.settings
        r = await self.client.chat.completions.create(
            model=s.llm_router_model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_completion_tokens=ROUTER_MAX_TOKENS,
            reasoning_effort=s.llm_router_effort,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "roteamento", "strict": True, "schema": schema},
            },
            extra_body=EXTRA_BODY,
        )
        choice = r.choices[0]
        if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
            raise RuntimeError("roteador recusou")
        if not choice.message.content:
            raise RuntimeError(f"roteador sem conteúdo (finish_reason={choice.finish_reason})")
        return json.loads(choice.message.content), {"model": r.model, "usage": _usage(r)}

    def stream(self, system: str, messages: list[dict], tools: list[dict], force_tool: str | None = None) -> LLMStream:
        return _CompatStream(self, system, messages, tools, force_tool)
