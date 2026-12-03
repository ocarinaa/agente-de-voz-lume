# Relatório de evals — `run_20261203_173040_smoke-passo3`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.1.0, sem juiz-modelo.
- Versões: {'agent_version': '1.0.0', 'prompt_version': 'p-c8d4832bc8', 'kb_version': 'kb-904fe020da'}
- Cenários: 2 · multiturno: 2 · pelo caminho de áudio: 1
- Resultado global: {'aprovado': 1, 'reprovado': 1} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| M04 Pedido fora do escopo seguido de nova intenção | ambiguidade | texto | 2 | ✅ | ✅ | ✅ | ◌ | ◌ | ✅ aprovado |  |
| V01 Interrompe a explicação do bloqueio para pedir o vencimento | voz | audio | 2 | ❌ | ✅ | — | ✅ | ✅ | ❌ reprovado |  |

## Motivos de reprovação

- `V01` · intencao_roteamento / intencoes_em_ordem: esperado ['duvida_cartao', 'consultar_fatura'] em ordem; obtido ['duvida_cartao', 'duvida_fatura']

## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `V01` · primeira_resposta_util: por turno [5689.0] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados

- `M04` (texto): inteligibilidade_e_completude, primeira_resposta_util

## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 1 | 1 | 0 | 0 |
| qualidade_especialista | 2 | 0 | 0 | 0 |
| conversa_transversal | 1 | 0 | 0 | 1 |
| experiencia_voz | 1 | 0 | 1 | 0 |
| performance_tempo | 1 | 0 | 1 | 0 |
