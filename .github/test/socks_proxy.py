#!/usr/bin/env python3
"""A SOCKS5 proxy with a user name and a password for the tests on this runner
(mac_profile.py). It alone leads some names and addresses to this computer, so an
app that is set up for one of them reaches its server only through the proxy.

    socks_proxy.py <port> <user> <password> <name>[,<name>...] <log>

The log gets a line for each connection: when, the target, and how it went. When
it ends, another with the bytes it carried to the target and back.
"""

import socket
import socketserver
import sys
import threading
import time

PORT, USER, PASSWORD, NAMES, LOG = int(sys.argv[1]), sys.argv[2].encode(), sys.argv[3].encode(), sys.argv[4].split(","), sys.argv[5]
lock = threading.Lock()


def log(target, how):
    with lock, open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{time.time():.0f} {target} {how}\n")


def exactly(sock, count):
    data = b""
    while len(data) < count:
        more = sock.recv(count - len(data))
        if not more:
            raise ConnectionError("closed")
        data += more
    return data


def pump(a, b, carried, way):
    try:
        while data := a.recv(65536):
            b.sendall(data)
            carried[way] += len(data)
    except OSError:
        pass
    for sock in (a, b):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Client(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request
        try:
            methods = exactly(s, exactly(s, 2)[1])
            if 2 not in methods:
                s.sendall(b"\x05\xff")
                return log("-", "no user name offered")
            s.sendall(b"\x05\x02")
            user = exactly(s, exactly(s, 2)[1])
            password = exactly(s, exactly(s, 1)[0])
            good = (user, password) == (USER, PASSWORD)
            s.sendall(b"\x01" + (b"\x00" if good else b"\x01"))
            if not good:
                return log("-", "wrong user name or password")
            _, command, _, kind = exactly(s, 4)
            host = {1: lambda: socket.inet_ntoa(exactly(s, 4)), 3: lambda: exactly(s, exactly(s, 1)[0]).decode(),
                    4: lambda: socket.inet_ntop(socket.AF_INET6, exactly(s, 16))}[kind]()
            port = int.from_bytes(exactly(s, 2), "big")
            target = f"{host}:{port}"
            if command != 1:
                s.sendall(b"\x05\x07\x00\x01" + bytes(6))
                return log(target, f"command {command} refused")
            try:
                out = socket.create_connection(("127.0.0.1" if host in NAMES else host, port), 10)
            except OSError as err:
                s.sendall(b"\x05\x05\x00\x01" + bytes(6))
                return log(target, f"failed: {err}")
            out.settimeout(None)
            s.sendall(b"\x05\x00\x00\x01" + bytes(6))
            log(target, "connected")
            carried = [0, 0]
            back = threading.Thread(target=pump, args=(out, s, carried, 1), daemon=True)
            back.start()
            pump(s, out, carried, 0)
            back.join(10)
            log(target, f"ended, {carried[0]} bytes there and {carried[1]} back")
        except (ConnectionError, OSError, KeyError):
            pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


Server(("127.0.0.1", PORT), Client).serve_forever()
