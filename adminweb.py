# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""管理端 Mini App 后端（Telegram WebApp）。

- 单独监听 127.0.0.1:8199（admin_web.port），由 nginx 反代到你的 HTTPS 域名
- 页面公开，但 /api/* 一律要求签名 Cookie
- 身份来自 Telegram initData（HMAC-SHA256，key=WebAppData），只放行 owner_ids
- 所有查询走现有 Store / AdminBot 的 SQL，不另建一套业务库
"""
import asyncio
import difflib
import hashlib
import hmac
import html
import io
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import time
from urllib.parse import parse_qsl, quote

import aiohttp
from aiohttp import web

import timebase as tb

log = logging.getLogger("adminweb")

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE, "webadmin", "static")
SECRET_PATH = os.path.join(BASE, "data", "adminweb.secret")
AVATAR_DIR = os.path.join(BASE, "data", "avatars")
AVATAR_TTL = 7 * 86400           # 头像缓存 7 天
AVATAR_NEG_TTL = 900            # 无头像/失败 15 分钟内不重复请求 TG
_ava_sem = asyncio.Semaphore(3)  # 全局最多 3 个并发，别把 bot API 打限流
AVATAR_MAX_TOTAL = 24 * 1024 * 1024
AVATAR_MAX_FILES = 300

COOKIE = "aw_s"
SESSION_TTL = 12 * 3600          # 网页会话 12 小时
INIT_MAX_AGE = 7 * 86400         # initData 最多认 7 天
PER_PAGE = 20
AUTH_PER_MIN = 20
PROMPT_ALIAS = "jb"              # 提示词白名单：主破甲
MAX_CREDIT = 1_000_000           # 单次加减积分上限
CAST_SCOPES = {"all": "全部用户", "active": "近 30 天活跃", "paid": "付过费的用户"}
CAST_KINDS = {"text": "文本", "photo": "图片", "doc": "文件"}
MAX_CAST_MEDIA = 8 * 1024 * 1024   # 网页上传群发素材上限 8MB


class _CastMediaTooLarge(Exception):
    pass

ORDER_CN = {"paid": "已支付", "pending": "待支付", "expired": "已关闭"}
STATE_CN = {"active": "运行中", "reloading": "重载中", "inactive": "已停止",
            "failed": "异常", "activating": "启动中", "deactivating": "停止中",
            "unknown": "未知"}

_auth_hits = {}
_cert_cache = {}                 # (path, mtime) -> (not_after, days_left)


# --------------------------------------------------------------------- 基础
def _load_secret():
    """Cookie 签名密钥：首次自动生成，600，落 data/。"""
    try:
        with open(SECRET_PATH, encoding="utf-8") as f:
            s = f.read().strip()
        if len(s) >= 32:
            return s.encode("utf-8")
    except FileNotFoundError:
        pass
    s = secrets.token_hex(32)
    tmp = SECRET_PATH + "." + str(os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, s.encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, SECRET_PATH)
    return s.encode("utf-8")


def _sign(uid, exp):
    msg = ("%d.%d" % (uid, exp)).encode("utf-8")
    return hmac.new(_load_secret(), msg, hashlib.sha256).hexdigest()[:40]


def make_cookie(uid):
    exp = int(time.time()) + SESSION_TTL
    return "%d.%d.%s" % (uid, exp, _sign(uid, exp))


def read_cookie(raw):
    try:
        a, b, c = (raw or "").split(".")
        uid, exp = int(a), int(b)
    except Exception:
        return None
    if exp < time.time():
        return None
    if not hmac.compare_digest(_sign(uid, exp), c):
        return None
    return uid


def verify_init_data(raw, token):
    """校验 Telegram WebApp initData，返回 user dict 或 None。"""
    if not raw or not token:
        return None
    pairs = dict(parse_qsl(raw, keep_blank_values=True))
    got = pairs.pop("hash", "")
    if not got:
        return None
    check = "\n".join("%s=%s" % (k, pairs[k]) for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, got):
        return None
    try:
        auth_date = int(pairs.get("auth_date") or 0)
    except Exception:
        return None
    if abs(time.time() - auth_date) > INIT_MAX_AGE:
        return None
    try:
        user = json.loads(pairs.get("user") or "{}")
    except Exception:
        return None
    return user if isinstance(user, dict) and user.get("id") else None


def _is_https(request):
    return (request.headers.get("X-Forwarded-Proto", "").lower() == "https"
            or request.secure)


def _ok(data=None):
    return web.json_response({"ok": True, "data": data})


def _fail(error, status=400, code=""):
    return web.json_response({"ok": False, "error": error, "code": code}, status=status)


def _day0(ts=None):
    """北京当日 00:00 的 epoch（与签到 / 日额度 / 邀请日上限同口径）。"""
    return tb.cn_day_start(ts)


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


async def _body(request):
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return None


def _client_ip(request):
    return request.headers.get("X-Real-IP") or request.remote or "?"


def _ensure_audit(bot):
    """管理操作审计表：只加表，不动现有业务表。"""
    try:
        bot.q("""CREATE TABLE IF NOT EXISTS admin_audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            admin_id INTEGER,
            action TEXT NOT NULL,
            target TEXT,
            detail TEXT,
            ip TEXT
        )""")
        bot.q("CREATE INDEX IF NOT EXISTS idx_admin_audit_ts ON admin_audit(ts)")
        bot.q("CREATE INDEX IF NOT EXISTS idx_admin_audit_target ON admin_audit(target, id)")
    except Exception as e:
        log.warning("admin_audit 建表失败：%s", str(e)[:160])


def _audit(bot, admin_id, action, target, detail, ip=""):
    try:
        bot.q("INSERT INTO admin_audit(ts,admin_id,action,target,detail,ip) VALUES(?,?,?,?,?,?)",
              int(time.time()), int(admin_id), action, target, str(detail)[:600], ip)
    except Exception as e:
        log.warning("admin_audit 写入失败：%s", str(e)[:160])


def _audit_rows(bot, target, limit=6):
    try:
        return _rows(bot.q(
            "SELECT id,ts,admin_id,action,target,detail FROM admin_audit "
            "WHERE target=? ORDER BY id DESC LIMIT ?", target, int(limit)))
    except Exception:
        return []


# --------------------------------------------------------------------- 中间件
@web.middleware
async def auth_mw(request, handler):
    path = request.path
    if path.startswith("/api/") and path not in ("/api/health", "/api/auth"):
        uid = read_cookie(request.cookies.get(COOKIE, ""))
        bot = request.app["bot"]
        if uid is None:
            return _fail("未登录，请从 Telegram 重新打开", 401, "auth")
        if uid not in bot.owners:
            return _fail("没有管理权限", 403, "forbidden")
        request["uid"] = uid
        # 写操作防 CSRF：必须带 X-AW 头，且 Origin 与 Host 一致
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.headers.get("X-AW") != "1":
                return _fail("缺少请求头", 403, "csrf")
            origin = request.headers.get("Origin", "")
            if origin and origin.split("//")[-1].split("/")[0] != request.host:
                return _fail("来源不合法", 403, "origin")
    return await handler(request)


async def _headers(request, response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-eval'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "connect-src 'self'; frame-ancestors https://*.telegram.org; "
        "base-uri 'none'; form-action 'none'")


# --------------------------------------------------------------------- 静态
async def h_index(request):
    resp = web.FileResponse(os.path.join(STATIC_DIR, "index.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def h_static(request):
    name = request.match_info.get("name", "")
    if name != os.path.basename(name) or not name.endswith((".js", ".css", ".svg", ".png", ".woff2")):
        raise web.HTTPNotFound()
    path = os.path.join(STATIC_DIR, name)
    if not os.path.isfile(path):
        raise web.HTTPNotFound()
    resp = web.FileResponse(path)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# --------------------------------------------------------------------- 登录
async def h_auth(request):
    ip = request.headers.get("X-Real-IP") or request.remote or "?"
    now = time.time()
    hits = [t for t in _auth_hits.get(ip, []) if now - t < 60]
    if len(hits) >= AUTH_PER_MIN:
        return _fail("尝试过于频繁，请稍后再试", 429, "rate")
    hits.append(now)
    _auth_hits[ip] = hits
    if len(_auth_hits) > 4096:          # 防海量随机 IP 把内存撑大
        for _k in [k for k, v in list(_auth_hits.items())
                   if not v or now - v[-1] > 60]:
            _auth_hits.pop(_k, None)

    try:
        body = await request.json()
    except Exception:
        return _fail("请求格式错误", 400, "json")
    raw = str(body.get("initData") or "")
    bot = request.app["bot"]
    user = verify_init_data(raw, bot.token)
    if not user:
        return _fail("登录校验失败，请从 Telegram 重新打开", 401, "initdata")
    uid = int(user.get("id") or 0)
    if uid not in bot.owners:
        log.warning("adminweb 拒绝非管理员 uid=%s ip=%s", uid, ip)
        return _fail("没有管理权限", 403, "forbidden")

    resp = _ok({"uid": uid,
                "first_name": str(user.get("first_name") or ""),
                "username": str(user.get("username") or "")})
    resp.set_cookie(COOKIE, make_cookie(uid), max_age=SESSION_TTL,
                    httponly=True, samesite="Lax", secure=_is_https(request), path="/")
    log.info("adminweb 登录 uid=%s ip=%s", uid, ip)
    return resp


async def h_logout(request):
    resp = _ok({"bye": True})
    resp.del_cookie(COOKIE, path="/")
    return resp


async def h_me(request):
    uid = request["uid"]
    u = request.app["bot"].store.get_user(uid) or {}
    return _ok({"uid": uid,
                "first_name": u.get("first_name") or "",
                "username": u.get("username") or "",
                "is_owner": True})


# --------------------------------------------------------------------- 概览
async def h_overview(request):
    bot = request.app["bot"]
    one = bot.one
    day0 = _day0()
    y0 = day0 - 86400

    users = one("SELECT COUNT(*) FROM users")
    banned = one("SELECT COUNT(*) FROM users WHERE banned=1")
    balance = one("SELECT COALESCE(SUM(credits),0) FROM users")
    new_today = one("SELECT COUNT(*) FROM users WHERE created_at>=?", day0)
    new_yday = one("SELECT COUNT(*) FROM users WHERE created_at>=? AND created_at<?", y0, day0)
    act_today = one("SELECT COUNT(DISTINCT user_id) FROM credit_log WHERE ts>=?", day0)
    act_yday = one("SELECT COUNT(DISTINCT user_id) FROM credit_log WHERE ts>=? AND ts<?", y0, day0)
    calls = one("SELECT COUNT(*) FROM usage_log WHERE ts>=?", day0)
    o_today = one("SELECT COUNT(*) FROM orders WHERE created_at>=?", day0)
    o_paid = one("SELECT COUNT(*) FROM orders WHERE paid_at>=?", day0)
    income = one("SELECT COALESCE(SUM(money),0) FROM orders WHERE paid_at>=?", day0)
    income_y = one("SELECT COALESCE(SUM(money),0) FROM orders WHERE paid_at>=? AND paid_at<?", y0, day0)
    pending = one("SELECT COUNT(*) FROM orders WHERE status='pending'")

    week = []
    for i in range(6, -1, -1):
        s = day0 - i * 86400
        e = s + 86400
        week.append({
            "day": tb.fmt(s, "%m-%d"),
            "calls": one("SELECT COUNT(*) FROM usage_log WHERE ts>=? AND ts<?", s, e),
            "new": one("SELECT COUNT(*) FROM users WHERE created_at>=? AND created_at<?", s, e),
            "income": round(one("SELECT COALESCE(SUM(money),0) FROM orders WHERE paid_at>=? AND paid_at<?", s, e), 2),
        })

    top = _rows(bot.q(
        "SELECT user_id, SUM(-delta) n FROM credit_log WHERE delta<0 AND ts>=? "
        "GROUP BY user_id ORDER BY n DESC LIMIT 5", day0))
    models = _rows(bot.q(
        "SELECT model, COUNT(*) n FROM usage_log WHERE ts>=? "
        "GROUP BY model ORDER BY n DESC LIMIT 5", day0))

    # 近 30 日：3 条分组查询，避免循环 90 次
    start30 = day0 - 29 * 86400
    end30 = day0 + 86400

    def _by_day(sql):
        mp = {}
        for r in bot.q(sql, start30, start30, end30):
            mp[int(r["d"] or 0)] = r["v"]
        return mp

    calls30 = _by_day(
        "SELECT CAST((ts-?)/86400 AS INTEGER) d, COUNT(*) v FROM usage_log "
        "WHERE ts>=? AND ts<? GROUP BY d")
    new30 = _by_day(
        "SELECT CAST((created_at-?)/86400 AS INTEGER) d, COUNT(*) v FROM users "
        "WHERE created_at>=? AND created_at<? GROUP BY d")
    income30 = _by_day(
        "SELECT CAST((paid_at-?)/86400 AS INTEGER) d, COALESCE(SUM(money),0) v FROM orders "
        "WHERE status='paid' AND paid_at>=? AND paid_at<? GROUP BY d")
    month = []
    for i in range(29, -1, -1):
        s = day0 - i * 86400
        key = 29 - i
        month.append({
            "day": tb.fmt(s, "%m-%d"),
            "calls": int(calls30.get(key, 0) or 0),
            "new": int(new30.get(key, 0) or 0),
            "income": round(float(income30.get(key, 0) or 0), 2),
        })
    paid_users30 = one(
        "SELECT COUNT(DISTINCT uid) FROM orders WHERE status='paid' AND paid_at>=?", start30)

    return _ok({
        "users": {"total": users, "banned": banned, "balance": balance,
                  "new_today": new_today, "new_yday": new_yday,
                  "active_today": act_today, "active_yday": act_yday},
        "today": {"calls": calls, "orders": o_today, "paid": o_paid,
                  "rate": round(o_paid * 100.0 / o_today, 1) if o_today else 0,
                  "income": round(income, 2), "income_y": round(income_y, 2),
                  "avg": round(income / o_paid, 2) if o_paid else 0,
                  "pending": pending},
        "week": week, "month": month,
        "month_total": {
            "income": round(sum(float(x["income"] or 0) for x in month), 2),
            "calls": sum(int(x["calls"] or 0) for x in month),
            "new": sum(int(x["new"] or 0) for x in month),
            "paid_users": int(paid_users30 or 0),
            "conv": round(int(paid_users30 or 0) * 100.0 / users, 1) if users else 0,
        },
        "top": top, "models": models,
        "server_time": int(time.time()),
    })


# --------------------------------------------------------------------- 用户
async def h_users(request):
    bot = request.app["bot"]
    kw = (request.query.get("q") or "").strip()[:64]
    page = max(0, int(request.query.get("page") or 0))
    flt = (request.query.get("filter") or "all").strip()
    conds, args = [], []
    if kw:
        if kw.isdigit():
            conds.append("user_id=?")
            args.append(int(kw))
            page = 0
        elif kw.startswith("@"):
            conds.append("username LIKE ?")
            args.append("%" + kw[1:] + "%")
        else:
            conds.append("(first_name LIKE ? OR username LIKE ?)")
            args += ["%" + kw + "%"] * 2
    if flt == "banned":
        conds.append("banned=1")
    elif flt == "debt":
        conds.append("COALESCE(debt,0)>0")
    elif flt == "zero":
        conds.append("COALESCE(credits,0)<=0")
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    total = bot.one("SELECT COUNT(*) FROM users" + where, *args)
    rows = _rows(bot.q(
        "SELECT user_id, username, first_name, credits, debt, banned, created_at, last_seen "
        "FROM users" + where + " ORDER BY last_seen DESC LIMIT ? OFFSET ?",
        *args, PER_PAGE, page * PER_PAGE))
    return _ok({"total": total, "page": page, "per": PER_PAGE, "rows": rows,
                "q": kw, "filter": flt})


async def h_user(request):
    bot = request.app["bot"]
    try:
        uid = int(request.match_info["uid"])
    except Exception:
        return _fail("用户 ID 不合法", 400, "uid")
    u = bot.store.get_user(uid)
    if not u:
        return _fail("用户不存在", 404, "notfound")
    st = bot.store.invite_stat_of(uid) or {}
    paid = bot.one("SELECT COALESCE(SUM(money),0) FROM orders WHERE uid=? AND status='paid'", uid)
    day0 = _day0()
    today_calls = bot.one("SELECT COUNT(*) FROM usage_log WHERE user_id=? AND ts>=?", uid, day0)
    logs = _rows(bot.q(
        "SELECT delta, reason, balance, ts FROM credit_log WHERE user_id=? "
        "ORDER BY id DESC LIMIT 12", uid))
    orders = _rows(bot.q(
        "SELECT out_trade_no, credits, money, status, pay_type, created_at, paid_at "
        "FROM orders WHERE uid=? ORDER BY created_at DESC LIMIT 6", uid))
    return _ok({
        "user": u, "invite": st, "paid": round(paid, 2),
        "daily_used": bot.store.daily_used(uid), "today_calls": today_calls,
        "logs": logs, "orders": orders,
        "admin_logs": _audit_rows(bot, "user:%d" % uid, 8),
    })


# --------------------------------------------------------------------- 用户写操作
async def h_user_credit(request):
    bot = request.app["bot"]
    try:
        uid = int(request.match_info["uid"])
    except Exception:
        return _fail("用户 ID 不合法", 400, "uid")
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    try:
        delta = int(body.get("delta") or 0)
    except Exception:
        return _fail("积分数量不合法", 400, "delta")
    if delta == 0:
        return _fail("积分数量不能为 0", 400, "delta")
    if abs(delta) > MAX_CREDIT:
        return _fail("单次最多调整 %d 积分" % MAX_CREDIT, 400, "delta")
    reason = str(body.get("reason") or "").strip()[:120]
    u = bot.store.get_user(uid)
    if not u:
        return _fail("用户不存在", 404, "notfound")
    cur = int(u.get("credits") or 0)
    if delta < 0 and cur + delta < 0:
        return _fail("余额不足：当前 %d 积分，最多扣 %d" % (cur, cur), 400, "balance")
    try:
        avail = bot.store.add_credits(uid, delta, reason="web:" + (reason or "手动调整"),
                                      actor=int(request["uid"]))
    except Exception as e:
        log.exception("adminweb 改积分失败 uid=%s：%s", uid, str(e)[:200])
        return _fail("写入失败，请稍后重试", 500, "db")
    fresh = bot.store.get_user(uid) or u
    _audit(bot, request["uid"], "credit", "user:%d" % uid,
           "%+d 积分｜%s｜余额 %d" % (delta, reason or "手动调整", int(fresh.get("credits") or 0)),
           _client_ip(request))
    log.info("adminweb credit admin=%s uid=%s delta=%+d", request["uid"], uid, delta)
    return _ok({"user": fresh, "available": avail, "delta": delta})


async def h_user_ban(request):
    bot = request.app["bot"]
    try:
        uid = int(request.match_info["uid"])
    except Exception:
        return _fail("用户 ID 不合法", 400, "uid")
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    banned = bool(body.get("banned"))
    reason = str(body.get("reason") or "").strip()[:120]
    u = bot.store.get_user(uid)
    if not u:
        return _fail("用户不存在", 404, "notfound")
    if banned and uid in bot.owners:
        return _fail("不能封禁管理员账号", 400, "owner")
    bot.store.set_banned(uid, banned)
    fresh = bot.store.get_user(uid) or u
    _audit(bot, request["uid"], "ban" if banned else "unban", "user:%d" % uid,
           reason or ("封禁" if banned else "解封"), _client_ip(request))
    log.info("adminweb %s admin=%s uid=%s", "ban" if banned else "unban", request["uid"], uid)
    return _ok({"user": fresh})


# --------------------------------------------------------------------- 订单写操作
async def h_order_fix(request):
    bot = request.app["bot"]
    no = request.match_info["no"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    o = bot.store.get_order(no)
    if not o:
        return _fail("订单不存在", 404, "notfound")
    if o.get("status") == "paid":
        return _fail("订单已经支付，不需要补单", 409, "paid")
    res = bot.store.mark_paid(no, "MANUAL")
    if not res:
        return _fail("补单失败：订单状态已变化", 409, "state")
    try:
        await bot.invite.on_pay(res)
    except Exception as e:
        log.warning("补单返佣失败 %s：%s", no, str(e)[:160])
    fresh = bot.store.get_order(no) or o
    user = bot.store.get_user(int(res["uid"]))
    _audit(bot, request["uid"], "order_fix", "order:" + no,
           "uid=%d +%d 积分 ¥%.2f" % (int(res["uid"]), int(res["credits"] or 0),
                                     float(res["money"] or 0)), _client_ip(request))
    log.info("adminweb order_fix admin=%s no=%s uid=%s", request["uid"], no, res["uid"])
    return _ok({"order": fresh, "user": user, "available": res.get("available")})


async def h_order_void(request):
    bot = request.app["bot"]
    no = request.match_info["no"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    o = bot.store.get_order(no)
    if not o:
        return _fail("订单不存在", 404, "notfound")
    if o.get("status") != "pending":
        return _fail("只有待支付订单可以作废", 409, "state")
    res = bot.store.mark_expired(no)
    if not res:
        return _fail("作废失败：订单状态已变化", 409, "state")
    fresh = bot.store.get_order(no) or o
    _audit(bot, request["uid"], "order_void", "order:" + no,
           "uid=%d 作废 ¥%.2f" % (int(o["uid"]), float(o["money"] or 0)), _client_ip(request))
    log.info("adminweb order_void admin=%s no=%s", request["uid"], no)
    return _ok({"order": fresh})


# --------------------------------------------------------------------- 订单
async def h_orders(request):
    bot = request.app["bot"]
    state = request.query.get("state") or "all"
    kw = (request.query.get("q") or "").strip()[:64]
    page = max(0, int(request.query.get("page") or 0))
    cond, args = [], []
    if state in ("paid", "pending", "expired"):
        cond.append("status=?")
        args.append(state)
    if kw:
        if kw.isdigit():
            cond.append("(uid=? OR out_trade_no LIKE ?)")
            args += [int(kw), "%" + kw + "%"]
            page = 0
        else:
            cond.append("out_trade_no LIKE ?")
            args.append("%" + kw + "%")
    where = (" WHERE " + " AND ".join(cond)) if cond else ""
    total = bot.one("SELECT COUNT(*) FROM orders" + where, *args)
    rows = _rows(bot.q(
        "SELECT * FROM orders" + where + " ORDER BY created_at DESC LIMIT ? OFFSET ?",
        *args, PER_PAGE, page * PER_PAGE))
    return _ok({"total": total, "page": page, "per": PER_PAGE, "rows": rows,
                "state": state, "q": kw})


async def h_order(request):
    bot = request.app["bot"]
    no = request.match_info["no"]
    o = bot.store.get_order(no)
    if not o:
        return _fail("订单不存在", 404, "notfound")
    o = dict(o)
    u = bot.store.get_user(int(o["uid"])) or {}
    return _ok({"order": o, "user": {"user_id": o["uid"],
                                     "first_name": u.get("first_name") or "",
                                     "username": u.get("username") or ""},
                "admin_logs": _audit_rows(bot, "order:" + no, 6)})


# --------------------------------------------------------------------- 兑换码 / 群发
async def h_codes(request):
    bot = request.app["bot"]
    try:
        limit = int(request.query.get("limit") or 12)
    except Exception:
        limit = 12
    limit = max(1, min(50, limit))
    rows = _rows(bot.q(
        "SELECT code,credits,used_by,used_at,created_at,note FROM redeem "
        "ORDER BY rowid DESC LIMIT ?", limit))
    return _ok({"rows": rows})


async def h_codes_create(request):
    bot = request.app["bot"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    try:
        credits = int(body.get("credits") or 0)
        count = int(body.get("count") or 0)
    except Exception:
        return _fail("参数不合法", 400, "args")
    if credits <= 0 or credits > 1_000_000:
        return _fail("每张兑换码的积分需在 1~1000000 之间", 400, "credits")
    if count <= 0 or count > 100:
        return _fail("单次最多生成 100 张", 400, "count")
    try:
        codes = bot.gen_codes(credits, count, actor=int(request["uid"]))
    except Exception as e:
        log.exception("adminweb 生成兑换码失败：%s", str(e)[:200])
        return _fail("生成失败，请稍后重试", 500, "db")
    _audit(bot, request["uid"], "code_gen", "codes",
           "%d 张 × %d 积分" % (count, credits), _client_ip(request))
    log.info("adminweb code_gen admin=%s count=%s credits=%s", request["uid"], count, credits)
    return _ok({"codes": codes, "credits": credits, "count": count})


def _cast_task_payload(bot, row):
    if not row:
        return None
    d = dict(row)
    raw = str(d.pop("body", "") or "")
    plain = html.unescape(raw)
    plain = re.sub(r"<[^>]+>", "", plain)
    d["preview"] = plain[:160]
    d["kind_cn"] = CAST_KINDS.get(d.get("kind"), d.get("kind") or "文本")
    total = int(d.get("total") or 0)
    done = int(d.get("offset") or 0)
    d["scope_cn"] = ("指定用户" if str(d.get("scope") or "").startswith("uids:")
                     else CAST_SCOPES.get(d.get("scope"), d.get("scope") or "—"))
    d["pct"] = int(done * 100 / total) if total else 0
    try:
        d["fail_count"] = bot.one("SELECT COUNT(*) FROM cast_fail WHERE cast_id=?", int(d["id"]))
    except Exception:
        d["fail_count"] = int(d.get("fail") or 0)
    return d


async def h_cast(request):
    bot = request.app["bot"]
    counts = {}
    for scope in CAST_SCOPES:
        try:
            counts[scope] = len(bot.cast_targets(scope))
        except Exception:
            counts[scope] = 0
    try:
        counts["dead"] = bot.store.cast_dead_count()
    except Exception:
        counts["dead"] = 0
    rows = _rows(bot.q(
        "SELECT id,scope,kind,body,total,offset,ok,fail,state,"
        "created_at,updated_at,finished_at FROM cast_log ORDER BY id DESC LIMIT 8"))
    tasks = [_cast_task_payload(bot, r) for r in rows]
    return _ok({"counts": counts, "scopes": CAST_SCOPES, "tasks": tasks})


async def h_cast_create(request):
    bot = request.app["bot"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    scope = str(body.get("scope") or "all").strip()
    if scope not in CAST_SCOPES:
        return _fail("范围不合法", 400, "scope")
    kind = str(body.get("kind") or "text").strip()
    if kind not in CAST_KINDS:
        return _fail("群发类型不合法", 400, "kind")
    file_name = str(body.get("file_name") or "").strip()[:120]
    text = str(body.get("text") or "").strip()
    file_id = ""
    if kind == "text":
        if not text:
            return _fail("正文不能为空", 400, "text")
        escaped = html.escape(text, quote=False)
        if len(escaped) > 4000:
            return _fail("正文太长：转义后 %d 字，Telegram 上限 4000 字" % len(escaped), 400, "text")
    else:
        file_id = str(body.get("file_id") or "").strip()
        if (not file_id or len(file_id) > 300
                or any(ch.isspace() for ch in file_id)):
            return _fail("素材凭据不合法，请重新上传", 400, "file")
        escaped = html.escape(text, quote=False)
        if len(escaped) > 900:
            return _fail("图说太长，压到 900 字以内", 400, "text")
    try:
        targets = bot.cast_targets(scope)
    except Exception as e:
        log.exception("adminweb 群发取目标失败：%s", str(e)[:200])
        return _fail("读取目标失败，请稍后重试", 500, "db")
    if not targets:
        return _fail("这个范围没有可达用户", 400, "empty")
    try:
        cid = bot.cast_create(scope, kind, escaped, file_id, int(request["uid"]))
        task = asyncio.create_task(bot.cast_run(cid))
        bot.cast_tasks[cid] = task
    except Exception as e:
        log.exception("adminweb 群发建单失败：%s", str(e)[:200])
        return _fail("创建群发任务失败，请稍后重试", 500, "db")
    if kind == "text":
        detail = "%s｜%d 字｜%d 人" % (CAST_SCOPES[scope], len(text), len(targets))
    else:
        detail = "%s｜%s｜%s｜%d 人" % (CAST_KINDS[kind], CAST_SCOPES[scope],
                                        file_name or "未命名", len(targets))
    _audit(bot, request["uid"], "cast_start", "cast:%d" % cid, detail,
           _client_ip(request))
    log.info("adminweb cast_start admin=%s cid=%s scope=%s kind=%s targets=%d",
             request["uid"], cid, scope, kind, len(targets))
    return _ok({"task": _cast_task_payload(bot, bot.cast_row(cid))})


async def h_cast_media(request):
    """网页上传群发素材：先发给管理 bot 换 file_id，删消息，再把 file_id 交给群发任务。"""
    bot = request.app["bot"]
    if request.content_length and request.content_length > MAX_CAST_MEDIA + 2 * 1024 * 1024:
        return _fail("文件超过 8MB 上限", 413, "size")
    try:
        reader = await request.multipart()
    except Exception:
        return _fail("上传格式错误", 400, "multipart")
    tmp_dir = os.path.join(BASE, "data", "tmp")
    try:
        os.makedirs(tmp_dir, exist_ok=True)
    except OSError:
        return _fail("服务器临时目录不可用", 500, "tmp")
    tmp_path = ""
    fname = ""
    size = 0
    kind = "photo"
    try:
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "kind":
                kind = (await part.text()).strip()
            elif part.name == "file":
                fname = part.filename or "upload.bin"
                ext = os.path.splitext(fname)[1].lower()
                if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
                    ext = ".bin"
                tmp_path = os.path.join(tmp_dir, "webcast_%d_%s%s" % (
                    int(time.time()), secrets.token_hex(4), ext))
                with open(tmp_path, "wb") as f:
                    while True:
                        chunk = await part.read_chunk(128 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_CAST_MEDIA:
                            raise _CastMediaTooLarge()
                        f.write(chunk)
            else:
                try:
                    await part.read()
                except Exception:
                    pass
        if kind not in ("photo", "doc"):
            return _fail("素材类型不合法", 400, "kind")
        if not tmp_path or size <= 0:
            return _fail("没有收到文件", 400, "file")

        method = "sendPhoto" if kind == "photo" else "sendDocument"
        key = "photo" if kind == "photo" else "document"
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(fname))[:80]
        if not safe_name:
            safe_name = "upload" + os.path.splitext(tmp_path)[1]
        form = aiohttp.FormData()
        form.add_field("chat_id", str(request["uid"]))
        form.add_field("disable_notification", "true")
        try:
            with open(tmp_path, "rb") as f:
                form.add_field(key, f, filename=safe_name)
                url = bot.api.rstrip("/") + "/" + method
                async with bot.s.post(url, data=form,
                                      timeout=aiohttp.ClientTimeout(total=120)) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            log.exception("adminweb 素材上传失败：%s", str(e)[:200])
            return _fail("上传到 Telegram 失败，请重试", 500, "upload")
        if not data.get("ok"):
            desc = str(data.get("description") or "未知错误")[:160]
            return _fail("Telegram 拒收：%s" % desc, 400, "upload")
        result = data.get("result") or {}
        file_id = ""
        if kind == "photo":
            photos = result.get("photo") or []
            if photos:
                file_id = photos[-1].get("file_id") or ""
        else:
            file_id = (result.get("document") or {}).get("file_id") or ""
        if not file_id:
            return _fail("没有拿到 file_id，请重试", 500, "upload")
        try:
            await bot.call("deleteMessage", chat_id=int(request["uid"]),
                           message_id=result.get("message_id"))
        except Exception:
            pass
        log.info("adminweb cast_media admin=%s kind=%s size=%d",
                 request["uid"], kind, size)
        return _ok({"file_id": file_id, "kind": kind,
                    "name": fname[:120], "size": size})
    except _CastMediaTooLarge:
        return _fail("文件超过 8MB 上限", 413, "size")
    finally:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


async def h_cast_task(request):
    bot = request.app["bot"]
    try:
        cid = int(request.match_info["cid"])
    except Exception:
        return _fail("任务 ID 不合法", 400, "cid")
    row = bot.cast_row(cid)
    if not row:
        return _fail("任务不存在", 404, "notfound")
    fails = _rows(bot.q(
        "SELECT uid,err,ts FROM cast_fail WHERE cast_id=? ORDER BY id DESC LIMIT 10", cid))
    return _ok({"task": _cast_task_payload(bot, row), "fails": fails})


async def h_cast_stop(request):
    bot = request.app["bot"]
    try:
        cid = int(request.match_info["cid"])
    except Exception:
        return _fail("任务 ID 不合法", 400, "cid")
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    row = bot.cast_row(cid)
    if not row:
        return _fail("任务不存在", 404, "notfound")
    if row["state"] == "done":
        return _fail("任务已经完成", 409, "done")
    bot.cast_stop.add(cid)
    bot.q("UPDATE cast_log SET state='stopped', updated_at=? "
          "WHERE id=? AND state IN ('pending','running','paused')", int(time.time()), cid)
    _audit(bot, request["uid"], "cast_stop", "cast:%d" % cid,
           "停在 %d/%d" % (int(row["offset"] or 0), int(row["total"] or 0)),
           _client_ip(request))
    log.info("adminweb cast_stop admin=%s cid=%s", request["uid"], cid)
    return _ok({"task": _cast_task_payload(bot, bot.cast_row(cid))})


async def h_cast_resume(request):
    bot = request.app["bot"]
    try:
        cid = int(request.match_info["cid"])
    except Exception:
        return _fail("任务 ID 不合法", 400, "cid")
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    row = bot.cast_row(cid)
    if not row:
        return _fail("任务不存在", 404, "notfound")
    if row["state"] == "done":
        return _fail("任务已经完成", 409, "done")
    old = bot.cast_tasks.get(cid)
    if old and not old.done():
        return _fail("任务正在发送中", 409, "running")
    bot.cast_stop.discard(cid)
    try:
        task = asyncio.create_task(bot.cast_run(cid))
        bot.cast_tasks[cid] = task
    except Exception as e:
        log.exception("adminweb 群发续跑失败：%s", str(e)[:200])
        return _fail("启动失败，请稍后重试", 500, "db")
    _audit(bot, request["uid"], "cast_resume", "cast:%d" % cid,
           "从 %d/%d 继续" % (int(row["offset"] or 0), int(row["total"] or 0)),
           _client_ip(request))
    log.info("adminweb cast_resume admin=%s cid=%s", request["uid"], cid)
    return _ok({"task": _cast_task_payload(bot, bot.cast_row(cid))})


async def h_cast_retry(request):
    bot = request.app["bot"]
    try:
        cid = int(request.match_info["cid"])
    except Exception:
        return _fail("任务 ID 不合法", 400, "cid")
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    src = bot.cast_row(cid)
    if not src:
        return _fail("任务不存在", 404, "notfound")
    rows = _rows(bot.q("SELECT uid FROM cast_fail WHERE cast_id=? ORDER BY id", cid))
    ids = [int(r["uid"]) for r in rows if r.get("uid")]
    if not ids:
        return _fail("这个任务没有失败记录", 400, "empty")
    scope = "uids:" + ",".join(str(x) for x in ids[:200])
    try:
        targets = bot.cast_targets(scope)
    except Exception as e:
        log.exception("adminweb 补发取目标失败：%s", str(e)[:200])
        return _fail("读取目标失败，请稍后重试", 500, "db")
    if not targets:
        return _fail("失败名单都不可达（可能都没启动过聊天机器人）", 400, "empty")
    try:
        ncid = bot.cast_create(scope, src["kind"], src["body"] or "",
                               src["file_id"] or "", int(request["uid"]))
        task = asyncio.create_task(bot.cast_run(ncid))
        bot.cast_tasks[ncid] = task
    except Exception as e:
        log.exception("adminweb 补发建单失败：%s", str(e)[:200])
        return _fail("创建补发任务失败，请稍后重试", 500, "db")
    _audit(bot, request["uid"], "cast_retry", "cast:%d" % ncid,
           "来源 #%d｜补发 %d 人" % (cid, len(targets)), _client_ip(request))
    log.info("adminweb cast_retry admin=%s src=%s new=%s targets=%d",
             request["uid"], cid, ncid, len(targets))
    return _ok({"task": _cast_task_payload(bot, bot.cast_row(ncid)), "source": cid})


# --------------------------------------------------------------------- 邀请 / 支付
async def h_invite(request):
    bot = request.app["bot"]
    stats = bot.store.invite_global_stat()
    recent = _rows(bot.q(
        "SELECT r.invitee,r.inviter,r.status,r.bound_at,"
        "iu.first_name AS invitee_name,iu.username AS invitee_username,"
        "vu.first_name AS inviter_name,vu.username AS inviter_username "
        "FROM invite_rel r "
        "LEFT JOIN users iu ON iu.user_id=r.invitee "
        "LEFT JOIN users vu ON vu.user_id=r.inviter "
        "ORDER BY r.bound_at DESC LIMIT 12"))
    return _ok({"stats": stats, "recent": recent})


async def h_invite_settle(request):
    bot = request.app["bot"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    try:
        settled, voided = await bot.invite.settle_once()
    except Exception as e:
        log.exception("adminweb 邀请结算失败：%s", str(e)[:200])
        return _fail("结算失败，请稍后重试", 500, "db")
    _audit(bot, request["uid"], "invite_settle", "invite",
           "结算 %d 笔，作废 %d 笔" % (int(settled), int(voided)), _client_ip(request))
    log.info("adminweb invite_settle admin=%s settled=%s voided=%s",
             request["uid"], settled, voided)
    return _ok({"settled": int(settled), "voided": int(voided),
                "stats": bot.store.invite_global_stat()})


async def h_payments(request):
    bot = request.app["bot"]
    epay = bot.cfg.get("epay") or {}
    okpay = bot.cfg.get("okpay") or {}
    day0 = _day0()
    week = _rows(bot.q(
        "SELECT pay_type,COUNT(*) n,COALESCE(SUM(money),0) money FROM orders "
        "WHERE status='paid' AND paid_at>=? GROUP BY pay_type ORDER BY money DESC",
        day0 - 6 * 86400))
    today = _rows(bot.q(
        "SELECT pay_type,COUNT(*) n,COALESCE(SUM(money),0) money FROM orders "
        "WHERE status='paid' AND paid_at>=? GROUP BY pay_type ORDER BY money DESC", day0))
    return _ok({
        "epay": {
            "configured": bool(epay.get("pid") and epay.get("key")),
            "api": epay.get("api") or "",
            "default_type": epay.get("default_type") or "",
            "types": (list((epay.get("types") or {}).keys())
                      if isinstance(epay.get("types"), dict)
                      else [str(x) for x in (epay.get("types") or [])]),
        },
        "okpay": {
            "enabled": bool(okpay.get("enabled")),
            "name": okpay.get("name") or "",
            "coin": okpay.get("coin") or "",
            "min_usdt": okpay.get("min_usdt"),
            "max_usdt": okpay.get("max_usdt"),
            "cny_per_usdt": okpay.get("cny_per_usdt"),
        },
        "week": week, "today": today,
    })


# --------------------------------------------------------------------- 提示词
def _prompt_payload(bot):
    info = bot.phub.info(PROMPT_ALIAS)
    if not info:
        return None
    text = bot.phub.read(PROMPT_ALIAS)
    if text is None:
        text = ""
    backups = [{"name": b["name"], "ts": b["ts"], "size": b["size"]}
               for b in bot.phub.backups(PROMPT_ALIAS)[:12]]
    return {"info": info, "text": text, "backups": backups}


async def h_prompt(request):
    data = _prompt_payload(request.app["bot"])
    if not data:
        return _fail("提示词文件不存在", 404, "notfound")
    return _ok(data)


async def h_prompt_preview(request):
    bot = request.app["bot"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    text = body.get("text")
    if not isinstance(text, str):
        return _fail("内容不是文本", 400, "text")
    if len(text.encode("utf-8")) > 200000:
        return _fail("内容超过 200KB 上限", 400, "size")
    old = bot.phub.read(PROMPT_ALIAS) or ""
    diff = list(difflib.unified_diff(old.splitlines(), text.splitlines(),
                                     fromfile="当前", tofile="保存后", lineterm=""))
    added = sum(1 for x in diff if x.startswith("+") and not x.startswith("+++"))
    removed = sum(1 for x in diff if x.startswith("-") and not x.startswith("---"))
    cap = 600
    return _ok({
        "diff": "\n".join(diff[:cap]),
        "added": added, "removed": removed, "truncated": len(diff) > cap,
        "old_chars": len(old), "new_chars": len(text),
        "old_lines": old.count("\n") + 1, "new_lines": text.count("\n") + 1,
        "changed": old != text,
    })


async def h_prompt_save(request):
    bot = request.app["bot"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    text = body.get("text")
    if not isinstance(text, str):
        return _fail("内容不是文本", 400, "text")
    info = bot.phub.info(PROMPT_ALIAS)
    if not info:
        return _fail("提示词文件不存在", 404, "notfound")
    try:
        base_mtime = int(body.get("mtime") or 0)
    except Exception:
        base_mtime = 0
    if base_mtime and base_mtime != int(info["mtime"]):
        return _fail("文件已被其他操作修改，请重新载入后再保存", 409, "conflict")
    if text == (bot.phub.read(PROMPT_ALIAS) or ""):
        return _ok({"noop": True, "msg": "内容没有变化", "info": info,
                    "text": text, "backups": []})
    old_len = len(bot.phub.read(PROMPT_ALIAS) or "")
    ok, msg = bot.phub.write(PROMPT_ALIAS, text, actor=int(request["uid"]), tag="web")
    if not ok:
        return _fail(msg, 400, "write")
    fresh = _prompt_payload(bot)
    _audit(bot, request["uid"], "prompt_save", "prompt:" + PROMPT_ALIAS,
           "字符 %d → %d｜%s" % (old_len, len(text), msg), _client_ip(request))
    log.info("adminweb prompt_save admin=%s chars=%d", request["uid"], len(text))
    return _ok({"msg": msg, "info": fresh["info"], "text": fresh["text"],
                "backups": fresh["backups"]})


async def h_prompt_restore(request):
    bot = request.app["bot"]
    body = await _body(request)
    if body is None:
        return _fail("请求格式错误", 400, "json")
    if body.get("confirm") is not True:
        return _fail("需要二次确认", 400, "confirm")
    name = str(body.get("backup") or "").strip()
    ok, msg = bot.phub.restore(PROMPT_ALIAS, name or None, actor=int(request["uid"]))
    if not ok:
        return _fail(msg, 400, "restore")
    fresh = _prompt_payload(bot)
    _audit(bot, request["uid"], "prompt_restore", "prompt:" + PROMPT_ALIAS,
           msg, _client_ip(request))
    log.info("adminweb prompt_restore admin=%s %s", request["uid"], name or "latest")
    return _ok({"msg": msg, "info": fresh["info"], "text": fresh["text"],
                "backups": fresh["backups"]})


async def h_audit(request):
    bot = request.app["bot"]
    try:
        limit = int(request.query.get("limit") or 10)
    except Exception:
        limit = 10
    limit = max(1, min(50, limit))
    rows = _rows(bot.q(
        "SELECT id,ts,admin_id,action,target,detail FROM admin_audit "
        "ORDER BY id DESC LIMIT ?", limit))
    return _ok({"rows": rows})


# --------------------------------------------------------------------- 服务
async def _unit_state(unit):
    try:
        p = await asyncio.create_subprocess_exec(
            "systemctl", "is-active", unit,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        out, _ = await p.communicate()
        return (out.decode().strip() or "unknown")
    except Exception:
        return "unknown"


async def _cert_days(path):
    try:
        st = os.stat(path)
        key = (path, st.st_mtime)
        if key in _cert_cache:
            return _cert_cache[key]
        end = subprocess.check_output(
            ["openssl", "x509", "-enddate", "-noout", "-in", path],
            text=True, timeout=5).strip().split("=", 1)[1]
        left = int((time.mktime(time.strptime(end, "%b %d %H:%M:%S %Y %Z")) - time.time()) / 86400)
        _cert_cache[key] = left
        return left
    except Exception:
        return None


async def h_services(request):
    bot = request.app["bot"]
    units = []
    for unit, label in (("wbbot2", "聊天机器人"), ("wbbot2admin", "管理端"),
                        ("nginx", "网站服务"), ("mtg", "TG 代理")):
        units.append({"unit": unit, "label": label, "state": await _unit_state(unit)})

    try:
        up = float(open("/proc/uptime").read().split()[0])
    except Exception:
        up = 0
    du = shutil.disk_usage("/")
    mem = {}
    try:
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            mem[k] = int(v.split()[0])
    except Exception:
        pass
    total_mb = mem.get("MemTotal", 0) // 1024
    avail_mb = mem.get("MemAvailable", 0) // 1024

    certs = []
    for label in (bot.cfg.get("cert_check_domains") or []):
        path = "/etc/letsencrypt/live/%s/cert.pem" % label
        if os.path.exists(path):
            days = await _cert_days(path)
            if days is not None:
                certs.append({"domain": label, "days": days})

    return _ok({
        "units": units,
        "uptime": int(up),
        "disk": {"total": du.total, "used": du.used, "free": du.free,
                 "percent": round(du.used * 100.0 / du.total, 1) if du.total else 0},
        "mem": {"total_mb": total_mb, "avail_mb": avail_mb,
                "percent": round((total_mb - avail_mb) * 100.0 / total_mb, 1) if total_mb else 0},
        "certs": certs,
        "load": [round(x, 2) for x in os.getloadavg()] if hasattr(os, "getloadavg") else [],
        "server_time": int(time.time()),
    })


async def h_health(request):
    return web.json_response({"ok": True, "service": "wbbot2-adminweb"})


# --------------------------------------------------------------------- 头像
# 用户头像不落库：按需向 Telegram 拉一次，服务端裁成 160×160 JPEG 缓存。
# 优先用聊天机器人 token（这些用户都跟聊天机器人说过话，getChat 能拿到头像），
# 失败再退回 t.me 的公开 userpic。令牌只留在服务端，不下发前端。
_ava_locks = {}


def _ava_path(uid):
    return os.path.join(AVATAR_DIR, "%d.jpg" % uid)


def _ava_fresh(path, ttl):
    try:
        return time.time() - os.path.getmtime(path) < ttl
    except OSError:
        return False


def _ava_encode(raw):
    """裁成正方形 160px JPEG；解码失败就放弃（不把半张图写进缓存）。"""
    try:
        from PIL import Image
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        im = Image.open(io.BytesIO(raw))
        im.load()
        im = im.convert("RGB")
        w, h = im.size
        side = min(w, h)
        left = (w - side) // 2
        top = max(0, int((h - side) * 0.18))
        if top + side > h:
            top = h - side
        im = im.crop((left, top, left + side, top + side))
        im = im.resize((160, 160), resample)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=86, optimize=True, progressive=True)
        return buf.getvalue()
    except Exception:
        return None


def _ava_save(uid, raw):
    raw = _ava_encode(raw)
    if not raw:
        return False
    try:
        os.makedirs(AVATAR_DIR, exist_ok=True)
        path = _ava_path(uid)
        tmp = path + ".%d.tmp" % os.getpid()
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, path)
        try:
            miss = path + ".miss"
            if os.path.exists(miss):
                os.remove(miss)
        except OSError:
            pass
        _ava_gc()
        return True
    except Exception as e:
        log.warning("头像写入失败 uid=%s：%s", uid, str(e)[:120])
        return False


def _ava_gc():
    """缓存封顶，按 mtime 淘汰最旧的；顺手清过期 miss 标记。"""
    try:
        files = []
        total = 0
        now = time.time()
        for name in os.listdir(AVATAR_DIR):
            p = os.path.join(AVATAR_DIR, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if name.endswith(".miss"):
                if now - st.st_mtime > 7 * 86400:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                continue
            if not name.endswith(".jpg"):
                continue
            files.append((st.st_mtime, st.st_size, p))
            total += st.st_size
        if len(files) <= AVATAR_MAX_FILES and total <= AVATAR_MAX_TOTAL:
            return
        files.sort()
        count = len(files)
        for _mt, size, p in files:
            if count <= AVATAR_MAX_FILES - 40 and total <= AVATAR_MAX_TOTAL * 0.75:
                break
            try:
                os.remove(p)
                total -= size
                count -= 1
            except OSError:
                pass
    except Exception:
        pass


async def _tg_call(bot, token, method, **params):
    if not token:
        return None
    url = bot.api_base.rstrip("/") + "/bot" + token + "/" + method
    try:
        async with bot.s.post(url, json=params, timeout=aiohttp.ClientTimeout(total=8)) as r:
            data = await r.json(content_type=None)
        return data.get("result") if data.get("ok") else None
    except Exception as e:
        log.debug("头像接口 %s 失败：%s", method, str(e)[:100])
        return None


async def _fetch_avatar(bot, uid):
    token = str(bot.cfg.get("bot_token") or "").strip()
    chat = await _tg_call(bot, token, "getChat", chat_id=uid)
    file_id = ""
    if chat:
        photo = chat.get("photo") or {}
        file_id = photo.get("big_file_id") or photo.get("small_file_id") or ""
    if file_id:
        got = await _tg_call(bot, token, "getFile", file_id=file_id)
        fpath = (got or {}).get("file_path") or ""
        if fpath:
            url = bot.api_base.rstrip("/") + "/file/bot" + token + "/" + fpath
            try:
                async with bot.s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status == 200:
                        size = int(r.headers.get("Content-Length") or 0)
                        if size <= 3_000_000:
                            raw = await r.read()
                            if raw and len(raw) <= 3_000_000:
                                return raw
            except Exception as e:
                log.debug("头像下载失败 uid=%s：%s", uid, str(e)[:100])

    # 兜底：有用户名就试公开 userpic
    uname = ""
    try:
        uname = str(bot.one("SELECT username FROM users WHERE user_id=?", uid) or "")
    except Exception:
        pass
    if uname:
        try:
            url = "https://t.me/i/userpic/320/%s.jpg" % quote(uname, safe="")
            async with bot.s.get(url, timeout=aiohttp.ClientTimeout(total=8),
                                 allow_redirects=True) as r:
                if r.status == 200:
                    raw = await r.read()
                    if raw and 200 < len(raw) <= 800_000:
                        return raw
        except Exception as e:
            log.debug("t.me 头像失败 uid=%s：%s", uid, str(e)[:100])
    return None


def _ava_resp(path):
    resp = web.FileResponse(path)
    resp.headers["Cache-Control"] = "private, max-age=86400, stale-while-revalidate=604800"
    return resp


async def h_avatar(request):
    bot = request.app["bot"]
    try:
        uid = int(request.match_info["uid"])
    except Exception:
        raise web.HTTPNotFound()
    path = _ava_path(uid)
    if os.path.isfile(path) and _ava_fresh(path, AVATAR_TTL):
        return _ava_resp(path)

    lock = _ava_locks.setdefault(uid, asyncio.Lock())
    async with lock:
        if os.path.isfile(path) and _ava_fresh(path, AVATAR_TTL):
            return _ava_resp(path)
        miss = path + ".miss"
        if os.path.isfile(miss) and _ava_fresh(miss, AVATAR_NEG_TTL):
            raise web.HTTPNotFound()
        async with _ava_sem:
            await asyncio.sleep(0.08)
            raw = await _fetch_avatar(bot, uid)
        if raw:
            loop = asyncio.get_running_loop()
            ok = await loop.run_in_executor(None, _ava_save, uid, raw)
            if ok and os.path.isfile(path):
                return _ava_resp(path)
        try:
            os.makedirs(AVATAR_DIR, exist_ok=True)
            with open(miss, "a"):
                os.utime(miss, None)
        except OSError:
            pass
        raise web.HTTPNotFound()


# --------------------------------------------------------------------- 组装
def create_app(bot):
    app = web.Application(middlewares=[auth_mw])
    app["bot"] = bot
    _ensure_audit(bot)
    app.on_response_prepare.append(_headers)
    app.router.add_get("/", h_index)
    app.router.add_get("/static/{name}", h_static)
    app.router.add_post("/api/auth", h_auth)
    app.router.add_post("/api/logout", h_logout)
    app.router.add_get("/api/me", h_me)
    app.router.add_get("/api/overview", h_overview)
    app.router.add_get("/api/users", h_users)
    app.router.add_get("/api/user/{uid}", h_user)
    app.router.add_post("/api/user/{uid}/credit", h_user_credit)
    app.router.add_post("/api/user/{uid}/ban", h_user_ban)
    app.router.add_get("/api/avatar/{uid}", h_avatar)
    app.router.add_get("/api/orders", h_orders)
    app.router.add_get("/api/order/{no}", h_order)
    app.router.add_post("/api/order/{no}/fix", h_order_fix)
    app.router.add_post("/api/order/{no}/void", h_order_void)
    app.router.add_get("/api/codes", h_codes)
    app.router.add_post("/api/codes", h_codes_create)
    app.router.add_get("/api/cast", h_cast)
    app.router.add_post("/api/cast", h_cast_create)
    app.router.add_post("/api/cast/media", h_cast_media)
    app.router.add_get("/api/cast/{cid}", h_cast_task)
    app.router.add_post("/api/cast/{cid}/stop", h_cast_stop)
    app.router.add_post("/api/cast/{cid}/resume", h_cast_resume)
    app.router.add_post("/api/cast/{cid}/retry", h_cast_retry)
    app.router.add_get("/api/invite", h_invite)
    app.router.add_post("/api/invite/settle", h_invite_settle)
    app.router.add_get("/api/payments", h_payments)
    app.router.add_get("/api/prompt", h_prompt)
    app.router.add_post("/api/prompt/preview", h_prompt_preview)
    app.router.add_post("/api/prompt/save", h_prompt_save)
    app.router.add_post("/api/prompt/restore", h_prompt_restore)
    app.router.add_get("/api/audit", h_audit)
    app.router.add_get("/api/services", h_services)
    app.router.add_get("/api/health", h_health)
    return app


async def start(bot):
    conf = (bot.cfg.get("admin_web") or {})
    host = conf.get("host") or "127.0.0.1"
    port = int(conf.get("port") or 8199)
    runner = web.AppRunner(create_app(bot), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info("admin web on http://%s:%d（管理员 %d 人）", host, port, len(bot.owners))
    return runner