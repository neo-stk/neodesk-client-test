#!/usr/bin/env python3
"""managed_linux.py <package.deb|.rpm> [server image]: a Linux desktop its
server manages through the background service (neo-stk/neodesk#977). The
package under test in a container with systemd, a published server beside it
and a third container that stands for the rest of the network: a join as root,
the approval, a task as root, an isolation that holds over a restart of the
service, an update of the package and a boot, and a removal of the package
that gives the network back at once, for good and also after a new install."""
import http.cookiejar, json, os, secrets, ssl, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from pathlib import Path

PACKAGE = Path(sys.argv[1]).resolve()
SERVER_IMAGE = sys.argv[2] if len(sys.argv) > 2 else "ghcr.io/neo-stk/neodesk:4.3.6-rc.1"
RPM = PACKAGE.suffix == ".rpm"
P = "mng-" + ("rpm" if RPM else "deb")
NET, SRV, DEV, OTHER, IMAGE = f"{P}-net", f"{P}-srv", f"{P}-dev", f"{P}-other", f"{P}-image"
BASE = "https://desk.test:5443"
failed = []


def sh(*args, check=True, timeout=300, data=None):
    done = subprocess.run([str(a) for a in args], input=data, capture_output=True, timeout=timeout)
    out = done.stdout.decode(errors="replace").strip()
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(map(str, args))[:200]}: {out[-600:]} {done.stderr.decode(errors='replace')[-600:]}")
    return out


def dev(script, check=False, timeout=300): return sh("docker", "exec", DEV, "sh", "-c", script, check=check, timeout=timeout)
def say(*a): print(time.strftime("%H:%M:%S", time.gmtime()), *a, flush=True)


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}\t{name}\t{detail if not ok or len(str(detail)) < 160 else str(detail)[:160]}", flush=True)
    if not ok: failed.append(name)
    return bool(ok)


def wait(look, within, every=1.0):
    end = time.monotonic() + within
    while True:
        try:
            got = look()
            if got: return got
        except (RuntimeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired): pass
        if time.monotonic() > end: return None
        time.sleep(every)


class Console:
    def __init__(self, address, password):
        self.base, self.csrf = f"https://{address}:5443", None
        self.open = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), urllib.request.HTTPSHandler(context=ssl._create_unverified_context())).open
        self.csrf = self.token(self("GET", "/api/auth/login-page")); self("POST", "/api/auth/login", {"username": "admin", "password": password}); self.csrf = self.token(self("GET", "/api/console/bootstrap"))

    @staticmethod
    def token(answer): return answer.get("csrf_token") or answer.get("csrfToken")

    def __call__(self, method, path, body=None):
        headers = {"Accept": "application/json", "Content-Type": "application/json"} | ({"X-CSRF-Token": self.csrf} if self.csrf else {})
        try: answer = self.open(urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), headers, method=method), timeout=30)
        except urllib.error.HTTPError as err: raise RuntimeError(f"{method} {path}: {err.code} {err.read()[:400]}") from None
        return json.loads(answer.read() or b"{}")


def address(name, net=NET): return sh("docker", "inspect", "-f", f'{{{{(index .NetworkSettings.Networks "{net}").IPAddress}}}}', name)
def table(): return "drop" in dev("nft list table inet neodesk_isolation 2>/dev/null")
def reach(url): return dev(f"curl -sk -m 5 -o /dev/null -w '%{{http_code}}' {url}")
def others(): return {"another computer": reach(f"http://{address(OTHER)}:8080/"), "the internet": reach("https://1.1.1.1/")}
def open_now(): return all(code not in ("000", "") for code in others().values())
def cut_off(): return all(code in ("000", "") for code in others().values())
def device(c, i):
    d = c("GET", f"/api/devices/{i}"); d = d.get("data", d); return d.get("device", d)
def install(what=""): return dev(("dnf install -y -q --allowerasing " if RPM else "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades --reinstall ") + f"/pkg/{PACKAGE.name} 2>&1; echo exit $?", timeout=600)
def booted(): return wait(lambda: dev("systemctl is-system-running") in ("running", "degraded"), 90)
def service_up(): return wait(lambda: dev("systemctl is-active neodesk") == "active", 60)


def image():
    """The system without NeoDesk: only what a server install has, and nft"""
    base = f"{P}-base"
    sh("docker", "rm", "-f", base, check=False)
    if RPM: name, script = "fedora:41", "dnf install -y -q systemd nftables curl python3 procps-ng iproute >/dev/null 2>&1"
    else: name, script = "ubuntu:24.04", "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq systemd systemd-sysv dbus nftables curl ca-certificates python3 procps iproute2 >/dev/null 2>&1; systemctl mask systemd-resolved console-getty getty.target"
    sh("docker", "run", "--name", base, name, "sh", "-ec", script, timeout=600)
    sh("docker", "commit", base, IMAGE); sh("docker", "rm", "-f", base)


