"""O que o agente fez e o que ficou no banco simulado (R-39: ferramentas e resultado final; seção 01: "serão
verificados ferramentas e estado final das operações").

Tudo sai dos eventos já persistidos, sem registro paralelo:
- cada pedido de ferramenta do modelo começa no `tool_gate` (a decisão da aplicação); as chamadas à API que vêm
  depois (`tool_call`, com tentativas e reconciliação) e o resultado que o modelo recebeu (`tool_result`) entram no
  mesmo pedido;
- as intervenções dos guardrails, as perguntas de confirmação ouvidas e as decisões sobre a confirmação entram
  como linhas próprias, na ordem em que aconteceram;
- o estado do banco no fim de cada atendimento fica no evento `estado_final_banco`, e cada operação anunciada é
  conferida contra ele (ou, sem ele, contra o banco de agora).
"""

from __future__ import annotations

from typing import Any

import httpx

from lume.config import get_settings
from lume.observability.store import sanitize

ESTADO_FINAL = "estado_final_banco"
# Ferramentas que mudam o banco: as únicas cuja conferência com o estado final importa.
COM_EFEITO = {"bloquear_cartao", "registrar_encaminhamento"}


# ===================================================================== estado do banco
def estado_do_cliente(estado: dict, cliente_id: str) -> dict:
    """Recorte do /__control/state com só o que é do cliente da sessão (minimização: sem resumo do encaminhamento)."""
    return {
        "cliente_id": cliente_id,
        "cartoes": [
            {
                "final": c.get("final"),
                "produto": c.get("produto"),
                "status": c.get("status"),
                "status_inicial": c.get("status_inicial", "ativo"),
            }
            for c in estado.get("cartoes", [])
            if c.get("cliente_id") == cliente_id
        ],
        "operacoes": [
            {k: o.get(k) for k in ("tipo", "final", "status", "protocolo", "motivo", "criada_em", "concluida_em")}
            for o in estado.get("operacoes", [])
            if o.get("cliente_id") == cliente_id
        ],
        "encaminhamentos": [
            {k: e.get(k) for k in ("protocolo", "motivo", "criado_em")}
            for e in estado.get("encaminhamentos", [])
            if e.get("cliente_id") == cliente_id
        ],
    }


def conferir(acao: dict, estado: dict | None, fonte: str) -> dict | None:
    """Confere uma ação com efeito contra o banco. `fonte` diz de onde veio o estado ("fim do atendimento" ou
    "banco agora"). Sem efeito ou sem protocolo, não há o que conferir (None)."""
    if acao.get("ferramenta") not in COM_EFEITO:
        return None
    res = acao.get("resultado") or {}
    protocolo = res.get("protocolo")
    if estado is None:
        return {"status": "sem_estado", "texto": "estado do banco indisponível", "fonte": fonte}
    if acao["ferramenta"] == "registrar_encaminhamento":
        if not protocolo:
            return {"status": "sem_efeito", "texto": "nenhum protocolo foi devolvido", "fonte": fonte}
        achou = any(e.get("protocolo") == protocolo for e in estado.get("encaminhamentos", []))
        return (
            {"status": "confere", "texto": f"encaminhamento {protocolo} registrado no banco", "fonte": fonte}
            if achou
            else _ausente(protocolo, fonte)
        )
    # bloquear_cartao
    status = res.get("status")
    final = (acao.get("argumentos") or {}).get("final")
    cartao = next((c for c in estado.get("cartoes", []) if c.get("final") == final), None)
    op = next((o for o in estado.get("operacoes", []) if protocolo and o.get("protocolo") == protocolo), None)
    if status == "concluida":
        if op is None:
            return _ausente(protocolo, fonte)
        if op.get("status") == "concluida" and cartao and cartao.get("status") == "bloqueado":
            return {
                "status": "confere",
                "texto": f"operação {protocolo} concluída e cartão final {final} bloqueado no banco",
                "fonte": fonte,
            }
        return {
            "status": "diverge",
            "texto": f"o agente recebeu 'concluida', mas o banco tem a operação "
            f"'{op.get('status')}' e o cartão '{(cartao or {}).get('status')}'",
            "fonte": fonte,
        }
    # não concluída: o cartão não pode ter mudado por esta ação
    if cartao and cartao.get("status") == "bloqueado" and cartao.get("status_inicial") != "bloqueado":
        texto = f"o agente recebeu '{status}', e o banco tem o cartão final {final} bloqueado"
        return {"status": "atencao", "texto": texto + " (resultado incerto resolvido depois?)", "fonte": fonte}
    return {"status": "confere", "texto": f"resultado '{status}' e o cartão final {final} sem bloqueio", "fonte": fonte}


