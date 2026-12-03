"""Painel da Lume (R-37…R-41): operação, qualidade, detalhe da conversa e curadoria humana.

Rodar:  uv run lume painel      (ou: uv run streamlit run src/lume/dashboard.py)

Tudo aqui vem do SQLite gravado pela aplicação e pelos evals (data/runtime/events.db). Nenhum número é fixo.
As origens (ao vivo, replay, simulação, eval) aparecem sempre separadas. A revisão humana é gravada em
`human_reviews` e nunca altera o resultado automático.
"""

from __future__ import annotations

import hmac
import json
from datetime import UTC, date, datetime, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from lume.config import get_settings
from lume.evals.graders import FIRST_USEFUL_TARGET_MS, INTERRUPTION_TARGET_MS
from lume.evals.schema import DIMENSOES
from lume.observability.metrics import Filtro, compute, load_events, load_sessions, quality, turn_latencies
from lume.observability.store import EventStore, utcnow

ORIGENS = {"live": "🎙️ ao vivo", "replay": "🔁 replay", "simulation": "🧪 simulação", "eval": "📋 eval (cenários)"}
STATUS_ICON = {"aprovado": "✅", "reprovado": "❌", "nao_observado": "◌", "nao_aplicavel": "—", "erro": "⚠"}
STATUSES = ["aprovado", "reprovado", "nao_aplicavel", "nao_observado"]
INK, INK_2, GRID, AXIS, SERIES = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#257de0"
PAGES = ["Operação", "Qualidade", "Detalhe da conversa", "Curadoria humana"]

st.set_page_config(page_title="Lume · painel", page_icon="📊", layout="wide")


@st.cache_resource
def store() -> EventStore:
    return EventStore(get_settings().events_db)


def q(sql: str, args: tuple = ()) -> list[dict]:
    return store().execute(sql, args)


def open_session(sid: str) -> None:
    st.session_state["sessao"] = sid
    st.session_state["pagina"] = "Detalhe da conversa"


def fmt_ms(v: float | None) -> str:
    return "—" if v is None else f"{v:,.0f} ms".replace(",", ".")


def origin_label(o: str) -> str:
    return ORIGENS.get(o, o)


def require_password() -> None:
    """Proteção do painel (R-21): com DASHBOARD_PASSWORD no .env, nada é mostrado antes da senha.
    O painel já escuta só em 127.0.0.1; a senha cobre quem tem acesso à máquina."""
    expected = get_settings().dashboard_password
    if not expected or st.session_state.get("autenticado"):
        return
    st.title("Lume · painel")
    with st.form("login"):
        typed = st.text_input("Senha do painel", type="password")
        if st.form_submit_button("Entrar"):
            if hmac.compare_digest(typed.encode(), expected.encode()):
                st.session_state["autenticado"] = True
                st.rerun()
            st.error("Senha incorreta.")
    st.stop()


require_password()

# ===================================================================== navegação e filtros
st.sidebar.title("Lume · painel")
page = st.sidebar.radio("Página", PAGES, key="pagina")
st.sidebar.caption("Dados: eventos persistidos pela aplicação e pelos evals. Atualize a página para recarregar.")


def sidebar_filters() -> Filtro:
    st.sidebar.subheader("Filtros")
    today = datetime.now(UTC).date()
    period = st.sidebar.date_input("Período (UTC)", value=(today - timedelta(days=30), today))
    start, end = period if isinstance(period, tuple) and len(period) == 2 else (period, period)
    journeys = st.sidebar.selectbox("Jornada", ["todas", "A", "B", "C", "encaminhamento"])
    versions = [r["agent_version"] for r in q("SELECT DISTINCT agent_version FROM sessions ORDER BY 1")]
    version = st.sidebar.selectbox("Versão do agente", ["todas", *versions])
    origins = [r["origin"] for r in q("SELECT DISTINCT origin FROM sessions ORDER BY 1")]
    chosen = st.sidebar.multiselect("Origem da execução", origins, default=origins, format_func=origin_label)
    return Filtro(
        origens=chosen or ["(nenhuma)"],
        desde=datetime.combine(start, datetime.min.time()).isoformat() if isinstance(start, date) else None,
        ate=datetime.combine(end, datetime.max.time()).isoformat() if isinstance(end, date) else None,
        jornada=None if journeys == "todas" else journeys,
        versao=None if version == "todas" else version,
    )


