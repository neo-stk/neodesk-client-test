"""Whether the server of a Windows computer may use the service's full rights
(console_e2e.py, part win-rights). Four modes, each on a computer of its own:

person    installed by an administrator without a server; a person without
          administrator rights sets it: tasks are refused, a session works.
          Then the Allow button of the Server page, the prompt answered by a
          separate administrator, and the window that names the server.
update    the released Desktop with a server set, updated to the build under
          test: tasks go on without a question.
admin     installed by an administrator whose own settings name the server.
headless  NeoDesk Headless, whose terminals and files wait as well.

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import base64
import json
import os
import re
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

OPTION = "nd-allowed-server"
TITLE = "NeoDesk Desktop"
DONE = ("success", "ok", "failed", "timeout", "cancelled", "done", "completed", "permission_denied", "refused", "error", "unsupported", "skipped")


def setup_file(folder):
    return next(iter(sorted(Path(os.environ.get(folder, "")).glob("neodesk-*x86_64.exe"))), None)


def install(e, exe, what):
    code, out = e.run([str(exe), "--silent-install"], 420)
    folder = e.PF / TITLE
    ok = e.wait_for(lambda: e.service(TITLE) == "Running", 90, 3) and (folder / "neodesk.exe").exists()
    e.check(f"r: {what} installs with its service", bool(ok), f"{exe.name} exit {code} {out[-200:]}")
    e.wait_for(e.main_pipe_up, 60, 2)
    # Or it updates itself to the latest release
    e.cli(folder, "--option", "allow-auto-update", "N")
    return folder


def own_settings(e):
    """The runner's own settings of Desktop name the server."""
    config = Path(os.environ["APPDATA"]) / TITLE / "config"
    config.mkdir(parents=True, exist_ok=True)
    options = {"custom-rendezvous-server": "127.0.0.1", "relay-server": "127.0.0.1", "api-server": e.API, "key": e.server_key(), "allow-auto-update": "N"}
    (config / f"{TITLE}2.toml").write_text("[options]\n" + "".join(f"{k} = '{v}'\n" for k, v in options.items()), encoding="utf-8")
    return config


def allowed(e, folder):
    return e.cli(folder, "--option", OPTION)


def task(e, c, device_id, label, name, wanted):
    """A script task, run as the service. Returns how it ended."""
    status, answer = c.json("POST", "/api/panel/fleet/tasks", {
        "name": name, "type": "script", "script": "whoami", "targets": device_id,
        "schedule_type": "immediate", "timeout_seconds": 120, "retries": 0})
    made = answer.get("task") or answer
    task_id = made.get("id") or answer.get("task_id")
    if not e.check(f"r: {label}: the console takes a script task", bool(task_id), f"HTTP {status} {json.dumps(answer)[:300]}"):
        return
    def run():
        _, output = c.json("GET", f"/api/panel/fleet/tasks/{task_id}/output")
        return next((r for r in output.get("runs") or [] if r.get("device_id") == device_id), {})
    ended = e.wait_for(lambda: (lambda r: r if r.get("status") in DONE else None)(run()), 240, 3) or run()
    text = json.dumps(ended)
    if wanted == "runs":
        ok = ended.get("status") in ("success", "ok", "done", "completed") and "nt authority" in text.lower()
        e.check(f"r: {label}: the script runs as the service", ok, text[:400])
    else:
        ok = ended.get("status") not in ("success", "ok", "done", "completed", "pending", "queued", "running", None) and "nt authority" not in text.lower()
        e.check(f"r: {label}: the script is refused, and the console says so", ok, text[:400])


def accounts(e):
    """A person without administrator rights and a separate administrator."""
    os.environ["ND_PERSON_PW"] = "Nd-" + uuid.uuid4().hex[:16] + "!a1"
    os.environ["ND_ADMIN_PW"] = "Nd-" + uuid.uuid4().hex[:16] + "!b2"
    made = e.ps(
        "Set-Service seclogon -StartupType Manual; Start-Service seclogon; "
        f"New-LocalUser -Name {e.PORTABLE_PERSON} -Password (ConvertTo-SecureString $env:ND_PERSON_PW -AsPlainText -Force) -PasswordNeverExpires | Out-Null; "
        f"Add-LocalGroupMember -Group Users -Member {e.PORTABLE_PERSON}; "
        f"New-LocalUser -Name {e.PORTABLE_ADMIN} -Password (ConvertTo-SecureString $env:ND_ADMIN_PW -AsPlainText -Force) -PasswordNeverExpires | Out-Null; "
        f"Add-LocalGroupMember -Group Administrators -Member {e.PORTABLE_ADMIN}; "
        "(Get-LocalGroupMember Administrators).Name -replace '^.*\\\\'", 120).split()
    e.check("r: the person has no administrator rights", e.PORTABLE_ADMIN in made and e.PORTABLE_PERSON not in made, made)


