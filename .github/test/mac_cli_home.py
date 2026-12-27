#!/usr/bin/env python3
"""Where a settings command of NeoDesk Desktop on macOS writes while nothing of
the app runs, when sudo leaves it the home of the person who called it (test
repo only).

1. The app installs its service. Which settings files launchd's daemon opens
   while it starts, and where a change to the running service is written.
2. The service and the person's server process stop. The person, an
   administrator, runs: sudo "NeoDesk Desktop" --option <name> <value>
3. Which file has the value, whether the person's settings files are byte for
   byte the same, and what the service says once it runs again.

KEEPS=root: the value goes to the service's own file, the person's stay as they
are. KEEPS=person: a build from before that, which writes the person's file.

Env: DMG, KEEPS, OUT. Needs PyNaCl (mac_profile.py).
"""

import hashlib
import os
import pwd
import re
import subprocess
import sys
import time
from pathlib import Path

from mac_profile import AGENT, DAEMON, NEW, SERVICE, Profile, install, put_app, sh, wait_for

NAME, VALUE = "nd-home-test", "yes"
PROGRAM = Path(f"/Applications/{NEW}.app/Contents/MacOS/{NEW}")
OUT, KEEPS = Path(os.environ["OUT"]), os.environ["KEEPS"]
failures = []


def record(state, name, detail=""):
    line = f"{state}\t{name}\t{' '.join(str(detail).split())}"
    print(line, flush=True)
    with (OUT / "results.txt").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(name, ok, detail=""):
    record("PASS" if ok else "FAIL", name, detail)
    if not ok:
        failures.append(name)
    return bool(ok)


def info(name, detail=""):
    record("INFO", name, detail)


def option(name, *value):
    """The settings command, with the home sudo leaves."""
    code, out = sh("sudo", PROGRAM, "--option", name, *value)
    return code, out.strip()


def shown(name):
    lines = option(name)[1].splitlines()
    return lines[-1].strip() if lines else ""


def files(folder):
    """Every file below the folder, with its bytes as a hash."""
    _, out = sh("sudo", "find", folder, "-type", "f", "-exec", "shasum", "-a", "256", "{}", "+")
    return {str(Path(line[66:]).relative_to(folder)): line[:64] for line in out.splitlines() if re.match(r"[0-9a-f]{64}  ", line)}


def running():
    _, out = sh("ps", "-axo", "pid=,user=,command=")
    return [line.strip() for line in out.splitlines() if f"{NEW}.app/Contents/MacOS/" in line or f"{NEW}/service" in line]


def service(verb):
    uid = os.getuid()
    if verb == "stop":
        sh("launchctl", "bootout", f"gui/{uid}/sk.neode.neodesk_server")
        sh("sudo", "launchctl", "bootout", SERVICE)
        p.quit(NEW)
        return wait_for(lambda: not running(), 60)
    sh("sudo", "launchctl", "bootstrap", "system", DAEMON)
    sh("launchctl", "bootstrap", f"gui/{uid}", AGENT)
    return wait_for(lambda: Path(f"/tmp/neodesk-{uid}/ipc").exists() and re.fullmatch(r"\d{6,}", (sh(PROGRAM, "--get-id")[1].split() or [""])[-1]), 90)


def opened_at_start():
    """The app's settings files the daemon opens or writes while launchd starts
    it, from the system's own trace of file access."""
    log = OUT / "daemon-file-access.txt"
    with log.open("wb") as f:
        trace = subprocess.Popen(["sudo", "fs_usage", "-w", "-t", "25", "-f", "pathname", "service"], stdout=f, stderr=subprocess.STDOUT)
        time.sleep(4)
        up = service("start")
        trace.wait(60)
    lines = [line for line in log.read_text(errors="replace").splitlines() if "sk.neode." in line and ".toml" in line]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # The trace leaves out the first slash, and /var is a link to /private/var
    paths = [(line.split()[1], re.sub(r"^/?private/", "/", found[1])) for line in lines if (found := re.search(r"(\S*/Library/Preferences/sk\.neode\..*\.toml)", line))]
    return up, paths


