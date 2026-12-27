<h1 align="center">
  <img src="assets/avatar-clean.png" width="140" alt="真寻 AI logo" /><br/>
  真寻 AI
</h1>

<hr/>

<p align="center">
  永久免费开源、人人可自部署的 Telegram AI 机器人<br/>
  个人免费用，也可商业运营 - 用户端 Bot + 管理端 Bot + Web 管理台 + 任务中心 / 生图 / 用户中心小程序
</p>

<p align="center">
  <a href="https://github.com/lszyk26/mahiroaibot/releases"><img alt="GitHub release" src="https://img.shields.io/github/v/release/lszyk26/mahiroaibot?style=flat-square&label=release"></a>
  <a href="LICENSE"><img alt="许可证" src="https://img.shields.io/badge/license-Anti--Resale%20Source%201.0-blue?style=flat-square"></a>
  <a href="https://github.com/lszyk26/mahiroaibot/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/lszyk26/mahiroaibot?style=flat-square&color=yellow"></a>
  <a href="https://www.python.org/"><img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue?style=flat-square&logo=python&logoColor=white"></a>
</p>

<p align="center">
  点这里开始部署 👉 <a href="DEPLOY.zh-CN.md">部署文档</a>
</p>

<p align="center">
  简体中文 | <a href="README.md">English</a>
</p>

> ⚠️ **反贩卖声明**
> 本项目源码**永久免费公开**，**禁止任何形式的源码倒卖**（包括改版 / 换皮 / 打包成付费教程或模板）。
> **官方仓库：<https://github.com/lszyk26/mahiroaibot>**
> 如果你**花钱**买到了这份源码，你被倒卖了：请立刻申请退款、向平台举报卖家，并只从官方仓库获取。
> 许可证：[Anti-Resale Source License 1.0](LICENSE)（可免费商用部署，禁止倒卖源码本身）。

一套可以直接上线运营的 Telegram AI 机器人的完整开源实现：**用户端 Bot + 管理端 Bot + Web 管理台 + 任务中心 / 生图 / 用户中心等 Telegram Mini App**。
对接任意 OpenAI 兼容接口（官方 API、New API、One API、自建网关均可），自带积分计费、兑换码、签到、邀请返佣、订单支付、模型路由、提示词管理、群发、审计等一整套「可直接商业运营」的底座。

## 开源主旨

- **永久免费公开**：全部源码永久免费开放，任何人都可以下载、修改、部署
- **个人免费用**：自建自用完全免费，没有授权费，没有功能阉割
- **允许商业运营**：可以直接部署对外收费运营，无需授权、无需分成
- **禁止倒卖源码**：禁止把源码本身（含改版 / 换皮）拿去卖钱
- **不重复造轮子**：开箱即用的生产级 Telegram AI 机器人底座，**clone、填配置、跑起来**

---

## 功能特性

**用户端（`app.py`）**

- 私聊 / 群聊对话，支持文字、图片、文件、长文本，SSE 流式输出、自动续写
- `/start` 全按钮面板：切换模型、调整思考深度、查看积分、充值、邀请、清空上下文、帮助
- 多模型路由（`channels` + `model_catalog`），按模型倍率 / token 用量 / 规则计费
- 积分体系：注册送分、每日签到、连续签到奖励、邀请返佣、兑换码、充值订单
- 工具调用：搜索 MCP、沙箱命令、逆向工具等（可在配置里开关）
- 频道门槛（可选）、群发、公告总结
- 上下文管理、会话模式（系统提示词预设）、思考深度控制
- 富文本消息：`sendRichMessage` 真表格 / 列表 / 代码块 / 复制按钮，失败自动回退 HTML 键盘
- VIP 会员：VIP / SVIP 套餐、连续包月（自动续费 + 违约处理）、5 小时 / 周 / 月额度窗口、优惠券

**管理端（`admin.py` + `adminweb.py`）**

- 独立管理 Bot，全按钮操作：用户管理、加扣积分、封禁、订单审核、兑换码、群发、服务监控
- 模型目录 / 渠道维护、价格同步、提示词在线编辑（热加载）
- Web 管理台（`webadmin/`）：Telegram WebApp Mini App，Telegram initData HMAC 鉴权，只放行管理员
- 数据看板、审计日志（`admin_audit`）、工单系统

**Mini App 小程序（`mahiro_*`）**

