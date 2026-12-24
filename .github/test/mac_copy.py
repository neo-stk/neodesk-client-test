"""The copy of the app that the macOS background service runs from
(console_e2e.py, part mac-copy). companion_run is a build of the generic
Companion or of Desktop, desktop_run the same one with a higher version, and
the released Companion 1.0.1 or Desktop 1.6.1 is the one before the copy.

The mode is the product and the half of the checks: companion-1 has the install
and the dragged versions, companion-2 the uninstall, the move from the release
and builds nobody signed. desktop-1 and desktop-2 are the same for Desktop.
companion-short has only the install, the versions that don't last and the
uninstall, companion-update what an update puts in.

`e` is console_e2e itself, whose checks and helpers this uses.
"""

import os
import plistlib
import re
import shutil
import subprocess
import time
from pathlib import Path

PRODUCT, _, HALF = os.environ.get("E2E_MODE", "companion-1").partition("-")
APP_NAME = "NeoDesk Desktop" if PRODUCT == "desktop" else "NeoDesk Companion"
APP = Path(f"/Applications/{APP_NAME}.app")
FOLDER = Path(f"/Library/Application Support/{APP_NAME}")
COPY = FOLDER / f"Applications/{APP_NAME}.app"
SERVICE = COPY / "Contents/MacOS/service"
STARTER = FOLDER / "service"
TRIAL = FOLDER / "Applications/.trial"
REFUSED = FOLDER / "Applications/.refused"
BEFORE = FOLDER / f"Applications/.{APP_NAME}.before"
PROOF = "/var/root/nd-e2e-changed-app.txt"
ROOT_LOGS = "cat /var/root/Library/Logs/NeoDesk*/*/*.log 2>/dev/null"


def sudo(e, *args, timeout=60):
    return e.run(["sudo", *map(str, args)], timeout)


def there(path):
    return subprocess.run(["sudo", "test", "-e", str(path)], timeout=30).returncode == 0


def owner(path):
    return subprocess.run(["sudo", "stat", "-f", "%Su:%Sg %Lp", str(path)], capture_output=True, text=True, timeout=30).stdout.strip()


def version(app):
    p = subprocess.run(["sudo", "/usr/libexec/PlistBuddy", "-c", "Print :NDVersion", str(app / "Contents/Info.plist")], capture_output=True, text=True, timeout=30)
    return p.stdout.strip()


def says(e, pattern, mark=0):
    log = sudo(e, "sh", "-c", ROOT_LOGS)[1]
    return [line.strip()[-240:] for line in log[mark:].splitlines() if re.search(pattern, line)]


def mark(e):
    return len(sudo(e, "sh", "-c", ROOT_LOGS)[1])


def service_runs_from(e, path, seconds=90):
    return e.wait_for(lambda: (lambda s: s if s[0] == "running" and s[1] == str(path) else None)(e.mac_daemon_state()), seconds, 2)


def agent(e):
    """The command lines of the --server processes and their users."""
    out = e.run(["ps", "-axo", "user=,args="], 30)[1]
    return [line.strip() for line in out.splitlines() if line.rstrip().endswith(" --server") and APP_NAME in line]


def drag(e, app):
    """What a person does in Finder: the app is theirs afterwards."""
    if APP.exists():
        sudo(e, "rm", "-rf", APP)
    e.run(["cp", "-R", str(app), str(APP)], 300)
    e.run(["xattr", "-cr", str(APP)], 60)


def restart(e):
    sudo(e, "launchctl", "kickstart", "-k", e.mac_daemon_label())


def changed(e, app, name, **info):
    """A copy of `app` with a service of its own, which leaves a proof when
    root starts it."""
    other = e.WORK / name
    shutil.rmtree(other, ignore_errors=True)
    e.run(["cp", "-R", str(app), str(other)], 300)
    service = other / "Contents/MacOS/service"
    service.write_text(f"#!/bin/sh\n[ \"$(id -u)\" = 0 ] && id -u > {PROOF}\nexit 1\n")
    service.chmod(0o755)
    if info:
        plist = other / "Contents/Info.plist"
        body = plistlib.loads(plist.read_bytes())
        body.update(info)
        plist.write_bytes(plistlib.dumps(body))
    return other


