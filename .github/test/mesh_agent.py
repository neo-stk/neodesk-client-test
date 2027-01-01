"""An unmodified MeshCentral agent on this computer with a NeoDesk server
beside it (jobs=mesh, neo-stk/neodesk#1333): it joins, runs a command, gives a
terminal and its files, and shows its desktop in the console's viewer, which
clicks and types in a window. The Windows agent is installed as its service,
as people have it.

Env: SERVER (the server's program), AGENT (MeshService64.exe), OUT."""
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import websocket

OUT = Path(os.environ["OUT"])
WORK = Path(os.environ.get("WORK", r"C:\mesh"))
BASE = "https://127.0.0.1:5443"
PASSWORD = secrets.token_hex(12) + "-A1"
SEEN = WORK / "seen.txt"
PLACES = WORK / "places.json"
failed = 0

WINDOW = '''
import json, sys, tkinter as tk
seen, places = sys.argv[1:3]
def log(text):
    with open(seen, "a", encoding="utf-8") as f: f.write(text + "\\n")
r = tk.Tk(); r.title("mesh test"); r.geometry("600x360+120+100"); r.attributes("-topmost", True)
tk.Label(r, text="Mesh desktop test", font=("Arial", 28)).pack(pady=16)
e = tk.Entry(r, font=("Arial", 22)); e.pack(pady=8); e.bind("<KeyRelease>", lambda ev: log("text " + e.get()))
b = tk.Button(r, text="Press", font=("Arial", 22), command=lambda: log("button")); b.pack(pady=8)
def note():
    r.lift()
    json.dump({"entry": [e.winfo_rootx() + e.winfo_width() // 2, e.winfo_rooty() + e.winfo_height() // 2],
               "button": [b.winfo_rootx() + b.winfo_width() // 2, b.winfo_rooty() + b.winfo_height() // 2],
               "screen": [r.winfo_screenwidth(), r.winfo_screenheight()]}, open(places, "w"))
r.after(1500, note); r.mainloop()
'''


def record(kind, name, detail=""):
    global failed
    failed += kind == "FAIL"
    line = f"{kind}\t{name}\t{str(detail)[:500]}".replace(PASSWORD, "***")
    print(line, flush=True)
    with (OUT / "results.txt").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(name, ok, detail=""):
    record("PASS" if ok else "FAIL", name, detail)
    return bool(ok)


def wait_for(what, seconds, step=1.0):
    end = time.monotonic() + seconds
    while True:
        try:
            got = what()
            if got:
                return got
        except (OSError, ValueError, KeyError):
            pass
        if time.monotonic() > end:
            return None
        time.sleep(step)


