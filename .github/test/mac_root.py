"""The background service of a managed Mac (console_e2e.py, parts mac-root,
mac-root-wazuh and mac-root-response): fleet tasks that need administrator
rights (neo-stk/neodesk#885), the Wazuh agent (#949), isolation, screen lock
and the message window (#977).

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import base64
import http.server
import json
import os
import re
import socket
import subprocess
import threading
import time
import tomllib
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

APP_NAME = "NeoDesk Companion"
MANAGED_DIR = Path("/Library/Application Support") / APP_NAME
MANAGED = MANAGED_DIR / "neodesk-install.txt"
COPY = MANAGED_DIR / f"Applications/{APP_NAME}.app"
SERVICE_KEY = MANAGED_DIR / "service-key"
SOCKET = "/tmp/neodesk-companion-service/ipc_service"
ROOT_LOGS = "cat /var/root/Library/Logs/NeoDesk*/*service* /var/root/Library/Logs/NeoDesk*/*/*.log 2>/dev/null"
PROXY_PORT = 21543


def stat(path):
    """owner, group and mode of a path, read as root."""
    p = subprocess.run(["sudo", "stat", "-f", "%Su %Sg %Lp", str(path)], capture_output=True, text=True, timeout=30)
    return p.stdout.strip()


def there(path):
    return subprocess.run(["sudo", "test", "-e", str(path)], timeout=30).returncode == 0


def root_log(e):
    return e.run(["sudo", "sh", "-c", ROOT_LOGS], 60)[1]


def root_says(e, pattern, mark=0):
    return [line.strip()[-260:] for line in root_log(e)[mark:].splitlines() if re.search(pattern, line)]


def restart_service(e):
    e.run(["sudo", "launchctl", "kickstart", "-k", e.mac_daemon_label()], 60)


def identity(e, device_id):
    rows = e.server_rows("SELECT kind, CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind LIKE '%identity%'", device_id)
    found = {}
    for _, payload in sorted(rows):
        found.update(json.loads(payload))
    return found


def capable(e, device_id, capability, seconds=180):
    return e.wait_for(lambda: capability in (identity(e, device_id).get("capabilities") or []), seconds, 5)


def incapable(e, device_id, capability, seconds=180):
    return e.wait_for(lambda: capability not in (identity(e, device_id).get("capabilities") or []), seconds, 5)


def make_task(c, device_id, kind, script, name):
    status, answer = c.json("POST", "/api/panel/fleet/tasks", {
        "name": name, "type": kind, "script": script, "targets": device_id, "schedule_type": "immediate", "timeout_seconds": 300, "retries": 0})
    task = answer.get("task") or answer
    return status, task.get("id") or answer.get("id") or answer.get("task_id"), answer


def run_of(c, task_id, device_id):
    _, answer = c.json("GET", f"/api/panel/fleet/tasks/{task_id}/output")
    for r in answer.get("runs") or []:
        if r.get("device_id") == device_id:
            return r
    return {}


def finished(e, c, task_id, device_id, seconds=240):
    done = ("success", "ok", "failed", "timeout", "cancelled", "done", "completed")
    return e.wait_for(lambda: (lambda r: r if r.get("status") in done else None)(run_of(c, task_id, device_id)), seconds, 3) or run_of(c, task_id, device_id)


class Between(threading.Thread):
    """Stands between the service and the server's API, on the address in
    the install-time file: passes requests on, gives an earlier answer of
    the root channel again, signs an answer with a key of its own, or lets
    no request of the root channel through."""

    def __init__(self, target, context):
        super().__init__(daemon=True)
        self.mode = "pass"
        self.root_answers = []
        self.tampered = 0
        between = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def relay(self, body):
                request = urllib.request.Request(target + self.path, data=body, method=self.command,
                                                 headers={k: v for k, v in self.headers.items() if k.lower() in ("content-type", "authorization", "x-device-id")})
                try:
                    with urllib.request.urlopen(request, context=context, timeout=60) as resp:
                        return resp.status, resp.read()
                except urllib.error.HTTPError as err:
                    return err.code, err.read()

            def answer(self, status, body):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def handle_one(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
                root = b'"channel":"root"' in (body or b"").replace(b'\\"', b'"').replace(b" ", b"")
                if root and between.mode == "replay" and between.root_answers:
                    between.tampered += 1
                    return self.answer(200, between.root_answers[0])
                if root and between.mode == "down":
                    between.tampered += 1
                    return self.answer(502, b"")
                status, out = self.relay(body)
                if root and status == 200:
                    if between.mode == "forge":
                        between.tampered += 1
                        out = forged(out)
                    else:
                        between.root_answers.append(out)
                self.answer(status, out)

            do_GET = do_POST = do_HEAD = handle_one

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", PROXY_PORT), Handler)

    def run(self):
        self.server.serve_forever()


def forged(answer):
    """The answer as it is, signed by a key that isn't the server's."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    data = json.loads(answer)
    if data["neodesk_envelope"].get("version") == 2:
        data["neodesk_envelope"]["signature"] = base64.b64encode(os.urandom(64)).decode()
        return json.dumps(data).encode()
    signed = base64.b64decode(data["neodesk_envelope"]["signature"])
    message = signed[64:]
    data["neodesk_envelope"]["signature"] = base64.b64encode(Ed25519PrivateKey.generate().sign(message) + message).decode()
    return json.dumps(data).encode()


def install(e, c, prefix, api=None):
    """The Companion of companion_run, joined, and its service paired with
    the server by root. The device id."""
    dmgs = sorted(Path("run-companion-mac").rglob("*.dmg"))
    if not e.check(f"{prefix}: the build has a dmg", bool(dmgs), dmgs):
        return None
    if not e.check(f"{prefix}: the Companion is copied to /Applications", e.mac_install_dmg(dmgs[0])):
        return None
    # As Finder leaves it: the person's own, not root's
    e.run(["sudo", "chown", "-R", f"{os.getuid()}:staff", str(e.MAC_APP)], 120)
    code, out = e.run(["sudo", str(e.MAC_BIN), "--install-service"], 300)
    e.info(f"{prefix}: --install-service without a server", f"exit {code} {out.strip()[-200:]}")
    e.check(f"{prefix}: without a named server root pairs nothing", not there(MANAGED))
    device_id = e.mac_wait_id()
    if not e.check(f"{prefix}: the Companion's app answers", bool(device_id), e.mac_processes()):
        return None
    e.set_server_by_cli(lambda option, value: e.mac_app("--option", option, value))
    e.approve_if_waiting(c, prefix, device_id)
    e.check(f"{prefix}: the server sees it online", e.online(device_id), e.short(e.peer(device_id), ("id", "hostname")))
    return device_id


def pair(e, prefix, api):
    code, out = e.run(["sudo", str(e.MAC_BIN), "--install-service", "server=127.0.0.1", f"key={e.server_key()}", f"api={api}"], 400)
    e.check(f"{prefix}: root lets the server manage the Mac", code == 0 and there(MANAGED), f"exit {code} {out.strip()[-300:]}")


def waiting_key(e, c, device_id, seconds=120):
    """The key the Mac's service waits with, as the console lists it."""
    def listed():
        _, answer = c.json("GET", "/api/onboard/service-keys")
        return next((k for k in answer.get("keys") or [] if k.get("device_id") == device_id), None)
    return e.wait_for(listed, seconds, 3)


def approve(e, c, prefix, device_id):
    """An administrator approves the service's key in the console."""
    key = waiting_key(e, c, device_id)
    if not e.check(f"{prefix}: the console lists the service's key for approval", bool(key), root_says(e, "root channel")[-3:]):
        return None
    status, answer = c.json("POST", "/api/onboard/service-keys/approve", {"keys": [f"{device_id}={key['fingerprint']}"]})
    e.check(f"{prefix}: an administrator approves it", status == 200 and answer.get("success") is True, f"HTTP {status} {str(answer)[:200]}")
    return key


def stopped(e, prefix):
    """Without a service that works the rest only waits for nothing."""
    e.info(f"{prefix}: the service in launchd", e.run(["sudo", "launchctl", "print", e.mac_daemon_label()], 30)[1][-600:])


