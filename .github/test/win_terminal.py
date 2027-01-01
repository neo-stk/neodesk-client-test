"""A terminal to NeoDesk Headless on Windows from the console in a browser
(console_e2e.py, part win-terminal; neo-stk/neodesk#1513). Three modes, each on a
computer of its own:

build     the Headless of desktop_run. A terminal opens and answers a typed
          command with an administrator and with a standard user as the shell
          account, while somebody is signed in at the computer and while nobody
          is.
refused   the same Headless while nobody is signed in. No terminal opens for an
          account without the permission, for one that is no allowed operator,
          and while the server isn't allowed to manage the computer.
released  the Headless of old_desktop, desktop-v1.7.2: no terminal opens for a
          standard user, which shows that the checks above can fail.

The job itself runs in the session of the person who is signed in, so it can't
sign them out. It leaves the screen instead (tsdiscon), and the computer shows
its sign-in screen; the runner's automatic sign-in is off from then on. The two shell accounts never sign in.

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

import win_rights as rights
from browser_terminal import Terminal

LOGS = r"C:\ProgramData\NeoDesk Headless\log"
OPERATOR = "ndoperator"


def words(text):
    """What a page or a log says, without the names of pipes."""
    return " ".join(re.sub(r"\\\\\.\\pipe\\\S+", "<pipe>", text).split())


def said_by_device(e):
    lines = e.ps(f"Get-ChildItem '{LOGS}' -Recurse -File -Filter *.log | Sort-Object LastWriteTime | "
                 "ForEach-Object { Get-Content $_.FullName -Tail 200 -Encoding UTF8 }").splitlines()
    return [words(line)[-260:] for line in lines if re.search(r"NeoDesk Headless:|vouch|exit code|Failed to handle", line)][-6:]


def join(e, c, folder):
    e.set_server_by_cli(lambda name, value: e.cli(folder, "--option", name, value))
    device_id = e.wait_for(lambda: (lambda i: i if re.fullmatch(r"\d{6,}", i) else None)(e.cli(folder, "--get-id")), 90, 3)
    if not e.check("t: Headless has an ID", bool(device_id), device_id):
        return None
    e.approve_if_waiting(c, "t", device_id)
    if not e.check("t: Headless is online", e.online(device_id), device_id):
        return None
    e.check("t: the server may manage the computer", rights.allowed(e, folder) == e.server_key(), rights.allowed(e, folder))
    known = e.wait_for(lambda: c.json("GET", f"/api/devices/{device_id}/shell")[1].get("headless"), 240, 5)
    return device_id if e.check("t: the console knows it as a computer with a shell", bool(known), c.json("GET", f"/api/devices/{device_id}/shell")[1]) else None


def shell_account(e, c, device_id, account):
    status, answer = c.json("PUT", f"/api/devices/{device_id}/shell-user", {"shell_user": account})
    e.check(f"t: the console sets the shell account {account}", status == 200 and answer.get("shell_user") == account, f"HTTP {status} {json.dumps(answer)[:200]}")


def programs(e):
    """The shells below NeoDesk: number, account and command line. A terminal's
    shell waits for input; what the service runs for its own checks is a
    PowerShell that takes no input (-NonInteractive), whoever it runs as."""
    lines = e.ps(f"$ours = (Get-CimInstance Win32_Process -Filter \"Name='neodesk.exe'\" | Where-Object ExecutablePath -like '{e.HEADLESS_WIN}*').ProcessId; "
                 "Get-CimInstance Win32_Process | Where-Object { $ours -contains $_.ParentProcessId -and $_.Name -match '^(cmd|powershell|pwsh)' } | ForEach-Object { "
                 "\"$($_.ProcessId)|$((Invoke-CimMethod -InputObject $_ -MethodName GetOwner).User)|$($_.CommandLine -replace '\\s+', ' ')\" }").splitlines()
    found = [line.split("|", 2) for line in lines if line.count("|") >= 2]
    shells = [f"{number} {account} {line}" for number, account, line in found if "-noninteractive" not in line.lower()]
    return shells, [f"{number} {account} {line[:200]}" for number, account, line in found if "-noninteractive" in line.lower()]


def attempt(e, device_id, label, account, **who):
    """Opens a terminal, types whoami and reads the answer in the browser.
    (the answer, the shells it started, the page at the end)"""
    before, _ = programs(e)
    name = f"{os.environ['COMPUTERNAME']}\\{account}".lower()
    terminal = Terminal(e, device_id, label, seconds=240, **who)
    e.wait_for(lambda: (lambda s: s.get("open") or s.get("over") or s.get("ended"))(terminal.state()), 60, 1)
    time.sleep(5)
    # Only typed where the page has a terminal
    terminal.type("whoami")
    # A first shell of an account waits until Windows made its profile
    answer = e.wait_for(lambda: name in terminal.state().get("screen", "").lower(), 60, 1)
    shells, others = programs(e)
    started = [line for line in shells if line not in before]
    if others:
        e.info(f"t: {label}: programs of the service itself", others)
    state = terminal.close()
    time.sleep(4)
    return bool(answer), started, state


def opens(e, c, device_id, account, when, **who):
    shell_account(e, c, device_id, account)
    kind = "an administrator" if account == e.PORTABLE_ADMIN else "a standard user"
    answer, started, state = attempt(e, device_id, f"open-{account}-{when.replace(' ', '-')}", account, **who)
    ok = e.check(f"t: {when}, shell account {kind}: a terminal opens and whoami answers with the account", answer, words(state.get("screen") or state.get("text", ""))[-300:])
    e.check(f"t: {when}, shell account {kind}: the shell is the account's", bool(started) and all(line.split()[1] == account for line in started), started)
    if not ok:
        e.info("t: what the device wrote", said_by_device(e))
    return ok


def refused(e, device_id, label, account, what, reason, **who):
    answer, started, state = attempt(e, device_id, label, account, **who)
    page = words(state.get("text", ""))
    e.check(f"t: {what}: no terminal opens", state.get("signed_in") and not answer and not started, started)
    e.check(f"t: {what}: the page says why", bool(re.search(reason, page)), page[-400:])
    return state


def nobody_signed_in(e):
    """This job's session leaves the screen, which then belongs to nobody."""
    e.info("t: before", e.rdp("sessions"))
    e.ps("$logon = 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon'; Set-ItemProperty $logon -Name AutoAdminLogon -Value '0'; "
         "Remove-ItemProperty $logon -Name ForceAutoLogon -ErrorAction SilentlyContinue; tsdiscon (Get-Process -Id $PID).SessionId")

    def console():
        line = next((l for l in e.rdp("sessions").splitlines() if re.match(r"[ >]console\s", l)), "")
        # Without a person the line has the session's number after its name
        found = re.match(r"[ >]console\s+(\d+)\s", line)
        return found and found.group(1)
    session = e.wait_for(console, 60, 2)
    ok = e.check("t: nobody is signed in at the computer, it shows the sign-in screen",
                 bool(session) and e.ps(f"@(Get-Process LogonUI | Where-Object SessionId -eq {session}).Count") == "1", e.rdp("sessions"))
    e.check("t: Headless follows", bool(session) and bool(e.wait_for(lambda: int(session) in e.session_of(e.processes(), "--server"), 90, 3)))
    time.sleep(30)
    return ok