def as_person(e, exe, *args, wait=True):
    """Runs the installed app as the person, and gives back what it said."""
    out = Path(r"C:\nd-rights") / f"said-{uuid.uuid4().hex}.txt"
    out.parent.mkdir(exist_ok=True)
    e.ps(f"& icacls.exe C:\\nd-rights /grant '{e.PORTABLE_PERSON}:(OI)(CI)M' | Out-Null", 60)
    if not wait:
        return e.person_ps(f"$p = Start-Process -Credential $cred -LoadUserProfile -FilePath '{exe}' -WorkingDirectory C:\\nd-rights -PassThru; $p.Id")
    words = " ".join(f'"{a}"' for a in args)
    try:
        e.person_ps("Start-Process -Credential $cred -LoadUserProfile -FilePath cmd.exe -WorkingDirectory C:\\nd-rights -WindowStyle Hidden -Wait "
                    f"-ArgumentList '/s','/c','\"\"{exe}\" {words} > \"{out}\" 2>&1\"'", 90)
    except subprocess.TimeoutExpired:
        # A window that waits for the person: the command isn't one for it
        for line in e.processes():
            if args and args[0] in line:
                e.kill_tree(line.split("/", 1)[0])
        return "(it didn't end)"
    return out.read_text(encoding="utf-8", errors="replace").strip() if out.exists() else ""


def session(e, folder, device_id, label):
    password = f"Nd-e2e-{uuid.uuid4().hex[:10]}"
    e.cli(folder, "--password", password)
    report = e.viewer_session(device_id, password, label)
    e.check(f"r: {label}: a session shows the computer's screen", bool(report.get("frame")), report.get("notes", [])[-3:])
    for line in e.processes():
        if "--cm" in line:
            e.kill_tree(line.split("/", 1)[0])


def question(e, answer=""):
    """The window that asks the administrator: its text, and with `answer`
    the button of that name pressed. A system window, not one of Flutter's."""
    click = '[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr window, uint message, IntPtr w, IntPtr l);'
    return e.ps(
        f"$user = Add-Type -PassThru -Namespace Nd -Name User -MemberDefinition '{click}'; "
        "Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes; $a = [System.Windows.Automation.AutomationElement]; "
        "$class = New-Object System.Windows.Automation.PropertyCondition($a::ClassNameProperty, '#32770'); "
        "$all = [System.Windows.Automation.Condition]::TrueCondition; "
        "foreach ($w in $a::RootElement.FindAll('Children', $class)) { "
        f"if ($w.Current.Name -ne '{TITLE}') {{ continue }}; "
        "foreach ($e in $w.FindAll('Descendants', $all)) { "
        f"if ('{answer}' -and $e.Current.Name -eq '{answer}') {{ "
        "[void]$user::PostMessage([IntPtr]$e.Current.NativeWindowHandle, 0xF5, [IntPtr]::Zero, [IntPtr]::Zero); 'pressed'; break } "
        f"elseif (-not '{answer}') {{ $e.Current.Name -replace '\\s+', ' ' }} }} }}", 60)


def strategy(e, c, device_id):
    """Switches the clipboard off for the computer: a setting that a person
    needs an administrator for."""
    status, answer = c.json("POST", "/api/panel/strategies", {"name": "E2E rights", "permissions": {"enable-clipboard": False}})
    guid = (((answer.get("data") or {}).get("strategy")) or {}).get("guid") or ""
    status, given = c.json("POST", f"/api/panel/strategies/{guid}/assign", {"peers": [device_id]})
    e.check("r: the console switches the clipboard off for the computer", bool(guid) and status == 200, f"HTTP {status} {json.dumps(answer)[:200]} {json.dumps(given)[:200]}")


