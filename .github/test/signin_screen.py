"""NeoDesk Desktop on Linux while nobody is signed in, and auto login
(console_e2e.py, part linux-login; neodesk-client#408, #386).

LightDM's login screen is up. A session gets the screen, but no files and no
terminal; a fleet task waits until somebody signs in. A caller with the
person's saved password then signs them in, and types nothing into a desktop
that is open already.

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import json
import random
import re
import subprocess
import time
from pathlib import Path

APP = "/usr/share/neodesk/neodesk"
# The app's own logs: the person's, the login screen's and the caller's
LOGS = "sudo sh -c 'cat /home/*/.local/share/logs/*/*/*.log /home/*/.local/share/logs/*/*.log /var/lib/lightdm/.local/share/logs/*/*/*.log /root/caller/.local/share/logs/*/*/*.log /root/caller/.local/share/logs/*/*.log 2>/dev/null'"
DONE = ("success", "ok", "failed", "timeout", "cancelled", "completed", "permission_denied", "refused", "error", "unsupported", "skipped")


def logged(e, pattern):
    """How often the app wrote a line like this."""
    return int(e.sh(f"{LOGS} | grep -cE '{pattern}'")[1].strip().splitlines()[-1] or 0)


def prepare_caller(e, screen):
    """A screen and a home of its own for the caller; it needs to know the
    server and asks nobody else here. Returns its settings folder."""
    e.sh(f"sudo mkdir -p /root/caller; Xvfb {screen} -screen 0 1280x800x24 >/dev/null 2>&1 &")
    time.sleep(3)
    folder = "/root/caller/.config/neodeskdesktop"
    settings = {"custom-rendezvous-server": "127.0.0.1", "relay-server": "127.0.0.1", "api-server": e.API, "key": e.server_key(), "allow-auto-update": "N"}
    subprocess.run(["sudo", "sh", "-c", f"mkdir -p '{folder}/peers' && cat > '{folder}/NeoDesk Desktop2.toml'"], text=True, check=True,
                   input="[options]\n" + "".join(f"{k} = '{v}'\n" for k, v in settings.items()))
    return folder


def start_caller(screen, mode, device_id, *more, app=APP):
    """NeoDesk Desktop as a caller on that screen."""
    return subprocess.Popen(["sudo", "env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "HOME=/root/caller", f"DISPLAY={screen}", "LIBGL_ALWAYS_SOFTWARE=1",
                             "dbus-run-session", app, mode, device_id, *more], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_caller(e, proc, mode, app=APP):
    e.sh(f"sudo pkill -f '^{app} {mode}'; true")
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        proc.kill()


def caller(e, screen, mode, device_id, password, test, seconds=60, keep=0):
    """What test() gives once it holds, while a caller is in."""
    proc = start_caller(screen, mode, device_id, "--password", password)
    try:
        got = e.wait_for(test, seconds, 1)
        time.sleep(keep)
        return got
    finally:
        stop_caller(e, proc, mode)


def task_state(c, device_id, task_id):
    _, output = c.json("GET", f"/api/panel/fleet/tasks/{task_id}/output")
    return next((r for r in output.get("runs") or [] if r.get("device_id") == device_id), {})


def main(e, c, device_id, password):
    screen = ":88"
    folder = prepare_caller(e, screen)
    person_password = f"Nd-e2e-{random.randrange(10**8, 10**9)}"
    subprocess.run(["sudo", "chpasswd"], input=f"{e.LINUX_PERSON}:{person_password}\n", text=True, check=True, stdout=subprocess.DEVNULL)

    opened = "Connection opened from|#[0-9]+ Connection opened"
    # A refusal goes to the caller only. The log has the session closed from
    # this side; one the caller leaves is "Reset by the peer".
    refused = "Connection closed: End"

    # A session on the open desktop first, so a refusal later isn't the lab's
    before, base = logged(e, opened), logged(e, refused)
    files = caller(e, screen, "--file-transfer", device_id, password, lambda: logged(e, opened) > before, 60, 8)
    if not e.check("l: a file transfer reaches the open desktop", bool(files), files):
        return
    e.check("l: and stays open", logged(e, refused) == base, logged(e, refused) - base)

    # Auto login goes only with Lock after session end. The app seals the
    # password it keeps; a plain value is read as one from before. An entry
    # that doesn't name the computer's system is removed.
    kept = subprocess.run(["sudo", "tee", f"{folder}/peers/{device_id}.toml"], text=True, stdout=subprocess.DEVNULL,
                          input=f"lock_after_session_end = true\n[options]\nos-password = '{person_password}'\nauto-login = 'Y'\n[info]\nplatform = 'Linux'\n")
    e.info("l: the caller keeps the person's password", kept.returncode)
    # An open desktop: a window with the focus notes every key it gets
    e.sh("command -v xev || sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq x11-utils")
    e.sh(f"sudo -u {e.LINUX_PERSON} env DISPLAY=:0 XAUTHORITY=/home/{e.LINUX_PERSON}/.Xauthority sh -c 'nohup xev -event keyboard > /tmp/nd-keys.txt 2>&1 &'")
    time.sleep(3)
    typed = lambda: int(e.sh("grep -c KeyPress /tmp/nd-keys.txt")[1].strip().splitlines()[-1] or 0)  # noqa: E731
    e.check("l: a window on the desktop notes keys", bool(e.sh("pgrep -x xev")[1].strip()))
    keys, sessions = typed(), logged(e, opened)
    caller(e, screen, "--connect", device_id, password, lambda: logged(e, opened) > sessions, 60, 12)
    e.check("l: a session with auto login reaches the open desktop", logged(e, opened) > sessions, logged(e, opened) - sessions)
    e.check("l: the caller had a password to type and left it", logged(e, "Auto login skipped, the device is at an open desktop") > 0)
    # Lock after session end presses Super+L there once the session is over
    names = re.findall(r"KeyPress event.*?keysym 0x[0-9a-f]+, (\w+)", Path("/tmp/nd-keys.txt").read_text(encoding="utf-8", errors="replace"), re.S)[keys:]
    e.check("l: nothing is typed into the open desktop but the lock at the end", names in ([], ["Super_L", "l"], ["Super_L", "L"]), names if len(names) < 4 else f"{len(names)} keys")

    # The login window offers whoever signed in there last; without anybody
    # it's an account of the runner's
    state = "/var/lib/lightdm/.cache/lightdm-gtk-greeter"
    e.sh(f"sudo mkdir -p {state}; printf '[greeter]\\nlast-user={e.LINUX_PERSON}\\n' | sudo tee {state}/state; sudo chown -R lightdm: /var/lib/lightdm/.cache")
    shown, out = e.desktop_session("greeter")
    e.check("l: the login screen is the active session", shown, out)
    e.sh(f"sudo loginctl terminate-user {e.LINUX_PERSON}; true")
    marked = e.wait_for(lambda: [line for line in e.linux_servers() if line.endswith("--logind-session=")], 60, 2)
    e.check("l: nobody is signed in, and the service's --server is the login screen's", bool(marked), e.linux_servers())
    time.sleep(15)

    report = e.viewer_session(device_id, password, "login-screen")
    e.check("l: a session shows the login screen", bool(report.get("frame")), report.get("notes", [])[-3:])
    for mode, what in (("--file-transfer", "a file transfer"), ("--terminal", "a terminal")):
        before, sessions = logged(e, refused), logged(e, opened)
        def turned_away():
            if logged(e, refused) <= before:
                return False
            time.sleep(2)
            picture = e.OUT / f"login-screen{mode}.png"
            e.sh(f"sudo import -display {screen} -window root '{picture}' && sudo chmod a+r '{picture}'")
            return True
        got = caller(e, screen, mode, device_id, password, turned_away, 60)
        e.check(f"l: the computer refuses {what} while nobody is signed in", bool(got) and logged(e, opened) > sessions,
                f"{logged(e, opened) - sessions} opened, {logged(e, refused) - before} closed by the computer")
    e.check("l: no shell was opened", not e.linux_shells(), e.linux_shells())

    status, answer = c.json("POST", "/api/panel/fleet/tasks", {"name": "E2E waits for a person", "type": "script", "targets": device_id, "schedule_type": "immediate",
                                                               "schedule_value": "", "script": "echo somebody-is-in", "retries": 0, "timeout_seconds": 60})
    task_id = answer.get("id")
    e.check("l: the console takes a task", status == 201 and bool(task_id), f"HTTP {status} {json.dumps(answer)[:200]}")
    time.sleep(45)
    state = task_state(c, device_id, task_id)
    e.check("l: the task waits while nobody is signed in", state.get("status") not in DONE, state.get("status"))

    # Auto login
    active = lambda: re.search(rf"Name={e.LINUX_PERSON} .*Active=yes|Active=yes .*Name={e.LINUX_PERSON} ", e.desktop_session("sessions")[1])  # noqa: E731
    e.check("l: the person isn't signed in before", not active())
    began = time.time()
    def signed_in_yet():
        name = e.OUT / f"auto-login-{int(time.time() - began):02d}.png"
        if time.time() - began < 16:
            e.sh(f"sudo import -display {screen} -window root '{name}' && sudo chmod a+r '{name}'")
        return active()
    signed_in = caller(e, screen, "--connect", device_id, password, signed_in_yet, 90, 5)
    e.check("l: auto login signs the person in at the login screen", bool(signed_in), e.desktop_session("sessions")[1][-400:])
    done = e.wait_for(lambda: (lambda r: r if r.get("status") in DONE else None)(task_state(c, device_id, task_id)), 240, 3) or task_state(c, device_id, task_id)
    e.check("l: the task runs once somebody is signed in", "somebody-is-in" in json.dumps(done), json.dumps(done)[:300])