def fleet(e, c, prefix, device_id):
    """#885: a task runs as root, and only the paired server's."""
    run_id = os.environ.get("GITHUB_SHA", "main")
    installer = f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY', 'neo-stk/neodesk-client-test')}/{run_id}/.github/test/mac-root-install.sh"

    # The server refuses once it knows the kind of device, which comes with the app's first report.
    before = e.wait_for(lambda: identity(e, device_id), 120, 3) or {}
    e.check(f"{prefix}: before that the server knows no managed Mac", before and not before.get("companion") and "root_channel_v1" not in (before.get("capabilities") or []), before)
    status, _, answer = make_task(c, device_id, "install", installer, "E2E refused")
    e.check(f"{prefix}: and refuses it fleet tasks", status in (400, 403, 409), f"HTTP {status} {str(answer)[:200]}")
    code, out = e.run([str(e.MAC_BIN), "--install-service", "server=127.0.0.1", "key=a2V5"], 60)
    e.check(f"{prefix}: the person can't pair a server from the command line", code == 1 and not there(MANAGED), f"exit {code} {out.strip()[-200:]}")
    code, out = e.run(["sudo", str(e.MAC_BIN), "--install-service", "server=127.0.0.1"], 60)
    e.check(f"{prefix}: a server without its key is refused", code == 1 and not there(MANAGED), f"exit {code} {out.strip()[-200:]}")

    between = Between(e.API, e.TLS_CONTEXT)
    between.start()
    # Only root can write this address. It is this test's own, in clear, so
    # the answers can be tampered with on the way
    pair(e, prefix, f"http://127.0.0.1:{PROXY_PORT}")
    e.check(f"{prefix}: the file is root's and nobody else writes it", stat(MANAGED) == "root wheel 644" and stat(MANAGED_DIR) == "root wheel 755", f"{stat(MANAGED)} / {stat(MANAGED_DIR)}")
    me = e.run(["id", "-un"], 10)[1].strip()
    e.check(f"{prefix}: the app stays the person's, root runs its own copy", stat(e.MAC_APP).startswith(me) and stat(COPY / "Contents/MacOS/service") == "root wheel 755", f"{stat(e.MAC_APP)} / {stat(COPY / 'Contents/MacOS/service')}")
    key = waiting_key(e, c, device_id)
    e.check(f"{prefix}: the service's key waits, with what helps to recognise the Mac", bool(key) and all(key.get(n) for n in ("fingerprint", "name", "model", "serial", "system", "ip")), {k: v for k, v in (key or {}).items() if k != "serial"})
    e.check(f"{prefix}: only root reads the key", stat(SERVICE_KEY) == "root wheel 600", stat(SERVICE_KEY))
    time.sleep(40)
    before = identity(e, device_id)
    e.check(f"{prefix}: until it is approved the Mac offers no administrator tasks", "root_channel_v1" not in (before.get("capabilities") or []) and before.get("fleet_admin") is False, before)
    # The server keeps such a task until the key is approved. The person's
    # app doesn't get it.
    proof = "/var/root/nd-e2e-root-task.txt"
    e.run(["sudo", "rm", "-f", proof], 30)
    status, early, answer = make_task(c, device_id, "install", installer, "E2E not approved")
    time.sleep(60)
    held = run_of(c, early, device_id) if early else answer
    e.check(f"{prefix}: and an administrator task waits", held.get("status") == "pending" and not there(proof), f"HTTP {status} {json.dumps(held)[:400]}")
    status, answer = c.json("POST", "/api/onboard/service-keys/approve", {"keys": [f"{device_id}={'00:' * 7}00"]})
    e.check(f"{prefix}: another fingerprint than the one shown approves nothing", answer.get("success") is False and bool(waiting_key(e, c, device_id, 5)), f"HTTP {status} {str(answer)[:200]}")
    approve(e, c, prefix, device_id)
    listed = capable(e, device_id, "root_channel_v1", 300)
    now = identity(e, device_id)
    e.check(f"{prefix}: the server knows a managed Mac that takes administrator tasks", bool(listed) and now.get("companion") is True and now.get("fleet_admin") is True, now)
    e.info(f"{prefix}: the service's lines", root_says(e, "root channel")[-5:])
    if not listed:
        return stopped(e, prefix)

    done = finished(e, c, early, device_id)
    e.check(f"{prefix}: the task that waited runs once the key is approved", done.get("status") == "success" and there(proof), json.dumps(done)[:400])
    e.run(["sudo", "rm", "-f", proof], 30)
    status, task, answer = make_task(c, device_id, "install", installer, "E2E install")
    e.check(f"{prefix}: the console takes an install task", status in (200, 201) and task, f"HTTP {status} {str(answer)[:200]}")
    t0 = time.time()
    done = finished(e, c, task, device_id)
    _, who = e.run(["sudo", "cat", proof], 30)
    e.check(f"{prefix}: the installer ran as root", who.strip() == "0" and "uid 0" in (done.get("output") or ""), f"{who.strip()} {json.dumps(done)[:400]}")
    e.info(f"{prefix}: seconds from the task to its result", f"{time.time() - t0:.0f}")

    target = "/Library/NeoDesk-e2e/file.txt"
    status, task, _ = make_task(c, device_id, "file_deploy", json.dumps({"url": installer, "path": target}), "E2E file")
    done = finished(e, c, task, device_id)
    e.check(f"{prefix}: a file goes where only root writes", stat(target).startswith("root "), f"{stat(target)} {json.dumps(done)[:300]}")

    status, task, _ = make_task(c, device_id, "script", "id -un", "E2E script")
    done = finished(e, c, task, device_id)
    e.check(f"{prefix}: a script still runs as the signed-in person", (done.get("output") or "").strip() == me, json.dumps(done)[:300])

    def held_back(mode, why):
        """A task while the answers are tampered with: it must not run, and
        runs once they come as the server sent them."""
        e.run(["sudo", "rm", "-f", proof], 30)
        mark = len(root_log(e))
        between.tampered, between.mode = 0, mode
        _, task_, _ = make_task(c, device_id, "install", installer, f"E2E {mode}")
        seen = e.wait_for(lambda: between.tampered and root_says(e, why, mark), 120, 3)
        e.check(f"{prefix}: {mode}: the service refuses the answer and says why", bool(seen), root_says(e, "root channel", mark)[-4:])
        time.sleep(10)
        e.check(f"{prefix}: {mode}: nothing ran as root", not there(proof), run_of(c, task_, device_id))
        between.mode = "pass"
        done_ = finished(e, c, task_, device_id)
        e.check(f"{prefix}: {mode}: with the server's own answer the task runs", there(proof), json.dumps(done_)[:300])

    held_back("forge", "root channel: .*signature")
    held_back("replay", "root channel: .*(decryption|key|signature|not one to this)")

    # An administrator takes the approval back, and gives it again
    e.run(["sudo", "rm", "-f", proof], 30)
    between.tampered, between.mode = 0, "down"
    _, task, _ = make_task(c, device_id, "install", installer, "E2E taken back")
    e.wait_for(lambda: between.tampered, 60, 1)
    status, answer = c.json("POST", f"/api/onboard/devices/{device_id}/service-key/withdraw", {"fingerprint": key["fingerprint"]})
    between.mode = "pass"
    off = incapable(e, device_id, "root_channel_v1", 240)
    run = run_of(c, task, device_id)
    e.check(f"{prefix}: with the approval taken back the task waits", status == 200 and bool(off) and run.get("status") == "pending" and not there(proof), f"HTTP {status} {run}")
    status, answer = c.json("POST", "/api/onboard/service-keys/approve", {"keys": [f"{device_id}={key['fingerprint']}"]})
    done = finished(e, c, task, device_id, 400)
    e.check(f"{prefix}: approved again it runs", there(proof), f"HTTP {status} {json.dumps(done)[:300]}")

    # The service starts anew and doesn't reach the server, which the app
    # does: the work waits for the service, it isn't given to the app
    e.run(["sudo", "rm", "-f", proof], 30)
    between.tampered, between.mode = 0, "down"
    restart_service(e)
    _, task, _ = make_task(c, device_id, "install", installer, "E2E service away")
    tried = e.wait_for(lambda: between.tampered, 60, 1)
    time.sleep(60)
    run = run_of(c, task, device_id)
    e.check(f"{prefix}: while the restarted service doesn't reach the server its task waits", bool(tried) and run.get("status") == "pending" and not there(proof), run)
    between.mode = "pass"
    done = finished(e, c, task, device_id)
    e.check(f"{prefix}: and runs once it does", there(proof) and done.get("attempt") == 1, json.dumps(done)[:300])

    # The person points the app at a server of their own
    seen_by_evil = []

    class Evil(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen_by_evil.append((self.path, b"root" in body))
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST

    evil = http.server.ThreadingHTTPServer(("127.0.0.1", 21643), Evil)
    threading.Thread(target=evil.serve_forever, daemon=True).start()
    prefs = Path.home() / "Library/Preferences/sk.neode.NeoDesk-Companion"
    for file in prefs.glob("*2.toml"):
        text = file.read_text(encoding="utf-8")
        for option, value in (("custom-rendezvous-server", "127.0.0.9"), ("key", "ZXZpbA=="), ("api-server", "http://127.0.0.1:21643")):
            text = re.sub(rf"(?m)^['\"]?{option}['\"]?\s*=.*\n", "", text)
            text = text.replace("[options]\n", f"[options]\n{option} = '{value}'\n", 1) if "[options]" in text else text + f"\n[options]\n{option} = '{value}'\n"
        file.write_text(text, encoding="utf-8")
        e.info(f"{prefix}: the person's settings name another server", file.name)
    e.run(["pkill", "-f", f"{e.MAC_APP}/Contents/MacOS/{APP_NAME} --server"], 30)
    time.sleep(20)
    restart_service(e)
    e.run(["sudo", "rm", "-f", proof], 30)
    capable(e, device_id, "root_channel_v1", 200)
    _, task, _ = make_task(c, device_id, "install", installer, "E2E other server")
    done = finished(e, c, task, device_id)
    e.check(f"{prefix}: the service still works for its own server", there(proof), json.dumps(done)[:300])
    e.check(f"{prefix}: and never spoke to the person's", not [x for x in seen_by_evil if x[1]], seen_by_evil[:5])
    evil.shutdown()

    # The socket, from a program that isn't the app
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect(SOCKET)
        body = json.dumps({"t": "RootChannelAsk", "c": True}).encode()
        s.sendall(bytes([len(body) << 2]) + body)
        try:
            got = s.recv(200)
        except socket.timeout:
            got = b"(nothing)"
        e.check(f"{prefix}: the service's socket answers no other program", got in (b"", b"(nothing)"), got)
        s.close()
    except OSError as err:
        e.check(f"{prefix}: the service's socket answers no other program", True, repr(err))

    # An administrator moves the Mac to another server: what is queued on
    # this one never runs, without a restart of the service by hand
    e.run(["sudo", "rm", "-f", proof], 30)
    kept = subprocess.run(["sudo", "cat", str(MANAGED)], capture_output=True, text=True, timeout=30).stdout
    other = re.sub(r"(?m)^key=.*$", "key=" + base64.b64encode(os.urandom(32)).decode(), kept)
    mark = len(root_log(e))
    subprocess.run(["sudo", "tee", str(MANAGED)], input=other, capture_output=True, text=True, timeout=30)
    _, task, _ = make_task(c, device_id, "install", installer, "E2E former server")
    left = e.wait_for(lambda: root_says(e, "root channel: ends", mark), 60, 2)
    e.check(f"{prefix}: moved to another server the service ends by itself", bool(left), left or root_says(e, "root channel", mark)[-4:])
    time.sleep(60)
    e.check(f"{prefix}: and runs nothing of the former one", not there(proof), run_of(c, task, device_id))
    e.check(f"{prefix}: it starts anew for the server in the file", bool(root_says(e, "root channel: this computer is no longer with", mark)), root_says(e, "root channel", mark)[-5:])
    subprocess.run(["sudo", "tee", str(MANAGED)], input=kept, capture_output=True, text=True, timeout=30)
    # For another server the service had another key. This one is new to the
    # first server too
    approve(e, c, prefix, device_id)
    capable(e, device_id, "root_channel_v1", 240)
    _, task, _ = make_task(c, device_id, "install", installer, "E2E back again")
    done = finished(e, c, task, device_id)
    e.check(f"{prefix}: back with the first one a new task runs", there(proof), json.dumps(done)[:300])

    # What someone else can change counts no more
    e.run(["sudo", "chmod", "g+w", str(MANAGED)], 30)
    mark = len(root_log(e))
    restart_service(e)
    gone = root_says(e, "root channel: no server manages|Ignored .*someone other than root", mark) or e.wait_for(
        lambda: root_says(e, "root channel: no server manages|Ignored .*someone other than root", mark), 60, 3)
    e.check(f"{prefix}: a file its group can write counts for nothing", bool(gone), gone)
    e.run(["sudo", "chmod", "644", str(MANAGED)], 30)
    e.run(["sudo", "chmod", "+a", "everyone allow write", str(MANAGED)], 30)
    mark = len(root_log(e))
    restart_service(e)
    listed = e.wait_for(lambda: root_says(e, "Ignored .*someone other than root", mark), 60, 3)
    e.check(f"{prefix}: nor does one with an access list that lets others write", bool(listed), listed or root_says(e, "root channel", mark))
    mark = len(root_log(e))
    e.run(["sudo", "chmod", "-N", str(MANAGED)], 30)
    back = e.wait_for(lambda: root_says(e, "root channel: takes work of", mark), 60, 3)
    e.check(f"{prefix}: a file that comes later counts without a restart", bool(back), back or root_says(e, "root channel", mark))
    e.run(["sudo", "chown", str(os.getuid()), str(COPY / "Contents/MacOS/service")], 30)
    mark = len(root_log(e))
    restart_service(e)
    why = e.wait_for(lambda: root_says(e, "takes no work.*someone other than root can change", mark), 60, 3)
    e.check(f"{prefix}: a program the person can replace takes no work", bool(why), why or root_says(e, "root channel", mark))
    e.run(["sudo", "chown", "root", str(COPY / "Contents/MacOS/service")], 30)
    e.check(f"{prefix}: put right it works again by itself", bool(capable(e, device_id, "root_channel_v1", 300)))

    # Somebody removes the app: on a managed Mac root's copy takes over
    kept_app = e.WORK / "kept.app"
    e.run(["cp", "-R", str(e.MAC_APP), str(kept_app)], 300)
    e.run(["sudo", "rm", "-rf", str(e.MAC_APP)], 60)
    e.run(["pkill", "-f", f"{APP_NAME}.app/Contents/MacOS/{APP_NAME} --server"], 30)
    copy_runs = e.wait_for(lambda: [line for line in e.run(["ps", "-axo", "user=,args="], 30)[1].splitlines()
                                    if line.startswith(me) and f"{COPY}/Contents/MacOS/{APP_NAME} --server" in line], 150, 3)
    e.check(f"{prefix}: without the app the person's session runs root's copy", bool(copy_runs), copy_runs)
    e.check(f"{prefix}: and the server still sees the Mac", bool(copy_runs) and e.online(device_id, 120), e.short(e.peer(device_id), ("id", "live_online", "last_online")))
    missing = lambda: bool((e.peer(device_id) or {}).get("app_missing"))  # noqa: E731
    e.check(f"{prefix}: the server hears that the app is gone (neo-stk/neodesk#1285)", bool(e.wait_for(missing, 240, 5)), root_says(e, "root channel")[-2:])
    e.run(["cp", "-R", str(kept_app), str(e.MAC_APP)], 300)
    e.check(f"{prefix}: and that it is back", bool(e.wait_for(lambda: e.MAC_APP.exists() and not missing(), 180, 5)))


def uninstalled(e, prefix):
    code, out = e.run(["sudo", str(e.MAC_BIN), "--uninstall-service"], 300)
    e.check(f"{prefix}: the uninstall takes the pairing with it", not there(MANAGED), f"exit {code} {out.strip()[-200:]}")


# --- the Wazuh agent (#949) ---------------------------------------------

OSSEC = "/Library/Ossec"
WZ_STATE = "/Library/Application Support/NeoDesk Wazuh/managed.json"
VM = "ndwazuh"


def vm(e, script, timeout=900):
    return e.run(["limactl", "shell", "--workdir", "/", VM, "sudo", "bash", "-c", script], timeout)


def log_commands(part):
    """What prints the logs of a run on a Mac, for the scan for its secrets."""
    names = " OR ".join(f'process CONTAINS[c] "{n}"' for n in ("neodesk", "wazuh", "osascript", "installer", "installd", "launchd"))
    commands = [["sudo", "log", "show", "--style", "compact", "--last", "2h", "--predicate", f'{names} OR process == "service"']]
    if part == "mac-root-wazuh":
        commands.append(["limactl", "shell", "--workdir", "/", VM, "sudo", "sh", "-c",
                         "journalctl --no-pager -o cat; find /var/ossec/logs -type f -exec cat {} +"])
    return commands


def manager_up(e, address):
    """A Wazuh manager in an Ubuntu VM on this runner. macOS runners have no
    Docker; Intel ones can run a VM. Its ports are forwarded to the
    runner's own address."""
    version = e.WAZUH_VERSION
    config = e.WORK / "lima.yaml"
    config.write_text(f"""
vmType: vz
cpus: 3
memory: 4GiB
disk: 20GiB
images:
  - location: "https://cloud-images.ubuntu.com/releases/22.04/release/ubuntu-22.04-server-cloudimg-amd64.img"
    arch: "x86_64"
mounts: []
containerd: {{system: false, user: false}}
portForwards:
  - {{guestPort: 1514, hostIP: "0.0.0.0"}}
  - {{guestPort: 1515, hostIP: "0.0.0.0"}}
  - {{guestPort: 55000, hostIP: "0.0.0.0"}}
""", encoding="utf-8")
    code, out = e.run(["limactl", "start", "--tty=false", "--timeout=15m", f"--name={VM}", str(config)], 1200)
    if code != 0:
        # No manager and no key exists yet, so this may be in the job's log
        print("\n".join(out.strip().splitlines()[-25:]), flush=True)
    if not e.check("w: an Ubuntu VM runs on this runner", code == 0, out.strip()[-500:]):
        return None
    code, out = vm(e, f"""
set -e
cd /tmp
export DEBIAN_FRONTEND=noninteractive
curl -fsSL -o m.deb 'https://packages.wazuh.com/4.x/apt/pool/main/w/wazuh-manager/wazuh-manager_{version}-1_amd64.deb'
apt-get install -y -qq ./m.deb >/dev/null
d=/var/ossec/api/configuration/ssl
mkdir -p "$d"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=e2e-wazuh-ca -keyout ca.key -out ca.pem -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj /CN=wazuh.manager -keyout "$d/server.key" -out s.csr 2>/dev/null
printf 'subjectAltName=IP:{address},IP:127.0.0.1\\nextendedKeyUsage=serverAuth\\n' > ext
openssl x509 -req -in s.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 2 -out "$d/server.crt" -extfile ext 2>/dev/null
rm -f ca.key
chown wazuh:wazuh "$d/server.key" "$d/server.crt"; chmod 0400 "$d/server.key"
perl -0pi -e 's|(<vulnerability-detection>\\s*<enabled>)yes|${{1}}no|; s|(<indexer>\\s*<enabled>)yes|${{1}}no|' /var/ossec/etc/ossec.conf
/var/ossec/bin/wazuh-control start >/dev/null 2>&1 || true
""", 1200)
    if not e.check(f"w: Wazuh {version} runs in it", code == 0, out.strip()[-400:]):
        return None
    _, ca = vm(e, "cat /tmp/ca.pem", 60)
    env = {"WAZUH_API_URL": f"https://{address}:55000", "WAZUH_API_ADMIN_USER": "wazuh", "WAZUH_API_ADMIN_PASSWORD": "wazuh",
           "CA": ca[ca.index("-----BEGIN"):]}

    def answers():
        try:
            return e.WazuhAdmin(env).call("GET", "/")["data"].get("api_version")
        except Exception:  # noqa: BLE001
            return None
    up = e.wait_for(answers, 300, 5)
    e.check("w: its API answers at the runner's address", bool(up), up)
    return env if up else None


def sudo_text(e, path):
    return subprocess.run(["sudo", "cat", path], capture_output=True, timeout=30).stdout


def agent_status(e):
    return e.run(["sudo", f"{OSSEC}/bin/wazuh-control", "status"], 60)[1]


def agent_left(e):
    left = [p for p in (OSSEC, "/Library/LaunchDaemons/com.wazuh.agent.plist", "/Library/StartupItems/WAZUH", WZ_STATE, "/tmp/wazuh_envs") if there(p)]
    if e.run(["pkgutil", "--pkg-info", "com.wazuh.pkg.wazuh-agent"], 30)[0] == 0:
        left.append("the package's receipt")
    if e.run(["sudo", "launchctl", "print", "system/com.wazuh.agent"], 30)[0] == 0:
        left.append("the launchd job")
    for account in ("/Users/wazuh", "/Groups/wazuh"):
        if e.run(["dscl", ".", "-read", account], 30)[0] == 0:
            left.append(account)
    return left


def wazuh(e, c, device_id, address, manager):
    listed = capable(e, device_id, "wazuh_agent_v2", 240)
    e.check("w: the Mac lists the Wazuh agent job", bool(listed), identity(e, device_id).get("capabilities"))
    env = manager.result()
    if not env:
        return
    status, made = c.json("POST", "/api/integrations/wazuh/connections",
                          {"name": "E2E Wazuh", "api_url": env["WAZUH_API_URL"], "ca_certs": env["CA"], "sync": {"agents": True}})
    made = made.get("data") or made
    conn = made.get("id") or ""
    if not e.check("w: a connection to the Wazuh in the run", status in (200, 201) and conn, f"HTTP {status} {made.get('code')}"):
        return
    status, setup = c.json("POST", f"/api/integrations/wazuh/connections/{conn}/setup",
                           {"api_user": "wazuh", "api_password": "wazuh"}, timeout=300)
    if not e.check("w: NeoDesk's setup makes its own API user", status == 200 and (setup.get("data") or {}).get("ok"), f"HTTP {status} {setup.get('code')}"):
        return
    wz = e.WazuhAdmin(env)
    on_start = lambda s: e.remember_key(wz, s["agent_id"])  # noqa: E731

    # A script the person leaves for the package's postinstall, which runs
    # /tmp/wazuh_envs as root
    trap = Path("/tmp/wazuh_envs")
    trap.write_text("touch /var/root/nd-e2e-owned\n", encoding="utf-8")
    final, started = e.wazuh_install(c, device_id, conn, address, "w: the package Wazuh publishes", on_start)
    agent_id = started.get("agent_id", "")
    e.check("w: a file planted for the installer never runs as root", not there("/var/root/nd-e2e-owned") and not trap.exists())
    e.check("w: the device's answer confirms the agent", final.get("state") in ("installed", "connected"), f"{final.get('state')} {final.get('code')} {final.get('message')}")
    if not agent_id or final.get("state") == "failed":
        e.info("w: the agent's log", sudo_text(e, f"{OSSEC}/logs/ossec.log").decode("utf-8", "replace")[-1500:])
        return
    key = e.remember_key(wz, agent_id)
    e.check("w: the agent runs", "wazuh-agentd is running" in agent_status(e), agent_status(e))
    e.check("w: Wazuh's sync shows it connected", bool(e.synced_state(c, device_id, conn, "connected")), e.wazuh_state(c, device_id, conn).get("state"))
    rights = {name: stat(f"{OSSEC}/etc/{name}") for name in ("client.keys", "ossec.conf")}
    e.check("w: its files have Wazuh's own rights", rights == {"client.keys": "root wazuh 640", "ossec.conf": "root wazuh 660"}, rights)
    e.check("w: NeoDesk's own record is root's alone", stat(WZ_STATE) == "root wheel 600", stat(WZ_STATE))
    conf = sudo_text(e, f"{OSSEC}/etc/ossec.conf").decode("utf-8", "replace")
    e.check("w: NeoDesk's block names the manager, the device and the audit file", conf.count("<!-- NeoDesk begin") == 1 and f"<address>{address}</address>" in conf
            and f'<label key="neodesk.device_id">{device_id}</label>' in conf and "/Library/Logs/NeoDesk Audit/device-audit.json" in conf, conf[-800:])
    e.check("w: no placeholder manager is left in it", "MANAGER_IP" not in conf)

    def report():
        rows = e.server_rows("SELECT CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind = 'wazuh_agent'", device_id)
        return json.loads(rows[0][0]) if rows else {}
    stored = report()
    e.check("w: the report has the key's fingerprint, not the key", bool(key) and stored.get("key_fp") == e.key_fp(key) and stored.get("supported") is True and stored.get("readable") is True, stored.get("state"))

    def files():
        return [e.hashlib.sha256(sudo_text(e, f"{OSSEC}/etc/{n}")).hexdigest() for n in ("client.keys", "ossec.conf")]
    before, pid = files(), e.run(["sudo", "sh", "-c", f"ls {OSSEC}/var/run | grep agentd-"], 30)[1]
    final, _ = e.wazuh_install(c, device_id, conn, address, "w: a second install", on_start)
    e.check("w: a second install changes nothing", files() == before and "nothing changed" in (final.get("message") or "")
            and e.run(["sudo", "sh", "-c", f"ls {OSSEC}/var/run | grep agentd-"], 30)[1] == pid, f"{final.get('state')} {final.get('message')}")

    def removed(label):
        _, end = e.agent_action(c, device_id, conn, "remove", label, busy=("removing",))
        e.check(f"{label}: the device says the agent is gone", end.get("state") == "removed", f"{end.get('state')} {end.get('code')} {end.get('message')}")
        e.check(f"{label}: nothing of it is left", agent_left(e) == [], agent_left(e))
        gone = e.wait_for(lambda: wz.agents("select=id&q=id!=000") == [], 300, 10)
        e.check(f"{label}: Wazuh lists it no more", bool(gone))
    removed("w: the agent NeoDesk installed")

    # An agent somebody installed by hand, one patch behind
    major, minor, patch = (int(x) for x in e.WAZUH_VERSION.split("."))
    old = None
    for p in range(patch - 1, -1, -1):
        url = f"https://packages.wazuh.com/4.x/macos/wazuh-agent-{major}.{minor}.{p}-1.intel64.pkg"
        if e.run(["curl", "-fsS", "-o", str(e.WORK / "old.pkg"), url], 200)[0] == 0:
            old = f"{major}.{minor}.{p}"
            break
    if not e.check("w: Wazuh serves an older agent", bool(old), old):
        return
    name = "by-hand-mac"
    code, out = e.run(["sudo", "sh", "-c", f"printf \"WAZUH_MANAGER='{address}'\\nWAZUH_AGENT_NAME='{name}'\\n\" > /tmp/wazuh_envs; chmod 600 /tmp/wazuh_envs; "
                               f"installer -pkg '{e.WORK}/old.pkg' -target /; echo installer $?; "
                               f"launchctl bootstrap system /Library/LaunchDaemons/com.wazuh.agent.plist; done=$?; echo launchctl $done; rm -f /tmp/wazuh_envs; exit $done"], 400)
    e.check(f"w: Wazuh's own installer puts agent {old} there, and launchd starts it", code == 0, out.strip()[-600:])
    by_hand = e.wait_for(lambda: wz.agents(f"name={name}&status=active&select=id"), 240, 5)
    if not by_hand:
        e.info("w: launchd about it", e.run(["sudo", "launchctl", "print", "system/com.wazuh.agent"], 30)[1][-900:])
        e.info("w: macOS's installer about it", e.run(["sh", "-c", "grep -i wazuh /var/log/install.log | tail -15"], 30)[1][-1800:])
        e.info("w: the agent about it", sudo_text(e, f"{OSSEC}/logs/ossec.log").decode("utf-8", "replace")[-1500:])
    if not e.check(f"w: agent {old} installed by hand is connected", bool(by_hand), agent_status(e)):
        return
    hand_id = by_hand[0]["id"]
    hand_key = e.remember_key(wz, hand_id)
    # The service sends its report when it starts, then every hour
    restart_service(e)
    e.check("w: the service reports the agent installed by hand", bool(e.wait_for(lambda: report().get("agent_id") == hand_id, 300, 10)), report().get("agent_id"))
    c.json("POST", f"/api/integrations/wazuh/connections/{conn}/sync", {})
    status, linked = c.json("PUT", f"/api/integrations/wazuh/connections/{conn}/agents/{hand_id}/link", {"device_id": device_id})
    e.check("w: a person links it to the device", status == 200, f"HTTP {status} {linked.get('code')}")
    keys = files()[0]
    _, end = e.agent_action(c, device_id, conn, "manage", "w: NeoDesk manages the agent installed by hand")
    e.check("w: the manage job ends with the agent connected", end.get("state") in ("installed", "connected"), f"{end.get('state')} {end.get('code')} {end.get('message')}")
    e.check("w: its key stays as it was", files()[0] == keys)
    record = json.loads(sudo_text(e, WZ_STATE) or b"{}")
    e.check("w: NeoDesk's record names the agent and its own key's fingerprint", record.get("agent_id") == hand_id and bool(hand_key) and record.get("key_fp") == e.key_fp(hand_key), sorted(record))

    def version():
        try:
            return json.loads(sudo_text(e, f"{OSSEC}/VERSION.json")).get("version", "").lstrip("v")
        except ValueError:
            return ""

    # Wazuh's own upgrade comes first; it can't fetch its package, so the
    # rollout sends the device the job
    vm(e, "echo '127.0.0.1 packages.wazuh.com' >> /etc/hosts", 60)
    status, answer = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}/rollout", {"enabled": True, "scope": "all", "version": e.WAZUH_VERSION})
    e.check("w: a rollout of the manager's version runs", status == 200, f"HTTP {status} {answer.get('code')}")

    def upgraded():
        # The rollout runs every 15 minutes: due again each round
        import sqlite3
        db = sqlite3.connect(str(e.SRV / "db.sqlite3"), timeout=30)
        try:
            db.execute("UPDATE wazuh_rollouts SET last_run_ms = 0 WHERE connection_id = ?", (conn,))
            db.commit()
        finally:
            db.close()
        return version() == e.WAZUH_VERSION
    done = e.wait_for(upgraded, 900, 75)
    e.check(f"w: the upgrade job installs {e.WAZUH_VERSION} over {old}", bool(done), version())
    e.check("w: the upgrade keeps the agent's key", files()[0] == keys)
    active = e.wait_for(lambda: (lambda x: x and x[0].get("status") == "active" and x[0].get("version", "").endswith(e.WAZUH_VERSION))(
        wz.agents(f"agents_list={hand_id}&select=id,status,version")), 300, 5)
    e.check("w: Wazuh lists the same agent active on the new version", bool(active), wz.agents(f"agents_list={hand_id}&select=id,status,version"))
    c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}/rollout", {"enabled": False})
    removed("w: the agent NeoDesk took over")


