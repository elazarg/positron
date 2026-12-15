"""Run MS-DOS on a PC whose disk is serviced by POSITRON."""
import argparse
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

from harness.contract import checked
from .tracking import digest
from .assist import INSTINCT_SECONDS, TIMEOUT, Trial
from .library import DEFAULT, initialize, prepare, queue
from .machine import GATE, IMAGE, ROOT, machine
from .media import SOURCE, mtools
from .mount import mounted


IMPORT_ERRORS = (ValueError, OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile)


def pc(directory, image, disk, cycles, trial=None):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        conf = (SOURCE / "pc.conf").read_text().format(cycles=cycles)
        (folder / "pc.conf").write_text(conf)
        with mounted(folder / "drive", image, disk, trial) as (tree, fd), (directory / "pc.log").open("ab") as log:
            child = subprocess.Popen(["dosbox-x", "-fastlaunch", "-defaultmapper", "-nopromptfolder",
                                      "-conf", "pc.conf", "-nomenu"], cwd=folder, stdout=log,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            start = time.monotonic()
            reads = disk.counters["read"]
            sample = start
            pending = 0
            try:
                while child.poll() is None:
                    if select.select([fd], [], [], 0.1)[0]:
                        tree.serve(fd)
                    if trial and trial.track.worker:
                        trial.track.poll()
                    if disk.failed:
                        raise OSError("Lost the POSITRON drive")
                    if tree.power:
                        return tree.power
                    now = time.monotonic()
                    if now >= sample:
                        queued = sum(1 for _ in (image.parent / "INBOX").iterdir())
                        if queued != pending:
                            disk.sample(f"Queued imports · {queued}. Type LOAD at the DOS prompt." if queued else "INBOX empty")
                            pending = queued
                        else:
                            disk.sample()
                        if trial and trial.port:
                            disk.log.note("DOS decision sample", state=trial.port.state())
                        sample = now + 1
                    if now - start > 20 and disk.counters["read"] == reads:
                        raise OSError(f"No boot reads. See {directory}/pc.log")
                if child.returncode or disk.counters["read"] == reads:
                    raise OSError(f"PC exited before clean shutdown. See {directory}/pc.log")
                return "OFF"
            finally:
                if child.poll() is None:
                    child.terminate()
                    # The emulator may still be in a BIOS read after writing the marker.
                    deadline = time.monotonic() + 2
                    while child.poll() is None and time.monotonic() < deadline:
                        if select.select([fd], [], [], 0.03)[0]:
                            tree.serve(fd)
                    if child.poll() is None:
                        child.kill()
                        child.wait()


@contextmanager
def live_session(directory, disk, args, root):
    if not args.live:
        yield None
        return
    folder = directory / ".live"
    folder.mkdir(mode=0o700)
    try:
        trial = Trial(folder, disk.log, root, args.instinct_ms / 1000, disk.workshop, args.discover,
                      args.optimize)
        trial.track.contracts = args.contracts
        trial.track.rehearsal = args.rehearsal
        try:
            yield trial
        finally:
            trial.finish("PC stopped")
    finally:
        shutil.rmtree(folder)


def run(args):
    root = args.drive.absolute()
    initialize(root)
    queue(root, args.games)
    with (root / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Already running. Save your game and type LOAD at the DOS prompt to import queued games.")
            return
        if not (GATE.exists() and IMAGE.exists()):
            raise ValueError("Run ./positron build gate and ./positron build dos-drive first")
        if args.evolve and not (ROOT / "build/workloads/user-relay.elf").is_file():
            raise ValueError("Run ./positron build user-relay first")
        for tool in ("qemu-system-riscv64", "dosbox-x", "nasm", "fusermount3"):
            if not shutil.which(tool):
                raise ValueError(f"Install {tool} first")
        mtools()
        directory = args.workdir
        if directory is None:
            (ROOT / "run").mkdir(exist_ok=True)
            directory = Path(tempfile.mkdtemp(prefix="dos-", dir=ROOT / "run"))
        else:
            directory.mkdir(parents=True, exist_ok=False)
        count = prepare(root, live=args.live, discover=bool(args.discover))
        print(f"MS-DOS 4.00  |  {root}/C.IMG  |  {directory}", flush=True)
        print(f"Drop game folders or ZIPs in {root}/INBOX. Type LOAD in DOS, then PLAY. OFF shuts down.", flush=True)
        if args.live:
            print("Live trial. Submitted DOS commands and nearby screen text are shared locally."
                  " A local checker can observe the DOS window. An operator can add files"
                  " or change the pending line. Esc skips a hold.", flush=True)
        if args.discover:
            print("Discovery reads the selected COM image during play and tests movement with virtual arrows.", flush=True)
        if args.evolve:
            print("Cooperative programs share live inputs and take RV64 decisions on hart 3. "
                  "Kept rules persist with this drive.", flush=True)
        with machine(directory, evolve=args.evolve, optimize=args.optimize) as disk, \
                live_session(directory, disk, args, root) as trial:
            if args.synthesize:
                disk.synthesize()
            while True:
                if trial:
                    trial.boot()
                disk.sample(f"Starting MS-DOS 4.00 · PLAY menu size {count}")
                action = pc(directory, root / "C.IMG", disk, args.cycles, trial)
                if action == "OFF":
                    disk.sample("PC stopped")
                    break
                disk.sample("LOAD requested at the DOS prompt")
                try:
                    count = prepare(root, live=args.live, discover=bool(args.discover))
                except IMPORT_ERRORS as error:
                    # prepare builds on a private copy until publication. A bad
                    # drop should leave the player able to use the existing disk.
                    print(f"Check {root}/INBOX. {error}", file=sys.stderr)
                    disk.sample("Could not finish LOAD. Check INBOX and the launch terminal.")


def interrupted(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(prog="./positron world dos", description=__doc__)
    parser.add_argument("games", type=Path, nargs="*", help="ZIPs, game folders or individual EXE/COM/BAT files")
    parser.add_argument("--drive", type=Path, default=DEFAULT, help="persistent directory for C.IMG (default dos-drive)")
    parser.add_argument("--workdir", type=Path, help="new session log directory (default run/dos-*)")
    parser.add_argument("--discover", action="append", default=[], metavar="SHA256",
                        help="observe a tracked small COM and test arrow inputs at its BIOS polls")
    tuning = parser.add_mutually_exclusive_group()
    tuning.add_argument("--synthesize", action="store_true", help="compile drive indexing code from read conflicts")
    tuning.add_argument("--optimize", action="store_true",
                        help="learn cache placement and tune any active declarative decisions online")
    parser.add_argument("--evolve", action="store_true",
                        help="enable --live and accept in-program decisions on a separate RV64 hart")
    parser.add_argument("--live", action="store_true", help="share submitted DOS shell lines with a local operator and hold unknown commands")
    parser.add_argument("--instinct-ms", type=int, default=int(INSTINCT_SECONDS * 1000),
                        help="first worker budget in live mode (default 1500, zero skips Instinct)")
    parser.add_argument("--cycles", default="20000", help="DOSBox-X cycles per ms, auto or max")
    parser.add_argument("--screen-contract", action="append", nargs=2, type=Path, default=[],
                        metavar=("CHECKER", "CONTRACT"), help="grade launches watched by this exact checker")
    parser.add_argument("--rehearsal", action="store_true", help="label screen evidence as rehearsal only")
    args = parser.parse_args()
    try:
        args.contracts = {digest(checker.read_bytes()): checked(json.loads(path.read_text()))
                          for checker, path in args.screen_contract}
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.contracts and not (args.live or args.evolve or args.discover):
        parser.error("A screen contract requires a live observer")
    if args.rehearsal and not args.contracts:
        parser.error("Use --rehearsal with --screen-contract")
    if any(len(k) != 64 or any(c not in "0123456789abcdef" for c in k) for k in args.discover):
        parser.error("Supply a lowercase SHA-256 digest for each authorized COM")
    args.evolve |= bool(args.discover)
    args.live |= args.evolve
    if not 0 <= args.instinct_ms < TIMEOUT * 1000:
        parser.error("Instinct must leave time for the operator")
    if args.cycles not in ("auto", "max"):
        if not args.cycles.isdecimal() or not 100 <= int(args.cycles) <= 1000000:
            parser.error("Choose 100 to 1000000 cycles, auto or max")
        args.cycles = f"fixed {int(args.cycles)}"
    signal.signal(signal.SIGTERM, interrupted)
    try:
        run(args)
    except KeyboardInterrupt:
        return 130
    except IMPORT_ERRORS as error:
        print(f"MS-DOS could not continue. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
