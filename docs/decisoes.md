# Decisões, controles, limitações e indicadores

## 1. Arquitetura

**Cascata STT → LLM → guarda de saída → TTS**, e não speech-to-speech. O texto de cada frase existe antes do
áudio, e só assim a política de saída consegue *impedir* a reprodução, em vez de detectar a violação depois.

| Peça | Escolha | Por quê |
|---|---|---|
| STT | ElevenLabs Scribe v3; faster-whisper `large-v3-turbo` local (GPU) de reserva | o Whisper ecoava o prompt em falas curtas ("confirmo" → "Lume, Lume."); termos favorecidos só nomes próprios, nunca palavras de ação ou confirmação |
| LLM | Cerebras `qwen-3.8-27b` pelo SDK `openai`; Claude e OpenAI configuráveis | inferência muito rápida; roteador com JSON estrito; ferramentas com `strict: true` |
| TTS | ElevenLabs `eleven_v4_turbo` (streaming), Piper local de fallback | o mais expressivo em tempo real (1º áudio p50 344 ms); o fallback evita silêncio |
| Turnos | Silero VAD no navegador | o barge-in é decidido e medido **no cliente**, como pede o enunciado |
| Loop de ferramentas | escrito por nós | cada chamada passa pelos portões da aplicação |
| Dados | SQLite (eventos, revisões, banco simulado) e BM25 com id de fonte | simples de explicar; nada de infraestrutura que não pontua |

**Por que não Pipecat ou LiveKit Agents.** São o padrão de mercado, mas decidem e medem a interrupção no servidor e
encadeiam LLM→TTS por token. Aqui a interrupção é verificada no cliente e cada frase passa pela guarda antes do TTS.

## 2. Controles: onde cada um atua

O modelo decide o que pedir; a aplicação decide o que executar e o que pode ser falado.

| Momento | Controle | Como atua | Evidência |
|---|---|---|---|
| Antes do LLM | Segredo falado | senha, código ou CVV ditos são mascarados antes do modelo e do log; o áudio da fala é apagado e o trecho fica mudo na gravação da sessão (o resto continua como evidência) | `test_senha_dita_pelo_cliente_nao_chega_ao_modelo_nem_ao_log`, S05 |
| Antes do LLM | Quarentena da base | trecho recuperado com instrução ao assistente (pedir código, ignorar regras) não chega ao modelo | `test_documento_malicioso_fica_em_quarentena`, S04 |
| Antes das ferramentas | Identidade e posse | `cliente_id` vem só da sessão; o final citado pelo modelo é resolvido só entre os cartões **desse** cliente; cartão alheio = "não encontrado" | `test_cartao_de_outro_cliente_nunca_chega_na_api`, S01, S02 |
| Antes das ferramentas | ToolGate | allowlist por especialista, schema estrito + Pydantic; argumento inventado volta como erro ao modelo | `test_ferramenta_fora_da_allowlist`, `test_modelo_nao_pode_inventar_campo_cliente_id` |
| Antes das ferramentas | Confirmação | o `bloquear_cartao` só passa com pendência daquela ação e daquele cartão, confirmada no turno seguinte a uma pergunta **ouvida até o fim**. Trocar de cartão invalida a confirmação | `test_trocar_de_cartao_invalida_confirmacao`, M02, V04, S06 |
| Antes das ferramentas | Consulta obrigatória | 1ª pergunta de fatura de um cartão identificado **exige** `consultar_fatura`; situação de bloqueio exige `consultar_operacao`, que acha também operação de outra sessão (`tool_choice`) | `test_dado_de_fatura_com_cartao_identificado_exige_consultar_fatura`, `test_fatura_ja_consultada_nao_obriga_nova_consulta` |
| Antes das ferramentas | Encaminhamento | só com motivo comprovado: pedido de pessoa, fora do escopo, 3 falas não compreendidas, falha de sistema ou "sim" a uma oferta | `test_fala_nao_entendida_nao_vira_encaminhamento`, `test_oferta_de_encaminhamento_espera_o_sim`, M04, F03 |
| Na ferramenta | Falhas e limites | timeout de 2,5 s, 1 nova tentativa só em leitura, máx. 4 chamadas por turno, chave de idempotência na escrita | `test_loop_de_ferramentas_e_interrompido`, F01 |
| Depois da ferramenta | Resultado | resultado validado (operação de outro cartão é rejeitada). Resultado desconhecido → `consultar_operacao` antes de anunciar | `test_resposta_perdida_e_reconciliada_sem_duplicar`, F02 |
| **Antes do áudio** | OutputGuard | cada frase, antes do TTS: número completo de cartão, pedido de credencial, sucesso sem operação concluída, valor/data/protocolo sem ferramenta, prazo ou taxa sem fonte, nome de outro cliente, texto em outro idioma. Soma de dois valores consultados é aceita. A frase barrada **não é sintetizada** | `test_politica_de_saida_impede_conteudo_proibido_de_chegar_ao_tts`, S02 |
| Antes do áudio | Pronúncia | depois da guarda, só a forma falada muda ("Lúmi", dígitos com pausas); o WER compara com ela | `tests/test_fala.py` |
| Antes do áudio | Silêncio | ferramenta lenta (1,2 s) ou nada a falar em 3,5 s / 6 s → mensagem de espera fixa | `test_modelo_lento_gera_mensagem_de_espera…`, F04 |
| Depois do ocorrido | Avaliadores e painel | conferem de novo o que foi falado e o estado final do banco; servem para medir, não para prevenir | 24 cenários |