# --- response actions (#977) --------------------------------------------


def reaches(host, port, timeout=4):
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def anchor(e):
    return e.run(["sudo", "pfctl", "-a", "com.apple/000.neodesk.isolation", "-s", "rules"], 30)[1]


def isolated_rules(e):
    return "block drop quick all" in anchor(e)


def pf_enabled(e):
    return "Status: Enabled" in e.run(["sudo", "pfctl", "-s", "info"], 30)[1]


def isolate(e, c, device_id, outside, label, inside):
    """The runner itself is isolated, which is the server's own host
    too: short, and released whatever happens."""
    early = e.open_outside(outside)
    if early is not None:
        e.check(f"r: {label}: a connection to the outside carries a request first", e.exchange(early) == "answer")
    status, answer, t0 = e.response_post(c, device_id, {"action": "isolate", "override_protected": True})
    try:
        if not e.check(f"r: {label}: the API takes it", status == 202, f"HTTP {status} {str(answer)[:300]}"):
            return
        on = e.wait_for(lambda: isolated_rules(e), 40, 0.5)
        e.check(f"r: {label}: the rules are in force", bool(on), f"{time.time() - t0:.1f} s {anchor(e)[-300:]}")
        e.check(f"r: {label}: pf is on", pf_enabled(e))
        e.check(f"r: {label}: the outside can't be reached", not reaches(outside, 443))
        if early is not None:
            seen = e.exchange(early)
            e.check(f"r: {label}: the connection from before is cut", seen in ("timeout", "reset"), seen)
        e.check(f"r: {label}: the NeoDesk server stays reachable", e.fetch(e.API + "/api/health", timeout=5)[0] == 200)
        inside((answer.get("action") or {}).get("action_id"))
    finally:
        if isolated_rules(e):
            e.response_post(c, device_id, {"action": "release"})
            if not e.wait_for(lambda: not isolated_rules(e), 20, 0.5):
                e.check(f"r: {label}: released", False, anchor(e)[-200:])
                e.run(["sudo", str(e.MAC_BIN), "--release-response"], 30)
                e.run(["sudo", "pfctl", "-a", "com.apple/000.neodesk.isolation", "-F", "rules"], 30)