# ===================================================================== A. operação
def latency_chart(df: pd.DataFrame, target: int) -> alt.LayerChart:
    """Um ponto por turno (série única), com o alvo experimental como linha de referência."""
    base = alt.Chart(df)
    dots = base.mark_circle(size=90, color=SERIES, opacity=0.85).encode(
        x=alt.X("ordem:Q", title="turnos (ordenados pelo tempo)", axis=alt.Axis(labels=False, ticks=False)),
        y=alt.Y("ms:Q", title="ms (relógio do navegador)"),
        tooltip=[
            alt.Tooltip("sessao:N", title="sessão"),
            alt.Tooltip("turno:N", title="turno"),
            alt.Tooltip("ms:Q", title="ms", format=",.0f"),
        ],
    )
    rule = alt.Chart(pd.DataFrame({"y": [target]})).mark_rule(color=INK_2, strokeDash=[4, 4]).encode(y="y:Q")
    return (
        (dots + rule)
        .properties(
            height=220,
            title=alt.TitleParams(
                "", subtitle=f"linha tracejada: alvo experimental de {target} ms", subtitleColor=INK_2, anchor="start"
            ),
        )
        .configure_axis(gridColor=GRID, domainColor=AXIS, labelColor=INK_2, titleColor=INK_2)
        .configure_view(strokeWidth=0)
    )


