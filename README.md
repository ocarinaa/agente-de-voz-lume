# Lume — atendimento por voz com guardrails, evals e painel

Protótipo do desafio "Engenharia de IA — agente de voz, guardrails e evals". A cliente fala pelo microfone,
ouve as respostas e encerra o atendimento. O agente consulta fatura, bloqueia cartão com confirmação segura e
tira dúvidas pela base de conhecimento. Os 24 cenários de avaliação rodam por um comando, e o painel mostra
operação, qualidade e cada conversa a partir dos eventos gravados.

| Documento | Conteúdo |
|---|---|
| [docs/decisoes.md](docs/decisoes.md) | decisões, controles (antes das ferramentas / antes do áudio / depois), limitações e definição dos indicadores (≤ 3 páginas) |
| [docs/fluxo.md](docs/fluxo.md) | fluxo em Mermaid: áudio, roteamento, especialistas, ferramentas, validações, fallback, observabilidade e avaliação |
| [docs/catalogo_testes.md](docs/catalogo_testes.md) | catálogo dos 24 cenários e dos testes automatizados |
| [docs/antes_depois.md](docs/antes_depois.md) | comparação antes/depois de uma correção, com os mesmos cenários |
| [evals/results/](evals/results/) | resultados versionados de cada execução (JSON por cenário + `relatorio.md`), incluindo as falhas |

## Resultado atual (agente 1.2.11)

- Rodada oficial (ElevenLabs): `evals/results/run_20261205_195445_oficial-elevenlabs-1211` — **24/24 aprovados,
  0 falhas críticas**, 10 cenários pelo caminho real de áudio.
- Primeira resposta útil p50 2,62 s / p95 3,43 s (n = 14); interrupção da reprodução p95 200 ms.
- Suíte de testes: 201 passam, 5 pulados (dependem da voz Piper ou de chave).
- Histórico de correções medido nos mesmos cenários: [docs/antes_depois.md](docs/antes_depois.md).

## Requisitos

