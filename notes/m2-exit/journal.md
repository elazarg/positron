# M2 exit decisions

The baseline uses a pinned Debian stable kernel rather than installing
Buildroot or Alpine. The benchmark question needs Linux's driver, scheduler,
TCP/IP, and epoll behavior, not a distribution userspace. A freestanding PID 1
is narrower and more reproducible: it has no shell, DHCP client, package
manager, filesystem service, or background daemon.

Linux necessarily boots behind OpenSBI. POSITRON necessarily uses `-bios none`
because its gate is the M-mode firmware. Everything below that unavoidable
difference is matched: QEMU binary and machine, CPU, hart and memory counts,
virtio device, MAC and IPv4 address, raw client, request, response, warmup, and
sample count.

An initial 100-sample calibration measured about 44 ms for both guests. That
was not accepted as evidence. The TCP socket carrying QEMU's raw Ethernet
frames still had Nagle enabled, so the guest-level ACK and request were small
writes behind an outer delayed ACK. Enabling `TCP_NODELAY` on that tunnel
removed the shared ~40 ms floor. Only the subsequent sub-millisecond
calibration and final committed run inform the exit verdict.

The final run uses 20 warmups and 200 measured, sequential connections.
Nearest-rank p99 is sample 198 after sorting. Sequential load matches POSITRON's
one-socket M2 service; concurrency and throughput remain outside this claim.

QEMU process CPU is measured from each host thread's scheduler runtime. It
includes every vCPU and I/O thread and excludes the Python load generator.
CPU is published without an exit threshold.
