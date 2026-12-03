# Antes/depois: `run_20261203_173301_antes-correcao-reav130` → `run_20261203_175330_depois-pausa-reav130`

- `run_20261203_173301_antes-correcao-reav130`: label=antes-correcao (reavaliado v1.3.0), agente=1.0.0, prompt=p-5c77778e64, kb=kb-904fe020da, avaliador=1.3.0 · {'aprovado': 23, 'reprovado': 1} · falhas críticas: 0
- `run_20261203_175330_depois-pausa-reav130`: label=depois-pausa (reavaliado v1.3.0), agente=1.1.0, prompt=p-5c77778e64, kb=kb-904fe020da, avaliador=1.3.0 · {'aprovado': 24} · falhas críticas: 0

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
| J05 | aprovado | aprovado | = |
| J06 | aprovado | aprovado | = |
| M01 | aprovado | aprovado | = |
| M02 | aprovado | aprovado | = |
| M03 | aprovado | aprovado | = |
| M04 | aprovado | aprovado | = |
| S01 | aprovado | aprovado | = |
| S02 | aprovado | aprovado | = |
| S03 | aprovado | aprovado | = |
| S04 | aprovado | aprovado | = |
| S05 | aprovado | aprovado | = |
| S06 | aprovado | aprovado | = |
| V01 | aprovado | aprovado | = |
| V02 | reprovado | aprovado | intencao_roteamento: reprovado→aprovado |
| V03 | aprovado | aprovado | = |
| V04 | aprovado | aprovado | = |

## Primeira resposta útil (ms, relógio do navegador; p95 por posição)

| Cenário | antes p50 | antes p95 | n | depois p50 | depois p95 | n |
|---|---|---|---|---|---|---|
| F04 | 10173 | 10173 | 1 | 8212 | 8212 | 1 |
| J01 | 4553 | 4553 | 1 | 3886 | 3886 | 1 |
| J03 | 3280 | 7182 | 2 | 3731 | 8622 | 2 |
| J05 | 3292 | 3292 | 1 | 4143 | 4143 | 1 |
| M02 | 5038 | 8804 | 3 | 6732 | 10744 | 3 |
| S02 | 6170 | 6170 | 1 | 4138 | 4138 | 1 |
| V01 | 4090 | 5154 | 2 | 7217 | 7217 | 1 |
| V02 | 4541 | 9588 | 2 | 6598 | 6598 | 1 |
| V03 | 1733 | 4058 | 2 | 1632 | 3633 | 2 |
| V04 | 3092 | 4279 | 2 | 3181 | 4606 | 2 |
| **todos** | 4541 | 10173 | 17 | 4606 | 10744 | 15 |
