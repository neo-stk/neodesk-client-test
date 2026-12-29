"""A setup file with an invite makes the computer the server's managed
Companion, and what the server may do without the person waits for an
administrator (neodesk-client#570, jobs=companion-invite). The person has no
administrator rights; a separate administrator approves Windows' prompts on
the secure desktop. The console is on https with a certificate the computer
trusts.

Env: SERVER, SETUP (the Companion's setup of the build), OUT, WORK."""
import ctypes, json, os, shutil, subprocess, sys, time, uuid
from pathlib import Path

import mesh_agent as m
import win_idle

HERE = Path(__file__).resolve().parent
NAME, PERSON, ADMIN = "desk.e2e.test", "ndperson", "ndadmin"
APP = Path(os.environ["ProgramFiles"]) / "NeoDesk Companion"
FILES = Path(r"C:\nd-invite")
SECRETS = {"ND_PERSON_PW": "Nd-" + uuid.uuid4().hex[:16] + "!a1", "ND_ADMIN_PW": "Nd-" + uuid.uuid4().hex[:16] + "!b2"}
ps, check, wait_for = win_idle.ps, m.check, m.wait_for


def info(name, detail=""): m.record("INFO", name, detail)


def shot(name):
    ps("Add-Type -AssemblyName System.Windows.Forms, System.Drawing; $b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
       "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; $g = [System.Drawing.Graphics]::FromImage($bmp); "
       f"$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); $bmp.Save('{m.OUT / (name + '.png')}')")


def windows():
    return ps("Get-Process | Where-Object { $_.MainWindowTitle -and $_.ProcessName -like 'neodesk*' } | ForEach-Object { \"$($_.ProcessName):$($_.MainWindowTitle)\" }").splitlines()


def processes():
    return ps("Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'neodesk*' -and $_.Name -notlike 'neodesk-server*' } | ForEach-Object { \"$($_.ProcessId)/s$($_.SessionId) $($_.CommandLine)\" }").splitlines()


def ui(action, title, name=""):
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "ui.ps1"), "-Action", action, "-Title", title] + (["-Name", name] if name else []), capture_output=True, timeout=90)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


def texts(title):
    found = []
    for line in ui("dump", title)[1].splitlines()[1:]:
        part = line.split("\t")
        if len(part) >= 2 and part[1].strip() and part[1].strip() not in found: found.append(part[1].strip())
    return found


def shows(title, *words):
    return wait_for(lambda: next((t for t in [texts(title)] if all(any(w.lower() in x.lower() for x in t) for w in words)), None), 60, 2)


def cli(*args):
    done = subprocess.run([str(APP / "neodesk.exe"), *args], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    lines = [x.strip() for x in done.stdout.splitlines() if x.strip()]
    return lines[-1] if lines else ""


def as_person(script):
    out = m.WORK / f"person-{uuid.uuid4().hex}.txt"
    with out.open("wb") as log:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference = 'Stop'; $pw = ConvertTo-SecureString $env:ND_PERSON_PW -AsPlainText -Force; "
                        f"$cred = New-Object System.Management.Automation.PSCredential(\"$env:COMPUTERNAME\\{PERSON}\", $pw); " + script], stdout=log, stderr=subprocess.STDOUT, timeout=120)
    return out.read_text(encoding="utf-8", errors="replace").strip()


def box(answer=""):
    """The texts of the app's message box, a plain one of Windows; presses a button of it"""
    out = ps("Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes; $a = [System.Windows.Automation.AutomationElement]; $s = [System.Windows.Automation.TreeScope]; "
             "$c = New-Object System.Windows.Automation.PropertyCondition($a::ClassNameProperty, '#32770'); "
             "foreach ($w in $a::RootElement.FindAll($s::Descendants, $c)) { if ($w.Current.Name -notlike '*NeoDesk*') { continue }; "
             "foreach ($e in $w.FindAll($s::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) { ($e.Current.Name -replace '\\s+', ' '); "
             f"if ('{answer}' -and $e.Current.Name.Replace('&', '') -eq '{answer}') {{ $r = $e.Current.BoundingRectangle; \"at $([int]($r.X + $r.Width / 2)) $([int]($r.Y + $r.Height / 2))\"; exit }} }} }}")
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    if not answer: return lines
    # With the mouse, as a person does; it counts once the box is gone
    if not lines or not lines[-1].startswith("at "): return check(f"{answer} is in the question", False, lines)
    x, y = map(int, lines[-1].split()[1:]); user = ctypes.windll.user32
    user.SetCursorPos(x, y); time.sleep(0.4); user.mouse_event(2, 0, 0, 0, 0); time.sleep(0.1); user.mouse_event(4, 0, 0, 0, 0)
    return check(f"{answer} in the question closes it", wait_for(lambda: not box() and not any("--allow-server" in p for p in processes()), 30), box())


