"""Run on this computer instead of an E2B sandbox.

The same browser service drives your installed Chrome (a separate profile, in a window you can
watch), and commands and files go to a workspace folder. There is no sandbox around them, so
the agent asks before each shell command and its file tools stay inside the workspace, unless
you trust it for the session.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import ROOT, SANDBOX_SIDE

CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
BROWSER_SETTINGS = ("SBX_LITE", "SBX_RENDERERS", "SBX_MAX_TABS", "SBX_NO_IMAGES", "SBX_NO_GPU", "SBX_IDLE_WAIT_MS",
                    "SBX_GEO", "SBX_PERMISSIONS")
# Never handed to commands the agent runs: openInstinct's own settings and anything that looks like a credential.
_PRIVATE_ENV = re.compile(r"^(ANTHROPIC_|E2B_|SBX_|OPENINSTINCT_)|KEY|TOKEN|SECRET|PASSWORD|PASSPHRASE|CREDENTIAL",
                          re.IGNORECASE)


def find_chrome() -> str | None:
    """Your installed Chrome, else None (the browser service then uses Playwright's Chromium)."""
    if os.environ.get("SBX_CHROME_PATH"):
        return os.environ["SBX_CHROME_PATH"]
    for path in CHROME_PATHS:
        if Path(path).exists():
            return path
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not _PRIVATE_ENV.search(k)}


