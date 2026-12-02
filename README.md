<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img alt="openInstinct" src="assets/logo-light.svg" width="380">
  </picture>
</p>

<p align="center">
  <b>Your own infrastructure for a personal AI assistant.</b><br>
  The assistant gets a computer of its own, a real Chrome and a terminal, in a sandbox you host.<br>
  It signs in with your saved logins without ever seeing them, and remembers where it left off.
</p>

<p align="center">
  <a href="https://github.com/xerk/openInstinct/actions/workflows/tests.yml"><img src="https://github.com/xerk/openInstinct/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/sandbox-E2B%20(self--hosted)-1C1B19" alt="E2B self-hosted">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-A3192D" alt="AGPL-3.0 license"></a>
</p>

<p align="center"><img src="assets/demo.gif" alt="openInstinct at work: it signs in with a saved email and password, reads the sign-in code from email, types a saved card, and places an order" width="860"></p>
<p align="center"><sub>Screenshots from a real run on the built-in demo shop (<code>oi shop</code>), with the terminal side condensed. The model chose every step; the password and card came from the vault and are masked in its screenshots.</sub></p>

## Why

Personal assistants such as [Instinct](https://instinct.com/) work by giving the AI its own
computer, where it can browse, sign in and get things done for you. openInstinct is that
infrastructure in a form you can run yourself: the sandbox, the browser, the vault and the
sessions, open source, on your own Mac or server.

It is an independent project and is not affiliated with Instinct.

## What you can ask it

- "Find wired earphones with a mic for 30-60 AED on noon that work with my iPhone and Mac, and add the best one to my cart."
- "What can I get delivered on Deliveroo in the next 30 minutes for under 50 AED?"
- "Read the Wikipedia article on Firecracker, summarise it and save it to notes.md."
- "Build a small Python project with tests, run them and fix what fails."
- "Sign in to the government portal. I'll approve it on my phone."

## What it does

Each request runs in an isolated [E2B](https://github.com/e2b-dev/E2B) sandbox (a Firecracker
microVM) with a real, non-headless Chrome on a virtual screen and a terminal with a workspace.
A Claude model decides each step. openInstinct adds what an assistant needs to be useful day to day:

| | |
|---|---|
| **Vault** | Logins and cards are encrypted on your machine. The model only ever sees names like `noon.password`. |
| **One-step sign-in** | Fills the saved login for the current site, including two-page forms (email, then password). If it is signed in to your email, it reads sign-in codes there itself. |
| **Phone approvals** | For sign-ins you approve in an app, it tells you what to tap and watches the page until it moves on. |
| **Sessions that last** | `exit` pauses the sandbox with its tabs, files and logins. Idle sessions pause after 10 minutes and use no CPU or memory. |
| **Logins that survive** | Cookies are backed up encrypted after each task and restored into any new sandbox. |
| **Light** | Short instructions, old page contents trimmed from the context, Chrome tuned to use about half the CPU. |
| **Audit log** | Every step goes to a JSONL log with secrets removed, each line hash-chained to the one before. |

## The vault

<p align="center"><img src="assets/vault.svg" alt="Set a passphrase with oi vault init and add secrets with oi vault set or /login in chat. When the agent signs in, the model asks by name, the value goes over stdin to the sandbox and is typed into the page; screenshots and logs hide it." width="860"></p>

```bash
oi vault init                 # choose a passphrase (12+ characters)
oi vault set noon.email       # add values one by one, typed without echo
oi vault set noon.password
oi vault list                 # names only, never values
```

Names are `site.field` (`noon.email`, `google.password`) and `card.name`, `card.number`,
`card.exp`, `card.cvc` for a card. The vault is a single file, `vault.enc.json`, encrypted with
AES-256-GCM under a key derived from your passphrase with scrypt. Lose the passphrase and the
vault cannot be opened.

## Quick start

You need Python 3.11+, an [Anthropic API key](https://platform.claude.com) and a self-hosted E2B
(E2B Embed). Setting up E2B takes about 20 minutes:

- **macOS** (Apple silicon M3 or newer): [docs/setup-macos.md](docs/setup-macos.md)
- **Linux server** (bare metal or a VM with nested virtualization): [docs/setup-linux.md](docs/setup-linux.md)

Then:

```bash
git clone https://github.com/xerk/openInstinct && cd openInstinct
python3 -m venv .venv && .venv/bin/pip install -e .
cp .env.example .env && chmod 600 .env    # add your Anthropic key and the E2B values
.venv/bin/oi template                     # build the browser sandbox image, once
.venv/bin/oi shop                         # optional: the demo above, end to end
.venv/bin/oi chat
```

Inside `chat`, type what you want. `/login` saves a login, `/vault` lists saved names, `exit`
pauses and saves the session, `/end` deletes it. Ctrl+C stops the current task.

## How it works

<p align="center"><img src="assets/architecture.svg" alt="Architecture: the agent loop, vault and sessions stay on your machine; each session runs in one E2B sandbox with Chrome and a terminal" width="860"></p>

The agent loop, the vault and the saved sessions stay on your machine and never open web pages or
run downloaded code. Each chat session gets one E2B sandbox. Inside it, a small browser service
drives Chrome over the DevTools protocol and only accepts requests carrying a per-session token.
More detail in [docs/how-it-works.md](docs/how-it-works.md).

## Measured

On an Apple M5 Pro running E2B Embed in a Lima VM, one sandbox with 1 vCPU and 1.5 GB:

| | |
|---|---|
| Sandbox start | 0.1 - 0.7 s |
| Open a busy page and return its contents (Deliveroo, booking.com, BBC, a hotel site) | 3 - 8 s |
| Read a page for the agent | 0.3 - 1.9 s |
| Memory per browser sandbox | 0.5 - 1.2 GB on heavy sites |
| Chrome CPU, lite settings vs default | 25% vs 56% average |
| Login restored after the sandbox was deleted | yes |

## Commands

| Command | What it does |
|---|---|
| `oi chat` | Live session; resumes the last one. `--new` starts fresh, `--session NAME` keeps several, `--watch` shows the browser live, `--ask-pay` asks before every payment. |
| `oi vault init \| set NAME \| list \| remove NAME` | Manage the vault. |
| `oi site --url URL --task "..."` | One task on one website, then exit. |
| `oi template` | Build the browser sandbox image (Python, Playwright, Chromium, Xvfb). |
| `oi check`, `browser`, `load --count N` | Smoke tests: a plain sandbox, a browser sandbox, several at once. |
| `oi build`, `shop` | Agent tests: build and fix a small project; the demo shop run shown above. |
| `oi audit verify FILE` | Check that a session log was not changed. |
| `oi killall` | Delete every sandbox openInstinct started. |

Settings live in `.env`; see [docs/configuration.md](docs/configuration.md).

## Limits

- Websites decide how long a login lasts. When one expires, the agent signs in again from the vault.
- Some sites challenge or block automated browsers. Google sometimes refuses the sign-in.
- Text in web pages and emails can try to steer the agent (prompt injection). The agent is told to
  treat it as content, which lowers the risk but does not remove it. Do not save accounts you
  cannot afford to have misused.
- Payments are not confirmed by default; each payment click is written to the audit log.
  Run `oi chat --ask-pay` to approve each one yourself.
- The browser and the terminal share one sandbox per session for now.

## Roadmap

- Separate browser and code sandboxes, so scripts the agent runs can never read browser cookies.
- Per-user profiles with locks, and a session manager with a cap and a queue, for many users on one server.
- Remembered steps for repeated tasks, replayed with few or no model calls.
- An optional mode that drives your own browser through an extension.

## Star history

<a href="https://star-history.com/#xerk/openInstinct&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=xerk/openInstinct&type=Date&theme=dark">
    <img alt="Star history chart" src="https://api.star-history.com/svg?repos=xerk/openInstinct&type=Date" width="600">
  </picture>
</a>

## Security

Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## License

Copyright (C) 2026 xerk. Licensed under the [GNU AGPL-3.0](LICENSE).

You can use, change and share openInstinct freely, including at work. If you distribute it, or
run a changed version as a service that other people use over a network, you must make the full
source available under the same license. For a commercial license without these terms, open an issue.
