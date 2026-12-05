"""Consumo e custo estimado por atendimento: quanto cada conversa gasta de modelo, de voz e de transcrição.

O enunciado não pede custo. O indicador existe para o negócio: o atendimento por voz não pode dar prejuízo.
Tudo vem dos eventos persistidos, e a regra de dado ausente é a mesma do metrics.py: ausente não vira zero.

Definições
- Tokens do modelo: soma do `usage` que o provedor devolve. Os especialistas gravam em `llm_call`; o roteador
  grava em `routing` (desde o agente 1.2.10). Roteamento por regras (sem chamar o modelo) não consome token.
  Sessão em que alguma chamada do roteador ao modelo não tem `usage` fica "sem o roteador": o custo dela é parcial
  e não entra na distribuição do custo completo.
- Caracteres de voz: caracteres enviados ao TTS (o texto falado, depois dos ajustes de pronúncia), só dos trechos
  gerados pela ElevenLabs. Trecho interrompido conta inteiro, porque o texto já foi enviado. Piper é local.
- Segundos de transcrição: duração do áudio da fala do cliente transcrita pelo Scribe. Whisper local: sem custo
  por uso (roda na GPU da máquina).
- Custo estimado (US$): consumo × preço de tabela configurado (`PRECO_*` no .env). É estimativa: o preço muda,
  plano por assinatura não cobra por uso e o provedor pode arredondar. Preço vazio = custo daquele item ausente.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lume.config import Settings
from lume.observability.metrics import dist, effort


@dataclass(frozen=True)
class Precos:
    """US$ por unidade de cobrança. None = preço não configurado (o custo daquele item sai ausente)."""

    llm_entrada_mtok: float | None
    llm_cache_mtok: float | None
    llm_saida_mtok: float | None
    tts_mil_caracteres: float | None
    stt_hora: float | None

    @classmethod
    def de(cls, s: Settings) -> Precos:
        return cls(
            llm_entrada_mtok=s.preco_llm_entrada_usd_mtok,
            # sem preço próprio, o token em cache custa como entrada comum (estimativa conservadora)
            llm_cache_mtok=s.preco_llm_cache_usd_mtok
            if s.preco_llm_cache_usd_mtok is not None
            else s.preco_llm_entrada_usd_mtok,
            llm_saida_mtok=s.preco_llm_saida_usd_mtok,
            tts_mil_caracteres=s.preco_tts_usd_mil_caracteres,
            stt_hora=s.preco_stt_usd_hora,
        )

    def publico(self) -> dict:
        return {
            "llm_entrada_usd_por_milhao": self.llm_entrada_mtok,
            "llm_cache_usd_por_milhao": self.llm_cache_mtok,
            "llm_saida_usd_por_milhao": self.llm_saida_mtok,
            "tts_usd_por_mil_caracteres": self.tts_mil_caracteres,
            "stt_usd_por_hora": self.stt_hora,
        }


def _tokens(usage: dict | None) -> tuple[int, int, int]:
    """(entrada total, entrada lida do cache, saída) no formato OpenAI/Cerebras ou Anthropic."""
    u = usage or {}
    if "prompt_tokens" in u or "completion_tokens" in u:
        cache = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        return int(u.get("prompt_tokens") or 0), int(cache), int(u.get("completion_tokens") or 0)
    cache = int(u.get("cache_read_input_tokens") or 0)
    entrada = int(u.get("input_tokens") or 0) + cache + int(u.get("cache_creation_input_tokens") or 0)
    return entrada, cache, int(u.get("output_tokens") or 0)


def _modelo() -> dict:
    return {"chamadas": 0, "entrada": 0, "cache": 0, "saida": 0}


def consumo(events: list[dict]) -> dict:
    """Soma o consumo de uma lista de eventos (uma sessão inteira ou um turno)."""
    c: dict[str, Any] = {
        "especialistas": _modelo(),
        "roteador": _modelo() | {"sem_registro": 0},
        "tts": {"caracteres": 0, "trechos": 0, "caracteres_locais": 0},
        "stt": {"segundos": 0.0, "falas": 0, "segundos_locais": 0.0},
    }
    for e in events:
        p, t = e["payload"], e["type"]
        if t == "llm_call" or (t == "routing" and p.get("source") == "llm"):
            alvo = c["especialistas"] if t == "llm_call" else c["roteador"]
            alvo["chamadas"] += 1
            if t == "routing" and not p.get("usage"):
                alvo["sem_registro"] += 1
                continue
            entrada, cache, saida = _tokens(p.get("usage"))
            alvo["entrada"] += entrada
            alvo["cache"] += cache
            alvo["saida"] += saida
        elif t == "tts":
            enviados = p.get("chars_enviados")
            if enviados is None:  # eventos antigos: texto_falado só existe quando difere do texto aprovado
                enviados = len(p["texto_falado"]) if p.get("texto_falado") else int(p.get("chars") or 0)
            if "elevenlabs" in (p.get("provider") or ""):
                c["tts"]["caracteres"] += enviados
                c["tts"]["trechos"] += 1
            else:
                c["tts"]["caracteres_locais"] += enviados
        elif t == "stt":
            seg = (p.get("audio_ms") or 0) / 1000
            if str(p.get("device") or "").startswith("elevenlabs"):
                c["stt"]["segundos"] += seg
                c["stt"]["falas"] += 1
            else:
                c["stt"]["segundos_locais"] += seg
    c["stt"]["segundos"] = round(c["stt"]["segundos"], 1)
    c["stt"]["segundos_locais"] = round(c["stt"]["segundos_locais"], 1)
    return c


def _mul(qtd: float, preco: float | None, por: float) -> float | None:
    return None if preco is None else qtd / por * preco


def _custo_modelo(m: dict, precos: Precos) -> float | None:
    partes = [
        _mul(m["entrada"] - m["cache"], precos.llm_entrada_mtok, 1e6),
        _mul(m["cache"], precos.llm_cache_mtok, 1e6),
        _mul(m["saida"], precos.llm_saida_mtok, 1e6),
    ]
    return None if any(x is None for x in partes) else sum(partes)  # type: ignore[arg-type]


def custo(c: dict, precos: Precos) -> dict:
    """Custo estimado em US$ por item. Item sem preço (ou o roteador sem registro) sai None.

    total: soma de todos os itens, só quando nenhum falta. piso: o mesmo sem o roteador, para as sessões gravadas
    antes do registro do roteador (o custo real é maior; o painel mostra as duas populações separadas).
    """
    completo = c["roteador"]["sem_registro"] == 0
    itens = {
        "especialistas": _custo_modelo(c["especialistas"], precos),
        "roteador": _custo_modelo(c["roteador"], precos) if completo else None,
        "voz": _mul(c["tts"]["caracteres"], precos.tts_mil_caracteres, 1000),
        "transcricao": _mul(c["stt"]["segundos"], precos.stt_hora, 3600),
    }
    sem_rot = [v for k, v in itens.items() if k != "roteador"]
    piso = None if any(v is None for v in sem_rot) else sum(sem_rot)  # type: ignore[arg-type]
    total = piso + itens["roteador"] if completo and piso is not None and itens["roteador"] is not None else None
    out = {k: (round(v, 6) if v is not None else None) for k, v in (itens | {"total": total, "piso": piso}).items()}
    return out | {"completo": completo}


def da_sessao(events: list[dict], precos: Precos) -> dict:
    c = consumo(events)
    return {"consumo": c, "custo_usd": custo(c, precos)}


def resumo(sessions: list[dict], events: dict[str, list[dict]], precos: Precos) -> dict:
    """Distribuições por atendimento (p50, p95, n) e os atendimentos mais caros, para o painel."""
    linhas, sem_conversa = [], 0
    for s in sessions:
        evs = events.get(s["session_id"], [])
        turnos = effort(evs)["turnos"]
        if not turnos:  # aberto e fechado sem nenhum turno do cliente (só a saudação): contado à parte
            sem_conversa += 1
            continue
        d = da_sessao(evs, precos)
        c, k = d["consumo"], d["custo_usd"]
        esp, rot = c["especialistas"], c["roteador"]
        linhas.append(
            {
                "session_id": s["session_id"],
                "cenario": s.get("scenario_id"),
                "inicio": s.get("started_at"),
                "turnos": turnos,
                "chamadas_modelo": esp["chamadas"] + rot["chamadas"],
                "tokens_especialistas": esp["entrada"] + esp["saida"],
                "tokens_cache_especialistas": esp["cache"],
                "tokens_entrada_especialistas": esp["entrada"],
                "tokens_roteador": rot["entrada"] + rot["saida"] if k["completo"] else None,
                "caracteres_voz": c["tts"]["caracteres"],
                "segundos_transcricao": c["stt"]["segundos"],
                "custo_usd": k,
                "custo_por_turno_usd": round(k["total"] / turnos, 6) if k["total"] is not None else None,
            }
        )
    completas = [r for r in linhas if r["custo_usd"]["completo"]]
    parciais = [r for r in linhas if not r["custo_usd"]["completo"]]

    def col(rows: list[dict], key: str) -> list[float]:
        return [r[key] for r in rows if r[key] is not None]

    def custo_col(rows: list[dict], item: str) -> list[float]:
        return [r["custo_usd"][item] for r in rows if r["custo_usd"][item] is not None]

    def soma(vals: list[float]) -> float | None:
        return round(sum(vals), 4) if vals else None

    entrada_esp = sum(r["tokens_entrada_especialistas"] for r in linhas)
    caras = sorted(linhas, key=lambda r: r["custo_usd"]["total"] or r["custo_usd"]["piso"] or 0, reverse=True)[:5]
    return {
        "precos": precos.publico(),
        "atendimentos": len(linhas),
        "sem_conversa": sem_conversa,
        "completos": len(completas),
        "sem_roteador": len(parciais),
        # custo completo só das sessões com o roteador registrado; as anteriores ao registro saem como PISO
        # (tudo menos o roteador), numa distribuição separada: as duas populações nunca se misturam
        "custo_total_usd": dist(custo_col(completas, "total")),
        "custo_piso_usd": dist(custo_col(parciais, "piso")),
        "custo_por_turno_usd": dist(col(completas, "custo_por_turno_usd")),
        "soma_total_usd": soma(custo_col(completas, "total")),
        "soma_piso_usd": soma(custo_col(parciais, "piso")),
        # composição: cada item com a população em que ele existe
        "itens_usd": {
            "especialistas": dist(custo_col(linhas, "especialistas")),
            "roteador": dist(custo_col(completas, "roteador")),
            "voz": dist(custo_col(linhas, "voz")),
            "transcricao": dist(custo_col(linhas, "transcricao")),
        },
        "tokens_especialistas": dist(col(linhas, "tokens_especialistas")),
        "tokens_roteador": dist(col(completas, "tokens_roteador")),
        "caracteres_voz": dist(col(linhas, "caracteres_voz")),
        "segundos_transcricao": dist(col(linhas, "segundos_transcricao")),
        "cache_fracao_especialistas": round(sum(r["tokens_cache_especialistas"] for r in linhas) / entrada_esp, 3)
        if entrada_esp
        else None,
        # composição do custo: soma por item numa população só (a completa, se houver; senão a sem o roteador)
        "composicao": {
            "populacao": "completos" if completas else "sem_roteador",
            "itens_usd": {
                k: soma(custo_col(completas or parciais, k))
                for k in ("especialistas", "roteador", "voz", "transcricao")
                if completas or k != "roteador"
            },
        },
        "mais_caros": caras,
    }
