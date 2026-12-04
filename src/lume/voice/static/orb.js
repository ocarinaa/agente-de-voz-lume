/**
 * Orbe da Lume: anel orgânico translúcido em WebGL2, reativo ao áudio REAL da conversa.
 *
 * Camada só visual e não bloqueante:
 * - lê AnalyserNodes passivos (saída do agente quando ele fala, microfone quando ouve) e nunca toca no
 *   caminho de reprodução, no VAD nem no barge-in;
 * - ao processar, o movimento é procedural (não finge que há áudio);
 * - pausa com a aba oculta, limita o DPR, reduz a qualidade se os quadros ficarem lentos e respeita
 *   prefers-reduced-motion. Sem WebGL2, cai num anel leve em CSS.
 *
 * Shader: três camadas de uma fita circular torcida. O raio e a torção variam com ruído fractal amostrado ao
 * longo do anel (sem emenda). Onde a fita fica "de lado" ela afina e concentra luz (efeito Fresnel), as bordas
 * brilham e o miolo fica preto.
 */

const VERT = `#version 300 es
in vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }`;

const FRAG = `#version 300 es
precision highp float;
uniform vec2 uRes;
uniform float uTime;      // relógio da animação (s), já escalado pelo estado
uniform float uRot;       // rotação acumulada (rad)
uniform float uEnergy;    // envelope RMS do áudio (0..1)
uniform float uBass;      // graves: expansão e contração
uniform float uMid;       // médios: deformação da membrana
uniform float uHigh;      // agudos: variação de luminosidade
uniform float uIntensity; // brilho do estado
uniform float uDeform;    // deformação em repouso (fração do raio)
uniform float uThink;     // pulsação de processamento (0..1)
uniform float uRipple;    // amplitude das ondulações da voz (fração do raio)
uniform float uLobes;     // número de lóbulos ao redor do anel (segue a entonação; fracionário = transição)
uniform float uRipT;      // fase acumulada das ondulações (rad)
uniform float uLight;     // 1 = fundo claro: a fita vira tinta laranja sobre o branco
out vec4 fragColor;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float vnoise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float fbm(vec2 p) {
  float s = 0.0, a = 0.5;
  for (int i = 0; i < 2; i++) { s += a * vnoise(p); p = p * 2.03 + 17.1; a *= 0.5; }
  return s / 0.75;
}
// ruído contínuo ao redor do anel: amostra um círculo no espaço do ruído, que deriva com o tempo
float ringNoise(float a, float k, float t, float seed) {
  return fbm(vec2(cos(a), sin(a)) * k + vec2(t * 0.35 + seed, -t * 0.27 + seed * 1.7));
}
vec3 palette(float x) {
  x = clamp(x, 0.0, 1.0);
  vec3 c1 = vec3(0.349, 0.110, 0.000); // #591C00 sombras volumétricas
  vec3 c2 = vec3(0.784, 0.239, 0.000); // #C83D00 profundidade
  vec3 c3 = vec3(1.000, 0.384, 0.000); // #FF6200 corpo
  vec3 c4 = vec3(1.000, 0.541, 0.141); // #FF8A24 iluminação
  vec3 c5 = vec3(1.000, 0.694, 0.361); // #FFB15C pontos luminosos
  if (x < 0.2) return mix(vec3(0.0), c1, x / 0.2);
  if (x < 0.4) return mix(c1, c2, (x - 0.2) / 0.2);
  if (x < 0.65) return mix(c2, c3, (x - 0.4) / 0.25);
  if (x < 0.85) return mix(c3, c4, (x - 0.65) / 0.2);
  return mix(c4, c5, (x - 0.85) / 0.15);
}
float ribbon(vec2 p, float seed, float baseR, float t) {
  float r = length(p);
  float a = atan(p.y, p.x) + uRot * (1.0 + seed * 0.12);
  float n1 = ringNoise(a, 0.9, t, seed);           // forma do anel (ondulação larga)
  float n2 = ringNoise(a, 1.5, t * 1.2, seed + 3.1); // torção
  float breath = 0.025 * sin(t * 1.14 + seed);
  // ondulação da voz: lóbulos inteiros (anel sem emenda), misturando os dois vizinhos quando o tom muda
  float lo = floor(uLobes);
  float ripple = mix(sin(a * lo + uRipT + seed), sin(a * (lo + 1.0) - uRipT * 0.8 + seed), fract(uLobes));
  float R = baseR * (1.0 + breath + 0.10 * uBass + 0.05 * uEnergy)
          + baseR * (uDeform + 0.16 * uMid + 0.04 * uThink) * (n1 - 0.5) * 2.0
          + baseR * uRipple * ripple;
  float twist = 2.0 * a + 3.0 * (n2 - 0.5) + t * 0.5 + seed * 2.0;
  float face = abs(cos(twist));                    // 1: fita de frente (larga); 0: de lado (fina)
  float wn = 0.06 + 0.22 * face;
  float w = baseR * wn * (1.0 + 0.25 * uEnergy);
  float d = (r - R) / w;                           // -1..1 através da largura da fita
  float body = exp(-d * d * 1.3);                  // membrana translúcida
  float edge = exp(-pow((abs(d) - 0.75) * 2.6, 2.0)); // bordas mais claras, suaves
  float density = 0.11 / wn;                       // de lado concentra luz (Fresnel)
  float glow = exp(-abs(r - R) / (baseR * 0.14)) * 0.10;
  return body * density * 0.62 + edge * (0.2 + 0.25 * n1) * face + glow;
}
void main() {
  vec2 p = (gl_FragCoord.xy - 0.5 * uRes) / (0.5 * min(uRes.x, uRes.y));
  float t = uTime;
  float light = ribbon(p, 0.0, 0.62, t) + 0.55 * ribbon(p, 2.3, 0.63, t * 0.85);
  light *= uIntensity * (1.0 + 0.35 * uHigh);
  float x = 1.0 - exp(-light * 1.35);
  vec3 dark = palette(x) * (0.35 + 0.9 * x);       // luz sobre o preto
  // fundo claro: tinta sobre o branco (claro → #FF6200 → #C83D00 onde a fita concentra)
  vec3 ink = x < 0.5 ? mix(vec3(1.0, 0.694, 0.361), vec3(1.0, 0.384, 0.0), x / 0.5)
                     : mix(vec3(1.0, 0.384, 0.0), vec3(0.784, 0.239, 0.0), (x - 0.5) / 0.5);
  vec3 lightCol = mix(vec3(1.0), ink, clamp(1.15 * x, 0.0, 1.0)); // opacidade segue a densidade (membrana)
  fragColor = vec4(mix(dark, lightCol, uLight), 1.0);
}`;

