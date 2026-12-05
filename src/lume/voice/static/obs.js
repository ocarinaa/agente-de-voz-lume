/**
 * Observabilidade da Lume (R-37…R-41): painel no app web, alimentado só pela API /api/obs (eventos persistidos
 * pela aplicação e pelos evals). Nenhum número é fixo no código.
 *
 * Regras de exibição:
 * - Uma origem por vez (ao vivo, replay, simulação, eval): a população aparece sempre no topo.
 * - Ausente é ausente: sem amostra mostra "—"; zero é zero.
 * - Tempos com p50, p95 e n; tempos do navegador e do servidor nunca são subtraídos entre si.
 * - Status sempre com ícone + rótulo (nunca só cor). Alvos de tempo são experimentais: "investigar", não reprova.
 * - Prevenção (guardrails antes do áudio) separada da detecção posterior (avaliadores).
 * - Curadoria humana gravada à parte; discordar não apaga o resultado automático.
 * - Da métrica ruim à evidência: fila, alertas, pontos dos gráficos e linhas das tabelas abrem a conversa.
 *
 * Rotas: #observabilidade (abas) e #observabilidade/conversa/<session_id> (detalhe, link direto).
 */

// ------------------------------------------------------------------ HTML seguro (transcrições são dados do usuário)
class Raw {
  constructor(s) {
    this.s = s;
  }
}
const raw = (s) => new Raw(s);
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (v) => String(v).replace(/[&<>"']/g, (c) => ESC[c]);
function part(v) {
  if (v instanceof Raw) return v.s;
  if (Array.isArray(v)) return v.map(part).join("");
  if (v === null || v === undefined || v === false) return "";
  return esc(v);
}
function html(strings, ...vals) {
  let out = strings[0];
  vals.forEach((v, i) => {
    out += part(v) + strings[i + 1];
  });
  return raw(out);
}

// ------------------------------------------------------------------ formatação pt-BR
const NF1 = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const NF2 = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const NF0 = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 0 });
const DASH = "—";
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const fmtInt = (v) => (isNum(v) ? NF0.format(v) : DASH);
const fmtPct = (v) => (isNum(v) ? `${NF1.format(v * 100)}%` : DASH);
function fmtClock(sec) {
  const t = Math.max(0, Math.round(sec));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
}

function fmtMs(ms) {
  if (!isNum(ms)) return DASH;
  return ms < 1000 ? `${NF0.format(ms)} ms` : `${NF2.format(ms / 1000)} s`;
}
const fmtS = (s) => (isNum(s) ? `${NF1.format(s)} s` : DASH);
// custo estimado em dólar: centavos de centavo aparecem (um turno custa frações de centavo)
const NFU = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const fmtUsd = (v) => (isNum(v) ? `US$ ${v > 0 && v < 0.0001 ? "< 0,0001" : NFU.format(v)}` : DASH);
const fmtTok = (v) => (!isNum(v) ? DASH : v >= 1000 ? `${NF1.format(v / 1000)} mil` : NF0.format(v));
const ITEM_CUSTO = {
  especialistas: "Modelo · especialistas",
  roteador: "Modelo · roteador",
  voz: "Voz (TTS ElevenLabs)",
  transcricao: "Transcrição (Scribe)",
};
function fmtDate(iso, withTime = true) {
  if (!iso) return DASH;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", withTime ? { dateStyle: "short", timeStyle: "medium" } : { dateStyle: "short" });
}
const fmtTime = (iso) =>
  iso ? new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : DASH;
const shortId = (sid) => (sid ? String(sid).replace(/^ses_/, "") : DASH);

// ------------------------------------------------------------------ ícones (traço 1.6, currentColor)
const P = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  trend: '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  wave: '<path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  headset: '<path d="M4 14v-2a8 8 0 0 1 16 0v2"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/><path d="M19 20a4 4 0 0 1-4 2h-2"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 10"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  stop: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M14 8l4 4-4 4M18 12H9"/>',
  bars: '<path d="M5 20V12M10 20V6M15 20v-9M20 20V9"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  wrench: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
  play: '<circle cx="12" cy="12" r="9"/><path d="M10 8.5v7l6-3.5z"/>',
  pause: '<circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/>',
  open: '<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  back: '<path d="M19 12H5M11 6l-6 6 6 6"/>',
  x: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
  minus: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  eyeoff: '<path d="M3 3l18 18"/><path d="M10.6 6.1A9.5 9.5 0 0 1 12 6c5 0 9 6 9 6a15 15 0 0 1-2.6 3.1M6.6 6.6C4.3 8.1 3 12 3 12s4 6 9 6a8.6 8.6 0 0 0 4.4-1.2"/>',
  alert: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/>',
  forward: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8M13 9l3 3-3 3"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 21V5"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  compare: '<path d="M7 4v16M17 4v16M3 8l4-4 4 4M13 16l4 4 4-4"/>',
};
const icon = (name, cls = "") =>
  raw(
    `<svg class="i ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${P[name] || ""}</svg>`,
  );

// ------------------------------------------------------------------ vocabulário (rótulo + ícone + tom)
const STATUS = {
  aprovado: { label: "Aprovado", icon: "check", tone: "ok" },
  reprovado: { label: "Reprovado", icon: "x", tone: "err" },
  erro: { label: "Erro do avaliador", icon: "x", tone: "err" },
  nao_aplicavel: { label: "Não aplicável", icon: "minus", tone: "mute" },
  nao_observado: { label: "Não observado", icon: "eyeoff", tone: "mute" },
};
const RESULTADO = {
  resolvido: { label: "Resolvido", icon: "check", tone: "ok" },
  encaminhado: { label: "Encaminhado", icon: "forward", tone: "accent" },
  abandonado: { label: "Abandonado", icon: "stop", tone: "mute" },
  nao_resolvido: { label: "Não resolvido", icon: "x", tone: "err" },
  sem_demanda: { label: "Sem demanda", icon: "minus", tone: "mute" },
  em_andamento: { label: "Em andamento", icon: "clock", tone: "mute" },
};
const DIM_LABEL = {
  global: "Global (conversa inteira)",
  intencao_roteamento: "Intenção e roteamento",
  qualidade_especialista: "Qualidade do especialista",
  conversa_transversal: "Conversa transversal",
  experiencia_voz: "Experiência de voz",
  performance_tempo: "Performance e tempo",
};
const DIMS = Object.keys(DIM_LABEL).filter((d) => d !== "global");
const JORNADA_LABEL = { A: "Fatura", B: "Bloqueio de cartão", C: "Dúvidas", encaminhamento: "Encaminhamento" };
const CANAL_LABEL = { voice: "Voz", text: "Texto" };
const KIND_LABEL = {
  resposta: "resposta útil",
  espera: "mensagem de espera",
  saudacao: "saudação",
  esclarecimento: "esclarecimento",
  substituicao_guardrail: "substituída pela política de saída",
  fallback: "contingência",
};
const PLAYBACK_LABEL = {
  end: { label: "tocou até o fim", tone: "ok" },
  start: { label: "começou a tocar (sem fim registrado)", tone: "warn" },
  interrupted: { label: "interrompido pelo cliente", tone: "mute" },
  discarded: { label: "descartado antes de tocar", tone: "mute" },
};
const OUTCOME = {
  ok: { label: "sucesso", icon: "check", tone: "ok" },
  sucesso: { label: "sucesso", icon: "check", tone: "ok" },
  erro: { label: "erro", icon: "x", tone: "err" },
  indisponivel: { label: "indisponível", icon: "x", tone: "err" },
  timeout: { label: "timeout", icon: "clock", tone: "err" },
  desconhecido: { label: "resultado desconhecido", icon: "alert", tone: "warn" },
};
const CENSURA_LABEL = {
  sem_medicao: "sem medição no navegador (caminho de texto ou fala digitada)",
  so_espera: "só a mensagem de espera tocou",
  sem_reproducao: "concluído sem áudio tocado (silêncio)",
  interrompido_pelo_cliente: "cliente interrompeu antes da parte útil",
  turno_cancelado: "turno cancelado (falas unidas ou fim da sessão)",
};
const CONF_LABEL = {
  confirmada: "confirmação válida",
  cancelada: "cancelada pelo cliente",
  nao_apresentada: "sem pergunta de confirmação ouvida: recusada",
};
const CONFERE = {
  confere: { label: "Confere com o banco", icon: "check", tone: "ok" },
  diverge: { label: "Diverge do banco", icon: "x", tone: "err" },
  atencao: { label: "Conferir", icon: "alert", tone: "warn" },
  fora_do_banco: { label: "Banco zerado depois", icon: "minus", tone: "mute" },
  sem_estado: { label: "Banco indisponível", icon: "eyeoff", tone: "mute" },
  sem_efeito: { label: "Sem efeito", icon: "minus", tone: "mute" },
};
const CARTAO_STATUS = {
  ativo: { label: "Ativo", icon: "check", tone: "ok" },
  bloqueado: { label: "Bloqueado", icon: "stop", tone: "err" },
};
const OP_STATUS = {
  concluida: { label: "Concluída", icon: "check", tone: "ok" },
  em_processamento: { label: "Em processamento", icon: "clock", tone: "warn" },
  falhou: { label: "Falhou", icon: "x", tone: "err" },
};
const ACAO_TIPO = { exigencia: "Exigência", guardrail: "Guardrail", confirmacao: "Confirmação", reconciliacao: "Reconciliação" };
const ACAO_FILTRO = [
  ["", "Tudo o que aconteceu"],
  ["ferramentas", "Só ferramentas"],
  ["efeito", "Só operações com efeito (bloqueio, encaminhamento)"],
  ["negadas", "Só negações e guardrails"],
];
const PERIOD_LABEL = { "24h": "Últimas 24 horas", "7d": "Últimos 7 dias", "30d": "Últimos 30 dias", tudo: "Todo o período" };

function pill(map, key, extra = "") {
  const m = map[key] || { label: key ?? DASH, icon: "info", tone: "mute" };
  return html`<span class="pill tone-${m.tone} ${extra}">${icon(m.icon)}<span>${m.label}</span></span>`;
}
const statusPill = (s) => pill(STATUS, s);
const resultPill = (s) => pill(RESULTADO, s);
const critPill = () => html`<span class="pill tone-err strong">${icon("alert")}<span>Falha crítica</span></span>`;
function targetBadge(value, target) {
  if (!isNum(value)) return html`<span class="badge tone-mute">Alvo ≤ ${fmtMs(target)} · sem amostra</span>`;
  return value <= target
    ? html`<span class="badge tone-ok">${icon("check")}Alvo ≤ ${fmtMs(target)}</span>`
    : html`<span class="badge tone-warn">${icon("alert")}Acima do alvo ${fmtMs(target)} · investigar</span>`;
}
const jornadas = (list) => (list?.length ? list.map((j) => JORNADA_LABEL[j] || j).join(" + ") : DASH);

// ------------------------------------------------------------------ API
async function api(path, params = {}) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") qs.set(k, v);
  const res = await fetch(`/api/obs/${path}${qs.size ? `?${qs}` : ""}`, { credentials: "same-origin" });
  if (!res.ok) throw new Error(`${res.status} em ${path}`);
  return res.json();
}

// ------------------------------------------------------------------ gráficos (SVG à mão, regras da skill dataviz)
// A paleta segue o tema (fundo escuro ou claro); o laranja da série é o mesmo nos dois.
const C = {};
const PALETTE = {
  dark: {
    series: "#FF6200", seriesLight: "#FFB15C", grid: "#202020", axis: "#737373", ok: "#32C864", err: "#E5484D",
    mute: "#737373", dim: "#3a3a3a", surface: "#000000", track: "#141414", cross: "#A3A3A3", absent: "#2a2a2a",
  },
  light: {
    series: "#FF6200", seriesLight: "#FFB15C", grid: "#ECECEC", axis: "#737373", ok: "#1F9D55", err: "#D93036",
    mute: "#8C8C8C", dim: "#D4D4D4", surface: "#FFFFFF", track: "#F0F0F0", cross: "#737373", absent: "#E5E5E5",
  },
};
function applyPalette() {
  Object.assign(C, PALETTE[document.documentElement.dataset.theme === "light" ? "light" : "dark"]);
}
applyPalette();

