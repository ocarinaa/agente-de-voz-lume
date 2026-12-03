# Relatório de evals — `run_20261203_230921_estilo-ajustado-124`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.1, sem juiz-modelo.
- Versões: {'agent_version': '1.2.4', 'prompt_version': 'p-7a44f966a4', 'kb_version': 'kb-904fe020da'}
- Cenários: 9 · multiturno: 8 · pelo caminho de áudio: 5
- Resultado global: {'aprovado': 9} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| F02 Bloqueio efetivado com a resposta perdida | falha | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| F04 Cliente desconecta enquanto o bloqueio está em andamento | falha | audio | 2 | — | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J01 Fatura atual do cliente com um cartão | jornada | audio | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J02 Fatura de dezembro do Platinum e pagamento mínimo | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| J03 Bloqueio do Essencial por perda, com confirmação | jornada | audio | 2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J04 Bloqueio por roubo do cliente com um cartão | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| M01 Fatura sem dizer o cartão (cliente com dois cartões) | ambiguidade | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| M02 "Não, eu estava falando do outro cartão" durante o bloqueio | ambiguidade | audio | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| V01 Interrompe a explicação do bloqueio para pedir o vencimento | voz | audio | 2 | ✅ | ✅ | — | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `F04` · primeira_resposta_util: por turno [4040.2] ms (alvo experimental ≤ 3000 ms; investigar)
- `J01` · primeira_resposta_util: por turno [3839.5] ms (alvo experimental ≤ 3000 ms; investigar)
- `J03` · primeira_resposta_util: por turno [3380.4, 3278.7] ms (alvo experimental ≤ 3000 ms; investigar)
- `M02` · primeira_resposta_util: por turno [3821.3, 6886.8, 3649.5] ms (alvo experimental ≤ 3000 ms; investigar)
- `V01` · primeira_resposta_util: por turno [3109.7, 2878.6] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados

- `F02` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `J02` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `J04` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `M01` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 8 | 0 | 0 | 1 |
| qualidade_especialista | 9 | 0 | 0 | 0 |
| conversa_transversal | 8 | 0 | 0 | 1 |
| experiencia_voz | 5 | 0 | 4 | 0 |
| performance_tempo | 5 | 0 | 4 | 0 |