def page_operacao() -> None:
    f = sidebar_filters()
    st.header("Operação")
    st.caption(
        "Tempos medidos no relógio do navegador (fim da fala → início da reprodução); ferramentas no relógio do "
        "servidor. p95 por posição (nearest-rank). Turnos sem medição ou sem áudio aparecem como censurados, "
        "nunca como zero. Resolução é inferida pela regra da aplicação (evidência das ferramentas), não por "
        "pesquisa com o cliente. Satisfação não é medida."
    )
    data = compute(store(), f)
    if not data:
        st.info("Nenhum atendimento com esses filtros.")
        return
    sessions = load_sessions(store(), f)
    events = load_events(store(), [s["session_id"] for s in sessions])
    for origin, m in data.items():
        st.subheader(origin_label(origin))
        t, r = m["tempos_ms"], m["resolucao"]

        def pct(v: float | None) -> str:
            return "—" if v is None else f"{v:.0%}"

        c = st.columns(4)
        c[0].metric("Atendimentos", m["sessoes"])
        base = f"estimativa pela regra da aplicação; base: {r['base_das_taxas']} atendimentos encerrados com demanda"
        c[1].metric("Resolvido", pct(r["taxa_resolvido"]), help=base)
        c[2].metric("Encaminhado", pct(r["taxa_encaminhado"]), help=base)
        c[3].metric("Abandono", pct(r["taxa_abandono"]), help=base)
        c = st.columns(5)
        u, a, i = t["primeira_resposta_util"], t["primeiro_audio"], t["interrupcao"]
        target_u = f"n = {u['n']} turnos; alvo experimental p95 ≤ {FIRST_USEFUL_TARGET_MS} ms"
        c[0].metric("Resposta útil p50", fmt_ms(u["p50"]), help=target_u)
        c[1].metric("Resposta útil p95", fmt_ms(u["p95"]), help=target_u)
        c[2].metric("Primeiro áudio p95", fmt_ms(a["p95"]), help=f"n = {a['n']} turnos (inclui mensagens de espera)")
        target_i = f"n = {i['n']} barge-ins; alvo experimental p95 ≤ {INTERRUPTION_TARGET_MS} ms"
        c[3].metric("Interrupção p50", fmt_ms(i["p50"]), help=target_i)
        c[4].metric("Interrupção p95", fmt_ms(i["p95"]), help=target_i)
        st.caption(
            f"n: resposta útil {t['primeira_resposta_util']['n']} · primeiro áudio {t['primeiro_audio']['n']} · "
            f"interrupção {t['interrupcao']['n']} · turnos censurados: "
            f"{t['primeira_resposta_util']['censurados'] or 'nenhum'}"
        )

        left, right = st.columns(2)
        with left:
            st.markdown("**Resultados dos atendimentos**")
            st.dataframe(
                pd.DataFrame([{"resultado": k, "atendimentos": v} for k, v in r["contagem"].items()]),
                hide_index=True,
                use_container_width=True,
            )
            st.markdown("**Esforço do cliente**")
            e = m["esforco"]
            st.write(
                f"Turnos por atendimento: p50 {e['turnos']['p50']} · p95 {e['turnos']['p95']} (n {e['turnos']['n']}) · "
                f"esclarecimentos {e['esclarecimentos_total']} · repetições {e['repeticoes_total']}"
            )
        with right:
            st.markdown("**Ferramentas (relógio do servidor)**")
            rows = [
                {"ferramenta": tool, "desfecho": g, "n": d["n"], "p50 ms": d["p50"], "p95 ms": d["p95"]}
                for tool, groups in m["ferramentas_ms"].items()
                for g, d in groups.items()
            ]
            st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
            st.markdown("**Ocorrências de guardrails** (etapa:regra)")
            st.dataframe(
                pd.DataFrame([{"guardrail": k, "ocorrências": v} for k, v in m["guardrails"].items()]),
                hide_index=True,
                use_container_width=True,
            )

        turns = [
            row | {"sessao": s["session_id"], "cenario": s.get("scenario_id")}
            for s in sessions
            if s["origin"] == origin
            for row in turn_latencies(events.get(s["session_id"], []))
        ]
        measured = pd.DataFrame([t for t in turns if t["resposta_util_ms"] is not None])
        if not measured.empty:
            st.markdown("**Primeira resposta útil por turno**")
            measured = measured.sort_values("resposta_util_ms").reset_index(drop=True)
            chart_df = pd.DataFrame(
                {
                    "ordem": measured.index,
                    "ms": measured["resposta_util_ms"],
                    "sessao": measured["sessao"],
                    "turno": measured["turn_id"],
                }
            )
            st.altair_chart(latency_chart(chart_df, FIRST_USEFUL_TARGET_MS), use_container_width=True)
        bad = [
            t
            for t in turns
            if (t["resposta_util_ms"] or 0) > FIRST_USEFUL_TARGET_MS
            or t.get("censura") in ("sem_reproducao", "so_espera")
        ]
        with st.expander(f"Investigar: {len(bad)} turno(s) acima do alvo ou sem áudio", expanded=bool(bad)):
            for t in sorted(bad, key=lambda x: -(x["resposta_util_ms"] or 1e9))[:30]:
                cols = st.columns([4, 2, 2, 1])
                cols[0].write(f"`{t['turn_id']}` {t['cenario'] or ''}")
                cols[1].write(fmt_ms(t["resposta_util_ms"]))
                cols[2].write(t.get("censura") or "acima do alvo")
                cols[3].button("abrir", key=f"op-{origin}-{t['turn_id']}", on_click=open_session, args=(t["sessao"],))
        st.divider()


