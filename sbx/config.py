"""Settings, read from the environment and an optional .env file next to the project."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SANDBOX_SIDE = ROOT / "sandbox_side"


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
    mem_warn_gb: float
    swap_growth_stop_gb: float
    sandbox_timeout_s: int
    session_keep_days: int
    idle_minutes: int
    project_tag: str = "e2b-spark-test"


def settings() -> Settings:
    load_env()
    env = os.environ.get
    return Settings(
        model=env("SBX_MODEL", "claude-haiku-5-5"),
        effort=env("SBX_EFFORT", "medium"),
        browser_template=env("SBX_BROWSER_TEMPLATE", "sbx-browser"),
        chat_template=env("SBX_CHAT_TEMPLATE", env("SBX_BROWSER_TEMPLATE", "sbx-browser")),
        base_template=env("SBX_BASE_TEMPLATE", "base"),
        vault_path=Path(env("SBX_VAULT_PATH", str(ROOT / "vault.enc.json"))),
        results_dir=Path(env("SBX_RESULTS_DIR", str(ROOT / "results"))),
        mem_stop_gb=float(env("SBX_MEM_STOP_GB", "8")),
        mem_warn_gb=float(env("SBX_MEM_WARN_GB", "10")),
        swap_growth_stop_gb=float(env("SBX_SWAP_GROWTH_STOP_GB", "2")),
        sandbox_timeout_s=int(env("SBX_SANDBOX_TIMEOUT_S", "900")),
        session_keep_days=int(env("SBX_SESSION_KEEP_DAYS", "30")),
        idle_minutes=int(env("SBX_IDLE_MINUTES", "10")),
    )
