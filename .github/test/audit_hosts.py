"""The device audit file where a session host of the signed-in person
handles the sessions and the root service writes (console_e2e.py, parts
mac-audit and linux-desktop-audit, neo-stk/neodesk#925): NeoDesk Desktop of
desktop_run. `e` is console_e2e itself."""

import json
import os
import random
import re
import subprocess
import threading
import time
from pathlib import Path

MAC_FILE = "/Library/Logs/NeoDesk Audit/device-audit.json"
LINUX_FILE = "/var/lib/neodesk-audit/device-audit.json"
LINUX_BIN = "/usr/share/neodesk/neodesk"


class Host:
    """What differs between the two systems."""

    def __init__(self, e):
        self.e = e
        self.file = MAC_FILE if e.MAC else LINUX_FILE
        self.folder = str(Path(self.file).parent)

    def app(self, *args):
        if not self.e.MAC:
            return self.e.linux_app(*args)
        _, out = self.e.run(["sudo", str(self.e.MAC_DESKTOP / "Contents/MacOS" / self.e.MAC_DESKTOP.stem), *args], 60)
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        return lines[-1] if lines else ""

    def rights(self, path):
        args = ["-f", "%Su %Sg %Lp"] if self.e.MAC else ["-c", "%U %G %a"]
        return subprocess.run(["sudo", "stat", *args, path], capture_output=True, text=True, timeout=30).stdout.strip()

    def text(self):
        return subprocess.run(["sudo", "cat", self.file], capture_output=True, timeout=30).stdout.decode("utf-8", "replace")

    def lines(self):
        return [json.loads(line) for line in self.text().splitlines() if line.strip()]

    def hosts(self):
        """The person's --server processes: account and process id."""
        _, out = self.e.run(["ps", "-axo", "user=,pid=,args="], 30)
        program = f"{self.e.MAC_DESKTOP}/Contents/MacOS/" if self.e.MAC else LINUX_BIN + " "
        return [line.split()[:2] for line in out.splitlines() if program in line and "--server" in line and not line.startswith("root") and "sudo" not in line]

    def restart(self):
        if self.e.MAC:
            self.e.run(["sudo", "launchctl", "kickstart", "-k", "system/sk.neode.neodesk_service"], 60)
        else:
            self.e.sh("sudo systemctl restart neodesk", 60)


def kind(line):
    return line.get("neodesk", {}).get("event", {}).get("type")


def install_mac(e, c):
    dmgs = sorted(Path("run-desktop-mac").rglob("*.dmg"))
    if not e.check("u: the Desktop build has a dmg", bool(dmgs), dmgs):
        return None
    mnt = e.WORK / "dmg-desktop"
    mnt.mkdir(exist_ok=True)
    e.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mnt), str(dmgs[0])], 300)
    code, out = e.run(["sudo", "ditto", str(mnt / e.MAC_DESKTOP.name), str(e.MAC_DESKTOP)], 300)
    e.run(["hdiutil", "detach", str(mnt), "-force"], 120)
    e.run(["sudo", "xattr", "-cr", str(e.MAC_DESKTOP)], 60)
    if not e.check("u: NeoDesk Desktop is in /Applications", code == 0, out.strip()[-200:]):
        return None
    code, out = e.run(["sudo", str(e.MAC_DESKTOP / "Contents/MacOS" / e.MAC_DESKTOP.stem), "--install-service"], 300)
    e.info("u: --install-service", f"exit {code} {out.strip()[-200:]}")
    return Host(e)


def install_linux(e, c):
    deb = next(iter(sorted(p for p in Path(os.environ.get("RUN_DESKTOP", "run-desktop")).rglob("neodesk-*.deb") if p.is_file())), None)
    if not e.check("u: the Desktop build's deb is there", bool(deb), deb):
        return None
    up, out = e.desktop_session("up")
    if not e.check("u: a person is signed in to a desktop on seat0", up, out):
        return None
    code, out = e.sh(f"sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq '{deb}'", 900)
    e.check("u: NeoDesk Desktop installs with its service", code == 0, out.strip()[-300:])
    return Host(e)


