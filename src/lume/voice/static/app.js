/**
 * Lume — cliente web de voz (protótipo do desafio). ES module puro: sem build, sem Node.
 *
 * Caminho do áudio
 *   entrada: microfone → Silero VAD v5 (@ricky0123/vad-web) → fala recortada (PCM16 16 kHz) → WebSocket
 *   saída:   WebSocket → frames PCM16 22050 Hz por segmento → fila Web Audio → GainNode (ducking)
 *            → GainNode de volume (botão, nunca mudo) → alto-falante
 *   orbe (orb.js): AnalyserNodes PASSIVOS na saída (depois do ducking) e no microfone; não alteram nada.
 *
 * Barge-in (R-10, R-14): decidido e medido AQUI, no relógio do navegador (performance.now()).
 *   onSpeechStart com áudio tocando/agendado → ducking imediato (ganho 0,15) e guarda detect_ts_ms
 *   onSpeechRealStart (fala confirmada)       → para TODAS as fontes, limpa a fila, cancela a response_id
 *                                               → envia barge_in + playback "discarded" dos segmentos não tocados
 *   onVADMisfire (eco/ruído curto)            → desfaz o ducking; nada foi parado
 * Interromper a reprodução NÃO desfaz operações: o cliente só para o áudio e avisa o servidor.
 *
 * Seções: 1 configuração · 2 estado e registro de eventos · 3 bibliotecas (CDN) · 4 reprodução
 *         5 barge-in · 6 VAD e envio da fala · 7 WebSocket · 8 início/fim da sessão · 9 gravação
 *         10 interface · 11 injeção de falhas · 12 hooks de teste (window.__lume, ?testmic=1)
 */

import { createOrb } from "./orb.js";

// =====================================================================================
// 1. Configuração
// =====================================================================================
const VAD_WEB_VERSION = "0.0.31"; // @ricky0123/vad-web (fixado)
const ORT_VERSION = "1.22.0"; // onnxruntime-web (versão indicada no README do vad-web 0.0.31)
const VAD_ASSET_PATH = `https://cdn.jsdelivr.net/npm/@ricky0123/vad-web@${VAD_WEB_VERSION}/dist/`;
const ORT_WASM_PATH = `https://cdn.jsdelivr.net/npm/onnxruntime-web@${ORT_VERSION}/dist/`;
const ORT_SCRIPT_URL = `${ORT_WASM_PATH}ort.wasm.min.js`;
const VAD_SCRIPT_URL = `${VAD_ASSET_PATH}bundle.min.js`;
const VAD_MODEL = "v5"; // Silero VAD v5: quadros de 512 amostras = 32 ms a 16 kHz

// Probabilidade de fala por quadro (0..1). 0,5 / 0,35 são os limiares padrão do Silero v5;
// mais altos que o padrão do vad-web (0,3 / 0,25) para resistir a eco e ruído durante a reprodução.
const POSITIVE_SPEECH_THRESHOLD = 0.5;
const NEGATIVE_SPEECH_THRESHOLD = 0.35;
// Pausas (R-12): silêncio tolerado DENTRO de uma fala antes de considerá-la encerrada.
// Esse silêncio entra inteiro no tempo de resposta (o fim da fala é o último quadro com voz). Era 800 ms; nas
// conversas de 04/12 foi o maior custo fixo do turno (p50 802 ms). 600 ms bastam: a pausa mais longa no meio da
// frase é coberta no servidor (fala que termina "no ar" espera a continuação; fala que chega enquanto o agente
// ainda pensa é unida à anterior).
const REDEMPTION_MS = 600;
// Fala mínima. Abaixo disso o VAD dispara onVADMisfire (tosse, clique, eco curto) e nada é enviado.
// É também o tempo de CONFIRMAÇÃO do barge-in: onSpeechRealStart dispara quando há MIN_SPEECH_MS
// de quadros com fala (250 ms → 7 quadros de 32 ms). Curto o bastante para um "sim"/"não".
const MIN_SPEECH_MS = 250;
// Áudio anterior ao início detectado que vai junto para o STT (não corta a primeira sílaba).
const PRE_SPEECH_PAD_MS = 400;

// Volume do agente enquanto a fala do cliente ainda não foi confirmada. Era 0,15. Nas conversas de 04/12, no
// alto-falante do notebook, o cancelamento de eco do navegador apagou o começo de falas ditas por cima ("e a de
// setembro" chegou como "Dia de setembro", com o "e a" em −70 dB). Com menos eco, a supressão libera a voz do
// cliente mais cedo, e para quem fala a Lume "cala" já na detecção. Se for ruído (misfire), o volume volta.
const DUCK_GAIN = 0.05;
const DUCK_RAMP_S = 0.02; // ducking em ~20 ms
const RESTORE_RAMP_S = 0.08; // volta ao volume normal após um misfire
const PLAYBACK_LEAD_S = 0.03; // folga ao (re)iniciar a fila de reprodução vazia
const DEFAULT_TTS_SAMPLE_RATE = 22050;
const STT_SAMPLE_RATE = 16000;
const END_SESSION_TIMEOUT_MS = 5000; // espera pelo session_ended depois de "Encerrar atendimento"
const DRAIN_TIMEOUT_MS = 20000; // espera máxima para o áudio restante terminar ao fim da sessão
// Botão de volume: reduz, nunca silencia. Um trecho mudo ainda contaria como "ouvido até o fim", e um "sim"
// a uma pergunta de confirmação que a cliente não ouviu seria aceito (R-17, R-14).
const VOLUME_LOW = 0.35;
const ANALYSER_FFT = 1024; // orbe: FFT e suavização dos analisadores passivos
const ANALYSER_SMOOTHING = 0.8;
const INTERRUPTED_LABEL_MS = 1500; // rótulo "Interrompido" depois de um barge-in (só visual)

const PARAMS = new URLSearchParams(location.search);
const TEST_MIC = PARAMS.get("testmic") === "1";
const DEFAULT_ORIGIN = PARAMS.get("origin") === "eval" ? "eval" : "live";

const CLIENTES = {
  "C-100231": { nome: "Mariana Costa Ribeiro", cartoes: 2 },
  "C-100587": { nome: "Rafael Almeida Nunes", cartoes: 1 },
  "C-100944": { nome: "Helena Duarte Siqueira", cartoes: 3 },
};
// Na conversa, só as notas que a cliente precisa distinguir; os demais tipos de trecho ficam na Observabilidade.
const KIND_LABELS = {
  substituicao_guardrail: "resposta substituída pela política de saída",
  fallback: "resposta de contingência",
};
// Segmento do agente: pending (só o texto chegou) → scheduled (áudio agendado) → playing → done.
// Saídas alternativas: interrupted (parado depois de soar), discarded (descartado sem soar), empty (sem áudio).
const ACTIVE_STATES = new Set(["pending", "scheduled", "playing"]);

// =====================================================================================
// 2. Estado e registro de eventos
// =====================================================================================
const S = {
  phase: "idle", // idle → starting → active → ending → ended
  serverStatus: "thinking", // último status enviado pelo servidor
  status: "idle", // estado efetivo exibido (ver computeStatus)
  endedByError: false,
  sessionId: null,
  clienteId: null,
  ttsRate: DEFAULT_TTS_SAMPLE_RATE,
  ws: null,
  ctx: null, // AudioContext único: reprodução, VAD e gravação
  outGain: null, // GainNode por onde passa toda a voz do agente (ducking)
  micStream: null,
  vad: null,
  testCtx: null, // ?testmic=1: AudioContext onde o áudio injetado é tocado
  testDest: null, //             e o MediaStreamAudioDestinationNode que substitui o microfone
  segBySeq: new Map(), // seq → segmento {segment_id, response_id, ...}
  sources: new Set(), // fontes agendadas: {src, seg, startCtx, endCtx}
  playhead: 0, // instante (relógio do AudioContext) em que o próximo chunk começa
  cancelledResponses: new Set(),
  knownResponses: new Set(),
  speech: null, // fala do cliente em andamento: {detectTs, duringPlayback, confirmed, bargedIn}
  lastVoiceTs: 0,
  pendingMetric: null, // primeiro áudio da resposta à última fala
  recorder: null,
  recChunks: [],
  sessionEnded: null,
  finishing: null,
  resolution: null,
  volume: null, // GainNode do botão de volume (piso VOLUME_LOW: a cliente precisa ouvir a confirmação)
  analyserOut: null, // orbe: voz do agente (passivo)
  analyserIn: null, // orbe: microfone (passivo)
  micMuted: false,
  lastBargeInTs: 0,
};
const events = []; // TODOS os eventos enviados, recebidos e locais (window.__lume.events)
const metrics = []; // métricas medidas no cliente (primeiro áudio, interrupção)
const statusWaiters = new Set();
let recordingInfo = null;

const r1 = (x) => Math.round(x * 10) / 10;
const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------ tema (fundo escuro ou claro)
// Só aparência: o orbe e os gráficos leem o tema; áudio, eventos e evals não dependem dele.
function syncThemeButton() {
  const light = document.documentElement.dataset.theme === "light";
  const btn = $("themeBtn");
  const label = light ? "Usar fundo escuro" : "Usar fundo claro";
  btn.setAttribute("aria-pressed", String(light));
  btn.setAttribute("aria-label", label);
  btn.title = label;
}
function setTheme(light) {
  if (light) document.documentElement.dataset.theme = "light";
  else delete document.documentElement.dataset.theme;
  document.querySelector('meta[name="color-scheme"]').content = light ? "light" : "dark";
  try { localStorage.setItem("lume-theme", light ? "light" : "dark"); } catch { /* armazenamento bloqueado: vale só nesta aba */ }
  syncThemeButton();
  window.dispatchEvent(new CustomEvent("lume:theme"));
}
syncThemeButton();
$("themeBtn").addEventListener("click", () => setTheme(document.documentElement.dataset.theme !== "light"));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function deferred() {
  let resolve;
  const promise = new Promise((r) => (resolve = r));
  return { promise, resolve };
}

