# Relatório de evals — `run_20261203_170156_fumaca`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.0.0, sem juiz-modelo.
- Versões: {'agent_version': '1.0.0', 'prompt_version': 'p-6b5991176e', 'kb_version': 'kb-904fe020da'}
- Cenários: 2 · multiturno: 2 · pelo caminho de áudio: 0
- Resultado global: {'aprovado': 2} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J02 Fatura de dezembro do Platinum e pagamento mínimo | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ✅ | ✅ aprovado |  |
| J04 Bloqueio por roubo do cliente com um cartão | jornada | texto | 2 | ✅ | ✅ | ✅ | ◌ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Indicadores não observados

- `J02` (texto): inteligibilidade_e_completude, primeira_resposta_util
- `J04` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 2 | 0 | 0 | 0 |
| qualidade_especialista | 2 | 0 | 0 | 0 |
| conversa_transversal | 2 | 0 | 0 | 0 |
| experiencia_voz | 0 | 0 | 2 | 0 |
| performance_tempo | 2 | 0 | 0 | 0 |
