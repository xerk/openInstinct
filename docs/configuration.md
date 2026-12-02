# Configuration

Settings are read from `.env` in the project folder (or `~/.openinstant/.env` when installed with
pip; set `OPENINSTANT_HOME` to use another folder). A `.env.e2b` file next to it, if present,
overrides `.env` and is a handy place for the E2B values only.

| Setting | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | | Your Claude API key. |
| `E2B_API_KEY` | | Key of your E2B install (`sdk.env`). |
| `E2B_API_URL` | | E2B API, e.g. `http://127.0.0.1:3000`. |
| `E2B_SANDBOX_URL` | | E2B sandbox proxy, e.g. `http://127.0.0.1:3002`. |
| `SBX_MODEL` | `claude-haiku-5-5` | Model for the agent. |
| `SBX_EFFORT` | `medium` | `low` is faster and cheaper; `high` is better on long tasks. |
| `SBX_IDLE_MINUTES` | `10` | An idle session pauses after this. |
| `SBX_SESSION_KEEP_DAYS` | `30` | Paused sessions are deleted after this. |
| `SBX_VAULT_PATH` | `vault.enc.json` | Vault file. |
| `SBX_VAULT_PASSPHRASE` | | Lets runs start without a prompt. Anyone with `.env` can then open the vault. |
| `SBX_BROWSER_TEMPLATE` | `sbx-browser` | E2B template built by `openinstant template`. |
| `SBX_MAX_TABS` | `2` | Older tabs are closed beyond this. |
| `SBX_RENDERERS` | `2` | Chrome renderer processes. |
| `SBX_IDLE_WAIT_MS` | `800` | Wait for network quiet after a page action. |
| `SBX_LITE` | `1` | No autoplaying media, Chrome background services off. |
| `SBX_NO_IMAGES` | `0` | `1` loads no images. Lighter, but breaks image captchas and QR codes. |
| `SBX_MEM_STOP_GB` | `8` | `load` stops adding sandboxes below this much free memory (Linux only). |

## Files openInstant writes

| Path | Contents | Private |
|---|---|---|
| `vault.enc.json` | Encrypted logins and cards | yes (mode 600) |
| `sessions/` | Conversations, one file per session | yes |
| `profiles/` | Encrypted browser login backups | yes |
| `results/` | Audit logs, screenshots, test results | contains page text and screenshots |

All four are in `.gitignore`.
