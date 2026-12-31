#!/usr/bin/env python3
"""NeoDesk on Windows and the computer's security chip. The runner has no chip,
so it is the computer without one. The computers with a chip are Hyper-V guests
on it with a virtual TPM each: the original, and a copy that has the original's
disk but a TPM of its own.

Env: KIND exe or headless; OLD the folder with the packages; ISO an evaluation
ISO of Windows Server; those of fleet_lib.py.
"""
import base64
import os
import re
import secrets
import shutil
import subprocess
import zipfile
from pathlib import Path

import chip_lib as chip
from fleet_lib import OUT, WEB, WORK, device_token, finish, say, secret, start_server, wait_for

KIND = os.environ["KIND"]
SERVICE = "NeoDesk Headless" if KIND == "headless" else "NeoDesk Desktop"
# The runner's address on the switch it shares with its guests
HOST = "10.77.0.1"
APP = f"http://{HOST}:21121"
# The console answers the guests too: an invite is redeemed there
os.environ["HOST"] = "0.0.0.0"
FILES, DISK = WORK / "files", WORK / "original.vhdx"
# In the evaluation ISO: 1 is the server without a desktop, 2 the one with it
IMAGE = "1" if KIND == "headless" else "2"
PASSWORD = os.environ["CHIP_PASSWORD"] = secret("Chip-" + secrets.token_hex(12) + "-7a")


def powershell(script, timeout):
    """The exit code and the output. PowerShell reports its progress as errors,
    so those count only when it fails."""
    text = "$ProgressPreference='SilentlyContinue'; " + script
    done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-ExecutionPolicy", "Bypass", "-EncodedCommand", base64.b64encode(text.encode("utf-16-le")).decode()],
                          capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return done.returncode, (done.stdout + (done.stderr if done.returncode else b"")).decode("utf-8", "replace").strip()


class Computer:
    """The runner itself, or the guest of this name."""

    def __init__(self, guest="", files=r"C:\chip"):
        self.guest, self.files = guest, files

    def ps(self, script, timeout=120):
        if self.guest:
            # Straight to the guest, without its network
            inner = base64.b64encode(("$ProgressPreference='SilentlyContinue'; " + script).encode()).decode()
            script = ("$ErrorActionPreference='Stop'; $c = New-Object PSCredential('Administrator', (ConvertTo-SecureString $env:CHIP_PASSWORD -AsPlainText -Force)); "
                      f"Invoke-Command -VMName {self.guest} -Credential $c -ScriptBlock ([scriptblock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{inner}'))))")
        return powershell(script, timeout)

    def start(self, program, *args, seconds=300):
        """Runs a program and waits for it alone, not for the app it starts."""
        listed = ",".join("'\"" + str(a).replace("'", "''") + "\"'" for a in args)
        _, out = self.ps(rf"""$out = "$env:TEMP\chip-out.txt"; $err = "$env:TEMP\chip-err.txt"
$p = Start-Process -FilePath '{program}' -ArgumentList {listed} -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden -PassThru
$null = $p.Handle
if ($p.WaitForExit({seconds * 1000})) {{ "exit $($p.ExitCode)" }} else {{ 'exit none: still runs' }}
Get-Content $out, $err -ErrorAction SilentlyContinue""", seconds + 60)
        return out.startswith("exit 0"), out

    def cli(self, *args):
        return self.start(rf"C:\Program Files\{SERVICE}\neodesk.exe", *args, seconds=120)

    def service(self):
        return self.ps(f"[string](Get-Service -Name '{SERVICE}' -ErrorAction SilentlyContinue).Status")[1]

    def join(self, console, key):
        """Installs the app and joins the server. Returns the computer's ID."""
        name = "guest" if self.guest else "runner"
        if KIND == "headless":
            done, out = self.start("powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", rf"{self.files}\install.ps1")
        else:
            done, out = self.start(rf"{self.files}\setup.exe", "--silent-install")
        chip.need(f"{name}: the app is installed and its service runs", wait_for(lambda: self.service() == "Running", 90, 3), f"{out[-300:]}, service {self.service()}")
        if KIND == "headless":
            token = device_token(console)
            done, out = self.cli("--enroll", "--server", HOST, "--key", key, "--token", token, "--api", APP)
            out = out.replace(token, "<token>")
        else:
            invite = console("POST", "/api/onboard/invites", {"name": "Chip", "uses": 1})[1]
            # It has the address the console was opened at, which is this computer's own
            link = invite["link"].replace(WEB, WEB.replace("127.0.0.1", HOST))
            done, out = self.cli("--join", link, "--key", key, "--api", invite.get("api_server") or APP)
        chip.need(f"{name}: the computer joins the server", done, out[-300:])
        return wait_for(lambda: (re.findall(r"^\d{6,}\s*$", self.cli("--get-id")[1], re.M) or [""])[0].strip(), 60)

    def prove_anew(self):
        """Starts the app again. After a failed proof it would wait for five
        minutes (neo-stk/neodesk-client#656)."""
        code, out = self.ps(f"Restart-Service '{SERVICE}'")
        chip.need(f"{self.guest}: the app starts again", code == 0, out[-300:])

    def turn_on(self, address):
        """Starts the guest and gives it its address."""
        code, out = powershell(f"Start-VM {self.guest}", 120)
        up = wait_for(lambda: self.ps("'up'", 60)[1] == "up", 300, 3)
        reached = f"""if (-not (Get-NetIPAddress -IPAddress {address} -ErrorAction SilentlyContinue)) {{
  New-NetIPAddress -InterfaceIndex (Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object -First 1).ifIndex -IPAddress {address} -PrefixLength 24 | Out-Null
}}
try {{ (New-Object Net.Sockets.TcpClient).Connect('{HOST}', 21121); 'reached' }} catch {{ "$_ $((Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object {{ "$($_.IPAddress) $($_.AddressState)" }}) -join ', ')" }}"""
        network = ""

        def answers():
            nonlocal network
            network = self.ps(reached, 60)[1]
            return network == "reached"

        # Windows first looks whether anybody else has the address
        wait_for(answers, 60)
        tpm = self.ps("(Get-Tpm).TpmReady")[1]
        chip.need(f"{self.guest}: Windows runs, has a chip and reaches the server", code == 0 and up and network == "reached" and tpm == "True", f"{out[-300:]} up {up}, network {network[-300:]}, chip ready {tpm[-200:]}")

    def turn_off(self):
        code, out = powershell(f"Stop-VM {self.guest} -Force", 180)
        assert code == 0, out[-300:]


