# ether-echo — Ethernet policy on a separate hart

`ether-echo` is the smallest consumer of `recipes/virtio-net/RING.md`. It reads
ordinary Ethernet frames from the driver's RX ring, swaps the source and
destination MAC addresses, and publishes them to the TX ring.

The separation is the result:

```text
NIC/IRQ → virtio-net driver → RX ring
                              ↓
                    ether-echo workload
                              ↓
NIC     ← virtio-net driver ← TX ring
```

The workload has no device address and cannot construct a virtio descriptor.
Parking its hart stops echo policy while the driver continues to receive and
buffer frames. Restarting or replacing it does not reset the NIC.

The operator fills `CONFIG` with the RX and TX ring bases, then runs
`_ether_echo_start` on an S-mode hart with a stack. `STATS` contains ready,
error, echoed frames, and malformed input frames.

This is a busy-polling M2 workload. It is intentionally not a scheduler, TCP
stack, or general service ABI. Its assurance level is **tested**: the two-hart
path is exercised against QEMU's real virtio-net device and is recoverable by
the gate, not isolated from the driver and not proved.