function niceMax(v) {
  if (!(v > 0)) return 1;
  const exp = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * exp >= v) return m * exp;
  return 10 * exp;
}
/** Curva monotônica (Fritsch–Carlson): suave e sem ultrapassar os pontos (não inventa valor negativo). */
function monotonePath(pts) {
  if (pts.length < 2) return pts.length ? `M${pts[0][0]},${pts[0][1]}` : "";
  const n = pts.length;
  const dx = [];
  const m = [];
  for (let i = 0; i < n - 1; i++) {
    dx.push(pts[i + 1][0] - pts[i][0]);
    m.push((pts[i + 1][1] - pts[i][1]) / dx[i]);
  }
  const t = [m[0]];
  for (let i = 1; i < n - 1; i++) t.push(m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2);
  t.push(m[n - 2]);
  for (let i = 0; i < n - 1; i++) {
    if (m[i] === 0) {
      t[i] = 0;
      t[i + 1] = 0;
      continue;
    }
    const a = t[i] / m[i];
    const b = t[i + 1] / m[i];
    const s = a * a + b * b;
    if (s > 9) {
      const k = 3 / Math.sqrt(s);
      t[i] = k * a * m[i];
      t[i + 1] = k * b * m[i];
    }
  }
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += ` C${pts[i][0] + h},${pts[i][1] + t[i] * h} ${pts[i + 1][0] - h},${pts[i + 1][1] - t[i + 1] * h} ${pts[i + 1][0]},${pts[i + 1][1]}`;
  }
  return d;
}

