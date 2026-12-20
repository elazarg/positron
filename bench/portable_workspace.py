"""Compare one worker with Linux, an RV64 provider and an offline Chrome tab."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from threading import Thread

from bench.keep_replay import EXPECTED, check, replay
from harness.worlds import tab
from harness.worlds.native import connect
from worlds.tab.storage import PREFIX


def native(name, path):
    store = connect(name, path)
    run = replay(store)
    fresh = connect(name, path)
    try:
        if name == "vm":
            check(
                store.boot_id != fresh.boot_id and store.store_id == fresh.store_id,
                "Expected a fresh boot of the original disk",
            )
            run["guest_boots"] = 2
        check(fresh.probe().head == 1 and fresh.read(1) == EXPECTED, "Reopen failed")
        run["reopened"] = True
        return run
    finally:
        fresh.close()


def queue_copy(page):
    """Exhaust storage in this disposable tab and let the timer resume a copy."""
    from playwright.sync_api import expect

    page.locator("#session .toggle").click()
    expect(page.locator("#session .keep")).to_be_enabled()
    text = "Offline snapshot"
    draft = page.locator("#draft")
    draft.fill(text)
    # Fill to the actual quota, leaving no space even for a probe.
    page.evaluate("""() => {
      let lo = 0, hi = 16 * 1024 * 1024;
      while (hi - lo > 1) {
        const mid = Math.floor((hi + lo) / 2);
        try { sessionStorage.setItem("filler", "x".repeat(mid)); lo = mid; }
        catch (e) { if (e.name !== "QuotaExceededError") throw e; hi = mid; }
      }
    }""")
    keep = page.locator("#session .keep")
    keep.click()
    expect(keep).to_have_text("Cancel copy")
    expect(page.locator("#route")).to_have_text("Recheck tab storage")
    draft.fill("Newer draft")
    draft.evaluate("d => d.setSelectionRange(2, 6)")
    page.evaluate("sessionStorage.removeItem('filler')")
    expect(page.locator("#feedback")).to_contain_text("earlier draft", timeout=10000)
    expect(page.locator("#state")).to_have_text("In memory")
    expect(draft).to_have_value("Newer draft")
    check(
        draft.evaluate("d => [d.selectionStart, d.selectionEnd]") == [2, 6],
        "Lost the selection",
    )
    check(
        page.evaluate("Object.fromEntries(Object.entries(sessionStorage))")
        == {PREFIX + "00000001": text},
        "Incorrect deferred snapshot",
    )
    return {
        "quota_wait": True,
        "automatic_recheck": True,
        "selection_preserved": True,
        "newer_edit_unsaved": True,
    }


def chrome(browser, files):
    from playwright.sync_api import expect

    context = browser.new_context()
    requests, errors = [], []
    context.on("request", lambda r: requests.append((r.method, r.url)))
    context.on("weberror", lambda e: errors.append(str(e.error)))
    files = dict(files)
    # Only the test server offers the fixture. Both documents load the same runtime.
    files["replay.html"] = b"""<!doctype html><link rel="icon" href="data:,">
        <script src="pyodide.js"></script><script src="runtime.js"></script>"""
    port = 0

    def load(fixture=False):
        nonlocal port
        context.set_offline(False)
        page = context.new_page()
        with tab.server(files, port) as http:
            port = http.server_port
            url = f"http://127.0.0.1:{port}/"
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            try:
                page.goto(url + ("replay.html" if fixture else ""))
                if fixture:
                    page.evaluate("async () => { window.vm = await loadWorkspace(); }")
                else:
                    expect(page.locator("#feedback")).to_have_text(
                        "Ready to write", timeout=30000
                    )
                check(
                    all(m == "GET" and u.startswith(url) for m, u in requests),
                    "Unexpected page request",
                )
                requests.clear()
            finally:
                http.shutdown()
                thread.join()
        context.set_offline(True)
        return page

    try:
        first = load(fixture=True)
        # Reuse the real storage binding and the same Web Lock as the editor.
        source = (
            (tab.ROOT / "bench/keep_replay.py").read_text()
            + """
from js import window
json.dumps(replay(WebStorage(window, 'Browser storage'), WebStorage(window, 'Tab storage')))
"""
        )
        result = json.loads(
            first.evaluate(
                """code =>
            navigator.locks.request('positron.note.v1', () => vm.runPython(code))""",
                source,
            )
        )
        expected = {PREFIX + "00000001": EXPECTED.decode()}
        for area in ("local", "session"):
            check(
                first.evaluate(f"Object.fromEntries(Object.entries({area}Storage))")
                == expected,
                "Wrong storage contents",
            )
        check(not requests, "Offline replay made a request")
        first.close()
        fresh = load()
        check(fresh.evaluate("sessionStorage.length") == 0, "Tab-only revision leaked")
        fresh.locator("#browser .toggle").click()
        fresh.locator("#browser .load").click()
        expect(fresh.locator("#draft")).to_have_value(EXPECTED.decode())
        result["reopened"] = True
        result["editor"] = queue_copy(fresh)
        check(
            fresh.evaluate("Object.fromEntries(Object.entries(localStorage))")
            == expected,
            "Tab copy changed the browser history",
        )
        check(not requests and not errors, str(errors) or "Unexpected offline request")
        result.update(
            chrome=browser.version, offline_requests=len(requests), fresh_tab_empty=True
        )
        return result
    finally:
        context.close()


def run(executable):
    from playwright.sync_api import sync_playwright

    files = tab.assets()
    old = json.loads((tab.ROOT / "bench/results/workspace/keep.json").read_text())
    digest = hashlib.sha256(files["ganglion.py"]).hexdigest()
    check(digest == old["worker_sha256"], "Worker changed")
    with tempfile.TemporaryDirectory() as tmp:
        folder = native("folder", Path(tmp) / "folder")
        guest = native("vm", Path(tmp) / "guest.img")
    with sync_playwright() as api:
        browser = api.chromium.launch(executable_path=executable, chromium_sandbox=True)
        try:
            web = chrome(browser, files)
        finally:
            browser.close()
    check(
        folder["decisions"] == guest["decisions"] == web["decisions"],
        "Decision mismatch",
    )
    return {"worker_sha256": digest, "folder": folder, "rv64": guest, "browser": web}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", default=shutil.which("google-chrome"))
    print(json.dumps(run(parser.parse_args().chrome), indent=2))
