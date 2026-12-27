# Deployment Guide (DEPLOY)

**English** | [简体中文](DEPLOY.zh-CN.md)

## Requirements

- Linux (Ubuntu 22.04+ / Debian 12+ recommended), root access
- Python 3.10+ (3.11+ preferred)
- The server must be able to reach `api.telegram.org` and your OpenAI-compatible API
- Two Telegram bot tokens (user bot / admin bot; the admin bot is optional)
- An OpenAI-compatible API (`api_base` + `api_key`)

## 1. Quick path

```bash
sudo git clone https://github.com/lszyk26/mahiroaibot.git /opt/wbbot2
cd /opt/wbbot2
sudo ./deploy.sh install
sudo nano /opt/wbbot2/config.json     # fill in bot_token / api_key / owner_ids / admin_bot.token
sudo systemctl enable --now wbbot2 wbbot2admin
sudo ./deploy.sh check
```

`deploy.sh install` will:

1. Install system dependencies (python3 / python3-venv / python3-pip / sqlite3 / git / curl)
2. Clone or update the code into `APP_DIR` (default `/opt/wbbot2`)
3. Create a venv and install `requirements.txt`
4. Copy `config.example.json` -> `config.json` (existing file is kept; mode 600)
5. Write `/etc/systemd/system/wbbot2.service` and `wbbot2admin.service`
6. Start the services and run a self-check if `config.json` already contains real values

## 2. Manual install (without deploy.sh)

```bash
sudo git clone https://github.com/lszyk26/mahiroaibot.git /opt/wbbot2
cd /opt/wbbot2
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp config.example.json config.json && chmod 600 config.json
sudo nano config.json

# You can also run it directly in screen / tmux:
./venv/bin/python app.py            # user bot
./venv/bin/python admin.py          # admin bot (also starts the web console)
```

### systemd (manual)

Copy `deploy/wbbot2.service` and `deploy/wbbot2admin.service` to `/etc/systemd/system/`,
adjust `WorkingDirectory` and `ExecStart`, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now wbbot2 wbbot2admin
```

## 3. Key configuration

- `bot_token`: user bot token (created with @BotFather)
- `bot_username`: user bot username (without @)
- `api_base` + `api_key` + `channels.wb`: your OpenAI-compatible upstream (fill both with your URL / key)
- `owner_ids`: list of your Telegram numeric IDs
- `admin_bot.token` + `admin_bot.owner_ids`: admin bot
- `db` / `log`: use absolute paths under `/opt/wbbot2/data/...` (directory is created automatically)
- `http.host` / `http.port`: bind address for payment callbacks (example uses `127.0.0.1:8198`; the web console listens on `admin_web.port`, default 8199)
- `model_whitelist` / `default_model`: model whitelist and default model (must match real upstream model names)
- `reload_token`: token for the hot-reload endpoint; change it to a random string

### Web console reverse proxy

Telegram Mini Apps require HTTPS. See `deploy/nginx-adminweb.conf.example`:

```nginx
server {
    listen 443 ssl http2;
    server_name admin.example.com;
    ssl_certificate     /etc/letsencrypt/live/admin.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/admin.example.com/privkey.pem;
    location / {
        proxy_pass http://127.0.0.1:8199;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

And set `"admin_web": {"url": "https://admin.example.com/"}` in `config.json`.

### Mini App reverse proxy

The task center / AI image / user center Mini Apps are served under `/mahiro/` by the user bot's
embedded HTTP server (`http.port`, e.g. 8198) - they also need an HTTPS reverse proxy:

```nginx
location ^~ /mahiro/ {
    proxy_pass http://127.0.0.1:8198;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Also set `api_public` in `config.json` to the API URL under that domain (e.g. `https://example.com/bot2/v1`) -
the Mini App links are derived from its scheme://host.

### Payment callbacks (optional)

The public domain used by `epay.notify_url` / `okpay.callback_url` must reverse-proxy
the `/wbbot2pay/` path to `http.port` (example: 8198), e.g.:

```nginx
location ^~ /wbbot2pay/ {
    proxy_pass http://127.0.0.1:8198/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

## 4. Upgrading

```bash
cd /opt/wbbot2
sudo ./deploy.sh update
```

The script runs `git pull` (hard reset to origin/main), installs missing dependencies and restarts services.
Back up `config.json` and `data/bot.db` before upgrading.

## 5. Migration / backup

Only two things need backing up:

- `/opt/wbbot2/config.json` (contains all secrets)
- `/opt/wbbot2/data/` (`bot.db` database, logs, upload cache, etc.)

```bash
# stop services -> consistent snapshot -> archive
sudo systemctl stop wbbot2 wbbot2admin
sqlite3 /opt/wbbot2/data/bot.db ".backup '/tmp/bot.db.bak'"
sudo tar -czf wbbot2-backup.tgz -C /opt config.json wbbot2/data
```

To migrate: prepare the new machine -> extract the backup into `APP_DIR` -> run `./deploy.sh install`.

## 6. Troubleshooting

| Symptom | What to check |
|---|---|
| Service won't start | `journalctl -u wbbot2 -n 200 --no-pager`; `data/bot.log` |
| Bot doesn't react | Look for `upd id=` / `poll` in logs; check network to `api.telegram.org`, set `tg_api_base` if needed |
| Stuck on "processing..." | Upstream timeout or quota exhausted (402/503); test upstream with `curl` |
| Admin bot silent | Check `admin_bot.token`, `owner_ids`; `journalctl -u wbbot2admin` |
| Web console blank | Must be opened over HTTPS; nginx proxying 8199; `admin_web.url` correct |
| Payment not credited | `notify_url` public HTTPS; provider whitelist; check `orders` table and logs |
| DB locked / duplicate instances | Both processes use flock; keep exactly one user-bot and one admin-bot instance per `bot.db` |

See [README.md](README.md) for more.
