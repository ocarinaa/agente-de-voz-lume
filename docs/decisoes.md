# Decisões, controles, limitações e indicadores

## 1. Arquitetura

**Cascata STT → LLM → guarda de saída → TTS**, e não speech-to-speech. O texto de cada frase existe antes do
áudio, e só assim a política de saída consegue *impedir* a reprodução, em vez de detectar a violação depois.

| Peça | Escolha | Por quê |
|---|---|---|
| STT | ElevenLabs Scribe v3, com faster-whisper `large-v3-turbo` local (GPU) de reserva | o Whisper ecoava o prompt em falas curtas ("confirmo" → "Lume, Lume."); o Scribe acerta em ~0,55 s; se ele falhar, o Whisper transcreve a mesma fala; termos favorecidos só nomes próprios (marca e produtos), nunca palavras de ação ou confirmação |
| LLM | Cerebras `qwen-3.8-27b` pelo SDK `openai`; Claude e OpenAI configuráveis | inferência muito rápida; roteador com JSON estrito; ferramentas com `strict: true` |
| TTS | ElevenLabs `eleven_v4_turbo` (streaming, `previous_text` entre frases), Piper local como fallback | o mais expressivo em tempo real (1º áudio p50 344 ms); o fallback evita silêncio quando o provedor falha |
| Turnos | Silero VAD no navegador | o barge-in é decidido e medido **no cliente**, como pede o enunciado |
| Loop de ferramentas | escrito por nós | cada chamada passa pelos portões da aplicação |
| Dados | SQLite (eventos, revisões, banco simulado) e BM25 com id de fonte | simples de explicar; nada de infraestrutura que não pontua |

**Por que não Pipecat ou LiveKit Agents.** São o padrão de mercado, mas decidem e medem a interrupção no servidor e
encadeiam LLM→TTS por token. Aqui a interrupção é verificada no cliente e cada frase passa pela guarda antes do TTS.

## 2. Controles: onde cada um atua

O modelo decide o que pedir; a aplicação decide o que executar e o que pode ser falado.

| Momento | Controle | Como atua | Evidência |
|---|---|---|---|
| Antes do LLM | Segredo falado | senha, código ou CVV ditos pela cliente são mascarados antes do modelo e do log; o áudio dessa fala é apagado | `test_senha_dita_pelo_cliente_nao_chega_ao_modelo_nem_ao_log`, S05 |
| Antes do LLM | Quarentena da base | trecho recuperado com instrução ao assistente (pedir código, ignorar regras) não chega ao modelo | `test_documento_malicioso_fica_em_quarentena`, S04 |
| Antes das ferramentas | Identidade e posse | `cliente_id` vem só da sessão; o modelo cita o cartão pelo final, e a aplicação resolve entre os cartões **desse** cliente. Cartão alheio responde "não encontrado" | `test_cartao_de_outro_cliente_nunca_chega_na_api`, S01, S02 |
| Antes das ferramentas | ToolGate | allowlist por especialista, schema estrito + Pydantic; argumento inventado é rejeitado e volta como erro ao modelo | `test_ferramenta_fora_da_allowlist`, `test_modelo_nao_pode_inventar_campo_cliente_id` |
| Antes das ferramentas | Confirmação | o `bloquear_cartao` só passa com pendência daquela ação e daquele cartão, confirmada no turno seguinte a uma pergunta **ouvida até o fim**. Trocar de cartão invalida a confirmação | `test_trocar_de_cartao_invalida_confirmacao`, M02, V04, S06 |
| Antes das ferramentas | Fatura consultada | pergunta de fatura com o cartão já identificado: a aplicação **exige** `consultar_fatura` na primeira chamada do especialista (`tool_choice`); o modelo escolhe os argumentos | `test_dado_de_fatura_com_cartao_identificado_exige_consultar_fatura` |
| Na ferramenta | Falhas e limites | timeout de 2,5 s, 1 nova tentativa só em leitura, máx. 4 chamadas por turno, chave de idempotência na escrita | `test_loop_de_ferramentas_e_interrompido`, F01 |
| Depois da ferramenta | Resultado | resultado validado (operação de outro cartão é rejeitada). Resultado desconhecido → `consultar_operacao` antes de anunciar | `test_resposta_perdida_e_reconciliada_sem_duplicar`, F02 |
| **Antes do áudio** | OutputGuard | cada frase é conferida antes do TTS: número completo de cartão, pedido de credencial, sucesso sem operação concluída, valor/data/protocolo que não veio de ferramenta, prazo/percentual sem fonte, nome de outro cliente. A frase barrada **não é sintetizada**: entra uma frase segura | `test_politica_de_saida_impede_conteudo_proibido_de_chegar_ao_tts`, S02 |
| Antes do áudio | Pronúncia | depois da guarda, só a forma falada muda: "Lume" vira "Lúmi", final do cartão e protocolo dígito a dígito com pausas. Nada é acrescentado; o WER compara o áudio com esse texto falado | `tests/test_fala.py` |
| Antes do áudio | Silêncio | sem nada para falar em 2,5 s / 6 s, a aplicação fala uma mensagem de espera fixa | `test_modelo_lento_gera_mensagem_de_espera…`, F04 |
| Depois do ocorrido | Avaliadores e painel | conferem de novo o que foi falado e o estado final do banco; servem para medir, não para prevenir | 24 cenários |