def apps(e):
    """The three apps out of their images: released, this one, a higher one."""
    found = {}
    for name, folder in (("released", "run-released"), ("this", "run-companion-mac"), ("higher", "run-higher")):
        dmgs = sorted(Path(folder).rglob("*.dmg"))
        if not e.check(f"c: the image of the {name} build is there", bool(dmgs), folder):
            return None
        mount = e.WORK / f"mount-{name}"
        mount.mkdir()
        e.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(dmgs[0])], 300)
        app = e.WORK / name / f"{APP_NAME}.app"
        app.parent.mkdir()
        e.run(["cp", "-R", str(mount / f"{APP_NAME}.app"), str(app)], 300)
        e.run(["hdiutil", "detach", str(mount), "-force"], 120)
        found[name] = app
    signed = [e.run(["codesign", "-dvv", str(app)], 60)[1] for app in found.values()]
    e.check("c: all three are signed by NeoDesk", all("TeamIdentifier=8ZANF9LQ39" in text for text in signed), signed)
    e.info("c: versions", {name: version(app) for name, app in found.items()})
    return found


def whole_copy(e, label, app):
    e.check(f"{label}: the service runs from root's copy", bool(service_runs_from(e, SERVICE)), e.mac_daemon_state())
    e.check(f"{label}: the copy is the version it should be", version(COPY) == version(app), version(COPY))
    rights = [owner(p) for p in (FOLDER, FOLDER / "Applications", COPY, SERVICE)]
    e.check(f"{label}: root alone can change it and its folders", all(r.startswith("root:wheel") and r.endswith("755") for r in rights), rights)
    above = {str(p): owner(p) for p in ("/", "/Library", "/Library/Application Support")}
    e.check(f"{label}: nor can anybody else change a folder above them", all(r.startswith("root:") and not int(r.split()[-1], 8) & 0o022 for r in above.values()), above)
    acl = sudo(e, "ls", "-leR", FOLDER)[1]
    e.check(f"{label}: nothing in it has an access list", not re.search(r"^\s*\d+: ", acl, re.M))
    other = sudo(e, "find", FOLDER, "!", "-user", "root", "-o", "-perm", "+022", "!", "-type", "l")[1].strip()
    e.check(f"{label}: nothing in it is another's or open to others", other == "", other[:300])


def main_part(e, c):
    if PRODUCT == "desktop":
        # The helpers of console_e2e know the Companion
        e.MAC_APP, e.MAC_BIN = APP, APP / "Contents/MacOS" / APP_NAME
        e.MAC_OWN_PLIST, e.MAC_OWN_DAEMON = e.MAC_SHARED_PLIST, e.MAC_DAEMON
    with e.section(f"c: the copy the background service runs from, {APP_NAME}"):
        built = apps(e)
        if built:
            {"2": moves_part, "short": short_part, "update": update_part}.get(HALF, copy_part)(e, built)


def jobs_start_the_copy(e):
    agent_plist = Path(str(e.MAC_OWN_PLIST).replace("LaunchDaemons", "LaunchAgents").replace("_service.", "_server."))
    return all(str(SERVICE) in f.read_text() for f in (e.MAC_OWN_PLIST, agent_plist))


def mixed(e, app, part, other):
    """`app` with a program of `other` in it, both signed by NeoDesk."""
    mix = e.WORK / f"mixed-{Path(part).name}.app"
    shutil.rmtree(mix, ignore_errors=True)
    e.run(["cp", "-R", str(app), str(mix)], 300)
    (mix / "Contents" / part).unlink()
    shutil.copy2(other / "Contents" / part, mix / "Contents" / part)
    code, out = e.run(["codesign", "--verify", "--deep", "--strict", str(mix)], 120)
    e.info(f"c: codesign alone about the higher version with the released {part}", f"exit {code} {out.strip()[-200:]}")
    return mix


