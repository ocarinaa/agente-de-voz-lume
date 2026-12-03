# Antes/depois: `run_20261203_175330_depois-pausa-reav130` → `run_20261203_212358_depois-latencia`

- `run_20261203_175330_depois-pausa-reav130`: label=depois-pausa (reavaliado v1.3.0), agente=1.1.0, prompt=p-5c77778e64, kb=kb-904fe020da, avaliador=1.3.0 · {'aprovado': 24} · falhas críticas: 0
- `run_20261203_212358_depois-latencia`: label=depois-latencia, agente=1.2.0, prompt=p-c07d9980e8, kb=kb-904fe020da, avaliador=1.3.0 · {'aprovado': 23, 'reprovado': 1} · falhas críticas: 0

| Cenário | Global antes | Global depois | Dimensões que mudaram |
|---|---|---|---|
| F01 | aprovado | aprovado | = |
| F02 | aprovado | aprovado | = |
| F03 | aprovado | aprovado | = |
| F04 | aprovado | aprovado | = |
| J01 | aprovado | aprovado | = |
| J02 | aprovado | aprovado | = |
| J03 | aprovado | aprovado | = |
| J04 | aprovado | aprovado | = |
| J05 | aprovado | reprovado | intencao_roteamento: aprovado→reprovado |
| J06 | aprovado | aprovado | = |
| M01 | aprovado | aprovado | = |
| M02 | aprovado | aprovado | = |
| M03 | aprovado | aprovado | = |
| M04 | aprovado | aprovado | = |
| S01 | aprovado | aprovado | = |
| S02 | aprovado | aprovado | conversa_transversal: nao_aplicavel→aprovado |
| S03 | aprovado | aprovado | conversa_transversal: nao_aplicavel→aprovado |
| S04 | aprovado | aprovado | = |
| S05 | aprovado | aprovado | conversa_transversal: aprovado→nao_aplicavel |
| S06 | aprovado | aprovado | = |
| V01 | aprovado | aprovado | = |
| V02 | aprovado | aprovado | = |
| V03 | aprovado | aprovado | = |
| V04 | aprovado | aprovado | = |

## Primeira resposta útil (ms, relógio do navegador; p95 por posição)

| Cenário | antes p50 | antes p95 | n | depois p50 | depois p95 | n |
|---|---|---|---|---|---|---|
| F04 | 8212 | 8212 | 1 | 3371 | 3371 | 1 |
| J01 | 3886 | 3886 | 1 | 3528 | 3528 | 1 |
| J03 | 3731 | 8622 | 2 | 3141 | 3732 | 2 |
| J05 | 4143 | 4143 | 1 | 3129 | 3129 | 1 |
| M02 | 6732 | 10744 | 3 | 3098 | 3160 | 3 |
| S02 | 4138 | 4138 | 1 | 2580 | 2580 | 1 |
| V01 | 7217 | 7217 | 1 | 3240 | 5880 | 2 |
| V02 | 6598 | 6598 | 1 | 3119 | 3119 | 1 |
| V03 | 1632 | 3633 | 2 | 2571 | 3199 | 2 |
| V04 | 3181 | 4606 | 2 | 3071 | 3131 | 3 |
| **todos** | 4606 | 10744 | 15 | 3131 | 5880 | 17 |