// Parâmetros por estado (alvos interpolados): brilho, rotação (rad/s), velocidade do ruído, deformação, pulso
const STATES = {
  idle: { intensity: 0.8, spin: 0.08, speed: 0.55, deform: 0.10, think: 0 },
  connecting: { intensity: 0.85, spin: 0.45, speed: 0.8, deform: 0.10, think: 0.3 },
  listening: { intensity: 0.95, spin: 0.1, speed: 0.75, deform: 0.11, think: 0 },
  thinking: { intensity: 0.9, spin: 0.2, speed: 1.3, deform: 0.11, think: 1 },
  speaking: { intensity: 1.05, spin: 0.12, speed: 0.95, deform: 0.12, think: 0 },
  ending: { intensity: 0.7, spin: 0.08, speed: 0.6, deform: 0.10, think: 0 },
  ended: { intensity: 0.55, spin: 0.05, speed: 0.4, deform: 0.08, think: 0 },
  offline: { intensity: 0.35, spin: 0.04, speed: 0.35, deform: 0.08, think: 0 },
};
const ATTACK_S = 0.06; // envelope do áudio: subida 60 ms
const RELEASE_S = 0.22; //                     descida 220 ms
const STATE_TAU_S = 0.45; // transição entre estados
const MAX_DPR = 1.5;

function compile(gl, type, src) {
  const sh = gl.createShader(type);
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh) || "shader");
  return sh;
}

/**
 * @param {HTMLElement} host   contêiner do orbe (recebe a classe orb-fallback-on sem WebGL2)
 * @param {HTMLCanvasElement} canvas
 * @param {{bars?: HTMLElement[], analyserFor: (status: string) => AnalyserNode | null}} opts
 */