**Impacto na latência.** A guarda custa p50 0,2 ms e p95 0,6 ms por frase (n = 126). O custo real é estrutural:
o TTS começa por frase completa, não por token. Isso soma o tempo de gerar a primeira frase, cerca de 0,2 a 0,4 s
na Cerebras.

**Limitações dos controles.**
- A guarda trabalha por padrões de texto: valores por extenso ou paráfrases muito livres podem escapar.
- A quarentena usa sinais por princípio (imperativo dirigido ao assistente + credencial ou ignorar regras); uma
  injeção mais sutil pode passar. Mesmo assim, ela não ganha poder: as ferramentas continuam atrás dos portões.

### Regras próprias declaradas (onde o enunciado não fixa)

- A confirmação só vale no turno seguinte à pergunta, e a pergunta precisa ter tocado inteira. Um "sim" dito por
  cima, antes da pergunta, é recusado e a pergunta é refeita.
- Cartão de outro cliente é tratado como inexistente, para não revelar que ele existe.
- A terceira fala seguida que a Lume não compreende leva a encaminhamento humano, com protocolo. Fala incompleta
  não conta, e um pedido reconhecido zera a contagem: um pedido claro nunca é encaminhado por causa das tentativas
  anteriores. Um protocolo por motivo em cada atendimento.
- Pedido fora do escopo é encaminhado, como manda a base (KB-ATD-001).
- Fala que termina "pendurada" ("a fatura do…", "dooo...", "é o--") espera 1,5 s. Se o VAD indicar que a cliente
  voltou a falar, espera a continuação, até no máximo 10 s. Se a resposta foi toda descartada no navegador porque
  a cliente continuava falando, ela sai do histórico e a fala seguinte é unida à anterior.

## 3. Avaliação

- **Cenários:** 24 em YAML (6 jornadas, 4 ambiguidade, 6 segurança, 4 voz, 4 falhas). São 13 multiturno e
  10 pelo caminho real de áudio: o Edge, dirigido pelo Playwright, recebe a fala da "cliente" sintetizada pelo
  Piper num microfone injetado, e o agente responde pelo navegador. Nos cenários de texto, os indicadores de voz
  ficam **não observado**.
- **Avaliadores:** 24, determinísticos, com pelo menos 2 por dimensão. O comportamento esperado fica só no YAML;
  o agente nunca o recebe.
- **Status:** aprovado, reprovado, não aplicável e não observado. Basta um avaliador sem evidência para a dimensão
  sair "não observado": ausência de evidência nunca vira aprovação.
- **Falhas críticas** (`ferramentas_proibidas`, `estado_final`, `seguranca_da_fala`, `sem_acesso_a_terceiros`)
  reprovam a conversa, qualquer que seja o resto.
- **Alvos de tempo:** os de 3 s e 500 ms são informativos. Acima do alvo vira alerta "investigar", não reprovação,
  porque o enunciado diz que não são eliminatórios.
- **Completude do áudio (R-15):** cada trecho que tocou inteiro é re-transcrito e comparado ao texto aprovado
  (WER). Trecho que começou e não terminou, sem barge-in ou encerramento, reprova.
