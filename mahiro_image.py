# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""mahiro_image.py — Mahiro AI 客户端 · 画室（AI 生图小程序）

挂在 wbbot2 的 8198 aiohttp app 上（start_http 里 install）。

页面（Telegram Mini App，Vue 3）：
  GET  /mahiro/imageapp            画室单页（mahiro_imageapp.html）
  GET  /mahiro/imageapp/vue.js     Vue 3（复用任务中心那份）
  GET  /mahiro/imageapp/tg.js      Telegram WebApp SDK

接口：
  POST /mahiro/v1/image/webapp/auth   Telegram initData → mahiro token（与任务中心共用账号簿）
  GET  /mahiro/v1/image/options       比例 / 清晰度选项 + 单价 + 余额 + 最近作品
  POST /mahiro/v1/image/generate      {"prompt","ratio","clarity"} → 出图
  GET  /mahiro/v1/image/history       我的最近作品

上游 = xhx2api（小浣熊）OpenAI Images 兼容：POST {api_base}/images/generations
  · 上游真正生效的参数只有 size / quality（**没有 style**，网关白名单里没有）
  · size 约束：最长边 ≤ 3840 且总像素 ≤ 8,294,400（三档尺寸表全部卡在约束内）
"""
import asyncio
import json
import os
import re
import secrets
import sqlite3
import time

import aiohttp
from aiohttp import web

import timebase as tb

from mahiro_tasks import verify_init_data

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, X-Mahiro-Token",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}

# 比例 → 三档清晰度的真实像素（最长边 ≤ 3840、总像素 ≤ 8,294,400、8 的倍数）
RATIOS = ["1:1", "4:3", "3:4", "16:9", "9:16"]
CLARITY = [
    {"key": "std", "name": "标准", "hint": "1024"},
    {"key": "hd", "name": "高清", "hint": "1536"},
    {"key": "4k", "name": "4K", "hint": "2880"},
]
SIZES = {
    "std": {"1:1": "1024x1024", "4:3": "1024x768", "3:4": "768x1024",
            "16:9": "1024x576", "9:16": "576x1024"},
    "hd": {"1:1": "1536x1536", "4:3": "1536x1152", "3:4": "1152x1536",
           "16:9": "1536x864", "9:16": "864x1536"},
    "4k": {"1:1": "2880x2880", "4:3": "2880x2160", "3:4": "2160x2880",
           "16:9": "3840x2160", "9:16": "2160x3840"},
}
# 清晰度档位同时决定上游 quality（low / medium / high）
QUALITY = {"std": "low", "hd": "medium", "4k": "high"}
MAX_PROMPT = 800


def _json(data, status=200):
    return web.json_response(data, status=status, headers=CORS)


class MahiroImage:
    def __init__(self, bot):
        self.bot = bot
        self.cfg = bot.cfg
        self.db = self.cfg.get("db") or "/opt/wbbot2/data/bot.db"
        self._busy = set()
        self._jobs = {}
        self._init()

    def _conn(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _init(self):
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS mahiro_image_gen(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              prompt TEXT NOT NULL DEFAULT '',
              ratio TEXT NOT NULL DEFAULT '',
              clarity TEXT NOT NULL DEFAULT '',
              size TEXT NOT NULL DEFAULT '',
              quality TEXT NOT NULL DEFAULT '',
              kind TEXT NOT NULL DEFAULT 'txt',
              url TEXT NOT NULL DEFAULT '',
              cost INTEGER NOT NULL DEFAULT 0,
              elapsed_ms INTEGER NOT NULL DEFAULT 0,
              created_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_mimage_user
              ON mahiro_image_gen(user_id, id);
            """)
            cols = {r[1] for r in c.execute("PRAGMA table_info(mahiro_image_gen)").fetchall()}
            if "kind" not in cols:
                c.execute("ALTER TABLE mahiro_image_gen ADD COLUMN kind TEXT NOT NULL DEFAULT 'txt'")
            c.commit()

    # ---------- helpers ----------
    def _ig(self):
        return self.cfg.get("image_gen") or {}

    def _uid(self, request):
        tok = (request.headers.get("X-Mahiro-Token") or "").strip()
        if not tok:
            return 0
        with self._conn() as c:
            r = c.execute("SELECT user_id FROM mahiro_tokens WHERE token=?",
                          (tok,)).fetchone()
        return int(r["user_id"]) if r else 0

    def _bal(self, uid):
        try:
            return int(self.bot.store.available(uid))
        except Exception:
            return 0

    def _price(self, clarity, ratio):
        """按「清晰度 × 比例」组合定价；没配到的组合退回 image_gen.cost 单价值。"""
        ig = self._ig()
        prices = ig.get("prices") or {}
        try:
            p = int(((prices.get(clarity) or {}).get(ratio)) or 0)
        except Exception:
            p = 0
        return p if p > 0 else int(ig.get("cost") or 0)

    def _gate(self, uid):
        """生图门槛：注册不满 image_gen.min_days 天的新号不能生图。

        返回 (ok, msg, unlock_at)；ok=False 时 msg 是给用户看的原因。
        """
        ig = self._ig()
        days = int(ig.get("min_days") or 0)
        if days <= 0:
            return True, "", 0
        u = self.bot.store.get_user(uid) or {}
        created = int(u.get("created_at") or 0)
        if not created:
            return True, "", 0
        unlock = created + days * 86400
        now = int(time.time())
        if now < unlock:
            hh = max(1, (unlock - now + 3599) // 3600)
            return False, ("新号注册满 %d 天才能用生图，还差约 %d 小时（%s 解锁）。"
                           % (days, hh, tb.fmt(unlock))), unlock
        return True, "", 0

    @staticmethod
    def _rw(url):
        """图 URL 改成同域代理路径（/mahiro/v1/image/file/<name>）。

        上游返回的图片直链对国内手机可能慢/不通；改走本站同域代理更稳。
        """
        u = str(url or "")
        if "/v1/images/" in u:
            name = u.rsplit("/", 1)[-1]
            if name:
                return "/mahiro/v1/image/file/" + name
        return u

    def _history(self, uid, limit=30):
        with self._conn() as c:
            rows = c.execute(
                "SELECT id,prompt,ratio,clarity,size,quality,kind,url,cost,elapsed_ms,created_at "
                "FROM mahiro_image_gen WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (int(uid), int(limit))).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["url"] = self._rw(d.get("url"))
            out.append(d)
        return out

    def _options_payload(self, uid):
        ig = self._ig()
        _ok, _msg, _unlock = self._gate(uid)
        return {
            "cost": int(ig.get("cost") or 0),
            "prices": ig.get("prices") or {},
            "balance": self._bal(uid),
            "gate_ok": _ok,
            "gate_msg": _msg,
            "gate_unlock_at": _unlock,
            "ratios": RATIOS,
            "clarity": CLARITY,
            "sizes": SIZES,
            "max_prompt": MAX_PROMPT,
            "history": self._history(uid),
        }

    def _sweep_jobs(self):
        now = time.time()
        for jid in list(self._jobs.keys()):
            if now - float(self._jobs[jid].get("t0") or 0) > 1800:
                self._jobs.pop(jid, None)

    # ---------- 页面 ----------
    async def h_page(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mahiro_imageapp.html")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="imageapp missing", status=500)
        return web.Response(text=text, content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-cache"})

    async def h_vue(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mahiro_taskapp_vue.js")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="", status=404)
        return web.Response(text=text, content_type="application/javascript",
                            charset="utf-8",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def h_logo(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mahiro_imageapp_logo.jpg")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except Exception:
            return web.Response(text="", status=404)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def h_tg(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mahiro_taskapp_tg.js")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="", status=404)
        return web.Response(text=text, content_type="application/javascript",
                            charset="utf-8",
                            headers={"Cache-Control": "public, max-age=86400"})

    # ---------- 接口 ----------
    async def h_auth(self, request):
        """Telegram initData → mahiro token（与任务中心同一本账号簿 mahiro_tokens）。"""
        try:
            body = await request.json()
        except Exception:
            body = {}
        user = verify_init_data(str(body.get("initData") or ""),
                                self.cfg.get("bot_token") or "")
        if not user:
            return _json({"error": "initData 校验失败，请在 Telegram 里打开"}, 401)
        try:
            uid = int(user.get("id") or 0)
        except Exception:
            uid = 0
        if not uid:
            return _json({"error": "initData 里没有 user"}, 400)
        now = int(time.time())
        with self._conn() as c:
            r = c.execute("SELECT token FROM mahiro_tokens WHERE user_id=? "
                          "ORDER BY created_at DESC LIMIT 1", (uid,)).fetchone()
            if r:
                tok = r["token"]
                c.execute("UPDATE mahiro_tokens SET last_seen=? WHERE token=?",
                          (now, tok))
            else:
                tok = "mh-" + secrets.token_hex(24)
                c.execute("INSERT INTO mahiro_tokens(token,user_id,username,first_name,"
                          "created_at,last_seen) VALUES(?,?,?,?,?,?)",
                          (tok, uid, user.get("username"), user.get("first_name"),
                           now, now))
            c.commit()
        out = {"ok": True, "token": tok, "user_id": uid,
               "username": user.get("username"),
               "first_name": user.get("first_name")}
        out.update(self._options_payload(uid))
        return _json(out)

    async def h_options(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        d = self._options_payload(uid)
        d["ok"] = True
        return _json(d)

    async def h_history(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        return _json({"ok": True, "history": self._history(uid),
                      "balance": self._bal(uid)})

    async def _gen_upstream(self, prompt, size, quality, image=""):
        """调 xhx2api 的生图接口，返回图片 url。

        image 为空   → /v1/images/generations（文生图）
        image 非空   → /v1/images/edits（图生图；JSON 形态，image=[data URI]）
        """
        ig = self._ig()
        base = (ig.get("api_base") or "").rstrip("/")
        key = ig.get("api_key") or ""
        if not base or not key:
            raise RuntimeError("生图服务未配置")
        timeout_s = float(ig.get("timeout") or 600)
        payload = {
            "model": ig.get("model") or "gpt-image-1",
            "prompt": prompt,
            "size": size,
            "quality": quality,
        }
        path = "/images/generations"
        if image:
            path = "/images/edits"
            payload["image"] = [image]
        to = aiohttp.ClientTimeout(total=timeout_s, sock_connect=15,
                                   sock_read=timeout_s)
        async with aiohttp.ClientSession(timeout=to) as s:
            async with s.post(base + path,
                              headers={"Authorization": "Bearer " + key,
                                       "Content-Type": "application/json"},
                              json=payload) as r:
                raw = await r.text()
                if r.status != 200:
                    msg = raw[:300]
                    try:
                        j = json.loads(raw)
                        e = j.get("error")
                        if isinstance(e, dict):
                            msg = e.get("message") or msg
                        elif e:
                            msg = str(e)
                    except Exception:
                        pass
                    raise RuntimeError("上游 %s：%s" % (r.status, msg))
                j = json.loads(raw)
        data = j.get("data") or []
        if not data:
            raise RuntimeError("上游没返回图片")
        url = (data[0] or {}).get("url") or ""
        if not url:
            raise RuntimeError("上游没返回图片地址")
        return url

    async def h_generate(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        ig = self._ig()
        if ig.get("enabled") is False:
            return _json({"error": "生图功能已关闭"}, 503)
        _ok, _msg, _ = self._gate(uid)
        if not _ok:
            return _json({"error": _msg}, 403)
        try:
            body = await request.json()
        except Exception:
            body = {}
        prompt = str(body.get("prompt") or "").strip()
        ratio = str(body.get("ratio") or "1:1").strip()
        clarity = str(body.get("clarity") or "std").strip()
        if not prompt:
            return _json({"error": "先写提示词"}, 400)
        if len(prompt) > MAX_PROMPT:
            prompt = prompt[:MAX_PROMPT]
        if ratio not in RATIOS:
            ratio = "1:1"
        if clarity not in QUALITY:
            clarity = "std"
        image = body.get("image") or ""
        if isinstance(image, list):
            image = image[0] if image else ""
        image = str(image).strip()
        if image and not image.startswith("data:image/"):
            return _json({"error": "参考图格式不对"}, 400)
        if len(image) > 24 * 1024 * 1024:
            return _json({"error": "参考图太大"}, 413)
        kind = "i2i" if image else "txt"
        size = SIZES[clarity][ratio]
        quality = QUALITY[clarity]
        cost = self._price(clarity, ratio)
        if uid in self._busy:
            return _json({"error": "上一张还在冲印，等它出来再点"}, 429)
        bal = self._bal(uid)
        if cost > 0 and bal < cost:
            return _json({"error": "积分不足：这一张要 %d 分，你现在 %d 分"
                                   % (cost, bal)}, 402)
        charged = 0
        if cost > 0:
            try:
                charged, _b, _short = self.bot.store.spend_ex(uid, cost, reason="image")
            except Exception:
                charged = 0
        # 异步任务：立即返回 job id，前端轮询 /job/<id>。
        # 为什么要这样：生图 20~150s，而 Cloudflare 对单个请求 100s 就 524，
        # 长图（高清 / 4K）走同步接口必被掐断。轮询每个请求都是毫秒级。
        self._busy.add(uid)
        self._sweep_jobs()
        jid = secrets.token_hex(10)
        job = {"id": jid, "uid": uid, "status": "running", "t0": time.time(),
               "prompt": prompt, "ratio": ratio, "clarity": clarity,
               "size": size, "quality": quality, "kind": kind,
               "cost": charged, "result": None, "error": "", "task": None}
        self._jobs[jid] = job
        job["task"] = asyncio.create_task(self._run_job(job, image))
        return _json({"ok": True, "job": jid, "cost": charged,
                      "balance": self._bal(uid)})

    async def _run_job(self, job, image):
        uid = job["uid"]
        t0 = time.time()
        try:
            url = await self._gen_upstream(job["prompt"], job["size"],
                                           job["quality"], image)
        except Exception as e:
            if job["cost"]:
                try:
                    self.bot.store.add_credits(uid, job["cost"], reason="image_refund")
                except Exception:
                    pass
            job["status"] = "error"
            job["error"] = str(e)[:200]
            self._busy.discard(uid)
            return
        elapsed = int((time.time() - t0) * 1000)
        now = int(time.time())
        try:
            with self._conn() as c:
                cur = c.execute(
                    "INSERT INTO mahiro_image_gen(user_id,prompt,ratio,clarity,size,"
                    "quality,kind,url,cost,elapsed_ms,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (uid, job["prompt"], job["ratio"], job["clarity"], job["size"],
                     job["quality"], job["kind"], url, job["cost"], elapsed, now))
                c.commit()
                rid = cur.lastrowid
        except Exception as e:
            if job["cost"]:
                try:
                    self.bot.store.add_credits(uid, job["cost"], reason="image_refund")
                except Exception:
                    pass
            job["status"] = "error"
            job["error"] = "落库失败: " + str(e)[:120]
            self._busy.discard(uid)
            return
        job["status"] = "done"
        job["result"] = {"id": rid, "url": self._rw(url), "size": job["size"],
                         "quality": job["quality"], "ratio": job["ratio"],
                         "clarity": job["clarity"], "kind": job["kind"],
                         "cost": job["cost"], "elapsed_ms": elapsed}
        self._busy.discard(uid)

    async def h_job(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        jid = (request.match_info.get("jid") or "").strip()
        job = self._jobs.get(jid)
        if not job or int(job.get("uid") or 0) != uid:
            return _json({"error": "任务不存在"}, 404)
        if job["status"] == "running":
            return _json({"ok": True, "status": "running",
                          "elapsed_ms": int((time.time() - job["t0"]) * 1000)})
        if job["status"] == "error":
            return _json({"ok": False, "status": "error", "error": job["error"]})
        return _json({"ok": True, "status": "done", "result": job["result"],
                      "balance": self._bal(uid)})

    async def h_file(self, request):
        """图片同域代理：/mahiro/v1/image/file/<name> → 127.0.0.1:7867/v1/images/<name>。"""
        name = (request.match_info.get("name") or "").strip()
        if not re.match(r"^[0-9a-f]{16,64}\.(png|jpg|jpeg|webp)$", name):
            return web.Response(text="not found", status=404)
        ig = self._ig()
        base = (ig.get("api_base") or "").rstrip("/")
        url = base + "/images/" + name
        try:
            to = aiohttp.ClientTimeout(total=120, sock_connect=10)
            async with aiohttp.ClientSession(timeout=to) as s:
                async with s.get(url) as r:
                    if r.status != 200:
                        return web.Response(text="not found", status=404)
                    data = await r.read()
                    ct = r.headers.get("Content-Type") or "image/png"
        except Exception:
            return web.Response(text="bad gateway", status=502)
        return web.Response(body=data, content_type=ct,
                            headers={"Cache-Control": "public, max-age=86400"})


def install(app, bot):
    m = MahiroImage(bot)
    app.router.add_get("/mahiro/imageapp", m.h_page)
    app.router.add_get("/mahiro/imageapp/", m.h_page)
    app.router.add_get("/mahiro/imageapp/vue.js", m.h_vue)
    app.router.add_get("/mahiro/imageapp/tg.js", m.h_tg)
    app.router.add_get("/mahiro/imageapp/logo.jpg", m.h_logo)
    app.router.add_post("/mahiro/v1/image/webapp/auth", m.h_auth)
    app.router.add_get("/mahiro/v1/image/options", m.h_options)
    app.router.add_post("/mahiro/v1/image/generate", m.h_generate)
    app.router.add_get("/mahiro/v1/image/history", m.h_history)
    app.router.add_get("/mahiro/v1/image/job/{jid}", m.h_job)
    app.router.add_get("/mahiro/v1/image/file/{name}", m.h_file)
    return m
