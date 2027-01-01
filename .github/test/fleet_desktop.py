#!/usr/bin/env python3
"""What the console sets up on a Linux computer with NeoDesk Desktop while a
person is signed in: DNS servers and a proxy. The app runs as the person, so the
background service sets them up, once its key is approved. They go with the
package, come back after a reinstall that kept the settings, stay over an update
and go when the computer leaves its server. Every check reads the system itself.
Runs as root.

Env: ACTION invite (an administrator joins with a link) or installer (the
server is in /etc/neodesk/neodesk-install.txt before the first start); OLD the
folder with the deb; SUDO_USER who runs the commands; those of fleet_lib.py.
"""
import os, re, shutil, subprocess, sys, time
from pathlib import Path

import dlp_lib
from allowed_lib import invite, need
from fleet_lib import CONSOLE_DNS, LINUX_RESOURCES, OUT, PROXY, WORK, all_applied, check, finish, linux_state, listed, run, say, server_record, set_up, start_server, wait_for

ACTION = os.environ["ACTION"]
FILE = Path("/etc/neodesk/neodesk-install.txt")
PERSON = os.environ.get("PERSON", "ndperson")
# The console over https: only such a link lets a server manage the computer
LINKS = "https://localhost:3443"


def sudo_neodesk(*args):
    """As an administrator types it."""
    return run(["runuser", "-u", os.environ["SUDO_USER"], "--", "sudo", "neodesk", *args], 180)


def active():
    return run(["systemctl", "is-active", "neodesk"])[1]


def servers():
    """The app's process that talks to the server, in the person's session."""
    return [line for line in run(["ps", "-eo", "user:20,args"])[1].splitlines() if line.startswith(PERSON) and "neodesk --server" in line]


def package():
    # The artifact's folder has the file's name
    return next(p for p in Path(os.environ["OLD"]).rglob("neodesk-*.deb") if p.is_file()).resolve()


def install(console, key, when):
    """The package, and the server that manages the computer."""
    run(["systemctl", "mask", "--runtime", "neodesk"])
    code, out = run(["apt-get", "install", "-y", package()], 600)
    need(f"{when}: the package is installed", code == 0, f"exit {code} {out[-300:]}")
    if ACTION == "installer":
        FILE.parent.mkdir(mode=0o755, exist_ok=True)
        FILE.touch(0o600)
        FILE.write_text(f"product=desktop\nserver=127.0.0.1\nkey={key}\napi={dlp_lib.APP}\n")
    for args in (["unmask", "--runtime", "neodesk"], ["daemon-reload"], ["start", "neodesk"]):
        run(["systemctl", *args])
    need(f"{when}: the app runs for the person", wait_for(lambda: active() == "active" and servers(), 90), f"service {active()}, {servers()}")
    if ACTION == "invite":
        code, out = sudo_neodesk("--join", invite(console).replace("http://127.0.0.1:3375", LINKS))
        need(f"{when}: an administrator joins with a link, and the server manages the computer", code == 0 and FILE.exists(), f"exit {code} {out[-400:]}")
    elif when == "first":
        code, out = run(["runuser", "-l", PERSON, "-c", f"neodesk --join '{invite(console)}'"], 180)
        need("the person joins the server with a link", code == 0, f"exit {code} {out[-300:]}")
    # The join starts the service again
    need(f"{when}: the app still runs for the person", wait_for(lambda: active() == "active" and servers(), 60), f"service {active()}, {servers()}")


def waiting_key(console, device):
    keys = console("GET", "/api/onboard/service-keys")[1].get("keys") or []
    return next((k["fingerprint"] for k in keys if k["device_id"] == device), None)


def approve(console, device, when):
    fingerprint = wait_for(lambda: waiting_key(console, device), 120)
    need(f"{when}: the key of the computer's service waits for approval", fingerprint)
    status, answer = console("POST", "/api/onboard/service-keys/approve", {"keys": [f"{device}={fingerprint}"]})
    need(f"{when}: an administrator of the server approves it", status == 200 and not any(r.get("error") for r in answer.get("results") or []), f"HTTP {status} {str(answer)[:200]}")


