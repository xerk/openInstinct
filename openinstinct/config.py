"""Settings, read from the environment and an optional .env file next to the project."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
SANDBOX_SIDE = PACKAGE / "sandbox_side"  # files copied into each sandbox
FIXTURES = PACKAGE / "fixtures"


def _data_dir() -> Path:
    """Where .env, the vault, sessions, login backups and results live."""
    if os.environ.get("OPENINSTINCT_HOME"):
        return Path(os.environ["OPENINSTINCT_HOME"]).expanduser()
    if (PACKAGE.parent / "pyproject.toml").exists():  # running from a clone: keep everything in the project folder
        return PACKAGE.parent
    return Path.home() / ".openinstinct"


ROOT = _data_dir()


def load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")
    # Written by the setup for a local/self-hosted E2B (address + its own key); wins over .env.
    load_dotenv(ROOT / ".env.e2b", override=True)


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str
    browser_template: str
    chat_template: str
    base_template: str
    vault_path: Path
    results_dir: Path
    mem_stop_gb: float
    sandbox_timeout_s: int
    session_keep_days: int
    idle_minutes: int
    runtime: str = "auto"  # where the agent works: e2b, local (this computer), or auto
    local_trust: bool = False  # local mode: run commands without asking
    project_tag: str = "openinstinct"


def settings() -> Settings:
    load_env()
    env = os.environ.get
    return Settings(
        model=env("SBX_MODEL", "claude-haiku-5-5"),
        effort=env("SBX_EFFORT", "medium"),
        browser_template=env("SBX_BROWSER_TEMPLATE", "sbx-browser"),
        chat_template=env("SBX_CHAT_TEMPLATE", env("SBX_BROWSER_TEMPLATE", "sbx-browser")),
        base_template=env("SBX_BASE_TEMPLATE", "base"),
        vault_path=ROOT / env("SBX_VAULT_PATH", "vault.enc.json"),  # a relative path is inside the data folder
        results_dir=Path(env("SBX_RESULTS_DIR", str(ROOT / "results"))),
        mem_stop_gb=float(env("SBX_MEM_STOP_GB", "8")),
        sandbox_timeout_s=int(env("SBX_SANDBOX_TIMEOUT_S", "900")),
        session_keep_days=int(env("SBX_SESSION_KEEP_DAYS", "30")),
        idle_minutes=int(env("SBX_IDLE_MINUTES", "10")),
        runtime=env("SBX_RUNTIME", "auto").lower(),
        local_trust=env("SBX_LOCAL_TRUST", "0") == "1",
    )
