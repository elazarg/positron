import Positron.Conformance

/-!
`lake exe conform TRACE...` replays each trace through `Transition.step`.

Exit status: 0 every trace agrees; 1 a trace disagrees with the model; 2 a
trace is malformed or unreadable; 3 a trace is inconclusive. With several
traces the status is that of the first one that does not agree.
-/

open Positron.Conformance

def usage : String :=
  "usage: conform TRACE...\n" ++
  "Replays each POSITRON transition trace through the Lean model.\n" ++
  "Exit: 0 agree, 1 disagree, 2 malformed, 3 inconclusive."

def main (args : List String) : IO UInt32 := do
  if args.isEmpty || args.contains "--help" then
    IO.eprintln usage
    return 2
  let mut status : UInt32 := 0
  for path in args do
    let content ← try
        IO.FS.readFile path
      catch error =>
        IO.eprintln s!"MALFORMED {path}: {error}"
        if status = 0 then status := 2
        continue
    let (text, code) := checkTrace path content
    if code = 0 then IO.println text else IO.eprintln text
    if status = 0 then status := code
  return status
