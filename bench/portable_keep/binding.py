"""Exercise the real service with a replacement folder at the selected name."""

from contextlib import closing

from bench.operator.note_folder import ObservedFolder
from bench.portable_boot.observe import CYAN, WHITE, wait
from bench.portable_keep.build import VERSION
from bench.portable_keep.service import Frame, Service


def switched(vm, store, image, accel, out):
    """Use the same slot and path throughout. Only the original directory is eligible."""
    source = store.folder
    selected = source.path
    away = vm.work / "original"
    other = vm.work / "other"
    note = "cedar" if accel == "kvm" else "willow"
    edits = note + "tree"
    exchanges = []
    states = []

    def shown(text, status):
        wait(
            vm.capture,
            lambda s: (
                s.note(text + " ")
                and s.says(16, s.h - 40, status, CYAN)
                and s.says(232, 57, note + " ", WHITE)
            ),
            status,
            6,
        )
        states.append(status)

    def exchange(op, response, peer=store.service):
        read, sent = peer.exchange(store.port)
        if (read.op, sent.op) != (op, response):
            raise ValueError(f"Unexpected exchange {read.op} / {sent.op}")
        if read.op != b"H" and read.binding != store.service.binding:
            raise ValueError("Guest changed its selection")
        exchanges.append([read.op.decode(), sent.op.decode()])
        return read

    wait(vm.capture, lambda s: s.home(VERSION), "home", 40)
    exchange(b"H", b"O")
    vm.press("esc", *note, "f2", "f3")
    selected.rename(away)
    selected.mkdir()
    exchange(b"Q", b"X")
    changed = "Folder changed    /    Draft in RAM"
    shown(note, changed)
    store.close()
    vm.press(*"tree", "f4")
    shown(edits, changed)
    with closing(ObservedFolder(selected, trace=[])) as alternate:
        peer = Service(alternate)
        if peer.binding == store.service.binding:
            raise ValueError("Expected distinct folder IDs")
        store.connect()
        store.port.sendall(peer.offer().encode())
        store.quiet(0.25)
        shown(edits, changed)
        vm.press("f5")
        exchange(b"Q", b"X", peer)
        store.quiet(0.25)
        if any(selected.iterdir()) or any(away.iterdir()):
            raise ValueError("Unexpected file before attachment recovery")
        if accel == "kvm":
            vm.save(out / "changed.png")

        store.close()
        selected.rename(other)
        away.rename(selected)
        vm.press("f4")
        store.connect()
        vm.press("f5")
        exchange(b"Q", b"O")
        write = exchange(b"W", b"A")
        if write.data != note.encode():
            raise ValueError("Snapshot changed")
        checking = "Checking VM store    /    Edits in RAM"
        shown(edits, checking)
        read = Frame.receive(store.port)
        if read != Frame(b"R", store.service.binding, number=1):
            raise ValueError("Wrong initial read")
        # Give the alternate directory an identical revision. An unrelated
        # offer or response must never settle the pending original read.
        original = store.path.read_bytes()
        if original != write.data:
            raise ValueError("Published bytes differ")
        selected.rename(away)
        other.rename(selected)
        store.path.write_bytes(original)
        store.port.sendall(
            Frame(b"D", peer.binding, number=read.number, data=original).encode()
        )
        store.quiet(0.25)
        shown(edits, checking)
        refused = store.service.reply(read)
        if refused.op != b"X" or source.reads:
            raise ValueError("Read reached the wrong attachment")
        store.port.sendall(refused.encode())
        exchanges.append(["R", "X"])
        shown(edits, "Folder changed    /    Result unknown")
        if alternate.puts or alternate.reads or store.path.read_bytes() != original:
            raise ValueError("Replacement folder used by the service")
        store.close()
        selected.rename(other)
        away.rename(selected)
        vm.press("f4")
        store.connect()
        vm.press("f5")
        exchange(b"Q", b"O")
        last = exchange(b"R", b"D")
        if last.number != 2:
            raise ValueError("Read request reused")
        shown(edits, "Earlier revision verified  /  Current edits in RAM")
        if accel == "kvm":
            vm.save(out / "restored.png")
        store.quiet(0.3)
        if (
            source.puts != [1]
            or source.reads != [1]
            or store.path.read_bytes() != original
        ):
            raise ValueError("Wrong original folder effects")
        vm.no_writes(image)
        return {
            "accelerator": accel,
            "reconnections": store.connections - 1,
            "confirmed": original.decode(),
            "draft": edits,
            "folder": source.trace,
            "replacement": alternate.trace,
            "exchange": exchanges,
            "observed": states,
        }
