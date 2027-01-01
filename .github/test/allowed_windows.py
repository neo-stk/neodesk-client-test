#!/usr/bin/env python3
"""The audit log of the server when an administrator allows it on a Windows
computer, and takes that back.

The installer's server is the Companion's: its MSI fixes the one in SERVER=.
The rest is NeoDesk Desktop, with the Allow button of its Server page and with
the command. --leave-server is for Linux only. On Windows a server loses the
permission when an administrator joins it again at another address, over plain
http.

Env: OLD the folder with Desktop's exe; COMPANION the one with the Companion's
MSI; those of fleet_lib.py.
"""
import os
import re
import shutil
import subprocess
import time
import types
from pathlib import Path

import win_rights
from allowed_lib import ALLOWED, WITHDRAWN, Log, invite, need
from fleet_lib import OUT, WORK, check, device_token, finish, run, say, start_server, wait_for

APP, OTHER = "http://127.0.0.1:21121", "http://localhost:21121"
DESKTOP, COMPANION = "NeoDesk Desktop", "NeoDesk Companion"


def ps(script, timeout=120):
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "$ProgressPreference='SilentlyContinue'; " + script], timeout)[1]


def exe(app):
    return Path(os.environ["ProgramFiles"]) / app / "neodesk.exe"


def service(app):
    return ps(f"(Get-Service -Name '{app}' -ErrorAction SilentlyContinue).Status")


def cli(app, *args):
    return run([exe(app), *args], 180)


def device_id(app):
    return wait_for(lambda: (re.findall(r"^\d{6,}$", cli(app, "--get-id")[1], re.M) or [""])[0], 60)


def package(folder, pattern):
    return next(p for p in sorted(Path(os.environ[folder]).rglob(pattern)) if "aarch64" not in p.name and "arm64" not in p.name)


def logs():
    data = Path(os.environ["ProgramData"])
    service_profile = Path(os.environ["SystemRoot"]) / "ServiceProfiles/LocalService/AppData/Roaming"
    for app in (DESKTOP, COMPANION):
        for name, folder in (("data", data), ("person", Path(os.environ["APPDATA"])), ("service", service_profile)):
            if (folder / app / "log").exists():
                shutil.copytree(folder / app / "log", OUT / "logs" / app / name, dirs_exist_ok=True)


def companion(console, key, log):
    """The MSI with a server, its first start and one more."""
    msi = package("COMPANION", "*.msi")
    # The MSI's own log has the token, so it isn't for the artifact
    code, _ = run(["msiexec.exe", "/i", msi, "SERVER=127.0.0.1:21116", f"KEY={key}", f"API={APP}", f"TOKEN={device_token(console)}", "/qn", "/norestart", "/l*v", WORK / "msi.log"], 600)
    need("the Companion is installed with a server, and its service runs", wait_for(lambda: service(COMPANION) == "Running", 90), f"exit {code}, service {service(COMPANION)}")
    device = device_id(COMPANION)
    log.gets("the first start with the installer's server", device, ALLOWED, "installer")
    ps(f"Restart-Service -Name '{COMPANION}' -Force")
    wait_for(lambda: service(COMPANION) == "Running", 60)
    log.gets_nothing("another start")
    logs()
    code, _ = run(["msiexec.exe", "/x", msi, "/qn", "/norestart"], 600)
    need("the Companion is removed", wait_for(lambda: not service(COMPANION) and not exe(COMPANION).exists(), 90), f"exit {code}")
    # Desktop has the same ID with a key of its own
    status, answer = console("DELETE", f"/api/devices/{device}")
    say("INFO", "the console deletes the computer", f"HTTP {status} {str(answer)[:200]}")


def ui(action, name=""):
    code, out = run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", Path(__file__).with_name("ui.ps1"),
                     "-Action", action, "-Title", DESKTOP, *(["-Name", name] if name else [])], 90)
    say("INFO", f"window: {action} {name}", " ".join(out.split())[:200])
    return code == 0, out


def shot(name):
    ps("Add-Type -AssemblyName System.Windows.Forms, System.Drawing; $b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
       "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
       f"$bmp.Save('{OUT / name}.png')")


def allow_on_the_page():
    """Settings, Server, Allow, and Yes in the window that names the server."""
    window = subprocess.Popen([str(exe(DESKTOP))], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    there = lambda name: wait_for(lambda: ui("click", name)[0], 60, 2)  # noqa: E731
    wait_for(lambda: ui("dump")[0], 60, 2)
    ui("click", "Maximize")
    time.sleep(2)
    opened = there("Settings") and there("Server")
    time.sleep(2)
    (OUT / "server-page.txt").write_text(ui("dump")[1], encoding="utf-8")
    shot("server-page")
    need("the Server page has the Allow button", opened and there("Allow"))
    windows = types.SimpleNamespace(ps=ps)
    asked = wait_for(lambda: win_rights.question(windows), 40, 2)
    shot("question")
    need("the window asks the administrator", asked and "pressed" in win_rights.question(windows, "Yes"), str(asked)[:300])
    time.sleep(3)
    run(["taskkill", "/PID", window.pid, "/T", "/F"])


def desktop(console, key, log):
    code, out = run([package("OLD", "*.exe"), "--silent-install"], 420)
    need("Desktop is installed and its service runs", wait_for(lambda: service(DESKTOP) == "Running" and exe(DESKTOP).exists(), 90), f"exit {code} {out[-200:]}")
    cli(DESKTOP, "--option", "allow-auto-update", "N")
    code, out = cli(DESKTOP, "--join", invite(console))
    need("the computer joins the server", code == 0, f"exit {code} {out[-300:]}")
    device = device_id(DESKTOP)
    log.gets_nothing("a join over plain http")
    allow_on_the_page()
    log.gets("Allow on the Server page", device, ALLOWED, "server_page")

    cli(DESKTOP, "--option", "api-server", OTHER)
    log.gets_nothing("another setting of an administrator", 5)
    code, out = cli(DESKTOP, "--join", invite(console))
    check("the computer joins the server again at another address", code == 0, f"exit {code} {out[-300:]}")
    log.gets("a join at another address", device, WITHDRAWN, "command_line")

    code, out = cli(DESKTOP, "--allow-server")
    check("--allow-server allows the server", code == 0 and key in out, f"exit {code} {out[-300:]}")
    log.gets("--allow-server", device, ALLOWED, "command_line")
    code, out = cli(DESKTOP, "--allow-server")
    say("INFO", "--allow-server once more", f"exit {code}")
    log.gets_nothing("--allow-server once more")


def test():
    console, key = start_server(APP)
    log = Log(console)
    try:
        companion(console, key, log)
        desktop(console, key, log)
        log.ends()
    finally:
        logs()


finish(test)