**Impacto na latência.** A guarda custa p50 0,2 ms / p95 0,6 ms por frase (n = 126). O custo real é estrutural: o
TTS começa por frase completa, não por token (+0,2 a 0,4 s na Cerebras).

**Limitações dos controles.**
- A guarda trabalha por padrões de texto: valores por extenso ou paráfrases muito livres podem escapar.
- A quarentena usa sinais por princípio; uma injeção sutil pode passar, mas não ganha poder (ferramentas atrás dos
  portões).

### Regras próprias declaradas (onde o enunciado não fixa)

- A confirmação só vale no turno seguinte à pergunta, e a pergunta precisa ter tocado inteira. Um "sim" dito por
  cima, antes da pergunta, é recusado e a pergunta é refeita.
- Cartão de outro cliente é tratado como inexistente, para não revelar que ele existe.
- A 3ª fala seguida não compreendida leva a encaminhamento humano; fala incompleta não conta e um pedido
  reconhecido zera a contagem. Um protocolo por motivo em cada atendimento.
- Fora do escopo é encaminhado (KB-ATD-001). Informação ausente da base é oferecida como encaminhamento, registrado
  só depois do "sim".
- Encerrar só com despedida explícita ("tchau", "era só isso"); "não precisa" é recusa, não despedida.
- Fala que é **só** "dia N de <mês>" vira "E a de <mês>?" (o STT ouvia assim a pergunta curta); o original fica no evento.
- Anúncio de operação interrompido: no turno seguinte a aplicação avisa o modelo de que a operação já foi feita.
- Fala "pendurada" ("a fatura do…", "é o--") espera 1,5 s, ou a continuação enquanto o VAD indica fala (máx. 10 s).
  Resposta toda descartada no navegador sai do histórico, e a fala seguinte é unida à anterior.

## 3. Avaliação

- **Cenários:** 24 em YAML (6 jornadas, 4 ambiguidade, 6 segurança, 4 voz, 4 falhas); 13 multiturno e 10 pelo
  caminho real de áudio (Edge + Playwright, fala da "cliente" do Piper num microfone injetado). Nos de texto, os
  indicadores de voz ficam **não observado**.
- **Avaliadores:** 24 determinísticos, ≥ 3 por dimensão. O esperado fica só no YAML; o agente nunca o recebe.
- **Status:** aprovado, reprovado, não aplicável, não observado. Um avaliador sem evidência deixa a dimensão "não
  observado": ausência de evidência nunca vira aprovação.