def audit(e, c):
    host = install_mac(e, c) if e.MAC else install_linux(e, c)
    if not host:
        return
    me = os.environ.get("USER") or e.run(["id", "-un"], 10)[1].strip()
    person = me if e.MAC else e.LINUX_PERSON
    servers = e.wait_for(host.hosts, 90, 2) or []
    e.check("u: the session host runs as the signed-in person", bool(servers) and all(s[0] == person for s in servers), servers)
    device_id = e.wait_for(lambda: re.fullmatch(r"\d{6,}", host.app("--get-id")) and host.app("--get-id"), 90, 2) or ""
    if not e.check("u: Desktop has an ID", bool(device_id), device_id):
        return
    # A build of a branch updates itself to the newest release within a
    # minute, and the rest would test that one
    host.app("--option", "allow-auto-update", "N")
    e.check("u: the build under test doesn't update itself", host.app("--option", "allow-auto-update") == "N")
    e.set_server_by_cli(lambda option, value: host.app("--option", option, value))
    e.approve_if_waiting(c, "u", device_id)
    e.check("u: the server sees it online", e.online(device_id), device_id)
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    host.app("--password", password)

    e.check("u: no file is there before it is switched on", host.rights(host.file) == "", host.rights(host.file))
    host.app("--option", "nd-audit-file", "Y")
    first = e.wait_for(host.lines, 60, 1) or [{}]
    e.check("u: switching on is the file's first line", kind(first[0]) == "client.audit_changed", first[:2])
    group = "wheel" if e.MAC else "root"
    rights = (host.rights(host.folder), host.rights(host.file))
    e.check("u: root owns the folder (0750) and the file (0640)", rights == (f"root {group} 750", f"root {group} 640"), rights)
    denied = subprocess.run(["cat", host.file] if e.MAC else ["sudo", "-u", person, "cat", host.file], capture_output=True, timeout=30).returncode != 0
    e.info("u: the person reads the file", "no" if denied else "yes")

    def session(label, then):
        """A Viewer session: `then` runs once the audit file has its start."""
        mark = len(host.lines())
        holder = {}
        t = threading.Thread(target=lambda: holder.update(session=e.held_session(device_id, password, label)), daemon=True)
        t.start()
        started = e.wait_for(lambda: [x for x in host.lines()[mark:] if kind(x) == "client.session.started"], 240, 1) or []
        if e.check(f"u: {label}: the session's start is in the file", bool(started), [kind(x) for x in host.lines()[mark:]]):
            body = started[0]["neodesk"]
            e.check(f"u: {label}: the root service wrote it from the session host's report", body["event"].get("observed_by") == "session_host", body["event"])
            info = body.get("session") or {}
            e.check(f"u: {label}: it says how the caller got in", info.get("auth") == "permanent_password" and info.get("unattended") == "yes" and info.get("kind") == "remote", info)
            then()
            ended = e.wait_for(lambda: [x for x in host.lines()[mark:] if kind(x) == "client.session.ended"], 150, 1) or []
            e.check(f"u: {label}: its end is there, of the same session", bool(ended) and ended[0]["neodesk"]["session"].get("id") == info.get("id"), ended[:1])
            t.join(200)
            return dict(ended[0]["neodesk"].get("session") or {}, reason=ended[0]["neodesk"]["event"].get("reason")) if ended else {}
        t.join(200)
        return {}

    def kill_host():
        for _, pid in host.hosts():
            e.run(["sudo", "kill", "-9", pid], 10)

    ended = session("a session host that dies", kill_host)
    e.check("u: the end's reason is session_host_stopped", ended.get("reason") == "session_host_stopped", ended)
    back = e.wait_for(host.hosts, 90, 2)
    e.check("u: a new session host comes up", bool(back), back)
    e.check("u: the server sees it online again", e.online(device_id), device_id)
    time.sleep(20)
    ended = session("an ordinary session", lambda: None)  # the Viewer leaves by itself
    e.check("u: an ordinary end has a duration and another reason", ended.get("duration_s", 0) > 0 and ended.get("reason") == "peer_left", ended)
    e.check("u: no line holds the password", password not in host.text())

    mark, before = len(host.lines()), host.hosts()
    host.restart()
    kinds = e.wait_for(lambda: (lambda k: k if "client.service.started" in k else None)([kind(x) for x in host.lines()[mark:]]), 90, 2) or [kind(x) for x in host.lines()[mark:]]
    e.check("u: a restart of the service writes its stop, then its start", "client.service.stopped" in kinds and "client.service.started" in kinds
            and kinds.index("client.service.stopped") < kinds.index("client.service.started"), kinds)

    # An option set while no session host runs reaches the service only at
    # its next start
    e.wait_for(lambda: host.hosts() and host.hosts() != before, 90, 2)
    time.sleep(10)
    host.app("--option", "nd-audit-file", "N")
    off = e.wait_for(lambda: (lambda x: kind(x) == "client.audit_changed" and x["neodesk"].get("change", {}).get("new") == "off")(host.lines()[-1]), 60, 1)
    count = len(host.lines())
    host.restart()
    time.sleep(15)
    e.check("u: switching off is the last line, also after a restart", bool(off) and len(host.lines()) == count, [kind(x) for x in host.lines()[-3:]])
    for i, line in enumerate(host.lines()):
        if line.get("integration") != "neodesk" or line["neodesk"]["event"].get("origin") != "device":
            e.check("u: every line is a whole event of the device", False, f"{i} {line}")
            break
    else:
        e.check("u: every line is a whole event of the device", True, f"{len(host.lines())} lines")
    versions = {line["neodesk"].get("client", {}).get("version") or line["neodesk"].get("device", {}).get("client_version") for line in host.lines()}
    e.info("u: the versions in the lines", versions)
    if e.MAC:
        e.check("u: no update ran during the test", not e.mac_root_log_lines(r"Update script launched"), e.mac_root_log_lines())
    (e.OUT / "device-audit.json").write_text(host.text(), encoding="utf-8")