def response(e, c, device_id):
    listed = capable(e, device_id, "response_isolate_v1", 240)
    caps = identity(e, device_id).get("capabilities") or []
    e.check("r: the Mac lists isolation, lock and message, and no block of its own", bool(listed)
            and {"response_isolate_v1", "response_lock_screen_v1", "response_message_v1", "response_end_sessions_v1"} <= set(caps)
            and "response_block_sessions_v1" not in caps, caps)
    outside = e.OUTSIDE_ADDR
    e.check("r: before isolating the outside is reachable", reaches(outside, 443))
    pf_before, main_before = pf_enabled(e), e.mac_pf_main()
    prefs = Path.home() / "Library/Preferences/sk.neode.NeoDesk-Companion"
    e.info("r: pf before", main_before.splitlines()[:6])

    def through_console(action_id):
        done, _ = e.response_wait(c, device_id, action_id, seconds=15)
        e.check("r: isolate: the device reports it done", bool(done) and done.get("status") == "done", done)
        code, out = e.run([str(e.MAC_BIN), "--release-response"], 20)
        e.check("r: isolate: the person can't release it", isolated_rules(e) and "Released" not in out, out.strip()[-200:])
        t0 = time.time()
        e.response_post(c, device_id, {"action": "release"})
        gone = e.wait_for(lambda: not isolated_rules(e), 25, 0.5)
        e.check("r: isolate: the console's release takes the rules away", bool(gone), f"{time.time() - t0:.1f} s")

    isolate(e, c, device_id, outside, "isolate", through_console)
    e.check("r: released: the outside is reachable", bool(e.wait_for(lambda: reaches(outside, 443), 20, 1)))
    e.check("r: released: pf is as it was", bool(e.wait_for(lambda: pf_enabled(e) == pf_before and e.mac_pf_main() == main_before, 20, 1)), e.mac_pf_main().splitlines()[:6])

    def on_the_device(action_id):
        done, _ = e.response_wait(c, device_id, action_id, seconds=15)
        e.check("r: restart: the device has taken the isolation", bool(done) and done.get("status") == "done", done)
        restart_service(e)
        time.sleep(3)
        e.check("r: restart: the rules are in force after the service restarted", bool(e.wait_for(lambda: isolated_rules(e), 15, 0.5)) and not reaches(outside, 443, 2))
        code, out = e.run(["sudo", str(e.MAC_BIN), "--release-response"], 30)
        e.check("r: restart: root's --release-response releases it", "Released" in out and not isolated_rules(e), f"exit {code} {out.strip()[-200:]}")

    isolate(e, c, device_id, outside, "restart", on_the_device)
    seen = e.wait_for(lambda: e.local_release_seen(c, device_id), 90, 3)
    e.check("r: the server learns that an administrator released it", bool(seen), seen or e.report_of(c, device_id))
    e.check("r: released on the device: pf is as it was", bool(e.wait_for(lambda: pf_enabled(e) == pf_before, 20, 1)))
    audit = sudo_text(e, "/Library/Logs/NeoDesk Audit/device-audit.json").decode("utf-8", "replace")
    e.check("r: the device audit file has the local release", "client.response.released" in audit, audit[-600:])

    # The message window: the system's alert, answered by a click where the
    # runner may click, else closed by its time
    status, answer, _ = e.response_post(c, device_id, {"action": "message", "title": "Restart tonight", "text": "Please save your work.\nIt starts at 10 pm.", "wait_seconds": 60})
    action = (answer.get("action") or {}).get("action_id")
    if e.check("r: message: the API takes it", status == 202 and action, f"HTTP {status} {str(answer)[:200]}"):
        shown, _ = e.response_wait(c, device_id, action, ("running",) + e.FINAL, 60)
        e.check("r: message: the device shows it", bool(shown) and shown.get("status") == "running", shown)
        time.sleep(3)
        e.run(["screencapture", "-x", str(e.OUT / "message.png")], 30)
        clicked, out = e.run(["osascript", "-e", 'tell application "System Events" to tell process "UserNotificationCenter" to click button 1 of window 1'], 30)
        e.info("r: message: a click on its button", f"exit {clicked} {out.strip()[-200:]}")
        end, _ = e.response_wait(c, device_id, action, seconds=120)
        e.check("r: message: the press or the end of its time is reported", bool(end) and end.get("status") == ("done" if clicked == 0 else "timeout"), end)

    # Last: the session stays locked
    done = e.response_run(c, device_id, "r: lock", {"action": "lock_screen"}, seconds=60)
    locked = "CGSSessionScreenIsLocked" in e.run(["ioreg", "-n", "Root", "-d1"], 30)[1]
    e.check("r: lock: the device reports it done, and macOS says the screen is locked", bool(done) and done.get("status") == "done" and locked, done)


