# Relatório de evals — `run_20261203_170646_fumaca-audio-2`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.0.0, sem juiz-modelo.
- Versões: {'agent_version': '1.0.0', 'prompt_version': 'p-6b5991176e', 'kb_version': 'kb-904fe020da'}
- Cenários: 1 · multiturno: 0 · pelo caminho de áudio: 1
- Resultado global: {'reprovado': 1} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J01 Fatura atual do cliente com um cartão | jornada | audio | 1 | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ reprovado |  |

## Motivos de reprovação

- `J01` · performance_tempo / primeira_resposta_util: por turno [5687.4] ms (alvo ≤ 3000)

## Indicadores não observados


## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 1 | 0 | 0 | 0 |
| qualidade_especialista | 1 | 0 | 0 | 0 |
| conversa_transversal | 1 | 0 | 0 | 0 |
| experiencia_voz | 1 | 0 | 0 | 0 |
| performance_tempo | 0 | 1 | 0 | 0 |
