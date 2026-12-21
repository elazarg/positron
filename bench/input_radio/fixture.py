"""Simulated USB Bluetooth function. The mouse and firmware remain real guest devices."""

import threading
import time

from bench.ble_usb import Controller
from bench.input_lab.peer import Peer


class Radio(Controller):
    def run(self):
        self.worker = threading.current_thread()
        Peer.run(self)

    def __init__(self, sock, revision=None, firmware=None):
        super().__init__(sock, revision, firmware)
        self.done = self.unplugging = False
        self.lock = threading.RLock()
        self.configured = threading.Event()
        self.failure = None

    def send(self, kind, data=b"", seq=0):
        with self.lock:
            super().send(kind, data, seq)

    def flush(self):
        # The central may enqueue ATT while an empty USB IN request is
        # already timing out. Only deliver queued ACL on the USB worker's
        # next transaction. Connection interrupts remain asynchronous.
        if threading.current_thread() is self.worker or self.events:
            with self.lock:
                super().flush()

    def handle(self):
        super().handle()
        if self.config:
            self.configured.set()

    def command(self, p):
        if p[:2] == b"\x03\x0c":
            self.advertising = False
        super().command(p)

    def wait(self, condition, seconds=10):
        deadline = time.monotonic() + seconds
        while not condition():
            if self.failure:
                raise self.failure
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"No radio progress. USB {self.stats}, queued ACL {len(self.acl)}, pending IN {len(self.receives)}"
                )
            time.sleep(0.001)
