"""What an app sends its server, seen on the way (console_e2e.py, parts
linux-sealing and win-sealing; neo-stk/neodesk#730, #731).

The app's API address is a small proxy on this machine that notes the shape
of every request and never its content: the method, the path, the envelope's
format and which fields can be read. The contract is docs/hybrid-encryption.md
in neo-stk/neodesk. A server with a hybrid key has to get format 2, an older
one format 1, so the part holds for both.

The proxy can also keep the server's key from the app. Audit records then
have to wait and arrive later, in order and once each.

`e` is console_e2e itself, whose checks, server and helpers this uses.
"""

import base64
import http.client
import http.server
import json
import random
import sqlite3
import threading
import time
from pathlib import Path

PORT = 21180
RECORDS = ("/api/audit/conn", "/api/audit/file", "/api/audit/alarm")
# What a heartbeat may show next to its envelope
OPEN_FIELDS = {"id", "uuid", "neodesk_envelope"}


class Proxy(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen, offers, lock = [], [], threading.Lock()
    withhold = False

    def log_message(self, *args):
        pass

    def answer(self, status, headers, body):
        self.send_response(status)
        for name, value in headers:
            if name.lower() not in ("transfer-encoding", "content-length", "connection", "date", "server"):
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = self.path.split("?", 1)[0]
        try:
            fields = json.loads(body) if body else {}
        except ValueError:
            fields = {}
        envelope = fields.get("neodesk_envelope") if isinstance(fields, dict) else None
        note = {"at": time.time(), "method": self.command, "path": path, "query": "nonce=" in self.path,
                "format": envelope.get("version") if isinstance(envelope, dict) else None,
                "sizes": {k: len(base64.b64decode(envelope[k])) for k in ("kem_ciphertext", "response_key") if isinstance(envelope, dict) and envelope.get(k)},
                "fields": sorted(fields) if isinstance(fields, dict) else [], "withheld": type(self).withhold}
        gone = type(self).withhold and (path == "/api/telemetry/key" or envelope)
        if gone and path == "/api/telemetry/key":
            status, headers, data = 503, [], b"{}"
        elif gone and path != "/api/heartbeat":
            # What a server says that doesn't have the key
            # (neodesk-server/api/secure_http.go)
            status, headers, data = 401, [("Content-Type", "application/json")], b'{"error": "secure_envelope_rejected", "telemetry_key_unknown": true}'
        else:
            if gone:
                # A heartbeat counts without what it had sealed
                body = json.dumps({k: v for k, v in fields.items() if k != "neodesk_envelope"}).encode()
            upstream = http.client.HTTPConnection("127.0.0.1", 21114, timeout=60)
            try:
                upstream.request(self.command, self.path, body, {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection", "content-length")})
                reply = upstream.getresponse()
                status, headers, data = reply.status, reply.getheaders(), reply.read()
                if gone:
                    data = json.dumps({**json.loads(data or b"{}"), "telemetry_key_unknown": True}).encode()
            except OSError:
                status, headers, data = 502, [], b""
            finally:
                upstream.close()
        note["status"] = status
        with self.lock:
            self.seen.append(note)
            if path == "/api/telemetry/key" and status == 200:
                try:
                    offer = json.loads(data)
                    self.offers.append({"nonce": note["query"], "hybrid": bool(offer.get("kem_public_key") and offer.get("kem_signature"))})
                except ValueError:
                    pass
        self.answer(status, headers, data)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = handle_request


def start():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def since(mark, paths=None):
    with Proxy.lock:
        return [n for n in Proxy.seen if n["at"] >= mark and (not paths or n["path"] in paths)]


def shape(notes):
    out = {}
    for n in notes:
        key = f"{n['method']} {n['path']} format {n['format']} HTTP {n['status']}"
        out[key] = out.get(key, 0) + 1
    return out


def stored(e, device_id):
    """The connection records of the device in the server's database, oldest
    first: ID, when it happened and when it came."""
    db = sqlite3.connect(f"file:{(e.SRV / 'db.sqlite3').as_posix()}?mode=ro", uri=True, timeout=20)
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(audit_connections)")}
        # Servers up to 4.2.1 keep neither the record's ID nor when it came
        record = "record_id" if "record_id" in columns else "id"
        received = "COALESCE(received_at, created_at)" if "received_at" in columns else "created_at"
        rows = db.execute(f"SELECT {record}, action, created_at, {received} FROM audit_connections WHERE host_id = ? ORDER BY id", (str(device_id),)).fetchall()
        return [dict(zip(("nonce", "action", "at", "received"), row)) for row in rows]
    finally:
        db.close()


def keeps_times(e):
    db = sqlite3.connect(f"file:{(e.SRV / 'db.sqlite3').as_posix()}?mode=ro", uri=True, timeout=20)
    try:
        return "received_at" in {row[1] for row in db.execute("PRAGMA table_info(audit_connections)")}
    finally:
        db.close()


def session(e, device_id, password, label):
    report = e.viewer_session(device_id, password, label)
    e.check(f"z: {label}: a session shows the computer's screen", bool(report.get("frame")), report.get("notes", [])[-3:])


def service_lines(e):
    """What the Linux service and the app's process say about restarts and waiting records."""
    out = e.sh("sudo sh -c 'cat /root/.local/share/logs/*/service/*.log /home/*/.local/share/logs/*/server/*.log' | tr -d '\\000' "
               "| grep -E 'restart server|restart of the server|restarts now|records wait|audit records are delivered' | sort | cut -c1-19,33-230")[1]
    return out.strip().splitlines()[-14:]


def given_up(e, device_id, password):
    """E2E_MODE=late: the server can't take records for longer than the
    service puts its restart off (neodesk#1307): it restarts the process and
    says how many records are lost."""
    with e.section("z: records the server takes too late"):
        Proxy.withhold = True
        began = time.time()
        time.sleep(75)
        session(e, device_id, password, "sealing-late")
        said = e.wait_for(lambda: [line for line in service_lines(e) if "restarts now" in line], 780, 15)
        e.check("z: the service restarts the process after its longest wait and says what is lost", bool(said), f"{time.time() - began:.0f} s, {said or service_lines(e)}")
        Proxy.withhold = False
        e.check("z: the computer is online afterwards", bool(e.wait_for(lambda: e.online(device_id), 120, 3)))


def main(e, c, device_id, set_option, set_password):
    """The app is installed, has the server and is approved."""
    start()
    set_option("api-server", f"http://127.0.0.1:{PORT}")
    mark = time.time()
    asked = e.wait_for(lambda: Proxy.offers and since(mark, ["/api/heartbeat"]), 120, 2)
    if not e.check("z: the app talks to the server through the proxy", bool(asked), shape(since(mark))):
        return
    hybrid = Proxy.offers[-1]["hybrid"]
    want = 2 if hybrid else 1
    e.info("z: the server offers", f"a hybrid key: {hybrid}, so format {want} is right")
    e.check("z: the app asks for the server's key with a nonce", all(o["nonce"] for o in Proxy.offers), Proxy.offers[:5])
    # Most heartbeats only say that the computer is there; what it has to
    # tell goes with one about every minute
    e.wait_for(lambda: len([n for n in since(mark, ["/api/heartbeat"]) if n["format"] == want]) >= 3, 240, 2)
    beats = [n for n in since(mark, ["/api/heartbeat"]) if n["status"] == 200]
    sealed = [n for n in beats if n["format"]]
    e.check(f"z: heartbeats go out sealed in format {want}", len(sealed) >= 3 and all(n["format"] == want for n in sealed), shape(beats))
    bare = sorted({f for n in beats[1:] if not n["format"] for f in n["fields"]} - {"id", "uuid"})
    if want == 2:
        e.check("z: a heartbeat without an envelope has the ID and the UUID only", not bare, bare)
    else:
        e.info("z: fields of the heartbeats without an envelope", bare)
    readable = sorted({f for n in sealed for f in n["fields"]} - OPEN_FIELDS)
    e.check("z: next to the envelope only the ID and the UUID can be read", not readable, readable)
    if want == 2:
        e.check("z: every request brings a key of its own for the answer", all(n["sizes"] == {"kem_ciphertext": 1120, "response_key": 1216} for n in sealed), sealed[-1]["sizes"])
    e.check("z: the server sees the computer online", e.online(device_id))

    with e.section("z: results of commands inside sealed heartbeats"):
        e.fleet_scripts(c, device_id)

    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    set_password(password)
    with e.section("z: audit records of a session"):
        mark, before = time.time(), len(stored(e, device_id))
        session(e, device_id, password, "sealing-first")
        e.wait_for(lambda: len(stored(e, device_id)) > before, 90, 3)
        time.sleep(10)
        sent = since(mark, RECORDS)
        e.check(f"z: the records go out sealed in format {want}", bool(sent) and all(n["format"] == want for n in sent), shape(sent))
        rows = stored(e, device_id)[before:]
        e.check("z: the server stored each of them once", bool(rows) and len({r["nonce"] for r in rows}) == len(rows), rows)

    with e.section("z: records wait while the app has no key of the server"):
        before = len(stored(e, device_id))
        Proxy.withhold = True
        mark = time.time()
        e.wait_for(lambda: [n for n in since(mark, ["/api/telemetry/key"]) if n["status"] == 503], 90, 2)
        session(e, device_id, password, "sealing-second")
        session(e, device_id, password, "sealing-third")
        time.sleep(15)
        sent = since(mark, RECORDS)
        e.check("z: without the key no record goes out readable", all(n["format"] for n in sent), shape(sent))
        bare = [n for n in since(mark, ["/api/heartbeat"]) if not n["format"]]
        e.check("z: without the key a heartbeat has the ID and the UUID only", all(set(n["fields"]) <= {"id", "uuid"} for n in bare), sorted({f for n in bare for f in n["fields"]}))
        e.check("z: the server has none of the records yet", len(stored(e, device_id)) == before, stored(e, device_id)[before:])
        e.check("z: the computer stays online meanwhile", e.online(device_id))
        released = time.time()
        Proxy.withhold = False
        e.wait_for(lambda: len(stored(e, device_id)) >= before + 4, 180, 3)
        time.sleep(35)
        rows = stored(e, device_id)[before:]
        e.check("z: afterwards the records of both sessions arrive", len(rows) >= 4, rows)
        e.check("z: each arrives once", len({r["nonce"] for r in rows}) == len(rows), rows)
        times = [str(r["at"]) for r in rows]
        e.check("z: they arrive in the order they happened", times == sorted(times), times)
        if keeps_times(e):
            e.check("z: they carry the time they happened, not the time they came", all(str(r["at"]) < str(r["received"]) for r in rows), rows[:3])
        back = [n for n in since(released, ["/api/heartbeat"]) if n["format"] == want]
        e.check(f"z: heartbeats are sealed in format {want} again", bool(back), shape(since(released, ["/api/heartbeat"])))

    if not e.WINDOWS:
        e.info("z: the service on its restarts", service_lines(e))
    if e.MODE == "late":
        given_up(e, device_id, password)

    with e.section("z: a device password from the console"):
        status, answer = c.json("PUT", f"/api/devices/{device_id}/password", {"generate": True})
        e.info("z: the console sets a password", f"HTTP {status} {sorted(answer)}")
        # Delivered with one sealed message and confirmed with a later one, each up to a minute and a half away
        taken = e.wait_for(lambda: c.json("GET", f"/api/devices/{device_id}/password")[1].get("state") == "applied", 300, 3)
        shown = c.json("GET", f"/api/devices/{device_id}/password")[1]
        e.check("z: the computer took the password the console set", bool(taken), json.dumps(shown)[:400])
