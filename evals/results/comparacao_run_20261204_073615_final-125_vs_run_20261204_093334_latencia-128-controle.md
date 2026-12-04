# Antes/depois: `run_20261204_073615_final-125` → `run_20261204_093334_latencia-128-controle`

- `run_20261204_073615_final-125`: label=final-125, agente=1.2.5, prompt=p-2934cb133d, kb=kb-904fe020da, avaliador=1.3.1 · {'aprovado': 3} · falhas críticas: 0
- `run_20261204_093334_latencia-128-controle`: label=latencia-128-controle, agente=1.2.8, prompt=p-721f73387b, kb=kb-904fe020da, avaliador=1.3.4 · {'aprovado': 3} · falhas críticas: 0
- ⚠ avaliadores diferentes: reavalie a execução antiga com `lume eval-regrade` antes de comparar

| Cenário | Global antes | Global depois | Dimensões que mudaram |
|---|---|---|---|
| J01 | aprovado | aprovado | = |
| J03 | aprovado | aprovado | = |
| V01 | aprovado | aprovado | = |

## Primeira resposta útil (ms, relógio do navegador; p95 por posição)

| Cenário | antes p50 | antes p95 | n | depois p50 | depois p95 | n |
|---|---|---|---|---|---|---|
| J01 | 3309 | 3309 | 1 | 4100 | 4100 | 1 |
| J03 | 2990 | 3058 | 2 | 3588 | 3998 | 2 |
| V01 | 2940 | 3450 | 2 | 3631 | 3930 | 2 |
| **todos** | 3058 | 3450 | 5 | 3930 | 4100 | 5 |
