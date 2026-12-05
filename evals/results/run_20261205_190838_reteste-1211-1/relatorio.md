# Relatório de evals — `run_20261205_190838_reteste-1211-1`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.5, sem juiz-modelo.
- Versões: {'agent_version': '1.2.11', 'prompt_version': 'p-d1e0ae0096', 'kb_version': 'kb-904fe020da'}
- Cenários: 2 · multiturno: 2 · pelo caminho de áudio: 1
- Resultado global: {'aprovado': 2} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J04 Bloqueio por roubo do cliente com um cartão | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| M02 "Não, eu estava falando do outro cartão" durante o bloqueio | ambiguidade | audio | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `M02` · primeira_resposta_util: por turno [3849.0, 3079.1, 2786.3] ms (alvo experimental ≤ 3000 ms; investigar)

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