def two_versions(e, app, other):
    """`app` whose Flutter framework has a second version, the one of `other`,
    in the place the app loads. codesign looks at the first one."""
    mix = e.WORK / "two-versions.app"
    shutil.rmtree(mix, ignore_errors=True)
    e.run(["cp", "-R", str(app), str(mix)], 300)
    framework = "Contents/Frameworks/FlutterMacOS.framework/Versions"
    (mix / framework / "A").rename(mix / framework / "B")
    (mix / framework / "Current").unlink()
    (mix / framework / "Current").symlink_to("B")
    e.run(["cp", "-R", str(other / framework / "A"), str(mix / framework / "A")], 300)
    code, out = e.run(["codesign", "--verify", "--deep", "--strict", str(mix)], 120)
    e.info("c: codesign alone about an app with two versions of a framework", f"exit {code} {out.strip()[-200:]}")
    return mix


def ends_after(e, app, seconds):
    """The service of this version ends again and again, `seconds` after each
    start: root kills it, as nobody can change a signed one."""
    script = e.WORK / "ends.sh"
    script.write_text(f"""#!/bin/sh
while [ ! -e '{REFUSED}' ]; do
    pid=$(launchctl print {e.mac_daemon_label()} 2>/dev/null | awk '/^[[:space:]]*pid = / {{print $3; exit}}')
    if [ -n "$pid" ] && [ "$(/usr/libexec/PlistBuddy -c 'Print :NDVersion' '{COPY}/Contents/Info.plist' 2>/dev/null)" = '{version(app)}' ]; then
        sleep {seconds}
        kill -9 "$pid"
    fi
    sleep 0.5
done
""")
    return subprocess.Popen(["sudo", "/bin/sh", str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def trials_part(e, this, higher):
    """A version that comes up and doesn't last, and a Mac that goes off on
    the way. The service runs, at `this`."""
    def again():
        sudo(e, "rm", "-f", REFUSED)
        drag(e, this)
        restart(e)

    # Longer than the script that starts it looks
    at = mark(e)
    killer = ends_after(e, higher, 30)
    drag(e, higher)
    back = e.wait_for(lambda: there(REFUSED), 600, 3)
    killer.wait(timeout=60)
    e.check("c: a version whose service ends after half a minute makes room for the one before", bool(back) and version(COPY) == version(this) and not there(TRIAL), (version(COPY), says(e, "run_copy", at)[-4:]))
    whole_copy(e, "c: after that", this)
    again()

    # The Mac goes off while the script waits, and the new version is broken:
    # after that only launchd is there
    at = mark(e)
    drag(e, higher)
    on = e.wait_for(lambda: version(COPY) == version(higher) and there(TRIAL), 200, 0.5)
    sudo(e, "pkill", "-9", "-f", "sleep 1; start()")
    left = e.run(["pgrep", "-f", "sleep 1; start()"], 10)[1].split()
    sudo(e, "launchctl", "bootout", e.mac_daemon_label())
    e.check("c: the new version is on trial, and the script that watches it is gone", bool(on) and there(BEFORE) and not left, (version(COPY), left))
    killer = ends_after(e, higher, 2)
    time.sleep(3)
    sudo(e, "launchctl", "bootstrap", "system", e.MAC_OWN_PLIST)
    back = e.wait_for(lambda: there(REFUSED), 120, 2)
    killer.wait(timeout=60)
    e.check("c: after a power cut launchd's start script goes back to the one before", bool(back) and version(COPY) == version(this), (version(COPY), says(e, "run_copy", at)[-4:]))
    whole_copy(e, "c: after the power cut", this)
    again()

    # Off between the two steps of the way back: there is no copy at all
    drag(e, higher)
    on = e.wait_for(lambda: version(COPY) == version(higher) and there(TRIAL), 200, 0.5)
    sudo(e, "pkill", "-9", "-f", "sleep 1; start()")
    sudo(e, "launchctl", "bootout", e.mac_daemon_label())
    time.sleep(3)
    sudo(e, "mv", COPY, FOLDER / "Applications/.new.failed")
    sudo(e, "launchctl", "bootstrap", "system", e.MAC_OWN_PLIST)
    e.check("c: without a copy the start script brings the one before back", bool(on) and bool(service_runs_from(e, SERVICE)) and version(COPY) == version(this) and there(REFUSED), (e.mac_daemon_state(), version(COPY)))
    whole_copy(e, "c: after that cut", this)
    again()

    # The program launchd starts is gone: the service that still runs puts it back
    sudo(e, "rm", "-f", STARTER)
    e.check("c: the service puts its missing starter back", bool(e.wait_for(lambda: there(STARTER) and owner(STARTER) == "root:wheel 755", 150, 3)), owner(STARTER))

    # Everything is in its place, and the service doesn't run
    sudo(e, "launchctl", "bootout", e.mac_daemon_label())
    time.sleep(3)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: installed once more a service that doesn't run starts", code == 0 and bool(service_runs_from(e, SERVICE)), f"exit {code} {out.strip()[-200:]} {e.mac_daemon_state()}")


def listed_as_app(e):
    """System Settings shows what launchd starts under Login Items, below the
    app."""
    listed = [item for item in re.split(r"\n(?= *#\d+:)", sudo(e, "sfltool", "dumpbtm", timeout=120)[1]) if "legacy daemon" in item and str(STARTER) in item]
    e.check("c: macOS shows the service as a part of the app", bool(listed) and all("Parent Identifier: 2.sk.neode.neodesk" in item and "Team Identifier: 8ZANF9LQ39" in item for item in listed), listed[:1])


def last_version(e, higher):
    """A version that runs well is taken in and gets through its trial."""
    at = mark(e)
    drag(e, higher)
    taken = e.wait_for(lambda: version(COPY) == version(higher), 200, 3)
    e.check("c: a higher version someone drags in is taken without a prompt", bool(taken), says(e, "run_copy", at)[-4:])
    whole_copy(e, "c: the higher version", higher)
    e.check("c: the app still answers", bool(e.mac_wait_id()), agent(e))
    through = e.wait_for(lambda: not there(TRIAL), 480, 5)
    same = sudo(e, "cmp", STARTER, SERVICE)[0] == 0
    e.check("c: it stays, its trial ends after some minutes, and it is the starter then", bool(through) and same and version(COPY) == version(higher) and e.mac_daemon_state()[0] == "running" and not there(REFUSED), version(COPY))


def short_part(e, built):
    this, higher, released = built["this"], built["higher"], built["released"]
    drag(e, this)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: root installs the service without a prompt", code == 0, f"exit {code} {out.strip()[-300:]}")
    whole_copy(e, "c: installed", this)
    listed_as_app(e)
    stays(e, "c: a version with a second, older framework in it", two_versions(e, higher, released), "doesn't have exactly one version", this)
    trials_part(e, this, higher)
    last_version(e, higher)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)
    e.check("c: the uninstall takes the copy, its folder and the launchd files", not there(FOLDER) and not e.MAC_OWN_PLIST.exists(), f"exit {code} {out.strip()[-200:]}")


def update_part(e, built):
    """What the scripts of an update do as root, step by step: the new app takes
    the place of the one before, its service writes the launchd files and the
    copy, and launchd starts it."""
    this, higher = built["this"], built["higher"]
    write = "--write-plists" if PRODUCT == "desktop" else "--write-own-plists"

    def update(app):
        sudo(e, "launchctl", "bootout", e.mac_daemon_label())
        e.wait_for(lambda: e.mac_daemon_state()[0] == "", 60, 1)
        drag(e, app)
        code, out = sudo(e, app / "Contents/MacOS/service", write, timeout=300)
        sudo(e, "launchctl", "load", "-w", e.MAC_OWN_PLIST)
        return code == 0, out.strip()[-300:]

    drag(e, this)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: root installs the service without a prompt", code == 0 and not there(TRIAL), f"exit {code} {out.strip()[-300:]}")
    proven = sudo(e, "shasum", STARTER)[1].split(" ")[0]

    ok, said = update(higher)
    e.check("c: an update puts the new version on trial and keeps the one before", ok and there(TRIAL) and version(BEFORE) == version(this) and version(COPY) == version(higher), (said, version(COPY)))
    e.check("c: the starter stays the one that ran well", sudo(e, "shasum", STARTER)[1].split(" ")[0] == proven)
    whole_copy(e, "c: updated", higher)
    ok, said = update(higher)
    e.check("c: an update during the trial keeps the version that ran well", ok and there(TRIAL) and version(BEFORE) == version(this), (said, version(BEFORE)))

    at = mark(e)
    killer = ends_after(e, higher, 30)
    back = e.wait_for(lambda: there(REFUSED), 400, 3)
    killer.wait(timeout=60)
    e.check("c: an updated service that ends after half a minute makes room for the one before", bool(back) and version(COPY) == version(this) and not there(TRIAL), (version(COPY), says(e, "run_copy", at)[-4:]))
    whole_copy(e, "c: after that", this)

    ok, said = update(higher)
    through = e.wait_for(lambda: not there(TRIAL), 480, 5)
    e.check("c: an update that runs well gets through its trial, and is the starter then", ok and bool(through) and version(COPY) == version(higher) and not there(REFUSED) and sudo(e, "cmp", STARTER, SERVICE)[0] == 0, (said, version(COPY)))
    sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)


