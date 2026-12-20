"""Edit a note in this process. Add storage without restarting."""

import argparse
import sys
from pathlib import Path

from harness.counts import REPORT, keep_report, progress
from harness.keep import Keep
from harness.workspace import Workspace

from . import WINDOWS, attach, host
from .service import select

HELP = """set TEXT              replace the draft
append TEXT           add a line
show                  print the draft
compute PROVIDER      choose local, hosted, rv64 or service PATH
stats                 count characters and lines in this draft
keep-counts           count now and keep a report in the selected folder
attach folder PATH    offer a revision directory
attach vm IMAGE       offer a dedicated RV64 record image
detach NAME           remove a provider, keep the draft
status                show observations and next destination
probe                 refresh observed capabilities
save                  publish and verify a revision
keep                  request this copy in the selected folder
check                 advance a queued copy or reconcile an unfinished save
cancel                cancel a queued copy or stop automatic checks
dismiss               forget a reviewed recovery record, keep the draft
open NAME [NUMBER]    read a revision (open! discards edits)
quit                  end this process (quit! discards edits)"""


def status(workspace, data):
    print(host())
    print(f"Draft in RAM  /  {len(data)} bytes")
    plan = workspace.statistics.plan(len(data))
    print("Next count", plan.target, plan.reason, sep="  /  ")
    copy = workspace.deferred or workspace.pending
    if copy and copy.product == REPORT:
        state = "Unverified" if workspace.pending else "Queued"
        print(f"{state} counts report  /  The draft needs its own save")
    for name in workspace.stores:
        if name in workspace.failures:
            print(name, workspace.failures[name])
            continue
        offer = workspace.offers[name]
        if offer.head is None or (
            name == "folder"
            and getattr(workspace, "journal", None)
            and not offer.reopen
        ):
            print(name, "offline", offer.evidence, sep="  /  ")
            continue
        print(name, f"revision {offer.head}", offer.evidence, sep="  /  ")
        if offer.max_bytes is not None:
            print(
                f"  {offer.max_bytes} bytes per revision, {offer.remaining} slots left"
            )
    plan = workspace.plan(len(data))
    print("Next save", plan.target or "unavailable", plan.reason, sep="  /  ")


def describe(item):
    print(f"Verified {item.source} revision {item.revision} ({len(item.data)} bytes)")
    return item.data.decode()


def advance(request):
    item = request.advance()
    if not item:
        if request.product == REPORT and REPORT in request.outputs and request.active:
            print("Counts ready", progress(request), sep="  /  ")
        else:
            print(request.reason)
    return item


def terminal(workspace, commands, interactive):
    text = saved = ""
    recovery = getattr(workspace, "journal", None)
    if recovery and workspace.restored is not None:
        text = workspace.restored.decode()
        print("Recovered the requested copy. Later edits lived in memory.")
        if workspace.deferred:
            item = advance(workspace.deferred)
            if item:
                saved = describe(item)
        elif workspace.pending:
            print(
                "Automatic checks stopped. Use check to inspect the attempted revision."
            )
        else:
            print(
                "The attempted revision was absent or different. Review before keeping another copy."
            )
    if interactive:
        status(workspace, text.encode())
        print("Enter help for commands.")
    errors = False
    for line in commands:
        cmd, _, arg = line.rstrip("\n").partition(" ")
        name, _, value = arg.partition(" ")
        item = None
        try:
            if cmd == "set":
                text = arg
            elif cmd == "append":
                text += ("\n" if text else "") + arg
            elif cmd == "show":
                print(text)
            elif cmd == "compute" and (not value or name == "service"):
                select(workspace.statistics, name, value)
                status(workspace, text.encode())
            elif cmd == "stats":
                plan, counts = workspace.statistics.measure(text.encode())
                print(
                    f"Counted by {plan.target}  /  {counts.characters} characters"
                    f"  /  {counts.lines} lines  /  {plan.reason}"
                )
            elif cmd == "attach" and value:
                attach(workspace, name, Path(value))
                status(workspace, text.encode())
            elif cmd == "detach":
                workspace.detach(name)
                status(workspace, text.encode())
            elif cmd in ("status", "probe"):
                if cmd == "probe":
                    workspace.refresh()
                status(workspace, text.encode())
            elif cmd == "save":
                item = workspace.save(text.encode())
            elif cmd == "keep-counts" and not arg:
                item = advance(keep_report(workspace, text.encode()))
            elif cmd == "keep":
                if "folder" not in workspace.stores:
                    raise ValueError("Attach a folder before choosing Keep")
                request = (
                    workspace.queue(text.encode())
                    if recovery
                    else Keep(workspace, text.encode(), ("folder",), reopen=True)
                )
                item = advance(request)
            elif cmd == "cancel" and workspace.deferred:
                workspace.deferred.cancel()
                print(
                    "Stopped checks" if workspace.pending else "Cancelled queued copy"
                )
            elif cmd == "dismiss" and recovery:
                recovery.dismiss()
                print("Removed recovery record. Draft unchanged.")
            elif cmd == "check" and workspace.deferred:
                item = advance(workspace.deferred)
            elif cmd == "check":
                item = workspace.reconcile()
                if not item:
                    print("No pending revision found")
            elif cmd in ("open", "open!"):
                if text != saved and cmd != "open!":
                    raise ValueError("Unsaved changes. Use open! to discard them.")
                item = workspace.load(name, int(value) if value else None)
                text = item.data.decode()
            elif cmd in ("quit", "quit!"):
                if (
                    text != saved or workspace.pending or workspace.deferred
                ) and cmd != "quit!":
                    raise ValueError(
                        "Unsaved changes or an uncertain save. Use quit! to leave."
                    )
                return int(errors and not interactive)
            elif cmd == "help":
                print(HELP)
            elif cmd:
                raise ValueError("Unknown or incomplete command. Enter help.")
            if item and item.product == REPORT:
                print(
                    f"Verified counts in {item.source} revision {item.revision}. Draft unchanged."
                )
                print(item.data.decode(), end="")
            elif item:
                saved = describe(item)
        except (KeyError, ValueError, OSError, RuntimeError) as exc:
            print(f"Could not {cmd}. {exc}", file=sys.stderr)
            errors = True
    if text != saved or workspace.pending or workspace.deferred:
        print("Ending with an unsaved draft or unverified save.", file=sys.stderr)
        return 1
    return int(errors and not interactive)


