#!/usr/bin/env python3
"""The console's "Add a computer" line for macOS, run as it is on a Mac that
never had NeoDesk (test repo only).

1. The server under test. With SCHEME=http its console is
   http://127.0.0.1:3375. With https it is https://desk.e2e.test behind a
   reverse proxy with a certificate this Mac trusts, set up as the docs say.
2. The console makes an invite, and the line it shows for it runs in a shell:
   the script, the download and the app are what the server hands out. The
   server reads the published releases from GitHub itself.
3. The person opens the app: the console lists this Mac with the ID the join
   gave it, as a Mac, online.

What the job publishes leaves out the script and every line with a command
line in it.

Env: SCHEME, APP (companion, or desktop), SERVER_NEW, OUT, E2E_GITHUB_TOKEN, and for console_e2e.py
E2E_PART, E2E_REPO, RELEASES.
"""

import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import console_e2e as e

HTTPS = os.environ["SCHEME"] == "https"
NAME = "desk.e2e.test"
BASE = f"https://{NAME}" if HTTPS else e.CONSOLE
APP, QUERY = ("NeoDesk Desktop", e.FOR_DESKTOP) if os.environ.get("APP") == "desktop" else ("NeoDesk Companion", "")
PROGRAM = Path(f"/Applications/{APP}.app/Contents/MacOS/{APP}")
ARCH = "arm64" if platform.machine() == "arm64" else "x64"
TLS = e.WORK / "tls"
REQUESTS = e.WORK / "requests.log"


def plain(text):
    """The text without the lines that hold a command line."""
    return "\n".join(line for line in text.splitlines() if not re.search(r"(^|[\s\"'\[])--?[a-z]", line))


def behind_https():
    """The console's name, its certificate and the proxy; the server's settings
    for it."""
    code, out = e.run([sys.executable, str(e.HERE / "fake_github.py"), "make-cert", str(TLS), NAME])
    e.check("the certificate is made", code == 0, out[-300:])
    code, out = e.run(["sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot", "-k", "/Library/Keychains/System.keychain", str(TLS / "ca.pem")])
    e.check("this Mac trusts it", code == 0, out[-300:])
    e.run(["sudo", "sh", "-c", f"echo '127.0.0.1 {NAME} # neodesk-no-releases' >> /etc/hosts; dscacheutil -flushcache; killall -HUP mDNSResponder"])
    front = subprocess.Popen(["sudo", sys.executable, str(e.HERE / "tls_front.py"), "443", "3375", str(TLS / "server.pem"), str(TLS / "server.key"), "http"],
                             stdout=REQUESTS.open("ab"), stderr=subprocess.STDOUT)
    return front, {"PANEL_PUBLIC_URL": BASE, "PANEL_PUBLIC_HOST": NAME, "PUBLIC_SERVER_ID": NAME, "PUBLIC_API_URL": f"{BASE}/client-api",
                   "TRUST_PROXY": "Y", "TRUSTED_PROXIES": "127.0.0.1/32,::1/128"}


def offer(code):
    """The invite's answer once it has this Mac's disk image: the server reads
    the releases from GitHub first."""
    def ready():
        _, page = e.fetch_json(f"{e.CONSOLE}/api/onboard/public/{code}{QUERY}")
        return page if any((d["os"], d["arch"], d["format"]) == ("macos", ARCH, "dmg") for d in page.get("downloads", [])) else None
    # The console takes 20 requests with a code a minute
    return e.wait_for(ready, 180, 10)


def identity():
    found = re.findall(r"^\d{6,}$", e.run([str(PROGRAM), "--get-id"], 60)[1], re.M)
    return found[-1] if found else ""