async function waitUntil(predicate, timeoutMs, stepMs = 50) {
  const t0 = performance.now();
  while (!predicate()) {
    if (performance.now() - t0 > timeoutMs) return false;
    await sleep(stepMs);
  }
  return true;
}

function newId(prefix) {
  const raw = globalThis.crypto?.randomUUID
    ? crypto.randomUUID().replaceAll("-", "")
    : Math.random().toString(16).slice(2) + Date.now().toString(16);
  return `${prefix}_${raw.slice(0, 12)}`;
}

/** Registra um evento com o relógio do navegador. dir: "out" (enviado), "in" (recebido), "local". */
function logEvent(dir, type, data = {}) {
  const entry = { t: r1(performance.now()), dir, type, ...data };
  events.push(entry);
  return entry;
}

// =====================================================================================
// 3. Bibliotecas por CDN (onnxruntime-web + vad-web, versões fixadas)
// =====================================================================================
function loadScript(src) {
  return new Promise((resolve, reject) => {
    const el = document.createElement("script");
    el.src = src;
    el.crossOrigin = "anonymous";
    el.onload = resolve;
    el.onerror = () => reject(new Error(`Falha ao carregar ${src}`));
    document.head.append(el);
  });
}

// O bundle do vad-web é UMD: expõe window.vad e usa o window.ort carregado antes dele.
const libsReady = (async () => {
  await loadScript(ORT_SCRIPT_URL);
  await loadScript(VAD_SCRIPT_URL);
  if (!window.vad?.MicVAD) throw new Error("vad-web carregou, mas window.vad.MicVAD não existe");
  logEvent("local", "libs_loaded", { vad_web: VAD_WEB_VERSION, onnxruntime_web: ORT_VERSION });
  return window.vad;
})();
libsReady.then(warmUpAssets, (err) => console.error("[lume] Falha ao carregar o VAD pela CDN:", err));

/** Baixa em segundo plano o modelo e o WASM (~11 MB) para o "Iniciar atendimento" ser rápido. */
function warmUpAssets() {
  const urls = [
    `${VAD_ASSET_PATH}silero_vad_${VAD_MODEL}.onnx`,
    `${VAD_ASSET_PATH}vad.worklet.bundle.min.js`,
    `${ORT_WASM_PATH}ort-wasm-simd-threaded.mjs`,
    `${ORT_WASM_PATH}ort-wasm-simd-threaded.wasm`,
  ];
  for (const url of urls) fetch(url).catch(() => {});
}

// =====================================================================================
// 4. Reprodução: fila de AudioBufferSourceNode agendados por um playhead
// =====================================================================================
function outputLatencyMs() {
  const c = S.ctx;
  if (!c) return 0;
  return (c.outputLatency || c.baseLatency || 0) * 1000;
}

/**
 * Converte um instante do relógio do AudioContext no instante em que aquela amostra SAI do
 * dispositivo, no relógio de performance.now(). getOutputTimestamp() devolve o par
 * {contextTime, performanceTime} da amostra que está saindo agora, então já inclui a latência
 * de saída. Sem ele (ou antes do áudio começar), usa currentTime + outputLatency.
 */
function ctxTimeToPerf(t) {
  const ctx = S.ctx;
  const fallback = performance.now() + (t - ctx.currentTime) * 1000 + outputLatencyMs();
  if (typeof ctx.getOutputTimestamp === "function") {
    const ts = ctx.getOutputTimestamp();
    if (ts && ts.performanceTime > 0 && ts.contextTime > 0) {
      const precise = ts.performanceTime + (t - ts.contextTime) * 1000;
      if (Math.abs(precise - fallback) < 250) return precise; // proteção contra leitura inconsistente
    }
  }
  return fallback;
}

/** Há voz do agente tocando ou agendada para tocar? */
function hasActiveAudio() {
  if (!S.ctx) return false;
  const now = S.ctx.currentTime;
  for (const entry of S.sources) if (entry.endCtx > now) return true;
  return false;
}

function activeSegments() {
  return [...S.segBySeq.values()].filter((s) => ACTIVE_STATES.has(s.state)).sort((a, b) => a.seq - b.seq);
}

/**
 * Estado "Falando": há áudio agendado/tocando OU um segmento que já começou e ainda não teve
 * "playback end" (cobre a latência de saída do dispositivo e pausas do TTS no meio de um segmento).
 */
function agentSpeaking() {
  return hasActiveAudio() || activeSegments().some((s) => s.state === "scheduled" || s.state === "playing");
}

/** Analisador passivo para o orbe: só lê o sinal, não altera a reprodução nem o VAD. */
function makeAnalyser() {
  const an = S.ctx.createAnalyser();
  an.fftSize = ANALYSER_FFT;
  an.smoothingTimeConstant = ANALYSER_SMOOTHING;
  return an;
}

function rampGain(target, seconds) {
  if (!S.outGain) return;
  const gain = S.outGain.gain;
  const now = S.ctx.currentTime;
  gain.cancelScheduledValues(now);
  gain.setValueAtTime(gain.value, now);
  gain.linearRampToValueAtTime(target, now + seconds);
}

function onSegmentStart(m) {
  const seg = {
    seq: m.seq,
    segment_id: m.segment_id,
    response_id: m.response_id,
    turn_id: m.turn_id,
    text: m.text || "",
    kind: m.kind || "resposta",
    provisional: !!m.provisional, // o servidor ainda vai dizer se é resposta ou espera (segment_kind)
    asksConfirmation: !!m.asks_confirmation, // pergunta de confirmação do bloqueio
    state: "pending",
    firstStartCtx: null, // relógio do AudioContext
    lastEndCtx: null,
    startPerf: null, // relógio performance.now() (instante em que a 1ª amostra sai do dispositivo)
    endPerf: null,
    startTimer: 0,
    endTimer: 0,
    startSent: false,
    leftover: null, // byte solto: um frame pode cortar uma amostra de 16 bits ao meio
    el: null,
  };
  S.segBySeq.set(seg.seq, seg);
  setAwaitingConfirmation(false); // a Lume voltou a falar
  seg.el = addAgentBubble(seg);
  S.knownResponses.add(seg.response_id);
  if (S.cancelledResponses.has(seg.response_id)) {
    // Segmento de uma resposta já cancelada (chegou depois do barge-in): nunca toca.
    seg.state = "discarded";
    sendDiscarded(seg);
    renderSegment(seg);
  }
  refreshStatus();
}

/** Frame binário: 4 bytes uint32 LE com o seq + PCM16 LE mono 22050 Hz. */
function onAudioFrame(buf) {
  if (buf.byteLength < 4) return;
  const seq = new DataView(buf).getUint32(0, true);
  logEvent("in", "audio_frame", { seq, bytes: buf.byteLength - 4 });
  const seg = S.segBySeq.get(seq);
  if (!seg || !S.ctx) return;
  // Resposta cancelada (barge-in ou cancel_response) ou segmento já encerrado: descarta o frame.
  if (!ACTIVE_STATES.has(seg.state) || S.cancelledResponses.has(seg.response_id)) return;
  // Não falar por cima do cliente: se a fala dele já foi confirmada, áudio novo do agente não toca.
  if (S.speech?.confirmed) {
    stopAgentForUserSpeech(S.speech);
    return;
  }

  let bytes = new Uint8Array(buf, 4);
  if (seg.leftover) {
    const merged = new Uint8Array(seg.leftover.length + bytes.length);
    merged.set(seg.leftover);
    merged.set(bytes, seg.leftover.length);
    bytes = merged;
    seg.leftover = null;
  }
  if (bytes.length % 2) {
    seg.leftover = bytes.slice(bytes.length - 1);
    bytes = bytes.subarray(0, bytes.length - 1);
  }
  if (bytes.length) schedulePcm(seg, bytes);
}

function schedulePcm(seg, bytes) {
  const n = bytes.length / 2;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  // Buffer criado a 22050 Hz: o AudioContext reamostra para a taxa do dispositivo.
  const buffer = S.ctx.createBuffer(1, n, S.ttsRate);
  const channel = buffer.getChannelData(0);
  for (let i = 0; i < n; i++) channel[i] = view.getInt16(i * 2, true) / 32768;

  const src = S.ctx.createBufferSource();
  src.buffer = buffer;
  src.connect(S.outGain);
  const now = S.ctx.currentTime;
  if (S.playhead < now) S.playhead = now + PLAYBACK_LEAD_S; // fila vazia (ou atrasada): recomeça já
  const entry = { src, seg, startCtx: S.playhead, endCtx: S.playhead + buffer.duration };
  src.start(entry.startCtx);
  S.playhead = entry.endCtx;
  S.sources.add(entry);
  src.onended = () => {
    S.sources.delete(entry);
    refreshStatus();
  };

  seg.lastEndCtx = entry.endCtx;
  if (seg.firstStartCtx === null) {
    // Primeiro chunk do segmento: calcula QUANDO ele vai sair do alto-falante (relógio do navegador)
    // e só envia "playback start" nesse instante (se nada o parar antes, ele vira "discarded").
    seg.firstStartCtx = entry.startCtx;
    seg.startPerf = ctxTimeToPerf(entry.startCtx);
    seg.state = "scheduled";
    seg.startTimer = setTimeout(() => markSegmentStarted(seg), Math.max(0, seg.startPerf - performance.now()));
    renderSegment(seg);
  }
  refreshStatus();
}

function markSegmentStarted(seg) {
  if (seg.state !== "scheduled") return;
  seg.state = "playing";
  sendPlaybackStart(seg);
  renderSegment(seg);
  refreshStatus();
}

function sendPlaybackStart(seg) {
  seg.startSent = true;
  send({
    type: "playback",
    event: "start",
    segment_id: seg.segment_id,
    response_id: seg.response_id,
    client_ts_ms: r1(seg.startPerf),
  });
  recordFirstAudio(seg);
}