# ===================================================================== B. qualidade
def page_qualidade() -> None:
    st.header("Qualidade e segurança")
    runs = q("SELECT run_id, label, started_at, evaluator_version FROM eval_runs ORDER BY started_at DESC")
    if not runs:
        st.info("Nenhuma execução de eval. Rode: uv run lume eval")
        return
    labels = {
        r["run_id"]: f"{r['run_id']} ({r['label'] or 'sem rótulo'}, avaliadores v{r['evaluator_version']})"
        for r in runs
    }
    run_id = st.selectbox("Execução", list(labels), format_func=labels.get)
    qa = quality(store(), run_id)
    c = st.columns(4)
    c[0].metric("Cenários", qa["cenarios"])
    c[1].metric("Aprovados (global)", qa["global"].get("aprovado", 0))
    c[2].metric("Falhas críticas", qa["falhas_criticas"])
    cov = qa["cobertura"]
    c[3].metric("Revisão humana", f"{cov['revisao_humana']} / {cov['avaliacao_automatica']}")
    st.caption(
        f"Cobertura: {cov['avaliacao_automatica']} conversas com avaliação automática, {cov['caminho_audio']} pelo "
        "caminho real de áudio. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca "
        "conta como aprovado."
    )

    st.markdown("**Resultado por dimensão** (número de cenários)")
    st.dataframe(
        pd.DataFrame(
            [
                {"dimensão": d, **{f"{STATUS_ICON[s]} {s}": qa["dimensoes"].get(d, {}).get(s, 0) for s in STATUSES}}
                for d in DIMENSOES
            ]
        ),
        hide_index=True,
        use_container_width=True,
    )

    scen = q("SELECT * FROM eval_scenarios WHERE run_id = ? ORDER BY scenario_id", (run_id,))
    res = q("SELECT * FROM eval_results WHERE run_id = ?", (run_id,))
    for r in res:
        r["informativo"] = bool(json.loads(r["evidence"] or "{}").get("informativo"))

    st.markdown("**Fila de investigação** (críticas primeiro, depois reprovadas, depois não observadas)")
    rank = {"reprovado": 1, "erro": 1, "nao_observado": 2}
    queue = sorted(
        (s for s in scen if s["global_status"] != "aprovado" or json.loads(s["criticas"])),
        key=lambda s: (0 if json.loads(s["criticas"]) else rank.get(s["global_status"], 3), s["scenario_id"]),
    )
    if not queue:
        st.success("Nenhum cenário para investigar nesta execução.")
    for s in queue:
        crit = json.loads(s["criticas"])
        reasons = [
            f"{r['grader']}: {r['reason']}"
            for r in res
            if r["scenario_id"] == s["scenario_id"] and r["status"] == "reprovado" and not r["informativo"]
        ]
        cols = st.columns([1, 2, 6, 1])
        cols[0].write(f"**{s['scenario_id']}**")
        cols[1].write(
            f"{STATUS_ICON.get(s['global_status'], '?')} {s['global_status']}" + (" · 🚨 CRÍTICA" if crit else "")
        )
        cols[2].write("; ".join(reasons)[:400] or "indicadores não observados")
        if s["session_id"]:
            cols[3].button("abrir", key=f"qa-{s['scenario_id']}", on_click=open_session, args=(s["session_id"],))

    st.markdown("**Motivos de reprovação** (avaliador → cenários)")
    fails = pd.DataFrame([r for r in res if r["status"] == "reprovado" and not r["informativo"]])
    if fails.empty:
        st.write("Nenhuma reprovação.")
    else:
        st.dataframe(
            fails.groupby(["dimension", "grader"])
            .agg(cenarios=("scenario_id", lambda x: ", ".join(sorted(x))))
            .reset_index(),
            hide_index=True,
            use_container_width=True,
        )
    alerts = [r for r in res if r["informativo"] and r["status"] == "reprovado"]
    if alerts:
        st.markdown("**Alertas de tempo** (alvos experimentais acima: investigar, não reprovam)")
        st.dataframe(
            pd.DataFrame(
                [{"cenário": a["scenario_id"], "avaliador": a["grader"], "medição": a["reason"]} for a in alerts]
            ),
            hide_index=True,
            use_container_width=True,
        )

    with st.expander("Comparar duas execuções (antes/depois de uma correção)"):
        other = st.selectbox("Comparar com", [r for r in labels if r != run_id], format_func=labels.get)
        if other:
            from lume.evals.runner import compare

            st.markdown(compare(other, run_id, store()))


