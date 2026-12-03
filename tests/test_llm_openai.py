"""Conector no padrão OpenAI (Cerebras), testado offline com os tipos reais do SDK `openai`.

Verifica a tradução nos dois sentidos e um turno completo pelo orquestrador (roteador -> ferramenta ->
resposta), sem rede e sem gastar crédito.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable

import pytest
from conftest import Harness, route
from openai.types.chat import ChatCompletion, ChatCompletionChunk

from lume.agent.llm import MissingLLMKey, build_backend
from lume.agent.llm_openai import (
    OpenAICompatBackend,
    parse_arguments,
    stop_reason,
    to_openai_messages,
    to_openai_tools,
)
from lume.agent.tools import tool_definitions
from lume.config import Settings

ROUTE = {
    "intencao": "consultar_fatura",
    "especialista": "faturas",
    "confirmacao": "nao_se_aplica",
    "correcao_de_contexto": False,
    "fala_incompleta": False,
    "precisa_esclarecer": False,
    "justificativa": "pede valor da fatura",
}


# ------------------------------------------------------------------ dublê do cliente `openai`
def chunk(content=None, reasoning=None, tool_calls=None, finish=None, usage=None) -> ChatCompletionChunk:
    delta: dict = {"role": "assistant"}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning"] = reasoning  # campo extra da Cerebras
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    data = {
        "id": "chatcmpl-1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "qwen-3.8-27b",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    if usage:
        data["usage"] = usage
    return ChatCompletionChunk.model_validate(data)


def completion(content: str, finish: str = "stop") -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "chatcmpl-r",
            "object": "chat.completion",
            "created": 0,
            "model": "qwen-3.8-27b",
            "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }
    )


class FakeStream:
    def __init__(self, chunks: list[ChatCompletionChunk]) -> None:
        self.chunks, self.closed = chunks, False

    async def __aiter__(self):
        for c in self.chunks:
            yield c

    async def close(self) -> None:
        self.closed = True


class FakeClient:
    """`client.chat.completions.create(**kw)`: sem stream = roteador; com stream = especialista."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.routes: deque[str] = deque()
        self.streams: deque[Callable[[dict], list[ChatCompletionChunk]]] = deque()
        self.opened: list[FakeStream] = []
        self.chat = self
        self.completions = self

    async def create(self, **kw):
        self.calls.append(kw)
        if kw.get("stream"):
            s = FakeStream(self.streams.popleft()(kw))
            self.opened.append(s)
            return s
        return completion(self.routes.popleft())


def settings() -> Settings:
    return Settings(llm_provider="cerebras", cerebras_api_key="teste")


# ------------------------------------------------------------------ conversão
def test_historico_em_blocos_vira_mensagens_do_padrao_openai():
    history = [
        {"role": "user", "content": "<fala_do_cliente>fatura do platinum</fala_do_cliente>"},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "preciso consultar"},
                {"type": "text", "text": "Vou consultar."},
                {"type": "tool_use", "id": "call_1", "name": "consultar_fatura", "input": {"final": "4821"}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "call_1", "is_error": False, "content": '{"v": 1}'}],
        },
    ]
    msgs = to_openai_messages("SISTEMA", history)
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool"]
    a = msgs[2]
    assert a["content"] == "Vou consultar."
    assert a["reasoning"] == "preciso consultar"
    assert a["tool_calls"][0]["function"] == {"name": "consultar_fatura", "arguments": '{"final": "4821"}'}
    assert msgs[3] == {"role": "tool", "tool_call_id": "call_1", "content": '{"v": 1}'}


def test_assistant_so_com_ferramenta_nao_manda_texto_vazio():
    history = [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "c", "name": "listar_cartoes", "input": {}}]}
    ]
    a = to_openai_messages("S", history)[1]
    assert "content" not in a and a["tool_calls"][0]["id"] == "c"


def test_ferramentas_mantem_strict_e_schema():
    tools = to_openai_tools(tool_definitions("cartoes"))
    names = {t["function"]["name"] for t in tools}
    assert names == {
        "listar_cartoes",
        "propor_bloqueio",
        "bloquear_cartao",
        "consultar_operacao",
        "buscar_conhecimento",
        "registrar_encaminhamento",
    }
    for t in tools:
        assert t["type"] == "function" and t["function"]["strict"] is True
        assert t["function"]["parameters"]["additionalProperties"] is False


def test_argumentos_quebrados_viram_campo_rejeitado_pela_validacao():
    assert parse_arguments('{"final": "4821"}') == {"final": "4821"}
    assert "argumentos_invalidos" in parse_arguments('{"final": ')
    assert "argumentos_invalidos" in parse_arguments("[1]")


def test_stop_reason():
    assert stop_reason("tool_calls", True) == "tool_use"
    assert stop_reason("stop", False) == "end_turn"
    assert stop_reason("length", False) == "max_tokens"
    assert stop_reason("content_filter", False) == "refusal"