def allow_with_button(e, folder):
    e.info("r: the person opens the app", as_person(e, folder / "neodesk.exe", wait=False))
    e.wait_for(lambda: any(t.endswith(":" + TITLE) for t in e.windows()), 90, 3)
    time.sleep(12)
    e.shot("rights-home")
    e.ui_dump(TITLE, "ui-rights-home.txt")
    e.info("r: maximize", " ".join(e.ui("click", TITLE, "Maximize")[1].split()))
    e.info("r: Settings", " ".join(e.ui("click", TITLE, "Settings")[1].split()))
    time.sleep(4)
    e.info("r: Server", " ".join(e.ui("click", TITLE, "Server")[1].split()))
    time.sleep(4)
    e.shot("rights-server-page")
    texts = e.ui_dump(TITLE, "ui-rights-server.txt")
    e.check("r: the Server page says that an administrator has to allow the server",
            any("An administrator has to allow it" in t for t in texts) and "Allow" in texts, texts[:30])
    e.info("r: Allow", " ".join(e.ui("click", TITLE, "Allow")[1].split()))
    here = "(Get-Process -Id $PID).SessionId"
    asked = e.wait_for(lambda: e.ps(f"(Get-Process consent -ErrorAction SilentlyContinue | Where-Object SessionId -eq {here}).Id"), 30, 1)
    if not e.check("r: Allow asks for an administrator", bool(asked and asked.isdigit()), asked):
        return
    time.sleep(4)
    code, out = e.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                       str(e.HERE / "windows-uac-approve.ps1"), "-User", e.PORTABLE_ADMIN], 180)
    e.check("r: the separate administrator approves the prompt", code == 0, out.replace(os.environ["ND_ADMIN_PW"], "<password>").strip()[-400:])
    said = e.wait_for(lambda: (lambda t: t if "manage this computer" in t else None)(question(e)), 40, 2) or ""
    e.shot("rights-question")
    e.check("r: the window names the server and its key", "127.0.0.1" in said and e.server_key() in said, said)
    e.check("r: it says that the server didn't prove its key, and shows plain http",
            "didn't prove that this is its key" in said and "http://127.0.0.1" in said, said)
    e.check("r: nothing is allowed while it asks", allowed(e, folder) == "none", allowed(e, folder))
    e.info("r: Yes", question(e, "Yes"))


def person(e, c):
    accounts(e)
    folder = install(e, setup_file("RUN_DESKTOP"), "the build under test, without a server,")
    exe = folder / "neodesk.exe"
    e.check("r: no server is allowed after the install", allowed(e, folder) == "none", allowed(e, folder))
    invite = e.make_invite(c, "E2E rights")
    e.code_limit_pause()
    e.info("r: the person joins the server", as_person(e, exe, "--join", invite["link"])[-300:])
    e.check("r: the computer has the server the person set", e.wait_for(lambda: e.cli(folder, "--option", "key") == e.server_key(), 60, 3), e.cli(folder, "--option", "custom-rendezvous-server"))
    e.check("r: that server isn't allowed", allowed(e, folder) == "none", allowed(e, folder))
    device_id = e.cli(folder, "--get-id")
    e.check("r: the computer is online", e.online(device_id), device_id)
    time.sleep(20)
    strategy(e, c, device_id)
    task(e, c, device_id, "not allowed", "rights before", "refused")
    session(e, folder, device_id, "rights-session")
    e.check("r: a server that isn't allowed leaves the clipboard as it is", e.cli(folder, "--option", "enable-clipboard") != "N", e.cli(folder, "--option", "enable-clipboard"))
    e.cli(folder, "--option", "enable-audio", "N")
    e.check("r: another setting of an administrator doesn't allow the server", allowed(e, folder) == "none" and e.cli(folder, "--option", "enable-audio") == "N", allowed(e, folder))
    said = as_person(e, exe, "--allow-server")
    e.check("r: --allow-server of the person is refused", allowed(e, folder) == "none", said[-200:])
    e.check("r: the person can't set the permission as an option", (as_person(e, exe, "--option", OPTION, e.server_key()), allowed(e, folder))[1] == "none")
    allow_with_button(e, folder)
    e.check("r: after Yes the server is allowed", bool(e.wait_for(lambda: allowed(e, folder) == e.server_key(), 30, 2)), allowed(e, folder))
    time.sleep(4)
    e.shot("rights-server-allowed")
    texts = e.ui_dump(TITLE, "ui-rights-server-allowed.txt")
    e.check("r: the Server page offers it no more", not any("An administrator has to allow it" in t for t in texts), texts[:30])
    task(e, c, device_id, "allowed", "rights after", "runs")
    e.check("r: the allowed server switches the clipboard off", bool(e.wait_for(lambda: e.cli(folder, "--option", "enable-clipboard") == "N", 60, 3)), e.cli(folder, "--option", "enable-clipboard"))
    # Another key is another server
    e.cli(folder, "--option", OPTION, "none")
    e.check("r: an administrator's --option can't write the permission either", allowed(e, folder) == e.server_key(), allowed(e, folder))
    other = base64.b64encode(os.urandom(32)).decode()
    e.cli(folder, "--option", "key", other)
    e.check("r: an administrator who sets another key allows that one", allowed(e, folder) == other, allowed(e, folder))


