# 真寻AI 幸运大转盘

独立小网页抽奖转盘：输入机器人账号 ID → 确认账号 → 转盘抽奖 → 奖品自动发放到机器人账号。

- `server.py`：抽奖后端，纯 Python 标准库（无第三方依赖），默认只监听 `127.0.0.1:8197`。
- `www/index.html`：转盘页面，单文件、无外部资源（手机端适配）。

## 部署

1. 把整个 `lottery/` 目录放到 bot 目录下（与 `data/bot.db`、`config.json` 同级）：

```
/opt/wbbot2/
├── data/bot.db
├── config.json
└── lottery/
    ├── server.py
    └── www/index.html
```

2. systemd（`/etc/systemd/system/wb-lottery.service`）：

```ini
[Unit]
Description=Zhenxun AI lucky wheel backend (lottery)
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/wbbot2
ExecStart=/opt/wbbot2/venv/bin/python /opt/wbbot2/lottery/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

3. nginx（挂到已有站点下，示例挂在 `wb2.0lt.top`）：

```nginx
location = /lottery { return 301 /lottery/; }
location ^~ /lottery/api/ {
    proxy_pass http://127.0.0.1:8197/api/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_read_timeout 30s;
}
location ^~ /lottery/ {
    alias /opt/wbbot2/lottery/www/;
    index index.html;
    add_header Cache-Control "no-cache";
}
```

4. `systemctl enable --now wb-lottery`，然后访问 `/lottery/`。

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LOTTERY_DB` | `../data/bot.db` | bot 的 SQLite 数据库 |
| `LOTTERY_CONFIG` | `../config.json` | 读 `bot_token` / `tg_api_base`（中奖私聊通知用，可留空不发） |
| `LOTTERY_HOST` | `127.0.0.1` | 监听地址 |
| `LOTTERY_PORT` | `8197` | 监听端口 |
| `LOTTERY_DEV_UIDS` | `9263077176` | 开发者账号（逗号分隔）：无限抽奖、不占库存、不发奖、不进中奖记录 |

## 奖池

首次启动按 `server.py` 里的 `PRIZE_DEFS` 灌入 `lottery_prizes` 表：

| 奖品 | 数量 |
| --- | --- |
| 真寻AI机器人 100 积分 | 15 |
| 真寻AI机器人 500 积分 | 5 |
| 真寻AI机器人 1000 积分 | 3 |
| 真寻AI机器人 10000 积分 | 2 |
| 真寻AI机器人 VIP 一个月 | 2 |
| 真寻AI机器人 SVIP 一个月 | 1 |
| 谢谢参与 | 不限量 |

剩余数量在 `lottery_prizes.left`，直接改表即可调整库存。

「谢谢参与」在 `lottery_prizes` 里是 `kind='none'` 的一行（total/left 为 0），
抽奖时它的权重 = 当前剩余奖品总数 → 中奖 / 落空约 1:1，奖品抽完后必为谢谢参与。
想改中奖率就改 `server.py` 里 `secrets.randbelow(total_left * 2) >= total_left` 那一行。

## 接口

- `GET  /api/info` — 奖品库存 + 最近中奖
- `POST /api/lookup` `{q}` — `q` 可以是数字 ID 或 `@用户名`
- `POST /api/draw` `{uid}` — 抽奖（每个 uid 只能抽一次）

## 规则（写在后端里）

- 每个 uid 只能抽一次：`lottery_draws.uid UNIQUE`，`BEGIN IMMEDIATE` 串行，抽过再调只会返回原结果。
- 按「剩余库存」加权随机（库存多的奖品概率高），抽完即止。
- 发奖口径与 `storage.py` 一致：
  - 积分 → `users.credits`（先抵欠款，写 `credit_log`，`reason=lottery`）
  - VIP / SVIP → `vip_subs` 开通 30 天（`order_no = LOTTERY<draw_id>`）
- 抽完会尝试用 bot 私聊通知中奖人（`bot_token` 为空则跳过）。
- 开发者账号（`DEV_UIDS`）：每次抽奖按原始库存权重随机（谢谢参与占一半），
  不扣库存、不写 `lottery_draws`、不发奖、不通知；看板不显示「已抽过」，
  弹窗点「再抽一次」回到转盘，可无限抽。
