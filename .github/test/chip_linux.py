#!/usr/bin/env python3
"""NeoDesk Headless on Linux and the computer's security chip. The chip is a
software TPM behind the kernel's own TPM device, /dev/tpmrm0, which the app
opens as it does a real one. Runs as root.

A copy of the computer is its disk with another chip. Here the disk stays and
the chips take turns: the app and its files are the same, the TPM is not.

Env: OLD the folder with the deb; those of fleet_lib.py.
"""
import os
import re
import time
from pathlib import Path

import chip_lib as chip
from fleet_lib import OUT, WORK, device_token, finish, run, start_server, wait_for

APP = "http://127.0.0.1:21121"
DEVICE = Path("/dev/tpmrm0")
PID = WORK / "chip.pid"


def service(action):
    code, out = run(["systemctl", action, "neodesk"])
    assert code == 0, f"{action}: {out}"


def plug_in(name):
    """Gives the computer this chip in place of the one it has, and starts the
    app again. A chip keeps its keys while it is out."""
    service("stop")
    if PID.exists():
        run(["pkill", "-F", PID])
        assert wait_for(lambda: not DEVICE.exists(), 20, 0.5), "the chip before is still there"
        PID.unlink(missing_ok=True)
    state = WORK / f"chip-{name}"
    state.mkdir(exist_ok=True)
    code, out = run(["swtpm", "chardev", "--vtpm-proxy", "--tpm2", "--tpmstate", f"dir={state}", "--flags", "startup-clear", "--daemon", "--pid", f"file={PID}"])
    there = wait_for(DEVICE.exists, 20, 0.5)
    chip.need(f"the computer has the {name} chip", code == 0 and there, out[-300:])
    service("start")


def test():
    code, out = run(["modprobe", "tpm_vtpm_proxy"])
    chip.need("the kernel takes a software TPM, and the computer has no chip yet", code == 0 and not DEVICE.exists(), out)
    console, key = start_server(APP)
    deb = next(Path(os.environ["OLD"]).rglob("neodesk-headless_*_amd64.deb"))
    code, out = run(["apt-get", "install", "-y", deb.resolve()], 300)
    active = lambda: run(["systemctl", "is-active", "neodesk"])[1]  # noqa: E731
    chip.need("the package is installed and its service runs", wait_for(lambda: active() == "active", 60) and code == 0, f"exit {code} {out[-300:] if code else ''}, service {active()}")
    token = device_token(console)
    code, out = run(["neodesk", "--enroll", "--server", "127.0.0.1", "--key", key, "--token", token, "--api", APP], 180)
    chip.need("the computer joins the server", code == 0, f"exit {code} {out.replace(token, '<token>')[-300:]}")
    device = wait_for(lambda: (re.findall(r"^\d{6,}$", run(["neodesk", "--get-id"])[1], re.M) or [""])[0], 60)
    org = chip.organization(console)
    chip.put_in(console, org, device)
    try:
        chip.without_chip(console, org, device)
        plug_in("first")
        first = chip.verified(console, org, device, time.monotonic())
        chip.check_now(console, device)
        plug_in("second")
        other = chip.chip_changed(console, device, first)
        plug_in("first")
        chip.two_computers(console, device, first, other)
        chip.choose(console, device, first)
    finally:
        (OUT / "service.log").write_text(run(["journalctl", "-u", "neodesk", "--no-pager"])[1].replace(token, "<token>"))


finish(test)
