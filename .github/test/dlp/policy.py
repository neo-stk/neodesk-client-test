#!/usr/bin/env python3
"""#1464 Data protection proof — admin API side, run in WSL2 against the AIO
console at http://127.0.0.1:3375. Signs in as admin (password from
/mnt/c/t/dlp/pw) and does one command:

    policy.py usb                 create a USB/drives rule (block, all devices)
    policy.py file                create a block-.exe file-transfer rule (all)
    policy.py reports             print GET /api/dataguard/reports
    policy.py wait-report <id>    wait until device <id> reports any rule type
    policy.py events <id>         print this device's file events (block/log)
    policy.py devices             print the devices the console knows

The USB rule is the lead's first check: this slice doesn't enforce USB, but the
device reporting it at all proves the fetch path (build + HTTPS + granted) works
before the file rule is tried.
"""
import json, sys, time, urllib.request, urllib.error, http.cookiejar
from pathlib import Path

BASE = "http://127.0.0.1:3375"
PW = Path("/mnt/c/t/dlp/pw").read_text(encoding="utf-8").strip()


class Session:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def call(self, method, path, body=None):
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
        try:
            r = self.o.open(req, timeout=30)
            return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def login(self):
        _, d = self.call("GET", "/api/auth/login-page")
        self.csrf = d.get("csrf_token") or d.get("csrfToken") or ""
        self.call("POST", "/api/auth/login", {"username": "admin", "password": PW})
        _, d = self.call("GET", "/api/console/bootstrap")
        self.csrf = d.get("csrf_token") or d.get("csrfToken") or self.csrf


def reports(s):
    _, d = s.call("GET", "/api/dataguard/reports")
    return d.get("devices") or d.get("data") or (d if isinstance(d, list) else [])


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "reports"
    s = Session()
    s.login()
    if cmd == "usb":
        c, d = s.call("POST", "/api/dataguard/policies", {
            "name": "Block USB storage", "description": "fetch-path check",
            "policy_type": "usb", "action": "block", "scope": None, "enabled": True, "rules": [],
        })
        print("usb policy", c, json.dumps(d)[:200])
    elif cmd == "file":
        c, d = s.call("POST", "/api/dataguard/policies", {
            "name": "Block executables", "description": "#1464 proof",
            "policy_type": "file_transfer", "action": "block", "scope": None, "enabled": True,
            "show_file_names": True,
            "rules": [{"key": "file_ext", "value": ".exe"}],
        })
        print("file policy", c, json.dumps(d)[:200])
    elif cmd == "reports":
        print(json.dumps(reports(s), indent=2)[:4000])
    elif cmd == "devices":
        c, d = s.call("GET", "/api/devices")
        print("devices", c, json.dumps(d)[:2000])
    elif cmd == "approve-all":
        # Managed mode: a freshly enrolled device waits for approval before it
        # comes online and fetches rules. Approve every pending device.
        approved = []
        for _ in range(24):
            _, pend = s.call("GET", "/api/enrollment/pending")
            data = pend.get("data") if isinstance(pend, dict) else pend
            for dv in (data or []):
                i = dv.get("device_id")
                if i and i not in approved:
                    code, _ = s.call("POST", f"/api/enrollment/approve/{i}", {})
                    print("approve", i, code)
                    approved.append(i)
            if approved:
                return
            time.sleep(5)
        print("NO pending enrollment to approve", file=sys.stderr)
        sys.exit(1)
    elif cmd == "first-id":
        # The reports endpoint lists every visible (joined) device, even before
        # it has reported on a rule, so it finds the Companion's id after join.
        for _ in range(60):
            devs = reports(s)
            if devs:
                print(str(devs[0].get("device_id")))
                return
            time.sleep(5)
        print("NO DEVICE joined", file=sys.stderr)
        sys.exit(1)
    elif cmd == "wait-report":
        want = sys.argv[2]
        for _ in range(60):
            for dev in reports(s):
                if str(dev.get("device_id")) == str(want) and dev.get("types"):
                    print("REPORTED", json.dumps(dev)[:600])
                    return
            time.sleep(5)
        print("NO REPORT from", want)
        sys.exit(1)
    elif cmd == "events":
        want = sys.argv[2] if len(sys.argv) > 2 else ""
        _, d = s.call("GET", "/api/dataguard/events?event_source=file&limit=50")
        evs = d.get("events") or d.get("data") or (d if isinstance(d, list) else [])
        mine = [e for e in evs if not want or str(e.get("device_id")) == str(want)]
        print(json.dumps(mine, indent=2)[:4000])
    else:
        print("unknown command", cmd)
        sys.exit(2)


if __name__ == "__main__":
    main()
