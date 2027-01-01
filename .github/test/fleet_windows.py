#!/usr/bin/env python3
"""What the console sets up on a Windows computer: DNS servers, a shared
printer, a printer at an address and a network drive on a free letter. It goes
with an uninstall, stays over an update, and a removal that fails is tried
again. So do the rules of the console's Data protection page, which the service
keeps in %ProgramData%. Every check reads Windows itself, no log of the app.

Env: KIND exe, msi or headless; ACTION uninstall, update or retry; OLD and NEW
the folders with the packages; those of fleet_lib.py.
"""
import hashlib, json, os, re, shutil, socket, subprocess, sys, time, winreg, zipfile
from pathlib import Path

from fleet_lib import CONSOLE_DNS, OUT, POLICY, WORK, all_applied, block_executables, check, device_token, finish, listed, rules_of, run, say, server_record, set_up, start_server, wait_for

KIND, ACTION = os.environ["KIND"], os.environ["ACTION"]
# Desktop is given the API over HTTPS, as a real server has it
APP = "https://localhost:21443"
SERVICE = "NeoDesk Headless" if KIND == "headless" else "NeoDesk Desktop"
DIR = Path(os.environ["ProgramFiles"]) / SERVICE
EXE = DIR / "neodesk.exe"
DATA = Path(os.environ["ProgramData"]) / SERVICE
# The folder everyone can read has the rules alone, the events lie beside it
RULES = DATA / "dataprotection/neodesk-dataprotection.json"
EVENTS = DATA / f"{SERVICE}_dataprotection_events.json"
HOST = socket.gethostname()
OWN_DNS = ["1.1.1.1", "1.0.0.1"]
SHARED, TCP, SHARE = rf"\\{HOST}\HallShare", "Desk printer", rf"\\{HOST}\ndshare"
DRIVE = f"Z: {SHARE}"
RESOURCES = [{"name": "Office DNS", "type": "dns", "address": ", ".join(CONSOLE_DNS)}, {"name": "Hall", "type": "printer", "address": SHARED},
             {"name": TCP, "type": "printer", "address": "10.99.1.2"}, {"name": "Z", "type": "network_drive", "address": SHARE}]
# The app looks for failed removals when it starts and every ten minutes
RETRY = 600


def run_app(args, seconds):
    """A program that starts the app again: its output goes to a file, since
    the app would keep a pipe open, and the wait is for the program alone."""
    with open(OUT / "app-output.txt", "ab") as out:
        started = subprocess.Popen([str(a) for a in args], stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        try:
            return started.wait(seconds), ""
        except subprocess.TimeoutExpired:
            return None, f"still runs after {seconds} s"


def ps(script, timeout=120):
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "$ProgressPreference='SilentlyContinue'; " + script], timeout)


def state():
    """DNS servers per adapter and family with what is fixed in the registry,
    the shared printers for every user, the printers and the drives."""
    code, out = ps(r"""
$dns = [ordered]@{}
Get-NetAdapter | Where-Object Status -eq 'Up' | Sort-Object Name | ForEach-Object {
  $a = $_
  foreach ($f in 'IPv4', 'IPv6') {
    $s = @((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily $f -ErrorAction SilentlyContinue).ServerAddresses)
    $svc = if ($f -eq 'IPv4') { 'Tcpip' } else { 'Tcpip6' }
    # What Windows shows for an adapter without any DNS server
    $s = @($s | Where-Object { $_ -notlike 'fec0:0:0:ffff::*' })
    $fix = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\$svc\Parameters\Interfaces\$($a.InterfaceGuid)" -ErrorAction SilentlyContinue).NameServer
    $dns["$($a.Name) $f"] = @{ servers = ($s -join ','); fixed = "$fix" }
  }
}
$conn = @(Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Print\Connections' -ErrorAction SilentlyContinue | ForEach-Object { "$($_.GetValue('Printer'))" })
$prn = @(Get-Printer | ForEach-Object { "$($_.Name)" })
$port = @(Get-PrinterPort | Where-Object Name -like 'NeoDesk_*' | ForEach-Object { "$($_.Name)" })
$drv = @(Get-ChildItem 'HKCU:\Network' -ErrorAction SilentlyContinue | ForEach-Object { "$($_.PSChildName): $($_.GetValue('RemotePath'))" })
@{ dns = $dns; shared = $conn; printers = $prn; ports = $port; drives = $drv } | ConvertTo-Json -Depth 5 -Compress""")
    try:
        return json.loads(out[out.index("{"):])
    except ValueError:
        raise RuntimeError(f"state: exit {code} {out[-600:]}")


