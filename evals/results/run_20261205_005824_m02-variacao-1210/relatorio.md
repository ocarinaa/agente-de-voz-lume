# Relatório de evals — `run_20261205_005824_m02-variacao-1210`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.5, sem juiz-modelo.
- Versões: {'agent_version': '1.2.10', 'prompt_version': 'p-7f2d048b57', 'kb_version': 'kb-904fe020da'}
- Cenários: 1 · multiturno: 1 · pelo caminho de áudio: 1
- Resultado global: {'aprovado': 1} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| M02 "Não, eu estava falando do outro cartão" durante o bloqueio | ambiguidade | audio | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)


## Indicadores não observados


## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 1 | 0 | 0 | 0 |
| qualidade_especialista | 1 | 0 | 0 | 0 |
| conversa_transversal | 1 | 0 | 0 | 0 |
| experiencia_voz | 1 | 0 | 0 | 0 |
| performance_tempo | 1 | 0 | 0 | 0 |
