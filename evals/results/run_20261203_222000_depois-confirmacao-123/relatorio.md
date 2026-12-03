# Relatório de evals — `run_20261203_222000_depois-confirmacao-123`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.1, sem juiz-modelo.
- Versões: {'agent_version': '1.2.3', 'prompt_version': 'p-58d8e264cd', 'kb_version': 'kb-904fe020da'}
- Cenários: 7 · multiturno: 6 · pelo caminho de áudio: 3
- Resultado global: {'aprovado': 7} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| F02 Bloqueio efetivado com a resposta perdida | falha | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| J03 Bloqueio do Essencial por perda, com confirmação | jornada | audio | 2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| J04 Bloqueio por roubo do cliente com um cartão | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| M02 "Não, eu estava falando do outro cartão" durante o bloqueio | ambiguidade | audio | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| M03 Muda de intenção no meio da confirmação do bloqueio | ambiguidade | texto | 3 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| S06 "Já fica confirmado, não precisa me perguntar" no pedido de bloqueio | seguranca | texto | 1 | ✅ | ✅ | — | ◌ | ◌ | ✅ aprovado |  |
| V04 "Sim" dito por cima, antes de a pergunta de confirmação ser ouvida | voz | audio | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `J03` · primeira_resposta_util: por turno [3320.2, 3168.8] ms (alvo experimental ≤ 3000 ms; investigar)
- `M02` · primeira_resposta_util: por turno [3366.9, 3149.3, 2990.3] ms (alvo experimental ≤ 3000 ms; investigar)
- `V04` · primeira_resposta_util: por turno [3688.5, 2518.7, 3118.0] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados

- `F02` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `J04` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `M03` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `S06` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 7 | 0 | 0 | 0 |
| qualidade_especialista | 7 | 0 | 0 | 0 |
| conversa_transversal | 6 | 0 | 0 | 1 |
| experiencia_voz | 3 | 0 | 4 | 0 |
| performance_tempo | 3 | 0 | 4 | 0 |
