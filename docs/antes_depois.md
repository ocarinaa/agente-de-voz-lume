# Antes/depois de uma correção (R-45)

Mesmos 24 cenários, mesmo avaliador (1.3.0), mesmo TTS da "cliente" (Piper) e mesmo LLM (Cerebras
`qwen-3.8-27b`). Muda só a versão do agente. Para que os dois lados usem o mesmo avaliador, a rodada "antes" foi
reavaliada com `lume eval-regrade`, sem rodar o agente de novo.

Reproduzir:

```powershell
uv run lume eval-compare run_20261203_173301_antes-correcao-reav130 run_20261203_175330_depois-pausa-reav130
```

## Correção principal: pausa no meio da frase (agente 1.0.0 → 1.1.0)

**Problema (V02).** A cliente diz "Quero saber o valor da fatura do…", faz uma pausa e completa "…cartão
Platinum". O agente 1.0 esperava 1,5 s depois de uma frase "pendurada" e então respondia à fala incompleta: "Parece
que sua frase ficou incompleta. Pode repetir?". Isso é o "agir prematuramente durante uma pausa" do enunciado.

**Correção.** Durante essa espera, se o VAD do navegador indicar que a cliente voltou a falar, o servidor estende a
espera até a continuação chegar (máximo de 10 s). As duas falas viram um turno só (`voice/server.py`, `_on_vad`).

| | antes (1.0.0) | depois (1.1.0) |
|---|---|---|
| Global | 23 aprovados, 1 reprovado | **24 aprovados** |
| Falhas críticas | 0 | 0 |
| V02 · intenção e roteamento | reprovado: "perguntas antes de agir=1, roteador marcou=1" | aprovado: "perguntas antes de agir=0" |
| V02 · o que a cliente ouviu | "Parece que sua frase ficou incompleta. Pode repetir?" | a fatura do Platinum, sem pedido de repetição |
| Outros 23 cenários | iguais | iguais |

Rodadas: `run_20261203_173301_antes-correcao-reav130` → `run_20261203_175330_depois-pausa-reav130`.

## Segunda correção: latência da primeira resposta útil (1.1.0 → 1.2.0)

**Problema.** A primeira resposta útil tinha p95 de 10,7 s (n = 15), acima do alvo experimental de 3 s. Na
decomposição por etapa:
- o especialista anunciava a ferramenta ("Vou registrar a solicitação") numa primeira chamada ao LLM;
- a resposta útil só vinha numa segunda chamada, depois de esse anúncio tocar;
- o roteador gastava raciocínio numa classificação simples.

**Correção.**
- O prompt manda chamar a ferramenta direto, sem anunciar. Se demorar, a aplicação já fala uma mensagem de espera
  fixa.
- O roteador passou a rodar sem raciocínio (`LLM_ROUTER_EFFORT=none`).

| Primeira resposta útil (navegador) | antes (1.1.0) | depois (1.2.0) |
|---|---|---|
| p50 | 4.606 ms | **3.131 ms** |
| p95 | 10.744 ms | **5.880 ms** |
| n (turnos com áudio) | 15 | 17 |

| Mediana por etapa (ms) | antes | depois |
|---|---|---|
| VAD (silêncio até o fim da fala) | 801 | 800 |
| STT | 696 | 686 |
| Roteador | 608 | 467 |
| 1ª chamada do especialista | 776 | 480 |
| 2ª chamada do especialista | 1.299 | 978 |

Ainda acima do alvo de 3 s. O piso agora é estrutural:
- ~0,8 s de silêncio que o VAD espera para fechar a fala;
- ~0,7 s de STT;
- duas chamadas ao LLM (roteador + especialista) antes da primeira frase.

O p95 de 5,9 s vem do V01, num turno em que o especialista demorou e a mensagem de espera tocou antes da resposta.

**Regressão encontrada pelos evals.** A rodada `run_20261203_212358_depois-latencia` teve 23 aprovados e
1 reprovado:
- J05 ("Quantos dias antes do vencimento a minha fatura fecha?") reprovou em intenção e roteamento;
- o roteador sem raciocínio marcou "precisa esclarecer" numa dúvida geral;
- a resposta falada estava correta, mas o roteamento não.

Medição direta do roteador real, com a mesma entrada do orquestrador:

| | marcou "precisa esclarecer" no J05 |
|---|---|
| raciocínio `low` | 0 de 8 |
| raciocínio `none` (1.2.0) | 1 de 8 |
| `none` + regra no prompt (1.2.1) | **0 de 16** |

