# How it works

## The pieces

| Piece | Where it runs | What it does |
|---|---|---|
| `openinstant/agent.py` | your machine | The agent loop: sends the conversation to Claude, runs the tools it asks for, writes the audit log. |
| `openinstant/vault.py` | your machine | Encrypted store for logins and cards (AES-256-GCM, key from your passphrase with scrypt). |
| `openinstant/cli.py` | your machine | Commands, sessions, login backups. |
| `openinstant/sandbox.py` | your machine | Talks to E2B: creates, pauses, resumes and deletes sandboxes, moves files. |
| `openinstant/sandbox_side/browserd.py` | in the sandbox | Starts Xvfb and Chromium, drives it over the DevTools protocol, serves a small HTTP API on 127.0.0.1 behind a token. |
| `openinstant/sandbox_side/bctl.py` | in the sandbox | The client the host calls for each browser action. Reads secrets from stdin. |

## A request, step by step

1. You type a request in `openinstant chat`.
2. The agent sends it to Claude with a short system prompt and the tool list. Claude replies with
   tool calls: open a page, click, sign in, run a command, read a file.
3. Each tool call is checked by `policy.py` (private network addresses are blocked) and then run in
   the sandbox. Browser actions return a short summary of the new page, so the model rarely needs
   a separate read.
4. Results go back to Claude until it answers. Every call and result is written to
   `results/<run>/audit.jsonl`, with known secret values replaced by `[REDACTED]`.

## Secrets

- The model is told which names exist (`noon.email`, `card.number`) and never the values.
- `browser_login` and `browser_fill_secret` pass the value from the vault to the sandbox over
  stdin. It never appears in a command line, an environment variable or the model's context.
- Fields that were filled from the vault, and password, one-time-code and card fields, are drawn
  black in every screenshot.
- Values typed with `browser_type` or written to files are refused if they match a vault value.

## Sessions

- `exit` saves the conversation in `sessions/<name>.json` and pauses the sandbox. E2B snapshots
  memory and disk, so Chrome comes back with the same tabs.
- An idle session pauses itself after `SBX_IDLE_MINUTES` (default 10). While the agent works, the
  timer is refreshed so a long task is not paused halfway.
- After each task (at most every two minutes) and on exit, the browser's cookies and site data are
  copied to `profiles/<name>.profile.enc`, encrypted with your vault passphrase. When a session
  has to start in a new sandbox (deleted, expired, or `--new`), they are restored before Chrome
  starts.
- If a saved sandbox is gone, the conversation is kept and the agent is told its computer was reset.
  `--new` archives the old conversation instead of deleting it.
- When you resume, openInstant checks whether the browser service inside is older than your copy
  and restarts it if so. Logins are kept because the Chrome profile is on disk.

## The browser

- Chromium runs headful on Xvfb, started without automation flags and controlled over CDP, so
  `navigator.webdriver` is false and the user agent is a normal Chrome one.
- Lite settings (on by default): no autoplaying media, Chrome's background services off, at most two
  tabs and two renderer processes. This cut average CPU from 56% to 25% in our tests.
- After each action the service waits for the page to load plus up to 0.8 s of network quiet, and
  clicks "Accept" in cookie or privacy banners.
- Only visible iframes of a useful size are scanned. Hidden ad and tracker frames are skipped, which
  took page reads from about 6 s to under 2 s on busy sites.

## The model's context

- The system prompt is three short lines.
- When the conversation passes about 20k tokens, old tool results are cleared on the server
  (Claude's context editing), keeping the last four.
- Page summaries are capped at 800 characters and 25 elements; a full read returns up to 4000.

## What it does not protect against

- Prompt injection: a page or email can try to steer the agent.
- Scripts the agent runs share the sandbox with Chrome and could read its cookies. Splitting the
  two into separate sandboxes is on the roadmap.
- A site can still log you out, rate-limit you, or block automated browsers.
