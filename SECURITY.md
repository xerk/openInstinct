# Security

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private reporting instead:
**Security > Report a vulnerability** on this repository. Include steps to reproduce and what an
attacker could reach. You will get an answer within a week.

## Scope

In scope: anything that lets a web page, an email, a downloaded file or another user

- read vault values, browser cookies or session files,
- make the agent act outside what the user asked for in a way the design should prevent,
- reach the browser service or E2B's control ports from outside the machine.

Out of scope: prompt injection that only changes the agent's answer, and sites logging you out or
blocking automated browsers. These are known limits, listed in the README.

## Running it safely

- Keep `.env`, `vault.enc.json`, `sessions/` and `profiles/` private. They are in `.gitignore`.
- Block E2B's ports from your network before anything else (see `docs/setup-linux.md`).
- Leave `SBX_VAULT_PASSPHRASE` empty unless runs must start unattended.
- Save only accounts you can afford to have misused, and prefer test accounts and test cards.
- Do not use `oi chat --auto-pay` while a real card or account credit can be charged.
