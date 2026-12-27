# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""真寻 AI 中心小程序（Telegram Web App）。

一个页面五个标签：积分与用量 / 充值 / VIP 会员 / 邀请好友 / 工单支持。
鉴权走 Telegram initData → mahiro_tokens（与任务中心 / 画室同一本账号簿）。
"""
import asyncio
import logging
import os
import secrets
import sqlite3
import time

from aiohttp import web

import pay
import timebase as tb
from mahiro_tasks import verify_init_data
from tickets import (TAGS as TK_TAGS, PRIORITIES as TK_PRIORITIES,
                     tag_name as tk_tag, status_name as tk_status,
                     priority_name as tk_prio)

log = logging.getLogger("center")

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, X-Mahiro-Token",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}


def _json(data, status=200):
    return web.json_response(data, status=status, headers=CORS)


class MahiroCenter:
    def __init__(self, bot):
        self.bot = bot
        self.cfg = bot.cfg
        self.db = self.cfg.get("db") or "/opt/wbbot2/data/bot.db"

    def _conn(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _uid(self, request):
        tok = (request.headers.get("X-Mahiro-Token") or "").strip()
        if not tok:
            return 0
        with self._conn() as c:
            r = c.execute("SELECT user_id FROM mahiro_tokens WHERE token=?", (tok,)).fetchone()
        return int(r["user_id"]) if r else 0

    # ------------------------------------------------------------------ 数据
    def _quota(self, uid):
        st = self.bot.store
        u = st.get_user(uid) or {}
        day0 = tb.cn_day_start()
        c = st.conn()
        today_spent = c.execute(
            "SELECT COALESCE(SUM(-delta),0) n FROM credit_log "
            "WHERE user_id=? AND delta<0 AND ts>=?", (uid, day0)).fetchone()["n"]
        total_chats = c.execute(
            "SELECT COALESCE(SUM(used),0) n FROM daily WHERE user_id=?", (uid,)).fetchone()["n"]
        week = []
        for i in range(6, -1, -1):
            s0 = day0 - i * 86400
            n = c.execute(
                "SELECT COALESCE(SUM(-delta),0) n FROM credit_log "
                "WHERE user_id=? AND delta<0 AND ts>=? AND ts<?",
                (uid, s0, s0 + 86400)).fetchone()["n"]
            week.append(int(n or 0))
        cr = self.cfg.get("credits") or {}
        return {
            "week": week,
            "balance": int(u.get("credits") or 0),
            "available": st.available(uid),
            "debt": max(0, int(u.get("debt") or 0)),
            "today_used": st.daily_used(uid),
            "total_chats": int(total_chats or 0),
            "today_spent": int(today_spent or 0),
            "per_yuan": self.bot.per_yuan(),
            "price": {"chat": int(cr.get("chat", 1)), "tool": int(cr.get("tool", 2)),
                      "long": int(cr.get("long", 2)),
                      "long_min": int(cr.get("long_min", 4)),
                      "long_max": int(cr.get("long_max", 10))},
            "history": [{"ts": int(r["ts"] or 0), "delta": int(r["delta"] or 0),
                         "reason": r["reason"] or "", "balance": int(r["balance"] or 0)}
                        for r in st.credit_history(uid, 30)],
        }

    def _vip(self, uid):
        b = self.bot
        plans = b.vip_plans()
        out_plans = []
        for pid, p in plans.items():
            lim = p.get("limits") or {}
            out_plans.append({
                "id": pid, "name": p.get("name") or pid,
                "price": float(p.get("price") or 0),
                "orig_price": float(p.get("orig_price") or 0) or float(p.get("price") or 0),
                "days": int(p.get("days") or 30),
                "auto_renew": bool(p.get("auto_renew")),
                "limits": {"h5": float(lim.get("h5") or 0),
                           "week": float(lim.get("week") or 0),
                           "month": float(lim.get("month") or 0)},
            })
        sub = b.vip_sub(uid)
        sub_out, usage = None, {}
        if sub:
            p = b.vip_plan(sub.get("plan")) or {}
            sub_out = {"plan": sub.get("plan"), "name": p.get("name") or sub.get("plan"),
                       "expires_at": int(sub.get("expires_at") or 0),
                       "auto_renew": bool(sub.get("auto_renew"))}
            lim = p.get("limits") or {}
            now = time.time()
            for key, secs in (("h5", 5 * 3600), ("week", 7 * 86400), ("month", 30 * 86400)):
                if lim.get(key):
                    usage[key] = {"used": round(b.store.vip_usage_sum(uid, now - secs), 1),
                                  "limit": float(lim[key])}
        hold = b.store.vip_coupon_hold_get(uid)
        coupon = None
        if hold:
            c = b.vip_coupon(hold.get("code"))
            if c and not b.store.vip_coupon_used(hold["code"], uid):
                coupon = {"code": hold["code"], "percent": float(c.get("percent") or 10)}
        return {"enabled": bool(plans), "plans": out_plans, "sub": sub_out,
                "usage": usage, "coupon": coupon}

    def _invite(self, uid):
        b = self.bot
        code = b.store.invite_code_of(uid)
        st = b.store.invite_stat_of(uid)
        tiers = b.invite.jackpot_tiers()
        valid = int(st["valid_invited"])
        nxt = None
        for t, lo, hi in tiers:
            if valid < t:
                nxt = [int(t), int(lo), int(hi)]
                break
        conf = self.cfg.get("invite") or {}
        return {
            "code": code, "link": b.invite.link(code),
            "total_invited": int(st["total_invited"]),
            "valid_invited": valid,
            "total_reward": int(st["total_reward"]),
            "tiers": [[int(t), int(lo), int(hi)] for t, lo, hi in tiers],
            "next": nxt,
            "signup_invitee": int(conf.get("signup_invitee", 0) or 0),
            "signup_amount": int(conf.get("signup_amount", 0) or 0),
            "signup_after": int(conf.get("signup_after", 0) or 0),
            "signup_after_amount": int(conf.get("signup_after_amount", 0) or 0),
            "need_chats": b.invite.need_chats(),
            "channel": b.invite.channel_name(),
        }

    def _pay(self, uid):
        b = self.bot
        orders = []
        for o in b.store.orders_of(uid, 8):
            orders.append({"no": o["out_trade_no"], "credits": int(o["credits"] or 0),
                           "money": float(o["money"] or 0), "status": o["status"],
                           "created_at": int(o["created_at"] or 0),
                           "plan": o.get("plan") or ""})
        return {"balance": b.store.balance(uid), "per_yuan": b.per_yuan(),
                "min": b.MIN_YUAN, "max": b.MAX_YUAN,
                "tiers": list(b.TIERS),
                "methods": [{"type": t, "name": n} for t, n in b.pay_methods()],
                "orders": orders}

    def _ticket_brief(self, d):
        return {"id": int(d["id"]), "tag": d.get("tag") or "other",
                "tag_name": tk_tag(d.get("tag")),
                "priority": d.get("priority") or "normal",
                "priority_name": tk_prio(d.get("priority")),
                "status": d.get("status") or "open",
                "status_name": tk_status(d.get("status")),
                "created_at": int(d.get("created_at") or 0),
                "updated_at": int(d.get("updated_at") or 0)}

    def _tickets(self, uid):
        return [self._ticket_brief(dict(r)) for r in self.bot.tickets.mine(uid, 20)]

    def _overview(self, uid):
        u = self.bot.store.get_user(uid) or {}
        return {"ok": True, "user_id": uid,
                "first_name": str(u.get("first_name") or ""),
                "username": str(u.get("username") or ""),
                "quota": self._quota(uid), "vip": self._vip(uid),
                "invite": self._invite(uid), "pay": self._pay(uid),
                "tickets": self._tickets(uid),
                "ticket_meta": {"tags": [{"v": t, "n": n} for t, n in TK_TAGS],
                                "priorities": [{"v": t, "n": n} for t, n in TK_PRIORITIES]}}

    # ------------------------------------------------------------------ 页面 / 鉴权
    async def h_page(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mahiro_centerapp.html")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="centerapp missing", status=500)
        return web.Response(text=text, content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-cache"})

    async def h_logo(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mahiro_centerapp_logo.png")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except Exception:
            return web.Response(text="", status=404)
        return web.Response(body=data, content_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def h_auth(self, request):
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
                c.execute("UPDATE mahiro_tokens SET last_seen=? WHERE token=?", (now, tok))
            else:
                tok = "mh-" + secrets.token_hex(24)
                c.execute("INSERT INTO mahiro_tokens(token,user_id,username,first_name,"
                          "created_at,last_seen) VALUES(?,?,?,?,?,?)",
                          (tok, uid, user.get("username"), user.get("first_name"), now, now))
            c.commit()
        out = self._overview(uid)
        out.update({"token": tok, "username": user.get("username"),
                    "first_name": user.get("first_name")})
        return _json(out)

    async def h_overview(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        return _json(self._overview(uid))

    # ------------------------------------------------------------------ 充值 / VIP 下单
    async def h_pay_order(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            yuan = int(body.get("yuan") or 0)
        except Exception:
            yuan = 0
        if yuan < self.bot.MIN_YUAN or yuan > self.bot.MAX_YUAN:
            return _json({"error": "金额需在 %d ~ %d 元之间"
                                   % (self.bot.MIN_YUAN, self.bot.MAX_YUAN)}, 400)
        ptype = str(body.get("type") or "").strip().lower() or None
        allow = [t for t, _ in self.bot.pay_methods()]
        if ptype and allow and ptype not in allow:
            return _json({"error": "不支持的支付方式"}, 400)
        credits = max(1, int(round(yuan * self.bot.per_yuan())))
        try:
            ok, res, order_no, ptype, real_money = await pay.create_order(
                self.bot.s, self.cfg, uid, float(yuan), credits, pay_type=ptype)
        except Exception as e:
            log.warning("center pay order error uid=%s: %s", uid, e, exc_info=True)
            return _json({"error": "下单失败，请稍后再试"}, 502)
        if not ok:
            log.warning("center pay create failed uid=%s yuan=%s: %s", uid, yuan, str(res)[:200])
            return _json({"error": "下单失败：%s" % str(res)[:200]}, 502)
        self.bot.store.add_order(order_no, uid, credits, float(yuan), ptype)
        asyncio.create_task(self.bot.poll_order(order_no, credits, float(yuan)))
        log.info("center pay order %s uid=%s yuan=%s credits=%s type=%s",
                 order_no, uid, yuan, credits, ptype)
        return _json({"ok": True, "order_no": order_no, "money": float(yuan),
                      "credits": credits, "url": res, "pay_type": ptype,
                      "pay_name": self.bot.pay_method_name(ptype),
                      "real_money": float(real_money or 0)})

    async def h_vip_order(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        pid = str(body.get("pid") or "")
        p = self.bot.vip_plan(pid)
        if not p:
            return _json({"error": "没有这个套餐"}, 404)
        money = float(p.get("price") or 0)
        if money <= 0:
            return _json({"error": "这个套餐还没定价"}, 400)
        _orig = money
        coupon, off = "", 0.0
        hold = self.bot.store.vip_coupon_hold_get(uid)
        if hold:
            cc = self.bot.vip_coupon(hold.get("code"))
            if cc and not self.bot.store.vip_coupon_used(hold["code"], uid):
                if not p.get("auto_renew"):
                    coupon = hold["code"].strip().upper()
                    off = float(cc.get("percent") or 10)
                    money = round(money * (100 - off) / 100.0, 2)
            else:
                self.bot.store.vip_coupon_hold_clear(uid)
        try:
            ok, res, order_no, ptype, real_money = await pay.create_order(
                self.bot.s, self.cfg, uid, money, 0)
        except Exception as e:
            log.warning("center vip order error uid=%s: %s", uid, e, exc_info=True)
            return _json({"error": "下单失败，请稍后再试"}, 502)
        if not ok:
            return _json({"error": "下单失败：%s" % str(res)[:200]}, 502)
        self.bot.store.add_order(order_no, uid, 0, money, ptype, plan=pid,
                                 days=int(p.get("days") or 30),
                                 auto_renew=1 if p.get("auto_renew") else 0,
                                 coupon=coupon)
        asyncio.create_task(self.bot.poll_order(order_no, 0, money))
        log.info("center vip order %s uid=%s plan=%s money=%s type=%s coupon=%s",
                 order_no, uid, pid, money, ptype, coupon or "-")
        return _json({"ok": True, "order_no": order_no, "money": money, "url": res,
                      "pay_type": ptype, "pay_name": self.bot.pay_method_name(ptype),
                      "plan": pid, "plan_name": p.get("name") or pid,
                      "orig_money": _orig, "coupon": coupon,
                      "coupon_off": off, "real_money": float(real_money or 0)})

    async def h_coupon(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        code = str(body.get("code") or "").strip().upper()
        c = self.bot.vip_coupon(code)
        if not c:
            return _json({"error": "优惠券不存在或已失效"}, 404)
        if self.bot.store.vip_coupon_used(code, uid):
            return _json({"error": "这张优惠券你已经用过一次了"}, 400)
        self.bot.store.vip_coupon_hold_set(uid, code)
        return _json({"ok": True, "code": code, "percent": float(c.get("percent") or 10)})

    async def h_order(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        no = str(request.match_info.get("no") or "")
        o = self.bot.store.get_order(no)
        if not o or int(o["uid"]) != uid:
            return _json({"error": "订单不存在"}, 404)
        return _json({"ok": True, "status": o["status"],
                      "credits": int(o["credits"] or 0),
                      "money": float(o["money"] or 0),
                      "plan": o.get("plan") or ""})

    # ------------------------------------------------------------------ 工单
    async def h_ticket_new(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        tag = str(body.get("tag") or "other")
        if tag not in dict(TK_TAGS):
            tag = "other"
        prio = str(body.get("priority") or "normal")
        if prio not in dict(TK_PRIORITIES):
            prio = "normal"
        text = str(body.get("body") or "").strip()
        if not text:
            return _json({"error": "内容不能为空"}, 400)
        text = text[:4000]
        tid = self.bot.tickets.create(uid, tag, text, [], priority=prio)
        log.info("center ticket new tid=%s uid=%s tag=%s prio=%s", tid, uid, tag, prio)
        try:
            await self.bot.tk_notify_owners(tid)
        except Exception:
            log.warning("center ticket notify failed tid=%s", tid, exc_info=True)
        return _json({"ok": True, "id": int(tid)})

    async def h_ticket_reply(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            tid = int(body.get("id") or 0)
        except Exception:
            tid = 0
        row = self.bot.tickets.get(tid)
        if not row or int(row["uid"]) != uid:
            return _json({"error": "没有这张工单"}, 404)
        if row["status"] == "closed":
            return _json({"error": "工单已关闭，不能再回复。要补充请新开一单。"}, 400)
        text = str(body.get("body") or "").strip()
        if not text:
            return _json({"error": "内容不能为空"}, 400)
        self.bot.tickets.add_msg(tid, uid, "user", text[:4000], [])
        try:
            await self.bot.tk_notify_owners(tid, extra="用户补充了内容")
        except Exception:
            log.warning("center ticket notify failed tid=%s", tid, exc_info=True)
        return _json({"ok": True})

    async def h_ticket_detail(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "未登录"}, 401)
        try:
            tid = int(request.match_info.get("tid") or 0)
        except Exception:
            tid = 0
        row = self.bot.tickets.get(tid)
        if not row or int(row["uid"]) != uid:
            return _json({"error": "没有这张工单"}, 404)
        msgs = []
        for m in self.bot.tickets.msgs(tid):
            msgs.append({"id": int(m["id"]), "role": m["role"], "body": m["body"] or "",
                         "media": len(self.bot.tickets.media_of(m)),
                         "ts": int(m["created_at"] or 0)})
        return _json({"ok": True, "ticket": self._ticket_brief(dict(row)), "msgs": msgs})


def install(app, bot):
    m = MahiroCenter(bot)
    app.router.add_get("/mahiro/centerapp", m.h_page)
    app.router.add_get("/mahiro/centerapp/", m.h_page)
    app.router.add_get("/mahiro/centerapp/logo.png", m.h_logo)
    app.router.add_post("/mahiro/v1/center/webapp/auth", m.h_auth)
    app.router.add_get("/mahiro/v1/center/overview", m.h_overview)
    app.router.add_post("/mahiro/v1/center/pay/order", m.h_pay_order)
    app.router.add_post("/mahiro/v1/center/vip/order", m.h_vip_order)
    app.router.add_post("/mahiro/v1/center/vip/coupon", m.h_coupon)
    app.router.add_post("/mahiro/v1/center/ticket/new", m.h_ticket_new)
    app.router.add_post("/mahiro/v1/center/ticket/reply", m.h_ticket_reply)
    app.router.add_get("/mahiro/v1/center/ticket/{tid}", m.h_ticket_detail)
    app.router.add_get("/mahiro/v1/center/order/{no}", m.h_order)
    return m
