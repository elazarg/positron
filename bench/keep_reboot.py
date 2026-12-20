"""Interrupt the real Linux workspace and recover it on another guest boot."""

import argparse
import json
import tempfile
from hashlib import sha256
from pathlib import Path

from bench.linux import cold, keep_guest

BASE = "8c6d54b7720bc80707f4a89bb597a68e0360e304"
CURRENT = (
    "waiting",
    "issued",
    "published",
    "conflict",
    "cancelled",
    "verified",
    "moved",
    "substitute",
)
TRIALS = (
    ("baseline", "published"),
    ("baseline", "moved"),
    ("upgrade", "moved"),
    *(("current", cut) for cut in CURRENT),
)
SYSTEM = ("kernel", "python", "sqlite")


def require(condition, why):
    if not condition:
        raise ValueError(why)


def phases(version, cut):
    yield "prepare"
    if cut in ("moved", "substitute"):
        yield cut
    if cut != "moved" or version != "current":
        yield "resume"
    yield "audit"


def check_results(version, cut, events):
    """Score the observations independently of the guest's own status text."""
    require(list(events) == list(phases(version, cut)), "Incomplete restart sequence")
    start = events["prepare"]
    require(
        start["cut"] == cut and start["inode"] and start["fsid"], "Wrong disk or cut"
    )
    issued = cut in ("issued", "conflict", "published")
    if issued:
        require(start["issued"] == 1, "Expected the first slot")
    else:
        require(
            start["recorded"] == (cut not in ("cancelled", "verified")),
            "Wrong journal state",
        )
    restore = cut not in ("cancelled", "verified")
    expected = (
        []
        if cut in ("issued", "cancelled")
        else ["other" if cut == "conflict" else "selected"]
    )
    review = cut in ("issued", "conflict")
    observations = []
    for phase, event in list(events.items())[1:]:
        different_device = event["device"] != start["device"]
        different_volume = event["fsid"] != start["fsid"]
        require(
            different_device == (phase == "moved")
            and different_volume == (phase == "substitute")
            and event["inode"] == start["inode"],
            "Unexpected disk or directory identity",
        )
        waiting = phase == "substitute" or (phase == "moved" and version != "current")
        audit = phase == "audit"
        create = not audit and not waiting and cut in ("waiting", "moved", "substitute")
        if waiting:
            status = "waiting"
        elif audit or not restore:
            status = "idle"
        else:
            status = {"issued": "missing", "conflict": "conflict"}.get(cut, "verified")
        require(
            event["result"] == status and event["active"] == waiting,
            "Unexpected decision",
        )
        require(
            event["restored"] == (review if audit else restore)
            and event["review"] == review
            and event["attempted"] == (1 if issued and not audit else None),
            "Wrong recovered request",
        )
        require(
            event["versions"] == ([] if waiting else expected), "Wrong revision bytes"
        )
        require(event["puts"] == ([1] if create else []), "Unexpected write")
        read = create or (not audit and cut in ("published", "conflict"))
        require(event["reads"] == ([1] if read else []), "Wrong readback")
        if version == "current":
            require(
                event["staging"] == 0 and event["selected_links"] == 0,
                "Temporary name survived",
            )
        observations.append(
            {
                "phase": phase,
                "device_changed": different_device,
                "filesystem_changed": different_volume,
                **{
                    k: event[k]
                    for k in (
                        "restored",
                        "result",
                        "puts",
                        "reads",
                        "versions",
                        "review",
                        "staging",
                        "selected_links",
                    )
                },
            }
        )
    return {
        "version": version,
        "cut": cut,
        "boots": len(events),
        "same_inode": True,
        "observations": observations,
    }


def run(kernel, accelerators):
    seen = set()
    system = None
    records = []
    images, hashes = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, revision in (("baseline", BASE), ("current", None)):
            image = cold.initramfs(revision)
            images[name] = root / f"{name}.cpio"
            images[name].write_bytes(image)
            hashes[name] = sha256(image).hexdigest()
        for accel in accelerators:
            for version, cut in TRIALS:
                events = {}
                with tempfile.TemporaryDirectory(dir=tmp) as path:
                    work = Path(path)
                    cold.mkdisk(work / "state.raw")
                    if cut in ("moved", "substitute"):
                        cold.mkdisk(work / "empty.raw")
                    for phase in phases(version, cut):
                        original = version == "baseline" or (
                            version == "upgrade" and phase == "prepare"
                        )
                        initrd = images["baseline" if original else "current"]
                        event = cold.boot(
                            work,
                            kernel,
                            initrd,
                            accel,
                            phase,
                            cut,
                            keep_guest.PREFIX.encode(),
                        )
                        boot = event.pop("boot")
                        require(
                            boot and boot not in seen, "Expected a fresh Linux boot"
                        )
                        seen.add(boot)
                        this = {k: event.pop(k) for k in SYSTEM}
                        if system is None:
                            system = this
                        require(system == this, "Unexpected guest environment change")
                        events[phase] = event
                records.append({"accel": accel, **check_results(version, cut, events)})
    return {
        "baseline": BASE,
        "system": system,
        "kernel_sha256": sha256(kernel.read_bytes()).hexdigest(),
        "initramfs_sha256": hashes,
        "distinct_boots": len(seen),
        "cases": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--kernel",
        type=Path,
        required=True,
        help="readable x86-64 Linux image with built-in virtio block and ext4",
    )
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    accelerators = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    record = run(args.kernel.resolve(strict=True), accelerators)
    text = json.dumps(record, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