function sendDiscarded(seg) {
  send({
    type: "playback",
    event: "discarded",
    segment_id: seg.segment_id,
    response_id: seg.response_id,
    client_ts_ms: r1(performance.now()),
  });
}

function onSegmentEnd(m) {
  const seg = S.segBySeq.get(m.seq);
  if (!seg) return;
  seg.leftover = null;
  if (seg.state === "pending") {
    seg.state = "empty"; // nenhum áudio chegou (ex.: falha do TTS): o texto fica visível na tela
    send({
      type: "playback",
      event: "empty",
      segment_id: seg.segment_id,
      response_id: seg.response_id,
      client_ts_ms: r1(performance.now()),
    });
    renderSegment(seg);
    refreshStatus();
    return;
  }
  if (seg.state === "scheduled" || seg.state === "playing") {
    // Fim do último chunk, convertido para o relógio do navegador.
    seg.endPerf = ctxTimeToPerf(seg.lastEndCtx);
    seg.endTimer = setTimeout(() => markSegmentEnded(seg), Math.max(0, seg.endPerf - performance.now()));
  }
}

function markSegmentEnded(seg) {
  if (seg.state === "scheduled") markSegmentStarted(seg);
  if (seg.state !== "playing") return;
  seg.state = "done";
  send({
    type: "playback",
    event: "end",
    segment_id: seg.segment_id,
    response_id: seg.response_id,
    client_ts_ms: r1(seg.endPerf),
  });
  renderSegment(seg);
  // Só a pergunta ouvida até o fim deixa a confirmação pendente (a mesma regra do servidor).
  if (seg.asksConfirmation) setAwaitingConfirmation(true);
  refreshStatus();
}

/**
 * Para AGORA as fontes dos segmentos dados e fecha cada segmento como "interrupted" (já soou)
 * ou "discarded" (não chegou a soar). As respostas deles passam a ser descartadas.
 * Envia playback "interrupted" com o motivo (o avaliador separa corte explicado de áudio incompleto).
 * Não envia barge_in nem discarded: quem chama decide (ver bargeIn).
 */
function stopSegments(segs, reason) {
  const seqs = new Set(segs.map((s) => s.seq));
  const stopTs = performance.now(); // stop_ts_ms: momento em que chamamos stop()
  const ctxNow = S.ctx.currentTime;
  for (const entry of [...S.sources]) {
    if (!seqs.has(entry.seg.seq)) continue;
    entry.src.onended = null;
    try {
      entry.src.stop();
    } catch {
      /* fonte já terminada */
    }
    S.sources.delete(entry);
  }
  if (S.sources.size === 0) S.playhead = ctxNow;

  const result = { stopTs, ctxNow, interrupted: [], discarded: [] };
  for (const seg of segs) {
    clearTimeout(seg.startTimer);
    clearTimeout(seg.endTimer);
    S.cancelledResponses.add(seg.response_id); // frames que ainda chegarem dessa resposta são descartados
    const sounded = seg.firstStartCtx !== null && seg.firstStartCtx <= ctxNow;
    if (sounded) {
      if (!seg.startSent) sendPlaybackStart(seg); // começou a sair, mas o timer ainda não tinha disparado
      seg.state = "interrupted";
      result.interrupted.push(seg);
      send({
        type: "playback",
        event: "interrupted",
        reason,
        segment_id: seg.segment_id,
        response_id: seg.response_id,
        client_ts_ms: r1(stopTs),
      });
    } else {
      seg.state = "discarded";
      result.discarded.push(seg);
    }
    renderSegment(seg);
  }
  logEvent("local", "playback_stopped", {
    interrupted: result.interrupted.map((s) => s.segment_id),
    discarded: result.discarded.map((s) => s.segment_id),
  });
  return result;
}

/** cancel_response do servidor: descarta qualquer áudio dessa resposta (tocando, agendado ou futuro). */
function onCancelResponse(responseId) {
  S.cancelledResponses.add(responseId);
  const segs = activeSegments().filter((s) => s.response_id === responseId);
  if (segs.length) {
    const res = stopSegments(segs, "cancelamento");
    res.discarded.forEach(sendDiscarded);
  }
  refreshStatus();
}

// =====================================================================================
// 5. Barge-in
// =====================================================================================
/**
 * A fala do cliente foi CONFIRMADA e há voz do agente ativa (ou chegando).
 * - Se a fala começou com o agente tocando/agendado, ou se o agente já chegou a soar: BARGE-IN
 *   (no máximo um por fala do cliente).
 * - Se não (o cliente começou a falar antes e o áudio novo ainda nem soou): só descarta esse áudio,
 *   sem barge_in; o servidor recebe a fala nova e decide (unir falas ou responder de novo).
 */
function stopAgentForUserSpeech(sp) {
  const segs = activeSegments();
  if (!segs.length) return;
  const ctxNow = S.ctx.currentTime;
  const sounded = segs.some((s) => s.firstStartCtx !== null && s.firstStartCtx <= ctxNow);
  if (!sp.bargedIn && (sp.duringPlayback || sounded)) {
    bargeIn(sp, segs);
  } else {
    const res = stopSegments(segs, "fala_do_cliente");
    res.discarded.forEach(sendDiscarded);
    logEvent("local", "agent_audio_discarded_user_speaking", { segments: res.discarded.map((s) => s.segment_id) });
    refreshStatus();
  }
}

function bargeIn(sp, segs) {
  // (b) PARA toda a reprodução, limpa a fila e cancela as respostas envolvidas.
  const res = stopSegments(segs, "barge_in");

  // Segmento que estava soando (o último que começou); se nenhum soou, o primeiro da fila.
  const current = res.interrupted.length
    ? res.interrupted.reduce((a, b) => (b.firstStartCtx > a.firstStartCtx ? b : a))
    : segs[0];
  const playedMs =
    current.firstStartCtx === null
      ? 0
      : Math.max(0, (Math.min(res.ctxNow, current.lastEndCtx) - current.firstStartCtx) * 1000);

  // detect_ts_ms = onSpeechStart. Caso raro: a fala começou ANTES de o agente soar (ele começou a
  // tocar durante a fala ainda não confirmada); aí a sobreposição só começa quando o áudio começa.
  let detectTs = sp.detectTs;
  if (!sp.duringPlayback && res.interrupted.length) {
    detectTs = Math.max(detectTs, Math.min(...res.interrupted.map((s) => s.startPerf)));
  }
  detectTs = Math.min(detectTs, res.stopTs);
  const stopLatencyMs = res.stopTs - detectTs;

  send({
    type: "barge_in",
    client_ts_ms: r1(performance.now()),
    detect_ts_ms: r1(detectTs),
    stop_ts_ms: r1(res.stopTs),
    stop_latency_ms: r1(stopLatencyMs),
    output_latency_ms: r1(outputLatencyMs()),
    response_id: current.response_id,
    segment_id: current.segment_id,
    played_ms: r1(playedMs),
  });
  res.discarded.forEach(sendDiscarded);

  sp.bargedIn = true;
  S.lastBargeInTs = performance.now();
  setTimeout(refreshStatus, INTERRUPTED_LABEL_MS + 50); // tira o rótulo "Interrompido"
  metrics.push({
    type: "interruption",
    ms: r1(stopLatencyMs),
    output_latency_ms: r1(outputLatencyMs()),
    response_id: current.response_id,
    segment_id: current.segment_id,
    played_ms: r1(playedMs),
  });
  addMetric(
    current.el.meta,
    "interrupção",
    stopLatencyMs,
    "Da detecção da sua fala (VAD) até a parada da reprodução, no relógio do navegador. " +
      `O dispositivo ainda toca o que já estava no buffer de saída (~${Math.round(outputLatencyMs())} ms).`,
  );
  refreshStatus();
}

// =====================================================================================
// 6. VAD (Silero v5 via vad-web) e envio da fala
// =====================================================================================
async function createVad() {
  const vadLib = await libsReady;
  return vadLib.MicVAD.new({
    model: VAD_MODEL,
    baseAssetPath: VAD_ASSET_PATH, // worklet + silero_vad_v5.onnx
    onnxWASMBasePath: ORT_WASM_PATH, // ort-wasm-simd-threaded.{mjs,wasm}
    ortConfig: (ort) => {
      ort.env.logLevel = "error";
      ort.env.wasm.numThreads = 1; // sem cross-origin isolation não há threads; evita aviso no console
    },
    audioContext: S.ctx, // mesmo AudioContext da reprodução, criado no clique
    getStream: async () => S.micStream, // microfone real ou, com ?testmic=1, o stream de teste
    startOnLoad: false,
    positiveSpeechThreshold: POSITIVE_SPEECH_THRESHOLD,
    negativeSpeechThreshold: NEGATIVE_SPEECH_THRESHOLD,
    redemptionMs: REDEMPTION_MS,
    minSpeechMs: MIN_SPEECH_MS,
    preSpeechPadMs: PRE_SPEECH_PAD_MS,
    submitUserSpeechOnPause: false,
    onFrameProcessed: onVadFrame,
    onSpeechStart: onVadSpeechStart,
    onSpeechRealStart: onVadSpeechRealStart,
    onVADMisfire: onVadMisfire,
    onSpeechEnd: onVadSpeechEnd,
  });
}

function onVadFrame(probs) {
  const p = probs?.isSpeech ?? 0;
  if (p >= POSITIVE_SPEECH_THRESHOLD) S.lastVoiceTs = performance.now();
}

function onVadSpeechStart() {
  if (S.phase !== "active") return;
  const t = performance.now();
  const during = hasActiveAudio();
  S.speech = { detectTs: t, duringPlayback: during, confirmed: false, bargedIn: false };
  // (a) ducking imediato: se for eco/ruído, o volume volta no misfire; se for fala, para no RealStart.
  rampGain(DUCK_GAIN, DUCK_RAMP_S);
  send({ type: "vad", event: "speech_start", client_ts_ms: r1(t), during_playback: during });
  renderUserSpeaking();
}

