"""The settings commands of an installed app right after its service
restarted (neodeskapp/neodesk#1251): --option, --password, --config,
--set-unlock-pin and --deploy --id each go out at once, before the app's
server process listens. Each must say it is done, the running app must have
the value, and it must still be there after one more restart.

An API stand-in on loopback says yes to --deploy, so nothing registers
anywhere. The app's server settings, ID and PIN are put back at the end; the
permanent password stays the one set here.

  settings_commands.py --app neodesk --restart "sudo systemctl restart neodesk"
      --settings "/root/.config/*/*2.toml" --out results.txt
"""
import argparse
import base64
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

p = argparse.ArgumentParser()
p.add_argument("--app", action="append", required=True, help="the command, one --app per word (sudo, then the program)")
p.add_argument("--restart", action="append", required=True, help="shell commands that restart the service and the server process, in order")
p.add_argument("--settings", required=True, help="glob of the service's *2.toml, for the unlock PIN")
p.add_argument("--sudo", action="store_true", help="read the settings file with sudo")
p.add_argument("--no-pin", action="store_true", help="NeoDesk Headless has no unlock PIN")
p.add_argument("--without-server", help="a shell command that stops the server process alone (macOS): then --option goes out with only the service running")
p.add_argument("--with-server", help="starts it again")
p.add_argument("--out", required=True)
p.add_argument("--label", default="settings commands")
a = p.parse_args()
failed = False


def record(kind, name, detail=""):
    global failed
    failed |= kind == "FAIL"
    line = f"{kind}\t{a.label}: {name}\t{' '.join(str(detail).split())[:400]}"
    print(line, flush=True)
    with open(a.out, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(name, ok, detail=""):
    record("PASS" if ok else "FAIL", name, detail)
    return ok


def app(*args, timeout=60):
    try:
        r = subprocess.run([*a.app, *args], capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return "timeout", ""
    return r.returncode, (r.stdout + r.stderr).strip()


def read(*args):
    lines = [line.strip() for line in app(*args)[1].splitlines() if line.strip()]
    return lines[-1] if lines else ""


def shell(command):
    if os.name == "nt":
        command = ["powershell", "-NoProfile", "-Command", command]
    r = subprocess.run(command, shell=os.name != "nt", capture_output=True, text=True, errors="replace", timeout=180)
    if r.returncode:
        record("INFO", "a restart command's exit", f"{r.returncode} {r.stdout} {r.stderr}")


def restart():
    for command in a.restart:
        shell(command)


def wait_for(test, seconds=60):
    until = time.time() + seconds
    while time.time() < until:
        if test():
            return True
        time.sleep(1)
    return False


def settings_text():
    if a.sudo:
        return subprocess.run(f"sudo sh -c {shlex.quote('cat ' + a.settings)}", shell=True, capture_output=True, text=True).stdout
    text = ""
    for path in glob.glob(a.settings):
        with open(path, encoding="utf-8", errors="replace") as f:
            text += f.read()
    return text


def pin_line():
    return bool(re.search(r"^unlock_pin *= *['\"]([^'\"]+)['\"]", settings_text(), re.M))


class Yes(BaseHTTPRequestHandler):
    """POST /api/devices/deploy answers OK, everything else {}."""

    def answer(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"result": "OK"} if self.path.endswith("/api/devices/deploy") else {}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = answer

    def log_message(self, *args):
        pass


def after_restart(name, args, has, said="Done."):
    """One command right after a restart, then the value in the running app,
    a few seconds later still, and after another restart."""
    restart()
    started = time.time()
    code, out = app(*args)
    took = f"exit {code}, {time.time() - started:.1f} s: {out}"
    ok = check(f"{name} right after a restart is done", code == 0 and said in out, took)
    ok &= check(f"{name}: the running app has it", wait_for(has, 30))
    time.sleep(6)
    ok &= check(f"{name}: and keeps it", has())
    restart()
    time.sleep(12)
    ok &= check(f"{name}: also after the next restart", wait_for(has, 30))
    return ok


api = ThreadingHTTPServer(("127.0.0.1", 0), Yes)
threading.Thread(target=api.serve_forever, daemon=True).start()
key = base64.b64encode(bytes(range(32))).decode()
want = {"custom-rendezvous-server": "127.0.0.1:39991", "key": key,
        "api-server": f"http://127.0.0.1:{api.server_port}", "relay-server": "127.0.0.1:39993"}

wait_for(lambda: read("--get-id"), 60)
before = {name: read("--option", name) for name in want}
old_id = read("--get-id")
record("INFO", "before", f"ID {old_id}, servers set: {[name for name, value in before.items() if value]}")

# A build from before that change says nothing when --option sets a value.
# One that hangs or crashes says nothing either, and is a failure
code, out = app("--option", "enable-lan-discovery", "Y")
if not check("--option ends without an error", code == 0, f"exit {code}: {out}"):
    sys.exit(1)
if out == "":
    record("INFO", "not checked", "this build is from before neodesk-client#369")
    sys.exit(0)

after_restart("--option", ["--option", "enable-lan-discovery", "N"], lambda: read("--option", "enable-lan-discovery") == "N")
code, out = app("--option", "enable-lan-discovery", "")
check("--option clears an option", code == 0 and read("--option", "enable-lan-discovery") != "N", f"exit {code}: {out}")

if a.without_server:
    # Nobody signed in: only the root service runs
    shell(a.without_server)
    time.sleep(3)
    code, out = app("--option", "enable-audio", "N")
    check("--option with only the service running is done", code == 0 and "Done." in out, f"exit {code}: {out}")
    shell(a.with_server)
    time.sleep(10)
    check("--option with only the service running: the server process starts with it",
          wait_for(lambda: read("--option", "enable-audio") == "N", 30), read("--option", "enable-audio"))
    app("--option", "enable-audio", "")

restart()
code, out = app("--password", "Nd-e2e-Passw0rd")
check("--password right after a restart is done", code == 0 and "Done." in out, f"exit {code}: {out}")

after_restart("--config", ["--config", f"host={want['custom-rendezvous-server']},key={key},api={want['api-server']},relay={want['relay-server']}"],
              lambda: all(read("--option", name) == value for name, value in want.items()))

if not a.no_pin:
    app("--set-unlock-pin", "")
    check("--set-unlock-pin: the service's settings file is there and holds no PIN before", wait_for(lambda: settings_text() and not pin_line(), 10), a.settings)
    after_restart("--set-unlock-pin", ["--set-unlock-pin", "2468"], pin_line)
    app("--set-unlock-pin", "")

new_id = "ndcli-test1"
after_restart("--deploy --id", ["--deploy", "--token", "e2e", "--id", new_id], lambda: read("--get-id") == new_id, "Device deployed.")

# Back to what the computer had
if old_id and old_id != new_id:
    code, out = app("--deploy", "--token", "e2e", "--id", old_id)
    check("the computer has its ID again", read("--get-id") == old_id, f"exit {code}: {out}")
for name, value in before.items():
    app("--option", name, value)
check("the computer has its servers again", all(read("--option", name) == value for name, value in before.items()))
sys.exit(1 if failed else 0)
