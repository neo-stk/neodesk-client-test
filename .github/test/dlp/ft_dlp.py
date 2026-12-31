#!/usr/bin/env python3
"""#1464 proof — the console's own web viewer as the caller, against the managed
Windows Companion. Downloads a blocked ending (.exe) and an allowed one (.txt)
from the controlled side and reports whether the gate blocked the first and let
the second through. A Python port of release-check/file-transfer/ft.mjs (the
green Linux recipe), in the test repo's viewer.py style.

    ft_dlp.py <console-url> <device-id> <out-dir>

Admin password from C:\\t\\dlp\\pw (or /mnt/c/t/dlp/pw). Prints one JSON object
with the result; screenshots go to <out-dir>.
"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE, DEV, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
out = Path(OUT); out.mkdir(parents=True, exist_ok=True)
pwfile = Path("C:/t/dlp/pw")
if not pwfile.exists():
    pwfile = Path("/mnt/c/t/dlp/pw")
PW = pwfile.read_text(encoding="utf-8").strip()
BLOCK_RE = "blocked by your organisation|data protection|not allow|denied"


def run():
    result = {"device": DEV, "steps": []}
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=["--ignore-certificate-errors"])
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True, ignore_https_errors=True)
        p = ctx.new_page()
        last = {"name": None}
        p.on("download", lambda d: last.__setitem__("name", d.suggested_filename))

        p.goto(BASE + "/", wait_until="domcontentloaded")
        p.wait_for_timeout(1000)
        if "/login" in p.url:
            p.locator("input").nth(0).fill("admin")
            p.locator("input[type=password]").fill(PW)
            p.get_by_role("button", name="Sign in", exact=True).click()
            p.wait_for_url(lambda u: "/login" not in u, timeout=15000)
        result["steps"].append("signed_in")

        p.goto(f"{BASE}/remote/{DEV}?session=terminal&panel=files")
        p.wait_for_timeout(7000)
        modal = p.locator(".file-transfer-modal")
        if not modal.first.is_visible():
            btn = (p.get_by_role("button", name="Files", exact=True)
                   .or_(p.get_by_role("link", name="Files", exact=True))
                   .or_(p.locator(".btn-file-transfer")))
            try:
                btn.first.click(timeout=8000)
            except Exception as e:
                result["steps"].append("files_btn:" + str(e)[:80])
            p.wait_for_timeout(3000)
        result["files_modal"] = modal.first.is_visible()
        remote = p.locator(".ft-remote-list")
        try:
            remote.first.wait_for(timeout=15000)
        except Exception:
            pass
        p.wait_for_timeout(2000)
        p.screenshot(path=str(out / "files.png"))

        def download(name):
            last["name"] = None
            try:
                remote.get_by_text(name, exact=False).first.click(timeout=8000)
            except Exception as e:
                result["steps"].append(f"select {name}:" + str(e)[:80])
            p.wait_for_timeout(600)
            try:
                p.locator(".ft-remote-download").first.click(timeout=8000)
            except Exception as e:
                result["steps"].append(f"dl {name}:" + str(e)[:80])
            p.wait_for_timeout(4000)
            body = (modal.inner_text() if modal.count() else "")
            import re
            blocked = bool(re.search(BLOCK_RE, body, re.I))
            return {"name": name, "downloaded": last["name"], "blocked": blocked}

        exe = download("blocked.exe")
        p.screenshot(path=str(out / "exe.png"))
        txt = download("allowed.txt")
        p.screenshot(path=str(out / "txt.png"))
        result["exe"] = exe
        result["txt"] = txt
        result["pass"] = bool(exe["blocked"] and not exe["downloaded"] and txt["downloaded"] and not txt["blocked"])
        b.close()
    print(json.dumps(result, indent=2))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(run())
