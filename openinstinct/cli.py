#!/usr/bin/env python3
"""openInstinct: your own infrastructure for a personal AI assistant - with its own computer (real Chrome + terminal) in a self-hosted E2B sandbox.

  oi chat                 live session: type requests, it browses and runs code
  oi vault init|set|list  encrypted logins (the AI never sees the values)
  oi template             build the browser sandbox image (once)
  oi check | browser      quick tests: plain sandbox, browser sandbox
  oi load --count 4       several browser sandboxes at once
  oi build | shop         agent tests: build a project; demo shop login + card + order
  oi site --url ... --task "..."   one task on a real website
  oi audit verify FILE    check a session log was not changed
  oi killall              delete every sandbox openinstinct started
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from datetime import datetime

from openinstinct.audit import AuditLog, Redactor
from openinstinct.config import FIXTURES, ROOT, settings
from openinstinct.sandbox import DEMO_URL, WORK, Box, host_mem_available_gb, kill_all

CFG = settings()
RUN_ID = datetime.now().strftime("%Y%m%d-%H%M%S")
OUT = CFG.results_dir / RUN_ID


def say(text: str) -> None:
    print(text, flush=True)


def mem_line() -> str:
    gb = host_mem_available_gb()
    return f"host free memory: {gb} GB" if gb is not None else "host free memory: n/a (not Linux)"


# ---------------------------------------------------------------- image
def cmd_template(args) -> int:
    from e2b import Template

    image = (
        Template()
        # Full image on purpose: the build disk is sized from the base image, slim runs out of room.
        .from_python_image("3.12")
        .set_envs({"PLAYWRIGHT_BROWSERS_PATH": "/ms-playwright"})
        .run_cmd("pip install --no-cache-dir playwright", user="root")
        # Real (headful) Chromium on a virtual screen, like a normal desktop Chrome: no headless build.
        .run_cmd("apt-get update && apt-get install -y --no-install-recommends xvfb fonts-liberation fonts-noto-core",
                 user="root")
        .run_cmd("for i in 1 2 3; do python -m playwright install --with-deps --no-shell chromium && exit 0; "
                 "echo retry $i; sleep 5; done; exit 1", user="root")
        # Free disk: remove compilers and dev packages a browser sandbox never needs.
        .run_cmd("chmod -R a+rx /ms-playwright && apt-get purge -y --auto-remove $(dpkg-query -W -f='${binary:Package}\\n'"
                 " | grep -E '^(gcc|g\\+\\+|cpp)(-[0-9]+)?(:[a-z0-9]+)?$"
                 "|^(make|git|mercurial|subversion|autoconf|automake|libtool|imagemagick)(:[a-z0-9]+)?$"
                 "|^libmagick|-dev(:[a-z0-9]+)?$') && apt-get clean"
                 " && rm -rf /var/lib/apt/lists/* /root/.cache /usr/share/doc /usr/share/man",
                 user="root")
    )
    say(f"Building '{args.name}' ({args.cpu} CPU, {args.mem} MB). This takes a few minutes...")
    # min_free_disk_mb: without it the disk is 100% full after Chromium is installed.
    Template.build(image, args.name, cpu_count=args.cpu, memory_mb=args.mem, min_free_disk_mb=2048,
                   skip_cache=args.fresh, on_build_logs=lambda entry: say(f"  {entry}"))
    say("Done.")
    return 0


# ---------------------------------------------------------------- check
def cmd_check(args) -> int:
    say(mem_line())
    box = Box(CFG, CFG.base_template, run_id=RUN_ID)
    r = box.run("echo hello from the sandbox && uname -m")
    box.kill()
    ok = r["exit_code"] == 0 and "hello" in r["stdout"]
    say(f"check {'PASS' if ok else 'FAIL'}: started in {box.create_seconds}s, output: {r['stdout'].strip()!r}")
    return 0 if ok else 1


# ---------------------------------------------------------------- browser
def cmd_browser(args) -> int:
    say(mem_line())
    box = Box(CFG, CFG.browser_template, run_id=RUN_ID)
    try:
        box.start_browser()
        page = box.browser({"action": "goto", "url": f"{DEMO_URL}/shop"})
        shot = box.browser({"action": "screenshot"})
        OUT.mkdir(parents=True, exist_ok=True)
        if shot.get("ok"):
            (OUT / "browser.png").write_bytes(box.read(shot["path"]))
        fp = box.browser({"action": "fingerprint"})
        mem = box.memory_mb()
        ok = page.get("ok") and shot.get("ok")
        say(f"browser {'PASS' if ok else 'FAIL'}: sandbox started in {box.create_seconds}s, page '{(page.get('page') or {}).get('title')}', "
            f"sandbox memory {mem[0] if mem else '?'} / {mem[1] if mem else '?'} MB, screenshot {OUT / 'browser.png'}")
        say(f"  what sites see: webdriver={fp.get('webdriver')}, mode={fp.get('mode')}, "
            f"chrome sandbox on={fp.get('chrome_sandbox')}\n  user agent: {fp.get('userAgent')}")
        if not ok:
            say(f"  details: {page.get('error') or shot.get('error')}")
        return 0 if ok else 1
    finally:
        box.kill()


# ---------------------------------------------------------------- load
def cmd_load(args) -> int:
    before = host_mem_available_gb()
    say(f"Starting {args.count} browser sandboxes for {args.minutes} min. {mem_line()}")
    stop = threading.Event()
    results: list[dict] = []

    def worker(n: int) -> None:
        rec = {"n": n, "ok": False, "pages": 0, "errors": 0}
        results.append(rec)
        try:
            box = Box(CFG, CFG.browser_template, run_id=RUN_ID)
            rec["start_s"] = box.create_seconds
            box.start_browser()
            while not stop.is_set():
                for path in ("/", "/shop", "/login"):
                    r = box.browser({"action": "goto", "url": DEMO_URL + path})
                    rec["pages" if r.get("ok") else "errors"] += 1
                time.sleep(2)
            rec["mem"] = box.memory_mb()
            rec["ok"] = True
            box.kill()
        except Exception as err:  # record the failure, keep the test going
            rec["error"] = str(err)[:200]

    threads = []
    for n in range(args.count):
        free = host_mem_available_gb()
        if free is not None and free < CFG.mem_stop_gb:
            say(f"STOP RULE: free memory {free} GB < {CFG.mem_stop_gb} GB. Not starting more.")
            break
        t = threading.Thread(target=worker, args=(n + 1,), daemon=True)
        t.start()
        threads.append(t)
        time.sleep(2)

    lowest = before
    deadline = time.time() + args.minutes * 60
    while time.time() < deadline:
        free = host_mem_available_gb()
        if free is not None:
            lowest = free if lowest is None else min(lowest, free)
            say(f"  running {sum(1 for r in results if 'start_s' in r)}/{len(threads)} sandboxes, {mem_line()}")
            if free < CFG.mem_stop_gb:
                say(f"STOP RULE: free memory {free} GB < {CFG.mem_stop_gb} GB. Stopping now.")
                break
        time.sleep(30)
    stop.set()
    for t in threads:
        t.join(timeout=120)
    killed = kill_all(CFG)  # T4: make sure nothing is left
    time.sleep(10)
    after = host_mem_available_gb()

    say("\nRESULTS")
    for r in sorted(results, key=lambda x: x["n"]):
        mem = f"{r['mem'][0]} MB" if r.get("mem") else "?"
        say(f"  sandbox {r['n']:>2}: {'ok ' if r['ok'] else 'FAIL'} start {r.get('start_s', '?')}s, "
            f"pages {r['pages']}, errors {r['errors']}, memory {mem} {r.get('error', '')}")
    say(f"  host free memory: before {before} GB, lowest {lowest} GB, after {after} GB (removed {killed} leftovers)")
    failed = [r for r in results if not r["ok"]]
    say(f"load {'PASS' if not failed and len(results) == args.count else 'CHECK'}: "
        f"{len(results) - len(failed)}/{args.count} sandboxes ran without errors")
    return 0 if not failed else 1


# ---------------------------------------------------------------- agent tests
def make_agent(box, *, secrets: dict[str, str], localhost: bool, domains: list[str], browser: bool,
               auto_approve: bool = False, otp_source=None):
    from openinstinct.agent import Agent
    from openinstinct.human import Human
    from openinstinct.policy import Policy

    redact = Redactor()
    redact.add(*secrets.values())
    audit = AuditLog(OUT / "audit.jsonl", redact)
    say(f"Audit log: {OUT / 'audit.jsonl'}")
    return Agent(box, model=CFG.model, effort=CFG.effort, policy=Policy(domains, localhost),
                 secrets=secrets, human=Human(), audit=audit, redact=redact, browser=browser,
                 auto_approve=auto_approve, otp_source=otp_source)


# Public test card numbers: they never move real money.
TEST_CARDS = {"4242424242424242", "4111111111111111", "5555555555554444", "4000056655665556", "378282246310005"}


def load_secrets(prefixes: tuple[str, ...], fill_demo: bool = False) -> dict[str, str] | None:
    """Open the vault and return only the entries this run needs (least privilege)."""
    from openinstinct.vault import DEMO_VALUES, VaultError, open_vault

    try:
        vault = open_vault(CFG.vault_path)
    except VaultError as err:
        say(f"vault: {err}")
        return None
    if fill_demo:
        added = [k for k in DEMO_VALUES if k not in vault.names()]
        for k in added:
            vault.set(k, DEMO_VALUES[k])
        if added:
            vault.save()
            say(f"Added to the vault: {', '.join(added)} (demo login + TEST card, not real)")
    return {n: vault.get(n) for n in vault.names() if n.startswith(prefixes)}


def no_ask_allowed(secrets: dict[str, str], ask: bool) -> bool:
    """Run without questions only while the card is a test card. A real card brings approvals back."""
    if ask:
        return False
    card = secrets.get("card.number", "").replace(" ", "")
    if card and card not in TEST_CARDS:
        say("A REAL card is in the vault, so purchases will ask you first.")
        return False
    return True


def live_view(agent, box) -> None:
    """Save a screenshot after every browser step and open a page that shows the latest one."""
    live = OUT / "live"
    live.mkdir(parents=True, exist_ok=True)
    page = OUT / "live.html"
    count = {"n": 0}

    def step(tool: str) -> None:
        shot = box.browser({"action": "screenshot"})
        if not shot.get("ok"):
            return
        count["n"] += 1
        data = box.read(shot["path"])
        (live / f"{count['n']:03d}-{tool}.png").write_bytes(data)
        (OUT / "live.png").write_bytes(data)
        page.write_text(
            "<!doctype html><meta http-equiv=refresh content=1><title>Sandbox live view</title>"
            "<body style='font-family:sans-serif;margin:16px'>"
            f"<p>Step {count['n']}: <b>{tool}</b> - {shot.get('url', '')} (secret fields are blacked out)</p>"
            f"<img src='live.png?{count['n']}' style='max-width:100%;border:1px solid #ccc'></body>")

    page.write_text("<!doctype html><meta http-equiv=refresh content=1><p style='font-family:sans-serif'>"
                    "Waiting for the first browser step...</p>")
    agent.on_browser_step = step
    import subprocess
    subprocess.run(["open", str(page)], check=False)  # macOS; on Linux open the file by hand
    say(f"Live view: {page}  (every step is also saved in {live})")


def print_cost(agent) -> None:
    u = agent.usage  # Claude Haiku 5.5: $0.10 / $0.50 per million input / output tokens
    cost = u["input"] * 0.10 / 1e6 + u["output"] * 0.50 / 1e6
    say(f"Tokens: {u['input']} in, {u['output']} out, {u['cache_read']} cached. About ${cost:.3f}.")


def cmd_build(args) -> int:
    box = Box(CFG, CFG.base_template, run_id=RUN_ID)
    try:
        agent = make_agent(box, secrets={}, localhost=False, domains=[], browser=False)
        agent.run(
            f"Create a small Python project in {WORK}/calc: calc.py with add, sub, mul and div "
            "(div raises ValueError on zero), test_calc.py using unittest, and a short README.md. "
            f"Run the tests with 'python3 -m unittest -v' in {WORK}/calc until they pass.")
        # get files: download what the agent made
        down = OUT / "calc"
        down.mkdir(parents=True, exist_ok=True)
        for name in box.ls(f"{WORK}/calc"):
            if not name.endswith("/"):
                (down / name).write_bytes(box.read(f"{WORK}/calc/{name}"))
        say(f"Downloaded {len(list(down.iterdir()))} files to {down}")
        # update file: upload a new test the code does not pass yet, then let the agent fix it
        box.write(f"{WORK}/calc/test_power.py", (FIXTURES / "test_power.py").read_text())
        agent.run("I added test_power.py to the project. Make all tests pass without changing the tests.")
        final = box.run("python3 -m unittest -v", cwd=f"{WORK}/calc")
        ok = final["exit_code"] == 0
        say(f"BUILD TEST {'PASS' if ok else 'FAIL'}:\n{final['stderr'][-1500:]}")
        print_cost(agent)
        return 0 if ok else 1
    finally:
        box.kill()


def cmd_shop(args) -> int:
    # Only the shop login and the card; demo values are added if missing.
    secrets = load_secrets(("shop.", "card."), fill_demo=True)
    if secrets is None:
        return 1
    auto = no_ask_allowed(secrets, args.ask)
    box = Box(CFG, CFG.browser_template, run_id=RUN_ID)
    try:
        box.start_browser()

        def demo_code() -> str:  # the demo shop's email, read like an inbox would
            import re
            found = re.search(r"\d{6}", box.demo_inbox())
            return found.group(0) if found else ""

        agent = make_agent(box, secrets=secrets, localhost=True, domains=[], browser=True,
                           auto_approve=auto, otp_source=demo_code if auto else None)
        live_view(agent, box)
        agent.run(
            f"Go to {DEMO_URL}. Sign in with shop.username and shop.password. When it asks for a verification "
            "code, call ask_human_secret. Then save the card from the vault (card.name, card.number, card.exp, "
            "card.cvc) under Payment methods. Then buy one Test Mug with that card: call request_purchase_approval "
            "before you place the order. Report the order number.")
        orders = box.browser({"action": "goto", "url": f"{DEMO_URL}/orders"})
        text = box.browser({"action": "read"}).get("text", "") if orders.get("ok") else ""
        ok = "Order #" in text
        say(f"SHOP TEST {'PASS' if ok else 'FAIL'}: {'an order exists' if ok else 'no order found'}")
        print_cost(agent)
        return 0 if ok else 1
    finally:
        box.kill()


def cmd_site(args) -> int:
    """A real website (noon, Gmail, ...): internet on, but only the sites you allow."""
    from urllib.parse import urlparse

    names = [p.strip() for p in args.use.split(",") if p.strip()]
    secrets = load_secrets(tuple(f"{n}." for n in names) + ("card.",))
    if secrets is None:
        return 1
    auto = no_ask_allowed(secrets, args.ask)
    domains = [(urlparse(args.url).hostname or "").removeprefix("www.")]
    domains += [d.strip() for d in args.allow.split(",") if d.strip()]
    email_help = ""
    if {"google", "gmail"} & set(names):
        domains.append("google.com")
        email_help = (" If a site sends a verification code by email, open https://mail.google.com in the browser "
                      "(sign in with the google secrets if asked), read the newest code, then go back.")
    box = Box(CFG, CFG.browser_template, run_id=RUN_ID, internet=True)
    try:
        box.start_browser(demo_shop=False)
        agent = make_agent(box, secrets=secrets, localhost=False, domains=domains, browser=True, auto_approve=auto)
        live_view(agent, box)
        agent.run(f"Start at {args.url}. {args.task}{email_help}")
        print_cost(agent)
        return 0
    finally:
        box.kill()


def open_or_create_vault():
    from openinstinct.vault import Vault, VaultError, read_passphrase

    try:
        if CFG.vault_path.exists():
            return Vault.open(CFG.vault_path, read_passphrase())
        say("No vault yet - choose a passphrase to create one.")
        return Vault.create(CFG.vault_path, read_passphrase(new=True))
    except VaultError as err:
        say(f"vault: {err}")
        return None


SESSIONS = ROOT / "sessions"
PROFILES = ROOT / "profiles"  # encrypted browser login backups (cookies + site data)


def _block_type(block) -> str | None:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


def trim_unfinished(messages: list) -> None:
    """Drop a trailing assistant turn whose tool calls never got results (the run was interrupted)."""
    while messages and messages[-1]["role"] == "assistant" and isinstance(messages[-1]["content"], list) \
            and any(_block_type(b) == "tool_use" for b in messages[-1]["content"]):
        messages.pop()


def save_session(name: str, box, agent) -> None:
    import json
    import os

    trim_unfinished(agent.messages)
    plain = [{"role": m["role"], "content": [b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else b
                                               for b in m["content"]] if isinstance(m["content"], list) else m["content"]}
             for m in agent.messages]
    SESSIONS.mkdir(mode=0o700, exist_ok=True)
    path = SESSIONS / f"{name}.json"
    path.write_text(json.dumps({"sandbox_id": box.id, "saved": time.time(), "messages": plain}))
    os.chmod(path, 0o600)


def load_session(name: str) -> dict | None:
    import json

    path = SESSIONS / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None


def cmd_chat(args) -> int:
    """A live session: type requests, the agent works in one sandbox (browser + terminal), freely.
    'exit' saves the conversation and pauses the sandbox (logins, pages, files kept); next run resumes."""
    from e2b import Sandbox

    vault = open_or_create_vault()
    if vault is None:
        return 1
    secrets = {n: vault.get(n) for n in vault.names()}
    auto = not args.ask_pay  # free by default: no payment questions (payments are still logged)
    domains = [d.strip() for d in args.allow.split(",") if d.strip()] or ["*"]

    state = load_session(args.session)
    if args.new and state:
        try:
            Sandbox.kill(state["sandbox_id"])
        except Exception:
            pass
        archive = SESSIONS / f"{args.session}-archive-{RUN_ID}.json"
        (SESSIONS / f"{args.session}.json").rename(archive)  # never lose history: keep the old conversation
        say(f"Started fresh. The old conversation is kept in {archive}")
        state = None
    box, lost, resumed = None, False, False
    profile_file = PROFILES / f"{args.session}.profile.enc"
    if state:
        try:
            box = Box.resume(CFG, state["sandbox_id"])
            resumed = True
            say(f"Resumed session '{args.session}': browser, logins and files as you left them.")
        except Exception:
            say("The saved computer is gone (killed or expired): new browser and files, conversation kept.")
            lost = True
    if box is None:
        box = Box(CFG, CFG.chat_template, run_id=RUN_ID, internet=True, keep_days=CFG.session_keep_days)

    agent, ended = None, False
    idle = CFG.idle_minutes * 60  # an idle session pauses after this (no CPU/memory used while paused)
    try:
        box.keep_alive(idle)
        if not box.browser_alive():
            if not resumed and profile_file.exists():
                try:
                    box.import_profile(vault.unseal(profile_file.read_bytes()))
                    say("Restored your browser logins from the last backup.")
                except Exception as err:
                    say(f"(Could not restore the browser logins: {str(err)[:80]})")
            box.start_browser(demo_shop=False)
        elif state and box.browser_outdated():
            say("Updating the browser in this session (logins are kept)...")
            box.restart_browser()
        agent = make_agent(box, secrets=secrets, localhost=False, domains=domains, browser=True, auto_approve=auto)
        note = ""
        if state:
            agent.messages = state["messages"]
            note = f"(Session resumed. Secret names you may use: {', '.join(sorted(secrets)) or 'none'}.) "
            if lost:
                note += "(Your computer was reset: browser logins, open pages and files from before are gone.) "

        def save(new: dict) -> None:
            for name, value in new.items():
                vault.set(name, value)
            vault.save()
            say(f"[vault] saved {', '.join(sorted(new))}")

        agent.save_secrets = save
        awake = [time.time()]

        def stay_awake() -> None:  # refresh the idle timer while the agent works (at most once a minute)
            if time.time() - awake[0] > 60:
                box.keep_alive(idle)
                awake[0] = time.time()

        agent.on_tool = stay_awake
        last_backup = [0.0]

        def backup_logins(force: bool = False) -> None:
            """Encrypted copy of the browser's logins on this machine, so they survive a lost sandbox."""
            if not force and time.time() - last_backup[0] < 120:
                return
            data = box.export_profile()
            if data:
                PROFILES.mkdir(mode=0o700, exist_ok=True)
                profile_file.write_bytes(vault.seal(data))
                profile_file.chmod(0o600)
                last_backup[0] = time.time()
        if args.watch:
            live_view(agent, box)
        say(f"Ready. Logins: {', '.join(sorted(secrets)) or 'none yet'}.\n"
            "Commands: /login (add a login), /vault (list names), exit (save + pause), /end (delete session). "
            "Ctrl+C stops the current task.")
        while True:
            try:
                request = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if request.lower() in ("exit", "quit", "bye"):
                break
            if request == "/end":
                ended = True
                break
            if request == "/vault":
                say(", ".join(sorted(agent.secrets)) or "(empty)")
                continue
            if request == "/login":
                key = agent.add_login(input("Website (e.g. noon.com): ").strip())
                if key:
                    note += f"(I added a login: {key}.email and {key}.password.) "
                continue
            if request:
                box.keep_alive(idle)
                try:
                    agent.run(note + request)
                    note = ""
                    backup_logins()
                except KeyboardInterrupt:
                    trim_unfinished(agent.messages)
                    say("[stopped this task]")
        print_cost(agent)
        return 0
    finally:
        if ended:
            box.kill()
            (SESSIONS / f"{args.session}.json").unlink(missing_ok=True)
            profile_file.unlink(missing_ok=True)
            say("Session deleted (sandbox, saved conversation and browser logins backup).")
        else:
            if agent is not None:
                save_session(args.session, box, agent)
                try:
                    backup_logins(force=True)
                except Exception:
                    pass
            paused = box.pause()
            say(f"Saved session '{args.session}'. " + ("Sandbox paused: logins, pages and files are kept. "
                "Run 'oi chat' to continue." if paused else "The sandbox could not pause; "
                "the conversation is saved, the browser may need to sign in again."))


