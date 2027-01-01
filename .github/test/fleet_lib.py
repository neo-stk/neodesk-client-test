"""Shared by fleet_windows.py and fleet_linux.py: the test's NeoDesk server and
its console, the results, and the resources the console sets up.

Env: SERVER_EXE the server's program; OUT the folder for the artifact.
"""
import http.cookiejar, json, os, secrets, sqlite3, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path

OUT, WORK = Path(os.environ["OUT"]), Path(os.environ["RUNNER_TEMP"]) / "fleet-resources"
API, WEB = "http://127.0.0.1:21114", "http://127.0.0.1:3375"
CONSOLE_DNS = ["8.8.8.8", "9.9.9.9"]
# The kinds the app sets up on Linux, and where
PROXY = "10.99.1.3:3128"
LINUX_RESOURCES = [{"name": "Office DNS", "type": "dns", "address": ", ".join(CONSOLE_DNS)}, {"name": "Office proxy", "type": "proxy", "address": PROXY}]
FILES = [Path("/etc/systemd/resolved.conf.d/neodesk-fleet.conf"), Path("/etc/profile.d/neodesk-proxy.sh"), Path("/etc/apt/apt.conf.d/95neodesk-proxy")]
FAILED = []
OUT.mkdir(parents=True, exist_ok=True)
WORK.mkdir(parents=True, exist_ok=True)


def say(kind, name, detail=""):
    line = f"{time.strftime('%H:%M:%S')}\t{kind}\t{name}\t{detail}"
    print(line, flush=True)
    with open(OUT / "results.txt", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(name, ok, detail=""):
    say("PASS" if ok else "FAIL", name, detail)
    if not ok:
        FAILED.append(name)
    return bool(ok)


SECRETS = []


def secret(value):
    """Has GitHub mask it in the log from here on, before anything can print it."""
    if value:
        print(f"::add-mask::{value}", flush=True)
        SECRETS.append(value)
    return value


def leaked():
    """The files for the artifact, which GitHub doesn't mask, that hold one."""
    found = []
    for path in (p for p in OUT.rglob("*") if p.is_file()):
        data = path.read_bytes()
        if any(value.encode(code) in data for value in SECRETS for code in ("utf-8", "utf-16-le")):
            found.append(path.name)
            path.unlink()
    return found


def run(args, timeout=300):
    done = subprocess.run([str(a) for a in args] if isinstance(args, list) else args, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace").strip()


def wait_for(look, seconds, every=2):
    end = time.monotonic() + seconds
    while True:
        got = look()
        if got or time.monotonic() > end:
            return got
        time.sleep(every)


class Console:
    def __init__(self, password):
        self.open = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())).open
        self.csrf = ""
        self.csrf = self("GET", "/api/auth/login-page")[1]["csrf_token"]
        assert self("POST", "/api/auth/login", {"username": "admin", "password": password})[1].get("success"), "no sign-in"
        self.csrf = self("GET", "/api/auth/login-page")[1]["csrf_token"]

    def __call__(self, method, path, body=None):
        request = urllib.request.Request(WEB + path, None if body is None else json.dumps(body).encode(),
                                         {"Accept": "application/json", "Content-Type": "application/json", "X-CSRF-Token": self.csrf}, method=method)
        try:
            with self.open(request, timeout=60) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as err:
            return err.code, {"error": err.read().decode("utf-8", "replace")[:300]}


def answers(url):
    try:
        return urllib.request.urlopen(url, timeout=3).status == 200
    except OSError:
        return False