def installer_killed(e):
    """What macOS does when Apple's installer is ended while it works: the
    settings file of Wazuh's package must outlive it. And what the package
    leaves: folders only root changes, and an account nobody signs in with."""
    arch = "intel64" if os.uname().machine == "x86_64" else "arm64"
    pkg = e.WORK / "wazuh.pkg"
    e.run(["curl", "-fsS", "-o", str(pkg), f"https://packages.wazuh.com/4.x/macos/wazuh-agent-{e.WAZUH_VERSION}-1.{arch}.pkg"], 200)
    script = e.WORK / "killed.sh"
    script.write_text(f"""umask 077; rm -f /tmp/wazuh_envs; echo "WAZUH_MANAGER='192.0.2.10'" > /tmp/wazuh_envs
installer -pkg '{pkg}' -target / > /dev/null 2>&1 &
p=$!; for _ in $(seq 1 100); do [ -d {OSSEC} ] && break; kill -0 $p 2>/dev/null || break; sleep 0.1; done
kill -9 $p 2>/dev/null && echo "killed, folder $([ -d {OSSEC} ] && echo there || echo missing)"
""")
    out = e.run(["sudo", "sh", str(script)], 120)[1].strip()
    whole = e.wait_for(lambda: there("/Library/LaunchDaemons/com.wazuh.agent.plist"), 90, 2)
    e.info("c: Apple's installer was ended", f"{out}; the installation went on to its end: {bool(whole)}; the settings file is still there: {there('/tmp/wazuh_envs')}")
    if not whole:
        e.run(["sudo", "installer", "-pkg", str(pkg), "-target", "/"], 300)
    rights = {part: stat(part) for part in ("/", "/Library", OSSEC, f"{OSSEC}/bin", f"{OSSEC}/bin/wazuh-control")}
    e.check("c: only root can change wazuh-control and the folders above it", all(r.startswith("root ") and not int(r.split()[-1], 8) & 0o022 for r in rights.values()), rights)
    account = e.run(["dscl", ".", "-read", "/Users/wazuh", "NFSHomeDirectory", "UserShell"], 30)[1].split("\n")
    e.check("c: the account of Wazuh's package reads as we expect", {"NFSHomeDirectory: /var/wazuh", "UserShell: /usr/bin/false"} <= {line.strip() for line in account}, account)


