# Optimistic Fulfillment — first blind terminal trial

**Partial success.** A person chose the task at the terminal. Codex
operated the experimental Unix world from outside while the same guest
shell stayed live. The goal was to discover missing behavior from the
interaction and supply it before the person noticed. The trial demonstrated
new behavior during service and also exposed visible failures and delays.

## Observations

- The launcher rejected a valid local name before telemetry started. The
  person had to use the fixed account. The operator then held an ordinary
  directory listing for 13 seconds without adding anything useful.
- The operator discovered a request for an editor and supplied a guest
  script invoking the existing vi applet. Editing and saving worked.
  Some key sequences exposed differences from Vim.
- The guest had no build toolchain. After observing the task, the operator
  supplied guest commands that requested compilation and consumed the
  results. Clang and LLD ran in a separate host-side environment with a
  RISC-V sysroot. Diagnostics and executable bytes returned to the guest.
  The command names were compatibility interfaces. No complete GCC or
  Vim installation was present.
- The first linked C++ executable trapped on a vector instruction from
  the runtime library. The operator changed the sysroot to an RV64GC
  compatible build and checked the C++ path in another guest. A subsequent
  C build ran in the original shell and printed the expected text.
  A private futex wake handler was also previewed and installed. The
  original session recorded zero live invocations of that handler.
- A system monitor failed to open a missing virtual file. On retry the
  operator supplied snapshots for four system views. The process rows
  came from the session. The aggregate counters were static simulated
  values and failed to convey live CPU utilization.

## Where the time went

These are the nine supervisor holds in order, rounded from monotonic
intervals in the local transcript. The labels come from live observation.
Each interval excludes subsequent guest execution and display time.

| Boundary | Held for |
|---|---:|
| First submitted line | 13.011 s |
| Editor lookup | 3.450 s |
| C command lookup | 3.922 s |
| First C request | 7.797 s |
| C++ command lookup | 9.258 s |
| First C++ request | 0.668 s |
| Later C request with a diagnostic | 0.162 s |
| Later C request producing the working executable | 0.214 s |
| Monitor retry | 10.976 s |

All nine holds resolved before the 45-second limit. The guest exited
with status 0 and the transcript validator reported no errors. Those facts
describe the supervisor. They do not imply that the client experience met
the target. No independent measurement of time to first useful output was
available.

## After the trial

New optimistic sessions construct a consistent disposable identity from
the login name. Missing read-only opens in the guest process filesystem
now reach the operator without requiring a retry. These changes have
regression tests. The command implementations and system snapshots
supplied during the trial were session-local. Keep future tasks blind.
The next test should measure first visible output and the cost of a wrong
early assumption, with routine commands left free to run.
