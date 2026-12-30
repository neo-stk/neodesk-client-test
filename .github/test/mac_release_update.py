#!/usr/bin/env python3
"""The released NeoDesk Desktop on macOS updates to a build that is not
published (test repo only). Before the update that goes through, an image
that isn't the signed one is refused, and an app that doesn't come up is
taken back (neo-stk/neodesk#1145).

KIND=silent: the background service finds the build by itself. This machine
stands in for GitHub (stand_in_desktop.py, fake_github.py). The released app
gets the stand-in's key in place of the release key and is signed ad hoc for
it; the build it updates to keeps its own signature.
KIND=trial: as silent, without the faults, and OLD_DMG is a build whose service
runs from a copy already: the new version goes on trial.
KIND=lost: the same, and the new version's service ends again and again.
KIND=published: nothing stands in. The released app as people have it finds
the published release NEW_DMG on GitHub by itself, and it goes on trial.
KIND=password: the released app as it is, with its own privileged script, and
then the new build's script (by_itself). The password goes into macOS' own dialog; when that takes
no typing, the runner lets the request through without it.

WHO=person or admin, with KIND=silent: only the update that goes through, with a
whole profile in the released app, for an account that is no administrator or
for one that is (mac_profile.py; needs SERVER_BIN and PyNaCl).

Env: OLD_DMG, NEW_DMG, NEW_VERSION, OLD_SRC (source of the release), KIND, OUT.
"""

import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import mac_copy_state as state
from mac_copy_state import sh

HERE = Path(__file__).resolve().parent
OUT, KIND, WHO = Path(os.environ["OUT"]), os.environ["KIND"], os.environ.get("WHO", "")
OLD_DMG, NEW_DMG, NEW_VERSION = Path(os.environ["OLD_DMG"]), Path(os.environ["NEW_DMG"]), os.environ["NEW_VERSION"]
NAME = "NeoDesk Desktop"
APP = Path(f"/Applications/{NAME}.app")
BIN = APP / "Contents/MacOS" / NAME
DAEMON, AGENT = "/Library/LaunchDaemons/sk.neode.neodesk_service.plist", "/Library/LaunchAgents/sk.neode.neodesk_server.plist"
LABEL = "system/sk.neode.neodesk_service"
FAILED = ("/var/root/.rustdeskupdate_failed", "/var/root/.sk.neode.neodesk_service.update-failed")
WORK = Path(tempfile.mkdtemp())
failures = []


def record(kind, name, detail=""):
    line = f"{kind}\t{name}\t{detail}"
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


def wait_for(test, seconds, every=3):
    until = time.monotonic() + seconds
    while True:
        value = test()
        if value or time.monotonic() > until:
            return value
        time.sleep(every)


def cli(*args):
    lines = sh("sudo", "-H", BIN, *args)[1].strip().splitlines()
    return lines[-1].strip() if lines else ""


def device_id():
    return wait_for(lambda: re.fullmatch(r"\d{6,}", cli("--get-id")) and cli("--get-id"), 120) or ""


