<h1 align="center">
  <img src="assets/avatar-clean.png" width="140" alt="Zhenxun AI logo" /><br/>
  Zhenxun AI
</h1>

<hr/>

<p align="center">
  A self-hostable Telegram AI bot with credit billing, admin bot and Mini Apps (task center, AI image generation, user center).<br/>
  Free and open source forever - free for personal use, allowed for commercial operation. Reselling the source code is prohibited.
</p>

<p align="center">
  <a href="https://github.com/lszyk26/mahiroaibot/releases"><img alt="GitHub release" src="https://img.shields.io/github/v/release/lszyk26/mahiroaibot?style=flat-square&label=release"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-Anti--Resale%20Source%201.0-blue?style=flat-square"></a>
  <a href="https://github.com/lszyk26/mahiroaibot/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/lszyk26/mahiroaibot?style=flat-square&color=yellow"></a>
  <a href="https://www.python.org/"><img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue?style=flat-square&logo=python&logoColor=white"></a>
</p>

<p align="center">
  Click to get started 👉 <a href="DEPLOY.md">Deployment Guide</a>
</p>

<p align="center">
  <a href="README.zh-CN.md">简体中文</a> | English
</p>

> **WARNING: Anti-resale notice**
> This project's source code is **permanently free and public**. **Reselling the source code in any form is prohibited** (including modified / rebranded versions, or packaging it into paid tutorials or templates).
> **Official repository: <https://github.com/lszyk26/mahiroaibot>**
> If you **paid money** for this source code, you have been scammed: request a refund, report the seller, and get the code only from the official repository.
> License: [Anti-Resale Source License 1.0](LICENSE) (free for commercial deployment; reselling the source code itself is prohibited).

A complete open-source implementation of a Telegram AI bot you can put straight into production: **user bot + admin bot + web admin console + Telegram Mini Apps (task center, AI image generation, user center)**.
It works with any OpenAI-compatible API (official APIs, New API, One API, self-hosted gateways) and ships with everything needed for **commercial operation**: credit billing, redeem codes, daily check-in, referral commission, payments, model routing, prompt management, broadcasting, audit logs and more.

## Why open source

- **Free and public forever**: the full source code stays free and open - anyone can download, modify and deploy it
- **Free for personal use**: self-host it for yourself at zero cost, no license fee and no feature gating
- **Commercial operation allowed**: run it as a paid service with no permission or revenue share required
- **Reselling the source code is prohibited**: you may not sell the source code itself (including modified / rebranded copies)
- **No reinventing the wheel**: a production-ready Telegram AI bot foundation - **clone, fill in the config, run**

---

## Features

**User bot (`app.py`)**

- Private and group chat, text / images / files / long messages, SSE streaming, auto-continue
- Full button panel via `/start`: switch models, thinking depth, credits, top-up, invite, clear context, help
- Multi-model routing (`channels` + `model_catalog`); billing by model multiplier / token usage / per-round rules
- Credits: signup bonus, daily check-in, streak bonus, referral commission, redeem codes, top-up orders
- Tool calling: search MCP, sandbox commands, reverse-engineering tools (toggleable in config)
- Channel gate (optional), broadcasting, announcement summaries
- Context management, conversation modes (system prompt presets), thinking depth control
- Rich messages: `sendRichMessage` tables / lists / code blocks / copy buttons, automatic HTML keyboard fallback
- VIP membership: VIP / SVIP plans, auto-renew plans (with grace period and breach handling), 5h / weekly / monthly quota windows, coupons

**Admin (`admin.py` + `adminweb.py`)**

- Standalone admin bot with full button UI: user management, credit adjustments, bans, order review, redeem codes, broadcasting, service monitoring
- Model catalog / channel maintenance, price sync, online prompt editing (hot reload)
- Web admin console (`webadmin/`): Telegram WebApp Mini App, authenticated by Telegram initData HMAC, owner-only
- Dashboard, audit log (`admin_audit`), ticket system

**Mini Apps (`mahiro_*`)**

