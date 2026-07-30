# M3 progress — first useful PMP-confined job

This is not the M3 exit report. Society still requires three concurrent
workloads and an autonomous repair after injected failure.

What is now measured:

- `workloads/checksum` ran on hart 1 in S-mode and produced the host-recomputed
  FNV-1a digest `0xcf7ddbfb9b262325` over 4,096 bytes.
- Hart 1's accepted PMP layout was read back as one 64 KiB
  deny/allow/deny cell at `[0x80400000, 0x80410000)`.
- `satp` was zero: this boundary paid for no page table.
- The job owned one hart and one RAM cell, with no device, queue, vector,
  channel, or DMA authority.
- The assurance ledger distinguishes tested checksum correctness from
  hardware-isolated CPU confinement, and names the latter's assumptions and
  residual DMA/availability risks.
- The computed and declared inventories agree exactly:
  `{checksum-worker, isolation:pmp-cell}`.

Every check in `bench/results/m3-checksum/verdict.json` passed. The complete
machine history is `bench/results/m3-checksum/transcript.jsonl`; the operator's
account is `notes/m3-checksum/ledger.json`. The transcript header pins the run
to commit `0217de1`.

The separate live probe suite also demonstrates an allowed in-cell store,
refusal to start outside the cell, and a store at the first byte beyond the
cell freezing with cause, address, and PC preserved. This is tested mechanism,
not a proof of the RISC-V implementation, and PMP still does not constrain DMA.
