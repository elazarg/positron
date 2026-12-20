# Unix world — a disposable local workstation

Start the session from the repository root.

```sh
./positron build
./positron world unix
```

By default enter `guest` at the login prompt. The launcher trusts the local operator.
There is one account, UID 1000, with no password or network login. Start in
`/home/guest`. Type `exit` to end the session or Ctrl-] to disconnect.
**All files are local to a machine.** By default a launch starts with an empty home.
The [owner console](#keep-a-machine-running-across-consoles) keeps that
machine alive across multiple shell sessions.

Both local and attached consoles restore the operator's terminal settings
on normal exit and SIGTERM. SIGKILL and host failure can still interrupt
cleanup. Output to a terminal preserves UTF-8 text, basic line editing,
cursor movement, erasing and colors. Other terminal controls appear as
text. Redirected output retains the original bytes, including binary data.
Use `python3 -m unittest tests.test_unix_world.TerminalOutput` for the
split-write, pipe and SIGTERM checks on a disposable pseudo-terminal.

After login, run `./positron dashboard --open` in another terminal. Under
**Sessions**, select the run and open **Controller** for process snapshots,
dispatch counts, provider changes and pending requests. The
[dashboard guide](../../harness/dashboard/README.md) explains the sampling limits.

The [Optimistic Fulfillment trial](OPTIMISTIC.md) also accepts a chosen
local username and creates the corresponding home. It adds a live operator
who can observe the terminal and supply missing behavior during a request.
Enable that policy explicitly for a disposable session.

The first launch needs network access and `dpkg-deb`. It downloads Debian's
[static RV64 BusyBox package](https://deb.debian.org/debian/pool/main/b/busybox/busybox-static_1.37.0-6+b9_riscv64.deb),
checks the archive and executable SHA-256 digests and caches the executable
under `build/cache/`. Later runs recheck the executable and can run offline.

## Try a session

```sh
whoami
mkdir work && cd work
printf 'kiwi\napple\nkiwi\n' > basket
sort basket | uniq -c
exec 3<basket
mv basket fruit
rm fruit
cat <&3
seq 1 20000 | sort -nr > numbers
head -3 numbers
wc -l numbers
```

The open descriptor still refers to the original contents after the last
name disappears. A growing file crosses a backing threshold while its writer
continues using the same descriptor. Pick your own scripts and data. The
provider sees Linux operations, and BusyBox parses the commands in U-mode.

For automation, pass one or more `--command` arguments. The launcher feeds
them to one guest shell and returns its exit status. Omit the flags and pipe
a script into standard input for noninteractive use.

```sh
./positron world unix --harts 1 --command 'seq 1 20000 | sort -nr | sha256sum'
./positron world unix --harts 3 --command 'seq 1 20000 | sort -nr | sha256sum'
```

Each launch creates a fresh directory under `run/unix-*`. Use
`--workdir run/my-session` to pick an unused path. Inspect `session.json`
for the exit status, syscall counts, calls returning ENOSYS, dispatches,
migrations, file spills and transcript validation. `transcript.jsonl`
records gate verbs and notes on placement and backing changes. Add
`--trace` for numeric syscall diagnostics on stderr. The shared memory
channel bypasses port recording. The transcript cannot replay the full
session or recover files.

`provider_faults` in `session.json` counts calls that met a defect in the
provider itself, by syscall number. Each such call returned `EIO` to its
caller and the session continued. The launcher prints a warning when the
count is not empty. See [what a guest can and cannot break](#what-a-guest-can-and-cannot-break).

## Keep a machine running across consoles

The optional [owner access contract](../../contracts/owner-access.json)
keeps one QEMU instance, scheduler, process table and filesystem alive
under a foreground supervisor. Start it in a terminal you will keep open,
using an unused directory.

```sh
./positron world unix --contract contracts/owner-access.json --workdir run/desk
```

From another terminal under the same host account, open a guest shell.
Run `echo kept > before`, then `mv before after`. Press Ctrl-] to disconnect.
Open another console while the first is busy if you like.

```sh
./positron world unix --attach run/desk
./positron world unix --attach run/desk --command 'cat after'
```

The second command should print `kept`. For an explicit identity check,
add `--expect-world ID` using the boot ID printed at launch. Each client
gets a new BusyBox shell as guest UID and GID 1000. A command client
has EOF on stdin and distinct stdout, stderr and exit status. A terminal
client has a private PTY. Ctrl-C there ends that console's foreground job
and returns its prompt. With the shell in front it clears the input line.
Exit, disconnect and client death end that console's processes. Other
consoles and the shared tree continue. No reconnection to a previous
shell's job list or local variables is implied.

**In this mode shutdown discards the machine and its files.** Once all
consoles have closed, stop it cleanly and check the resulting receipts.

```sh
./positron world unix --stop run/desk
python3 -m harness.worlds.unix.access contracts/owner-access.json run/desk
```

The stop client requests shutdown. Wait for the supervisor to finish
before checking. The supervisor returns 0 for a verified, exercised,
successful contract. It returns 125 for a failed assessment or no
requests. An interrupted supervisor can leave incomplete evidence.

### What the owner can count on

The launcher and clients check Linux peer credentials on a private Unix
socket. The host user who launched the world is the owner. Any process
running under that same account can use the console. This grants the
existing guest rights only. The authority is outside guest account
files. Ordinary guest directory permissions still govern renames.
There is no remote login or independent credential recovery service here.

Use `--access-ms N` at launch to change the default 2,000 ms budget.
The clock starts in the client before connecting. The supervisor records
an obligation when it accepts a valid request. A new guest shell reads
the boot ID and returns a challenge and its numeric user and group.
The client checks the response and writes a receipt before acknowledging
it. The supervisor checks that the original tree is still installed,
checks the acknowledgement and then releases the user command. Late
access remains usable and the deadline violation remains recorded.
The [trial](../../bench/results/OWNER-ACCESS.md) explains coverage and
the separate file continuity check.

The contract covers admitted requests during the lifetime of one
supervisor. Launch failure, lost host access, exhaustion of the task
slots, a wedged supervisor, lost storage and a reboot can still leave
you without a working console. No AI is required. This mode uses the
ordinary Unix executable policy. The pinned image contract below is a
separate choice. Neither mode enables provider changes.

## Recover a durable home

Choose this mode when a new boot with the last committed home is acceptable.
The launcher needs Linux, the normal Unix prerequisites
and a private, unused work directory. Start a supervisor with automatic
recovery in one terminal.

```sh
./positron world unix --durable --watch --workdir run/workstation
```

In another terminal, attach as usual. All consoles see the same home.

```sh
./positron world unix --attach run/workstation --command 'echo kept > before && mv before after'
./positron world unix --rescue run/workstation --command 'cat after'
./positron world unix --attach run/workstation
```

The rescue console has a separate local socket, five of the 24 task slots
and the highest execution hart. Normal consoles share the other 19 slots
and one or two execution harts. At least two execution harts are required.
Rescue still uses the launching host account and the same guest UID, GID,
files and permissions. The reserve takes capacity even while idle. It can
help when ordinary processes fill their slots or keep their CPUs busy.
Both paths depend on the same provider, memory, host and storage.

### Restart and identity

First close the clients. Stop the supervisor, then wait for it to finish
before inspecting the receipts and starting again.

```sh
./positron world unix --stop run/workstation
python3 -m harness.worlds.unix.durable run/workstation
./positron world unix --recover run/workstation --watch
```

The machine ID survives. Each boot has a distinct world ID, a new
`boot-NNNNNN/` directory and a separate access verdict. Add
`--expect-machine ID` on attach, rescue, stop or recovery to pin the
machine. Add `--expect-world ID` on a client to require a particular
boot. The launcher publishes `current.json` when the new sockets are ready.
A directory lock excludes a second supervisor. The database retains
the initial image identity, owner contract, access budget and hart count.

Without `--watch`, restart manually with `--recover`. The optional watcher
makes up to three recovery attempts after a supervisor dies by signal
following first publication. It stops on a normal exit, an error returned
by the supervisor or a failed assessment. It cannot recover itself or
a hung process. Clients must reconnect. A new boot cannot complete a
previous boot's outstanding requests. The inspector labels any boot without
a final receipt `unclosed`, including a currently running boot.

### If the first launch fails

Creation publishes `home.sqlite` in one step. The file already holds the
machine identity and revision 1, the empty home. Every boot restores a
committed home, including the first. A launch can therefore stop at any
point and leave one of two states.

| What the directory holds | What to run |
|---|---|
| No `home.sqlite`. It is empty or has `creating-*` leftovers. | The same `--durable --workdir DIR` command again. |
| `home.sqlite`, with or without boot directories. | `--recover DIR`. The lost boot stays on record as `unclosed`. |

`--durable` refuses a directory that already holds a world or any other
file. It never replaces an existing `home.sqlite`. The
[creation tests](../../tests/test_durable.py) stop a launch before
publication, before the first mount and with the emulator missing. A
directory left by an earlier version with tables and no committed home is
still refused. It never held guest data, so remove it and start again.
Power loss during creation is untested.

### What is durable

* The directory tree reachable from `/home/guest` survives, including
  ordinary bytes, symbolic links, hard links within the tree, inode
  numbers, modes, owners and the recorded modification times. References
  that existed only outside it disappear. A persistent symbolic link can
  consequently have a missing target. Durable machines return `EXDEV`
  when asked to hard-link or rename a generated system entry, including
  devices and process metadata. Copy the bytes of a regular system file
  to keep a snapshot. Guest-created files can move between scratch and home.
* Each changed filesystem syscall commits its effects to `home.sqlite`
  before returning control to the guest. An entire shell command can
  involve many commits. If a connection drops, inspect the actual files
  before retrying. A result could have committed before the reply arrived.
  The watcher never reissues a user's command.
* A recovery rebuilds BusyBox and the rest of the initial system. It
  discards memory, processes, open file descriptions, terminal state and
  temporary files outside the home. A detected integrity failure stops
  startup. The adapter never substitutes an empty home for a missing one.

### Keep a separate copy

Create an independent branch while the source is running or stopped.

```sh
./positron world unix --backup run/workstation --workdir run/standby
./positron world unix --recover run/standby
```

The backup takes a consistent committed snapshot and validates the restored
tree before publishing the database. The copy has a fresh machine ID and
records the source ID, revision and digest. It receives no later writes.
To transfer the copy, use the new backup's `home.sqlite` **before its
first boot**. Provision it in a private directory owned by the authorized
account on a compatible installation. After a machine has booted, its
audit history also depends on its boot directories. Run `--backup` again
to produce a new standalone copy. Treat this file as private guest
data. It is unencrypted. Only use trusted backups. A copied database
contains the home and recorded configuration, and confers control over
that copy. It grants no rights to the running source.

This is an explicit backup. Losing access to the sole host account
before making a separately accessible copy still prevents recovery.
The [crash trial](../../bench/results/DURABLE.md) covers a killed
supervisor and two independent machine directories on one host. It does
not establish continuous service, power-loss behavior or a second
authority over a live session.

## Pin the userspace image

```sh
./positron world unix --contract contracts/busybox.json
```

Log in as `guest` and exit normally to close the history. The [owner's
rules](../../contracts/busybox.json) pin the bytes of the static RV64 ELF
that may supply executable user pages. A copy with identical bytes is
eligible at any path. Applets, pipelines, shell input and interpreted data
are allowed. An executable script fails direct image admission. Running
`sh script` passes data to the pinned interpreter. Guest mistakes and
unexpected results do not authorize the controller to rewrite a reply.

The launcher checks the package and executable as usual. The adapter checks
the resolved node on every image request, including applet discovery and
the first shell. Admission requires the pinned bytes and an explicit loader
grant. The loader uses the already parsed immutable image. The launcher
excludes `--evolve`, `--allow-provider`, `--guards` and `--policy` under
this boundary. Custom Unix rules can further restrict admission.

The provider uses 4 KiB user leaves, with executable pages read-only, all
writable pages non-executable and the null page unmapped. Fork copies that
layout. Provider writes respect read-only text. Requests for new executable
mappings fail. A waiting shell can still handle a child signal. Returning
from that handler to the first address above the user window traps back to
the provider, which restores the saved context. This avoids placing a
signal-return routine on the stack.

The `unix-images/v1` vocabulary is defined by the [adapter](../../harness/worlds/unix/identity.py).

| Event | Meaning |
|---|---|
| `open` | Expected digest of the executable pages, including zero padding. |
| `image` | The loader populated a catalog, shell or later exec image. The event number identifies this instance across PID reuse. |
| `dispatch` | First submission of that loaded context to a relay. This does not attest instruction retirement. |
| `fork` | A child inherited a private copy, with its own instance number. |
| `retire` | Executable page digest observed on exit, replacement or session teardown. Replacement samples the old bytes before overwriting them and logs that result after a successful load. |
| `refused` | A candidate reached image admission and failed the size, digest or authority check. Ordinary filesystem errors can stop earlier. |
| `fault` | A user trap that ended a task. |
| `close` | Shell exit status after the session's observations. |

The [recorded trial](../../bench/results/HISTORY.md) shows how to run and
verify a session. A new work directory holds `contract.json`,
`history.jsonl`, matching transcript notes and a verdict in `session.json`.
A met contract preserves the shell exit code, including nonzero values.
A violated or out-of-scope contract, failed transcript validation or
initial admission error returns 125. Inspect the files to distinguish
that from a guest returning 125. A disconnected or aborted session can
leave an incomplete prefix.

This checks image provenance and samples executable pages at retirement.
It assumes a trusted host, QEMU, gate, supervisor relay, page tables,
provider and recorder. It places no constraint on branches within those
pages, correctness of syscall results, transient changes between checks or
the program's interpretation of its input. It gives no guarantee of
persistent access, confinement against an untrusted host or complete Linux
compatibility.

## Where the world lives

| Component | Responsibility |
|---|---|
| POSITRON gate | Start the supervisor relays, delegate traps, maintain recovery and reclaim harts. |
| [User relay](../../workloads/user-relay/) | Enter a user address space on an available RV64GC hart. Return the integer and floating-point registers, PC and cause on a trap. |
| RISC-V userspace | Run BusyBox ash, shell scripts and utilities. BusyBox enumerates its own applets at boot. Other small static RV64 executables can run within the same ABI limits. |
| [External provider](../../harness/worlds/unix/) | Implement a Linux syscall subset, own the process and file tables, route bytes to a local PTY, manage Sv39 mappings and choose placements. |
| QEMU workshop | Supply shared RAM for frame exchange and program memory. A trusted host process can see the guest RAM. |

The provider chooses a free execution hart at each syscall boundary. A
blocked read, sleep or wait can free a hart for other work. A task keeps its
virtual addresses, saved registers, descriptor table and pending call when it
resumes elsewhere. Fork copies memory and shares open file descriptions.
A rename changes directory entries. Unlink drops a name. Open descriptions
hold the inode alive. Files begin in memory and roll over to anonymous host
temporary storage above 64 KiB. Guest paths resolve exclusively in the
session tree, including absolute paths and symbolic links.

## Changing a live provider

The shell and its programs can keep running while an external controller
tries a different implementation of syscall handling and task placement.
Launch with an unused directory and an explicitly trusted candidate.

```sh
./positron world unix --workdir run/live-unix --allow-provider worlds/unix/bulk.py
```

Log in as `guest`. These commands make an open file description survive a
change of name and cause a Linux program to try a bulk transfer.

```sh
echo hello > a
exec 4<a
mv a b
cat b
```

From another host terminal, request a trial.

```sh
python3 -m harness.worlds.unix.control run/live-unix status
python3 -m harness.worlds.unix.control run/live-unix probe
```

The controller chooses the candidate covering the most observed unsupported
calls while preserving the current provider's advertised additions. It sees
aggregate counters, revision and capability declarations. It receives no
command lines or file contents. In this example the guest encountered an
unimplemented `sendfile` (RV64 syscall 71) and used a fallback. The available
[candidate](bulk.py) adds regular-file transfers and prefers to resume a task
on its previous hart. The decision rule knows neither of those details.

During the 60-second trial, run `rm b` and `cat <&4` **inside the guest**.
Expect `hello`. Check `status` again outside. The provider should report a
positive `sendfile_bytes` count. To retain the trial use the revision returned
by `probe`, normally 1 on a new session.

```sh
python3 -m harness.worlds.unix.control run/live-unix keep 1
```

Use `revert REV` to end a trial early. The controller also accepts
`try REV DIGEST SECONDS` with a listed digest and a 1–300 second duration.
It rejects stale revisions. After a lost reply, read `status` before deciding
again. Trial expiry selects the previous behavior for subsequent dispatches.
Writes, reads and other effects already observed by clients stand.

### Scope of replacement

The launcher executes each `--allow-provider` file as **trusted host Python**
before opening the local socket. Only supply operator-reviewed code. The
controller can select those exact loaded digests or `initial`. A module exports
`ABI = 1`, optional `PROVIDES` syscall numbers, `syscall(world, task)` and
`place(world, ready_pids, free_harts)`. The former returns a result, delegates
to `world.syscall(task)`, or returns `None` for pending work. A pending
operation must keep all continuation state in the session and be safe for
another implementation to resume. The latter yields unique PID/hart pairs.
The dispatcher checks the grants before entering user mode.

The supervisor changes behavior between dispatch passes. The session keeps
the task graph, file identity, offsets, pending operations and machine
connection. A trial shares the provider process and its failure domain.
Expiry depends on the dispatch loop making progress. An exception that a
module raises inside one call fails that call with `EIO` and is recorded
as a provider fault under the module's digest. The trial is not reverted
for you, so read `provider_faults` in `status` and decide. A hanging
module still stops the whole session. Use the separate RV64 mechanism
below for code created after boot.

Open flags and other session state are kept in guest numbers. A module
compares `handle.flags` with the names in the [guest table](../../harness/worlds/unix/abi.py).
It can raise `OSError` with a host `errno` name, or return a negative
guest number.

The command `probe` is a one-shot deterministic controller. It chooses from
cumulative miss counts, so it can retry an expired experiment. A matching
capability is a reason to try a provider. Keeping it is a separate decision
that should use independent client evidence. See the
[external operator experiment](../../bench/operator/OVERSIGHT.md) for how
to test AI judgment and the [design](../../DESIGN.md#57-how-far-does-the-controllers-authority-reach)
for the boundary of that authority.

## Writing behavior after login

Give the local controller authority to hold a call, replace its response,
and install new RISC-V programs for calls and placement. This is opt-in.
The default invocation opens no controller socket.

```sh
./positron world unix --evolve --workdir run/lab --guards worlds/unix/guards.json
```

Log in as `guest`. Run `uname -r`, then `echo saved > x`, `exec 3<x` and
`rm x`. Leave the shell open. In another host terminal, build the
[example](identity.rs) and ask for a preview. The launcher had no copy of
this program when it booted.

```sh
control() { python3 -m harness.worlds.unix.control run/lab "$@"; }
rustc --target riscv64imac-unknown-none-elf --edition 2021 -C opt-level=s \
  -C panic=abort -C strip=symbols worlds/unix/identity.rs -o build/identity.elf
digest=$(control stage 0 160,168,place build/identity.elf | python3 -c 'import json, sys; print(json.load(sys.stdin)["staged"])')
control test 0 "$digest" 160
control try 0 "$digest" 60
```

Within 60 seconds run `uname -r`, `uname -m` and `cat <&3` inside the guest.
Expect `6.8-lab`, `riscv64` and `saved`. Check `control status` outside.
Choose `control keep 1` or `control revert 1` while the trial is current.
The same program adds the subset of `getcpu` with no NUMA output and
chooses the last free hart for the first runnable process. The independent
[guest test](../../tests/test_unix_world.py) checks which CPU it actually saw.
The program keys and code are supplied by the controller. The control
protocol knows no release names, commands or syscall numbers.

The optional [owner rules](guards.json) require a successful result, the
correct destination and length, and two fixed byte strings in a proposed
`uname` response. The release field remains open. A direct response that
fails the rule is rejected. The worker can try again until the deadline.
A violating program loses its trial or installation. These checks cover
proposals on the new interface. They do not inspect the initial provider,
trusted host Python, other ways of changing guest memory or consequences
across calls. They cannot establish general compatibility or security.

### A single live answer

In a fresh session use `control watch 0 168 5000` to hold the next syscall
168 for up to five seconds from arrival. Only that caller waits. A worker
reads `evolution.held` in `status` and uses the given token in
`answer REV ID RESULT [ARG_INDEX DATA_HEX]`. The optional bytes go to the
pointer in argument 0–5. `cancel REV` releases the watch. On timeout,
revision change or cancellation the current provider handles the pending
call. Already blocked calls are never intercepted retroactively. A late or
repeated answer cannot be applied to a different call. A watch with no
matching caller remains armed until cancelled or the revision changes.

Accepting an answer and delivering it are recorded as separate facts.
`controller reply chosen` enters the transcript when the answer is
accepted. It holds the value, the argument index, and the size and SHA-256
of the bytes. `controller reply` follows once the provider has written the
caller's return register. Its `delivered` field holds the value the caller
actually received and the number of bytes copied. The outcome is `answered`
only when both match the choice. A bad destination pointer gives
`delivery failed`, with `chosen.value` as sent and `delivered.errno` set
to `EFAULT`. A caller that dies first gives `caller gone` with nothing
delivered. Every hold ends exactly once, as `answered`, `delivery failed`,
`cancelled`, `missed deadline`, `revision changed` or `caller gone`. An
accepted answer is delivered even if the deadline passes before the
caller's next step. The deadline limits the decision only. A controller
that disconnects without deciding leaves the hold to expire. One that
disconnects after its answer was accepted cannot stop or repeat the delivery.

For a model-facing interface see the [live worker](../../bench/operator/README.md#live-unix-worker).
The full control socket also exposes the last 16 register requests in
`evolution.recent`. Use a trusted local account. Registers may carry data.

### Code and recovery

The controller reads an ELF locally. The socket receives its bytes and
requested keys. A digest binds both. A staged image has no effect until a
trial. `test REV DIGEST NR [ARG ...]` supplies up to six register arguments
with a synthetic PID of 1, parent and CPU 0, and no caller memory. A test
cannot check a client's interpretation of the result.

Native trials overlay earlier providers. Calls without a match or explicitly
delegated pass down the stack. Keeping a trusted Python provider or `initial`
resets that stack. A trap, timeout, invalid grant, malformed reply or guard
violation drops a faulty live layer and any depending on it. The same
request proceeds below it before proposed effects are published. The
100 ms execution budget is checked by the host. Reclaiming and restarting
the hart takes extra time. While a native invocation runs, host dispatch
waits. This differs from a held request awaiting an external decision.
Outcomes and durations are in the transcript. Session status includes
recent outcomes and the last native failure. `returned` describes the
program. If its reply cannot be copied to the caller, a second record with
`delivery failed` and the delivered error follows it.

See the [program ABI](PROVIDER.md) to implement other behavior.

## What a guest can and cannot break

A guest chooses every register of every call. The provider reads each
argument as the Linux type of that position and checks its range before
acting. An `int` uses the low 32 bits. A file offset is a signed 64-bit
value. A count or length must fit the 16 MiB window it describes.

| Guest input | Result |
|---|---|
| `pread64` or `pwrite64` at a negative offset, including 2^63 and above as unsigned | `EINVAL` |
| Read at any offset past the end, up to 2^63 − 1 | 0 bytes |
| Write or `ftruncate` beyond 32 MiB | `EFBIG` |
| `lseek` past 2^63 − 1 | `EOVERFLOW` |
| File `mmap` whose offset plus length passes 2^63 − 1 | `EOVERFLOW` |
| `mmap` offset or `munmap` address off a page boundary, zero length | `EINVAL` |
| More than 1,024 vectors, or vector lengths that sum past 2^63 − 1 | `EINVAL` |
| Any buffer, vector or string outside the caller's window | `EFAULT` before any byte moves |
| Signal number outside 1–64, unknown flag bits, negative process group | `EINVAL` |

A refused call changes nothing. A read does not consume pipe bytes or
advance an offset when its destination is bad. An `openat` that finds no
free descriptor neither creates nor truncates. `fork` either adds a
complete child or leaves the process table, PID counter, memory slots,
`/proc` and shared descriptors as they were. Process metadata under
`/proc` is never refused for space, so `fork`, `execve` and `setpgid`
work on a full volume. Its bytes still count toward the 128 MiB total
while the process lives.

An unexpected Python exception inside one call is a **provider fault**.
The caller receives `EIO`. Other tasks and consoles keep running. The
transcript gets a `provider fault` note with the PID, syscall number,
exception type and source positions. It omits the exception text and the
arguments, which can carry guest data. `status` on the control socket
also shows the last 16 faults with text and registers. After 32 notes the
transcript stops adding them and the counts stay complete. A failed
write to the image contract's journal is the exception. It still stops
the session, because no later return could be trusted. A storage failure
in a durable home also stops it, as before.

The [regression tests](../../tests/test_unix_world.py) drive the provider
without a machine. They try 14 boundary values in every argument position
of 83 syscall numbers, inject failures at each stage of `fork`, and run
the offset, full-volume and Ctrl-C cases on a booted guest. The sweep
checks that no call leaves the errno path. It does not check each result
against a real Linux kernel.

### Guest numbers

The guest is RV64 Linux, which uses the generic Linux numbering. The
[table](../../harness/worlds/unix/abi.py) defines every named constant
the provider uses: errno values, open flags, `fcntl` commands, `AT_*`
flags, poll events, terminal requests and signals. Session state holds
guest numbers. Two places translate. A Python `OSError` carries a host
errno and becomes the guest's number when the call returns. Terminal
requests reach the host PTY under the host's own request numbers.

**On an x86-64 Linux host none of the 215 comparable numbers differ.**
A test pins the table against an independent copy and checks that
statement. Other hosts do differ. AArch64 Linux numbers `O_DIRECTORY`,
`O_NOFOLLOW`, `O_DIRECT` and `O_LARGEFILE` differently, and BSD-derived
systems renumber many errno values. Tests patch such numbers onto the
host and check that guest behavior does not change. The 36-byte terminal
settings structure passes through unconverted. The provider refuses
`TCGETS` and `TCSETS*` with `ENOTTY` on a host whose terminal constants
disagree with the generic ones. No such host has been tried.

The optional bulk provider also reads guest open flags. A sendfile with
an explicit offset checks its writable destination before transferring
bytes. A relative executable path that requires the name of a removed
working directory fails before replacing the calling process. An
absolute path still works. Run
`python3 -m unittest tests.test_unix_world.ExecAndBulk` to exercise these
cases with an in-memory namespace and simulated foreign flags.

## Current envelope

- Linux host, QEMU RV64GC, one to three execution harts, 24 live tasks,
  16 MiB per task, 256 descriptors per task, 32 MiB per file and a 128 MiB
  logical volume. Progress between syscalls is cooperative. With `--evolve`,
  hart 3 runs provider code, leaving one or two execution harts.
- Tested with pipelines, shell variables and substitution, redirection,
  directory operations, links, executable scripts, background waits, and
  a separate RV64 ELF. The [regression tests](../../tests/test_unix_world.py)
  compare client-visible bytes with an independently calculated digest.
- Linux compatibility is partial. Utilities requiring sockets, dynamic
  linking, threads, privileged operations, complete signals or job control
  can fail. Process information and timestamps are approximate. The uname
  release is a compatibility label. The default user window has coarse RWX mappings.
  Use the local console for trusted experiments.
- The host still owns session state, dispatch and gate reachability. A
  decision worker may come and go. AI judgment, durable home storage and
  migrating the provider itself have separate [acceptance criteria](../../PLAN.md#compatibility-and-operator-integration).