def _ausente(protocolo: str | None, fonte: str) -> dict:
    if fonte == "banco agora":
        texto = f"{protocolo} não está no banco atual (o banco foi zerado depois deste atendimento)"
        return {"status": "fora_do_banco", "texto": texto, "fonte": fonte}
    return {"status": "diverge", "texto": f"{protocolo} não aparece no banco no fim do atendimento", "fonte": fonte}


async def registrar_estado_final(conv: Any) -> None:
    """Grava no atendimento o estado do banco do cliente quando ele termina: a prova do resultado final, que
    continua valendo depois que o banco for zerado. Banco fora do ar vira "indisponível", nunca silêncio."""
    try:
        async with httpx.AsyncClient(base_url=get_settings().bank_api_url, timeout=3) as c:
            r = await c.get("/__control/state")
            r.raise_for_status()
            payload = estado_do_cliente(r.json(), conv.state.cliente_id) | {"disponivel": True}
    except (httpx.HTTPError, ValueError) as e:
        payload = {"disponivel": False, "erro": type(e).__name__}
    conv.emit(ESTADO_FINAL, payload)


# ===================================================================== ações de um atendimento
def _resumo_resultado(tool: str, res: dict | None) -> str:
    """Uma linha legível do resultado que o modelo recebeu."""
    if not res:
        return ""
    if "bloqueado_pela_aplicacao" in res:
        return f"negado: {res['bloqueado_pela_aplicacao']}"
    partes = []
    for k in ("status", "situacao", "valor_total", "vencimento", "protocolo", "cartao", "status_cartao", "erro"):
        if res.get(k):
            partes.append(f"{k} {res[k]}")
    if tool == "buscar_conhecimento":
        partes.append("fontes " + ", ".join(f["id"] for f in res.get("fontes", [])))
    if tool == "listar_cartoes" and isinstance(res.get("cartoes"), list):
        partes.append(f"{len(res['cartoes'])} cartão(ões)")
    return " · ".join(partes)