- Task center (`mahiro_tasks.py` + `mahiro_taskapp.html`): admins publish tasks (credit reward, quota, link, review mode, task media); users submit text / screenshot / video proof; auto review (answer match) or manual review, credits paid on approval
- Zhenxun AI image generation (`mahiro_image.py` + `mahiro_imageapp.html`): text-to-image / image-to-image, credits priced by clarity × ratio, generation history
- User center (`mahiro_center.py` + `mahiro_centerapp.html`): credits & usage, top-up, VIP plans, referrals, tickets
- Client API (`mahiro_chat.py`): `/mahiro/v1/chat/completions` (OpenAI-compatible), `/mahiro/v1/channels`, `/mahiro/v1/me`
- Login (`mahiro_auth.py`): Telegram bot verification code / Telegram initData → `X-Mahiro-Token`

**Commercial foundation**

- Payments: EPay V1 (Alipay / WeChat Pay), OKPay (USDT / TRX), with callback signature verification, active polling and idempotent crediting
- Tiers (`tiers.py`), multi-level referral commission (`invite.py`)
- All data in local SQLite (`bot.db`, WAL mode, tables auto-created on first start) - no external database required

---

## Repository layout

| Path | Description |
|---|---|
| `app.py` | User bot main program (long polling, chat, billing, panel) |
| `admin.py` | Admin bot main program (standalone process, shares `bot.db`) |
| `adminweb.py` | Web admin backend (aiohttp, default 127.0.0.1:8199) |
| `webadmin/` | Web admin frontend (Telegram Mini App static files) |
| `webapp/` | Upload page static files |
| `mahiro_tasks.py` | Task center backend (publish / submit / review / proof upload) |
| `mahiro_taskapp.html` | Task center Mini App frontend |
| `mahiro_image.py` | AI image generation backend (txt2img / img2img, clarity × ratio pricing) |
| `mahiro_imageapp.html` | AI image generation Mini App frontend |
| `mahiro_center.py` / `mahiro_centerapp.html` | User center Mini App (credits / top-up / VIP / invite / tickets) |
| `mahiro_chat.py` | OpenAI-compatible chat API for clients (`/mahiro/v1/chat/completions`) |
| `mahiro_auth.py` | Mini App login (verification code / Telegram initData → token) |
| `mahiro_taskapp_vue.js` / `mahiro_taskapp_tg.js` | Shared Vue / Telegram helper scripts for the Mini Apps |
| `mahiro_imageapp_logo.jpg` / `mahiro_centerapp_logo.png` | Mini App logos |
| `llm.py` | OpenAI-compatible streaming client (function calling / refusal detection) |
| `apikey.py` | OpenAI-compatible API server (API keys + `/v1/chat/completions`) |
| `storage.py` | SQLite storage layer (users / credits / history / orders / redeem codes...) |
| `tools.py` | Tool-calling layer (search MCP, sandbox commands, reverse-engineering tools) |
| `channels.py` / `chanpool.py` / `modelcat.py` | Channels, model pool and billing routing |
| `pay.py` / `pay_ok.py` | EPay / OKPay payments |
| `invite.py` / `tiers.py` / `tickets.py` / `timebase.py` | Referrals / tiers / tickets / time base |
| `prompthub.py` + `prompt_jb.txt` | Prompt management (hot reload) and default system prompt |
| `branding.py` | Project attribution / anti-resale watermark (**do not remove**) |
| `config.example.json` | Configuration template (copy to `config.json` and edit) |
| `requirements.txt` | Python dependencies |
| `deploy.sh` | One-command deployment script (systemd) |
| `deploy/` | systemd units and nginx example |
| `sbx/` | Optional sandbox Dockerfile and helper scripts |

---

## Quick start

### 0. Prerequisites

- A Linux server (Ubuntu 22.04+ / Debian 12+ both fine), Python 3.10+
- Two Telegram bot tokens (create them with `@BotFather`):
  - User bot: the bot your users chat with
  - Admin bot: for administrators (optional - you can leave it empty and run the user bot only)
- An OpenAI-compatible API: `api_base` (e.g. `https://api.example.com/v1`) + `api_key`
- Your Telegram numeric ID (for `owner_ids`; message @userinfobot to get it)

### 1. Clone & install

```bash
sudo git clone https://github.com/lszyk26/mahiroaibot.git /opt/wbbot2
cd /opt/wbbot2
sudo ./deploy.sh install
```

`deploy.sh install` will: install system dependencies (python3 / venv / sqlite3 / git / curl) -> create a venv ->
install `requirements.txt` -> copy `config.example.json` to `config.json` -> install systemd services
(`wbbot2.service`, `wbbot2admin.service`).

