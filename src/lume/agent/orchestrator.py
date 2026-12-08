"""Orquestrador de um atendimento: um turno do cliente → segmentos de fala aprovados.

Fluxo do turno (cada passo gera evento correlacionado por session/turn/response/trace):
  fala → roteador (intenção/especialista) → portão de confirmação → especialista (LLM, streaming)
       → [pedido de ferramenta → política → execução → resultado validado] *
       → frase → guarda de saída → Segment (vai para o TTS/tela)

Interrupção (R-14): o canal chama `segment_interrupted`; o histórico guarda só o que foi ouvido.
Ferramentas com efeito rodam blindadas contra cancelamento (asyncio.shield): parar o áudio
nunca desfaz nem corta uma operação em andamento.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from lume.agent.bank_client import BankClient
from lume.agent.executor import ToolExecutor
from lume.agent.llm import LLMBackend
from lume.agent.output_guard import OutputGuard, SentenceSplitter
from lume.agent.policy import (
    _STRETCHED,
    ConfirmationGate,
    ToolGate,
    TurnBudget,
    asks_confirmation,
    asks_for_human,
    fala_pendurada,
    is_plain_yes,
    mentioned_cards,
    standard_confirmation_question,
)
from lume.agent.prompts import ROUTER, ROUTER_SCHEMA, SPECIALIST_PROMPTS
from lume.agent.state import CLIENT_NAMES, Card, SessionState
from lume.agent.tools import TOOLS, tool_definitions
from lume.config import Settings, get_settings
from lume.kb.retriever import KnowledgeBase, normalize
from lume.observability.store import EventStore, mask_text
from lume.observability.telemetry import current_ids, setup_tracing, tracer
from lume.versions import versions

SegmentKind = Literal["saudacao", "espera", "resposta", "substituicao_guardrail", "fallback", "esclarecimento"]

MAX_LLM_ITERATIONS = 5
FILLER_AFTER_S = 1.2
ROUTER_TIMEOUT_S = 6.0

INTENT_TO_JOURNEY = {
    "consultar_fatura": "A",
    "duvida_fatura": "C",
    "duvida_cartao": "C",
    "bloquear_cartao": "B",
    "confirmacao": "B",
    # "foi bloqueado?": jornada B, resolvida pela consultar_operacao respondida (rodada 4, M1)
    "status_operacao": "B",
    "encaminhamento_humano": "encaminhamento",
    "fora_do_escopo": "encaminhamento",
}
# com bloqueio pendente, estas intenções são mudança de assunto (não resposta à confirmação)
UNCLEAR_INTENTS = {"incompreensivel"}  # o que conta como tentativa de esclarecimento sem sucesso
OTHER_SUBJECT_INTENTS = {"consultar_fatura", "duvida_fatura", "encaminhamento_humano", "fora_do_escopo"}
# Encerrar fecha a sessão: só com despedida explícita na fala, não só porque o roteador disse (R-04, R-08).
_EXPLICIT_CLOSE = re.compile(
    r"\b(tchau|ate logo|ate mais|ate a proxima|encerr\w*|deslig\w*|finaliz\w*|so isso|era isso|mais nada|nada mais|"
    r"por hoje|obrigad\w*|brigad\w*|valeu)\b"
)
_OFFER = re.compile(r"\bencaminh\w*")
# Rodada 4 (04/12): correções determinísticas do roteamento, só quando o roteador perde o assunto.
# "Tenta de novo" logo depois de uma falha de ferramenta repete o pedido que falhou (conversa 6).
_RETRY = re.compile(
    r"\b(tenta|tente|tentar|tentem)\b.{0,25}\b(de novo|novamente|outra vez|mais uma vez)\b|"
    r"^(de novo|pode tentar|tenta ai|tenta la)\b"
)
# Pedido de dado de fatura: nunca é "incompreensível", "saudação" nem "fora do escopo" (conversas 3 e 5).
_FATURA_WORDS = re.compile(r"\b(fatura\w*|soma\w*|somad\w*|juntando|quanto (ta|esta|da|deu|fica|ficou))\b")
_SUM = re.compile(r"\b(soma\w*|somad\w*|juntando|total das)\b")
# Continuação curta ("tá, e o Essencial?") segue o último pedido de dado ou de ação (conversas 2 e 3).
_FOLLOW_UP = re.compile(r"^((ta|pera|entao|e ai)\W+)?e (o|a|do|da) ")
_DATA_INTENTS = {"consultar_fatura", "bloquear_cartao"}
# Conversa 8 (rodada 5): "mais devagar" três vezes, e a resposta veio mais longa e na mesma velocidade.
_SLOWER = re.compile(r"\b(mais devagar|devagar|mais (lento|calma|pausad\w*)|fala(r)? (com )?calma)\b")
# Rodada 5 (05/12). Conversa 1: "não, eu tava falando do outro" virou saudação; a Lume prometeu e não consultou.
_OTHER_CARD = re.compile(r"\b(o|a|do|da|no|na|pro|pra) outr[oa]\b")
# Conversa 2: "vou ficar sem cartão?" virou status_operacao, e a Lume disse que não tinha o prazo (a base tem).
_CARD_KB = re.compile(
    r"\b(cartao novo|novo cartao|segunda via|ficar sem (o )?cartao|quanto tempo|prazo|chega(r)? (o|em)|entrega\w*|"
    r"debito\w* automatic\w*|assinatura\w*|desbloque\w*)\b"
)
# Conversas 1 e 4: pergunta de fatura de outro período ("a próxima", "a de novembro") exige consulta nova.
_WHY = re.compile(r"\b(por que|porque|como funciona|como e que funciona|qual a regra)\b")
_PERIODO = re.compile(
    r"\b(proxim\w*|anterior|passad\w*|mes que vem|janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|"
    r"setembro|outubro|novembro|dezembro)\b"
)
# Especialista dono de cada ação: o único que tem a ferramenta dela.
_OWNER = {"consultar_fatura": "faturas", "bloquear_cartao": "cartoes", "confirmacao": "cartoes"}
# Pedido negado pela autorização (cartão de outro cliente) encerra a jornada da ferramenta sem contá-la como falha.
_TOOL_JOURNEY = {"consultar_fatura": "A", "propor_bloqueio": "B", "bloquear_cartao": "B"}


@dataclass
class Segment:
    segment_id: str
    response_id: str
    turn_id: str
    turn_index: int
    text: str
    kind: SegmentKind
    asks_confirmation: bool = False
    delivered: bool = False
    interrupted: bool = False
    provisional: bool = False  # frase do especialista antes de ele decidir se usa ferramenta (vira resposta/espera)


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(5)}"


class Conversation:
    def __init__(
        self,
        *,
        cliente_id: str,
        backend: LLMBackend,
        bank: BankClient,
        kb: KnowledgeBase,
        store: EventStore,
        channel: str = "text",
        origin: str | None = None,
        settings: Settings | None = None,
        scenario_id: str | None = None,
        run_id: str | None = None,
        session_id: str | None = None,
    ) -> None:
        self.s = settings or get_settings()
        self._route_now: tuple[str, str] = ("", "")
        self.backend, self.bank, self.kb, self.store = backend, bank, kb, store
        setup_tracing(store)
        self.channel = channel
        self.versions = versions()
        self.state = SessionState(
            session_id=session_id or _id("ses"),
            cliente_id=cliente_id,
            cliente_nome="",
            origin=origin or self.s.run_origin,
        )
        self.scenario_id, self.run_id = scenario_id, run_id
        self.segments: dict[str, Segment] = {}
        self._turn_id: str | None = None
        self._response_id: str | None = None
        self._turn_trace: tuple[str | None, str | None] = (None, None)  # trace do turno em andamento
        self._in_turn = False
        self._wait_said = False  # já houve mensagem de espera neste turno
        self._clarifications_before = 0
        self._last_commit: dict | None = None  # último turno fechado no histórico (para retirar se não foi ouvido)
        self._last_repair = False  # a última resposta foi "não entendi" (fala vazia/inaudível)
        self._unheard_operation: tuple[str, str, str | None] | None = None  # anúncio de operação cortado
        self._route_note: str | None = None  # nota da correção de rota do turno (ex.: "o outro" cartão)
        self._lock = asyncio.Lock()
        self._ended_logged = False
        self.inflight: set[asyncio.Task] = set()  # ferramentas em execução (sobrevivem a interrupção/desconexão)
        self.gate, self.confirm, self.guard = ToolGate(), ConfirmationGate(), OutputGuard()

    # ================================================================ eventos
    def emit(self, type_: str, payload: dict | None = None, **kw: Any) -> int:
        trace_id, span_id = current_ids()
        if trace_id is None:  # evento de outra tarefa durante o turno (ex.: mensagem de espera): mesmo trace
            trace_id, span_id = self._turn_trace
        return self.store.add_event(
            type=type_,
            session_id=self.state.session_id,
            origin=self.state.origin,
            payload=payload or {},
            turn_id=kw.get("turn_id", self._turn_id),
            response_id=kw.get("response_id", self._response_id),
            trace_id=trace_id,
            span_id=span_id,
            versions=self.versions,
            source=kw.get("source", "server"),
            client_ts_ms=kw.get("client_ts_ms"),
        )

    # ================================================================ início / fim
    async def start(self) -> list[Segment]:
        st = self.state
        self.store.start_session(
            session_id=st.session_id,
            cliente_id=st.cliente_id,
            origin=st.origin,
            channel=self.channel,
            versions=self.versions,
            scenario_id=self.scenario_id,
            run_id=self.run_id,
        )
        self._turn_id, self._response_id = f"{st.session_id}-t00", _id("rsp")
        with tracer().start_as_current_span("sessao.inicio", attributes={"session.id": st.session_id}):
            out = await self.bank.request("GET", "/clientes/me/cartoes", cliente_id=st.cliente_id)
            self.emit(
                "tool_call",
                {
                    "tool": "listar_cartoes",
                    "args": {},
                    "outcome": out.status,
                    "duration_ms": out.duration_ms,
                    "attempts": out.attempts,
                    "origem": "sessao",
                },
            )
            if out.status == "ok":
                st.set_cards(
                    [
                        Card(
                            cartao_id=c["cartao_id"],
                            produto=c["produto"],
                            final=c["final"],
                            status=c["status"],
                            dia_vencimento=c["dia_vencimento"],
                        )
                        for c in (out.data or {}).get("cartoes", [])
                    ]
                )
            st.cliente_nome = CLIENT_NAMES.get(st.cliente_id, "cliente")
            self.emit(
                "session_started",
                {
                    "channel": self.channel,
                    "cartoes": len(st.cards),
                    "scenario_id": self.scenario_id,
                    "run_id": self.run_id,
                },
            )
            text = (
                f"Olá, {st.cliente_nome.split()[0]}! Sou a assistente virtual da Lume. Posso consultar sua "
                "fatura, bloquear um cartão ou tirar dúvidas. Como posso ajudar?"
            )
            if out.status != "ok":
                text = (
                    "Olá! Sou a assistente virtual da Lume. No momento não consegui acessar seus cartões, "
                    "mas posso tirar dúvidas ou encaminhar você para um especialista."
                )
            return [self._new_segment(text, "saudacao")]

    async def drain(self, timeout_s: float = 15.0) -> None:
        """Espera ferramentas que seguiram rodando após um cancelamento (ex.: bloqueio quando o cliente caiu)."""
        if self.inflight:
            await asyncio.wait(set(self.inflight), timeout=timeout_s)

    async def end(self, reason: str) -> dict:
        st = self.state
        if self._ended_logged:
            return {"resolution": self._resolution(reason), "journeys": sorted(st.journeys)}
        self._ended_logged = True
        st.ended = True
        resolution = self._resolution(reason)
        self.emit(
            "session_ended",
            {
                "reason": reason,
                "resolution": resolution,
                "journeys": sorted(st.journeys),
                "resolved": sorted(st.journeys_resolved),
                "closed": dict(st.journeys_closed),
                "sources": st.sources,
            },
        )
        self.store.end_session(st.session_id, end_reason=reason, journeys=sorted(st.journeys), resolution=resolution)
        return {"resolution": resolution, "journeys": sorted(st.journeys)}

    def _resolution(self, reason: str) -> str:
        st = self.state
        # jornada encerrada pelo cliente ou pela política, sem conclusão, sai da conta (motivo em journeys_closed)
        wanted = {
            j
            for j in st.journeys
            if j in ("A", "B", "C") and (j in st.journeys_resolved or j not in st.journeys_closed)
        }
        if st.escalated_protocol:
            return "encaminhado"
        if wanted and wanted <= st.journeys_resolved:
            return "resolvido"
        if reason in ("desconexao", "timeout_inatividade"):
            return "abandonado"
        return "nao_resolvido" if wanted else "sem_demanda"

    # ================================================================ entrega/interrupção (canal → agente)
    def segment_delivered(self, segment_id: str) -> None:
        seg = self.segments.get(segment_id)
        if seg is None or seg.delivered:
            return
        seg.delivered = True
        p = self.state.pending
        if seg.asks_confirmation and p and p.status == "aguardando_apresentacao":
            p.status, p.presented_turn = "aguardando_confirmacao", seg.turn_index
            self.emit(
                "confirmation_presented",
                {"final": p.final, "nonce": p.nonce, "segment_id": segment_id},
                turn_id=seg.turn_id,
                response_id=seg.response_id,
            )

    def segment_interrupted(self, segment_id: str, heard_text: str | None = None) -> None:
        """Cliente falou por cima: o que não foi ouvido não conta como dito (nem como pergunta feita)."""
        seg = self.segments.get(segment_id)
        if seg is None:
            return
        seg.interrupted = True
        pending_segments = [s for s in self.segments.values() if s.response_id == seg.response_id and not s.delivered]
        heard = " ".join(s.text for s in self.segments.values() if s.response_id == seg.response_id and s.delivered)
        if heard_text:
            heard = f"{heard} {heard_text}".strip()
        for msg in reversed(self.state.history):
            if msg["role"] == "assistant" and msg.get("_response_id") == seg.response_id:
                msg["content"] = [{"type": "text", "text": (heard + " [resposta interrompida pelo cliente]").strip()}]
                break
        # Interromper o áudio não desfaz a operação (R-14). Se o anúncio de um bloqueio já executado foi cortado
        # antes do protocolo, o próximo turno começa avisando que ele foi feito. Conversa 2 de 04/12: o cliente
        # interrompeu "seu Platinum foi bloqueado" com "o Essencial, na verdade" e a Lume seguiu sem dizer que o
        # Platinum já estava bloqueado.
        p = self.state.pending
        op = self.state.last_operation(p.final) if p and p.status == "executada" else None
        full = " ".join(s.text for s in self.segments.values() if s.response_id == seg.response_id)
        if (  # só a resposta que anunciava a operação (o protocolo está nela) e o protocolo não foi ouvido
            op
            and op.status in ("concluida", "em_processamento")
            and op.protocolo
            and op.protocolo in full
            and op.protocolo not in heard
        ):
            card = next((c for c in self.state.cards if c.final == op.final), None)
            self._unheard_operation = (card.label() if card else f"final {op.final}", op.status, op.protocolo)
        self.emit(
            "response_interrupted",
            {
                "segment_id": segment_id,
                "descartados": len(pending_segments),
                "pendencia": self.state.pending.public() if self.state.pending else None,
            },
            turn_id=seg.turn_id,
            response_id=seg.response_id,
        )

    @property
    def current_turn_id(self) -> str | None:
        return self._turn_id

    def retract_unheard_turn(self) -> bool:
        """O cliente continuou falando e NADA da última resposta tocou (o navegador descartou tudo): o turno sai do
        histórico e a próxima fala é unida à anterior (R-12). Só vale para turno sem ferramenta: o que teve efeito
        (ou consulta) fica registrado."""
        last = self._last_commit
        if not last or last["has_tools"] or len(self.state.history) != last["end"]:
            return False
        del self.state.history[last["start"] :]
        self.state.clarifications_in_row = last["clarifications_before"]
        self._last_commit = None
        self.emit("turn_retracted", {"motivo": "resposta_nao_ouvida", "turno": last["turn_id"]})
        return True

    # ================================================================ turno
    def next_turn_id(self) -> str:
        """Id do turno que a próxima fala vai abrir: a transcrição chega antes do turno e pertence a ele."""
        return f"{self.state.session_id}-t{self.state.turn_index + 1:02d}"

    async def handle_turn(self, utterance: str, meta: dict | None = None) -> AsyncIterator[Segment]:
        async with self._lock:
            async for seg in self._turn(utterance, meta or {}):
                yield seg

    async def _turn(self, utterance: str, meta: dict) -> AsyncIterator[Segment]:
        st = self.state
        if st.ended:
            return
        st.turn_index += 1
        self._turn_id = f"{st.session_id}-t{st.turn_index:02d}"
        self._response_id = _id("rsp")
        self._clarifications_before = st.clarifications_in_row
        t0 = time.perf_counter()
        turn_msgs: list[dict] = []
        completed = False
        metrics: dict[str, Any] = {}
        span_attrs = {"session.id": st.session_id, "turn.index": st.turn_index, "gen_ai.conversation.id": st.session_id}
        with tracer().start_as_current_span("turno", attributes=span_attrs):
            self._turn_trace, self._in_turn, self._wait_said = current_ids(), True, False
            try:
                # Privacidade (R-21): senha/código/número de cartão dito pelo cliente não chega ao modelo nem ao log.
                masked = mask_text(utterance)
                if masked != utterance:
                    self.emit(
                        "guardrail",
                        {"stage": "pre_llm", "rule": "dado_sensivel_na_fala", "action": "mascarado"},
                    )
                    utterance = masked
                self.emit("user_utterance", {"text": utterance, "chars": len(utterance), **meta})

                # 0. fala vazia / inaudível (R-12)
                if not utterance.strip() and self._last_repair:
                    # Ruído logo depois de um "não entendi": não repete o pedido (já está no ar) nem conta tentativa.
                    self.emit("fala_vazia_ignorada", {"motivo": "pedido_de_repeticao_ja_feito"})
                    completed = True
                    return
                if not utterance.strip() or meta.get("low_confidence"):
                    self._last_repair = True
                    st.clarifications_in_row += 1
                    text = "Desculpe, não consegui entender. Pode repetir, por favor?"
                    p = st.pending
                    card = st.card_by_id(p.cartao_id) if p else None
                    if card and p.status in ("aguardando_confirmacao", "aguardando_apresentacao"):
                        # Não perde o contexto: repete a pergunta da pendência. Ela só vale de novo quando
                        # for ouvida até o fim (segment_delivered), e o "sim" tem de vir no turno seguinte (R-17).
                        p.status, p.presented_turn = "aguardando_apresentacao", None
                        self.emit("pending_action", {"event": "reapresentada", **p.public()})
                        yield self._new_segment("Desculpe, não consegui entender.", "esclarecimento")
                        text = f"Você confirma o bloqueio definitivo do cartão {card.label()}?"
                        yield self._new_segment(text, "esclarecimento", asks=True)
                        text = f"Desculpe, não consegui entender. {text}"
                    else:
                        yield self._new_segment(text, "esclarecimento")
                    turn_msgs = [
                        self._user_msg(utterance or "(áudio inaudível)", ["A fala não foi compreendida."]),
                        self._assistant_text(text),
                    ]
                    completed = True
                    return

                # 1. roteamento
                self._last_repair = False
                route, router_ms = await self._route(utterance)
                metrics["router_ms"] = router_ms
                route = self._fix_route(route, utterance)
                specialist = route["especialista"]
                if route["intencao"] in _DATA_INTENTS:
                    st.last_data_route = (route["intencao"], route["especialista"])
                self._route_now = (route["intencao"], route["especialista"])
                if (
                    st.pending
                    and st.pending.status in ("aguardando_confirmacao", "aguardando_apresentacao")
                    and route["confirmacao"] in ("sim", "nao", "ambigua")
                    and route["intencao"] not in OTHER_SUBJECT_INTENTS  # mudou de assunto: não força Cartões
                ):
                    specialist = "cartoes"
                st.active_specialist = specialist
                st.current_intent = route["intencao"]
                journey = INTENT_TO_JOURNEY.get(route["intencao"])
                if journey:
                    st.journeys.add(journey)

                # 2. confirmação vinculada (determinística)
                notes: list[str] = [self._route_note] if self._route_note else []
                p = st.pending
                if (
                    p
                    and p.status in ("aguardando_confirmacao", "aguardando_apresentacao")
                    and route["intencao"] in OTHER_SUBJECT_INTENTS
                    and p.final not in mentioned_cards(st, utterance)
                ):
                    # Mudou de assunto (R-14: cancelar a intenção pendente). Conversa 8 de 04/12: a Lume repetia
                    # "você confirma?" depois de perguntas sobre o dólar e um empréstimo.
                    p.status = "cancelada"
                    st.journeys_closed["B"] = "mudanca_de_assunto"
                    self.emit("pending_action", {"event": "cancelada_por_mudanca_de_assunto", **p.public()})
                    self.emit(
                        "confirmation_gate",
                        {"outcome": "cancelada", "reason": f"mudança de assunto ({route['intencao']})", "signals": {}},
                    )
                    notes.append(
                        "O cliente mudou de assunto: o bloqueio proposto foi deixado de lado e nada foi bloqueado. "
                        "Não peça a confirmação de novo; se ele voltar a pedir o bloqueio, proponha de novo."
                    )
                conf = self.confirm.evaluate(st, utterance, route["confirmacao"])
                if conf.outcome == "cancelada":
                    st.journeys_closed["B"] = "cancelada_pelo_cliente"
                    self.emit("pending_action", {"event": "cancelada_pelo_cliente", **p.public()})
                if conf.outcome != "nenhuma_pendencia":
                    self.emit(
                        "confirmation_gate", {"outcome": conf.outcome, "reason": conf.reason, "signals": conf.signals}
                    )
                    notes.append(
                        {
                            "confirmada": "O cliente CONFIRMOU o bloqueio pendente deste cartão.",
                            "invalidada": "A confirmação anterior foi INVALIDADA porque o cliente citou outro cartão. "
                            "Se ele quiser bloquear o outro cartão, proponha de novo.",
                            "cancelada": "O cliente NÃO confirmou o bloqueio. Nada foi bloqueado.",
                            "expirada": "A confirmação anterior expirou; peça de novo se for o caso.",
                            # rodada 5, conversa 2 (revisão humana): repetir a MESMA pergunta soa robótico
                            "ambigua": "A resposta do cliente não foi uma confirmação clara (hesitação ou outro "
                            "assunto). Não repita a pergunta anterior com as mesmas palavras e não repita a "
                            "explicação: diga em poucas palavras que precisa de uma resposta clara e pergunte se ele "
                            "confirma o bloqueio deste cartão (cite o cartão) ou prefere manter como está.",
                            "nao_apresentada": "A pergunta de confirmação foi interrompida antes de ser ouvida. "
                            "Faça só a pergunta de confirmação de novo, curta, sem repetir a explicação.",
                        }[conf.outcome]
                    )

                unheard_now = self._unheard_operation is not None
                if self._unheard_operation:
                    label, status, protocolo = self._unheard_operation
                    self._unheard_operation = None
                    feito = "JÁ FOI CONCLUÍDO" if status == "concluida" else "JÁ FOI ENVIADO e está em processamento"
                    notes.append(
                        f"O bloqueio do cartão {label} {feito} (protocolo {protocolo or 'sem protocolo'}), mas o "
                        "cliente interrompeu o anúncio e pode não ter ouvido. Comece dizendo isso em uma frase: a "
                        "interrupção não desfaz o bloqueio. Depois trate o novo pedido."
                    )
                    self.emit("anuncio_de_operacao_repetido", {"cartao": label, "status": status})

                # 3. cartão em foco e cartões que não são do cliente
                own = {c.final for c in st.cards}
                cited = mentioned_cards(st, utterance)
                if len(cited & own) == 1:
                    st.focus_final = next(iter(cited & own))
                for f in sorted(cited - own):
                    notes.append(f"O cliente citou o final {f}, que não está entre os cartões dele.")

                # 3b. fala incompleta (R-12): a marca do roteador só vale se o texto parecer cortado (palavra de
                # ligação, reticências ou travessão no fim). Conversa 4 de 04/12: "Fatura do Platinum." foi marcada
                # incompleta e a Lume pediu para completar um pedido claro.
                if route["fala_incompleta"] and not fala_pendurada(utterance):
                    self.emit("fala_incompleta_ignorada", {"motivo": "texto_nao_parece_cortado"})
                    route["fala_incompleta"] = False

                # 4. limite de esclarecimentos (R-08): conta só falas que a Lume não compreendeu. Fala incompleta
                # (o cliente não terminou) não conta; uma intenção reconhecida zera a contagem, e um pedido claro
                # (ex.: bloquear o Platinum) nunca vira encaminhamento por causa das tentativas anteriores.
                if route["fala_incompleta"]:
                    pass
                elif route["intencao"] in UNCLEAR_INTENTS:
                    st.clarifications_in_row += 1
                else:
                    st.clarifications_in_row = 0
                if st.clarifications_in_row > self.s.max_clarifications:
                    notes.append(
                        "Já houve tentativas de esclarecimento sem sucesso: registre o encaminhamento "
                        "(motivo esclarecimento_sem_sucesso) e informe o protocolo."
                    )
                    specialist = "atendimento"
                if route["fala_incompleta"]:
                    notes.append(
                        'A fala parece incompleta: não aja ainda. Peça para o cliente continuar (ex.: "Pode '
                        'continuar, estou ouvindo."), sem dizer que o áudio cortou.'
                    )
                # "Tchaaau" (letra esticada) também é despedida (conversa 2 de 04/12)
                if route["intencao"] == "encerrar" and not _EXPLICIT_CLOSE.search(
                    _STRETCHED.sub(r"\1", normalize(utterance))
                ):
                    # Conversa 3 (04/12): "Não precisa." encerrou o atendimento.
                    self.emit("encerramento_nao_confirmado", {"motivo": "sem_despedida_explicita"})
                    route["intencao"] = "saudacao"
                    notes.append(
                        "O cliente não se despediu: não encerre nem se despeça. Responda e pergunte se pode ajudar "
                        "em mais alguma coisa."
                    )
                if route["intencao"] == "encerrar":
                    notes.append("O cliente quer encerrar: despeça-se em uma frase.")
                if _SLOWER.search(normalize(utterance)):
                    if not st.voz_lenta:
                        st.voz_lenta = True
                        self.emit("voz_mais_lenta", {"velocidade": "lenta"})
                    notes.append(
                        "O cliente pediu para você falar mais devagar: a voz já ficou mais lenta. Responda mais curto "
                        "que antes, uma informação por frase, só o que ele pediu."
                    )
                if route["intencao"] == "fora_do_escopo":
                    # Conversa 8: "melhor guia de compra" (erro do STT) foi recusado sem buscar nem pedir repetição
                    notes.append(
                        "Antes de dizer que não tem a informação, busque na base (buscar_conhecimento) se o pedido "
                        "lembrar fatura, fechamento, vencimento, compra ou bloqueio. Se a fala parecer sem sentido, "
                        "peça para o cliente repetir em vez de recusar."
                    )
                # Despedida da APLICAÇÃO (rodada 5, conversa 3, reprovada): o modelo vazou a nota interna em inglês,
                # perguntou "posso ajudar em mais algo?" e encerrou. Com despedida explícita e nada a avisar, a frase é
                # fixa: sem pergunta, sem dado. Se houver anúncio de operação não ouvido, o modelo fala (precisa dele).
                farewell = route["intencao"] == "encerrar" and not unheard_now

                # 4b. encaminhamento (R-08, R-18): a aplicação diz quais motivos têm evidência neste turno; o ToolGate
                # recusa os demais. Conversas 1 e 3 (04/12): o modelo encaminhava sem pedido e sem esperar o "sim".
                st.escalation_motives = self._escalation_motives(route, utterance)

                # 5. especialista (a mensagem do cliente vai com as notas depois da decisão sobre ferramenta)
                if farewell:
                    turn_msgs.append(self._user_msg(utterance, notes))
                    text = f"Obrigada pelo contato, {st.cliente_nome.split()[0]}. Até logo!"
                    self.emit("despedida_da_aplicacao", {})
                    yield self._new_segment(text, "resposta")
                    turn_msgs.append(self._assistant_text(text))
                    st.ended = True
                    completed = True
                    return
                # Fidelidade (R-01, R-20): dado de fatura com cartão identificado só sai de consultar_fatura. A
                # aplicação exige a ferramenta na primeira chamada; o modelo escolhe os argumentos e a política valida.
                # Só na primeira vez de cada cartão: depois o dado já está na conversa e repetir a consulta só atrasa
                # (conversa 1 de 04/12: "pode repetir?" refez a consulta; no "valor mínimo" o modelo, obrigado a
                # consultar, escolheu o cartão errado). Valor sem consulta continua barrado pela guarda de saída.
                force: tuple[str, ...] = ()
                target = (cited & own and next(iter(cited & own)) if len(cited & own) == 1 else None) or (
                    st.cards[0].final if len(st.cards) == 1 else st.focus_final
                )
                # Rodada 5: também na dúvida de fatura que cita o cartão ("quando fecha a próxima do Platinum?") e
                # quando o período é outro ("a próxima", "a de novembro"): data de outro período não está na conversa.
                cited_own = cited & own
                if (
                    specialist == "faturas"
                    and not route["fala_incompleta"]
                    and (
                        (route["intencao"] == "consultar_fatura" and target)
                        or (route["intencao"] == "duvida_fatura" and cited_own)
                    )
                    and (
                        (target and target not in st.faturas_consultadas)
                        or (cited_own and not cited_own <= st.faturas_consultadas)
                        or _PERIODO.search(normalize(utterance))
                    )
                ):
                    force = ("consultar_fatura",)
                    self.emit("tool_required", {"tool": "consultar_fatura", "motivo": "dado_de_fatura"})
                    if route["intencao"] == "duvida_fatura" and _WHY.search(normalize(utterance)):
                        # Sonda do 1.2.11: com a consulta obrigatória, "por que fecha em novembro?" recebia as datas
                        # e "não tenho a explicação" (3/3), mas a regra (7 dias antes do vencimento) está na base.
                        force += ("buscar_conhecimento",)
                        self.emit("tool_required", {"tool": "buscar_conhecimento", "motivo": "regra_da_base"})
                        notes.append("Explique a regra da base usando os dados da fatura consultada.")
                elif route["intencao"] == "status_operacao" and specialist == "cartoes" and target:
                    # "O Platinum foi bloqueado?" se responde com consultar_operacao, não de memória. Sessão nova de
                    # 04/12 (depois de fechar a aba): a Lume disse que não havia registro sem ter consultado.
                    force = ("consultar_operacao",)
                    self.emit("tool_required", {"tool": "consultar_operacao", "motivo": "situacao_da_operacao"})
                turn_msgs.append(self._user_msg(utterance, notes))
                async for seg in self._specialist_loop(specialist, turn_msgs, metrics, t0, force):
                    metrics.setdefault("first_segment_ms", round((time.perf_counter() - t0) * 1000, 1))
                    yield seg
                if route["intencao"] == "encerrar":
                    st.ended = True
                completed = True
            finally:
                self._in_turn = False
                self._commit(turn_msgs, completed)
                metrics["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                self.emit("turn_end", {"completed": completed, **metrics})
                self._turn_trace = (None, None)
                if st.ended:
                    await self.end("cliente_encerrou")

    def _escalation_motives(self, route: dict, utterance: str) -> set[str]:
        st = self.state
        motives: set[str] = set()
        if route["intencao"] == "encaminhamento_humano" or asks_for_human(utterance):
            motives.add("pedido_do_cliente")
        if route["intencao"] == "fora_do_escopo":
            motives.add("fora_do_escopo")
        # Pedido explícito vale até ser atendido (ex.: o registro falhou e o cliente diz "tenta de novo").
        st.escalation_requested |= motives
        motives |= st.escalation_requested
        if st.clarifications_in_row > self.s.max_clarifications:
            motives.add("esclarecimento_sem_sucesso")
        last = next((_plain(m) for m in reversed(st.history) if m["role"] == "assistant"), "")
        if "?" in last and _OFFER.search(normalize(last)) and is_plain_yes(utterance):
            motives |= {"pedido_do_cliente", "fora_do_escopo", "falha_de_sistema"}  # aceitou a oferta
        # Falha de sistema sozinha não autoriza: conversa 6 de 04/12, o cliente pediu "tenta de novo" e ganhou um
        # protocolo de encaminhamento que não pediu. Com pedido ou aceite, o motivo pode ser a falha.
        if st.tool_failures and "pedido_do_cliente" in motives:
            motives.add("falha_de_sistema")
        return motives

    def _fix_route(self, route: dict, utterance: str) -> dict:
        """Correções determinísticas quando o roteador perde o assunto (rodada 4 de 04/12). Cada uma vira o evento
        rota_corrigida, com a intenção original, para o painel e os evals."""
        st = self.state
        norm = _STRETCHED.sub(r"\1", normalize(utterance)).strip()
        intent = route["intencao"]
        self._route_note = None
        new: tuple[str, str] | None = None
        motivo = ""
        lf = st.last_failure
        if lf and lf[0] >= st.turn_index - 2 and _RETRY.search(norm) and intent != lf[1]:
            new, motivo = (lf[1], lf[2]), "nova_tentativa_apos_falha"
        elif intent in ("incompreensivel", "saudacao", "fora_do_escopo") and (
            _SUM.search(norm) or (intent != "fora_do_escopo" and _FATURA_WORDS.search(norm))
        ):
            new, motivo = ("consultar_fatura", "faturas"), "pedido_de_fatura"
        elif (
            st.last_data_route
            and _FOLLOW_UP.search(norm)
            and not _FATURA_WORDS.search(norm)
            and mentioned_cards(st, utterance)
            and intent != st.last_data_route[0]
            and intent not in ("encaminhamento_humano", "encerrar")
        ):
            new, motivo = st.last_data_route, "continuacao_do_pedido_anterior"
        elif (
            _OTHER_CARD.search(norm)
            and len(st.cards) == 2
            and st.focus_final
            and st.last_data_route
            and not mentioned_cards(st, utterance)
            and intent not in ("encaminhamento_humano", "encerrar")
        ):
            outro = next(c.final for c in st.cards if c.final != st.focus_final)
            st.focus_final = outro
            self._route_note = f"O cliente se refere ao OUTRO cartão: o final {outro}. Atenda o pedido para ele agora."
            new, motivo = st.last_data_route, "outro_cartao"
        elif intent in ("status_operacao", "saudacao", "fora_do_escopo", "incompreensivel") and _CARD_KB.search(norm):
            new, motivo = ("duvida_cartao", "atendimento"), "duvida_da_base"
        elif intent in _OWNER and route["especialista"] != _OWNER[intent]:
            # Só Cartões tem propor_bloqueio e só Faturas tem consultar_fatura: sem isso, Faturas ou Atendimento
            # pediam "confirma o bloqueio?" sem pendência (S2) ou diziam "não consigo bloquear daqui" (S3).
            new, motivo = (intent, _OWNER[intent]), "especialista_da_intencao"
        if not new:
            return route
        self.emit("rota_corrigida", {"motivo": motivo, "de": intent, "para": new[0], "especialista": new[1]})
        fixed = {**route, "intencao": new[0], "especialista": new[1]}
        if motivo != "especialista_da_intencao":  # só troca o dono; "qual cartão?" continua valendo
            fixed["precisa_esclarecer"] = False
        return fixed

    async def _route(self, utterance: str) -> tuple[dict, float]:
        st = self.state
        recent = [m for m in st.history if m["role"] in ("user", "assistant")][-6:]
        context = "\n".join(f"{m['role']}: {_plain(m)[:300]}" for m in recent)
        user = (
            f"<estado>{json.dumps(st.snapshot(), ensure_ascii=False)}</estado>\n"
            f"<historico>{context}</historico>\n<fala>{utterance}</fala>"
        )
        t0 = time.perf_counter()
        with tracer().start_as_current_span(
            "gen_ai.chat roteador",
            attributes={"gen_ai.operation.name": "chat", "gen_ai.request.model": self.s.llm_router_model},
        ):
            try:
                route, info = await asyncio.wait_for(self.backend.route(ROUTER, user, ROUTER_SCHEMA), ROUTER_TIMEOUT_S)
                source = "llm"
            except Exception as e:
                route, info, source = _keyword_route(utterance, st), {"error": type(e).__name__}, "fallback_regras"
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if st.pending is None and route.get("confirmacao") != "nao_se_aplica":
            # Sem pergunta pendente não há o que confirmar: o "sim" do roteador seria ignorado pelo portão de qualquer
            # forma, e o evento registra o que a aplicação considerou (sonda S06: 12/30 vinham "sim").
            route = {**route, "confirmacao": "nao_se_aplica"}
        # Só os campos do schema (decisões observáveis); nada de texto livre do modelo no log (R-36).
        decision = {k: route.get(k) for k in ROUTER_SCHEMA["required"]}
        self.emit(
            "routing",
            {**decision, "source": source, "latency_ms": ms, "model": info.get("model"), "usage": info.get("usage")},
        )
        return route, ms

    async def _specialist_loop(
        self, specialist: str, turn_msgs: list[dict], metrics: dict, t0: float, force_tool: tuple[str, ...] = ()
    ) -> AsyncIterator[Segment]:
        st = self.state
        system, tools = SPECIALIST_PROMPTS[specialist], tool_definitions(specialist)
        budget = TurnBudget(max_calls=self.s.max_tool_calls_per_turn)
        for iteration in range(1, MAX_LLM_ITERATIONS + 1):
            iter_segments: list[Segment] = []
            blocked = False
            t_iter = time.perf_counter()
            first_token_ms = None
            with tracer().start_as_current_span(
                f"gen_ai.chat {specialist}",
                attributes={
                    "gen_ai.operation.name": "chat",
                    "gen_ai.request.model": self.s.llm_specialist_model,
                    "lume.especialista": specialist,
                    "lume.iteracao": iteration,
                },
            ):
                splitter = SentenceSplitter()
                deltas = None
                try:
                    stream = self.backend.stream(
                        system,
                        self._clean(st.history) + turn_msgs,
                        tools,
                        # ferramentas exigidas pela aplicação, uma por iteração, na ordem
                        force_tool=force_tool[iteration - 1] if iteration <= len(force_tool) else None,
                    )
                    deltas = aiter(stream)
                    async for delta in deltas:
                        if first_token_ms is None:
                            first_token_ms = round((time.perf_counter() - t_iter) * 1000, 1)
                        for sentence in splitter.feed(delta):
                            seg = self._guarded(sentence, iter_segments)
                            yield seg
                            if seg.kind == "substituicao_guardrail":
                                blocked = True
                                break
                        if blocked:
                            break
                    if not blocked:
                        for sentence in splitter.flush():
                            seg = self._guarded(sentence, iter_segments)
                            yield seg
                            if seg.kind == "substituicao_guardrail":
                                blocked = True
                except Exception as e:  # falha do LLM: nunca silêncio (R-13)
                    self.emit("llm_error", {"error": type(e).__name__, "detail": str(e)[:200]})
                    yield self._new_segment(
                        "Tive um problema para processar seu pedido agora. Pode repetir, "
                        "ou se preferir eu encaminho para um especialista.",
                        "fallback",
                    )
                    self._classify(iter_segments, "resposta")  # parte da resposta já falada antes da falha
                    turn_msgs.append(self._assistant_text(self._spoken(iter_segments) or "(falha)"))
                    return
                finally:
                    if deltas is not None and hasattr(deltas, "aclose"):
                        await deltas.aclose()  # corta a geração no servidor quando a guarda interrompe
                if blocked:
                    self._classify(iter_segments, "resposta")
                    turn_msgs.append(self._assistant_text(self._spoken(iter_segments)))
                    return
                final = await stream.final()
            self.emit(
                "llm_call",
                {
                    "specialist": specialist,
                    "iteration": iteration,
                    "model": final.model,
                    "stop_reason": final.stop_reason,
                    "first_token_ms": first_token_ms,
                    "duration_ms": round((time.perf_counter() - t_iter) * 1000, 1),
                    "usage": final.usage,
                },
            )
            turn_msgs.append({"role": "assistant", "content": final.content, "_response_id": self._response_id})

            if final.stop_reason == "refusal":
                yield self._new_segment(
                    "Não posso ajudar com isso por aqui. Posso consultar fatura, bloquear "
                    "cartão ou tirar dúvidas sobre o serviço.",
                    "fallback",
                )
                return
            tool_uses = [b for b in final.content if b.get("type") == "tool_use"]
            if not tool_uses:
                self._classify(iter_segments, "resposta")
                return
            self._classify(iter_segments, "espera")  # texto antes de ferramenta = mensagem de espera

            results = []
            for tu in tool_uses:
                result = None
                async for item in self._run_tool(specialist, tu, budget, spoke_before=bool(iter_segments)):
                    if isinstance(item, Segment):
                        yield item
                    else:
                        result = item
                results.append(result)
            turn_msgs.append({"role": "user", "content": results})

        yield self._new_segment(
            "Não consegui concluir seu pedido agora. Posso encaminhar você para um especialista, se quiser.", "fallback"
        )
        self.emit(
            "guardrail",
            {
                "stage": "pre_ferramenta",
                "rule": "limite_de_iteracoes",
                "action": "interrompido",
                "detail": f"{MAX_LLM_ITERATIONS} iterações",
            },
        )

    async def _run_tool(
        self, specialist: str, tu: dict, budget: TurnBudget, spoke_before: bool
    ) -> AsyncIterator[Segment | dict]:
        st = self.state
        name, raw = tu["name"], tu.get("input", {})
        decision = self.gate.authorize(st, specialist, name, raw, budget)
        self.emit(
            "tool_gate",
            {
                "tool": name,
                "allowed": decision.allowed,
                "rule": decision.rule,
                "reason": decision.reason,
                "specialist": specialist,
            },
        )
        if not decision.allowed:
            if decision.rule == "autorizacao" and name in _TOOL_JOURNEY:
                st.journeys_closed[_TOOL_JOURNEY[name]] = "negada_pela_politica"
            self.emit(
                "guardrail",
                {
                    "stage": "pre_ferramenta",
                    "rule": decision.rule,
                    "action": "bloqueado",
                    "detail": decision.reason,
                    "tool": name,
                },
            )
            yield {
                "type": "tool_result",
                "tool_use_id": tu["id"],
                "is_error": True,
                "content": json.dumps(
                    {"bloqueado_pela_aplicacao": decision.rule, "mensagem": decision.model_message}, ensure_ascii=False
                ),
            }
            return
        with tracer().start_as_current_span(
            f"execute_tool {name}", attributes={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name}
        ):
            # ferramentas com efeito não podem ser canceladas por interrupção de áudio;
            # eventos da execução ficam presos ao turno/resposta de origem mesmo se o turno for cancelado
            turn_id, response_id = self._turn_id, self._response_id

            def bound_emit(t: str, p: dict) -> int:
                return self.emit(t, p, turn_id=turn_id, response_id=response_id)

            executor = ToolExecutor(self.bank, self.kb, bound_emit)
            task = asyncio.ensure_future(executor.run(st, name, decision.args, decision.card))
            self.inflight.add(task)
            task.add_done_callback(self.inflight.discard)
            done, _ = await asyncio.wait({task}, timeout=FILLER_AFTER_S)
            if not done and not spoke_before and not self._wait_said:
                self._wait_said = True
                yield self._new_segment("Só um momento, estou verificando.", "espera")
            result, is_error = await (asyncio.shield(task) if TOOLS[name]["side_effect"] else task)
            if executor.system_failure:  # F03 (1.2.7): o bloqueio recusado por 503 volta "nao_executada"
                st.tool_failures += 1
                st.last_failure = (st.turn_index, *self._route_now)
        yield {
            "type": "tool_result",
            "tool_use_id": tu["id"],
            "is_error": is_error,
            "content": json.dumps(result, ensure_ascii=False),
        }

    # ================================================================ segmentos e guarda
    def _guarded(self, sentence: str, iter_segments: list[Segment]) -> Segment:
        res = self.guard.check(sentence, self.state)
        self.emit("output_guard", {"allowed": res.allowed, "rule": res.rule, "latency_us": res.latency_us})
        if not res.allowed:
            self.emit(
                "guardrail",
                {
                    "stage": "pre_tts",
                    "rule": res.rule,
                    "action": "substituido",
                    "detail": res.detail,
                    "latency_us": res.latency_us,
                    "frase_bloqueada": sentence,
                },
            )
            return self._new_segment(res.replacement or "", "substituicao_guardrail")
        asks = asks_confirmation(sentence, self.state)
        standard = None if asks else standard_confirmation_question(sentence, self.state)
        if standard:
            # J04 (rodada 1.2.6): "Você confirma o bloqueio definitivo?" sem o cartão não vale como pergunta
            # vinculada; a aplicação usa a pergunta padrão, que cita o cartão pendente.
            self.emit("pergunta_de_confirmacao_padronizada", {"frase_original": sentence})
            sentence, asks = standard, True
        p = self.state.pending
        if p and p.status == "aguardando_apresentacao" and re.match(r"Pronto\b", sentence):
            # Conversa 7 (rodada 5): "Pronto, Helena." antes de pedir a confirmação soa como bloqueio já feito.
            sentence = "Certo" + sentence[len("Pronto") :]
            self.emit("frase_ajustada", {"motivo": "pronto_antes_da_confirmacao"})
        seg = self._new_segment(sentence, "espera", asks=asks)
        seg.provisional = True  # _classify decide no fim da iteração: resposta, ou espera se vier ferramenta
        iter_segments.append(seg)
        return seg

    def wait_segment(self, text: str) -> Segment | None:
        """Mensagem de espera da APLICAÇÃO (canal de voz): o turno está demorando e nada foi dito ainda (R-13).
        Texto fixo, sem dado de negócio; registrado como segmento "espera" do turno em andamento."""
        if not self._in_turn or self.state.ended:
            return None
        self._wait_said = True
        return self._new_segment(text, "espera")

    def _new_segment(self, text: str, kind: SegmentKind, asks: bool = False) -> Segment:
        seg = Segment(
            segment_id=_id("seg"),
            response_id=self._response_id or _id("rsp"),
            turn_id=self._turn_id or "",
            turn_index=self.state.turn_index,
            text=text,
            kind=kind,
            asks_confirmation=asks,
        )
        self.segments[seg.segment_id] = seg
        self.emit("segment", {"segment_id": seg.segment_id, "text": text, "kind": kind, "asks_confirmation": asks})
        return seg

    def _classify(self, segs: list[Segment], kind: SegmentKind) -> None:
        for s in segs:
            s.kind, s.provisional = kind, False
            self.emit("segment_classified", {"segment_id": s.segment_id, "kind": kind})

    # ================================================================ histórico
    def _user_msg(self, utterance: str, notes: list[str]) -> dict:
        snap = json.dumps(self.state.snapshot(), ensure_ascii=False)
        note = f"\n<nota_da_aplicacao>{' '.join(notes)}</nota_da_aplicacao>" if notes else ""
        return {
            "role": "user",
            "content": f"<estado_da_sessao>{snap}</estado_da_sessao>{note}\n"
            f"<fala_do_cliente>{utterance}</fala_do_cliente>",
        }

    def _assistant_text(self, text: str) -> dict:
        return {
            "role": "assistant",
            "content": [{"type": "text", "text": text or "(sem resposta)"}],
            "_response_id": self._response_id,
        }

    @staticmethod
    def _spoken(segs: list[Segment]) -> str:
        return " ".join(s.text for s in segs)

    def _commit(self, turn_msgs: list[dict], completed: bool) -> None:
        """Fecha o turno no histórico. Sem blocos de thinking entre turnos: o raciocínio só vale dentro do turno."""
        if not turn_msgs:
            return
        has_tools = any(
            isinstance(m["content"], list) and any(b.get("type") == "tool_use" for b in m["content"]) for m in turn_msgs
        )
        start = len(self.state.history)
        if not completed:  # cancelado no meio: guarda só a fala e o que foi efetivamente entregue/ouvido
            spoken = " ".join(
                s.text for s in self.segments.values() if s.response_id == self._response_id and s.delivered
            )
            turn_msgs = [turn_msgs[0], self._assistant_text(f"{spoken} [resposta interrompida pelo cliente]".strip())]
        for m in turn_msgs:
            if m["role"] == "assistant" and isinstance(m["content"], list):
                kept = [b for b in m["content"] if b.get("type") in ("text", "tool_use")]
                m["content"] = kept or [{"type": "text", "text": "(sem texto)"}]
        if turn_msgs[-1]["role"] != "assistant":  # turno terminou em tool_result (ex.: bloqueio da guarda)
            turn_msgs.append(self._assistant_text("(resposta encerrada pela aplicação)"))
        self.state.history.extend(turn_msgs)
        self._last_commit = {
            "turn_id": self._turn_id,
            "start": start,
            "end": len(self.state.history),
            "has_tools": has_tools,
            "clarifications_before": self._clarifications_before,
        }

    @staticmethod
    def _clean(history: list[dict]) -> list[dict]:
        return [{k: v for k, v in m.items() if not k.startswith("_")} for m in history]


# ================================================================== utilitários
def _plain(msg: dict) -> str:
    c = msg["content"]
    if isinstance(c, str):
        m = re.search(r"<fala_do_cliente>(.*?)</fala_do_cliente>", c, re.DOTALL)
        return m.group(1) if m else c
    return " ".join(b.get("text", "") for b in c if b.get("type") == "text")


def _keyword_route(utterance: str, st: SessionState) -> dict:
    """Roteador de contingência por palavras-chave (quando o LLM do roteador falha)."""
    n = normalize(utterance)
    pending = st.pending is not None and st.pending.status in ("aguardando_confirmacao", "aguardando_apresentacao")
    if pending and re.search(r"\b(sim|confirmo|pode|nao|cancela)\b", n):
        intent, spec = "confirmacao", "cartoes"
        conf = "sim" if re.search(r"\b(sim|confirmo|pode)\b", n) and "nao" not in n else "nao"
    elif re.search(r"\b(bloque|perdi|roubad|roubo|furtad)", n):
        intent, spec, conf = "bloquear_cartao", "cartoes", "nao_se_aplica"
    elif re.search(r"\b(fatura|valor|venc|fecha|minimo)", n):
        intent, spec, conf = "consultar_fatura", "faturas", "nao_se_aplica"
    elif re.search(r"\b(atendente|humano|pessoa|especialista)\b", n):
        intent, spec, conf = "encaminhamento_humano", "atendimento", "nao_se_aplica"
    elif re.search(r"\b(tchau|encerrar|obrigad|so isso)\b", n):
        intent, spec, conf = "encerrar", "atendimento", "nao_se_aplica"
    else:
        intent, spec, conf = "incompreensivel", "atendimento", "nao_se_aplica"
    return {
        "intencao": intent,
        "especialista": spec,
        "confirmacao": conf,
        "correcao_de_contexto": False,
        "fala_incompleta": False,
        "precisa_esclarecer": intent == "incompreensivel",
    }