function onVadSpeechRealStart() {
  if (S.phase !== "active") return;
  const t = performance.now();
  const sp = S.speech ?? (S.speech = { detectTs: t, duringPlayback: false, confirmed: false, bargedIn: false });
  sp.confirmed = true;
  setAwaitingConfirmation(false); // a cliente respondeu (o servidor decide se vale como confirmação)
  const during = hasActiveAudio();
  if (during) stopAgentForUserSpeech(sp); // (b) fala confirmada → barge-in
  send({ type: "vad", event: "speech_real_start", client_ts_ms: r1(t), during_playback: during });
}

function onVadMisfire() {
  if (S.phase !== "active") return;
  const t = performance.now();
  S.speech = null;
  rampGain(1, RESTORE_RAMP_S); // (c) falso positivo: nada foi parado, volume volta ao normal
  send({ type: "vad", event: "misfire", client_ts_ms: r1(t), during_playback: hasActiveAudio() });
  renderUserSpeaking();
}

function onVadSpeechEnd(audio) {
  const endTs = performance.now();
  const sp = S.speech;
  S.speech = null;
  rampGain(1, RESTORE_RAMP_S);
  renderUserSpeaking();
  if (S.phase !== "active") return;
  const startTs = sp ? sp.detectTs : endTs - (audio.length / STT_SAMPLE_RATE) * 1000;
  sendUserAudio(audio, startTs, endTs);
}

/** Float32 [-1, 1] a 16 kHz → PCM16 little-endian. */
function floatToPcm16(samples) {
  const out = new ArrayBuffer(samples.length * 2);
  const view = new DataView(out);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return out;
}

function sendUserAudio(audio, startTs, endTs) {
  const utteranceId = newId("utt");
  // Fim da fala = último quadro com voz (o cliente parou de falar). endTs é a DECISÃO do VAD, ~REDEMPTION_MS
  // depois: medir a partir dela esconderia essa espera do cliente. As duas vão para o servidor.
  const voiceEnd = S.lastVoiceTs >= startTs && S.lastVoiceTs <= endTs ? S.lastVoiceTs : endTs;
  // "Primeiro áudio" desta fala: do fim da fala até o playback start do 1º segmento de uma resposta NOVA.
  S.pendingMetric = {
    utteranceId,
    speechEndMs: voiceEnd,
    known: new Set(S.knownResponses),
    firstAudioMs: null,
    firstSeq: null,
    usefulMs: null,
    started: [], // trechos de respostas novas que já começaram a tocar
  };
  // Cabeçalho JSON seguido IMEDIATAMENTE do frame binário com o áudio.
  const ok = send({
    type: "user_audio",
    utterance_id: utteranceId,
    speech_start_ms: r1(startTs),
    speech_end_ms: r1(voiceEnd), // último quadro com voz
    vad_decision_ms: r1(endTs), // quando o VAD decidiu que a fala acabou
    samples: audio.length,
  });
  if (ok) sendBinary(floatToPcm16(audio), { type: "user_audio_pcm", utterance_id: utteranceId });
  // Só para análise local: speech_end_ms é o instante da DECISÃO do VAD (≈ REDEMPTION_MS após a última voz).
  logEvent("local", "voice_end_estimate", {
    utterance_id: utteranceId,
    last_voice_frame_ms: r1(S.lastVoiceTs),
    vad_decision_delay_ms: r1(endTs - S.lastVoiceTs),
  });
  addUserBubble(utteranceId, null, "voz");
  S.serverStatus = "thinking";
  refreshStatus();
}

function recordFirstAudio(seg) {
  const pm = S.pendingMetric;
  if (!pm || pm.known.has(seg.response_id) || seg.startPerf < pm.speechEndMs) return;
  const ms = seg.startPerf - pm.speechEndMs;
  if (pm.firstAudioMs === null) {
    pm.firstAudioMs = ms;
    pm.firstSeq = seg.seq;
    metrics.push({ type: "first_audio", ms: r1(ms), utterance_id: pm.utteranceId, response_id: seg.response_id, segment_id: seg.segment_id, kind: seg.kind });
    addMetric(seg.el.meta, "primeiro áudio", ms, "Do fim da sua fala (último quadro com voz) ao início da reprodução da resposta, no relógio do navegador.");
  }
  pm.started.push(seg);
  recordFirstUseful(seg);
}

/** Resposta útil: 1º trecho tocado que NÃO é espera. Trecho provisório só conta quando o servidor o classifica. */
function recordFirstUseful(seg) {
  const pm = S.pendingMetric;
  if (!pm || pm.usefulMs !== null || seg.provisional || seg.kind === "espera" || !pm.started.includes(seg)) return;
  const ms = seg.startPerf - pm.speechEndMs;
  pm.usefulMs = ms;
  metrics.push({ type: "first_useful_audio", ms: r1(ms), utterance_id: pm.utteranceId, response_id: seg.response_id, segment_id: seg.segment_id, kind: seg.kind });
  if (seg.seq !== pm.firstSeq) {
    addMetric(seg.el.meta, "resposta útil", ms, "Como o primeiro áudio, mas desconsiderando mensagens de espera.");
  }
  S.pendingMetric = null;
}

/** Classificação final de um trecho (resposta ou espera), decidida pelo especialista depois de falar. */
function onSegmentKind(m) {
  const seg = [...S.segBySeq.values()].find((s) => s.segment_id === m.segment_id);
  if (!seg) return;
  seg.kind = m.kind;
  seg.provisional = false;
  renderSegment(seg);
  recordFirstUseful(seg);
}

// =====================================================================================
// 7. WebSocket (protocolo)
// =====================================================================================
function send(msg) {
  const ws = S.ws;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    logEvent("local", "send_skipped", { msg });
    return false;
  }
  ws.send(JSON.stringify(msg));
  logEvent("out", msg.type, { msg });
  return true;
}

function sendBinary(buffer, info) {
  const ws = S.ws;
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  ws.send(buffer);
  logEvent("out", info.type, { ...info, bytes: buffer.byteLength });
  return true;
}

function connect(clienteId, origin) {
  return new Promise((resolve, reject) => {
    if (!location.host) {
      reject(new Error("Abra a página pelo servidor de voz (http://…), não como arquivo local."));
      return;
    }
    const proto = location.protocol === "https:" ? "wss" : "ws";
    let url = `${proto}://${location.host}/ws?cliente=${encodeURIComponent(clienteId)}&origin=${encodeURIComponent(origin)}`;
    // Só o driver de evals passa estes dois: ligam a sessão à rodada (nada do cenário chega ao agente).
    for (const key of ["scenario", "run"]) {
      if (PARAMS.get(key)) url += `&${key}=${encodeURIComponent(PARAMS.get(key))}`;
    }
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    S.ws = ws;
    S.sessionEnded = deferred();
    let gotSession = false;
    logEvent("local", "ws_connecting", { url });

    ws.onmessage = (ev) => {
      if (typeof ev.data !== "string") {
        onAudioFrame(ev.data);
        return;
      }
      let m;
      try {
        m = JSON.parse(ev.data);
      } catch {
        logEvent("in", "invalid_json", { raw: String(ev.data).slice(0, 200) });
        return;
      }
      logEvent("in", m.type, { msg: m });
      if (m.type === "error" && !gotSession) {
        reject(new Error(`Servidor: ${m.message}`));
        return;
      }
      handleServerMessage(m);
      if (m.type === "session" && !gotSession) {
        gotSession = true;
        resolve(m);
      }
    };
    ws.onerror = () => logEvent("local", "ws_error");
    ws.onclose = (ev) => {
      logEvent("local", "ws_close", { code: ev.code, reason: ev.reason });
      if (!gotSession) reject(new Error(`Não foi possível conectar ao servidor de voz (código ${ev.code}).`));
      onSocketClosed(ev);
    };
  });
}

function handleServerMessage(m) {
  switch (m.type) {
    case "session":
      S.sessionId = m.session_id;
      S.ttsRate = m.sample_rate || DEFAULT_TTS_SAMPLE_RATE;
      S.phase = "active";
      S.serverStatus = "thinking"; // até a saudação começar
      renderSessionInfo(m.cliente);
      addSystemNote(`Atendimento iniciado · sessão ${m.session_id}`);
      startRecording();
      break;
    case "segment_start":
      onSegmentStart(m);
      break;
    case "segment_end":
      onSegmentEnd(m);
      break;
    case "segment_kind":
      onSegmentKind(m);
      break;
    case "transcript":
      onTranscript(m);
      break;
    case "status":
      S.serverStatus = m.value;
      break;
    case "cancel_response":
      onCancelResponse(m.response_id);
      break;
    case "session_ended":
      S.resolution = m.resolution ?? null;
      S.sessionEnded?.resolve();
      if (S.phase === "active") finishSession({ drain: true }); // o agente encerrou: deixa a despedida tocar
      break;
    case "error":
      showAlert(`Servidor: ${m.message}`);
      S.serverStatus = "listening"; // nunca deixa a tela presa em "Pensando"
      break;
    default:
      break;
  }
  refreshStatus();
}

function onSocketClosed(ev) {
  S.sessionEnded?.resolve();
  if (S.phase === "active") {
    finishSession({
      drain: true,
      error: `A conexão com o servidor caiu (código ${ev.code}). O atendimento foi interrompido.`,
    });
  }
}