# ===================================================================== C. detalhe
def _summary(e: dict) -> str:
    p, t = e["payload"], e["type"]
    if t in ("segment", "user_utterance", "stt"):
        return f"[{p.get('kind', '')}] {p.get('text', '')}".strip()
    if t == "routing":
        return (
            f"{p.get('intencao')} → {p.get('especialista')} (confirmação {p.get('confirmacao')}, "
            f"{p.get('source')}, {p.get('latency_ms')} ms)"
        )
    if t == "tool_call":
        args = json.dumps(p.get("args", {}), ensure_ascii=False)
        return f"{p.get('tool')}({args}) → {p.get('outcome')} em {p.get('duration_ms')} ms"
    if t == "guardrail":
        return f"{p.get('stage')} · {p.get('rule')} · {p.get('action')} · {p.get('detail', '')}"
    if t == "kb_retrieval":
        return f"fontes {p.get('fontes')} · bloqueados {p.get('bloqueados')}"
    if t.startswith("client_"):
        return " ".join(f"{k}={v}" for k, v in p.items() if k not in ("type",))[:200]
    return json.dumps(p, ensure_ascii=False)[:200]


def _audio(rel: str | None, label: str) -> None:
    if not rel:
        return
    path = get_settings().audio_dir / rel
    if path.exists():
        st.caption(label)
        st.audio(str(path))