class LocalBox:
    """Same interface as sandbox.Box, but everything runs on this computer."""

    local = True

    def __init__(self, trusted: bool = False, session: str = "main") -> None:
        self.id = "local"
        self.create_seconds = 0.0
        self.trusted = trusted
        self.root = ROOT / "local"
        self.work = str(self.root / "work")
        self.sbx_dir = self.root / "browser" / session  # each session has its own Chrome profile
        self.demo_url = ""
        self.port = 0
        self.procs: list[subprocess.Popen] = []
        Path(self.work).mkdir(parents=True, exist_ok=True)
        self.sbx_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    # ---- commands and files
    def resolve(self, path: str) -> Path:
        p = Path(path).expanduser()
        return (p if p.is_absolute() else Path(self.work) / p).resolve()

    def in_workspace(self, path: str) -> bool:
        return self.resolve(path).is_relative_to(Path(self.work).resolve())

    def run(self, cmd: str, timeout: int = 60, cwd: str | None = None) -> dict:
        proc = subprocess.Popen(cmd, shell=True, executable=shutil.which("bash") or "/bin/sh", cwd=cwd or self.work,
                                env=clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            out, err = proc.communicate(timeout=timeout)
            return {"exit_code": proc.returncode, "stdout": out, "stderr": err}
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, err = proc.communicate()
            return {"exit_code": 124, "stdout": out, "stderr": err + f"\n[timed out after {timeout}s]"}

    def read(self, path: str) -> bytes:
        return self.resolve(path).read_bytes()

    def write(self, path: str, data: str | bytes) -> None:
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)

    def ls(self, path: str) -> list[str]:
        return [e.name + ("/" if e.is_dir() else "") for e in sorted(self.resolve(path).iterdir())]

    # ---- browser
    def start_browser(self, demo_shop: bool = True, browser_env: dict | None = None) -> None:
        if importlib.util.find_spec("playwright") is None:
            raise RuntimeError("Local mode needs Playwright: pip install 'openinstinct[local]'")
        token = self.sbx_dir / "token"
        token.write_text(secrets.token_hex(24))
        token.chmod(0o600)
        self.port = free_port()
        env = {**clean_env(), "SBX_HOME": str(self.sbx_dir), "SBX_BROWSER_PORT": str(self.port),
               "SBX_CDP_PORT": str(free_port())}
        env.update(browser_env if browser_env is not None
                   else {n: os.environ[n] for n in BROWSER_SETTINGS if os.environ.get(n)})
        chrome = find_chrome()
        if chrome:
            env["SBX_CHROME_PATH"] = chrome
        if sys.platform == "darwin" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            env["SBX_VISIBLE"] = "1"  # a normal window on your screen
        elif not shutil.which("Xvfb"):
            env["SBX_BROWSER_MODE"] = "headless"  # a server without a screen
        if demo_shop:
            shop_port = free_port()
            self.demo_url = f"http://127.0.0.1:{shop_port}"
            self._spawn("demo_shop.py", {**env, "SBX_DEMO_PORT": str(shop_port),
                                         "SBX_DEMO_INBOX": str(self.sbx_dir / "demo_inbox.txt")})
        self._spawn("browserd.py", env)
        for _ in range(90):
            if self.browser({"action": "ping"}, timeout=5).get("ok"):
                return
            if self.procs[-1].poll() is not None:
                break
            time.sleep(1)
        err = self.sbx_dir / "browserd.err"
        log = err.read_text() if err.exists() else (self.sbx_dir / "browserd.log").read_text()[-2000:]
        self.kill()
        hint = "" if chrome else "\nNo Chrome found: install Google Chrome, or run: python -m playwright install chromium"
        raise RuntimeError(f"the browser did not start:\n{log}{hint}")

    def _spawn(self, script: str, env: dict) -> None:
        with open(self.sbx_dir / script.replace(".py", ".log"), "ab") as log:
            self.procs.append(subprocess.Popen([sys.executable, str(SANDBOX_SIDE / script)], env=env, stdout=log,
                                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                               start_new_session=True))

    def browser(self, action: dict, secret: str | None = None, timeout: int = 60) -> dict:
        """One action for the browser service on 127.0.0.1, with its token. A secret goes in the request body only."""
        if not self.port:
            return {"ok": False, "error": "the browser is not running"}
        body = {**action, **({"secret": secret} if secret is not None else {})}
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/", data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + (self.sbx_dir / "token").read_text().strip(),
                     "Content-Type": "application/json"})
        wait_s = float(action.get("timeout_ms", 0)) / 1000
        try:
            with urllib.request.urlopen(request, timeout=max(timeout, wait_s + 15)) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            try:
                return json.loads(err.read())
            except ValueError:
                return {"ok": False, "error": f"HTTP {err.code}"}
        except (urllib.error.URLError, OSError, ValueError) as err:
            return {"ok": False, "error": f"browser service not reachable: {err}"}

    def browser_alive(self) -> bool:
        return bool(self.browser({"action": "ping"}, timeout=10).get("ok"))

    def browser_outdated(self) -> bool:
        return False  # it always runs the installed code

    def restart_browser(self) -> None:
        self.kill()
        self.start_browser(demo_shop=False)

    def demo_inbox(self) -> str:
        path = self.sbx_dir / "demo_inbox.txt"
        return path.read_text().strip() if path.exists() else ""

    # Logins live in the Chrome profile on this disk, so there is nothing to back up, restore or pause.
    def export_profile(self) -> bytes | None:
        return None

    def import_profile(self, data: bytes) -> None:
        pass

    def memory_mb(self) -> tuple[int, int] | None:
        return None

    def keep_alive(self, seconds: int = 1800) -> None:
        pass

    def pause(self) -> bool:
        self.kill()
        return True

    def kill(self) -> None:
        """Close the browser and the demo shop. The workspace and the Chrome profile stay."""
        if self.port:
            self.browser({"action": "quit"}, timeout=10)
            try:  # on quit the browser service closes Chrome itself; give it a moment
                if self.procs:
                    self.procs[-1].wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        for proc in self.procs:
            for sig in (signal.SIGTERM, signal.SIGKILL):  # the whole group: the script and anything it started
                try:
                    os.killpg(proc.pid, sig)
                    proc.wait(timeout=3)
                    break
                except (ProcessLookupError, PermissionError):  # already gone (macOS reports leftover zombies as EPERM)
                    break
                except subprocess.TimeoutExpired:
                    continue
        self.procs.clear()
        self.port = 0