def start_server(app):
    """The server, whose apps reach its API at `app`, with a signed-in console
    and the server's public key."""
    folder = WORK / "server"
    folder.mkdir(exist_ok=True)
    password = secret("Res-" + secrets.token_urlsafe(18) + "!7")
    env = {k: v for k, v in os.environ.items() if "TOKEN" not in k} | {"DATA_DIR": str(folder / "data"), "INIT_ADMIN_USER": "admin", "INIT_ADMIN_PASS": password, "PUBLIC_API_URL": app}
    log = open(OUT / "server.log", "ab")
    subprocess.Popen([os.environ["SERVER_EXE"], "-db", "db.sqlite3", "-key-file", "id_ed25519", "-relay-servers", "127.0.0.1"],
                     cwd=folder, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
    (WORK / "admin-password").write_text(password, encoding="utf-8")
    assert wait_for(lambda: answers(API + "/api/health") and answers(WEB + "/api/auth/login-page"), 90, 1), "the server did not start"
    return Console(password), (folder / "id_ed25519.pub").read_text().strip()


def device_token(console):
    made = console("POST", "/api/panel/tokens", {"name": "fleet"})[1]
    return secret(made.get("token") or made["data"]["token"])


def set_up(console, device, resources):
    """The console's resources in an organization with this one computer.
    Returns the organization's ID."""
    check("the console lists the computer", wait_for(lambda: device and device in json.dumps(console("GET", "/api/devices")[1]), 120), f"ID {device}")
    status, org = console("POST", "/api/panel/org", {"name": "Fleet", "slug": "fleet-resources"})
    check("the console has an organization", status == 201 and org.get("id"), f"HTTP {status}")
    # All of them before the computer is in the organization, so it gets one list
    for body in resources:
        status, made = console("POST", f"/api/panel/fleet/resources/{org['id']}", body)
        check(f"the console takes the resource: {body['type']} {body['address']}", status in (200, 201), f"HTTP {status} {str(made)[:200] if status > 201 else ''}")
    status, answer = console("POST", f"/api/panel/org/{org['id']}/devices", {"device_id": device})
    check("the computer is put into the organization", status == 201, f"HTTP {status} {str(answer)[:200]}")
    # Saving one sends the list now, not with the next look in five minutes
    first = listed(console, org["id"])[0]
    status, _ = console("PUT", f"/api/panel/fleet/resources/{org['id']}/{first['id']}", {"active": True})
    say("INFO", "saved again", f"HTTP {status}")
    return org["id"]


POLICY = "Block executables"
# The console's rules apply a few seconds after joining. The next look comes
# after five minutes (neo-stk/neodesk-client#662)
FIRST_RULES = 60


def block_executables(console):
    """A policy of the console's Data protection page. Before the computer
    joins: it looks for a new one every five minutes."""
    status, made = console("POST", "/api/dataguard/policies", {
        "name": POLICY, "policy_type": "file_transfer", "action": "block", "enabled": True,
        "rules": [{"key": "file_ext", "value": ".exe"}]})
    check("the console takes a data protection policy", status == 201, f"HTTP {status} {str(made)[:200]}")


def block_usb(console):
    """The USB rule of the console's Resource control page, for every computer.
    Before the computer joins, like the policy."""
    status, answer = console("PUT", "/api/panel/resource-control/org-policy", {"usb": {"storage_policy": "blocked"}})
    check("the console takes the USB rule", status == 200, f"HTTP {status} {str(answer)[:200]}")


def usb_blocked():
    """The system takes no USB drive: Windows starts no driver for one, and
    Linux has the app's rule for udev."""
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\USBSTOR") as key:
            return winreg.QueryValueEx(key, "Start")[0] == 4
    rule = Path("/etc/udev/rules.d/72-neodesk-resource-control.rules")
    return rule.exists() and "NEODESK_USB_BLOCKED" in rule.read_text(encoding="utf-8")


def usb_follows(since):
    """The computer follows the USB rule soon after `since`, when it joined."""
    held = wait_for(usb_blocked, since + FIRST_RULES - time.monotonic())
    took = time.monotonic() - since
    check(f"USB drives are blocked within {FIRST_RULES} seconds after joining", bool(held) and took <= FIRST_RULES, f"looked for {took:.0f} s")


def linux_state():
    """The computer's own DNS servers beside those of its network cards, the
    proxy a new sign-in and apt get, and the files that say so."""
    dns = run(["resolvectl", "dns"])[1].splitlines()
    return {"dns": next((line.split(":", 1)[1].split() for line in dns if line.startswith("Global")), []),
            "sign-in": run(["env", "-i", "sh", "-lc", "echo $https_proxy"])[1],
            "apt": run(["apt-config", "dump", "--format", "%v%n", "Acquire::http::Proxy"])[1],
            "files": [str(f) for f in FILES if f.exists()]}


def rules_of(folder):
    """The data protection files in the app's folder: the rules, and the events
    that wait for the server."""
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*dataprotection*"))


def listed(console, org):
    return console("GET", f"/api/panel/fleet/resources/{org}")[1].get("resources", [])


def all_applied(console, org):
    """Whether the console says the computer has every resource."""
    found = listed(console, org)
    return bool(found) and all(r.get("devices") and r.get("applied") for r in found)


def server_record(device):
    """What the server knows of the computer's list: the number of the command
    that sent it last, and how that ended."""
    with sqlite3.connect(f"file:{(WORK / 'server/db.sqlite3').as_posix()}?mode=ro", uri=True) as db:
        row = db.execute("SELECT command_id, status, items FROM fleet_device_resources WHERE device_id = ?", (device,)).fetchone()
    return dict(zip(("command", "status", "items"), row)) if row else {"command": None, "status": "", "items": ""}


def finish(main):
    """Runs the test, looks for secrets in the artifact's files and ends."""
    try:
        main()
    except Exception as err:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the test ran to its end", False, repr(err)[:600])
    found = leaked()
    check("no file for the artifact holds a password or token of the test", not found, f"{found or ''}, looked for {len(SECRETS)}")
    print(f"{len(FAILED)} failed: {FAILED}")
    sys.stdout.flush()
    # The server and the TLS front still run
    os._exit(1 if FAILED else 0)