def update(e, c):
    folder = install(e, setup_file("RIGHTS_OLD"), "the released Desktop")
    invite = e.make_invite(c, "E2E rights update")
    e.code_limit_pause()
    code, out = e.run([str(folder / "neodesk.exe"), "--join", invite["link"]], 180)
    e.info("r: --join on the release", f"exit {code} {out.strip()[-200:]}")
    device_id = e.cli(folder, "--get-id")
    e.check("r: the release is online", e.online(device_id), device_id)
    time.sleep(20)
    task(e, c, device_id, "the release", "rights release", "runs")
    install(e, setup_file("RUN_DESKTOP"), "the build under test over it")
    e.check("r: the server from before the update is allowed", bool(e.wait_for(lambda: allowed(e, folder) == e.server_key(), 60, 3)), allowed(e, folder))
    e.check("r: the updated computer is online", e.online(device_id), device_id)
    time.sleep(20)
    task(e, c, device_id, "after the update", "rights updated", "runs")


def admin(e, c):
    # The administrator used the program before they installed it: their own
    # settings name the server
    config = own_settings(e)
    # Its first start makes the rest of the profile an install takes over
    first = subprocess.Popen([str(setup_file("RUN_DESKTOP"))])
    made = e.wait_for(lambda: (config / f"{TITLE}.toml").exists(), 60, 2)
    e.info("r: the program's first start makes the profile", f"{bool(made)} {sorted(f.name for f in config.iterdir())}")
    time.sleep(5)
    e.kill_tree(first.pid)
    for line in e.processes():
        e.kill_tree(line.split("/", 1)[0])
    folder = install(e, setup_file("RUN_DESKTOP"), "the build under test, by an administrator with a server,")
    e.check("r: the install took the administrator's server", bool(e.wait_for(lambda: e.cli(folder, "--option", "key") == e.server_key(), 60, 3)), e.cli(folder, "--option", "custom-rendezvous-server"))
    e.check("r: it is allowed without a question", allowed(e, folder) == e.server_key(), allowed(e, folder))
    device_id = e.cli(folder, "--get-id")
    e.wait_for(lambda: device_id in json.dumps(c.json("GET", "/api/enrollment/pending")[1]), 90, 3)
    status, answer = c.json("POST", f"/api/enrollment/approve/{device_id}", {})
    e.info("r: the console approves the computer", f"HTTP {status} {json.dumps(answer)[:200]}")
    e.check("r: the computer is online", e.online(device_id), device_id)
    time.sleep(20)
    task(e, c, device_id, "installed by an administrator", "rights admin", "runs")


def shells(e, folder):
    """The shells the service opened for terminals."""
    return e.ps("$ours = (Get-CimInstance Win32_Process -Filter \"Name='neodesk.exe'\" | "
                f"Where-Object ExecutablePath -like '{folder}*').ProcessId; "
                "Get-CimInstance Win32_Process | Where-Object { $ours -contains $_.ParentProcessId -and $_.Name -match '^(cmd|powershell|pwsh)' } | "
                "ForEach-Object { \"$($_.ProcessId) $($_.Name) $((Invoke-CimMethod -InputObject $_ -MethodName GetOwner).User)\" }").splitlines()


def terminal(e, device_id, password, label, opens):
    """A terminal from the released Desktop, started as downloaded."""
    before = shells(e, e.HEADLESS_WIN)
    caller = subprocess.Popen([str(setup_file("RIGHTS_OLD")), "--terminal", device_id, "--password", password])
    new = lambda: [line for line in shells(e, e.HEADLESS_WIN) if line not in before]  # noqa: E731
    opened = e.wait_for(new, 90 if opens else 45, 3) or []
    titles = sorted({t.split(":", 1)[1] for t in e.windows() if ":" in t})
    texts = [text for title in titles for text in e.ui_dump(title, f"ui-{label}-{re.sub('[^A-Za-z0-9]', '_', title)}.txt")]
    e.shot(label)
    if opens:
        e.check(f"r: {label}: the terminal opens a shell", bool(opened), f"{opened} {texts[:20]}")
    else:
        e.check(f"r: {label}: the terminal opens no shell", not opened, opened)
        # Accessibility names the dialog and not its text, which the picture has
        e.check(f"r: {label}: the caller is told that the sign-in failed", "Sign-in error" in texts, texts[:30])
    e.kill_tree(caller.pid)
    for line in e.processes():
        if "Headless" not in line:
            e.kill_tree(line.split("/", 1)[0])
    time.sleep(5)


