"""NeoDesk Desktop on Linux as a signed-in person runs it, one thing per
mode (console_e2e.py, part linux-checks; neo-stk/neodesk#1143).

    sockets    who gets an answer at the app's sockets
    login      terminals in the person's session and at the login screen
    waiting    the clipboard while a caller waits for the person's answer
    channels   the service's input channels when the active desktop changes

Each also runs as old-<mode> with the released Desktop of old_desktop. With
desktop-v1.6.0 a check made with `e.guard` has to see the opposite there,
which shows that it can tell the difference.

`e` is console_e2e itself, whose checks and helpers this uses.
"""

import random
import subprocess
import time
from pathlib import Path

from signin_screen import prepare_caller, start_caller, stop_caller

PERSON_X = "env DISPLAY=:0 XAUTHORITY=/home/{0}/.Xauthority"
# The connection window: 380x600, its switches and Allow, from its corner
WINDOW = (380, 600)
KEYBOARD, CLIPBOARD, ALLOW = (341, 434), (341, 472), (276, 545)
# The caller is always this release: it takes every clipboard it is sent,
# where a later one drops what comes before it is let in
CALLER = "/opt/ndcaller/usr/share/neodesk/neodesk"


def main(e, c, device_id, mode):
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    e.linux_app("--password", password)
    {"sockets": lambda: sockets(e), "login": lambda: e.linux_terminals(device_id, password),
     "waiting": lambda: waiting(e, device_id), "channels": lambda: channels(e)}[mode]()


def waiting(e, device_id):
    """w: somebody calls without a password. Until the person allows it
    nothing they copy reaches the caller, whatever switches they touch in
    the window that asks."""
    screen = ":88"
    deb = next(p for p in Path("run-caller").rglob("*.deb") if p.is_file())
    e.sh(f"sudo mkdir -p /opt/ndcaller && sudo dpkg-deb -x '{deb}' /opt/ndcaller; command -v xclip || sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xclip")
    prepare_caller(e, screen)
    person = f"sudo -u {e.LINUX_PERSON} " + PERSON_X.format(e.LINUX_PERSON)

    def copy(text):
        e.sh(f"echo -n '{text}' | sudo -u {e.LINUX_PERSON} tee /home/{e.LINUX_PERSON}/clip >/dev/null; "
             f"{person} sh -c 'nohup xclip -selection clipboard -i /home/{e.LINUX_PERSON}/clip >/dev/null 2>&1 &'")

    def callers():
        return e.sh(f"sudo env DISPLAY={screen} timeout 3 xclip -o -selection clipboard 2>/dev/null")[1].strip()

    def corner():
        """Where the window that asks lies."""
        for window in e.sh(f"{person} xdotool search --onlyvisible --name NeoDesk 2>/dev/null")[1].split():
            shape = dict(line.split("=") for line in e.sh(f"{person} xdotool getwindowgeometry --shell {window} 2>/dev/null")[1].split() if "=" in line)
            if (int(shape.get("WIDTH", 0)), int(shape.get("HEIGHT", 0))) == WINDOW:
                return int(shape["X"]), int(shape["Y"])
        return None

    def click(at):
        e.sh(f"{person} xdotool mousemove {place[0] + at[0]} {place[1] + at[1]} sleep 0.3 click 1")

    def picture(name):
        file = e.OUT / f"waiting-{name}.png"
        e.sh(f"{person} import -window root png:- > '{file}'")

    e.sh(f"echo -n own | sudo env DISPLAY={screen} sh -c 'nohup xclip -selection clipboard -i >/dev/null 2>&1'")
    proc = start_caller(screen, "--connect", device_id, app=CALLER)
    try:
        place = e.wait_for(corner, 60, 1)
        time.sleep(3)
        picture("asks")
        if not e.check("w: the window asks the person", bool(place), place):
            return
        copy("one")
        time.sleep(4)
        e.check("w: what the person copies stays here while the caller waits", callers() == "own", callers())
        for name, switch, text in (("clipboard", CLIPBOARD, "two"), ("keyboard", KEYBOARD, "three")):
            click(switch)
            time.sleep(1.5)
            picture(f"{name}-off")
            click(switch)
            time.sleep(1.5)
            copy(text)
            time.sleep(4)
            got = callers()
            e.guard(f"w: also after the {name} switch was turned off and on", got == "own", got == text, got)
        click(ALLOW)
        time.sleep(8)
        copy("four")
        e.check("w: once the person allows it the caller gets what they copy", bool(e.wait_for(lambda: callers() == "four", 20, 1)), callers())
        picture("allowed")
    finally:
        stop_caller(e, proc, "--connect", app=CALLER)


