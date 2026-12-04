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