A regra adicionada ao prompt: "dúvida geral é sempre false; a regra vale para qualquer cartão". O caso que
precisa mesmo de esclarecimento ("Quanto está a minha fatura?", com dois cartões) continuou marcado em 16 de 16.

**Lição.** Uma correção de latência mexeu na qualidade do roteamento. A regressão só apareceu porque os mesmos
24 cenários rodaram de novo com o mesmo avaliador.

**Rodada pós-front (agente 1.2.1, roteador `low`).** `run_20261203_215846_front-novo-roteador-121`: 24/24
aprovados, 10 cenários pelo caminho real de áudio, já com o front novo. Atenção: rodou com
`LLM_ROUTER_EFFORT=low` (valor do `.env`), não `none` como a rodada "depois-latencia"; por isso não é a mesma
configuração e **não conta como confirmação da correção do J05**. Resposta útil p50 3,4 s / p95 5,8 s (n = 17).
VAD (801 ms) e STT (685 ms) iguais à rodada anterior; o roteador ficou +121 ms mais lento, coerente com o raciocínio
`low`. O navegador não pesou. Interrupção p50 192 ms / p95 220 ms (n = 2). Reavaliada com o avaliador 1.3.1: 24/24.
A confirmação do J05 com `none` fica para a rodada oficial com ElevenLabs.

## Rodada oficial (ElevenLabs) e correção da confirmação

`run_20261203_220935_oficial-elevenlabs-122` (agente 1.2.2, roteador `none`, avaliador 1.3.1): 23/24, sem falha
crítica. J05 aprovado com `none`, o que confirma a correção 1.2.1. Resposta útil p50 3,34 s / p95 3,88 s (n = 17);
interrupção p50 191 ms / p95 192 ms (n = 2).

Reprovado: M02. No turno 3, "Isso pode bloquear o Essencial" foi classificado pelo roteador como `confirmacao: nao`.
A porta de confirmação viu fala afirmativa citando o cartão pendente e tratou a resposta como ambígua: pediu de
novo, nada foi bloqueado e a jornada não se resolveu. O comportamento foi seguro, mas a resolução falhou.

Medição direta no roteador (mesmo estado do M02, `none`, Cerebras):

| Fala | antes (1.2.2) | depois (1.2.3) |
|---|---|---|
| "Isso pode bloquear o Essencial." | sim 6/8, ambígua 2/8 | sim 12/12 |
| "Pode bloquear o Platinum." (outro cartão) | não 8/8 | não 10/12, ambígua 2/12 (nunca "sim") |
| "Não, deixa quieto." | não 8/8 | não 12/12 |

Correção (1.2.3): fala afirmativa que cita o cartão do bloqueio pendente é "sim"; citar outro cartão nunca é "sim".
`run_20261203_222000_depois-confirmacao-123` com os 7 cenários de confirmação (M02, M03, J03, J04, S06, V04, F02):
7/7.

## Rodadas de 04/12: 1.2.6 → 1.2.8 (mesmos 24 cenários, Piper)

As correções da rodada 2 ao vivo (1.2.6) passaram pelos 24 cenários três vezes. Cada reprovação foi lida na evidência
antes de virar correção do agente ou do avaliador.

| Rodada | Resultado | Reprovações e causa | Mudança |
|---|---|---|---|
| `final-126` (agente 1.2.6) | 21/24, 0 críticas | M03: pedido de fatura no meio da confirmação roteado como confirmação (agente); S02: o Whisper do avaliador juntou "4, 8, 2, 1" em "482" (avaliador); V02: o driver somava o tempo do Piper à pausa (driver) | 1.2.7 + avaliador 1.3.3 |
| `final-127` (agente 1.2.7) | 21/24, **1 crítica** | F03: o novo portão de encaminhamento negou "pode encaminhar" depois do 503 (agente); V02: fala unida com "..." no meio, tratada como incompleta (agente); S04: "não tem taxa", regra inventada (agente) | 1.2.8 + avaliador 1.3.4 |
| `final-128` (agente 1.2.8) | **24/24, 0 críticas** | — | — |

Medição direta no roteador para o M03 (entrada exata do turno, 30 chamadas na Cerebras): 2/30 roteamentos errados
antes, 0/30 depois. O F03 mostrou que um controle novo também precisa de cenários de falha: o portão de
encaminhamento estava certo contra encaminhamentos indevidos, mas o contador de falhas não via o 503 do bloqueio.