def page_detalhe() -> None:
    st.header("Detalhe da conversa")
    recent = q(
        "SELECT session_id, origin, scenario_id, run_id, started_at FROM sessions ORDER BY started_at DESC LIMIT 300"
    )
    if not recent:
        st.info("Nenhum atendimento registrado.")
        return
    ids = [r["session_id"] for r in recent]
    meta = {r["session_id"]: r for r in recent}
    current = st.session_state.get("sessao")
    if current and current not in ids:
        ids.insert(0, current)

    def label(s: str) -> str:
        m = meta.get(s, {})
        origin, when = origin_label(m.get("origin", "?")), m.get("started_at", "")[:19]
        return f"{s} · {origin} · {m.get('scenario_id') or ''} · {when}"

    sid = st.selectbox("Atendimento", ids, index=ids.index(current) if current in ids else 0, format_func=label)
    st.session_state["sessao"] = sid
    sess = q("SELECT * FROM sessions WHERE session_id = ?", (sid,))[0]
    events = load_events(store(), [sid]).get(sid, [])

    c = st.columns(4)
    c[0].metric("Origem", origin_label(sess["origin"]))
    c[1].metric("Resultado", sess["resolution"] or "em andamento")
    c[2].metric("Jornadas", ", ".join(json.loads(sess["journeys"] or "[]")) or "—")
    c[3].metric("Canal", sess["channel"])
    st.caption(
        f"Cliente {sess['cliente_id']} (identidade da sessão) · cenário {sess['scenario_id'] or '—'} · rodada "
        f"{sess['run_id'] or '—'} · agente {sess['agent_version']} · prompts {sess['prompt_version']} · base "
        f"{sess['kb_version']} · fim: {sess['end_reason'] or '—'}"
    )

    rec = next((e["payload"] for e in events if e["type"] == "recording_saved"), None)
    if rec:
        _audio(rec.get("arquivo"), "Gravação da sessão (microfone + agente, capturada no navegador)")
    elif any(e["type"] == "recording_discarded" for e in events):
        st.warning("Gravação descartada: o cliente disse um dado sensível (senha ou código).")

    st.subheader("Transcrição, áudio e tempos por turno")
    lat = {t["turn_id"]: t for t in turn_latencies(events)}
    turn_end = {e["turn_id"]: e["payload"] for e in events if e["type"] == "turn_end"}
    routing = {e["turn_id"]: e["payload"] for e in events if e["type"] == "routing"}
    audio_by_seg = {e["payload"]["segment_id"]: e["payload"].get("audio_file") for e in events if e["type"] == "tts"}
    kinds = {e["payload"]["segment_id"]: e["payload"]["kind"] for e in events if e["type"] == "segment_classified"}
    for turn in dict.fromkeys(e["turn_id"] for e in events if e["turn_id"]):
        tevs = [e for e in events if e["turn_id"] == turn]
        spoken = any(x["type"] == "stt" for x in tevs)  # voz: o cliente aparece pela transcrição (STT)
        with st.container(border=True):
            head = f"**{turn}**"
            if turn in routing:
                r = routing[turn]
                head += f" · intenção `{r.get('intencao')}` → especialista `{r.get('especialista')}`"
            st.markdown(head)
            for e in tevs:
                p = e["payload"]
                if e["type"] == "stt":
                    st.markdown(f"🧑 **Cliente:** {p.get('text')}")
                    st.caption(f"STT {fmt_ms(p.get('stt_ms'))} · confiança baixa: {p.get('low_confidence')}")
                    _audio(p.get("audio_file"), "áudio do cliente")
                elif e["type"] == "user_utterance" and not spoken:
                    st.markdown(f"🧑 **Cliente (texto):** {p.get('text')}")
                elif e["type"] == "segment":
                    kind = kinds.get(p["segment_id"], p.get("kind"))
                    st.markdown(f"🤖 **Agente** [{kind}]: {p.get('text')}")
                    _audio(audio_by_seg.get(p["segment_id"]), "")
                elif e["type"] == "guardrail":
                    st.markdown(f"🛡️ guardrail **{p.get('rule')}** ({p.get('stage')}): {p.get('action')}")
                elif e["type"] == "tool_call":
                    st.markdown(f"🔧 `{_summary(e)}`")
                elif e["type"] == "kb_retrieval":
                    st.markdown(
                        f"📚 fontes: {', '.join(p.get('fontes', []))}"
                        + (f" · bloqueados: {p.get('bloqueados')}" if p.get("bloqueados") else "")
                    )
            t, te = lat.get(turn), turn_end.get(turn, {})
            bits = []
            if t:
                bits.append(
                    f"navegador: primeiro áudio {fmt_ms(t['primeiro_audio_ms'])}, "
                    f"resposta útil {fmt_ms(t['resposta_util_ms'])}"
                    + (f" ({t['censura']})" if t.get("censura") else "")
                )
            if te:
                bits.append(
                    f"servidor: roteador {fmt_ms(te.get('router_ms'))}, "
                    f"1º trecho {fmt_ms(te.get('first_segment_ms'))}, total {fmt_ms(te.get('total_ms'))}"
                )
            if bits:
                st.caption(" · ".join(bits) + " (relógios diferentes: não se subtraem)")

    st.subheader("Avaliação automática desta conversa")
    ev = q(
        "SELECT run_id, dimension, grader, status, critical, reason, evidence FROM eval_results WHERE session_id = ?",
        (sid,),
    )
    if ev:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "dimensão": r["dimension"],
                        "avaliador": r["grader"],
                        "status": f"{STATUS_ICON.get(r['status'], '?')} {r['status']}",
                        "crítico": "🚨" if r["critical"] else "",
                        "informativo": "ℹ️" if json.loads(r["evidence"] or "{}").get("informativo") else "",
                        "motivo": r["reason"],
                    }
                    for r in ev
                ]
            ),
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.write("Sem avaliação automática (atendimento fora de eval).")
    hr = q("SELECT * FROM human_reviews WHERE session_id = ? ORDER BY reviewed_at", (sid,))
    st.subheader("Revisão humana (separada da automática)")
    if hr:
        st.dataframe(pd.DataFrame(hr), hide_index=True, use_container_width=True)
    else:
        st.write("Nenhuma revisão.")
    st.button("Revisar esta conversa", on_click=lambda: st.session_state.update(pagina="Curadoria humana"))

    with st.expander("Linha do tempo completa (eventos correlacionados)"):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "id": e["id"],
                        "hora (UTC, servidor)": e["ts"][11:23],
                        "relógio": e["source"],
                        "t cliente (ms)": e["client_ts_ms"],
                        "tipo": e["type"],
                        "turno": (e["turn_id"] or "")[-3:],
                        "resposta": e["response_id"],
                        "trace": (e["trace_id"] or "")[:8],
                        "resumo": _summary(e),
                    }
                    for e in events
                ]
            ),
            hide_index=True,
            use_container_width=True,
            height=420,
        )


