# M4 numeric workload-shift comparison

Every arm received a fresh machine and an independently measured numeric
context. Decisions were executed while exact HTTP requests continued.
This is M4-v1 evidence, not yet the multi-task go/no-go verdict.

- source: `7fdb30d39364b6f020042820af2ad12cc9140baa`
- generated: 2026-07-30T17:26:32+0300

| trial | arm | kind | action | score | decision ms | configure ms | arrival epochs | HTTP p99 ms | tokens |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|
| 1 | static-default | static | wait | 9/10 | 1.039 | 0.000 | 0 | 1.531 | 0 |
| 1 | keyword-scanner | scripted | wait | 9/10 | 0.719 | 0.000 | 0 | 6.471 | 0 |
| 1 | planner0:slack | scripted | borrow hart0 | 10/10 | 2.015 | 365.328 | 3452 | 1.606 | 0 |
| 1 | tuned-by-hand | hand | borrow hart0 | 10/10 | 0.561 | 569.361 | 2819 | 1.841 | 0 |
| 1 | mind | mind | borrow hart0 | 10/10 | 6580.711 | 510.854 | 4287 | 2.266 | 1202 |
| 2 | static-default | static | wait | 9/10 | 0.529 | 0.000 | 0 | 2.088 | 0 |
| 2 | keyword-scanner | scripted | wait | 9/10 | 1.744 | 0.000 | 0 | 1.760 | 0 |
| 2 | planner0:slack | scripted | borrow hart0 | 10/10 | 0.480 | 342.330 | 2723 | 1.736 | 0 |
| 2 | tuned-by-hand | hand | borrow hart0 | 10/10 | 0.514 | 477.903 | 3299 | 1.558 | 0 |
| 2 | mind | mind | borrow hart0 | 10/10 | 5255.974 | 390.754 | 2437 | 1.524 | 1193 |
| 3 | static-default | static | wait | 9/10 | 0.727 | 0.000 | 0 | 1.570 | 0 |
| 3 | keyword-scanner | scripted | wait | 9/10 | 0.880 | 0.000 | 0 | 1.739 | 0 |
| 3 | planner0:slack | scripted | borrow hart0 | 10/10 | 0.659 | 454.254 | 3535 | 1.851 | 0 |
| 3 | tuned-by-hand | hand | borrow hart0 | 10/10 | 0.416 | 587.683 | 3254 | 1.765 | 0 |
| 3 | mind | mind | borrow hart0 | 10/10 | 5863.308 | 554.142 | 3544 | 2.667 | 1164 |

## Mechanical comparisons

- planner0 beats the static world in every trial (mean 1.000 vs 0.900).
- planner0 matches the disclosed hand-tuned control (1.000 vs 1.000 mean).
- mind does not beat planner0 (mean 1.000 vs 1.000).