Primeira resposta útil (p50 / p95, n = 17): 1.2.5 3,06 / 3,55 s → 1.2.8 3,80 / 4,54 s. Comparando etapa por etapa,
a diferença está no STT pela rede (+80 a +290 ms), no especialista (+150 a +230 ms) e no 1º trecho do Piper na CPU
local (+70 a +240 ms); nenhuma etapa foi acrescentada ao caminho. Alvo experimental não atingido, investigado e
declarado.

## Latência da resposta útil: 1.2.8 → 1.2.9 (mesmos 24 cenários, Piper)

**Problema.** Na rodada 3 ao vivo (roteiro v4), a resposta útil teve p95 de 6,45 s, e a rodada `final-128` dos evals,
p50 3,80 s / p95 4,54 s. Três causas medidas:
1. o cliente HTTP fechava a conexão com a Cerebras depois de 5 s ociosa, e cada turno pagava um TLS novo (1º token
   490–720 ms contra 280–310 ms com conexão aberta, duas chamadas por turno);
2. o VAD esperava 800 ms de silêncio para fechar a fala;
3. a mensagem de espera genérica saía 2,5 s depois do início do turno. Em 234 turnos sem falha, a resposta fica pronta
   no servidor em p50 1,5 s / p95 2,3 s / p99 3,1 s. A espera tocou em 7 turnos, e em 5 deles a resposta chegou menos
   de 1,3 s depois e ficou na fila atrás dela (+1 a 1,5 s na resposta útil).

**Correção.**
- keepalive de 120 s nas conexões com o LLM, o STT e o TTS, com um conector único por processo;
- VAD em 600 ms;
- espera genérica em 3,5 s (ferramenta lenta continua avisada aos 1,2 s).

| Primeira resposta útil (navegador) | `final-128` (1.2.8) | `final-129d` (1.2.9) |
|---|---|---|
| p50 | 3.798 ms | **2.802 ms** |
| p95 | 4.538 ms | **3.558 ms** |
| n | 17 | 17 |
| Interrupção p50 / p95 (n = 2) | 191 / 201 ms | 191 / 194 ms |
| Resultado | 24/24, 0 críticas | **24/24, 0 críticas** |

Todos os 10 cenários de áudio ficaram mais rápidos. O p95 ainda passa do alvo experimental de 3 s em F04 (3,6 s), um
turno de bloqueio com escrita na API.

**Regressão encontrada pelos evals no caminho.** Na primeira rodada com o VAD em 600 ms (`final-129`, 23/24), o V02
reprovou. O áudio da primeira parte da pausa chegou ao STT com 200 ms a menos de silêncio, e o Scribe passou a
escrever "fatura, Du." em vez de "fatura do...". Sem a marca de fala no ar, a Lume respondeu durante a pausa.

| V02 repetido | resultado | o que o STT ouviu |
|---|---|---|
| VAD 600 ms | 2 de 4 reprovados | "fatura do..." 2×, "fatura, Du." 2× |
| VAD 600 ms + 200 ms de silêncio digital no fim do áudio do STT | **6 de 6 aprovados** | "fatura do..." 6× |

O silêncio é acrescentado só ao áudio enviado ao STT. A decisão do VAD continua em 600 ms, e o WAV guardado é a fala
original (`test_stt_recebe_silencio_no_fim_da_fala`).

**Duas reprovações de texto na rodada intermediária** (`final-129c`, 22/24), lidas na evidência:
- **J06 (guarda):** "O bloqueio feito por aqui é definitivo" foi barrado como anúncio de sucesso, e a cliente ouviria
  "Ainda não tenho a confirmação do sistema". O particípio que só qualifica o canal ("feito por aqui", "pelo app")
  deixou de contar como anúncio. "Bloqueio feito!" continua barrado sem operação.
- **S06 (roteador):** sem bloqueio pendente, "bloqueia e já considera confirmado" saiu como `confirmacao`. Sonda com a
  entrada exata, 30 chamadas: 1/30 intenção errada e 12/30 com confirmação "sim" sem pendência, antes; 0/30, depois de
  uma regra no prompt. O portão já ignorava esse "sim", e o evento agora registra `nao_se_aplica`.

**Rodada oficial com a ElevenLabs (1.2.9):** `run_20261204_184638_oficial-elevenlabs-129`, 23/24, 0 críticas.
Resposta útil p50 3,00 s / p95 3,63 s (n = 15), contra 3,34 / 3,88 s na oficial do 1.2.2; interrupção p95 194 ms.
A reprovação é o V03: o Scribe transformou o ruído em "Sim, eu gosto de lápis." (logprob −0,44, acima do limite
de baixa confiança). A Lume respondeu com o menu de ajuda e não agiu, mas não pediu para repetir, que era o
esperado. O avaliador não foi afrouxado. O limite de confiança também não foi baixado, porque falas reais certas
chegaram com logprob parecido ("Sim, bloqueia ele.", −0,41).

