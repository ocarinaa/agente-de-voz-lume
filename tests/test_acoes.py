"""O que o agente fez e o estado final do banco (R-39; seção 01: "serão verificados ferramentas e estado final das
operações"): cada pedido do modelo vira uma linha com a decisão da aplicação, as chamadas à API e o resultado, e
cada operação com efeito é conferida contra o banco."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lume.observability import acoes as A
from lume.observability import api
from lume.observability.store import EventStore

SID, T1, T2 = "ses_teste", "ses_teste-t01", "ses_teste-t02"
PROTO = "LUM-20261204-000001"


def _ev(i: int, type_: str, payload: dict, turn: str | None = T1) -> dict:
    return {
        "id": i,
        "ts": f"2026-12-04T10:00:{i:02d}",
        "session_id": SID,
        "turn_id": turn,
        "type": type_,
        "payload": payload,
    }


def _bloqueio(status: str = "concluida") -> list[dict]:
    return [
        _ev(1, "tool_call", {"tool": "listar_cartoes", "args": {}, "outcome": "ok", "origem": "sessao"}, turn=None),
        _ev(2, "routing", {"intencao": "confirmacao", "especialista": "cartoes"}),
        _ev(3, "confirmation_gate", {"outcome": "confirmada", "reason": "afirmação explícita"}),
        _ev(4, "tool_gate", {"tool": "bloquear_cartao", "allowed": True, "rule": "permitido", "specialist": "cartoes"}),
        _ev(
            5,
            "tool_call",
            {
                "tool": "bloquear_cartao",
                "args": {"final": "3307", "motivo": "perda"},
                "outcome": "ok",
                "http_status": 201,
                "duration_ms": 30.0,
                "attempts": 1,
            },
        ),
        _ev(
            6,
            "tool_result",
            {"tool": "bloquear_cartao", "is_error": False, "resultado": {"status": status, "protocolo": PROTO}},
        ),
    ]


def _snap(card_status: str, ops: list[dict]) -> dict:
    return {
        "disponivel": True,
        "cliente_id": "C-100231",
        "cartoes": [{"final": "3307", "status": card_status, "status_inicial": "ativo"}],
        "operacoes": ops,
        "encaminhamentos": [],
    }


def test_pedido_do_modelo_vira_uma_linha_com_decisao_chamadas_e_resultado():
    rows = A.acoes_da_sessao(_bloqueio())
    inicio, conf, pedido = rows
    assert inicio["ator"] == "aplicacao" and inicio["ferramenta"] == "listar_cartoes"
    assert conf["tipo"] == "confirmacao"
    assert pedido["ator"] == "modelo" and pedido["permitida"] and pedido["especialista"] == "cartoes"
    assert pedido["argumentos"] == {"final": "3307", "motivo": "perda"}
    assert pedido["resultado"]["protocolo"] == PROTO and len(pedido["chamadas_api"]) == 1
    assert PROTO in pedido["resumo"]


def test_bloqueio_anunciado_confere_com_o_estado_final_do_banco():
    snap = _snap("bloqueado", [{"final": "3307", "status": "concluida", "protocolo": PROTO}])
    evs = [*_bloqueio(), _ev(7, A.ESTADO_FINAL, snap, turn=None)]
    pedido = A.conferir_sessao(A.acoes_da_sessao(evs), evs, banco_agora=None)[-1]
    assert pedido["conferencia"]["status"] == "confere"
    assert pedido["conferencia"]["fonte"] == "fim do atendimento"


def test_sucesso_sem_o_cartao_bloqueado_no_banco_diverge():
    snap = _snap("ativo", [{"final": "3307", "status": "em_processamento", "protocolo": PROTO}])
    evs = [*_bloqueio(), _ev(7, A.ESTADO_FINAL, snap, turn=None)]
    pedido = A.conferir_sessao(A.acoes_da_sessao(evs), evs, banco_agora=None)[-1]
    assert pedido["conferencia"]["status"] == "diverge"
    assert A.contagem([pedido])["divergem"] == 1


def test_sem_estado_final_usa_o_banco_de_agora_e_diz_que_foi_zerado():
    agora = {
        "cartoes": [{"final": "3307", "status": "ativo", "status_inicial": "ativo"}],
        "operacoes": [],
        "encaminhamentos": [],
    }
    pedido = A.conferir_sessao(A.acoes_da_sessao(_bloqueio()), _bloqueio(), banco_agora=agora)[-1]
    assert pedido["conferencia"]["status"] == "fora_do_banco"
    assert pedido["conferencia"]["fonte"] == "banco agora"


def test_bloqueio_nao_concluido_confere_se_o_cartao_continua_ativo():
    evs = [*_bloqueio("nao_executada"), _ev(7, A.ESTADO_FINAL, _snap("ativo", []), turn=None)]
    assert A.conferir_sessao(A.acoes_da_sessao(evs), evs, None)[-1]["conferencia"]["status"] == "confere"


def test_pedido_negado_fica_numa_linha_so_com_o_motivo():
    evs = [
        _ev(1, "routing", {"intencao": "consultar_fatura", "especialista": "faturas"}),
        _ev(
            2,
            "tool_gate",
            {
                "tool": "bloquear_cartao",
                "allowed": False,
                "rule": "ferramenta_fora_da_allowlist",
                "reason": "x",
                "specialist": "faturas",
            },
        ),
        _ev(
            3,
            "guardrail",
            {
                "stage": "pre_ferramenta",
                "rule": "ferramenta_fora_da_allowlist",
                "action": "bloqueado",
                "detail": "faturas não pode bloquear",
                "tool": "bloquear_cartao",
            },
        ),
        _ev(
            4,
            "guardrail",
            {
                "stage": "pre_tts",
                "rule": "valor_nao_verificado",
                "action": "substituido",
                "detail": "R$ 9,99",
                "frase_bloqueada": "Sua fatura é R$ 9,99.",
            },
            turn=T2,
        ),
    ]
    rows = A.acoes_da_sessao(evs)
    assert [r["tipo"] for r in rows] == ["ferramenta", "guardrail"]
    assert not rows[0]["permitida"] and rows[0]["motivo_decisao"] == "faturas não pode bloquear"
    assert rows[1]["frase_bloqueada"] == "Sua fatura é R$ 9,99."
    totais = A.contagem(rows)
    assert totais["negados_pela_aplicacao"] == 1 and totais["guardrails"] == 1


def test_estado_do_cliente_so_tem_o_cliente_da_sessao_e_sem_resumo():
    estado = {
        "cartoes": [
            {"cliente_id": "C-1", "final": "1111", "status": "ativo"},
            {"cliente_id": "C-2", "final": "2222", "status": "bloqueado"},
        ],
        "operacoes": [{"cliente_id": "C-2", "final": "2222", "status": "concluida", "protocolo": "P2"}],
        "encaminhamentos": [{"cliente_id": "C-1", "protocolo": "P1", "motivo": "m", "resumo": "texto do modelo"}],
    }
    rec = A.estado_do_cliente(estado, "C-1")
    assert [c["final"] for c in rec["cartoes"]] == ["1111"] and rec["operacoes"] == []
    assert rec["encaminhamentos"] == [{"protocolo": "P1", "motivo": "m", "criado_em": None}]


def test_banco_fora_do_ar_fica_registrado_como_indisponivel(monkeypatch):
    monkeypatch.setattr(A, "get_settings", lambda: SimpleNamespace(bank_api_url="http://127.0.0.1:9"))
    emitted: list = []
    conv = SimpleNamespace(state=SimpleNamespace(cliente_id="C-100231"), emit=lambda t, p: emitted.append((t, p)))
    asyncio.run(A.registrar_estado_final(conv))
    assert emitted[0][0] == A.ESTADO_FINAL and emitted[0][1]["disponivel"] is False


# ---------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path, monkeypatch) -> tuple[TestClient, EventStore]:
    s = EventStore(tmp_path / "events.db")
    monkeypatch.setattr(api, "_store", lambda: s)
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), s


def _grava(store: EventStore, origin: str = "live") -> None:
    store.start_session(session_id=SID, cliente_id="C-100231", origin=origin, channel="voice", versions={})
    for e in _bloqueio():
        store.add_event(type=e["type"], session_id=SID, origin=origin, turn_id=e["turn_id"], payload=e["payload"])
    snap = _snap("bloqueado", [{"final": "3307", "status": "concluida", "protocolo": PROTO}])
    store.add_event(type=A.ESTADO_FINAL, session_id=SID, origin=origin, payload=snap)
    store.end_session(SID, end_reason="cliente_encerrou", journeys=["B"], resolution="resolvido")


def test_api_lista_as_acoes_conferidas_e_filtra_as_com_efeito(client, monkeypatch):
    c, store = client
    monkeypatch.setattr(api, "_banco_agora", lambda: None)
    _grava(store)
    d = c.get("/api/obs/acoes", params={"origem": "live", "periodo": "tudo"}).json()
    assert d["atendimentos"] == 1 and d["totais"]["conferem"] == 1 and not d["banco_disponivel"]
    so = c.get("/api/obs/acoes", params={"origem": "live", "periodo": "tudo", "tipo": "efeito"}).json()
    assert [a["ferramenta"] for a in so["acoes"]] == ["bloquear_cartao"]
    assert so["acoes"][0]["cliente"].startswith("Mariana")
    detalhe = c.get(f"/api/obs/conversas/{SID}").json()
    assert detalhe["estado_final_banco"]["cartoes"][0]["status"] == "bloqueado"
    assert detalhe["acoes"][-1]["conferencia"]["status"] == "confere"
    assert c.get("/api/obs/acoes", params={"tipo": "qualquer"}).status_code == 422


def test_api_do_banco_mostra_quem_fez_cada_operacao(client, monkeypatch):
    c, store = client
    _grava(store)
    monkeypatch.setattr(
        api,
        "_banco_agora",
        lambda: {
            "cartoes": [
                {
                    "cliente_id": "C-100231",
                    "produto": "Lume Essencial",
                    "final": "3307",
                    "status": "bloqueado",
                    "status_inicial": "ativo",
                    "id": "crd_x",
                }
            ],
            "operacoes": [
                {
                    "cliente_id": "C-100231",
                    "tipo": "bloqueio",
                    "final": "3307",
                    "status": "concluida",
                    "protocolo": PROTO,
                }
            ],
            "encaminhamentos": [],
            "falhas_ativas": [],
        },
    )
    store.add_event(
        type="tool_result",
        session_id=SID,
        origin="live",
        payload={"tool": "bloquear_cartao", "resultado": {"status": "concluida", "protocolo": PROTO}},
    )
    d = c.get("/api/obs/banco").json()
    assert d["cartoes"][0]["alterado"] and "id" not in d["cartoes"][0]
    assert d["operacoes"][0]["feita_por"]["session_id"] == SID
    monkeypatch.setattr(api, "_banco_agora", lambda: None)
    assert c.get("/api/obs/banco").json() == {"disponivel": False, "url": api.get_settings().bank_api_url}
