"""Local operator for an explicitly enabled blind MS-DOS session."""
import argparse
import json
import ntpath
import os
from pathlib import Path
import re
import struct
import tempfile
import time

from .library import RESERVED
from .tracking import Tracker, digest

LIMIT = 32 * 1024**2
TIMEOUT = 90
INSTINCT_SECONDS = 1.5
BUILTINS = set("""BREAK CALL CD CHCP CHDIR CLS COPY CTTY DATE DEL DIR ECHO ERASE EXIT
                  FOR GOTO IF MD MKDIR PATH PAUSE PROMPT RD REM REN RENAME RMDIR SET
                  SHIFT TIME TYPE VER VERIFY VOL""".split())


def packet(code, body=b"", attr=0):
    if len(body) > 506:
        raise ValueError("Payload exceeds one BIOS sector")
    return (b"PX" + code + struct.pack("<BH", attr, len(body)) + body).ljust(512, b"\0")


def title_page(title, hint="Looking for a program"):
    """Generate an 80 by 25 page of CP437 character and attribute pairs."""
    page = bytearray(b" \x01" * 2000)

    def put(y, x, text, attr):
        for i, b in enumerate(text.encode("cp437", errors="replace")):
            at = 2 * (80 * y + x + i)
            page[at:at+2] = bytes((b, attr))

    def centered(y, text, attr):
        text = text[:66]
        put(y, 40 - len(text)//2, text, attr)

    for y in range(25):
        for x in range(80):
            v = (y*223 + x*89 + y*x*7) % 167
            if v < 6:
                put(y, x, "·" if v else "+", 9 if v else 11)
    for y in range(5, 19):
        put(y, 4, " " * 72, 0x10)
    for i, shade in enumerate((0x19, 0x1b, 0x1f)):
        put(6+i, 6, "▀" * (15-3*i), shade)
        put(6+i, 59+3*i, "▀" * (15-3*i), shade)
    centered(7, "P O S I T R O N", 0x1b)
    title = title.upper()
    centered(10, " ".join(title) if len(title) <= 27 else title, 0x1f)
    centered(13, hint, 0x1e)
    centered(16, "·   ·   ·   ·   ·   ·   ·   ·", 0x1b)
    centered(21, "ESC   Return to DOS", 7)
    return page


def frames(page):
    if len(page) != 4000:
        raise ValueError("Expected a 4000-byte VGA text page")
    return [packet(b"V", bytes(page[i:i+500]), i//500) for i in range(0, 4000, 500)]


def short_path(name):
    if not name or name.startswith(("/", "\\")) or ":" in name or len(name) > 63:
        raise ValueError("Use a DOS path relative to C:\\")
    parts = name.replace("/", "\\").upper().split("\\")
    for part in parts:
        if (not re.fullmatch(r"[A-Z0-9_~$!-]{1,8}(?:\.[A-Z0-9_~$!-]{1,3})?", part)
                or part.split(".")[0] in RESERVED):
            raise ValueError(f"Expected DOS 8.3 name, got {part!r}")
    return "\\".join(parts)


def delivery(source, destination, command=None):
    """Format local operator-selected files. Guest text is never a host path."""
    if source.is_symlink():
        raise ValueError("Choose an ordinary file or directory")
    folder = source.is_dir()
    prefix = short_path(destination)
    seen, dirs = set(), set()
    data = bytearray()
    for f in sorted(source.rglob("*")) if folder else [source]:
        if f.is_symlink() or not (f.is_dir() or f.is_file()):
            raise ValueError("Use ordinary files or directories")
        path = short_path(prefix + "\\" + f.relative_to(source).as_posix()) if folder else prefix
        if path in seen or len(seen) >= 4096:
            raise ValueError("Duplicate DOS name or too many entries")
        seen.add(path)
        parts = path.split("\\")
        for i in range(1, len(parts) + int(f.is_dir())):
            sub = "\\".join(parts[:i])
            if sub not in dirs:
                data.extend(packet(b"D", ("C:\\" + sub).encode() + b"\0"))
                dirs.add(sub)
        if f.is_file():
            data.extend(packet(b"F", ("C:\\" + path).encode() + b"\0"))
            with f.open("rb") as stream:
                while chunk := stream.read(506):
                    data.extend(packet(b"B", chunk))
                    if len(data) > LIMIT:
                        raise ValueError("Live upload exceeds 32 MiB including headers")
            data.extend(packet(b"C"))
    data.extend(resume(command))
    if len(data) > LIMIT:
        raise ValueError("Live upload exceeds 32 MiB including headers")
    return data


def resume(command):
    if command is None:
        return packet(b"P")
    if not re.fullmatch(r"[ -~]{1,126}", command):
        raise ValueError("Use one DOS line of at most 126 printable ASCII characters")
    return packet(b"R", command.encode("ascii"))


def write_atomic(path, data, exclusive=False):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        if exclusive:
            os.link(tmp.name, path)
        else:
            os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class Trial:
    def __init__(self, folder, log, drive=None, instinct_seconds=INSTINCT_SECONDS, workshop=None, discover=(),
                 optimize=False):
        self.optimize = optimize
        self.discover = set(discover)
        self.probe = None
        self.is_com = False
        self.workshop = workshop
        self.port = None
        self.instinct_seconds = instinct_seconds
        self.track = Tracker(folder, log, drive)
        self.started = self.released = self.response = None
        self.deadline = 0
        self.first = self.printing = None
        self.folder, self.log = folder, log
        self.probes = []
        self.pages = []
        self.serial = self.ticket = 0
        self.pending = None
        self.history = []
        self.prompt = None
        self.stream = b""
        self.path = folder / "scene.json"
        self.publish("connected")

    def end_launch(self):
        if self.probe:
            self.probe.close()
            self.probe = None
        if self.port:
            self.port.close()
            self.port = None
        self.track.stop()

    def finish(self, status):
        self.end_launch()
        if self.released is not None:
            self.track.note(self.ticket, status, elapsed_ms=int((time.monotonic()-self.released)*1000))
        self.released = self.response = None
        self.track.discard()
        self.printing = None

    def boot(self):
        self.finish("PC restarted")
        self.probes.clear()
        self.pages.clear()
        self.pending = self.prompt = None
        self.stream = b""
        self.publish("boot")

    def publish(self, status):
        self.serial += 1
        state = dict(serial=self.serial, status=status, pending=self.pending, prompt=self.prompt,
                     preview=True, recent=self.history[-6:], active=self.track.active, first=self.first,
                     instinct_until=self.started + self.instinct_seconds if self.pending else None,
                     deadline=self.deadline if self.pending else None)
        write_atomic(self.path, json.dumps(state).encode())

    def lookup(self, cwd, line):
        """Ask DOS about the current directory and the startup search path."""
        line = re.split(r"[<>|]", line, maxsplit=1)[0].strip().upper()
        first = re.split(r"[ /\t]", line)[0]
        if not first or first in BUILTINS and first not in ("CD", "CHDIR"):
            return []
        if first.endswith(":") or first.startswith(("DIR.", "DIR\\")):
            return []
        if re.match(r"^(?:CD|CHDIR)(?:\s|[.\\]|$)", line):
            arg = re.sub(r"^(?:CHDIR|CD)", "", line).strip()
            path = ntpath.normpath(ntpath.join(cwd, arg))
            if not arg or not path[3:] or not path.startswith("C:\\"):
                return []
            return [packet(b"S", path.encode("cp437", "replace")+b"\0", 16)]
        if ":" in first and not first.startswith("C:"):
            return []
        bases = [cwd] if ntpath.dirname(first) else [cwd, "C:\\PTOOLS", "C:\\DOS", "C:\\"]
        extensions = [""] if ntpath.splitext(first)[1] else [".COM", ".EXE", ".BAT"]
        paths = [ntpath.normpath(ntpath.join(base, first)) + ext
                 for base in dict.fromkeys(bases) for ext in extensions]
        return [packet(b"S", p.encode("cp437", "replace")+b"\0") for p in paths if p.startswith("C:\\")]

    def decision(self, data):
        if self.workshop is None or not self.track.active:
            return packet(b"P")
        from .evolution import Port, decode
        try:
            schema, interface, sample, receipt = decode(data)
        except ValueError:
            return packet(b"P")
        if not self.port:
            self.port = Port(self.track, self.workshop, schema, interface, self.optimize)
        if self.port.schema != schema:
            return packet(b"P")
        # Publish any completed visual assessment before recording a decision
        # based on it. The observer runs independently of disk requests.
        self.track.poll()
        return self.port.step(sample, receipt)

    def message(self, data):
        if data[3:4] in (b"O", b"G"):
            self.response = self.probe.receive(data) if self.probe else packet(b"P")
            return
        if data[3:4] == b"J":
            if self.probe:
                self.response = packet(b"P")
                return
            self.response = self.decision(data)
            return
        if data[3:4] == b"L":
            # COMMAND.COM is entering EXEC, possibly inside a batch file.
            self.end_launch()
            cwd = chr(data[4]) + ":\\" + data[5:70].split(b"\0")[0].decode("cp437")
            name = data[70:198].split(b"\0")[0].decode("cp437")
            path = ntpath.normpath(ntpath.join(cwd, name)).upper()
            self.is_com = path.endswith(".COM")
            self.response = packet(b"H" if self.track.lookup(path) else b"P")
            self.publish("executing")
            return
        if data[3:4] in (b"B", b"Z", b"U"):
            self.track.executable(self.ticket, data)
            if self.track.active and data[3:4] == b"Z":
                self.publish("observing")
                self.track.start()
                active = self.track.active
                if (active["revision"] in self.discover and self.is_com and self.workshop
                        and self.track.worker and 0 < active["size"] <= 3968):
                    from .discovery import Probe
                    self.probe = Probe(self)
                    self.response = packet(b"K", struct.pack("<H", active["size"]))
            return
        if data[3:4] in (b"Y", b"N"):
            if self.probes:
                self.probes.pop(0)
                if data[3:4] == b"Y":
                    self.probes.clear()
                    self.publish("passed")
                elif not self.probes:
                    self.hold(visible=True)
            return
        self.probes.clear()
        self.pages.clear()
        if data[3:4] not in (b"Q", b"T"):
            self.stream = b""
            self.pending = None
            self.publish("cancelled" if data[3:4] == b"X" else "DOS transfer failed")
            self.track.note(self.ticket, "intervention " + ("cancelled" if data[3:4] == b"X" else "failed"))
            self.track.discard()
            return

        def string(start, end):
            return data[start:end].split(b"\0")[0].decode("cp437")
        cwd = string(4, 5) + ":\\" + string(5, 70)
        line = string(70, 198)
        screen = [data[i:i+80].decode("cp437").rstrip() for i in range(198, 512, 80)]
        if data[3:4] == b"T":
            self.finish("prompt returned")
            self.prompt = dict(cwd=cwd, screen=screen)
            self.publish("prompt")
            return
        self.prompt = None
        self.ticket += 1
        self.first = self.printing = None
        entry = dict(id=self.ticket, cwd=cwd, line=line, screen=screen)
        self.history = self.history[-5:] + [entry]
        arm = self.folder / "arm"
        promised = promise_path(self.folder, line)
        if promised and promised.exists():
            entry["promise"] = json.loads(promised.read_text())
            promised.unlink()
            self.track.note(self.ticket, "promised command", previous=entry["promise"]["request"],
                            expect=entry["promise"]["expect"])
            self.hold()
        elif arm.exists():
            arm.unlink()
            self.hold()
        else:
            self.probes = self.lookup(cwd, line)
            if not self.probes:
                self.publish("passed")

    def hold(self, visible=False):
        if visible:
            line = self.history[-1]["line"].strip().split()[0]
            self.pages = frames(title_page(ntpath.basename(line) or line))
        self.pending = self.ticket
        self.started = time.monotonic()
        self.deadline = self.started + TIMEOUT
        self.publish("held")
        self.track.note(self.ticket, "command waiting for the operator")

    def receive(self):
        if self.response:
            reply, self.response = self.response, None
            return reply
        self.track.acknowledge(self.ticket)
        if self.printing:
            self.first, self.printing = self.printing, None
            self.track.note(self.ticket, "opening printed", **self.first,
                            elapsed_ms=int((time.monotonic()-self.started)*1000))
            self.publish("held")
        if self.probes:
            return self.probes[0]
        if self.pending is not None and not self.stream:
            if self.pages:
                page = self.pages.pop(0)
                if not self.pages:
                    self.track.note(self.ticket, "preview sent",
                                    elapsed_ms=int((time.monotonic()-self.started)*1000))
                return page
            path = self.folder / str(self.pending)
            preview = self.folder / f"{self.pending}.vga"
            opening = self.folder / f"{self.pending}.first"
            if time.monotonic() >= self.deadline:
                self.pending = None
                self.publish("timed out")
                self.track.note(self.ticket, "operator timeout")
            elif not self.first and opening.is_file():
                self.printing = json.loads(opening.read_text())
                opening.unlink()
                return packet(b"I", self.printing["text"].encode("cp437"))
            elif path.is_file():
                data = path.read_bytes()
                path.unlink()
                if data.startswith(b"{"):
                    meta, data = data.split(b"\n", 1)
                    self.track.plan = json.loads(meta)
                self.stream = memoryview(data)
                self.publish("delivering")
            else:
                if not self.first and preview.is_file():
                    self.pages = frames(preview.read_bytes())
                    preview.unlink()
                    return self.pages.pop(0)
                return packet(b"W")
        if not self.stream:
            return packet(b"P")
        reply = bytes(self.stream[:512])
        self.stream = self.stream[512:]
        self.track.sent(reply)
        if not self.stream:
            self.released = time.monotonic()
            self.pending = None
            self.publish("resumed")
            action = reply[6:6+reply[4]].decode("ascii") if reply[2:3] == b"R" else None
            self.track.note(self.ticket, "command released", command=action, **self.track.plan,
                            elapsed_ms=int((self.released-self.started)*1000))
        return reply


def promise_path(folder, line):
    words = line.strip().split()
    if words:
        return folder / ("next-" + digest(words[0].upper().encode()))


def scene(folder):
    return json.loads((folder / "scene.json").read_text())


def respond(folder, ticket, data, preview=False, *, role="operator", expect="", checker=None, opening=False):
    state = scene(folder)
    if (state["pending"] != ticket or state["status"] != "held"
            or time.monotonic() >= state.get("deadline", float("inf"))):
        raise ValueError("That request is no longer waiting")
    if role == "instinct" and time.monotonic() >= state["instinct_until"]:
        raise ValueError("Instinct missed its window")
    if opening:
        if state["first"] or not re.fullmatch(r"[ -~]{1,78}", data):
            raise ValueError("Use one initial line of 1 to 78 printable ASCII characters")
        first = dict(text=data, expect=expect[:512], role=role)
        return write_atomic(folder / f"{ticket}.first", json.dumps(first).encode(), exclusive=True)
    if preview and (state.get("first") or not state.get("preview") or len(data) != 4000):
        raise ValueError("This live session needs a 4000-byte page and preview support")
    name = f"{ticket}.vga" if preview else str(ticket)
    if not preview:
        plan = dict(role=role, expect=expect[:512], checker=None)
        if checker:
            code = checker.read_bytes()
            plan["checker"] = digest(code)
            write_atomic(folder / (plan["checker"] + ".py"), code)
        data = json.dumps(plan).encode() + b"\n" + data
    write_atomic(folder / name, data, exclusive=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("session", type=Path)
    cli.add_argument("action", choices=("scene", "wait", "arm", "pass", "supply", "run", "title", "page", "begin"))
    cli.add_argument("id", nargs="?", type=int)
    cli.add_argument("source", nargs="?")
    cli.add_argument("destination", nargs="?")
    cli.add_argument("--expect", default="", help="observable behavior the intervention owes")
    cli.add_argument("--watch", type=Path, help="trusted local checker for a single supplied COM/EXE")
    cli.add_argument("--hint", default="Loading program", help="short caption for the title page")
    cli.add_argument("--command", help="explicit DOS command to run instead of the submitted line")
    cli.add_argument("--seconds", type=float, default=60)
    args = cli.parse_args()
    folder = args.session / ".live"
    try:
        if args.action == "wait":
            end = time.monotonic() + args.seconds
            while time.monotonic() < end:
                if (folder / "scene.json").exists():
                    state = scene(folder)
                    if (state["pending"] if args.id is None else state["serial"] != args.id):
                        print(json.dumps(state))
                        return
                elif (args.session / "transcript.jsonl").exists():
                    with (args.session / "transcript.jsonl").open("rb") as stream:
                        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 512))
                        tail = stream.read()
                    if b'"text":"rig closed"' in tail or b'"text":"session aborted"' in tail:
                        print('{"closed":true}')
                        return
                time.sleep(.05)
            print('{"timeout":true}')
            return
        if args.action == "arm":
            (folder / "arm").touch()
        elif args.action != "scene":
            if args.id is None or (args.action == "run" and not args.command):
                cli.error("Supply the request ID and, for run, --command")
            if args.action == "begin":
                if not args.source:
                    cli.error("begin ID TEXT --expect OBLIGATION")
                data = args.source
            elif args.action in ("title", "page"):
                if not args.source:
                    cli.error("Supply a title or a raw VGA text page")
                data = title_page(args.source, args.hint) if args.action == "title" else Path(args.source).read_bytes()
            elif args.action == "supply":
                if not args.source or not args.destination:
                    cli.error("supply ID HOST_SOURCE DOS_DESTINATION [--command LINE]")
                args.source = Path(args.source)
                if args.watch and (not args.source.is_file() or args.source.stat().st_size > 65536
                                   or not args.destination.upper().endswith((".COM", ".EXE"))):
                    cli.error("--watch requires a single COM or EXE of at most 64 KiB")
                data = delivery(args.source, args.destination, args.command)
            else:
                data = resume(args.command)
            respond(folder, args.id, data, preview=args.action in ("title", "page"),
                    expect=args.expect, checker=args.watch, opening=args.action == "begin")
        print(json.dumps(scene(folder)))
    except (OSError, ValueError) as error:
        cli.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