def make_guest(name, disk):
    """A computer with this disk and a chip that has never been used."""
    code, out = powershell(rf"""$ErrorActionPreference = 'Stop'
New-VM -Name {name} -Generation 2 -MemoryStartupBytes 4GB -VHDPath '{disk}' -SwitchName chip | Out-Null
Set-VM {name} -ProcessorCount 2 -StaticMemory -AutomaticCheckpointsEnabled $false -CheckpointType Disabled
Set-VMKeyProtector -VMName {name} -NewLocalKeyProtector
Enable-VMTPM -VMName {name}
(Get-VMSecurity {name}).TpmEnabled""", 180)
    chip.need(f"{name}: a computer with a virtual TPM is made", code == 0 and out.endswith("True"), out[-500:])
    return Computer(name)


def prepare():
    """The packages, and the switch the runner shares with its guests."""
    old = Path(os.environ["OLD"])
    if KIND == "headless":
        unpacked = WORK / "unpacked"
        zipfile.ZipFile(next(old.rglob("*headless*windows-x86_64.zip"))).extractall(unpacked)
        shutil.copytree(next(unpacked.rglob("install.ps1")).parent, FILES)
    else:
        FILES.mkdir()
        shutil.copy(next(p for p in old.rglob("neodesk-*.exe") if "aarch64" not in p.name), FILES / "setup.exe")
    code, out = powershell(f"""$ErrorActionPreference = 'Stop'
New-VMSwitch -Name chip -SwitchType Internal | Out-Null
New-NetIPAddress -InterfaceAlias 'vEthernet (chip)' -IPAddress {HOST} -PrefixLength 24 | Out-Null
New-NetFirewallRule -DisplayName chip -Direction Inbound -LocalAddress {HOST} -Action Allow | Out-Null
'ok'""", 120)
    chip.need("the runner has a network for its guests", code == 0 and out.endswith("ok"), out[-300:])


def test():
    say("INFO", "case", KIND)
    prepare()
    with open(OUT / "guest-disk.txt", "wb") as log:
        disk = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", Path(__file__).with_name("chip_guest.ps1"),
                                 "-Iso", os.environ["ISO"], "-Image", IMAGE, "-Disk", DISK, "-Files", FILES], stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    console, key = start_server(APP)
    org = chip.organization(console)
    # While the disk is written: the runner, a computer without a chip
    runner = Computer(files=FILES)
    device = runner.join(console, key)
    chip.put_in(console, org, device)
    chip.without_chip(console, org, device)

    chip.need("the guest's disk is written", disk.wait(480) == 0, (OUT / "guest-disk.txt").read_text("utf-8", "replace")[-600:])
    original = make_guest("original", DISK)
    original.turn_on("10.77.0.11")
    device = original.join(console, key)
    chip.put_in(console, org, device)
    if not wait_for(lambda: chip.record(console, device), 30):
        say("INFO", "no proof within 30 seconds of joining", "neo-stk/neodesk-client#656")
        original.prove_anew()
    first = chip.verified(console, org, device)
    chip.check_now(console, device)

    # From here on two disks grow out of the one the original has now
    original.turn_off()
    code, out = powershell(rf"""$ErrorActionPreference = 'Stop'
foreach ($name in 'original-on', 'copy') {{ New-VHD -Path "{WORK}\$name.vhdx" -ParentPath '{DISK}' -Differencing | Out-Null }}
Get-VMHardDiskDrive original | Set-VMHardDiskDrive -Path '{WORK}\original-on.vhdx'""", 120)
    chip.need("the original's disk is copied", code == 0, out[-300:])
    copy = make_guest("copy", WORK / "copy.vhdx")
    copy.turn_on("10.77.0.12")
    # Its app started before it had an address
    copy.prove_anew()
    other = chip.chip_changed(console, device, first)
    # Both run now
    original.turn_on("10.77.0.11")
    chip.two_computers(console, device, first, other)
    copy.turn_off()
    chip.choose(console, device, first)


finish(test)
