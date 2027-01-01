#!/usr/bin/env python3
"""The console's data protection policy on a Windows computer with NeoDesk
Desktop, with the browser as the other side.

Env: OLD the folder with Desktop's exe; those of fleet_lib.py.
"""
import os
import re
import shutil
import time
from pathlib import Path

import dlp_lib as dlp
from allowed_lib import invite, need
from fleet_lib import OUT, block_usb, finish, run, start_server, usb_follows, wait_for

DESKTOP = "NeoDesk Desktop"
EXE = Path(os.environ["ProgramFiles"]) / DESKTOP / "neodesk.exe"
DATA = Path(os.environ["ProgramData"]) / DESKTOP
KEPT = DATA / "dataprotection/neodesk-dataprotection.json"


def ps(script):
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script])[1]


def service():
    return ps(f"(Get-Service -Name '{DESKTOP}' -ErrorAction SilentlyContinue).Status")


def cli(*args):
    return run([EXE, *args], 180)


def logs():
    service_profile = Path(os.environ["SystemRoot"]) / "ServiceProfiles/LocalService/AppData/Roaming"
    for name, folder in (("data", DATA), ("person", Path(os.environ["APPDATA"]) / DESKTOP), ("service", service_profile / DESKTOP)):
        if (folder / "log").exists():
            shutil.copytree(folder / "log", OUT / "logs" / name, dirs_exist_ok=True)


def test():
    console, key = start_server(dlp.APP)
    dlp.https_front()
    dlp.block_executables(console)
    block_usb(console)
    dlp.files_at(Path.home())
    try:
        setup = next(p for p in sorted(Path(os.environ["OLD"]).rglob("*.exe")) if "aarch64" not in p.name)
        code, out = run([setup, "--silent-install"], 420)
        need("Desktop is installed and its service runs", wait_for(lambda: service() == "Running" and EXE.exists(), 90), f"exit {code} {out[-200:]}")
        cli("--option", "allow-auto-update", "N")
        code, out = cli("--join", invite(console))
        need("the computer joins the server", code == 0, f"exit {code} {out[-300:]}")
        joined = time.monotonic()
        code, out = cli("--allow-server")
        need("an administrator allows the server", code == 0 and key in out, f"exit {code} {out[-300:]}")
        device = wait_for(lambda: (re.findall(r"^\d{6,}$", cli("--get-id")[1], re.M) or [""])[0], 60)
        password = dlp.device_password()
        code, out = cli("--password", password)
        need("the computer has a password", code == 0, f"exit {code} {out[-300:]}")
        dlp.has_the_policy(console, device, KEPT, joined)
        usb_follows(joined)
        dlp.through_the_browser(device, password, Path.home())
    finally:
        logs()


finish(test)
