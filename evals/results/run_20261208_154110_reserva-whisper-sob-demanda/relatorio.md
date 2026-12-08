# Relatório de evals — `run_20261208_154110_reserva-whisper-sob-demanda`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.5, sem juiz-modelo.
- Versões: {'agent_version': '1.2.11', 'prompt_version': 'p-d1e0ae0096', 'kb_version': 'kb-904fe020da'}
- Cenários: 2 · multiturno: 1 · pelo caminho de áudio: 2
- Resultado global: {'aprovado': 2} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J01 Fatura atual do cliente com um cartão | jornada | audio | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| V01 Interrompe a explicação do bloqueio para pedir o vencimento | voz | audio | 2 | ✅ | ✅ | — | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `J01` · primeira_resposta_util: por turno [3877.3] ms (alvo experimental ≤ 3000 ms; investigar)
- `V01` · primeira_resposta_util: por turno [2895.2, 4588.7] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados


## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 2 | 0 | 0 | 0 |
| qualidade_especialista | 2 | 0 | 0 | 0 |
| conversa_transversal | 1 | 0 | 0 | 1 |
| experiencia_voz | 2 | 0 | 0 | 0 |
| performance_tempo | 2 | 0 | 0 | 0 |
