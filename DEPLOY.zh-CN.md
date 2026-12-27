# 部署说明（DEPLOY）

[English](DEPLOY.md) | **简体中文**

## 环境要求

- Linux（推荐 Ubuntu 22.04+ / Debian 12+），root 权限
- Python 3.10 及以上（3.11+ 更好）
- 可在服务器上访问 `api.telegram.org` 与你的 OpenAI 兼容 API
- 两个 Telegram Bot Token（用户端 / 管理端，可只用用户端）
- 一个 OpenAI 兼容接口（`api_base` + `api_key`）

## 一、最短路径

```bash
sudo git clone https://github.com/lszyk26/mahiroaibot.git /opt/wbbot2
cd /opt/wbbot2
sudo ./deploy.sh install
sudo nano /opt/wbbot2/config.json     # 填 bot_token / api_key / owner_ids / admin_bot.token
sudo systemctl enable --now wbbot2 wbbot2admin
sudo ./deploy.sh check
```

`deploy.sh install` 会：

1. 安装系统依赖（python3 / python3-venv / python3-pip / sqlite3 / git / curl）
2. clone 或更新代码到 `APP_DIR`（默认 `/opt/wbbot2`）
3. 创建 venv 并安装 `requirements.txt`
4. 复制 `config.example.json` → `config.json`（已存在则不覆盖，权限 600）
5. 写入 `/etc/systemd/system/wbbot2.service` 与 `wbbot2admin.service`
6. 如果 `config.json` 已经填好真实值，则自动启动并自检

## 二、手动安装（不用 deploy.sh）

```bash
sudo git clone https://github.com/lszyk26/mahiroaibot.git /opt/wbbot2
cd /opt/wbbot2
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp config.example.json config.json && chmod 600 config.json
sudo nano config.json

# 直接用 screen / tmux 启动也可以：
./venv/bin/python app.py            # 用户端
./venv/bin/python admin.py          # 管理端（会同时起管理台 Web）
```

### systemd（手动）

复制 `deploy/wbbot2.service`、`deploy/wbbot2admin.service` 到 `/etc/systemd/system/`，
按实际路径改 `WorkingDirectory` 与 `ExecStart`，然后：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now wbbot2 wbbot2admin
```

## 三、配置要点

- `bot_token`：用户端 Bot Token（@BotFather 创建）
- `bot_username`：用户端 Bot 用户名（不带 @）
- `api_base` + `api_key` + `channels.wb`：OpenAI 兼容上游（两者都填成你的地址 / Key）
- `owner_ids`：你的 Telegram 数字 ID 列表
- `admin_bot.token` + `admin_bot.owner_ids`：管理端 Bot
- `db` / `log`：建议用绝对路径 `/opt/wbbot2/data/...`（目录会自动创建）
- `http.host` / `http.port`：支付回调的监听地址（示例配置为 `127.0.0.1:8198`；管理台 Web 用 `admin_web.port`，默认 8199）
- `model_whitelist` / `default_model`：模型白名单与默认模型（要和上游实际模型名一致）
- `reload_token`：热重载接口令牌，请改成随机字符串

### 管理台 Web 反向代理

Telegram Mini App 要求 HTTPS。nginx 示例见 `deploy/nginx-adminweb.conf.example`：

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

并在 `config.json` 设置 `"admin_web": {"url": "https://admin.example.com/"}`。

### Mini App 小程序反向代理

任务中心 / 生图 / 用户中心挂在用户端内嵌 HTTP 服务（`http.port`，示例 8198）的 `/mahiro/` 路径下，同样要 HTTPS 反代：

```nginx
location ^~ /mahiro/ {
    proxy_pass http://127.0.0.1:8198;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

并把 `config.json` 的 `api_public` 填成这个域名下的 API 地址（如 `https://example.com/bot2/v1`）——
小程序链接用它的 scheme://host 拼出来。

### 支付回调（可选）

`epay.notify_url` / `okpay.callback_url` 指向的公网域名需要反代到 `http.port`（示例 8198）的
`/wbbot2pay/` 路径，例如 nginx：

```nginx
location ^~ /wbbot2pay/ {
    proxy_pass http://127.0.0.1:8198/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

## 四、升级

```bash
cd /opt/wbbot2
sudo ./deploy.sh update
```

脚本会 `git pull`（重置为 origin/main）、补装依赖并重启服务。
升级前建议备份 `config.json` 与 `data/bot.db`。

## 五、迁移 / 备份

需要备份的文件只有两个（组）：

- `/opt/wbbot2/config.json`（含全部密钥）
- `/opt/wbbot2/data/`（`bot.db` 数据库、日志、上传缓存等）

```bash
# 停服务 → 一致性快照 → 打包
sudo systemctl stop wbbot2 wbbot2admin
sqlite3 /opt/wbbot2/data/bot.db ".backup '/tmp/bot.db.bak'"
sudo tar -czf wbbot2-backup.tgz -C /opt config.json wbbot2/data
```

迁移到新机：装好环境 → 解压备份到 `APP_DIR` → `./deploy.sh install`。

## 六、排查

| 现象 | 排查 |
|---|---|
| 服务起不来 | `journalctl -u wbbot2 -n 200 --no-pager`；`data/bot.log` |
| 发消息没反应 | 看日志有没有 `upd id=` / `poll`；检查到 `api.telegram.org` 网络，必要时配 `tg_api_base` |
| 一直「正在处理…」 | `api_base` 上游超时 / 额度用完（402/503）；`curl` 直测上游 |
| 管理端不回 | 检查 `admin_bot.token`、`owner_ids`；`journalctl -u wbbot2admin` |
| 管理台白屏 | 必须 HTTPS 打开；nginx 是否反代 8199；`admin_web.url` 是否填对 |
| 支付不到账 | `notify_url` 公网 HTTPS；平台白名单；看 `orders` 表和 `journalctl` |
| 数据库锁 / 重复运行 | 两个进程都用 flock 锁了；确保同一 `bot.db` 只有一个用户端、一个管理端实例 |

更多见 [README.zh-CN.md](README.zh-CN.md)。
