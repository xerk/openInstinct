<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img alt="openInstant" src="assets/logo-light.svg" width="380">
  </picture>
</p>

<p align="center">
  An AI agent with its own computer: a real Chrome and a terminal in a sandbox you host.<br>
  It signs in with your saved logins, never sees the passwords, and picks up where it left off.
</p>

<p align="center">
  <a href="https://github.com/xerk/openInstant/actions/workflows/tests.yml"><img src="https://github.com/xerk/openInstant/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/sandbox-E2B%20(self--hosted)-1C1B19" alt="E2B self-hosted">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-A3192D" alt="MIT license"></a>
</p>

<p align="center"><img src="assets/chat.svg" alt="An openInstant session: the agent searches Wikipedia, saves a file, and the session pauses on exit" width="820"></p>

## What it does

You type a request. A Claude model works it out step by step inside an isolated
[E2B](https://github.com/e2b-dev/E2B) sandbox (a Firecracker microVM) that has:

- **a real Chrome**, not headless, on a virtual screen. Sites see an ordinary browser.
- **a terminal and a workspace** for files, projects and scripts.

On top of that, openInstant handles the parts that make an agent usable day to day:

| | |
|---|---|
| **Vault** | Logins and card details are stored encrypted on your machine. openInstant's code types them into the page; the model only ever sees names like `google.password`. Screenshots black out secret fields. |
| **One-step sign-in** | `browser_login` fills the saved login for the current site, including two-page forms (email, then password). If nothing is saved it asks you once and stores it. |
| **Sessions that last** | `exit` pauses the sandbox with its tabs, files and logins. Idle sessions pause on their own after 10 minutes and use no CPU or memory while paused. |
| **Logins that survive** | Browser cookies are backed up encrypted after each task and restored into any new sandbox, so even a deleted sandbox comes back signed in. |
| **Phone approvals** | For sign-ins approved in an app, it tells you what to tap and watches the page until it moves on. |
| **Audit log** | Every step is written to a JSONL log with secrets removed. Each line is hash-chained to the previous one, so edits are detectable. |

<p align="center"><img src="assets/masked-card-fields.png" alt="A card form filled from the vault: the fields are blacked out in the agent's screenshot" width="620"></p>
<p align="center"><sub>A card form filled from the vault. The values are in the page, but the agent's screenshot shows the fields blacked out.</sub></p>

## Quick start

You need Python 3.10+, an [Anthropic API key](https://platform.claude.com), and a self-hosted E2B
(E2B Embed). Setting up E2B takes about 20 minutes:

- **macOS** (Apple silicon M3 or newer): [docs/setup-macos.md](docs/setup-macos.md)
- **Linux server** (bare metal or a VM with nested virtualization): [docs/setup-linux.md](docs/setup-linux.md)

Then:

```bash
git clone https://github.com/xerk/openInstant && cd openInstant
python3 -m venv .venv && .venv/bin/pip install -e .
cp .env.example .env && chmod 600 .env      # add your Anthropic key and the E2B values
.venv/bin/openinstant template              # build the browser sandbox image, once
.venv/bin/openinstant chat
```

Inside `chat`, type what you want. `/login` saves a login, `/vault` lists saved names,
`exit` pauses and saves the session, `/end` deletes it. Ctrl+C stops the current task.

## How it works

<p align="center"><img src="assets/architecture.svg" alt="Architecture: the agent loop, vault and sessions stay on your machine; each session runs in one E2B sandbox with Chrome and a terminal" width="860"></p>

The agent loop, the vault and the saved sessions stay on your machine and never run web pages or
downloaded code. Each chat session gets one E2B sandbox. Inside it, a small browser service drives
Chrome over the DevTools protocol and only accepts requests with a per-session token. Secrets reach
it over stdin, never through command arguments or environment variables.

More detail: [docs/how-it-works.md](docs/how-it-works.md).

## Measured

On an Apple M5 Pro running E2B Embed in a Lima VM, one sandbox with 1 vCPU and 1.5 GB:

| | |
|---|---|
| Sandbox start | 0.1 - 0.7 s |
| Open a busy page and return its contents (Deliveroo, booking.com, BBC, a hotel site) | 3 - 8 s |
| Read a page for the agent | 0.3 - 1.9 s |
| Memory per browser sandbox | 0.5 - 1.2 GB on heavy sites |
| Chrome CPU, lite settings vs default | 25% vs 56% average |
| Login restored after the sandbox was deleted | yes (tested) |

## Commands

| Command | What it does |
|---|---|
| `openinstant chat` | Live session. Resumes the last one if it exists. `--new` starts fresh, `--session NAME` keeps several, `--watch` opens a live view of the browser. |
| `openinstant vault init \| set NAME \| list \| remove NAME` | Manage the encrypted vault. Values are typed without echo and never printed. |
| `openinstant site --url URL --task "..."` | One task on a website, then exit. |
| `openinstant template` | Build the browser sandbox image (Python, Playwright, Chromium, Xvfb). |
| `openinstant check`, `browser`, `load --count N` | Smoke tests: a plain sandbox, a browser sandbox, several at once. |
| `openinstant build`, `shop` | Agent tests: build and fix a small project; sign in, save a test card and order from the built-in demo shop. |
| `openinstant audit verify FILE` | Check that a session log was not changed. |
| `openinstant killall` | Delete every sandbox openInstant started. |

Settings live in `.env`; see [docs/configuration.md](docs/configuration.md).

## Limits

- Websites decide how long a login lasts. When one expires, the agent signs in again from the vault.
- Some sites challenge or block automated browsers. Google sometimes refuses sign-in.
- Text inside web pages and emails can try to steer the agent (prompt injection). The agent is told
  to treat it as content, which reduces the risk but does not remove it. Do not save accounts you
  cannot afford to have misused.
- In `chat`, clicks on payment buttons are not confirmed by default; each one is written to the
  audit log. Use `--ask-pay` to approve every payment yourself.
- Today the browser and the terminal share one sandbox per session. See the roadmap.

## Roadmap

- Separate browser and code sandboxes, so scripts the agent runs can never read browser cookies.
- Per-user profiles with locks, and a session manager with a cap and a queue.
- Remembered steps for repeated tasks, replayed with few or no model calls.
- An optional mode that drives your own browser through an extension.

## Security

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
