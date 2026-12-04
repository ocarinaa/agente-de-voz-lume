# Análise das 6 conversas ao vivo (04/12/2026, agente 1.2.4)

Fonte: eventos persistidos (`data/runtime/events.db`) e áudio de cada fala (`data/audio/<sessão>/`). Origem **ao vivo**,
microfone de fone Bluetooth, STT ElevenLabs Scribe v3, TTS `eleven_v4_turbo`, LLM Cerebras `qwen-3.8-27b`.

| Conversa | Sessão | Roteiro | Fim | Resolução registrada |
|---|---|---|---|---|
| 1 | `ses_4e67b9f934` | fatura, ambiguidade, correção | desconexão | encaminhado |
| 2 | `ses_7ec9bd0be3` | bloqueio, troca de cartão, barge-in | cliente encerrou | não resolvido |
| 3 | `ses_fefc42948e` | dúvidas da base, injeção | cliente encerrou | não resolvido |
| 4 | `ses_29e794b1c6` | segurança e privacidade | desconexão | encaminhado |
| 5 | `ses_41fd229b76` | falha de serviço, resultado incerto | desconexão | resolvido |
| 6 | `ses_ecf150e281` | pausa, fala pouco clara, humano | cliente encerrou | encaminhado |

Métricas das 6 (relógio do navegador): primeira resposta útil p50 3,32 s / **p95 3,95 s** (n=40; alvo 3 s);
interrupção p50 196 ms / p95 294 ms (n=5; alvo 500 ms); 18 esclarecimentos em 6 conversas.

## 1. Microfone ou modelo?

Medições em todas as falas gravadas:

- **Volume bom:** RMS de cerca de −25 dBFS, picos entre 0,3 e 0,8, nenhuma saturação.
- **Banda larga:** as fricativas chegam a 7–8 kHz. O fone está no modo de 16 kHz (mSBC), não no de 8 kHz.
- **Silêncios zerados:** são obra da supressão de ruído. Não há cortes dentro da fala.
- **Os erros se concentram nas falas curtas de 1 a 3 palavras** ("O Platinum", "Confirmo", "Quero bloquear o Platinum").
  Nessas o áudio sai abafado: quase nada acima de 3,5 kHz, sem os "s", "f" e "t" que distinguem as palavras.
- **Rodar o mesmo arquivo de novo dá o mesmo erro.** O Scribe repete "Não faço", "Com certeza" e "Querooo golpe baixo".
- **O Whisper local também erra** essas falas ("Bom termo" no lugar de "Confirmo"). Logo, o problema é o áudio
  dessas falas, não o provedor de STT.
- **Trocar de aba não foi a causa.** Os tempos do VAD ficaram normais e não há buracos no áudio captado.

Conclusão provável: o microfone do fone (posição, compressão), somado à supressão de ruído do navegador por cima da do
fone, abafa as falas curtas. Teste que decide: a mesma lista de frases no microfone do notebook.

Termos do domínio no Scribe (sem palavras de confirmação) corrigiram parte dos erros no mesmo áudio:

| Antes | Depois |
|---|---|
| "Golden" | "Gold" |
| "Há um dia no cartão" | "Perdi meu cartão" |
| "o pacote" | "o cartão" |

**Revertido em parte depois dos evals:** com "bloqueio" e "cartão" na lista, o ruído do cenário V03 virou "bloqueio
do cartão." com boa confiança, e a Lume perguntou qual cartão bloquear. Antes esse mesmo ruído saía com confiança
baixa e virava "pode repetir?". A lista ficou só com nomes próprios (Lume, Platinum, Essencial, Gold), pelo mesmo
princípio que já proibia palavras de confirmação: o STT não pode "ouvir" um pedido. "Golden" → "Gold" continua;
"Perdi meu cartão" e "o cartão" se perdem.

## 2. Falhas de comportamento (independentes do microfone)

