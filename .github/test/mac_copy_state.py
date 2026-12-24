"""The copy of the app the macOS background service runs from, as an update
leaves it (test repo only). Used by mac_release_update.py for Desktop and
console_e2e.py for the Companion."""

import plistlib
import re
import subprocess
import threading
import time
from pathlib import Path


def sh(*args, timeout=120):
    p = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + p.stderr


def copy_folder(name):
    return Path("/Library/Application Support") / name / "Applications"


def has_copy(app):
    """Whether this build's service runs from a copy: such a build names its
    whole version in its Info.plist."""
    try:
        return "NDVersion" in plistlib.loads((Path(app) / "Contents" / "Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return False


def started_by(plist):
    """The command a launchd file starts."""
    _, out = sh("sudo", "plutil", "-extract", "ProgramArguments", "json", "-o", "-", plist)
    return re.findall(r'"((?:[^"\\]|\\.)*)"', out.replace("\\/", "/"))


def processes(name):
    _, out = sh("ps", "-axo", "pid=,user=,command=")
    return [line.strip() for line in out.splitlines() if f"{name}.app/Contents/MacOS/" in line and "sudo " not in line]


def after_update(check, info, prefix, name, daemon, agent, settle=False):
    """The service runs from the copy, the person's app from /Applications,
    and for two minutes nothing goes on changing. settle: waits until the
    service has removed the copy the update replaced (15 minutes)."""
    copy = copy_folder(name) / f"{name}.app"
    program = f"{copy}/Contents/MacOS/service"
    # A small program outside the copy, which becomes the service in it
    starter = copy_folder(name).parent / "service"
    check(f"{prefix}: launchd starts the service from the copy", started_by(daemon) == [str(starter), "--start", program], started_by(daemon))
    _, rights = sh("stat", "-f", "%Su %Lp", starter)
    code, out = sh("sudo", "cmp", starter, program)
    check(f"{prefix}: what launchd starts is the copy's service, and only root can change it", code == 0 and rights.split() == ["root", "755"], f"{rights} {out}")
    check(f"{prefix}: launchd starts the agent from the copy", started_by(agent) == [program, "--agent"], started_by(agent))

    def state():
        _, stat = sh("stat", "-f", "%m %N", daemon, agent, copy, starter)
        return stat, [p for p in processes(name) if p.endswith("/service")]

    before = state()
    check(f"{prefix}: root's service runs from the copy", len(before[1]) == 1 and before[1][0].split(None, 2)[1:] == ["root", program], before[1])
    server = [p.split(None, 2) for p in processes(name) if p.endswith("--server")]
    check(f"{prefix}: the person's app runs from /Applications",
          any(p[1] != "root" and p[2].startswith(f"/Applications/{name}.app/") for p in server), server)
    code, out = sh("sudo", "codesign", "--verify", "--deep", "--strict", copy, timeout=300)
    check(f"{prefix}: the copy's signature verifies", code == 0, out[-300:])
    code, out = sh("sudo", "diff", "-r", f"/Applications/{name}.app", copy, timeout=300)
    check(f"{prefix}: the copy is the installed app", code == 0, out[-300:])
    _, others = sh("sudo", "find", copy_folder(name), "(", "-not", "-user", "root", "-o", "-perm", "+022", ")", "-not", "-type", "l")
    check(f"{prefix}: only root can change the copy", not others.strip(), others[-300:])
    # An update that was taken back before left a copy. The scripts of 1.6.1
    # and 1.0.1 don't know it, so the service removes what replaced it
    beside = lambda: [f for f in sh("sudo", "ls", "-A", copy_folder(name))[1].split("\n")[:-1] if f != f"{name}.app"]  # noqa: E731
    check(f"{prefix}: beside the copy lies at most the one before it", beside() in ([], [f".{name}.before"]), beside())
    time.sleep(130)
    now = state()
    check(f"{prefix}: two minutes later the service and the launchd files are the same", now == before, f"{before} / {now}")
    label = Path(daemon).stem
    _, disabled = sh("sudo", "launchctl", "print-disabled", "system")
    line = [entry.strip() for entry in disabled.splitlines() if f'"{label}"' in entry]
    check(f"{prefix}: the service starts with the Mac", not any(entry.endswith(("disabled", "true")) for entry in line), line)
    if settle:
        until = time.monotonic() + 960
        while beside() and time.monotonic() < until:
            time.sleep(15)
        check(f"{prefix}: the service removes the copy before it within 15 minutes", not beside() and state() == before, beside())


def after_way_back(check, info, prefix, name, daemon, agent):
    """A release from before the copy came back: launchd starts it from
    /Applications, and nothing runs from a copy the update made."""
    for what, plist in (("service", daemon), ("agent", agent)):
        command = started_by(plist)
        check(f"{prefix}: launchd starts the {what} from /Applications again", bool(command) and command[0].startswith(f"/Applications/{name}.app/"), command)
    time.sleep(20)
    from_copy = [p for p in processes(name) if str(copy_folder(name)) in p]
    check(f"{prefix}: nothing runs from the copy", not from_copy, from_copy)
    _, left = sh("sudo", "ls", "-A", copy_folder(name))
    info(f"{prefix}: what lies in the copy's folder", left.split("\n")[:-1])


class PlistTimer:
    """How long each `service --write-plists` of an update runs. The scripts
    of 1.6.1 and 1.0.1 end it after 60 seconds."""

    def __init__(self):
        self.stop, self.runs = threading.Event(), {}
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        while not self.stop.is_set():
            # ps shows the arguments of root's processes, pgrep may not
            _, out = sh("ps", "-axo", "pid=,command=")
            for pid in re.findall(r"^\s*(\d+) /.*/Contents/MacOS/service --write-plists\s*$", out, re.M):
                first, _ = self.runs.get(pid, (time.monotonic(), 0))
                self.runs[pid] = (first, time.monotonic())
            time.sleep(0.05)

    def end(self):
        self.stop.set()
        self.thread.join()
        return [round(last - first, 1) for first, last in self.runs.values()]
