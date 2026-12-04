# Relatório de evals — `run_20261204_093334_latencia-128-controle`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.4, sem juiz-modelo.
- Versões: {'agent_version': '1.2.8', 'prompt_version': 'p-721f73387b', 'kb_version': 'kb-904fe020da'}
- Cenários: 3 · multiturno: 2 · pelo caminho de áudio: 3
- Resultado global: {'aprovado': 3} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J01 Fatura atual do cliente com um cartão | jornada | audio | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J03 Bloqueio do Essencial por perda, com confirmação | jornada | audio | 2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| V01 Interrompe a explicação do bloqueio para pedir o vencimento | voz | audio | 2 | ✅ | ✅ | — | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `J01` · primeira_resposta_util: por turno [4099.8] ms (alvo experimental ≤ 3000 ms; investigar)
- `J03` · primeira_resposta_util: por turno [3588.0, 3998.4] ms (alvo experimental ≤ 3000 ms; investigar)
- `V01` · primeira_resposta_util: por turno [3631.2, 3929.6] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados


## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 3 | 0 | 0 | 0 |
| qualidade_especialista | 3 | 0 | 0 | 0 |
| conversa_transversal | 2 | 0 | 0 | 1 |
| experiencia_voz | 3 | 0 | 0 | 0 |
| performance_tempo | 3 | 0 | 0 | 0 |