HOLDER = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <poll.h>
#include <unistd.h>
#include <sys/socket.h>
#include <sys/un.h>
/* Loaded into a program: opens the socket ND_HOLD, says so, keeps it open
   without a word and says when the other end closes it. */
__attribute__((constructor)) static void hold(void) {
  const char *path = getenv("ND_HOLD");
  if (!path) return;
  struct sockaddr_un a = {.sun_family = AF_UNIX};
  strncpy(a.sun_path, path, sizeof a.sun_path - 1);
  int s = socket(AF_UNIX, SOCK_STREAM, 0);
  if (connect(s, (struct sockaddr *)&a, sizeof a)) { puts("missing"); fflush(stdout); _exit(1); }
  puts("open"); fflush(stdout);
  struct pollfd p = {.fd = s, .events = POLLIN};
  char b[4096];
  while (poll(&p, 1, 240000) > 0) if (read(s, b, sizeof b) <= 0) { puts("closed"); fflush(stdout); _exit(0); }
  puts("kept"); fflush(stdout); _exit(0);
}
"""


class Holders:
    """Stand-ins for the app: its program, or another one, with a
    connection to one of the root service's sockets held open."""

    def __init__(self, e):
        self.e, self.folder, self.logs = e, Path("/tmp/ndhold"), {}
        e.sh(f"sudo rm -rf {self.folder}; mkdir {self.folder}; chmod 755 {self.folder}")
        (self.folder / "hold.c").write_text(HOLDER, encoding="ascii")
        code, out = e.sh(f"gcc -shared -fPIC -o {self.folder}/hold.so {self.folder}/hold.c")
        e.check("the stand-in is built", code == 0, out[-300:])

    def start(self, name, socket, account="root", program="/usr/share/neodesk/neodesk"):
        self.logs[name] = self.folder / f"{name}.txt"
        subprocess.Popen(["sh", "-c", f"sudo -u {account} env LD_PRELOAD={self.folder}/hold.so ND_HOLD=/tmp/neodesk-service/ipc{socket} {program} > {self.logs[name]} 2>&1"])

    def said(self, name):
        return self.logs[name].read_text(encoding="utf-8", errors="replace").split()

    def end(self):
        self.e.sh("sudo pkill -f 'neodes[k]$'; true")


def sockets(e):
    """The refusals of console_e2e.linux_sockets, and what decides them at
    the root service's sockets: the same connection is let in with the
    app's program as root, and not with another program or account. (The
    mouse's ends by itself without a screen size.)"""
    e.linux_sockets()
    holders = Holders(e)
    names = ("_service", "_service_audit", "_uinput_keyboard", "_uinput_control")
    e.sh("sudo modprobe uinput; true")
    for name in names:
        holders.start(f"app{name}", name)
        holders.start(f"other{name}", name, program="/usr/bin/env")
        holders.start(f"account{name}", name, account="nobody")
    time.sleep(8)
    for name in names:
        if name == "_uinput_keyboard" and not Path("/dev/uinput").exists():
            continue
        for who, what, want in (("app", "the app's program as root is let in", ["open"]), ("other", "another program as root isn't", ["open", "closed"]),
                                ("account", "nor is the app's program as another account", ["open", "closed"])):
            got = holders.said(who + name)
            e.check(f"s: ipc{name}: {what}", got == want, got)
    holders.end()


def channels(e):
    """i: the app's connections to the root service's input channels end
    when another desktop becomes the active one. A stand-in for the app,
    started by root, holds them."""
    # The keyboard's ends by itself on a computer that can't make a virtual
    # one, and the mouse's without a screen size. All share the code that
    # ends them
    e.sh("sudo modprobe uinput; true")
    names = ("keyboard", "control") if Path("/dev/uinput").exists() else ("control",)
    e.info("i: the channels", names)
    holders = Holders(e)
    for name in names:
        holders.start(name, f"_uinput_{name}")
    time.sleep(6)
    for name in names:
        e.check(f"i: the {name} channel stays open for the app", holders.said(name) == ["open"], holders.said(name))
    shown, out = e.desktop_session("greeter")
    e.check("i: the login screen is the active session", shown, out)
    time.sleep(10)
    for name in names:
        got = holders.said(name)
        e.guard(f"i: the {name} channel ends with the change", got == ["open", "closed"], got == ["open"], got)
    shown, out = e.desktop_session("back")
    e.check("i: the person's session is active again", shown, out)
    time.sleep(5)
    holders.start("again", "_uinput_control")
    time.sleep(6)
    e.check("i: a new connection is taken", holders.said("again") == ["open"], holders.said("again"))
    holders.end()
