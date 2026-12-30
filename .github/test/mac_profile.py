#!/usr/bin/env python3
"""What NeoDesk Desktop on macOS keeps of the profile of the person who is
signed in, when it is updated and when its background service is installed for
the first time (test repo only).

KIND=update: the released NeoDesk Client (1.5.0) with its background service.
NeoDesk Desktop is put into Applications, started, and installs its service.
KIND=first: NeoDesk Desktop alone, used without a service, which it then
installs. The API address is http, so a person's proxy stays behind.
KIND=first-id: the same with an ID server only, whose API address is http too.
KIND=first-https: the same with an https API, so a person's proxy comes over.
KIND=no-service: the released NeoDesk Client, used without a service; then
NeoDesk Desktop as in KIND=update.
KIND=agent (APP=companion): the Support Agent of support-v0.0.12, put into
Applications from its archive, as "NeoDesk Client.app", with its background
service; then NeoDesk Companion as in KIND=update (neodesk-client#597). The
Companion calls nobody, so NeoDesk Desktop (CALLER_DMG) does.
KIND=beside (APP=companion): the released NeoDesk Client with its service,
which has the same name, and the Companion beside it: both stay.
The update by the app's own updater is KIND=silent of mac_release_update.py,
which uses Profile from here when WHO is set.

WHO=person: the account at the screen is taken out of the administrators first.
WHO=admin: it stays one.

The profile has a password, an unlock PIN, two-factor authentication, a
Telegram bot, a trusted device, a proxy, and open and locked settings. The
server's name leads somewhere only through the proxy (socks_proxy.py). With
KIND=first and first-https so does the address of the API, one that is nobody's
(192.0.2.0/24).

Set with the app's own commands: the password, the PIN and the settings.
Written into the settings files, as the app writes them: the proxy, two-factor
authentication, the bot and the trusted device, which have no command. With
KIND=first all of it is written: without a service the app keeps what a command
sets for the service, not in the person's profile.

Env: OLD_DMG, OLD_SRC, NEW_DMG, SERVER_BIN, KIND, WHO, OUT. Needs PyNaCl.
"""

import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from pathlib import Path

import secret_box

HERE = Path(__file__).resolve().parent
# mac_cli_home.py and mac_first_line.py also take the Companion (APP=companion),
# whose launchd jobs and sockets have names of their own
COMPANION = os.environ.get("APP") == "companion"
NEW, OLD = "NeoDesk Companion" if COMPANION else "NeoDesk Desktop", "NeoDesk Client"
STEM = "neodesk-companion" if COMPANION else "neodesk"
DAEMON, AGENT = f"/Library/LaunchDaemons/sk.neode.{STEM}_service.plist", f"/Library/LaunchAgents/sk.neode.{STEM}_server.plist"
SERVICE, AGENT_JOB = f"system/sk.neode.{STEM}_service", f"sk.neode.{STEM}_server"
# The jobs of the old app: the Companion's was on the ones of Desktop then
OLD_DAEMON, OLD_AGENT = "/Library/LaunchDaemons/sk.neode.neodesk_service.plist", "/Library/LaunchAgents/sk.neode.neodesk_server.plist"
OLD_SERVICE, OLD_AGENT_JOB = "system/sk.neode.neodesk_service", "sk.neode.neodesk_server"
SUPPORT = os.environ.get("KIND") == "agent"
# What the old app calls itself, in its settings and its log
OLD_PRODUCT = "NeoDesk Support Agent" if SUPPORT else OLD
UPDATES = ("update", "agent")
CALLER = "NeoDesk Desktop"
SERVER_NAME = "desk.e2e.invalid"
# The app looks this name up itself, in the hosts file
API_NAME, API_ADDRESS, API_PORT = "api.e2e.invalid", "192.0.2.10", 8443
HTTPS_API = f"https://{API_NAME}:{API_PORT}"
PROXY_PORT = 1081
# Not the default 21118, which the server has on this computer
DIRECT = "21888"
PIN = "2468"
NARROW = {"enable-terminal": "N", "enable-lan-discovery": "N", "ip-blacklist": "192.0.2.7",
          "whitelist": "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"}
LOCKED = {"access-mode": "custom", "approve-mode": "password", "verification-method": "use-both-passwords", "direct-server": "Y",
          "direct-access-port": DIRECT, "allow-remote-config-modification": "Y", "enable-record-session": "N"}
NOTE, PROXY_NOTE = "nd-locks-left", "nd-install-proxy"


def sh(*args, timeout=120, **more):
    try:
        p = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout, **more)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return p.returncode, p.stdout + p.stderr


def wait_for(test, seconds, every=2):
    until = time.monotonic() + seconds
    while True:
        value = test()
        if value or time.monotonic() > until:
            return value
        time.sleep(every)


def short(data):
    data = data.encode() if isinstance(data, str) else data
    return hashlib.sha256(data).hexdigest()[:12] if data else ""


def opened(value):
    """What a value the app stored holds, as bytes."""
    try:
        return secret_box.open_value(value) or b""
    except Exception:  # not sealed with this computer's key
        return b"?" + value.encode()


def to_toml(table):
    lines, tables = [], []
    for name, value in table.items():
        key = json.dumps(name)
        if isinstance(value, dict):
            tables.append(f"\n[{key}]\n" + "".join(f"{json.dumps(k)} = {json.dumps(v)}\n" for k, v in value.items()))
        else:
            lines.append(f"{key} = {json.dumps(value)}\n")
    return "".join(lines + tables)


def logged_at(line):
    """When the server wrote the line: 2026/12/27 16:57:12, or since 4.3 as
    2026-12-30T16:57:12 with its offset after the seconds."""
    m = re.match(r"(\d{4})[/-](\d\d)[/-](\d\d)[ T](\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:?\d\d)?", line)
    if not m:
        return 0
    zone = (m[5] or "").replace("Z", "+00:00")
    return datetime.datetime.fromisoformat(f"{m[1]}-{m[2]}-{m[3]}T{m[4]}{zone}").timestamp()


