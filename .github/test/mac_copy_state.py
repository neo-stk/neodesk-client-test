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
        return stat, [p for p in processes(name) if p.split(None, 2)[2] == program]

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
    # A release that doesn't know the copy leaves the one of a try it took
    # back. That version failed already, so it is nothing to go back to: the
    # next update has no trial (neo-stk/neodesk-client#475)
    beside = lambda: beside_copy(name)  # noqa: E731
    kept = f".{name}.before"
    check(f"{prefix}: beside the copy lies at most the one before it, and nothing is on trial", beside() in ([], [kept]), beside())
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


def beside_copy(name):
    return sorted(f for f in sh("sudo", "ls", "-A", copy_folder(name))[1].split("\n")[:-1] if f != f"{name}.app")


def trial_ends(check, info, prefix, name):
    """An update over an existing copy: on trial with the one before kept,
    and through after five minutes. The one before goes 15 minutes after the
    service started. A build from before #462 has no trial."""
    began, start = beside_copy(name), time.monotonic()
    if not began:
        info(f"{prefix}: no trial")
        return
    check(f"{prefix}: the new version is on trial and the one before is kept", began == [f".{name}.before", ".trial"], began)
    for what, gone, seconds in (("the trial ends well", ".trial", 480), ("the one before goes after it", f".{name}.before", 1000)):
        while gone in beside_copy(name) and time.monotonic() < start + seconds:
            time.sleep(10)
        check(f"{prefix}: {what}", gone not in beside_copy(name) and ".refused" not in beside_copy(name), f"{beside_copy(name)} after {time.monotonic() - start:.0f} s")


def on_trial(check, info, prefix, name, daemon, old_service, log, waited=lambda: None):
    """An update over an existing copy: the new version is on trial for five
    minutes. Until then the one before stays, and so does the program that
    looks after both. Meanwhile the silent update waits."""
    folder = copy_folder(name)
    program, starter = f"{folder / name}.app/Contents/MacOS/service", folder.parent / "service"
    beside = lambda: sorted(f for f in sh("sudo", "ls", "-A", folder)[1].split("\n")[:-1] if f != f"{name}.app")  # noqa: E731
    digest = lambda path: sh("sudo", "shasum", "-a", "256", path)[1].split(" ")[0]  # noqa: E731
    # Not the shell beside it, which looks after the trial
    service = lambda: [p for p in processes(name) if p.split(None, 2)[2] == program]  # noqa: E731
    first = service()
    check(f"{prefix}: launchd starts the service from the copy", started_by(daemon) == [str(starter), "--start", program], started_by(daemon))
    check(f"{prefix}: root's service runs from the copy", len(first) == 1 and first[0].split(None, 2)[1:] == ["root", program], first)
    check(f"{prefix}: the new version is on trial and the one before is kept", beside() == [f".{name}.before", ".trial"], beside())
    check(f"{prefix}: what launchd starts is still the version before", digest(starter) == old_service != digest(program), f"{digest(starter)} {old_service} {digest(program)}")
    waits, stays = "The version that runs is on trial, the update waits.", "runs well and stays"

    def said(what, seconds):
        until = time.monotonic() + seconds
        while not (lines := [line for line in log().splitlines() if what in line]) and time.monotonic() < until:
            time.sleep(5)
        return lines

    check(f"{prefix}: the silent update waits for the trial", said(waits, 150), log().splitlines()[-4:])
    waited()
    ended = said(stays, 480)
    check(f"{prefix}: the trial ends well", ended, ended[-1:] or log().splitlines()[-4:])
    time.sleep(20)
    check(f"{prefix}: the trial's note is gone, and the one before may stay a while", beside() in ([], [f".{name}.before"]), beside())
    check(f"{prefix}: what launchd starts is the new version now", digest(starter) == digest(program) != old_service, f"{digest(starter)} {digest(program)}")
    check(f"{prefix}: the service ran through", service() == first, f"{first} / {service()}")
    before = len(said(waits, 0))
    time.sleep(100)
    check(f"{prefix}: the silent update doesn't wait any more", len(said(waits, 0)) == before, log().splitlines()[-4:])


def loses_trial(check, info, prefix, name, daemon, old_service, log):
    """The service of a new version ends again and again during its trial: at
    the fourth start the one before runs again, and no update is tried for a
    day."""
    folder = copy_folder(name)
    program, starter = f"{folder / name}.app/Contents/MacOS/service", folder.parent / "service"
    digest = lambda path: sh("sudo", "shasum", "-a", "256", path)[1].split(" ")[0]  # noqa: E731
    pids = lambda: [p.split()[0] for p in processes(name) if p.split(None, 2)[2] == program]  # noqa: E731
    check(f"{prefix}: the new version is on trial and the one before is kept", beside_copy(name) == [f".{name}.before", ".trial"], beside_copy(name))
    check(f"{prefix}: the new version runs", digest(program) != old_service and len(pids()) == 1, pids())
    ended = 0
    while ".trial" in beside_copy(name) and ended < 6:
        now, until = pids(), time.monotonic() + 40
        for pid in now:
            sh("sudo", "kill", "-9", pid)
        ended += 1
        while (not pids() or pids() == now) and time.monotonic() < until:
            time.sleep(0.5)
        time.sleep(3)
    check(f"{prefix}: after three ends the one before is back", ended == 3 and beside_copy(name) == [".refused"], f"{ended} ends, {beside_copy(name)}")
    check(f"{prefix}: the version before runs", digest(program) == old_service == digest(starter), f"{old_service} {digest(program)} {digest(starter)}")
    first = pids()
    until, said = time.monotonic() + 150, []
    while not said and time.monotonic() < until:
        said = [line for line in log().splitlines() if "The last new version did not run well, no new try today." in line]
        time.sleep(5)
    check(f"{prefix}: no new try today", said, log().splitlines()[-4:])
    time.sleep(100)
    check(f"{prefix}: the version before runs on", len(first) == 1 and pids() == first and digest(program) == old_service, f"{first} {pids()}")
    check(f"{prefix}: launchd still starts the service from the copy", started_by(daemon) == [str(starter), "--start", program], started_by(daemon))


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
