# Security Policy

[English](SECURITY.md) | **简体中文**

## 不要提交敏感信息

- `config.json` 里有 Bot Token、API Key、支付密钥等敏感信息，**已被 `.gitignore` 忽略**，请勿提交。
- `data/` 目录（`bot.db`、日志、`adminweb.secret` 等）同样不进入仓库。
- 请只提交 `config.example.json`（全部为占位符）。

## 报告漏洞

如果你发现安全问题（例如未授权访问、注入、密钥泄露等），请不要直接公开 issue，
可通过 GitHub 的 Security Advisory（私有报告）联系维护者，或在仓库 issue 里只描述影响、
不贴敏感细节。

## 部署方自查清单

1. `config.json` 权限设为 `600`，不要暴露到公网；
2. 管理台（`adminweb.py`）只监听 `127.0.0.1`，由 nginx 走 HTTPS 反代，并开启 HTTPS；
3. 只把 `owner_ids` / `admin_bot.owner_ids` 填成你自己的 Telegram 数字 ID；
4. 定期轮换 `bot_token`、`reload_token`、`api_key`；
5. 不要把 `data/bot.db` 或 `config.json` 提交到任何公开仓库。
