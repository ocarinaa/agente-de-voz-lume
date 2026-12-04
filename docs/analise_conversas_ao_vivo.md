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
