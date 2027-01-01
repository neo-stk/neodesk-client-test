#!/usr/bin/env python3
"""The audit log of the server when an administrator allows it on a Linux
computer with NeoDesk Desktop, and takes that back. Runs as root.

The installer's server is the one in /etc/neodesk/neodesk-install.txt. It is
there before the app's service starts for the first time, as a script that sets
up computers leaves it. Only root can read it, so the app in the person's
session has no server until the computer joins, and the entry of the first
start waits for that. Linux has no button for Allow, only the command.

Env: OLD the folder with the deb; SUDO_USER who runs the commands; those of
fleet_lib.py.
"""
import os
import re
import shutil
from pathlib import Path

from allowed_lib import ALLOWED, WITHDRAWN, Log, invite, need
from fleet_lib import OUT, check, finish, run, say, start_server, wait_for

APP = "http://127.0.0.1:21121"
FILE = Path("/etc/neodesk/neodesk-install.txt")
PERSON = "ndperson"


def sudo_neodesk(*args):
    """As an administrator types it."""
    return run(["runuser", "-u", os.environ["SUDO_USER"], "--", "sudo", "neodesk", *args], 180)


def active():
    return run(["systemctl", "is-active", "neodesk"])[1]


def servers():
    """The app's process that talks to the server, in the person's session."""
    return [line for line in run(["ps", "-eo", "user:20,args"])[1].splitlines() if line.startswith(PERSON) and "neodesk --server" in line]


def install(key):
    """The package with a server that the installer fixes. The service waits
    until the file is there."""
    # The artifact's folder has the file's name
    deb = next(p for p in Path(os.environ["OLD"]).rglob("neodesk-*.deb") if p.is_file())
    run(["systemctl", "mask", "--runtime", "neodesk"])
    code, out = run(["apt-get", "install", "-y", deb.resolve()], 600)
    need("the package is installed, and its service hasn't started", code == 0 and active() != "active", f"exit {code} {out[-300:] if code else ''}, service {active()}")
    FILE.parent.mkdir(mode=0o755, exist_ok=True)
    FILE.touch(0o600)
    FILE.write_text(f"product=desktop\nserver=127.0.0.1\nkey={key}\napi={APP}\n")
    run(["systemctl", "unmask", "--runtime", "neodesk"])
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "start", "neodesk"])
    need("the service starts, and its --server in the person's session", wait_for(lambda: active() == "active" and servers(), 90), f"service {active()}, {servers()}")


def leave():
    """Takes the server's permission back. The service starts again."""
    code, out = sudo_neodesk("--leave-server")
    noted = lambda: sudo_neodesk("--option", "nd-allowed-server")[1].splitlines()[-1:] == ["none"]  # noqa: E731
    check("--leave-server withdraws the server", code == 0 and not FILE.exists() and wait_for(lambda: active() == "active" and servers() and noted(), 60), f"exit {code} {out[-300:]}")


def logs():
    (OUT / "service.log").write_text(run(["journalctl", "-u", "neodesk", "--no-pager"])[1])
    for name, folder in (("root", Path("/root")), (PERSON, Path("/home") / PERSON)):
        for log in folder.glob(".local/share/logs/*"):
            shutil.copytree(log, OUT / "logs" / name / log.name, dirs_exist_ok=True)


def test():
    code, out = run(["bash", Path(__file__).with_name("linux-desktop.sh"), "up", PERSON], 600)
    need("a person is signed in to a desktop", code == 0, out[-400:])
    console, key = start_server(APP)
    log = Log(console)
    try:
        install(key)
        device = wait_for(lambda: (re.findall(r"^\d{6,}$", sudo_neodesk("--get-id")[1], re.M) or [""])[0], 60)
        code, out = run(["runuser", "-l", PERSON, "-c", f"neodesk --join '{invite(console)}'"], 180)
        need("the person joins the server with a link", code == 0, f"exit {code} {out[-300:]}")
        log.gets("the first start with the installer's server", device, ALLOWED, "installer")
        run(["systemctl", "restart", "neodesk"])
        wait_for(lambda: active() == "active" and servers(), 60)
        log.gets_nothing("another start")

        leave()
        log.may_get("--leave-server with the installer's server", WITHDRAWN, "command_line", "neo-stk/neodesk-client#658")
        code, out = sudo_neodesk("--allow-server")
        check("--allow-server allows the server", code == 0 and key in out, f"exit {code} {out[-300:]}")
        log.gets("--allow-server", device, ALLOWED, "command_line")
        code, out = sudo_neodesk("--allow-server")
        say("INFO", "--allow-server once more", f"exit {code}")
        log.gets_nothing("--allow-server once more")
        leave()
        log.gets("--leave-server", device, WITHDRAWN, "command_line")
        log.ends()
    finally:
        logs()


finish(test)
