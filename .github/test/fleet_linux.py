#!/usr/bin/env python3
"""What the console sets up on a Linux server with NeoDesk Headless: DNS
servers and a proxy, the kinds the app sets up there. They go with the package.
So do the rules of the Data protection page. Every check reads the system
itself. Runs as root.

Env: OLD the folder with the deb; those of fleet_lib.py.
"""
import os, re, shutil, time
from pathlib import Path

from fleet_lib import CONSOLE_DNS, OUT, all_applied, block_usb, check, device_token, finish, listed, rules_of, run, say, server_record, set_up, start_server, usb_blocked, usb_follows, wait_for

APP = "http://127.0.0.1:21121"
ETC = Path("/etc/neodesk")
PROXY = "10.99.1.3:3128"
FILES = [Path("/etc/systemd/resolved.conf.d/neodesk-fleet.conf"), Path("/etc/profile.d/neodesk-proxy.sh"), Path("/etc/apt/apt.conf.d/95neodesk-proxy")]


def state():
    """The computer's own DNS servers beside those of its network cards, the
    proxy a new sign-in and apt get, and the files that say so."""
    dns = run(["resolvectl", "dns"])[1].splitlines()
    return {"dns": next((line.split(":", 1)[1].split() for line in dns if line.startswith("Global")), []),
            "sign-in": run(["env", "-i", "sh", "-lc", "echo $https_proxy"])[1],
            "apt": run(["apt-config", "dump", "--format", "%v%n", "Acquire::http::Proxy"])[1],
            "files": [str(f) for f in FILES if f.exists()]}


def asked():
    """DNS packets that left the computer so far: to the console's servers,
    and to any other one."""
    rows = [line.split() for line in run(["iptables", "-nvxL", "OUTPUT"])[1].splitlines() if "dpt:53" in line]
    console = sum(int(r[0]) for r in rows if any(ip in r for ip in CONSOLE_DNS))
    return console, sum(int(r[0]) for r in rows) - 2 * console


def resolves(label, by_console):
    """A name resolves, and the servers asked for it are the right ones: only
    the console's, or none of them. resolvectl names the network card an
    answer came in on, not the server, so the packets are counted."""
    was = asked()
    run(["resolvectl", "flush-caches"])
    answer = wait_for(lambda: (lambda r: r[0] == 0 and r[1])(run(["resolvectl", "query", "--cache=no", "example.com"], 60)), 20)
    console, other = (now - then for now, then in zip(asked(), was))
    right = console > 0 and other == 0 if by_console else console == 0 and other > 0
    check(f"{label}: a name resolves, asked of {'the console' if by_console else 'the computer'}'s DNS servers", bool(answer) and right, f"packets to the console's {console}, to others {other}; {' '.join(str(answer).split())[:120]}")


def test():
    before = state()
    say("STATE", "before the app", str(before))
    check("nothing of the console's is there", not before["files"] and CONSOLE_DNS[0] not in before["dns"], str(before))
    for to in ([], *(["-d", ip] for ip in CONSOLE_DNS)):
        run(["iptables", "-I", "OUTPUT", "!", "-o", "lo", "-p", "udp", *to, "--dport", "53"])
    resolves("before the app", False)
    console, key = start_server(APP)
    block_usb(console)
    deb = next(Path(os.environ["OLD"]).rglob("neodesk-headless_*_amd64.deb"))
    # The runner's own package lists name packages that are gone by now
    run(["apt-get", "update"])
    code, out = run(["apt-get", "install", "-y", deb.resolve()], 300)
    active = lambda: run(["systemctl", "is-active", "neodesk"])[1]
    check("the package is installed and its service runs", wait_for(lambda: active() == "active", 60) and code == 0, f"exit {code} {out[-300:] if code else ''}, service {active()}")
    token = device_token(console)
    code, out = run(["neodesk", "--enroll", "--server", "127.0.0.1", "--key", key, "--token", token, "--api", APP], 180)
    check("the computer joins the server", code == 0, f"exit {code} {out.replace(token, '<token>')[-300:]}")
    usb_follows(time.monotonic())
    device = wait_for(lambda: (re.findall(r"^\d{6,}$", run(["neodesk", "--get-id"])[1], re.M) or [""])[0], 60)
    org = set_up(console, device, [{"name": "Office DNS", "type": "dns", "address": ", ".join(CONSOLE_DNS)}, {"name": "Office proxy", "type": "proxy", "address": PROXY}])
    wait_for(lambda: all_applied(console, org), 150, 4)
    applied = state()
    say("STATE", "set up by the console", str(applied))
    check("applied: the DNS servers", applied["dns"] == CONSOLE_DNS, str(applied["dns"]))
    check("applied: the proxy, for a sign-in and for apt", applied["sign-in"] == applied["apt"] == f"http://{PROXY}", str(applied))
    check("applied: the console says so for each", all_applied(console, org), f"{[(r['name'], r.get('applied')) for r in listed(console, org)]} {server_record(device)}")
    resolves("set up by the console", True)
    log = run(["journalctl", "-u", "neodesk", "--no-pager"])[1].replace(token, "<token>")
    (OUT / "service.log").write_text(log)

    # The app takes the rules over HTTPS only, and this server has none, so the
    # test writes the two files
    for name in ("neodesk-dataprotection.json", "NeoDesk Headless_dataprotection_events.json"):
        (ETC / name).write_text("[]")
    check("before the uninstall: the data protection rules and events are there", len(rules_of(ETC)) == 2, str(rules_of(ETC)))
    code, out = run(["apt-get", "remove", "-y", "neodesk-headless"], 300)
    check("uninstall: the package and its service are gone", code == 0 and active() != "active" and not shutil.which("neodesk"), f"exit {code} {out[-300:]}, service {active()}")
    time.sleep(3)
    after = state()
    say("STATE", "after the uninstall", str(after))
    check("uninstall: the computer has its own DNS servers back", after["dns"] == before["dns"], f"{after['dns']} before {before['dns']}")
    check("uninstall: the proxy is gone, for a sign-in and for apt", (after["sign-in"], after["apt"]) == (before["sign-in"], before["apt"]), str(after))
    check("uninstall: no file of it stays", not after["files"], str(after["files"]))
    check("uninstall: USB drives are allowed again", not usb_blocked())
    check("uninstall: no data protection rules and no events", not rules_of(ETC), str(rules_of(ETC)))
    resolves("after the uninstall", False)


finish(test)
