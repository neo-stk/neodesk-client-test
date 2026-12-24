"""Sessions on an installed NeoDesk Desktop on Linux (console_e2e.py, part
linux-session).

The service restarts the person's server process once a session window has
come and gone, at the earliest a minute after its start. So a window that
closes early ends the session with it (neodesk-client#420). A session that
starts later than that has to stay up, with its window on the person's screen;
a request without a password shows up there and can be accepted; and the
whiteboard draws the caller's pointer.

E2E_MODE=burst (oldburst with the released version) measures something else:
how often a long connection through a tunnel, such as Remote Desktop, ends
because 20 short ones arrive in the same moment. Each starts a session window
of its own, and one that quits can take the long connection with it.

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import collections
import concurrent.futures
import http.server
import re
import socket
import socketserver
import subprocess
import threading
import time
import urllib.request

from signin_screen import APP, prepare_caller, start_caller, stop_caller

SCREEN = ":88"
# The service restarts a server that is older than this
OLD_ENOUGH = 60
STAYS = 200
BUTTON = (26, 95, 208)  # the app's first button, about


def pids(e, what):
    return e.sh(f"pgrep -u {e.LINUX_PERSON} -f '^{APP} {what}'")[1].split()


def on_screen(e, command):
    """A command on the person's screen."""
    return e.sh(f"sudo env DISPLAY=:0 XAUTHORITY=/home/{e.LINUX_PERSON}/.Xauthority {command}")[1]


def windows(e):
    out = on_screen(e, "sh -c 'for w in $(xdotool search --onlyvisible --name .); do echo \"$w $(xdotool getwindowpid $w 2>/dev/null) $(xdotool getwindowgeometry --shell $w | tr \"\\n\" \" \") $(xdotool getwindowname $w)\"; done'")
    return [line for line in out.splitlines() if "WINDOW=" in line]


def window_of(e, owner):
    """Place and size of the visible window of one of these processes."""
    for line in windows(e):
        found = re.match(r"\d+ (\d+) .*?X=(-?\d+) Y=(-?\d+) WIDTH=(\d+) HEIGHT=(\d+)", line)
        if found and found[1] in owner and int(found[4]) > 100:
            return tuple(map(int, found.groups()[1:]))
    return None


def picture(e, name, display=":0"):
    path = e.OUT / f"session-{name}.png"
    if display == ":0":
        on_screen(e, f"import -window root '{path}'")
    else:
        e.sh(f"sudo import -display {display} -window root '{path}'")
    e.sh(f"sudo chmod a+r '{path}'")
    return path


def pixels(e, path, crop):
    out = subprocess.run(["convert", str(path), "-crop", crop, "+repage", "-depth", "8", "txt:-"], capture_output=True, text=True).stdout
    return {(int(x), int(y)): (int(r), int(g), int(b)) for x, y, r, g, b in re.findall(r"^(\d+),(\d+): \((\d+),(\d+),(\d+)", out, re.M)}


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        while data := self.request.recv(64):
            self.request.sendall(data)


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"PAGE")

    def log_message(self, *args):
        pass


def long_connection(start, seconds):
    """How long a connection that says something twice a second stays usable."""
    start.wait()
    began = time.time()
    try:
        with socket.create_connection(("127.0.0.1", 18090), 10) as s:
            s.settimeout(10)
            while time.time() - began < seconds:
                s.sendall(b"ping")
                if not s.recv(64):
                    return "ended", round(time.time() - began, 1)
                time.sleep(0.5)
    except OSError as error:
        return type(error).__name__, round(time.time() - began, 1)
    return "stayed", seconds


def short_connection(start):
    start.wait()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open("http://127.0.0.1:18080/", timeout=30).read() == b"PAGE"
    except OSError:
        return False


def burst(e, device_id, password, keep, rounds=25, shorts=20):
    for port, handler in ((8080, Page), (9090, Echo)):
        server = socketserver.ThreadingTCPServer(("127.0.0.1", port), handler, bind_and_activate=False)
        server.allow_reuse_address = server.daemon_threads = True
        server.request_queue_size = 64
        server.server_bind()
        server.server_activate()
        threading.Thread(target=server.serve_forever, daemon=True).start()
    keep('port_forwards = [[18080, "", 8080], [18090, "", 9090]]')
    proc = start_caller(SCREEN, "--port-forward", device_id, "--password", password)
    try:
        listening = e.wait_for(lambda: len(e.sh("ss -ltnH '( sport = :18080 or sport = :18090 )'")[1].split("\n")) > 2, 40, 1)
        e.check("w: both tunnels are open", bool(listening))
        time.sleep(3)
        ends, short, slowest = collections.Counter(), 0, []
        for _ in range(rounds):
            # Each round starts without a session window and with a server that stays
            e.wait_for(lambda: not pids(e, "--cm"), 30, 0.5)
            time.sleep(2)
            e.wait_for(lambda: len(pids(e, "--server")) == 1, 20, 1)
            start = threading.Event()
            with concurrent.futures.ThreadPoolExecutor(shorts + 1) as pool:
                long = pool.submit(long_connection, start, 8)
                others = [pool.submit(short_connection, start) for _ in range(shorts)]
                start.set()
                how, seconds = long.result()
                short += sum(o.result() for o in others)
            ends[how] += 1
            if how != "stayed":
                slowest.append(seconds)
        said = e.sh("sudo sh -c 'cat /home/*/.local/share/logs/*/server/*.log' | tr -d '\\000' | grep -oE 'Connection closed: .*' | sort | uniq -c | sort -rn | head -6")[1]
        e.info("w: how the long connections ended", f"{dict(ends)} of {rounds}, those that ended did after {slowest} s")
        e.info("w: short connections that got their page", f"{short} of {rounds * shorts}")
        e.info("w: what the computer says about the ends", " | ".join(said.split("\n")))
        e.check("w: a long connection survives short ones beside it", ends["stayed"] == rounds, dict(ends))
    finally:
        stop_caller(e, proc, "--port-forward")


