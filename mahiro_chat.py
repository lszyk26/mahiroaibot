# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""mahiro_chat.py — Mahiro AI 客户端 · 渠道切换 / 聊天转发 / 我的信息

路由（wbbot2 8198）:
  GET  /mahiro/v1/channels           渠道列表（key, name, models）
  POST /mahiro/v1/chat/completions   OpenAI 兼容，按 X-Mahiro-Channel 转发到对应渠道
  GET  /mahiro/v1/me                 余额 / 用户信息（X-Mahiro-Token）
"""
import json
import sqlite3

from aiohttp import web, ClientSession, ClientTimeout

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, X-Mahiro-Token, X-Mahiro-Client, "
                                    "X-Mahiro-Device, X-Mahiro-Channel",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}


class MahiroChat:
    def __init__(self, bot):
        self.bot = bot
        self.cfg = bot.cfg

    def _channels(self):
        chs = self.cfg.get("channels") or {}
        out = []
        for k, v in chs.items():
            if not isinstance(v, dict) or v.get("deleted"):
                continue
            out.append({
                "key": k,
                "name": v.get("name") or v.get("short") or k,
                "desc": v.get("desc") or "",
                "models": list(v.get("models") or []),
            })
        return out

    async def h_channels(self, request):
        return web.json_response(
            {"channels": self._channels(),
             "default": self.cfg.get("default_channel") or "wb"},
            headers=CORS)

    async def h_chat(self, request):
        if not (request.headers.get("X-Mahiro-Client") or "").strip():
            return web.json_response({"error": {"message": "missing X-Mahiro-Client"}},
                                     status=401, headers=CORS)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": {"message": "bad json"}},
                                     status=400, headers=CORS)
        ch_key = (request.headers.get("X-Mahiro-Channel") or "").strip() \
            or self.cfg.get("default_channel") or "wb"
        ch = (self.cfg.get("channels") or {}).get(ch_key)
        if not isinstance(ch, dict) or ch.get("deleted"):
            return web.json_response({"error": {"message": "unknown channel: %s" % ch_key}},
                                     status=400, headers=CORS)
        base = (ch.get("api_base") or "").rstrip("/")
        key = ch.get("api_key") or ""
        if not base:
            return web.json_response({"error": {"message": "channel has no api_base"}},
                                     status=500, headers=CORS)
        url = base + "/chat/completions"
        hdrs = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}

        if body.get("stream"):
            resp = web.StreamResponse(status=200, headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                **CORS,
            })
            await resp.prepare(request)
            try:
                async with ClientSession(timeout=ClientTimeout(
                        total=None, sock_connect=15, sock_read=600)) as s:
                    async with s.post(url, json=body, headers=hdrs) as r:
                        if r.status != 200:
                            txt = await r.text()
                            await resp.write(("data: " + json.dumps(
                                {"error": {"message": txt[:500]}}, ensure_ascii=False)
                                + "\n\n").encode())
                        else:
                            async for chunk in r.content.iter_any():
                                await resp.write(chunk)
            except Exception as e:
                try:
                    await resp.write(("data: " + json.dumps(
                        {"error": {"message": str(e)[:200]}}, ensure_ascii=False)
                        + "\n\n").encode())
                except Exception:
                    pass
            try:
                await resp.write_eof()
            except Exception:
                pass
            return resp

        async with ClientSession(timeout=ClientTimeout(
                total=None, sock_connect=15, sock_read=600)) as s:
            async with s.post(url, json=body, headers=hdrs) as r:
                data = await r.json()
                return web.json_response(data, status=r.status, headers=CORS)

    async def h_me(self, request):
        tok = (request.headers.get("X-Mahiro-Token") or "").strip()
        if not tok:
            return web.json_response({"error": "missing X-Mahiro-Token"},
                                     status=401, headers=CORS)
        with sqlite3.connect(self.cfg.get("db") or "/opt/wbbot2/data/bot.db") as c:
            r = c.execute("SELECT user_id, username, first_name FROM mahiro_tokens "
                          "WHERE token=?", (tok,)).fetchone()
        if not r:
            return web.json_response({"error": "token invalid"}, status=401, headers=CORS)
        uid = r[0]
        try:
            credits = self.bot.store.balance(uid)
        except Exception:
            credits = 0
        return web.json_response({"ok": True, "user_id": uid, "username": r[1],
                                  "first_name": r[2], "credits": credits}, headers=CORS)

    async def h_options(self, request):
        return web.Response(status=204, headers=CORS)


def install(app, bot):
    m = MahiroChat(bot)
    app.router.add_get("/mahiro/v1/channels", m.h_channels)
    app.router.add_post("/mahiro/v1/chat/completions", m.h_chat)
    app.router.add_get("/mahiro/v1/me", m.h_me)
    app.router.add_route("OPTIONS", "/mahiro/v1/{tail:.*}", m.h_options)
    return m