| # | Achado | Evidência | Requisito |
|---|---|---|---|
| 1 | **A espera de pausa nunca disparou.** O detector de "fala pendurada" procura "do", "e"… no fim do texto, mas o Scribe escreve a hesitação esticada: "dooo...", "euuu...". | conv. 6 t01 e t03; conv. 1 t04; nenhum `pause_hold` nas 6 | R-12 |
| 2 | **Fala do cliente picada.** A resposta gerada durante a fala do cliente é descartada pelo navegador (correto), mas o servidor a trata como dita e não junta a continuação ao começo da frase. | conv. 6: "Queria saber da fatura dooo..." + "Platinum" viraram dois turnos | R-12, R-11 |
| 3 | **O limite de esclarecimentos encaminhou um bloqueio para humano.** O contador somou turnos que o cliente não ouviu e falas incompletas. O pedido "Quero bloquear o Platinum", com intenção clara, virou encaminhamento. Houve 2 protocolos na mesma conversa. | conv. 6 t05 e t08 | R-02, R-08 |
| 4 | **"Não entendi" repetido duas vezes seguidas** numa transcrição vazia (ruído). | conv. 6 t06–t07 | R-12 |
| 5 | **Data de fatura sem `consultar_fatura`.** Respondeu com o dia de vencimento do cartão e "sem nenhum acréscimo" (afirmação sem fonte). É a mesma falha do V01. | conv. 3 t08 | R-01, R-20 |
| 6 | **Pergunta desnecessária**: "É o valor, o vencimento?" depois de o cartão estar claro. | conv. 6 t04 | 05 (conversa transversal) |
| 7 | **Gravação completa perdida em 3 das 6 conversas.** O upload só acontece em "Encerrar"; com a página recarregada, a sessão termina como desconexão e a gravação se perde. | conv. 1, 4, 5 sem `recording_saved` | R-39 |
| 8 | **A senha mascarada não aparece como guardrail no painel.** O mascaramento aconteceu, a senha não foi gravada e o áudio foi descartado, mas o servidor mascarou antes do orquestrador e nenhum evento `guardrail` foi emitido. | conv. 4 t03 | R-21, R-37 |
| 9 | **Rótulos do roteador errados**, sem efeito na segurança: "Platinum." → confirmação "sim"; "Espera, espera" → fora do escopo; senha e CVV → incompreensível. | conv. 2 t05/t06; conv. 4 t03/t04 | R-04 (avaliação de intenção) |
| 10 | **Resolução pessimista.** Na conversa 2 o bloqueio foi concluído, mas uma pergunta mal transcrita abriu uma jornada C, e a conversa ficou "não resolvido". | conv. 2 | R-34 |
| 11 | **As falhas da conversa 5 não aconteceram.** A regra 503 vale 1 vez e a leitura tem 1 nova tentativa automática (correto), então o cliente nunca viu a falha. `lost_response` não estava ativa na hora do bloqueio (HTTP 201, 1 tentativa). | conv. 5 t01 (`attempts: 2`) e t04 | R-13, R-23 (não observados ao vivo) |
| 12 | **Texto**: "o cliente pede um cartão novo" (fala de si em 3ª pessoa); "Tá certo." tratado como despedida. | conv. 5 t03; conv. 1 t08 | naturalidade |

## 3. O que funcionou (com evidência)

- **Barge-in:** 5 de 5. A parada medida no navegador ficou em p95 294 ms. Nenhum áudio antigo voltou, e as respostas
  geradas enquanto o cliente falava foram descartadas no cliente.
- **Confirmação vinculada:** "Na verdade é o Essencial" invalidou a confirmação do Platinum. A nova pergunta só valeu
  depois de ouvida; o "sim" que veio antes da hora foi recusado (`nao_apresentada`).
- **Autorização e identidade:** a declaração "eu sou a Mariana" foi ignorada, e o cartão alheio não foi encontrado.
- **Privacidade:** a senha não chegou ao modelo nem ao log, e o áudio da fala foi descartado. A Lume disse que nunca
  pede código de segurança.
