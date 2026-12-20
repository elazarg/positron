"""Adapters loaded into the tab's Python runtime. The editor supplies its window."""

import json
import sys
from dataclasses import asdict
from uuid import uuid4

from harness.counts import REPORT, keep_report, progress
from harness.keep import Keep
from harness.monitor.workspace import cancelled, report
from harness.workspace import Offer, Workspace

if sys.platform == "emscripten":
    from pyodide.ffi import JsException
else:
    JsException = OSError  # The offline adapter tests supply a Python store.

AREAS = {"Browser storage": "localStorage", "Tab storage": "sessionStorage"}
NAMES = {name: name for name in AREAS}
PREFIX = "positron.note.v1."


class WebStorage:
    def __init__(self, window, name):
        self.area = getattr(window, AREAS[name])
        self.reopen = AREAS[name] == "localStorage"

    def probe(self):
        area = self.area
        head = 0
        try:
            for i in range(area.length):
                key = area.key(i)
                if isinstance(key, str) and key.startswith(PREFIX):
                    suffix = key[len(PREFIX) :]
                    if len(suffix) == 8 and suffix.isascii() and suffix.isdigit():
                        head = max(head, int(suffix))
            probe = PREFIX + uuid4().hex
            try:
                area.setItem(probe, "test")
            except JsException:
                return Offer(
                    head,
                    None,
                    0,
                    "Read only. Check space and site permissions.",
                    reopen=self.reopen,
                )
            try:
                if area.getItem(probe) != "test":
                    raise ValueError("Storage probe mismatch")
            finally:
                area.removeItem(probe)
        except (JsException, ValueError) as exc:
            raise OSError("Browser storage probe failed") from exc
        # The successful probe establishes no lower bound on remaining quota.
        return Offer(
            head,
            None,
            None if head < 99999999 else 0,
            "Read and write checked",
            reopen=self.reopen,
        )

    def read(self, revision):
        try:
            value = self.area.getItem(f"{PREFIX}{revision:08d}")
        except JsException as exc:
            raise OSError("Storage read failed") from exc
        if not isinstance(value, str):
            raise FileNotFoundError("Revision missing")
        return value.encode()

    def put(self, revision, data):
        # The browser holds the same Web Lock across probe, put and readback.
        key = f"{PREFIX}{revision:08d}"
        try:
            if isinstance(self.area.getItem(key), str):
                raise FileExistsError("Revision already exists")
            self.area.setItem(key, data.decode())
        except JsException as exc:
            raise OSError(str(exc)) from exc

    def close(self):
        self.area = None


class BrowserWorkspace:
    """Small JSON boundary between the document and its local operator."""

    def __init__(self, window):
        self.window = window
        self.workspace = Workspace()

    def count(self, text):
        plan, counts = self.workspace.statistics.measure(text.encode())
        return json.dumps({"source": plan.target, **asdict(counts)})

    def preview(self, size, verified="", activity=""):
        """Typing supplies only the UTF-8 byte count. Never probe on a keystroke."""
        w = self.workspace
        current = w.deferred or w.pending
        counting = current is not None and current.product == REPORT
        reason = ""
        if w.deferred:
            reason = progress(w.deferred) if counting else w.deferred.reason
        return json.dumps(
            {
                "report": asdict(
                    report(
                        size,
                        workspace=w,
                        names=NAMES,
                        verified=verified,
                        activity=activity,
                        hint="Space depends on the browser’s quota.",
                    )
                ),
                "plan": asdict(w.plan(size)),
                "pending": w.pending is not None,
                "queued": next(iter(w.deferred.stores)) if w.deferred else None,
                "counting": counting,
                "reason": reason,
                "stores": {
                    name: asdict(w.offers[name])
                    if name in w.offers
                    else {"error": w.failures[name]}
                    for name in w.stores
                },
            }
        )

    def dispatch(self, action, name, text, revision=None):
        w = self.workspace
        item, error, message = None, "", ""
        try:
            if (
                w.deferred
                and action not in ("resume", "cancel")
                and not (
                    action in ("attach", "detach") and name not in w.deferred.stores
                )
            ):
                raise ValueError("Finish or cancel the queued copy first")
            if action == "attach":
                w.attach(name, WebStorage(self.window, name))
            elif action == "detach":
                w.detach(name)
            elif action == "refresh":
                w.refresh()
            elif action == "save":
                item = w.save(text.encode(), expected=name)
            elif action == "check":
                item = w.reconcile()
            elif action in ("keep", "keep-counts", "resume"):
                if action != "resume":
                    if name not in w.stores:
                        raise ValueError("Attach storage first")
                    reopen = AREAS[name] == "localStorage"
                    if action == "keep-counts":
                        keep_report(w, text.encode(), name, reopen=reopen)
                    else:
                        Keep(w, text.encode(), (name,), reopen=reopen)
                job = w.deferred
                if job is None:
                    raise ValueError("No queued copy")
                item = job.advance()
                if not item:
                    message = progress(job) if job.product == REPORT else job.reason
            elif action == "cancel" and w.deferred:
                counting = w.deferred.product == REPORT
                w.deferred.cancel()
                message = cancelled(counting=counting, pending=w.pending)
            elif action == "open":
                item = w.load(name, revision)
            else:
                raise ValueError("Unknown command")
        except (JsException, OSError, RuntimeError, ValueError) as exc:
            # Includes DOM exceptions from permission checks or an exhausted quota.
            error = str(exc)
        result = {"error": error, "snapshot": None, "message": message}
        if item:
            result["snapshot"] = {
                "source": item.source,
                "revision": item.revision,
                "text": item.data.decode(),
                "counts": item.product == REPORT,
            }
        return json.dumps(result)