OUT.mkdir(parents=True, exist_ok=True)
p = Profile(OUT, check, info)
person, roots = p.folder(NEW), p.folder(NEW, True)
person_file, root_file = person / f"{NEW}2.toml", roots / f"{NEW}2.toml"


def has(path, name=NAME, value=VALUE):
    return bool(re.search(rf"^[\"']?{name}[\"']? *= *[\"']{value}[\"']", sh("sudo", "cat", path)[1], re.M))


try:
    check("the person is an administrator", p.is_admin()[0], p.is_admin()[1])
    home = pwd.getpwuid(0).pw_dir
    kept = sh("sudo", "printenv", "HOME")[1].strip()
    check("sudo leaves a command the person's home", kept == str(Path.home()), kept)
    info("root's home in the account database", home)

    # 1. The service, and the files it uses
    put_app(Path(os.environ["DMG"]), NEW, p.user)
    sh("open", "-a", f"/Applications/{NEW}.app")
    time.sleep(15)
    p.quit(NEW)
    install(p, PROGRAM)
    info("the build", sh(PROGRAM, "--version")[1].strip()[-40:])
    check("everything stops", service("stop"), running())
    up, paths = opened_at_start()
    check("the service and the server process start", up, running())
    environment = sh("sudo", "sh", "-c", "ps -Eww -o command= -p $(launchctl print system/sk.neode.neodesk_service | sed -n 's/^[[:space:]]*pid = //p') | tr ' ' '\\n' | grep ^HOME= || echo 'no HOME'")[1]
    info("the daemon's HOME from launchd", environment)
    # It also looks whether the app's old name left settings there
    info("the settings files the daemon looks at", sorted({" ".join(path) for path in paths}))
    check("all of them are in root's home", paths and all(path.startswith(f"{home}/") for _, path in paths))
    check("it opens root's settings file", ("open", str(root_file)) in paths, root_file)
    code, out = option("nd-home-running", "yes")
    check("a change to the running service is written to root's file", code == 0 and wait_for(lambda: has(root_file, "nd-home-running"), 20), f"exit {code} {out}")

    # 2. Nothing runs, and sudo leaves the person's home
    check("the service and the server process stop", service("stop"), running())
    before, root_before = files(person), files(roots)
    check("the person has settings files", person_file.name in before, sorted(before))
    check("nobody has the value yet", not has(person_file) and not has(root_file))
    code, out = option(NAME, VALUE)
    check("the command says that it saved the value", code == 0 and "Saved." in out, f"exit {code} {out}")
    check("nothing of the app runs after it", not running(), running())
    after, root_after = files(person), files(roots)
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    info("files of the person that changed", changed)
    info("files of root that changed", sorted(name for name in root_before.keys() | root_after.keys() if root_before.get(name) != root_after.get(name)))
    read_back = shown(NAME)
    if KEEPS == "root":
        check("the value is in root's file", has(root_file))
        check("the person's settings files are byte for byte the same", before and not changed, f"{len(before)} files, changed: {changed}")
    else:
        check("the value is in the person's file", has(person_file))
        check("root's file doesn't have it", not has(root_file))
    info("the command reads back", read_back)
    check("still the same after reading it back", files(person) == after)

    # 3. The service again
    check("the service and the server process start again", service("start"), running())
    time.sleep(5)
    said = shown(NAME)
    if KEEPS == "root":
        check("the service shows the value", wait_for(lambda: shown(NAME) == VALUE, 30), shown(NAME))
        check("and its file still has it", has(root_file))
    else:
        info("the service shows", said or "nothing")
        info("root's file after the start", "has the value" if has(root_file) else "doesn't have the value")
finally:
    info("processes", running())
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
