"""Project public HID fixtures and two local report descriptors into field tables.

This optional collection step reads descriptor files, never device events.
Normal replay has no external dependencies.
"""

import argparse
import ast
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

SOURCES = {
    "test_multitouch.py": "7ac3be6a24fbf69e4e2705af71d242be4ebd27da0d2b293e15ad1ead5e4fd10f",
    "test_mouse.py": "677315962aa35cde87b2b03da336b50e0c115a0b8216e3cc026624bc67c0e9c6",
    "test_gamepad.py": "24f00e09233dc195ce28ace4edef20abf7795ed53f628351ad5bcc44edd81906",
}
APPLICATIONS = {
    "test_multitouch.py": {0xD0005: "pad", 0xD0004: "screen"},
    "test_mouse.py": {0x10002: "mouse"},
    "test_gamepad.py": {0x10004: "game", 0x10005: "game"},
}
PREDATOR = "06CB:CD41"
THINKPAD = "2C2F:0028"
THINKPAD_SHA256 = "8ba9c529ec899a7c845872620f0f73a3b981656893e118c5e6c9c2d4752f3f94"
PUBLISHED = Path(__file__).resolve().parents[1] / "results/x86-touch/predator.json"


def examples(source):
    """Extract literal fixtures only. Never import or execute the Linux tests."""
    for cls in ast.parse(source).body:
        if not isinstance(cls, ast.ClassDef):
            continue
        if cls.name.startswith("Test"):
            for arg in ast.walk(cls):
                if (
                    isinstance(arg, ast.keyword)
                    and arg.arg == "rdesc"
                    and isinstance(arg.value, ast.Constant)
                    and isinstance(arg.value.value, str)
                ):
                    yield cls.name, bytes.fromhex(arg.value.value)
        for item in cls.body:
            if (
                isinstance(item, ast.Assign)
                and getattr(item.targets[0], "id", "") == "report_descriptor"
            ):
                yield cls.name, bytes(ast.literal_eval(item.value))


def project(name, raw, applications):
    from hidtools.hid import ReportDescriptor

    descriptor = ReportDescriptor.from_bytes(list(raw))
    for report in descriptor.input_reports.values():
        kind = applications.get(report.application)
        if not kind:
            continue
        # Input offsets include the report ID if present. Keep scalar data
        # fields, excluding padding, arrays, feature and output reports.
        rows = [
            [
                s.start,
                s.size,
                s.logical_min,
                s.logical_max,
                int(bool(s.type & 4)),
                s.usage,
            ]
            for s in report.fields
            if s.type & 3 == 2 and s.count == 1
        ]
        if rows:
            yield [name, kind, report.report_ID, report.size, rows]


def collect(linux, predator, thinkpad):
    if version("hid-tools") != "0.12":
        raise ValueError("Use hid-tools 0.12 for collection")
    reports = []
    for filename, digest in SOURCES.items():
        source = (linux / filename).read_bytes()
        if hashlib.sha256(source).hexdigest() != digest:
            raise ValueError(f"Expected Linux v6.18 {filename}")
        for name, raw in examples(source):
            reports.extend(project(name, raw, APPLICATIONS[filename]))
    record = json.loads(PUBLISHED.read_text())["device"]
    if (
        len(predator) != record["report_descriptor_bytes"]
        or hashlib.sha256(predator).hexdigest() != record["report_descriptor_sha256"]
    ):
        raise ValueError(
            "Predator report descriptor differs from the physical recording"
        )
    if hashlib.sha256(thinkpad).hexdigest() != THINKPAD_SHA256:
        raise ValueError("Expected the 499-byte Linux 2C2F:0028 descriptor")
    for name, raw in [(PREDATOR, predator), (THINKPAD, thinkpad)]:
        (pad,) = project(name, raw, {0xD0005: "pad"})
        reports.append(pad)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "linux", type=Path, help="v6.18 tools/testing/selftests/hid/tests"
    )
    parser.add_argument("predator", type=Path, help="raw HID report descriptor")
    parser.add_argument("thinkpad", type=Path, help="raw HID report descriptor")
    args = parser.parse_args()
    for row in collect(
        args.linux, args.predator.read_bytes(), args.thinkpad.read_bytes()
    ):
        print(json.dumps(row, separators=(",", ":")))


if __name__ == "__main__":
    main()