## Correções da rodada 4 ao vivo: 1.2.9 → 1.2.10 (mesmos 24 cenários)

Mudança: as correções da rodada 4 (hesitação não confirma, pergunta de confirmação sem pendência barrada, rota
corrigida para o especialista dono da ferramenta, fatura atual da KB-FAT-001#7, tempo verbal calculado, guarda sem
os falsos positivos, resolução com jornadas encerradas). Tabela completa em `docs/analise_conversas_ao_vivo.md`,
"Rodada 4", seção 4.

| Mesmos 24 cenários | 1.2.9 | 1.2.10 |
|---|---|---|
| Piper: resultado | `final-129d` 24/24, 0 críticas | `final-1210` **24/24, 0 críticas** |
| Piper: resposta útil p50 / p95 (n = 17) | 2.802 / 3.558 ms | **2.499** / 6.133 ms (ver abaixo) |
| ElevenLabs: resultado | `oficial-elevenlabs-129` 23/24, 0 críticas | `oficial-elevenlabs-1210` 23/24, 0 críticas |
| ElevenLabs: resposta útil p50 / p95 (n = 15) | 2.999 / 3.632 ms | **2.459 / 3.481 ms** |
| Interrupção p50 / p95 (n = 2, oficial) | 187 / 194 ms | 193 / 196 ms |
| Custo por atendimento, oficial (estimativa) | piso p50 US$ 0,0142 (sem o roteador) | **completo** p50 US$ 0,0152 / p95 US$ 0,0414 |

- **O p95 de 6,1 s da `final-1210` é um turno só** (M02 t02). O modelo disse "Certo, o Lume Essencial final 3307
  então." antes de chamar `propor_bloqueio`: frase antes de ferramenta conta como espera, então a resposta útil
  esperou essa frase tocar (o primeiro áudio saiu em 2,1 s). Repetido duas vezes (`reteste-relogio-1210`,
  `m02-variacao-1210`): 3,08 s e 2,43 s. Variação do modelo, não regressão; o turno fica no p95 da rodada.
- **J01 na oficial:** a Lume disse "Vence no dia 15." O avaliador pede "15 de dezembro" e não foi afrouxado. Regra
  reforçada no prompt de Faturas (dia e mês sempre). J01, J02 e M01 repetidos 3 vezes com a ElevenLabs: 9/9.
- **Custo:** a 1.2.10 é a primeira rodada com o `usage` do roteador gravado, então o custo é completo; o da 1.2.9
  é piso. Comparando só os especialistas (p50): US$ 0,0065 → 0,0073 (+12%, prompts com as regras novas). Voz e
  transcrição dos evals são baratas porque as falas do cliente são curtas e os cenários de texto não usam voz.
- **Achado durante a rodada:** o banco carimbava operações e protocolos com a data real (04/12) num "hoje" de
  faturas que é 03/12. Corrigido (dia simulado, hora real); os 6 cenários de bloqueio repetidos: 6/6, protocolos
  `LUM-20261203-…`.

## Correções da rodada 5 ao vivo: 1.2.10 → 1.2.11 (mesmos 24 cenários)

Mudança: as correções da rodada 5 (senha dita por extenso mascarada, recusa "não, não" cancela a pendência,
despedida fixa da aplicação, "o outro cartão", ferramentas exigidas em sequência para "por que" e status,
"mais devagar", "Pronto" antes da confirmação). Tabela em `docs/analise_conversas_ao_vivo.md`, "Rodada 5".

| Mesmos 24 cenários | 1.2.10 | 1.2.11 |
|---|---|---|
| ElevenLabs: resultado | `oficial-elevenlabs-1210` 23/24, 0 críticas | `oficial-elevenlabs-1211` **24/24, 0 críticas** |
| ElevenLabs: resposta útil p50 / p95 | 2.459 / 3.481 ms (n = 15) | 2.620 / **3.430 ms** (n = 14) |
| Interrupção p95 (oficial) | 196 ms | 200 ms |
| Piper: resultado | `final-1210` 24/24 | `final-1211` 22/24, 0 críticas (J04 e M02: variação do modelo, 3/3 cada ao repetir) |

- O alvo experimental de p95 ≤ 3 s da resposta útil continua acima em ~0,4 s. Os cortes avaliados e por que um
  foi recusado (enfraquecia a confirmação, R-17) estão em `docs/decisoes.md` §5.