### 2. Edit the config

```bash
sudo nano /opt/wbbot2/config.json
```

Fill in at least these:

```jsonc
{
  "bot_token": "123456:your-user-bot-token",
  "bot_username": "your_bot",
  "api_base": "https://api.example.com/v1",
  "api_key": "sk-your-upstream-api-key",
  "owner_ids": [123456789],
  "admin_bot": {
    "token": "123456:your-admin-bot-token",
    "owner_ids": [123456789]
  },
  "channels": {
    "wb": {
      "api_base": "https://api.example.com/v1",
      "api_key": "sk-your-upstream-api-key",
      "models": ["gpt-4o-mini"]
    }
  },
  "default_model": "gpt-4o-mini",
  "model_whitelist": ["gpt-4o-mini"],
  "db": "/opt/wbbot2/data/bot.db",
  "log": "/opt/wbbot2/data/bot.log"
}
```

> `channels.wb` is the default channel and must also point to your API endpoint and key
> (the top-level `api_base`/`api_key` are mainly used for default model calls).
> If `channels` is omitted, the program falls back to the built-in default channel (`wb`),
> but you will still need to configure it before use.

Then start:

```bash
sudo systemctl enable --now wbbot2 wbbot2admin
sudo systemctl status wbbot2 wbbot2admin
```

The database and tables are created automatically on first start (`/opt/wbbot2/data/bot.db`).
Send `/start` to the user bot to see the panel; send `/start` to the admin bot to see the admin panel.

### 3. Web admin console (optional)

The console is embedded in `admin.py` and listens on `127.0.0.1:8199` by default.
To open it as a Telegram Mini App you need an HTTPS reverse proxy; see `deploy/nginx-adminweb.conf.example`:

```nginx
# Replace admin.example.com with your domain and fix the certificate paths
location / { proxy_pass http://127.0.0.1:8199; }
```

Then set `"admin_web": {"url": "https://admin.example.com/"}` in `config.json`.
Send `/start` to the admin bot in Telegram and tap the "open console" button.

---

## Configuration reference (common keys)

| Key | Description |
|---|---|
| `bot_token` / `bot_username` | User bot token and username |
| `api_base` / `api_key` | OpenAI-compatible API endpoint and key |
| `owner_ids` | Admin Telegram numeric IDs (owner commands / admin whitelist) |
| `admin_bot.token` / `admin_bot.owner_ids` | Admin bot token and admin IDs |
| `admin_web.url` | Public HTTPS URL of the web admin console |
| `api_public` | Public base URL (e.g. `https://example.com/bot2/v1`): base for the OpenAI-compatible API, also used to derive the task center / image / user center Mini App links |
| `channels` | Channel definitions: `api_base`, `api_key`, `models`, `billing` |
| `default_channel` | Default channel key (default `wb`) |
| `model_whitelist` / `default_model` | Available models / default model |
| `model_catalog` | Optional: model catalog (`routes`: channel + upstream model + weight) |
| `model_pricing` | Optional: per-token price table (built-in defaults otherwise) |
| `credits` | Credit system: signup bonus, per-round / tool / long-context charges |
| `vip` | VIP membership: `plans`, quota windows, auto-renew grace / breach, coupons |
| `image_gen` | Image generation: `enabled`, upstream `api_base` / `api_key` / `model`, `cost`, `prices` (clarity × ratio), `min_days` (new-account gate) |
| `checkin` / `invite` | Daily check-in rewards / referral commission (can be disabled) |
| `channel_gate` | Channel membership gate (optional; enabled only when `enabled: true`) |
| `db` / `log` | SQLite database path and log path |
| `http.host` / `http.port` | Embedded HTTP server for payment callbacks (example uses 127.0.0.1:8198) |
| `admin_web.port` | Web admin console listen port (default 127.0.0.1:8199) |
| `reload_token` | Token for the `/reload` hot-reload endpoint (use a random string) |
| `epay` / `okpay` | Payment gateway settings (optional) |
| `tools` / `search_mcp` / `search_token` | Tool calling and search MCP (optional) |
| `tg_api_base` | Telegram Bot API base (official by default; can point to a local proxy) |
| `cert_check_domains` | Optional: domains whose certificates the console's service monitor checks |

