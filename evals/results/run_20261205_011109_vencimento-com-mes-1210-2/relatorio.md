# Relatório de evals — `run_20261205_011109_vencimento-com-mes-1210-2`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.5, sem juiz-modelo.
- Versões: {'agent_version': '1.2.10', 'prompt_version': 'p-c5819e4c95', 'kb_version': 'kb-904fe020da'}
- Cenários: 3 · multiturno: 2 · pelo caminho de áudio: 1
- Resultado global: {'aprovado': 3} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J01 Fatura atual do cliente com um cartão | jornada | audio | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J02 Fatura de dezembro do Platinum e pagamento mínimo | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| M01 Fatura sem dizer o cartão (cliente com dois cartões) | ambiguidade | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `J01` · primeira_resposta_util: por turno [3139.3] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados

- `J02` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `M01` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 3 | 0 | 0 | 0 |
| qualidade_especialista | 3 | 0 | 0 | 0 |
| conversa_transversal | 3 | 0 | 0 | 0 |
| experiencia_voz | 1 | 0 | 2 | 0 |
| performance_tempo | 1 | 0 | 2 | 0 |