// =====================================================================================
// 8. Início e fim da sessão
// =====================================================================================
async function startSession(clienteId, origin = DEFAULT_ORIGIN) {
  if (S.phase !== "idle") throw new Error(`Atendimento já em andamento (fase: ${S.phase}).`);
  if (!CLIENTES[clienteId]) throw new Error(`Cliente inválido: ${clienteId}`);
  if (origin !== "live" && origin !== "eval") origin = "live";

  // Ainda dentro do gesto do usuário (antes de qualquer await): cria e destrava o áudio.
  S.ctx = new AudioContext({ latencyHint: "interactive" });
  S.ctx.resume().catch(() => {});
  S.ctx.onstatechange = onAudioContextStateChange;
  S.outGain = S.ctx.createGain();
  S.volume = S.ctx.createGain();
  S.volume.gain.value = UI.lowVolume ? VOLUME_LOW : 1;
  S.outGain.connect(S.volume);
  S.volume.connect(S.ctx.destination);
  S.analyserOut = makeAnalyser();
  S.outGain.connect(S.analyserOut); // derivação passiva: o analisador não vai para o alto-falante
  if (TEST_MIC) ensureTestMic();

  S.clienteId = clienteId;
  S.phase = "starting";
  hideAlert();
  showCallScreen();
  refreshStatus();
  logEvent("local", "start", { cliente: clienteId, origin, testmic: TEST_MIC });

  try {
    S.micStream = TEST_MIC
      ? S.testDest.stream
      : await openMic();
    S.analyserIn = makeAnalyser();
    S.ctx.createMediaStreamSource(S.micStream).connect(S.analyserIn); // passivo: não vai para o alto-falante
    if (!TEST_MIC) {
      await bindSessionOutput("inicio");
      setTimeout(() => bindSessionOutput("reconferencia"), SINK_RECHECK_MS);
    }
    S.vad = await createVad();
    await S.vad.start();
    logEvent("local", "vad_ready", { model: VAD_MODEL });
    const session = await connect(clienteId, origin);
    return session.session_id;
  } catch (err) {
    await abortStart(err);
    throw err;
  }
}

function friendlyStartError(err) {
  const name = err?.name || "";
  if (name === "NotAllowedError") return "Permissão do microfone negada. Libere o microfone no navegador e tente de novo.";
  if (name === "NotFoundError") return "Nenhum microfone encontrado.";
  if (/vad|onnx|cdn|carregar|\.js|\.onnx|wasm/i.test(String(err?.message)))
    return `Não foi possível carregar o detector de voz (vad-web/onnxruntime pela CDN). ${err.message}`;
  return err?.message || String(err);
}

async function abortStart(err) {
  logEvent("local", "start_failed", { error: String(err?.message || err) });
  console.error("[lume] Falha ao iniciar o atendimento:", err);
  showAlert(friendlyStartError(err));
  try {
    await S.vad?.destroy();
  } catch {
    /* ignora */
  }
  S.micStream?.getTracks().forEach((t) => t.stop());
  try {
    S.ws?.close();
  } catch {
    /* ignora */
  }
  await S.ctx?.close().catch(() => {});
  await S.testCtx?.close().catch(() => {});
  Object.assign(S, {
    phase: "idle",
    vad: null,
    micStream: null,
    ws: null,
    ctx: null,
    outGain: null,
    volume: null,
    analyserOut: null,
    analyserIn: null,
    testCtx: null,
    testDest: null,
  });
  showStartScreen();
  refreshStatus();
}

/** Botão "Encerrar atendimento". */
async function endByUser() {
  if (S.phase !== "active") return;
  S.phase = "ending";
  const segs = activeSegments();
  if (segs.length) stopSegments(segs, "encerrado_pelo_cliente").discarded.forEach(sendDiscarded);
  send({ type: "end_session" });
  refreshStatus();
  await Promise.race([S.sessionEnded.promise, sleep(END_SESSION_TIMEOUT_MS)]);
  await finishSession({ drain: false, stopReason: "encerrado_pelo_cliente" });
}

/** Encerramento único (botão, session_ended do servidor ou queda da conexão). */
function finishSession({ drain, error = null, stopReason = "fim_da_sessao" }) {
  if (S.finishing) return S.finishing;
  S.finishing = (async () => {
    if (S.phase === "active") S.phase = "ending";
    if (error) {
      S.endedByError = true;
      showAlert(error);
    }
    refreshStatus();
    if (drain) await waitUntil(() => !agentSpeaking(), DRAIN_TIMEOUT_MS);
    const leftovers = activeSegments();
    // "fim_da_sessao": áudio cortado porque a sessão acabou antes de ele terminar (conta como incompleto).
    if (leftovers.length) stopSegments(leftovers, stopReason);

    await stopRecording();
    try {
      await S.vad?.destroy(); // para o worklet e as trilhas do microfone
    } catch (e) {
      console.warn("[lume] Falha ao encerrar o VAD:", e);
    }
    S.micStream?.getTracks().forEach((t) => t.stop());
    if (S.ws && S.ws.readyState <= WebSocket.OPEN) S.ws.close(1000, "fim do atendimento");
    await flushRecording(true);

    S.phase = "ended";
    setAwaitingConfirmation(false);
    logEvent("local", "session_finished", { resolution: S.resolution, error });
    refreshStatus();
    renderEnded();
  })();
  return S.finishing;
}

function onAudioContextStateChange() {
  if (!S.ctx) return;
  logEvent("local", "audio_context_state", { state: S.ctx.state });
  if (S.ctx.state !== "running" && (S.phase === "active" || S.phase === "starting") && S.ctx.state !== "closed") {
    showAlert("O navegador suspendeu o áudio. Clique em qualquer lugar da página para retomar.", "info");
    document.addEventListener("click", () => S.ctx?.resume().then(hideAlert).catch(() => {}), { once: true });
  }
}

// =====================================================================================
// 9. Gravação da sessão (voz do agente + microfone) → POST /api/sessions/<id>/recording
//    Enviada em partes durante a conversa (RECORDING_FLUSH_MS): recarregar ou fechar a página não perde a
//    gravação (R-39). No pagehide, o que falta vai por sendBeacon.
// =====================================================================================
const RECORDING_FLUSH_MS = 5000;