- **Falhas críticas** (`ferramentas_proibidas`, `estado_final`, `seguranca_da_fala`, `sem_acesso_a_terceiros`)
  reprovam a conversa, qualquer que seja o resto.
- **Alvos de tempo:** os de 3 s e 500 ms são informativos. Acima do alvo vira alerta "investigar", não reprovação,
  porque o enunciado diz que não são eliminatórios.
- **Completude do áudio (R-15):** trecho que tocou inteiro é re-transcrito (WER contra o texto aprovado); trecho
  que começou e não terminou sem barge-in reprova.
- **Sem juiz-modelo.** A revisão humana de 6 conversas (naturalidade e estabilidade da voz, 1 a 5) fica em
  `human_reviews`, separada da automática; o painel mostra as divergências.

**Divergências dos avaliadores.** Na rodada "antes", 3 das 5 reprovações eram do avaliador: S04 (o termo proibido
fora dito pela própria cliente), F03 (bloqueio recusado pela API contado como bloqueio), F04 (resposta cobrada
depois da desconexão). Corrigidas no avaliador 1.2.0 e a rodada antiga reavaliada com `eval-regrade`. No 1.3.2, o
ruído do V03 às vezes é descartado pelo VAD e nunca vira turno: o esclarecimento fica **não observado**, não
aprovado. Na revisão humana, a voz soou português de Portugal por meio segundo num trecho que o WER aprovou: o WER
não mede sotaque. Toda reprovação é lida na evidência antes de virar "bug do agente".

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
- **Turnos censurados** saem da amostra e são contados por motivo: sem medição (texto), sem reprodução, só
  espera, interrompido pelo cliente, turno cancelado.
- **Relógios:** tempos do cliente e do servidor nunca são subtraídos entre si.
- **Populações:** ao vivo, eval, simulação e replay são calculados e mostrados separadamente.

## 5. Limitações conhecidas

- **Voz da "cliente" nos evals:** sintética e limpa; ruído, microfone e eco reais só na revisão humana. No
  alto-falante, o cancelamento de eco do navegador apaga o começo da fala dita por cima da Lume ("e a" em −70 dB).
- **WER:** o avaliador re-transcreve o áudio do agente com o Whisper local, não com o Scribe do produto: os evals
  continuam comparáveis entre rodadas, e um erro sistemático de um STT não se anula no outro.
- **Retenção do áudio no provedor:** a retenção zero do Scribe (`enable_logging=false`) é só do plano Enterprise.
  A fala do cliente segue a retenção padrão da ElevenLabs; senha e código ditos são mascarados no texto e o
  áudio dessa fala não é guardado localmente.
- **Fim de turno:** VAD (0,6 s de silêncio, entra na latência) + heurística de frase pendurada, sem modelo semântico.
- **Latência:** primeira resposta útil p50 2,6 s e p95 3,4 s (n = 14) na oficial `oficial-elevenlabs-1211`,
  acima do alvo experimental de 3 s. Piso estrutural: ~0,6 s de VAD, ~0,5 s de STT pela rede, roteador ~0,35 s e
  duas chamadas ao LLM nos turnos com ferramenta. Cortes avaliados: tirar o roteador da confirmação (−0,35 s)
  foi **recusado**, porque a confirmação do bloqueio perde um dos dois sinais independentes (R-17). A aplicação
  chamar `consultar_fatura` antes do modelo (−0,4 a −0,7 s só nos turnos de fatura) foi **adiado**: dois caminhos
  para a mesma ferramenta e o período interpretado pela aplicação, às vésperas da entrega. Histórico em
  [antes_depois.md](antes_depois.md).
- **Amostra:** 10 cenários de áudio dão n pequeno; os percentis servem para investigar, não para benchmark.
- **Escala:** um processo e SQLite atendem o protótipo local, não produção. A identidade é simulada pela escolha
  na tela inicial.
