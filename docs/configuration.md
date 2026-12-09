# Configuration

Settings are read from `.env` in the project folder (or `~/.openinstinct/.env` when installed with
pip; set `OPENINSTINCT_HOME` to use another folder). A `.env.e2b` file next to it, if present,
overrides `.env` and is a handy place for the E2B values only.

| Setting | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | | **Required**, the only key needed in local mode. Your Claude API key. |
| `E2B_API_KEY` | | E2B mode only. Key of your E2B install (`sdk.env`). |
| `E2B_API_URL` | | E2B mode only. E2B API, e.g. `http://127.0.0.1:3000`. |
| `E2B_SANDBOX_URL` | | E2B mode only. E2B sandbox proxy, e.g. `http://127.0.0.1:3002`. |
| `SBX_RUNTIME` | `auto` | `local`: on this computer with your Chrome. `e2b`: in E2B sandboxes. `auto`: E2B when `E2B_API_KEY` is set, otherwise local. |
| `SBX_LOCAL_TRUST` | `0` | Local mode: `1` runs shell commands without asking. |
| `SBX_CHROME_PATH` | | Local mode: the Chrome to use. By default your installed Google Chrome, else Playwright's Chromium. |
| `SBX_MODEL` | `claude-haiku-5-5` | Model for the agent. The default is the cheapest Claude ($0.10 / $0.50 per million input / output tokens); a shopping search costs under 1 cent. |
| `SBX_EFFORT` | `medium` | `low` is faster and cheaper; `high` is better on long tasks. |
| `SBX_IDLE_MINUTES` | `10` | An idle session pauses after this. |
| `SBX_SESSION_KEEP_DAYS` | `30` | Paused sessions are deleted after this. |
| `SBX_VAULT_PATH` | `vault.enc.json` | Vault file. |
| `SBX_VAULT_PASSPHRASE` | | Lets runs start without a prompt. Anyone with `.env` can then open the vault. |
| `SBX_BROWSER_TEMPLATE` | `sbx-browser` | E2B template built by `oi template`. |
| `SBX_MAX_TABS` | `2` | Older tabs are closed beyond this. |
| `SBX_RENDERERS` | `2` | Chrome renderer processes. |
| `SBX_IDLE_WAIT_MS` | `800` | Wait for network quiet after a page action. |
| `SBX_LITE` | `1` | No autoplaying media, Chrome background services off. |
| `SBX_PERMISSIONS` | `all` | Site permissions Chrome allows without asking: location, notifications, camera, microphone, clipboard and more. A comma list such as `geolocation,notifications` limits them. |
| `SBX_GEO` | | Location for sites that ask, as `lat,lon` (e.g. `25.2048,55.2708`). Empty: the computer's own location, where Chrome has one. |
| `SBX_NO_IMAGES` | `0` | `1` loads no images. Lighter, but breaks image captchas and QR codes. |
| `SBX_MEM_STOP_GB` | `8` | `load` stops adding sandboxes below this much free memory (Linux only). |

## Files openInstinct writes

| Path | Contents | Private |
|---|---|---|
| `vault.enc.json` | Encrypted logins and cards | yes (mode 600) |
| `sessions/` | Conversations, one file per session | yes |
| `profiles/` | Encrypted browser login backups | yes |
| `results/` | Audit logs, screenshots, test results | contains page text and screenshots |
| `local/work/` | Local mode: the agent's workspace | your files |
| `local/browser/` | Local mode: one Chrome profile per session (logins) | yes |

All of these are in `.gitignore`.