See [`config.example.json`](config.example.json) for all fields. Most omitted fields fall back to built-in defaults.

---

## Deployment & operations

### systemd

`deploy.sh install` creates two services:

- `wbbot2.service` -> `/opt/wbbot2/venv/bin/python /opt/wbbot2/app.py`
- `wbbot2admin.service` -> `/opt/wbbot2/venv/bin/python /opt/wbbot2/admin.py`

They share the same `bot.db` and use `flock` to prevent duplicate starts (never run multiple instances against one database).
You can also copy `deploy/wbbot2.service` and `deploy/wbbot2admin.service` to `/etc/systemd/system/` and adjust the paths.

### Common commands

```bash
systemctl restart wbbot2            # restart the user bot
systemctl restart wbbot2admin       # restart the admin bot
journalctl -u wbbot2 -f             # logs (or tail -f /opt/wbbot2/data/bot.log)
./deploy.sh check                   # self-check
./deploy.sh update                  # pull updates and restart
```

### Database

`bot.db` is SQLite (WAL). Main tables: `users`, `daily`, `chats`, `history`, `credit_log`,
`orders`, `redeem`, `checkin`, `invite_*`, `tickets`, `modes`, `admin_audit`,
`usage_log`, `billing_log`, `mahiro_tokens`, `mahiro_tasks`, `mahiro_task_subs`,
`mahiro_task_media`, `mahiro_image_gen`.

For backups, stop writes and use `sqlite3 bot.db ".backup backup.db"` for a consistent snapshot
(or copy the `-wal` and `-shm` files together with the database).

See [DEPLOY.md](DEPLOY.md) for a detailed deployment guide.

---

## FAQ

- **Exits on start / invalid token**: check the first error in `journalctl -u wbbot2` or `data/bot.log`; verify `bot_token`.
- **Bot doesn't respond**: check network access to `api.telegram.org`; in restricted networks set `tg_api_base` to a local proxy.
- **503 / 402 / upstream errors**: check your OpenAI-compatible upstream quota/status; `curl` its `/v1/models` and a minimal chat request.
- **Stuck on "processing..."**: upstream timeout or quota issue; check request errors in `data/bot.log`.
- **Admin bot doesn't respond**: make sure `admin_bot.token` is set and `owner_ids` includes your numeric ID; restart `wbbot2admin`.
- **Web console blank / unreachable**: confirm `adminweb` listens on 127.0.0.1:8199, `admin_web.url` is HTTPS, and nginx proxies correctly; Mini Apps require HTTPS.
- **Mini Apps (task center / image generation / user center) won't open**: Mini Apps require HTTPS; reverse proxy `/mahiro/` to the user bot's embedded HTTP server (`http.port`, e.g. 8198).
- **Credits not charged / not added**: check `config.credits`, `users.credits` and `credit_log` in the database.
- **Payment not credited**: make sure `notify_url` is a public HTTPS URL and whitelisted by the payment provider; check the `orders` table.
- **Add a model**: add an entry in the admin "model catalog" (channel + upstream model + weight), or edit `model_whitelist` / `channels` in `config.json`.

---

## Anti-resale & watermarks

To prevent rebranded resale, the project contains built-in origin markers - **do not remove them** (removing them violates the LICENSE):

1. Project name / official repo / "resale prohibited" notice in every source file header;
2. `PROJECT_NAME`, `REPO_URL`, `FINGERPRINT`, `ANTI_RESALE_NOTICE` in `branding.py`;
3. **No visible attribution is shown in user-facing messages**; only an invisible zero-width watermark is appended to `/start` and `/help`;
4. `branding.WATERMARK_ZW`: a zero-width watermark (U+200B / U+2060 encoding the origin);
5. The startup log banner `project: ... | Anti-Resale Source License 1.0`.

See [NOTICE.md](NOTICE.md) for details.

---

## Disclaimer

- This project is for learning, research and lawful use only; comply with the laws of your jurisdiction
  and the terms of service of Telegram and your upstream API provider.
- This repository does not include any upstream gateway code (such as wb2api); you provide `api_base` yourself.
- Keep `config.json` and `data/` (keys and user data) private; never commit them to a public repository.
- License: [LICENSE](LICENSE) (Anti-Resale Source License 1.0). Commercial operation of the bot service
  is free; **reselling the source code itself is prohibited**.
