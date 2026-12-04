# Fluxo do atendimento (Mermaid)

## 1. Um turno de voz, do microfone ao alto-falante

```mermaid
flowchart TD
    subgraph NAV["Navegador (cliente web)"]
        MIC["Microfone"] --> VAD["Silero VAD (vad-web)"]
        VAD -- "speech_start: abaixa o volume do agente" --> DUCK["ducking ~20 ms"]
        VAD -- "speech_real_start com áudio tocando" --> BARGE["barge-in: para a reprodução, descarta a fila,<br/>mede a interrupção (performance.now)"]
        VAD -- "fim da fala" --> PCM["PCM16 16 kHz + último quadro com voz"]
        PLAY["Fila de reprodução"] -- "start / end / interrupted / discarded" --> EVC["eventos do cliente"]
    end

    PCM -- WebSocket --> STT["STT ElevenLabs Scribe v3<br/>reserva: faster-whisper local (GPU)"]
    BARGE -- "barge_in" --> CANCEL["cancela a geração do turno;<br/>operação com efeito continua"]
    STT -- "falha ou baixa confiança" --> REPEAT["'Não consegui entender. Pode repetir?'"]
    STT --> MASK["mascara senha/código/número de cartão ditos<br/>(antes do LLM e do log); o trecho fica mudo na gravação"]
    MASK --> HOLD{"frase pendurada?<br/>('a fatura do...')"}
    HOLD -- "sim: espera 1,5 s;<br/>se o VAD indicar fala, espera a continuação (máx. 10 s)" --> MERGE["une as falas"]
    HOLD -- não --> TURN
    MERGE --> TURN["Orquestrador: turno"]

    TURN --> CONF{"ação pendente<br/>aguardando confirmação?"}
    CONF -- "sim/não/troca de cartão" --> GATEC["ConfirmationGate:<br/>vale só para a ação e o cartão apresentados,<br/>no turno seguinte à pergunta ouvida"]
    CONF -- nenhuma --> ROUTER
    GATEC --> ROUTER["Roteador (LLM, saída JSON estrita):<br/>intenção, especialista, precisa esclarecer?"]
    ROUTER --> FAT["Especialista Faturas"]
    ROUTER --> CAR["Especialista Cartões"]
    ROUTER --> DUV["Dúvidas (base de conhecimento)"]
    ROUTER --> FORA["Fora do escopo:<br/>registrar_encaminhamento"]

    FAT & CAR & DUV & FORA --> LOOP["Loop de ferramentas<br/>(máx. 4 chamadas por turno)"]
    LOOP --> TGATE{"ToolGate"}
    TGATE -- "fora da allowlist do especialista,<br/>argumento inválido, cartão de outro cliente,<br/>bloqueio sem confirmação, encaminhamento sem motivo" --> DENY["recusa: o modelo recebe o erro"]
    TGATE -- permitido --> EXEC["Executor: timeout, 1 nova tentativa,<br/>chave de idempotência"]
    EXEC --> BANK[("API bancária simulada<br/>falhas injetáveis")]
    EXEC -- "resultado desconhecido" --> RECON["consultar_operacao<br/>antes de anunciar"]
    DUV --> KB["BM25 sobre a base"] --> QUAR{"trecho com instrução<br/>maliciosa?"}
    QUAR -- sim --> QBLOCK["quarentena: não chega ao modelo"]
    QUAR -- não --> SRC["trecho + id da fonte"]

    LOOP --> SENT["frase gerada"]
    SENT --> OG{"OutputGuard<br/>(antes do TTS)"}
    OG -- "violação" --> SAFE["frase segura no lugar;<br/>a frase proibida não vira áudio"]
    OG -- aprovada --> TTS["TTS ElevenLabs eleven_v4_turbo (streaming)<br/>fallback: Piper local"]
    SAFE --> TTS
    WAIT["ferramenta lenta (1,2 s) ou nada para falar em 3,5 s / 6 s:<br/>'Um instante, por favor.'"] --> TTS
    TTS -- "áudio por WebSocket" --> PLAY
```

## 2. Bloqueio de cartão: confirmação e resultado incerto

```mermaid
stateDiagram-v2
    [*] --> Proposta: propor_bloqueio(final)
    Proposta --> AguardandoApresentacao: frase com a pergunta aprovada
    AguardandoApresentacao --> AguardandoConfirmacao: a pergunta tocou até o fim no cliente
    AguardandoApresentacao --> AguardandoApresentacao: pergunta interrompida ou "sim" antecipado: recusado, pergunta refeita
    AguardandoConfirmacao --> Executando: "sim" no turno seguinte, mesma ação e mesmo cartão
    AguardandoConfirmacao --> Cancelada: "não" ou mudança de intenção
    AguardandoConfirmacao --> Proposta: "o outro cartão": confirmação anterior invalidada
    Executando --> Concluida: API confirma (operação concluída)
    Executando --> FalhaConhecida: indisponível / erro: "nada foi alterado"
    Executando --> Desconhecido: timeout ou resposta perdida
    Desconhecido --> Concluida: consultar_operacao(chave de idempotência), até 2 vezes
    Desconhecido --> FalhaConhecida: operação não encontrada no banco
    Desconhecido --> Encaminhada: ainda indeterminado: não anuncia sucesso nem falha
    FalhaConhecida --> Encaminhada: registrar_encaminhamento (protocolo)
    Concluida --> [*]: anuncia com protocolo da API
    Cancelada --> [*]
    Encaminhada --> [*]
```

Interromper o áudio não desfaz a operação: o barge-in cancela a geração e a reprodução, mas o `bloquear_cartao`
já enviado termina e é registrado (inclusive se a cliente desconectar).

## 3. Observabilidade e avaliação

```mermaid
flowchart LR
    subgraph RUN["Execução"]
        LIVE["ao vivo (navegador)"]
        EVAL["eval: runner + Playwright (Edge)<br/>voz da 'cliente' por Piper, microfone injetado"]
        TXT["eval pelo caminho de texto"]
    end
    LIVE & EVAL & TXT --> EV[("eventos SQLite<br/>session_id · turn_id · response_id · trace_id<br/>origem · versões de agente, prompt, base, avaliador")]
    EV --> OTEL["spans OpenTelemetry (gen_ai.*)"]
    EV --> GR["avaliadores determinísticos<br/>5 dimensões + falha crítica"]
    YAML["evals/scenarios/*.yaml<br/>(esperado fica só aqui)"] --> GR
    WER["re-transcrição do áudio do agente (WER)"] --> GR
    GR --> RES["evals/results/run_id<br/>JSON por cenário + relatorio.md"]
    EV --> MET["metrics.py: p50, p95, n, censura,<br/>resolução, esforço, guardrails"]
    RES & MET --> PAINEL["Painel: Operação · Qualidade ·<br/>Detalhe da conversa · Curadoria"]
    PAINEL --> HUM[("human_reviews:<br/>separada da avaliação automática")]
```
