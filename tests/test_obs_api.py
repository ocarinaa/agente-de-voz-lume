"""API da Observabilidade no app web (R-37…R-41): populações separadas, ausente ≠ zero, curadoria separada da
avaliação automática, áudio restrito à pasta e senha opcional."""

from __future__ import annotations

import base64
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lume.config import get_settings
from lume.observability import api
from lume.observability.store import EventStore, utcnow

V = {"agent_version": "1.2.0", "prompt_version": "p-x", "kb_version": "kb-x"}


@pytest.fixture
def store(tmp_path, monkeypatch) -> EventStore:
    s = EventStore(tmp_path / "events.db")
    monkeypatch.setattr(api, "_store", lambda: s)
    return s


@pytest.fixture
def client(store) -> TestClient:
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def _session(store: EventStore, sid: str, origin: str, resolution: str = "resolvido", journeys=("A",)) -> None:
    store.start_session(session_id=sid, cliente_id="C-100231", origin=origin, channel="voice", versions=V)
    store.add_event(type="user_utterance", session_id=sid, origin=origin, turn_id=f"{sid}-t01", payload={})
    store.add_event(
        type="tool_call",
        session_id=sid,
        origin=origin,
        turn_id=f"{sid}-t01",
        payload={"tool": "consultar_fatura", "outcome": "ok", "duration_ms": 120.0, "args": {"final": "4821"}},
    )
    store.add_event(type="turn_end", session_id=sid, origin=origin, turn_id=f"{sid}-t01", payload={"completed": True})
    store.end_session(sid, end_reason="cliente_encerrou", journeys=list(journeys), resolution=resolution)


def _eval(store: EventStore, run_id: str, sid: str, status: str, dims: dict, started: str | None = None) -> None:
    store.execute(
        "INSERT INTO eval_runs (run_id, started_at, label, evaluator_version) VALUES (?,?,?,?)",
        (run_id, started or utcnow(), run_id, "1.3.0"),
    )
    store.execute(
        "INSERT INTO eval_scenarios (run_id, scenario_id, session_id, categoria, caminho, multiturno, global_status,"
        " criticas, dimensoes) VALUES (?,?,?,?,?,?,?,?,?)",
        (run_id, "J01", sid, "jornada", "audio", 0, status, "[]", json.dumps(dims)),
    )


def test_uma_origem_por_vez_e_ausente_nao_vira_zero(store, client):
    _session(store, "ses_live", "live")
    _session(store, "ses_eval1", "eval")
    _session(store, "ses_eval2", "eval", resolution="encaminhado", journeys=("encaminhamento",))

    live = client.get("/api/obs/visao-geral", params={"origem": "live", "periodo": "tudo"}).json()
    assert live["indicadores"]["sessoes"] == 1
    assert live["filtro"]["origem_rotulo"] == "Ao vivo"
    # nenhum turno medido no navegador: p95 é ausente (null), nunca 0
    assert live["indicadores"]["tempos_ms"]["primeira_resposta_util"] == {
        "n": 0,
        "p50": None,
        "p95": None,
        "censurados": {"sem_medicao": 1},
    }
    assert live["qualidade"]["taxa_aprovacao"] is None  # nenhuma conversa avaliada ≠ 0 %

    ev = client.get("/api/obs/visao-geral", params={"origem": "eval", "periodo": "tudo"}).json()
    assert ev["indicadores"]["sessoes"] == 2
    assert ev["indicadores"]["resolucao"]["taxa_resolvido"] == 0.5
    assert ev["ferramentas"] == {
        "chamadas": 2,
        "por_desfecho": {"sucesso": 2, "erro": 0, "timeout": 0, "desconhecido": 0},
        "taxa_sucesso": 1.0,
    }
    assert sum(p["atendimentos"] for p in ev["volume"]["serie"]) == 2
    assert {c["session_id"] for c in ev["conversas"]} == {"ses_eval1", "ses_eval2"}

    jornada = client.get("/api/obs/conversas", params={"origem": "eval", "periodo": "tudo", "jornada": "A"}).json()
    assert [c["session_id"] for c in jornada["conversas"]] == ["ses_eval1"]


def test_visao_geral_usa_a_avaliacao_mais_recente_de_cada_conversa(store, client):
    _session(store, "ses_eval1", "eval")
    _eval(
        store, "run_antes", "ses_eval1", "reprovado", {"intencao_roteamento": "reprovado"}, "2026-12-03T10:00:00+00:00"
    )
    _eval(store, "run_reav", "ses_eval1", "aprovado", {"intencao_roteamento": "aprovado"}, "2026-12-03T11:00:00+00:00")
    q = client.get("/api/obs/visao-geral", params={"origem": "eval", "periodo": "tudo"}).json()["qualidade"]
    assert q == {"avaliadas": 1, "aprovadas": 1, "taxa_aprovacao": 1.0, "falhas_criticas": 0}


def test_revisao_humana_fica_separada_e_mostra_divergencia(store, client):
    _session(store, "ses_eval1", "eval")
    _eval(store, "run_x", "ses_eval1", "aprovado", {"experiencia_voz": "aprovado"})
    body = {
        "reviewer": "Revisora",
        "dimension": "experiencia_voz",
        "verdict": "reprovado",
        "naturalidade": 2,
        "estabilidade_voz": 4,
        "comment": "cartão 4111 1111 1111 1111 lido em voz alta no turno 2",
    }
    out = client.post("/api/obs/conversas/ses_eval1/revisoes", json=body).json()["revisoes_humanas"]
    assert out[0]["verdict"] == "reprovado" and out[0]["automatico"] == "aprovado" and out[0]["diverge"] is True
    assert "4111" not in out[0]["comment"]  # o comentário também passa pela máscara
    # a avaliação automática original continua intacta
    detail = client.get("/api/obs/conversas/ses_eval1").json()
    assert detail["avaliacao_automatica"]["execucoes"][0]["global"] == "aprovado"
    assert client.get("/api/obs/curadoria").json()["revisadas"] == 1

    bad = body | {"dimension": "inventada"}
    assert client.post("/api/obs/conversas/ses_eval1/revisoes", json=bad).status_code == 422
    assert client.post("/api/obs/conversas/nao_existe/revisoes", json=body).status_code == 404


def test_audio_so_dentro_da_pasta_de_audio(store, client):
    (get_settings().audio_dir / "teste_obs_api.wav").write_bytes(b"RIFF")
    try:
        assert client.get("/api/obs/audio/teste_obs_api.wav").status_code == 200
        assert client.get("/api/obs/audio/..%2F..%2F.env").status_code == 404
        assert client.get("/api/obs/audio/../events.db").status_code == 404
    finally:
        (get_settings().audio_dir / "teste_obs_api.wav").unlink()


def test_senha_do_painel_protege_a_api(store, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "dashboard_password", "segredo-de-teste")
    assert client.get("/api/obs/filtros").status_code == 401
    wrong = base64.b64encode(b"x:errada").decode()
    assert client.get("/api/obs/filtros", headers={"Authorization": f"Basic {wrong}"}).status_code == 401
    right = base64.b64encode(b"x:segredo-de-teste").decode()
    assert client.get("/api/obs/filtros", headers={"Authorization": f"Basic {right}"}).status_code == 200
