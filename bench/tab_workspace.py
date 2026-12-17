"""Exercise the workspace in real Chrome with a temporary profile and no live host."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from threading import Thread

from harness.worlds import tab


def check(condition, message):
    if not condition:
        raise ValueError(message)


def exercise(browser, screenshot=None):
    from playwright.sync_api import expect

    files = tab.assets()
    context = browser.new_context(viewport={"width": 1152, "height": 760})
    requests, errors, digests = [], [], []
    context.on("request", lambda r: requests.append((r.method, r.url)))
    context.on("weberror", lambda error: errors.append(str(error.error)))
    port = 0
    target = hashlib.sha256(
        (tab.ROOT / "harness/workspace.py").read_bytes()
    ).hexdigest()

    def load(page=None):
        nonlocal port
        context.set_offline(False)
        with tab.server(files, port) as http:
            port = http.server_port
            origin = f"http://127.0.0.1:{port}/"
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            try:
                if page is None:
                    page = context.new_page()
                with page.expect_response(origin + "workspace.py") as source:
                    page.goto(origin)
                expect(page.locator("#feedback")).to_have_text(
                    "Ready to write", timeout=30000
                )
                digests.append(hashlib.sha256(source.value.body()).hexdigest())
                check(digests[-1] == target, "Unexpected operator source")
                check(
                    all(
                        method == "GET" and url.startswith(origin)
                        for method, url in requests
                    ),
                    "Unexpected resource request",
                )
                requests.clear()
            finally:
                http.shutdown()
                thread.join()
        context.set_offline(True)
        return page

    def offline():
        check(not requests, "The page attempted a request while offline")
        check(not errors, str(errors))

    def storage(page, area):
        return page.evaluate(f"Object.fromEntries(Object.entries({area}Storage))")

    page = load()
    note = (
        "Field notes  /  17 December\n\n"
        "The server is off. I can still write in this tab and save a revision in the browser.\n\n"
        "עץ זית  ·  Olive tree 🌿\n"
    )
    key = "positron.note.v1.00000001"
    draft = page.locator("#draft")
    draft.fill(note)
    page.locator("#stats").click()
    expect(page.locator("#result")).to_have_text(
        f"Local · {len(note)} characters · {len(note.splitlines())} lines"
    )
    expect(page.locator("#route")).to_have_text("Attach storage")
    check(
        not storage(page, "local") and not storage(page, "session"), "Unrequested write"
    )
    draft.evaluate("d => d.setSelectionRange(1, 5)")
    page.locator("#browser .toggle").click()
    expect(page.locator("#route")).to_have_text("Browser storage")
    check(
        draft.evaluate("d => [d.selectionStart,d.selectionEnd]") == [1, 5],
        "Lost selection",
    )
    page.keyboard.press("Control+s")
    expect(page.locator("#state")).to_have_text("Verified · Browser · r1")
    check(storage(page, "local") == {key: note}, "Incorrect local revision")
    expect(page.locator(".px-monitor")).to_have_attribute("data-tone", "confirmed")
    if screenshot:
        page.screenshot(path=screenshot)
    page.locator("#session .toggle").click()
    expect(page.locator("#route")).to_have_text("Tab storage")
    expect(page.locator("#state")).to_have_text("Verified · Browser · r1")
    for width in (320, 390, 940):
        page.set_viewport_size({"width": width, "height": 830})
        check(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
            "Workspace overflow",
        )
        expect(page.locator(".px-monitor")).to_be_in_viewport()
    page.set_viewport_size({"width": 1152, "height": 760})
    other = note + "This line belongs to just this tab."
    draft.fill(other)
    expect(page.locator("#result")).to_be_empty()
    page.locator("#save").click()
    expect(page.locator("#state")).to_have_text("Verified · Tab only · r1")
    check(storage(page, "session") == {key: other}, "Incorrect tab revision")
    page.locator("#session .toggle").click()
    expect(page.locator("#route")).to_have_text("Browser storage")
    expect(draft).to_have_value(other)
    page.locator("#browser .load").click()
    expect(draft).to_have_value(note)
    offline()

    # Keep the tab but replace the document and its interpreter.
    load(page)
    page.locator("#session .toggle").click()
    page.locator("#session .load").click()
    expect(draft).to_have_value(other)
    offline()
    page.close()

    # A new top-level tab sees the browser revision and has no session revision.
    fresh = load()
    check(not storage(fresh, "session"), "Session data appeared in a new tab")
    fresh.locator("#browser .toggle").click()
    fresh.locator("#browser .load").click()
    expect(fresh.locator("#draft")).to_have_value(note)
    fresh.locator("#session .toggle").click()
    expect(fresh.locator("#route")).to_have_text("Tab storage")

    # Leave room for the tiny probe but too little for the new revision.
    # Only this disposable tab is filled. No quota value is assumed.
    fresh.evaluate("""() => {
      let lo = 0, hi = 16 * 1024 * 1024;
      while (hi - lo > 1) {
        const mid = Math.floor((hi + lo) / 2);
        try { sessionStorage.setItem('filler', 'x'.repeat(mid)); lo = mid; }
        catch (e) { if (e.name !== 'QuotaExceededError') throw e; hi = mid; }
      }
      sessionStorage.setItem('filler', 'x'.repeat(lo - 256));
    }""")
    longer = "q" * 2048
    fresh.locator("#draft").fill(longer)
    fresh.locator("#save").click()
    expect(fresh.locator("#save")).to_have_text("Check save")
    expect(fresh.locator("#state")).to_have_text("Save unverified")
    expect(fresh.locator("#route")).to_have_text("Check save")
    expect(fresh.locator(".px-monitor")).to_have_attribute("data-tone", "attention")
    expect(fresh.locator("#feedback")).to_contain_text("Storage full")
    fresh.locator("#save").click()
    expect(fresh.locator("#feedback")).to_contain_text("No matching revision")
    expect(fresh.locator("#draft")).to_have_value(longer)
    check(storage(fresh, "local") == {key: note}, "Retried on the other store")
    fresh.evaluate("sessionStorage.removeItem('filler')")
    check(not storage(fresh, "session"), "Failed save published a revision")
    fresh.locator("#save").click()
    expect(fresh.locator("#state")).to_have_text("Verified · Tab only · r1")
    check(storage(fresh, "session") == {key: longer}, "Retry failed")
    offline()

    # Hold the shared lock until both tabs have requested adjacent revisions.
    fresh.locator("#session .toggle").click()
    expect(fresh.locator("#route")).to_have_text("Browser storage")
    peer = load()
    peer.locator("#browser .toggle").click()
    expect(peer.locator("#route")).to_have_text("Browser storage")
    fresh.evaluate("""() => new Promise(ready => {
        navigator.locks.request('positron.note.v1', () => new Promise(release => {
            window.release = release;
            ready(true);
        }));
    })""")
    for count, writer in enumerate((fresh, peer), 1):
        writer.locator("#draft").fill(f"Draft {count}")
        writer.locator("#save").click()
        writer.wait_for_function(
            "async n => (await navigator.locks.query()).pending.length === n",
            arg=count,
            timeout=5000,
        )
    expect(fresh.locator("#state")).to_have_text("Saving revision…")
    fresh.locator("#draft").fill("Newer edit")
    fresh.evaluate("window.release()")
    expect(peer.locator("#state")).to_have_text("Verified · Browser · r3")
    expect(fresh.locator("#feedback")).to_contain_text("earlier draft")
    expect(fresh.locator("#state")).to_have_text("In memory")
    expect(fresh.locator("#draft")).to_have_value("Newer edit")
    check(
        storage(peer, "local")
        == {
            key: note,
            "positron.note.v1.00000002": "Draft 1",
            "positron.note.v1.00000003": "Draft 2",
        },
        "Concurrent tabs lost a revision",
    )
    offline()
    context.close()
    return {
        "operator_sha256": target,
        "chrome": browser.version,
        "pyodide": tab.ARCHIVE,
        "document_loads": len(digests),
        "server_stopped_during_edits": True,
        "offline_page_requests": len(requests),
        "selection_preserved": True,
        "browser_revision_bytes": len(note.encode()),
        "offline_local_count": {
            "characters": len(note),
            "lines": len(note.splitlines()),
        },
        "session_revision_bytes": len(other.encode()),
        "session_survived_reload": True,
        "fresh_tab_recovered_browser_only": True,
        "quota_refusal_kept_draft_and_other_store": True,
        "retry_after_freeing_space_bytes": len(longer),
        "queued_writers_revisions": [2, 3],
        "newer_edit_kept_dirty": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", default=shutil.which("google-chrome"))
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    if not args.chrome:
        parser.error("Supply the Chrome executable with --chrome")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as api:
        browser = api.chromium.launch(
            executable_path=args.chrome, chromium_sandbox=True
        )
        try:
            print(json.dumps(exercise(browser, args.screenshot), indent=2))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
