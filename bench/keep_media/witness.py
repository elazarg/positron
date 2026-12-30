"""Independent on-screen and whole-disk checks for the synthetic text trials."""

from hashlib import sha256
from pathlib import Path
from struct import Struct

from bench.portable_boot.observe import CYAN, DIM, wait

AVAIL = "RAM only"
OFFLINE = "Trial USB unavailable    /    RAM only"
SELECTED = "Trial USB selected"
CHECKED = "Current revision read back"
EARLIER = "Earlier revision read back"
SURVIVED = "Current revision verified on restart"
RECOVERED = "Earlier revision verified on restart"
MISSING = "Revision missing    /    F5  Check again"
PARTIAL = "Revision partial or damaged    /    F5  Check again"
FAILED = "Revision unreadable    /    F5  Check again"
CONFLICT = "Revision conflict    /    No repeat write"
INVALID = "Journal unreadable or inconsistent    /    No writes"
FIRST, SECOND, REVISION = 64, 96, 128
BLOCK = 512
LENGTH = 17 * BLOCK
PREFIX = 16 * BLOCK
SLOT = Struct("<16s6IQ4096s4096s432x")
SAVED = "Checkpoint read back    /    Restart to check persistence"
FOUND = "Recovered checkpoint"
FALLBACK = "Recovered checkpoint    /    Other slot missing or damaged"
EDITED = "Changes in RAM    /    F4  Checkpoint draft and cursor"
COUNT = "F6  Count draft"
CHANGED = COUNT + "    Draft changed. Count again."


def check(predicate, message):
    if not predicate:
        raise ValueError(message)


def record(volume, sector, writer, draft="", cursor=0, *, generation=1, text="sun"):
    """Expected fixture bytes from the human input and the boot stamp alone."""
    payload = SLOT.pack(
        volume[8:24],
        sector,
        generation,
        1,
        len(text),
        len(draft),
        cursor,
        int(writer, 16),
        text.encode("ascii"),
        draft.encode("ascii"),
    )
    return payload + sha256(payload).digest()


def put(volume, sector, data):
    start = sector * BLOCK
    return volume[:start] + data + volume[start + len(data) :]


def audit(backend, expected):
    actual = Path(backend.disk.path).read_bytes()
    if actual != expected:
        offset = next(
            (i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), None
        )
        raise ValueError(f"Wrong volume after power loss, first difference at {offset}")
    return sha256(actual).hexdigest()


def boot_label(screen):
    word = ""
    for i in range(16):
        matches = [
            digit
            for digit in "0123456789ABCDEF"
            if screen.says(screen.w - 114 + 6 * i, 16, digit, DIM)
        ]
        check(len(matches) == 1, "Could not read the boot identity")
        word += matches[0]
    check(int(word, 16), "Missing random boot identity")
    return word


def visible(
    vm,
    status,
    draft="",
    *,
    origin=None,
    cursor=None,
    checkpoint=None,
    report=None,
    confirmed=None,
    timeout=6,
):
    def matches(s):
        if not (
            s.note(draft.ljust(12))
            and s.says(16, s.h - 47, status.ljust(74), CYAN)
            and s.says(s.w - 146, 16, "BOOT", DIM)
            and s.says(16, s.h - 17, report.ljust(78) if report else COUNT)
        ):
            return False
        if checkpoint and not s.says(16, s.h - 32, checkpoint.ljust(74)):
            return False
        if origin is not None and not s.says(s.w - 114, 57, origin, DIM):
            return False
        if confirmed is not None and not s.says(232, 57, confirmed.ljust(16)):
            return False
        if cursor is not None:
            # The caret is ten logical pixels below the specified character.
            x = (s.w - 576) // 2 + 12 * cursor
            row = s.top + 114 * s.scale
            start = 3 * (row * s.width + s.left + x * s.scale)
            width = 10 * s.scale
            if s.pixels[start : start + 3 * width] != bytes.fromhex(CYAN) * width:
                return False
        return True

    s = wait(vm.capture, matches, f"{draft!r}, {status!r}, {checkpoint!r}", timeout)
    return boot_label(s)


def counted(vm, backend, status, draft, method):
    before = len(backend.disk.log)
    vm.press("f6")
    unit = "character" if len(draft) == 1 else "characters"
    report = f"{COUNT}    {len(draft)} {unit} / 1 line    Checked locally ({method})"
    visible(vm, status, draft, report=report)
    operations = len(backend.disk.log) - before
    check(not operations, "Counting touched the volume")
    return {"characters": len(draft), "method": method, "media_operations": operations}