def prompt():
    while True:
        try:
            yield input("positron> ")
        except EOFError:
            return


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--folder", type=Path, help="Directory for numbered text revisions"
    )
    parser.add_argument(
        "--recovery",
        type=Path,
        help="Linux only. Keep a selected folder copy across restarts using this private file",
    )
    parser.add_argument("--vm", type=Path, help="Attach an optional RV64 record image")
    parser.add_argument(
        "--adviser",
        type=Path,
        help="Offer a trusted Ganglion worker executable in the editor",
    )
    compute = parser.add_mutually_exclusive_group()
    compute.add_argument(
        "--compute",
        choices=("local", "hosted", "rv64"),
        default="local",
        help="Choose the text statistics provider (default local)",
    )
    compute.add_argument(
        "--service", type=Path, help="Run a trusted text-stats/1 executable"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--terminal", action="store_true", help="Use line commands")
    mode.add_argument("--gui", action="store_true", help="Require a graphical display")
    mode.add_argument(
        "--command", action="append", help="Run one line command (repeatable)"
    )
    args = parser.parse_args(argv)
    provider = "service" if args.service else args.compute
    if WINDOWS and args.vm:
        parser.error("The RV64 guest requires Linux")
    if args.recovery and (WINDOWS or not args.folder):
        parser.error("--recovery needs a Linux --folder")
    if args.adviser and (not args.gui or WINDOWS):
        parser.error("--adviser needs a Linux --gui session")
    workspace = Workspace()
    try:
        starts = {
            k: path for k, path in (("folder", args.folder), ("vm", args.vm)) if path
        }
        if args.recovery:
            from .recovery import RecoveringWorkspace

            workspace = RecoveringWorkspace(
                starts.pop("folder").expanduser(), args.recovery.expanduser()
            )
        interactive = sys.stdin is not None and sys.stdin.isatty() and not args.command
        if args.gui or (interactive and not args.terminal):
            try:
                import tkinter as tk

                from .window import Editor

                root = tk.Tk()
            except ImportError:
                if args.gui:
                    raise RuntimeError("Tk is unavailable") from None
            except tk.TclError as exc:
                if args.gui:
                    raise RuntimeError("Cannot open a window") from exc
            else:
                Editor(
                    root,
                    workspace,
                    starts,
                    provider,
                    args.service,
                    adviser=args.adviser,
                )
                root.mainloop()
                return 0
        for name, path in starts.items():
            attach(workspace, name, path)
        select(workspace.statistics, provider, args.service)
        return terminal(
            workspace,
            args.command or (prompt() if interactive else sys.stdin),
            interactive,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Workspace failed. {exc}", file=sys.stderr)
        return 1
    finally:
        workspace.close()


if __name__ == "__main__":
    raise SystemExit(main())
