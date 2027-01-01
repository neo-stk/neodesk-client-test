"""Shared by dlp_windows.py and dlp_linux.py: a policy of the console's Data
protection page that blocks a file ending, and files that go through the
browser's file sheet (viewer_dlp.py) to and from a computer with Desktop.

Env: those of fleet_lib.py.
"""
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from allowed_lib import need
from fleet_lib import OUT, WEB, WORK, check, run, say, secret, wait_for

# Desktop takes the server's rules over HTTPS only
APP = "https://localhost:21443"
POLICY = "Block executables"
# In the person's home, where the file sheet opens
REMOTE_FILE, REMOTE_FOLDER = "dlp-report.txt", "dlp-folder"
FOLDER_FILES = ["notes.txt", "plan.txt"]


def https_front():
    """The server's API over HTTPS, with a certificate the computer trusts."""
    key, cert = WORK / "front.key", WORK / "front.pem"
    code, out = run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3", "-subj", "/CN=NeoDesk test", "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cert])
    if os.name == "nt":
        trusted, _ = run(["certutil", "-addstore", "-f", "Root", cert])
    else:
        shutil.copy(cert, "/usr/local/share/ca-certificates/neodesk-test.crt")
        trusted, _ = run(["update-ca-certificates"])
    need("the server's certificate is made and trusted", code == 0 and trusted == 0, out[-200:] if code else "")
    subprocess.Popen([sys.executable, Path(__file__).with_name("tls_front.py"), "21443", "21121", cert, key], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def block_executables(console):
    """Before the computer joins, so the first list it fetches has the policy.
    It looks for a new one every five minutes."""
    status, made = console("POST", "/api/dataguard/policies", {
        "name": POLICY, "policy_type": "file_transfer", "action": "block", "enabled": True, "show_file_names": True,
        "rules": [{"key": "file_ext", "value": ".exe"}]})
    need("the console takes the policy", status == 201, f"HTTP {status} {str(made)[:200]}")


def files_at(home):
    """What the browser downloads. Returns the files to give to the person."""
    folder = home / REMOTE_FOLDER
    folder.mkdir()
    files = [home / REMOTE_FILE, *(folder / name for name in FOLDER_FILES), folder / "setup.exe"]
    for file in files:
        file.write_text(f"{file.name}\n", encoding="utf-8")
    return [folder, *files]


def has_the_policy(console, device, kept, start_again):
    """The computer fetched the policy, keeps it and says that it applies it.
    On Windows its first try can come too early, and the next one after five
    minutes (neo-stk/neodesk-client#662), so the app is started again then."""
    def report():
        _, answer = console("GET", "/api/dataguard/reports")
        types = next((d.get("types") or [] for d in answer.get("devices") or [] if d["device_id"] == device), [])
        return next((t for t in types if t["policy_type"] == "file_transfer"), None)

    if not wait_for(report, 45):
        say("INFO", "the computer has no rules yet, so the app is started again", "neo-stk/neodesk-client#662")
        start_again()
    said = wait_for(report, 90) or {}
    need("the computer says that it applies the file rules, all of them", said.get("supported") is True and not said.get("partial"), json.dumps(said))
    need("the computer keeps the policy", kept.exists() and POLICY in kept.read_text(encoding="utf-8"), str(kept))


def through_the_browser(device, password, home):
    """One session of the Viewer, and what it left on the computer."""
    password_file = WORK / "device-password"
    password_file.write_text(password, encoding="utf-8")
    os.environ.update({"DLP_POLICY_NAME": POLICY, "DLP_REMOTE_FILE": REMOTE_FILE, "DLP_REMOTE_FOLDER": REMOTE_FOLDER})
    code, out = run([sys.executable, Path(__file__).with_name("viewer_dlp.py"), WEB, "admin", WORK / "admin-password", device, password_file, OUT, "viewer-dlp"], 480)
    (OUT / "viewer-dlp.json").write_text(out, encoding="utf-8")
    try:
        report = json.loads(out.splitlines()[-1])
    except (ValueError, IndexError):
        need("the browser's checks ran", False, f"exit {code} {out[-600:]}")
    say("INFO", "viewer_dlp.py: notes", json.dumps(report["notes"]))
    say("INFO", "viewer_dlp.py: events", json.dumps(report["block_events"]))
    for one in report["checks"]:
        check(f"browser: {one['name']}", one["pass"], one["detail"])
    check("the browser's checks ran to their end", code == 0 and report["ok"], f"exit {code}, {len(report['checks'])} checks")
    inside = sorted(Path(name).name for name in (report["download_folder"] or {}).get("files", []))
    check("in the zip: every allowed file of the folder, and nothing else", inside == FOLDER_FILES, str(inside))
    there = sorted(p.name for p in home.iterdir() if p.name.startswith(("ok_v", "blocked_v")))
    check("on the computer: the six allowed files are in the folder, and nothing of the blocked ones",
          len(there) == 6 and all(name.startswith("ok_v") and name.endswith(".txt") for name in there), str(there))


def device_password():
    return secret("Dlp-" + secrets.token_hex(8))