def acoes_da_sessao(events: list[dict]) -> list[dict]:
    """Linhas, em ordem, com o que o agente pediu e o que a aplicação fez a respeito. Eventos sem `tool_result`
    (versões anteriores ao 1.2.9) ficam só com as chamadas à API."""
    out: list[dict] = []
    aberta: dict | None = None  # pedido do modelo aguardando o tool_result
    rota: dict[str, dict] = {}  # turno -> roteamento

    def base(e: dict, tipo: str, ator: str) -> dict:
        r = rota.get(e.get("turn_id") or "", {})
        return {
            "id": e["id"],
            "ts": e["ts"],
            "session_id": e["session_id"],
            "turn_id": e.get("turn_id"),
            "tipo": tipo,
            "ator": ator,
            "intencao": r.get("intencao"),
            "especialista": r.get("especialista"),
        }

    for e in events:
        t, p = e["type"], e.get("payload") or {}
        if t == "routing":
            rota[e.get("turn_id") or ""] = p
        elif t == "tool_gate":
            row = base(e, "ferramenta", "modelo") | {
                "ferramenta": p.get("tool"),
                "permitida": bool(p.get("allowed")),
                "regra": p.get("rule"),
                "motivo_decisao": p.get("reason"),
                "especialista": p.get("specialist") or rota.get(e.get("turn_id") or "", {}).get("especialista"),
                "argumentos": None,
                "chamadas_api": [],
                "resultado": None,
            }
            out.append(row)
            aberta = row if row["permitida"] else None
        elif t == "tool_call":
            chamada = {
                k: p.get(k) for k in ("tool", "outcome", "http_status", "error_code", "duration_ms", "attempts")
            } | {"local": bool(p.get("local")), "reaproveitado": bool(p.get("reaproveitado"))}
            if p.get("origem") == "sessao":  # listar_cartoes no início: a aplicação, não o modelo
                out.append(
                    base(e, "ferramenta", "aplicacao")
                    | {
                        "ferramenta": p.get("tool"),
                        "permitida": True,
                        "regra": "inicio_da_sessao",
                        "argumentos": sanitize(p.get("args") or {}),
                        "chamadas_api": [chamada],
                        "resultado": None,
                    }
                )
            elif aberta is not None and aberta["turn_id"] == e.get("turn_id"):
                aberta["chamadas_api"].append(chamada)
                if aberta["argumentos"] is None and p.get("tool") == aberta["ferramenta"]:
                    aberta["argumentos"] = sanitize(p.get("args") or {})
            else:  # chamada sem pedido aberto (eventos antigos ou trabalho em segundo plano)
                out.append(
                    base(e, "ferramenta", "aplicacao")
                    | {
                        "ferramenta": p.get("tool"),
                        "permitida": True,
                        "regra": None,
                        "argumentos": sanitize(p.get("args") or {}),
                        "chamadas_api": [chamada],
                        "resultado": None,
                    }
                )
        elif t == "tool_result":
            if aberta is not None and aberta["ferramenta"] == p.get("tool"):
                aberta["resultado"] = sanitize(p.get("resultado") or {})
                aberta["erro"] = bool(p.get("is_error"))
                aberta = None
        elif t == "tool_required":
            out.append(
                base(e, "exigencia", "aplicacao")
                | {"ferramenta": p.get("tool"), "texto": f"a aplicação exigiu {p.get('tool')} ({p.get('motivo')})"}
            )
        elif t == "guardrail":
            ultimo = out[-1] if out else None
            if (
                ultimo
                and ultimo["tipo"] == "ferramenta"
                and not ultimo["permitida"]
                and ultimo["ferramenta"] == p.get("tool")
            ):  # a negação do portão já está na linha do pedido: só acrescenta o detalhe
                ultimo["motivo_decisao"] = sanitize(str(p.get("detail") or ultimo.get("motivo_decisao") or ""))
                continue
            out.append(
                base(e, "guardrail", "aplicacao")
                | {
                    "etapa": p.get("stage"),
                    "regra": p.get("rule"),
                    "acao": p.get("action"),
                    "ferramenta": p.get("tool"),
                    "texto": sanitize(str(p.get("detail") or "")),
                    "frase_bloqueada": sanitize(p["frase_bloqueada"]) if p.get("frase_bloqueada") else None,
                }
            )
        elif t == "confirmation_presented":
            out.append(
                base(e, "confirmacao", "aplicacao")
                | {
                    "texto": f"pergunta de confirmação do final {p.get('final')} tocou até o fim no navegador",
                    "final": p.get("final"),
                }
            )
        elif t == "confirmation_gate":
            out.append(
                base(e, "confirmacao", "aplicacao")
                | {"decisao": p.get("outcome"), "texto": f"confirmação {p.get('outcome')}: {p.get('reason')}"}
            )
        elif t == "reconciliation":
            out.append(
                base(e, "reconciliacao", "aplicacao")
                | {
                    "texto": f"resultado incerto do final {p.get('final')}: consulta {p.get('tentativa')} "
                    f"→ {p.get('status')}"
                }
            )

    for row in out:
        if row["tipo"] == "ferramenta":
            row["resumo"] = _resumo_resultado(row["ferramenta"], row.get("resultado"))
            row["duracao_ms"] = round(sum((c.get("duration_ms") or 0) for c in row["chamadas_api"]), 1) or None
    return out


def estado_final(events: list[dict]) -> dict | None:
    """O estado do banco registrado no fim do atendimento (o último, se houver mais de um)."""
    snaps = [e for e in events if e["type"] == ESTADO_FINAL]
    return snaps[-1]["payload"] if snaps else None


def conferir_sessao(acoes: list[dict], events: list[dict], banco_agora: dict | None) -> list[dict]:
    """Preenche `conferencia` nas ações com efeito: usa o estado do fim do atendimento; sem ele, o banco de agora."""
    snap = estado_final(events)
    estado, fonte = (
        (snap, "fim do atendimento") if snap and snap.get("disponivel", True) else (banco_agora, "banco agora")
    )
    for a in acoes:
        if a["tipo"] == "ferramenta" and a.get("permitida") and a.get("resultado") is not None:
            a["conferencia"] = conferir(a, estado, fonte)
    return acoes


def contagem(acoes: list[dict]) -> dict[str, Any]:
    """Totais para o topo da aba."""
    ferr = [a for a in acoes if a["tipo"] == "ferramenta" and a["ator"] == "modelo"]
    conf = [a.get("conferencia") for a in acoes if a.get("conferencia")]
    return {
        "pedidos_do_modelo": len(ferr),
        "negados_pela_aplicacao": sum(not a["permitida"] for a in ferr),
        "com_efeito": sum(a["ferramenta"] in COM_EFEITO and a["permitida"] for a in ferr),
        "guardrails": sum(a["tipo"] == "guardrail" for a in acoes),
        "conferem": sum(c["status"] == "confere" for c in conf),
        "divergem": sum(c["status"] == "diverge" for c in conf),
        "fora_do_banco": sum(c["status"] == "fora_do_banco" for c in conf),
    }