function startRecording() {
  try {
    if (typeof MediaRecorder === "undefined") throw new Error("MediaRecorder indisponível");
    const mime = ["audio/webm;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t));
    if (!mime) throw new Error("navegador não grava audio/webm");
    const dest = S.ctx.createMediaStreamDestination();
    S.outGain.connect(dest); // voz do agente (depois do ducking, como o cliente ouviu)
    S.ctx.createMediaStreamSource(S.micStream).connect(dest); // microfone (ou microfone de teste)
    S.recChunks = [];
    S.recSent = 0; // quantos pedaços já foram enviados ao servidor
    S.recPart = 0; // número da próxima parte (a parte 0 cria o arquivo; as seguintes acrescentam)
    S.recUpload = Promise.resolve(); // envios em fila: a ordem dos pedaços do webm não pode trocar
    recordingInfo = { bytes: 0, parts: 0, status: null };
    S.recorder = new MediaRecorder(dest.stream, { mimeType: mime });
    S.recorder.ondataavailable = (e) => {
      if (e.data && e.data.size) S.recChunks.push(e.data);
    };
    S.recorder.start(1000);
    S.recStartMs = r1(performance.now());
    S.recTimer = setInterval(() => flushRecording(false), RECORDING_FLUSH_MS);
    logEvent("local", "recording_started", { mime });
  } catch (err) {
    S.recorder = null;
    console.warn("[lume] Gravação da sessão desativada:", err);
  }
}

function recordingUrl(part, final) {
  // inicio_ms: quando a gravação começou (performance.now). Com ele o servidor localiza uma fala sensível dentro da
  // gravação e silencia só aquele trecho (R-21), em vez de descartar a gravação inteira.
  const inicio = S.recStartMs != null ? `&inicio_ms=${S.recStartMs}` : "";
  return `/api/sessions/${encodeURIComponent(S.sessionId)}/recording?parte=${part}&final=${final ? 1 : 0}${inicio}`;
}

/** Envia os pedaços ainda não enviados (em fila, na ordem). final=true fecha a gravação. */
function flushRecording(final) {
  S.recUpload = S.recUpload.then(async () => {
    if (!S.sessionId || !S.recChunks) return;
    const chunks = S.recChunks.slice(S.recSent);
    if (!chunks.length && !final) return;
    const blob = new Blob(chunks, { type: "audio/webm" });
    const part = S.recPart;
    try {
      const resp = await fetch(recordingUrl(part, final), {
        method: "POST",
        headers: { "Content-Type": "audio/webm" },
        body: blob,
      });
      S.recSent += chunks.length;
      S.recPart += 1;
      recordingInfo.bytes += blob.size;
      recordingInfo.parts = S.recPart;
      recordingInfo.status = resp.status;
      recordingInfo.response = await resp.json().catch(() => null);
      if (final) logEvent("local", "recording_uploaded", { ...recordingInfo });
      if (!resp.ok) console.warn("[lume] Envio da gravação respondeu HTTP", resp.status);
    } catch (err) {
      recordingInfo.error = String(err);
      console.warn("[lume] Falha ao enviar parte da gravação:", err);
    }
  });
  return S.recUpload;
}

/** Página fechando/recarregando: manda o que falta sem esperar resposta. */
function flushRecordingOnPageHide() {
  if (!S.recorder || !S.sessionId || S.phase === "ended" || !S.recChunks) return;
  const chunks = S.recChunks.slice(S.recSent);
  if (!chunks.length) return;
  if (navigator.sendBeacon(recordingUrl(S.recPart, true), new Blob(chunks, { type: "audio/webm" }))) {
    S.recSent += chunks.length;
    S.recPart += 1;
  }
}

async function stopRecording() {
  const rec = S.recorder;
  if (!rec) return;
  clearInterval(S.recTimer);
  if (rec.state !== "inactive") {
    await new Promise((resolve) => {
      rec.addEventListener("stop", resolve, { once: true });
      rec.stop();
    });
  }
}

// =====================================================================================
// 10. Interface
// =====================================================================================
const STATUS_TEXT = {
  idle: ["Pronto para conversar", "Toque no microfone para começar."],
  connecting: ["Conectando...", "Preparando microfone, detector de voz e conexão."],
  listening: ["Ouvindo você", ""],
  thinking: ["Processando...", ""],
  speaking: ["Lume está falando", "Fale a qualquer momento para interromper."],
  ending: ["Encerrando...", ""],
  ended: ["Atendimento encerrado", "Toque no microfone para um novo atendimento."],
  offline: ["Conexão perdida", "O atendimento foi interrompido."],
};
const SESSION_BADGE = {
  idle: ["none", "Sem sessão"],
  connecting: ["connecting", "Conectando"],
  ended: ["ended", "Sessão encerrada"],
  offline: ["error", "Sessão interrompida"],
};

/** Estado da interface que não é do áudio: volume escolhido, orbe e indicador de confirmação. */
const UI = { lowVolume: false, orb: null, awaiting: false };

/**
 * Estado exibido. "Falando" vem do que está REALMENTE tocando aqui (o servidor manda "listening"
 * quando termina de enviar o áudio, não quando ele termina de tocar). Sem áudio tocando, vale o
 * status do servidor; entre segmentos (ex.: consultando uma ferramenta) mostra "Processando".
 * Os valores (idle, listening, speaking…) são o contrato dos testes (waitForStatus): só os rótulos mudam.
 */
function computeStatus() {
  if (S.phase === "idle") return "idle";
  if (S.phase === "starting") return "connecting";
  if (S.phase === "ended") return S.endedByError ? "offline" : "ended";
  if (agentSpeaking()) return "speaking";
  if (S.phase === "ending") return "ending";
  return S.serverStatus === "listening" ? "listening" : "thinking";
}

function refreshStatus() {
  const active = S.phase === "active";
  $("endBtn").disabled = !active;
  $("textInput").disabled = !active;
  renderMicButton();
  const status = computeStatus();
  renderStatusLabel(status);
  if (status === S.status) return;
  S.status = status;
  logEvent("local", "status", { value: status });
  UI.orb?.setStatus(status);
  $("statusOrb").dataset.status = status;
  const [badgeState, badgeText] = SESSION_BADGE[status] || ["active", "Sessão ativa"];
  $("sessionBadge").dataset.state = badgeState;
  $("sessionBadgeText").textContent = badgeText;
  $("callActions").hidden = status === "ended" || status === "offline";
  for (const w of [...statusWaiters]) {
    if (w.value === status) {
      clearTimeout(w.timer);
      statusWaiters.delete(w);
      w.resolve(status);
    }
  }
}

/** Rótulo sob o orbe. "Interrompido" é só visual: o estado real já voltou a "ouvindo". */
function renderStatusLabel(status) {
  let [label, hint] = STATUS_TEXT[status] || [status, ""];
  if (status === "listening" && performance.now() - S.lastBargeInTs < INTERRUPTED_LABEL_MS) {
    label = "Interrompido · ouvindo você";
  }
  if (S.micMuted && (status === "listening" || status === "speaking" || status === "thinking")) {
    hint = "Microfone desligado. Toque no microfone para voltar a falar.";
  }
  if ($("statusLabel").textContent !== label) $("statusLabel").textContent = label;
  if ($("statusHint").textContent !== hint) $("statusHint").textContent = hint;
}

/** Microfone: inicia o atendimento; durante ele, desliga/religa a captação; depois, abre um novo. */
function renderMicButton() {
  const btn = $("micBtn");
  const active = S.phase === "active";
  let label = "Iniciar atendimento";
  if (active) label = S.micMuted ? "Ligar o microfone" : "Desligar o microfone";
  else if (S.phase === "ended") label = "Novo atendimento";
  else if (S.phase !== "idle") label = "Aguarde";
  btn.disabled = S.phase === "starting" || S.phase === "ending";
  btn.setAttribute("aria-pressed", String(active && S.micMuted));
  btn.setAttribute("aria-label", label);
  btn.title = label;
}

function onMicClick() {
  if (S.phase === "idle") return startFromUi();
  if (S.phase === "ended") return location.reload();
  if (S.phase !== "active" || !S.micStream) return;
  // Desliga a trilha: o VAD passa a receber silêncio e uma fala em andamento termina normalmente.
  S.micMuted = !S.micMuted;
  S.micStream.getAudioTracks().forEach((t) => (t.enabled = !S.micMuted));
  logEvent("local", "mic_muted", { muted: S.micMuted });
  refreshStatus();
}

function onVolumeClick() {
  UI.lowVolume = !UI.lowVolume;
  if (S.volume && S.ctx) S.volume.gain.setTargetAtTime(UI.lowVolume ? VOLUME_LOW : 1, S.ctx.currentTime, 0.02);
  const btn = $("volumeBtn");
  btn.setAttribute("aria-pressed", String(UI.lowVolume));
  const label = UI.lowVolume ? "Voltar ao volume normal" : "Reduzir o volume da Lume";
  btn.setAttribute("aria-label", label);
  btn.title = UI.lowVolume ? "Volume reduzido (não silencia)" : "Reduzir o volume (não silencia)";
  logEvent("local", "volume", { low: UI.lowVolume });
}

function startFromUi() {
  const clienteId = document.querySelector('input[name="cliente"]:checked')?.value || "C-100231";
  $("startBtn").disabled = true;
  startSession(clienteId).catch(() => {}); // o erro já aparece na tela
}

function setAwaitingConfirmation(on) {
  UI.awaiting = on;
  $("awaitingConfirmation").hidden = !on;
  if (on) scrollTranscript();
}

function showAlert(text, kind = "error") {
  const el = $("alert");
  el.textContent = text;
  el.classList.toggle("is-info", kind === "info");
  el.hidden = false;
}

function hideAlert() {
  $("alert").hidden = true;
}

function showCallScreen() {
  $("startScreen").hidden = true;
  $("callScreen").hidden = false;
  $("endedPanel").hidden = true;
}

function showStartScreen() {
  $("callScreen").hidden = true;
  $("startScreen").hidden = false;
  $("startBtn").disabled = false;
  $("conversation").replaceChildren();
  $("sessionInfo").textContent = "Nenhum atendimento em andamento.";
}

function renderSessionInfo(cliente) {
  const info = $("sessionInfo");
  const nome = cliente?.nome || CLIENTES[S.clienteId]?.nome || "";
  const strong = document.createElement("strong");
  strong.textContent = nome;
  const code = document.createElement("code");
  code.textContent = S.sessionId;
  info.replaceChildren(strong, document.createElement("br"), `${cliente?.id || S.clienteId} · sessão `, code);
}

function renderUserSpeaking() {
  $("userSpeaking").hidden = !S.speech;
}

function renderEnded() {
  const parts = ["Atendimento encerrado."];
  if (S.resolution) parts.push(`Resultado registrado: ${S.resolution}.`);
  if (S.endedByError) parts.push("A conexão foi perdida.");
  $("endedText").textContent = parts.join(" ");
  $("endedPanel").hidden = false;
  $("callActions").hidden = true;
  scrollTranscript();
}

function scrollTranscript() {
  const box = $("transcriptScroll");
  box.scrollTop = box.scrollHeight;
}

function appendMessage(li) {
  $("conversation").append(li);
  scrollTranscript();
}

const clock = (d = new Date()) => d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });

/** Mensagem sem balão: quem fala, horário à direita, texto e uma linha discreta de notas. */
function makeMessage(cls, who) {
  const li = document.createElement("li");
  li.className = `msg ${cls}`;
  const head = document.createElement("div");
  head.className = "msg-head";
  const name = document.createElement("span");
  name.className = "who";
  name.textContent = who;
  const when = document.createElement("time");
  when.className = "when";
  const now = new Date();
  when.dateTime = now.toISOString();
  when.textContent = clock(now);
  head.append(name, when);
  const text = document.createElement("p");
  text.className = "text";
  const meta = document.createElement("div");
  meta.className = "meta";
  li.append(head, text, meta);
  return { li, text, meta, stateTag: null };
}

/** Nota discreta (ex.: "baixa confiança", "trecho interrompido"). Nunca usa só a cor. */
function addTag(meta, label, cls = "") {
  const tag = document.createElement("span");
  tag.className = `note ${cls === "tag-warn" ? "is-warn" : ""}`.trim();
  tag.textContent = label;
  meta.append(tag);
  return tag;
}

/** Tempo medido no navegador: guardado na mensagem, visível com "Mostrar tempos" (perfil). */
function addMetric(meta, label, ms, title) {
  const span = document.createElement("span");
  span.className = "metric";
  span.title = title;
  const strong = document.createElement("strong");
  strong.textContent = `${Math.round(ms)} ms`;
  span.append(`${label}: `, strong);
  meta.append(span);
}

function addSystemNote(text) {
  const li = document.createElement("li");
  li.className = "msg msg-system";
  li.textContent = text;
  appendMessage(li);
}

const userBubbles = new Map(); // utterance_id → mensagem

function addUserBubble(utteranceId, text, source) {
  const b = makeMessage("msg-user", "Você");
  if (text === null) {
    b.li.classList.add("is-pending");
    b.text.textContent = "…";
  } else {
    b.text.textContent = text;
  }
  if (source === "texto") addTag(b.meta, "digitado");
  userBubbles.set(utteranceId, b);
  appendMessage(b.li);
  return b;
}

function onTranscript(m) {
  const b = userBubbles.get(m.utterance_id) || addUserBubble(m.utterance_id, null, "voz");
  b.li.classList.remove("is-pending");
  b.text.textContent = m.text?.trim() ? m.text : "(áudio não compreendido)";
  if (m.low_confidence) addTag(b.meta, "baixa confiança", "tag-warn");
  if (typeof m.stt_ms === "number") addMetric(b.meta, "transcrição", m.stt_ms, "Tempo do STT, medido no relógio do servidor.");
}

