# Operator port over stdio

`./positron mcp` exposes the machine verbs, events, opening information
and workshop reset. Use one JSON-RPC 2.0 object per line. For example,
these two requests list the tools and read the opening information.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"tools/list"}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"hello","arguments":{}}}
```

Requests have a string or integer ID. Notifications omit the ID and never
dispatch commands. Parameters and tool arguments are objects. A malformed
line or request returns a protocol error and leaves the session available.
A tool error appears in its result. A byte list for `poke` accepts only
integers from 0 through 255. Hex text such as `"00ff"` is also valid.
An invalid list fails before the first write.

Run `python3 -m unittest tests.test_operator_surface.TestMcpProtocol tests.test_operator_surface.TestMcpVerbsAndRefusals`.
These tests check a stream of malformed requests followed by a successful
request and inspect the effects on an in-memory rig.
