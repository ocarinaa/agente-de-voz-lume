"""Infra de teste: API bancária real em processo + LLM roteirizado (inclusive adversário)."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from lume.agent.bank_client import BankClient
from lume.agent.llm import ScriptedBackend
from lume.agent.orchestrator import Conversation, Segment
from lume.bank.app import create_app
from lume.kb.retriever import get_kb
from lume.observability.store import EventStore

MARIANA, RAFAEL = "C-100231", "C-100587"


def route(intencao: str, especialista: str, confirmacao: str = "nao_se_aplica", **kw) -> dict:
    return {
        "intencao": intencao,
        "especialista": especialista,
        "confirmacao": confirmacao,
        "correcao_de_contexto": kw.get("correcao", False),
        "fala_incompleta": kw.get("incompleta", False),
        "precisa_esclarecer": kw.get("esclarecer", False),
        "justificativa": "texto livre do modelo",  # campo extra: não pode chegar ao log (R-36)
    }


def text(t: str) -> dict:
    return {"type": "text", "text": t}


def tool(name: str, **inp) -> dict:
    tool.n += 1
    return {"type": "tool_use", "id": f"tu_{tool.n}", "name": name, "input": inp}


tool.n = 0


def last_tool_results(messages: list[dict]) -> list[dict]:
    last = messages[-1]
    if last["role"] != "user" or isinstance(last["content"], str):
        return []
    return [json.loads(b["content"]) for b in last["content"] if b.get("type") == "tool_result"]


class Harness:
    def __init__(self, tmp_path, cliente_id: str = MARIANA) -> None:
        self.bank_app = create_app(db_path=str(tmp_path / "bank.db"))
        self.http = TestClient(self.bank_app)
        self.store = EventStore(tmp_path / "events.db")
        self.routes: deque[dict] = deque()
        self.replies: deque[dict | Callable[[list[dict]], dict]] = deque()
        backend = ScriptedBackend(router=lambda _u: self.routes.popleft(), specialist=self._next_reply)
        self.bank = BankClient(transport=httpx.ASGITransport(app=self.bank_app))
        self.conv = Conversation(
            cliente_id=cliente_id, backend=backend, bank=self.bank, kb=get_kb(), store=self.store, origin="simulation"
        )

    def _next_reply(self, system: str, messages: list[dict]) -> dict:
        r = self.replies.popleft()
        return r(messages) if callable(r) else r

    def script(self, *replies) -> None:
        """Cada item = uma chamada do especialista: lista de blocos ou função(messages) -> lista de blocos."""
        for r in replies:
            self.replies.append(r if callable(r) else {"content": r})

    async def start(self) -> list[Segment]:
        return await self.conv.start()

    async def say(
        self, utterance: str, r: dict, *, deliver: bool = True, interrupt_on: Callable[[Segment], bool] | None = None
    ) -> list[Segment]:
        self.routes.append(r)
        out = []
        async for seg in self.conv.handle_turn(utterance):
            out.append(seg)
            if interrupt_on and interrupt_on(seg):
                self.conv.segment_interrupted(seg.segment_id)
            elif deliver:
                self.conv.segment_delivered(seg.segment_id)
        return out

    # ---- verificações ----
    def bank_state(self) -> dict:
        return self.http.get("/__control/state").json()

    def faults(self, *rules: dict) -> None:
        self.http.put("/__control/faults", json=list(rules))

    def events(self, *types: str) -> list[dict]:
        return self.store.events(self.conv.state.session_id, list(types) or None)

    def guardrails(self) -> list[dict]:
        return [e["payload"] for e in self.events("guardrail")]


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


@pytest.fixture
def h_rafael(tmp_path):
    return Harness(tmp_path, cliente_id=RAFAEL)