class Console:
    def __init__(self):
        insecure = ssl.create_default_context()
        insecure.check_hostname = False
        insecure.verify_mode = ssl.CERT_NONE
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(self.jar), urllib.request.HTTPSHandler(context=insecure))
        self.csrf = ""

    def call(self, method, path, body=None):
        headers = {"Accept": "application/json", "Content-Type": "application/json", "X-CSRF-Token": self.csrf}
        data = json.dumps(body).encode() if body is not None else None
        try:
            with self.opener.open(urllib.request.Request(BASE + path, data, headers, method=method), timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def json(self, method, path, body=None):
        status, text = self.call(method, path, body)
        answer = json.loads(text)
        return status, answer.get("data") if isinstance(answer.get("data"), (dict, list)) else answer

    def sign_in(self):
        self.csrf = self.json("GET", "/api/auth/login-page")[1]["csrf_token"]
        status, _ = self.call("POST", "/api/auth/login", {"username": "admin", "password": PASSWORD})
        boot = json.loads(self.call("GET", "/api/console/bootstrap")[1])
        self.csrf = boot.get("csrf_token") or boot.get("csrfToken") or ""
        return status == 200


def certificate():
    """A certificate for 127.0.0.1, which the agent pins from its settings"""
    import datetime
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=5))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False).sign(key, hashes.SHA256()))
    (WORK / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (WORK / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def start_server():
    certificate()
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    env.update(DATA_DIR=str(WORK / "console"), MESH_ENABLED="Y", HTTPS_ENABLED="Y", SSL_CERT_PATH=str(WORK / "cert.pem"), SSL_KEY_PATH=str(WORK / "key.pem"),
               MESH_WEB_CERT_FILE=str(WORK / "cert.pem"))
    log = (WORK / "server.log").open("ab")
    server = subprocess.Popen([os.environ["SERVER"], "-init-admin-pass", PASSWORD, "-db", "db.sqlite3", "-key-file", "id_ed25519", "-relay-servers", "127.0.0.1"],
                              cwd=WORK, env=env, stdout=log, stderr=subprocess.STDOUT)
    up = wait_for(lambda: Console().call("GET", "/api/auth/login-page")[0] == 200, 90)
    return server if check("the server answers over https", up) else None


class Relay:
    """A browser's side of a relay the console opens to the agent"""

    def __init__(self, console, device, kind, query=""):
        status, answer = console.json("POST", f"/api/mesh/devices/{device}/{kind}?relay_base=/{query}", {})
        if status != 200:
            raise ValueError(f"{kind}: {status} {answer}")
        # No timeout: a terminal is silent until somebody types
        self.ws = websocket.create_connection("wss" + BASE[5:] + answer["browser_url"], sslopt={"cert_reqs": ssl.CERT_NONE, "check_hostname": False}, timeout=20, origin=BASE)
        self.ws.settimeout(None)
        self.text, self.ended, self.frames, self.acks = "", "", [], None
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                _, data = self.ws.recv_data()
                self.text += data.decode("utf-8", "replace")
                self.frames.append(data)
                if self.acks and data[:1] == b"\0":  # the browser acknowledges a file's pieces
                    self.ws.send(json.dumps({"action": "downloadack", "reqid": self.acks}))
        except Exception as e:  # the socket closed
            self.ended = repr(e)

    def start(self, protocol):
        if not wait_for(lambda: self.text.startswith("c"), 15, 0.1):
            raise ValueError(f"no connect signal: {self.text!r} {self.ended}")
        self.text = ""
        self.ws.send(protocol)

    def close(self):
        self.ws.close()


def message(frame):
    """A frame as the JSON message it is, {} for a file's piece"""
    try:
        return json.loads(frame) if frame[:1] == b"{" else {}
    except ValueError:
        return {}


def desktop(device):
    """The console's viewer in a browser, as an operator uses it"""
    from playwright.sync_api import sync_playwright

    window = subprocess.Popen([sys.executable, "-c", WINDOW, str(SEEN), str(PLACES)])
    places = wait_for(lambda: PLACES.exists() and json.loads(PLACES.read_text()), 20)
    record("INFO", "the window's places", places)
    if not check("this runner has a desktop for the window", places):
        return
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(ignore_https_errors=True, viewport={"width": 1400, "height": 900}).new_page()
        page.goto(BASE + "/login")
        page.locator("input[type=password]").first.wait_for(timeout=30000)
        page.locator("input:not([type=password]):not([type=checkbox])").first.fill("admin")
        page.locator("input[type=password]").first.fill(PASSWORD)
        page.keyboard.press("Enter")
        page.wait_for_url(lambda url: "login" not in url, timeout=30000)
        page.goto(f"{BASE}/remote/{device}?standalone=1")
        look = """() => { const k = document.querySelector('canvas.session-canvas'); if (!k) return null; const r = k.getBoundingClientRect(), s = new Set();
            const d = k.width > 300 ? k.getContext('2d').getImageData(0, 0, k.width, k.height).data : []; for (let i = 0; i < d.length; i += 400) s.add((d[i] << 16) | (d[i + 1] << 8) | d[i + 2]);
            return { w: k.width, h: k.height, colours: s.size, r: [r.x, r.y, r.width, r.height] }; }"""
        seen = {}
        for _ in range(30):
            page.wait_for_timeout(1000)
            seen = page.evaluate(look) or {}
            if seen.get("colours", 0) > 5:
                break
        page.wait_for_timeout(2000)
        page.screenshot(path=str(OUT / "desktop.png"))
        if check("the desktop shows in the console", seen.get("colours", 0) > 5, seen):
            scale = min(seen["r"][2] / seen["w"], seen["r"][3] / seen["h"])
            left = seen["r"][0] + (seen["r"][2] - seen["w"] * scale) / 2
            top = seen["r"][1] + (seen["r"][3] - seen["h"] * scale) / 2
            zoom = seen["w"] / places["screen"][0]

            def click(place):
                page.mouse.click(left + place[0] * zoom * scale, top + place[1] * zoom * scale, delay=80)

            click(places["entry"])
            page.wait_for_timeout(800)
            page.keyboard.type("mesh works 42", delay=100)
            page.wait_for_timeout(1000)
            click(places["button"])
            page.wait_for_timeout(2500)
            page.screenshot(path=str(OUT / "desktop-after.png"))
            got = SEEN.read_text(encoding="utf-8").splitlines() if SEEN.exists() else []
            check("typing in the viewer reaches the window", "text mesh works 42" in got, got[-3:])
            check("one click presses the window's button once", got.count("button") == 1, got.count("button"))
        browser.close()
    window.kill()


def picture(name):
    """The screen as the person sees it; nothing where the runner has no Pillow"""
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(OUT / f"{name}.png")
    except Exception as e:
        record("INFO", f"no picture {name}", repr(e))


def questions(console, device):
    """The person at the computer is asked before a session (neo-stk/neodesk#1655)"""
    import ctypes

    groups = console.json("GET", "/api/mesh/groups")[1]["groups"]
    if "ask_person" not in groups[0]:
        record("INFO", "this server asks nobody", "")
        return
    user32 = ctypes.windll.user32

    def switches(on):
        console.call("POST", "/api/mesh/groups", {"groups": [dict(g, ask_person=on) for g in groups]})

    def box():
        return user32.FindWindowW(None, "NeoDesk")

    def words(window):
        out = []
        kind = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def one(child, _):
            text = ctypes.create_unicode_buffer(400)
            user32.GetWindowTextW(ctypes.c_void_p(child), text, 400)
            out.append(text.value)
            return True

        user32.EnumChildWindows(ctypes.c_void_p(window), kind(one), None)
        return " | ".join(w for w in out if w)

    def click(window, button):
        """On the button, through the desktop that was open before the group asked:
        the agent's box belongs to the system and takes no input from this program"""
        edges = (ctypes.c_long * 4)()
        user32.GetWindowRect(ctypes.c_void_p(user32.GetDlgItem(ctypes.c_void_p(window), button)), edges)
        x, y = (edges[0] + edges[2]) // 2, (edges[1] + edges[3]) // 2
        record("INFO", "the click", f"{x},{y}")
        for pressed in (0, 2, 4):  # move, left down, left up
            helper.ws.send_binary(bytes([0, 2, 0, 10, 0, pressed, x >> 8, x & 255, y >> 8, y & 255]))
            time.sleep(0.15)

    def states(relay):
        return [m["state"] for m in map(message, relay.frames) if m.get("type") == "ask"]

    def asked(kind, protocol, button, want):
        """button: 6 is Yes, 7 No, None lets the time run out"""
        name = f"{kind}, {want}"
        try:
            relay = Relay(console, device, kind)
            relay.start(protocol)
            window = wait_for(box, 20, 0.2)
            text = words(window) if window else ""
            record("INFO", f"the question: {name}", f"{text} {states(relay)}")
            picture(f"question-{kind}-{want}")
            check(f"the question names the account: {name}", "admin" in text, text)
            others = [f for f in relay.frames if f not in (b"c", b"cr") and message(f).get("type") != "ask"]
            check(f"nothing of the computer comes before the answer: {name}", not others, others[:2])
            if button and window:
                click(window, button)
            got = wait_for(lambda: [s for s in states(relay) if s != "waiting"], 45, 0.2)
            check(f"the answer reaches the console: {name}", got == [want], f"{got} {relay.ended}")
            more = wait_for(lambda: [f for f in relay.frames if f not in (b"c", b"cr") and message(f).get("type") != "ask" and f], 5, 0.2)
            check(f"the session {'opens' if want == 'allowed' else 'stays shut'}: {name}", bool(more) == (want == "allowed"), str(more)[:200])
            relay.close()
            time.sleep(1)
        except Exception as e:
            check(f"the question: {name}", False, repr(e))

    helper = Relay(console, device, "desktop")
    helper.start("2")
    time.sleep(3)
    switches(True)
    for _ in range(3):
        asked("desktop", "2", 7, "refused")
    asked("files", "5", 7, "refused")
    asked("terminal", "1", 6, "allowed")
    asked("desktop", "2", 6, "allowed")
    asked("desktop", "2", None, "timeout")
    helper.close()
    # Nobody at the unlocked screen: what does the agent do on a locked one?
    record("INFO", "lock", user32.LockWorkStation())
    time.sleep(4)
    try:
        relay = Relay(console, device, "desktop")
        relay.start("2")
        got = wait_for(lambda: [s for s in states(relay) if s != "waiting"], 45, 0.2)
        record("INFO", "the question on a locked computer", f"{got} {relay.ended}")
        check("a locked computer opens nothing by itself", got and got != ["allowed"], got)
        relay.close()
    except Exception as e:
        check("the question on a locked computer", False, repr(e))
    switches(False)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    server = start_server()
    if not server:
        return
    console = Console()
    check("the admin signs in", console.sign_in())
    status, settings = console.call("GET", "/api/mesh/download.msh?mesh_server=wss://127.0.0.1:5443/agent.ashx")
    check("the console gives the agent's settings file", status == 200 and b"MeshServer=" in settings, status)
    agent = WORK / "meshagent.exe"
    agent.write_bytes(Path(os.environ["AGENT"]).read_bytes())
    (WORK / "meshagent.msh").write_bytes(settings)
    record("INFO", "agent", f"MeshAgent 1.2.6 {hashlib.sha256(agent.read_bytes()).hexdigest()[:16]}")
    # copy-msh: the settings file beside the program goes with it
    installed = subprocess.run(f'"{agent}" -fullinstall --copy-msh="1"', cwd=WORK, capture_output=True, text=True, timeout=120)
    record("INFO", "agent install", f"exit {installed.returncode} {installed.stdout[-200:]} {installed.stderr[-200:]}")
    services = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Service 'Mesh Agent' | ForEach-Object { \"$($_.Name) $($_.Status)\" }"], capture_output=True, text=True).stdout.strip()
    check("the agent runs as its service", services.endswith("Running"), services)

    pending = wait_for(lambda: console.json("GET", "/api/enrollment/pending")[1], 60)
    if not check("the agent asks to join", pending, pending):
        about = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-ChildItem 'C:\\Program Files\\Mesh Agent' | Select-Object Name,Length | Out-String; "
                                "Get-Process MeshAgent | ForEach-Object { Get-NetTCPConnection -OwningProcess $_.Id -ErrorAction SilentlyContinue } | Out-String"], capture_output=True, text=True).stdout
        record("INFO", "the agent's folder and connections", " | ".join(about.split("\n")))
        return
    device = pending[0]["device_id"]
    check("the admin approves it", console.call("POST", f"/api/enrollment/approve/{device}", {})[0] == 200)
    # A waiting agent comes back after a pause of its own, and its reconnects
    # count for the server's limit (neodesk#1348). The status counts every
    # open connection, the device is online once the agent signed in.
    since = time.monotonic()

    def signed_in():
        return any(d["id"] == device and d.get("online") for d in console.json("GET", "/api/devices")[1]["devices"])

    online = wait_for(signed_in, 480)
    record("INFO", "from the approval to online", f"{time.monotonic() - since:.0f} s")
    if not check("the agent is online", online, online):
        return

    ran = WORK / "ran.txt"
    # Listed as online a moment before it takes orders
    status, answer = wait_for(lambda: (lambda got: got if got[0] == 200 else None)(
        console.call("POST", f"/api/mesh/devices/{device}/exec", {"command": f"whoami > {ran}", "shell": True})), 20) or (0, b"never taken")
    who = wait_for(lambda: ran.exists() and ran.read_text().strip(), 15)
    if not who:  # sent before the core ran, or never carried out?
        record("INFO", "the command again", console.call("POST", f"/api/mesh/devices/{device}/exec", {"command": f"whoami > {ran}", "shell": True})[0])
        who = wait_for(lambda: ran.exists() and ran.read_text().strip(), 15)
        record("INFO", "the second time", who)
    check("a command runs on the computer", who, f"{status} {answer[:80]} as {who}")

    try:
        terminal = Relay(console, device, "terminal")
        terminal.start("1")
        # The window's size right after the protocol, as the console sends it
        terminal.ws.send(json.dumps({"ctrlChannel": "102938", "type": "termsize", "cols": 101, "rows": 33}, separators=(",", ":")))
        prompt = wait_for(lambda: ">" in terminal.text or terminal.ended, 40, 0.2)
        ps = "Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'MeshAgent.exe','cmd.exe','conhost.exe' } | ForEach-Object { \"$($_.ProcessId) $($_.ParentProcessId) s$($_.SessionId) $($_.CommandLine)\" }"
        record("INFO", "processes", subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.replace("\n", " | "))
        time.sleep(3)
        terminal.ws.send_binary(b"mode con\r")
        got = wait_for(lambda: re.search(r"Columns:\s+101\b", terminal.text), 20, 0.2)
        check("the terminal opens and answers", prompt and "mode con" in terminal.text, repr(terminal.text[-400:]) + terminal.ended)
        check("the terminal has the window's size", got, "")
        check("the size is no input", "ctrlChannel" not in terminal.text)
        terminal.close()

        def left():
            return subprocess.run(["powershell", "-NoProfile", "-Command", "@(Get-CimInstance Win32_Process -Filter \"Name='MeshAgent.exe'\" | Where-Object CommandLine -match b64exec).Count"],
                                  capture_output=True, text=True).stdout.strip()

        check("leaving the terminal ends its process", wait_for(lambda: left() == "0", 20, 1), left())
    except Exception as e:
        check("the terminal opens and answers", False, repr(e))

    try:
        (WORK / "share").mkdir(exist_ok=True)
        (WORK / "share" / "a.folder").mkdir(exist_ok=True)
        # Bytes that could be taken for a message or a marker
        content = b"\x00{\x01" * 200_000
        (WORK / "share" / "one ä.bin").write_bytes(content)
        files = Relay(console, device, "files")
        files.start("5")
        time.sleep(1.5)

        def ask(**request):
            files.ws.send(json.dumps(request))

        def answer(action):
            return wait_for(lambda: next((m for m in map(message, files.frames) if m.get("action") == action), None), 30, 0.1)

        ask(action="ls", reqid=1, path=str(WORK / "share"))
        kinds = {e["n"]: e.get("t") for e in (answer("ls") or {}).get("dir", [])}
        check("the files and folders are listed", kinds == {"a.folder": 2, "one ä.bin": 3}, kinds)
        files.acks = 2
        ask(action="download", reqid=2, path=str(WORK / "share" / "one ä.bin"))
        done = answer("downloaddone")
        came = b"".join(f[1:] for f in files.frames if f[:1] == b"\0")
        check("a file comes over whole", done and came == content, f"{len(came)} of {len(content)} {files.ended}")
        ask(action="upload", reqid=3, path=str(WORK / "share" / "sent ä.bin"))
        for n in range(0, len(content), 65536):
            files.frames.clear()
            files.ws.send_binary(b"\0" + content[n:n + 65536])
            if not answer("uploadack"):
                break
        ask(action="uploaddone", reqid=3)
        done = answer("uploaddone")
        sent = WORK / "share" / "sent ä.bin"
        check("a file goes over whole", done and sent.read_bytes() == content, done)
        files.close()
    except Exception as e:
        check("the files are listed", False, repr(e))

    try:
        desktop(device)
    except Exception as e:
        check("the desktop shows in the console", False, repr(e))
    questions(console, device)
    check("the server still runs", server.poll() is None)
    server.terminate()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        check("the test runs through", False, repr(e))
    finally:
        log = WORK / "server.log"
        if log.exists():
            lines = [line for line in log.read_text(encoding="utf-8", errors="replace").replace(PASSWORD, "***").splitlines() if "[mesh" in line or "event:mesh" in line or "ERR" in line]
            (OUT / "server-mesh.txt").write_text("\n".join(lines[-300:]), encoding="utf-8")
        for log in (Path(r"C:\Program Files\Mesh Agent\MeshAgent.log"), WORK / "meshagent.log"):
            if log.exists():
                (OUT / ("agent-" + log.name)).write_bytes(log.read_bytes())
    sys.exit(1 if failed else 0)
