"""A terminal of the console's browser client (terminal.py), beside a part
that goes on: what the page shows, lines typed into it, and its end."""

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "terminal.py"


class Terminal:
    def __init__(self, e, device_id, label, *more, seconds=600, user="admin", password_file=None, ask_anyway=False):
        self.e, self.label = e, label
        env = {**os.environ, "TERMINAL_SECONDS": str(seconds), "TERMINAL_ASK_ANYWAY": "1" if ask_anyway else ""}
        self.proc = subprocess.Popen([sys.executable, str(SCRIPT), e.CONSOLE, user, str(password_file or e.WORK / "admin-password"), device_id, str(e.OUT), label, *more],
                                     env=env, stdout=(e.OUT / f"{label}.log").open("ab"), stderr=subprocess.STDOUT)

    def state(self):
        try:
            return json.loads((self.e.OUT / f"{self.label}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def type(self, line):
        with (self.e.OUT / f"{self.label}.type").open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def close(self):
        (self.e.OUT / f"{self.label}.stop").write_text("", encoding="utf-8")
        try:
            self.proc.wait(40)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        return self.state()