def operator(e, c):
    """An account that may connect to computers and open no shell."""
    password = "Nd-" + uuid.uuid4().hex[:16] + "!c3"
    file = e.WORK / "operator-password"
    file.write_text(password, encoding="utf-8")
    status, answer = c.json("POST", "/api/users", {"username": OPERATOR, "password": password, "role": "operator"})
    e.check("t: an account that may open no shell", status == 200 and answer.get("success") is True, f"HTTP {status} {answer.get('error', '')}")
    return file


def refusals(e, c, folder, device_id):
    account = e.PORTABLE_PERSON
    shell_account(e, c, device_id, account)
    file = operator(e, c)
    refused(e, device_id, "refused-permission", account, "nobody signed in, an account without the terminal permission",
            r"can.t open a shell on this device", user=OPERATOR, password_file=file)
    # The page stops that account by itself. Without the page's own check the
    # server ends the request and says so (before server 4.3.8 the page only saw
    # that nothing came back).
    # The server's line for it doesn't name the permission, so the account
    # gets just that one afterwards, and its terminal opens
    since = e.server_log_size()
    refused(e, device_id, "refused-permission-asked", account, "nobody signed in, the same account asking past the page",
            r"can.t connect to|rendezvous timeout", user=OPERATOR, password_file=file, ask_anyway=True)
    e.check("t: the server ended that request", e.server_log_has("cause=scope-mismatch", since))
    status, answer = c.json("POST", "/api/panel/role-permissions", {"role": "operator", "permission": "device.shell", "granted": True})
    e.check("t: the account's role gets the terminal permission", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")
    opens(e, c, device_id, account, "nobody signed in and the same request with the permission", user=OPERATOR, password_file=file, ask_anyway=True)

    org = e.device_org("t", device_id)
    status, answer = e.api_json("PUT", f"/api/org/{org}/policy/security", {"allowed_operators": ["somebody-else"]})
    e.check("t: the organization names another account as its operator", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")
    refused(e, device_id, "refused-operator", account, "nobody signed in, an account that is no allowed operator", r"not an allowed operator")
    status, answer = e.api_json("PUT", f"/api/org/{org}/policy/security", {"allowed_operators": []})
    e.check("t: the organization takes that back", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")
    opens(e, c, device_id, account, "nobody signed in and every operator allowed again")

    rights.disallow(e, folder)
    e.check("t: the server isn't allowed any more", bool(e.wait_for(lambda: rights.allowed(e, folder) == "none", 60, 3)), rights.allowed(e, folder))
    time.sleep(30)
    refused(e, device_id, "refused-server", account, "nobody signed in, a server that isn't allowed to manage the computer", r"not allowed to manage it yet")
    code, _ = e.run([str(folder / "neodesk.exe"), "--allow-server"], 60)
    e.check("t: an administrator allows the server", code == 0 and rights.allowed(e, folder) == e.server_key(), f"exit {code}")
    opens(e, c, device_id, account, "nobody signed in and the server allowed again")


def released(e, c, device_id, when):
    """What the release does. The administrator is for the record."""
    for account in (e.PORTABLE_ADMIN, e.PORTABLE_PERSON):
        shell_account(e, c, device_id, account)
        answer, started, state = attempt(e, device_id, f"released-{account}-{when.replace(' ', '-')}", account)
        page = words(state.get("text", ""))[-400:]
        if account == e.PORTABLE_ADMIN:
            e.info(f"t: {when}, shell account an administrator: the release opens a terminal", f"{answer} {page}")
        else:
            e.check(f"t: {when}, shell account a standard user: the release opens no terminal", state.get("signed_in") and not answer and not started, page)
            # And not for another reason, such as a computer that is offline
            why = "No active console user" if when == "nobody signed in" else "Timeout waiting for pipe connection"
            e.check(f"t: {when}, shell account a standard user: the release fails the way it is known to", why in state.get("text", ""), page)


def main_part(e, c):
    release = e.MODE == "released"
    with e.section(f"t: a terminal to NeoDesk Headless on Windows, {e.MODE}"):
        try:
            e.info("t: Windows", e.ps("(Get-CimInstance Win32_OperatingSystem).Caption"))
            folder = rights.install_headless(e)
            if not folder:
                return
            # A test build says the version of its release, only its zip tells
            archive = next(Path(os.environ["RUN_HEADLESS"]).glob("*.zip")).name
            e.check("t: the package is the one to test", (archive == "neodesk-headless-1.7.2-windows-x86_64.zip") == release, archive)
            program = lambda: hashlib.sha256((folder / "neodesk.exe").read_bytes()).hexdigest()  # noqa: E731
            unpacked = next((e.WORK / "headless-win").rglob("neodesk.exe"))
            installed = hashlib.sha256(unpacked.read_bytes()).hexdigest()
            e.check("t: the installed program is the package's", program() == installed, f"{e.cli(folder, '--version')} {installed[:16]}")
            rights.accounts(e)
            device_id = join(e, c, folder)
            if not device_id:
                return
            for when in ("nobody signed in",) if e.MODE == "refused" else ("somebody signed in", "nobody signed in"):
                if when == "nobody signed in" and not nobody_signed_in(e):
                    return
                if e.MODE == "refused":
                    refusals(e, c, folder, device_id)
                elif release:
                    released(e, c, device_id, when)
                else:
                    for account in (e.PORTABLE_ADMIN, e.PORTABLE_PERSON):
                        opens(e, c, device_id, account, when)
            e.check("t: the program is still the installed one", program() == installed)
        finally:
            os.environ.pop("ND_PERSON_PW", None)
            os.environ.pop("ND_ADMIN_PW", None)
            e.ps(f"Remove-LocalUser -Name {e.PORTABLE_PERSON}, {e.PORTABLE_ADMIN} -ErrorAction SilentlyContinue", 60)


def publish(e):
    """Only the results and the pictures of the terminals that opened."""
    for file in e.OUT.iterdir():
        if file.is_file() and file.name != "results.txt" and not re.fullmatch(r"open-.*-typed-1\.png", file.name):
            file.unlink(missing_ok=True)
