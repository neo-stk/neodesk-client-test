#!/usr/bin/env python3
"""Drives a data-protection (dataguard) file-transfer check in the NeoDesk
Viewer (the console's browser client at /remote) with Playwright, the sibling
of viewer.py (test repo only).

    viewer_dlp.py <console> <user> <password file> <device id> <device password file> <out dir> <label>

Signs in, opens /remote/<id>?panel=files, and through the real file sheet:

  - uploads three files (one blocked by the policy, two allowed) in three
    orderings — the blocked one first, in the middle, last — and checks the
    remote list gained the allowed files and not the blocked one;
  - downloads one allowed remote file, if DLP_REMOTE_FILE names one;
  - downloads a remote folder as a zip, if DLP_REMOTE_FOLDER names one that
    holds a blocked file, and reads the sheet's "left out" line;
  - reads /api/dataguard/events and checks a file_transfer_blocked event
    names the policy (DLP_POLICY_NAME) and the blocked file.

Env:
  DLP_POLICY_NAME   the policy that blocks, as the console shows it, e.g.
                    "Block executables" (required)
  DLP_BLOCKED_EXT   the extension the policy blocks (default ".exe")
  DLP_REMOTE_FILE   an allowed file already on the device, to download
  DLP_REMOTE_FOLDER a folder on the device that holds allowed files and one
                    blocked file, to download as a zip

Precondition: the device is enrolled and the console has pushed the policy,
so the device already holds the rules (its kept copy) before this runs.

Prints one JSON object: how far it got and what each step found. Screenshots
go to <out dir> as <label>-*.png. Exit code 0 when every check that ran
passed, 1 otherwise.
"""

import json
import os
import sys
import time
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

console, user, password_file, device, device_password_file, out, label = sys.argv[1:8]
password = Path(password_file).read_text(encoding="utf-8").strip()
device_password = ""
if device_password_file and Path(device_password_file).exists():
    device_password = Path(device_password_file).read_text(encoding="utf-8").strip()
out_dir = Path(out)
out_dir.mkdir(parents=True, exist_ok=True)

POLICY = os.environ.get("DLP_POLICY_NAME", "")
BLOCKED_EXT = os.environ.get("DLP_BLOCKED_EXT", ".exe")
REMOTE_FILE = os.environ.get("DLP_REMOTE_FILE", "")
REMOTE_FOLDER = os.environ.get("DLP_REMOTE_FOLDER", "")
TAG = f"v{int(time.time()) % 10_000_000}"

result = {
    "signed_in": False, "files_opened": False,
    "uploads": [], "download_file": None, "download_folder": None,
    "block_events": [], "policy_named": False, "checks": [], "ok": False,
    "notes": [],
}


def shot(page, name):
    try:
        page.screenshot(path=str(out_dir / f"{label}-{name}.png"))
    except Exception as err:  # noqa: BLE001
        result["notes"].append(f"screenshot {name}: {err!r}"[:200])


def check(name, passed, detail=""):
    result["checks"].append({"name": name, "pass": bool(passed), "detail": str(detail)[:200]})


def remote_text(page):
    try:
        return " | ".join(" ".join(page.locator(".ft-remote-list").first.inner_text().split()).split("\n"))
    except Exception:  # noqa: BLE001
        return ""


def events(page):
    """The device's file events, newest first, straight from the console API."""
    try:
        return page.evaluate(
            """async (id) => {
              const r = await fetch('/api/dataguard/events?event_source=file&device_id=' + encodeURIComponent(id),
                                    { credentials: 'same-origin' });
              return r.ok ? await r.json() : [];
            }""",
            device,
        )
    except Exception as err:  # noqa: BLE001
        result["notes"].append(f"events: {err!r}"[:200])
        return []


def until(page, look, seconds):
    """What look() gives once it gives something. Waits with the page, since
    Playwright hands over downloads only while it runs."""
    end = time.time() + seconds
    while not (got := look()) and time.time() < end:
        page.wait_for_timeout(500)
    return got


def transfer(page, name):
    """The newest line of the sheet's transfers for this file or folder."""
    rows = page.locator(".ft-transfer-row", has=page.locator(f'.ft-transfer-name[title^="{name}"]'))
    return " ".join(rows.last.inner_text().split()) if rows.count() else ""


def make_upload_files(work, blocked_name, ok_names):
    files = {}
    (work / blocked_name).write_text("MZ blocked payload\n", encoding="utf-8")
    files[blocked_name] = work / blocked_name
    for n in ok_names:
        (work / n).write_text("allowed payload\n", encoding="utf-8")
        files[n] = work / n
    return files