def main(tmp):
    say(PACKAGE.name, "with", SERVER_IMAGE)
    sh("docker", "network", "create", NET); password = "Test-" + secrets.token_urlsafe(18) + "!7"
    sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3", "-subj", "/CN=managed desktop test", "-addext", "subjectAltName=DNS:desk.test", "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", tmp / "key.pem", "-out", tmp / "ca.pem"); (tmp / "key.pem").chmod(0o644)
    env = {"API_HOST": "0.0.0.0", "INIT_ADMIN_USER": "admin", "INIT_ADMIN_PASS": password, "DEFAULT_ADMIN_PASSWORD": password, "AGENT_BUILD_WORKER": "off", "NEODESK_COMPANION_AUTO_IMPORT": "off",
           "LOGIN_RATE_LIMIT_MAX": "1000", "RELAY_SERVERS": "desk.test", "PANEL_PUBLIC_HOST": "desk.test", "HTTPS_ENABLED": "true", "HTTP_REDIRECT_HTTPS": "false", "SSL_CERT_PATH": "/ssl/ca.pem", "SSL_KEY_PATH": "/ssl/key.pem"}
    (tmp / "env").touch(0o600); (tmp / "env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    building = threading.Thread(target=image); building.start()
    sh("docker", "run", "-d", "--name", SRV, "--network", NET, "--network-alias", "desk.test", "--env-file", tmp / "env", "-v", f"{tmp}/key.pem:/ssl/key.pem:ro", "-v", f"{tmp}/ca.pem:/ssl/ca.pem:ro", SERVER_IMAGE)
    building.join()
    sh("docker", "run", "-d", "--name", OTHER, "--network", NET, IMAGE, "python3", "-m", "http.server", "8080", "-d", "/srv")
    sh("docker", "run", "-d", "--name", DEV, "--hostname", "reception", "--network", NET, "--privileged", "--cgroupns", "private", "--tmpfs", "/run", "--tmpfs", "/run/lock", "-v", f"{PACKAGE.parent}:/pkg:ro", IMAGE, "/sbin/init")
    booted()
    trust = "/etc/pki/ca-trust/source/anchors/test.pem" if RPM else "/usr/local/share/ca-certificates/test.crt"
    sh("docker", "cp", tmp / "ca.pem", f"{DEV}:{trust}"); dev("update-ca-trust" if RPM else "update-ca-certificates >/dev/null 2>&1")
    if not RPM: dev("apt-get update -qq")
    out = install(); check("the package installs on a bare system", out.endswith("exit 0"), out[-500:])
    say("version", dev("neodesk --version"), "| arch", dev("uname -m"))
    if not check("its service runs", service_up(), dev("systemctl status neodesk --no-pager | tail -15")): return
    c = wait(lambda: Console(address(SRV), password), 90)
    if not check("the server answers", c): return
    say("server", sh("docker", "exec", SRV, "neodesk-server", "-version", check=False).replace("\n", " | "))

    made = c("POST", "/api/onboard/invites", {"name": "Reception", "lifetime_hours": 24, "uses": 1}); link = f"{BASE}/join/{made['code']}"
    out = dev(f"neodesk --join '{link}' 2>&1; echo exit $?"); check("sudo neodesk --join with an https link", out.endswith("exit 0"), out[-600:]); say("it said:", out.replace("\n", " | ")[:500])
    check("it says the server manages the computer now", "manage" in out.lower() and "approv" in out.lower(), out[-600:])
    text = dev("cat /etc/neodesk/neodesk-install.txt"); check("the managing file names the server and is Desktop's", "product=desktop" in text and "desk.test" in text, text)
    check("it holds no token", "token" not in text.lower(), text)
    check("only root changes it", dev("stat -c '%U %a' /etc/neodesk /etc/neodesk/neodesk-install.txt").splitlines() == ["root 755", "root 644"], dev("stat -c '%n %U %a' /etc/neodesk /etc/neodesk/*"))
    i = dev("neodesk --get-id | tail -1"); check("the console has it online", wait(lambda: device(c, i).get("online"), 90), i)
    out = dev("neodesk --option custom-rendezvous-server elsewhere.test 2>&1; neodesk --option custom-rendezvous-server"); check("the server is fixed", "elsewhere.test" not in out.splitlines()[-1], out)

    waiting = lambda: next((k for k in c("GET", "/api/onboard/service-keys").get("keys") or [] if k.get("device_id") == i), None)
    key = wait(waiting, 150, 3)
    if not check("the console lists its service for approval", key, dev("tail -n 30 /root/.local/share/logs/*/service/*.log 2>/dev/null | cut -c1-300")): return
    may = lambda: (device(c, i).get("capabilities") or {}).get("isolate")
    check("before the approval the console offers no isolation", not may(), device(c, i).get("capabilities"))
    got = c("POST", "/api/onboard/service-keys/approve", {"keys": [f"{i}={key['fingerprint']}"]}); check("an administrator approves it", got.get("success") is True, got)
    if not check("then the console offers isolation", wait(may, 180, 3), device(c, i).get("capabilities")): return
    check("the service's key is root's alone", dev("stat -c '%U %a' /etc/neodesk/service-key") == "root 600", dev("ls -la /etc/neodesk"))

    task = c("POST", "/api/panel/fleet/tasks", {"name": "Install a package", "type": "install", "script": "tree", "targets": i, "schedule_type": "immediate", "timeout_seconds": 300, "retries": 0}); task = (task.get("task") or task); number = task.get("id") or task.get("task_id")
    run = lambda: next((r for r in c("GET", f"/api/panel/fleet/tasks/{number}/output").get("runs") or [] if r.get("device_id") == i and r.get("status") not in ("pending", "queued", "running", "sent", "waiting")), None)
    done = wait(run, 300, 3); check("a task installs a package as root, with nobody signed in", done and dev("command -v tree"), json.dumps(done)[:600])

    check("before the isolation the network is open", open_now() and not table(), others())
    def isolate(word):
        c("POST", f"/api/devices/{i}/response", {"action": "isolate", "override_protected": True})
        return check(f"{word}: the server isolates it", wait(lambda: table() and (device(c, i).get("state") or {}).get("isolated"), 90), f"table {table()} state {device(c, i).get('state')}")
    if not isolate("a"): return
    def cut(word):
        check(f"{word}: other computers and the internet are out of reach", wait(cut_off, 30), others())
        check(f"{word}: the server is in reach", wait(lambda: reach(f"{BASE}/api/health") != "000", 30), reach(f"{BASE}/api/health"))
        check(f"{word}: the rules are in force", table(), dev("nft list ruleset")[:600])
    cut("isolated"); check("isolated: the boot unit is on", dev("systemctl is-enabled neodesk-isolation") == "enabled", dev("systemctl is-enabled neodesk-isolation; ls -la /var/lib/neodesk-isolation"))
    dev("systemctl restart neodesk"); service_up(); time.sleep(12); cut("after a restart of the service")
    out = (dev(f"rpm -U --force --nodeps /pkg/{PACKAGE.name} 2>&1; echo exit $?") if RPM else dev(f"DEBIAN_FRONTEND=noninteractive dpkg -i /pkg/{PACKAGE.name} 2>&1; echo exit $?")); check("the package updates over itself while isolated", out.endswith("exit 0"), out[-500:])
    service_up(); time.sleep(12); cut("after an update of the package")
    dev("systemctl mask neodesk"); sh("docker", "restart", "-t", "20", DEV); booted()
    check("after a boot, before the service: the boot unit set the rules", table(), dev("systemctl status neodesk-isolation --no-pager | tail -12"))
    dev("systemctl unmask neodesk; systemctl start neodesk"); service_up(); time.sleep(12); cut("after a boot")

    out = dev(("dnf remove -y -q neodesk" if RPM else "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq neodesk") + " 2>&1; echo exit $?"); check("the package is removed while isolated", out.endswith("exit 0"), out[-500:])
    def free(word):
        check(f"{word}: the rules are gone", not table() and "neodesk_isolation" not in dev("nft list tables"), dev("nft list tables"))
        check(f"{word}: the network is back", wait(open_now, 20), others())
    free("removed"); left = dev("ls -A /var/lib/neodesk-isolation /etc/neodesk 2>/dev/null; ls /usr/lib/systemd/system /etc/systemd/system | grep neodesk"); check("removed: no boot rules, managing file, service key or unit are left", not [x for x in left.split() if not x.endswith(":")], left)
    sh("docker", "restart", "-t", "20", DEV); booted(); free("after another boot")
    out = install(); check("it installs again", out.endswith("exit 0") and service_up(), out[-500:])
    time.sleep(45); free("45 s after the new install")
    check("the new install isn't managed", not dev("cat /etc/neodesk/neodesk-install.txt 2>/dev/null"), dev("ls -la /etc/neodesk"))


def clean():
    for n in (DEV, SRV, OTHER, f"{P}-base"): sh("docker", "rm", "-f", "-v", n, check=False)
    sh("docker", "network", "rm", NET, check=False)


clean()
with tempfile.TemporaryDirectory() as folder:
    try: main(Path(folder))
    except Exception as err:
        failed.append(repr(err)); print(f"FAIL\tthe test ended early\t{err!r}")
    if failed:
        print(dev("tail -n 60 $(ls -t /root/.local/share/logs/*/*/*rCURRENT.log 2>/dev/null | head -3) | cut -c1-300") if sh("docker", "ps", "-q", "-f", f"name={DEV}", check=False) else "no device")
        print(sh("docker", "logs", "--tail", "30", SRV, check=False)[-4000:])
    if "KEEP" not in os.environ: clean()
print(f"\n{'FAIL' if failed else 'PASS'} {PACKAGE.name}: {len(failed)} failed", *failed, sep="\n  "); sys.exit(bool(failed))
