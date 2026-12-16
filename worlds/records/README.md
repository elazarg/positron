# records

`records` is [`interactive`](../interactive/README.md) with a durable record
service where the shell was, and a disk.

```text
hart 0  gate             recovery, audit port, watchdog
hart 1  virtio-net       sole NIC owner and IRQ reflex
hart 2  terminal-stream  TCP state and bounded byte-stream reflex
hart 3  record-store     record service and sole owner of the block queue
```

The NIC driver, the TCP component and the two
[stream rings](../../recipes/terminal-stream/STREAM-RING.md) are the ones
`interactive` uses, unchanged. The
[record store](../../workloads/record-store/README.md) is handed the
virtio-mmio slot addresses from the device tree and finds the block device
itself. The operator gives it three more regions, named in
[`world.json`](world.json): two pages for its virtqueue, five pages of
buffers, and 64 KiB for its index.

Run it:

```sh
./positron build
./positron world records --disk run/records/disk.img --put a=100 --get a \
  --workdir run/records/first
./positron world records --disk run/records/disk.img --get a \
  --workdir run/records/second
```

The first command creates a blank store of 64 slots on the host, because the
guest never formats one. Each command is one boot: a new QEMU process with
fresh RAM, the same image. The records are stored and read by
[`bench/record_client.py`](../../bench/record_client.py) in its own process,
which holds the Ethernet cable and keeps a private log in the work directory.
After installing the world the launcher issues no verb until the client is
done; a thread keeps reading the port so that the gate's lease does not
expire.

For failures, see `./positron bench records` in the
[operator guide](../../bench/operator/README.md#record-service-under-failure).

`world.json` also declares `operator_profile_record`, 40 bytes at
`0x81738000` that no guest program reads. The launcher here does not touch
it. A supervisor that inspects the record application keeps its inspection
profile there, as it does in `interactive`; see
[E3](../../bench/operator/README.md#a-supervised-record-service-across-the-arms-e3).

## Trusted

All three S-mode components share flat physical memory, and each could
overwrite another. The block device writes wherever the driver's descriptors
point, and so does the NIC: PMP does not constrain device DMA. Both are
counted as trusted here. The gate reserves the timer, the port and the power
switch; the virtio-mmio slots are ordinary memory to S-mode code.

Assurance: **tested** in QEMU `virt`.