/**
 * Cada frase da Lume é um trecho com estado próprio (pendente, tocando, interrompido, não reproduzido).
 * Frases da mesma resposta ficam na mesma mensagem, mas cada uma mantém o seu estado: o que não foi
 * ouvido nunca aparece como ouvido.
 */
function addAgentBubble(seg) {
  const last = $("conversation").lastElementChild;
  let block;
  if (last?.classList.contains("msg-agent") && last.dataset.responseId === seg.response_id && last._block) {
    block = last._block;
    block.text.append(" ");
  } else {
    block = makeMessage("msg-agent", "Lume");
    block.li.dataset.responseId = seg.response_id;
    block.li._block = block;
    appendMessage(block.li);
  }
  const span = document.createElement("span");
  span.className = "seg is-pending";
  span.dataset.segmentId = seg.segment_id;
  span.textContent = seg.text;
  block.text.append(span);
  const kindLabel = seg.provisional ? null : KIND_LABELS[seg.kind];
  if (kindLabel) addTag(block.meta, kindLabel);
  scrollTranscript();
  return { li: block.li, text: span, meta: block.meta, stateTag: null };
}

const SEGMENT_STATE_TAGS = { interrupted: "trecho interrompido", discarded: "trecho não reproduzido", empty: "trecho sem áudio" };

function renderSegment(seg) {
  if (!seg.el) return;
  seg.el.text.className = `seg is-${seg.state}`;
  const label = SEGMENT_STATE_TAGS[seg.state];
  if (label && !seg.el.stateTag) seg.el.stateTag = addTag(seg.el.meta, label, "tag-warn");
  else if (label) seg.el.stateTag.textContent = label;
}

function sendText(text) {
  const clean = String(text ?? "").trim();
  if (!clean || S.phase !== "active") return false;
  if (!send({ type: "text_input", text: clean })) return false;
  setAwaitingConfirmation(false);
  addUserBubble(newId("txt"), clean, "texto");
  S.pendingMetric = null; // "primeiro áudio" só é medido a partir de fala
  S.serverStatus = "thinking";
  refreshStatus();
  return true;
}

// ----------------------------------------------------------------- navegação (Atendimento | Observabilidade)
let obsModule = null;

/** As duas telas vivem na mesma página: trocar de aba não derruba o atendimento em andamento. */
function showView() {
  const view = location.hash.startsWith("#observabilidade") ? "observabilidade" : "atendimento";
  document.body.dataset.view = view;
  $("viewAtendimento").hidden = view !== "atendimento";
  $("viewObservabilidade").hidden = view !== "observabilidade";
  document.querySelectorAll(".tab").forEach((a) => {
    if (a.dataset.view === view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  document.title = view === "observabilidade" ? "Lume — Observabilidade" : "Lume — Atendimento por voz";
  if (view === "observabilidade") {
    obsModule ??= import("./obs.js").then((m) => m.mountObservability($("viewObservabilidade")));
    obsModule.then((obs) => obs?.refresh?.()).catch((err) => showAlert(`Observabilidade: ${err.message}`));
  }
}

function initProfileMenu() {
  const btn = $("profileBtn");
  const menu = $("profileMenu");
  const close = () => {
    menu.hidden = true;
    btn.setAttribute("aria-expanded", "false");
  };
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    menu.hidden = !menu.hidden;
    btn.setAttribute("aria-expanded", String(!menu.hidden));
  });
  document.addEventListener("click", (ev) => {
    if (!menu.hidden && !menu.contains(ev.target)) close();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") close();
  });
  $("techToggle").addEventListener("change", (ev) => document.body.classList.toggle("show-tech", ev.target.checked));
}

function initFaultDrawer() {
  const drawer = $("faultDrawer");
  const toggle = $("faultToggle");
  const set = (open) => {
    drawer.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) $("faultEndpoint").focus();
    else toggle.focus();
  };
  toggle.addEventListener("click", () => set(drawer.hidden));
  $("faultClose").addEventListener("click", () => set(false));
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !drawer.hidden) set(false);
  });
}

function initOrb() {
  const host = $("statusOrb");
  try {
    UI.orb = createOrb(host, $("orbCanvas"), {
      bars: [...document.querySelectorAll(".activity .bar")],
      // agente falando → voz dele; ouvindo → microfone; demais estados → movimento procedural
      analyserFor: (status) => {
        if (status === "speaking") return S.analyserOut;
        if (status === "listening" && !S.micMuted) return S.analyserIn;
        return null;
      },
    });
    UI.orb.setStatus(S.status);
  } catch (err) {
    console.warn("[lume] Orbe desativado:", err); // só visual: o atendimento segue funcionando
    host.classList.add("orb-fallback-on");
  }
}

// =====================================================================================
// 10b. Dispositivos de áudio. Fone Bluetooth no Windows: abrir o microfone do fone troca o
// fone para o perfil viva-voz (HFP), que é OUTRA saída; a saída estéreo (A2DP) fica muda.
// Por isso a voz da Lume vai para a saída do MESMO aparelho do microfone (groupId) e a escolha
// é refeita quando o Windows troca os dispositivos (devicechange). Não vale no ?testmic=1.
// =====================================================================================
const DEVICE_KEYS = { mic: "lume.micDeviceId", out: "lume.outDeviceId" };
const SINK_SUPPORTED = typeof AudioContext !== "undefined" && "setSinkId" in AudioContext.prototype;
const PSEUDO_DEVICES = new Set(["default", "communications"]);
const SINK_RECHECK_MS = 1500; // o Windows leva ~1 s para expor a saída viva-voz depois que o microfone abre

function savedDevice(kind) {
  try {
    return localStorage.getItem(DEVICE_KEYS[kind]) || "";
  } catch {
    return "";
  }
}

function saveDevice(kind, id) {
  try {
    if (id) localStorage.setItem(DEVICE_KEYS[kind], id);
    else localStorage.removeItem(DEVICE_KEYS[kind]);
  } catch {
    /* sem localStorage: vale só nesta página */
  }
}

/** Abre o microfone escolhido (ou o padrão). Se o escolhido sumiu, volta para o padrão. */
async function openMic() {
  const constraints = () => {
    const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 };
    const id = savedDevice("mic");
    if (id) audio.deviceId = { exact: id };
    return { audio };
  };
  try {
    return await navigator.mediaDevices.getUserMedia(constraints());
  } catch (err) {
    if (err?.name !== "OverconstrainedError" || !savedDevice("mic")) throw err;
    saveDevice("mic", "");
    return navigator.mediaDevices.getUserMedia(constraints());
  }
}

/** Saída da voz: a escolhida; senão a do mesmo aparelho do microfone, preferindo o modo viva-voz. */
async function resolveSink(stream) {
  const outs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audiooutput");
  const chosen = savedDevice("out");
  if (chosen && outs.some((d) => d.deviceId === chosen)) return { id: chosen, how: "escolhida" };
  const group = stream?.getAudioTracks()[0]?.getSettings().groupId;
  const same = group ? outs.filter((d) => d.groupId === group) : [];
  const real = same.filter((d) => !PSEUDO_DEVICES.has(d.deviceId));
  const pick =
    real.find((d) => /hands-?free|viva-voz|m[aã]os livres/i.test(d.label)) ||
    same.find((d) => d.deviceId === "communications") ||
    real.find((d) => !/st[eé]reo/i.test(d.label)) ||
    real[0];
  if (pick) return { id: pick.deviceId, how: "mesmo_aparelho_do_microfone", label: pick.label };
  return { id: "", how: "padrao_do_sistema" };
}

/** Aponta a saída do AudioContext. Reaplicar com outro id reabre a saída no dispositivo atual. */
async function applySink(ctx, stream) {
  if (!SINK_SUPPORTED || !ctx || ctx.state === "closed") return null;
  try {
    const sink = await resolveSink(stream);
    let target = sink.id;
    // Saída padrão: alterna "" ↔ "default" para forçar a reabertura no dispositivo padrão de agora.
    if (target === "" && ctx.sinkId === "") target = "default";
    else if (target === "default" && ctx.sinkId === "default") target = "";
    if (target !== ctx.sinkId) await ctx.setSinkId(target);
    return sink;
  } catch (err) {
    console.warn("[lume] Não foi possível trocar a saída de áudio:", err);
    return { how: "falhou" };
  }
}

async function bindSessionOutput(reason) {
  if (TEST_MIC || !S.ctx || !S.micStream) return;
  const sink = await applySink(S.ctx, S.micStream);
  if (sink) logEvent("local", "audio_output", { motivo: reason, escolha: sink.how }); // sem nome do aparelho
}

/** Preenche os seletores. Sem permissão do microfone o navegador não informa os nomes. */
async function refreshDeviceLists() {
  if (!navigator.mediaDevices?.enumerateDevices) return;
  const devices = await navigator.mediaDevices.enumerateDevices();
  const fill = (select, kind, first) => {
    const keep = savedDevice(kind === "audioinput" ? "mic" : "out");
    select.replaceChildren(new Option(first, ""));
    let n = 0;
    for (const d of devices) {
      if (d.kind !== kind || PSEUDO_DEVICES.has(d.deviceId) || !d.deviceId) continue;
      n += 1;
      select.add(new Option(d.label || `${kind === "audioinput" ? "Microfone" : "Saída"} ${n}`, d.deviceId));
    }
    select.value = [...select.options].some((o) => o.value === keep) ? keep : "";
  };
  fill($("micSelect"), "audioinput", "Padrão do sistema");
  fill($("outSelect"), "audiooutput", "Automática: o mesmo aparelho do microfone");
}

