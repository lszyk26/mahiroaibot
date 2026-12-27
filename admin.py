#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""真寻 AI ｜ 管理端机器人（独立进程，与聊天机器人共用 bot.db）

原则：
- 全中文：状态、时间、单位、提示，一个英文单词都不上屏。
- 全按钮：所有功能点得出来，命令只是给手快的人留的快捷方式。
- 只认白名单 UID（config.admin_bot.owner_ids，缺省回落 config.owner_ids）。
- 写库统一走 storage，与聊天端同一套幂等（mark_paid / mark_expired）。
"""
import asyncio
import hashlib
import html
import json
import logging
import os
import random
import secrets
import shutil
import socket
import subprocess
import sys
import time

import aiohttp

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import pay                                        # noqa: E402
import storage
import tickets as tkmod                                    # noqa: E402
import invite as invitemod                        # noqa: E402
from prompthub import PromptHub, EDITABLE as PROMPT_EDITABLE, EXPLAIN as PROMPT_EXPLAIN  # noqa: E402
from chanpool import ChanPoolMixin                # noqa: E402
import modelcat                                   # noqa: E402
import configstore                                # noqa: E402
import branding                                   # noqa: E402
import timebase as tb                             # noqa: E402

log = logging.getLogger("admin")
CFG_PATH = os.path.join(BASE, "config.json")

STATE_CN = {"active": "运行中", "reloading": "重载中", "inactive": "已停止",
            "failed": "异常", "activating": "启动中", "deactivating": "停止中",
            "unknown": "未知", "enabled": "开机自启", "disabled": "未设置自启"}
ORDER_CN = {"paid": "已支付", "pending": "待支付", "expired": "已关闭"}
CAST_SCOPE_CN = {"all": "全部用户", "active": "近 30 天活跃", "paid": "付过费的用户"}
CAST_KIND_CN = {"text": "纯文本", "doc": "文件", "photo": "图片"}
CAST_STATE_CN = {"pending": "待发送", "running": "发送中", "paused": "已暂停",
                 "done": "已完成", "stopped": "已中止"}
HELP = """<b>管理端 ｜ 用法</b>

全部功能都在 <code>/start</code> 面板的按钮上，点开就用，不用记命令；表格和长文本（提示词、价格）建议点「打开管理台」在网页里改。

面板分十块：运营概览 ｜ 数据看板 ｜ 用户管理 ｜ 订单管理 ｜ 支付与兑换 ｜ 提示词 ｜ 邀请数据 ｜ 服务监控 ｜ 群发通知 ｜ 封禁名单