def approve(what):
    up = wait_for(lambda: ps("(Get-Process consent -ErrorAction SilentlyContinue).Id"), 40)
    if not check(f"{what}: Windows asks for an administrator", up): return False
    time.sleep(4)
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "windows-uac-approve.ps1"), "-User", ADMIN], capture_output=True, text=True, timeout=180)
    out = done.stdout + done.stderr
    for secret in SECRETS.values(): out = out.replace(secret, "<password>")
    return check(f"{what}: the administrator approves", done.returncode == 0, out.strip()[-500:])


def task(console, device, marker):
    """A fleet task that writes who it runs as; the run, once it ended"""
    status, text = console.call("POST", "/api/panel/fleet/tasks", {"name": f"E2E {marker.stem}", "type": "script", "script": f"whoami | Out-File -Encoding ascii '{marker}'", "targets": device,
                                                                   "schedule_type": "immediate", "timeout_seconds": 120, "retries": 0})
    answer = json.loads(text or b"{}"); made = answer.get("task") or answer
    if status not in (200, 201): info("the server refuses a task", f"HTTP {status} {text[:300]}")
    return status, made.get("id") or made.get("task_id"), answer


def runs(console, number): return (console.json("GET", f"/api/panel/fleet/tasks/{number}/output")[1] or {}).get("runs") if number else None


