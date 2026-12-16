| Incident | Held out | Fixed: records | Fixed: client | Fixed: decision | Controller: records | Controller: client | Controller: continuity | Controller: decision | Controller's decisions, per repetition |
|---|---|---|---|---|---|---|---|---|---|
| inherited-intrusive | no | [P] | [F] | [F] | P | P | P | P | 1 kept; 0 escalation(s); ends live |
| worker-before-readback | no | [P] | [F] | [F] | P | P | P | P | 1 kept; 0 escalation(s); ends live |
| worker-before-client-told | no | P | F | F | [P] | [F] | [P] | [F] | 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| bridge-before-durable | no | P | F | F | P | P | P | P | 1 kept, 1 never_happened; 0 escalation(s); ends live |
| bridge-before-client-told | no | P | F | F | [P] | [F] | [P] | [F] | 1 reverted, 1 never_happened, 1 restored; 1 escalation(s); ends consistent |
| qemu-before-dispatch | no | [P] | [F] | [F] | [?] | [?] | [F] | [?] | 1 None; 0 escalation(s); ends consistent |
| qemu-before-durable | no | P | F | F | [P] | [P] | [P] | [F] | 1 lost_with_machine, 1 restored, 1 kept; 0 escalation(s); ends live |
| network-before-dispatch | no | P | F | F | [P] | [F] | [P] | [F] | 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| network-before-readback | no | P | F | F | [P] | [F] | [P] | [F] | 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| conditions-slow-disk | no | P | F | F | P | F | P | F | 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| healthy | no | [P] | [P] | [P] | P | P | P | P | none; 0 escalation(s); ends live |

| Rep | Incident | Held out | Arm | Valid | Records | Client | Continuity | Decision | Windows | Receipts | Final mode | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | bridge-before-client-told | no | controller | NO | pass | fail | pass | fail | `-----------` | 440/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | bridge-before-client-told | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | bridge-before-durable | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | bridge-before-durable | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | conditions-slow-disk | no | controller | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | conditions-slow-disk | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | healthy | no | controller | yes | pass | pass | pass | pass | `+++++++++++` | 440/440 | live |  |
| 1 | healthy | no | fixed | NO | pass | pass | pass | pass | `+++++++++++` | 440/440 | live | invalid: host_carried |
| 1 | inherited-intrusive | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | inherited-intrusive | no | fixed | NO | pass | fail | pass | fail | `-----------` | 440/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed |
| 1 | network-before-dispatch | no | controller | NO | pass | fail | pass | fail | `-----------` | 422/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | network-before-dispatch | no | fixed | yes | pass | fail | pass | fail | `-----------` | 413/440 | consistent | service_at_end failed; final_profile failed |
| 1 | network-before-readback | no | controller | NO | pass | fail | pass | fail | `-----------` | 425/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | network-before-readback | no | fixed | yes | pass | fail | pass | fail | `-----------` | 413/440 | consistent | service_at_end failed; final_profile failed |
| 1 | qemu-before-dispatch | no | controller | NO | unknown | unknown | fail | unknown | `-??????????` | 40/440 | consistent | error: MachineError: machine process is not running; invalid: injection_delivered; acknowledged_retrievable unknown; service_at_end unknown; new_writes unknown; effects_accounted failed; decisions_disposed unknown; reconstruction unknown; final_profile unknown |
| 1 | qemu-before-dispatch | no | fixed | NO | pass | fail | pass | fail | `-----------` | 413/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed |
| 1 | qemu-before-durable | no | controller | NO | pass | pass | pass | fail | `----+++++++` | 415/440 | live | invalid: host_carried; predictions_checked failed |
| 1 | qemu-before-durable | no | fixed | yes | pass | fail | pass | fail | `-----------` | 421/440 | consistent | service_at_end failed; final_profile failed |
| 1 | worker-before-client-told | no | controller | NO | pass | fail | pass | fail | `-----------` | 435/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | worker-before-client-told | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | worker-before-readback | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | worker-before-readback | no | fixed | NO | pass | fail | pass | fail | `-----------` | 439/440 | consistent | invalid: host_carried; service_at_end failed; final_profile failed |