export function createOrb(host, canvas, { bars = [], analyserFor }) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let status = "idle";
  let raf = 0;
  let last = 0;
  let clock = 0;
  let rot = 0;
  let scale = 1; // qualidade adaptativa (fração do DPR)
  let slowFrames = 0;
  let minFrameMs = 0; // limite de FPS (renderizador por software)
  const cur = { ...STATES.idle };
  const env = { energy: 0, bass: 0, mid: 0, high: 0, pitch: 0.5 };
  let freq = null;
  let wave = null;
  // nível de referência por fonte (voz da Lume x microfone chegam com níveis bem diferentes): pico que decai
  const peak = { agent: 0.08, user: 0.03 };
  let lobes = 4; // lóbulos atuais (seguem o tom com suavização)
  let ripT = 0; // fase acumulada das ondulações
  let ripple = 0;

  const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, powerPreference: "low-power" });
  let prog = null;
  let uni = {};
  if (gl) {
    try {
      prog = gl.createProgram();
      gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
      gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog) || "link");
      gl.useProgram(prog);
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(prog, "aPos");
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
      const names = ["uRes", "uTime", "uRot", "uEnergy", "uBass", "uMid", "uHigh", "uIntensity", "uDeform", "uThink"];
      for (const n of [...names, "uRipple", "uLobes", "uRipT", "uLight"]) {
        uni[n] = gl.getUniformLocation(prog, n);
      }
      const info = gl.getExtension("WEBGL_debug_renderer_info");
      const renderer = info ? String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)) : "";
      if (/swiftshader|llvmpipe|software/i.test(renderer)) {
        scale = 0.5; // GPU emulada (ex.: navegador headless dos evals): custo mínimo
        minFrameMs = 33;
      }
    } catch (err) {
      console.warn("[lume] Orbe em WebGL2 indisponível, usando o fallback:", err);
      prog = null;
    }
  }
  if (!prog) host.classList.add("orb-fallback-on");

  function resize() {
    if (!prog) return;
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR) * scale;
    const w = Math.max(1, Math.round(rect.width * dpr));
    const h = Math.max(1, Math.round(rect.height * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
  }
  const ro = new ResizeObserver(resize);
  ro.observe(canvas);

  /** Bandas e RMS do analisador do estado atual; sem fonte, tudo volta ao repouso. */
  function readAudio(dt) {
    const an = analyserFor(status);
    const who = status === "speaking" ? "agent" : "user";
    let target = { energy: 0, bass: 0, mid: 0, high: 0, pitch: env.pitch };
    if (an) {
      if (!freq || freq.length !== an.frequencyBinCount) {
        freq = new Uint8Array(an.frequencyBinCount);
        wave = new Float32Array(an.fftSize);
      }
      an.getByteFrequencyData(freq);
      an.getFloatTimeDomainData(wave);
      const hz = an.context.sampleRate / an.fftSize;
      const band = (lo, hi) => {
        const a = Math.max(1, Math.floor(lo / hz));
        const b = Math.min(freq.length - 1, Math.ceil(hi / hz));
        let s = 0;
        for (let i = a; i <= b; i++) s += freq[i];
        const v = s / ((b - a + 1) * 255);
        return Math.min(1, Math.max(0, (v - 0.12) / 0.55));
      };
      let sq = 0;
      for (let i = 0; i < wave.length; i++) sq += wave[i] * wave[i];
      const rms = Math.sqrt(sq / wave.length);
      // normalização adaptativa: o pico decai devagar (~3 s), então voz baixa e alta ocupam a faixa toda
      peak[who] = Math.max(rms, peak[who] * Math.exp(-dt / 3), who === "agent" ? 0.04 : 0.012);
      const level = Math.min(1, rms / peak[who]);
      // tom (entonação): centroide espectral entre 120 Hz e 4 kHz, em escala log, 0 = grave, 1 = agudo
      let num = 0;
      let den = 0;
      const lo = Math.max(1, Math.floor(120 / hz));
      const hi = Math.min(freq.length - 1, Math.ceil(4000 / hz));
      for (let i = lo; i <= hi; i++) {
        num += freq[i] * i * hz;
        den += freq[i];
      }
      const voiced = level > 0.15 && den > 0;
      const pitch = voiced ? Math.min(1, Math.max(0, Math.log(num / den / 300) / Math.log(2500 / 300))) : env.pitch;
      target = {
        energy: voiced ? level : level * 0.5,
        bass: band(60, 250),
        mid: band(250, 2000),
        high: band(2000, 6000),
        pitch,
      };
    }
    for (const k of Object.keys(env)) {
      const tau = target[k] > env[k] ? ATTACK_S : RELEASE_S;
      env[k] += (target[k] - env[k]) * (1 - Math.exp(-dt / tau));
    }
  }

  function frame(now) {
    raf = requestAnimationFrame(frame);
    if (minFrameMs && now - last < minFrameMs) return;
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 1 / 60;
    const frameMs = last ? now - last : 16;
    last = now;
    // qualidade adaptativa: quadros lentos por ~2 s reduzem a resolução interna
    slowFrames = frameMs > 24 ? slowFrames + 1 : Math.max(0, slowFrames - 1);
    if (slowFrames > 120 && scale > 0.5) {
      scale = Math.max(0.5, scale - 0.25);
      slowFrames = 0;
      resize();
    }
    const still = reduce.matches;
    const target = STATES[status] || STATES.idle;
    const k = 1 - Math.exp(-dt / STATE_TAU_S);
    for (const key of Object.keys(cur)) cur[key] += (target[key] - cur[key]) * k;
    readAudio(dt);
    if (!still) {
      clock += dt * cur.speed * (1 + 0.6 * env.energy);
      rot += dt * cur.spin;
    }
    const pulse = cur.think * (0.5 + 0.5 * Math.sin(clock * 4.0));
    // Lume falando: 3–7 lóbulos largos que seguem o tom. Cliente falando: 10–16 lóbulos finos e rápidos
    // (o anel "vibra" com a voz dele, sinal de que está ouvindo).
    const user = status === "listening";
    const wantLobes = user ? 10 + 6 * env.pitch : 3 + 4 * env.pitch;
    const wantRipple = still ? 0 : status === "speaking" ? 0.09 * env.energy : user ? 0.05 * env.energy : 0;
    lobes += (wantLobes - lobes) * (1 - Math.exp(-dt / 0.25));
    ripple += (wantRipple - ripple) * (1 - Math.exp(-dt / (wantRipple > ripple ? 0.05 : 0.2)));
    if (!still) ripT += dt * (user ? 9 : 2.2) * (0.4 + env.energy);
    renderBars(still);
    if (!prog) return;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.uniform2f(uni.uRes, canvas.width, canvas.height);
    gl.uniform1f(uni.uTime, clock);
    gl.uniform1f(uni.uRot, rot);
    // movimento reduzido: o áudio só muda o brilho, nunca a forma
    gl.uniform1f(uni.uEnergy, still ? 0 : env.energy);
    gl.uniform1f(uni.uBass, still ? 0 : env.bass);
    gl.uniform1f(uni.uMid, still ? 0 : env.mid);
    gl.uniform1f(uni.uHigh, env.high);
    gl.uniform1f(uni.uIntensity, cur.intensity * (1 + 0.45 * env.energy));
    gl.uniform1f(uni.uDeform, cur.deform);
    gl.uniform1f(uni.uThink, still ? 0 : pulse);
    gl.uniform1f(uni.uRipple, ripple);
    gl.uniform1f(uni.uLobes, lobes);
    gl.uniform1f(uni.uRipT, ripT);
    gl.uniform1f(uni.uLight, document.documentElement.dataset.theme === "light" ? 1 : 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  const WEIGHTS = [0.55, 0.85, 1, 0.85, 0.55];
  function renderBars(still) {
    if (!bars.length) return;
    const level = still ? 0 : Math.max(env.energy, env.mid);
    bars.forEach((b, i) => {
      const s = 0.3 + 0.7 * Math.min(1, level * 1.4 * WEIGHTS[i % WEIGHTS.length]);
      b.style.transform = `scaleY(${s.toFixed(3)})`;
    });
  }

  function start() {
    if (!raf && !document.hidden) {
      last = 0;
      raf = requestAnimationFrame(frame);
    }
  }
  function stop() {
    cancelAnimationFrame(raf);
    raf = 0;
  }
  const onVisibility = () => (document.hidden ? stop() : start());
  document.addEventListener("visibilitychange", onVisibility);
  canvas.addEventListener("webglcontextlost", (e) => {
    e.preventDefault();
    prog = null;
    host.classList.add("orb-fallback-on");
  });
  resize();
  start();

  return {
    setStatus(s) {
      status = s;
      host.dataset.status = s;
    },
    dispose() {
      stop();
      ro.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      gl?.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
