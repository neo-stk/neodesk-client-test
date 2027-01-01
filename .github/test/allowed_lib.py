"""Shared by allowed_windows.py and allowed_linux.py: what the server's audit
log says when an administrator allows the server on a computer or takes that
back. Read over the console's API, as the page with the server events does.
"""
import json
import time

from fleet_lib import check, say, wait_for

ALLOWED, WITHDRAWN = "server_allowed", "server_withdrawn"


def need(name, ok, detail=""):
    """A check the ones after it can't do without."""
    if not check(name, ok, detail):
        raise RuntimeError(f"nothing to look at: {name}")


def invite(console):
    """A join link. It is plain http, so joining with it allows nothing."""
    status, made = console("POST", "/api/onboard/invites", {"name": "Allowed", "uses": 1})
    need("the console makes an invite", status == 201 and made.get("link"), f"HTTP {status}")
    return made["link"]


class Log:
    """The entries about the computers of this test, step by step."""

    def __init__(self, console):
        self.console, self.seen, self.wanted = console, [], []

    def entries(self):
        """Every entry of the two kinds, oldest first."""
        status, answer = self.console("GET", "/api/panel/security-audit/events?limit=500")
        assert status == 200, f"the audit log: HTTP {status} {answer}"
        return [e for e in reversed(answer.get("events") or []) if e["action"] in (ALLOWED, WITHDRAWN)]

    def fresh(self):
        return [e for e in self.entries() if e not in self.seen]

    def gets(self, step, device, action, way, seconds=120):
        """The step makes one entry: this action, done this way."""
        self.wanted.append((action, way))
        new = wait_for(self.fresh, seconds) or []
        for entry in new:
            say("ENTRY", step, json.dumps(entry, sort_keys=True))
        self.seen += new
        entry = new[0] if new else {}
        details = entry.get("details") or {}
        check(f"{step}: the audit log gets one entry, {action}", [e["action"] for e in new] == [action], str([e["action"] for e in new]))
        check(f"{step}: its way is {way}", details.get("way") == way, str(details.get("way")))
        check(f"{step}: it is about this computer, and reported by it", device and entry.get("target") == device and details.get("reported_by") == "computer",
              f"computer {device}, entry about {entry.get('target')}, reported by {details.get('reported_by')}")

    def may_get(self, step, action, way, issue, seconds=45):
        """The step should make this entry. That it doesn't is a known issue."""
        new = wait_for(self.fresh, seconds) or []
        self.seen += new
        found = [(e["action"], (e.get("details") or {}).get("way")) for e in new]
        self.wanted += found
        say("INFO", f"{step}: the entry", "is there" if new else f"is missing: {issue}")
        check(f"{step}: no other entry than {action}, {way}", found in ([], [(action, way)]), str(found))

    def gets_nothing(self, step, seconds=15):
        """The step makes no entry. One that comes later is one too many in
        the next step, or at the end."""
        time.sleep(seconds)
        new = self.fresh()
        self.seen += new
        check(f"{step}: no entry", not new, json.dumps(new))

    def ends(self):
        found = [(e["action"], (e.get("details") or {}).get("way")) for e in self.entries()]
        check("the audit log holds these entries and no other", found == self.wanted, f"{found}, expected {self.wanted}")
