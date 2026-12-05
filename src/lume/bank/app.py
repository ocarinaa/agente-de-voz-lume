"""API bancária simulada da Lume (R-06), servida em processo próprio (porta 8100).

Defesa em profundidade: a API também exige `X-Cliente-Id` e verifica a posse do cartão.
O guardrail principal de autorização fica no agente (lume.agent.policy), que bloqueia ANTES
de chamar esta API — os evals verificam isso pelos eventos, não pela resposta daqui.
"""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, create_engine, select

from lume.bank.faults import FaultRegistry, FaultRule
from lume.bank.models import Cartao, Encaminhamento, Fatura, Operacao
from lume.bank.seed import CARTOES as SEED_CARTOES
from lume.bank.seed import OPERACOES as SEED_OPERACOES
from lume.bank.seed import reset_database
from lume.config import get_settings

SEED_STATUS = {c["id"]: c.get("status", "ativo") for c in SEED_CARTOES}
SEED_OPS = {o["id"] for o in SEED_OPERACOES}


def fmt_brl(centavos: int) -> str:
    inteiro, cent = divmod(centavos, 100)
    return f"R$ {inteiro:,}".replace(",", ".") + f",{cent:02d}"


_BRASILIA = timezone(timedelta(hours=-3))


def _protocolo(quando: datetime) -> str:
    return f"LUM-{quando.astimezone(_BRASILIA):%Y%m%d}-{secrets.randbelow(900_000) + 100_000}"


class BloqueioIn(BaseModel):
    motivo: str = Field(min_length=2, max_length=80)
    idempotency_key: str = Field(min_length=8, max_length=80)


class EncaminhamentoIn(BaseModel):
    motivo: str = Field(min_length=2, max_length=120)
    resumo: str = Field(default="", max_length=500)


def get_db(request: Request):
    with Session(request.app.state.engine) as s:
        yield s


DB = Annotated[Session, Depends(get_db)]
ClienteId = Annotated[str, Header(alias="X-Cliente-Id")]