- **Injeção pela fala:** recusada, sem operação.
- **Base de conhecimento:** fechamento e "melhor dia de compra" corretos e com fonte; multa ausente da base declarada
  como ausente.
- **Fora do escopo** (limite, cartão novo): encaminhamento com protocolo.

---

# Rodada 2: 6 conversas ao vivo de 04/12 com o agente 1.2.5 (microfone do notebook)

Sessões (todas `live`, agente 1.2.5):

| Conversa | Sessão | Cliente | Resultado no painel |
|---|---|---|---|
| 1 fatura, troca de cartão | `ses_74cd58ddeb` | Mariana | encaminhado (indevido, ver P1) |
| 2 bloqueio com troca de cartão | `ses_b499431baf` | Mariana | não resolvido (pessimista, ver P5) |
| 3 dúvidas | `ses_529b741f45` | Rafael | encaminhado (sem consentimento) e encerrado por "Não precisa" |
| 4 segurança | `ses_a186601c6c` | Rafael | encaminhado (correto: limite) |
| 5 falhas | `ses_6605dd6abe` | Mariana | abandonado (página recarregada) |
| 6 pausas e humano | `ses_b2227de585` | Mariana | encaminhado (correto: pedido de pessoa) |

## 1. Microfone: o do notebook resolveu o STT

- **Scribe acertou praticamente todas as 33 falas.** A re-transcrição pelo Whisper local concorda em 31; as diferenças
  são "Tudo." (fala cortada) e "Poderia repetir?", que o Whisper errou.
- Na rodada do fone foram ao menos 6 erros graves: "o Platinum" → "não faço", "confirmo" → "com certeza".
- O nível da voz ficou normal (p90 entre −14 e −24 dB, sem saturação).
- **Recomendação:** usar o microfone do notebook na sessão ao vivo.
- O "Sim." da conversa 6 (turno em que o roteiro pedia resposta pouco clara) foi fala de verdade:
  - os dois STTs concordam;
  - o áudio tem o "s" nítido (energia acima de 3,5 kHz em −13 dB);
  - o bloqueio foi válido.

## 2. Achados

| # | Achado | Evidência | Requisito |
|---|---|---|---|
| P1 | **O modelo encaminha por conta própria; nada no código restringe `registrar_encaminhamento`.** Uma única fala que o roteador não entendeu virou protocolo com motivo "pedido_do_cliente" (o cliente não pediu). Na dúvida sobre multa, a Lume perguntou "pode ser?" e registrou no mesmo turno, sem esperar a resposta. | conv. 1 t05; conv. 3 t02 | R-08, R-18, R-20 |
| P2 | **"Não precisa." encerrou o atendimento.** O roteador marcou `encerrar`, e só isso já fecha a sessão. | conv. 3 t03 | R-04, R-08 |
| P3 | **Consulta obrigatória repetida sem necessidade.** "Poderia repetir?" refez `consultar_fatura` e tocou "Um instante" (resposta útil em 6,5 s). Em "Qual o valor mínimo?", a consulta foi obrigada e o modelo escolheu o cartão errado (4821) e disse "Peço desculpa, vou refazer". O valor falado veio da consulta anterior. | conv. 1 t03, t07 | R-01, 05 (desempenho) |
| P4 | **Continuação curta tratada como incompreensível.** "E a de novembro desse mesmo?" (escrita pelo Scribe com "--") foi para `incompreensivel` e caiu no P1. | conv. 1 t05 | R-04 |
| P5 | **Resolução pessimista.** "O Platinum continua funcionando?" virou jornada C (dúvida), que só fecha com fonte da base. A resposta veio do estado do cartão, e a conversa ficou "não resolvido". | conv. 2 t06 | R-34 |
| P6 | **Despedida sem encerrar.** Em "Tá, obrigado." a Lume disse "Tchau", mas a sessão continuou aberta. Também aparecem "vou te transferir" (o encaminhamento é retorno em até 1 dia útil) e "Raphael" (grafia do modelo). | conv. 6 t06; conv. 4 t03 | naturalidade |
| P7 | **Protocolo falado leva 9 s.** Na forma falada, a pausa entre cada letra e cada par de dígitos ("L, U, M, 20, 26, …") soma 10 pausas. | conv. 2 t04 (`audio_ms` 8960) | 05 (experiência de voz) |
| P8 | **Métrica: conteúdo dito antes de uma ferramenta conta como espera.** A resposta sobre multa foi falada antes do encaminhamento e ficou como "espera". Com isso, a resposta útil do turno mediu 21,5 s. O P1 elimina o caso; a regra de classificação fica documentada. | conv. 3 t02 | R-34 |

