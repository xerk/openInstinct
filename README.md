# e2b-spark-test

Simple tests for a self-hosted E2B (E2B Embed), plus a free "agent with its own computer":
A Claude Haiku agent runs commands, builds a small project, moves files, and drives a browser
inside an E2B sandbox: it logs in from an encrypted vault, asks you for the one-time code,
saves a card and buys from a **demo shop (no real money)**, with your approval.

## Safety rules (built in)
- **Claude never sees secrets.** It only knows names like `shop.password`; our code types the value into the page (sent over stdin, never in commands or env).
- **Screenshots black out** password, code and card fields.
- **Every purchase needs you** to type `yes`. One approval allows one click, for 3 minutes.
- **Audit log** of every step in `results/<run>/audit.jsonl`, secrets removed, tamper-evident (`python -m sbx.audit verify FILE`).
- Sandboxes have **no internet** in these tests; the demo shop runs inside the sandbox.

## Setup (on the machine that can reach your E2B Embed)
```bash
cd ~/e2b-spark-test
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env
(cd ~/e2b && docker compose exec ready cat /run/e2b/sdk.env)   # copy E2B_API_KEY into .env
# add ANTHROPIC_API_KEY to .env
.venv/bin/python -m sbx.vault init        # choose a passphrase
.venv/bin/python -m sbx.vault demo-fill   # demo login + Stripe TEST card 4242... (not real)
```

## Run (one at a time, in this order)
| Command | Plan step | What it does |
|---|---|---|
| `.venv/bin/python run.py template` | 6 | Builds the browser image (1 CPU, 1.5 GB). Once. |
| `.venv/bin/python run.py check` | T1 | One sandbox runs `echo`, then is killed |
| `.venv/bin/python run.py browser` | T2 | One browser sandbox opens the demo shop, saves a screenshot |
| `.venv/bin/python run.py load --count 2 --minutes 2` | T3 | Small load first |
| `.venv/bin/python run.py load --count 10 --minutes 10` | T3 + T4 | 10 at once, then kill all, memory before/after |
| `.venv/bin/python run.py build` | Agent | Builds a project, downloads files, uploads a new test, agent fixes it |
| `.venv/bin/python run.py shop` | Agent | Login (vault) + one-time code (you type it) + save card + buy (you approve) |
| `.venv/bin/python run.py killall` | Undo | Kills every sandbox this project started |

`load` stops starting sandboxes when the server's free memory drops below `SBX_MEM_STOP_GB` (8 GB).

## Live session (easiest)
```bash
python run.py chat            # add --watch to see the browser live
```
Type what you want (`check my Gmail`, `sign in to noon`, `run this script`). When it needs a login it asks you
for email + password (hidden) and saves them in the vault. `/login` adds one yourself, `/vault` lists names, `exit` ends.
Sessions are saved: `exit` (or closing the terminal) pauses the sandbox with its logins, open pages and files, and
saves the conversation in `sessions/`; the next `python run.py chat` resumes it. `/end` deletes it, `--new` starts
fresh, `--session NAME` keeps several. Idle sessions pause after 10 min (`SBX_IDLE_MINUTES`) and are kept 30 days
(`SBX_SESSION_KEEP_DAYS`). Browser logins are also backed up encrypted in `profiles/` and restored into any new
sandbox, so they survive even a killed or expired session.
Light and free: a 3-line instruction, any public site, any command or file, payments without asking (logged;
`--ask-pay` asks first). Kept: Claude never sees passwords (the vault fills them), home network blocked.

## Check without E2B or a Claude key
```bash
.venv/bin/python -m unittest -v tests.test_basic
```

## Files
- `run.py` - the commands above
- `sbx/agent.py` - Haiku tool loop, purchase gate, secret handling
- `sbx/sandbox.py` - E2B sandbox: commands, files, browser
- `sbx/vault.py` - encrypted vault (AES-256-GCM, scrypt), `sbx/policy.py` - what is allowed, `sbx/audit.py` - log
- `sandbox_side/` - runs inside the sandbox: browser service, its client, demo shop
