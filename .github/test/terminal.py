#!/usr/bin/env python3
"""Opens a terminal, or the files beside it, to a device in the console's
browser client with Playwright (test repo only).

    terminal.py <console> <user> <password file> <device id> <out dir> <label> [files]

Signs in, opens the device's terminal page and keeps <out dir>/<label>.json
up to date: the page's words, whether the terminal is open, and whether it is
over or was refused. While it runs
it types every line that is added to <out dir>/<label>.type, and it ends when
<out dir>/<label>.stop is there or after TERMINAL_SECONDS. What a line did is
for the caller to find out on the device, or in the terminal's own words
("screen"). With TERMINAL_ASK_ANYWAY the page doesn't hear that the account may
open no shell, so it asks for one.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

console, user, password_file, device, out_dir, label = sys.argv[1:7]
files = "files" in sys.argv[7:]
OUT = Path(out_dir)
SECONDS = int(os.environ.get("TERMINAL_SECONDS", "600"))
state = {"signed_in": False, "open": False, "over": False, "typed": 0, "text": "", "screen": "", "notes": [], "ended": False}


def save():
    new = OUT / f"{label}.json.new"
    new.write_text(json.dumps(state), encoding="utf-8")
    new.replace(OUT / f"{label}.json")


def shot(page, name):
    try:
        page.screenshot(path=str(OUT / f"{label}-{name}.png"))
    except Exception as err:  # noqa: BLE001
        state["notes"].append(f"{name}: {err!r}"[:200])


def as_allowed(route):
    """The server's answer about the device's shell, as if the account had one"""
    answer = route.fetch()
    route.fulfill(response=answer, json={**answer.json(), "may_shell": True})


def shown(page):
    rows = page.locator(".xterm-rows")
    return rows.first.inner_text()[-4000:] if rows.count() else ""


with sync_playwright() as p:
    browser = p.chromium.launch()
    # The certificate is the test's own
    context = browser.new_context(viewport={"width": 1280, "height": 800}, ignore_https_errors=True)
    page = context.new_page()
    if os.environ.get("TERMINAL_ASK_ANYWAY"):
        page.route(re.compile(r"/api/devices/[^/]+/shell$"), as_allowed)
    page.on("console", lambda m: state["notes"].append(f"{m.type}: {m.text}"[:300]) if m.type in ("error", "warning") and len(state["notes"]) < 40 else None)
    try:
        page.goto(f"{console}/remote/login", wait_until="networkidle", timeout=60000)
        page.fill('input[id$="-user"]', user)
        page.fill('input[id$="-pw"]', Path(password_file).read_text(encoding="utf-8").strip())
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        state["signed_in"] = True
        save()
        page.goto(f"{console}/remote/{device}?session=terminal{'&panel=files' if files else ''}", wait_until="domcontentloaded", timeout=60000)
        began = time.time()
        lines = OUT / f"{label}.type"
        times = [4, 15, 40]
        while time.time() < began + SECONDS and not (OUT / f"{label}.stop").exists():
            time.sleep(1)
            state["text"] = page.inner_text("body")[:6000]
            state["screen"] = shown(page)
            screen = page.locator(".xterm-helper-textarea")
            # The widget is there too when the device refused; then it offers
            # to connect anew
            again = page.get_by_role("button", name="Reconnect")
            state["over"] = again.count() > 0 and again.first.is_visible()
            connecting = "Connecting to device" in state["text"]
            state["open"] = screen.count() > 0 and not state["over"] and not connecting
            wanted = lines.read_text(encoding="utf-8").splitlines() if lines.exists() else []
            if state["open"] and len(wanted) > state["typed"]:
                screen.first.focus()
                page.keyboard.type(wanted[state["typed"]], delay=15)
                page.keyboard.press("Enter")
                state["typed"] += 1
                time.sleep(2)
                shot(page, f"typed-{state['typed']}")
            if times and time.time() > began + times[0]:
                shot(page, f"after-{times.pop(0)}")
            save()
    except Exception as err:  # noqa: BLE001
        state["notes"].append(f"stopped: {err!r}"[:600])
        shot(page, "stopped")
    finally:
        try:
            state["text"] = page.inner_text("body")[:6000]
        except Exception:  # noqa: BLE001
            pass
        shot(page, "last")
        state["ended"] = True
        save()
        browser.close()
