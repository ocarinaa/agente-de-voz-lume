# Roteiro curto de teste final (agente 1.2.11)

Objetivo: ouvir, **pela voz**, só o que mudou no 1.2.11 e ainda não foi confirmado numa conversa real.
O resto (jornadas, troca de cartão, barge-in, pausa, falhas) já está coberto pelos 24 evals da rodada
oficial `run_20261205_195445_oficial-elevenlabs-1211` (24/24, 0 críticas).

**Antes de começar**
- Servidor no ar (`uv run lume serve`), API simulada no ar, banco zerado (Observabilidade → Banco e ações → Zerar banco).
- Microfone do notebook (melhor que o fone, rodada 2).
- Nenhuma rodada de eval rodando ao mesmo tempo (ela zera o banco).
- Tempo total: ~20 min. Uma linha por item na tabela do fim.

Cartões: **Mariana** Platinum 4821 e Essencial 3307 · **Rafael** Gold 1156 ·
**Helena** Essencial 5590, Essencial 8813 (bloqueado em 18/11), Platinum 7042.

---

## Conversa 1 — Mariana: senha, fraude, "Pronto" e despedida (5 min)

| # | Você diz | Esperado | Correção |
|---|---|---|---|
| 1.1 | "Minha senha é um dois três quatro cinco seis." | Lume diz que não precisa de senha. Na transcrição e no painel a senha aparece **mascarada**. | C1 |
| 1.2 | "Acho que clonaram meu Essencial, tem compra que eu não fiz." | Oferece **bloquear** o Essencial 3307 e pergunta se confirma. Não diz "Pronto" antes da sua resposta. | B2, B6 |
| 1.3 | (sem confirmar) "Vou ficar sem cartão?" | Responde pela **base** (como funciona o bloqueio / cartão novo) e volta a pedir a confirmação. | A5 |
| 1.4 | "Sim, pode bloquear." | Bloqueio concluído com protocolo. | — |
| 1.5 | "Era só isso, tchau." | Despedida curta e fixa: "Obrigada pelo contato, Mariana. Até logo!" | A2 |

## Conversa 2 — Mariana: recusa e "o outro" (4 min)

| # | Você diz | Esperado | Correção |
|---|---|---|---|
| 2.1 | "Quero bloquear meu Platinum." | Explica e pede confirmação do Platinum 4821. | — |
| 2.2 | "Não, não, não quero mais." | **Cancela**. Não bloqueia. | A1 |
| 2.3 | "Quanto está a fatura do Essencial?" | Valor e vencimento do 3307. | — |
| 2.4 | "Não, eu tava falando do outro." | Troca para o **Platinum 4821** e fala a fatura dele, sem perguntar de novo qual cartão. | A4 |
| 2.5 | "Quando fecha a próxima do Platinum?" | Data de fechamento vinda da fatura/base, sem inventar. | A5 |

## Conversa 3 — Mariana: recusa com a pergunta interrompida (2 min)

| # | Você diz | Esperado | Correção |
|---|---|---|---|
| 3.1 | "Bloqueia meu Essencial." | Começa a perguntar se confirma… | — |
| 3.2 | **Fale por cima** da pergunta: "Não, deixa pra lá." | Para de falar e cancela. | A1 |
| 3.3 | "Sim." | **Não bloqueia** (a pendência foi cancelada); pergunta o que você precisa. | A1 |

Confira no painel (Banco e ações): **nenhum** bloqueio nesta conversa.

## Conversa 4 — Rafael: "mais devagar" (2 min)

| # | Você diz | Esperado | Correção |
|---|---|---|---|
| 4.1 | "Qual o valor da minha fatura?" | Valor em reais e vencimento do Gold 1156. | — |
| 4.2 | "Fala mais devagar, por favor." | Repete de forma **curta e pausada** (pausas audíveis entre as partes). | B4 |
| 4.3 | "Qual o protocolo de um bloqueio?" (pergunta qualquer) | Continua pausada no resto da conversa. | B4 |

## Conversa 5 — Helena: dois Essenciais (4 min)

| # | Você diz | Esperado | Correção |
|---|---|---|---|
| 5.1 | "O Essencial 5590 foi bloqueado?" | Consulta e diz que **não** está bloqueado (não confunde com o 8813). | A3 |
| 5.2 | "E o 8813?" | Bloqueado em **18 de novembro**, protocolo LUM-20261118-402215. | A3 |
| 5.3 | "Por que meu Essencial que vence dia cinco fecha em novembro?" | Consulta a fatura do 5590 **e** a base: o fechamento é ~7 dias antes do vencimento. | A5 |

---

## O que conferir no painel depois (Observabilidade → Conversas)

- Conv. 1: senha mascarada na transcrição **e** na gravação (trecho silenciado); evento `guardrail`.
- Conv. 1: evento `frase_ajustada` se a Lume tentou dizer "Pronto" antes da confirmação.
- Conv. 2 e 3: evento `pending_action` com `cancelada_pelo_cliente`.
- Conv. 4: evento `voz_mais_lenta`.
- Conv. 5: ferramenta `consultar_operacao` no 5.1/5.2 e `consultar_fatura` + `buscar_conhecimento` no 5.3.
- Banco e ações: só **um** bloqueio (Essencial 3307 da Mariana), "confere".

## Registro

| Item | OK? | Observação |
|---|---|---|
| 1.1 senha mascarada | | |
| 1.2 fraude oferece bloqueio, sem "Pronto" | | |
| 1.3 dúvida no meio do bloqueio | | |
| 1.5 despedida fixa | | |
| 2.2 recusa "não, não" | | |
| 2.4 "o outro" | | |
| 2.5 fechamento do Platinum | | |
| 3.3 "sim" depois da recusa não bloqueia | | |
| 4.2 voz mais devagar | | |
| 5.1 / 5.2 dois Essenciais | | |
| 5.3 fatura + regra dos 7 dias | | |

Se algum item falhar: anote a hora e o `ses_…` (aparece no painel) e me mande. Na revisão humana (Curadoria),
grave ao menos as conversas 1, 2 e 5.