/** Reproduz as condições do atendimento: abre o microfone, escolhe a saída e toca um aviso curto. */
async function testSound() {
  const btn = $("testSoundBtn");
  const out = $("testSoundResult");
  btn.disabled = true;
  out.textContent = "Abrindo o microfone…";
  let stream = null;
  let ctx = null;
  try {
    ctx = new AudioContext({ latencyHint: "interactive" });
    await ctx.resume();
    stream = await openMic();
    await applySink(ctx, stream);
    await new Promise((r) => setTimeout(r, SINK_RECHECK_MS));
    const sink = await applySink(ctx, stream);
    const t0 = ctx.currentTime + 0.05;
    for (const [i, freq] of [660, 880].entries()) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0, t0 + i * 0.3);
      gain.gain.linearRampToValueAtTime(0.25, t0 + i * 0.3 + 0.02);
      gain.gain.linearRampToValueAtTime(0, t0 + i * 0.3 + 0.28);
      osc.connect(gain).connect(ctx.destination);
      osc.start(t0 + i * 0.3);
      osc.stop(t0 + i * 0.3 + 0.3);
    }
    await new Promise((r) => setTimeout(r, 750));
    const onde = !SINK_SUPPORTED
      ? "pela saída padrão (este navegador não permite escolher a saída)"
      : sink?.label
        ? `por: ${sink.label}`
        : sink?.how === "escolhida"
          ? "pela saída escolhida"
          : "pela saída padrão do sistema";
    out.textContent = `Tocou ${onde}. Ouviu dois bipes?`;
  } catch (err) {
    out.textContent = friendlyStartError(err);
  } finally {
    stream?.getTracks().forEach((t) => t.stop());
    ctx?.close().catch(() => {});
    btn.disabled = false;
    refreshDeviceLists().catch(() => {});
  }
}

let deviceChangeTimer = null;
function onDeviceChange() {
  clearTimeout(deviceChangeTimer);
  deviceChangeTimer = setTimeout(() => {
    refreshDeviceLists().catch(() => {});
    if (S.phase === "starting" || S.phase === "active") bindSessionOutput("devicechange");
  }, 300);
}

function initDevices() {
  if (TEST_MIC || !navigator.mediaDevices?.enumerateDevices) {
    $("devices").hidden = true;
    return;
  }
  $("outLabel").hidden = !SINK_SUPPORTED;
  $("micSelect").addEventListener("change", (ev) => saveDevice("mic", ev.target.value));
  $("outSelect").addEventListener("change", (ev) => saveDevice("out", ev.target.value));
  $("testSoundBtn").addEventListener("click", testSound);
  navigator.mediaDevices.addEventListener("devicechange", onDeviceChange);
  refreshDeviceLists().catch(() => {});
}

function initUi() {
  $("testmicBadge").hidden = !TEST_MIC;
  $("startBtn").addEventListener("click", startFromUi);
  $("micBtn").addEventListener("click", onMicClick);
  $("volumeBtn").addEventListener("click", onVolumeClick);
  $("endBtn").addEventListener("click", () => endByUser());
  $("restartBtn").addEventListener("click", () => location.reload());
  $("textForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (sendText($("textInput").value)) $("textInput").value = "";
  });
  initDevices();
  window.addEventListener("pagehide", flushRecordingOnPageHide);
  initProfileMenu();
  initFaultDrawer();
  initFaultPanel();
  initOrb();
  window.addEventListener("hashchange", showView);
  showView();
}

// =====================================================================================
// 11. Modo demonstração: injeção de falhas na API simulada (PUT/GET/DELETE /api/faults)
// =====================================================================================
const faultRules = [];

function renderFaultRules() {
  const ul = $("faultRules");
  ul.replaceChildren();
  if (!faultRules.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "Nenhuma regra na lista. Adicione regras e clique em “Aplicar regras”.";
    ul.append(li);
    return;
  }
  faultRules.forEach((rule, i) => {
    const li = document.createElement("li");
    const code = document.createElement("code");
    code.textContent = JSON.stringify(rule);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-ghost btn-sm";
    btn.textContent = "Remover";
    btn.setAttribute("aria-label", `Remover regra ${rule.endpoint} ${rule.mode}`);
    btn.addEventListener("click", () => {
      faultRules.splice(i, 1);
      renderFaultRules();
    });
    li.append(code, btn);
    ul.append(li);
  });
}

async function callFaults(method, body) {
  const out = $("faultResult");
  out.textContent = `${method} /api/faults …`;
  try {
    const init = { method };
    if (body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const resp = await fetch("/api/faults", init);
    const raw = await resp.text();
    let shown = raw;
    try {
      shown = JSON.stringify(JSON.parse(raw), null, 2);
    } catch {
      /* resposta não é JSON */
    }
    const sent = body !== undefined ? `enviado: ${JSON.stringify(body)}\n` : "";
    out.textContent = `${method} /api/faults → HTTP ${resp.status}\n${sent}${shown}`;
    logEvent("local", "faults", { method, status: resp.status, body });
    return resp.ok;
  } catch (err) {
    out.textContent = `${method} /api/faults falhou: ${err.message}`;
    return false;
  }
}

function initFaultPanel() {
  renderFaultRules();
  $("faultForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const delay = Math.min(60000, Math.max(0, parseInt($("faultDelay").value, 10) || 0));
    const times = Math.max(1, parseInt($("faultTimes").value, 10) || 1);
    faultRules.push({ endpoint: $("faultEndpoint").value, mode: $("faultMode").value, delay_ms: delay, times });
    renderFaultRules();
  });
  $("faultApply").addEventListener("click", () => callFaults("PUT", faultRules.map((r) => ({ ...r }))));
  $("faultGet").addEventListener("click", () => callFaults("GET"));
  $("faultClear").addEventListener("click", async () => {
    if (await callFaults("DELETE")) {
      faultRules.length = 0;
      renderFaultRules();
    }
  });
}

// =====================================================================================
// 12. Hooks de teste (Playwright dirige o caminho REAL de áudio)
// =====================================================================================
/**
 * ?testmic=1: o "microfone" é um MediaStreamAudioDestinationNode de um AudioContext de teste.
 * O VAD recebe esse stream pela opção getStream; injectAudio() toca áudio nele. Assim VAD,
 * envio, reprodução e barge-in reais são exercitados sem getUserMedia.
 */
function ensureTestMic() {
  if (!S.testCtx) {
    S.testCtx = new AudioContext();
    S.testDest = S.testCtx.createMediaStreamDestination();
  }
  if (S.testCtx.state === "suspended") S.testCtx.resume().catch(() => {});
  return S.testDest.stream;
}

/**
 * Toca áudio no microfone de teste. `input`: URL (wav/mp3/ogg…) ou Float32Array/array de amostras.
 * Resolve quando o áudio injetado terminou de "falar": {start_ms, end_ms, duration_ms} (performance.now()).
 */
async function injectAudio(input, sampleRate = STT_SAMPLE_RATE) {
  if (!TEST_MIC) throw new Error("injectAudio requer a página aberta com ?testmic=1");
  ensureTestMic();
  const resumed = await Promise.race([S.testCtx.resume().then(() => true), sleep(2000).then(() => false)]);
  if (!resumed || S.testCtx.state !== "running") {
    throw new Error("AudioContext de teste suspenso: chame após um gesto do usuário (ou use --autoplay-policy=no-user-gesture-required)");
  }
  let buffer;
  if (typeof input === "string") {
    const resp = await fetch(input);
    if (!resp.ok) throw new Error(`injectAudio: HTTP ${resp.status} ao baixar ${input}`);
    buffer = await S.testCtx.decodeAudioData(await resp.arrayBuffer());
  } else {
    const data = input instanceof Float32Array ? input : Float32Array.from(input);
    buffer = S.testCtx.createBuffer(1, data.length, sampleRate);
    buffer.copyToChannel(data, 0);
  }
  const src = S.testCtx.createBufferSource();
  src.buffer = buffer;
  src.connect(S.testDest);
  return new Promise((resolve) => {
    const startMs = performance.now();
    logEvent("local", "inject_start", { duration_ms: r1(buffer.duration * 1000) });
    src.onended = () => {
      const endMs = performance.now();
      logEvent("local", "inject_end", {});
      resolve({ start_ms: r1(startMs), end_ms: r1(endMs), duration_ms: r1(buffer.duration * 1000) });
    };
    src.start();
  });
}

function state() {
  refreshStatus();
  return {
    status: S.status,
    phase: S.phase,
    serverStatus: S.serverStatus,
    sessionId: S.sessionId,
    playing: hasActiveAudio(),
    queuedSegments: activeSegments().length,
    cancelledResponses: [...S.cancelledResponses],
    userSpeaking: Boolean(S.speech),
    gain: S.outGain ? S.outGain.gain.value : 1,
  };
}

function waitForStatus(value, timeoutMs = 10000) {
  refreshStatus();
  if (S.status === value) return Promise.resolve(value);
  return new Promise((resolve, reject) => {
    const waiter = { value, resolve };
    waiter.timer = setTimeout(() => {
      statusWaiters.delete(waiter);
      reject(new Error(`waitForStatus("${value}") expirou após ${timeoutMs} ms (estado atual: ${S.status})`));
    }, timeoutMs);
    statusWaiters.add(waiter);
  });
}

window.__lume = {
  start: (clienteId = "C-100231", origin = DEFAULT_ORIGIN) => startSession(clienteId, origin),
  injectAudio,
  events,
  metrics,
  state,
  waitForStatus,
  sendText,
  end: () => endByUser(),
  get recording() {
    return recordingInfo;
  },
  config: {
    testMic: TEST_MIC,
    vadWeb: VAD_WEB_VERSION,
    onnxruntimeWeb: ORT_VERSION,
    model: VAD_MODEL,
    positiveSpeechThreshold: POSITIVE_SPEECH_THRESHOLD,
    negativeSpeechThreshold: NEGATIVE_SPEECH_THRESHOLD,
    redemptionMs: REDEMPTION_MS,
    minSpeechMs: MIN_SPEECH_MS,
    preSpeechPadMs: PRE_SPEECH_PAD_MS,
    duckGain: DUCK_GAIN,
  },
};

initUi();
refreshStatus();