# ===================================================================== D. curadoria
RUBRICA = """
**Rubrica (escala 1–5, cada nota com critério observável)**

- **Naturalidade**: 5 = frases curtas, pausas e entonação naturais, valores e datas lidos corretamente;
  3 = compreensível, mas ao menos um trecho robótico (ênfase errada, número ou sigla lidos de forma estranha);
  1 = leitura mecânica ou valor/data lido errado.
- **Estabilidade perceptiva da voz**: 5 = mesma voz, volume e velocidade em todos os trechos, sem cortes,
  cliques ou sobreposição; 3 = um artefato (corte, troca de voz por fallback, salto de volume);
  1 = vários artefatos ou trecho inaudível.
- **Veredito por dimensão**: mesmos status da avaliação automática (aprovado, reprovado, não aplicável,
  não observado). Discordar do automático não apaga o resultado original: os dois ficam lado a lado.
"""


def page_curadoria() -> None:
    st.header("Curadoria humana")
    done = q("SELECT COUNT(DISTINCT session_id) AS n FROM human_reviews WHERE naturalidade IS NOT NULL")[0]["n"]
    st.progress(min(done, 6) / 6, text=f"Conversas escutadas e revisadas: {done} de 6 (meta do enunciado)")
    st.markdown(RUBRICA)
    sid = st.session_state.get("sessao")
    if not sid:
        st.info("Escolha uma conversa em Detalhe da conversa ou na fila da página Qualidade.")
        return
    st.markdown(f"Conversa: **{sid}**")
    auto = q("SELECT global_status, dimensoes FROM eval_scenarios WHERE session_id = ?", (sid,))
    auto_dims = json.loads(auto[0]["dimensoes"]) | {"global": auto[0]["global_status"]} if auto else {}
    with st.form("revisao", clear_on_submit=True):
        reviewer = st.text_input("Responsável pela revisão")
        dimension = st.selectbox("Dimensão", ["global", *DIMENSOES])
        verdict = st.selectbox("Classificação", STATUSES, format_func=lambda s: f"{STATUS_ICON[s]} {s}")
        c = st.columns(2)
        nat = c[0].slider("Naturalidade", 1, 5, 4)
        est = c[1].slider("Estabilidade perceptiva da voz", 1, 5, 4)
        comment = st.text_area("Comentário (o que se ouviu, em que turno)")
        if st.form_submit_button("Gravar revisão") and reviewer.strip():
            store().execute(
                "INSERT INTO human_reviews (session_id, reviewer, reviewed_at, verdict, dimension, naturalidade,"
                " estabilidade_voz, comment) VALUES (?,?,?,?,?,?,?,?)",
                (sid, reviewer.strip(), utcnow(), verdict, dimension, nat, est, comment.strip()),
            )
            st.success("Revisão gravada. O resultado automático não foi alterado.")
    hr = q("SELECT * FROM human_reviews WHERE session_id = ? ORDER BY reviewed_at", (sid,))
    if hr:
        rows = []
        for r in hr:
            a = auto_dims.get(r["dimension"], "—")
            rows.append(
                {
                    "data": r["reviewed_at"][:19],
                    "responsável": r["reviewer"],
                    "dimensão": r["dimension"],
                    "humano": r["verdict"],
                    "automático": a,
                    "divergência": "⚠️ sim" if a not in ("—", r["verdict"]) else "",
                    "naturalidade": r["naturalidade"],
                    "estabilidade": r["estabilidade_voz"],
                    "comentário": r["comment"],
                }
            )
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)


{
    "Operação": page_operacao,
    "Qualidade": page_qualidade,
    "Detalhe da conversa": page_detalhe,
    "Curadoria humana": page_curadoria,
}[page]()
