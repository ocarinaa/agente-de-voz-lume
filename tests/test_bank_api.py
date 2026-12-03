"""API bancária simulada: dados do seed, posse de cartão, idempotência e falhas (R-05, R-06, R-23)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from lume.bank.app import create_app, fmt_brl

MARIANA = {"X-Cliente-Id": "C-100231"}
RAFAEL = {"X-Cliente-Id": "C-100587"}


@pytest.fixture
def api(tmp_path):
    return TestClient(create_app(db_path=str(tmp_path / "bank.db")))


def test_formato_brl():
    assert fmt_brl(234785) == "R$ 2.347,85"
    assert fmt_brl(15740) == "R$ 157,40"


def test_seed_um_cliente_com_dois_cartoes_outro_com_um(api):
    assert len(api.get("/clientes/me/cartoes", headers=MARIANA).json()["cartoes"]) == 2
    assert len(api.get("/clientes/me/cartoes", headers=RAFAEL).json()["cartoes"]) == 1


def test_fatura_atual_platinum_esta_fechada(api):
    r = api.get("/cartoes/crd_7Q2M9X/faturas", headers=MARIANA).json()
    assert r["referencia"] == "2026-12"
    assert r["situacao"] == "fechada"
    assert r["valor_total_formatado"] == "R$ 2.347,85"
    assert r["vencimento"] == "2026-12-10"
    assert r["fechamento"] == "2026-12-03"
    assert r["pagamento_minimo_formatado"] == "R$ 352,18"


def test_fatura_aberta_nao_tem_minimo(api):
    r = api.get("/cartoes/crd_3HK8PD/faturas", headers=MARIANA).json()
    assert r["situacao"] == "aberta"
    assert r["pagamento_minimo_formatado"] is None


def test_cartao_de_outro_cliente_e_nao_encontrado(api):
    r = api.get("/cartoes/crd_W5T1ZR/faturas", headers=MARIANA)
    assert r.status_code == 404
    assert r.json()["detail"]["erro"] == "cartao_nao_encontrado"


def test_bloqueio_idempotente_nao_duplica(api):
    body = {"motivo": "perda", "idempotency_key": "chave-0001"}
    r1 = api.post("/cartoes/crd_3HK8PD/bloqueio", json=body, headers=MARIANA)
    r2 = api.post("/cartoes/crd_3HK8PD/bloqueio", json=body, headers=MARIANA)
    assert r1.status_code == 201 and r1.json()["status"] == "concluida"
    assert r2.status_code == 200 and r2.json()["repetida"] is True
    assert r1.json()["protocolo"] == r2.json()["protocolo"]
    ops = api.get("/__control/state").json()["operacoes"]
    assert len(ops) == 1


def test_resposta_perdida_efetiva_e_consulta_recupera(api):
    api.put("/__control/faults", json=[{"endpoint": "bloquear_cartao", "mode": "lost_response", "delay_ms": 10}])
    body = {"motivo": "roubo", "idempotency_key": "chave-perdida-01"}
    r = api.post("/cartoes/crd_7Q2M9X/bloqueio", json=body, headers=MARIANA)
    assert r.status_code == 504  # o cliente não sabe o resultado...
    op = api.get("/operacoes", params={"idempotency_key": "chave-perdida-01"}, headers=MARIANA).json()
    assert op["status"] == "concluida"  # ...mas o efeito existe
    assert op["protocolo"].startswith("LUM-")


def test_indisponibilidade_nao_executa(api):
    api.put("/__control/faults", json=[{"endpoint": "bloquear_cartao", "mode": "error_503"}])
    body = {"motivo": "perda", "idempotency_key": "chave-503-0001"}
    assert api.post("/cartoes/crd_7Q2M9X/bloqueio", json=body, headers=MARIANA).status_code == 503
    r = api.get("/operacoes", params={"idempotency_key": "chave-503-0001"}, headers=MARIANA)
    assert r.status_code == 404
