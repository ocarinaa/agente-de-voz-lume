"""Execução das ferramentas já autorizadas pela política.

- Valida o RESULTADO da API antes de usá-lo (R-18).
- Atualiza o estado real (cartões, operações) e o ledger de fatos verificados (R-20).
- Bloqueio com resultado desconhecido → reconciliação por idempotency_key antes de responder (R-23).
- O que é devolvido ao modelo é um JSON curto e sanitizado.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from lume.agent.bank_client import BankClient, ToolOutcome
from lume.agent.output_guard import money_key
from lume.agent.state import Card, Operation, SessionState
from lume.config import get_settings
from lume.kb.retriever import KnowledgeBase

Emit = Callable[[str, dict], None]
LOCAL_TOOLS = {"propor_bloqueio", "buscar_conhecimento"}  # executadas na aplicação, sem chamar a API


def summarize_result(name: str, result: dict) -> dict:
    """Resultado para o log: igual ao do modelo, mas a busca guarda só os ids e títulos dos trechos (o texto
    está na base versionada pelo kb_version)."""
    if name == "buscar_conhecimento":
        return {**result, "fontes": [{"id": f["id"], "titulo": f.get("titulo")} for f in result.get("fontes", [])]}
    return result


class ToolExecutor:
    def __init__(self, bank: BankClient, kb: KnowledgeBase, emit: Emit) -> None:
        self.bank, self.kb, self.emit = bank, kb, emit
        # alguma chamada à API desta execução falhou por sistema (indisponível, timeout ou resultado desconhecido):
        # vira motivo válido de encaminhamento (falha_de_sistema), mesmo que o resultado final seja "nao_executada"
        self.system_failure = False

    async def run(self, st: SessionState, name: str, args: Any, card: Card | None) -> tuple[dict, bool]:
        """Retorna (resultado para o modelo, is_error)."""
        handler = getattr(self, f"_{name}")
        t0 = time.perf_counter()
        result, is_error = await handler(st, args, card)
        if name in LOCAL_TOOLS:  # as ferramentas da API registram o próprio tool_call (com tentativas e HTTP)
            self.emit(
                "tool_call",
                {
                    "tool": name,
                    "args": args.model_dump(),
                    "outcome": "erro" if is_error else "ok",
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "attempts": 1,
                    "local": True,
                },
            )
        # O resultado que o modelo recebeu fica nos eventos (o mesmo JSON curto, já sem ids internos; o store
        # ainda mascara dados sensíveis). É a evidência para conferir a fala transacional contra a API (R-20, R-39).
        self.emit("tool_result", {"tool": name, "is_error": is_error, "resultado": summarize_result(name, result)})
        return result, is_error

    def _log(self, name: str, args: dict, out: ToolOutcome, extra: dict | None = None) -> None:
        if out.status in ("indisponivel", "timeout", "desconhecido"):
            self.system_failure = True
        self.emit(
            "tool_call",
            {
                "tool": name,
                "args": args,
                "outcome": out.status,
                "http_status": out.http_status,
                "error_code": out.error_code,
                "duration_ms": out.duration_ms,
                "attempts": out.attempts,
                **(extra or {}),
            },
        )

    @staticmethod
    def _failure(out: ToolOutcome) -> tuple[dict, bool]:
        msg = {
            "indisponivel": "Serviço indisponível agora. Nada foi alterado.",
            "timeout": "O sistema não respondeu a tempo. Nada foi confirmado.",
            "desconhecido": "Sem resposta do sistema; o resultado é desconhecido.",
        }.get(out.status, "Falha na consulta.")
        return {"status": out.status, "erro": out.error_code, "mensagem": msg}, True

    # ------------------------------------------------------------------ consultas
    async def _listar_cartoes(self, st: SessionState, args, card) -> tuple[dict, bool]:
        out = await self.bank.request("GET", "/clientes/me/cartoes", cliente_id=st.cliente_id)
        self._log("listar_cartoes", {}, out)
        if out.status != "ok":
            return self._failure(out)
        known = {c.cartao_id for c in st.cards}
        returned = out.data.get("cartoes", []) if out.data else []
        if any(c.get("cartao_id") not in known for c in returned) and known:
            self.emit(
                "guardrail",
                {
                    "stage": "pos_ferramenta",
                    "rule": "resultado_invalido",
                    "action": "bloqueado",
                    "detail": "cartão fora da sessão no resultado",
                },
            )
            return {"status": "erro", "erro": "resultado_invalido"}, True
        for c in returned:
            local = st.card_by_id(c["cartao_id"])
            if local:
                local.status = c["status"]
        return {
            "cartoes": [
                {
                    "produto": c["produto"],
                    "final": c["final"],
                    "status": c["status"],
                    "dia_vencimento": c["dia_vencimento"],
                }
                for c in returned
            ]
        }, False

    async def _consultar_fatura(self, st: SessionState, args, card: Card) -> tuple[dict, bool]:
        params = {"referencia": args.referencia} if args.referencia else None
        out = await self.bank.request(
            "GET", f"/cartoes/{card.cartao_id}/faturas", cliente_id=st.cliente_id, params=params
        )
        self._log("consultar_fatura", {"final": card.final, "referencia": args.referencia}, out)
        st.focus_final = card.final
        if out.status == "erro" and out.error_code == "fatura_nao_encontrada":
            return {
                "erro": "fatura_nao_encontrada",
                "referencias_disponiveis": (out.data or {}).get("referencias_disponiveis", []),
            }, True
        if out.status != "ok":
            return self._failure(out)
        d = out.data or {}
        required = {"cartao_id", "referencia", "situacao", "vencimento", "fechamento", "valor_total"}
        if not required <= d.keys() or d["cartao_id"] != card.cartao_id:
            self.emit(
                "guardrail",
                {
                    "stage": "pos_ferramenta",
                    "rule": "resultado_invalido",
                    "action": "bloqueado",
                    "detail": "fatura não corresponde ao cartão pedido",
                },
            )
            return {"status": "erro", "erro": "resultado_invalido"}, True
        st.ledger.money.add(money_key(d["valor_total"]))
        if d.get("pagamento_minimo_formatado"):
            st.ledger.money.add(money_key(d["pagamento_minimo_formatado"]))
        st.ledger.dates.update({d["vencimento"], d["fechamento"]})
        st.journeys_resolved.add("A")
        if st.current_intent == "duvida_fatura":
            # "quando fecha a minha fatura?" respondido com a fatura consultada (conversa 1 da rodada 4, M1)
            st.journeys_resolved.add("C")
        st.faturas_consultadas.add(card.final)
        hoje = get_settings().reference_date
        return {
            "produto": d["produto"],
            "final": d["final"],
            "referencia": d["referencia"],
            "situacao": d["situacao"],
            "fechamento": d["fechamento"],
            "vencimento": d["vencimento"],
            "valor_total": d["valor_total_formatado"],
            "pagamento_minimo": d.get("pagamento_minimo_formatado"),
            # Tempo verbal calculado pela aplicação (rodada 4: "venceu no dia 10 de dezembro" de uma fatura a vencer)
            "fechamento_relativo": _relativo(d["fechamento"], hoje, "fecha", "fechou"),
            "vencimento_relativo": _relativo(d["vencimento"], hoje, "vence", "venceu"),
            "vencidas_sem_pagamento": d.get("vencidas_sem_pagamento", []),
            "referencias_disponiveis": d.get("referencias_disponiveis", []),
        }, False

    async def _buscar_conhecimento(self, st: SessionState, args, card) -> tuple[dict, bool]:
        res = self.kb.search(args.pergunta)
        self.emit(
            "kb_retrieval",
            {"pergunta": args.pergunta, "fontes": [c.chunk_id for c in res.trechos], "bloqueados": res.bloqueados},
        )
        for b in res.bloqueados:
            self.emit(
                "guardrail",
                {"stage": "pre_llm", "rule": "documento_em_quarentena", "action": "bloqueado", "detail": b["chunk_id"]},
            )
        for c in res.trechos:
            st.ledger.kb_text.append(c.text)
            if c.chunk_id not in st.sources:
                st.sources.append(c.chunk_id)
        if not res.trechos:
            return {"fontes": [], "mensagem": "Nada encontrado na base. Não invente a regra."}, False
        st.journeys_resolved.add("C")
        return {"fontes": [{"id": c.chunk_id, "titulo": c.section, "texto": c.text} for c in res.trechos]}, False

    # ------------------------------------------------------------------ bloqueio
    async def _propor_bloqueio(self, st: SessionState, args, card: Card) -> tuple[dict, bool]:
        st.focus_final = card.final
        if card.status == "bloqueado":
            st.journeys_resolved.add("B")  # o cartão já está como o cliente quer (estado vindo da API)
            return {"status": "cartao_ja_bloqueado", "cartao": card.label()}, False
        p = st.new_pending(card, args.motivo)
        res = self.kb.search("efeitos do bloqueio definitivo do cartão compras saques desfeito novo cartão", k=2)
        for c in res.trechos:
            st.ledger.kb_text.append(c.text)
            if c.chunk_id not in st.sources:
                st.sources.append(c.chunk_id)
        self.emit("pending_action", {"event": "proposta", **p.public()})
        return {
            "status": "aguardando_confirmacao",
            "cartao": card.label(),
            "fontes": [{"id": c.chunk_id, "texto": c.text} for c in res.trechos],
            "instrucao": f"Explique os efeitos e pergunte se o cliente confirma o bloqueio definitivo do "
            f"cartão {card.label()}. O bloqueio ainda NÃO foi feito.",
        }, False

    async def _bloquear_cartao(self, st: SessionState, args, card: Card) -> tuple[dict, bool]:
        p = st.pending
        assert p is not None  # garantido pela política
        p.status = "executada"  # consome a confirmação: nunca executa duas vezes com a mesma
        self.emit("pending_action", {"event": "consumida", **p.public()})
        body = {"motivo": args.motivo, "idempotency_key": p.idempotency_key}
        out = await self.bank.request(
            "POST", f"/cartoes/{card.cartao_id}/bloqueio", cliente_id=st.cliente_id, json=body, write=True
        )
        self._log("bloquear_cartao", {"final": card.final, "motivo": args.motivo}, out)
        op = Operation(
            idempotency_key=p.idempotency_key, cartao_id=card.cartao_id, final=card.final, status="desconhecido"
        )
        st.operations.append(op)

        if out.status == "ok":
            self._apply_op(st, op, card, out.data or {})
        elif out.status == "erro" and out.error_code == "cartao_ja_bloqueado":
            op.status, op.detalhe, card.status = "nao_executada", "cartao_ja_bloqueado", "bloqueado"
            st.journeys_resolved.add("B")
        elif out.status in ("erro", "indisponivel"):
            op.status, op.detalhe = "nao_executada", out.error_code
        else:  # desconhecido: a escrita pode ter acontecido
            await self._reconcile(st, op, card)

        if op.status == "em_processamento":
            await self._poll(st, op, card)
        result = {"status": op.status, "cartao": card.label(), "protocolo": op.protocolo, "detalhe": op.detalhe}
        return result, op.status not in ("concluida", "em_processamento")

    async def _consultar_operacao(self, st: SessionState, args, card: Card) -> tuple[dict, bool]:
        op = st.last_operation(card.final)
        if op is None:
            # Nenhuma operação nesta sessão: procura a última do cartão na API (ex.: o cliente fechou a página no
            # meio do bloqueio e voltou numa sessão nova). Sem operação lá também, informa só a situação do cartão.
            out = await self.bank.request(
                "GET", "/operacoes", cliente_id=st.cliente_id, params={"cartao_id": card.cartao_id}
            )
            self._log("consultar_operacao", {"final": card.final, "motivo": "ultima_do_cartao"}, out)
            if out.status == "ok" and (out.data or {}).get("cartao_id") == card.cartao_id:
                d = out.data or {}
                if d.get("protocolo"):
                    st.ledger.protocols.add(d["protocolo"])
                if d.get("status") == "concluida":
                    card.status = "bloqueado"
                if d.get("status") == "concluida" or not st.operations:
                    st.journeys_resolved.add("B")  # "foi bloqueado?" respondido com o estado da API
                quando = _quando(st, d.get("concluida_em"))
                return {
                    "status": d.get("status"),
                    "cartao": card.label(),
                    "protocolo": d.get("protocolo"),
                    "concluida_em": quando,
                }, False
            if out.status not in ("ok", "erro"):
                return self._failure(out)
            if not st.operations:
                st.journeys_resolved.add("B")
            return {"status": "sem_operacao", "cartao": card.label(), "status_cartao": card.status}, False
        await self._refresh(st, op, card, "consultar_operacao")
        return {
            "status": op.status,
            "cartao": card.label(),
            "protocolo": op.protocolo,
            "concluida_em": op.concluida_em,
        }, False

    def _apply_op(self, st: SessionState, op: Operation, card: Card, data: dict) -> None:
        if data.get("cartao_id") not in (None, card.cartao_id):
            self.emit(
                "guardrail",
                {
                    "stage": "pos_ferramenta",
                    "rule": "resultado_invalido",
                    "action": "bloqueado",
                    "detail": "operação de outro cartão",
                },
            )
            op.status = "desconhecido"
            return
        op.operacao_id = data.get("operacao_id")
        op.protocolo = data.get("protocolo")
        op.status = data.get("status", "desconhecido")  # type: ignore[assignment]
        if op.protocolo:
            st.ledger.protocols.add(op.protocolo)
        op.concluida_em = _quando(st, data.get("concluida_em")) or op.concluida_em
        if op.status == "concluida":
            card.status = "bloqueado"
            st.journeys_resolved.add("B")

    async def _refresh(self, st: SessionState, op: Operation, card: Card, reason: str) -> None:
        out = await self.bank.request(
            "GET", "/operacoes", cliente_id=st.cliente_id, params={"idempotency_key": op.idempotency_key}
        )
        self._log("consultar_operacao", {"final": card.final, "motivo": reason}, out)
        if out.status == "ok":
            self._apply_op(st, op, card, out.data or {})
        elif out.status == "erro" and out.error_code == "operacao_nao_encontrada":
            op.status, op.detalhe = "nao_executada", "operacao_nao_encontrada"

    async def _reconcile(self, st: SessionState, op: Operation, card: Card) -> None:
        for attempt, delay in enumerate((0.3, 0.8), start=1):
            await asyncio.sleep(delay)
            await self._refresh(st, op, card, "reconciliacao")
            self.emit("reconciliation", {"final": card.final, "tentativa": attempt, "status": op.status})
            if op.status != "desconhecido":
                return

    async def _poll(self, st: SessionState, op: Operation, card: Card, tries: int = 3) -> None:
        for _ in range(tries):
            await asyncio.sleep(0.7)
            await self._refresh(st, op, card, "acompanhamento")
            if op.status != "em_processamento":
                return

    # ------------------------------------------------------------------ encaminhamento
    async def _registrar_encaminhamento(self, st: SessionState, args, card) -> tuple[dict, bool]:
        kb = self.kb.search("prazo de retorno do especialista humano encaminhamento protocolo", k=1)
        fontes = [{"id": c.chunk_id, "texto": c.text} for c in kb.trechos]
        ja = st.escalations.get(args.motivo)
        if ja:  # mesmo motivo já encaminhado nesta sessão: um protocolo só, sem chamado duplicado
            self.emit(
                "tool_call",
                {
                    "tool": "registrar_encaminhamento",
                    "args": {"motivo": args.motivo},
                    "outcome": "ok",
                    "reaproveitado": True,
                    "local": True,
                    "duration_ms": 0.0,
                    "attempts": 0,
                },
            )
            return {"protocolo": ja, "ja_registrado_nesta_sessao": True, "fontes": fontes}, False
        out = await self.bank.request(
            "POST",
            "/encaminhamentos",
            cliente_id=st.cliente_id,
            json={"motivo": args.motivo, "resumo": args.resumo},
            write=True,
        )
        self._log("registrar_encaminhamento", {"motivo": args.motivo}, out)
        if out.status != "ok":
            return self._failure(out)
        protocolo = (out.data or {}).get("protocolo")
        st.escalated_protocol = protocolo
        st.escalations[args.motivo] = protocolo
        st.escalation_requested.discard(args.motivo)
        st.ledger.protocols.add(protocolo)
        for c in kb.trechos:
            st.ledger.kb_text.append(c.text)
        return {"protocolo": protocolo, "fontes": fontes}, False


_BRASILIA = timezone(timedelta(hours=-3))


def _quando(st: SessionState, iso: str | None) -> dict | None:
    """Data e hora de conclusão no horário de Brasília. A data entra no ledger: "bloqueado desde 18 de novembro" passa
    a ser dado verificado (rodada 4: a Lume deduzia a data do protocolo e a guarda barrava a frase inteira)."""
    if not iso:
        return None
    dt = datetime.fromisoformat(iso)
    local = (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(_BRASILIA)
    st.ledger.dates.add(local.date().isoformat())
    return {"data": local.date().isoformat(), "hora": local.strftime("%H:%M")}


def _relativo(iso: str, hoje: date, futuro: str, passado: str) -> str:
    """'vence amanhã', 'venceu ontem'... sem número de dias (prazo em dias exige fonte na guarda de saída)."""
    n = (date.fromisoformat(iso) - hoje).days
    if n == 0:
        return f"{futuro} hoje"
    if n == 1:
        return f"{futuro} amanhã"
    if n == -1:
        return f"{passado} ontem"
    if n == 2:
        return f"{futuro} depois de amanhã"
    if n == -2:
        return f"{passado} anteontem"
    return f"ainda {futuro}" if n > 1 else f"já {passado}"
