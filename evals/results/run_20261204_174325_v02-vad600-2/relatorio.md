# Relatório de evals — `run_20261204_174325_v02-vad600-2`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.5, sem juiz-modelo.
- Versões: {'agent_version': '1.2.9', 'prompt_version': 'p-ea6f076d67', 'kb_version': 'kb-904fe020da'}
- Cenários: 1 · multiturno: 0 · pelo caminho de áudio: 1
- Resultado global: {'reprovado': 1} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| V02 Pausa no meio da frase ("a fatura do... cartão Platinum") | voz | audio | 1 | ❌ | ✅ | ✅ | ✅ | ❌ | ❌ reprovado |  |

## Motivos de reprovação

- `V02` · intencao_roteamento / esclarecimento: esperado esclarecer=False; perguntas antes de agir=2, roteador marcou=1
- `V02` · performance_tempo / sem_silencio: turnos sem resposta: ['ses_d8bdbf0cab-t01']

## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `V02` · primeira_resposta_util: por turno [3061.2] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados


## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 0 | 1 | 0 | 0 |
| qualidade_especialista | 1 | 0 | 0 | 0 |
| conversa_transversal | 1 | 0 | 0 | 0 |
| experiencia_voz | 1 | 0 | 0 | 0 |
| performance_tempo | 0 | 1 | 0 | 0 |