def cmd_killall(args) -> int:
    say(f"Killed {kill_all(CFG)} sandboxes.")
    return 0


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("openinstinct")
    except PackageNotFoundError:
        return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"openInstinct {_version()}")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("check", "browser", "build", "killall"):
        sub.add_parser(name)
    for name in ("vault", "audit"):
        sub.add_parser(name, add_help=False).add_argument("rest", nargs=argparse.REMAINDER)
    p_shop = sub.add_parser("shop")
    p_shop.add_argument("--ask", action="store_true", help="ask me for the code and the purchase approval")
    p_site = sub.add_parser("site", help="a real website, e.g. noon or Gmail")
    p_site.add_argument("--url", required=True)
    p_site.add_argument("--task", required=True, help="what the agent should do there")
    p_site.add_argument("--use", default="", help="vault name prefixes it may use, e.g. noon,google")
    p_site.add_argument("--allow", default="", help="extra allowed domains, comma separated")
    p_site.add_argument("--ask", action="store_true", help="ask me before purchases even with a test card")
    p_chat = sub.add_parser("chat", help="live session: type requests, the agent does them")
    p_chat.add_argument("--watch", action="store_true", help="open a live view of the browser")
    p_chat.add_argument("--allow", default="", help="limit to these domains (default: any public site)")
    p_chat.add_argument("--ask-pay", action="store_true", help="ask me before any payment click")
    p_chat.add_argument("--session", default="main", help="session name (default: main)")
    p_chat.add_argument("--new", action="store_true", help="delete the saved session and start fresh")
    p_tpl = sub.add_parser("template")
    p_tpl.add_argument("--fresh", action="store_true", help="rebuild without the cache")
    p_tpl.add_argument("--name", default=CFG.browser_template, help="image name (chat uses sbx-chat)")
    p_tpl.add_argument("--cpu", type=int, default=1)
    p_tpl.add_argument("--mem", type=int, default=1536, help="memory in MB")
    p_load = sub.add_parser("load")
    p_load.add_argument("--count", type=int, default=10)
    p_load.add_argument("--minutes", type=float, default=10)
    args, extra = parser.parse_known_args()
    if args.cmd == "vault":
        from openinstinct.vault import main as vault_main
        return vault_main(args.rest + extra)
    if args.cmd == "audit":
        from openinstinct.audit import main as audit_main
        return audit_main(args.rest + extra)
    return globals()[f"cmd_{args.cmd}"](args)


if __name__ == "__main__":
    sys.exit(main())
