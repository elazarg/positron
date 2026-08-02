# Local operator embodiments

This directory contains process/runtime glue above the POSITRON operator shell.
It does not add machine verbs or authority.

## Persistent machine bridge

`opctl.py serve` owns one shell session and one QEMU machine behind a Unix
socket. One-shot clients can come and go without rebooting the world. While no
client exists—or a local model is thinking—the bridge maintains the gate's
operator-reachability obligation and retains semantic events. `watch` provides
the event-to-invocation edge.

The client retries only before connecting. Once command delivery starts, a lost
reply is reported as uncertain and is never automatically repeated; blindly
retrying `run`, `poke`, or `park` would violate exactly-once reasoning.

## Local sovereign-agent experiment

`local_agent.py` runs one grammar-constrained inference per decision:

```sh
./positron bench local-agent experiment \
  --workdir run/local-agent-trial \
  --llama-cli /path/to/llama-cli \
  --model /path/to/model.gguf
```

The supervisor:

1. boots the real gate and loads the held-out `probe-repair` workload;
2. waits for its real load-fault trap;
3. gives the model only the mission, durable history, and a narrow shell
   authority set—never a host shell or the hidden answer key;
4. fsyncs each decision into a hash-chained journal before sending a command;
5. feeds a post-`run` trap back into the next deliberation;
6. destroys the first agent worker and starts a second without restarting QEMU;
7. checks the physical result record, journal, source/model identities, machine
   responsiveness, and transcript.

An uncertain read may be replayed after a worker crash. An uncertain mutation
is never replayed: the successor records live `hello`, register, and result
observations and chooses afresh. The final verdict has separate `task` and
`sovereignty` sections so weak intelligence cannot masquerade as failed
autonomy, or vice versa.

The model is invoked with a local path, `--offline`, no host tools, and a GBNF
action grammar. The experiment does not install inference inside the emulated
machine; it proves the location-transparent control path needed before an
onboard runtime is worthwhile.