class Profile:
    def __init__(self, out, check, info):
        self.out, self.check, self.info = Path(out), check, info
        self.work = Path(tempfile.mkdtemp())
        self.password, self.admin_password = (f"Nd-{os.urandom(6).hex()}" for _ in range(2))
        self.proxy_login = ("e2e", os.urandom(6).hex())
        self.totp = os.urandom(20)
        self.user, self.uid = sh("id", "-un")[1].strip(), os.getuid()
        self.proxy_log = self.out / "proxy.log"
        self.children, self.key, self.shots = [], "", 0
        self.api_server = "http://127.0.0.1:21114"

    # --- the lab ------------------------------------------------------------

    def signed_in_as(self, who):
        """The account at the screen, as an administrator or as no one special.
        sudo stays allowed for this script either way."""
        sh("sudo", "sh", "-c", f"echo '{self.user} ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/e2e; chmod 440 /etc/sudoers.d/e2e")
        if who == "person":
            sh("sudo", "dseditgroup", "-o", "edit", "-d", self.user, "-t", "user", "admin")
        # macOS answers from before for a moment
        wait_for(lambda: self.is_admin()[0] == (who == "admin"), 60)
        self.stays(who)

    def is_admin(self):
        """Whether the account is an administrator, as the app asks macOS."""
        code, out = sh("/usr/sbin/dseditgroup", "-o", "checkmember", "-m", self.user, "admin")
        return code == 0, out.strip()

    def stays(self, who, when=""):
        admin, out = self.is_admin()
        console = sh("stat", "-f", "%Su", "/dev/console")[1].strip()
        self.check(f"{when}the account at the screen is {'an administrator' if who == 'admin' else 'no administrator'}",
                   admin == (who == "admin") and console == self.user, f"{out} / at the screen: {console}")

    def start(self):
        """The server, and the proxy that alone knows its name."""
        # The bot's name leads nowhere
        sh("sudo", "sh", "-c", "echo '127.0.0.1 api.telegram.org # neodesk-no-releases' >> /etc/hosts")
        folder = self.work / "server"
        folder.mkdir()
        self.children.append(subprocess.Popen(
            [os.environ["SERVER_BIN"], "-init-admin-pass", self.admin_password, "-db", "./e2e.sqlite3", "-key-file", "./id_ed25519"], cwd=folder,
            env={**os.environ, "ENROLLMENT_MODE": "open", "RELAY_SERVERS": "127.0.0.1:21117"}, stdout=(self.out / "server.log").open("ab"), stderr=subprocess.STDOUT))
        self.start_proxy()
        public = folder / "id_ed25519.pub"
        # It asks for the time first, which takes long where names don't resolve
        self.check("the server runs", wait_for(lambda: self.api("/api/health") is not None and public.exists(), 300))
        self.key = public.read_text().strip()
        self.check("nothing but the proxy knows the server's name", sh("curl", "-s", "--max-time", "5", f"http://{SERVER_NAME}:21114/api/health")[0] == 6)
        code, out = sh("curl", "-sf", "--socks5-hostname", f"{':'.join(self.proxy_login)}@127.0.0.1:{PROXY_PORT}", f"http://{SERVER_NAME}:21114/api/health")
        self.check("the proxy leads to the server", code == 0, out[:200])
        for tool in ("read_text", "click"):
            code, out = sh("swiftc", "-O", "-o", self.work / tool, HERE / f"{tool}.swift", timeout=300)
            self.check(f"{tool} is built", code == 0, out[-300:])

    def start_proxy(self):
        self.proxy = subprocess.Popen([sys.executable, str(HERE / "socks_proxy.py"), str(PROXY_PORT), *self.proxy_login, f"{SERVER_NAME},{API_NAME},{API_ADDRESS}", str(self.proxy_log)])
        self.children.append(self.proxy)

    def start_http(self):
        """The server's API as http, under a name whose address is nobody's."""
        sh("sudo", "sh", "-c", f"echo '{API_ADDRESS} {API_NAME} # neodesk-no-releases' >> /etc/hosts; dscacheutil -flushcache; killall -HUP mDNSResponder")
        self.api_server = f"http://{API_NAME}:21114"
        code, out = sh("curl", "-s", "--max-time", "8", f"{self.api_server}/api/health")
        self.check("the http API doesn't answer directly", code in (7, 28), f"curl {code} {out[:200]}")

    def start_https(self):
        """The same as https."""
        folder = self.work / "tls"
        sh(sys.executable, HERE / "fake_github.py", "make-cert", folder, API_NAME)
        sh("sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot", "-k", "/Library/Keychains/System.keychain", folder / "ca.pem")
        sh("sudo", "sh", "-c", f"echo '{API_ADDRESS} {API_NAME} # neodesk-no-releases' >> /etc/hosts; dscacheutil -flushcache; killall -HUP mDNSResponder")
        self.children.append(subprocess.Popen([sys.executable, str(HERE / "tls_front.py"), str(API_PORT), "21114", str(folder / "server.pem"), str(folder / "server.key")]))
        self.api_server = HTTPS_API
        time.sleep(3)
        code, out = sh("curl", "-s", "--max-time", "8", "--cacert", folder / "ca.pem", f"{HTTPS_API}/api/health")
        self.check("the https API doesn't answer directly", code in (7, 28), f"curl {code} {out[:200]}")
        code, out = sh("curl", "-s", "--max-time", "8", "--cacert", folder / "ca.pem", "--socks5", f"{':'.join(self.proxy_login)}@127.0.0.1:{PROXY_PORT}", f"{HTTPS_API}/api/health")
        self.check("the https API answers through the proxy", code == 0 and "ok" in out, f"curl {code} {out[:200]}")

    def stop(self):
        for child in self.children:
            child.kill()

    def api(self, path, token=None, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:21114{path}", headers={"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {}),
                                         data=json.dumps(body).encode() if body else None)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
                return json.loads(answer.read() or b"{}")
        except (OSError, ValueError):
            return None

    def online(self, identity):
        login = self.api("/api/auth/login", body={"username": "admin", "password": self.admin_password}) or {}
        peer = self.api(f"/api/peers/{identity}", login.get("token") or login.get("access_token")) or {}
        return peer.get("live_online") is True

    def registered(self, identity, since):
        """Whether the server took the app's registration. 1.5.0 connects anew
        every 19 seconds through a proxy and never counts as online."""
        lines = (self.out / "server.log").read_text(errors="replace").splitlines()
        return any(f"PK registered for {identity} " in line and logged_at(line) >= since for line in lines if line[:2] == "20")

    def through_proxy(self, since, target=f"{SERVER_NAME}:21116"):
        lines = self.proxy_log.read_text().splitlines() if self.proxy_log.exists() else []
        return [line for line in lines if int(line.split()[0]) >= since and line.split()[1] == target and line.endswith(" connected")]

    def carried(self, since, target):
        """The bytes there and back of the connections to it that ended."""
        lines = self.proxy_log.read_text().splitlines()
        counts = [re.search(r"ended, (\d+) bytes there and (\d+) back", line) for line in lines if int(line.split()[0]) >= since and line.split()[1] == target]
        return [sum(int(m[i]) for m in counts if m) for i in (1, 2)]

    # --- the settings files -------------------------------------------------

    def folder(self, app, root=False):
        home = Path("/var/root") if root else Path.home()
        app = OLD_PRODUCT if app == OLD else app
        return home / "Library/Preferences" / f"sk.neode.{app.replace(' ', '-')}"

    def read(self, app, root=False):
        """The file with the key and the one with the settings."""
        out = []
        for part in ("", "2"):
            code, text = sh("sudo", "cat", self.folder(app, root) / f"{OLD_PRODUCT if app == OLD else app}{part}.toml")
            out.append(tomllib.loads(text) if code == 0 else {})
        return out

    def write(self, app, part, table, root=False):
        path = self.folder(app, root) / f"{OLD_PRODUCT if app == OLD else app}{part}.toml"
        subprocess.run(["sudo", "sh", "-c", 'umask 077; cat > "$1"', "_", str(path)], input=to_toml(table), text=True, check=True)
        if not root:
            sh("sudo", "chown", self.user, path)

    def facts(self, app, root=False):
        """What the profile holds, secrets as a short hash."""
        key, settings = self.read(app, root)
        options, socks = settings.get("options", {}), settings.get("socks") or {}

        def sealed(option, field):
            try:
                return short(opened(bytes(json.loads(options[option])[field]).decode()))
            except (KeyError, ValueError):
                return ""
        try:
            trusted = len(json.loads(opened(settings.get("trusted_devices", "")) or b"[]"))
        except ValueError:
            trusted = "?"
        numbers = [n for half in key.get("key_pair") or [] for n in half]
        return {
            "ID": (opened(key.get("enc_id", "")).decode(errors="replace") or key.get("id", "")),
            "device key": short(bytes(numbers)),
            "password": short(opened(key.get("password", ""))),
            "unlock PIN": short(opened(settings.get("unlock_pin", ""))),
            "two-factor authentication": sealed("2fa", "secret"),
            "Telegram bot": sealed("bot", "token"),
            "trusted devices": trusted,
            "proxy": f"{socks['proxy']} {socks.get('username')} {short(opened(socks.get('password', '')))}" if socks.get("proxy") else "",
            "options": {name: options.get(name, "") for name in (*self.open_options(), *NARROW, *LOCKED)},
            "note": options.get(NOTE, ""),
            "note about the proxy": options.get(PROXY_NOTE, ""),
        }

    def open_options(self):
        return {"custom-rendezvous-server": SERVER_NAME, "relay-server": SERVER_NAME, **({"api-server": self.api_server} if self.api_server else {}),
                "key": self.key, "profile-test-marker": "kept", "enable-check-update": "N"}

    def said(self, name, facts):
        self.info(name, json.dumps(facts, sort_keys=True))

    # --- the profile --------------------------------------------------------

    def set_commands(self, program):
        """The settings, the PIN and the password, with the app's commands."""
        for name, value in {**self.open_options(), **NARROW, **LOCKED}.items():
            sh("sudo", "-H", program, "--option", name, value)
        for command in (("--set-unlock-pin", PIN), ("--password", self.password)):
            code, out = sh("sudo", "-H", program, *command)
            self.info(f"{command[0]}", f"exit {code} {out.strip()[-200:]}")

    def write_all(self, app):
        """What set_commands sets, into the files of the stopped app."""
        key, settings = self.read(app)
        key["salt"] = key.get("salt") or os.urandom(16).hex()
        hashed = b"00" + base64.b64encode(hashlib.sha256((self.password + key["salt"]).encode()).digest())
        key["password"] = "01" + secret_box.seal(hashed)[2:]
        settings["unlock_pin"] = secret_box.seal(PIN.encode())
        settings.setdefault("options", {}).update({**self.open_options(), **NARROW, **LOCKED})
        self.write(app, "", key)
        self.write(app, "2", settings)

    def add_rest(self, app, root=False):
        """What has no command, into the settings of the stopped app."""
        _, settings = self.read(app, root)
        sealed = lambda data: list(secret_box.seal(data).encode())  # noqa: E731
        now = int(time.time())
        settings["socks"] = {"proxy": f"127.0.0.1:{PROXY_PORT}", "username": self.proxy_login[0], "password": secret_box.seal(self.proxy_login[1].encode())}
        settings["trusted_devices"] = secret_box.seal(json.dumps([
            {"hwid": [7] * 32, "key": [7] * 32, "time": now * 1000, "id": "123456789", "name": "e2e", "platform": "Linux"}]).encode())
        options = settings.setdefault("options", {})
        options["2fa"] = json.dumps({"name": "e2e", "secret": sealed(self.totp), "digits": 6, "created_at": now}, separators=(",", ":"))
        options["bot"] = json.dumps({"token": sealed(b"1:e2e"), "chat_id": "1"}, separators=(",", ":"))
        self.write(app, "2", settings, root)

    def is_set(self, facts):
        """The profile has everything before the update or the install."""
        missing = [name for name in ("ID", "device key", "password", "unlock PIN", "two-factor authentication", "Telegram bot", "proxy") if not facts[name]]
        wrong = {k: v for k, v in facts["options"].items() if v != {**self.open_options(), **NARROW, **LOCKED}[k]}
        self.check("before: the profile has the password, the PIN, two-factor authentication, the bot, the proxy and the settings", not missing and not wrong, f"missing {missing}, other settings {wrong}")
        self.said("before", facts)

    def kept(self, what, before, after):
        for name in ("ID", "device key", "password", "unlock PIN", "two-factor authentication", "Telegram bot", "proxy"):
            self.check(f"{what}: the same {name}", after[name] and after[name] == before[name], f"{before[name]} / {after[name]}")
        changed = {k: (v, after["options"][k]) for k, v in before["options"].items() if after["options"][k] != v}
        self.check(f"{what}: the same settings, open and locked", not changed, changed)
        self.check(f"{what}: no note that something stayed behind", not after["note"] and not after["note about the proxy"], f"{after['note']} {after['note about the proxy']}")
        # A release from before 1.7 stored trusted devices in another form,
        # which the app drops when it reads them
        self.info(f"{what}: trusted devices", f"{before['trusted devices']} / {after['trusted devices']}")
        self.said(what, after)

    def left(self, what, before, after):
        for name in ("ID", "device key"):
            self.check(f"{what}: the same {name}", after[name] and after[name] == before[name], f"{before[name]} / {after[name]}")
        came = {k: after["options"][k] for k in (*self.open_options(), *NARROW)}
        self.check(f"{what}: the server, the open settings and what only narrows access came over", came == {**self.open_options(), **NARROW}, came)
        for name in ("password", "unlock PIN", "two-factor authentication", "Telegram bot", "trusted devices"):
            self.check(f"{what}: {name} stayed behind", not after[name], after[name])
        if self.api_server == HTTPS_API:
            self.check(f"{what}: the proxy came over, with its user and password", after["proxy"] and after["proxy"] == before["proxy"], f"{before['proxy']} / {after['proxy']}")
        else:
            self.check(f"{what}: proxy stayed behind", not after["proxy"], after["proxy"])
        wanted = f"127.0.0.1:{PROXY_PORT}" if self.api_server == HTTPS_API else "left"
        self.check(f"{what}: the service notes what became of the proxy", after["note about the proxy"] == wanted, after["note about the proxy"])
        locked = {k: after["options"][k] for k in LOCKED if after["options"][k]}
        self.check(f"{what}: the other locked settings stayed behind", not locked, locked)
        self.check(f"{what}: the service notes it", after["note"] == "2fa", after["note"])
        self.said(what, after)

    def add_rest_with_service(self):
        """add_rest for a Mac whose service holds the settings."""
        # The agent took the commands and hands them on
        self.check("before: the service has the password", wait_for(lambda: self.facts(NEW, root=True)["password"], 60))
        sh("launchctl", "bootout", f"gui/{self.uid}/{AGENT_JOB}")
        sh("sudo", "launchctl", "bootout", SERVICE)
        time.sleep(8)
        self.add_rest(NEW, root=True)
        sh("sudo", "launchctl", "bootstrap", "system", DAEMON)
        sh("launchctl", "bootstrap", f"gui/{self.uid}", AGENT)
        time.sleep(20)

    def updated(self, what, before, identity, since):
        """After the app's own updater ran: everything is there and works."""
        program = Path(f"/Applications/{NEW}.app/Contents/MacOS/{NEW}")
        self.check(f"{what}: no new install is noted", not self.marked())
        self.kept(what, before, self.facts(NEW, root=True))
        self.check(f"{what}: the app reaches its server, through the proxy", wait_for(lambda: self.online(identity), 120, 3) and self.through_proxy(since), self.through_proxy(since)[-1:])
        text = self.home(NEW, "home")
        self.check(f"{what}: the home page has no notice", text and not re.search(r"didn.?t take over", text, re.I))
        self.quit(NEW)
        answer = self.call(what.replace(" ", "-"), program, identity, self.password)
        self.check(f"{what}: the password and the two-factor code let the caller in", answer == "2fa, then in", answer)

    def set_proxy_again(self):
        """What an administrator sets in the settings: the proxy, written into
        the stopped service's settings, as no command sets it."""
        sh("launchctl", "bootout", f"gui/{self.uid}/{AGENT_JOB}")
        sh("sudo", "launchctl", "bootout", SERVICE)
        time.sleep(8)
        _, settings = self.read(NEW, root=True)
        settings["socks"] = {"proxy": f"127.0.0.1:{PROXY_PORT}", "username": self.proxy_login[0], "password": secret_box.seal(self.proxy_login[1].encode())}
        self.write(NEW, "2", settings, root=True)
        sh("sudo", "launchctl", "bootstrap", "system", DAEMON)
        sh("launchctl", "bootstrap", f"gui/{self.uid}", AGENT)
        time.sleep(20)

    def only_through_proxy(self, identity, installed):
        """The Mac is online through the proxy, and not without it."""
        self.check("after: the app reaches its server, through the proxy", wait_for(lambda: self.online(identity), 120, 3) and self.through_proxy(installed), self.through_proxy(installed)[-1:])
        api = f"{API_ADDRESS}:{API_PORT}"
        self.check("after: the app reaches the https API, through the proxy", wait_for(lambda: self.carried(installed, api)[1] > 0, 120, 3),
                   f"{len(self.through_proxy(installed, api))} connections, bytes there and back {self.carried(installed, api)}")
        self.proxy.kill()
        time.sleep(2)
        off = int(time.time())
        self.check("while the proxy is off, the Mac is offline", wait_for(lambda: not self.online(identity), 180, 3))
        # The server notes a computer as last online when it marks it offline,
        # and says for 30 seconds more that it is online
        time.sleep(75)
        self.check("and stays offline", not self.online(identity))
        self.check(f"in the {time.time() - off:.0f} seconds without the proxy nothing of the Mac reached the server", not self.registered(identity, off))
        self.start_proxy()
        self.check("with the proxy again, the Mac is online", wait_for(lambda: self.online(identity), 180, 3))

    def asked(self, program):
        """The text of macOS' question for the password, as the person's install
        shows it. Nobody answers it: the question is ended and nothing is
        installed."""
        there = lambda: sh("pgrep", "-x", "SecurityAgent")[0] == 0  # noqa: E731
        install = subprocess.Popen([str(program), "--install-service"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if not wait_for(there, 60, 1):
                return ""
            time.sleep(4)
            picture = self.out / "question-for-the-password.png"
            window = [line.split("\t")[0] for line in sh("swift", HERE / "windows.swift", "securityagent")[1].splitlines() if line.count("\t") == 5]
            sh("screencapture", "-x", *(("-o", "-l", window[0]) if window else ()), picture)
            # The question's text is small for the reader
            large = self.work / "question.png"
            width = int(sh("sips", "-g", "pixelWidth", picture)[1].split()[-1])
            sh("sips", "--resampleWidth", width * 3, picture, "--out", large)
            return " ".join(line.partition("\t")[2] for line in sh(self.work / "read_text", large)[1].splitlines())
        finally:
            sh("sudo", "pkill", "-x", "SecurityAgent")
            try:
                install.wait(60)
            except subprocess.TimeoutExpired:
                install.kill()
            sh("pkill", "-x", "osascript")
            time.sleep(3)

    def marked(self):
        return sh("sudo", "test", "-e", self.folder(NEW, True) / f"{NEW}.installed")[0] == 0

    # --- the app ------------------------------------------------------------

    def windows(self, pid=None):
        lines = [line.split("\t") for line in sh("swift", HERE / "windows.swift", "neodesk")[1].splitlines()]
        return [w for w in lines if len(w) == 6 and w[4] == "layer=0" and (pid is None or w[1] == str(pid))]

    def text(self, name, pid=None, click=None):
        """The text in the app's windows, which are also kept as pictures.
        Clicks on the text `click`."""
        found = []
        for window in self.windows(pid):
            self.shots += 1
            picture = self.out / f"{self.shots:02d}-{name}.png"
            sh("screencapture", "-x", "-o", "-l", window[0], picture)
            for line in sh(self.work / "read_text", picture)[1].splitlines():
                place, _, text = line.partition("\t")
                found.append(text)
                if click and text.strip() == click:
                    left, top, width, height = map(float, re.findall(r"-?[\d.]+", window[5]))
                    x, y = map(float, place.split())
                    sh(self.work / "click", left + x * width, top + y * height)
        return "\n".join(found)

    def home(self, app, name):
        """The text on the home page of the app, started as a person does."""
        sh("open", "-a", f"/Applications/{app}.app")
        time.sleep(20)
        text = lambda: " ".join(self.text(name).split())  # noqa: E731
        last = [""]

        def ready():
            last[0] = text()
            return last[0] and "service isn't running" not in last[0].replace("\u2019", "'")
        self.check(f"{name}: the app doesn't say that its service isn't running", wait_for(ready, 60, 5))
        self.info(f"{name}: the text in the window", last[0][:1200])
        return last[0]

    def quit(self, app):
        # The window only: "quit app" also ends the agent
        for line in sh("ps", "-axo", "pid=,command=")[1].splitlines():
            if line.strip().endswith(f"/Applications/{app}.app/Contents/MacOS/{app}"):
                sh("sudo", "kill", line.split()[0])
        time.sleep(3)

    def code(self):
        if time.time() % 30 > 20:
            time.sleep(30 - time.time() % 30)
        digest = hmac.new(self.totp, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
        at = digest[-1] & 15
        return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"

    def call(self, what, program, target, password, server=SERVER_NAME):
        """Connects to this Mac as another computer would, a second app with a
        home of its own: to its ID through `server`, or straight to its address,
        which only 1.5.0 takes. The answer: 2fa, wrong, or what its window says."""
        home = Path(f"/tmp/nd-caller-{self.shots}")
        folder = home / "Library/Preferences" / self.folder(program.name).name
        folder.mkdir(parents=True)
        settings = {"options": {"custom-rendezvous-server": server, "relay-server": server, "key": self.key}}
        if server == SERVER_NAME:
            settings["socks"] = {"proxy": f"127.0.0.1:{PROXY_PORT}", "username": self.proxy_login[0], "password": secret_box.seal(self.proxy_login[1].encode())}
        (folder / f"{program.name}2.toml").write_text(to_toml(settings), encoding="utf-8")
        caller = subprocess.Popen([str(program), "--connect", target, "--password", password], env={**os.environ, "HOME": str(home)},
                                  stdout=(self.out / "caller.log").open("ab"), stderr=subprocess.STDOUT)
        # A direct connection has no server that vouches for the other computer
        said = lambda text: "2fa" if re.search(r"two.?factor|verification code|2fa", text, re.I) else "wrong" if re.search(r"wrong password", text, re.I) else ""  # noqa: E731
        try:
            last = [""]

            def answer():
                last[0] = self.text(what, caller.pid, click="Continue")
                return said(last[0])
            got = wait_for(answer, 60, 3) or " ".join(last[0].split())[:300]
            if got == "2fa":
                sh("osascript", "-e", f'tell application "System Events" to set frontmost of (first process whose unix id is {caller.pid}) to true')
                time.sleep(1)
                typed = sh("osascript", "-e", f'tell application "System Events"\nkeystroke "{self.code()}"\ndelay 1\nkey code 36\nend tell')
                gone = wait_for(lambda: (text := self.text(f"{what}-code", caller.pid)) and not re.search(r"two.?factor|verification code|logging in", text, re.I), 40, 4)
                self.info(f"{what}: after the code", f"{'the session opens' if gone else 'the question stays'} {typed[1].strip()[:200]}")
                got = "2fa, then in" if gone else got
            return got
        finally:
            caller.kill()
            time.sleep(3)


# --- the cases of this file ----------------------------------------------------

def main():
    out, kind, who = Path(os.environ["OUT"]), os.environ["KIND"], os.environ["WHO"]
    out.mkdir(parents=True, exist_ok=True)
    failures = []

    def record(state, name, detail=""):
        line = f"{state}\t{name}\t{detail}"
        print(line, flush=True)
        with (out / "results.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def check(name, ok, detail=""):
        record("PASS" if ok else "FAIL", name, detail)
        if not ok:
            failures.append(name)
        return bool(ok)

    p = Profile(out, check, lambda name, detail="": record("INFO", name, detail))
    new_program = Path(f"/Applications/{NEW}.app/Contents/MacOS/{NEW}")
    first = kind.startswith("first")
    old_app = NEW if first else OLD
    program = Path(f"/Applications/{old_app}.app/Contents/MacOS/{old_app}")
    try:
        p.signed_in_as(who)
        p.start()
        if kind == "beside":
            beside(p, check)
            return 1 if failures else 0
        if kind == "first-https":
            p.start_https()
        elif kind == "first":
            p.start_http()
        elif kind == "first-id":
            p.api_server = ""
        put_app(Path(os.environ["NEW_DMG"] if first else os.environ["OLD_DMG"]), old_app, p.user if who == "admin" else "root")
        if kind in UPDATES:
            install_released(p, Path(os.environ["OLD_SRC"]))
        else:
            sh("open", "-a", f"/Applications/{old_app}.app")
            time.sleep(20)
        identity = wait_for(lambda: (found := re.findall(r"^\d{6,}$", sh(program, "--get-id")[1], re.M)) and found[-1], 90) or ""
        check("before: the app has an ID", identity, sh(program, "--version")[1].strip()[-40:])
        # The Support Agent takes no commands under this name, only what a
        # person sets in its window, which goes into their settings files
        if not first and not SUPPORT:
            p.set_commands(program)
            time.sleep(5)
        stop_app(p, old_app)
        if first or SUPPORT:
            p.write_all(old_app)
        p.add_rest(old_app)
        since = int(time.time())
        start_app(p, old_app, kind)
        if SUPPORT:
            p.said("before: root's profile of the Support Agent", p.facts(old_app, root=True))
            if not p.facts(old_app)["password"]:
                # Its service handed its own empty settings back: both have them
                p.info("before: the service's settings replaced the person's, now both have them")
                stop_app(p, old_app)
                sh("sudo", "launchctl", "bootout", OLD_SERVICE)
                time.sleep(5)
                p.write_all(old_app)
                p.add_rest(old_app)
                sh("sudo", "mkdir", "-p", p.folder(old_app, True))
                for part in ("", "2"):
                    sh("sudo", "cp", p.folder(old_app) / f"{OLD_PRODUCT}{part}.toml", p.folder(old_app, True) / f"{OLD_PRODUCT}{part}.toml")
                sh("sudo", "launchctl", "bootstrap", "system", OLD_DAEMON)
                start_app(p, old_app, kind)
        check("before: the app reaches its server, through the proxy", wait_for(lambda: p.registered(identity, since), 120, 3) and p.through_proxy(since), p.through_proxy(since)[-1:])
        before = p.facts(old_app)
        owners = sh("stat", "-f", "%Su", *p.folder(old_app).glob("*.toml"))[1].split()
        check("before: the settings files are the person's own", set(owners) == {p.user}, owners)
        p.is_set(before)
        if not SUPPORT:
            answer = p.call("before", program, identity if first else f"127.0.0.1:{DIRECT}", p.password)
            check("before: the password opens the Mac, and it asks for the two-factor code", answer.startswith("2fa"), answer)
        if kind not in UPDATES:
            stop_app(p, old_app)  # The app's own server, which has no service
        check("before: no service of the app has noted an install", not p.marked())
        jobs = [f for f in ((OLD_DAEMON, OLD_AGENT) if kind in UPDATES else (DAEMON, AGENT)) if Path(f).exists()]
        check(f"before: the background service is {'' if kind in UPDATES else 'not '}installed", len(jobs) == (2 if kind in UPDATES else 0), jobs)
        if SUPPORT:
            body = Path(OLD_DAEMON).read_text(encoding="utf-8")
            check("before: it is the Support Agent's, started from NeoDesk Client.app", f"/Applications/{OLD}.app/Contents/MacOS/service" in body and "support agent_service.err" in body, body[-700:])

        # The person puts the new app into Applications, starts it and has it
        # install its service
        if not first:
            put_app(Path(os.environ["NEW_DMG"]), NEW, p.user if who == "admin" else "root")
        sh("open", "-a", f"/Applications/{NEW}.app")
        time.sleep(25)
        p.text("before-the-install")
        person = p.facts(NEW)
        p.said("the person's profile under the new app", person)
        since = int(time.time())
        if first and who == "person":
            question = p.asked(new_program)
            p.info("the question for the password", question[:900])
            check("macOS asks for the password", question)
            stays = re.search(r"doesn.?t take over the proxy", question, re.I)
            check(f"the question {'does not say' if kind == 'first-https' else 'says'} that the proxy stays behind", question and bool(stays) != (kind == "first-https"))
            check("without an answer nothing is installed", not Path(DAEMON).exists() and not p.marked())
        p.stays(who, "at the install: ")
        said = install(p, new_program)
        if who == "person" and kind not in UPDATES:
            stays = re.search(r"doesn.?t take over the proxy", said, re.I)
            check(f"the install's output {'does not say' if kind == 'first-https' else 'says'} that the proxy stays behind", bool(stays) != (kind == "first-https"), said[-300:])
        installed = int(time.time())
        whole = kind in UPDATES or who == "admin"
        check(f"the install {'notes no new install' if kind in UPDATES else 'notes a new install'}", p.marked() == (kind not in UPDATES))
        if SUPPORT:
            check("the old app is gone from Applications", not Path(f"/Applications/{OLD}.app").exists())
            check("and so are its jobs", not Path(OLD_DAEMON).exists() and not Path(OLD_AGENT).exists() and sh("sudo", "launchctl", "print", OLD_SERVICE)[0] != 0)
            check("the Companion has its own", Path(DAEMON).exists() and Path(AGENT).exists())
            put_app(Path(os.environ["CALLER_DMG"]), CALLER, "root")
        compare = p.kept if whole else p.left
        after = p.facts(NEW, root=True)
        compare("after", before, after)
        p.said("the person's profile after it", p.facts(NEW))
        if SUPPORT and after["ID"] and after["ID"] != identity:
            # Another ID is its own finding above. The rest asks under it
            p.info("the rest calls the Mac by its new ID", f"{identity} / {after['ID']}")
            identity = after["ID"]

        p.quit(NEW)
        text = p.home(NEW, "home")
        said = re.search(r"didn.?t take over the permanent password", text, re.I)
        check(f"the home page {'has no notice' if whole else 'shows the notice'}", bool(said) != whole and text)
        if not whole:
            check("the notice names two-factor authentication", re.search(r"two.?factor authentication", text, re.I))
            wanted = rf"go through the proxy 127\.0\.0\.1:{PROXY_PORT}" if kind == "first-https" else r"your proxy wasn.?t taken over|that includes the proxy"
            check(f"the notice says that the proxy {'came over, with its address' if kind == 'first-https' else 'stayed behind too'}", re.search(wanted, text, re.I))
            check("the notice has neither the proxy's user nor its password", p.proxy_login[1] not in text and f"{p.proxy_login[0]}:" not in text)
        p.quit(NEW)
        now = wait_for(lambda: (found := re.findall(r"^\d{6,}$", sh(new_program, "--get-id")[1], re.M)) and found[-1], 60)
        check("after: the app answers with the same ID", now == identity, f"{identity} / {now}")

        if whole:
            check("after: the app reaches its server, through the proxy", wait_for(lambda: p.online(identity), 120, 3) and p.through_proxy(since), p.through_proxy(since)[-1:])
            answer = p.call("after", Path(f"/Applications/{CALLER}.app/Contents/MacOS/{CALLER}") if SUPPORT else new_program, identity, p.password)
            if SUPPORT:
                # A Companion takes no password but one its server's console set
                # (companion_policy.rs): its person is asked
                check("after: the call reaches the Mac, whose person is asked", "accept your request" in answer, answer)
            else:
                check("after: the password opens the Mac, and it asks for the two-factor code", answer.startswith("2fa"), answer)
                check("after: the two-factor code lets the caller in", answer == "2fa, then in", answer)
        elif kind == "first-https":
            p.only_through_proxy(identity, installed)
        else:
            # 1.5.0's API address, 127.0.0.1, needs no proxy
            check("after: the Mac can't reach its server", kind == "no-service" or wait_for(lambda: not p.online(identity), 180, 3))
            check("after: the app uses no proxy", not p.through_proxy(installed), p.through_proxy(installed)[-2:])
            listening = sh("nc", "-z", "-w", "3", "127.0.0.1", DIRECT)[0] == 0
            check("after: direct access is off", not listening)

        # Everything is the service's own by now: it stays over a restart
        sh("sudo", "launchctl", "kickstart", "-k", SERVICE)
        sh("launchctl", "kickstart", "-k", f"gui/{p.uid}/{AGENT_JOB}")
        time.sleep(30)
        compare("after a restart", before, p.facts(NEW, root=True))
        if whole:
            check("after a restart: the app reaches its server", wait_for(lambda: p.online(identity), 120, 3))
        elif kind == "first-https":
            check("after a restart: the app reaches its server", wait_for(lambda: p.online(identity), 120, 3))
            sh("sudo", "-H", new_program, "--password", "New-" + p.password)
            time.sleep(5)
            answer = p.call("old-password", new_program, identity, p.password)
            check("a call through the proxy reaches the Mac, and the password from before opens nothing", answer == "wrong", answer)
        else:
            # The way to set them again: an administrator, for this Mac. The
            # server under an address that needs no proxy
            for command in (("--password", "New-" + p.password), ("--option", "relay-server", "127.0.0.1"), ("--option", "custom-rendezvous-server", "127.0.0.1")):
                sh("sudo", "-H", new_program, *command)
            again = wait_for(lambda: p.facts(NEW, root=True)["password"], 30)
            check("an administrator sets a new password", again and again != before["password"])
            check("with a server it reaches, the Mac is online", wait_for(lambda: p.online(identity), 120, 3))
            answer = p.call("old-password", new_program, identity, p.password, "127.0.0.1")
            check("the password from before opens nothing", answer == "wrong", answer)
            for name in ("relay-server", "custom-rendezvous-server"):
                sh("sudo", "-H", new_program, "--option", name, SERVER_NAME)
            check("under the name only the proxy knows, the Mac goes offline", kind == "no-service" or wait_for(lambda: not p.online(identity), 180, 3))
            again = int(time.time())
            p.set_proxy_again()
            check("with the proxy set again, the Mac is online through it", wait_for(lambda: p.online(identity), 120, 3) and p.through_proxy(again), p.through_proxy(again)[-1:])
    finally:
        sh("screencapture", "-x", out / "screen.png")
        logs = f"for f in /var/root/Library/Logs/NeoDesk*/*.log /var/root/Library/Logs/NeoDesk*/*/*.log; do echo \"== $f\"; tail -n 300 \"$f\"; done"
        (out / "root.log").write_text(sh("sudo", "sh", "-c", logs)[1], encoding="utf-8")
        (out / "person.log").write_text(sh("sh", "-c", logs.replace("/var/root", str(Path.home()).replace(" ", "\\ ")))[1], encoding="utf-8")
        p.stop()
    print(f"{len(failures)} failed")
    return 1 if failures else 0


def put_app(dmg, name, owner):
    mount = Path(tempfile.mkdtemp())
    app = f"/Applications/{name}.app"
    if str(dmg).endswith(".tar.gz"):
        sh("tar", "-xzf", dmg, "-C", mount)
        sh("sudo", "ditto", next(mount.rglob(f"{name}.app")), app, timeout=300)
        sh("sudo", "xattr", "-cr", app)
        sh("sudo", "chown", "-R", owner, app)
        return
    code, out = sh("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, dmg)
    if code:
        sys.exit(f"{dmg}: {out}")
    sh("sudo", "rm", "-rf", app)
    sh("sudo", "ditto", mount / f"{name}.app", app, timeout=300)
    sh("hdiutil", "detach", mount, "-force")
    sh("sudo", "xattr", "-cr", app)
    sh("sudo", "chown", "-R", owner, app)


def install_released(p, source):
    """1.5.0's install of its service: its script and launchd files, filled in
    as the app does, run as root."""
    sh("open", "-a", f"/Applications/{OLD}.app")
    time.sleep(20)
    p.quit(OLD)
    folder = source / "src/platform/privileges_scripts"
    fill = lambda name: (folder / name).read_text(encoding="utf-8-sig").replace("com.carriez.rustdesk", "sk.neode.neodesk").replace("rustdesk", OLD_PRODUCT.lower()).replace("RustDesk", OLD_PRODUCT)  # noqa: E731
    code, out = sh("sudo", "osascript", "-e", fill("install.scpt"), fill("daemon.plist"), fill("agent.plist"), p.user)
    p.info("the released app's install", f"exit {code} {out.strip()[-300:]}")
    sh("launchctl", "load", "-w", OLD_AGENT)
    time.sleep(10)


def beside(p, check):
    """An old NeoDesk Desktop, whose app has the name the Support Agent's had
    in its archive: the Companion doesn't take it for one."""
    program = Path(f"/Applications/{OLD}.app/Contents/MacOS/{OLD}")
    put_app(Path(os.environ["OLD_DMG"]), OLD, "root")
    install_released(p, Path(os.environ["OLD_SRC"]))
    identity = wait_for(lambda: (found := re.findall(r"^\d{6,}$", sh(program, "--get-id")[1], re.M)) and found[-1], 90) or ""
    check("before: Desktop has an ID and its service", identity and Path(OLD_DAEMON).exists(), identity)
    p.set_commands(program)
    time.sleep(8)

    def service_state():
        """What launchd says about Desktop's service: whether it runs, and how
        it last ended. 1.5.0 names its program without quotes, so the space in
        "NeoDesk Client.app" can keep it from starting."""
        printed = sh("sudo", "launchctl", "print", OLD_SERVICE)[1]
        found = {k: (re.search(rf"^\s*{k} = (.*)$", printed, re.M) or [None, ""])[1] for k in ("state", "last exit code", "runs")}
        return found, sh("sudo", "sh", "-c", f"tail -n 2 '/var/log/{OLD.lower()}_service.err'")[1].strip()
    samples = [service_state() for _ in range(5) if not time.sleep(3)]
    ran = any(found["state"] == "running" for found, _ in samples)
    p.info("before: Desktop's service in launchd", samples[-1])
    before, files = p.facts(OLD), [Path(f).read_bytes() for f in (OLD_DAEMON, OLD_AGENT)]
    check("before: Desktop has a password and a PIN", before["password"] and before["unlock PIN"], before)
    put_app(Path(os.environ["NEW_DMG"]), NEW, "root")
    sh("open", "-a", f"/Applications/{NEW}.app")
    time.sleep(25)
    p.stays("person", "at the install: ")
    install(p, Path(f"/Applications/{NEW}.app/Contents/MacOS/{NEW}"))
    check("the install notes a new install", p.marked())
    check("Desktop's app stays in Applications", program.exists())
    check("its jobs are as before", [Path(f).read_bytes() for f in (OLD_DAEMON, OLD_AGENT) if Path(f).exists()] == files)
    samples = [service_state() for _ in range(5) if not time.sleep(3)]
    p.info("after: Desktop's service in launchd", samples[-1])
    check(f"its service {'still runs' if ran else 'is loaded as before; it did not run then either'}",
          samples[-1][0]["state"] and any(found["state"] == "running" for found, _ in samples) == ran, samples)
    after = p.facts(OLD)
    check("its ID, password and PIN are as before", all(after[n] and after[n] == before[n] for n in ("ID", "device key", "password", "unlock PIN")), {n: (before[n], after[n]) for n in ("ID", "password", "unlock PIN")})
    other = p.facts(NEW, root=True)
    check("the Companion has none of Desktop's password and PIN", not other["password"] and not other["unlock PIN"], other)
    check("and an ID of its own", other["ID"] and other["ID"] != before["ID"], f"{before['ID']} / {other['ID']}")
    check("Desktop still answers", re.search(rf"^{identity}$", sh(program, "--get-id")[1], re.M))


def stop_app(p, app):
    agent, job = (OLD_AGENT, OLD_AGENT_JOB) if app == OLD else (AGENT, AGENT_JOB)
    if Path(agent).exists():
        sh("launchctl", "bootout", f"gui/{p.uid}/{job}")
    sh("osascript", "-e", f'quit app "{app}"')
    time.sleep(4)
    sh("sudo", "pkill", "-f", f"{app}[.]app/Contents/MacOS/{app}")
    time.sleep(2)


def start_app(p, app, kind):
    if kind in UPDATES:
        sh("launchctl", "load", "-w", OLD_AGENT)
    else:
        # What the app's window runs in itself without a service. A window
        # would take the test's call over
        p.children.append(subprocess.Popen([f"/Applications/{app}.app/Contents/MacOS/{app}", "--server"], stdout=(p.out / "server-of-the-app.log").open("ab"), stderr=subprocess.STDOUT))
    time.sleep(20)


def install(p, program):
    """The app's own install of its service, as the person: macOS asks for an
    administrator, and this runner says yes without the dialog."""
    rule = p.work / "rule.plist"
    rule.write_text(subprocess.run(["sudo", "security", "authorizationdb", "read", "system.privilege.admin"], capture_output=True, text=True).stdout)
    sh("sudo", "security", "authorizationdb", "write", "system.privilege.admin", "allow")
    code, out = sh(program, "--install-service", timeout=240)
    with rule.open("rb") as before:
        subprocess.run(["sudo", "security", "authorizationdb", "write", "system.privilege.admin"], stdin=before, capture_output=True)
    running = lambda: re.search(r"^\s*state = running", sh("sudo", "launchctl", "print", SERVICE)[1], re.M)  # noqa: E731
    p.check("the app installs its background service", code == 0 and wait_for(running, 90), f"exit {code} {out.strip()[-400:]}")
    p.info("the install said", out.strip()[-400:])
    time.sleep(20)
    return out


if __name__ == "__main__":
    sys.exit(main())
