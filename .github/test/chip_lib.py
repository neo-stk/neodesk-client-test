"""Shared by chip_linux.py and chip_windows.py: what the console's Device
verification page is told about a computer and its security chip.
"""
import json
import re
import time

from fleet_lib import check, say, wait_for

# The app proves its chip when its service starts, and within 40 seconds of a
# "Check now". Without the server's word it would look only after five minutes.
SOON = 100
# The first proof comes a few seconds after joining. It once took five minutes
# when the app was faster than its own registration (neo-stk/neodesk-client#656)
FIRST_PROOF = 60


def need(name, ok, detail=""):
    """A check the ones after it can't do without."""
    if not check(name, ok, detail):
        raise RuntimeError(f"nothing to look at: {name}")


def record(console, device):
    """The computer's row on the page."""
    rows = console("GET", "/api/panel/attestation?limit=200")[1].get("records", [])
    return next((r for r in rows if r["device_id"] == device), {})


def brief(row):
    return " ".join(f"{k}={row[k]}" for k in ("status", "chip_hash", "other_chip_hash", "checking", "chip_required", "last_verified") if k in row) or "no row"


def reaches(console, device, status, seconds=SOON):
    """The row, once it has this status."""
    wait_for(lambda: record(console, device).get("status") == status, seconds)
    row = record(console, device)
    say("STATE", device, brief(row))
    return row


def refused(console, device):
    """Whether the server refuses a session to the computer now."""
    status, answer = console("GET", f"/api/devices/{device}")
    text = json.dumps(answer)
    assert status == 200 and device and device in text, f"device {device}: HTTP {status} {text[:200]}"
    return '"unverified_refused": true' in text


def organization(console):
    status, org = console("POST", "/api/panel/org", {"name": "Chip", "slug": "security-chip"})
    need("the console has an organization", status == 201 and org.get("id"), f"HTTP {status}")
    return org["id"]


def put_in(console, org, device):
    known = wait_for(lambda: device and device in json.dumps(console("GET", "/api/devices")[1]), 120)
    status, answer = console("POST", f"/api/panel/org/{org}/devices", {"device_id": device})
    need("the computer is listed and put into the organization", known and status == 201, f"ID {device}, HTTP {status} {str(answer)[:200]}")


def switches(console, org, require, refuse):
    """The organization's switches "Require a security chip" and "Refuse
    sessions to unverified devices"."""
    status, answer = console("PUT", f"/api/panel/policies/{org}/security", {"require_security_chip": require, "refuse_unverified_sessions": refuse})
    check(f"the console takes the switches: require {require}, refuse {refuse}", status == 200, f"HTTP {status} {str(answer)[:200]}")


def without_chip(console, org, device):
    """A computer without a chip is marked only while one is required."""
    switches(console, org, False, False)
    row = reaches(console, device, "none")
    check("no chip: the computer says that it has none", row.get("status") == "none", brief(row))
    check("no chip, none required: it is not marked", row and not row.get("chip_required"), brief(row))
    switches(console, org, True, False)
    row = record(console, device)
    check("no chip, but one is required: it is marked", row.get("chip_required") is True, brief(row))


def verified(console, org, device, since):
    """The computer proves its chip for the first time, soon after `since`, when
    it joined or got the chip. Returns the chip's fingerprint."""
    switches(console, org, True, True)
    row = reaches(console, device, "verified", since + FIRST_PROOF - time.monotonic())
    took = time.monotonic() - since
    check("chip: the computer is verified", row.get("status") == "verified" and row.get("chip_kind") == "tpm", brief(row))
    check(f"chip: the first proof came within {FIRST_PROOF} seconds", row.get("status") == "verified" and took <= FIRST_PROOF, f"looked for {took:.0f} s")
    need("chip: it has a fingerprint", bool(re.fullmatch(r"[0-9a-f]{16}", row.get("chip_hash", ""))), brief(row))
    check("chip, and one is required: it is not marked", row and not row.get("chip_required"), brief(row))
    check("chip: the server lets sessions through", not refused(console, device))
    return row.get("chip_hash", "")


def check_now(console, device):
    """The computer stays verified until it has answered, so no session is
    refused meanwhile."""
    before = record(console, device)
    status, answer = console("POST", f"/api/panel/attestation/{device}/recheck", {})
    check("Check now: the console asks the computer", status == 200, f"HTTP {status} {str(answer)[:200]}")
    looks = []

    def answered():
        looks.append((record(console, device), refused(console, device)))
        row = looks[-1][0]
        return not row.get("checking") and row.get("last_verified", "") > before.get("last_verified", "")

    done = wait_for(answered, SOON, 1)
    say("STATE", device, brief(looks[-1][0]))
    check("Check now: the page says that it is checking", looks[0][0].get("checking") is True, brief(looks[0][0]))
    check("Check now: the computer proves its chip again", done, f"{brief(before)} -> {brief(looks[-1][0])}")
    check("Check now: it is verified in every look", all(row.get("status") == "verified" for row, _ in looks), f"{len(looks)} looks, {sorted({str(row.get('status')) for row, _ in looks})}")
    check("Check now: the server lets sessions through in every look", not any(no for _, no in looks), f"refused in {sum(no for _, no in looks)} of {len(looks)}")


def chip_changed(console, device, first):
    """Another chip answers. Returns its fingerprint."""
    row = reaches(console, device, "chip_changed", 150)
    other = row.get("other_chip_hash", "")
    check("another chip: the page says that the chip changed", row.get("status") == "chip_changed", brief(row))
    check("another chip: both fingerprints are there, and they differ", first and row.get("chip_hash") == first and other not in ("", first), brief(row))
    check("another chip: the server refuses sessions", refused(console, device))
    return other


def two_computers(console, device, first, other):
    """The first chip answers again, after the other one."""
    row = reaches(console, device, "two_computers", 150)
    check("the first chip again: two computers answer as this device", row.get("status") == "two_computers", brief(row))
    check("two computers: both fingerprints are there", (row.get("chip_hash"), row.get("other_chip_hash")) == (first, other), f"{brief(row)}, first {first}, other {other}")
    check("two computers: the server refuses sessions", refused(console, device))


def choose(console, device, first):
    """An administrator names the real computer, which proves itself again."""
    status, answer = console("PUT", f"/api/panel/attestation/{device}", {"action": "accept", "chip_hash": first})
    check("the real one is chosen", status == 200, f"HTTP {status} {str(answer)[:200]}")
    row = reaches(console, device, "verified")
    check("the real one is chosen: it is verified again, with its chip", (row.get("status"), row.get("chip_hash")) == ("verified", first), brief(row))
    check("the real one is chosen: the server lets sessions through", not refused(console, device))
