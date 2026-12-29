"""The idle time an installed NeoDesk Desktop tells its server, on Windows
(jobs=idle): with a server of a branch beside it that takes the value, a
policy that turns it on, and a rule for more than ten minutes without input.

The rule's alert names the seconds the app told. They have to be what Windows
says for this session, to the minute, and an input ends them.

Env: SERVER (the server's program), SETUP (the app's setup), OUT."""
import ctypes
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import mesh_agent as m

NAME = "desk.e2e.test"
APP = Path(os.environ["ProgramFiles"]) / "NeoDesk Desktop" / "neodesk.exe"
m.BASE = f"https://{NAME}:5443"


class LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]


def idle_seconds():
    """What Windows says for the session this runs in"""
    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        raise OSError("GetLastInputInfo")
    return ((ctypes.windll.kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000


def move_mouse():
    for step in (5, -5):
        ctypes.windll.user32.mouse_event(1, step, 0, 0, 0)
        time.sleep(0.2)


def ps(command, seconds=120):
    done = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=seconds)
    return (done.stdout + done.stderr).strip()


def certificate():
    """A certificate for the console's name that this computer trusts"""
    subprocess.run([sys.executable, str(Path(__file__).with_name("fake_github.py")), "make-cert", str(m.WORK / "tls"), NAME], check=True)
    (m.WORK / "cert.pem").write_bytes((m.WORK / "tls" / "server.pem").read_bytes())
    (m.WORK / "key.pem").write_bytes((m.WORK / "tls" / "server.key").read_bytes())
    with open(r"C:\Windows\System32\drivers\etc\hosts", "a", encoding="ascii") as f:
        f.write(f"\n127.0.0.1 {NAME}\n")
    m.check("this computer trusts the console's certificate", "ca.pem" in ps(f"Import-Certificate -FilePath '{m.WORK / 'tls' / 'ca.pem'}' -CertStoreLocation Cert:\\LocalMachine\\Root | Out-Null; 'ca.pem'"))


def stretches():
    """The rules that hold for a device now, from the server's database"""
    db = sqlite3.connect(f"file:{(m.WORK / 'db.sqlite3').as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        return db.execute("SELECT COUNT(*) FROM alert_over").fetchone()[0]
    finally:
        db.close()


def idle_alerts(console):
    listed = console.json("GET", "/api/automation/alerts?limit=20")[1]
    listed = listed.get("alerts", []) if isinstance(listed, dict) else listed
    return [a for a in listed if "idle_duration" in a.get("message", "")]


def main():
    m.OUT.mkdir(parents=True, exist_ok=True)
    m.WORK.mkdir(parents=True, exist_ok=True)
    m.certificate = certificate
    os.environ.update(PUBLIC_SERVER_ID="127.0.0.1", RUSTDESK_API_TLS="auto")
    if not m.start_server():
        return
    console = m.Console()
    m.check("the admin signs in", console.sign_in())
    installed = subprocess.run([os.environ["SETUP"], "--silent-install"], timeout=420).returncode
    m.check("the app installs", installed == 0 and APP.exists(), f"exit {installed}")
    key = (m.WORK / "id_ed25519.pub").read_text().strip()
    # By an administrator, so this server may set the app's locked settings
    joined = subprocess.run([str(APP), "--config", f"host=127.0.0.1:21116,key={key},api={m.BASE}/client-api"], capture_output=True, text=True, timeout=180)
    m.record("INFO", "the app gets the server", f"exit {joined.returncode} {(joined.stdout + joined.stderr).replace(key, '<key>')[-300:]}")
    pending = m.wait_for(lambda: console.json("GET", "/api/enrollment/pending")[1], 180, 3)
    if not m.check("the app asks to join", pending):
        return
    m.check("the admin approves it", console.call("POST", f"/api/enrollment/approve/{pending[0]['device_id']}", {})[0] == 200)
    device = m.wait_for(lambda: next((d["id"] for d in console.json("GET", "/api/devices")[1]["devices"] if d.get("online")), None), 180, 3)
    if not m.check("the console lists it online", device):
        return
    _, org = console.json("POST", "/api/panel/org", {"name": "Idle", "slug": "idle"})
    org = org.get("id") or org.get("organization", {}).get("id") or console.json("GET", "/api/panel/org")[1]["organizations"][0]["id"]
    m.check("the computer is in an organization", console.call("POST", f"/api/panel/org/{org}/devices", {"device_id": device})[0] in (200, 201))
    m.check("its policy turns the idle time on", console.call("PUT", f"/api/panel/policies/{org}/security", {"share_idle_time": True})[0] == 200)
    m.check("a rule asks for ten minutes", console.call("POST", "/api/automation/rules", {
        "name": "Unused", "condition_type": "idle_duration", "condition_op": "gt", "condition_value": 600, "cooldown_seconds": 300})[0] == 201)
    m.record("INFO", "sessions", ps("Get-Process neodesk, python | ForEach-Object { \"$($_.Name) $($_.Id) session $($_.SessionId)\" }").replace("\n", ", "))
    option = m.wait_for(lambda: "Y" in subprocess.run([str(APP), "--option", "telemetry-idle-enabled"], capture_output=True, text=True, timeout=60).stdout, 240, 10)
    m.check("the policy reaches the app", option)

    move_mouse()
    m.check("an input counts for Windows", idle_seconds() < 5, f"{idle_seconds():.0f} s")
    alert, own = None, 0.0
    end = time.monotonic() + 16 * 60
    while time.monotonic() < end and not alert:
        own = idle_seconds()
        alert = next(iter(idle_alerts(console)), None)
        time.sleep(3)
    if not m.check("the rule raises an alert", alert, f"Windows says {own:.0f} s"):
        return
    told = int(re.search(r"idle_duration = (\d+)", alert["message"])[1])
    m.check("the app told whole minutes", told % 60 == 0 and told > 600, told)
    m.check("which is what Windows says, to the minute", 0 <= own - told < 75, f"the app {told} s, Windows {own:.0f} s")
    m.check("the rule holds", stretches() == 1, stretches())
    move_mouse()
    m.check("an input ends it", m.wait_for(lambda: stretches() == 0, 240, 5), stretches())
    m.check("there was one alert", len(idle_alerts(console)) == 1, len(idle_alerts(console)))


if __name__ == "__main__":
    try:
        main()
    finally:
        log = m.WORK / "server.log"
        if log.exists():
            text = log.read_text(encoding="utf-8", errors="replace").replace(m.PASSWORD, "***")
            (m.OUT / "server.log").write_text("\n".join(l for l in text.splitlines() if "token" not in l.lower())[-60000:], encoding="utf-8")
    sys.exit(1 if m.failed else 0)
