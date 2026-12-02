#!/usr/bin/env python3
"""Tiny client for browserd.py, run inside the sandbox by the harness.

Usage: bctl.py '<json action>'
If the action has "secret_stdin": true, the secret is read from stdin, so it never
appears in command arguments, environment variables or process lists.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("SBX_HOME", str(Path.home() / ".sbx")))
PORT = int(os.environ.get("SBX_BROWSER_PORT", "9333"))


def main() -> int:
    try:
        action = json.loads(sys.argv[1])
    except (IndexError, ValueError):
        print(json.dumps({"ok": False, "error": "usage: bctl.py '<json action>'"}))
        return 2
    wait_s = float(action.get("timeout_ms", 0)) / 1000  # long waits (watching a page) get more time
    timeout = max(float(os.environ.get("SBX_BCTL_TIMEOUT", "55")), wait_s + 15)
    if action.pop("secret_stdin", False):
        action["secret"] = sys.stdin.readline().rstrip("\n")
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/",
        data=json.dumps(action).encode(),
        headers={"Authorization": "Bearer " + (HOME / "token").read_text().strip(),
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = resp.read().decode()
    except urllib.error.HTTPError as err:
        body = err.read().decode() or json.dumps({"ok": False, "error": f"HTTP {err.code}"})
    except (urllib.error.URLError, OSError) as err:
        body = json.dumps({"ok": False, "error": f"browser service not reachable: {err}"})
    print(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
