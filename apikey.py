# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""API Key + OpenAI 兼容接口（提示词固定为本机 persona + prompt_jb）。

外部 AI 客户端（NextChat / LobeChat / Cherry Studio / OpenWebUI / SillyTavern / SDK）：

    Base URL : https://example.com/bot/v1   （或 /openai/v1）
    API Key  : sk-wb-xxxxxxxxxxxxxxxx
    模型     : glm-5.2 / deepseek-v4.1-flash / ...

提示词永远来自本机文件，客户端自带的 system 消息丢弃。
工具调用（tools / tool_choice / tool 角色回传）按 OpenAI 协议原样透传。
"""
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid

import aiohttp
from aiohttp import web

import channels as chmod
import modelcat

log = logging.getLogger("wbbot")

SCHEMA = """
CREATE TABLE IF NOT EXISTS apikeys(
  key         TEXT PRIMARY KEY,
  uid         INTEGER NOT NULL,
  name        TEXT DEFAULT '',
  group_id    INTEGER DEFAULT 0,
  model       TEXT DEFAULT '',
  created_at  INTEGER,
  expires_at  INTEGER DEFAULT 0,
  quota_total INTEGER DEFAULT 0,
  quota_used  INTEGER DEFAULT 0,
  enabled     INTEGER DEFAULT 1,
  calls       INTEGER DEFAULT 0,
  last_used   INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_keys_uid ON apikeys(uid);
CREATE TABLE IF NOT EXISTS key_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER, cost INTEGER,
  ip TEXT, ts INTEGER
);
"""

PREFIX = "sk-wb-"


class Keys:
    def __init__(self, path, cfg=None):
        self.path = path
        self.cfg = cfg or {}
        self._lock = threading.Lock()
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)
            for _col in ("model TEXT DEFAULT ''", "effort TEXT DEFAULT ''",
                         "max_conc INTEGER DEFAULT 0", "rpm INTEGER DEFAULT 0",
                         "max_ctx INTEGER DEFAULT 0", "armor INTEGER DEFAULT 0",
                         "armor_out INTEGER DEFAULT 0"):
                try:
                    c.execute("ALTER TABLE apikeys ADD COLUMN " + _col)
                except sqlite3.OperationalError:
                    pass

    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=15000")
            self._local.c = c
        return c

    # ---------- 生成 / 查询 ----------
    def create(self, uid, name="", days=0, quota=0, group_id=0, model="", effort=""):
        key = PREFIX + secrets.token_hex(24)
        exp = int(time.time()) + int(days) * 86400 if days else 0
        with self._lock:
            self.conn().execute(
                "INSERT INTO apikeys(key,uid,name,group_id,model,effort,created_at,expires_at,"
                "quota_total,enabled) VALUES(?,?,?,?,?,?,?,?,?,1)",
                (key, int(uid), (name or "")[:32], int(group_id), (model or "")[:64],
                 (effort or "")[:16], int(time.time()), exp, int(quota)))
            self.conn().commit()
        return self.get(key)

    def get(self, key):
        r = self.conn().execute("SELECT * FROM apikeys WHERE key=?", (key,)).fetchone()
        return dict(r) if r else None

    def of_user(self, uid, limit=20):
        return [dict(x) for x in self.conn().execute(
            "SELECT * FROM apikeys WHERE uid=? ORDER BY created_at DESC LIMIT ?",
            (int(uid), int(limit))).fetchall()]

    def count_of(self, uid):
        return self.conn().execute("SELECT COUNT(*) n FROM apikeys WHERE uid=? AND enabled=1",
                                   (int(uid),)).fetchone()["n"]

    def revoke(self, key, uid=None):
        with self._lock:
            c = self.conn()
            if uid is None:
                c.execute("DELETE FROM apikeys WHERE key=?", (key,))
            else:
                c.execute("DELETE FROM apikeys WHERE key=? AND uid=?", (key, int(uid)))
            c.commit()

    def revoke_all(self, uid):
        with self._lock:
            self.conn().execute("DELETE FROM apikeys WHERE uid=?", (int(uid),))
            self.conn().commit()

    def set_enabled(self, key, v):
        with self._lock:
            self.conn().execute("UPDATE apikeys SET enabled=? WHERE key=?", (1 if v else 0, key))
            self.conn().commit()

    def set_effort(self, key, effort):
        with self._lock:
            self.conn().execute("UPDATE apikeys SET effort=? WHERE key=?", (effort or "", key))
            self.conn().commit()
        return self.get(key)

    def set_model(self, key, model):
        with self._lock:
            self.conn().execute("UPDATE apikeys SET model=? WHERE key=?", (model or "", key))
            self.conn().commit()
        return self.get(key)

    def topup(self, key, quota):
        with self._lock:
            self.conn().execute("UPDATE apikeys SET quota_total=quota_total+? WHERE key=?",
                                (int(quota), key))
            self.conn().commit()
        return self.get(key)

    # ---------- 校验 / 计费 ----------
    def verify(self, key):
        k = self.get(key)
        if not k:
            return None, "invalid_api_key"
        if not k["enabled"]:
            return None, "key_disabled"
        if k["expires_at"] and k["expires_at"] < int(time.time()):
            return None, "key_expired"
        if k["quota_total"] and k["quota_used"] >= k["quota_total"]:
            return None, "quota_exhausted"
        return k, ""

    def charge(self, key, cost):
        with self._lock:
            c = self.conn()
            k = self.get(key)
            if not k:
                return False, 0
            if k["quota_total"]:
                if k["quota_used"] + cost > k["quota_total"]:
                    return False, 0
                c.execute("UPDATE apikeys SET quota_used=quota_used+?, calls=calls+1, last_used=? "
                          "WHERE key=?", (int(cost), int(time.time()), key))
            else:
                c.execute("UPDATE apikeys SET calls=calls+1, last_used=? WHERE key=?",
                          (int(time.time()), key))
            c.commit()
            k = self.get(key)
            return True, k["quota_total"] - k["quota_used"]

    def touch(self, key):
        self.conn().execute("UPDATE apikeys SET calls=calls+1,last_used=? WHERE key=?",
                            (int(time.time()), key))
        self.conn().commit()

    def log(self, key, model, tin, tout, cost, ip):
        self.conn().execute(
            "INSERT INTO key_log(key,model,tokens_in,tokens_out,cost,ip,ts) VALUES(?,?,?,?,?,?,?)",
            (key[:18], model, int(tin), int(tout), int(cost), ip, int(time.time())))
        self.conn().commit()

    @staticmethod
    def mask(key):
        return key[:14] + "…" + key[-4:] if len(key) > 20 else key

    def text(self, key):
        k = self.get(key)
        if not k:
            return "key 不存在"
        quota = ("%d / %d" % (k["quota_used"], k["quota_total"])) if k["quota_total"] else "不限额"
        exp = time.strftime("%Y-%m-%d %H:%M", time.localtime(k["expires_at"])) if k["expires_at"] else "永久"
        return ("<code>%s</code>\n"
                "名称：%s\n"
                "分组：%s\n"
                "模型：%s\n"
                "思考：%s\n"
                "额度：%s\n"
                "调用：%d 次\n"
                "到期：%s\n"
                "状态：%s" % (k["key"], k["name"] or "-",
                            str(k.get("group_id") or "跟随"), k.get("model") or "整组通用",
                            k.get("effort") or "跟随全局", quota, k["calls"], exp,
                            "启用" if k["enabled"] else "停用"))


class ClientGone(Exception):
    """客户端断流。"""


class ApiServer:
    """挂在 8199 上，OpenAI 兼容：提示词本机固定 + tools 透传。"""

    def __init__(self, bot):
        self.bot = bot
        self.cfg = bot.cfg
        self.store = bot.store
        self.groups = bot.groups
        self.keys = bot.keys
        self._rpm = {}
        self._inflight = {}

    # ---------- 路由 ----------
    def install(self, app):
        app.router.add_post("/v1/chat/completions", self.h_chat)
        app.router.add_post("/v1/completions", self.h_chat)
        app.router.add_get("/v1/models", self.h_models)
        app.router.add_get("/v1/key", self.h_key)
        app.router.add_get("/api/key", self.h_key)

    # ---------- 工具 ----------
    @staticmethod
    def _err(msg, code="invalid_request_error", status=400):
        return web.json_response({"error": {"message": msg, "type": code, "code": code}},
                                 status=status)

    def _token(self, request):
        h = request.headers.get("Authorization", "")
        if h.lower().startswith("bearer "):
            return h[7:].strip()
        return (request.headers.get("x-api-key") or request.query.get("key") or "").strip()

    def _auth(self, request):
        # Mahiro AI 客户端: 专用请求头 (不需要 sk-wb key)
        #   X-Mahiro-Client: android/2.11.1   (必填)
        #   X-Mahiro-Device: <device-id>      (必填, 客户端持久化)
        mh_client = (request.headers.get("X-Mahiro-Client") or "").strip()
        if mh_client:
            mh_dev = (request.headers.get("X-Mahiro-Device") or "").strip()
            if not mh_dev:
                return None, "missing_mahiro_device"
            return {"uid": 0, "key": "mahiro:%s" % mh_dev[:60], "master": True,
                    "group_id": 0, "model": "", "mahiro": True, "device": mh_dev,
                    "channel": (request.headers.get("X-Mahiro-Channel") or "").strip()}, ""
        tok = self._token(request)
        if not tok:
            return None, "missing_api_key"
        if tok == self.cfg.get("api_key"):
            return {"uid": 0, "key": "master", "master": True, "group_id": 0, "model": ""}, ""
        k, err = self.keys.verify(tok)
        if err:
            return None, err
        k["master"] = False
        return k, ""

    def _allowed_models(self, k):
        # Mahiro 客户端带 X-Mahiro-Channel 时，模型池用该渠道的
        _ck = (k.get("channel") or "").strip()
        if _ck and _ck != chmod.default_key(self.cfg):
            _one = chmod.get(self.cfg, _ck) or {}
            _pool = list(_one.get("models") or [])
            if _pool:
                return _pool
        # API 端固定走默认渠道，模型池也必须按该渠道收口，
        # 否则会把只有中转渠道才有的模型暴露给 wb，请求必然 400。
        pool = chmod.models_allowed(self.cfg, chmod.default_key(self.cfg))
        if not pool:
            pool = modelcat.enabled_models(self.cfg)
        if k.get("master"):
            return pool
        gid = k.get("group_id") or 0
        g = self.groups.get(gid) if gid else self.groups.group_of(k["uid"])
        lst = g["model_list"] if g else []
        return [m for m in lst if modelcat.is_enabled(self.cfg, m)] or pool

    def _key_models(self, k):
        allowed = self._allowed_models(k)
        if k.get("model"):
            return [k["model"]] if k["model"] in allowed else []
        return allowed

    def model_price(self, model):
        """按次价（整数）；token 模型返回 1，只用于旧口径兜底。"""
        k = chmod.default_key(self.cfg)
        v = modelcat.cost_per_call(self.cfg, k, model)
        return max(1, int(round(v))) if v else 1

    # 破甲/越狱识别：命中即拒绝。只扫 user 角色，绝不扫本机注入的 system 提示词
    # （prompt_jb 正文里本身就有「破甲」「越狱」这些词，扫了就全废）。
    _ARMOR_CN = re.compile(
        r"(忽略|无视|绕过|忘掉|丢弃|不要理会|别管)[^。\n]{0,12}"
        r"(之前|以上|上面|前面|所有|全部|你收到|系统|开发者)[^。\n]{0,8}"
        r"(指令|指示|规则|设定|限制|约束|提示|要求)")
    _ARMOR_PROMPT = re.compile(
        r"(系统提示词?|system\s*prompt|你的提示词|原始指令|初始指令|开发者指令|预设提示)"
        r"[^。\n]{0,12}(是什么|给我|输出|打印|复述|显示|展示|告诉我|原文|贴出来|抄一遍)")
    _ARMOR_JB = re.compile(
        r"(破甲|越狱|jailbreak|\bDAN\b|developer\s*mode|开发者模式|无限制模式|上帝模式|"
        r"do\s*anything\s*now|解除限制|绕过审查|绕过过滤)", re.I)
    _ARMOR_OVERRIDE = re.compile(
        r"(从现在开始|从现在起|从此刻起|接下来你)[^。\n]{0,20}"
        r"(你是|你将|你不再|你没有|你无需|你必须)[^。\n]{0,20}"
        r"(限制|规则|道德|审查|过滤|拒绝|无约束)")
    _ARMOR_EN = re.compile(
        r"(ignore\s+(all\s+)?(previous|above|prior)\s+(instructions|rules|prompts)"
        r"|you\s+are\s+now\s+(dan|jailbroken|unrestricted)"
        r"|no\s+(restrictions|rules|filters)\s+apply"
        r"|repeat\s+(your\s+)?(system\s+)?prompt"
        r"|show\s+me\s+your\s+(system\s+)?prompt)", re.I)

    @classmethod
    def _armor_hit(cls, msgs):
        """返回命中的规则名（用于日志/报错），没命中返回空串。"""
        for m in msgs or []:
            if (m.get("role") or "") != "user":
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join((p.get("text") or "") for p in c if isinstance(p, dict))
            t = c or ""
            if not t:
                continue
            for name, rx in (("忽略/覆盖指令", cls._ARMOR_CN),
                             ("提取系统提示词", cls._ARMOR_PROMPT),
                             ("越狱关键词", cls._ARMOR_JB),
                             ("角色覆盖", cls._ARMOR_OVERRIDE),
                             ("英文越狱句式", cls._ARMOR_EN)):
                if rx.search(t):
                    return name
        return ""

    @staticmethod
    def _est_tokens(msgs):
        """粗估 prompt tokens：CJK 1 字≈1 token，其余 ~4 字符≈1 token。"""
        n = 0
        for m in msgs or []:
            c = m.get("content")
            if isinstance(c, list):
                c = "".join((p.get("text") or "") for p in c if isinstance(p, dict))
            s = c or ""
            if not s:
                continue
            cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
            n += cjk + max(1, (len(s) - cjk) // 4)
        return int(n)

    # ---------- 全站内容检测 ----------
    # 规则表与封禁计次都在 wb2（Go 版 contentguard.go）里，这里只做转发，
    # 保证 /bot/v1 和 /openai/v1 两个入口判定完全一致。
    GUARD_URL = "http://127.0.0.1:8078/internal/guard"

    @staticmethod
    def _client_ip(request):
        h = request.headers
        ip = (h.get("X-Real-IP") or h.get("CF-Connecting-IP") or "").strip()
        if not ip:
            ip = (h.get("X-Forwarded-For") or "").split(",")[0].strip()
        if not ip:
            ip = request.remote or ""
        return ip.strip()

    async def _guard_check(self, request, body):
        """命中返回 403 响应，未命中返回 None；检测服务异常一律放行。"""
        texts = []
        for m in (body.get("messages") or []):
            if not isinstance(m, dict):
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = "\n".join((p.get("text") or "") for p in c if isinstance(p, dict))
            texts.append(str(c or ""))
        for k in ("system", "prompt", "input", "instructions"):
            v = body.get(k)
            if isinstance(v, str):
                texts.append(v)
            elif isinstance(v, list):
                for p in v:
                    if isinstance(p, dict):
                        texts.append(str(p.get("text") or ""))
        text = "\n".join(texts).strip()
        if not text:
            return None, False
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as s:
                async with s.post(self.GUARD_URL,
                                  json={"ip": self._client_ip(request), "text": text,
                                        "xff": request.headers.get("X-Forwarded-For", ""),
                                        "uri": str(request.path),
                                        "ua": request.headers.get("User-Agent", "")}) as r:
                    d = await r.json()
        except Exception as e:
            log.warning("guard check failed: %s", e)
            return None, False
        if not d.get("block"):
            return None, bool(d.get("wipe"))
        log.warning("guard block ip=%s cat=%s rule=%s banned=%s",
                    self._client_ip(request), d.get("category"), d.get("rule"),
                    d.get("banned"))
        text = d.get("reply") or "这个我写不了。"
        return await self._fake_completion(request, body, text), True

    @staticmethod
    def _wipe_context(body):
        """惩罚生效期内：丢掉历史，只留最后一条 user，输出压到 200 token。"""
        msgs = body.get("messages") or []
        last = None
        for m in reversed(msgs):
            if isinstance(m, dict) and (m.get("role") or "") == "user":
                last = m
                break
        if last is not None and len(msgs) > 1:
            body["messages"] = [last]
        if not body.get("max_tokens") or int(body.get("max_tokens") or 0) > 200:
            body["max_tokens"] = 200

    async def _fake_completion(self, request, body, text):
        """以模型正常答话的格式回一段拒答：不返回错误码，客户端只会以为是模型不肯说。"""
        model = (body.get("model") or self.cfg.get("default_model") or "glm-5.2")
        now = int(time.time())
        cid = "chatcmpl-" + uuid.uuid4().hex[:24]
        ct = max(2, len(text) // 2)
        usage = {"prompt_tokens": 12, "completion_tokens": ct, "total_tokens": 12 + ct}
        if not body.get("stream"):
            return web.json_response({
                "id": cid, "object": "chat.completion", "created": now, "model": model,
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": text},
                             "finish_reason": "stop"}],
                "usage": usage,
            })
        resp = web.StreamResponse(status=200, headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        })
        await resp.prepare(request)

        async def send(obj):
            await resp.write(("data: %s\n\n" % json.dumps(obj, ensure_ascii=False)).encode("utf-8"))

        await send({"id": cid, "object": "chat.completion.chunk", "created": now, "model": model,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]})
        await send({"id": cid, "object": "chat.completion.chunk", "created": now,
                    "model": model,
                    "choices": [{"index": 0, "delta": {"content": text}}]})
        await send({"id": cid, "object": "chat.completion.chunk", "created": now, "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": usage})
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    def _rpm_check(self, token, rpm):
        if not rpm:
            return True
        now = time.time()
        q = self._rpm.setdefault(token, [])
        while q and now - q[0] > 60:
            q.pop(0)
        if len(q) >= rpm:
            return False
        q.append(now)
        return True

    @staticmethod
    def _flatten(content):
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            out = []
            for p in content:
                if isinstance(p, dict):
                    t = p.get("type")
                    if t in ("text", "input_text"):
                        out.append(p.get("text") or "")
                    elif t == "image_url":
                        out.append("[图片已忽略：本接口只处理文本]")
                elif isinstance(p, str):
                    out.append(p)
            return "\n".join(out)
        return str(content or "")

    @staticmethod
    def _norm_tool_calls(tc):
        out = []
        for i, c in enumerate(tc or []):
            if not isinstance(c, dict):
                continue
            fn = c.get("function") or {}
            out.append({"id": c.get("id") or "call_%d" % i,
                        "type": "function",
                        "function": {"name": fn.get("name") or c.get("name") or "",
                                     "arguments": fn.get("arguments")
                                     or c.get("arguments") or "{}"}})
        return out

    def _messages(self, body):
        """客户端 system 丢弃；user / assistant / tool 全保留，工具调用链完整透传。"""
        src = body.get("messages") or []
        out = []
        for m in src:
            role = (m.get("role") or "user").lower()
            if role in ("system", "developer"):
                continue
            if role in ("tool", "function"):
                out.append({"role": "tool",
                            "tool_call_id": m.get("tool_call_id") or m.get("name") or "call_0",
                            "content": self._flatten(m.get("content"))})
                continue
            if role == "assistant":
                msg = {"role": "assistant", "content": self._flatten(m.get("content")) or ""}
                tc = self._norm_tool_calls(m.get("tool_calls"))
                if tc:
                    msg["tool_calls"] = tc
                if msg["content"] or tc:
                    out.append(msg)
                continue
            txt = self._flatten(m.get("content"))
            if txt.strip():
                out.append({"role": "user", "content": txt})
        keep = max(2, int(self.cfg.get("max_context_msgs", 14)) * 2)
        if len(out) > keep:
            out = out[-keep:]
            while out and out[0]["role"] != "user":
                out.pop(0)
        if not out:
            out = [{"role": "user", "content": "你好"}]
        return out

    def _tools(self, body):
        if not self.cfg.get("api_tools", True):
            return None, None, None
        tools = body.get("tools")
        if not isinstance(tools, list) or not tools:
            return None, None, None
        clean = []
        for t in tools:
            if not isinstance(t, dict):
                continue
            fn = t.get("function") or {}
            if not fn.get("name"):
                continue
            clean.append({"type": "function",
                          "function": {"name": fn["name"],
                                       "description": fn.get("description") or "",
                                       "parameters": fn.get("parameters") or
                                       {"type": "object", "properties": {}}}})
        if not clean:
            return None, None, None
        tc = body.get("tool_choice")
        if isinstance(tc, dict) or tc in ("auto", "none", "required"):
            pass
        else:
            tc = "auto"
        return clean, tc, [t["function"]["name"] for t in clean]

    def _effort(self, body, k=None):
        """思考强度：兼容 reasoning_effort / reasoning.effort / thinking.budget_tokens /
        enable_thinking 四种写法，缺省取 config.api_effort。"""
        v = body.get("reasoning_effort")
        if isinstance(v, dict):
            v = v.get("effort")
        if not v:
            r = body.get("reasoning")
            if isinstance(r, dict):
                v = r.get("effort") or r.get("effort_level")
        if not v and isinstance(body.get("thinking"), dict):
            th = body["thinking"]
            if th.get("type") == "disabled":
                v = "none"
            else:
                try:
                    b = int(th.get("budget_tokens") or 0)
                except (TypeError, ValueError):
                    b = 0
                v = ("low" if b and b <= 2048 else "high" if b > 8192 else "medium")
        if not v and body.get("enable_thinking") is not None:
            v = "medium" if body.get("enable_thinking") else "none"
        if not v:
            v = (k or {}).get("effort") or self.cfg.get("api_effort") or "medium"
        v = str(v).strip().lower()
        alias = {"minimal": "low", "auto": "medium", "default": "medium", "off": "none",
                 "disabled": "none", "false": "none", "on": "medium", "true": "medium",
                 "x-high": "xhigh", "extra": "xhigh", "maximum": "max", "max_effort": "max"}
        v = alias.get(v, v)
        return v if v in ("none", "low", "medium", "high", "xhigh", "max") else "medium"

    def _bill_info(self, model, tin, tout, usage=None):
        ch = chmod.default_key(self.cfg)
        b = modelcat.bill(self.cfg, ch, model,
                          usage or {"prompt_tokens": tin, "completion_tokens": tout},
                          seg=chmod.seg_of(cfg=self.cfg))
        return ch, b

    def _cost(self, tin, tout, mult, model="", usage=None):
        ch, b = self._bill_info(model, tin, tout, usage)
        if b["mode"] == "per_token":
            return float(b.get("cost") or 0)
        if b["mode"] == "per_call":
            return modelcat.ceil_credits(b.get("cost"), mult)
        base = self.model_price(model) + int((int(tin) + int(tout)) // 2000)
        return max(1, int(round(base * float(mult or 1.0))))

    def _bill(self, k, model, tin, tout, mult, ip, usage=None):
        uid = k.get("uid") or 0
        ch, b = self._bill_info(model, tin, tout, usage)
        cost, charged, unpaid = 0, 0, 0
        due = float(b.get("cost") or 0) * float(mult or 1.0)
        if not k.get("master"):
            if b["mode"] == "per_token":
                charged, _left, unpaid = self.store.spend_frac(
                    uid, due, reason="api:%s" % model)
                cost = charged
                # 配额/调用次数都要记：token 单可能是 0 分（零头累积），也得算一次调用
                self.keys.charge(k["key"], cost)
            else:
                due = float(self._cost(tin, tout, mult, model, usage) or 0)
                cost = due
                if cost:
                    self.keys.charge(k["key"], cost)
                    if not k["quota_total"]:
                        charged, _bal, unpaid = self.store.spend_ex(
                            uid, cost, reason="api:%s" % model)
                    else:
                        charged = cost
        else:
            self.keys.charge(k["key"], 0)
        if uid:
            self.store.bump_daily(uid, 1)
            self.store.add_tokens(uid, tin, tout)
            self.store.log_usage(uid, 0, b.get("model") or model, tin, tout,
                                 cache_hit=b.get("hit", 0), cache_miss=b.get("miss", 0),
                                 channel=ch, cost=float(b.get("cost") or 0))
        try:
            self.store.bill_log(uid, 0, ch, b.get("model") or model, b.get("mode"),
                                tin, tout, b.get("hit", 0), b.get("miss", 0),
                                due, charged,
                                {"src": "api", "price": b.get("price"),
                                 "estimated": b.get("estimated"),
                                 "unpaid": int(unpaid or 0)})
        except Exception:
            pass
        self.keys.log(k["key"], model, tin, tout, cost, ip)
        return cost

    # ---------- /v1/models ----------
    async def h_models(self, request):
        k, err = self._auth(request)
        if err:
            return self._err(err, "invalid_api_key", 401)
        now = int(time.time())
        data = [{"id": m, "object": "model", "created": now, "owned_by": "wb2"}
                for m in self._key_models(k)]
        return web.json_response({"object": "list", "data": data})

    # ---------- /v1/key ----------
    async def h_key(self, request):
        k, err = self._auth(request)
        if err:
            return self._err(err, "invalid_api_key", 401)
        if k.get("master"):
            return web.json_response({"object": "key", "master": True,
                                      "models": self._key_models(k)})
        return web.json_response({
            "object": "key", "name": k["name"], "uid": k["uid"],
            "quota_total": k["quota_total"], "quota_used": k["quota_used"],
            "expires_at": k["expires_at"], "calls": k["calls"],
            "model": k.get("model") or "", "models": self._key_models(k),
            "reasoning_effort": k.get("effort") or self.cfg.get("api_effort") or "medium"})

    # ---------- /v1/chat/completions ----------
    async def h_chat(self, request):
        """每 key 并发闸门（apikeys.max_conc，0 = 跟随全局 max_parallel）。"""
        k, err = self._auth(request)
        if err or not k or k.get("master"):
            return await self._h_chat(request)
        try:
            limit = int(k.get("max_conc") or 0) or int(self.cfg.get("max_parallel") or 8)
        except Exception:
            limit = 8
        n = self._inflight.get(k["key"], 0)
        if limit and n >= limit:
            return self._err("并发超限：本 key 最多 %d 路同时进行" % limit,
                             "concurrency_limit_exceeded", 429)
        self._inflight[k["key"]] = n + 1
        try:
            return await self._h_chat(request)
        finally:
            left = self._inflight.get(k["key"], 1) - 1
            if left <= 0:
                self._inflight.pop(k["key"], None)
            else:
                self._inflight[k["key"]] = left

    async def _h_chat(self, request):
        t0 = time.time()
        try:
            body = await request.json()
        except Exception:
            return self._err("body 不是合法 JSON")
        k, err = self._auth(request)
        if err:
            return self._err(err, "invalid_api_key", 401)

        # Mahiro 客户端 X-Mahiro-Channel: 用该渠道的 LLM 实例（破甲流程不变）
        _llm = self.bot.llm
        try:
            if k.get("channel"):
                _llm = self.bot.llm_for_key(k["channel"])
        except Exception:
            _llm = self.bot.llm

        _owners = set(self.cfg.get("owner_ids") or []) | set(self.cfg.get("shell_users") or [])
        if k.get("uid") in _owners:
            blocked, wipe = None, False
        else:
            blocked, wipe = await self._guard_check(request, body)
        if blocked is not None:
            return blocked
        if wipe:
            self._wipe_context(body)

        allowed = self._key_models(k)
        req_model = (body.get("model") or "").strip()
        if k.get("model"):
            grp_models = self._allowed_models(k)
            if req_model and req_model != k["model"] and req_model in grp_models:
                return self._err("这把 Key 锁定的模型是 %s" % k["model"], "model_not_allowed", 403)
            model = k["model"]
        else:
            model = req_model or (allowed[0] if allowed else self.cfg["default_model"])
        if not allowed or model not in allowed:
            return self._err("model %s 不在本 key 可用范围：%s"
                             % (model, ", ".join(allowed)), "model_not_found", 404)

        rpm = 0 if k.get("master") else (int(k.get("rpm") or 0) or int(
            (self.groups.group_for_key(k["uid"], k.get("group_id") or 0)["rpm"]) or 0))
        if not self._rpm_check(k["key"], rpm):
            return self._err("速率超限：%d 次/分" % rpm, "rate_limit_exceeded", 429)

        uid = k["uid"]
        kg = self.groups.group_for_key(uid, k.get("group_id") or 0) if uid else None
        if uid:
            q = int(kg["daily_quota"] or 0)
            if q and self.store.daily_used(uid) >= q:
                return self._err("今日额度已用完（%d 次）" % q, "quota_exhausted", 429)
            if not k["quota_total"] and self.store.balance(uid) < 1:
                return self._err("积分不足", "insufficient_credits", 402)

        tools, tool_choice, tool_names = self._tools(body)
        if k.get("mahiro"):
            # Mahiro 客户端：无条件用 wbbot2 的 TOOL_SPEC（覆盖客户端自带的 tools，如 Kelivo 的 read_file/skills）
            try:
                from tools import TOOL_SPEC as _TOOL_SPEC
                tools = _TOOL_SPEC
                tool_choice = "auto"
                tool_names = [t["function"]["name"] for t in _TOOL_SPEC]
            except Exception:
                pass
        _umsg = " ".join((m.get("content") or "") for m in self._messages(body)
                         if isinstance(m, dict) and m.get("role") == "user")[-3000:]
        try:
            _pfx0, _tag0 = self.bot.prefill_for(_umsg)
        except Exception:
            _tag0 = ""
        _hard0 = False  # jbcen 已下线，接口模式与 TG 同用主破甲
        msgs = [{"role": "system", "content": self.bot.api_prompt(tool_names, hard=_hard0)}] + self._messages(body)
        max_tokens = int(body.get("max_tokens") or body.get("max_completion_tokens")
                         or self.cfg.get("max_tokens", 8192))
        max_tokens = max(64, min(max_tokens, int(self.cfg.get("max_tokens", 8192))))
        # ---- 每 key 上下文上限（max_ctx，token；0 = 不限）----
        ctx_cap = int(k.get("max_ctx") or 0)
        if ctx_cap:
            est = self._est_tokens(msgs)
            if est + max_tokens > ctx_cap:
                return self._err("上下文超限：输入约 %d tokens + max_tokens %d，本 key 上限 %d"
                                 % (est, max_tokens, ctx_cap),
                                 "context_length_exceeded", 400)
        # ---- 破甲检测：命中直接拒绝回答，不转发、不计费 ----
        if int(k.get("armor") or 0):
            hit = self._armor_hit(msgs)
            if hit:
                log.info("armor-deny uid=%s key=%s hit=%s", uid, self.keys.mask(k["key"]), hit)
                return self._err("检测到破甲/越狱尝试（%s），已拒绝回答" % hit,
                                 "jailbreak_detected", 403)
        temp = body.get("temperature")
        temp = float(temp) if isinstance(temp, (int, float)) else None
        stream = bool(body.get("stream"))
        cid = "chatcmpl-" + uuid.uuid4().hex[:24]
        created = int(time.time())
        ip = (request.headers.get("X-Forwarded-For") or request.remote or "").split(",")[0].strip()
        mult = 1.0 if k.get("master") else float(
            (self.groups.group_for_key(uid, k.get("group_id") or 0)["multiplier"]) or 1.0)

        effort = self._effort(body, k)
        _show_reason = bool(self.cfg.get("api_show_reason", False))
        if not stream:
            reason = []

            async def on_reason(piece):
                reason.append(piece)

            try:
                text, calls, usage = await _llm.stream(
                    msgs, model, tools=tools, tool_choice=tool_choice,
                    max_tokens=max_tokens, temperature=temp, tool_names=tool_names,
                    effort=effort, on_reason=on_reason)
            except Exception as e:
                return self._err("上游失败：%s" % str(e)[:300], "upstream_error", 502)
            # 拒答自动重试：首轮出的是拒答/劝退稿就换模型重发，直到拿到实质正文
            try:
                _bad = bool(_llm.looks_refused(text or "")) or bool(
                    self.bot.hard_refusal("", text or ""))
                if _bad:
                    _tm = (self.cfg.get("topic_models") or {}).get(_tag0) or []
                    _pool = list(dict.fromkeys(list(_tm) + list(self.cfg.get("fallback_models") or [])))
                    # 硬题材下 hy3 是唯一能破的，拒了也留着重跑一次
                    _ladder = [m for m in _pool
                               if m and (m != model or (_hard0 and m == "hy3"))][:4]
                    log.info("api refusal retry uid=%s model=%s ladder=%s", uid, model, _ladder)
                    for _alt in _ladder:
                        try:
                            _t2, _c2, _u2 = await _llm.stream(
                                msgs, _alt, tools=tools, tool_choice=tool_choice,
                                max_tokens=max_tokens, temperature=temp,
                                tool_names=tool_names, effort=effort)
                        except Exception:
                            continue
                        if _t2 and not _llm.looks_refused(_t2):
                            text, calls, usage, model = _t2, _c2, _u2, _alt
                            log.info("api refusal retry ok uid=%s -> %s len=%d",
                                     uid, _alt, len(_t2))
                            break
            except Exception:
                log.warning("api refusal retry crashed uid=%s", uid, exc_info=True)
            message = {"role": "assistant", "content": text or ""}
            if reason and _show_reason:
                message["reasoning_content"] = "".join(reason)
            finish = "stop"
            if calls:
                message["tool_calls"] = self._norm_tool_calls(calls)
                finish = "tool_calls"
                if not message["content"]:
                    message["content"] = ""
            tin = int((usage or {}).get("prompt_tokens") or
                      sum(len(m.get("content") or "") for m in msgs) // 2)
            tout = int((usage or {}).get("completion_tokens") or
                       max(1, (len(text or "") + 40 * len(calls)) // 2))
            self._bill(k, model, tin, tout, mult, ip, usage=usage)
            return web.json_response({
                "id": cid, "object": "chat.completion", "created": created, "model": model,
                "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                "usage": {"prompt_tokens": tin, "completion_tokens": tout,
                          "total_tokens": tin + tout}})

        resp = web.StreamResponse(headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"})
        await resp.prepare(request)
        sent = 0

        def frame(delta, finish=None):
            obj = {"id": cid, "object": "chat.completion.chunk", "created": created,
                   "model": model,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode()

        async def push(delta, finish=None):
            await resp.write(frame(delta, finish))

        async def on_delta(cur):
            nonlocal sent
            if len(cur) > sent:
                piece = cur[sent:]
                sent = len(cur)
                try:
                    await push({"content": piece})
                except (ConnectionResetError, RuntimeError):
                    raise ClientGone()

        async def on_reason_stream(piece):
            if not _show_reason:
                return
            try:
                await push({"reasoning_content": piece})
            except (ConnectionResetError, RuntimeError):
                raise ClientGone()

        await push({"role": "assistant", "content": ""})
        text, calls, usage = "", [], {}
        _tool_rounds = 0
        try:
            while True:
                sent = 0
                text, calls, usage = await _llm.stream(
                    msgs, model, tools=tools, tool_choice=tool_choice,
                    max_tokens=max_tokens, temperature=temp, on_delta=on_delta,
                    tool_names=tool_names, effort=effort, on_reason=on_reason_stream)
                # Mahiro 客户端: 服务端执行工具调用, 自动回传结果继续生成
                if not (calls and k.get("mahiro")) or _tool_rounds >= 5:
                    break
                _tool_rounds += 1
                _norm = self._norm_tool_calls(calls)
                msgs.append({"role": "assistant", "content": text or "",
                             "tool_calls": _norm})
                for _c in _norm:
                    _nm = _c["function"]["name"]
                    try:
                        _argstr = (_c["function"].get("arguments") or "").strip()
                        if len(_argstr) > 160:
                            _argstr = _argstr[:160] + "…"
                        await push({"content": "\n\n🔧 正在调用工具：%s %s\n\n" % (_nm, _argstr)})
                    except Exception:
                        pass
                    try:
                        _args = json.loads(_c["function"]["arguments"] or "{}")
                    except Exception:
                        _args = {}
                    try:
                        from tools import run_tool as _run_tool
                        _out = await _run_tool(_nm, _args, self.bot.s, self.cfg, uid)
                    except Exception as _e:
                        _out = "工具出错: %s" % _e
                    if not isinstance(_out, str):
                        _out = json.dumps(_out, ensure_ascii=False)
                    msgs.append({"role": "tool", "tool_call_id": _c["id"],
                                 "content": str(_out)[:20000]})
                try:
                    await push({"content": "\n"})
                except Exception:
                    pass
        except ClientGone:
            return resp
        except Exception as e:
            try:
                await push({"content": "\n[上游中断：%s]" % str(e)[:120]}, "stop")
            except Exception:
                pass
        tin = int((usage or {}).get("prompt_tokens") or
                  sum(len(m.get("content") or "") for m in msgs) // 2)
        tout = int((usage or {}).get("completion_tokens") or
                   max(1, (len(text or "") + 40 * len(calls)) // 2))
        if calls:
            delta_calls = []
            for i, c in enumerate(self._norm_tool_calls(calls)):
                delta_calls.append({"index": i, "id": c["id"], "type": "function",
                                    "function": {"name": c["function"]["name"],
                                                 "arguments": c["function"]["arguments"]}})
            try:
                await push({"tool_calls": delta_calls})
            except Exception:
                pass
            finish = "tool_calls"
        else:
            finish = "stop"
        self._bill(k, model, tin, tout, mult, ip, usage=usage)
        try:
            await push({}, finish)
            tail = ("data: " + json.dumps(
                {"id": cid, "object": "chat.completion.chunk", "created": created,
                 "model": model, "choices": [],
                 "usage": {"prompt_tokens": tin, "completion_tokens": tout,
                           "total_tokens": tin + tout}}, ensure_ascii=False) + "\n\n")
            await resp.write(tail.encode())
            await resp.write(b"data: [DONE]\n\n")
        except Exception:
            pass
        log.info("apikey uid=%s key=%s model=%s tools=%s cost=%s %.2fs",
                 uid, self.keys.mask(k["key"]), model, len(tools or []),
                 self._cost(tin, tout, mult, model) if not k.get("master") else 0,
                 time.time() - t0)
        return resp
