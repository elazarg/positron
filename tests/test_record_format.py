"""The record store's media layout, wire framing and the fault-injecting disk."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from harness.devices import record_format as rf
from harness.devices.faultdisk import DiskError, FaultDisk, Held

STORE = 0x1122334455667788


def image_with(records: list[tuple[bytes, bytes]], slots: int = 8) -> bytearray:
    image = bytearray(rf.superblock(slots, STORE) + bytes(rf.image_bytes(slots) - rf.SECTOR))
    for slot, (ident, payload) in enumerate(records):
        start = rf.slot_sector(slot) * rf.SECTOR
        image[start:start + rf.RECORD_BYTES] = rf.record_area(STORE, slot + 1, ident, payload)
        at = rf.commit_sector(slot) * rf.SECTOR
        image[at:at + rf.SECTOR] = rf.commit_block(STORE, slot + 1, ident, payload)
    return image


def ident(n: int) -> bytes:
    return bytes([n]) * rf.ID_BYTES


class MediaTests(unittest.TestCase):
    def test_a_blank_store_scans_as_empty_and_healthy(self) -> None:
        found = rf.scan(bytes(image_with([])))
        self.assertEqual((found.state, found.tail, found.commits, found.anomalies), (0, 0, {}, []))
        self.assertEqual(found.store, {"slot_count": 8, "store_id": STORE})

    def test_committed_records_are_found_with_their_exact_bytes(self) -> None:
        records = [(ident(1), b""), (ident(2), b"x" * rf.MAX_PAYLOAD), (ident(3), b"abc")]
        image = bytes(image_with(records))
        found = rf.scan(image)
        self.assertEqual((found.state, found.tail), (0, 3))
        for slot, (key, payload) in enumerate(records):
            self.assertEqual(found.commits[slot]["id"], key)
            self.assertEqual(found.commits[slot]["seq"], slot + 1)
            self.assertEqual(found.payload(image, slot), payload)

    def test_a_record_without_a_commit_was_never_acknowledged(self) -> None:
        image = image_with([(ident(1), b"one")])
        start = rf.slot_sector(1) * rf.SECTOR
        image[start:start + rf.RECORD_BYTES] = rf.record_area(STORE, 2, ident(2), b"torn")
        found = rf.scan(bytes(image))
        self.assertEqual((found.state, found.tail, list(found.commits)), (0, 1, [0]))

    def test_a_commit_for_another_store_is_as_good_as_blank(self) -> None:
        image = image_with([(ident(1), b"one")])
        at = rf.commit_sector(1) * rf.SECTOR
        image[at:at + rf.SECTOR] = rf.commit_block(STORE + 1, 2, ident(2), b"old")
        found = rf.scan(bytes(image))
        self.assertEqual((found.state, found.tail), (0, 1))

    def test_each_kind_of_damage_is_named_and_quarantines_the_store(self) -> None:
        records = [(ident(n), bytes([n]) * 40) for n in range(1, 5)]

        def scan_after(change) -> rf.Scan:
            image = image_with(records)
            change(image)
            return rf.scan(bytes(image))

        def hole(image) -> None:
            at = rf.commit_sector(1) * rf.SECTOR
            image[at:at + rf.SECTOR] = bytes(rf.SECTOR)

        def corrupt(image) -> None:
            image[rf.slot_sector(2) * rf.SECTOR + rf.HEADER_BYTES] ^= 1

        def duplicate(image) -> None:
            start = rf.slot_sector(4) * rf.SECTOR
            image[start:start + rf.RECORD_BYTES] = rf.record_area(STORE, 5, ident(1), b"again")
            at = rf.commit_sector(4) * rf.SECTOR
            image[at:at + rf.SECTOR] = rf.commit_block(STORE, 5, ident(1), b"again")

        def misplaced(image) -> None:
            source = rf.commit_sector(0) * rf.SECTOR
            at = rf.commit_sector(5) * rf.SECTOR
            image[at:at + rf.SECTOR] = image[source:source + rf.SECTOR]

        found = scan_after(hole)
        self.assertEqual(found.anomalies, [(1, "hole")])
        self.assertEqual((found.tail, sorted(found.commits)), (4, [0, 2, 3]))
        found = scan_after(corrupt)
        self.assertEqual(found.anomalies, [(2, "corrupt-record")])
        self.assertEqual(found.quarantined_ids, {ident(3)})
        found = scan_after(duplicate)
        self.assertEqual(found.anomalies, [(0, "duplicate-id"), (4, "duplicate-id")])
        self.assertEqual(found.quarantined_ids, {ident(1)})
        found = scan_after(misplaced)
        self.assertEqual(found.anomalies, [(4, "hole"), (5, "misplaced")])
        for change in (hole, corrupt, duplicate, misplaced):
            self.assertEqual(scan_after(change).state, rf.STATE_QUARANTINED)

    def test_a_damaged_or_absent_superblock_is_no_store(self) -> None:
        image = image_with([(ident(1), b"one")])
        image[20] ^= 1
        self.assertEqual(rf.scan(bytes(image)).state, rf.STATE_NO_STORE)
        self.assertEqual(rf.scan(bytes(rf.image_bytes(4))).state, rf.STATE_NO_STORE)

    def test_mkfs_never_replaces_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "disk.img"
            store = rf.mkfs(path, 4)
            self.assertEqual(os.path.getsize(path), rf.image_bytes(4))
            self.assertEqual(rf.scan(path.read_bytes()).store["store_id"], store)
            with self.assertRaises(FileExistsError):
                rf.mkfs(path, 4)


class FrameTests(unittest.TestCase):
    def test_frames_survive_any_cut_of_the_stream(self) -> None:
        wire = b"".join(rf.reply(rf.OP_GET, rf.OK, tag, bytes([tag]) * tag) for tag in range(1, 6))
        for step in (1, 3, 7, len(wire)):
            reader, seen = rf.FrameReader(), []
            for offset in range(0, len(wire), step):
                seen += reader.feed(wire[offset:offset + step])
            self.assertEqual([frame.tag for frame in seen], [1, 2, 3, 4, 5])
            self.assertEqual(seen[4].body, b"\x05" * 5)
            self.assertEqual(reader.pending, 0)

    def test_a_damaged_frame_is_an_error_not_a_reply(self) -> None:
        wire = bytearray(rf.reply(rf.OP_PUT, rf.OK, 9, b"body"))
        wire[-1] ^= 1
        with self.assertRaises(rf.FrameError):
            rf.FrameReader().feed(bytes(wire))
        with self.assertRaises(rf.FrameError):
            rf.FrameReader().feed(rf.request(rf.OP_PUT, 9))  # a request is not a reply

    def test_receipts_and_status_round_trip(self) -> None:
        receipt = rf.Receipt(ident(7), 3, STORE, 5, rf.sha256(b"hello"))
        self.assertEqual(rf.Receipt.unpack(receipt.pack()), receipt)
        stat = rf.unpack_stat(rf.STAT.pack(STORE, 2, rf.STATE_QUARANTINED, rf.VIRTIO_BLK_F_FLUSH,
                                           8, 3, 2, 1, 0, rf.MAX_PAYLOAD, 33))
        self.assertEqual(stat["state_names"], ["quarantined"])
        self.assertTrue(stat["flush_negotiated"])
        self.assertEqual(stat["store_id"], f"{STORE:016x}")


class FaultDiskTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "disk.img"
        self.path.write_bytes(bytes(8 * rf.SECTOR))

    def disk(self, volatile: bool = True) -> FaultDisk:
        disk = FaultDisk(self.path, volatile=volatile)
        self.addCleanup(disk.close)
        return disk

    def test_an_unflushed_write_is_readable_and_lost_with_the_cache(self) -> None:
        disk = self.disk()
        disk.write(512, b"A" * 512)
        self.assertEqual(disk.read(512, 4), b"AAAA")
        self.assertEqual(self.path.read_bytes()[512:516], bytes(4))
        self.assertEqual(disk.lose_cache()["writes"], 1)
        self.assertEqual(disk.read(512, 4), bytes(4))

    def test_a_flushed_write_survives(self) -> None:
        disk = self.disk()
        disk.write(1024, b"B" * 512)
        disk.flush()
        self.assertEqual(disk.lose_cache()["writes"], 0)
        self.assertEqual(self.path.read_bytes()[1024:1028], b"BBBB")

    def test_write_through_keeps_what_a_volatile_cache_loses(self) -> None:
        disk = self.disk(volatile=False)
        disk.write(0, b"C" * 512)
        disk.lose_cache()
        self.assertEqual(self.path.read_bytes()[:4], b"CCCC")
        self.assertEqual(disk.settings()["unflushed_writes_at_power_loss"], "kept")

    def test_an_injected_error_is_not_applied_and_is_logged(self) -> None:
        disk = self.disk()
        disk.arm([{"op": "write", "index": 1, "action": "error"}])
        disk.write(0, b"D" * 512)
        with self.assertRaises(DiskError):
            disk.write(512, b"E" * 512)
        disk.flush()
        self.assertEqual(self.path.read_bytes()[:1024], b"D" * 512 + bytes(512))
        self.assertEqual(disk.log[2]["result"], "error injected, not applied")

    def test_a_hold_before_leaves_the_request_unapplied_and_after_applies_it(self) -> None:
        disk = self.disk()
        disk.write(0, b"F" * 512)
        disk.arm([{"op": "flush", "index": 0, "action": "hold", "when": "before"}])
        with self.assertRaises(Held):
            disk.flush()
        self.assertTrue(disk.held_event.is_set())
        with self.assertRaises(Held):
            disk.read(0, 512)  # a held disk answers nothing further
        disk.lose_cache()
        self.assertEqual(self.path.read_bytes()[:4], bytes(4))

        disk.restore_power()
        disk.write(0, b"G" * 512)
        disk.arm([{"op": "flush", "index": 0, "action": "hold", "when": "after"}])
        with self.assertRaises(Held):
            disk.flush()
        self.assertEqual(disk.held["result"], "applied, answer withheld")
        disk.lose_cache()
        self.assertEqual(self.path.read_bytes()[:4], b"GGGG")

    def test_a_rule_that_cannot_be_matched_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.disk().arm([{"op": "erase", "index": 0, "action": "error"}])
        with self.assertRaises(ValueError):
            self.disk().arm([{"op": "write", "index": 0, "action": "hold"}])


if __name__ == "__main__":
    unittest.main()