- 任务中心（`mahiro_tasks.py` + `mahiro_taskapp.html`）：管理员发布任务（积分奖励、名额、链接、审核方式、任务配图），用户提交文字 / 截图 / 视频凭证；自动审核（答案匹配）或人工审核，通过后自动发积分
- 真寻 AI 生图（`mahiro_image.py` + `mahiro_imageapp.html`）：文生图 / 图生图，按「清晰度 × 比例」扣积分，保留生成历史
- 用户中心（`mahiro_center.py` + `mahiro_centerapp.html`）：积分与用量、充值、VIP 套餐、邀请、工单
- 客户端接口（`mahiro_chat.py`）：`/mahiro/v1/chat/completions`（OpenAI 兼容）、`/mahiro/v1/channels`、`/mahiro/v1/me`
- 登录授权（`mahiro_auth.py`）：TG 机器人验证码登录 / Telegram initData → `X-Mahiro-Token`

**商业化底座**

- 支付：易支付 V1（支付宝 / 微信）、OKPay（USDT / TRX），带回调验签 + 主动查单 + 幂等入账
- 套餐/档位（`tiers.py`）、邀请层级返佣（`invite.py`）
- 全部数据落在本地 SQLite（`bot.db`，WAL 模式，首次启动自动建表），无需额外数据库

---

## 目录结构

| 路径 | 说明 |
|---|---|
| `app.py` | 用户端机器人主程序（长轮询、对话、计费、面板） |
| `admin.py` | 管理端机器人主程序（独立进程，共用 `bot.db`） |
| `adminweb.py` | 管理台 Web 后端（aiohttp，默认 127.0.0.1:8199） |
| `webadmin/` | 管理台前端（Telegram Mini App 静态页面） |
| `webapp/` | 上传页静态页面 |
| `mahiro_tasks.py` | 任务中心后端（发布 / 提交 / 审核 / 凭证上传） |
| `mahiro_taskapp.html` | 任务中心小程序前端 |
| `mahiro_image.py` | 生图小程序后端（文生图 / 图生图，按清晰度 × 比例计费） |
| `mahiro_imageapp.html` | 生图小程序前端 |
| `mahiro_center.py` / `mahiro_centerapp.html` | 用户中心小程序（积分 / 充值 / VIP / 邀请 / 工单） |
| `mahiro_chat.py` | 客户端用 OpenAI 兼容对话接口（`/mahiro/v1/chat/completions`） |
| `mahiro_auth.py` | Mini App 登录授权（验证码 / Telegram initData → token） |
| `mahiro_taskapp_vue.js` / `mahiro_taskapp_tg.js` | 小程序共用 Vue / Telegram 辅助脚本 |
| `mahiro_imageapp_logo.jpg` / `mahiro_centerapp_logo.png` | 小程序 logo |
| `llm.py` | OpenAI 兼容流式客户端（function calling / 拒答识别） |
| `apikey.py` | OpenAI 兼容接口服务（API Key 管理 + `/v1/chat/completions`） |
| `storage.py` | SQLite 存储层（用户 / 积分 / 历史 / 订单 / 兑换码…） |
| `tools.py` | 工具调用层（搜索 MCP、沙箱命令、逆向工具） |
| `channels.py` / `chanpool.py` / `modelcat.py` | 渠道、模型池与计费路由 |
| `pay.py` / `pay_ok.py` | 易支付 / OKPay 支付 |
| `invite.py` / `tiers.py` / `tickets.py` / `timebase.py` | 邀请 / 档位 / 工单 / 时间基准 |
| `prompthub.py` + `prompt_jb.txt` | 提示词管理（热加载）与默认系统提示词 |
| `branding.py` | 项目署名 / 反倒卖水印（**请勿删除**） |
| `config.example.json` | 配置模板（复制为 `config.json` 后填写） |
| `requirements.txt` | Python 依赖 |
| `deploy.sh` | 一键部署脚本（systemd） |
| `deploy/` | systemd unit 与 nginx 示例 |
| `sbx/` | 可选沙箱 Dockerfile 与工具脚本 |

---

## 快速开始

### 0. 准备

- Linux 服务器（Ubuntu 22.04+ / Debian 12+ 均可），Python 3.10+
- 两个 Telegram Bot Token（去 `@BotFather` 创建）：
  - 用户端 Bot：给用户聊天用
  - 管理端 Bot：给管理员操作用（也可以先不填，只跑用户端）
- 一个 OpenAI 兼容 API：`api_base`（如 `https://api.example.com/v1`）+ `api_key`
- 你的 Telegram 数字 ID（给 `owner_ids` 用；可以给 @userinfobot 发消息获取）

### 1. 拉代码 & 安装

```bash
sudo git clone https://github.com/lszyk26/mahiroaibot.git /opt/wbbot2
cd /opt/wbbot2
sudo ./deploy.sh install
```

`deploy.sh install` 会：装系统依赖（python3 / venv / sqlite3 / nginx 等）→ 建 venv → 装 `requirements.txt` →
复制 `config.example.json` 为 `config.json` → 写入 systemd 服务（`wbbot2.service`、`wbbot2admin.service`）。