def applied(console, org, device, when):
    began = time.monotonic()
    there = lambda s: s["dns"] == CONSOLE_DNS and s["sign-in"] == s["apt"] == f"http://{PROXY}"  # noqa: E731
    wait_for(lambda: there(linux_state()) and all_applied(console, org), 180, 4)
    state = linux_state()
    say("STATE", f"{when}, {time.monotonic() - began:.0f} s after the approval", str(state))
    check(f"{when}: the console's DNS servers are set", state["dns"] == CONSOLE_DNS, str(state["dns"]))
    check(f"{when}: the console's proxy is set, for a sign-in and for apt", state["sign-in"] == state["apt"] == f"http://{PROXY}", str(state))
    check(f"{when}: the console says so for each", all_applied(console, org), f"{[(r['name'], r.get('applied')) for r in listed(console, org)]} {server_record(device)}")


def logs():
    (OUT / "service.log").write_text(run(["journalctl", "-u", "neodesk", "--no-pager"])[1])
    for name, folder in (("root", Path("/root")), (PERSON, Path("/home") / PERSON)):
        for log in folder.glob(".local/share/logs/*"):
            shutil.copytree(log, OUT / "logs" / name / log.name, dirs_exist_ok=True)


def test():
    if PERSON == "ndperson":
        code, out = run(["bash", Path(__file__).with_name("linux-desktop.sh"), "up", PERSON], 600)
        need("a person is signed in to a desktop", code == 0, out[-400:])
    before = linux_state()
    say("STATE", "before the app", str(before))
    check("nothing of the console's is there", not before["files"] and CONSOLE_DNS[0] not in before["dns"], str(before))
    console, key = start_server(dlp_lib.APP)
    dlp_lib.https_front()
    subprocess.Popen([sys.executable, Path(__file__).with_name("tls_front.py"), "3443", "3375", WORK / "front.pem", WORK / "front.key", "http"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        install(console, key, "first")
        get_id = lambda: wait_for(lambda: (re.findall(r"^\d{6,}$", sudo_neodesk("--get-id")[1], re.M) or [""])[0], 60)  # noqa: E731
        device = get_id()
        wait_for(lambda: waiting_key(console, device), 120)
        org = set_up(console, device, LINUX_RESOURCES)
        # The app says what the service takes with its first signed heartbeat
        # after the join, which can be a minute and a half later
        wait_for(lambda: all(r.get("waiting") == 1 for r in listed(console, org)), 180, 4)
        rows, state = listed(console, org), linux_state()
        check("until the key is approved nothing is set up, and the console says what it waits for", rows and all(r.get("waiting") == 1 and not r.get("applied") for r in rows) and not state["files"],
              f"{[(r['name'], r.get('waiting'), r.get('applied')) for r in rows]} {state['files']}")
        approve(console, device, "first")
        applied(console, org, device, "first")

        code, out = run(["apt-get", "remove", "-y", "neodesk"], 300)
        after = linux_state()
        check("uninstall: the DNS servers and the proxy are gone", code == 0 and after == before, f"exit {code} {after} before {before}")
        install(console, key, "again")
        check("again: it is the same computer", get_id() == device, f"{get_id()} before {device}")
        approve(console, device, "again")
        applied(console, org, device, "again")

        # Over itself, which the package takes for an update
        code, out = run(["apt-get", "install", "-y", "--reinstall", package()], 600)
        up = wait_for(lambda: active() == "active" and servers(), 90)
        looks = []
        for _ in range(8):
            looks.append(linux_state())
            time.sleep(8)
        has = looks[0]
        check("update: the DNS servers and the proxy stay, in every look for a minute", code == 0 and up and has["dns"] == CONSOLE_DNS and all(look == has for look in looks), f"exit {code} {looks[0]} {looks[-1]}")

        code, out = sudo_neodesk("--leave-server")
        # The service waits a minute, in case the settings are only changing
        wait_for(lambda: linux_state() == before, 150, 4)
        after = linux_state()
        check("--leave-server: without a server that is allowed the DNS servers and the proxy go", code == 0 and after == before, f"exit {code} {after} {out[-200:]}")
    finally:
        logs()


finish(test)
