# The event→invocation trigger

DESIGN.md §5.1 splits the world into two timescales: the mind decides in
milliseconds-to-seconds, and it is summoned — not polled — when something needs it.
Nothing in this project had previously tested how an *agent*, as opposed to a
Python script written by hand, actually gets invoked against a live machine. This
is that mechanism, at its simplest useful version.

## The problem

Every prior interaction with the gate in this repository was either driven directly
by hand-written Python (`bench/demo_m1.py` and friends) or by a single long-lived
process holding the rig open for a whole `unittest` run. Neither fits an agent
invoked through a tool-calling harness: each Bash-tool call an agent makes is an
independent subprocess with no memory of the last one, and `./positron mcp` /
`./positron console` both assume a single process holds the machine open for
the session's entire duration.

## The mechanism: `bench/operator/opctl.py`

A daemon (`opctl.py serve`) boots the machine once via the ordinary `harness.cli`
path and holds it open behind a Unix socket, dispatching one console command per
connection through the exact same `Repl` the human console uses — no verb logic is
duplicated. A one-shot client (`opctl.py send <command>`) is what the agent actually
calls, once per Bash tool invocation:

```
python3 opctl.py send --socket op.sock hello
python3 opctl.py send --socket op.sock peek 0x1000 16
python3 opctl.py send --socket op.sock poke 0x80200000 97020000...
python3 opctl.py send --socket op.sock run 1 0x80200000 priv=S
python3 opctl.py send --socket op.sock events 1.0
```

Every call is a full round trip to the same live gate; state (memory, hart status,
routes) persists across calls exactly as it would in one continuous session,
because it *is* one continuous session — the daemon, not the agent, is what stays
alive.

## What this trigger is, honestly

**Synchronous and agent-initiated.** The agent decides when to look; the machine
never interrupts it. `events <timeout>` blocks briefly and returns whatever arrived
— console output, ticks, traps — but only when the agent chooses to ask. This is
sufficient for the cold-bring-up task this mechanism was built for (§14 M0's T1,
extended to a live device): nothing needs the operator's attention while it is
still deciding what to poke next.

**What it is not.** It is not a wake-on-event trigger. A fault that needs the
operator *now* — the case DESIGN.md §7 calls "any unrouted trap freezes the context
and wakes the mind" — still has to wait for the agent to next call `events`. For a
cold task that is invisible; for M3's autonomous-heal loop, where the premise is
that a fault summons the operator rather than waiting to be asked, it is not
enough. Closing that gap needs one of:

* a blocking `events` call with a long timeout, and an orchestrator that keeps an
  agent turn open across it (expensive: the agent is billed for the wait);
* a webhook/callback the daemon fires into the agent harness's own event system,
  if one exists;
* handing the agent a genuinely long-lived process instead of one-shot Bash calls,
  so it can itself block on a socket read between decisions.

None of these are implemented here. This mechanism answers "can an agent drive a
live, stateful machine at all through this harness's tool-calling model" — a
prerequisite for the reactive case, not a substitute for it.

## Cost visible through this trigger

Every `opctl.py send` call is one Bash tool invocation from the agent's point of
view, so the number of Bash calls the agent makes *is* the round-trip count — the
same number `harness/devices/virtio_blk.py::cost()` reports for a hand-written
mind-side driver. This makes an agent's session directly comparable to a scripted
one on the same axis: verbs issued, not just wall-clock.
