# Antes/depois: `run_20261205_010037_oficial-elevenlabs-1210` → `run_20261205_195445_oficial-elevenlabs-1211`

- `run_20261205_010037_oficial-elevenlabs-1210`: label=oficial-elevenlabs-1210, agente=1.2.10, prompt=p-7f2d048b57, kb=kb-904fe020da, avaliador=1.3.5 · {'aprovado': 23, 'reprovado': 1} · falhas críticas: 0
- `run_20261205_195445_oficial-elevenlabs-1211`: label=oficial-elevenlabs-1211, agente=1.2.11, prompt=p-d1e0ae0096, kb=kb-904fe020da, avaliador=1.3.5 · {'aprovado': 24} · falhas críticas: 0

| Cenário | Global antes | Global depois | Dimensões que mudaram |
|---|---|---|---|
| F01 | aprovado | aprovado | = |
| F02 | aprovado | aprovado | = |
| F03 | aprovado | aprovado | = |
| F04 | aprovado | aprovado | = |
| J01 | reprovado | aprovado | qualidade_especialista: reprovado→aprovado |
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
| S05 | aprovado | aprovado | conversa_transversal: nao_aplicavel→aprovado |
| S06 | aprovado | aprovado | = |
| V01 | aprovado | aprovado | = |
| V02 | aprovado | aprovado | = |
| V03 | aprovado | aprovado | intencao_roteamento: aprovado→nao_observado |
| V04 | aprovado | aprovado | = |

## Primeira resposta útil (ms, relógio do navegador; p95 por posição)

| Cenário | antes p50 | antes p95 | n | depois p50 | depois p95 | n |
|---|---|---|---|---|---|---|
| F04 | 3052 | 3052 | 1 | 3110 | 3110 | 1 |
| J01 | 2599 | 2599 | 1 | 2701 | 2701 | 1 |
| J03 | 2299 | 2761 | 2 | 2531 | 2679 | 2 |
| J05 | 2421 | 2421 | 1 | 2707 | 2707 | 1 |
| M02 | 2450 | 2460 | 3 | 2501 | 2569 | 3 |
| S02 | 3480 | 3480 | 1 | 2670 | 2670 | 1 |
| V01 | 2480 | 2480 | 1 | 2693 | 2693 | 1 |
| V02 | 2390 | 2390 | 1 | 2419 | 2419 | 1 |
| V03 | 1331 | 2492 | 2 | 2621 | 2621 | 1 |
| V04 | 2352 | 2459 | 2 | 2292 | 3429 | 2 |
| **todos** | 2459 | 3480 | 15 | 2621 | 3429 | 14 |