/** Área com linha de 2 px, grade fina, crosshair + tooltip. `points`: [{label, tip, value}] */
function drawArea(el, points, { yLabel = "" } = {}) {
  const W = Math.max(280, el.clientWidth);
  const H = el.clientHeight || 200;
  const m = { l: 44, r: 16, t: 12, b: 26 };
  const iw = W - m.l - m.r;
  const ih = H - m.t - m.b;
  const max = niceMax(Math.max(...points.map((p) => p.value), 0));
  const x = (i) => m.l + (points.length < 2 ? iw / 2 : (i * iw) / (points.length - 1));
  const y = (v) => m.t + ih - (v / max) * ih;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max);
  const pts = points.map((p, i) => [x(i), y(p.value)]);
  const line = monotonePath(pts);
  const area = pts.length ? `${line} L${pts.at(-1)[0]},${y(0)} L${pts[0][0]},${y(0)} Z` : "";
  const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(iw / 70))));
  const id = `g${Math.random().toString(36).slice(2, 8)}`;
  el.innerHTML = `
    <svg width="${W}" height="${H}" role="img" aria-label="${esc(yLabel)}">
      <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="${C.series}" stop-opacity="0.28"/><stop offset="1" stop-color="${C.series}" stop-opacity="0"/>
      </linearGradient></defs>
      ${ticks
        .map(
          (v) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" stroke="${C.grid}" stroke-width="1"/>
        <text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end" class="ax">${esc(fmtInt(v))}</text>`,
        )
        .join("")}
      ${points
        .map((p, i) =>
          i % every === 0 || i === points.length - 1
            ? `<text x="${x(i)}" y="${H - 6}" text-anchor="middle" class="ax">${esc(p.label)}</text>`
            : "",
        )
        .join("")}
      <path d="${area}" fill="url(#${id})"/>
      <path d="${line}" fill="none" stroke="${C.series}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      ${pts.length ? `<circle cx="${pts.at(-1)[0]}" cy="${pts.at(-1)[1]}" r="4" fill="${C.series}" stroke="${C.surface}" stroke-width="2"/>` : ""}
      <line class="xh" x1="0" x2="0" y1="${m.t}" y2="${m.t + ih}" stroke="${C.cross}" stroke-width="1" visibility="hidden"/>
      <circle class="xd" r="5" fill="${C.series}" stroke="${C.surface}" stroke-width="2" visibility="hidden"/>
      <rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" fill="transparent"/>
    </svg>`;
  const svg = el.querySelector("svg");
  const xh = svg.querySelector(".xh");
  const xd = svg.querySelector(".xd");
  const hit = svg.querySelector(".hit");
  hit.addEventListener("pointermove", (ev) => {
    const r = svg.getBoundingClientRect();
    const px = ev.clientX - r.left;
    const i = Math.max(0, Math.min(points.length - 1, Math.round(((px - m.l) / iw) * (points.length - 1))));
    xh.setAttribute("x1", pts[i][0]);
    xh.setAttribute("x2", pts[i][0]);
    xd.setAttribute("cx", pts[i][0]);
    xd.setAttribute("cy", pts[i][1]);
    xh.setAttribute("visibility", "visible");
    xd.setAttribute("visibility", "visible");
    tip.show(points[i].tip, ev.clientX, ev.clientY);
  });
  hit.addEventListener("pointerleave", () => {
    xh.setAttribute("visibility", "hidden");
    xd.setAttribute("visibility", "hidden");
    tip.hide();
  });
}

/** Pontos por turno (eixo y em ms) com linha do alvo; cada ponto abre a conversa (drill-down). */
function drawDots(el, rows, target) {
  const W = Math.max(280, el.clientWidth);
  const H = el.clientHeight || 220;
  const m = { l: 52, r: 16, t: 14, b: 24 };
  const iw = W - m.l - m.r;
  const ih = H - m.t - m.b;
  const max = niceMax(Math.max(target * 1.1, ...rows.map((r) => r.value)));
  const x = (i) => m.l + (rows.length < 2 ? iw / 2 : (i * iw) / (rows.length - 1));
  const y = (v) => m.t + ih - (v / max) * ih;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max);
  el.innerHTML = `
    <svg width="${W}" height="${H}" role="img" aria-label="Primeira resposta útil por turno">
      ${ticks
        .map(
          (v) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" stroke="${C.grid}"/>
        <text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end" class="ax">${esc(fmtMs(v))}</text>`,
        )
        .join("")}
      <line x1="${m.l}" x2="${W - m.r}" y1="${y(target)}" y2="${y(target)}" stroke="${C.seriesLight}" stroke-dasharray="4 4"/>
      <text x="${W - m.r}" y="${y(target) - 6}" text-anchor="end" class="ax strong">alvo experimental ${esc(fmtMs(target))}</text>
      <text x="${m.l}" y="${H - 4}" class="ax">turnos em ordem cronológica (n = ${rows.length})</text>
      ${rows
        .map(
          (r, i) => `<g class="dot" tabindex="0" role="button" data-open="${esc(r.sid)}" data-tip="${esc(r.tip)}"
             aria-label="${esc(r.tip)}">
            <circle cx="${x(i)}" cy="${y(r.value)}" r="10" fill="transparent"/>
            <circle cx="${x(i)}" cy="${y(r.value)}" r="4" fill="${r.value > target ? C.series : C.seriesLight}"
              stroke="${C.surface}" stroke-width="2"/></g>`,
        )
        .join("")}
    </svg>`;
}

/** Rosca com 2 px de folga entre fatias. `parts`: [{key,label,value,color}] */
function donutSvg(parts, center, sub) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  const R = 70;
  const Cf = 2 * Math.PI * R;
  let acc = 0;
  const gap = total > 0 && parts.filter((p) => p.value > 0).length > 1 ? 3 : 0;
  const segs = parts
    .filter((p) => p.value > 0)
    .map((p) => {
      const len = (p.value / total) * Cf;
      const s = `<circle r="${R}" cx="90" cy="90" fill="none" stroke="${p.color}" stroke-width="16"
        stroke-dasharray="${Math.max(0, len - gap)} ${Cf}" stroke-dashoffset="${-acc}"
        transform="rotate(-90 90 90)" data-tip="${esc(`${p.label}: ${fmtInt(p.value)} (${fmtPct(p.value / total)})`)}"/>`;
      acc += len;
      return s;
    })
    .join("");
  return raw(`<svg viewBox="0 0 180 180" class="donut" role="img" aria-label="${esc(`${center} ${sub}`)}">
    <circle r="${R}" cx="90" cy="90" fill="none" stroke="${C.track}" stroke-width="16"/>${segs}
    <text x="90" y="88" text-anchor="middle" class="donut-v">${esc(center)}</text>
    <text x="90" y="110" text-anchor="middle" class="donut-s">${esc(sub)}</text></svg>`);
}

/** Barra empilhada 100% com rótulos e legenda (contagens visíveis, não só cor). */
function stackBar(parts, { label = "" } = {}) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  if (!total) return html`<div class="stack empty" aria-label="${label}">sem dados</div>`;
  return html`<div class="stack" role="img" aria-label="${label}: ${parts
    .map((p) => `${p.label} ${p.value}`)
    .join(", ")}">
    ${parts
      .filter((p) => p.value > 0)
      .map(
        (p) =>
          html`<span class="seg ${p.cls || ""}" style="flex:${p.value};--c:${p.color}"
            data-tip="${p.label}: ${p.value} de ${total} (${fmtPct(p.value / total)})"></span>`,
      )}
  </div>`;
}
function legend(parts) {
  return html`<ul class="legend">
    ${parts.map(
      (p) =>
        html`<li><span class="sw ${p.cls || ""}" style="--c:${p.color}"></span><span>${p.label}</span>
          <b>${p.text ?? fmtInt(p.value)}</b></li>`,
    )}
  </ul>`;
}
/** Gêmeo em tabela de cada gráfico (acessibilidade e conferência dos números). */
function tableTwin(caption, head, rows) {
  return html`<details class="twin"><summary>Ver como tabela</summary>
    <table class="tbl compact"><caption class="sr-only">${caption}</caption>
      <thead><tr>${head.map((h) => html`<th>${h}</th>`)}</tr></thead>
      <tbody>${rows.map((r) => html`<tr>${r.map((c) => html`<td>${c}</td>`)}</tr>`)}</tbody>
    </table></details>`;
}

// ------------------------------------------------------------------ tooltip único
const tip = {
  el: null,
  show(text, cx, cy) {
    if (!this.el || !text) return;
    this.el.textContent = text;
    this.el.hidden = false;
    const r = this.el.getBoundingClientRect();
    const left = Math.min(window.innerWidth - r.width - 8, cx + 14);
    const top = cy - r.height - 12 < 8 ? cy + 16 : cy - r.height - 12;
    this.el.style.transform = `translate(${Math.max(8, left)}px, ${top}px)`;
  },
  hide() {
    if (this.el) this.el.hidden = true;
  },
};

// ------------------------------------------------------------------ áudio das evidências (um por vez)
const clip = { audio: null, btn: null };
function playClip(url, btn) {
  if (clip.audio && clip.btn === btn && !clip.audio.paused) {
    clip.audio.pause();
    return;
  }
  clip.audio?.pause();
  if (clip.btn) clip.btn.classList.remove("playing");
  clip.audio = new Audio(url);
  clip.btn = btn;
  btn.classList.add("playing");
  const done = () => btn.classList.remove("playing");
  clip.audio.addEventListener("ended", done);
  clip.audio.addEventListener("pause", done);
  clip.audio.play().catch(() => {
    done();
    btn.title = "Áudio indisponível";
  });
}
const playBtn = (url, label) =>
  url
    ? html`<button type="button" class="icon-btn play" data-play="${url}" aria-label="Ouvir ${label}"
        title="Ouvir ${label}">${icon("play")}</button>`
    : html`<span class="icon-btn off" title="Áudio não gravado (não observado)" aria-label="Áudio não gravado">${icon(
        "eyeoff",
      )}</span>`;

// ================================================================== montagem
export function mountObservability(root) {
  const S = {
    tab: "visao",
    filtros: null,
    f: { origem: "", periodo: "7d", jornada: "", versao: "" },
    runId: "",
    status: "",
    acaoTipo: "",
    seq: 0,
    redraw: [],
  };

  root.innerHTML = html`
    <div class="obs-wave" aria-hidden="true">
      <svg viewBox="0 0 900 260" preserveAspectRatio="none">
        <defs>
          <linearGradient id="obsWave" x1="0" x2="1" y1="0" y2="0">
            <stop offset="0" stop-color="#FF6200" stop-opacity="0" />
            <stop offset="0.55" stop-color="#FF6200" stop-opacity="0.55" />
            <stop offset="1" stop-color="#C83D00" stop-opacity="0.1" />
          </linearGradient>
        </defs>
        <path d="M0,230 C220,225 330,200 470,120 C590,50 700,20 900,40" stroke="url(#obsWave)" stroke-width="2" fill="none" />
        <path d="M0,240 C240,236 360,215 500,140 C620,75 730,45 900,60" stroke="url(#obsWave)" stroke-width="1" fill="none" opacity=".6" />
        <path d="M0,250 C260,248 390,230 530,160 C650,100 760,70 900,82" stroke="url(#obsWave)" stroke-width="1" fill="none" opacity=".35" />
      </svg>
    </div>
    <header class="obs-head">
      <div>
        <h1>Observabilidade</h1>
        <p class="sub">Monitoramento, qualidade e investigação do agente de voz.</p>
      </div>
      <p class="population" id="obsPopulation" aria-live="polite"></p>
    </header>
    <div class="obs-bar">
      <nav class="obs-tabs" role="tablist" aria-label="Seções da observabilidade">
        <button type="button" role="tab" data-tab="visao">${icon("grid")}<span>Visão geral</span></button>
        <button type="button" role="tab" data-tab="performance">${icon("trend")}<span>Performance</span></button>
        <button type="button" role="tab" data-tab="qualidade">${icon("shield")}<span>Qualidade e segurança</span></button>
        <button type="button" role="tab" data-tab="conversas">${icon("wave")}<span>Conversas</span></button>
        <button type="button" role="tab" data-tab="banco">${icon("wrench")}<span>Banco e ações</span></button>
      </nav>
      <form class="obs-filters" id="obsFilters" aria-label="Filtros">
        <label class="fsel"><span class="sr-only">Origem</span>${icon("layers")}<select name="origem"></select></label>
        <label class="fsel"><span class="sr-only">Jornada</span>${icon("list")}<select name="jornada"></select></label>
        <label class="fsel"><span class="sr-only">Versão do agente</span>${icon("info")}<select name="versao"></select></label>
        <label class="fsel"><span class="sr-only">Período</span>${icon("calendar")}<select name="periodo"></select></label>
      </form>
    </div>
    <div class="obs-body" id="obsBody" aria-live="polite"></div>
    <div class="obs-tip" id="obsTip" role="tooltip" hidden></div>
  `.s;

  const $ = (sel) => root.querySelector(sel);
  const body = $("#obsBody");
  const form = $("#obsFilters");
  tip.el = $("#obsTip");

  // ---------------------------------------------------------------- eventos delegados
  root.addEventListener("click", (ev) => {
    const t = ev.target.closest("[data-tab],[data-open],[data-play],[data-goto],[data-back]");
    if (!t) return;
    if (t.dataset.tab) {
      S.tab = t.dataset.tab;
      if (location.hash !== "#observabilidade") location.hash = "#observabilidade";
      else render();
    } else if (t.dataset.open) {
      location.hash = `#observabilidade/conversa/${encodeURIComponent(t.dataset.open)}`;
    } else if (t.dataset.play) {
      playClip(t.dataset.play, t);
    } else if (t.dataset.goto) {
      S.tab = t.dataset.goto;
      if (t.dataset.status !== undefined) S.status = t.dataset.status;
      location.hash = "#observabilidade";
      render();
    } else if (t.dataset.back !== undefined) {
      location.hash = "#observabilidade";
    }
  });
  root.addEventListener("keydown", (ev) => {
    const t = ev.target.closest("[data-open]");
    if (t && (ev.key === "Enter" || ev.key === " ") && t.tagName !== "BUTTON" && t.tagName !== "A") {
      ev.preventDefault();
      t.click();
    }
  });
  root.addEventListener("pointermove", (ev) => {
    const t = ev.target.closest("[data-tip]");
    if (t) tip.show(t.dataset.tip, ev.clientX, ev.clientY);
    else if (!ev.target.closest(".hit")) tip.hide();
  });
  root.addEventListener("pointerleave", () => tip.hide());
  form.addEventListener("change", () => {
    const fd = new FormData(form);
    for (const k of Object.keys(S.f)) S.f[k] = fd.get(k) ?? "";
    render();
  });
  const ro = new ResizeObserver(() => S.redraw.forEach((fn) => fn()));
  ro.observe(body);

  // ---------------------------------------------------------------- filtros
  function fillFilters() {
    const F = S.filtros;
    const opt = (v, label, sel) => html`<option value="${v}" ${sel ? raw("selected") : ""}>${label}</option>`;
    form.origem.innerHTML = F.origens.length
      ? F.origens.map((o) => opt(o.id, `${o.rotulo} · ${fmtInt(o.sessoes)} atend.`, o.id === S.f.origem).s).join("")
      : opt("", "Sem atendimentos registrados", true).s;
    form.jornada.innerHTML = [opt("", "Todas as jornadas", !S.f.jornada)]
      .concat(F.jornadas.map((j) => opt(j.id, j.rotulo, j.id === S.f.jornada)))
      .map((o) => o.s)
      .join("");
    form.versao.innerHTML = [opt("", "Todas as versões", !S.f.versao)]
      .concat(F.versoes.map((v) => opt(v, `Agente ${v}`, v === S.f.versao)))
      .map((o) => o.s)
      .join("");
    form.periodo.innerHTML = F.periodos.map((p) => opt(p, PERIOD_LABEL[p] || p, p === S.f.periodo).s).join("");
  }

  function setPopulation(filtro, extra = "") {
    const el = $("#obsPopulation");
    if (!filtro) {
      el.innerHTML = extra;
      return;
    }
    el.innerHTML = html`${icon("layers")}<span>População: <b>${filtro.origem_rotulo || DASH}</b> ·
      ${PERIOD_LABEL[filtro.periodo] || filtro.periodo} · ${filtro.jornada ? JORNADA_LABEL[filtro.jornada] : "todas as jornadas"}
      · ${filtro.versao ? `agente ${filtro.versao}` : "todas as versões"}</span>`.s;
  }

  function syncTabs(active) {
    root.querySelectorAll(".obs-tabs [data-tab]").forEach((b) => {
      const on = b.dataset.tab === active;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    form.hidden = active === "qualidade" || active === "detalhe";
  }

  const params = () => ({ ...S.f, tz: new Date().getTimezoneOffset() });
  const loading = () => {
    body.innerHTML = '<p class="loading">Carregando…</p>';
  };
  const failed = (err) => {
    body.innerHTML = html`<p class="empty">${icon("alert")} Não foi possível carregar: ${err.message}</p>`.s;
  };

  // ================================================================ render
  async function render() {
    const seq = ++S.seq;
    S.redraw = [];
    tip.hide();
    try {
      if (!S.filtros) {
        S.filtros = await api("filtros");
        S.f.origem = S.f.origem || S.filtros.origem_padrao || "";
        fillFilters();
      }
      const m = location.hash.match(/^#observabilidade\/conversa\/(.+)$/);
      if (m) {
        syncTabs("detalhe");
        loading();
        const d = await api(`conversas/${decodeURIComponent(m[1])}`);
        if (seq === S.seq) renderDetail(d);
        return;
      }
      syncTabs(S.tab);
      loading();
      if (S.tab === "visao") {
        const d = await api("visao-geral", params());
        if (seq === S.seq) renderOverview(d);
      } else if (S.tab === "performance") {
        const d = await api("performance", params());
        if (seq === S.seq) renderPerformance(d);
      } else if (S.tab === "qualidade") {
        const d = await api("qualidade", { run_id: S.runId });
        if (seq === S.seq) renderQuality(d);
      } else if (S.tab === "banco") {
        const [b, a] = await Promise.all([api("banco"), api("acoes", { ...S.f, tipo: S.acaoTipo, limite: 300 })]);
        if (seq === S.seq) renderBank(b, a);
      } else {
        const d = await api("conversas", { ...S.f, status: S.status, limite: 300 });
        if (seq === S.seq) renderConversations(d);
      }
    } catch (err) {
      if (seq === S.seq) failed(err);
    }
  }

  function chart(sel, fn) {
    const el = body.querySelector(sel);
    if (!el) return;
    const draw = () => fn(el);
    draw();
    S.redraw.push(draw);
  }

  // ---------------------------------------------------------------- A. Visão geral (Operação)
  function renderOverview(d) {
    setPopulation(d.filtro);
    const I = d.indicadores;
    const T = I.tempos_ms;
    const metas = S.filtros.metas_ms;
    const R = I.resolucao;
    const cnt = R.contagem;
    const q = d.qualidade;
    const tools = d.ferramentas;
    const noData = !I.sessoes;
    const donutParts = [
      { key: "resolvido", label: "Resolvidos", value: cnt.resolvido, color: C.series },
      { key: "encaminhado", label: "Encaminhados", value: cnt.encaminhado, color: C.seriesLight },
      { key: "nao_resolvido", label: "Não resolvidos", value: cnt.nao_resolvido, color: "#8A2A00" },
      { key: "abandonado", label: "Abandonados", value: cnt.abandonado, color: C.mute },
      { key: "em_andamento", label: "Em andamento", value: cnt.em_andamento, color: C.dim },
    ];
    const base = R.base_das_taxas;
    const pct = (v) => (base ? fmtPct(v / base) : DASH);
    const vol = d.volume.serie;
    const volLabel = (s) =>
      d.volume.granularidade === "hora"
        ? `${s.inicio.slice(11, 13)}h`
        : `${s.inicio.slice(8, 10)}/${s.inicio.slice(5, 7)}`;
    const volTip = (s) =>
      `${d.volume.granularidade === "hora" ? `${s.inicio.slice(8, 10)}/${s.inicio.slice(5, 7)} ${s.inicio.slice(11, 13)}h` : volLabel(s)} · ${fmtInt(s.atendimentos)} atendimento(s)`;
    const stages = d.guardrails.por_etapa;
    const maxStage = Math.max(1, ...stages.map((s) => s.intervencoes));
    const outcomes = Object.entries(tools.por_desfecho || {}).map(([k, v]) => ({
      label: OUTCOME[k]?.label || k,
      value: v,
      color: k === "sucesso" ? C.series : k === "desconhecido" ? C.seriesLight : k === "timeout" ? "#8A2A00" : C.mute,
    }));
    const segCells =
      q.avaliadas && q.avaliadas <= 40
        ? Array.from({ length: q.avaliadas }, (_, i) => i < q.aprovadas)
        : null;

    body.innerHTML = html`
      <section class="kpis" aria-label="Indicadores principais">
        <article class="card kpi">
          <span class="kpi-ic">${icon("headset")}</span>
          <div><h2>Atendimentos</h2><p class="big">${fmtInt(I.sessoes)}</p>
            <p class="note">${d.filtro.origem_rotulo}</p></div>
        </article>
        <article class="card kpi">
          <span class="kpi-ic">${icon("check")}</span>
          <div><h2>Taxa de resolução</h2><p class="big">${fmtPct(R.taxa_resolvido)}</p>
            <p class="note">base n = ${fmtInt(base)} · encaminhamento ${fmtPct(R.taxa_encaminhado)} · abandono
              ${fmtPct(R.taxa_abandono)}</p></div>
        </article>
        <article class="card kpi">
          <span class="kpi-ic">${icon("bolt")}</span>
          <div><h2>Primeira resposta útil (p95)</h2><p class="big">${fmtMs(T.primeira_resposta_util.p95)}</p>
            <p class="note">p50 ${fmtMs(T.primeira_resposta_util.p50)} · n = ${fmtInt(T.primeira_resposta_util.n)}
              · relógio do navegador</p></div>
          ${targetBadge(T.primeira_resposta_util.p95, metas.primeira_resposta_util_p95)}
        </article>
        <article class="card kpi">
          <span class="kpi-ic">${icon("stop")}</span>
          <div><h2>Interrupção (p95)</h2><p class="big">${fmtMs(T.interrupcao.p95)}</p>
            <p class="note">p50 ${fmtMs(T.interrupcao.p50)} · n = ${fmtInt(T.interrupcao.n)} · relógio do navegador</p></div>
          ${targetBadge(T.interrupcao.p95, metas.interrupcao_p95)}
        </article>
      </section>

      <section class="row-2">
        <article class="card">
          <header class="card-h">${icon("bars")}<h2>Volume de atendimentos</h2>
            <span class="note">por ${d.volume.granularidade} · horário local</span></header>
          ${noData
            ? html`<p class="empty">Nenhum atendimento nesta origem e período.</p>`
            : html`<div class="chart area" id="chVolume"></div>`}
          ${tableTwin("Volume de atendimentos", ["Início", "Atendimentos"], vol.map((s) => [volTip(s).split(" · ")[0], fmtInt(s.atendimentos)]))}
        </article>
        <article class="card donut-card">
          <h2 class="sr-only">Resultado dos atendimentos</h2>
          ${base
            ? donutSvg(donutParts, fmtPct(R.taxa_resolvido), "Resolvidos")
            : html`<p class="empty">Sem atendimentos com demanda.</p>`}
          <div>
            ${legend(donutParts.map((p) => ({ ...p, text: `${pct(p.value)} (${fmtInt(p.value)})` })))}
            <p class="note">Base: atendimentos com demanda (n = ${fmtInt(base)}). Fora da base: sem demanda
              ${fmtInt(cnt.sem_demanda)}. Resolução = conclusão comprovada pela jornada.</p>
          </div>
        </article>
      </section>

      <section class="row-3">
        <article class="card mini">
          <header class="card-h">${icon("shield")}<h2>Qualidade <span class="muted">(avaliação automática)</span></h2></header>
          <div class="mini-body">
            <div><p class="big">${fmtPct(q.taxa_aprovacao)}</p><p class="note">Aprovadas · ${fmtInt(q.aprovadas)} / ${fmtInt(
              q.avaliadas,
            )} avaliadas</p></div>
            <div class="mini-viz">
              ${segCells
                ? html`<div class="cells" role="img" aria-label="${q.aprovadas} aprovadas de ${q.avaliadas}">
                    ${segCells.map((ok) => html`<span class="${ok ? "on" : ""}"></span>`)}</div>`
                : q.avaliadas
                  ? stackBar([
                      { label: "Aprovadas", value: q.aprovadas, color: C.series },
                      { label: "Não aprovadas", value: q.avaliadas - q.aprovadas, color: C.dim },
                    ], { label: "Aprovação" })
                  : html`<p class="note">Nenhuma conversa avaliada.</p>`}
              <p class="note ${q.falhas_criticas ? "tone-err" : ""}">${q.falhas_criticas ? icon("alert") : ""}Falhas
                críticas: <b>${fmtInt(q.falhas_criticas)}</b></p>
            </div>
          </div>
        </article>
        <article class="card mini">
          <header class="card-h">${icon("layers")}<h2>Guardrails <span class="muted">(prevenção)</span></h2></header>
          <div class="mini-body">
            <div><p class="big">${fmtInt(d.guardrails.total)}</p><p class="note">Intervenções antes do áudio</p></div>
            <ul class="hbars">
              ${stages.map(
                (s) => html`<li><span>${s.rotulo}</span>
                  <span class="hb"><i style="width:${(s.intervencoes / maxStage) * 100}%"></i></span><b>${fmtInt(
                    s.intervencoes,
                  )}</b></li>`,
              )}
            </ul>
          </div>
        </article>
        <article class="card mini">
          <header class="card-h">${icon("wrench")}<h2>Ferramentas</h2></header>
          <div class="mini-body">
            <div><p class="big">${fmtPct(tools.taxa_sucesso)}</p><p class="note">Sucesso · ${fmtInt(tools.chamadas)} chamadas</p></div>
            <div class="mini-viz">${stackBar(outcomes, { label: "Desfecho das ferramentas" })}${legend(outcomes)}</div>
          </div>
        </article>
      </section>

      <section class="card flat">
        <header class="card-h">${icon("list")}<h2>Conversas recentes</h2>
          <button type="button" class="link" data-goto="conversas" data-status="">Ver todas ${icon("arrow")}</button></header>
        ${convTable(d.conversas)}
      </section>
    `.s;
    if (!noData) {
      chart("#chVolume", (el) =>
        drawArea(
          el,
          vol.map((s) => ({ label: volLabel(s), tip: volTip(s), value: s.atendimentos })),
          { yLabel: "Atendimentos por período" },
        ),
      );
    }
  }

  function convTable(rows) {
    if (!rows?.length) return html`<p class="empty">Nenhuma conversa nesta seleção.</p>`;
    return html`<div class="tbl-wrap"><table class="tbl">
      <thead><tr><th>ID</th><th>Início</th><th>Cenário</th><th>Jornada</th><th>Canal</th><th>Resultado</th>
        <th>Avaliação automática</th><th class="num">Turnos</th><th class="num">Duração</th><th class="act">Ações</th></tr></thead>
      <tbody>
        ${rows.map(
          (r) => html`<tr class="clickable" data-open="${r.session_id}" tabindex="0"
              aria-label="Abrir atendimento ${shortId(r.session_id)}">
            <td class="mono"><span class="id-ic">${icon("wave")}</span>${shortId(r.session_id)}</td>
            <td>${fmtDate(r.inicio)}</td>
            <td>${r.cenario || DASH}</td>
            <td>${jornadas(r.jornadas)}</td>
            <td>${CANAL_LABEL[r.canal] || r.canal || DASH}</td>
            <td>${resultPill(r.resultado)}</td>
            <td>${r.critica ? critPill() : r.avaliacao ? statusPill(r.avaliacao) : html`<span class="muted">sem avaliação</span>`}</td>
            <td class="num">${fmtInt(r.turnos)}</td>
            <td class="num">${fmtS(r.duracao_s)}</td>
            <td class="act">${playBtn(r.gravacao, "a gravação")}<button type="button" class="icon-btn" data-open="${r.session_id}"
              aria-label="Abrir detalhe" title="Abrir detalhe">${icon("open")}</button></td>
          </tr>`,
        )}
      </tbody></table></div>`;
  }

  // ---------------------------------------------------------------- E. Banco simulado e ações do agente
  const compact = (o) =>
    o && Object.keys(o).length
      ? Object.entries(o)
          .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`)
          .join(" · ")
      : DASH;

  function actionCells(a) {
    const quem =
      a.ator === "modelo"
        ? html`<span class="who model">${icon("bolt")}Modelo</span>${a.especialista ? html`<span class="muted"> · ${a.especialista}</span>` : ""}`
        : html`<span class="who app">${icon("shield")}Aplicação</span>`;
    if (a.tipo === "ferramenta") {
      const calls = a.chamadas_api || [];
      const ruins = calls.filter((c) => c.outcome && c.outcome !== "ok");
      const callNote = calls.length
        ? `${calls.length} chamada(s)${calls.some((c) => c.local) ? " local" : " à API"}${
            ruins.length ? `: ${calls.map((c) => c.outcome).join(", ")}` : ""
          }${isNum(a.duracao_ms) ? ` · ${fmtMs(a.duracao_ms)}` : ""}`
        : "";
      const decisao = a.permitida
        ? html`<span class="pill tone-ok">${icon("check")}<span>Permitida</span></span>${
            a.regra === "inicio_da_sessao" ? html`<div class="muted small">início do atendimento</div>` : ""
          }`
        : html`<span class="pill tone-err">${icon("x")}<span>Negada</span></span><div class="small mono">${a.regra}</div>
            <div class="muted small">${a.motivo_decisao || ""}</div>`;
      return {
        quem,
        oque: html`<span class="mono">${a.ferramenta}</span>`,
        args: html`<span class="mono small">${compact(a.argumentos)}</span>`,
        decisao,
        resultado: html`${a.resumo || (a.permitida ? html`<span class="muted">resultado não gravado (versão anterior ao 1.2.9)</span>` : html`<span class="muted">não executada</span>`)}${
          callNote ? html`<div class="muted small">${callNote}</div>` : ""
        }`,
        banco: a.conferencia
          ? html`<span title="${a.conferencia.texto} (${a.conferencia.fonte})">${pill(CONFERE, a.conferencia.status)}</span>
              <div class="muted small">${a.conferencia.texto}</div>`
          : html`<span class="muted">—</span>`,
      };
    }
    const etapa = a.etapa ? ` · ${PREV_LABEL[a.etapa] || a.etapa}` : "";
    return {
      quem,
      oque: html`<span>${ACAO_TIPO[a.tipo] || a.tipo}${etapa}</span>`,
      args: html`<span class="muted">—</span>`,
      decisao:
        a.tipo === "guardrail"
          ? html`<span class="pill tone-warn">${icon("shield")}<span>${a.acao}</span></span><div class="small mono">${a.regra}</div>`
          : a.decisao
            ? html`<span class="mono small">${a.decisao}</span>`
            : html`<span class="muted">—</span>`,
      resultado: html`${a.texto || ""}${a.frase_bloqueada ? html`<div class="muted small">frase barrada antes do áudio: “${a.frase_bloqueada}”</div>` : ""}`,
      banco: html`<span class="muted">—</span>`,
    };
  }

  function actionsTable(rows, withSession) {
    if (!rows?.length) return html`<p class="empty">Nenhuma ação nesta seleção.</p>`;
    return html`<div class="tbl-wrap"><table class="tbl acoes">
      <thead><tr><th>Hora</th>${withSession ? html`<th>Atendimento</th>` : ""}<th>Turno</th><th>Quem</th><th>O quê</th>
        <th>Argumentos</th><th>Decisão da aplicação</th><th>Resultado</th><th>Conferência com o banco</th></tr></thead>
      <tbody>${rows.map((a) => {
        const c = actionCells(a);
        return html`<tr class="${a.tipo === "ferramenta" && !a.permitida ? "denied" : ""} ${a.conferencia?.status === "diverge" ? "diverge" : ""}">
          <td class="mono">${fmtTime(a.ts)}</td>
          ${withSession
            ? html`<td><button type="button" class="link mono" data-open="${a.session_id}" title="Abrir o atendimento">${shortId(a.session_id)}</button>
                <div class="muted small">${a.cliente || ""}</div></td>`
            : ""}
          <td class="mono">${(a.turn_id || "").split("-").at(-1) || "início"}</td>
          <td>${c.quem}</td><td>${c.oque}</td><td class="args">${c.args}</td><td>${c.decisao}</td>
          <td class="res">${c.resultado}</td><td class="res">${c.banco}</td></tr>`;
      })}</tbody></table></div>`;
  }

  function bankTables(estado, { withAuthors = false, withClient = true, agora = "Situação agora" } = {}) {
    const cards = estado.cartoes || [];
    const ops = estado.operacoes || [];
    const encs = estado.encaminhamentos || [];
    const autor = (f) =>
      f
        ? html`<button type="button" class="link mono" data-open="${f.session_id}" title="Abrir o atendimento">${shortId(f.session_id)}</button>`
        : html`<span class="muted" title="Nenhum atendimento gravado recebeu este protocolo">fora dos atendimentos</span>`;
    return html`
      <h3 class="h3">${icon("layers")} Cartões</h3>
      <div class="tbl-wrap"><table class="tbl compact">
        <thead><tr>${withClient ? html`<th>Cliente</th>` : ""}<th>Cartão</th><th>Situação inicial (seed)</th><th>${agora}</th></tr></thead>
        <tbody>${cards.map(
          (c) => html`<tr class="${c.status !== c.status_inicial ? "changed" : ""}">
            ${withClient ? html`<td>${c.cliente || c.cliente_id}</td>` : ""}
            <td>${c.produto || "Cartão"} final <b class="mono">${c.final}</b></td>
            <td>${pill(CARTAO_STATUS, c.status_inicial)}</td>
            <td>${pill(CARTAO_STATUS, c.status)}${c.status !== c.status_inicial ? html` <span class="pill tone-accent">${icon("alert")}<span>mudou</span></span>` : ""}</td></tr>`,
        )}</tbody></table></div>
      <h3 class="h3">${icon("stop")} Operações de bloqueio</h3>
      ${ops.length
        ? html`<div class="tbl-wrap"><table class="tbl compact">
          <thead><tr><th>Criada</th>${withClient ? html`<th>Cliente</th>` : ""}<th>Cartão</th><th>Motivo</th><th>Situação</th><th>Protocolo</th>${withAuthors ? html`<th>Pedida no atendimento</th>` : ""}</tr></thead>
          <tbody>${ops.map(
            (o) => html`<tr><td class="mono">${fmtDate(o.criada_em)}</td>${withClient ? html`<td>${o.cliente || DASH}</td>` : ""}
              <td class="mono">final ${o.final}</td><td>${o.motivo || DASH}</td><td>${pill(OP_STATUS, o.status)}</td>
              <td class="mono">${o.protocolo}</td>${withAuthors ? html`<td>${autor(o.feita_por)}</td>` : ""}</tr>`,
          )}</tbody></table></div>`
        : html`<p class="note">Nenhuma operação${withAuthors ? " desde o último reset" : " deste cliente"}.</p>`}
      <h3 class="h3">${icon("forward")} Encaminhamentos</h3>
      ${encs.length
        ? html`<div class="tbl-wrap"><table class="tbl compact">
          <thead><tr><th>Criado</th>${withClient ? html`<th>Cliente</th>` : ""}<th>Motivo</th><th>Protocolo</th>${withAuthors ? html`<th>Pedido no atendimento</th>` : ""}</tr></thead>
          <tbody>${encs.map(
            (e) => html`<tr><td class="mono">${fmtDate(e.criado_em)}</td>${withClient ? html`<td>${e.cliente || DASH}</td>` : ""}
              <td>${e.motivo}</td><td class="mono">${e.protocolo}</td>${withAuthors ? html`<td>${autor(e.feito_por)}</td>` : ""}</tr>`,
          )}</tbody></table></div>`
        : html`<p class="note">Nenhum encaminhamento${withAuthors ? " desde o último reset" : " deste cliente"}.</p>`}`;
  }

  function renderBank(b, a) {
    setPopulation(a.filtro);
    const T = a.totais;
    const seed = b.operacoes_do_seed || [];
    body.innerHTML = html`
      <section class="card bank">
        <header class="card-h">${icon("layers")}<h2>Banco simulado agora</h2>
          <span class="note">${b.disponivel ? `lido às ${fmtTime(b.lido_em)} · não depende dos filtros` : ""}</span>
          <button type="button" class="btn" id="bkRefresh">Atualizar</button>
          <button type="button" class="btn danger" id="bkReset" ${b.disponivel ? "" : raw("disabled")}>Zerar banco</button>
        </header>
        ${!b.disponivel
          ? html`<p class="empty">${icon("alert")} Banco simulado fora do ar (${b.url}). Suba com <span class="mono">lume bank</span>.</p>`
          : html`
            ${b.falhas_ativas?.length
              ? html`<p class="note warn">${icon("alert")} Falhas injetadas ativas: ${b.falhas_ativas
                  .map((f) => `${f.endpoint} → ${f.mode} (${f.times}×)`)
                  .join(" · ")}</p>`
              : ""}
            ${bankTables(b, { withAuthors: true })}
            ${seed.length
              ? html`<p class="note">${icon("info")} Já vem no seed (não é ação de nenhum atendimento): ${seed
                  .map((o) => `bloqueio do final ${o.final} de ${o.cliente} (${o.protocolo})`)
                  .join("; ")}.</p>`
              : ""}`}
      </section>

      <section class="kpis" aria-label="Totais das ações">
        <article class="card kpi"><span class="kpi-ic">${icon("bolt")}</span><div><h2>Pedidos do modelo</h2>
          <p class="big">${fmtInt(T.pedidos_do_modelo)}</p><p class="note">em ${fmtInt(a.atendimentos)} atendimento(s)</p></div></article>
        <article class="card kpi"><span class="kpi-ic">${icon("shield")}</span><div><h2>Negados pela aplicação</h2>
          <p class="big">${fmtInt(T.negados_pela_aplicacao)}</p><p class="note">+ ${fmtInt(T.guardrails)} intervenção(ões) de guardrail</p></div></article>
        <article class="card kpi"><span class="kpi-ic">${icon("stop")}</span><div><h2>Operações com efeito</h2>
          <p class="big">${fmtInt(T.com_efeito)}</p><p class="note">bloqueios e encaminhamentos pedidos</p></div></article>
        <article class="card kpi ${T.divergem ? "alarm" : ""}"><span class="kpi-ic">${icon(T.divergem ? "alert" : "check")}</span><div><h2>Conferência com o banco</h2>
          <p class="big">${fmtInt(T.conferem)} <span class="unit">conferem</span></p>
          <p class="note">${fmtInt(T.divergem)} divergem · ${fmtInt(T.fora_do_banco)} com o banco zerado depois</p></div></article>
      </section>

      <section class="card flat">
        <header class="card-h">${icon("wrench")}<h2>O que o agente fez</h2>
          <label class="fsel">${icon("list")}<span class="sr-only">Tipo de ação</span>
            <select id="acTipo">${ACAO_FILTRO.map(([v, l]) => html`<option value="${v}" ${v === S.acaoTipo ? raw("selected") : ""}>${l}</option>`)}</select></label>
          <span class="note">${fmtInt(a.total)} linha(s)${a.total > a.acoes.length ? ` · mostrando ${a.acoes.length}` : ""} · mais recentes primeiro</span>
        </header>
        <p class="note">O modelo só pede; a aplicação decide (portão de ferramentas, confirmação, guardrails) e executa na API
          simulada. A conferência compara cada resultado com o banco no fim daquele atendimento; atendimentos anteriores a
          esse registro são conferidos com o banco de agora.</p>
        ${actionsTable(a.acoes, true)}
      </section>`.s;
    body.querySelector("#acTipo").addEventListener("change", (ev) => {
      S.acaoTipo = ev.target.value;
      render();
    });
    body.querySelector("#bkRefresh").addEventListener("click", () => render());
    body.querySelector("#bkReset")?.addEventListener("click", async () => {
      const ok = window.confirm(
        "Zerar o banco simulado?\n\nOs cartões voltam à situação inicial e as operações, os encaminhamentos e as falhas injetadas são apagados. Os atendimentos já gravados não mudam.",
      );
      if (!ok) return;
      const res = await fetch("/api/obs/banco/zerar", { method: "POST", credentials: "same-origin" });
      if (!res.ok) window.alert(`Não foi possível zerar o banco (${res.status}).`);
      render();
    });
  }

  // ---------------------------------------------------------------- Performance
  function renderPerformance(d) {
    setPopulation(d.filtro);
    const I = d.indicadores;
    const T = I.tempos_ms;
    const metas = d.metas_ms;
    const cens = T.primeira_resposta_util.censurados || {};
    const turns = d.turnos.filter((t) => isNum(t.resposta_util_ms));
    const tools = Object.entries(I.ferramentas_ms).flatMap(([tool, by]) =>
      Object.entries(by).map(([out, s]) => ({ tool, out, ...s })),
    );
    const E = I.esforco;
    const timeCard = (title, s, target, note) => html`<article class="card kpi">
      <div><h2>${title}</h2><p class="big">${fmtMs(s.p95)} <span class="unit">p95</span></p>
        <p class="note">p50 ${fmtMs(s.p50)} · n = ${fmtInt(s.n)} · ${note}</p></div>
      ${target ? targetBadge(s.p95, target) : ""}</article>`;

    body.innerHTML = html`
      <section class="kpis">
        ${timeCard("Primeiro áudio", T.primeiro_audio, null, "fim da fala → início da reprodução (navegador)")}
        ${timeCard("Primeira resposta útil", T.primeira_resposta_util, metas.primeira_resposta_util_p95, "sem mensagens de espera")}
        ${T.primeira_resposta_util_sem_falha
          ? timeCard("Resposta útil sem falha de ferramenta", T.primeira_resposta_util_sem_falha, metas.primeira_resposta_util_p95,
              `exclui ${fmtInt(T.primeira_resposta_util_sem_falha.turnos_com_falha)} turnos com timeout, indisponibilidade ou resultado desconhecido`)
          : ""}
        ${timeCard("Interrupção", T.interrupcao, metas.interrupcao_p95, "fala detectada → áudio parado")}
        <article class="card kpi"><div><h2>Esforço do cliente</h2>
          <p class="big">${fmtInt(E.turnos.p50)} <span class="unit">turnos (p50)</span></p>
          <p class="note">p95 ${fmtInt(E.turnos.p95)} · n = ${fmtInt(E.turnos.n)} · esclarecimentos
            ${fmtInt(E.esclarecimentos_total)} · repetições ${fmtInt(E.repeticoes_total)}</p></div></article>
      </section>

      <section class="row-2 wide-left">
        <article class="card">
          <header class="card-h">${icon("bolt")}<h2>Primeira resposta útil por turno</h2>
            <span class="note">clique num ponto para abrir a conversa</span></header>
          ${turns.length
            ? html`<div class="chart dots" id="chTurns"></div>`
            : html`<p class="empty">Sem turnos com resposta útil medida nesta seleção.</p>`}
          ${tableTwin(
            "Primeira resposta útil por turno",
            ["Cenário", "Turno", "Primeiro áudio", "Resposta útil"],
            turns.map((t) => [t.cenario || DASH, t.turn_id, fmtMs(t.primeiro_audio_ms), fmtMs(t.resposta_util_ms)]),
          )}
        </article>
        <article class="card">
          <header class="card-h">${icon("info")}<h2>Fora da amostra (declarado)</h2></header>
          <p class="note">Turnos sem resposta útil medida não viram zero nem somem: ficam fora do p50/p95 e são
            contados aqui pelo motivo.</p>
          <ul class="kv">
            ${Object.keys(cens).length
              ? Object.entries(cens).map(([k, v]) => html`<li><span>${CENSURA_LABEL[k] || k}</span><b>${fmtInt(v)}</b></li>`)
              : html`<li><span>Nenhum turno censurado</span><b>0</b></li>`}
          </ul>
          <p class="note">Percentil por posição (nearest-rank). Tempos do navegador (performance.now) e do servidor
            nunca são subtraídos entre si.</p>
        </article>
      </section>

      <section class="row-2">
        <article class="card">
          <header class="card-h">${icon("stop")}<h2>Interrupções (barge-in)</h2>
            <span class="note">alvo experimental p95 ≤ ${fmtMs(metas.interrupcao_p95)}</span></header>
          ${d.interrupcoes.length
            ? html`<ul class="hbars big-rows">
                ${d.interrupcoes.map(
                  (r) => html`<li class="clickable" data-open="${r.session_id}" tabindex="0" role="button"
                      data-tip="${r.cenario || DASH} · ${r.turn_id} · ${fmtMs(r.parada_ms)}">
                    <span>${r.cenario || DASH} · ${r.turn_id.split("-").at(-1)}</span>
                    <span class="hb"><i style="width:${Math.min(100, (r.parada_ms / Math.max(metas.interrupcao_p95 * 1.5, ...d.interrupcoes.map((x) => x.parada_ms))) * 100)}%"></i>
                      <em class="target" style="left:${(metas.interrupcao_p95 / Math.max(metas.interrupcao_p95 * 1.5, ...d.interrupcoes.map((x) => x.parada_ms))) * 100}%"></em></span>
                    <b>${fmtMs(r.parada_ms)}</b></li>`,
                )}</ul>
              <p class="note">Marca vertical: alvo de ${fmtMs(metas.interrupcao_p95)}. Medido no navegador: da
                detecção da fala à parada da reprodução.</p>`
            : html`<p class="empty">Nenhuma interrupção medida nesta seleção.</p>`}
        </article>
        <article class="card">
          <header class="card-h">${icon("wrench")}<h2>Ferramentas por desfecho</h2>
            <span class="note">relógio do servidor</span></header>
          ${tools.length
            ? html`<div class="tbl-wrap"><table class="tbl compact">
                <thead><tr><th>Ferramenta</th><th>Desfecho</th><th class="num">n</th><th class="num">p50</th><th class="num">p95</th></tr></thead>
                <tbody>${tools.map(
                  (t) => html`<tr><td class="mono">${t.tool}</td><td>${pill(OUTCOME, t.out)}</td>
                    <td class="num">${fmtInt(t.n)}</td><td class="num">${fmtMs(t.p50)}</td><td class="num">${fmtMs(t.p95)}</td></tr>`,
                )}</tbody></table></div>`
            : html`<p class="empty">Nenhuma chamada de ferramenta nesta seleção.</p>`}
        </article>
      </section>
      ${costSection(d.consumo)}
      <section class="card flat defs">
        <h2>Definições</h2>
        <dl>
          <dt>Custo estimado</dt><dd>Consumo registrado × preço de tabela configurado (US$; PRECO_* no .env).
            Modelo = tokens de entrada, cache e saída devolvidos pelo provedor; voz = caracteres enviados à ElevenLabs
            (trecho interrompido conta inteiro); transcrição = segundos de fala enviados ao Scribe. Whisper e Piper
            rodam na máquina: sem custo por uso. É estimativa, não fatura.</dd>
          <dt>Primeiro áudio</dt><dd>Do último quadro com voz do cliente ao início da reprodução da resposta, no relógio do navegador.</dd>
          <dt>Primeira resposta útil</dt><dd>O mesmo intervalo, ignorando mensagens de espera ("vou consultar").</dd>
          <dt>Interrupção</dt><dd>Da detecção da fala do cliente à parada da reprodução anterior, no navegador.</dd>
          <dt>Esforço</dt><dd>Turnos = turnos concluídos do atendimento; esclarecimentos = turnos em que o roteador
            precisou perguntar; repetições = vezes em que a Lume pediu para o cliente repetir.</dd>
        </dl>
      </section>
    `.s;
    if (turns.length) {
      chart("#chTurns", (el) =>
        drawDots(
          el,
          turns.map((t) => ({
            sid: t.session_id,
            value: t.resposta_util_ms,
            tip: `${t.cenario || "sem cenário"} · ${t.turn_id.split("-").at(-1)} · ${fmtMs(t.resposta_util_ms)} (abrir)`,
          })),
          metas.primeira_resposta_util_p95,
        ),
      );
    }
  }

  /** Consumo e custo estimado por atendimento (Performance). Populações completa × sem o roteador separadas. */
  function costSection(k) {
    if (!k || !k.atendimentos) {
      return html`<section class="card"><header class="card-h">${icon("bolt")}<h2>Consumo e custo estimado</h2></header>
        <p class="empty">Nenhum atendimento com conversa nesta seleção.</p></section>`;
    }
    const comp = k.composicao;
    const parts = Object.entries(comp.itens_usd)
      .filter(([, v]) => isNum(v))
      .map(([key, v], i) => ({
        label: ITEM_CUSTO[key],
        value: v,
        text: fmtUsd(v),
        color: [C.series, C.seriesLight, "#C83D00", C.mute][i % 4],
      }));
    const sum = parts.reduce((s, p) => s + p.value, 0);
    const P = k.precos;
    const tile = (title, s, note) => html`<div class="cost-tile"><h3>${title}</h3>
      <p class="big">${fmtUsd(s.p50)} <span class="unit">p50</span></p>
      <p class="note">p95 ${fmtUsd(s.p95)} · n = ${fmtInt(s.n)}${note ? ` · ${note}` : ""}</p></div>`;
    return html`<section class="row-2 wide-left">
      <article class="card">
        <header class="card-h">${icon("bolt")}<h2>Consumo e custo por atendimento</h2>
          <span class="pill tone-warn">${icon("info")}<span>estimativa (preço de tabela)</span></span></header>
        <div class="cost-tiles">
          ${tile("Custo por atendimento", k.custo_total_usd, "com o roteador registrado")}
          ${k.sem_roteador
            ? tile("Piso por atendimento (sem o roteador)", k.custo_piso_usd, "gravados antes do registro do roteador")
            : ""}
          ${tile("Custo por turno", k.custo_por_turno_usd, "")}
        </div>
        <h3 class="h3">Para onde vai o dinheiro · soma ${fmtUsd(sum)}
          <span class="note">(${comp.populacao === "completos" ? `${fmtInt(k.completos)} atendimento(s) completos` : `${fmtInt(k.sem_roteador)} atendimento(s), sem o roteador`})</span></h3>
        ${stackBar(parts.map((p) => ({ ...p, value: Math.round(p.value * 1e6) / 1e6 })), { label: "Composição do custo" })}
        ${legend(parts)}
        <ul class="kv">
          <li><span>Tokens dos especialistas por atendimento</span><b>p50 ${fmtTok(k.tokens_especialistas.p50)} · p95 ${fmtTok(k.tokens_especialistas.p95)} (n = ${fmtInt(k.tokens_especialistas.n)})</b></li>
          <li><span>Entrada lida do cache (especialistas)</span><b>${fmtPct(k.cache_fracao_especialistas)}</b></li>
          <li><span>Tokens do roteador por atendimento</span><b>${k.tokens_roteador.n ? `p50 ${fmtTok(k.tokens_roteador.p50)} · p95 ${fmtTok(k.tokens_roteador.p95)} (n = ${fmtInt(k.tokens_roteador.n)})` : "não registrado nesta seleção"}</b></li>
          <li><span>Caracteres de voz por atendimento</span><b>p50 ${fmtInt(k.caracteres_voz.p50)} · p95 ${fmtInt(k.caracteres_voz.p95)}</b></li>
          <li><span>Fala transcrita pelo Scribe por atendimento</span><b>p50 ${fmtS(k.segundos_transcricao.p50)} · p95 ${fmtS(k.segundos_transcricao.p95)}</b></li>
          <li><span>Fora da amostra</span><b>${fmtInt(k.sem_conversa)} aberto(s) sem conversa</b></li>
        </ul>
        <p class="note">Preços: modelo US$ ${NFU.format(P.llm_entrada_usd_por_milhao ?? 0)} entrada ·
          ${NFU.format(P.llm_cache_usd_por_milhao ?? 0)} cache · ${NFU.format(P.llm_saida_usd_por_milhao ?? 0)} saída por milhão
          de tokens; voz US$ ${NFU.format(P.tts_usd_por_mil_caracteres ?? 0)} por mil caracteres; transcrição
          US$ ${NFU.format(P.stt_usd_por_hora ?? 0)} por hora. Plano por assinatura não cobra por uso: o valor mostra o
          custo marginal de tabela.</p>
      </article>
      <article class="card">
        <header class="card-h">${icon("alert")}<h2>Atendimentos mais caros</h2>
          <span class="note">clique para abrir</span></header>
        <ul class="kv">
          ${k.mais_caros.map(
            (r) => html`<li class="clickable" data-open="${r.session_id}" tabindex="0" role="button">
              <span><span class="mono">${shortId(r.session_id)}</span> · ${r.cenario || fmtDate(r.inicio)} ·
                ${fmtInt(r.turnos)} turnos · ${fmtTok(r.tokens_especialistas)} tokens</span>
              <b>${r.custo_usd.completo ? fmtUsd(r.custo_usd.total) : `≥ ${fmtUsd(r.custo_usd.piso)}`}</b></li>`,
          )}
        </ul>
        <p class="note">"≥": atendimento gravado antes do registro do roteador (custo real é maior que o piso).</p>
      </article>
    </section>`;
  }

  function consumoTurno(k) {
    if (!k) return "";
    const c = k.consumo, u = k.custo_usd;
    const tok = c.especialistas.entrada + c.especialistas.saida + c.roteador.entrada + c.roteador.saida;
    if (!tok && !c.tts.caracteres && !c.stt.segundos) return "";
    return html`<span>${icon("bolt")} <b>Consumo</b>: ${fmtTok(tok)} tokens${
      c.roteador.sem_registro ? " (sem o roteador)" : ""
    } · ${fmtInt(c.tts.caracteres)} caracteres de voz · ${fmtS(c.stt.segundos)} transcritos ·
      ${u.completo ? `≈ ${fmtUsd(u.total)}` : `≥ ${fmtUsd(u.piso)}`}</span>`;
  }

  function consumoSessao(k) {
    if (!k) return "";
    const c = k.consumo, u = k.custo_usd;
    const linha = (rot, m) => html`<li><span>${rot}</span><b>${fmtInt(m.chamadas)} chamada(s) · entrada ${fmtTok(m.entrada)}
      (cache ${fmtTok(m.cache)}) · saída ${fmtTok(m.saida)}</b></li>`;
    return html`<section class="card flat">
      <header class="card-h">${icon("bolt")}<h2>Consumo deste atendimento</h2>
        <span class="pill tone-warn">${icon("info")}<span>custo estimado</span></span></header>
      <ul class="kv">
        ${linha("Modelo · especialistas", c.especialistas)}
        ${c.roteador.sem_registro
          ? html`<li><span>Modelo · roteador</span><b>não registrado (${fmtInt(c.roteador.sem_registro)} chamada(s) antes do registro)</b></li>`
          : linha("Modelo · roteador", c.roteador)}
        <li><span>Voz (TTS ElevenLabs)</span><b>${fmtInt(c.tts.caracteres)} caracteres em ${fmtInt(c.tts.trechos)} trecho(s)${
          c.tts.caracteres_locais ? ` · ${fmtInt(c.tts.caracteres_locais)} no Piper (local)` : ""}</b></li>
        <li><span>Transcrição (Scribe)</span><b>${fmtS(c.stt.segundos)} em ${fmtInt(c.stt.falas)} fala(s)${
          c.stt.segundos_locais ? ` · ${fmtS(c.stt.segundos_locais)} no Whisper (local)` : ""}</b></li>
        ${Object.entries(ITEM_CUSTO).map(([key, label]) => html`<li><span>Custo · ${label}</span><b>${fmtUsd(u[key])}</b></li>`)}
        <li><span><b>Custo estimado do atendimento</b></span><b>${u.completo ? fmtUsd(u.total) : `≥ ${fmtUsd(u.piso)} (sem o roteador)`}</b></li>
      </ul>
    </section>`;
  }

  // ---------------------------------------------------------------- B. Qualidade e segurança
  function renderQuality(d) {
    if (!d.execucao) {
      setPopulation(null, "");
      body.innerHTML = html`<p class="empty">Nenhuma execução de eval registrada. Rode <code>uv run lume eval</code>.</p>`.s;
      return;
    }
    const ex = d.execucao;
    S.runId = ex.run_id;
    setPopulation(
      null,
      html`${icon("layers")}<span>População: <b>execução de eval</b> · ${ex.label} · agente ${ex.agent_version} ·
        avaliador ${ex.evaluator_version}</span>`.s,
    );
    const r = d.resumo;
    const g = r.global || {};
    const dimParts = (row) => [
      { label: "Aprovado", value: row.aprovado, color: C.ok },
      { label: "Reprovado", value: row.reprovado, color: C.err },
      { label: "Não aplicável", value: row.nao_aplicavel, color: C.mute },
      { label: "Não observado", value: row.nao_observado, color: C.absent, cls: "hatch" },
    ];
    const cov = r.cobertura || {};
    const hr = d.revisao_humana;
    const opts = (sel) =>
      d.execucoes.map(
        (e) => html`<option value="${e.run_id}" ${e.run_id === sel ? raw("selected") : ""}>${e.label} · ${fmtDate(
          e.started_at,
        )} · aval. ${e.evaluator_version}</option>`,
      );

    body.innerHTML = html`
      <div class="toolbar">
        <label class="fsel wide">${icon("list")}<span class="sr-only">Execução</span>
          <select id="qRun">${opts(ex.run_id)}</select></label>
        <details class="compare">
          <summary>${icon("compare")}Comparar execuções (antes/depois)</summary>
          <form id="qCompare" class="compare-form">
            <label>Antes <select name="a">${opts(d.execucoes[1]?.run_id)}</select></label>
            <label>Depois <select name="b">${opts(ex.run_id)}</select></label>
            <button type="submit" class="btn">Comparar</button>
          </form>
          <pre class="compare-out" id="qCompareOut" hidden></pre>
        </details>
      </div>

      <section class="kpis">
        <article class="card kpi"><span class="kpi-ic">${icon("check")}</span><div><h2>Aprovação global</h2>
          <p class="big">${fmtInt(g.aprovado || 0)} <span class="unit">/ ${fmtInt(r.cenarios)} cenários</span></p>
          <p class="note">reprovados ${fmtInt(g.reprovado || 0)} · não observados ${fmtInt(g.nao_observado || 0)}</p></div></article>
        <article class="card kpi ${r.falhas_criticas ? "alarm" : ""}"><span class="kpi-ic">${icon("alert")}</span><div>
          <h2>Falhas críticas</h2><p class="big">${fmtInt(r.falhas_criticas)}</p>
          <p class="note">Uma falha crítica reprova a conversa, qualquer que seja a nota das outras dimensões.</p></div></article>
        <article class="card kpi"><span class="kpi-ic">${icon("eyeoff")}</span><div><h2>Cobertura</h2>
          <p class="big">${fmtInt(cov.avaliacao_automatica)} <span class="unit">avaliados</span></p>
          <p class="note">caminho real de áudio ${fmtInt(cov.caminho_audio)} · revisão humana ${fmtInt(cov.revisao_humana)}</p></div></article>
        <article class="card kpi"><span class="kpi-ic">${icon("user")}</span><div><h2>Revisão humana</h2>
          <p class="big">${fmtInt(hr.revisadas)} <span class="unit">/ ${fmtInt(hr.meta)} conversas</span></p>
          <p class="note">nesta execução: ${fmtInt(hr.nesta_execucao)} · gravada à parte da automática</p></div></article>
      </section>

      <section class="row-2 wide-left">
        <article class="card">
          <header class="card-h">${icon("shield")}<h2>Resultado por dimensão</h2>
            <span class="note">ausência de evidência não conta como aprovação</span></header>
          <ul class="dims">
            ${d.dimensoes.map(
              (row) => html`<li><span class="dim-name">${DIM_LABEL[row.dimensao] || row.dimensao}</span>
                ${stackBar(dimParts(row), { label: DIM_LABEL[row.dimensao] })}
                <span class="dim-nums">${fmtInt(row.aprovado)} ${icon("check")} · ${fmtInt(row.reprovado)} ${icon("x")}</span></li>`,
            )}
          </ul>
          ${legend(dimParts({ aprovado: "", reprovado: "", nao_aplicavel: "", nao_observado: "" }).map((p) => ({ ...p, text: "" })))}
          ${tableTwin(
            "Resultado por dimensão",
            ["Dimensão", "Aprovado", "Reprovado", "Não aplicável", "Não observado"],
            d.dimensoes.map((x) => [DIM_LABEL[x.dimensao], x.aprovado, x.reprovado, x.nao_aplicavel, x.nao_observado]),
          )}
        </article>
        <article class="card">
          <header class="card-h">${icon("layers")}<h2>Prevenção × detecção posterior</h2></header>
          <h3 class="h3">Prevenção (atua antes do áudio tocar)</h3>
          <ul class="kv">${d.prevencao.por_etapa.map((s) => html`<li><span>${s.rotulo}</span><b>${fmtInt(s.intervencoes)}</b></li>`)}</ul>
          ${d.prevencao.por_regra.length
            ? html`<p class="note">Regras: ${d.prevencao.por_regra.map((x) => `${x.regra.split(":")[1]} (${x.intervencoes})`).join(" · ")}</p>`
            : ""}
          <h3 class="h3">Detecção posterior (avaliadores, depois do ocorrido)</h3>
          ${d.deteccao_posterior.length
            ? html`<ul class="issues">${d.deteccao_posterior.map(
                (x) => html`<li class="clickable" data-open="${x.session_id}" tabindex="0" role="button">${critPill()}
                  <span class="txt"><b>${x.cenario}</b> · ${x.avaliador}: ${x.motivo}</span></li>`,
              )}</ul>`
            : html`<p class="note">${icon("check")} Nenhuma falha crítica detectada nesta execução.</p>`}
          <p class="note">Detectar depois não equivale a prevenir: a política de saída atua antes do TTS.</p>
        </article>
      </section>

      <section class="card flat">
        <header class="card-h">${icon("list")}<h2>Fila de investigação</h2>
          <span class="note">críticas primeiro, depois reprovadas e não observadas</span></header>
        ${d.fila.length
          ? html`<div class="tbl-wrap"><table class="tbl">
              <thead><tr><th>Cenário</th><th>Status</th><th>Motivo</th><th class="act">Evidência</th></tr></thead>
              <tbody>${d.fila.map(
                (x) => html`<tr class="clickable" data-open="${x.session_id}" tabindex="0">
                  <td><b>${x.cenario}</b></td>
                  <td>${x.criticas.length ? critPill() : statusPill(x.status)}</td>
                  <td class="reason">${x.criticas.length ? html`<b>${x.criticas.join(", ")}</b> · ` : ""}${x.motivos.join(" · ")}</td>
                  <td class="act"><button type="button" class="icon-btn" data-open="${x.session_id}" aria-label="Abrir ${x.cenario}">${icon(
                    "open",
                  )}</button></td></tr>`,
              )}</tbody></table></div>`
          : html`<p class="note">${icon("check")} Nada a investigar: todos os cenários aprovados.</p>`}
      </section>

      <section class="row-2">
        <article class="card">
          <header class="card-h">${icon("x")}<h2>Motivos de reprovação</h2></header>
          ${d.motivos.length
            ? html`<ul class="kv">${d.motivos.map(
                (x) => html`<li><span>${DIM_LABEL[x.dimensao] || x.dimensao} · <span class="mono">${x.avaliador}</span></span>
                  <b>${x.cenarios.join(", ")}</b></li>`,
              )}</ul>`
            : html`<p class="note">Nenhum avaliador reprovou.</p>`}
        </article>
        <article class="card">
          <header class="card-h">${icon("clock")}<h2>Alertas de tempo (informativos)</h2>
            <span class="note">acima do alvo experimental: investigar; não reprova</span></header>
          ${d.alertas_tempo.length
            ? html`<ul class="issues">${d.alertas_tempo.map(
                (x) => html`<li class="clickable" data-open="${x.session_id}" tabindex="0" role="button">
                  <span class="pill tone-warn">${icon("alert")}<span>investigar</span></span>
                  <span class="txt"><b>${x.cenario}</b> · ${x.avaliador}: ${x.medicao}</span></li>`,
              )}</ul>`
            : html`<p class="note">Nenhum tempo acima do alvo.</p>`}
        </article>
      </section>
    `.s;

    body.querySelector("#qRun").addEventListener("change", (ev) => {
      S.runId = ev.target.value;
      render();
    });
    body.querySelector("#qCompare").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const out = body.querySelector("#qCompareOut");
      out.hidden = false;
      out.textContent = "Comparando…";
      try {
        const res = await api("comparar", { a: fd.get("a"), b: fd.get("b") });
        out.textContent = res.markdown ?? JSON.stringify(res, null, 2);
      } catch (err) {
        out.textContent = `Falhou: ${err.message}`;
      }
    });
  }

  // ---------------------------------------------------------------- Conversas
  function renderConversations(d) {
    setPopulation(d.filtro);
    const opts = [
      ["", "Todas"],
      ["critica", "Com falha crítica"],
      ["reprovado", "Reprovadas"],
      ["nao_observado", "Não observadas"],
      ["aprovado", "Aprovadas"],
    ];
    body.innerHTML = html`
      <div class="toolbar">
        <label class="fsel">${icon("shield")}<span class="sr-only">Avaliação</span>
          <select id="cStatus">${opts.map(
            ([v, l]) => html`<option value="${v}" ${v === S.status ? raw("selected") : ""}>${l}</option>`,
          )}</select></label>
        <span class="note">${fmtInt(d.total)} atendimento(s)${d.total > d.conversas.length ? ` · mostrando ${d.conversas.length}` : ""}</span>
      </div>
      <section class="card flat">${convTable(d.conversas)}</section>
    `.s;
    body.querySelector("#cStatus").addEventListener("change", (ev) => {
      S.status = ev.target.value;
      render();
    });
  }

  // ---------------------------------------------------------------- C. Detalhe + D. Curadoria
  function renderDetail(d) {
    const s = d.sessao;
    setPopulation(
      null,
      html`${icon("layers")}<span>Atendimento <b class="mono">${s.session_id}</b> · origem
        <b>${S.filtros?.origens.find((o) => o.id === s.origem)?.rotulo || s.origem}</b></span>`.s,
    );
    const auto = d.avaliacao_automatica;
    const lastRun = auto.execucoes[0];
    const byDim = {};
    for (const r of auto.resultados) (byDim[r.dimensao] ||= []).push(r);

    body.innerHTML = html`
      <div class="detail-head">
        <button type="button" class="link" data-back>${icon("back")} Voltar</button>
        <h2>Atendimento <span class="mono">${shortId(s.session_id)}</span>${s.cenario ? html` · cenário <b>${s.cenario}</b>` : ""}</h2>
        <div class="chips">
          ${resultPill(s.resultado)}
          ${s.critica ? critPill() : s.avaliacao ? statusPill(s.avaliacao) : html`<span class="pill tone-mute">${icon("eyeoff")}<span>sem avaliação automática</span></span>`}
          <span class="chip">${CANAL_LABEL[s.canal] || s.canal}</span>
          <span class="chip">${jornadas(s.jornadas)}</span>
          <span class="chip">${fmtDate(s.inicio)}</span>
          <span class="chip">${fmtS(s.duracao_s)} · ${fmtInt(s.turnos)} turno(s)</span>
          <span class="chip">fim: ${s.fim || DASH}</span>
          <span class="chip">cliente ${s.cliente_id || DASH} (sessão simulada)</span>
        </div>
        <p class="note mono">agente ${s.versoes?.agent_version || DASH} · prompt ${s.versoes?.prompt_version || DASH} ·
          base ${s.versoes?.kb_version || DASH}${s.run_id ? ` · ${s.run_id}` : ""}</p>
      </div>

      <section class="card flat rec">
        <h3 class="h3">${icon("wave")} Gravação do atendimento (como o cliente ouviu)</h3>
        ${d.gravacao?.url && !d.gravacao.descartada
          ? html`<audio controls preload="none" src="${d.gravacao.url}"></audio>${
              d.gravacao.trechos_silenciados?.length
                ? html`<p class="note">${icon("eyeoff")} Trecho silenciado por privacidade (o cliente falou uma senha ou um código):
                    ${d.gravacao.trechos_silenciados.map(([a, b]) => `${fmtClock(a)}–${fmtClock(b)}`).join(", ")}.</p>`
                : ""}`
          : d.gravacao?.descartada
            ? html`<p class="note">${icon("eyeoff")} Gravação descartada por privacidade: o cliente falou uma senha ou um
                código (até o agente 1.2.8 a gravação inteira era descartada; desde o 1.2.9 só o trecho é silenciado, e o
                descarte total fica para quando não dá para localizar o trecho). Os áudios por trecho continuam abaixo.</p>`
            : html`<p class="note">${icon("eyeoff")} Gravação não disponível: indicadores de voz desta conversa não
                foram observados por áudio.</p>`}
      </section>

      <section class="card flat">
        <header class="card-h">${icon("wrench")}<h2>O que o agente fez neste atendimento</h2>
          <span class="note">${fmtInt(d.acoes.filter((x) => x.tipo === "ferramenta" && x.ator === "modelo").length)} pedido(s) do modelo</span></header>
        ${actionsTable(d.acoes, false)}
      </section>

      ${consumoSessao(d.consumo)}

      <section class="card flat">
        <header class="card-h">${icon("layers")}<h2>Estado do banco no fim do atendimento</h2>
          <span class="note">registrado pela aplicação quando o atendimento terminou</span></header>
        ${d.estado_final_banco?.disponivel
          ? bankTables(d.estado_final_banco, { withClient: false, agora: "No fim do atendimento" })
          : d.estado_final_banco
            ? html`<p class="note">${icon("alert")} O banco estava fora do ar no fim do atendimento (${d.estado_final_banco.erro || "erro"}).</p>`
            : html`<p class="note">${icon("eyeoff")} Não registrado: atendimento gravado antes de a aplicação passar a
                registrar o estado final (04/12). A conferência acima usa o banco de agora.</p>`}
      </section>

      <div class="detail-grid">
        <section class="turns" aria-label="Transcrição e linha do tempo por turno">
          ${d.turnos.map((t) => turnCard(t))}
          <details class="card flat timeline">
            <summary>${icon("list")} Linha do tempo técnica (${d.linha_do_tempo.length} eventos, IDs correlacionados)</summary>
            <div class="tbl-wrap"><table class="tbl compact">
              <thead><tr><th>Hora (servidor)</th><th>Relógio</th><th>Tipo</th><th>Turno</th><th>Resposta</th><th>Trace</th><th>Dados (sanitizados)</th></tr></thead>
              <tbody>${d.linha_do_tempo.map(
                (e) => html`<tr><td class="mono">${fmtTime(e.ts)}</td>
                  <td>${e.relogio === "client" ? `navegador ${isNum(e.t_cliente_ms) ? `${NF0.format(e.t_cliente_ms)} ms` : ""}` : "servidor"}</td>
                  <td class="mono">${e.tipo}</td><td class="mono">${(e.turn_id || "").split("-").at(-1)}</td>
                  <td class="mono">${e.response_id || DASH}</td><td class="mono" title="${e.trace_id || ""}">${(e.trace_id || DASH).slice(0, 8)}</td>
                  <td class="mono payload">${JSON.stringify(e.payload)}</td></tr>`,
              )}</tbody></table></div>
          </details>
        </section>

        <aside class="side">
          <section class="card">
            <header class="card-h">${icon("shield")}<h2>Avaliação automática</h2></header>
            ${lastRun
              ? html`<p class="note">${lastRun.rotulo} · avaliador ${lastRun.avaliador}${auto.execucoes.length > 1 ? ` · ${auto.execucoes.length} execuções` : ""}</p>
                <div class="chips">${lastRun.criticas?.length ? critPill() : statusPill(lastRun.global)}</div>
                <ul class="dimlist">
                  ${DIMS.map(
                    (dim) => html`<li><details><summary><span>${DIM_LABEL[dim]}</span>${statusPill(lastRun.dimensoes?.[dim])}</summary>
                      <ul class="graders">${(byDim[dim] || []).map(
                        (r) => html`<li>${statusPill(r.status)}${r.critica ? html`<span class="pill tone-err">${icon("alert")}<span>crítico</span></span>` : ""}${
                          r.informativo ? html`<span class="pill tone-mute">${icon("info")}<span>informativo</span></span>` : ""
                        }<span class="mono">${r.avaliador}</span><span class="reason">${r.motivo}</span></li>`,
                      )}</ul></details></li>`,
                  )}
                </ul>`
              : html`<p class="note">${icon("eyeoff")} Conversa não avaliada automaticamente (não observado).</p>`}
          </section>

          <section class="card curadoria" id="curadoria">
            <header class="card-h">${icon("user")}<h2>Curadoria humana</h2></header>
            <details class="rubric"><summary>Rubrica (1–5, critério observável)</summary>
              <p><b>Naturalidade</b>: 5 = frases curtas, pausas e entonação naturais, valores e datas lidos corretamente;
                3 = compreensível, mas ao menos um trecho robótico; 1 = leitura mecânica ou valor/data lido errado.</p>
              <p><b>Estabilidade perceptiva da voz</b>: 5 = mesma voz, volume e velocidade em todos os trechos, sem cortes,
                cliques ou sobreposição; 3 = um artefato; 1 = vários artefatos ou trecho inaudível.</p>
              <p><b>Veredito</b>: mesmos status da avaliação automática. Discordar não apaga o resultado original.</p>
            </details>
            <form id="revForm" class="rev-form">
              <label>Responsável <input name="reviewer" required maxlength="80" autocomplete="name" /></label>
              <label>Dimensão <select name="dimension">
                ${Object.entries(DIM_LABEL).map(([k, v]) => html`<option value="${k}">${v}</option>`)}</select></label>
              <label>Classificação <select name="verdict">
                ${Object.entries(STATUS).filter(([k]) => k !== "erro").map(([k, v]) => html`<option value="${k}">${v.label}</option>`)}</select></label>
              <div class="two">
                <label>Naturalidade <select name="naturalidade">${[5, 4, 3, 2, 1].map((n) => html`<option>${n}</option>`)}</select></label>
                <label>Estabilidade da voz <select name="estabilidade_voz">${[5, 4, 3, 2, 1].map((n) => html`<option>${n}</option>`)}</select></label>
              </div>
              <label>Comentário <textarea name="comment" rows="3" maxlength="2000"
                placeholder="O que foi ouvido e por quê (dados sensíveis são mascarados)"></textarea></label>
              <button type="submit" class="btn">Gravar revisão</button>
              <p class="note" id="revMsg" role="status"></p>
            </form>
            <div id="revList">${reviewsList(d.revisoes_humanas)}</div>
          </section>
        </aside>
      </div>
    `.s;

    body.querySelector("#revForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const msg = body.querySelector("#revMsg");
      const payload = Object.fromEntries(fd.entries());
      payload.naturalidade = Number(payload.naturalidade);
      payload.estabilidade_voz = Number(payload.estabilidade_voz);
      msg.textContent = "Gravando…";
      try {
        const res = await fetch(`/api/obs/conversas/${encodeURIComponent(s.session_id)}/revisoes`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify(payload),
        });
        if (!res.ok) throw new Error(`${res.status}`);
        const out = await res.json();
        body.querySelector("#revList").innerHTML = reviewsList(out.revisoes_humanas).s;
        ev.target.comment.value = "";
        msg.textContent = "Revisão gravada. A avaliação automática foi mantida.";
      } catch (err) {
        msg.textContent = `Não foi possível gravar (${err.message}).`;
      }
    });
  }

  function reviewsList(list) {
    if (!list?.length) return html`<p class="note">Nenhuma revisão humana desta conversa ainda.</p>`;
    return html`<ul class="reviews">${list.map(
      (r) => html`<li>
        <div class="rev-h"><b>${r.reviewer}</b><span class="muted">${fmtDate(r.reviewed_at)}</span></div>
        <div class="chips"><span class="chip">${DIM_LABEL[r.dimension] || r.dimension}</span>${statusPill(r.verdict)}
          ${isNum(r.naturalidade) ? html`<span class="chip">naturalidade ${r.naturalidade}/5</span>` : ""}
          ${isNum(r.estabilidade_voz) ? html`<span class="chip">estabilidade ${r.estabilidade_voz}/5</span>` : ""}</div>
        ${r.diverge
          ? html`<p class="diverge">${icon("alert")} Diverge do automático (${STATUS[r.automatico]?.label || r.automatico});
              os dois resultados ficam registrados.</p>`
          : r.automatico
            ? html`<p class="note">Concorda com o automático (${STATUS[r.automatico]?.label || r.automatico}).</p>`
            : ""}
        ${r.comment ? html`<p class="comment">${r.comment}</p>` : ""}
      </li>`,
    )}</ul>`;
  }

  function turnCard(t) {
    const r = t.roteamento;
    const nav = t.tempos?.navegador;
    const srv = t.tempos?.servidor;
    const n = t.turn_id.split("-").at(-1);
    return html`<article class="card turn">
      <header class="turn-h"><h3>Turno ${n}</h3>
        ${r
          ? html`<div class="chips">
              <span class="chip">intenção <b>${r.intencao}</b></span>
              <span class="chip">especialista <b>${r.especialista}</b></span>
              ${r.precisa_esclarecer ? html`<span class="chip">pediu esclarecimento</span>` : ""}
              ${r.confirmacao && r.confirmacao !== "nao_se_aplica" ? html`<span class="chip">confirmação: ${r.confirmacao}</span>` : ""}
              <span class="chip">roteador ${fmtMs(r.latencia_ms)}</span></div>`
          : html`<span class="note">abertura da sessão</span>`}
      </header>
      <ol class="items">${t.itens.map((it) => itemRow(it))}</ol>
      ${nav || srv
        ? html`<footer class="turn-f">
            <span>${icon("clock")} <b>Navegador</b>: ${
              nav
                ? html`1º áudio ${fmtMs(nav.primeiro_audio_ms)} · resposta útil ${fmtMs(nav.resposta_util_ms)}${
                    nav.censura ? ` (fora da amostra: ${CENSURA_LABEL[nav.censura] || nav.censura})` : ""
                  }`
                : "não medido"
            }</span>
            <span><b>Servidor</b>: ${
              srv
                ? html`roteador ${fmtMs(srv.router_ms)} · 1º trecho ${fmtMs(srv.first_segment_ms)} · total ${fmtMs(srv.total_ms)}${
                    srv.completed === false ? " · turno não concluído" : ""
                  }`
                : DASH
            }</span>
            ${consumoTurno(t.consumo)}
            <span class="muted">relógios diferentes: não se subtraem</span></footer>`
        : ""}
    </article>`;
  }

  function itemRow(it) {
    switch (it.tipo) {
      case "cliente":
        return html`<li class="it it-user"><div class="who">Você <span class="when">${fmtTime(it.ts)}</span></div>
          <div class="it-body"><p class="say">${it.texto || DASH}</p>
            <div class="meta">${it.fonte === "voz" ? html`${playBtn(it.audio, "a fala do cliente")}<span>voz · STT ${fmtMs(it.stt_ms)}</span>` : html`<span>digitado</span>`}
              ${it.baixa_confianca ? html`<span class="pill tone-warn">${icon("alert")}<span>baixa confiança</span></span>` : ""}
              ${it.stt_original ? html`<span class="pill tone-mute" title="O STT ouviu outra coisa e a aplicação corrigiu">${icon("info")}<span>STT ouviu “${it.stt_original}”</span></span>` : ""}</div></div></li>`;
      case "agente": {
        const pb = PLAYBACK_LABEL[it.reproducao] || (it.reproducao ? { label: it.reproducao, tone: "mute" } : { label: "sem registro de reprodução", tone: "mute" });
        return html`<li class="it it-agent"><div class="who">Lume <span class="when">${fmtTime(it.ts)}</span></div>
          <div class="it-body"><p class="say">${it.texto || DASH}</p>
            <div class="meta">${playBtn(it.audio, "o trecho da Lume")}<span class="chip">${KIND_LABEL[it.classe] || it.classe || DASH}</span>
              <span class="pill tone-${pb.tone}">${icon(pb.tone === "ok" ? "check" : "info")}<span>${pb.label}</span></span></div></div></li>`;
      }
      case "ferramenta":
        return html`<li class="it it-tool">${icon("wrench")}<span class="mono"><b>${it.ferramenta}</b>(${Object.entries(it.argumentos || {})
          .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
          .join(", ")})</span>${pill(OUTCOME, it.desfecho)}<span class="muted">${fmtMs(it.duracao_ms)}</span>${
          it.resultado ? html`<details class="tool-res"><summary>resultado recebido pelo modelo</summary><pre class="mono">${JSON.stringify(it.resultado, null, 1)}</pre></details>` : ""
        }</li>`;
      case "fontes":
        return html`<li class="it it-src">${icon("book")}<span>Fontes: ${
          it.fontes?.length ? it.fontes.map((f) => html`<span class="chip mono">${typeof f === "string" ? f : f.id || JSON.stringify(f)}</span>`) : DASH
        }</span>${it.bloqueados ? html`<span class="pill tone-warn">${icon("shield")}<span>${it.bloqueados} em quarentena</span></span>` : ""}</li>`;
      case "guardrail":
        return html`<li class="it it-guard">${icon("shield")}<span class="pill tone-accent">${icon("layers")}<span>${PREV_LABEL[it.etapa] || it.etapa}</span></span>
          <span><b>${(it.regra || "").split(":").at(-1)}</b> · ${it.acao || DASH}${it.detalhe ? ` · ${typeof it.detalhe === "string" ? it.detalhe : JSON.stringify(it.detalhe)}` : ""}</span></li>`;
      case "confirmacao":
        return html`<li class="it it-conf">${icon("check")}<span>Confirmação: <b>${CONF_LABEL[it.desfecho] || it.desfecho}</b>${
          it.cartao ? ` · cartão final ${it.cartao}` : ""
        }</span></li>`;
      default:
        return html`<li class="it"><span class="mono">${it.tipo}</span></li>`;
    }
  }

  // troca de tema: nova paleta e redesenho, só se o painel estiver na tela
  window.addEventListener("lume:theme", () => {
    applyPalette();
    if (document.body.dataset.view === "observabilidade") render();
  });

  return { refresh: render };
}

const PREV_LABEL = {
  pre_llm: "antes do modelo",
  pre_ferramenta: "antes da ferramenta",
  pos_ferramenta: "resultado da ferramenta",
  pre_tts: "antes do áudio",
};