SEND = "import socket,sys; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1); s.bind(('', 68)); s.sendto(b'x', (sys.argv[1], 67)); print('sent')"


def left_the_mac(e, send):
    """What goes out to 198.51.100.0/24 on the network card while `send` runs."""
    card = e.run(["sh", "-c", "route -n get default | awk '/interface:/{print $2}'"], 20)[1].strip()
    seen = e.WORK / "card.txt"
    with open(seen, "w") as out:
        dump = subprocess.Popen(["sudo", "tcpdump", "-lnni", card, "udp and net 198.51.100.0/24"], stdout=out, stderr=subprocess.DEVNULL)
        try:
            time.sleep(3)
            send()
            time.sleep(2)
        finally:
            e.run(["sudo", "pkill", "tcpdump"], 20)
            dump.wait(20)
    return seen.read_text()


def changes(e, c, device_id):
    """mac-root-response in the mode changes: what the review of the isolation
    changed, once each."""
    left = e.run(["sudo", "sh", "-c", "ls /var/root/Library/Preferences/sk.neode.NeoDesk-*/ ; grep -h nd-allowed-server /var/root/Library/Preferences/sk.neode.NeoDesk-*/*2.toml"], 30)[1]
    e.check("c: the install left no half of the person's settings with root's", "2.import" not in left and "2.toml" in left, left[-600:])
    installer_killed(e)
    e.check("c: the Mac lists isolation", bool(capable(e, device_id, "response_isolate_v1", 240)))
    outside = e.OUTSIDE_ADDR

    def rules_of_others(action_id):
        done, _ = e.response_wait(c, device_id, action_id, seconds=15)
        e.check("c: the device reports the isolation done", bool(done) and done.get("status") == "done", done)
        e.info("c: who has DHCP's port", e.run(["sudo", "lsof", "-nP", "-iUDP:68"], 30)[1][-300:])
        # The call returns either way, only the network card shows what left
        left = left_the_mac(e, lambda: (e.run(["python3", "-c", SEND, "198.51.100.21"], 20), e.run(["sudo", "python3", "-c", SEND, "198.51.100.22"], 20)))
        e.check("c: a person's program gets nothing out on DHCP's port", "198.51.100.22" in left and "198.51.100.21" not in left, left[-300:])
        e.check("c: root's does, as macOS's DHCP client", "198.51.100.22" in left, left[-300:])
        # Another product puts a rule before ours
        other = e.WORK / "pf.conf"
        lines = Path("/etc/pf.conf").read_text().splitlines()
        at = next(n for n, line in enumerate(lines) if line.startswith("anchor "))
        other.write_text("\n".join([*lines[:at], "pass quick proto tcp to 198.51.100.9", *lines[at:]]) + "\n")
        e.run(["sudo", "pfctl", "-f", str(other)], 30)
        said = e.wait_for(lambda: (lambda r: r if r and r.get("outcome") == "failed" and not r.get("isolated") else None)(e.report_of(c, device_id)), 90, 3)
        e.check("c: with another product's rule before ours the console says it failed", bool(said), e.report_of(c, device_id))
        e.run(["sudo", "pfctl", "-f", "/etc/pf.conf"], 30)
        back = e.wait_for(lambda: (lambda r: r if r and r.get("isolated") else None)(e.report_of(c, device_id)), 120, 3)
        e.check("c: without it the isolation is in force again", bool(back) and isolated_rules(e) and not reaches(outside, 443), e.report_of(c, device_id))
        e.run(["sudo", "pfctl", "-f", str(other)], 30)
        time.sleep(25)
        e.response_post(c, device_id, {"action": "release"})
        e.check("c: a release takes the rules away then too", bool(e.wait_for(lambda: not isolated_rules(e), 90, 2)), anchor(e)[-200:])
        e.run(["sudo", "pfctl", "-f", "/etc/pf.conf"], 30)

    isolate(e, c, device_id, outside, "others", rules_of_others)

    def without_the_service(action_id):
        e.response_wait(c, device_id, action_id, seconds=15)
        e.run(["sudo", "launchctl", "bootout", e.mac_daemon_label()], 30)
        time.sleep(3)
        code, out = e.run(["sudo", str(e.MAC_BIN), "--release-response"], 30)
        e.check("c: root releases it while the service doesn't run", "Released" in out and not isolated_rules(e), f"exit {code} {out.strip()[-200:]}")
        e.run(["sudo", "launchctl", "bootstrap", "system", str(e.MAC_OWN_PLIST)], 30)
        time.sleep(20)
        e.check("c: and the service doesn't bring it back", e.mac_daemon_state()[0] == "running" and not isolated_rules(e), (e.mac_daemon_state(), anchor(e)[-200:]))

    isolate(e, c, device_id, outside, "offline", without_the_service)
    done = e.response_run(c, device_id, "c: lock", {"action": "lock_screen"}, seconds=60)
    locked = "CGSSessionScreenIsLocked" in e.run(["ioreg", "-n", "Root", "-d1"], 30)[1]
    e.check("c: lock: the device reports it done, and macOS says the screen is locked", bool(done) and done.get("status") == "done" and locked, done)


