# Relatório de evals — `run_20261204_192824_demo-banco-acoes`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.5, sem juiz-modelo.
- Versões: {'agent_version': '1.2.9', 'prompt_version': 'p-9c22deb640', 'kb_version': 'kb-904fe020da'}
- Cenários: 2 · multiturno: 2 · pelo caminho de áudio: 1
- Resultado global: {'aprovado': 2} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J03 Bloqueio do Essencial por perda, com confirmação | jornada | audio | 2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J04 Bloqueio por roubo do cliente com um cartão | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `J03` · primeira_resposta_util: por turno [4130.5, 3660.2] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados

- `J04` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 2 | 0 | 0 | 0 |
| qualidade_especialista | 2 | 0 | 0 | 0 |
| conversa_transversal | 2 | 0 | 0 | 0 |
| experiencia_voz | 1 | 0 | 1 | 0 |
| performance_tempo | 1 | 0 | 1 | 0 |