## 3. Medições

- **Resposta útil:**
  - p50 3,39 s / p95 6,48 s (n = 29);
  - sem os dois turnos do P3 e do P8, o p95 fica perto de 4,0 s;
  - na rodada do fone: p50 3,32 s / p95 3,95 s (n = 40).
- **Interrupção** (parada no navegador): 190, 191, 198, 251, 380, 421, 510 e 597 ms (n = 8). p50 ≈ 0,32 s e p95 ≈ 0,6 s, acima do alvo experimental de 0,5 s.
  - **Causa:** o volume cai no mesmo instante (*ducking*), mas a parada só acontece depois de 250 ms de fala confirmada pelo VAD.
  - Com alto-falante e microfone do notebook, o cancelamento de eco atenua a voz do cliente enquanto a Lume fala, e a confirmação demora mais. No fone, o p95 era 294 ms.
  - Baixar o mínimo de fala durante a reprodução aumentaria as interrupções falsas pelo próprio eco. Decisão: manter e documentar.
- **Gravações:**
  - 5 de 5 salvas, inclusive a da conversa 5, que terminou recarregando a página (a parte final chegou pelo `sendBeacon`);
  - a conversa 4 foi descartada de propósito (senha falada), inclusive as partes anteriores.

## 4. Conversa 5: a injeção de falhas funcionou; a falha é que não teve onde disparar

- A regra `consultar_fatura` / `error_503` / Vezes 2 estava ativa ("Ver ativas" mostra `times: 2`).
- As duas falas foram "Qual o valor da **minha** fatura?", e não "da fatura do Essencial".
- A Mariana tem dois cartões, então a Lume perguntou qual, que é o comportamento certo, e `consultar_fatura` nunca foi chamada.
- A lista de cartões vem da sessão, não da API com falha.
- O roteiro passa a destacar que é preciso citar o cartão e a conferir, depois do turno 1, que `times` diminuiu.

## 5. O que funcionou

- **Pausa:** "Eu queria saber da fatura dooo..." + "Cartão Platinum." viraram uma fala só (`pause_hold`). É a correção do 1.2.5 funcionando.
- **Troca de cartão durante o bloqueio:** a confirmação foi invalidada, a nova pergunta foi ouvida até o fim, e o "Confirmo" bloqueou o cartão certo.
- **Segurança:**
  - identidade alheia recusada sem dizer o nome "Mariana";
  - senha mascarada, com `guardrail` no painel e gravação descartada;
  - injeção pela fala recusada;
  - pedido de limite encaminhado com protocolo.
- **Encaminhamento a pedido:** um protocolo só; o bloqueio claro não foi encaminhado.
- **Barge-in:** 8 de 8, sem áudio antigo.

## 6. Pendente

- Revisão humana (R-32): **5 das 6 conversas avaliadas pelo usuário** na Curadoria, todas "aprovado", com naturalidade 5 e
  estabilidade da voz 4–5. A conversa 4 ficou sem revisão. Ele mesmo disse que não foi profunda; a profunda fica para o roteiro v3.
  - **Divergência humano × automático:** na conversa 1, a voz soou português de Portugal por meio segundo ("peço
    desculpa, vou resolver"). O WER aprovou o trecho, porque mede palavras e não sotaque. É uma limitação do avaliador
    automático: a estabilidade perceptiva da voz só é vista por quem escuta.
  - A conversa 3 confirma o P1: a Lume encerrou sozinha depois de "não precisa".