# ------------------------------------------------------------------ streaming
async def test_stream_entrega_so_texto_e_junta_ferramenta_em_pedacos():
    client = FakeClient()
    client.streams.append(
        lambda kw: [
            chunk(reasoning="O cliente quer a fatura. "),
            chunk(content="Só um momento."),
            chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_9",
                        "type": "function",
                        "function": {"name": "consultar_fatura", "arguments": '{"fin'},
                    }
                ]
            ),
            chunk(tool_calls=[{"index": 0, "function": {"arguments": 'al": "4821"}'}}]),
            chunk(finish="tool_calls", usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}),
        ]
    )
    backend = OpenAICompatBackend(settings(), client=client)
    stream = backend.stream("S", [{"role": "user", "content": "oi"}], tool_definitions("faturas"))
    spoken = [d async for d in stream]
    final = await stream.final()

    assert spoken == ["Só um momento."]  # raciocínio nunca vai para a fala
    assert final.stop_reason == "tool_use"
    assert [b["type"] for b in final.content] == ["thinking", "text", "tool_use"]
    assert final.content[2] == {
        "type": "tool_use",
        "id": "call_9",
        "name": "consultar_fatura",
        "input": {"final": "4821"},
    }
    assert final.usage["total_tokens"] == 120
    kw = client.calls[0]
    assert kw["stream"] is True and kw["reasoning_effort"] == "low"
    assert kw["extra_body"] == {"reasoning_format": "parsed"}
    assert kw["parallel_tool_calls"] is False
    assert client.opened[0].closed


async def test_interromper_o_stream_fecha_a_conexao():
    client = FakeClient()
    client.streams.append(lambda kw: [chunk(content="Primeira frase. "), chunk(content="Segunda frase.")])
    stream = OpenAICompatBackend(settings(), client=client).stream("S", [], [])
    deltas = aiter(stream)
    assert await anext(deltas) == "Primeira frase. "
    await deltas.aclose()  # o que o orquestrador faz quando a guarda de saída barra uma frase
    assert client.opened[0].closed


async def test_roteador_usa_saida_estruturada_strict():
    client = FakeClient()
    client.routes.append(json.dumps(ROUTE))
    out, info = await OpenAICompatBackend(settings(), client=client).route("SISTEMA", "fala", {"type": "object"})
    assert out == ROUTE and info["model"] == "qwen-3.8-27b"
    rf = client.calls[0]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True


async def test_roteador_recusado_vira_erro_e_o_orquestrador_cai_nas_regras():
    client = FakeClient()
    client.routes.append("")
    with pytest.raises(RuntimeError):
        await OpenAICompatBackend(settings(), client=client).route("S", "u", {"type": "object"})


def test_sem_chave_do_provedor_e_erro_explicito():
    with pytest.raises(MissingLLMKey, match="CEREBRAS_API_KEY"):
        build_backend(Settings(llm_provider="cerebras", cerebras_api_key=""))


def test_modelo_vazio_no_env_usa_o_padrao_do_provedor():
    s = Settings(llm_provider="cerebras", llm_router_model="", llm_specialist_model="")
    assert s.llm_router_model == "qwen-3.8-27b" and s.llm_base_url == "https://api.cerebras.ai/v1"
    assert Settings(llm_provider="anthropic", llm_specialist_model="").llm_specialist_model == "claude-opus-5-5"


# ------------------------------------------------------------------ turno completo pelo orquestrador
async def test_turno_completo_com_cerebras_simulada(tmp_path):
    h = Harness(tmp_path)
    client = FakeClient()
    h.conv.backend = OpenAICompatBackend(settings(), client=client)
    client.routes.append(json.dumps(ROUTE))
    client.streams.append(
        lambda kw: [
            chunk(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "consultar_fatura", "arguments": '{"final": "4821"}'},
                    }
                ]
            ),
            chunk(finish="tool_calls"),
        ]
    )
    seen: dict = {}

    def answer(kw: dict) -> list[ChatCompletionChunk]:
        seen["messages"] = kw["messages"]
        return [
            chunk(content="A fatura atual do Platinum final 4821 é de R$ 2.347,85 e vence em 10 de dezembro."),
            chunk(finish="stop"),
        ]

    client.streams.append(answer)
    await h.start()
    segs = await h.say("quanto é a fatura do platinum", route("consultar_fatura", "faturas"))

    assert any("R$ 2.347,85" in s.text and s.kind == "resposta" for s in segs)
    roles = [m["role"] for m in seen["messages"]]
    assert roles[-2:] == ["assistant", "tool"]  # resultado da ferramenta volta logo após o pedido
    assert seen["messages"][-1]["tool_call_id"] == "call_1"
    assert "2347.85" in seen["messages"][-1]["content"] or "2.347,85" in seen["messages"][-1]["content"]
    calls = [e["payload"] for e in h.events("tool_call")]
    assert any(c["tool"] == "consultar_fatura" and c["outcome"] == "ok" for c in calls)
    assert h.events("routing")[-1]["payload"]["source"] == "llm"
    # raciocínio não fica no histórico entre turnos
    assert all(
        b.get("type") != "thinking"
        for m in h.conv.state.history
        if isinstance(m["content"], list)
        for b in m["content"]
    )
