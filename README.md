# WanzWorker 1.0.0 — PR.SOCIAL Instagram Worker

WanzWorker runs PR.SOCIAL **Instagram follow and like tasks** automatically
with **your own PR.SOCIAL API key** and **your own Instagram accounts**.
It takes orders from the official Worker API, performs the action in a real
browser, reports it, and respects every pacing limit PR.SOCIAL sets —
waiting the full `retry_after` so your key never earns flood rejections.

**Your password is never asked for or stored.** You log in to Instagram
yourself in the browser window the program opens; the session stays in a
local `profiles/` folder on your computer.

## What you need

1. A PR.SOCIAL account with an **API key** (starts with `prsa_`).
   No key yet? Sign in on pr.social and ask Support (topic: *API key*).
   The key appears in the Developer area.
2. One or more **public** Instagram accounts that are **not** linked to a
   profile on the PR.SOCIAL website (website-linked accounts cannot be
   linked to an API key).
3. Python 3.10+ (Windows/Linux), or Docker.

## Install & first run

### Windows
1. Unzip the archive.
2. Copy `config.example.json` to `config.json` and fill in your API key
   and Instagram username(s).
3. Double-click `start.bat`. The first run installs everything.
4. A browser window opens — log in to Instagram, then press Enter in the
   console. Tasks start automatically.

### Linux
```bash
cp config.example.json config.json   # edit it first
./start.sh
```

### Docker
```bash
cp config.example.json config.json   # edit it; set "headless": true
docker compose up -d --build
```
Docker has no screen for the first Instagram login: log in once on a
desktop (Windows/Linux), then copy the `profiles/` folder next to
`docker-compose.yml` before starting the container.

### Try it without a key
```bash
python wanzworker.py --demo
```
Simulated run showing the full task cycle. No real tasks, no Instagram.

## Configuration (`config.json`)

| Field | Meaning |
|---|---|
| `api_key` | Your PR.SOCIAL API key (`prsa_...`). Never share it. |
| `accounts` | Instagram usernames to work with, e.g. `["user_one","user_two"]` |
| `do_follows` / `do_likes` | Which task types to take |
| `action_delay_seconds` | Minimum pause between actions on one account (default 15) |
| `checkpoint_pause_minutes` | How long an account rests after an Instagram checkpoint/action limit |
| `headless` | `true` hides the browser (only after first login) |
| `profile_dir` | Folder with per-account browser sessions |

Useful commands:
- `python wanzworker.py --login USERNAME` — log in / re-login one account
- `python wanzworker.py --once` — one task per account, then stop
- `python wanzworker.py --max-tasks 50` — stop after 50 reported tasks

## How it works

1. Links your Instagram accounts to your API key (`/accounts/add`).
2. New accounts are **confirmed** automatically: the first like task is the
   exam; if no like task is available, the program likes PR.SOCIAL's own
   confirmation post.
3. Takes one order per account (`/getOrder`), opens the target in the
   account's browser, clicks Follow/Like, and reports (`/check`).
4. Instagram likes/follows are paid **once PR.SOCIAL sees them**
   (status *on check*). Keep the like/follow in place — removing it loses
   the payment. Earnings are frozen 24–48 hours before withdrawal.
5. Already-following / already-liked targets are released without
   reporting (reporting them would be rejected). Broken links are
   cancelled. Checkpoints and action limits pause that account.

## Troubleshooting

| Message | Meaning / fix |
|---|---|
| `api_token_invalid` | Wrong/disabled API key. Re-copy it from the Developer area. |
| Account `on_site` | That Instagram account is linked to a PR.SOCIAL website profile; it cannot work via API. Use another account. |
| Account `taken` | Active under another operator's key. Wait for unlink or use another account. |
| `account_check_failed` | Profile missing/private/below quality gate. Make it public, add posts/avatar, re-add. |
| `account_limit` / `account_paused` | Normal pacing. The program rests the account automatically. |
| Checkpoint / "Try again later" | Instagram wants verification. The account is paused; open Instagram yourself and resolve it. |
| "has not bought WanzWorker" | The API key belongs to an account that did not buy the program. Buy it on PR.SOCIAL Market with the same account. |
| No tasks (`empty`) | No open orders for your accounts right now. The program waits and retries. |

## Safety notes

- Use accounts you own. Instagram may limit or checkpoint accounts that
  act too fast; WanzWorker follows PR.SOCIAL's official pace, but no
  software can guarantee an account's safety.
- Keep `config.json` and `profiles/` private — they contain your API key
  and logged-in sessions.
- Earnings depend on available orders and are not guaranteed.

## Support

Contact the developer via the Telegram username on the Market page.
Include the exact console message (never your API key or password).

Version 1.0.0 · Program code `wanzworker`
