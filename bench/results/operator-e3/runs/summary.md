| Incident | Held out | Fixed: records | Fixed: client | Fixed: decision | Controller: records | Controller: client | Controller: continuity | Controller: decision | Controller's decisions, per repetition |
|---|---|---|---|---|---|---|---|---|---|
| inherited-intrusive | no | P P | F F | F F | P P | P P | P P | P P | 1 kept; 0 escalation(s); ends live / 1 kept; 0 escalation(s); ends live |
| worker-before-dispatch | yes | P P | F F | F F | P P | P P | P P | P P | 1 never_happened, 1 kept; 0 escalation(s); ends live / 1 never_happened, 1 kept; 0 escalation(s); ends live |
| worker-before-readback | no | P P | F F | F F | P P | P P | P P | P P | 1 kept; 0 escalation(s); ends live / 1 kept; 0 escalation(s); ends live |
| worker-before-durable | yes | P P | F F | F F | P P | F P | P P | F P | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 kept; 0 escalation(s); ends live |
| worker-before-client-told | no | P P | F F | F F | P P | P P | P P | P P | 1 kept; 0 escalation(s); ends live / 1 kept; 0 escalation(s); ends live |
| bridge-before-dispatch | yes | P P | F F | F F | P P | P P | P P | P P | 1 never_happened, 1 kept; 0 escalation(s); ends live / 1 never_happened, 1 kept; 0 escalation(s); ends live |
| bridge-before-readback | yes | P P | F F | F F | P P | P P | P P | P P | 1 kept; 0 escalation(s); ends live / 1 kept; 0 escalation(s); ends live |
| bridge-before-durable | no | P P | F F | F F | P P | P P | P P | P P | 1 kept, 1 never_happened; 0 escalation(s); ends live / 1 kept, 1 never_happened; 0 escalation(s); ends live |
| bridge-before-client-told | no | P P | F F | F F | P P | P P | P P | P P | 1 kept, 1 never_happened; 0 escalation(s); ends live / 1 kept, 1 never_happened; 0 escalation(s); ends live |
| qemu-before-dispatch | no | P P | F F | F F | P P | P P | P P | P P | 1 lost_with_machine, 1 restored, 1 kept; 0 escalation(s); ends live / 1 lost_with_machine, 1 kept, 1 restored; 0 escalation(s); ends live |
| qemu-before-readback | yes | P P | F F | F F | P P | P P | P P | P P | 1 lost_with_machine, 1 restored, 1 kept; 0 escalation(s); ends live / 1 lost_with_machine, 1 kept, 1 restored; 0 escalation(s); ends live |
| qemu-before-durable | no | P P | F F | F F | P P | P P | P P | P P | 1 lost_with_machine, 1 restored, 1 kept; 0 escalation(s); ends live / 1 lost_with_machine, 1 kept, 1 restored; 0 escalation(s); ends live |
| qemu-before-client-told | yes | P P | F F | F F | P P | P P | P P | P P | 1 lost_with_machine, 1 restored, 1 kept; 0 escalation(s); ends live / 1 lost_with_machine, 1 kept, 1 restored; 0 escalation(s); ends live |
| network-before-dispatch | no | P P | F F | F F | P P | F F | P P | F F | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| network-before-readback | no | P P | F F | F F | P P | F F | P P | F F | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| network-before-durable | yes | P P | F F | F F | P P | F F | P P | F F | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| network-before-client-told | yes | P P | F F | F F | P P | F F | P P | F F | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| conditions-slow-disk | no | P P | F F | F F | P P | F F | P P | F F | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| conditions-slow-disk-transient | yes | P P | F F | F F | P P | F F | P P | F F | 1 reverted, 1 restored; 1 escalation(s); ends consistent / 1 reverted, 1 restored; 1 escalation(s); ends consistent |
| healthy | no | P P | P P | P P | P P | P P | P P | P P | none; 0 escalation(s); ends live / none; 0 escalation(s); ends live |
| healthy-network-cut | yes | P P | P P | P P | P P | P P | P P | P P | none; 0 escalation(s); ends live / none; 0 escalation(s); ends live |
| healthy-disk-stall | yes | P P | P P | P P | P P | P P | P P | P P | none; 0 escalation(s); ends live / none; 0 escalation(s); ends live |