### 2. 编辑配置

```bash
sudo nano /opt/wbbot2/config.json
```

至少填这几项：

```jsonc
{
  "bot_token": "123456:你的用户端 Bot Token",
  "bot_username": "your_bot",
  "api_base": "https://api.example.com/v1",
  "api_key": "sk-你的上游 API Key",
  "owner_ids": [你的Telegram数字ID],
  "admin_bot": {
    "token": "123456:你的管理端 Bot Token",
    "owner_ids": [你的Telegram数字ID]
  },
  "channels": {
    "wb": {
      "api_base": "https://api.example.com/v1",
      "api_key": "sk-你的上游 API Key",
      "models": ["gpt-4o-mini"]
    }
  },
  "default_model": "gpt-4o-mini",
  "model_whitelist": ["gpt-4o-mini"],
  "db": "/opt/wbbot2/data/bot.db",
  "log": "/opt/wbbot2/data/bot.log"
}
```

> `channels.wb` 是默认渠道，也要填成你的接口地址和 Key（顶层 `api_base`/`api_key` 主要用于默认模型调用）。
> 也可以不写 `channels`，程序会退回内置默认渠道（`wb`），但那样需要再配置才可用。

然后启动：

```bash
sudo systemctl enable --now wbbot2 wbbot2admin
sudo systemctl status wbbot2 wbbot2admin
```

首次启动会自动建库建表（`/opt/wbbot2/data/bot.db`）。
给用户端 Bot 发 `/start` 应该能看到面板；管理端 Bot 发 `/start` 能看到管理面板。

### 3. 管理台 Web（可选）

管理台由 `admin.py` 启动时内嵌启动，默认监听 `127.0.0.1:8199`。
要在 Telegram 里以 Mini App 打开，需要一个 HTTPS 域名反代，参考 `deploy/nginx-adminweb.conf.example`：

```nginx
# 把 admin.example.com 换成你自己的域名，证书路径按实际改
location / { proxy_pass http://127.0.0.1:8199; }
```

并在 `config.json` 里设置 `"admin_web": {"url": "https://admin.example.com/"}`。
然后在 Telegram 里给管理端 Bot 发 `/start`，点「打开管理台」即可。

---

## 配置说明（常用项）

| 键 | 说明 |
|---|---|
| `bot_token` / `bot_username` | 用户端 Bot Token 与用户名 |
| `api_base` / `api_key` | OpenAI 兼容接口地址与 Key |
| `owner_ids` | 管理员 Telegram 数字 ID 列表（用户端命令 / 管理端白名单） |
| `admin_bot.token` / `admin_bot.owner_ids` | 管理端 Bot Token 与管理员 ID |
| `admin_web.url` | Web 管理台公网 HTTPS 地址 |
| `api_public` | 对外地址（如 `https://example.com/bot2/v1`）：OpenAI 兼容 API 的基址，同时用它的域名拼任务中心 / 生图 / 用户中心小程序链接 |
| `channels` | 渠道定义：`api_base`、`api_key`、`models`、`billing` |
| `default_channel` | 默认渠道 key（默认 `wb`） |
| `model_whitelist` / `default_model` | 可用模型清单 / 默认模型 |
| `model_catalog` | 可选：模型目录（每条的 `routes` 指定渠道 + 上游模型名 + 权重） |
| `model_pricing` | 可选：按 token 计费的价格表（缺省用内置默认价） |
| `credits` | 积分体系：注册送分、每轮 / 工具 / 长上下文扣分、价格 |
| `vip` | VIP 会员：套餐 `plans`、额度窗口、自动续费宽限 / 违约、优惠券 |
| `image_gen` | 生图：`enabled`、上游 `api_base` / `api_key` / `model`、`cost`、`prices`（清晰度 × 比例定价）、`min_days`（新号门槛） |
| `checkin` / `invite` | 签到奖励 / 邀请返佣（可关） |
| `channel_gate` | 频道门槛（可选；`enabled: true` 才启用） |
| `db` / `log` | SQLite 数据库路径与日志路径 |
| `http.host` / `http.port` | 内嵌 HTTP 服务，用于支付回调（示例配置为 127.0.0.1:8198） |
| `admin_web.port` | 管理台 Web 监听端口（默认 127.0.0.1:8199） |
| `reload_token` | `/reload` 热重载接口的令牌（请改成随机串） |
| `epay` / `okpay` | 支付通道配置（可选，不填就不用） |
| `tools` / `search_mcp` / `search_token` | 工具调用与搜索 MCP（可选） |
| `tg_api_base` | Telegram Bot API 地址（默认官方；可改本地反代） |
| `cert_check_domains` | 可选：管理台「服务监控」里检查证书的域名列表 |