def main(e, c, device_id, password):
    e.sh("command -v xdotool || sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xdotool")
    # The whiteboard needs a library the package doesn't ask for
    e.info("w: libxkbcommon-x11-0 came with the package", e.sh("dpkg -s libxkbcommon-x11-0")[0] == 0)
    e.sh("sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq libxkbcommon-x11-0")
    folder = prepare_caller(e, SCREEN)

    def keep(settings):
        subprocess.run(["sudo", "tee", f"{folder}/peers/{device_id}.toml"], text=True, stdout=subprocess.DEVNULL, input=f"{settings}\n[info]\nplatform = 'Linux'\n")

    if "burst" in e.MODE:
        return burst(e, device_id, password, keep)

    def old_enough():
        """The server process, once it is older than the service's minute."""
        def ready():
            now = pids(e, "--server")
            age = e.sh(f"ps -o etimes= -p {now[0]}")[1].strip() if len(now) == 1 else ""
            return age.isdigit() and int(age) > OLD_ENOUGH + 15 and now[0]
        return e.wait_for(ready, 150, 3)

    # The caller's pointer goes to the whiteboard; view-only is its condition
    keep("view_only = true\nshow_my_cursor = true")
    server = old_enough()
    e.check("w: the server process runs for more than a minute", bool(server), pids(e, "--server"))
    proc, began = start_caller(SCREEN, "--connect", device_id, "--password", password), time.time()
    try:
        came = e.wait_for(lambda: pids(e, "--cm"), 40, 1)
        e.check("w: a session opens", bool(came), came)
        time.sleep(6)
        place = window_of(e, pids(e, "--cm"))
        e.info("w: windows on the person's screen", windows(e))
        picture(e, "window")
        picture(e, "caller", SCREEN)
        e.check("w: the session window is on the person's screen", bool(place), place)
        e.check("w: the whiteboard runs", bool(e.wait_for(lambda: pids(e, "--whiteboard"), 15, 1)), pids(e, "--whiteboard"))
        for at in ("500 400", "800 500"):
            e.sh(f"sudo env DISPLAY={SCREEN} xdotool mousemove {at}")
            time.sleep(0.5)
            e.sh(f"sudo env DISPLAY={SCREEN} xdotool mousemove_relative 3 3")
            time.sleep(1.5)
            picture(e, f"whiteboard-{at.split()[0]}")
        gone = e.wait_for(lambda: pids(e, "--server") != [server] and f"after {time.time() - began:.0f} s", STAYS - (time.time() - began), 1)
        e.check(f"w: a session that starts after the first minute is still up after {STAYS} s", not gone, gone)
        e.check("w: its window is still there", bool(window_of(e, pids(e, "--cm"))), windows(e))
        e.check("w: the whiteboard still runs", bool(pids(e, "--whiteboard")), pids(e, "--whiteboard"))
        picture(e, "end")
    finally:
        stop_caller(e, proc, "--connect")
    e.check("w: the window goes with the session", bool(e.wait_for(lambda: not pids(e, "--cm"), 60, 1)), pids(e, "--cm"))

    # Without a password somebody has to let the caller in
    keep("")
    e.check("w: the service's restart after a session is over", bool(old_enough()), pids(e, "--server"))
    opened = lambda: int(e.sh("sudo sh -c 'cat /home/*/.local/share/logs/*/server/*.log' | tr -d '\\000' | grep -c 'new video service'")[1].strip().splitlines()[-1] or 0)  # noqa: E731
    before = opened()
    proc = start_caller(SCREEN, "--connect", device_id)
    try:
        place = e.wait_for(lambda: window_of(e, pids(e, "--cm")), 40, 1)
        time.sleep(4)
        place = window_of(e, pids(e, "--cm"))
        asked = picture(e, "asked")
        if e.check("w: a request without a password shows up", bool(place), windows(e)):
            x, y, width, height = place
            blue = [at for at, colour in pixels(e, asked, f"{width}x{height}+{max(x, 0)}+{max(y, 0)}").items() if all(abs(a - b) < 14 for a, b in zip(colour, BUTTON))]
            e.check("w: nobody is in before the person says yes", opened() == before, opened() - before)
            if e.check("w: it has a button to accept", len(blue) > 400, len(blue)):
                at = [x + sorted(p[0] for p in blue)[len(blue) // 2], y + sorted(p[1] for p in blue)[len(blue) // 2]]
                on_screen(e, f"xdotool mousemove {at[0]} {at[1]} sleep 0.5 click 1")
                e.check("w: a click on it lets the caller in", bool(e.wait_for(lambda: opened() > before, 20, 1)), at)
                time.sleep(4)
                picture(e, "accepted")
                picture(e, "accepted-caller", SCREEN)
    finally:
        stop_caller(e, proc, "--connect")