with sync_playwright() as p:
    # Opt-in accommodations for a test console (off by default, so the real
    # harness is unaffected): DLP_HOST_RULES maps a name to an IP
    # (e.g. "MAP console.example 10.0.0.2"); DLP_IGNORE_HTTPS=1 accepts a
    # self-signed certificate.
    launch_args = ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
    if os.environ.get("DLP_HOST_RULES"):
        launch_args.append(f"--host-resolver-rules={os.environ['DLP_HOST_RULES']}")
    if os.environ.get("DLP_IGNORE_HTTPS") == "1":
        launch_args.append("--ignore-certificate-errors")
    browser = p.chromium.launch(args=launch_args)
    context = browser.new_context(
        viewport={"width": 1440, "height": 900}, accept_downloads=True,
        ignore_https_errors=os.environ.get("DLP_IGNORE_HTTPS") == "1")
    page = context.new_page()
    downloads = []
    page.on("download", downloads.append)
    try:
        page.goto(f"{console}/remote", wait_until="networkidle", timeout=60000)
        if "/login" not in page.url:
            page.goto(f"{console}/remote/login", wait_until="networkidle", timeout=60000)
        page.fill('input[id$="-user"]', user)
        page.fill('input[id$="-pw"]', password)
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        page.wait_for_load_state("networkidle", timeout=30000)
        result["signed_in"] = True
        shot(page, "1-signed-in")

        before = events(page)
        max_before = max([0] + [e.get("id", 0) for e in before])

        # Open the session with the file sheet. A managed device connects
        # without a password; if one is asked, type it. The file sheet works
        # whatever the session is: a screen (a Desktop) or a terminal (a
        # headless Companion). Once a session is up, make sure the Files
        # sheet is open (the toolbar button #btn-file-transfer toggles it).
        # Do NOT pass standalone=1 for a headless device: that forces a
        # screen session it cannot serve and the connection is refused.
        page.goto(f"{console}/remote/{device}?panel=files",
                  wait_until="domcontentloaded", timeout=60000)
        deadline = time.time() + 180
        typed_password = False
        while time.time() < deadline:
            field = page.locator('input[type="password"]:visible')
            if device_password and not typed_password and field.count() > 0:
                field.first.fill(device_password)
                # The form's own button: the "+" beside the tabs is called
                # Connect to another device, and comes first on the page
                page.locator("form", has=field).locator('button[type="submit"]').first.click(timeout=5000)
                typed_password = True
                time.sleep(4)
            if page.locator(".ft-local-file-input").count() > 0:
                result["files_opened"] = True
                break
            # A painted screen, a terminal, or a reported failure means the
            # session settled; open the Files sheet if it is not open yet.
            session_up = (page.locator("canvas, video").count() > 0
                          or page.locator(".xterm, .rd-terminal, [data-terminal]").count() > 0)
            if page.locator(".rd-failure, [data-failure]").count() > 0:
                result["notes"].append("the viewer reported it could not connect")
            if session_up and page.locator(".file-transfer-modal").count() == 0:
                try:
                    page.locator("#btn-file-transfer").first.click(timeout=2000)
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(3)
        time.sleep(3)
        shot(page, "2-files")
        check("file sheet opened", result["files_opened"], page.url)
        if not result["files_opened"]:
            raise RuntimeError("file sheet never opened (the device refused the session or has no screen)")

        check("the sheet lists the computer's files", until(page, lambda: page.locator(".ft-remote-list .ft-row").count(), 60))

        # Uploads: blocked file first, middle, last.
        orderings = {
            "first": [f"blocked_{TAG}_a{BLOCKED_EXT}", f"ok_{TAG}_a1.txt", f"ok_{TAG}_a2.txt"],
            "middle": [f"ok_{TAG}_b1.txt", f"blocked_{TAG}_b{BLOCKED_EXT}", f"ok_{TAG}_b2.txt"],
            "last": [f"ok_{TAG}_c1.txt", f"ok_{TAG}_c2.txt", f"blocked_{TAG}_c{BLOCKED_EXT}"],
        }
        work = out_dir / f"upload_{TAG}"
        work.mkdir(parents=True, exist_ok=True)
        for where, names in orderings.items():
            blocked = next(n for n in names if n.endswith(BLOCKED_EXT))
            oks = [n for n in names if not n.endswith(BLOCKED_EXT)]
            made = make_upload_files(work, blocked, oks)
            paths = [str(made[n]) for n in names]  # keep the ordering
            try:
                page.locator(".ft-local-file-input").set_input_files(paths)
            except Exception as err:  # noqa: BLE001
                result["notes"].append(f"upload {where}: {err!r}"[:200])
            # The refusal too, or the blocked file could still be on its way
            refusal = until(page, lambda: "data protection" in (row := transfer(page, blocked)) and row, 45)
            until(page, lambda: all(n in remote_text(page) for n in oks), 45)
            after = remote_text(page)
            oks_arrived = all(n in after for n in oks)
            blocked_absent = blocked not in after
            result["uploads"].append({"blocked_at": where, "oks_arrived": oks_arrived, "blocked_absent": blocked_absent})
            check(f"upload, blocked {where}: allowed files arrive", oks_arrived)
            check(f"upload, blocked {where}: blocked file kept out", blocked_absent)
            check(f"upload, blocked {where}: the sheet names the policy as the reason", refusal, transfer(page, blocked))
        shot(page, "3-after-uploads")

        # Download one allowed remote file.
        if REMOTE_FILE:
            downloads.clear()
            try:
                page.locator(".ft-remote-list").get_by_text(REMOTE_FILE, exact=False).first.click(timeout=8000)
                time.sleep(0.6)
                page.locator(".ft-remote-download").first.click(timeout=8000)
                until(page, lambda: downloads, 45)
            except Exception as err:  # noqa: BLE001
                result["notes"].append(f"download file: {err!r}"[:200])
            got = next((d.suggested_filename for d in downloads if REMOTE_FILE.split("/")[-1] in d.suggested_filename), None)
            result["download_file"] = got
            check("allowed remote file downloads", got is not None, got)
            shot(page, "4-download-file")

        # Download a remote folder that holds a blocked file, as a zip.
        if REMOTE_FOLDER:
            downloads.clear()
            try:
                row = page.locator(".ft-remote-list .ft-row", has_text=REMOTE_FOLDER).first
                row.click(button="right", timeout=8000)
                time.sleep(1)
                page.get_by_text("Download folder", exact=False).first.click(timeout=6000)
                until(page, lambda: downloads and "left out" in transfer(page, REMOTE_FOLDER).lower(), 60)
            except Exception as err:  # noqa: BLE001
                result["notes"].append(f"download folder: {err!r}"[:200])
            line = transfer(page, REMOTE_FOLDER)
            got = next((d for d in downloads if d.suggested_filename.endswith(".zip")), None)
            inside = []
            if got:
                with zipfile.ZipFile(got.path()) as z:
                    inside = [n for n in z.namelist() if not n.endswith("/")]
            zip_got = got and got.suggested_filename
            left_out = "left out" in line.lower() and BLOCKED_EXT in line
            result["download_folder"] = {"zip": zip_got, "files": inside, "left_out_shown": left_out, "sheet": line[:300]}
            check("remote folder downloads as a zip", zip_got is not None, zip_got)
            check("the zip holds the allowed files and not the blocked one", inside and not any(n.endswith(BLOCKED_EXT) for n in inside), inside)
            check("the sheet names the left-out file", left_out, line)
            shot(page, "5-download-folder")

        # The events the device reported for this run.
        def blocked_events():
            return [e for e in events(page) if e.get("id", 0) > max_before
                    and e.get("event_type") == "file_transfer_blocked"]

        # One for each upload, and one for the folder
        until(page, lambda: len(blocked_events()) >= len(orderings) + bool(REMOTE_FOLDER), 60)
        fresh = blocked_events()
        result["block_events"] = [
            {"policy_name": e.get("policy_name"), "direction": (e.get("details") or {}).get("direction"),
             "files": (e.get("details") or {}).get("files")}
            for e in fresh
        ]
        named = {d: [f for e in fresh if (e.get("details") or {}).get("direction") == d
                     for f in (e["details"].get("files") or [])] for d in ("incoming", "outgoing")}
        sent = [n for names in orderings.values() for n in names if n.endswith(BLOCKED_EXT)]
        result["policy_named"] = bool(POLICY) and all(e.get("policy_name") == POLICY for e in fresh) and len(fresh) > 0
        check("a block event was recorded for each upload", sorted(named["incoming"]) == sorted(sent), named["incoming"])
        if REMOTE_FOLDER:
            check("a block event was recorded for the folder", any(f.endswith(BLOCKED_EXT) for f in named["outgoing"]), named["outgoing"])
        check("the block events name the policy", result["policy_named"], POLICY)

        result["ok"] = all(c["pass"] for c in result["checks"])
    except Exception as err:  # noqa: BLE001
        result["notes"].append(f"stopped: {err!r}"[:600])
        shot(page, "9-stopped")
    finally:
        browser.close()

print(json.dumps(result))
sys.exit(0 if result["ok"] else 1)