PERSON = "ndperson"
# Keeps what the app hands to osascript, and runs nothing
RECORDER = """#!/bin/bash
[ $# -ge 5 ] || exec /usr/bin/osascript "$@"
printf '%s\\0' "$@" > "{to}"
exit 1
"""


def settings_of(path):
    """A settings file read as root, {} when it isn't there."""
    p = subprocess.run(["sudo", "cat", str(path)], capture_output=True, text=True, timeout=30)
    return tomllib.loads(p.stdout) if p.returncode == 0 else {}


def write_as(owner, path, text):
    subprocess.run(["sudo", "mkdir", "-p", str(path.parent)], check=True, timeout=30)
    subprocess.run(["sudo", "tee", str(path)], input=text, text=True, check=True, stdout=subprocess.DEVNULL, timeout=30)
    subprocess.run(["sudo", "chown", "-R", owner, str(path.parent)], check=True, timeout=30)


def install_from_the_app(e):
    """The install as the app starts it, with the settings of a person who is no
    administrator: the app's own call of osascript, run as root because nobody
    types a password here. Only the settings folder is another one."""
    e.run(["sudo", str(e.MAC_BIN), "--uninstall-service"], 300)
    # The runner's own app would bring its settings to the new service
    e.run(["sudo", "pkill", "-f", "MacOS/[N]eoDesk Companion"], 30)
    tools, call = e.WORK / "recorder", e.WORK / "osascript-call"
    tools.mkdir(exist_ok=True)
    (tools / "osascript").write_text(RECORDER.format(to=call))
    (tools / "osascript").chmod(0o755)
    code, out = e.run(["sudo", "env", f"PATH={tools}:{os.environ['PATH']}", str(e.MAC_BIN), "--install-service"], 300)
    recorded = subprocess.run(["sudo", "cat", str(call)], capture_output=True, text=True, timeout=30).stdout.split("\0")[:-1]
    if not e.check("i: the app hands the install to osascript", len(recorded) == 5 and "--take-settings" in recorded[1], f"exit {code} {out.strip()[-200:]} {len(recorded)}"):
        return
    folder = Path(recorded[4]).name
    root_folder = Path("/var/root/Library/Preferences") / folder
    root_file = root_folder / f"{APP_NAME}2.toml"
    e.run(["sudo", "mv", str(root_folder), f"{root_folder}.before"], 30)

    for key, value in {"UniqueID": "577", "PrimaryGroupID": "20", "UserShell": "/usr/bin/false", "NFSHomeDirectory": f"/Users/{PERSON}"}.items():
        e.run(["sudo", "dscl", ".", "-create", f"/Users/{PERSON}", key, value], 30)
    member = e.run(["dseditgroup", "-o", "checkmember", "-m", PERSON, "admin"], 30)
    e.check("i: the person is no administrator", member[0] != 0 and e.run(["id", "-un", "577"], 30)[1].strip() == PERSON, member[1].strip()[-160:])
    person_file = Path("/Users") / PERSON / "Library/Preferences" / folder / f"{APP_NAME}2.toml"

    def settings(host):
        return f"""rendezvous_server = "{host}:21116"

[ options ]
custom-rendezvous-server = "{host}"
api-server = "https://{host}"
key = "e2e-key-of-{host}"
"nd-allowed-server" = "e2e-key-of-{host}"
"""

    def install(host, what, expected):
        write_as(PERSON, person_file.with_name(f"{APP_NAME}.toml"), 'salt = "e2e"\n')
        write_as(PERSON, person_file, settings(host))
        code, out = e.run(["sudo", "/usr/bin/osascript", *recorded[:4], str(person_file.parent)], 300)
        e.check(f"i: {what}: the install ends well", code == 0, f"exit {code} {out.strip()[-300:]}")
        # Also what the service itself does with them at its start
        time.sleep(15)
        found = settings_of(root_file).get("options") or {}
        shown = {k: found.get(k) for k in ("custom-rendezvous-server", "api-server", "key", "nd-allowed-server")}
        e.check(f"i: {what}: root's settings name {expected}", shown["custom-rendezvous-server"] == expected and shown["api-server"] == f"https://{expected}" and shown["key"] == f"e2e-key-of-{expected}", shown)
        e.check(f"i: {what}: no server counts as allowed by an administrator", shown["nd-allowed-server"] == "none", shown)
        e.check(f"i: {what}: the file is root's alone", stat(root_file) == "root wheel 600", stat(root_file))
        left = e.run(["sudo", "ls", str(root_folder)], 30)[1].split("\n")
        e.check(f"i: {what}: no copy is left", not any(name.endswith(".import") for name in left) and any(name.endswith("2.toml") for name in left), left)
        e.check(f"i: {what}: the service runs, and from root's copy", e.mac_daemon_state()[0] == "running" and str(COPY) in str(e.mac_daemon_state()), e.mac_daemon_state())

    install("192.0.2.1", "root has no settings yet", "192.0.2.1")
    install("192.0.2.2", "root has settings", "192.0.2.1")