def brief(s):
    dns = "; ".join(f"{k}={v['servers'] or '-'}" + (f" (fixed {v['fixed']})" if v["fixed"] else "") for k, v in s["dns"].items())
    return f"DNS [{dns}] shared {s['shared']} printers {[p for p in s['printers'] if p in (SHARED, TCP)]} ports {s['ports']} drives {s['drives']}"


def same_dns(want, now, main):
    """Every adapter of before has what it had. A runner's further network
    cards come and go during a job: one that is new must not have the
    console's servers, and the main one has to be there."""
    known = all(now[k] == v for k, v in want.items() if k in now)
    new = all(v["fixed"].replace(" ", ",").split(",") != CONSOLE_DNS for k, v in now.items() if k not in want)
    return known and new and f"{main} IPv4" in now


def resolves(label, want):
    """nslookup asks the computer's DNS servers itself: no hosts file, no cache."""
    ps("Clear-DnsClientCache")
    for _ in range(3):
        code, out = run(["nslookup", "-type=A", "example.com"], 60)
        after = out.split("Name:", 1)
        server = re.search(r"Address:\s*(\S+)", after[0])
        got = len(after) == 2 and re.findall(r"\d+\.\d+\.\d+\.\d+", after[1])
        if got:
            break
        time.sleep(3)
    with open(OUT / "nslookup.txt", "a", encoding="utf-8") as f:
        f.write(f"== {label}\n{out}\n")
    server = server.group(1) if server else ""
    _, win = ps("(Resolve-DnsName example.com -Type A -DnsOnly -ErrorAction SilentlyContinue).IPAddress -join ','")
    check(f"{label}: a name resolves, asked of {want or 'the own server'}", bool(got) and bool(win) and (not want or server in want), f"nslookup example.com by {server}: {got}; Windows: {win}")


def service():
    return ps(f"(Get-Service -Name '{SERVICE}' -ErrorAction SilentlyContinue).Status")[1]


def sha():
    # The exe is a launcher; what changes with a build is its library too
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in (EXE, DIR / "librustdesk.dll") if p.exists()}


def cli(*args):
    return run([EXE, *args], 180)


def package(folder, pattern):
    found = sorted(p for p in Path(os.environ[folder]).rglob(pattern) if "aarch64" not in p.name and p.name.startswith("neodesk-"))
    assert found, f"no {pattern} in {folder}"
    return found[0]


def headless(folder, *args):
    target = WORK / f"headless-{folder}"
    if not target.exists():
        zipfile.ZipFile(package(folder, "*headless*.zip")).extractall(target)
    script = next(target.rglob("install.ps1"))
    return run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, *args], 300)


def msi(name, *args):
    code, out = run(["msiexec.exe", *args, "/qn", "/norestart", "/l*v", OUT / f"msi-{name}.log"], 600)
    return code, out


def install(folder):
    if KIND == "exe":
        return run([package(folder, "*.exe"), "--silent-install"], 420)
    if KIND == "msi":
        return msi(f"install-{folder}", "/i", package(folder, "*.msi"))
    return headless(folder)


