# Relatório de evals — `run_20261203_223520_dispositivos-orbe`

- Modelos: roteador `qwen-3.8-27b`, especialista `qwen-3.8-27b` (effort low); avaliadores determinísticos v1.3.1, sem juiz-modelo.
- Versões: {'agent_version': '1.2.3', 'prompt_version': 'p-58d8e264cd', 'kb_version': 'kb-904fe020da'}
- Cenários: 5 · multiturno: 3 · pelo caminho de áudio: 5
- Resultado global: {'aprovado': 5} · falhas críticas: 0

Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.

| Cenário | Categoria | Caminho | Turnos | intencao_roteamento | qualidade_especialista | conversa_transversal | experiencia_voz | performance_tempo | Global | Críticas |
|---|---|---|---|---|---|---|---|---|---|---|
| J01 Fatura atual do cliente com um cartão | jornada | audio | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| V01 Interrompe a explicação do bloqueio para pedir o vencimento | voz | audio | 2 | ✅ | ✅ | — | ✅ | ✅ | ✅ aprovado |  |
| V02 Pausa no meio da frase ("a fatura do... cartão Platinum") | voz | audio | 1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| V03 Áudio pouco claro e depois o pedido de novo | voz | audio | 2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |
| V04 "Sim" dito por cima, antes de a pergunta de confirmação ser ouvida | voz | audio | 3 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ aprovado |  |

## Motivos de reprovação


## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)

- `J01` · primeira_resposta_util: por turno [3999.5] ms (alvo experimental ≤ 3000 ms; investigar)
- `V01` · primeira_resposta_util: por turno [3281.4, 3120.4] ms (alvo experimental ≤ 3000 ms; investigar)
- `V02` · primeira_resposta_util: por turno [3291.0] ms (alvo experimental ≤ 3000 ms; investigar)
- `V03` · primeira_resposta_util: por turno [1742.3, 3290.5] ms (alvo experimental ≤ 3000 ms; investigar)
- `V04` · primeira_resposta_util: por turno [3061.1, 2490.2, 3211.0] ms (alvo experimental ≤ 3000 ms; investigar)

## Indicadores não observados


## Cobertura por dimensão

| Dimensão | aprovado | reprovado | não observado | não aplicável |
|---|---|---|---|---|
| intencao_roteamento | 5 | 0 | 0 | 0 |
| qualidade_especialista | 5 | 0 | 0 | 0 |
| conversa_transversal | 4 | 0 | 0 | 1 |
| experiencia_voz | 5 | 0 | 0 | 0 |
| performance_tempo | 5 | 0 | 0 | 0 |
