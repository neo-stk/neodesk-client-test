"""The end of a session on a Mac (console_e2e.py, part mac-session;
neodesk-client#385).

The Mac calls itself: a second NeoDesk Desktop with a home of its own keeps
privacy mode and Lock after session end for this computer. When its session
ends, the Mac has to be locked. The lock used to get lost now and then while
privacy mode was going off, so E2E_MODE=privacy runs on several Macs (n in the
matrix); E2E_MODE=plain ends a session without privacy mode. A Mac does one
round, since it stays locked.

E2E_MODE=session is an ordinary session instead: the web Viewer shows the
Mac and types into a window there, and a second app fetches a folder.

The app needs the screen and the accessibility permission. A runner has
nobody to grant them, so they are written into the system's own list, which
works only where the runner image allows it; the part says so if not.

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import hashlib
import os
import random
import re
import subprocess
import time
from pathlib import Path

APP = Path("/Applications/NeoDesk Desktop.app")
BIN = APP / "Contents/MacOS/NeoDesk Desktop"
TCC = "/Library/Application Support/com.apple.TCC/TCC.db"
HOME = Path("/tmp/nd-caller")
LOCKED = """import CoreGraphics
let d = CGSessionCopyCurrentDictionary() as? [String: Any]
print(d?["CGSSessionScreenIsLocked"] as? Int ?? 0)"""


# A window that writes down what is typed into it, and a click at a place
RECEIVER = """import AppKit
let out = CommandLine.arguments[1]
let app = NSApplication.shared; app.setActivationPolicy(.regular)
let screen = NSScreen.main!.frame
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: screen.width, height: screen.height - 60), styleMask: [.titled], backing: .buffered, defer: false)
let text = NSTextView(frame: window.contentView!.bounds); text.isAutomaticTextReplacementEnabled = false; text.isAutomaticSpellingCorrectionEnabled = false
window.contentView!.addSubview(text); window.title = "receiver"; window.level = .floating
window.makeKeyAndOrderFront(nil); window.makeFirstResponder(text); app.activate(ignoringOtherApps: true)
Timer.scheduledTimer(withTimeInterval: 0.3, repeats: true) { _ in try? text.string.write(toFile: out, atomically: true, encoding: .utf8) }
app.run()"""
CLICK = """import CoreGraphics
import Foundation
let at = CGPoint(x: Double(CommandLine.arguments[1])!, y: Double(CommandLine.arguments[2])!)
for kind in [CGEventType.mouseMoved, .leftMouseDown, .leftMouseUp] { CGEvent(mouseEventSource: nil, mouseType: kind, mouseCursorPosition: at, mouseButton: .left)!.post(tap: .cghidEventTap); usleep(150000) }"""


def tree(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "folder" for p in folder.rglob("*")} if folder.is_dir() else {}


def ordinary_session(e, device_id, password, env, host_log):
    """The screen and the keyboard with the web Viewer, files with the app."""
    for name, source in (("receiver", RECEIVER), ("click", CLICK)):
        (e.WORK / f"{name}.swift").write_text(source, encoding="utf-8")
        code, out = e.run(["swiftc", "-o", str(e.WORK / name), str(e.WORK / f"{name}.swift")], 240)
        e.check(f"m: the lab's {name} is built", code == 0, out.strip()[-300:])
    typed, words = e.WORK / "typed.txt", "neodesk types 1234"
    receiver = subprocess.Popen([str(e.WORK / "receiver"), str(typed)])
    try:
        time.sleep(3)
        os.environ["VIEWER_TYPE"] = words
        report = e.viewer_session(device_id, password, "mac")
        e.check("m: a session shows the Mac's screen", bool(report.get("frame")), report.get("notes", [])[-3:])
        got = typed.read_text(encoding="utf-8") if typed.exists() else ""
        e.check("m: what the caller types arrives on the Mac", words in got, repr(got)[:200])
    finally:
        os.environ.pop("VIEWER_TYPE", None)
        receiver.kill()
    source = Path.home() / "!in"
    (source / "tief ü").mkdir(parents=True, exist_ok=True)
    (source / "eins ä.txt").write_text("eins", encoding="utf-8")
    (source / "tief ü" / "bild.bin").write_bytes(os.urandom(1500000))
    HOME.mkdir(parents=True, exist_ok=True)
    caller = subprocess.Popen([str(BIN), "--file-transfer", device_id, "--password", password], env={**env, "HOME": str(HOME)},
                              stdout=(e.OUT / "mac-caller.log").open("ab"), stderr=subprocess.STDOUT)
    try:
        def window():
            _, out = e.run(["swift", str(e.HERE / "windows.swift"), "neodesk"], 90)
            return next((line for line in out.splitlines() if "File transfer" in line or "layer=0" in line and str(caller.pid) in line), None)
        place = e.wait_for(window, 60, 3)
        time.sleep(8)
        place = window() or place
        e.info("m: the file window", place)
        e.run(["screencapture", "-x", str(e.OUT / "mac-files.png")], 30)
        at = re.search(r"(-?\d+)[ ,]+(-?\d+)[ ,]+(\d+)[ x,]+(\d+)\D*$", place or "")
        if e.check("m: the file window opens", bool(at), place):
            x, y, width = int(at[1]), int(at[2]), int(at[3])
            # The first row of the other computer's folder, then Receive, whose
            # place depends on the width: 451 of 1024 and 555 of 1300
            for dx, dy in ((width * 680 // 1300, 266), (451 + (width - 1024) * 104 // 276, 204)):
                e.run([str(e.WORK / "click"), str(x + dx), str(y + dy)], 20)
                time.sleep(1)
            e.wait_for(lambda: tree(HOME / "!in") == tree(source), 40, 2)
            e.run(["screencapture", "-x", str(e.OUT / "mac-files-received.png")], 30)
            e.check("m: a folder arrives from the Mac", tree(HOME / "!in") == tree(source), f"{sorted(tree(HOME / '!in'))} of {sorted(tree(source))}")
    finally:
        caller.kill()


def app(e, *args):
    _, out = e.run([str(BIN), *args], 60)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def grant(e):
    """The permissions, for the app's bundle ID, in the system's list."""
    _, columns = e.run(["sudo", "sqlite3", TCC, "SELECT name FROM pragma_table_info('access')"], 30)
    have = columns.split()
    e.info("m: the system's permission list", " ".join(have)[:300])
    if "auth_value" not in have:
        return False
    row = {"client": "'sk.neode.neodesk'", "client_type": 0, "auth_value": 2, "auth_reason": 4, "auth_version": 1, "indirect_object_identifier": "'UNUSED'",
           "indirect_object_identifier_type": 0, "flags": 0, "last_modified": int(time.time())}
    row = {k: v for k, v in row.items() if k in have}
    good = True
    for service in ("kTCCServiceScreenCapture", "kTCCServiceAccessibility", "kTCCServicePostEvent", "kTCCServiceListenEvent"):
        code, out = e.run(["sudo", "sqlite3", TCC, f"INSERT OR REPLACE INTO access (service, {', '.join(row)}) VALUES ('{service}', {', '.join(map(str, row.values()))})"], 30)
        good = good and code == 0
        if code:
            e.info(f"m: {service}", out.strip()[-200:])
    e.run(["sudo", "pkill", "-x", "tccd"], 30)
    return good


def main(e, c):
    dmg = next(iter(sorted(Path("run-desktop").rglob("*.dmg"))), None)
    if not e.check("m: the Desktop build's disk image is there", bool(dmg), dmg):
        return
    point = e.WORK / "desktop-image"
    point.mkdir(exist_ok=True)
    e.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(point), str(dmg)], 120)
    e.run(["ditto", str(point / APP.name), str(APP)], 180)
    e.run(["hdiutil", "detach", str(point), "-force"], 60)
    if not e.check("m: NeoDesk Desktop is in /Applications", BIN.exists()):
        return
    e.build_under_test(app(e, "--version"))
    granted = grant(e)
    e.check("m: the app gets the screen and the accessibility permission", granted)
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    host = subprocess.Popen([str(BIN), "--server"], env=env, stdout=(e.OUT / "mac-host.log").open("ab"), stderr=subprocess.STDOUT)
    device_id = e.wait_for(lambda: re.fullmatch(r"\d{6,}", app(e, "--get-id")) and app(e, "--get-id"), 90, 3) or ""
    if not e.check("m: the Mac has an ID", bool(device_id), device_id):
        return host.kill()
    e.set_server_by_cli(lambda option, value: e.run(["sudo", str(BIN), "--option", option, value], 60))
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    e.run(["sudo", str(BIN), "--password", password], 60)
    e.run(["sudo", str(BIN), "--option", "enable-privacy-mode", "Y"], 60)
    e.approve_if_waiting(c, "m", device_id)
    e.check("m: the server sees the Mac online", bool(e.wait_for(lambda: e.online(device_id), 90, 3)))

    probe = e.WORK / "locked.swift"
    probe.write_text(LOCKED, encoding="utf-8")
    e.run(["swiftc", "-o", str(e.WORK / "locked"), str(probe)], 240)
    locked = lambda: e.run([str(e.WORK / "locked")], 20)[1].strip().endswith("1")  # noqa: E731
    host_log = lambda: "".join(p.read_text(encoding="utf-8", errors="replace") for p in (Path.home() / "Library/Logs").glob("NeoDesk*/**/*.log"))  # noqa: E731

    if e.MODE == "session":
        try:
            ordinary_session(e, device_id, password, env, host_log)
        finally:
            host.kill()
            e.run(["pkill", "-f", "NeoDesk Desktop"], 30)
        return
    privacy = e.MODE != "plain"
    peers = next((HOME / "Library/Preferences").glob("*eo[dD]esk*"), HOME / "Library/Preferences/sk.neode.NeoDesk-Desktop") / "peers"
    peers.mkdir(parents=True, exist_ok=True)
    (peers / f"{device_id}.toml").write_text(f"lock_after_session_end = true\nprivacy_mode = {str(privacy).lower()}\n[info]\nplatform = 'Mac OS'\n", encoding="utf-8")
    opened = host_log().count("Connection opened")
    caller = None
    try:
        e.check("m: the Mac isn't locked before the session", not locked())
        caller = subprocess.Popen([str(BIN), "--connect", device_id, "--password", password], env={**env, "HOME": str(HOME)},
                                  stdout=(e.OUT / "mac-caller.log").open("ab"), stderr=subprocess.STDOUT)
        e.check("m: the session opens", bool(e.wait_for(lambda: host_log().count("Connection opened") > opened, 60, 2)))
        time.sleep(12)
        e.run(["screencapture", "-x", str(e.OUT / "mac-session.png")], 30)
        e.info("m: privacy mode in the log", [line[-160:] for line in host_log().splitlines() if "rivacy" in line][-4:])
        e.check("m: the Mac isn't locked during the session", not locked())
        caller.terminate()
        try:
            caller.wait(15)
        except subprocess.TimeoutExpired:
            caller.kill()
        e.check(f"m: the Mac is locked after a session {'with' if privacy else 'without'} privacy mode", bool(e.wait_for(locked, 20, 1)))
    finally:
        if caller and caller.poll() is None:
            caller.kill()
        host.kill()
        e.run(["pkill", "-f", "NeoDesk Desktop"], 30)