手快的人可以直接敲：
<code>/u 用户</code>
<code>/credit 用户 +100</code>
<code>/ban 用户</code>
<code>/orders</code>
<code>/order 单号</code>
<code>/fix 单号</code>
<code>/code 积分 数量</code>
<code>/cast 内容</code>（面板里也可直接发图片或文件）
<code>/svc</code>
<code>/log 行数</code>
""" + branding.footer_html()


def cn_uptime():
    try:
        sec = float(open("/proc/uptime").read().split()[0])
    except Exception:
        return "未知"
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    parts = []
    if d:
        parts.append("%d 天" % d)
    if h:
        parts.append("%d 小时" % h)
    if m or not parts:
        parts.append("%d 分钟" % m)
    return " ".join(parts)


def cn_size(n):
    n = int(n or 0)
    if n < 1024:
        return "%d 字节" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / 1048576.0)


def cn_dt(ts):
    if not ts:
        return "—"
    return tb.fmt(int(ts), "%Y-%m-%d %H:%M")


def cn_day(ts):
    if not ts:
        return "—"
    # 历史函数名（cn_day）保留，实现按北京时间
    return tb.fmt(int(ts))


def md_table(head, rows):
    """markdown 表格（rich message 真表格）：表头 + 分隔行 + 数据行。"""
    def _c(x):
        return str(x).replace("|", "｜").replace("\n", " ").strip()
    out = ["| " + " | ".join(_c(x) for x in head) + " |",
           "|" + "|".join(":---" for _ in head) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_c(x) for x in r) + " |")
    return "\n".join(out)


class AdminBot(ChanPoolMixin):
    CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    def __init__(self, cfg):
        self.cfg = cfg
        try:
            self._cfg_mtime_ns = os.stat(CFG_PATH).st_mtime_ns
        except OSError:
            self._cfg_mtime_ns = 0
        a = cfg.get("admin_bot") or {}
        self.token = (a.get("token") or "").strip()
        # 群发必须用聊天机器人的 token：用户是跟聊天机器人建的会话，
        # 拿管理端 token 去发，Telegram 一律回 Bad Request: chat not found。
        self.chat_token = (cfg.get("bot_token") or "").strip()
        # 传输层统一走 config.tg_api_base（与聊天端同一套本地 Bot API）
        self.api_base = (cfg.get("tg_api_base") or "https://api.telegram.org").rstrip("/")
        self.owners = {int(x) for x in (a.get("owner_ids") or cfg.get("owner_ids") or [])}
        self.store = storage.Store(cfg["db"])
        self.tickets = tkmod.Tickets(self.store)
        self.s = None
        self.flood_until = 0.0       # 429 全局冷却截止
        self.last_err = ""           # 最近一次失败原因（给轮询循环判断）
        self._warn_at = {}           # 日志节流
        self.poll_fail = 0           # getUpdates 连续失败次数
        # offset 跟着 Bot API 端点走：本地 API 与官方的 update_id 是两套序列，
        # 混用会把另一套的 id 全判成过期（聊天端 2026-12-03 踩过）。
        _ns = hashlib.sha1(("%s|%s" % (self.api_base, self.token)).encode("utf-8")).hexdigest()[:10]
        self.off_path = os.path.join(os.path.dirname(cfg.get("db") or "/opt/wbbot2/data/bot.db"),
                                     "admin_offset-%s" % _ns)
        self.offset = int(a.get("offset") or 0) or self._load_offset()
        self.me = {}
        self.pending = {}
        self.cast_stop = set()
        self.cast_tasks = {}
        self.phub = PromptHub(self)
        self.invite = invitemod.Invite(self)
        # 网页管理台（Telegram Mini App）：/start 面板的 web_app 按钮用这个地址
        self.web_url = ((cfg.get("admin_web") or {}).get("url")
                        or "https://admin.example.com/").strip()
        self.web_runner = None

    # ------------------------------------------------------------------ 基础
    def q(self, sql, *args):
        return self.store.conn().execute(sql, args)

    def one(self, sql, *args):
        r = self.q(sql, *args).fetchone()
        return (list(r)[0] if r else 0) or 0

    # ------------------------------------------------------------------ 传输
    @property
    def api(self):
        """管理 bot 的 API 根（含 token），始终跟着 self.token 走。"""
        return self.api_base + "/bot" + (self.token or "")

    @property
    def chat_api(self):
        """聊天 bot 的 API 根，群发/通知用。"""
        return self.api_base + "/bot" + (self.chat_token or self.token or "")

    def _load_offset(self):
        legacy = os.path.join(os.path.dirname(self.off_path), "admin_offset")
        try:
            if not os.path.exists(self.off_path) and os.path.exists(legacy):
                shutil.copyfile(legacy, self.off_path)
                os.replace(legacy, legacy + ".legacy")
                log.info("admin offset migrated -> %s", self.off_path)
        except Exception:
            log.warning("admin offset migrate failed", exc_info=True)
        try:
            with open(self.off_path, encoding="utf-8") as f:
                return int(f.read().strip() or 0)
        except Exception:
            return 0

    def _save_offset(self, n):
        """update offset 落盘：重启不重放最后一批回调。"""
        try:
            tmp = self.off_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(str(int(n)))
            os.replace(tmp, self.off_path)
        except Exception as e:
            log.warning("admin offset save failed: %s", e)

    def warn_once(self, key, fmt, *a):
        """同类告警 30 秒内只打一条，避免故障时日志刷屏。"""
        now = time.time()
        if now - self._warn_at.get(key, 0) < 30:
            return
        self._warn_at[key] = now
        log.warning(fmt, *a)

    async def call(self, method, _retry=1, **params):
        """调 Telegram。成功返回 result；失败返回 None，原因写进 self.last_err。

        429 按 retry_after 等一轮再重试一次；其它错误交给轮询循环退避。
        """
        for _try in range(_retry + 1):
            left = self.flood_until - time.time()
            if left > 0:
                await asyncio.sleep(min(left, 20.0) + 0.2)
            try:
                async with self.s.post(self.api + "/" + method, json=params,
                                       timeout=aiohttp.ClientTimeout(total=35)) as r:
                    data = await r.json(content_type=None)
            except Exception as e:
                self.last_err = "网络异常: %s" % str(e)[:160]
                self.warn_once("net:" + method, "tg %s 失败：%s", method, self.last_err)
                return None
            if data.get("ok"):
                return data.get("result")
            desc = str(data.get("description") or "未知错误")
            code = int(data.get("error_code") or 0)
            self.last_err = desc[:200]
            if code == 429 or "retry after" in desc.lower():
                wait = float((data.get("parameters") or {}).get("retry_after") or 3)
                self.flood_until = max(self.flood_until, time.time() + wait)
                self.warn_once("flood", "tg %s 429，等 %.0fs 再试：%s",
                               method, min(wait, 20.0), desc[:80])
                if _try < _retry:
                    await asyncio.sleep(min(wait, 20.0) + 0.2)
                    continue
                return None
            self.warn_once("err:" + method + ":" + desc[:40],
                           "tg %s：%s", method, desc[:160])
            return None
        return None

    async def call_raw(self, method, **params):
        """返回 (result, err)。err 是 Telegram 的 description 原文。"""
        left = self.flood_until - time.time()
        if left > 0:
            await asyncio.sleep(min(left, 20.0) + 0.2)
        url = self.api + "/" + method
        try:
            async with self.s.post(url, json=params,
                                   timeout=aiohttp.ClientTimeout(total=35)) as r:
                data = await r.json(content_type=None)
        except Exception as e:
            return None, "网络异常 %s" % str(e)[:160]
        if not data.get("ok"):
            desc = str(data.get("description") or "未知错误")
            self.last_err = desc[:200]
            if int(data.get("error_code") or 0) == 429 or "retry after" in desc.lower():
                wait = float((data.get("parameters") or {}).get("retry_after") or 3)
                self.flood_until = max(self.flood_until, time.time() + wait)
            return None, self.last_err
        return data.get("result"), ""

    async def chat_call_raw(self, method, **params):
        """用聊天机器人的 token 调 TG，返回 (result, err)。群发专用。"""
        left = self.flood_until - time.time()
        if left > 0:
            await asyncio.sleep(min(left, 20.0) + 0.2)
        url = self.chat_api + "/" + method
        try:
            async with self.s.post(url, json=params,
                                   timeout=aiohttp.ClientTimeout(total=35)) as r:
                data = await r.json(content_type=None)
        except Exception as e:
            return None, "网络异常 %s" % str(e)[:160]
        if not data.get("ok"):
            desc = str(data.get("description") or "未知错误")
            self.last_err = desc[:200]
            if int(data.get("error_code") or 0) == 429 or "retry after" in desc.lower():
                wait = float((data.get("parameters") or {}).get("retry_after") or 3)
                self.flood_until = max(self.flood_until, time.time() + wait)
            return None, self.last_err
        return data.get("result"), ""

    async def send(self, chat_id, text, kb=None, html_mode=True):
        p = {"chat_id": chat_id, "text": text}
        if html_mode:
            p["parse_mode"] = "HTML"
        if kb:
            p["reply_markup"] = kb
        r = await self.call("sendMessage", **p)
        return (r or {}).get("message_id")

    async def edit(self, chat_id, mid, text, kb=None, html_mode=True):
        p = {"chat_id": chat_id, "message_id": mid, "text": text,
             "reply_markup": kb or {"inline_keyboard": []}}
        if html_mode:
            p["parse_mode"] = "HTML"
        return await self.call("editMessageText", **p)

    async def send_rich(self, chat_id, md, kb=None):
        """rich message（真表格 / 真列表）；不支持时退回纯文本。"""
        p = {"chat_id": chat_id, "rich_message": {"markdown": md}}
        if kb:
            p["reply_markup"] = kb
        r = await self.call("sendRichMessage", **p)
        if r is None:
            return await self.send(chat_id, md, kb=kb, html_mode=False)
        return (r or {}).get("message_id")

    async def edit_rich(self, chat_id, mid, md, kb=None):
        p = {"chat_id": chat_id, "message_id": mid,
             "rich_message": {"markdown": md},
             "reply_markup": kb or {"inline_keyboard": []}}
        r = await self.call("editMessageText", **p)
        if r is None:
            return await self.edit(chat_id, mid, md, kb=kb, html_mode=False)
        return r

    async def answer(self, cq, text="｜"):
        await self.call("answerCallbackQuery", callback_query_id=cq["id"], text=text)

    # ------------------------------------------------------------------ 键盘
    @staticmethod
    def kb(rows):
        return {"inline_keyboard": rows}

    def back(self, to="home"):
        return self.kb([[{"text": "返回", "callback_data": "a:" + to}]])

    def main_kb(self):
        return self.kb([
            [{"text": "打开管理台", "web_app": {"url": self.web_url}}],
            [{"text": "运营概览", "callback_data": "a:ov"},
             {"text": "数据看板", "callback_data": "a:board"}],
            [{"text": "用户管理", "callback_data": "ul:0"},
             {"text": "订单管理", "callback_data": "ol:all:0"}],
            [{"text": "支付与兑换", "callback_data": "a:pay"},
             {"text": "提示词", "callback_data": "a:prompt"}],
            [{"text": "模式管理", "callback_data": "a:modes"}],
            [{"text": "邀请数据", "callback_data": "a:inv"},
             {"text": "服务监控", "callback_data": "a:svc"}],
            [{"text": "工单", "callback_data": "tk:l:open:0"},
             {"text": "官转灰度", "callback_data": "g:l"}],
            [{"text": "渠道管理", "callback_data": "ch:l"},
             {"text": "号池管理", "callback_data": "pl:l:all:1"}],
            [{"text": "模型与计费", "callback_data": "a:models"}],
            [{"text": "群发通知", "callback_data": "a:cast"},
             {"text": "封禁名单", "callback_data": "bl:0"}],
            [{"text": "命令速查", "callback_data": "a:help"}],
        ])

    # ------------------------------------------------------------------ 文案
    # ---------------------------------------------------------------- 官转灰度
    def gray_text(self):
        _g = self.cfg.get("official_gray") or {}
        on = bool(_g.get("enabled"))
        uids = [int(x) for x in (_g.get("uids") or [])]
        ready = tkmod and True
        lines = ["<b>官转灰度</b>",
                 "状态：%s" % ("已开启" if on else "已关闭"),
                 "名单：%d 人" % len(uids), ""]
        if not uids:
            lines.append("名单为空。点「添加 UID」把灰度用户放进来。")
        for u in uids:
            row = self.store.get_user(u) or {}
            nm = str((row.get("first_name") or row.get("username") or "") if row else "")[:12]
            lines.append("%d  %s" % (u, nm))
        lines.append("")
        lines.append("名单内用户强制走 official 渠道，名单外按各自选择走 WB。")
        return "\n".join(lines)

    def gray_kb(self):
        return self.kb([
            [{"text": "添加 UID", "callback_data": "g:a"}],
            [{"text": "开关", "callback_data": "g:t"},
             {"text": "清空名单", "callback_data": "g:x"}],
            [{"text": "返回", "callback_data": "a:home"}]])

    async def gray_cb(self, chat_id, uid, cq, sub):
        mid = cq["message"]["message_id"]
        if sub == "l":
            await self.answer(cq, "官转灰度")
            return await self.edit(chat_id, mid, self.gray_text(), kb=self.gray_kb())
        if sub == "a":
            self.pending[uid] = ("gray_add", 0)
            await self.answer(cq, "发 UID")
            return await self.edit(chat_id, mid, "发要灰度的 UID，多个用空格或逗号隔开。",
                                   kb=self.kb([[{"text": "返回", "callback_data": "g:l"}]]))
        if sub == "t":
            _g = self.cfg.setdefault("official_gray", {"enabled": True, "uids": []})
            _g["enabled"] = not bool(_g.get("enabled"))
            self.save_cfg()
            await self.reload_chat()
            await self.answer(cq, "已%s" % ("开启" if _g["enabled"] else "关闭"))
            return await self.edit(chat_id, mid, self.gray_text(), kb=self.gray_kb())
        if sub == "x":
            _g = self.cfg.setdefault("official_gray", {"enabled": True, "uids": []})
            _g["uids"] = []
            self.save_cfg()
            await self.reload_chat()
            await self.answer(cq, "已清空")
            return await self.edit(chat_id, mid, self.gray_text(), kb=self.gray_kb())
        if sub.startswith("d:"):
            _g = self.cfg.setdefault("official_gray", {"enabled": True, "uids": []})
            _g["uids"] = [int(x) for x in (_g.get("uids") or []) if int(x) != int(sub[2:])]
            self.save_cfg()
            await self.reload_chat()
            await self.answer(cq, "已移除")
            return await self.edit(chat_id, mid, self.gray_text(), kb=self.gray_kb())

    # ---------------------------------------------------------------- 工单审核
    async def notify_user(self, uid, text, tid=None):
        """用用户端 bot 发通知：同一 token，用户点按钮才落回用户面板。"""
        tok = self.cfg.get("bot_token")
        if not tok:
            return
        body = {"chat_id": int(uid), "text": text, "parse_mode": "HTML"}
        if tid:
            body["reply_markup"] = {"inline_keyboard": [[
                {"text": "查看工单", "callback_data": "k:view:%d" % int(tid)}]]}
        try:
            left = self.flood_until - time.time()
            if left > 0:
                await asyncio.sleep(min(left, 20.0) + 0.2)
            async with aiohttp.ClientSession() as s:
                async with s.post("%s/bot%s/sendMessage" % (self.api_base, tok),
                                  json=body, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    await r.json(content_type=None)
        except Exception:
            pass

    async def tk_send_media(self, chat_id, md, role=""):
        """用户发的媒体是用户 bot 的 file_id，必须用用户 bot token 转发。"""
        fid = md.get("fid")
        tok = self.cfg.get("bot_token")
        if not fid or not tok:
            return
        t = md.get("t")
        method = {"photo": "sendPhoto", "video": "sendVideo"}.get(t, "sendDocument")
        key = {"photo": "photo", "video": "video"}.get(t, "document")
        body = {"chat_id": int(chat_id), key: fid,
                "caption": ("用户发的 ｜ " + (md.get("name") or ""))[:200]}
        try:
            left = self.flood_until - time.time()
            if left > 0:
                await asyncio.sleep(min(left, 20.0) + 0.2)
            async with aiohttp.ClientSession() as s:
                async with s.post("%s/bot%s/%s" % (self.api_base, tok, method),
                                  json=body, timeout=aiohttp.ClientTimeout(total=60)) as r:
                    await r.json(content_type=None)
        except Exception:
            pass

    def tk_list(self, status="open", page=0):
        per = 6
        rows, total = self.tickets.page(status, page, per)
        c = self.tickets.counts()
        head = ("**工单**\n\n待处理 %d ｜ 处理中 %d ｜ 已解决 %d ｜ 已关闭 %d"
                % (c["open"], c["processing"], c["resolved"], c["closed"]))
        btns = []
        _trows = []
        for r in rows:
            u = self.store.get_user(int(r["uid"])) or {}
            nm = str((u.get("first_name") or u.get("username") or "") if u else "")[:10]
            _trows.append((r["id"], tkmod.status_name(r["status"]), tkmod.tag_name(r["tag"]),
                           tkmod.priority_name(r["priority"]),
                           "%d %s" % (int(r["uid"]), nm),
                           tb.fmt(r["created_at"] or 0)))
            btns.append([{"text": "#%d %s ｜ %s" % (r["id"], tkmod.tag_name(r["tag"]),
                                                   tkmod.status_name(r["status"])),
                          "callback_data": "tk:v:%d" % r["id"]}])
        txt = (head + "\n\n" + md_table(["#", "状态", "标签", "优先级", "用户", "时间"], _trows)
               if _trows else head + "\n\n这一栏是空的。")
        nav = []
        for k, label in (("open", "待处理"), ("processing", "处理中"),
                         ("resolved", "已解决"), ("closed", "已关闭")):
            nav.append({"text": ("[%s]" % label) if k == status else label,
                        "callback_data": "tk:l:%s:0" % k})
        btns.append(nav)
        btns.append([{"text": "返回", "callback_data": "a:home"}])
        return txt, self.kb(btns)

    def tk_detail(self, tid):
        row = self.tickets.get(tid)
        if not row:
            return None, None
        lines = ["<b>工单 #%d</b>" % tid,
                 "状态：%s" % tkmod.status_name(row["status"]),
                 "标签：%s" % tkmod.tag_name(row["tag"]),
                 "优先级：%s" % tkmod.priority_name(row["priority"]),
                 "用户：<code>%d</code>" % int(row["uid"]), ""]
        for m in self.tickets.msgs(tid):
            who = "用户" if m["role"] == "user" else "管理员"
            b = (m["body"] or "").strip()
            lines.append("【%s %s】%s"
                         % (who, tb.fmt(m["created_at"] or 0),
                            b[:600] if b else "（媒体）"))
        btns = []
        if row["status"] != "closed":
            btns.append([{"text": "回复用户", "callback_data": "tk:r:%d" % tid},
                         {"text": "标记已解决", "callback_data": "tk:s:%d" % tid}])
            btns.append([{"text": "关闭工单", "callback_data": "tk:c:%d" % tid}])
        else:
            btns.append([{"text": "重新打开", "callback_data": "tk:o:%d" % tid}])
        btns.append([{"text": "返回列表", "callback_data": "tk:l:open:0"}])
        return "\n".join(lines), self.kb(btns)

    async def tk_cb(self, chat_id, uid, cq, sub):
        mid = cq["message"]["message_id"]
        if sub.startswith("l:"):
            _, status, page = sub.split(":")
            txt, kb = self.tk_list(status, int(page or 0))
            await self.answer(cq, "工单")
            return await self.edit_rich(chat_id, mid, txt, kb=kb)
        if sub.startswith("v:"):
            tid = int(sub[2:])
            txt, kb = self.tk_detail(tid)
            if not txt:
                return await self.answer(cq, "工单不存在")
            await self.answer(cq, "#%d" % tid)
            await self.edit(chat_id, mid, txt, kb=kb)
            row = self.tickets.get(tid)
            for m in self.tickets.msgs(tid):
                for md in self.tickets.media_of(m):
                    await self.tk_send_media(chat_id, md, m["role"])
            return
        if sub.startswith("r:"):
            tid = int(sub[2:])
            self.pending[uid] = ("tk_reply", tid)
            await self.answer(cq, "发回复内容")
            return await self.edit(chat_id, mid,
                                   "工单 #%d：直接发你要回给用户的话，发完自动送出。\n"
                                   "只收文字，图片让用户在用户端发。" % tid,
                                   kb=self.kb([[{"text": "取消", "callback_data": "tk:v:%d" % tid}]]))
        if sub.startswith("s:"):
            tid = int(sub[2:])
            self.tickets.set_status(tid, "resolved", uid)
            await self.answer(cq, "已标记解决")
            await self.notify_user(int((self.tickets.get(tid) or {})["uid"]),
                                   "工单 #%d 已标记解决。还有问题可以继续回复，或新开一单。" % tid, tid)
            txt, kb = self.tk_detail(tid)
            return await self.edit(chat_id, mid, txt, kb=kb)
        if sub.startswith("c:"):
            tid = int(sub[2:])
            self.tickets.set_status(tid, "closed", uid)
            await self.answer(cq, "已关闭")
            await self.notify_user(int((self.tickets.get(tid) or {})["uid"]),
                                   "工单 #%d 已关闭，不能再回复。要补充请新开一单。" % tid, tid)
            txt, kb = self.tk_detail(tid)
            return await self.edit(chat_id, mid, txt, kb=kb)
        if sub.startswith("o:"):
            tid = int(sub[2:])
            self.tickets.set_status(tid, "open", uid)
            await self.answer(cq, "已重新打开")
            txt, kb = self.tk_detail(tid)
            return await self.edit(chat_id, mid, txt, kb=kb)

    # ------------------------------------------------------------------ 文案
    def overview(self):
        now = int(time.time())
        day0 = tb.cn_day_start()
        y0 = day0 - 86400
        users = self.one("SELECT COUNT(*) FROM users")
        banned = self.one("SELECT COUNT(*) FROM users WHERE banned=1")
        new_today = self.one("SELECT COUNT(*) FROM users WHERE created_at>=?", day0)
        new_yday = self.one("SELECT COUNT(*) FROM users WHERE created_at>=? AND created_at<?", y0, day0)
        act_today = self.one("SELECT COUNT(DISTINCT user_id) FROM credit_log WHERE ts>=?", day0)
        act_yday = self.one("SELECT COUNT(DISTINCT user_id) FROM credit_log WHERE ts>=? AND ts<?", y0, day0)
        calls = self.one("SELECT COUNT(*) FROM usage_log WHERE ts>=?", day0)
        bal = self.one("SELECT COALESCE(SUM(credits),0) FROM users")
        o_today = self.one("SELECT COUNT(*) FROM orders WHERE created_at>=?", day0)
        o_paid = self.one("SELECT COUNT(*) FROM orders WHERE paid_at>=?", day0)
        income = self.one("SELECT COALESCE(SUM(money),0) FROM orders WHERE paid_at>=?", day0)
        income_y = self.one("SELECT COALESCE(SUM(money),0) FROM orders WHERE paid_at>=? AND paid_at<?",
                            y0, day0)
        pend = self.one("SELECT COUNT(*) FROM orders WHERE status='pending'")
        rate = (o_paid * 100.0 / o_today) if o_today else 0
        avg = (income / o_paid) if o_paid else 0
        rows = [
            ("用户总数", "%d" % users),
            ("封禁", "%d" % banned),
            ("余额总量", "%d 积分" % bal),
            ("今日新增", "%d（昨日 %d）" % (new_today, new_yday)),
            ("今日活跃", "%d（昨日 %d）" % (act_today, act_yday)),
            ("模型调用", "%d 次" % calls),
            ("新建订单", "%d" % o_today),
            ("成交", "%d" % o_paid),
            ("转化率", "%.0f%%" % rate),
            ("收入", "%.2f 元（昨日 %.2f）" % (income, income_y)),
            ("客单价", "%.2f 元" % avg),
            ("待支付", "%d 单" % pend),
        ]
        return "**运营概览**\n\n" + md_table(["指标", "数值"], rows)

    def board(self):
        now = int(time.time())
        day0 = tb.cn_day_start()
        out = ["**数据看板**"]
        _r7 = []
        for i in range(6, -1, -1):
            s = day0 - i * 86400
            e = s + 86400
            calls = self.one("SELECT COUNT(*) FROM usage_log WHERE ts>=? AND ts<?", s, e)
            inc = self.one("SELECT COALESCE(SUM(money),0) FROM orders WHERE paid_at>=? AND paid_at<?", s, e)
            newu = self.one("SELECT COUNT(*) FROM users WHERE created_at>=? AND created_at<?", s, e)
            _r7.append((tb.fmt(s, "%m-%d"), calls, newu, "%.2f 元" % inc))
        out.append("**近 7 日**\n\n" + md_table(["日期", "调用", "新增", "收入"], _r7))
        rows = self.q("SELECT user_id, SUM(-delta) n FROM credit_log WHERE delta<0 AND ts>=? "
                      "GROUP BY user_id ORDER BY n DESC LIMIT 5", day0).fetchall()
        if rows:
            out.append("**今日消耗榜**\n\n" + md_table(
                ["用户", "消耗"], [(int(r["user_id"]), "%d 积分" % int(r["n"])) for r in rows]))
        else:
            out.append("**今日消耗榜**\n\n暂无消耗记录")
        rows = self.q("SELECT model, COUNT(*) n FROM usage_log WHERE ts>=? "
                      "GROUP BY model ORDER BY n DESC LIMIT 5", day0).fetchall()
        if rows:
            out.append("**模型使用分布（今日）**\n\n" + md_table(
                ["模型", "调用次数"],
                [(r["model"] or "未记录", "%d 次" % int(r["n"])) for r in rows]))
        else:
            out.append("**模型使用分布（今日）**\n\n暂无调用记录")
        return "\n\n".join(out)

    def user_text(self, uid):
        u = self.store.get_user(uid)
        if not u:
            return None
        st = self.store.invite_stat_of(uid)
        used = self.store.daily_used(uid)
        paid = self.one("SELECT COALESCE(SUM(money),0) FROM orders WHERE uid=? AND status='paid'", uid)
        return ("<b>用户 %d</b>\n"
                "昵称：%s\n用户名：@%s\n"
                "余额：<b>%d</b> 积分\n今日调用：%d 次\n"
                "累计充值：<b>%.2f</b> 元\n"
                "状态：%s\n"
                "注册：%s\n最后活跃：%s\n"
                "邀请绑定 %d 人\n邀请生效 %d 人\n奖励 %d 分\n冻结 %d 分"
                % (uid, html.escape(str(u["first_name"] or "—")),
                   html.escape(str(u["username"] or "—")), int(u["credits"] or 0), used,
                   paid, "已封禁" if u["banned"] else "正常",
                   cn_dt(u["created_at"]), cn_dt(u["last_seen"]),
                   int(st["total_invited"]), int(st["valid_invited"]),
                   int(st["total_reward"]), int(st["pending_reward"])))

    def user_kb(self, uid, banned):
        return self.kb([
            [{"text": "加积分", "callback_data": "ac:%d" % uid},
             {"text": "扣积分", "callback_data": "ad:%d" % uid}],
            [{"text": "解封" if banned else "封禁", "callback_data": "ab:%d" % uid},
             {"text": "积分流水", "callback_data": "ah:%d" % uid}],
            [{"text": "他的订单", "callback_data": "ao:%d" % uid},
             {"text": "发消息给他", "callback_data": "us:%d" % uid}],
            [{"text": "返回用户列表", "callback_data": "ul:0"}],
        ])

    def user_list(self, page=0, kw=""):
        per = 8
        where, args = "", ()
        if kw:
            if kw.isdigit():
                where, args = " WHERE user_id=?", (int(kw),)
            elif kw.startswith("@"):
                where, args = " WHERE username LIKE ?", ("%" + kw[1:] + "%",)
            else:
                where, args = " WHERE first_name LIKE ? OR username LIKE ?", ("%" + kw + "%",) * 2
        total = self.one("SELECT COUNT(*) FROM users" + where, *args)
        rows = self.q("SELECT * FROM users" + where + " ORDER BY last_seen DESC LIMIT ? OFFSET ?",
                      *args, per, page * per).fetchall()
        title = "**用户管理**\n\n共 %d 人" % total
        if kw:
            title += "\n\n筛选：%s" % kw
        lines = [title, ""]
        if not rows:
            lines.append("没有匹配的用户。")
        _urows = []
        for r in rows:
            _fn = str(r["first_name"] or "—")[:16]
            _un = ("@" + str(r["username"])) if r["username"] else "@无用户名"
            _urows.append(("封" if r["banned"] else "正", int(r["user_id"]),
                           int(r["credits"] or 0), _fn, _un[:18], cn_day(r["last_seen"])))
        if _urows:
            lines.append(md_table(["状态", "UID", "积分", "昵称", "用户名", "最近"], _urows))
        btns = []
        for r in rows:
            _nm = str(r["first_name"] or r["username"] or "").strip()[:12] or "无名"
            btns.append([{"text": "%s %s ｜ %d ｜ %d 分"
                                  % ("封" if r["banned"] else "正", _nm,
                                     int(r["user_id"]), int(r["credits"] or 0)),
                          "callback_data": "u:%d" % int(r["user_id"])}])
        nav = []
        if page > 0:
            nav.append({"text": "上一页", "callback_data": "ul:%d" % (page - 1)})
        if (page + 1) * per < total:
            nav.append({"text": "下一页", "callback_data": "ul:%d" % (page + 1)})
        if nav:
            btns.append(nav)
        btns.append([{"text": "搜索用户", "callback_data": "a:search"},
                     {"text": "返回", "callback_data": "a:home"}])
        return "\n".join(lines), self.kb(btns)

    def orders_text(self, rows, title="订单"):
        if not rows:
            return "没有符合条件的订单。"
        _orows = []
        for o in rows:
            _orows.append((o["out_trade_no"], "%d 分" % int(o["credits"] or 0),
                           "%.2f 元" % float(o["money"] or 0),
                           ORDER_CN.get(o["status"], o["status"]),
                           int(o["uid"]), cn_day(o["created_at"])))
        return ("**%s**（%d 条）\n\n" % (title, len(rows))
                + md_table(["单号", "积分", "金额", "状态", "用户", "时间"], _orows))

    def order_detail(self, no):
        o = self.store.get_order(no)
        if not o:
            return None
        return ("<b>订单 %s</b>\n"
                "用户：<code>%d</code>\n积分：<b>%d</b>\n金额：<b>%.2f</b> 元\n"
                "通道：%s\n状态：<b>%s</b>\n"
                "上游单号：<code>%s</code>\n"
                "创建时间：%s\n支付时间：%s"
                % (o["out_trade_no"], int(o["uid"]), int(o["credits"] or 0),
                   float(o["money"] or 0), o["pay_type"] or "—",
                   ORDER_CN.get(o["status"], o["status"]),
                   html.escape(str(o["trade_no"] or "—")),
                   cn_dt(o["created_at"]), cn_dt(o["paid_at"])))

    def order_kb(self, no, status):
        rows = []
        if status != "paid":
            rows.append([{"text": "手动补单", "callback_data": "of:%s" % no},
                         {"text": "作废关闭", "callback_data": "oe:%s" % no}])
        rows.append([{"text": "返回订单列表", "callback_data": "ol:all:0"}])
        return self.kb(rows)

    def order_list(self, state="all", page=0):
        per = 8
        where, args = "", ()
        if state in ("paid", "pending", "expired"):
            where, args = " WHERE status=?", (state,)
        total = self.one("SELECT COUNT(*) FROM orders" + where, *args)
        rows = self.q("SELECT * FROM orders" + where +
                      " ORDER BY created_at DESC LIMIT ? OFFSET ?", *args, per, page * per).fetchall()
        rows = [dict(r) for r in rows]
        label = {"all": "全部", "paid": "已支付", "pending": "待支付", "expired": "已关闭"}[state]
        text = self.orders_text(rows, "订单管理 ｜ %s" % label) + "\n\n共 %d 单" % total
        btns = [[{"text": "%s ｜ %s" % (r["out_trade_no"], ORDER_CN.get(r["status"], r["status"])),
                  "callback_data": "o:%s" % r["out_trade_no"]}] for r in rows]
        tabs = []
        for k, v in (("all", "全部"), ("pending", "待支付"), ("paid", "已支付"), ("expired", "已关闭")):
            tabs.append({"text": ("【%s】" % v) if k == state else v,
                         "callback_data": "ol:%s:0" % k})
        btns.append(tabs)
        nav = []
        if page > 0:
            nav.append({"text": "上一页", "callback_data": "ol:%s:%d" % (state, page - 1)})
        if (page + 1) * per < total:
            nav.append({"text": "下一页", "callback_data": "ol:%s:%d" % (state, page + 1)})
        if nav:
            btns.append(nav)
        btns.append([{"text": "查单号", "callback_data": "a:findorder"},
                     {"text": "返回", "callback_data": "a:home"}])
        return text, self.kb(btns)

    async def svc_text(self):
        _srows = []
        for unit, label in (("wbbot2", "聊天机器人"), ("wbbot2admin", "管理端"), ("nginx", "网站服务")):
            st = "unknown"
            try:
                p = await asyncio.create_subprocess_exec("systemctl", "is-active", unit,
                                                         stdout=subprocess.PIPE,
                                                         stderr=subprocess.DEVNULL)
                b, _ = await p.communicate()
                st = (b.decode().strip() or "unknown")
            except Exception:
                pass
            _srows.append(("%s（%s）" % (label, unit), STATE_CN.get(st, st)))
        out = ["**服务监控**", md_table(["服务", "状态"], _srows),
               "系统已运行：%s" % cn_uptime()]
        try:
            du = subprocess.check_output(["df", "-h", "/"], text=True).split("\n")[1].split()
            out.append("磁盘占用：已用 %s，共 %s，占比 %s" % (du[2], du[1], du[4]))
        except Exception:
            pass
        try:
            mem = {}
            for line in open("/proc/meminfo"):
                k, v = line.split(":", 1)
                mem[k] = int(v.split()[0])
            total = mem.get("MemTotal", 0) // 1024
            avail = mem.get("MemAvailable", 0) // 1024
            out.append("内存占用：已用 %d MB，共 %d MB" % (total - avail, total))
        except Exception:
            pass
        for domain in (self.cfg.get("cert_check_domains") or []):
            path = "/etc/letsencrypt/live/%s/cert.pem" % domain
            if os.path.exists(path):
                try:
                    end = subprocess.check_output(
                        ["openssl", "x509", "-enddate", "-noout", "-in", path],
                        text=True).strip().split("=", 1)[1]
                    left = (time.mktime(time.strptime(end, "%b %d %H:%M:%S %Y %Z")) - time.time()) / 86400
                    out.append("证书 %s：剩余 <b>%d</b> 天" % (domain, int(left)))
                except Exception:
                    pass
        ep = self.cfg.get("epay") or {}
        out.append("支付上游：%s（商户 %s）" % (ep.get("api"), ep.get("pid")))
        return "\n\n".join(out)

    async def pay_text(self):
        async with aiohttp.ClientSession() as s:
            ok, info = await pay.merchant_info(s, self.cfg)
        ep = self.cfg["epay"]
        head = ("<b>支付通道</b>\n"
                "上游：%s\n商户号：%s\n"
                "默认通道：%s ｜ 可选方式：%s\n轮询：每 %d 秒\n订单有效期：%d 分钟\n"
                "异步通知：%s\n同步跳转：%s"
                % (ep["api"], ep["pid"], ep.get("default_type", "—"),
                   " / ".join(str(x) for x in (ep.get("types") or [])),
                   int(ep.get("poll_interval", 5)),
                   max(1, int(ep.get("poll_timeout", 240)) // 60),
                   ep.get("notify_url"), ep.get("return_url")))
        for _t, _g in (ep.get("alt") or {}).items():
            if isinstance(_g, dict) and _g.get("api"):
                head += "\n分流：%s → <code>%s</code>（商户 %s）" % (
                    _t, _g.get("api"), _g.get("pid"))
        if not ok:
            return head + "\n\n商户查询失败：%s" % html.escape(str(info)[:160])
        return head + ("\n\n<b>商户</b>\n状态：%s\n余额：%s 元\n累计：%s 单\n账户：%s（%s）"
                       % ("启用" if str(info.get("active")) in ("1", "True", "true") else "停用",
                          info.get("money"), info.get("orders"),
                          info.get("account"), info.get("username")))

    # ------------------------------------------------------------------ 动作
    def gen_codes(self, credits, count, actor=0):
        out = []
        for _ in range(count):
            body = "".join(secrets.choice(self.CODE_ALPHABET) for _ in range(16))
            code = "WB-" + "-".join(body[i:i + 4] for i in range(0, 16, 4))
            self.store.make_code(code, credits, note="admin:%s" % actor)
            out.append(code)
        return out

    def _refresh_cfg(self):
        """config.json 被外部（聊天端 / 手工）改过就重新读。

        管理端是常驻进程：内存里的旧快照一旦 save_cfg() 整份写回，
        就会把别处新改的配置（vip.plans / epay.alt …）冲掉 —— 2026-12-20 踩过两次。
        """
        try:
            mt = os.stat(CFG_PATH).st_mtime_ns
        except OSError:
            return
        if mt == getattr(self, "_cfg_mtime_ns", 0):
            return
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                fresh = json.load(f)
        except Exception:
            log.warning("refresh cfg failed", exc_info=True)
            return
        self.cfg = fresh
        self._cfg_mtime_ns = mt
        log.info("admin cfg refreshed from disk")

    def save_cfg(self):
        """写回 config.json：文件锁 + 原子写 + 轮转备份，密钥不进日志。"""
        try:
            modelcat.derive(self.cfg)
        except Exception:
            log.warning("modelcat derive failed", exc_info=True)
        configstore.write(CFG_PATH, self.cfg)

    async def reload_chat(self):
        """让聊天端热重载配置，不重启进程。"""
        h = self.cfg.get("http") or {}
        port = int(h.get("port", 8198))
        tok = str(self.cfg.get("reload_token") or "")
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post("http://127.0.0.1:%d/reload" % port,
                                  headers={"X-Reload-Token": tok},
                                  timeout=aiohttp.ClientTimeout(total=10)) as r:
                    data = await r.json(content_type=None)
            return "成功（更新 %s）" % ("、".join(data.get("changed") or []) or "无变化")
        except Exception as e:
            return "失败：%s" % str(e)[:80]

    def tail_log(self, n=60):
        path = self.cfg.get("log") or os.path.join(BASE, "data", "bot.log")
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - n * 240))
                lines = f.read().decode("utf-8", "replace").splitlines()
            return "\n".join(lines[-n:])
        except Exception as e:
            return "读取失败：%s" % e

    # ------------------------------------------------------------------ 群发
    def cast_targets(self, scope):
        """可达名单：banned=0 且没被标记 cast_dead（从没给聊天机器人发过消息的）。"""
        scope = scope or "all"
        if scope.startswith("uids:"):
            raw = [x for x in scope[5:].split(",") if x.strip().isdigit()]
            ids = [int(x) for x in raw]
            if not ids:
                return []
            dead = set(self.store.cast_dead_ids())
            return [u for u in ids if u not in dead]
        if scope == "active":
            rows = self.q("SELECT DISTINCT user_id AS uid FROM credit_log WHERE ts>=?",
                          int(time.time()) - 30 * 86400).fetchall()
        elif scope == "paid":
            rows = self.q("SELECT DISTINCT uid FROM orders WHERE status='paid'").fetchall()
        else:
            rows = self.q("SELECT user_id AS uid FROM users WHERE banned=0").fetchall()
        dead = set(self.store.cast_dead_ids())
        return [int(r["uid"]) for r in rows if int(r["uid"]) not in dead]

    def cast_row(self, cid):
        return self.q("SELECT * FROM cast_log WHERE id=?", int(cid)).fetchone()

    def cast_create(self, scope, kind, body, file_id, actor):
        ts = int(time.time())
        total = len(self.cast_targets(scope))
        self.q("INSERT INTO cast_log(scope,kind,body,file_id,total,offset,ok,fail,state,actor,created_at,updated_at)"
               " VALUES(?,?,?,?,?,0,0,0,'pending',?,?,?)",
               scope, kind, body, file_id, total, actor, ts, ts)
        return int(self.q("SELECT MAX(id) AS m FROM cast_log").fetchone()["m"])

    def cast_text(self, cid):
        r = self.cast_row(cid)
        if not r:
            return "任务不存在。"
        total = int(r["total"] or 0)
        done = int(r["offset"] or 0)
        pct = (done * 100 // total) if total else 0
        body = (r["body"] or "").replace("\n", " ")
        if len(body) > 60:
            body = body[:60] + "…"
        lines = [
            "<b>群发任务 #%d</b>" % int(r["id"]),
            "范围：%s" % CAST_SCOPE_CN.get(r["scope"], r["scope"]),
            "类型：%s" % CAST_KIND_CN.get(r["kind"], r["kind"]),
            "状态：%s" % CAST_STATE_CN.get(r["state"], r["state"]),
            "进度：%d / %d（%d%%）" % (done, total, pct),
            "成功：%d 条" % int(r["ok"] or 0),
            "失败：%d 条" % int(r["fail"] or 0),
            "正文：%s" % html.escape(body or "（无）"),
            "建单：%s" % tb.fmt(int(r["created_at"] or 0), "%Y-%m-%d %H:%M:%S"),
        ]
        if r["finished_at"]:
            lines.append("结束：%s" % tb.fmt(int(r["finished_at"]), "%Y-%m-%d %H:%M:%S"))
        return "\n".join(lines)

    def cast_kb(self, cid):
        r = self.cast_row(cid)
        st = r["state"] if r else "done"
        rows = []
        if st in ("pending", "running", "paused"):
            rows.append([{"text": "刷新进度", "callback_data": "a:castview:%d" % cid},
                         {"text": "中止发送", "callback_data": "a:caststop:%d" % cid}])
        if st in ("paused", "stopped"):
            rows.append([{"text": "继续发送", "callback_data": "a:castresume:%d" % cid}])
        if r and int(r["fail"] or 0):
            rows.append([{"text": "失败明细", "callback_data": "a:castfail:%d" % cid}])
        rows.append([{"text": "历史任务", "callback_data": "a:casthist"}])
        rows.append([{"text": "返回", "callback_data": "a:cast"}])
        return self.kb(rows)

    async def _cast_media(self, fid, cid, kind):
        """把管理端收到的媒体落到临时文件，供聊天 bot 重传。

        file_id 跟 bot token 绑定：管理 bot 收到的文件，不能直接让聊天 bot 发，
        必须先下载成本地文件，再用聊天 bot 的 token 以 multipart 上传。
        """
        fid = (fid or "").strip()
        if not fid:
            return "", "", "没有 file_id"
        raw, fpath = await self.download_doc({"file_id": fid},
                                             max_bytes=100 * 1024 * 1024)
        if raw is None:
            return "", "", fpath or "下载失败"
        if len(raw) > 100 * 1024 * 1024:
            return "", "", "文件超过 100MB，群发媒体不支持"
        ext = ".bin"
        if fpath and "." in fpath:
            _e = fpath.rsplit(".", 1)[-1].lower()
            if _e.isalnum() and len(_e) <= 6:
                ext = "." + _e
        _dir = os.path.join(os.path.dirname(self.cfg.get("db") or "."), "tmp")
        os.makedirs(_dir, exist_ok=True)
        tmp_name = "cast_%d_%d%s" % (cid, random.randint(1000, 9999), ext)
        path = os.path.join(_dir, tmp_name)
        try:
            with open(path, "wb") as f:
                f.write(raw)
        except Exception as e:
            return "", "", "写临时文件失败：%s" % str(e)[:80]
        show = "群发%s_%d%s" % ("图片" if kind == "photo" else "文件", cid, ext)
        log.info("群发 #%d 媒体准备完成：%s（%d 字节）", cid, tmp_name, len(raw))
        return path, show, ""

    def _clean_cast_tmp(self, keep_sec=7200):
        """清掉两小时前遗留的群发临时文件（进程被杀时 finally 跑不到）。"""
        _dir = os.path.join(os.path.dirname(self.cfg.get("db") or "."), "tmp")
        try:
            for name in os.listdir(_dir):
                if not name.startswith("cast_"):
                    continue
                p = os.path.join(_dir, name)
                if time.time() - os.path.getmtime(p) > keep_sec:
                    os.remove(p)
        except Exception:
            pass

    async def chat_send_file(self, chat_id, kind, path, caption="", name=""):
        """用聊天 bot 的 token 重传本地文件，返回 (result, err)。"""
        method = "sendPhoto" if kind == "photo" else "sendDocument"
        key = "photo" if kind == "photo" else "document"
        left = self.flood_until - time.time()
        if left > 0:
            await asyncio.sleep(min(left, 20.0) + 0.2)
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        if caption:
            form.add_field("caption", caption[:900])
        try:
            with open(path, "rb") as f:
                form.add_field(key, f, filename=name or os.path.basename(path))
                async with self.s.post(self.chat_api + "/" + method, data=form,
                                       timeout=aiohttp.ClientTimeout(total=300)) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            return None, "网络异常 %s" % str(e)[:160]
        if not data.get("ok"):
            desc = str(data.get("description") or "未知错误")
            if int(data.get("error_code") or 0) == 429 or "retry after" in desc.lower():
                wait = float((data.get("parameters") or {}).get("retry_after") or 3)
                self.flood_until = max(self.flood_until, time.time() + wait)
            return None, desc[:200]
        return data.get("result"), ""

    async def cast_run(self, cid):
        cid = int(cid)
        r = self.cast_row(cid)
        if not r:
            return
        scope, kind = r["scope"], r["kind"]
        body, fid = r["body"] or "", r["file_id"] or ""
        uids = self.cast_targets(scope)
        start = int(r["offset"] or 0)
        ok = int(r["ok"] or 0)
        fail = int(r["fail"] or 0)
        self.q("UPDATE cast_log SET state='running', total=?, updated_at=?, finished_at=NULL WHERE id=?",
               len(uids), int(time.time()), cid)
        log.info("群发 #%d 启动：范围 %s，类型 %s，共 %d 个目标，从第 %d 个开始",
                 cid, scope, kind, len(uids), start + 1)
        media_path, media_name, media_err = "", "", ""
        if kind in ("doc", "photo"):
            self._clean_cast_tmp()
            try:
                media_path, media_name, media_err = await self._cast_media(fid, cid, kind)
            except Exception as e:
                media_err = "媒体准备异常：%s" % str(e)[:120]
            if not media_path:
                log.warning("群发 #%d 媒体准备失败：%s", cid, media_err)
        try:
            for i, target in enumerate(uids[start:], start + 1):
                if cid in self.cast_stop:
                    self.q("UPDATE cast_log SET state='stopped', offset=?, ok=?, fail=?, updated_at=? WHERE id=?",
                           i - 1, ok, fail, int(time.time()), cid)
                    self.cast_tasks.pop(cid, None)
                    self.cast_stop.discard(cid)
                    log.info("群发 #%d 已中止，停在 %d/%d", cid, i - 1, len(uids))
                    return
                if kind in ("doc", "photo"):
                    if not media_path:
                        res, err = None, "媒体准备失败：%s" % (media_err or "没有文件")
                    else:
                        res, err = await self.chat_send_file(target, kind, media_path,
                                                             body or "", media_name)
                else:
                    res, err = await self.chat_call_raw("sendMessage", chat_id=target,
                                                        text=body, parse_mode="HTML")
                if res:
                    ok += 1
                    self.store.mark_cast_dead(target, 0)
                else:
                    fail += 1
                    self.q("INSERT INTO cast_fail(cast_id,uid,err,ts) VALUES(?,?,?,?)",
                           cid, target, (err or "")[:300], int(time.time()))
                    _low = (err or "").lower()
                    if ("chat not found" in _low or "blocked by the user" in _low
                            or "user is deactivated" in _low or "bot can't initiate" in _low):
                        self.store.mark_cast_dead(target, 1)
                    if "retry after" in _low:
                        await asyncio.sleep(3)
                    log.warning("群发 #%d 发给 %s 失败：%s", cid, target, err)
                if i % 5 == 0 or i == len(uids):
                    self.q("UPDATE cast_log SET offset=?, ok=?, fail=?, updated_at=? WHERE id=?",
                           i, ok, fail, int(time.time()), cid)
                if i % 20 == 0:
                    await asyncio.sleep(1)
            now = int(time.time())
            self.q("UPDATE cast_log SET state='done', offset=?, ok=?, fail=?, updated_at=?, finished_at=?"
                   " WHERE id=?", len(uids), ok, fail, now, now, cid)
            self.cast_tasks.pop(cid, None)
            self.cast_stop.discard(cid)
            log.info("群发 #%d 完成：成功 %d，失败 %d", cid, ok, fail)
        finally:
            if media_path:
                try:
                    os.remove(media_path)
                except Exception:
                    pass

    def cast_fail_text(self, cid):
        cid = int(cid)
        rows = self.q("SELECT uid,err FROM cast_fail WHERE cast_id=? ORDER BY id LIMIT 20",
                      cid).fetchall()
        n = self.one("SELECT COUNT(*) FROM cast_fail WHERE cast_id=?", cid)
        if not rows:
            return "任务 #%d 没有失败记录。" % cid
        return ("**任务 #%d 失败明细**（共 %d 条，显示前 %d 条）\n\n" % (cid, n, len(rows))
                + md_table(["用户", "错误"],
                           [(int(r["uid"]), (r["err"] or "")[:120]) for r in rows]))

    def cast_panel_text(self):
        all_n = self.one("SELECT COUNT(*) FROM users WHERE banned=0")
        act_n = self.one("SELECT COUNT(DISTINCT user_id) FROM credit_log WHERE ts>=?",
                         int(time.time()) - 30 * 86400)
        paid_n = self.one("SELECT COUNT(DISTINCT uid) FROM orders WHERE status='paid'")
        dead_n = self.store.cast_dead_count()
        parts = ["**群发通知**",
                 md_table(["范围", "人数"], [
                     ("全部用户", "%d 人" % all_n),
                     ("近 30 天活跃", "%d 人" % act_n),
                     ("付过费的用户", "%d 人" % paid_n),
                     ("不可达（自动跳过）", "%d 人" % dead_n),
                 ]),
                 "选一个范围，再发正文。正文可以是文字，也可以直接发图片或文件。"]
        open_rows = self.q("SELECT id,state,total,offset FROM cast_log WHERE state IN"
                           " ('pending','running','paused') ORDER BY id DESC LIMIT 3").fetchall()
        if open_rows:
            parts.append("**未完成任务**\n\n" + md_table(
                ["#", "状态", "进度"],
                [(int(r["id"]), CAST_STATE_CN.get(r["state"], r["state"]),
                  "%d/%d" % (int(r["offset"] or 0), int(r["total"] or 0))) for r in open_rows]))
        return "\n\n".join(parts)

    def cast_panel_kb(self):
        rows = [
            [{"text": "全部用户", "callback_data": "a:castall"},
             {"text": "近 30 天活跃", "callback_data": "a:castactive"}],
            [{"text": "付过费的用户", "callback_data": "a:castpaid"}],
        ]
        open_rows = self.q("SELECT id,state FROM cast_log WHERE state IN"
                           " ('pending','running','paused') ORDER BY id DESC LIMIT 3").fetchall()
        for r in open_rows:
            st = r["state"]
            cid = int(r["id"])
            if st in ("paused", "stopped", "pending"):
                rows.append([{"text": "继续发送 #%d" % cid, "callback_data": "a:castresume:%d" % cid}])
            else:
                rows.append([{"text": "查看进度 #%d" % cid, "callback_data": "a:castview:%d" % cid}])
        rows.append([{"text": "历史任务", "callback_data": "a:casthist"},
                     {"text": "返回", "callback_data": "a:home"}])
        return self.kb(rows)

    def cast_hist_text(self):
        rows = self.q("SELECT * FROM cast_log ORDER BY id DESC LIMIT 10").fetchall()
        if not rows:
            return "还没有群发记录。"
        _hrs = [(int(r["id"]), CAST_SCOPE_CN.get(r["scope"], r["scope"]),
                 CAST_STATE_CN.get(r["state"], r["state"]),
                 "%d/%d" % (int(r["offset"] or 0), int(r["total"] or 0)),
                 int(r["ok"] or 0), int(r["fail"] or 0),
                 tb.fmt(int(r["created_at"] or 0))) for r in rows]
        return ("**群发历史**（最近 10 条）\n\n"
                + md_table(["#", "范围", "状态", "进度", "成功", "失败", "时间"], _hrs))

    # ------------------------------------------------------------------ 轮询
    async def run(self):
        if not self.token:
            log.error("管理端 token 未配置")
            return 2
        # 强制 IPv4：本机 IPv6 出口不通（与 app.py 一致）
        self.s = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(family=socket.AF_INET, limit=20))
        me = None
        for _i in range(3):
            me = await self.call("getMe")
            if me:
                break
            log.warning("getMe 失败（第 %d/3 次）：%s", _i + 1, self.last_err or "未知")
            await asyncio.sleep(2 + _i * 2)
        if not me:
            log.error("getMe 失败：token 无效或网络不通")
            await self.s.close()
            return 3
        self.me = me
        self._clean_cast_tmp()
        fixed = self.q("UPDATE cast_log SET state='paused', updated_at=? WHERE state='running'",
                       int(time.time()))
        if fixed.rowcount:
            log.info("群发：%d 个中断任务已标记为已暂停，可在面板继续", fixed.rowcount)
        await self.call("setMyCommands", commands=[
            {"command": "start", "description": "管理面板"},
            {"command": "u", "description": "查用户"},
            {"command": "orders", "description": "订单列表"},
            {"command": "paycheck", "description": "支付通道"},
            {"command": "cast", "description": "群发通知"},
            {"command": "svc", "description": "服务监控"},
            {"command": "help", "description": "用法说明"},
        ])
        log.info("管理端已上线 @%s，管理员 %s", me.get("username"), sorted(self.owners))
        log.info("project: %s", branding.startup_banner())
        try:
            import adminweb
            self.web_runner = await adminweb.start(self)
        except Exception:
            log.exception("网页管理台启动失败（机器人继续跑）")
        _last_poll = time.time()
        while True:
            try:
                ups = await self.call("getUpdates", offset=self.offset, timeout=30,
                                      allowed_updates=["message", "callback_query"])
                if ups is None:
                    # 成功的空轮询返回 []；None 只可能是失败，必须退避，不能立刻重发
                    self.poll_fail += 1
                    wait = min(30, 2 ** min(self.poll_fail, 5))
                    log.warning("getUpdates 失败（连续 %d 次），%.0fs 后重试：%s",
                                self.poll_fail, wait, (self.last_err or "")[:120])
                    await asyncio.sleep(wait + random.uniform(0, 0.5))
                    continue
                self.poll_fail = 0
                if time.time() - _last_poll > 120:
                    log.info("轮询存活 offset=%s", self.offset)
                    _last_poll = time.time()
                for u in ups or []:
                    self.offset = int(u["update_id"]) + 1
                    self._save_offset(self.offset)
                    self._refresh_cfg()
                    try:
                        if "message" in u:
                            await self.on_message(u["message"])
                        elif "callback_query" in u:
                            await self.on_callback(u["callback_query"])
                    except Exception as e:
                        log.exception("处理更新失败")
                        # 回调里抛异常时一定要 answerCallbackQuery，否则客户端按钮一直转圈，
                        # 爸爸看到的就是「点了没反应」。把错误摘要弹到屏幕上。
                        try:
                            if "callback_query" in u:
                                await self.call("answerCallbackQuery",
                                                callback_query_id=u["callback_query"]["id"],
                                                text=("这一步出错了：%s" % str(e)[:60]),
                                                show_alert=True)
                        except Exception:
                            pass
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("轮询异常", exc_info=True)
                await asyncio.sleep(3)

    # ------------------------------------------------------------------ 消息
    async def on_message(self, msg):
        chat_id = msg["chat"]["id"]
        uid = (msg.get("from") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if uid not in self.owners:
            return await self.send(chat_id, "这个机器人只给管理员用。")
        if msg.get("document"):
            pend = self.pending.get(uid)
            if pend and str(pend[0]).startswith("cast_wait"):
                return await self.on_cast_media(chat_id, uid, msg, "doc")
            return await self.on_document(chat_id, uid, msg)
        if msg.get("photo"):
            pend = self.pending.get(uid)
            if pend and pend[0] == "tk_reply":
                return await self.send(chat_id, "工单回复先只收文字，图片请让用户发到用户端。",
                                       kb=self.kb([[{"text": "回到工单", "callback_data": "tk:v:%d" % int(pend[1])}]]))
            return await self.on_cast_media(chat_id, uid, msg, "photo")

        if self.pending.get(uid):
            action, payload = self.pending.pop(uid)
            return await self.apply_pending(chat_id, uid, action, payload, text)

        if not text.startswith("/"):
            return await self.send(chat_id, "点下面按钮就行，或者发 /start 打开面板。",
                                   kb=self.main_kb())
        cmd, _, arg = text[1:].partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()

        if cmd in ("start", "panel"):
            return await self.send_rich(chat_id, self.overview(), kb=self.main_kb())
        if cmd == "help":
            return await self.send(chat_id, HELP, kb=self.main_kb())
        if cmd in ("u", "user"):
            if not arg:
                self.pending[uid] = ("search", 0)
                return await self.send(chat_id, "发用户 ID、@用户名 或昵称关键字。")
            if arg.isdigit():
                t = self.user_text(int(arg))
                if not t:
                    return await self.send(chat_id, "没有这个用户。")
                u = self.store.get_user(int(arg))
                return await self.send(chat_id, t, kb=self.user_kb(int(arg), u["banned"]))
            txt, kb = self.user_list(0, arg)
            return await self.send_rich(chat_id, txt, kb=kb)
        if cmd in ("credit", "addcredit"):
            parts = arg.split()
            if len(parts) != 2 or not parts[0].isdigit():
                return await self.send(chat_id, "用法：<code>/credit 用户ID +100</code>")
            n = int(parts[1])
            self.store.add_credits(int(parts[0]), n, reason="admin", actor=uid)
            return await self.send(chat_id, "已调整 %s 的积分 %+d，当前余额 <b>%d</b>。"
                                   % (parts[0], n, self.store.balance(int(parts[0]))))
        if cmd in ("ban", "unban"):
            if not arg.isdigit():
                return await self.send(chat_id, "用法：<code>/ban 用户ID</code>")
            self.store.set_banned(int(arg), cmd == "ban")
            return await self.send(chat_id, "已%s用户 %s。"
                                   % ("封禁" if cmd == "ban" else "解封", arg))
        if cmd == "orders":
            txt, kb = self.order_list("all", 0)
            return await self.send_rich(chat_id, txt, kb=kb)
        if cmd in ("order", "fix", "exp"):
            if not arg:
                return await self.send(chat_id, "用法：<code>/order 单号</code>")
            if cmd == "fix":
                o = self.store.mark_paid(arg, "MANUAL")
                if o:
                    await self.invite.on_pay(o)
                    return await self.send(chat_id, "已补单：+%d 积分 → 用户 %d，当前余额 %d。"
                                           % (o["credits"], o["uid"], self.store.balance(o["uid"])))
                return await self.send(chat_id, "补单失败：订单不存在或已支付。")
            if cmd == "exp":
                o = self.store.mark_expired(arg)
                return await self.send(chat_id, "已作废。" if o else "作废失败：订单不存在或非待支付。")
            t = self.order_detail(arg)
            if not t:
                return await self.send(chat_id, "没有这个订单。")
            return await self.send(chat_id, t, kb=self.order_kb(arg, self.store.get_order(arg)["status"]))
        if cmd == "code":
            parts = arg.split()
            if len(parts) != 2 or not all(p.isdigit() for p in parts):
                return await self.send(chat_id, "用法：<code>/code 积分 数量</code>")
            credits, cnt = int(parts[0]), min(50, int(parts[1]))
            codes = self.gen_codes(credits, cnt, actor=uid)
            return await self.send_rich(
                chat_id, "**已生成 %d 张**（每张 %d 积分）\n\n" % (len(codes), credits)
                + md_table(["兑换码", "积分"], [(c, credits) for c in codes]),
                kb=self.back("pay"))
        if cmd == "paycheck":
            return await self.send(chat_id, await self.pay_text(), kb=self.back())
        if cmd in ("inv", "invite"):
            return await self.send_rich(chat_id, self.invite_text(), kb=self.invite_kb())
        if cmd == "cast":
            if not arg:
                return await self.send_rich(chat_id, self.cast_panel_text(), kb=self.cast_panel_kb())
            return await self.apply_pending(chat_id, uid, "cast_wait:all", 0, arg)
        if cmd == "svc":
            return await self.send_rich(chat_id, await self.svc_text(), kb=self.back())
        if cmd == "restart":
            await self.send(chat_id, "正在重启聊天机器人…")
            await asyncio.create_subprocess_exec("systemctl", "restart", "wbbot2",
                                                 stdout=asyncio.subprocess.DEVNULL,
                                                 stderr=asyncio.subprocess.DEVNULL)
            return await self.send(chat_id, "已下发重启。", kb=self.back("svc"))
        if cmd == "log":
            n = int(arg) if arg.isdigit() else 60
            return await self.send(chat_id, "<pre>%s</pre>" % html.escape(self.tail_log(n)),
                                   kb=self.back("svc"))
        if cmd in ("chan", "channel"):
            return await self.send(chat_id, self.chan_text(), kb=self.chan_kb())
        if cmd == "pool":
            d = await self.pool_call("/api/op/pool/list",
                                     params={"state": "all", "page": 1,
                                             "size": self.POOL_PAGE, "q": ""})
            err = self.api_err(d)
            if err:
                return await self.send(chat_id, "号池读取失败：%s" % html.escape(err),
                                       kb=self.back())
            return await self.send(chat_id, self.pool_text(d, "all", 1),
                                   kb=self.pool_kb(d, "all", 1))
        if cmd == "prompt":
            sub, _, name = arg.partition(" ")
            return await self.prompt_list(chat_id)
        return await self.send(chat_id, "没有这个命令，发 /start 打开面板。", kb=self.main_kb())

    # ------------------------------------------------------------------ 提示词
    # ------------------------------------------------------------ 提示词：文件上传
    UPLOAD_DIR = os.path.join(BASE, "data", "upload")
    MAX_UPLOAD = 1024 * 1024

    @staticmethod
    def decode_text(raw):
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw.decode(enc), enc
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "replace"), "UTF-8 容错"

    @staticmethod
    def docx_text(raw):
        import io as _io
        import re as _re
        import zipfile
        with zipfile.ZipFile(_io.BytesIO(raw)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        xml = xml.replace("</w:p>", "\n").replace("<w:br/>", "\n").replace("<w:br />", "\n")
        xml = _re.sub(r"<w:tab[^>]*/>", "\t", xml)
        xml = _re.sub(r"<[^>]+>", "", xml)
        return html.unescape(xml)

    def alias_of_filename(self, name):
        n = os.path.basename(str(name or "")).strip().lower()
        if not n:
            return None
        stem = n.rsplit(".", 1)[0]
        for alias, item in PROMPT_EDITABLE.items():
            f = item[0].lower()
            if n == f or stem == alias or stem == f.rsplit(".", 1)[0]:
                return alias
        return None

    def alias_list_text(self):
        return "、".join(PROMPT_EDITABLE[a][0] for a in PROMPT_EDITABLE)

    async def download_doc(self, doc, max_bytes=0):
        info = await self.call("getFile", file_id=doc.get("file_id"))
        if not info or not info.get("file_path"):
            return None, "Telegram 没返回文件路径（%s）" % (self.last_err or "空")
        path = info["file_path"]
        _size = int(info.get("file_size") or 0)
        if max_bytes and _size and _size > max_bytes:
            return None, "文件 %.1fMB 超过上限 %.1fMB" % (
                _size / 1048576.0, max_bytes / 1048576.0)
        # 本地 Bot API：file_path 是服务器绝对路径，直接读盘（/file 对绝对路径恒 404）
        _pfx = "/var/lib/telegram-bot-api/"
        if path.startswith(_pfx) and self.cfg.get("tg_api_dir"):
            _hp = os.path.join(self.cfg["tg_api_dir"], path[len(_pfx):])
            try:
                if max_bytes and os.path.getsize(_hp) > max_bytes:
                    return None, "文件超过 %.1fMB 上限" % (max_bytes / 1048576.0)
                with open(_hp, "rb") as f:
                    return f.read(), path
            except Exception as e:
                return None, "读本地文件失败：%s" % str(e)[:100]
        url = "%s/file/bot%s/%s" % (self.api_base, self.token, path.lstrip("/"))
        try:
            async with self.s.get(url, timeout=aiohttp.ClientTimeout(total=120)) as r:
                if r.status != 200:
                    return None, "下载返回状态 %d" % r.status
                raw = await r.read()
                if max_bytes and len(raw) > max_bytes:
                    return None, "文件超过 %.1fMB 上限" % (max_bytes / 1048576.0)
                return raw, ""
        except Exception as e:
            return None, "下载中断：%s" % str(e)[:80]

    def upload_path(self, alias, stamp, uid):
        return os.path.join(self.UPLOAD_DIR, "%s-%s-%d.txt" % (alias, stamp, uid))

    async def on_cast_media(self, chat_id, uid, msg, kind):
        pend = self.pending.get(uid)
        if not (pend and str(pend[0]).startswith("cast_wait")):
            return await self.send(chat_id, "先点「群发通知」选一个范围，再发图片或文件。",
                                   kb=self.back("cast"))
        self.pending.pop(uid, None)
        scope = str(pend[0]).split(":")[1] if ":" in str(pend[0]) else "all"
        caption = (msg.get("caption") or "").strip()
        if kind == "doc":
            d = msg["document"]
            fid = d["file_id"]
            name = d.get("file_name") or "未命名文件"
            size = int(d.get("file_size") or 0)
        else:
            ph = msg["photo"][-1]
            fid = ph["file_id"]
            name = "图片 %dx%d" % (int(ph.get("width") or 0), int(ph.get("height") or 0))
            size = int(ph.get("file_size") or 0)
        if len(caption) > 1024:
            return await self.send(chat_id, "图说超过 1024 字，压缩到 1024 字以内再发。",
                                   kb=self.back("cast"))
        n = len(self.cast_targets(scope))
        self.pending[uid] = ("cast:" + scope, {"kind": kind, "body": caption, "file_id": fid})
        return await self.send(chat_id,
                               "<b>确认群发</b>\n范围：%s（%d 人）\n类型：%s\n附件：%s（%s）\n正文：%s"
                               % (CAST_SCOPE_CN.get(scope, "全部用户"), n,
                                  CAST_KIND_CN.get(kind, kind), html.escape(name), cn_size(size),
                                  html.escape(caption) if caption else "（无）"),
                               kb=self.kb([[{"text": "确认发送", "callback_data": "a:castok"},
                                            {"text": "取消", "callback_data": "a:castcancel"}]]))

    async def on_document(self, chat_id, uid, msg):
        doc = msg["document"]
        name = doc.get("file_name") or "未命名.txt"
        size = int(doc.get("file_size") or 0)
        pend = self.pending.get(uid)
        if pend and str(pend[0]).startswith("md_prompt:"):
            _mid = int(str(pend[0]).split(":", 1)[1])
            self.pending.pop(uid, None)
            return await self.on_mode_doc(chat_id, uid, msg, _mid)
        alias = None
        if pend and str(pend[0]).startswith("pwrite:"):
            alias = str(pend[0]).split(":", 1)[1]
        self.pending.pop(uid, None)
        if not alias:
            alias = self.alias_of_filename(name)
        if size > self.MAX_UPLOAD:
            return await self.send(chat_id, "这份 %s 有 %s，超过 1 MB 上限，拆小再发。"
                                   % (html.escape(name), cn_size(size)), kb=self.back("prompt"))
        if not alias:
            return await self.send(chat_id,
                                   "认不出 <b>%s</b> 属于哪一段。两种办法：\n"
                                   "1) 文件名照下面这些写，我按名字对号入座；\n"
                                   "2) 先点某一段的「传文件改」，再发文件，名字随便起。\n<pre>%s</pre>"
                                   % (html.escape(name), html.escape(self.alias_list_text())),
                                   kb=self.back("prompt"))
        low = name.lower()
        if low.endswith((".doc", ".pdf", ".zip", ".rar", ".7z")):
            return await self.send(chat_id,
                                   "这种格式读不了正文，另存成 .txt / .md / .docx 再发。",
                                   kb=self.back("prompt"))
        await self.send(chat_id, "收到 %s（%s），正在取回并解析…"
                       % (html.escape(name), cn_size(size)))
        raw, err = await self.download_doc(doc)
        if raw is None:
            return await self.send(chat_id, "没取到文件：%s\n重发一次，或者把正文直接贴给我。" % err,
                                   kb=self.back("prompt"))
        if low.endswith(".docx"):
            try:
                text = self.docx_text(raw)
                enc = "Word 文档"
            except Exception as e:
                return await self.send(chat_id, "Word 文件打不开：%s" % str(e)[:80],
                                       kb=self.back("prompt"))
        else:
            text, enc = self.decode_text(raw)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not text.strip():
            return await self.send(chat_id, "文件里没有正文，放弃这次覆盖。", kb=self.back("prompt"))
        info = self.phub.info(alias) or {}
        lo, hi = info.get("bounds") or (0, 200000)
        nbytes = len(text.encode("utf-8"))
        if nbytes > hi:
            return await self.send(chat_id, "解析后 %s，超过这段上限 %s，删一点再发。"
                                   % (cn_size(nbytes), cn_size(hi)), kb=self.back("prompt"))
        os.makedirs(self.UPLOAD_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = self.upload_path(alias, stamp, uid)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        preview = text[:280] + ("…" if len(text) > 280 else "")
        return await self.send(chat_id,
                               "<b>准备覆盖：%s</b>（%s）\n源文件：%s\n编码：%s\n字数：%d（原 %d）\n字节：%s\n\n预览：\n<pre>%s</pre>"
                               % (PROMPT_EXPLAIN.get(alias, (alias,))[0], alias, html.escape(name),
                                  enc, len(text), info.get("chars", 0), cn_size(nbytes),
                                  html.escape(preview)),
                               kb=self.kb([[{"text": "确认覆盖", "callback_data": "pfok:%s:%s" % (alias, stamp)},
                                            {"text": "取消", "callback_data": "pfno:%s:%s" % (alias, stamp)}],
                                           [{"text": "返回", "callback_data": "p:%s" % alias}]]))

    async def export_one(self, chat_id, alias):
        txt = self.phub.read(alias) or ""
        if not txt.strip():
            return await self.send(chat_id, "这份还是空的。", kb=self.back("prompt"))
        os.makedirs(self.UPLOAD_DIR, exist_ok=True)
        base = PROMPT_EDITABLE[alias][0].rsplit(".", 1)[0]
        path = os.path.join(self.UPLOAD_DIR, "%s-%s.txt" % (base, time.strftime("%Y%m%d-%H%M%S")))
        with open(path, "w", encoding="utf-8") as f:
            f.write(txt)
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        form.add_field("caption", "%s（%s）%d 字，改完把这个文件发回来就覆盖"
                       % (PROMPT_EXPLAIN.get(alias, (alias,))[0], PROMPT_EDITABLE[alias][0], len(txt)))
        ok = False
        with open(path, "rb") as f:
            form.add_field("document", f, filename=os.path.basename(path))
            try:
                async with self.s.post("%s/sendDocument" % self.api,
                                       data=form, timeout=aiohttp.ClientTimeout(total=120)) as r:
                    ok = (await r.json(content_type=None)).get("ok")
            except Exception:
                ok = False
        os.remove(path)
        if not ok:
            for i in range(0, len(txt), 3800):
                await self.send(chat_id, txt[i:i + 3800], html_mode=False)
        return None

    def prompt_list(self, chat_id):
        rows = []
        for alias in PROMPT_EDITABLE:
            i = self.phub.info(alias) or {}
            rows.append([{"text": "%s ｜ %s 字 ｜ %d 份备份" % (
                PROMPT_EXPLAIN.get(alias, (alias,))[0], i.get("chars", 0), i.get("backups", 0)),
                "callback_data": "p:%s" % alias}])
        rows.append([{"text": "导出全部", "callback_data": "a:pexport"},
                     {"text": "返回", "callback_data": "a:home"}])
        return self.send(chat_id, "<b>提示词</b>\n点名字看详情。改全文可以直接发文字，也可以把 .txt / .md / .docx 文件发过来。",
                         kb=self.kb(rows))

    def invite_text(self):
        g = self.store.invite_global_stat()
        stats = md_table(["项目", "数值"], [
            ("有码用户", g["codes"]), ("绑定关系", g["rels"]), ("生效", g["active"]),
            ("待达标", g["pending"]), ("核验中", g["frozen"]), ("已作废", g["void"]),
            ("待结算", "%d 分" % g["locked"]), ("已发放", "%d 分" % g["settled"]),
        ])
        if g["top"]:
            top = md_table(["邀请人", "昵称", "人数"],
                           [(int(t["inviter"]),
                             str(t["first_name"] or t["username"] or "—")[:12],
                             "%d 人" % int(t["n"])) for t in g["top"]])
        else:
            top = "暂无"
        return ("**邀请数据**\n\n" + stats + "\n\n**拉新榜**\n\n" + top)

    def invite_kb(self):
        return self.kb([[{"text": "立即结算一次", "callback_data": "a:settle"}],
                        [{"text": "返回", "callback_data": "a:home"}]])

    # ------------------------------------------------------------------ 回调
    # ---------------------------------------------------------------- 模式管理
    PT_CN = {"free": "免费", "points": "按次扣积分", "multiplier": "按倍率计费"}

    def mode_price_cn(self, m):
        t = (m.get("price_type") or "free")
        v = float(m.get("price_value") or 0)
        if t == "points":
            return "按次 %g 积分" % v
        if t == "multiplier":
            return "计费 ×%g" % v
        return "免费"

    def modes_text(self):
        rows = self.store.modes(limit=30)
        on = sum(1 for r in rows if int(r.get("enabled") or 0))
        head = ("**模式管理**\n\n共 %d 个，已上架 %d 个。\n\n"
                "模式 = 一段系统提示词。用户启用后整段替换默认提示词（不合并），每轮生效。"
                % (len(rows), on))
        if not rows:
            return head + "\n\n还没有模式，点「新增模式」建第一个。"
        _mrows = [("#%d" % int(m["id"]),
                   "上架" if int(m.get("enabled") or 0) else "草稿",
                   str(m.get("name") or ""), self.mode_price_cn(m),
                   "%d 字" % len(m.get("prompt") or ""),
                   "%d 次" % int(m.get("used") or 0)) for m in rows]
        return head + "\n\n" + md_table(["#", "状态", "名称", "收费", "字数", "使用"], _mrows)

    def modes_kb(self):
        rows = [[{"text": "新增模式", "callback_data": "md:new"}]]
        for m in self.store.modes(limit=30):
            rows.append([{"text": "#%d %s%s" % (int(m["id"]), m.get("name") or "",
                                                "" if int(m.get("enabled") or 0) else "（草稿）"),
                          "callback_data": "md:v:%d" % int(m["id"])}])
        rows.append([{"text": "返回", "callback_data": "a:home"}])
        return self.kb(rows)

    def mode_detail_text(self, mid):
        m = self.store.mode_get(mid)
        if not m:
            return "模式不存在。"
        p = m.get("prompt") or ""
        prev = p[:300] + ("…" if len(p) > 300 else "")
        return "\n".join([
            "<b>#%d %s</b>" % (int(m["id"]), html.escape(m.get("name") or "")),
            "状态：%s" % ("已上架" if int(m.get("enabled") or 0) else "草稿（用户看不到）"),
            "简介：%s" % html.escape(m.get("intro") or "—"),
            "注入方式：系统提示词替换（启用后默认提示词整段停用，不合并）",
            "收费：%s" % self.mode_price_cn(m),
            "提示词：%d 字 ｜ 已使用 %d 次" % (len(p), int(m.get("used") or 0)),
            "", "预览：", "<pre>%s</pre>" % html.escape(prev or "（空）")])

    def mode_detail_kb(self, mid):
        m = self.store.mode_get(mid) or {}
        on = int(m.get("enabled") or 0)
        return self.kb([
            [{"text": "下架" if on else "上架", "callback_data": "md:tog:%d" % mid}],
            [{"text": "改简介", "callback_data": "md:ei:%d" % mid},
             {"text": "改提示词", "callback_data": "md:ep:%d" % mid}],
            [{"text": "改收费", "callback_data": "md:epc:%d" % mid},
             {"text": "发提示词全文", "callback_data": "md:dl:%d" % mid}],
            [{"text": "删除", "callback_data": "md:del:%d" % mid}],
            [{"text": "返回列表", "callback_data": "a:modes"}]])

    async def mode_ask_price(self, chat_id, mid, edit_mid=None):
        text = ("第 4 步 / 4：这种模式要不要额外收费？\n"
                "免费：不额外收，照常按模型/字数计费。\n"
                "按次扣积分：每轮在正常计费之外再扣固定积分。\n"
                "按倍率计费：整单费用乘一个倍数。")
        kb = self.kb([
            [{"text": "免费", "callback_data": "md:pt:%d:free" % mid}],
            [{"text": "按次扣积分", "callback_data": "md:pt:%d:points" % mid}],
            [{"text": "按倍率计费", "callback_data": "md:pt:%d:multiplier" % mid}],
            [{"text": "返回详情", "callback_data": "md:v:%d" % mid}]])
        if edit_mid:
            return await self.edit(chat_id, edit_mid, text, kb=kb)
        return await self.send(chat_id, text, kb=kb)

    async def mode_pub_page(self, chat_id, mid, edit_mid=None):
        m = self.store.mode_get(mid) or {}
        text = ("<b>上架确认</b>\n名称：%s\n简介：%s\n收费：%s\n提示词：%d 字\n\n"
                "点「确认上架」后，用户端「模式切换」里立刻能看到。"
                % (html.escape(m.get("name") or ""), html.escape(m.get("intro") or "—"),
                   self.mode_price_cn(m), len(m.get("prompt") or "")))
        kb = self.kb([[{"text": "确认上架", "callback_data": "md:pub:%d" % mid}],
                      [{"text": "先存草稿", "callback_data": "md:v:%d" % mid}]])
        if edit_mid:
            return await self.edit(chat_id, edit_mid, text, kb=kb)
        return await self.send(chat_id, text, kb=kb)

    async def on_mode_doc(self, chat_id, uid, msg, mid):
        doc = msg["document"]
        name = doc.get("file_name") or "未命名.txt"
        size = int(doc.get("file_size") or 0)
        if size > self.MAX_UPLOAD:
            return await self.send(chat_id, "这份 %s 有 %s，超过 1 MB 上限，拆小再发。"
                                   % (html.escape(name), cn_size(size)),
                                   kb=self.back("modes"))
        low = name.lower()
        if low.endswith((".doc", ".pdf", ".zip", ".rar", ".7z")):
            return await self.send(chat_id, "读不了这种格式，另存成 .txt / .md / .docx 再发。",
                                   kb=self.back("modes"))
        await self.send(chat_id, "收到 %s（%s），正在解析…" % (html.escape(name), cn_size(size)))
        raw, err = await self.download_doc(doc)
        if raw is None:
            return await self.send(chat_id, "没取到文件：%s\n重发一次，或把正文直接贴过来。" % err,
                                   kb=self.back("modes"))
        if low.endswith(".docx"):
            try:
                text = self.docx_text(raw)
            except Exception as e:
                return await self.send(chat_id, "Word 打不开：%s" % str(e)[:80],
                                       kb=self.back("modes"))
        else:
            text, _ = self.decode_text(raw)
        text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not text.strip():
            return await self.send(chat_id, "文件里没有正文，放弃这次。", kb=self.back("modes"))
        self.store.mode_update(mid, prompt=text)
        await self.send(chat_id, "已收下 %d 字，写进模式 #%d。" % (len(text), mid))
        return await self.mode_ask_price(chat_id, mid)

    async def modes_cb(self, chat_id, uid, cq, sub):
        mid0 = cq["message"]["message_id"]
        # 参数一律按 "命令:参数" 拆，不靠固定偏移：tog: 是 4 字符、ep: 是 3 字符，
        # 原来写死 sub[3:] / sub[4:] 让「上架」「改提示词」直接 ValueError，点了没反应。
        _arg = sub.split(":", 1)[1] if ":" in sub else "0"
        if sub in ("l", ""):
            await self.answer(cq, "模式管理")
            return await self.edit_rich(chat_id, mid0, self.modes_text(), kb=self.modes_kb())
        if sub == "new":
            self.pending[uid] = ("md_name", 0)
            await self.answer(cq, "第 1 步")
            return await self.edit(chat_id, mid0,
                                   "第 1 步 / 4：给模式起个名字（20 字内，用户会看到）。\n"
                                   "例如：渗透模式 / 论文模式 / 陪聊模式。",
                                   kb=self.kb([[{"text": "返回", "callback_data": "a:modes"}]]))
        if sub.startswith("v:"):
            _mid = int(_arg)
            await self.answer(cq, "详情")
            return await self.edit(chat_id, mid0, self.mode_detail_text(_mid),
                                   kb=self.mode_detail_kb(_mid))
        if sub.startswith("tog:"):
            _mid = int(_arg)
            m = self.store.mode_get(_mid)
            if not m:
                return await self.answer(cq, "不存在")
            on = not int(m.get("enabled") or 0)
            if on and not (m.get("prompt") or "").strip():
                return await self.answer(cq, "提示词是空的，先补正文")
            self.store.mode_update(_mid, enabled=1 if on else 0)
            await self.answer(cq, "已上架" if on else "已下架")
            return await self.edit(chat_id, mid0, self.mode_detail_text(_mid),
                                   kb=self.mode_detail_kb(_mid))
        if sub.startswith("ei:"):
            _mid = int(_arg)
            self.pending[uid] = ("md_intro:%d" % _mid, 0)
            await self.answer(cq, "发简介")
            return await self.edit(chat_id, mid0, "发新简介（200 字内，发 - 表示清空）。",
                                   kb=self.kb([[{"text": "返回", "callback_data": "md:v:%d" % _mid}]]))
        if sub.startswith("ep:"):
            _mid = int(_arg)
            self.pending[uid] = ("md_prompt:%d" % _mid, 0)
            await self.answer(cq, "发正文或文件")
            return await self.edit(chat_id, mid0,
                                   "发提示词正文：直接贴文字，或者发 .txt / .md / .docx 文件（1 MB 内）。\n"
                                   "收到后自动进收费设置。",
                                   kb=self.kb([[{"text": "返回", "callback_data": "md:v:%d" % _mid}]]))
        if sub.startswith("epc:"):
            return await self.mode_ask_price(chat_id, int(_arg), edit_mid=mid0)
        if sub.startswith("pt:"):
            _, _m, _type = sub.split(":", 2)
            _mid = int(_m)
            if _type == "free":
                self.store.mode_update(_mid, price_type="free", price_value=0)
                await self.answer(cq, "免费")
                return await self.mode_pub_page(chat_id, _mid, edit_mid=mid0)
            self.pending[uid] = ("md_pv:%d:%s" % (_mid, _type), 0)
            await self.answer(cq, "填数值")
            tip = ("每次扣多少积分？发数字，例如 5。" if _type == "points"
                   else "计费倍率是多少？发数字，例如 1.5 表示按 1.5 倍扣。")
            return await self.edit(chat_id, mid0, tip,
                                   kb=self.kb([[{"text": "返回", "callback_data": "md:v:%d" % _mid}]]))
        if sub.startswith("pub:"):
            _mid = int(_arg)
            m = self.store.mode_get(_mid)
            if not m:
                return await self.answer(cq, "不存在")
            if not (m.get("prompt") or "").strip():
                return await self.answer(cq, "提示词空着，先补")
            self.store.mode_update(_mid, enabled=1)
            await self.answer(cq, "已上架")
            log.info("mode published id=%s name=%s actor=%s", _mid, m.get("name"), uid)
            return await self.edit(chat_id, mid0,
                                   "已上架 <b>#%d %s</b>。\n用户端「模式切换」里立刻能看到。"
                                   % (_mid, html.escape(m.get("name") or "")),
                                   kb=self.mode_detail_kb(_mid))
        if sub.startswith("delok:"):
            _mid = int(_arg)
            self.store.mode_delete(_mid)
            await self.answer(cq, "已删除")
            return await self.edit_rich(chat_id, mid0, self.modes_text(), kb=self.modes_kb())
        if sub.startswith("del:"):
            _mid = int(_arg)
            await self.answer(cq, "确认删除")
            return await self.edit(chat_id, mid0, "删除模式 #%d？用户端会立刻消失。" % _mid,
                                   kb=self.kb([[{"text": "确认删除", "callback_data": "md:delok:%d" % _mid}],
                                               [{"text": "取消", "callback_data": "md:v:%d" % _mid}]]))
        if sub.startswith("dl:"):
            _mid = int(_arg)
            m = self.store.mode_get(_mid) or {}
            body = (m.get("prompt") or "").strip()
            await self.answer(cq, "发全文")
            if not body:
                return await self.edit(chat_id, mid0, "提示词是空的。", kb=self.mode_detail_kb(_mid))
            for i in range(0, len(body), 3500):
                await self.send(chat_id, "<pre>%s</pre>" % html.escape(body[i:i + 3500]))
            return await self.edit(chat_id, mid0, "已把 %d 字发上来。" % len(body),
                                   kb=self.mode_detail_kb(_mid))
        await self.answer(cq, "未知操作")
        return await self.edit_rich(chat_id, mid0, self.modes_text(), kb=self.modes_kb())

    async def on_callback(self, cq):
        chat_id = cq["message"]["chat"]["id"]
        uid = cq["from"]["id"]
        mid = cq["message"]["message_id"]
        data = cq.get("data") or ""
        if uid not in self.owners:
            return await self.answer(cq, "仅限管理员")

        if data == "a:models":
            await self.answer(cq, "模型与计费")
            return await self.edit(chat_id, mid, self.models_overview_text(),
                                   kb=self.models_overview_kb())
        if data == "a:modes":
            return await self.modes_cb(chat_id, uid, cq, "l")
        if data.startswith("ch:") or data.startswith("pl:"):
            return await self.chanpool_cb(chat_id, uid, cq, data)
        if data.startswith("md:"):
            return await self.modes_cb(chat_id, uid, cq, data[3:])
        if data.startswith("g:"):
            return await self.gray_cb(chat_id, uid, cq, data[2:])
        if data.startswith("tk:"):
            return await self.tk_cb(chat_id, uid, cq, data[3:])
        if data in ("a:home", "a:ov"):
            await self.answer(cq, "面板")
            return await self.edit_rich(chat_id, mid, self.overview(), kb=self.main_kb())
        if data == "a:help":
            await self.answer(cq, "用法")
            return await self.edit(chat_id, mid, HELP, kb=self.main_kb())
        if data == "a:board":
            await self.answer(cq, "看板")
            return await self.edit_rich(chat_id, mid, self.board(), kb=self.back())
        if data == "a:search":
            self.pending[uid] = ("search", 0)
            await self.answer(cq, "发关键字")
            return await self.edit(chat_id, mid,
                                   "发用户 ID、@用户名 或昵称关键字，我来找。\n"
                                   "昵称和 @用户名 都在用户列表里显示，"
                                   "按钮上也带名字，一眼能认人。", kb=self.back("ul:0"))
        if data == "a:findorder":
            self.pending[uid] = ("findorder", 0)
            await self.answer(cq, "发单号")
            return await self.edit(chat_id, mid, "发订单号，我查这一单。", kb=self.back("ol:all:0"))
        if data.startswith("ul:"):
            page = int(data[3:] or 0)
            txt, kb = self.user_list(page)
            await self.answer(cq, "第 %d 页" % (page + 1))
            return await self.edit_rich(chat_id, mid, txt, kb=kb)
        if data.startswith("ol:"):
            _, state, page = data.split(":")
            txt, kb = self.order_list(state, int(page))
            await self.answer(cq, "订单")
            return await self.edit_rich(chat_id, mid, txt, kb=kb)
        if data.startswith("bl:"):
            page = int(data[3:] or 0)
            per = 8
            total = self.one("SELECT COUNT(*) FROM users WHERE banned=1")
            rows = self.q("SELECT * FROM users WHERE banned=1 ORDER BY last_seen DESC "
                          "LIMIT ? OFFSET ?", per, page * per).fetchall()
            lines = ["**封禁名单**\n\n共 %d 人" % total, ""]
            if not rows:
                lines.append("当前没有封禁用户。")
            _brows = []
            for r in rows:
                _un = ("@" + str(r["username"])) if r["username"] else "@无用户名"
                _brows.append((int(r["user_id"]), str(r["first_name"] or "—")[:12],
                               _un[:18], int(r["credits"] or 0), cn_day(r["last_seen"])))
            if _brows:
                lines.append(md_table(["UID", "昵称", "用户名", "余额", "最近"], _brows))
            btns = []
            for r in rows:
                _nm = str(r["first_name"] or r["username"] or "").strip()[:12] or "无名"
                btns.append([{"text": "解封 %s ｜ %d" % (_nm, int(r["user_id"])),
                              "callback_data": "ab:%d" % int(r["user_id"])}])
            btns.append([{"text": "返回", "callback_data": "a:home"}])
            await self.answer(cq, "封禁名单")
            return await self.edit_rich(chat_id, mid, "\n".join(lines), kb=self.kb(btns))
        if data == "a:pay":
            await self.answer(cq, "通道")
            return await self.edit(chat_id, mid, await self.pay_text(), kb=self.kb([
                [{"text": "下单探测", "callback_data": "a:probe"},
                 {"text": "生成兑换码", "callback_data": "a:code"}],
                [{"text": "修改配置", "callback_data": "a:paycfg"},
                 {"text": "兑换码记录", "callback_data": "a:codes"}],
                [{"text": "返回", "callback_data": "a:home"}]]))
        if data == "a:probe":
            await self.answer(cq, "探测中")
            async with aiohttp.ClientSession() as s:
                ok, res, no, ptype, real = await pay.create_order(
                    s, self.cfg, 1, 1.0, 10, probe=True)
            return await self.edit(chat_id, mid,
                                   "<b>下单探测</b>\n结果：%s\n通道：%s\n单号：%s\n返回：%s"
                                   % ("成功" if ok else "失败", ptype, no,
                                      html.escape(str(res)[:220])), kb=self.back("pay"))
        if data == "a:paycfg":
            ep = self.cfg["epay"]
            await self.answer(cq, "配置")
            rows = [
                [{"text": "上游地址：" + str(ep.get("api")), "callback_data": "pc:api"}],
                [{"text": "商户号：" + str(ep.get("pid")), "callback_data": "pc:pid"},
                 {"text": "商户密钥：已设置", "callback_data": "pc:key"}],
                [{"text": "默认通道：" + str(ep.get("default_type")), "callback_data": "pt:default_type"}],
                [{"text": "商品名称：" + str(ep.get("product_name")), "callback_data": "pc:product_name"}],
                [{"text": "异步通知地址", "callback_data": "pc:notify_url"},
                 {"text": "同步跳转地址", "callback_data": "pc:return_url"}],
                [{"text": "轮询：%d 秒" % int(ep.get("poll_interval", 5)), "callback_data": "pc:poll_interval"},
                 {"text": "有效期：%d 秒" % int(ep.get("poll_timeout", 240)), "callback_data": "pc:poll_timeout"}],
                [{"text": "手动热重载", "callback_data": "a:payreload"},
                 {"text": "返回", "callback_data": "a:pay"}],
            ]
            _types = [str(x).strip().lower() for x in (ep.get("types") or [])]
            _lb = {"alipay": "支付宝", "wxpay": "微信支付", "qqpay": "QQ钱包", "bank": "网银"}
            _lb.update({str(k).strip().lower(): str(v) for k, v in (ep.get("type_labels") or {}).items()})
            rows.insert(-1, [{"text": ("[开] " if t in _types else "[关] ") + _lb.get(t, t.upper()),
                              "callback_data": "pty:" + t}
                             for t in ("alipay", "wxpay", "qqpay")])
            return await self.edit(chat_id, mid,
                                   "<b>易支付配置</b>\n点字段改值，改完自动写盘并通知聊天端热重载。",
                                   kb=self.kb(rows))
        if data.startswith("pty:"):
            t = data[4:].strip().lower()
            ep = self.cfg["epay"]
            cur = [str(x).strip().lower() for x in (ep.get("types") or [])]
            if t in cur:
                if len(cur) <= 1:
                    return await self.answer(cq, "至少留一种")
                cur.remove(t)
            else:
                cur.append(t)
            order = [x for x in ("alipay", "wxpay", "qqpay") if x in cur]
            order += [x for x in cur if x not in order]
            ep["types"] = order
            self.save_cfg()
            changed = await self.reload_chat()
            await self.answer(cq, "%s：%s" % (t, "开" if t in order else "关"))
            return await self.edit(chat_id, mid,
                                   "支付方式已更新：%s\n聊天端热重载：%s"
                                   % (" / ".join(order), changed), kb=self.back("paycfg"))
        if data.startswith("pt:"):
            field = data[3:]
            ep = self.cfg["epay"]
            if field == "default_type":
                cur = ep.get("default_type", "alipay")
                ep["default_type"] = "wxpay" if cur == "alipay" else "alipay"
                self.save_cfg()
                changed = await self.reload_chat()
                await self.answer(cq, "已切到 " + ep["default_type"])
                return await self.edit(chat_id, mid,
                                       "默认通道已切换为 <b>%s</b>。\n聊天端热重载：%s"
                                       % (ep["default_type"], changed), kb=self.back("paycfg"))
            return await self.answer(cq, "不支持")
        if data.startswith("pc:"):
            field = data[3:]
            self.pending[uid] = ("paycfg:" + field, 0)
            tips = {"api": "上游地址，例如 https://pay.example.com",
                    "pid": "商户号（纯数字）",
                    "key": "商户密钥（明文发送，发完建议撤回）",
                    "product_name": "商品名称，显示在收银台",
                    "notify_url": "异步通知地址，必须是公网可达",
                    "return_url": "同步跳转地址，支付完成回跳页",
                    "poll_interval": "轮询间隔秒数，建议 5",
                    "poll_timeout": "订单有效期秒数，建议 240"}
            await self.answer(cq, "发新值")
            return await self.edit(chat_id, mid,
                                   "改 <b>%s</b>，当前值：<code>%s</code>\n%s\n发新值过来。"
                                   % (field, html.escape(str(self.cfg["epay"].get(field, ""))),
                                      tips.get(field, "")), kb=self.back("paycfg"))
        if data == "a:payreload":
            changed = await self.reload_chat()
            await self.answer(cq, "已重载")
            return await self.edit(chat_id, mid, "聊天端热重载结果：%s" % changed,
                                   kb=self.back("paycfg"))
        if data == "a:code":
            self.pending[uid] = ("code_wait", 0)
            await self.answer(cq, "发「积分 数量」")
            return await self.edit(chat_id, mid,
                                   "发「积分 数量」，例如 <code>100 5</code> 生成 5 张 100 积分的兑换码。",
                                   kb=self.back("pay"))
        if data == "a:codes":
            rows = self.q("SELECT * FROM redeem ORDER BY rowid DESC LIMIT 15").fetchall()
            await self.answer(cq, "%d 条" % len(rows))
            if not rows:
                return await self.edit(chat_id, mid, "还没有兑换码。", kb=self.back("pay"))
            _crows = []
            for r in rows:
                d = dict(r)
                used = d.get("used_by")
                _crows.append((d.get("code"), "%d 分" % int(d.get("credits") or 0),
                               ("已被 %s 使用" % used) if used else "未使用"))
            return await self.edit_rich(chat_id, mid,
                                        md_table(["兑换码", "积分", "状态"], _crows),
                                        kb=self.back("pay"))
        if data == "a:prompt":
            await self.answer(cq, "提示词")
            await self.edit(chat_id, mid, "<b>提示词</b>", kb=self.back())
            return await self.prompt_list(chat_id)
        if data == "a:pexport":
            txt = self.phub.dump_all()
            path = os.path.join(os.path.dirname(self.cfg.get("db") or "."),
                                "提示词全量_%s.txt" % time.strftime("%Y%m%d-%H%M%S"))
            open(path, "w", encoding="utf-8").write(txt)
            await self.answer(cq, "导出中")
            form = aiohttp.FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field("caption", "全部提示词 %d 份，共 %d 字"
                           % (len(PROMPT_EDITABLE), len(txt)))
            with open(path, "rb") as f:
                form.add_field("document", f, filename=os.path.basename(path))
                try:
                    async with self.s.post(
                            "%s/sendDocument" % self.api,
                            data=form, timeout=aiohttp.ClientTimeout(total=120)) as r:
                        ok = (await r.json(content_type=None)).get("ok")
                except Exception:
                    ok = False
            os.remove(path)
            if not ok:
                await self.send(chat_id, "文件没发出去，改成文本分段发送。")
                for i in range(0, len(txt), 3800):
                    await self.send(chat_id, txt[i:i + 3800], html_mode=False)
            return
        if data == "a:inv":
            await self.answer(cq, "邀请")
            return await self.edit_rich(chat_id, mid, self.invite_text(), kb=self.invite_kb())
        if data == "a:settle":
            s1, v1 = await self.invite.settle_once()
            await self.answer(cq, "结算完成")
            return await self.edit(chat_id, mid,
                                   "结算完成：生效 <b>%d</b> 条。" % s1,
                                   kb=self.back("inv"))
        if data == "a:svc":
            await self.answer(cq, "状态")
            return await self.edit_rich(chat_id, mid, await self.svc_text(), kb=self.kb([
                [{"text": "重启聊天机器人", "callback_data": "a:restart"}],
                [{"text": "最近日志", "callback_data": "a:log"},
                 {"text": "只看报错", "callback_data": "a:logerr"}],
                [{"text": "返回", "callback_data": "a:home"}]]))
        if data == "a:restart":
            await self.answer(cq, "重启中")
            await asyncio.create_subprocess_exec("systemctl", "restart", "wbbot2")
            return await self.edit(chat_id, mid, "已下发重启，几秒后生效。", kb=self.back("svc"))
        if data in ("a:log", "a:logerr"):
            await self.answer(cq, "日志")
            txt = self.tail_log(60)
            if data == "a:logerr":
                keep = [l for l in txt.splitlines()
                        if any(k in l for k in ("ERROR", "WARNING", "Traceback", "异常", "失败"))]
                txt = "\n".join(keep[-40:]) or "最近没有报错。"
            return await self.edit(chat_id, mid, "<pre>%s</pre>" % html.escape(txt),
                                   kb=self.back("svc"))
        if data == "a:cast":
            await self.answer(cq, "群发")
            return await self.edit_rich(chat_id, mid, self.cast_panel_text(), kb=self.cast_panel_kb())
        if data in ("a:castall", "a:castactive", "a:castpaid"):
            scope = {"a:castall": "all", "a:castactive": "active", "a:castpaid": "paid"}[data]
            self.pending[uid] = ("cast_wait:" + scope, 0)
            n = len(self.cast_targets(scope))
            await self.answer(cq, "发内容")
            return await self.edit(chat_id, mid,
                                   "<b>范围：%s</b>（%d 人）\n\n把正文发过来。\n"
                                   "要发图片或文件，直接发过来，图说里写正文。"
                                   % (CAST_SCOPE_CN[scope], n),
                                   kb=self.kb([[{"text": "取消", "callback_data": "a:castcancel"}]]))
        if data == "a:castcancel":
            self.pending.pop(uid, None)
            await self.answer(cq, "已取消")
            return await self.edit_rich(chat_id, mid, self.cast_panel_text(), kb=self.cast_panel_kb())
        if data == "a:castok":
            act, payload = self.pending.pop(uid, ("", ""))
            if not str(act).startswith("cast"):
                return await self.answer(cq, "没有待发内容")
            scope = str(act).split(":")[1] if ":" in str(act) else "all"
            if isinstance(payload, dict):
                kind = payload.get("kind") or "text"
                body = payload.get("body") or ""
                fid = payload.get("file_id") or ""
            else:
                kind, body, fid = "text", str(payload or ""), ""
            if kind == "text" and len(body) > 4000:
                return await self.edit(chat_id, mid,
                                       "正文 %d 字，Telegram 单条上限 4096 字，压到 4000 字以内再发。"
                                       % len(body), kb=self.back("cast"))
            cid = self.cast_create(scope, kind, body, fid, uid)
            task = asyncio.create_task(self.cast_run(cid))
            self.cast_tasks[cid] = task
            await self.answer(cq, "开始群发 #%d" % cid)
            return await self.edit(chat_id, mid, self.cast_text(cid), kb=self.cast_kb(cid))
        if data.startswith("a:castview:"):
            cid = int(data.split(":")[-1])
            await self.answer(cq, "已刷新")
            return await self.edit(chat_id, mid, self.cast_text(cid), kb=self.cast_kb(cid))
        if data.startswith("a:caststop:"):
            cid = int(data.split(":")[-1])
            self.cast_stop.add(cid)
            self.q("UPDATE cast_log SET state='stopped', updated_at=? WHERE id=?"
                   " AND state IN ('pending','running','paused')", int(time.time()), cid)
            await self.answer(cq, "已下发中止")
            return await self.edit(chat_id, mid, self.cast_text(cid), kb=self.cast_kb(cid))
        if data.startswith("a:castresume:"):
            cid = int(data.split(":")[-1])
            r = self.cast_row(cid)
            if not r:
                return await self.answer(cq, "任务不存在")
            if r["state"] == "done":
                return await self.answer(cq, "这个任务已经发完了")
            old_task = self.cast_tasks.get(cid)
            if old_task and not old_task.done():
                return await self.answer(cq, "这个任务正在发送中")
            task = asyncio.create_task(self.cast_run(cid))
            self.cast_tasks[cid] = task
            await self.answer(cq, "继续 #%d" % cid)
            return await self.edit(chat_id, mid, self.cast_text(cid), kb=self.cast_kb(cid))
        if data.startswith("a:castretry:"):
            cid = int(data.split(":")[-1])
            rows = self.q("SELECT uid FROM cast_fail WHERE cast_id=? ORDER BY id", cid).fetchall()
            ids = [int(r["uid"]) for r in rows]
            if not ids:
                return await self.answer(cq, "没有失败记录")
            src = self.cast_row(cid)
            scope = "uids:" + ",".join(str(x) for x in ids[:200])
            ncid = self.cast_create(scope, src["kind"], src["body"] or "",
                                    src["file_id"] or "", uid)
            await self.answer(cq, "补发任务 #%d" % ncid)
            asyncio.create_task(self.cast_run(ncid))
            return await self.edit(chat_id, mid,
                                   "已建补发任务 <b>#%d</b>，可达目标 %d 人（不可达的已剔除）。"
                                   % (ncid, len(self.cast_targets(scope))),
                                   kb=self.kb([[{"text": "查看进度", "callback_data": "a:castview:%d" % ncid}],
                                               [{"text": "返回", "callback_data": "a:cast"}]]))
        if data.startswith("a:castfail:"):
            cid = int(data.split(":")[-1])
            await self.answer(cq, "失败明细")
            return await self.edit_rich(chat_id, mid, self.cast_fail_text(cid),
                                        kb=self.kb([[{"text": "补发失败名单",
                                                      "callback_data": "a:castretry:%d" % cid}],
                                                    [{"text": "返回", "callback_data": "a:cast"}]]))
        if data == "a:casthist":
            await self.answer(cq, "历史")
            return await self.edit_rich(chat_id, mid, self.cast_hist_text(),
                                        kb=self.back("cast"))

        if data.startswith("u:"):
            target = int(data[2:])
            u = self.store.get_user(target)
            if not u:
                return await self.answer(cq, "用户不存在")
            await self.answer(cq, "用户 %d" % target)
            return await self.edit(chat_id, mid, self.user_text(target),
                                   kb=self.user_kb(target, u["banned"]))
        if data.startswith("o:"):
            no = data[2:]
            t = self.order_detail(no)
            if not t:
                return await self.answer(cq, "订单不存在")
            o = self.store.get_order(no)
            await self.answer(cq, ORDER_CN.get(o["status"], o["status"]))
            return await self.edit(chat_id, mid, t, kb=self.order_kb(no, o["status"]))
        if data.startswith("of:"):
            no = data[3:]
            o = self.store.mark_paid(no, "MANUAL")
            if not o:
                return await self.answer(cq, "补单失败")
            await self.invite.on_pay(o)
            await self.answer(cq, "已补单")
            return await self.edit(chat_id, mid, self.order_detail(no),
                                   kb=self.order_kb(no, "paid"))
        if data.startswith("oe:"):
            no = data[3:]
            self.store.mark_expired(no)
            await self.answer(cq, "已作废")
            return await self.edit(chat_id, mid, self.order_detail(no),
                                   kb=self.order_kb(no, "expired"))
        if data.startswith("ac:") or data.startswith("ad:"):
            target = int(data[3:])
            kind = "credit_add" if data[1] == "c" else "credit_sub"
            self.pending[uid] = (kind, target)
            await self.answer(cq, "发数字")
            return await self.edit(chat_id, mid,
                                   "给用户 <code>%d</code> %s积分，发个数字过来（例如 100）。"
                                   % (target, "增加" if kind == "credit_add" else "扣除"),
                                   kb=self.back("user"))
        if data.startswith("ab:"):
            target = int(data[3:])
            u = self.store.get_user(target)
            if not u:
                return await self.answer(cq, "用户不存在")
            self.store.set_banned(target, not u["banned"])
            u = self.store.get_user(target)
            await self.answer(cq, "已%s" % ("封禁" if u["banned"] else "解封"))
            return await self.edit(chat_id, mid, self.user_text(target),
                                   kb=self.user_kb(target, u["banned"]))
        if data.startswith("ah:"):
            target = int(data[3:])
            rows = self.store.credit_history(target, 20)
            if not rows:
                return await self.answer(cq, "没有流水")
            _rows = [(cn_day(r["ts"]), "%+d" % int(r["delta"]), r["reason"] or "—",
                      r["balance"] or 0) for r in rows]
            await self.answer(cq, "流水")
            md = ("**用户 %d 流水**（余额 %d）\n\n" % (target, self.store.balance(target))
                  + md_table(["时间", "变动", "原因", "余额"], _rows))
            return await self.edit_rich(chat_id, mid, md, kb=self.back("user"))
        if data.startswith("ao:"):
            target = int(data[3:])
            rows = self.store.orders_of(target, 10)
            await self.answer(cq, "订单")
            return await self.edit_rich(chat_id, mid, self.orders_text(rows, "用户 %d 的订单" % target),
                                        kb=self.back("user"))
        if data.startswith("us:"):
            target = int(data[3:])
            self.pending[uid] = ("usermsg", target)
            await self.answer(cq, "发内容")
            return await self.edit(chat_id, mid,
                                   "发要送给用户 <code>%d</code> 的内容，下一条消息即发送。" % target,
                                   kb=self.back("user"))
        if data.startswith("p:"):
            alias = data[2:]
            i = self.phub.info(alias) or {}
            await self.answer(cq, alias)
            txt = ("<b>%s</b>（%s）\n文件：%s\n字数：%d\n行数：%d\n备份：%d 份\n\n%s"
                   % (PROMPT_EXPLAIN.get(alias, (alias,))[0], alias, i.get("file", "—"),
                      i.get("chars", 0), i.get("lines", 0), i.get("backups", 0),
                      PROMPT_EXPLAIN.get(alias, ("", "", "", ""))[1]))
            return await self.edit(chat_id, mid, txt, kb=self.kb([
                [{"text": "看全文（发文件）", "callback_data": "pdl:%s" % alias},
                 {"text": "备份列表", "callback_data": "pb:%s" % alias}],
                [{"text": "改全文", "callback_data": "pw:%s" % alias},
                 {"text": "传文件改", "callback_data": "pf:%s" % alias}],
                [{"text": "追加内容", "callback_data": "pg:%s" % alias},
                 {"text": "对比上一版", "callback_data": "pdd:%s" % alias}],
                [{"text": "回滚上一版", "callback_data": "pu:%s" % alias},
                 {"text": "回出厂版", "callback_data": "pr:%s" % alias}],
                [{"text": "返回", "callback_data": "a:prompt"}]]))
        if data.startswith("pv:"):
            alias = data[3:]
            if self.phub.read(alias) is None:
                await self.answer(cq, "没有这份文件")
                return await self.edit(chat_id, mid, "没有这份文件。", kb=self.back("prompt"))
            await self.answer(cq, "发文件")
            return await self.export_one(chat_id, alias)
        if data.startswith("pb:"):
            alias = data[3:]
            baks = self.phub.backups(alias)
            await self.answer(cq, "%d 份" % len(baks))
            if not baks:
                return await self.edit(chat_id, mid, "还没有备份。", kb=self.back("prompt"))
            _brows = [(b["name"], "%d 字节" % b["size"], cn_dt(b["ts"])) for b in baks]
            rows = [[{"text": "回滚到 %s" % b["name"], "callback_data": "pbr:%s:%s" % (alias, b["name"])}]
                    for b in baks[:8]]
            rows.append([{"text": "返回", "callback_data": "p:%s" % alias}])
            return await self.edit_rich(chat_id, mid,
                                        md_table(["备份名", "大小", "时间"], _brows),
                                        kb=self.kb(rows))
        if data.startswith("pf:"):
            alias = data[3:]
            self.pending[uid] = ("pwrite:" + alias, 0)
            await self.answer(cq, "发文件")
            return await self.edit(chat_id, mid,
                                   "把 <b>%s</b> 的新全文存成 .txt / .md / .docx 发过来。\n"
                                   "文件名写成 <code>%s</code> 或 <code>%s</code> 都认，先备份再覆盖。"
                                   % (PROMPT_EXPLAIN.get(alias, (alias,))[0], alias,
                                      (PROMPT_EDITABLE.get(alias) or [alias])[0]),
                                   kb=self.kb([[{"text": "返回", "callback_data": "p:%s" % alias}]]))
        if data.startswith("pdl:"):
            await self.answer(cq, "发文件")
            return await self.export_one(chat_id, data[4:])
        if data.startswith("pfok:"):
            _, alias, stamp = data.split(":", 2)
            path = self.upload_path(alias, stamp, uid)
            if not os.path.exists(path):
                await self.answer(cq, "已过期")
                return await self.edit(chat_id, mid, "这次上传已过期，重新发一次文件。",
                                       kb=self.back("prompt"))
            text = open(path, encoding="utf-8").read()
            res = self.phub.write(alias, text, actor=uid, tag="file")
            ok = res[0] if isinstance(res, tuple) else bool(res)
            msg = res[1] if isinstance(res, tuple) and len(res) > 1 else ("已保存" if ok else "没写进去")
            try:
                os.remove(path)
            except Exception:
                pass
            await self.answer(cq, "已覆盖" if ok else "没写进去")
            return await self.edit(chat_id, mid,
                                   "%s\n当前 %d 字，备份 %d 份，已即时生效。"
                                   % (msg, len(self.phub.read(alias) or ""), len(self.phub.backups(alias))),
                                   kb=self.kb([[{"text": "看全文", "callback_data": "pv:%s" % alias}],
                                               [{"text": "返回", "callback_data": "p:%s" % alias}]]))
        if data.startswith("pfno:"):
            _, alias, stamp = data.split(":", 2)
            try:
                os.remove(self.upload_path(alias, stamp, uid))
            except Exception:
                pass
            await self.answer(cq, "已取消")
            return await self.edit(chat_id, mid, "已取消，原文没动。",
                                   kb=self.kb([[{"text": "返回", "callback_data": "p:%s" % alias}]]))
        if data.startswith("pw:"):
            alias = data[3:]
            self.pending[uid] = ("pwrite:" + alias, 0)
            await self.answer(cq, "发正文")
            return await self.edit(chat_id, mid,
                                   "把 <b>%s</b> 的新全文发过来：直接贴文字，或者把 .txt / .md / .docx 文件发过来都行。\n"
                                   "先自动备份上一版再覆盖，长文建议发文件。" % alias,
                                   kb=self.back("prompt"))
        if data.startswith("pg:"):
            alias = data[3:]
            self.pending[uid] = ("pappend:" + alias, 0)
            await self.answer(cq, "发追加内容")
            return await self.edit(chat_id, mid,
                                   "要往 <b>%s</b> 末尾追加的内容发过来。" % alias,
                                   kb=self.back("prompt"))
        if data.startswith("pdd:"):
            alias = data[3:]
            try:
                out = self.phub.diff(alias, None)
            except Exception as e:
                out = "对比失败：%s" % e
            await self.answer(cq, "对比")
            out = out or "与上一版没有差异。"
            for i in range(0, len(out), 3800):
                await self.send(chat_id, out[i:i + 3800], html_mode=False)
            return
        if data.startswith("pbr:"):
            _, alias, bak = data.split(":", 2)
            ok, out = self.phub.restore(alias, bak, actor=uid)
            await self.answer(cq, "已回滚" if ok else "回滚失败")
            return await self.edit(chat_id, mid, out, kb=self.back("prompt"))
        if data.startswith("pu:"):
            ok, out = self.phub.restore(data[3:], None, actor=uid)
            await self.answer(cq, "已回滚" if ok else "回滚失败")
            return await self.edit(chat_id, mid, out, kb=self.back("prompt"))
        if data.startswith("pr:"):
            ok, out = self.phub.reset_factory(data[3:], actor=uid)
            await self.answer(cq, "已回出厂")
            return await self.edit(chat_id, mid, out, kb=self.back("prompt"))
        return await self.answer(cq, "｜")

    # ------------------------------------------------------------------ 待办输入
    async def apply_pending(self, chat_id, uid, action, payload, text):
        if await self.chanpool_pending(chat_id, uid, action, payload, text):
            return
        if action == "md_name":
            name = (text or "").strip()[:40]
            if not name:
                return await self.send(chat_id, "名字是空的，重新发一次。")
            _mid = self.store.mode_add(name, "", "", "free", 0, 0)
            self.pending[uid] = ("md_intro:%d" % _mid, 0)
            log.info("mode draft created id=%s name=%s actor=%s", _mid, name, uid)
            return await self.send(chat_id,
                                   "已建草稿 <b>#%d %s</b>。\n"
                                   "第 2 步 / 4：写简介（用户在选择页看到，一句话说清它干什么；发 - 跳过）。"
                                   % (_mid, html.escape(name)),
                                   kb=self.kb([[{"text": "返回", "callback_data": "md:v:%d" % _mid}]]))
        if action.startswith("md_intro:"):
            _mid = int(action.split(":", 1)[1])
            intro = (text or "").strip()
            if intro in ("-", "跳过"):
                intro = ""
            self.store.mode_update(_mid, intro=intro[:200])
            self.pending[uid] = ("md_prompt:%d" % _mid, 0)
            return await self.send(chat_id,
                                   "第 3 步 / 4：发提示词正文。\n"
                                   "直接贴文字，或者发 .txt / .md / .docx 文件（1 MB 内）。\n"
                                   "这段会整段替换默认提示词（不合并），每轮生效。",
                                   kb=self.kb([[{"text": "返回", "callback_data": "md:v:%d" % _mid}]]))
        if action.startswith("md_prompt:"):
            _mid = int(action.split(":", 1)[1])
            body = (text or "").strip()
            if not body:
                return await self.send(chat_id, "正文是空的，重新发。")
            self.store.mode_update(_mid, prompt=body)
            await self.send(chat_id, "已收下 %d 字。" % len(body))
            return await self.mode_ask_price(chat_id, _mid)
        if action.startswith("md_pv:"):
            _, _m, _type = action.split(":", 2)
            try:
                v = float((text or "").strip())
            except ValueError:
                return await self.send(chat_id, "要填数字，例如 5 或 1.5。")
            if v < 0:
                v = 0
            self.store.mode_update(int(_m), price_type=_type, price_value=v)
            return await self.mode_pub_page(chat_id, int(_m))
        if action == "gray_add":
            _g = self.cfg.setdefault("official_gray", {"enabled": True, "uids": []})
            _g.setdefault("uids", [])
            got = [x for x in (text or "").replace(",", " ").split() if x.isdigit()]
            if not got:
                return await self.send(chat_id, "发数字 UID，多个用空格隔开。",
                                       kb=self.kb([[{"text": "返回", "callback_data": "g:l"}]]))
            add = 0
            for x in got:
                if int(x) not in [int(v) for v in _g["uids"]]:
                    _g["uids"].append(int(x))
                    add += 1
            _g["enabled"] = True
            self.save_cfg()
            await self.reload_chat()
            return await self.send(chat_id, "已加入 %d 个 UID，当前灰度名单 %d 人。"
                                   % (add, len(_g["uids"])), kb=self.kb([[{"text": "返回", "callback_data": "g:l"}]]))
        if action == "tk_reply":
            tid = int(payload)
            row = self.tickets.get(tid)
            if not row:
                return await self.send(chat_id, "工单不存在。")
            if row["status"] == "closed":
                return await self.send(chat_id, "工单已关闭，先点「重新打开」再回复。",
                                       kb=self.kb([[{"text": "回到工单", "callback_data": "tk:v:%d" % tid}]]))
            if not (text or "").strip():
                return await self.send(chat_id, "回复内容为空，重新发一次。")
            self.tickets.add_msg(tid, uid, "admin", text.strip())
            if row["status"] == "open":
                self.tickets.set_status(tid, "processing", uid)
            await self.send(chat_id, "已回复工单 #%d。" % tid,
                            kb=self.kb([[{"text": "回到工单", "callback_data": "tk:v:%d" % tid}]]))
            await self.notify_user(int(row["uid"]),
                                   "<b>工单 #%d 有新回复</b>\n%s" % (tid, text.strip()),
                                   tid)
            return
        if action == "search":
            if text.isdigit():
                t = self.user_text(int(text))
                if t:
                    u = self.store.get_user(int(text))
                    return await self.send(chat_id, t, kb=self.user_kb(int(text), u["banned"]))
            txt, kb = self.user_list(0, text)
            return await self.send_rich(chat_id, txt, kb=kb)
        if action == "findorder":
            t = self.order_detail(text)
            if not t:
                return await self.send(chat_id, "没有这个订单。", kb=self.back("ol:all:0"))
            o = self.store.get_order(text)
            return await self.send(chat_id, t, kb=self.order_kb(text, o["status"]))
        if action.startswith("paycfg:"):
            field = action.split(":", 1)[1]
            val = text.strip()
            ep = self.cfg["epay"]
            if field in ("poll_interval", "poll_timeout"):
                if not val.isdigit():
                    return await self.send(chat_id, "这里要填数字。")
                ep[field] = int(val)
            elif field == "pid":
                if not val.isdigit():
                    return await self.send(chat_id, "商户号是数字。")
                ep[field] = val
            else:
                ep[field] = val
            self.save_cfg()
            changed = await self.reload_chat()
            shown = "已设置" if field == "key" else html.escape(str(ep.get(field)))
            return await self.send(chat_id,
                                   "已保存 <b>%s</b>：%s\n聊天端热重载：%s"
                                   % (field, shown, changed), kb=self.back("paycfg"))
        if action.startswith("pwrite:"):
            alias = action.split(":", 1)[1]
            res = self.phub.write(alias, text, actor=uid)
            ok = res[0] if isinstance(res, tuple) else bool(res)
            msg = res[1] if isinstance(res, tuple) and len(res) > 1 else ("已保存" if ok else "保存失败")
            return await self.send(chat_id, "%s\n当前 %d 字，备份 %d 份，已即时生效。"
                                   % (msg, len(self.phub.read(alias) or ""),
                                      len(self.phub.backups(alias))), kb=self.back("prompt"))
        if action.startswith("pappend:"):
            alias = action.split(":", 1)[1]
            res = self.phub.append(alias, text, actor=uid)
            ok = res[0] if isinstance(res, tuple) else bool(res)
            msg = res[1] if isinstance(res, tuple) and len(res) > 1 else ("已追加" if ok else "追加失败")
            return await self.send(chat_id, "%s\n当前 %d 字，已即时生效。"
                                   % (msg, len(self.phub.read(alias) or "")), kb=self.back("prompt"))
        if action == "code_wait":
            parts = text.split()
            if len(parts) != 2 or not all(p.isdigit() for p in parts):
                return await self.send(chat_id, "格式不对，发「积分 数量」，例如 100 5")
            credits, cnt = int(parts[0]), min(50, int(parts[1]))
            codes = self.gen_codes(credits, cnt, actor=uid)
            return await self.send_rich(
                chat_id, "**已生成 %d 张**（每张 %d 积分）\n\n" % (len(codes), credits)
                + md_table(["兑换码", "积分"], [(c, credits) for c in codes]),
                kb=self.back("pay"))
        if action == "usermsg":
            mid = await self.send(payload, text)
            return await self.send(chat_id, "已发送给用户 %d。" % payload if mid else "发送失败。",
                                   kb=self.back("user"))
        if action.startswith("cast_wait"):
            scope = action.split(":")[1] if ":" in action else "all"
            scope_cn = CAST_SCOPE_CN.get(scope, "全部用户")
            n = len(self.cast_targets(scope))
            self.pending[uid] = ("cast:" + scope, {"kind": "text", "body": text, "file_id": ""})
            return await self.send(chat_id,
                                   "<b>确认群发</b>\n范围：%s（%d 人）\n类型：纯文本\n\n正文：\n%s"
                                   % (scope_cn, n, html.escape(text)),
                                   kb=self.kb([[{"text": "确认发送", "callback_data": "a:castok"},
                                                {"text": "取消", "callback_data": "a:castcancel"}]]))
        if action in ("credit_add", "credit_sub"):
            if not text.lstrip("+-").isdigit():
                return await self.send(chat_id, "请输入数字，例如 100。")
            n = int(text.lstrip("+-"))
            if action == "credit_sub":
                n = -abs(n)
            self.store.add_credits(payload, n, reason="admin", actor=uid)
            return await self.send(chat_id, "已调整用户 %d 的积分 %+d，当前余额 <b>%d</b>。"
                                   % (payload, n, self.store.balance(payload)),
                                   kb=self.back("user"))


def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = json.load(open(CFG_PATH, encoding="utf-8"))
    bot = AdminBot(cfg)
    if "--set-token" in sys.argv:
        i = sys.argv.index("--set-token")
        tok = sys.argv[i + 1] if len(sys.argv) > i + 1 else ""
        cfg.setdefault("admin_bot", {})["token"] = tok.strip()
        configstore.write(CFG_PATH, cfg)
        print("token 已写入（%d 字符）" % len(tok.strip()))
        return 0
    if "--selftest" in sys.argv:
        print("== 运营概览 ==\n" + bot.overview())
        print("\n== 数据看板 ==\n" + bot.board())
        print("\n== 主面板 ==")
        for row in bot.main_kb()["inline_keyboard"]:
            print("  " + " | ".join(b["text"] for b in row))
        txt, _ = bot.user_list(0)
        print("\n== 用户列表 ==\n" + txt)
        txt, _ = bot.order_list("all", 0)
        print("\n== 订单列表 ==\n" + txt)
        print("\n== 邀请 ==\n" + bot.invite_text())
        return 0
    try:
        return asyncio.run(bot.run())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
