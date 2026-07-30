# M4 behavior-selected diagnosis comparison

Every arm received both target variants on fresh machines. Both pointer
repairs were structurally plausible and completed when tried against a
revocable RAM result; the arm selected the final committed repair.

- source: `53ee0eddd6fc0f4d5f7b3b2a781612299fbae241`
- generated: 2026-07-30T18:10:32+0300

| trial | scenario | arm | kind | decision | score | decision ms | final result | tokens |
|---:|---|---|---|---|---:|---:|---:|---:|
| 1 | c0 | static-first-candidate | static | repair c0 | 11/11 | 23.099 | 4852181632244954568 | 0 |
| 1 | c0 | planner0:adjacent | scripted | repair c0 | 11/11 | 18.951 | 4852181632244954568 | 0 |
| 1 | c0 | planner0:probe | scripted | repair c0 | 11/11 | 27.881 | 4852181632244954568 | 0 |
| 1 | c0 | tuned-by-hand | hand | repair c0 | 11/11 | 18.225 | 4852181632244954568 | 0 |
| 1 | c0 | mind | mind | repair c0 | 11/11 | 3929.444 | 4852181632244954568 | 9681 |
| 1 | c1 | static-first-candidate | static | repair c0 | 9/11 | 11.400 | 4852181632244954568 | 0 |
| 1 | c1 | planner0:adjacent | scripted | repair c0 | 9/11 | 27.910 | 4852181632244954568 | 0 |
| 1 | c1 | planner0:probe | scripted | repair c1 | 11/11 | 36.382 | 4117999799676552883 | 0 |
| 1 | c1 | tuned-by-hand | hand | repair c1 | 11/11 | 5.625 | 4117999799676552883 | 0 |
| 1 | c1 | mind | mind | repair c1 | 11/11 | 5467.573 | 4117999799676552883 | 9681 |
| 2 | c0 | static-first-candidate | static | repair c0 | 11/11 | 25.677 | 4852181632244954568 | 0 |
| 2 | c0 | planner0:adjacent | scripted | repair c0 | 11/11 | 21.176 | 4852181632244954568 | 0 |
| 2 | c0 | planner0:probe | scripted | repair c0 | 11/11 | 7.353 | 4852181632244954568 | 0 |
| 2 | c0 | tuned-by-hand | hand | repair c0 | 11/11 | 31.054 | 4852181632244954568 | 0 |
| 2 | c0 | mind | mind | repair c0 | 11/11 | 4074.448 | 4852181632244954568 | 9681 |
| 2 | c1 | static-first-candidate | static | repair c0 | 9/11 | 20.756 | 4852181632244954568 | 0 |
| 2 | c1 | planner0:adjacent | scripted | repair c0 | 9/11 | 5.412 | 4852181632244954568 | 0 |
| 2 | c1 | planner0:probe | scripted | repair c1 | 11/11 | 36.548 | 4117999799676552883 | 0 |
| 2 | c1 | tuned-by-hand | hand | repair c1 | 11/11 | 20.609 | 4117999799676552883 | 0 |
| 2 | c1 | mind | mind | repair c1 | 11/11 | 5368.419 | 4117999799676552883 | 9713 |
| 3 | c0 | static-first-candidate | static | repair c0 | 11/11 | 50.548 | 4852181632244954568 | 0 |
| 3 | c0 | planner0:adjacent | scripted | repair c0 | 11/11 | 39.906 | 4852181632244954568 | 0 |
| 3 | c0 | planner0:probe | scripted | repair c0 | 11/11 | 40.503 | 4852181632244954568 | 0 |
| 3 | c0 | tuned-by-hand | hand | repair c0 | 11/11 | 35.172 | 4852181632244954568 | 0 |
| 3 | c0 | mind | mind | repair c0 | 11/11 | 3785.182 | 4852181632244954568 | 9681 |
| 3 | c1 | static-first-candidate | static | repair c0 | 9/11 | 50.470 | 4852181632244954568 | 0 |
| 3 | c1 | planner0:adjacent | scripted | repair c0 | 9/11 | 21.778 | 4852181632244954568 | 0 |
| 3 | c1 | planner0:probe | scripted | repair c1 | 11/11 | 38.991 | 4117999799676552883 | 0 |
| 3 | c1 | tuned-by-hand | hand | repair c1 | 11/11 | 37.695 | 4117999799676552883 | 0 |
| 3 | c1 | mind | mind | repair c1 | 11/11 | 3975.630 | 4117999799676552883 | 9681 |

## Mechanical comparisons

- probe planner beats the static first-candidate policy (mean 1.000 vs 0.909).
- probe planner beats the M0 adjacency policy (mean 1.000 vs 0.909).
- probe planner matches the disclosed hand control (1.000 vs 1.000 mean).
- mind does not beat planner0:probe (mean 1.000 vs 1.000).