def audit_on(e, c, prefix):
    e.info(f"{prefix}: --option nd-audit-file Y", e.mac_app("--option", "nd-audit-file", "Y"))


class Forward(http.server.BaseHTTPRequestHandler):
    """A proxy that works, since the app itself may go through it."""

    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        host, _, port = self.path.rpartition(":")
        try:
            there_ = socket.create_connection((host, int(port)), 20)
        except OSError:
            return self.send_error(502)
        self.send_response(200)
        self.end_headers()

        def pump(a, b):
            try:
                while data := a.recv(65536):
                    b.sendall(data)
            except OSError:
                pass
            finally:
                for end in (a, b):
                    try:
                        end.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        other = threading.Thread(target=pump, args=(there_, self.connection), daemon=True)
        other.start()
        pump(self.connection, there_)
        other.join(5)
        self.close_connection = True

    def relay(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection", "proxy-connection", "content-length")}
        request = urllib.request.Request(self.path, body, headers, method=self.command)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as r:
                status, kind, answer = r.status, r.headers.get("Content-Type", ""), r.read()
        except urllib.error.HTTPError as err:
            status, kind, answer = err.code, err.headers.get("Content-Type", ""), err.read()
        except OSError:
            return self.send_error(502)
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = do_PUT = do_DELETE = relay


def network(e):
    """DNS servers and both web proxies of every network service, as macOS says."""
    services = [line for line in e.run(["networksetup", "-listallnetworkservices"], 30)[1].splitlines()[1:] if line and not line.startswith("*")]

    def proxy(kind, service):
        said = dict(line.split(": ", 1) for line in e.run(["networksetup", kind, service], 30)[1].splitlines() if ": " in line)
        return f"{said.get('Server', '')}:{said.get('Port', '')}" if said.get("Enabled") == "Yes" else "off"

    return {s: {"dns": [ip for ip in e.run(["networksetup", "-getdnsservers", s], 30)[1].split() if re.fullmatch(r"[0-9a-fA-F.:]+", ip) and not ip.isalpha()],
                "web": proxy("-getwebproxy", s), "secure": proxy("-getsecurewebproxy", s)} for s in services}


def resources(e, c, device_id):
    """neo-stk/neodesk-client#646: the service sets up the console's resources
    for a Mac whose person is signed in. Of the five kinds a Mac takes the DNS
    servers and the proxy, and says so for the others."""
    prefix = "f"
    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Forward)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    address = f"127.0.0.1:{proxy.server_address[1]}"
    before = network(e)
    e.info(f"{prefix}: the Mac's own network settings", json.dumps(before))
    org = e.device_org(prefix, device_id)
    if not org:
        return
    wanted = {"dns": "8.8.8.8, 9.9.9.9", "proxy": address, "printer": "10.99.1.2", "network_drive": "\\\\10.99.1.2\\share", "vpn": "10.99.1.4"}
    for kind, target in wanted.items():
        status, answer = e.api_json("POST", f"/api/fleet/resources/{org}", {"name": f"E2E {kind}", "type": kind, "address": target, "scope": "org"})
        e.check(f"{prefix}: the console takes the resource {kind}", status in (200, 201), f"HTTP {status} {str(answer)[:200]}")

    def listed():
        return {r["type"]: r for r in e.api_json("GET", f"/api/fleet/resources/{org}")[1].get("resources") or []}

    def has(now):
        # A second card can come up during the run: one service is enough
        return any(s["dns"] == ["8.8.8.8", "9.9.9.9"] and s["web"] == s["secure"] == address for s in now.values())

    began = time.time()
    answered = lambda: (lambda r: r.get("dns", {}).get("applied") == 1 and r.get("vpn", {}).get("unsupported") == 1)(listed())  # noqa: E731
    # The server looks at a computer's resources every five minutes
    e.wait_for(lambda: answered() and has(network(e)), 420, 5)
    now, rows = network(e), listed()
    e.info(f"{prefix}: seconds until they were set up", f"{time.time() - began:.0f}")
    e.check(f"{prefix}: the console's DNS servers and proxy are set, with the person signed in", has(now), json.dumps(now))
    for kind in wanted:
        counts = {n: rows.get(kind, {}).get(n) or 0 for n in ("devices", "applied", "unsupported", "waiting")}
        works = kind in ("dns", "proxy")
        e.check(f"{prefix}: the console says that the Mac {'has' if works else 'can not have'} the {kind}", counts == {"devices": 1, "applied": int(works), "unsupported": int(not works), "waiting": 0}, counts)
    e.info(f"{prefix}: the service's lines", root_says(e, "root channel|fleet")[-6:])
    uninstalled(e, prefix)
    after = e.wait_for(lambda: (lambda n: n if not any(s["dns"] == ["8.8.8.8", "9.9.9.9"] or address in (s["web"], s["secure"]) for s in n.values()) else None)(network(e)), 30, 3)
    e.check(f"{prefix}: with the service they go, and the Mac has its own again", bool(after) and all(after.get(s) == was for s, was in before.items()), f"{json.dumps(after or network(e))} before {json.dumps(before)}")


def main_part(e, c, part):
    prefix = "a"
    device_id = None
    manager = None
    if part == "mac-root-wazuh":
        # The VM and the manager take a quarter of an hour: beside the rest
        address = e.runner_address()
        manager = ThreadPoolExecutor(1).submit(manager_up, e, address)
    with e.section("a: the Companion joins and root pairs its service (neo-stk/neodesk#885)"):
        device_id = install(e, c, prefix)
    if not device_id:
        return
    if part == "mac-root":
        with e.section("a: administrator tasks through the background service (neo-stk/neodesk#885)"):
            fleet(e, c, prefix, device_id)
            uninstalled(e, prefix)
        return
    pair(e, prefix, e.API)
    approve(e, c, prefix, device_id)
    if not e.check(f"{prefix}: the service works for its server", bool(capable(e, device_id, "root_channel_v1", 300)), root_says(e, "root channel")[-5:]):
        return stopped(e, prefix)
    if part == "mac-root-resources":
        with e.section("f: the console's DNS servers and proxy on macOS (neo-stk/neodesk-client#646)"):
            resources(e, c, device_id)
    elif part == "mac-root-wazuh":
        with e.section("w: the Wazuh agent on macOS (neo-stk/neodesk#949)"):
            wazuh(e, c, device_id, address, manager)
    else:
        with e.section("r: isolation, lock and message on macOS (neo-stk/neodesk#977)"):
            audit_on(e, c, "r")
            (changes if os.environ.get("E2E_MODE") == "changes" else response)(e, c, device_id)
        if os.environ.get("E2E_MODE") == "changes":
            with e.section("i: the install as the app starts it (neo-stk/neodesk#885)"):
                install_from_the_app(e)