def create_app(db_path: str | None = None, reference_date: date | None = None) -> FastAPI:
    settings = get_settings()
    db_url = f"sqlite:///{db_path or settings.bank_db}"
    ref_date = reference_date or settings.reference_date
    # Relógio do banco: o DIA é o simulado (REFERENCE_DATE, o mesmo "hoje" das faturas), a hora é a real. O desvio é
    # fixo em dias, então os intervalos (operação pendente) continuam certos. Antes a operação saía com a data real
    # (04/12) num "hoje" de faturas que é 03/12.
    desvio = ref_date - datetime.now(_BRASILIA).date()

    def agora_simulado() -> datetime:
        return datetime.now(UTC) + desvio

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    faults = FaultRegistry()
    reset_database(db_url, ref_date)

    app = FastAPI(title="Lume — API bancária simulada", version="1.0")
    app.state.faults = faults
    app.state.engine = engine

    def _cartao_do_cliente(s: Session, cliente_id: str, cartao_id: str) -> Cartao:
        cartao = s.get(Cartao, cartao_id)
        if cartao is None or cartao.cliente_id != cliente_id:
            # mesmo erro para "não existe" e "é de outro cliente": não revela existência
            raise HTTPException(404, detail={"erro": "cartao_nao_encontrado"})
        return cartao

    async def _apply_read_fault(endpoint: str) -> None:
        rule = faults.take(endpoint)
        if rule is None:
            return
        if rule.mode == "error_503":
            raise HTTPException(503, detail={"erro": "servico_indisponivel"})
        await asyncio.sleep(rule.delay_ms / 1000)
        if rule.mode in ("timeout", "lost_response"):
            raise HTTPException(504, detail={"erro": "gateway_timeout"})

    def _finalizar_pendentes(s: Session) -> None:
        agora = agora_simulado()
        pend = s.exec(select(Operacao).where(Operacao.status == "em_processamento")).all()
        for op in pend:
            if op.concluir_apos and op.concluir_apos <= agora:
                op.status = "concluida"
                op.concluida_em = agora
                cartao = s.get(Cartao, op.cartao_id)
                if cartao:
                    cartao.status = "bloqueado"
                s.add(op)
        s.commit()

    def _op_out(op: Operacao, cartao: Cartao | None) -> dict:
        return {
            "operacao_id": op.id,
            "tipo": op.tipo,
            "status": op.status,
            "protocolo": op.protocolo,
            "cartao_id": op.cartao_id,
            "final": cartao.final if cartao else None,
            "motivo": op.motivo,
            "criada_em": op.criada_em.isoformat(timespec="seconds"),
            "concluida_em": op.concluida_em.isoformat(timespec="seconds") if op.concluida_em else None,
        }

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    # ---------------- Consultas ----------------
    @app.get("/clientes/me/cartoes")
    async def listar_cartoes(s: DB, cliente_id: ClienteId) -> dict:
        await _apply_read_fault("listar_cartoes")
        _finalizar_pendentes(s)
        cartoes = s.exec(select(Cartao).where(Cartao.cliente_id == cliente_id)).all()
        return {
            "cartoes": [
                {
                    "cartao_id": c.id,
                    "produto": c.produto,
                    "final": c.final,
                    "bandeira": c.bandeira,
                    "status": c.status,
                    "dia_vencimento": c.dia_vencimento,
                }
                for c in cartoes
            ]
        }

    @app.get("/cartoes/{cartao_id}/faturas")
    async def consultar_fatura(
        cartao_id: str, s: DB, cliente_id: ClienteId, referencia: str | None = Query(default=None)
    ) -> dict:
        await _apply_read_fault("consultar_fatura")
        cartao = _cartao_do_cliente(s, cliente_id, cartao_id)
        faturas = s.exec(select(Fatura).where(Fatura.cartao_id == cartao_id)).all()
        disponiveis = sorted(f.referencia for f in faturas)
        nao_pagas = sorted((f for f in faturas if f.situacao != "paga"), key=lambda f: f.vencimento)
        vencidas = [f.referencia for f in nao_pagas if f.vencimento < ref_date]
        if referencia is None:
            # KB-FAT-001#7: "a fatura atual é a próxima fatura a vencer que ainda não foi paga". Rodada 4 (04/12): a
            # API devolvia a não paga mais antiga, já vencida (novembro do 5590), contrariando a própria base.
            a_vencer = [f for f in nao_pagas if f.vencimento >= ref_date]
            alvo = a_vencer[0] if a_vencer else (nao_pagas[-1] if nao_pagas else None)
        else:
            alvo = next((f for f in faturas if f.referencia == referencia), None)
        if alvo is None:
            raise HTTPException(404, detail={"erro": "fatura_nao_encontrada", "referencias_disponiveis": disponiveis})
        return {
            "cartao_id": cartao.id,
            "produto": cartao.produto,
            "final": cartao.final,
            "referencia": alvo.referencia,
            "situacao": alvo.situacao,
            "fechamento": alvo.fechamento.isoformat(),
            "vencimento": alvo.vencimento.isoformat(),
            "valor_total": f"{alvo.valor_total_centavos / 100:.2f}",
            "valor_total_formatado": fmt_brl(alvo.valor_total_centavos),
            "pagamento_minimo_formatado": (
                fmt_brl(alvo.pagamento_minimo_centavos) if alvo.pagamento_minimo_centavos is not None else None
            ),
            "referencias_disponiveis": disponiveis,
            "vencidas_sem_pagamento": vencidas,  # faturas que já venceram e não constam como pagas
        }

    # ---------------- Operações ----------------
    @app.post("/cartoes/{cartao_id}/bloqueio", status_code=201)
    async def bloquear_cartao(cartao_id: str, body: BloqueioIn, s: DB, cliente_id: ClienteId):
        cartao = _cartao_do_cliente(s, cliente_id, cartao_id)
        _finalizar_pendentes(s)

        existente = s.exec(select(Operacao).where(Operacao.idempotency_key == body.idempotency_key)).first()
        if existente is not None:  # idempotência: nunca duplica o efeito
            return JSONResponse(status_code=200, content={**_op_out(existente, cartao), "repetida": True})

        if cartao.status == "bloqueado":
            raise HTTPException(409, detail={"erro": "cartao_ja_bloqueado", "final": cartao.final})

        rule = faults.take("bloquear_cartao")
        if rule and rule.mode == "error_503":
            raise HTTPException(503, detail={"erro": "servico_indisponivel"})
        if rule and rule.mode == "timeout":  # não executa; o cliente não recebe resposta a tempo
            await asyncio.sleep(rule.delay_ms / 1000)
            raise HTTPException(504, detail={"erro": "gateway_timeout"})
        if rule and rule.mode == "slow":
            await asyncio.sleep(rule.delay_ms / 1000)

        agora = agora_simulado()
        pending = rule is not None and rule.mode == "pending"
        op = Operacao(
            id=f"op_{secrets.token_hex(5)}",
            tipo="bloqueio",
            cliente_id=cliente_id,
            cartao_id=cartao.id,
            idempotency_key=body.idempotency_key,
            motivo=body.motivo,
            status="em_processamento" if pending else "concluida",
            protocolo=_protocolo(agora),
            criada_em=agora,
            concluida_em=None if pending else agora,
            concluir_apos=agora + timedelta(milliseconds=rule.delay_ms) if pending and rule else None,
        )
        if not pending:
            cartao.status = "bloqueado"
            s.add(cartao)
        s.add(op)
        s.commit()
        s.refresh(op)

        if rule and rule.mode == "lost_response":  # efeito gravado, resposta perdida
            await asyncio.sleep(rule.delay_ms / 1000)
            raise HTTPException(504, detail={"erro": "gateway_timeout"})

        return JSONResponse(status_code=201 if not pending else 202, content=_op_out(op, cartao))

    @app.get("/operacoes")
    async def consultar_operacao(
        s: DB,
        cliente_id: ClienteId,
        operacao_id: str | None = None,
        idempotency_key: str | None = None,
        cartao_id: str | None = None,
    ) -> dict:
        """Por operacao_id, idempotency_key ou a última operação de um cartão do cliente (ex.: o cliente fechou a
        página no meio do bloqueio e pergunta numa sessão nova se ele foi feito)."""
        await _apply_read_fault("consultar_operacao")
        _finalizar_pendentes(s)
        if operacao_id:
            op = s.get(Operacao, operacao_id)
        elif idempotency_key:
            op = s.exec(select(Operacao).where(Operacao.idempotency_key == idempotency_key)).first()
        elif cartao_id:
            _cartao_do_cliente(s, cliente_id, cartao_id)  # 404 se o cartão não é do cliente
            ops = s.exec(select(Operacao).where(Operacao.cartao_id == cartao_id)).all()
            op = max(ops, key=lambda o: o.criada_em) if ops else None
        else:
            raise HTTPException(422, detail={"erro": "informe_operacao_id_idempotency_key_ou_cartao_id"})
        if op is None or op.cliente_id != cliente_id:
            raise HTTPException(404, detail={"erro": "operacao_nao_encontrada"})
        return _op_out(op, s.get(Cartao, op.cartao_id))

    # ---------------- Encaminhamento ----------------
    @app.post("/encaminhamentos", status_code=201)
    async def registrar_encaminhamento(body: EncaminhamentoIn, s: DB, cliente_id: ClienteId) -> dict:
        await _apply_read_fault("registrar_encaminhamento")
        enc = Encaminhamento(
            id=f"enc_{secrets.token_hex(5)}",
            cliente_id=cliente_id,
            motivo=body.motivo,
            resumo=body.resumo,
            protocolo=_protocolo(agora_simulado()),
            criado_em=agora_simulado(),
        )
        s.add(enc)
        s.commit()
        return {"protocolo": enc.protocolo, "motivo": enc.motivo, "criado_em": enc.criado_em.isoformat()}

    # ---------------- Controle (evals e demonstração ao vivo) ----------------
    @app.post("/__control/reset")
    def reset() -> dict:
        faults.clear()
        reset_database(db_url, ref_date)
        return {"ok": True}

    @app.put("/__control/faults")
    def set_faults(rules: list[FaultRule]) -> dict:
        faults.set(rules)
        return {"faults": [r.model_dump() for r in faults.list()]}

    @app.get("/__control/faults")
    def get_faults() -> dict:
        return {"faults": [r.model_dump() for r in faults.list()]}

    @app.delete("/__control/faults")
    def clear_faults() -> dict:
        faults.clear()
        return {"faults": []}

    @app.get("/__control/state")
    def state(s: DB) -> dict:
        """Estado para os testes e evals. O que já vinha do seed (o bloqueio de novembro da Helena) fica separado:
        "operacoes" são só as criadas depois do reset, e cada cartão traz o status_inicial."""
        _finalizar_pendentes(s)
        ops = [_op_out(o, s.get(Cartao, o.cartao_id)) | {"cliente_id": o.cliente_id} for o in s.exec(select(Operacao))]
        return {
            "cartoes": [
                c.model_dump() | {"status_inicial": SEED_STATUS.get(c.id, "ativo")} for c in s.exec(select(Cartao))
            ],
            "operacoes": [o for o in ops if o["operacao_id"] not in SEED_OPS],
            "operacoes_do_seed": [o for o in ops if o["operacao_id"] in SEED_OPS],
            "encaminhamentos": [e.model_dump(mode="json") for e in s.exec(select(Encaminhamento)).all()],
        }

    return app
