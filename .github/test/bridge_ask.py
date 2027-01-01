#!/usr/bin/env python3
"""Asks the browser's bridge for sessions of a device, without opening one
(test repo only).

    bridge_ask.py <console> <user> <password file> <device id> <kind>...

kind is the number of the connection type: 1 files, 5 terminal. Prints one
JSON object, for each kind what the server refused it with, or "" when the
request went on to the device."""

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ASK = """([id, kind]) => new Promise((done) => {
  const ws = new WebSocket(location.origin.replace(/^http/, 'ws') + '/ws/rendezvous');
  ws.binaryType = 'arraybuffer';
  const name = new TextEncoder().encode(id), body = [10, name.length, ...name, 32, kind], heard = [];
  const say = (closed) => done({ closed, words: heard.join(' ').match(/[A-Z][ -~]{11,}/g) ?? [] });
  ws.onopen = () => ws.send(new Uint8Array([(body.length + 2) << 2, 66, body.length, ...body]));
  ws.onmessage = (m) => { const text = new TextDecoder('latin1').decode(m.data); if (!text.includes('rdkx')) heard.push(text); };
  ws.onclose = () => say(true);
  setTimeout(() => say(false), 4000);
})"""

console, user, password_file, device = sys.argv[1:5]
with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(ignore_https_errors=True).new_page()
    page.goto(f"{console}/remote/login", wait_until="networkidle", timeout=60000)
    page.fill('input[id$="-user"]', user)
    page.fill('input[id$="-pw"]', Path(password_file).read_text(encoding="utf-8").strip())
    page.click('button[type="submit"]')
    page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
    out = {}
    for kind in sys.argv[5:]:
        answer = page.evaluate(ASK, [device, int(kind)])
        out[kind] = (answer["words"] or ["closed"])[-1] if answer["closed"] else ""
    print(json.dumps(out))
    browser.close()
