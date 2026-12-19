# Security Policy

**English** | [简体中文](SECURITY.zh-CN.md)

## Never commit sensitive data

- `config.json` contains bot tokens, API keys and payment secrets — it is **ignored by `.gitignore`**, do not commit it.
- The `data/` directory (`bot.db`, logs, `adminweb.secret`, etc.) is not part of the repository either.
- Only commit `config.example.json` (all placeholders).

## Reporting a vulnerability

If you find a security issue (unauthorized access, injection, key leak, etc.), please do not open a public issue.
Use GitHub Security Advisories (private report) to contact the maintainer, or open an issue describing only
the impact without sensitive details.

## Deployment checklist

1. Set `config.json` permissions to `600`; never expose it publicly;
2. Keep the web console (`adminweb.py`) bound to `127.0.0.1`, reverse-proxy it over HTTPS via nginx;
3. Put only your own Telegram numeric IDs into `owner_ids` / `admin_bot.owner_ids`;
4. Rotate `bot_token`, `reload_token` and `api_key` regularly;
5. Never commit `data/bot.db` or `config.json` to any public repository.
