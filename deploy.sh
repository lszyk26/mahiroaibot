#!/usr/bin/env bash
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# ============================================================
# 一键部署脚本
#   ./deploy.sh install   全新安装（装系统依赖、建 venv、写 systemd、启动）
#   ./deploy.sh update    更新（git pull、补依赖、重启服务）
#   ./deploy.sh check     自检
#
# 环境变量：
#   APP_DIR=/opt/wbbot2   部署目录
#   REPO=https://github.com/lszyk26/mahiroaibot.git
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/wbbot2}"
VENV="${VENV:-$APP_DIR/venv}"
REPO="${REPO:-https://github.com/lszyk26/mahiroaibot.git}"
CHAT_UNIT="wbbot2"
ADMIN_UNIT="wbbot2admin"

c()    { printf '\033[1;36m%s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m✗ %s\033[0m\n' "$*"; exit 1; }

need_root() { [ "$(id -u)" = "0" ] || die "请用 root 跑：sudo $0 $MODE"; }

install_deps() {
  c "① 安装系统依赖"
  export DEBIAN_FRONTEND=noninteractive
  if command -v apt-get >/dev/null; then
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv python3-pip sqlite3 git curl ca-certificates >/dev/null
  elif command -v dnf >/dev/null; then
    dnf install -y python3 python3-pip sqlite git curl ca-certificates >/dev/null
  elif command -v yum >/dev/null; then
    yum install -y python3 python3-pip sqlite git curl ca-certificates >/dev/null
  else
    warn "未识别的包管理器，请自行确认 python3 / venv / sqlite3 已装"
  fi
  ok "系统依赖就绪"
}

fetch_code() {
  c "② 拉取代码"
  if [ -d "$APP_DIR/.git" ]; then
    git -C "$APP_DIR" fetch --all -q && git -C "$APP_DIR" reset --hard -q "origin/main"
    ok "已更新到 $(git -C "$APP_DIR" rev-parse --short HEAD)"
  else
    mkdir -p "$(dirname "$APP_DIR")"
    git clone -q "$REPO" "$APP_DIR"
    ok "已克隆到 $APP_DIR"
  fi
  mkdir -p "$APP_DIR/data"
}

make_venv() {
  c "③ 准备 Python 环境"
  [ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r "$APP_DIR/requirements.txt"
  ok "$("$VENV/bin/python" -V) 依赖已装"
}

ensure_config() {
  c "④ 配置文件"
  if [ -f "$APP_DIR/config.json" ]; then
    ok "config.json 已存在，保留不动"
  else
    [ -f "$APP_DIR/config.example.json" ] || die "缺 config.example.json"
    cp "$APP_DIR/config.example.json" "$APP_DIR/config.json"
    chmod 600 "$APP_DIR/config.json"
    warn "已生成 config.json：请填 bot_token、api_base、api_key、owner_ids、admin_bot.token"
  fi
}

config_ready() {
  "$VENV/bin/python" - "$APP_DIR/config.json" <<'PY'
import json, sys
try:
    c = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(1)
tok = str(c.get("bot_token") or "")
api = str(c.get("api_key") or "")
sys.exit(0 if tok and api and "<" not in tok and "<" not in api else 1)
PY
}

install_units() {
  c "⑤ 安装 systemd 服务"
  cat > "/etc/systemd/system/${CHAT_UNIT}.service" <<EOF
[Unit]
Description=Zhenxun AI Bot (user bot · mahiroaibot)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0
StartLimitBurst=0

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=/usr/bin/flock -n /run/${CHAT_UNIT}.lock ${VENV}/bin/python ${APP_DIR}/app.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
  cat > "/etc/systemd/system/${ADMIN_UNIT}.service" <<EOF
[Unit]
Description=Zhenxun AI Admin Bot (admin bot · mahiroaibot)
After=network-online.target ${CHAT_UNIT}.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=/usr/bin/flock -n /run/${ADMIN_UNIT}.lock ${VENV}/bin/python ${APP_DIR}/admin.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  ok "两个 systemd unit 已写入"
}

start_services() {
  c "⑥ 启动服务"
  systemctl enable --now "$CHAT_UNIT" >/dev/null 2>&1 || true
  systemctl restart "$CHAT_UNIT"
  if [ -n "$(python3 -c "import json;print((json.load(open('$APP_DIR/config.json')).get('admin_bot') or {}).get('token',''))" 2>/dev/null)" ]; then
    systemctl enable --now "$ADMIN_UNIT" >/dev/null 2>&1 || true
    systemctl restart "$ADMIN_UNIT"
  else
    warn "admin_bot.token 为空，管理端暂不启动（填好后 systemctl enable --now $ADMIN_UNIT）"
  fi
  sleep 3
  ok "服务已启动"
}

selftest() {
  c "⑦ 自检"
  local fail=0
  systemctl is-active --quiet "$CHAT_UNIT" && ok "用户端 运行中" || { warn "用户端 未运行"; fail=1; }
  systemctl is-active --quiet "$ADMIN_UNIT" 2>/dev/null && ok "管理端 运行中" || warn "管理端 未运行（可选）"
  if [ -f "$APP_DIR/data/bot.db" ]; then
    local n
    n=$("$VENV/bin/python" -c "import sqlite3;print(sqlite3.connect('$APP_DIR/data/bot.db').execute(\"select count(*) from sqlite_master where type='table'\").fetchone()[0])" 2>/dev/null || echo 0)
    [ "$n" -ge 1 ] && ok "数据库表 $n 张" || { warn "数据库表 $n 张"; fail=1; }
  else
    warn "还没生成 data/bot.db（服务没起来过？）"; fail=1
  fi
  if [ -f "$APP_DIR/config.json" ]; then
    "$VENV/bin/python" - "$APP_DIR/config.json" <<'PY'
import json, sys, urllib.request
c = json.load(open(sys.argv[1], encoding="utf-8"))
for name, tok in (("用户端", c.get("bot_token")),
                  ("管理端", (c.get("admin_bot") or {}).get("token"))):
    if not tok or "<" in str(tok):
        print("  - %s token 未配置" % name)
        continue
    try:
        r = json.load(urllib.request.urlopen("https://api.telegram.org/bot%s/getMe" % tok, timeout=15))
        print("  ✓ %s @%s" % (name, r["result"]["username"]))
    except Exception as e:
        print("  ✗ %s getMe 失败：%s" % (name, str(e)[:80]))
PY
  fi
  [ "$fail" = "0" ] && ok "自检完成" || warn "自检有问题，逐条看上面"
}

MODE="${1:-install}"
case "$MODE" in
  install)
    need_root; install_deps; fetch_code; make_venv; ensure_config; install_units
    if config_ready; then
      start_services; selftest
    else
      warn "config.json 还有占位符（<...>）未填。填好后运行："
      warn "  sudo systemctl enable --now $CHAT_UNIT $ADMIN_UNIT"
      warn "  sudo ./deploy.sh check"
    fi
    ;;
  update)
    need_root; fetch_code; make_venv; systemctl restart "$CHAT_UNIT" || true
    systemctl is-enabled --quiet "$ADMIN_UNIT" 2>/dev/null && systemctl restart "$ADMIN_UNIT" || true
    sleep 3; selftest
    ;;
  check) selftest ;;
  *) die "用法：$0 {install|update|check}" ;;
esac