def install_headless(e):
    """NeoDesk Headless from its zip with install.ps1. Its folder."""
    work = e.WORK / "headless-win"
    archive = next(iter(sorted(Path(os.environ["RUN_HEADLESS"]).glob("*.zip"))), None)
    if not e.check("r: the Headless build's zip is there", bool(archive), os.environ["RUN_HEADLESS"]):
        return
    zipfile.ZipFile(archive).extractall(work)
    script = next(iter(sorted(work.rglob("install.ps1"))), None)
    code, out = e.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], 300)
    e.check("r: NeoDesk Headless is installed with its service", e.service("NeoDesk Headless") == "Running", f"exit {code} {out.strip()[-200:]}")
    return e.HEADLESS_WIN


def disallow(e, folder):
    """As if a person had set the server: the service's own settings say so."""
    for file in Path(r"C:\ProgramData\NeoDesk Headless\config").glob("*2.toml"):
        e.ps("Stop-Service -Name 'NeoDesk Headless' -Force", 90)
        time.sleep(3)
        text = file.read_text(encoding="utf-8")
        file.write_text(re.sub(rf"(?m)^{OPTION} = .*$", f"{OPTION} = 'none'", text), encoding="utf-8")
        e.ps("Start-Service -Name 'NeoDesk Headless'", 90)


def headless(e, c):
    folder = install_headless(e)
    if not folder:
        return
    e.check("r: no server is allowed after the install", bool(e.wait_for(lambda: allowed(e, folder) == "none", 60, 3)), allowed(e, folder))
    # With an invite: --enroll writes the install-time file, whose server is
    # fixed and always allowed
    invite = e.make_invite(c, "E2E rights headless")
    e.code_limit_pause()
    code, out = e.run([str(folder / "neodesk.exe"), "--join", invite["link"], "--shell-user", os.environ["USERNAME"]], 180)
    e.info("r: --join as an administrator", f"exit {code} {out.strip()[-300:]}")
    device_id = e.cli(folder, "--get-id")
    e.check("r: Headless is online", e.online(device_id), device_id)
    time.sleep(20)
    e.check("r: a server set with administrator rights is allowed", allowed(e, folder) == e.server_key(), allowed(e, folder))
    task(e, c, device_id, "allowed", "rights headless", "runs")
    own_settings(e)
    password = f"Nd-e2e-{uuid.uuid4().hex[:10]}"
    e.cli(folder, "--password", password)
    terminal(e, device_id, password, "rights-terminal-allowed", True)
    disallow(e, folder)
    e.check("r: the server isn't allowed any more", bool(e.wait_for(lambda: allowed(e, folder) == "none", 60, 3)), allowed(e, folder))
    e.check("r: Headless is online again", e.online(device_id), device_id)
    time.sleep(20)
    task(e, c, device_id, "not allowed", "rights headless refused", "refused")
    terminal(e, device_id, password, "rights-terminal-refused", False)
    accounts(e)
    said = as_person(e, folder / "neodesk.exe", "--allow-server")
    e.check("r: --allow-server of a person without rights is refused", allowed(e, folder) == "none", said[-200:])
    code, out = e.run([str(folder / "neodesk.exe"), "--allow-server"], 60)
    e.check("r: --allow-server names the server and its key", code == 0 and "127.0.0.1" in out and e.server_key() in out, f"exit {code} {out.strip()[-300:]}")
    e.check("r: the server is allowed", allowed(e, folder) == e.server_key(), allowed(e, folder))
    task(e, c, device_id, "allowed again", "rights headless again", "runs")
    terminal(e, device_id, password, "rights-terminal-again", True)


def main_part(e, c):
    modes = {"person": person, "update": update, "admin": admin, "headless": headless}
    with e.section(f"r: who may use the service's full rights, {e.MODE}"):
        try:
            modes[e.MODE](e, c)
        finally:
            for line in e.processes():
                if "/s0 " not in line:
                    e.kill_tree(line.split("/", 1)[0])
            os.environ.pop("ND_PERSON_PW", None)
            os.environ.pop("ND_ADMIN_PW", None)
            e.ps(f"Remove-LocalUser -Name {e.PORTABLE_PERSON}, {e.PORTABLE_ADMIN} -ErrorAction SilentlyContinue", 60)
