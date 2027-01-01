#!/usr/bin/env python3
"""The console's data protection policy on a Linux computer with NeoDesk
Desktop, with the browser as the other side. Runs as root.

Env: OLD the folder with the deb; SUDO_USER who runs the commands; those of
fleet_lib.py.
"""
import os
import re
import shutil
import time
from pathlib import Path

import dlp_lib as dlp
from allowed_lib import invite, need
from fleet_lib import OUT, block_usb, finish, run, say, start_server, usb_follows, wait_for

PERSON = "ndperson"
HOME = Path("/home") / PERSON
KEPT = Path("/etc/neodesk/neodesk-dataprotection.json")


def sudo_neodesk(*args):
    """As an administrator types it."""
    return run(["runuser", "-u", os.environ["SUDO_USER"], "--", "sudo", "neodesk", *args], 180)


def allow_server():
    """Right after the join the service may not have the person's server yet,
    and the command says to run it again."""
    for _ in range(10):
        code, out = sudo_neodesk("--allow-server")
        if code == 0 or "Run the command again" not in out:
            break
        say("INFO", "--allow-server", out.splitlines()[-1])
        time.sleep(2)
    return code, out


def servers():
    """The app's process that takes the sessions, as the person."""
    return [line for line in run(["ps", "-eo", "user:20,args"])[1].splitlines() if line.startswith(PERSON) and "neodesk --server" in line]


def logs():
    (OUT / "service.log").write_text(run(["journalctl", "-u", "neodesk", "--no-pager"])[1])
    for name, folder in (("root", Path("/root")), (PERSON, HOME)):
        for log in folder.glob(".local/share/logs/*"):
            shutil.copytree(log, OUT / "logs" / name / log.name, dirs_exist_ok=True)


def test():
    code, out = run(["bash", Path(__file__).with_name("linux-desktop.sh"), "up", PERSON], 600)
    need("a person is signed in to a desktop", code == 0, out[-400:])
    console, key = start_server(dlp.APP)
    dlp.https_front()
    dlp.block_executables(console)
    block_usb(console)
    for path in dlp.files_at(HOME):
        shutil.chown(path, PERSON, PERSON)
    try:
        # The artifact's folder has the file's name
        deb = next(p for p in Path(os.environ["OLD"]).rglob("neodesk-*.deb") if p.is_file())
        code, out = run(["apt-get", "install", "-y", deb.resolve()], 600)
        need("the package is installed, and the app runs for the person", code == 0 and wait_for(servers, 90), f"exit {code} {out[-300:] if code else ''}, {servers()}")
        code, out = run(["runuser", "-l", PERSON, "-c", f"neodesk --join '{invite(console)}'"], 180)
        need("the person joins the server with a link", code == 0, f"exit {code} {out[-300:]}")
        joined = time.monotonic()
        code, out = allow_server()
        need("an administrator allows the server", code == 0 and key in out, f"exit {code} {out[-300:]}")
        device = wait_for(lambda: (re.findall(r"^\d{6,}$", sudo_neodesk("--get-id")[1], re.M) or [""])[0], 60)
        password = dlp.device_password()
        code, out = sudo_neodesk("--password", password)
        need("the computer has a password", code == 0, f"exit {code} {out[-300:]}")
        dlp.has_the_policy(console, device, KEPT, joined)
        usb_follows(joined)
        dlp.through_the_browser(device, password, HOME)
    finally:
        logs()


finish(test)