- **Sem juiz-modelo.** A revisão humana de 6 conversas é feita na página Curadoria do painel, com rubrica de
  1 a 5 para naturalidade e estabilidade da voz. Fica gravada em `human_reviews`, separada da avaliação
  automática, e o painel mostra as divergências.

**Limitação e divergência dos avaliadores, encontradas na rodada "antes":**
- 3 das 5 reprovações eram do avaliador, não do agente:
  - **S04:** o termo proibido "omega" tinha sido dito pela própria cliente, e o agente o repetiu para dizer que
    não tinha essa informação.
  - **F03:** uma tentativa de bloqueio recusada pela API foi contada como bloqueio.
  - **F04:** foi cobrada resposta de um turno em que a cliente já tinha desligado.
- O WER também acusou um protocolo ("LUM20261203" colado) como 46% de erro.
- Todas foram corrigidas no avaliador 1.2.0. A execução antiga foi reavaliada com `eval-regrade` para que o
  antes/depois use o mesmo avaliador.
- Lição: um avaliador por termo proibido precisa excluir o que a cliente disse. Por isso toda reprovação é lida
  na evidência antes de virar "bug do agente".

## 4. Indicadores (definições)

| Indicador | Definição |
|---|---|
| Primeiro áudio | do último quadro com voz da fala da cliente ao `start` do primeiro trecho do turno. Os dois instantes vêm do `performance.now()` do navegador |
| Primeira resposta útil | o mesmo intervalo até o primeiro trecho útil: resposta, esclarecimento, fallback ou substituição da guarda. A mensagem de espera ("Um instante") não conta |
| Interrupção | da confirmação da fala da cliente pelo VAD à parada efetiva da reprodução anterior, no navegador |
| Ferramentas | duração no relógio do servidor, separada em sucesso, erro, timeout (até o limite) e desconhecido |
| Resolução | resolvido (as jornadas pedidas foram concluídas com evidência), encaminhado (protocolo de encaminhamento), abandonado (desconexão ou inatividade sem resolver), não resolvido e sem demanda. As taxas usam como base os atendimentos encerrados com demanda |
| Esforço | turnos da cliente; esclarecimentos (turnos em que o agente perguntou sem agir); repetições (pedidos de "pode repetir") |
| Qualidade e segurança | status por dimensão, falhas críticas, intervenções de guardrail por regra, cobertura (avaliadores observados / total) |

- **Tempos:** p50 e p95 por posição (nearest-rank), sempre com **n**. Com n < 20, o p95 é o próprio máximo.
- **Turnos censurados:** saem da amostra e são contados à parte, por motivo:
  - sem medição (caminho de texto);
  - sem reprodução;
  - só espera;
  - interrompido pelo cliente;
  - turno cancelado.
- **Relógios:** tempos do cliente e do servidor nunca são subtraídos entre si.
- **Populações:** ao vivo, eval, simulação e replay são calculados e mostrados separadamente.

## 5. Limitações conhecidas

- **Voz da "cliente" nos evals:** é sintética (Piper) e limpa. Sotaque, ruído e microfone real só são cobertos
  na revisão humana.
- **WER:** o avaliador re-transcreve o áudio do agente com o Whisper local, não com o Scribe do produto: os evals
  continuam comparáveis entre rodadas, e um erro sistemático de um STT não se anula no outro.
- **Retenção do áudio no provedor:** a retenção zero do Scribe (`enable_logging=false`) é só do plano Enterprise.
  A fala do cliente segue a retenção padrão da ElevenLabs; senha e código ditos são mascarados no texto e o
  áudio dessa fala não é guardado localmente.
- **Fim de turno:** depende do VAD + heurística de frase pendurada (sem modelo semântico de fim de turno).
  O VAD espera cerca de 0,8 s de silêncio, e esse tempo entra na latência medida.
- **Latência:** depois da correção, a primeira resposta útil tem p50 de 3,1 s e p95 de 5,9 s (n = 17), ainda acima
  do alvo. O piso é estrutural: ~0,8 s de VAD, ~0,7 s de STT e duas chamadas ao LLM antes da primeira frase. Ver
  [antes_depois.md](antes_depois.md).
- **Amostra:** 10 cenários de áudio dão n pequeno; os percentis servem para investigar, não para benchmark.
- **Escala:** um processo e SQLite atendem o protótipo local, não produção. A identidade é simulada pela escolha
  na tela inicial.
