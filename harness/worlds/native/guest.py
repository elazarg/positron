"""Optional RV64 storage through the records world's existing wire protocol."""

import os
import socket
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from bench.record_client import CableTransport, Closed
from harness.devices import record_format as rf
from harness.workspace import Offer
from harness.worlds import records


def identifier(revision):
    return b"PXNOTE01" + revision.to_bytes(8, "little")


def prepare(path: Path):
    """Use a dedicated record image. Never reformat an existing file."""
    path = path.absolute()
    if "," in str(path):
        raise ValueError("Use an image path without commas")
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            new = Path(tmp) / "empty"
            rf.mkfs(new, 256)
            new.chmod(0o600)
            os.link(new, path)
    if not path.is_file() or path.is_symlink():
        raise ValueError("Select a regular record image")
    with path.open("rb") as f:
        header = rf.parse_superblock(f.read(rf.SECTOR))
    if not header or path.stat().st_size != rf.image_bytes(header["slot_count"]):
        raise ValueError("Expected a POSITRON record image")
    return header["store_id"]


class Records:
    """The VM owns the block queue. Only the guest reads or writes records."""

    def __init__(self, path: Path):
        self.store_id = prepare(path)
        self.image = path.absolute()
        self.identity = self.image.lstat()
        self.tag = 0
        self.reader = rf.FrameReader(max_body=rf.RECEIPT_BYTES + rf.MAX_PAYLOAD)
        self.boot_id = int.from_bytes(os.urandom(8), "little")
        with ExitStack() as stack, socket.socket() as listener:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(10)
            world = records.RecordsWorld.launch(
                tmp / "boot",
                cable_port=listener.getsockname()[1],
                drive_args=records.file_drive(path),
                boot_id=self.boot_id,
            )
            stack.callback(world.close)
            world.begin_service()
            cable, _ = listener.accept()
            stack.callback(cable.close)
            self.transport = CableTransport(
                cable, records.MANIFEST["network"]["tcp_port"]
            )
            self.resources = stack.pop_all()

    def close(self):
        self.resources.close()

    def request(self, op, body=b""):
        self.tag += 1
        deadline = time.monotonic() + 10
        try:
            self.transport.send(rf.request(op, self.tag, body))
            while time.monotonic() < deadline:
                for frame in self.reader.feed(
                    self.transport.recv(deadline - time.monotonic())
                ):
                    if frame.tag < self.tag:
                        continue  # A previous timed-out request.
                    if frame.tag != self.tag or frame.op != op:
                        raise OSError("Unmatched record reply")
                    if frame.status != rf.OK and not (
                        op == rf.OP_PUT and frame.status == rf.DUPLICATE
                    ):
                        raise OSError(
                            f"Record service returned {rf.STATUS_NAMES.get(frame.status, frame.status)}"
                        )
                    return frame.body
        except Closed as exc:
            raise OSError("Record service disconnected") from exc
        raise TimeoutError("Record service did not reply")

    def probe(self):
        stat = rf.unpack_stat(self.request(rf.OP_STAT))
        if (
            int(stat["store_id"], 16) != self.store_id
            or int(stat["boot_id"], 16) != self.boot_id
        ):
            raise OSError("Unexpected record service")
        if (
            stat["state"]
            or not stat["flush_negotiated"]
            or stat["tail"] != stat["committed"]
        ):
            raise OSError("Record service cannot confirm a clean, flushable store")
        try:
            reopen = os.path.samestat(self.identity, self.image.lstat())
        except OSError:
            reopen = False
        return Offer(
            stat["committed"],
            stat["max_payload"],
            stat["slot_count"] - stat["committed"],
            "RV64 record service replied with flush enabled",
            reopen=reopen,
        )

    def verify(self, revision, receipt, data):
        expected = rf.Receipt(
            identifier(revision), revision, self.store_id, len(data), rf.sha256(data)
        )
        if rf.Receipt.unpack(receipt) != expected:
            raise OSError("Revision or digest mismatch")

    def read(self, revision):
        reply = self.request(rf.OP_GET, identifier(revision))
        data = reply[rf.RECEIPT_BYTES :]
        self.verify(revision, reply[: rf.RECEIPT_BYTES], data)
        return data

    def put(self, revision, data):
        receipt = self.request(rf.OP_PUT, identifier(revision) + data)
        self.verify(revision, receipt, data)