def programs(app):
    files = [p for d in ("Contents/MacOS", "Contents/Frameworks") for p in (Path(app) / d).rglob("*") if p.is_file() and not p.is_symlink()]
    return {str(p.relative_to(app)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def replaced(new):
    """Whether the installed programs are the new ones; not while the update
    is putting them there and one of them is missing"""
    try:
        return programs(APP) == new
    except FileNotFoundError:
        return False


def version_in(dmg):
    return re.sub(r"-macos-.*", "", dmg.name.removeprefix("neodesk-"))


def base_of(dmg):
    return version_in(dmg).split("-")[0]


def take_app(dmg, to):
    mount = Path(tempfile.mkdtemp())
    code, out = sh("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, dmg)
    if code:
        sys.exit(f"{dmg}: {out}")
    try:
        sh("ditto", mount / f"{NAME}.app", to)
    finally:
        sh("hdiutil", "detach", mount, "-force")


def service_running():
    return re.search(r"^\s*state = running", sh("sudo", "launchctl", "print", LABEL)[1], re.M)


def service_log():
    return sh("sudo", "sh", "-c", f"cat '/var/root/Library/Logs/{NAME}'/*service* '/var/root/Library/Logs/{NAME}'/*/*.log /tmp/.rustdeskupdate-root-*/rustdesk_root_update.log {' '.join(FAILED)} 2>/dev/null")[1]


def images():
    return [line for line in sh("hdiutil", "info")[1].splitlines() if re.search(r"/tmp/\.(rustdesk|neodesk)", line)]


def old_runs_on(what, old, identity):
    check(f"{what}: the installed programs are the release's", programs(APP) == old)
    check(f"{what}: the background service runs", wait_for(service_running, 90))
    now = device_id()
    check(f"{what}: the app answers with the same ID", now == identity, f"{identity} / {now}")
    beside = [p.name for p in APP.parent.glob(f"{NAME}.app.*")]
    check(f"{what}: no other app is left beside it", not beside, beside)
    check(f"{what}: no update image stays mounted", not images(), images())


class HoldBack:
    """While an update has the old app put aside, no --server of the new one
    stays up."""

    def __init__(self):
        self.stop, self.seen = WORK / "stop", WORK / "seen"
        # Left by the one before: it would end at once and count for this one
        for file in (self.stop, self.seen):
            sh("sudo", "rm", "-f", file)
        self.process = subprocess.Popen(["sudo", "bash", str(HERE / "macos-hold-back-update.sh"), str(APP), str(self.stop), str(self.seen)])

    def end(self):
        self.stop.touch()
        self.process.wait(30)
        return len(self.seen.read_text().splitlines()) if self.seen.exists() else 0


# --- the released app -------------------------------------------------------

def trust_stand_in(key, app=APP, sign_as=()):
    """The release takes the stand-in's signatures: the key goes into the
    library and the service, and both need a signature again to start.
    Without a key the app is only signed anew."""
    entitlements = WORK / "entitlements.plist"
    entitlements.write_bytes(subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", str(app)], capture_output=True).stdout)
    parts = [app / "Contents/Frameworks/liblibrustdesk.dylib", app / "Contents/MacOS/service"]
    for part in parts if key else []:
        code, out = sh(sys.executable, HERE / "stand_in_desktop.py", "trust", part, key)
        if not check(f"the release's {part.name} takes the stand-in's key", code == 0, out.strip()):
            sys.exit(1)
    for part in (*parts, app):
        more = ["--entitlements", entitlements] if part == app and entitlements.stat().st_size else list(sign_as)
        code, out = sh("codesign", "--force", "--sign", "-", *more, part)
        if code:
            sys.exit(f"codesign {part}: {out}")


def next_version(source):
    """The build `source` as a version above the old one: only its Info.plist
    and its signatures change. What it says about itself (--version) stays."""
    global NEW_DMG, NEW_VERSION
    NEW_VERSION = re.sub(r"^(\d+\.\d+\.)(\d+).*", lambda m: f"{m[1]}{int(m[2]) + 1}", OLD_DMG.name.removeprefix("neodesk-"))
    folder = WORK / "next"
    app = folder / f"{NAME}.app"
    folder.mkdir()
    take_app(source, app)
    info_plist = app / "Contents/Info.plist"
    values = plistlib.loads(info_plist.read_bytes())
    values.update(NDVersion=NEW_VERSION, CFBundleShortVersionString=NEW_VERSION)
    info_plist.write_bytes(plistlib.dumps(values))
    trust_stand_in(None, app, ("--identifier", "neodesk.next"))
    (WORK / "next-dmg").mkdir()
    NEW_DMG = WORK / "next-dmg" / f"neodesk-{NEW_VERSION}-macos-{os.uname().machine.replace('arm64', 'aarch64')}.dmg"
    code, out = sh("hdiutil", "create", "-volname", NAME, "-srcfolder", folder, "-format", "UDZO", NEW_DMG, timeout=400)
    check(f"{source.name} becomes {NEW_VERSION}", code == 0, out[-300:])


def stand_in(key):
    root, fake = WORK / "releases", WORK / "github"
    code, out = sh(sys.executable, HERE / "stand_in_desktop.py", "release", NEW_DMG.parent, root, key)
    check("the build becomes a release of the stand-in", code == 0 and out.strip() == NEW_VERSION, out.strip())
    sh(sys.executable, HERE / "fake_github.py", "make-cert", fake)
    sh("sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot", "-k", "/Library/Keychains/System.keychain", fake / "ca.pem")
    sh("sudo", "sh", "-c", "printf '\\n127.0.0.1 github.com api.github.com # neodesk-no-releases\\n' >> /etc/hosts; dscacheutil -flushcache; killall -HUP mDNSResponder")
    server = subprocess.Popen(["sudo", sys.executable, str(HERE / "fake_github.py"), "serve", str(root), str(fake), "443"],
                              stdout=(OUT / "stand-in.log").open("ab"), stderr=subprocess.STDOUT)
    wait_for(lambda: (fake / "ready").exists(), 30, 1)
    code, out = sh("curl", "-s", "--cacert", fake / "ca.pem", "https://api.github.com/repos/neodeskapp/neodesk-client/releases")
    check("this machine stands in for GitHub", f'"desktop-v{NEW_VERSION}"' in out, out[-200:])
    served = next(root.rglob("*.dmg"))
    return server, served, fake / "requests.log"


def published(old, identity):
    """On the Stable channel, as people have it"""
    cli("--option", "allow-auto-update", "Y")
    sh("sudo", "launchctl", "kickstart", "-k", LABEL)
    return 900


def silent(old, identity):
    server, served, requests = SERVER
    restart = lambda: sh("sudo", "launchctl", "kickstart", "-k", LABEL)  # noqa: E731
    cli("--option", "update-channel", "beta")
    if KIND in ("trial", "lost") or WHO:
        cli("--option", "allow-auto-update", "Y")
        restart()
        return 600
    data, middle = served.read_bytes(), served.stat().st_size // 2
    served.write_bytes(data[:middle] + bytes([data[middle] ^ 0xFF]) + data[middle + 1:])
    cli("--option", "allow-auto-update", "Y")
    restart()
    said = wait_for(lambda: [line for line in service_log().splitlines() if "SHA256 mismatch" in line], 300, 5)
    check("a refused image: SHA256 mismatch", said, (said or service_log().splitlines())[-3:])
    folders = sh("sudo", "sh", "-c", "ls -d /tmp/.rustdesk* /tmp/.neodesk* 2>/dev/null")[1].split()
    check("a refused image: its download folder is gone", not folders, folders)
    old_runs_on("a refused image", old, identity)
    served.write_bytes(data)

    holder = HoldBack()
    restart()
    note = lambda: any(sh("sudo", "test", "-e", f)[0] == 0 for f in FAILED)  # noqa: E731
    failed = wait_for(note, 480, 5)
    healthy = wait_for(lambda: "Rollback daemon and agents verified healthy" in service_log(), 240, 5)
    ended = holder.end()
    check("the way back: the update failed", failed and ended, f"note {failed}, new apps ended {ended}")
    check("the way back: the update found the old service and app healthy", healthy, service_log().splitlines()[-6:])
    old_runs_on("the way back", old, identity)
    state.after_way_back(check, info, "the way back", NAME, DAEMON, AGENT)
    sh("sudo", "rm", "-f", *FAILED)  # as if the 30 minutes after a failure had passed

    restart()
    return 600


# --- with the password ------------------------------------------------------

def dialog(password):
    """Types the password into macOS' dialog. Whether it went away."""
    there = lambda: sh("pgrep", "-x", "SecurityAgent")[0] == 0  # noqa: E731
    if not wait_for(there, 40, 1):
        return None
    time.sleep(3)
    sh("screencapture", "-x", OUT / "password-dialog.png")
    typed = f'tell application "System Events"\nkeystroke "{password}"\ndelay 1\nkey code 36\nend tell'
    info("typing into the password dialog", sh("osascript", "-e", typed)[1].strip())
    return bool(wait_for(lambda: not there(), 25, 1))


def with_password(command, log):
    process = subprocess.Popen([str(a) for a in command], stdout=log.open("wb"), stderr=subprocess.STDOUT)
    if with_password.open:
        shown = dialog(with_password.password)
        info("the password dialog", {None: "did not come up", True: "took the password", False: "took no typing"}[shown])
        if shown is False:
            process.kill()
            sh("sudo", "pkill", "-x", "SecurityAgent")
            sh("sudo", "security", "authorizationdb", "write", "system.privilege.admin", "allow")
            with_password.open = False
            return with_password(command, log)
    return process


with_password.open, with_password.password = True, "Lab-" + os.urandom(6).hex()


def update_script():
    """The release's update.scpt as the app fills it in."""
    src = Path(os.environ["OLD_SRC"])
    tools = re.search(r'const PRIVILEGED_DMG_TOOLS: &str = r#"(.*?)"#;', (src / "src/platform/macos.rs").read_text(encoding="utf-8"), re.S)
    text = (src / "src/platform/privileges_scripts/update.scpt").read_text(encoding="utf-8-sig")
    return text.replace("ND_DMG_TOOLS", tools.group(1)).replace("rustdesk", NAME.lower()).replace("RustDesk", NAME)


def password(old, identity):
    user = sh("id", "-un")[1].strip()
    sh("sudo", "dscl", ".", "-passwd", f"/Users/{user}", with_password.password)
    script, digest = update_script(), hashlib.sha256(NEW_DMG.read_bytes()).hexdigest()
    run = lambda wanted, log: with_password(["osascript", "-e", script, user, os.getpid(), NEW_DMG, wanted], log)  # noqa: E731
    log = OUT / "refused.log"
    code = run("0" * 64, log).wait(300)
    check("a refused image: SHA256 mismatch", code != 0 and "SHA256 mismatch" in log.read_text(errors="replace"), f"{code} {log.read_text(errors='replace')[-300:]}")
    old_runs_on("a refused image", old, identity)

    holder, log = HoldBack(), OUT / "way-back.log"
    code = run(digest, log).wait(420)
    ended = holder.end()
    check("the way back: the update failed", code != 0 and ended, f"exit {code}, new apps ended {ended} {log.read_text(errors='replace')[-300:]}")
    old_runs_on("the way back", old, identity)
    state.after_way_back(check, info, "the way back", NAME, DAEMON, AGENT)

    # Since 1.7.0 the app's own --update <dmg> takes only an image signed with
    # the release key, so its script gets the image
    log = OUT / "update.log"
    code = run(digest, log).wait(420)
    check("the release's update script ends without an error", code == 0, f"{code} {log.read_text(errors='replace')[-400:]}")
    return 60


def by_itself(new, identity):
    """The new build's own update script, which the update of a release never
    runs: the new app, started from elsewhere, puts itself over the installed
    one. First with an app that doesn't come up."""
    program, what = new_app / "Contents/MacOS" / NAME, "the new build's own way back"
    holder, log = HoldBack(), OUT / "own-way-back.log"
    code = with_password([program, "--update"], log).wait(420)
    ended = holder.end()
    check(f"{what}: the update failed", code != 0 and ended, f"exit {code}, new apps ended {ended} {log.read_text(errors='replace')[-300:]}")
    old_runs_on(what, new, identity)
    check(f"{what}: nothing stays on trial", not state.beside_copy(NAME), state.beside_copy(NAME))
    state.after_update(check, info, what, NAME, DAEMON, AGENT)

    what, log = "the new build's own update", OUT / "own-update.log"
    code = with_password([program, "--update"], log).wait(420)
    check(f"{what}: it ends without an error", code == 0, f"{code} {log.read_text(errors='replace')[-400:]}")
    state.trial_ends(check, info, what, NAME)
    old_runs_on(what, new, identity)
    state.after_update(check, info, what, NAME, DAEMON, AGENT)
    restarted = sh("sudo", "launchctl", "kickstart", "-k", LABEL)[0] == 0
    check(f"{what}: the service comes back after a restart", restarted and wait_for(service_running, 60) and device_id() == identity)


OUT.mkdir(parents=True, exist_ok=True)
PROFILE = None
if WHO:
    import mac_profile
    PROFILE = mac_profile.Profile(OUT, check, info)
    PROFILE.signed_in_as(WHO)
    PROFILE.start()
key = WORK / "key"
AGAIN = KIND in ("trial", "lost") and OLD_DMG.name == NEW_DMG.name
REPORTS = version_in(NEW_DMG)
# A build of the released version's number is a -dev below it, which the
# release doesn't take. The script of KIND=password asks for no version
if AGAIN or KIND == "silent" and base_of(NEW_DMG) == base_of(OLD_DMG):
    next_version(NEW_DMG)
check("the build is above the release", KIND == "password" or base_of(NEW_DMG) != base_of(OLD_DMG), f"{OLD_DMG.name} / {NEW_VERSION}")
new_app = WORK / f"{NAME}.app"
take_app(NEW_DMG, new_app)
new, SERVER = programs(new_app), None
sh("sudo", "rm", "-rf", APP)
take_app(OLD_DMG, APP)
if KIND not in ("password", "published"):
    SERVER = stand_in(key)
    trust_stand_in(key)
sh("sudo", "xattr", "-cr", APP)
code, out = sh("sudo", BIN, "--install-service", timeout=300)
check("the release installs its background service", code == 0 and wait_for(service_running, 90), out[-300:])
cli("--option", "allow-auto-update", "N")
identity = device_id()
check("the release runs and answers", identity, cli("--version"))
cli("--option", "updater-test-marker", "kept")
if PROFILE:
    PROFILE.set_commands(BIN)
    PROFILE.add_rest_with_service()
    before = PROFILE.facts(NAME, root=True)
    PROFILE.is_set(before)
    check("before: the app reaches its server", wait_for(lambda: PROFILE.online(identity), 120))
old = programs(APP)
timer = state.PlistTimer()
try:
    old_service = hashlib.sha256((APP / "Contents/MacOS/service").read_bytes()).hexdigest()
    limit = {"password": password, "published": published}.get(KIND, silent)(old, identity)
    begin, since = time.monotonic(), int(time.time())
    done = wait_for(lambda: replaced(new) and not list(APP.parent.glob(f"{NAME}.app.*")) and service_running(), limit, 5)
    info("until the new build ran", f"{time.monotonic() - begin:.0f} s")
    check(f"the release updates to {NEW_VERSION}", done, f"{cli('--version')} {service_log().splitlines()[-4:]}")
    took = timer.end()
    info("seconds each --write-plists of the new build ran", took)
    if state.has_copy(new_app):
        check("--write-plists stays well below the 60 seconds the old scripts give it", took and max(took) < 40, took)
    if done and KIND in ("trial", "published"):
        # At once: the trial has begun
        # The repacked build takes itself for the old one and would update again
        state.on_trial(check, info, "after the update", NAME, DAEMON, old_service, service_log,
                       lambda: AGAIN and cli("--option", "allow-auto-update", "N"))
    if done and KIND == "lost":
        state.loses_trial(check, info, "a lost trial", NAME, DAEMON, old_service, service_log)
        check("a lost trial: the background service runs", wait_for(service_running, 60))
        check("a lost trial: the app keeps its ID", device_id() == identity)
    elif done:
        time.sleep(20)
        check(f"the app reports {REPORTS}", cli("--version") == REPORTS, cli("--version"))
        check("the app keeps its ID", device_id() == identity)
        check("a setting is kept", cli("--option", "updater-test-marker") == "kept")
        check("no update image stays mounted", not images(), images())
        code, out = sh("codesign", "--verify", "--deep", "--strict", APP, timeout=300)
        check("the updated app's signature verifies", code == 0, out[-300:])
        if state.has_copy(new_app):
            state.after_update(check, info, "after the update", NAME, DAEMON, AGENT)
            if KIND == "password":
                by_itself(new, identity)
            if PROFILE:
                PROFILE.updated("after the update", before, identity, since)
        else:
            info("this build's service runs from /Applications", state.started_by(DAEMON))
finally:
    info("processes", state.processes(NAME))
    (OUT / "service.log").write_text(service_log(), encoding="utf-8", errors="replace")
    sh("screencapture", "-x", OUT / "screen.png")
    if PROFILE:
        PROFILE.stop()
    if SERVER:
        sh("sudo", "pkill", "-f", "fake_github.py serve")
        shutil.copy(SERVER[2], OUT / "stand-in-requests.log")
print(f"{len(failures)} failed")
sys.exit(1 if failures else 0)
