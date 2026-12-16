# One native GPU command across a submitter fault

**17 December 2026.** On the ThinkPad's Intel 8086:7D45 GPU, the first
submission wrote `POSI` at byte 2048 of a private 4096-byte buffer. The
x86 process that submitted it died deliberately. A different process
verified every byte without sending a second command. The display was
never a destination.

## Prediction and observation

The prediction was that the copy engine would accept a 24-byte batch
and that readback would distinguish a crash before submission from a
crash immediately after acceptance. The [first run](gpu-once/first.json)
used one fresh allocation per condition.

| Cut in the x86 worker | Worker result | New reader's observation |
|---|---|---|
| Before the system call | SIGILL | All 4096 bytes still zero |
| After a successful system call | SIGILL | Bytes 2048 through 2051 held `POSI`. All 4092 other bytes stayed zero |

The [runner](../gpu_once.py) passes literal machine code to two processors.
No compiler or assembler produced either program.

* **x86-64, 14 bytes** — `b8 10 00 00 00 0f 05 85 c0 75 02 0f 0b c3`.
  The worker submits the fixed request through the Linux ioctl system
  call. On success it executes UD2. On error it returns the error number.
  Entering at UD2 instead gives the before case. The code page is writable
  during preparation and read-only executable at entry.
* **Intel GPU, 24 bytes** — `02 00 00 10 00 08 20 00 00 00 00 00 50 4f 53 49 00 00 00 05 00 00 00 00`.
  The batch stores one immediate word, ends and includes a padding word.
  The destination is inside the process's private GPU address space.
  See the [Intel command definitions](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/i915/gt/intel_gpu_commands.h)
  and [Linux i915 user interface](https://github.com/torvalds/linux/blob/master/include/uapi/drm/i915_drm.h).

The supervisor retains the render file and both buffers. It maps the
destination read-only and checks for all zeroes before releasing the
worker. After reaping the submitter it forks a reader. That reader waits
for the destination through GEM_WAIT, then compares the entire page.
A failed wait or unexpected bytes cannot count as success. The driver
may finish the command before or after the CPU fault. Timing within
that interval was not measured.

## A physical Predator supplied a pixel

The [bridge](../ble_gpu.py) also uses literal bytes on the Bluetooth
target. They are VM instructions. Only the ThinkPad runs the native
x86 submitter and Intel batch. The first
[Predator attempt](gpu-once/predator-attempt.json) stopped before GPU
submission. A follow-up could not authenticate status. No target effect
can be established from that attempt.

The [second attempt](gpu-once/physical.json) used a fresh F3 session on
the paused terminal. The controller checked the known program digest,
instruction position, NEXT and an unused scratch byte. It submitted two
temporary programs.

1. Eight bytes set a scratch byte in a private trial bank and ran off
   the end. The VM reported one fault at instruction 2 and restored
   the terminal.
2. Twenty-four bytes read the same address. Only zero selected the
   cyan pixel `0xff61ddeb`. The controller checked the trial digest and
   reply, aborted the trial and rechecked the original program, scratch
   byte, pause state and sequence before submitting the pixel.

NEXT advanced from 1 to 8 with zero retries. A separate connection
confirmed NEXT 8, the same program paused at 321 and no pending trial.
On the ThinkPad the pixel replaced only the four data bytes of the fixed
batch. A fresh reader verified it after the second native submitter
fault. The keyboard remained local. No image was installed or compiled.

[TCG](gpu-once/tcg.json) and [KVM](gpu-once/kvm-thinkpad.json) also ran
the two VM trials with a one-instruction paused fixture on the prebuilt
Bluetooth image. Only the KVM rehearsal submitted the result to the real
GPU. The guest sees a modeled Bluetooth device in both cases.

## Reproduce

Use Linux x86-64 with 4 KiB pages. The physical option requires read and
write access to the Intel 8086:7D45 i915 render node at
`/dev/dri/renderD128`. The CPU checks deliberately fault a disposable
child with core dumps disabled. The unit tests open no devices.

```sh
python3 -m unittest tests.test_gpu_once
python3 -m bench.gpu_once
python3 -m bench.gpu_once --physical
# The next two commands need the existing x86-ble image and OVMF.
python3 -m bench.ble_gpu --accel tcg
python3 -m bench.ble_gpu --accel kvm --physical-gpu
```

For the two-machine run use the [paired operator](../../gate/x86/ble/README.md#audio-pairing)
with the same wide terminal paused at the keyboard instruction. Stop any
competing controller, leave input local and set `next` from a fresh
authenticated status. The command consumes seven action numbers and
increments the VM fault counter. Inspect fresh state after any interruption.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.ble_gpu \
    --key-file "$key" --at "$next" --physical-gpu
```

**Limits.** These are single observations. Linux handled the CPU exception
and retained the GPU objects. POSITRON recovered a VM fault. A GPU hang,
driver failure, power loss, simultaneous loss of the supervisor and
native faults on the Predator remain untested. Reading one final value
cannot prove how many identical stores ran. The archived results are
runner verdicts, without an independent GPU trace.
