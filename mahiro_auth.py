# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""mahiro_auth.py — Mahiro AI 客户端 · TG 机器人验证码登录

挂在 wbbot2 的 8198 aiohttp app 上（start_http 里 install）。

路由：
  POST /mahiro/v1/auth/request   {"tg": "123456" | "@username"}
        → 查 users 表 → 生成 6 位验证码 → 机器人私聊发送
  POST /mahiro/v1/auth/verify    {"tg": ..., "code": "123456"}
        → 校验通过返回 token
  GET  /mahiro/v1/auth/me        header: X-Mahiro-Token
"""
import secrets
import sqlite3
import time

from aiohttp import web, ClientSession

CODE_TTL = 300

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, X-Mahiro-Token",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}


def _json(data, status=200):
    return web.json_response(data, status=status, headers=CORS_HEADERS)


class MahiroAuth:
    def __init__(self, bot):
        self.bot = bot
        self.cfg = bot.cfg
        self.db = self.cfg.get("db") or "/opt/wbbot2/data/bot.db"
        self.tg_base = (self.cfg.get("tg_api_base") or "https://api.telegram.org").rstrip("/")
        self.token = self.cfg.get("bot_token") or ""
        self._init()

    # ---------- storage ----------
    def _conn(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _init(self):
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS mahiro_auth_codes(
              tg TEXT, code TEXT, ts INTEGER, tries INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS mahiro_tokens(
              token TEXT PRIMARY KEY, user_id INTEGER, username TEXT,
              first_name TEXT, created_at INTEGER, last_seen INTEGER
            );
            """)
            c.commit()

    # ---------- helpers ----------
    def _find_user(self, tg):
        tg = str(tg or "").strip().lstrip("@")
        if not tg:
            return None
        with self._conn() as c:
            r = None
            if tg.isdigit():
                r = c.execute("SELECT user_id, username, first_name FROM users WHERE user_id=?",
                              (int(tg),)).fetchone()
            if not r:
                r = c.execute("SELECT user_id, username, first_name FROM users "
                              "WHERE lower(username)=lower(?)", (tg,)).fetchone()
            return dict(r) if r else None

    async def _send(self, chat_id, text):
        url = "%s/bot%s/sendMessage" % (self.tg_base, self.token)
        try:
            async with ClientSession() as s:
                async with s.post(url, json={"chat_id": chat_id, "text": text}) as r:
                    return r.status == 200
        except Exception:
            return False

    # ---------- handlers ----------
    async def h_request(self, request):
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "bad json"}, status=400)
        u = self._find_user(body.get("tg"))
        if not u:
            return _json(
                {"error": "找不到这个 TG 用户，请先给机器人发 /start"}, status=404)
        code = "%06d" % secrets.randbelow(1000000)
        now = int(time.time())
        with self._conn() as c:
            c.execute("DELETE FROM mahiro_auth_codes WHERE tg=?", (str(u["user_id"]),))
            c.execute("INSERT INTO mahiro_auth_codes(tg, code, ts, tries) VALUES(?,?,?,0)",
                      (str(u["user_id"]), code, now))
            c.commit()
        ok = await self._send(
            u["user_id"], "Mahiro AI 登录验证码：%s\n5 分钟内有效。如非本人操作请忽略。" % code)
        if not ok:
            return _json(
                {"error": "机器人发不出消息（请先给机器人发 /start）"}, status=502)
        return _json(
            {"ok": True, "user_id": u["user_id"], "username": u.get("username")})

    async def h_verify(self, request):
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "bad json"}, status=400)
        tg = str(body.get("tg") or "").strip().lstrip("@")
        code = str(body.get("code") or "").strip()
        u = self._find_user(tg)
        if not u:
            return _json({"error": "用户不存在"}, status=404)
        now = int(time.time())
        with self._conn() as c:
            r = c.execute("SELECT code, ts, tries FROM mahiro_auth_codes WHERE tg=?",
                          (str(u["user_id"]),)).fetchone()
            if not r:
                return _json({"error": "请先获取验证码"}, status=400)
            if now - int(r["ts"]) > CODE_TTL:
                return _json({"error": "验证码过期，请重新获取"}, status=400)
            if int(r["tries"] or 0) >= 5:
                return _json({"error": "试错次数过多，请重新获取验证码"}, status=429)
            if r["code"] != code:
                c.execute("UPDATE mahiro_auth_codes SET tries=tries+1 WHERE tg=?",
                          (str(u["user_id"]),))
                c.commit()
                return _json({"error": "验证码不对"}, status=400)
            tok = "mh-" + secrets.token_hex(24)
            c.execute("DELETE FROM mahiro_auth_codes WHERE tg=?", (str(u["user_id"]),))
            c.execute("INSERT INTO mahiro_tokens(token, user_id, username, first_name, "
                      "created_at, last_seen) VALUES(?,?,?,?,?,?)",
                      (tok, u["user_id"], u.get("username"), u.get("first_name"), now, now))
            c.commit()
        return _json({"ok": True, "token": tok, "user_id": u["user_id"],
                                  "username": u.get("username")})

    async def h_options(self, request):
        return web.Response(status=204, headers=CORS_HEADERS)

    async def h_me(self, request):
        tok = (request.headers.get("X-Mahiro-Token") or "").strip()
        if not tok:
            return _json({"error": "missing X-Mahiro-Token"}, status=401)
        with self._conn() as c:
            r = c.execute("SELECT user_id, username, first_name FROM mahiro_tokens "
                          "WHERE token=?", (tok,)).fetchone()
            if not r:
                return _json({"error": "token invalid"}, status=401)
            c.execute("UPDATE mahiro_tokens SET last_seen=? WHERE token=?",
                      (int(time.time()), tok))
            c.commit()
            return _json({"ok": True, "user_id": r["user_id"],
                                      "username": r["username"],
                                      "first_name": r["first_name"]})


def install(app, bot):
    m = MahiroAuth(bot)
    app.router.add_post("/mahiro/v1/auth/request", m.h_request)
    app.router.add_post("/mahiro/v1/auth/verify", m.h_verify)
    app.router.add_get("/mahiro/v1/auth/me", m.h_me)
    app.router.add_route("OPTIONS", "/mahiro/v1/auth/{tail:.*}", m.h_options)
    return m
