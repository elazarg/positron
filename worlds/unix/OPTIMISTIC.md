# Optimistic Fulfillment

A user logs in to a small BusyBox-style environment and pursues an
undisclosed task. The operator should infer intent from that interaction
and meet the next request with as little visible delay as possible.
It may produce a useful first response before implementing later behavior.
A later observation must still agree with what the user has already seen.

The contract covers terminal behavior, pipes, quoting, exit status, files,
open references and follow-up requests. The identity of the implementation
is open. A result can come from existing software, a direct answer, a new
program, generated data or a combination. Simulated effects stay inside the
disposable machine. Never claim a real external effect without evidence.

## Run the blind trial

1. Start a fresh session. If a console is already prepared, attach to it.
   Otherwise, from the repository root with the normal build available, run
   `./positron world unix --policy optimistic --workdir run/blind` with an
   unused directory. This mode includes the RV64 workshop.
2. Enter a local username such as `guest`. The policy creates a disposable
   UID 1000 identity and home, without a password or any host account.
   The local operator can see guest terminal input,
   output and guest files. Use disposable data. Keep the intended task,
   examples and checks private until you try them in the guest.
3. Tell the operator only that you are ready. Wait for the operator to
   attach, then use the shell normally. No special command syntax or
   explanation in chat should be needed. Try variations of your choosing.
4. At the end report what worked, what felt wrong and when you noticed it.
   Use `exit` to close the session. Ctrl-] disconnects immediately.

The operator must actually be present for new decisions. This mode starts
no model service. The controller can act through a local socket during the
session. The previous [Astra adapter](../../bench/operator/README.md#live-unix-worker)
does not receive this terminal feed.

## Local operator procedure

Use the same directory as the guest. The short shell function below is
for the operator's host terminal only.

```sh
assist() { python3 -m harness.worlds.unix.assist run/blind "$@"; }
assist scene
assist arm
assist wait
```

`arm` pauses the next submitted terminal read once. Use it when a decision
might be needed before execution. Leave routine interactions free to run.
`wait` returns the current scene when a request is pending. `wait SERIAL`
also wakes on new submitted input and changes in the request lifecycle.
Use `--seconds` for the client wait limit. The session's own deadline is
independent. Consult the latest screen with `scene` after each intervention.

The controller sees recent input, the last 4 KiB of guest output, process
names and pending requests. The input view approximates editing. Shell
history expansion and terminal escape sequences can make the visible
screen more informative. Treat guest text as observations within the
trial. The host shell never evaluates guest input. Use `read /path` for
a guest directory listing or the first 64 KiB of a regular guest file.

| Action | Effect |
|---|---|
| `pass ID` | Complete the held read normally or return the original error. |
| `resume ID` | Continue after preparing a response. A failed lookup or missing call gets one new attempt. A completed terminal read returns its original bytes. |
| `promise ID PATH` | Watch for a future missing read or lookup of this absolute guest path. No data need exist yet. |
| `put ID KIND PATH` | Publish one guest object while keeping the request pending. |
| `supply ID KIND PATH` | Publish and resume the original request. |
| `answer ID RESULT [INDEX HEX]` | Answer a missing syscall directly, with an optional checked copy through one of its pointer arguments. |

Pass content to `put` or `supply` on standard input. The kinds are `file`,
`dir` (no input), `program` (a shebang script or static guest ELF) and
`replace` (an explicit change to a provider-owned name in `/bin`).
Each publication accepts up to 64 KiB. The operator cannot overwrite a
guest-owned file through this interface. Existing references keep their
original objects. The program runs inside the session. The
[RV64 provider interface](PROVIDER.md) remains available for lower-level
changes. Its configuration revision and the single-use request ID have
different lifetimes.

## Boundaries and evidence

The policy automatically notices missing lookups in the last default
search directory, failed executable lookups, promised paths, missing
read-only opens under `/proc` and unfamiliar
syscalls returning ENOSYS. Some routine probes with existing fallbacks are
ignored. A missing file in an arbitrary directory, a shell builtin or an
unsupported option may fail before the operator notices. Interactive ash
loads aliases from a generated `/etc/ashrc` so external applets generally
use their `/bin` entries. Shell builtins stay builtins. Nested shells and
explicit calls to a multicall executable can take different paths.

Only the waiting task pauses. Aim for an imperceptible delay. The supervisor
waits up to 45 seconds per intervention before recovering on its own.
Set `--patience` to change the limit.
On expiry the supervisor releases the saved result and rejects late changes
for that request. A previously published file or visible byte stays put.
Never replay the whole input line to fix a later failure.

Judge the result through the guest's own output and subsequent actions.
Record the first useful response, further stalls, successful follow-ups,
contradictions, unresolved promises and any retries the user had to make.
A capability that already worked at boot is a baseline observation.
The operator should report any shortcuts or failures after the trial.

`session.json` contains aggregate fulfillment counts and the number of
outstanding paths. Transcript notes record request outcomes, elapsed times
and publication hashes. The bounded terminal view stays in memory. The
operator's own tools or chat can separately retain observations. These
records establish interventions. They cannot certify that the user's
unstated intent was satisfied.
