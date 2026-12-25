#!/usr/bin/env python3
"""Runs a command as a daemon of the Mac, as the same person and with the same
environment, so that it goes on when that person is signed out:

    mac_as_daemon.py <folder with the results> <command> ...

Shows its output and ends with its exit code.

GitHub's runner lives in the session at the screen. When that ends, the runner
ends its job in order, and with it every program that carries its mark, the
job's upload and the token. So a command that signs out (E2E_MODE=round) first
makes the runner pause (pause_runner in here), and from then on the daemon
pushes the sealed results to the branch results/<run>-<mode>-<processor>-<who>
of this repository. At the end the runner goes on, and the job ends as
cancelled. All of that has to fit into the ten minutes or so after which GitHub
gives a silent job up.
"""

import os
import plistlib
import shlex
import subprocess
import sys
import time
from pathlib import Path

LABEL = "sk.neode.e2e"
PLIST = Path(f"/Library/LaunchDaemons/{LABEL}.plist")

PUSH = r"""
push() {
  [ -f "$OUT/results.sealed" ] || return 0
  d="$(mktemp -d)" && cp "$OUT/results.sealed" "$OUT/results.txt" "$d/" && cd "$d" && git init -q . && git add . &&
  git -c user.name=e2e -c user.email=e2e@invalid commit -qm results &&
  # The hosts file keeps GitHub from the apps (published-releases.sh)
  ip="$(dig +short github.com @1.1.1.1 | grep -E '^[0-9.]+$' | head -1)" &&
  git -c "http.curloptResolve=github.com:443:$ip" -c credential.helper= -c 'credential.helper=!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f' \
    push -qf "https://github.com/$GITHUB_REPOSITORY" "HEAD:refs/heads/results/$GITHUB_RUN_ID-$E2E_MODE-$RUNNER_ARCH-$E2E_WHO"
}
paused() { [ -f "$RUNNER_PAUSED" ]; }
(while [ ! -f "$ENDED" ]; do sleep 20; if paused; then (push); fi; done) &
"""


def pause_runner():
    """For the command: the programs above this job stand still from here on."""
    above = os.environ["RUNNER_ABOVE"].split()
    Path(os.environ["RUNNER_PAUSED"]).write_text("", encoding="utf-8")
    subprocess.run(["sudo", "kill", "-STOP", *above], check=False)


def above_this():
    """This program's parents up to launchd: the job's steps and the runner."""
    out = subprocess.check_output(["ps", "-axo", "pid=,ppid="], text=True)
    parents = dict(line.split() for line in out.splitlines())
    pid, found = parents.get(str(os.getpid())), []
    while pid and int(pid) > 1:
        found.append(pid)
        pid = parents.get(pid)
    return found


def main():
    out, command = Path(sys.argv[1]).resolve(), sys.argv[2:]
    out.mkdir(parents=True, exist_ok=True)
    work = Path(os.environ["RUNNER_TEMP"]) / "daemon"
    work.mkdir(exist_ok=True)
    log, ended, script = work / "log", work / "ended", work / "run.sh"
    log.touch()
    # Without the mark by which the runner finds what it has to end
    names = {k: v for k, v in os.environ.items() if k.replace("_", "").isalnum() and k != "RUNNER_TRACKING_ID"}
    names.update(OUT=str(out), ENDED=str(ended), RUNNER_PAUSED=str(work / "paused"), RUNNER_ABOVE=" ".join(above_this()))
    # The environment holds the job's token
    script.touch(mode=0o700)
    script.write_text("#!/bin/bash\n" + "".join(f"export {k}={shlex.quote(v)}\n" for k, v in names.items())
                      + f"cd {shlex.quote(os.getcwd())}\n" + PUSH + f"{shlex.join(command)}\ncode=$?\nif paused; then (push); sudo kill -CONT $RUNNER_ABOVE; fi\necho $code > \"$ENDED\"\nexit $code\n", encoding="utf-8")
    plist = work / "daemon.plist"
    plist.write_bytes(plistlib.dumps({
        "Label": LABEL, "UserName": subprocess.check_output(["id", "-un"], text=True).strip(), "ProgramArguments": ["/bin/bash", str(script)],
        "RunAtLoad": True, "KeepAlive": False, "AbandonProcessGroup": False, "StandardOutPath": str(log), "StandardErrorPath": str(log)}))
    subprocess.run(["sudo", "install", "-o", "root", "-g", "wheel", "-m", "644", str(plist), str(PLIST)], check=True)
    subprocess.run(["sudo", "launchctl", "bootstrap", "system", str(PLIST)], check=True)
    try:
        with log.open(encoding="utf-8", errors="replace") as shown:
            while True:
                over = ended.exists()
                for line in shown:
                    print(line, end="", flush=True)
                if over:
                    break
                time.sleep(1)
        return int(ended.read_text().strip() or 1)
    finally:
        if ended.exists():
            subprocess.run(["sudo", "launchctl", "bootout", f"system/{LABEL}"], check=False)
            script.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
