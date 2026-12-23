#!/usr/bin/env python3
"""Another program at one of NeoDesk's Unix sockets (test repo only).

    ipc_probe.py <socket>

Connects, asks for every setting as the app's own processes do
({"t":"Options"}, length-prefixed) and prints one word for what came back:

    answered   the settings came back: this program was let in
    refused    the connection ended without an answer
    silent     nothing came back within ten seconds
    denied     this account can't open the socket
    missing    no socket at the path

The length of an answer goes to stderr, never its content."""

import json
import socket
import sys

request = json.dumps({"t": "Options", "c": None}).encode()
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(10)
try:
    s.connect(sys.argv[1])
except PermissionError:
    sys.exit(print("denied"))
except (FileNotFoundError, ConnectionRefusedError):
    sys.exit(print("missing"))
try:
    s.sendall(bytes([len(request) << 2]) + request)
    # An admitted program may be told so first; the settings are a map
    got = b""
    while b'"Options"' not in got:
        part = s.recv(65536)
        if not part:
            sys.exit(print("refused"))
        got += part
    print(f"{len(got)} bytes", file=sys.stderr)
    print("answered")
except (BrokenPipeError, ConnectionResetError):
    print("refused")
except socket.timeout:
    print("silent")