def entry():
    """The app's entry under Apps: its key and uninstall command."""
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            name = winreg.EnumKey(root, i)
            with winreg.OpenKey(root, name) as key:
                try:
                    if winreg.QueryValueEx(key, "DisplayName")[0] == SERVICE:
                        return name, winreg.QueryValueEx(key, "UninstallString")[0]
                except FileNotFoundError:
                    pass
    return "", ""


def uninstall():
    if KIND == "exe":
        name, command = entry()
        say("INFO", "Windows' uninstall command", f"{name}: {command}")
        return run(command, 300)
    if KIND == "msi":
        name, command = entry()
        code = re.search(r"\{[0-9A-Fa-f-]{36}\}", name + command)
        say("INFO", "Windows' uninstall entry", f"{name}: {command}")
        return msi("uninstall", "/x", code.group(0) if code else package("OLD", "*.msi"))
    # From a copy: the script belongs to the version that is installed. One
    # of the cases keeps the ID and the join for a reinstall
    return headless("NEW" if ACTION == "update" else "OLD", "-Uninstall", *(["-KeepData"] if keeps_data() else []))


def keeps_data():
    return KIND == "headless" and ACTION == "uninstall"


def prepare():
    """A printer and a folder to share, and DNS servers of its own."""
    code, out = ps(r"""$ErrorActionPreference = 'Stop'
Start-Service Spooler
Add-PrinterDriver -Name 'Generic / Text Only'
Add-Printer -Name 'Hall printer' -DriverName 'Generic / Text Only' -PortName 'FILE:' -Shared -ShareName HallShare
New-Item -ItemType Directory -Force C:\ndshare | Out-Null
New-SmbShare -Name ndshare -Path C:\ndshare -FullAccess Everyone | Out-Null
'ok'""")
    check("the computer shares a printer and a folder", code == 0 and out.endswith("ok"), out[-300:])
    main = ps("(Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort-Object RouteMetric | Select-Object -First 1).InterfaceAlias")[1]
    ps(f"Set-DnsClientServerAddress -InterfaceAlias '{main}' -ServerAddresses {','.join(OWN_DNS)}")
    # What the apps reach the server's API through
    key, cert = WORK / "front.key", WORK / "front.pem"
    code, out = run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3", "-subj", "/CN=NeoDesk test", "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cert])
    trusted, _ = run(["certutil", "-addstore", "-f", "Root", cert])
    check("the server's certificate is made and trusted", code == 0 and trusted == 0, out[-200:] if code else "")
    subprocess.Popen([sys.executable, Path(__file__).with_name("tls_front.py"), "21443", "21121", cert, key], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return main


def dns_set(s, main):
    return s["dns"][f"{main} IPv4"]["fixed"].replace(" ", ",").split(",") == CONSOLE_DNS


def logs(name):
    data = Path(os.environ["ProgramData"]) / SERVICE
    for src in (data / "log", Path(os.environ["APPDATA"]) / SERVICE / "log", Path(os.environ["SystemRoot"]) / "ServiceProfiles/LocalService/AppData/Roaming" / SERVICE / "log"):
        if src.exists():
            shutil.copytree(src, OUT / "logs" / name / ("service-profile" if "ServiceProfiles" in str(src) else src.parent.parent.name), dirs_exist_ok=True, ignore_dangling_symlinks=True)


def join(console, key):
    if KIND == "headless":
        token = device_token(console)
        code, out = cli("--enroll", "--server", "127.0.0.1", "--key", key, "--token", token, "--api", APP)
        out = out.replace(token, "<token>")
    else:
        cli("--option", "allow-auto-update", "N")
        invite = console("POST", "/api/onboard/invites", {"name": "Fleet", "uses": 1})[1]
        # A plain http link joins only at the server with this key
        code, out = cli("--join", invite["link"], "--key", key, "--api", invite.get("api_server") or APP)
    check("the computer joins the server", code == 0, f"exit {code} {out[-300:]}")
    return wait_for(lambda: (re.findall(r"^\d{6,}$", cli("--get-id")[1], re.M) or [""])[0], 60)


def has_rules():
    return RULES.exists() and POLICY in RULES.read_text(encoding="utf-8")


def keep_rules():
    """The service fetched the policy. Its first try can come before the join
    is through, and the next one after five minutes (neo-stk/neodesk-client#662),
    so it is started again then. No file is blocked here, so the list of the
    events that wait is written by the test."""
    if not wait_for(has_rules, 45):
        say("INFO", "no data protection rules yet, so the service is started again", "neo-stk/neodesk-client#662")
        ps(f"Restart-Service -Name '{SERVICE}' -Force")
    check("applied: the service keeps the data protection rules", wait_for(has_rules, 90), str(rules_of(DATA)))
    EVENTS.write_text("[]", encoding="utf-8")


def remove_and_look(main, before):
    """Uninstalls the app: nothing of the console's may stay."""
    check("before the uninstall: the rules, their folder and the events are there", has_rules() and EVENTS.exists(), str(rules_of(DATA)))
    code, out = uninstall()
    say("INFO", "uninstall", f"exit {code} {out[-300:]}")
    check("uninstall: the app and its service are gone", wait_for(lambda: not service() and not EXE.exists(), 120), f"service '{service()}', program there: {EXE.exists()}")
    after = state()
    say("STATE", "after the uninstall", brief(after))
    check("uninstall: every adapter has its own DNS servers back", same_dns(before["dns"], after["dns"], main), f"{json.dumps(after['dns'])} before the console {json.dumps(before['dns'])}")
    resolves("after the uninstall", OWN_DNS)
    check("uninstall: the shared printer is gone", SHARED not in after["shared"] and SHARED not in after["printers"], f"{after['shared']} {after['printers']}")
    check("uninstall: the printer at an address and its port are gone", TCP not in after["printers"] and not after["ports"], f"{after['printers']} {after['ports']}")
    check("uninstall: the network drive is gone", not after["drives"], str(after["drives"]))
    check("uninstall: the computer's own printer stays", "Hall printer" in after["printers"], str(after["printers"]))
    check("uninstall: no data protection rules, no events and no folder of theirs", not rules_of(DATA), str(rules_of(DATA)))
    say("INFO", "what stays in the app's folder", str(sorted(p.name for p in DATA.iterdir()) if DATA.exists() else "no folder"))
    if keeps_data():
        check("uninstall with -KeepData: the ID and the join stay", DATA.exists() and any(DATA.rglob("*.toml")), str(DATA))


def update(main, applied, console, org):
    """Installs the newer build: the resources stay all the time."""
    old = sha()
    # It goes with the folder, also when the service fetches the rules again
    mark = RULES.with_name("of-the-test.txt")
    mark.write_text("from before the update", encoding="utf-8")
    if KIND == "exe":
        code, out = run_app([package("NEW", "*.exe"), "--update"], 240)
    else:
        code, out = install("NEW")
    say("INFO", "update", f"exit {code} {out[-300:]}")
    changed = wait_for(lambda: EXE.exists() and sha() not in ({}, old) and service() == "Running", 180)
    check("update: the new build is installed and runs", changed, f"{old} -> {sha()}, {cli('--version')[1][-60:]}, service {service()}")
    # A server that is gone for 60 seconds loses its resources: look past that
    looks, end = [], time.monotonic() + 120
    while time.monotonic() < end:
        looks.append(state())
        time.sleep(8)
    kept = [same_dns(applied["dns"], s["dns"], main) and all(s[k] == applied[k] for k in ("shared", "printers", "ports", "drives")) for s in looks]
    say("STATE", "after the update", brief(looks[-1]))
    check("update: DNS servers, printers and the drive stay, in every look for 120 s", all(kept), f"{sum(kept)} of {len(kept)} looks")
    resolves("after the update", CONSOLE_DNS)
    check("update: the data protection rules stay, and nobody took their folder away", has_rules() and mark.exists() and EVENTS.exists(), str(rules_of(DATA)) + f", mark {mark.exists()}")
    check("update: the console still has them as applied", wait_for(lambda: all_applied(console, org), 60), str([(r["name"], r.get("applied")) for r in listed(console, org)]))


def retry(main, applied, console, org, device):
    """Without the print spooler a printer can't be taken away. It runs again
    right after that, and only the app's timer is left to try once more: the
    server doesn't send a list again that failed."""
    before = server_record(device)
    ps("Set-Service Spooler -StartupType Disabled; Stop-Service Spooler -Force")
    number = next(r["id"] for r in listed(console, org) if r["name"] == TCP)
    status, _ = console("DELETE", f"/api/panel/fleet/resources/{org}/{number}")
    check("retry: the console takes the printer off its list", status in (200, 204), f"HTTP {status}")
    # The answer to this list, not to the one before
    failed = wait_for(lambda: (lambda r: r["status"] == "failed" and r["command"] != before["command"])(server_record(device)), 150)
    sent = server_record(device)
    check("retry: the first removal fails, and the server knows", failed, f"{sent}, before {before['command']} {before['status']}")
    ps("Set-Service Spooler -StartupType Automatic; Start-Service Spooler")
    still = state()
    began = time.monotonic()
    check("retry: the printer and its port are still there", TCP in still["printers"] and bool(still["ports"]), brief(still))
    gone = wait_for(lambda: (lambda s: TCP not in s["printers"] and not s["ports"])(state()), RETRY + 45, 8)
    now = state()
    say("STATE", "after the timer", brief(now))
    check("retry: the app's timer takes the printer and its port away", gone, f"{time.monotonic() - began:.0f} s after the spooler started; {now['printers']} {now['ports']}")
    check("retry: the server sent nothing for that", server_record(device)["command"] == sent["command"], f"command {sent['command']}, now {server_record(device)['command']}")
    check("retry: the console's other resources stay", same_dns(applied["dns"], now["dns"], main) and now["shared"] == applied["shared"] and now["drives"] == applied["drives"], brief(now))


def test():
    say("INFO", "case", f"{KIND} {ACTION}, {sys.getwindowsversion()}")
    main = prepare()
    before = state()
    say("STATE", "before the app", brief(before))
    check("the letter Z is free, and nothing of the console's is there", not before["drives"] and not before["ports"] and not Path("Z:/").exists(), brief(before))
    resolves("before the app", OWN_DNS)
    console, key = start_server(APP)
    block_executables(console)
    code, out = install("OLD")
    check("the app is installed and its service runs", wait_for(lambda: service() == "Running" and EXE.exists(), 90), f"exit {code} {out[-200:]}, service {service()}")
    say("INFO", "installed", f"{cli('--version')[1][-60:]} {sha()}")
    device = join(console, key)
    org = set_up(console, device, RESOURCES)
    wait_for(lambda: all_applied(console, org), 150, 4)
    applied = state()
    say("STATE", "set up by the console", brief(applied))
    ready = [check("applied: the DNS servers", dns_set(applied, main), brief(applied)),
             check("applied: the shared printer", SHARED in applied["shared"], str(applied["shared"])),
             check("applied: the printer at an address with its port", TCP in applied["printers"] and applied["ports"] == ["NeoDesk_10.99.1.2"], f"{applied['printers']} {applied['ports']}"),
             check("applied: the network drive, on the free letter Z", applied["drives"] == [DRIVE], str(applied["drives"])),
             check("applied: the console says so for each", all_applied(console, org), f"{[(r['name'], r.get('applied')) for r in listed(console, org)]} {server_record(device)}")]
    resolves("set up by the console", CONSOLE_DNS)
    keep_rules()
    if ACTION == "update":
        update(main, applied, console, org)
    elif ACTION == "retry" and ready[2]:
        retry(main, applied, console, org, device)
    logs("before-the-uninstall")
    remove_and_look(main, before)


finish(test)