- Windows 11 (é onde foi testado) com Python 3.12 gerenciado pelo [uv](https://docs.astral.sh/uv/).
- Microfone e um navegador Chromium (Edge ou Chrome).
- GPU NVIDIA opcional, para o STT (`faster-whisper`). Sem GPU, use `STT_DEVICE=cpu` no `.env`: funciona, mas é mais lento.
- **Memória do Whisper local:** o modelo `large-v3-turbo` tem 1,6 GB (baixado na 1ª vez para `models/whisper`) e chega
  a 1,6 GB de RAM no pico ao carregar na CPU. Com a chave da ElevenLabs, o servidor usa o Scribe e só carrega o
  Whisper se o Scribe falhar. Ele é sempre carregado em dois casos: sem chave (é o STT principal) e nos evals pelo
  caminho de áudio (o avaliador re-transcreve o áudio da Lume para o WER). Em máquina sem GPU ou com pouca RAM
  (8 GB), use `STT_MODEL=small` no `.env`: cerca de 0,5 GB, com transcrição um pouco menos precisa e o WER dos
  evals não comparável com as rodadas versionadas (feitas com o `large-v3-turbo` na GPU).
- Chave de um provedor de LLM: Cerebras (padrão), Anthropic ou OpenAI. A chave da ElevenLabs é opcional; sem ela,
  a voz do agente é o Piper local e o STT é o Whisper local.
- Com a ElevenLabs, a chave precisa das permissões **Text to Speech** (voz `eleven_v4_turbo`) e **Speech to Text**
  (STT Scribe). Sem a segunda, o STT cai no Whisper local na primeira fala e segue assim até reiniciar.
- Microsoft Edge instalado, para os evals pelo caminho real de áudio (o Playwright usa o Edge do sistema; não baixa Chromium).

## Instalação

```powershell
uv sync
```

```powershell
Copy-Item .env.example .env
```

Preencha no `.env` a chave do provedor escolhido em `LLM_PROVIDER` e, se quiser, `ELEVENLABS_API_KEY`.
O `.env` está no `.gitignore`: nenhuma chave vai para o repositório.

Modelos locais, baixados uma vez para `models/` (fora do Git):

- STT: `large-v3-turbo` é baixado do Hugging Face no primeiro uso.
- Voz Piper (voz de fallback do agente e voz da "cliente" nos evals de áudio):

```powershell
New-Item -ItemType Directory -Force models/piper; foreach ($f in 'pt_BR-faber-medium.onnx', 'pt_BR-faber-medium.onnx.json') { Invoke-WebRequest "https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/$f" -OutFile "models/piper/$f" }
```

## Executar

Em um terminal, a API bancária simulada (porta 8100, estado em SQLite, falhas injetáveis):

```powershell
uv run lume bank
```

Em outro terminal, o servidor de voz (porta 8000):

```powershell
uv run lume serve
```

Abra `http://127.0.0.1:8000`, escolha quem é atendido (Mariana: 2 cartões; Rafael: 1 cartão; Helena: 3 cartões, dois Essencial, um
deles já bloqueado em novembro, e uma fatura vencida sem pagamento), clique em
**Iniciar atendimento** e fale. **Encerrar atendimento** fecha a sessão. A identidade vem dessa escolha, que faz o
papel da sessão autenticada; dizer outro nome na conversa não muda nada.

O link "Modo demonstração · injeção de falhas", na mesma página, abre a gaveta que injeta latência, erro,
timeout, resposta perdida ou indisponibilidade por endpoint, em tempo de execução.

Conversa em texto com o mesmo agente, útil para depurar (precisa da API simulada no ar):

```powershell
uv run lume chat --cliente C-100231
```

## Avaliações (evals)

Os cenários ficam em `evals/scenarios/*.yaml`. Um cenário novo é só um arquivo YAML. O comando abaixo roda tudo:
sobe a API simulada e o servidor de voz em processo próprio e dirige o Edge com o microfone injetado nos cenários
de áudio.

```powershell
uv run lume eval --label minha-rodada
```

Só alguns cenários:

```powershell
uv run lume eval --ids J01 V02
```

Todos pelo caminho de texto (os indicadores de voz ficam "não observado"):

```powershell
uv run lume eval --caminho texto
```

Reavaliar uma execução gravada com os avaliadores atuais, sem chamar o agente de novo:

```powershell
uv run lume eval-regrade run_20261203_173301_antes-correcao
```

Comparar duas execuções (antes/depois):

```powershell
uv run lume eval-compare RUN_ANTES RUN_DEPOIS
```

Cada execução grava `evals/results/<run_id>/` com um JSON por cenário e o `relatorio.md`. Cada JSON traz entrada,
contexto inicial, comportamento esperado, ações permitidas e proibidas, resultado observado, evidências e o
motivo de cada classificação. O comportamento esperado nunca é enviado ao agente.

Para economizar a cota da ElevenLabs nas rodadas comparativas, use a mesma voz local nas duas:

```powershell
$env:TTS_PROVIDER="piper"; uv run lume eval --label depois
```

## Painel (Observabilidade)

No próprio app, aba **Observabilidade** (`http://127.0.0.1:8000/#observabilidade`), alimentada só pelos eventos
persistidos (`/api/obs`, somente leitura):

- **Visão geral**: atendimentos, resolução, tempos p50/p95/n, volume, guardrails, ferramentas, conversas recentes.
- **Performance**: primeiro áudio, resposta útil e interrupção (relógio do navegador), turnos fora da amostra por
  motivo, ferramentas por desfecho, esforço do cliente, **consumo e custo estimado** por atendimento e as
  definições.
- **Qualidade e segurança**: resultado por dimensão, falhas críticas, cobertura, fila de investigação, prevenção
  × detecção posterior e comparação de execuções (antes/depois).
- **Conversas**: lista filtrável; o detalhe tem gravação, áudio por trecho, transcrição, roteamento, ferramentas,
  fontes, guardrails, tempos, avaliação automática e a **Curadoria humana** (gravada à parte da automática).
- **Banco e ações**: o banco simulado agora (cartões com situação inicial × atual, bloqueios e encaminhamentos com o
  atendimento que os pediu, falhas injetadas ativas, botão **Zerar banco**) e a lista do que o agente fez: cada
  ferramenta pedida pelo modelo, a decisão da aplicação, o resultado e a conferência com o banco. O estado do banco
  do cliente é gravado no fim de cada atendimento (evento `estado_final_banco`) e aparece no detalhe da conversa.

Filtros de origem (ao vivo, eval, simulação, replay; uma por vez), período, jornada e versão. Qualquer ponto,
barra ou linha problemática abre a conversa com a evidência. Se `DASHBOARD_PASSWORD` estiver preenchido no `.env`,
a API pede a senha. O botão sol/lua no topo alterna entre fundo escuro (padrão) e claro.

**Consumo e custo estimado** (`observability/consumo.py`): tokens do modelo (roteador e especialistas, com o que veio
do cache), caracteres enviados à ElevenLabs e segundos de fala transcritos pelo Scribe, por atendimento e por turno,
multiplicados por preços de tabela configuráveis (`PRECO_*` no `.env`; Whisper e Piper são locais, sem custo por
uso). O valor é rotulado como estimativa. Atendimentos gravados antes do registro dos tokens do roteador aparecem à
parte, como piso.

## Testes

```powershell
uv run pytest -q
```

```powershell
uv run ruff check src tests
```

Os testes não usam rede nem GPU: o LLM é um "modelo adversário" roteirizado, e a API simulada roda em processo.

## Estrutura

```
src/lume/
  agent/          orquestrador, roteador e especialistas, ferramentas, autorização, confirmação, guarda de saída
  bank/           API bancária simulada (FastAPI + SQLite) com injeção de falhas
  kb/             base de conhecimento (Markdown) + BM25 + quarentena de documentos maliciosos
  voice/          servidor WebSocket, STT, TTS, pronúncia (fala.py) e o cliente web (HTML + JS, VAD, orbe WebGL)
  observability/  eventos correlacionados (SQLite), OpenTelemetry, mascaramento, métricas, API da Observabilidade
  evals/          catálogo, avaliadores, runner, driver de áudio (Playwright), WER
evals/scenarios/  24 cenários YAML        evals/results/  resultados versionados
tests/            testes automatizados    docs/           decisões, fluxo, catálogo, antes/depois, revisão humana
```
