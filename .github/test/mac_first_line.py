#!/usr/bin/env python3
"""The first install on a Mac with the console's line, for NeoDesk Desktop and
Companion (test repo only).

1. A Mac that never had the app. The console makes an invite, and its
   install.sh goes to `sudo sh`, which keeps the person's HOME. The script is
   the server's own, with two changes: the app comes from the disk image under
   test instead of the console's download, and it also knows the bundle name of
   NeoDesk Desktop.
2. The person opens the app: the same ID as the console got, the server is
   set, the computer is online.
3. The app installs its service: the same ID, still online. Without the
   service's processes the computer goes offline, and with them it is back:
   it is they who keep it online.

Env: DMG, APP (desktop or companion), OUT, SERVER_NEW, E2E_PART, E2E_REPO,
RELEASES. Needs PyNaCl (mac_profile.py).
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import console_e2e as e
from mac_profile import AGENT, AGENT_JOB, DAEMON, HERE, NEW, SERVICE, Profile, install, sh, wait_for

PROGRAM = Path(f"/Applications/{NEW}.app/Contents/MacOS/{NEW}")
DOWNLOAD = re.compile(r'^\s*curl -fsSL -o "\$dmg" .*$', re.M)


def traces(p):
    """What an earlier NeoDesk would have left."""
    _, apps = sh("sh", "-c", "ls -d /Applications/NeoDesk*.app /Library/LaunchDaemons/sk.neode.* /Library/LaunchAgents/sk.neode.* 2>/dev/null")
    _, prefs = sh("sudo", "sh", "-c", f"ls -d '{Path.home()}'/Library/Preferences/sk.neode.* /var/root/Library/Preferences/sk.neode.* 2>/dev/null")
    return (apps + prefs).split("\n")[:-1]


def owners(folder):
    return [line.split("/")[-1] + " " + line.split(" /")[0] for line in sh("sudo", "sh", "-c", f"stat -f '%Su %Lp %N' '{folder}'/*.toml 2>/dev/null")[1].splitlines()]


def identity():
    found = re.findall(r"^\d{6,}$", sh(PROGRAM, "--get-id")[1], re.M)
    return found[-1] if found else ""


def live(device_id):
    return (e.peer(device_id) or {}).get("live_online") is True


def main():
    p = Profile(e.OUT, e.check, e.info)
    for tool in ("read_text",):
        code, out = sh("swiftc", "-O", "-o", p.work / tool, HERE / f"{tool}.swift", timeout=300)
        e.check(f"{tool} is built", code == 0, out[-300:])
    person, roots = p.folder(NEW), p.folder(NEW, True)
    e.check("this Mac never had NeoDesk", not traces(p), traces(p))
    e.check("the person is an administrator", p.is_admin()[0], p.is_admin()[1])
    kept = sh("sudo", "printenv", "HOME")[1].strip()
    e.check("sudo leaves a command the person's home", kept == str(Path.home()), kept)
    server = e.Server(os.environ["SERVER_NEW"], "new", {"KEYS_PATH": str(e.SRV)})
    server.start()

    def server_set(step, root=False):
        """The ID and the server in the app's settings files."""
        settings = p.read(NEW, root)[1].get("options", {})
        named, key = settings.get("custom-rendezvous-server", ""), settings.get("key", "")
        e.check(f"{step}: the server is set in the {'service' if root else 'person'}'s settings", "127.0.0.1" in named and key == e.server_key(), f"ID server {named!r}, key matches: {key == e.server_key()}")

    def online(step, device_id):
        e.check(f"{step}: the computer is online", wait_for(lambda: live(device_id), 150), json.dumps(e.short(e.peer(device_id), ("id", "live_online", "last_online"))))

    try:
        c = e.sign_in("new")
        invite = e.make_invite(c, "First install")

        # 1. The console's line
        code, script = sh("curl", "-fsSL", f"{invite['link']}/install.sh" + ("" if NEW.endswith("Companion") else "?app=desktop"))
        (e.OUT / "install.sh").write_text(script, encoding="utf-8")
        e.info("the script as served knows this app's bundle name", f'"$mnt/{NEW}.app"' in script)
        dmg = os.environ["DMG"]
        changed, downloads = DOWNLOAD.subn(lambda _: f"cp '{dmg}' \"$dmg\"", script)
        changed = changed.replace("NeoDesk.app", "NeoDesk Desktop.app")
        e.check("the console serves its install script", code == 0 and downloads == 1 and '--join "$BASE/join/$CODE"' in changed, f"exit {code}, {downloads} download replaced")
        (e.OUT / "install-as-run.sh").write_text(changed, encoding="utf-8")
        ran = subprocess.run(["sudo", "sh"], input=changed, capture_output=True, text=True, timeout=400)
        said = (ran.stdout + ran.stderr).strip()
        e.check("the console's line installs the app and joins", ran.returncode == 0 and PROGRAM.exists(), f"exit {ran.returncode} {said[-500:]}")
        e.info("the build", sh(PROGRAM, "--version")[1].strip()[-40:])
        e.info("the signature", " ".join(line for line in sh("codesign", "-dv", f"/Applications/{NEW}.app")[1].splitlines() if line.startswith(("Identifier", "TeamIdentifier"))))
        printed = re.findall(r"ID: (\d{6,})", said)
        _, detail = c.json("GET", f"/api/onboard/invites/{invite['invite']['id']}")
        devices = [str(d.get("device_id") or d.get("id") or "") for d in detail.get("devices") or []]
        device_id = devices[0] if devices else ""
        e.check("the console got the computer's ID", device_id and printed == [device_id], f"console {devices}, printed {printed}")
        e.check("no service is installed yet", not Path(DAEMON).exists() and not Path(AGENT).exists())
        e.info("after the line: the person's settings files", owners(person))
        e.info("after the line: root's settings files", owners(roots))
        e.info("after the line: online", live(device_id))
        if not device_id:
            return

        # 2. The person opens the app
        e.check("before it is opened the computer is offline", not live(device_id))
        code, out = sh("open", "-a", f"/Applications/{NEW}.app")
        e.check("the app opens", code == 0, out)
        time.sleep(20)
        now = wait_for(identity, 90)
        e.check("opened: the same ID as the console got", now == device_id, f"{device_id} / {now}")
        server_set("opened")
        online("opened", device_id)
        e.info("opened: the text in the window", " ".join(p.text("opened").split())[:600])
        e.info("opened: the person's settings files", owners(person))

        # 3. The service
        install(p, PROGRAM)
        p.quit(NEW)
        e.info("the service's processes", [line.strip() for line in sh("ps", "-axo", "user=,command=")[1].splitlines() if f"{NEW}.app/Contents/MacOS/" in line or "/service" in line and "NeoDesk" in line])
        now = wait_for(identity, 90)
        e.check("with the service: the same ID", now == device_id, f"{device_id} / {now}")
        held = p.facts(NEW, root=True)["ID"]
        e.check("with the service: the service keeps this ID", held == device_id, f"{device_id} / {held}")
        server_set("with the service", root=True)
        online("with the service", device_id)
        sh("open", "-a", f"/Applications/{NEW}.app")
        time.sleep(15)
        e.info("with the service: the text in the window", " ".join(p.text("with-the-service").split())[:600])
        time.sleep(45)
        e.check("with the service: still online a minute later", live(device_id))
        # The window has to be gone, so that only the service's processes are left
        p.quit(NEW)
        sh("launchctl", "bootout", f"gui/{p.uid}/{AGENT_JOB}")
        sh("sudo", "launchctl", "bootout", SERVICE)
        e.check("without the service's processes the computer goes offline", wait_for(lambda: not live(device_id), 240))
        sh("sudo", "launchctl", "bootstrap", "system", DAEMON)
        sh("launchctl", "bootstrap", f"gui/{p.uid}", AGENT)
        online("the service started again", device_id)
        now = wait_for(identity, 60)
        e.check("the service started again: the same ID", now == device_id, f"{device_id} / {now}")
        _, listed = c.json("GET", f"/api/onboard/invites/{invite['invite']['id']}")
        e.check("the invite still names this one computer", len(listed.get("devices") or []) == 1, len(listed.get("devices") or []))
    finally:
        sh("screencapture", "-x", e.OUT / "screen.png")
        e.keep_app_logs()
        server.stop()


if __name__ == "__main__":
    with e.section("the first install"):
        main()
    sys.exit(e.summary())