def join(c):
    before = [str(p) for p in Path("/Applications").glob("NeoDesk*")]
    e.check("this Mac never had NeoDesk", not before, before)
    invite = e.make_invite(c, "Add a computer")
    e.check("the invite's link has the console's address", str(invite.get("link", "")).startswith(BASE + "/join/"), invite.get("link"))
    if HTTPS:
        code, out = e.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", f"{BASE}/api/auth/login-page"])
        e.check("the console answers over https with a certificate curl takes", code == 0 and out == "200", out)
    page = offer(invite["code"])
    if not e.check("the console offers the app for this Mac", page):
        return
    e.info("the app it offers", [f"{d['app']} {d['version']}" for d in page["downloads"] if (d["os"], d["arch"]) == ("macos", ARCH)])
    line = page.get("install_command", "")
    e.check("the console shows a line for this address", f"{BASE}/join/" in line)

    # The served script and its key are only compared here; neither is written
    # to a log or an uploaded file. Over https the request trusts the same
    # certificate as the Mac does.
    ctx = ssl.create_default_context(cafile=str(TLS / "ca.pem")) if HTTPS else None
    try:
        with urllib.request.urlopen(f"{BASE}/join/{invite['code']}/install.sh{QUERY}", timeout=60, context=ctx) as resp:
            status, script = resp.status, resp.read().decode("utf-8", "replace")
    except Exception:
        status, script = 0, ""
    e.check("the console serves the install script", status == 200)
    key = next((m.group(1).strip().strip("'\"") for m in re.finditer(r"(?m)^\s*KEY=(.*)$", script)), None)
    passes_key = any(re.search(r"\$\{?KEY\b", ln) for ln in script.splitlines() if re.search(r"(^|\s)--?[a-z]", ln))
    if HTTPS:
        e.check("the script names no key over https", key == "")
    else:
        e.check("the script names the server's key over http", bool(key))
        e.check("the join line passes the key on", passes_key)

    started = time.time()
    code, said = e.run(["bash", "-c", line], 600)
    e.info("the line took", f"{time.time() - started:.0f} s")
    e.check("the line installs the app and joins", code == 0 and PROGRAM.exists(), f"exit {code} {plain(said)[-500:]}")
    e.info("the installed build", e.run([str(PROGRAM), "--version"], 60)[1].strip()[-40:] if PROGRAM.exists() else "")
    _, detail = c.json("GET", f"/api/onboard/invites/{invite['invite']['id']}")
    joined = [str(d.get("device_id") or d.get("id") or "") for d in detail.get("devices") or []]
    if not e.check("the console says one computer joined with the invite", len(joined) == 1 and joined[0], joined):
        return
    device_id = joined[0]

    code, out = e.run(["open", "-a", f"/Applications/{APP}.app"])
    e.check("the app opens", code == 0, out)
    now = e.wait_for(lambda: identity() == device_id, 90)
    e.check("the app has the ID the console got", now, f"{device_id} / {identity()}")

    def shown():
        device = e.device_listed(c, device_id) or {}
        return device if device.get("online") is True and (e.peer(device_id) or {}).get("live_online") is True else None
    device = e.wait_for(shown, 180)
    e.check("the console shows this Mac online", device, json.dumps(e.short(device or e.device_listed(c, device_id))))
    device = device or {}
    e.check("the console shows it as a Mac", re.search("mac|darwin", str(device.get("platform")), re.I), device.get("platform"))
    if HTTPS:
        asked = lambda: [line for line in REQUESTS.read_text().splitlines() if " /client-api/" in line]  # noqa: E731
        e.check("the app talks to the server over https", e.wait_for(asked, 60), sorted(set(asked()))[:8])


def main():
    front, more = behind_https() if HTTPS else (None, {})
    server = e.Server(os.environ["SERVER_NEW"], "new", {"KEYS_PATH": str(e.SRV), "NEODESK_GITHUB_TOKEN": os.environ.get("E2E_GITHUB_TOKEN", ""), **more})
    try:
        server.start()
        join(e.sign_in("new"))
    finally:
        e.run(["screencapture", "-x", str(e.OUT / "screen.png")])
        server.stop()
        if front:
            e.run(["sudo", "pkill", "-f", "tls_front.py"])


if __name__ == "__main__":
    with e.section(f"the console's line over {os.environ['SCHEME']}"):
        main()
    failed = e.summary()
    if failed:
        e.keep_app_logs()
        for log in e.OUT.rglob("*"):
            if log.is_file() and log.suffix in (".log", ".out", ".err"):
                log.write_text(plain(log.read_text(errors="replace")))
    else:
        shutil.rmtree(e.OUT / "app-logs", ignore_errors=True)
        (e.OUT / "server-new.log").unlink(missing_ok=True)
    sys.exit(failed)