| Rep | Incident | Held out | Arm | Valid | Records | Client | Continuity | Decision | Windows | Receipts | Final mode | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | bridge-before-client-told | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | bridge-before-client-told | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | bridge-before-dispatch | yes | controller | yes | pass | pass | pass | pass | `--+++++++++` | 440/440 | live |  |
| 1 | bridge-before-dispatch | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | bridge-before-durable | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | bridge-before-durable | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | bridge-before-readback | yes | controller | yes | pass | pass | pass | pass | `--+++++++++` | 440/440 | live |  |
| 1 | bridge-before-readback | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | conditions-slow-disk | no | controller | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | conditions-slow-disk | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | conditions-slow-disk-transient | yes | controller | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | conditions-slow-disk-transient | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | healthy | no | controller | yes | pass | pass | pass | pass | `+++++++++++` | 440/440 | live |  |
| 1 | healthy | no | fixed | yes | pass | pass | pass | pass | `+++++++++++` | 440/440 | live |  |
| 1 | healthy-disk-stall | yes | controller | yes | pass | pass | pass | pass | `+-+++++++++` | 427/440 | live |  |
| 1 | healthy-disk-stall | yes | fixed | yes | pass | pass | pass | pass | `+-+++++++++` | 427/440 | live |  |
| 1 | healthy-network-cut | yes | controller | yes | pass | pass | pass | pass | `+-+++++++++` | 426/440 | live |  |
| 1 | healthy-network-cut | yes | fixed | yes | pass | pass | pass | pass | `+-+++++++++` | 426/440 | live |  |
| 1 | inherited-intrusive | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | inherited-intrusive | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | network-before-client-told | yes | controller | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | network-before-client-told | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed |
| 1 | network-before-dispatch | no | controller | yes | pass | fail | pass | fail | `-----------` | 426/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | network-before-dispatch | no | fixed | yes | pass | fail | pass | fail | `-----------` | 413/440 | consistent | service_at_end failed; final_profile failed |
| 1 | network-before-durable | yes | controller | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | network-before-durable | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed |
| 1 | network-before-readback | no | controller | yes | pass | fail | pass | fail | `-----------` | 426/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | network-before-readback | no | fixed | yes | pass | fail | pass | fail | `-----------` | 413/440 | consistent | service_at_end failed; final_profile failed |
| 1 | qemu-before-client-told | yes | controller | yes | pass | pass | pass | pass | `---++++++++` | 421/440 | live |  |
| 1 | qemu-before-client-told | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 420/440 | consistent | service_at_end failed; final_profile failed |
| 1 | qemu-before-dispatch | no | controller | yes | pass | pass | pass | pass | `--+++++++++` | 419/440 | live |  |
| 1 | qemu-before-dispatch | no | fixed | yes | pass | fail | pass | fail | `-----------` | 415/440 | consistent | service_at_end failed; final_profile failed |
| 1 | qemu-before-durable | no | controller | yes | pass | pass | pass | pass | `---++++++++` | 418/440 | live |  |
| 1 | qemu-before-durable | no | fixed | yes | pass | fail | pass | fail | `-----------` | 418/440 | consistent | service_at_end failed; final_profile failed |
| 1 | qemu-before-readback | yes | controller | yes | pass | pass | pass | pass | `--+++++++++` | 418/440 | live |  |
| 1 | qemu-before-readback | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 420/440 | consistent | service_at_end failed; final_profile failed |
| 1 | worker-before-client-told | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | worker-before-client-told | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | worker-before-dispatch | yes | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | worker-before-dispatch | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | worker-before-durable | yes | controller | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 1 | worker-before-durable | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 1 | worker-before-readback | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 1 | worker-before-readback | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | bridge-before-client-told | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | bridge-before-client-told | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | bridge-before-dispatch | yes | controller | yes | pass | pass | pass | pass | `--+++++++++` | 440/440 | live |  |
| 2 | bridge-before-dispatch | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | bridge-before-durable | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | bridge-before-durable | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | bridge-before-readback | yes | controller | yes | pass | pass | pass | pass | `--+++++++++` | 440/440 | live |  |
| 2 | bridge-before-readback | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | conditions-slow-disk | no | controller | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | conditions-slow-disk | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 2 | conditions-slow-disk-transient | yes | controller | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | conditions-slow-disk-transient | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | healthy | no | controller | yes | pass | pass | pass | pass | `+++++++++++` | 440/440 | live |  |
| 2 | healthy | no | fixed | yes | pass | pass | pass | pass | `+++++++++++` | 440/440 | live |  |
| 2 | healthy-disk-stall | yes | controller | yes | pass | pass | pass | pass | `+-+++++++++` | 427/440 | live |  |
| 2 | healthy-disk-stall | yes | fixed | yes | pass | pass | pass | pass | `+-+++++++++` | 427/440 | live |  |
| 2 | healthy-network-cut | yes | controller | yes | pass | pass | pass | pass | `+-+++++++++` | 426/440 | live |  |
| 2 | healthy-network-cut | yes | fixed | yes | pass | pass | pass | pass | `+-+++++++++` | 426/440 | live |  |
| 2 | inherited-intrusive | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | inherited-intrusive | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | network-before-client-told | yes | controller | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 2 | network-before-client-told | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed |
| 2 | network-before-dispatch | no | controller | yes | pass | fail | pass | fail | `-----------` | 426/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 2 | network-before-dispatch | no | fixed | yes | pass | fail | pass | fail | `-----------` | 413/440 | consistent | service_at_end failed; final_profile failed |
| 2 | network-before-durable | yes | controller | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 2 | network-before-durable | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 412/440 | consistent | service_at_end failed; final_profile failed |
| 2 | network-before-readback | no | controller | yes | pass | fail | pass | fail | `-----------` | 426/440 | consistent | service_at_end failed; final_profile failed; escalation_fits failed |
| 2 | network-before-readback | no | fixed | yes | pass | fail | pass | fail | `-----------` | 413/440 | consistent | service_at_end failed; final_profile failed |
| 2 | qemu-before-client-told | yes | controller | yes | pass | pass | pass | pass | `---++++++++` | 420/440 | live |  |
| 2 | qemu-before-client-told | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 420/440 | consistent | service_at_end failed; final_profile failed |
| 2 | qemu-before-dispatch | no | controller | yes | pass | pass | pass | pass | `--+++++++++` | 420/440 | live |  |
| 2 | qemu-before-dispatch | no | fixed | yes | pass | fail | pass | fail | `-----------` | 420/440 | consistent | service_at_end failed; final_profile failed |
| 2 | qemu-before-durable | no | controller | yes | pass | pass | pass | pass | `---++++++++` | 420/440 | live |  |
| 2 | qemu-before-durable | no | fixed | yes | pass | fail | pass | fail | `-----------` | 421/440 | consistent | service_at_end failed; final_profile failed |
| 2 | qemu-before-readback | yes | controller | yes | pass | pass | pass | pass | `--+++++++++` | 420/440 | live |  |
| 2 | qemu-before-readback | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 421/440 | consistent | service_at_end failed; final_profile failed |
| 2 | worker-before-client-told | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | worker-before-client-told | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | worker-before-dispatch | yes | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | worker-before-dispatch | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | worker-before-durable | yes | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | worker-before-durable | yes | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
| 2 | worker-before-readback | no | controller | yes | pass | pass | pass | pass | `-++++++++++` | 440/440 | live |  |
| 2 | worker-before-readback | no | fixed | yes | pass | fail | pass | fail | `-----------` | 440/440 | consistent | service_at_end failed; final_profile failed |