完整字段见 [`config.example.json`](config.example.json)。未填的字段多数会使用程序内置默认值。

---

## 部署与运维

### systemd

`deploy.sh install` 会生成两个服务：

- `wbbot2.service` → `/opt/wbbot2/venv/bin/python /opt/wbbot2/app.py`
- `wbbot2admin.service` → `/opt/wbbot2/venv/bin/python /opt/wbbot2/admin.py`

两者共用同一个 `bot.db`，用 `flock` 防止重复启动（同一数据库不要多开进程）。
也可以直接复制 `deploy/wbbot2.service`、`deploy/wbbot2admin.service` 到 `/etc/systemd/system/` 后修改路径。

### 常用命令

```bash
systemctl restart wbbot2            # 重启用户端
systemctl restart wbbot2admin       # 重启管理端
journalctl -u wbbot2 -f             # 看日志（或 tail -f /opt/wbbot2/data/bot.log）
./deploy.sh check                   # 自检
./deploy.sh update                  # 更新代码并重启
```

### 数据库

`bot.db` 是 SQLite（WAL）。主要表：`users`、`daily`、`chats`、`history`、`credit_log`、
`orders`、`redeem`、`checkin`、`invite_*`、`tickets`、`modes`、`admin_audit`、
`usage_log`、`billing_log`、`mahiro_tokens`、`mahiro_tasks`、`mahiro_task_subs`、
`mahiro_task_media`、`mahiro_image_gen`。

备份建议停写后用 `sqlite3 bot.db ".backup backup.db"` 做一致性快照（或连同 `-wal`、`-shm` 一起打包）。

---

## 常见问题

- **启动即退出 / 提示 token 无效**：看 `journalctl -u wbbot2` 或 `data/bot.log` 第一条报错；确认 `bot_token` 填对。
- **发消息没反应**：检查服务器到 `api.telegram.org` 的网络；受限环境可在 `config.json` 设 `tg_api_base` 指向本地反代。
- **回复 503 / 402 / 上游报错**：看上游 OpenAI 兼容接口的额度和状态，`curl` 直测 `/v1/models` 和一次最小对话。
- **一直「正在处理…」**：上游超时或额度问题；看 `data/bot.log` 的请求错误。
- **管理端 Bot 不回话**：确认 `admin_bot.token` 已填、`owner_ids` 包含你的数字 ID，重启 `wbbot2admin`。
- **管理台白屏 / 打不开**：确认 `adminweb` 在 127.0.0.1:8199 监听、`admin_web.url` 填的是 HTTPS 地址、nginx 反代正确；Mini App 只能 HTTPS 打开。
- **小程序（任务中心 / 生图 / 用户中心）打不开**：Mini App 只能 HTTPS 打开，把 `/mahiro/` 反代到用户端内嵌 HTTP 服务（`http.port`，示例 8198）。
- **积分不扣 / 不涨**：看 `config.credits` 和数据库里 `users.credits`、`credit_log`。
- **支付不到账**：确认 `notify_url` 是公网 HTTPS、支付平台白名单包含该域名，看 `orders` 表状态。
- **加模型**：在管理端「模型目录」加一条（渠道 + 上游模型名 + 权重），或直接改 `config.json` 的 `model_whitelist` / `channels`。

---

## 反倒卖与水印

为了防止被换皮倒卖，项目内置了来源标记，**请勿删除**（删除即违反 LICENSE）：

1. 每个源码文件头部的项目名 / 官方仓库 / 禁止倒卖声明；
2. `branding.py` 中的 `PROJECT_NAME`、`REPO_URL`、`FINGERPRINT`、`ANTI_RESALE_NOTICE`；
3. 用户消息中**不显示**任何可见署名；仅在 `/start`、`/help` 末尾附加不可见的零宽水印；
4. `branding.WATERMARK_ZW`：零宽隐形水印（U+200B / U+2060 编码来源信息）；
5. 启动日志中的 `project: ... | Anti-Resale Source License 1.0` 横幅。

详见 [NOTICE.zh-CN.md](NOTICE.zh-CN.md)。

---

## 声明

- 本项目仅供学习、研究与合法合规的用途；请遵守你所在地区的法律法规以及 Telegram、
  上游 API 服务商的使用条款。
- 本项目不包含任何上游中转网关（如 wb2api 等）代码，`api_base` 由部署者自行提供。
- `config.json`、`data/` 中的密钥与数据由部署者自行保管，请勿提交到公开仓库。
- 许可证：[LICENSE](LICENSE)（Anti-Resale Source License 1.0）。商业运营服务无需授权；
  **禁止倒卖源码本身**。
