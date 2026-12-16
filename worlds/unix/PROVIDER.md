# RV64 provider ABI 1

The [Unix controller](README.md#writing-behavior-after-login) accepts a
comma-separated set of up to 32 distinct keys. Each is a decimal syscall
number below 2^64 − 1 or the word `place`. A single program can handle
both. Unclaimed keys proceed to the next layer. The in-memory catalog
holds up to 64 entries including the initial and trusted providers.

Supply a static, little-endian RV64 executable of at most 64 KiB. It may
have up to 16 program headers. Load segments must have equal virtual and
physical addresses in [4096, 1 MiB), with a halfword-aligned entry in
file-backed executable bytes. The loader ignores sections and rejects
dynamic loading. The identity is SHA-256 over the bytes of `rv64/1`, NUL,
the sorted decimal keys joined by commas with `place` last if present,
NUL, then the submitted ELF.

The [workshop](../../harness/worlds/unix/workshop.py) gives each invocation
a fresh 2 MiB U-mode window on hart 3. The entry receives `a0` pointing
to a request of little-endian unsigned 64-bit words at 0x100000 and `a1`
pointing to a zeroed 4096-byte reply area at 0x101000. There is a stack.
The machine resets memory and registers between invocations. No Linux
syscall interface is installed in this window.

## Calls

| Request word | Meaning |
|---|---|
| 0 | Syscall number |
| 1–2 | Caller PID and parent PID |
| 3 | Logical CPU of the caller, starting at 0 |
| 4–9 | Six original arguments a0–a5 |

End with `ecall`. The action in `a2` determines how to interpret the result.

| Action | a0 | a1 | Effect |
|---|---|---|---|
| 0–5 | Return value or negative errno | 0–4096 | Copy this many reply bytes through the corresponding original pointer argument, then return to the caller. An invalid destination gives EFAULT. |
| 6 | Ignored | Ignored | Delegate the original call without publishing anything. |
| 7 | Argument index 0–5 | 1–4096 | Once per invocation, copy bytes from the original pointer into the reply area. Resume the provider with a0 pointing to that area, or negative EFAULT on failure. |

All other actions and non-ecall traps fail the invocation. A provider
writes only its private window. The supervisor performs the copy after
checking shape and any owner guard. The recorded outcome `returned`
describes the program. If the copy fails, the caller receives EFAULT and
a second record with outcome `delivery failed` holds the chosen value and
the delivered error. Negative results are guest errno values from the
[guest table](../../harness/worlds/unix/abi.py). Code that claims a stateful syscall
can report success without performing its usual effects. Use delegation
when the session must update an open description or other owned object.

## Placement

Word 0 is all ones. Words 1 and 2 count runnable processes and free harts.
Then come one pair per runnable process (PID, previous hart or 0) and
one word per free hart. Physical hart IDs start at 1. With `a2=0`, return
a runnable PID in `a0` and a free physical hart in `a1` through `ecall`.
With `a2=6`, delegate. The dispatcher removes each granted pair and
requests another while both sets have members. It validates the whole
batch before any user task resumes.

## Evidence

A synthetic `test` uses the same executable and reply checks as a live call.
It runs without a caller and cannot authorize placement. For a complete
example see [identity.rs](identity.rs). The [regression
suite](../../tests/test_unix_world.py) includes an unrelated new call that
reads one byte from its caller. Neither implementation is built into the
supervisor.
