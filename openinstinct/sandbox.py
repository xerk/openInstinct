"""One E2B sandbox: run commands, move files, and drive the browser inside it."""
from __future__ import annotations

import json
import secrets
import shlex
import time

from e2b import CommandExitException, Sandbox, SandboxQuery

from .config import SANDBOX_SIDE, Settings

HOME = "/home/user"
SBX_DIR = f"{HOME}/.sbx"
WORK = f"{HOME}/work"
DEMO_URL = "http://127.0.0.1:8080"


class Box:
    local = False
    work = WORK
    demo_url = DEMO_URL

    def __init__(self, cfg: Settings, template: str, *, internet: bool = False, run_id: str = "",
                 keep_days: int = 0, existing: Sandbox | None = None) -> None:
        """New sandbox, or wrap an existing (resumed) one. keep_days > 0: pause instead of die on timeout."""
        started = time.monotonic()
        if existing is not None:
            self.sbx = existing
        else:
            extra = {"lifecycle": {"on_timeout": "pause", "paused_retention": keep_days * 86400}} if keep_days else {}
            self.sbx = Sandbox.create(
                template=template,
                timeout=cfg.sandbox_timeout_s,
                metadata={"project": cfg.project_tag, "run": run_id or "manual"},
                allow_internet_access=internet,
                **extra,
            )
        self.create_seconds = round(time.monotonic() - started, 2)
        self.id = self.sbx.sandbox_id
        self.sbx.files.make_dir(WORK)

    @classmethod
    def resume(cls, cfg: Settings, sandbox_id: str) -> "Box":
        """Reconnect to a paused (or still running) sandbox; everything inside comes back as it was."""
        return cls(cfg, "", existing=Sandbox.connect(sandbox_id, timeout=3600))

    def pause(self) -> bool:
        try:
            return bool(self.sbx.pause())
        except Exception:
            return False

    def browser_alive(self) -> bool:
        return bool(self.browser({"action": "ping"}, timeout=15).get("ok"))

    def browser_outdated(self) -> bool:
        """True when the browser service in a resumed sandbox is older than the local code."""
        import hashlib
        local = hashlib.sha256((SANDBOX_SIDE / "browserd.py").read_bytes()).hexdigest()
        remote = self.run(f"sha256sum {SBX_DIR}/browserd.py 2>/dev/null")["stdout"].split()
        return not remote or remote[0] != local

    def restart_browser(self) -> None:
        """Restart the browser service with the current code. Logins stay (the Chrome profile is on disk)."""
        self.run("pkill -f browserd.py; pkill -f chrome-linux; pkill Xvfb; sleep 1; true")
        self.start_browser(demo_shop=False)

    # ---- commands and files
    def run(self, cmd: str, timeout: int = 60, cwd: str = WORK) -> dict:
        try:
            r = self.sbx.commands.run(cmd, timeout=timeout, cwd=cwd)
            return {"exit_code": r.exit_code, "stdout": r.stdout, "stderr": r.stderr}
        except CommandExitException as err:
            return {"exit_code": getattr(err, "exit_code", 1), "stdout": getattr(err, "stdout", ""),
                    "stderr": getattr(err, "stderr", str(err))}

    def read(self, path: str) -> bytes:
        return bytes(self.sbx.files.read(path, format="bytes"))

    def write(self, path: str, data: str | bytes) -> None:
        self.sbx.files.write(path, data)

    def ls(self, path: str) -> list[str]:
        return [f"{e.name}{'/' if str(e.type).endswith('DIR') else ''}" for e in self.sbx.files.list(path)]

    # ---- browser (needs the sbx-browser template)
    def start_browser(self, demo_shop: bool = True, browser_env: dict | None = None) -> None:
        self.sbx.files.make_dir(SBX_DIR)
        self.write(f"{SBX_DIR}/token", secrets.token_hex(24))
        for name in ("browserd.py", "bctl.py", "demo_shop.py"):
            self.write(f"{SBX_DIR}/{name}", (SANDBOX_SIDE / name).read_text())
        self.run(f"chmod 700 {SBX_DIR} && chmod 600 {SBX_DIR}/token")
        if demo_shop:
            self.sbx.commands.run(f"python3 {SBX_DIR}/demo_shop.py > {SBX_DIR}/shop.log 2>&1", background=True)
        if browser_env is None:  # lite options from the host's .env (SBX_LITE, SBX_MAX_TABS, SBX_NO_IMAGES, ...)
            import os
            names = ("SBX_LITE", "SBX_RENDERERS", "SBX_MAX_TABS", "SBX_NO_IMAGES", "SBX_NO_GPU", "SBX_IDLE_WAIT_MS",
                     "SBX_GEO", "SBX_PERMISSIONS")
            browser_env = {n: os.environ[n] for n in names if os.environ.get(n)}
        self.sbx.commands.run(f"python3 {SBX_DIR}/browserd.py > {SBX_DIR}/browserd.log 2>&1", background=True,
                              envs=browser_env or None)
        for _ in range(90):
            if self.browser({"action": "ping"}).get("ok"):
                return
            time.sleep(1)
        log = self.run(f"cat {SBX_DIR}/browserd.err 2>/dev/null || tail -20 {SBX_DIR}/browserd.log")["stdout"]
        raise RuntimeError(f"browser did not start in 90 s:\n{log}")

    def browser(self, action: dict, secret: str | None = None, timeout: int = 60) -> dict:
        """Send one action to the browser. A secret travels over stdin only."""
        if secret is not None:
            action = {**action, "secret_stdin": True}
        cmd = f"python3 {SBX_DIR}/bctl.py {shlex.quote(json.dumps(action))}"
        try:
            if secret is None:
                out = self.sbx.commands.run(cmd, timeout=timeout).stdout
            else:
                handle = self.sbx.commands.run(cmd, background=True, stdin=True, timeout=timeout)
                self.sbx.commands.send_stdin(handle.pid, secret + "\n")
                self.sbx.commands.close_stdin(handle.pid)
                out = handle.wait().stdout
            return json.loads(out.strip().splitlines()[-1])
        except (CommandExitException, ValueError, IndexError) as err:
            return {"ok": False, "error": f"browser call failed: {err}"}

    def export_profile(self) -> bytes | None:
        """The browser's logins (cookies + site data, no caches) as a .tgz, taken from the live browser."""
        self.browser({"action": "export_cookies"})
        r = self.run(f"cd {SBX_DIR} && tar czf /tmp/sbx-profile.tgz --warning=no-file-changed "
                     "--exclude='*Cache*' --exclude='*/Singleton*' --exclude='*/Crashpad' chrome-profile; "
                     "rc=$?; [ $rc -le 1 ] && echo ok", timeout=120)
        if "ok" not in r["stdout"]:
            return None
        data = self.read("/tmp/sbx-profile.tgz")
        self.run(f"rm -f /tmp/sbx-profile.tgz {SBX_DIR}/chrome-profile/sbx-cookies.json")
        return data

    def import_profile(self, data: bytes) -> None:
        """Put a saved profile back before the browser starts."""
        self.sbx.files.make_dir(SBX_DIR)
        self.write("/tmp/sbx-profile.tgz", data)
        self.run(f"cd {SBX_DIR} && rm -rf chrome-profile && tar xzf /tmp/sbx-profile.tgz && "
                 "rm -f /tmp/sbx-profile.tgz && chmod -R go-rwx chrome-profile", timeout=120)

    def demo_inbox(self) -> str:
        """The demo shop's email (simulates the user's inbox). Never shown to the model."""
        try:
            return self.read(f"{SBX_DIR}/demo_inbox.txt").decode().strip()
        except Exception:
            return ""

    def memory_mb(self) -> tuple[int, int] | None:
        """(used, total) MB inside the sandbox, read from /proc/meminfo."""
        out = self.run("awk '/^MemTotal|^MemAvailable/ {print $2}' /proc/meminfo")["stdout"].split()
        if len(out) != 2:
            return None
        total, available = int(out[0]) // 1024, int(out[1]) // 1024
        return total - available, total

    def keep_alive(self, seconds: int = 1800) -> None:
        """Push the sandbox's end time out again (used between chat messages)."""
        try:
            self.sbx.set_timeout(seconds)
        except Exception:
            pass

    def kill(self) -> None:
        try:
            self.sbx.kill()
        except Exception:
            pass


def kill_all(cfg: Settings) -> int:
    """Kill every sandbox this project started (tagged with metadata project=...)."""
    tags = {cfg.project_tag, "openinstant", "e2b-spark-test"}  # also sandboxes from before the renames
    try:
        ids = []
        for tag in tags:
            pages = Sandbox.list(query=SandboxQuery(metadata={"project": tag}))
            while pages.has_next:
                ids += [info.sandbox_id for info in pages.next_items()]
    except KeyError:  # newer SDK vs older self-hosted API (missing 'pausedRetentionSeconds'): ask the API directly
        import os
        import urllib.request
        url = os.environ.get("E2B_API_URL", "https://api.e2b.app").rstrip("/") + "/sandboxes"
        req = urllib.request.Request(url, headers={"X-API-Key": os.environ.get("E2B_API_KEY", "")})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ids = [s["sandboxID"] for s in json.load(resp)
                   if (s.get("metadata") or {}).get("project") in tags]
    return sum(bool(Sandbox.kill(i)) for i in ids)


def host_mem_available_gb() -> float | None:
    """Free memory on this machine (Linux only, e.g. on your E2B server)."""
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return round(int(line.split()[1]) / 2**20, 1)
    except OSError:
        return None
    return None