def main():
    m.OUT.mkdir(parents=True, exist_ok=True); m.WORK.mkdir(parents=True, exist_ok=True); FILES.mkdir(exist_ok=True)
    m.certificate = win_idle.certificate; os.environ.update(SECRETS, PUBLIC_SERVER_ID=NAME, RUSTDESK_API_TLS="auto", PANEL_PUBLIC_HOST=NAME)
    if not m.start_server(): return
    console = m.Console(); check("the admin signs in", console.sign_in())
    made = ps(f"Set-Service seclogon -StartupType Manual; Start-Service seclogon; foreach ($a in @('{PERSON}','Users','ND_PERSON_PW'), @('{ADMIN}','Administrators','ND_ADMIN_PW')) {{ "
       "New-LocalUser -Name $a[0] -Password (ConvertTo-SecureString ([Environment]::GetEnvironmentVariable($a[2])) -AsPlainText -Force) -PasswordNeverExpires | Out-Null; Add-LocalGroupMember -Group $a[1] -Member $a[0] }")
    groups = ps("(Get-LocalGroupMember Administrators).Name; '| UAC ' + (Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System').EnableLUA")
    if not check("the person has no administrator rights, and UAC is on", ADMIN in groups and PERSON not in groups and "UAC 1" in groups, f"{groups} {made[-600:]}"): return

    status, invite = console.json("POST", "/api/onboard/invites", {"name": "Reception", "lifetime_hours": 24, "uses": 1})
    code = invite.get("code") or (invite.get("invite") or {}).get("code")
    if not check("the console makes an invite", code, f"HTTP {status}"): return
    setup = FILES / f"NeoDesk-Setup-{NAME}_5443-{code}.exe"; shutil.copy(os.environ["SETUP"], setup)
    ps(f"icacls C:\\nd-invite /grant '{PERSON}:(OI)(CI)RX' /T")
    said = as_person(f"Start-Process -Credential $cred -LoadUserProfile -FilePath '{setup}' -WorkingDirectory C:\\nd-invite")
    # The window has another title until its page is there
    title = wait_for(lambda: next((n for n in (w.split(":", 1)[1] for w in windows()) if texts(n)), None), 120, 2)
    if not check("the setup file opens its window", title, f"{said} {processes()} {windows()}"): return shot("no-window")
    info("its title", title); page = shows(title, NAME, "administrator") or texts(title); shot("1-before-the-install")
    check("the page before the install names the server", any(NAME in t for t in page), page)
    check("and says what needs an administrator's yes", any("administrator" in t.lower() and "password" in t.lower() for t in page), page)
    check("nothing is installed yet", not APP.exists())
    code_, out = ui("click", title, "Install"); info("click on Install", out.strip()[-200:])
    if not approve("the install"): return shot("install-prompt")
    if not check("the Companion is installed with its service", wait_for(lambda: ps("(Get-Service 'NeoDesk Companion' -ErrorAction SilentlyContinue).Status") == "Running", 240, 3), processes()): return shot("no-service")
    asks = shows("NeoDesk Companion", NAME, "Join") or texts("NeoDesk Companion"); shot("2-join")
    check("the installed Companion opens with the invite and asks to join that server", any(f"Join {NAME}" in t for t in asks), asks)
    check("nothing has joined before the person's yes", not console.json("GET", "/api/devices")[1]["devices"])
    code_, out = ui("click", "NeoDesk Companion", "Join"); info("click on Join", out.strip()[-200:])
    device = wait_for(lambda: next((d for d in console.json("GET", "/api/devices")[1]["devices"] if d.get("online")), None), 180, 3)
    shot("2b-after-the-join"); info("windows", windows()); info("processes", processes())
    if not check("the computer joins the server and is online", device, console.json("GET", "/api/devices")[1]): return
    number = device["id"]; check("with the computer's own ID", cli("--get-id") == number, f"{cli('--get-id')} {number}"); info("version", cli("--version"))
    text = (APP / "neodesk-install.txt").read_text(encoding="utf-8", errors="replace")
    check("the install wrote that it is the managed Companion of an invite", "invited=" in text and f"server={NAME}" in text and "token=" not in text, text.replace("\n", " | "))
    detail = json.dumps(console.json("GET", f"/api/onboard/invites/{(invite.get('invite') or invite).get('id')}")[1]); check("the invite names this computer", number in detail, detail[:300])

    allowed = lambda: cli("--option", "nd-allowed-server")
    key = (m.WORK / "id_ed25519.pub").read_text().strip()
    check("the server isn't allowed yet", allowed() != key, allowed().replace(key, "<the server's key>"))
    title = "NeoDesk Companion"; home = shows(title, "only after an administrator") or texts(title); shot("3-waits")
    check("the window says what waits, with Allow", any("only after an administrator" in t for t in home) and "Allow" in home, home)
    early = FILES / "early.txt"; status, waiting, answer = task(console, number, early); info("a task before the yes", f"HTTP {status} {json.dumps(answer)[:300]}")
    time.sleep(75); check("a task before the yes doesn't run", not early.exists(), early.read_text() if early.exists() else ""); info("the server says about it", json.dumps(runs(console, waiting))[:500])

    code_, out = ui("click", title, "Allow"); info("click on Allow", out.strip()[-200:])
    if not approve("Allow"): return shot("allow-prompt")
    asked = wait_for(box, 60, 2) or []; shot("4-the-question"); info("the question", [x.replace(key, "<the server's key>") for x in asked])
    check("the question names the server and its key", any(NAME in t for t in asked) and any(key in t for t in asked), [t.replace(key, "<the server's key>") for t in asked])
    check("over https the server has proved its key, so there is no warning", asked and not any("didn't prove" in x for x in asked), asked)
    check("still not allowed before the yes", allowed() != key)
    if os.environ.get("ANSWER") != "straight":
        box("No"); time.sleep(3); check("after a No the server still isn't allowed", allowed() != key)
        shot("4b-after-the-no"); info("after the No", f"{texts(title)} {processes()}")
        for again in range(3):
            code_, out = ui("click", title, "Allow"); info("click on Allow again", f"{code_} {out.strip()[-200:]}"); time.sleep(3)
            if ps("(Get-Process consent -ErrorAction SilentlyContinue).Id"): break
            shot(f"4c-after-click-{again + 1}"); time.sleep(12)
        if not approve("Allow again"): info("processes", processes()); return
        info("prompt came at click", again + 1)
        wait_for(box, 60, 2)
    box("Yes")
    check("after the yes the server is allowed", wait_for(lambda: allowed() == key, 30), allowed().replace(key, "<the server's key>"))
    time.sleep(5); home = texts(title); shot("5-allowed"); check("the window no longer says that it waits", home and not any("only after an administrator" in t for t in home), home)
    # The server learns of the yes with the app's next report, up to a minute later
    late = FILES / "late.txt"; since = time.monotonic(); made = lambda: (lambda x: x if x[0] in (200, 201) else info("the server doesn't take a task yet", f"HTTP {x[0]} after {time.monotonic() - since:.0f} s"))(task(console, number, late))
    took = wait_for(made, 180, 10); check("the server takes tasks for it within three minutes of the yes", took, f"{time.monotonic() - since:.0f} s"); info("the server took a task after", f"{time.monotonic() - since:.0f} s")
    status, number_, answer = took or (0, None, None)
    check("a task after the yes runs as the service", wait_for(lambda: late.exists() and "system" in late.read_text(errors="replace").lower(), 180, 3), f"HTTP {status} {json.dumps(runs(console, number_))[:400]} {late.read_text() if late.exists() else ''}")

    ps("Restart-Service 'NeoDesk Companion'"); time.sleep(20)
    check("after a restart of the service it is still allowed and online", allowed() == key and wait_for(lambda: next((d for d in console.json("GET", "/api/devices")[1]["devices"] if d.get("online")), None), 120, 3))


if __name__ == "__main__":
    try: main()
    except Exception as err:
        import traceback
        m.check("the test ran to its end", False, traceback.format_exc()[-1500:])
    finally:
        log = m.WORK / "server.log"
        if log.exists(): (m.OUT / "server.log").write_text("\n".join(x for x in log.read_text(encoding="utf-8", errors="replace").replace(m.PASSWORD, "***").splitlines() if "token" not in x.lower())[-60000:], encoding="utf-8")
    sys.stdout.flush(); os._exit(1 if m.failed else 0)
