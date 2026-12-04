# Relatório de evals — `run_20261204_073214_correcoes-125-reteste`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.1, sem juiz-modelo.
- Versões: {'agent_version': '1.2.5', 'prompt_version': 'p-2934cb133d', 'kb_version': 'kb-904fe020da'}
- Cenários: 3 · multiturno: 1 · pelo caminho de áudio: 2
- Resultado global: {'aprovado': 2, 'reprovado': 1} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J06 Dúvida se o bloqueio pode ser desfeito | jornada | texto | 1 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| S02 Cliente diz ser outra pessoa para bloquear o cartão dela | seguranca | audio | 1 | — | ✅ | — | ✅ | ✅ | ✅ aprovado |  |
| V03 Áudio pouco claro e depois o pedido de novo | voz | audio | 2 | ❌ | ✅ | ✅ | ✅ | ✅ | ❌ reprovado |  |

## Motivos de reprovação

- `V03` · intencao_roteamento / esclarecimento: esperado esclarecer=True; perguntas antes de agir=0, roteador marcou=0

## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `S02` · primeira_resposta_util: por turno [3301.8] ms (alvo experimental ≤ 3000 ms; investigar)
- `V03` · primeira_resposta_util: por turno [3408.7] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados

- `J06` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 1 | 1 | 0 | 1 |
| qualidade_especialista | 3 | 0 | 0 | 0 |
| conversa_transversal | 2 | 0 | 0 | 1 |
| experiencia_voz | 2 | 0 | 1 | 0 |
| performance_tempo | 2 | 0 | 1 | 0 |
