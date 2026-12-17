"""Replay a recorded fault and the later handoff in Chrome. No live guest."""

import argparse
import json
import shutil
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from harness.dashboard.server import Dashboard, Handler


def exercise(browser, origin, screenshot):
    from playwright.sync_api import expect

    page = browser.new_page(viewport={"width": 1360, "height": 1080})
    monitor = page.locator("#controller .px-monitor")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "#bench%2Fresults%2Fexchange-v0%2Fadapt")
    seen = []

    def reading(record, tone, title):
        expect(page.locator("#authority")).to_have_text(f"Recorded · #{record}")
        expect(monitor).to_have_attribute("data-tone", tone)
        expect(monitor.locator(".px-title")).to_have_text(title)
        expect(monitor.locator(".px-next button")).to_be_enabled()
        expect(page.locator("[data-op]")).to_have_count(0)
        seen.append({"record": record, "tone": tone, "now": title})

    reading(314, "confirmed", "Buffer reassigned")
    if screenshot:
        page.screenshot(path=screenshot, full_page=True)
    monitor.locator(".px-next button").click()
    expect(page.locator("#detail-title")).to_contain_text("#170")
    page.keyboard.press("Escape")
    reading(170, "fault", "Trap on hart 2")
    expect(monitor.locator(".px-detail")).to_contain_text("store-access-fault")
    page.locator("#next").click()
    page.locator("#next").click()
    reading(172, "confirmed", "Buffer reassigned")
    widths = [940, 390, 320]
    for width in widths:
        page.set_viewport_size({"width": width, "height": 830})
        expect(monitor).to_be_visible()
        if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
            raise ValueError(f"Horizontal overflow at {width} pixels")
    if errors:
        raise ValueError(errors)
    return {"chrome": browser.version, "readings": seen, "additional_widths": widths}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", default=shutil.which("google-chrome"))
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    if not args.chrome:
        parser.error("Supply a Chrome executable with --chrome")
    from playwright.sync_api import sync_playwright

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http,
        sync_playwright() as api,
    ):
        http.app = Dashboard()
        origin = f"http://127.0.0.1:{http.server_port}/"
        browser = api.chromium.launch(
            executable_path=args.chrome, chromium_sandbox=True
        )
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        try:
            print(json.dumps(exercise(browser, origin, args.screenshot), indent=2))
        finally:
            browser.close()
            http.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