def stays(e, label, app, reason, this):
    """`app` lies in /Applications, and the service refuses it."""
    at = mark(e)
    drag(e, app)
    restart(e)
    no = e.wait_for(lambda: says(e, reason, at), 150, 3) if reason else time.sleep(100)
    e.check(f"{label} isn't taken in", (bool(no) or not reason) and version(COPY) == version(this), no or says(e, "run_copy", at)[-4:])
    e.check(f"{label}: launchd starts the copy as before", jobs_start_the_copy(e) and bool(service_runs_from(e, SERVICE)), e.mac_daemon_state())


def copy_part(e, built):
    this, higher, released = built["this"], built["higher"], built["released"]
    me = os.environ.get("USER") or e.run(["id", "-un"], 10)[1].strip()

    # Changed or unsigned apps, on a Mac without the service
    drag(e, changed(e, this, "changed.app"))
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: an app changed after it was signed isn't installed", code != 0 and not there(COPY), f"exit {code} {out.strip()[-300:]}")
    e.check("c: and nothing of it ran as root", not there(PROOF))
    e.check("c: nothing stays behind", not [n for n in sudo(e, "ls", "-A", "/Library/Application Support")[1].split("\n") if n.startswith(".neodesk-new")])

    # A first install, over an access list and with a file held open
    drag(e, this)
    e.info("c: the app's owner after a copy as in Finder", owner(APP))
    program = APP / "Contents/MacOS/service"
    e.run(["chmod", "+a", "everyone allow write,append,delete", str(program)], 30)
    held = open(program, "ab")
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    held.write(b"later")
    held.close()
    e.check("c: root installs the service without a prompt", code == 0, f"exit {code} {out.strip()[-300:]}")
    e.check("c: and says nothing about a missing signature", "signed by NeoDesk" not in out, out.strip()[-200:])
    whole_copy(e, "c: installed", this)
    listed_as_app(e)
    intact = sudo(e, "codesign", "--verify", "--deep", "--strict", COPY)
    e.check("c: what was open or in a list doesn't reach the copy", intact[0] == 0, intact[1][-200:])
    drag(e, this)
    device = e.mac_wait_id()
    e.check("c: the app answers", bool(device), agent(e))
    mine = agent(e)
    e.check("c: the person's session runs the app in /Applications, as the person", any(line.startswith(me) and f"{APP}/Contents/MacOS/" in line for line in mine)
            and not any(line.startswith("root") for line in mine), mine)
    def known():
        text = e.run(["sh", "-c", "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -dump | grep '^path:' | grep NeoDesk"], 120)[1]
        return sorted({re.sub(r" \(0x[0-9a-f]+\)$", "", line[5:].strip()) for line in text.splitlines()})
    bundle = plistlib.loads((APP / "Contents/Info.plist").read_bytes())["CFBundleIdentifier"]
    named = f'ObjC.import("AppKit"); var u = $.NSWorkspace.sharedWorkspace.URLForApplicationWithBundleIdentifier("{bundle}"); u.isNil() ? "" : u.path.js'
    for when in ("after the install", "after a new session of its agent"):
        only = e.wait_for(lambda: (lambda k: k if str(APP) in k and str(COPY) not in k else None)(known()), 60, 5)
        e.check(f"c: {when} macOS knows the app in /Applications and not the copy", bool(only), known())
        e.check(f"c: {when} links open the app in /Applications", e.mac_link_handler("neodesk://join/desk.example/ABCDEF23") == str(APP))
        found = e.run(["osascript", "-l", "JavaScript", "-e", named], 60)[1].strip()
        e.check(f"c: {when} so does its bundle ID", found.endswith(str(APP)), found)
        if when == "after the install":
            e.run(["pkill", "-f", f"{APP}/Contents/MacOS/{APP_NAME} --server"], 30)
            e.wait_for(lambda: agent(e), 60, 2)
            time.sleep(15)

    # As at the login window, where launchd starts this as root
    p = subprocess.Popen(["sudo", str(SERVICE), "--agent"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rooted = e.wait_for(lambda: [line for line in agent(e) if line.startswith("root") and "sudo" not in line], 20, 0.5)
    e.check("c: what launchd starts as root in a session is the copy", bool(rooted) and all(f"{COPY}/Contents/MacOS/" in line for line in rooted), rooted or agent(e))
    sudo(e, "pkill", "-f", f"{COPY}/Contents/MacOS/{APP_NAME}")
    p.wait(timeout=30)

    # Dragged versions
    at = mark(e)
    drag(e, changed(e, this, "changed-higher.app", NDVersion="99.0.0"))
    restart(e)
    no = e.wait_for(lambda: says(e, "The service stays with", at), 120, 3)
    e.check("c: a changed app with a higher version isn't taken in", bool(no) and version(COPY) == version(this), no or says(e, "run_copy", at)[-4:])
    e.check("c: and nothing of it ran as root either", not there(PROOF))
    whole_copy(e, "c: after the changed app", this)

    # The release before the copy names no version of its own, and a higher
    # version with one of its programs passes codesign
    stays(e, "c: the released version", released, "", this)
    for part in ("MacOS/service", "Frameworks/liblibrustdesk.dylib"):
        stays(e, f"c: the higher version with the released {Path(part).name}", mixed(e, higher, part, released), "is not the one it was signed with", this)

    stays(e, "c: a version with a second, older framework in it", two_versions(e, higher, released), "doesn't have exactly one version", this)

    # A version that doesn't come up: nothing can listen in its socket's folder
    sockets = Path("/tmp") / (e.MAC_OWN_PLIST.name.removeprefix("sk.neode.").removesuffix("_service.plist") + "-service")
    at = mark(e)
    sudo(e, "sh", "-c", f"while :; do if [ \"$(/usr/libexec/PlistBuddy -c 'Print :NDVersion' '{COPY}/Contents/Info.plist' 2>/dev/null)\" = '{version(higher)}' ]; then rm -rf '{sockets}'; touch '{sockets}'; chflags schg '{sockets}'; exit; fi; sleep 0.2; done >/dev/null 2>&1 &")
    drag(e, higher)
    back = e.wait_for(lambda: there(REFUSED), 500, 5)
    e.check("c: a version that doesn't come up makes room for the one before", bool(back) and version(COPY) == version(this), (version(COPY), says(e, "run_copy", at)[-4:]))
    sudo(e, "sh", "-c", f"chflags noschg '{sockets}'; rm -f '{sockets}'")
    restart(e)
    whole_copy(e, "c: after it went back", this)
    time.sleep(90)
    e.check("c: and it isn't tried again at once", version(COPY) == version(this), version(COPY))
    sudo(e, "rm", "-f", REFUSED)
    restart(e)
    trials_part(e, this, higher)
    last_version(e, higher)

    at = mark(e)
    drag(e, this)
    restart(e)
    time.sleep(100)
    e.check("c: a lower version is left alone", version(COPY) == version(higher) and e.mac_daemon_state()[0] == "running", version(COPY))

    # An administrator who installs a higher version with the released service
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)
    drag(e, mixed(e, higher, "MacOS/service", released))
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: an app with another service in it isn't installed", code != 0 and not there(COPY) and not e.MAC_OWN_PLIST.exists(), f"exit {code} {out.strip()[-300:]}")


def moves_part(e, built):
    this, higher, released = built["this"], built["higher"], built["released"]
    drag(e, higher)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    whole_copy(e, "c: installed", higher)
    # The scripts of the released versions give this 60 seconds in an update
    begun = time.monotonic()
    code, out = sudo(e, APP / "Contents/MacOS/service", "--write-plists" if PRODUCT == "desktop" else "--write-own-plists", timeout=300)
    took = time.monotonic() - begun
    e.check("c: the new version writes its launchd files and its copy in well under a minute", code == 0 and took < 30, f"exit {code}, {took:.1f} s {out.strip()[-200:]}")
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)
    drag(e, this)
    e.check("c: the uninstall takes the copy, its folder and the launchd files", not there(FOLDER) and not e.MAC_OWN_PLIST.exists(), f"exit {code} {out.strip()[-200:]}")
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    whole_copy(e, "c: an administrator goes below it", this)

    # A link to the app counts as the app
    elsewhere = e.WORK / "elsewhere" / f"{APP_NAME}.app"
    elsewhere.parent.mkdir(exist_ok=True)
    sudo(e, "mv", APP, elsewhere)
    APP.symlink_to(elsewhere)
    restart(e)
    time.sleep(5)
    e.check("c: with a link in /Applications the service goes on", e.mac_daemon_state() == ("running", str(SERVICE)), e.mac_daemon_state())
    APP.unlink()
    sudo(e, "mv", elsewhere, APP)

    # The app is gone, and an administrator removes the service
    sudo(e, "rm", "-rf", APP)
    restart(e)
    time.sleep(5)
    e.check("c: without the app the service goes on", e.mac_daemon_state() == ("running", str(SERVICE)), e.mac_daemon_state())
    code, out = sudo(e, COPY / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)
    e.check("c: the uninstall works without the app too", not there(FOLDER) and not e.MAC_OWN_PLIST.exists() and e.mac_daemon_state()[0] != "running", f"exit {code} {out.strip()[-200:]}")

    # The uninstall of a release from before the copy knows nothing of it: what
    # stays is started by nobody, and a new install takes it over
    drag(e, this)
    sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    drag(e, released)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)
    time.sleep(5)
    left = [line for line in e.run(["ps", "-axo", "user=,args="], 30)[1].splitlines() if line.startswith("root") and str(FOLDER) in line and "ps -axo" not in line]
    e.check("c: after the uninstall of the released version nothing of the copy runs", not e.MAC_OWN_PLIST.exists() and not left, f"exit {code} {out.strip()[-200:]} {left}")
    drag(e, this)
    sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    whole_copy(e, "c: installed over what stayed", this)
    sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)

    # A Mac with the service of a release from before the copy
    drag(e, released)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: the released version's service runs from /Applications", bool(service_runs_from(e, APP / "Contents/MacOS/service")), e.mac_daemon_state())
    drag(e, this)
    restart(e)
    whole_copy(e, "c: moved over from the release", this)
    e.check("c: the app answers after the move", bool(e.mac_wait_id()), agent(e))
    sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)

    # A build nobody signed
    own = e.WORK / "own.app"
    e.run(["cp", "-R", str(this), str(own)], 300)
    e.run(["codesign", "--force", "--deep", "-s", "-", str(own)], 300)
    drag(e, own)
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--install-service", timeout=300)
    e.check("c: root installs a build nobody signed, and it says so", code == 0 and "signed by NeoDesk" in out, f"exit {code} {out.strip()[-300:]}")
    whole_copy(e, "c: a build nobody signed", this)
    at = mark(e)
    newer = e.WORK / "own-newer.app"
    e.run(["cp", "-R", str(higher), str(newer)], 300)
    e.run(["codesign", "--force", "--deep", "-s", "-", str(newer)], 300)
    drag(e, newer)
    restart(e)
    no = e.wait_for(lambda: says(e, "nobody signed this build", at), 120, 3)
    e.check("c: a newer one of those needs an administrator", bool(no) and version(COPY) == version(this), no or version(COPY))
    code, out = sudo(e, APP / "Contents/MacOS" / APP_NAME, "--uninstall-service", timeout=300)
    e.check("c: nothing of root's stays at the end", not there(FOLDER), f"exit {code}")
