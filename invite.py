#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""邀请 / 裂变引擎：A3 阶梯拉新 + B2 阶梯返佣 + D3 三级分润。

设计约束：
- 所有出账统一走 Store.add_credits(reason='invite:*')，天然进 credit_log，可对账。
- 奖励先落 locked，满足条件才 settled；不满足条件到期 void，不留死账。
- 绑定一次性，永不被覆盖；反环、自邀、指纹聚集三重拦。
"""
import asyncio
import hashlib
import logging
import time

log = logging.getLogger("invite")

DAY = 86400


class Invite:
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.cfg = bot.cfg

    # ---------------------------------------------------------------- 配置
    @property
    def conf(self):
        return self.cfg.get("invite") or {}

    def enabled(self):
        return bool(self.conf.get("enabled"))

    def modes(self):
        raw = (self.conf.get("mode") or "").upper()
        return {m for m in raw.replace(" ", "").split("+") if m}

    def has_a(self):
        return any(m.startswith("A") for m in self.modes())

    def has_b(self):
        return any(m.startswith("B") for m in self.modes())

    def has_d(self):
        return any(m.startswith("D") for m in self.modes())

    def bot_name(self):
        return (self.bot.me or {}).get("username") or self.cfg.get("bot_username")

    def link(self, code):
        return "https://t.me/%s?start=%s" % (self.bot_name(), code)

    # ---------------------------------------------------------------- 档位
    def signup_amount(self, nth):
        """A3：第 nth 个有效邀请，邀请人得多少分。tiers 形如 [[1,10],[6,15],[21,20]]。"""
        tiers = self.conf.get("signup_tiers") or [[1, 10]]
        amount = int(tiers[0][1])
        for start, amt in tiers:
            if int(nth) >= int(start):
                amount = int(amt)
        return amount

    def pay_rate(self, valid_cnt):
        """B2：按累计有效邀请人数取返佣比例。tiers 形如 [[0,0.10],[10,0.15],[50,0.20]]。"""
        tiers = self.conf.get("pay_rate_tiers") or [[0, self.conf.get("pay_rate", 0.10)]]
        rate = float(tiers[0][1])
        for start, r in tiers:
            if int(valid_cnt) >= int(start):
                rate = float(r)
        return rate

    # ---------------------------------------------------------------- 指纹
    @staticmethod
    def fingerprint(user):
        """用 Telegram 侧能拿到的字段做稳定指纹，同人多号会被撞上。"""
        if not user:
            return ""
        raw = "|".join([
            str(user.get("language_code") or ""),
            "P" if user.get("is_premium") else "-",
            str(user.get("first_name") or ""),
            str(len(user.get("username") or "")),
        ])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    # ---------------------------------------------------------------- 绑定
    async def bind(self, chat_id, uid, code, user=None):
        """返回 (ok, msg)。失败时说清原因，不说废话。"""
        if not self.enabled():
            return False, "邀请功能没开。"
        code = (code or "").strip().upper()
        if not code:
            return False, ""
        inviter = self.store.inviter_by_code(code)
        if not inviter:
            return False, "这个邀请码查不到，可能已经换码了，让朋友重发一次链接。"
        if inviter == uid:
            log.info("invite self rejected uid=%s", uid)
            return False, "这是你自己的码，收回去。"
        old = self.store.invite_rel_of(uid)
        if old:
            return False, "你已经绑过邀请人了（%d），一人只能绑一次。" % int(old["inviter"])

        now = int(time.time())
        fp = self.fingerprint(user)
        ip = ""

        ok, reason = self.store.invite_bind(uid, inviter, code, ip, fp)
        if not ok:
            mapping = {
                "self": "这是你自己的码，收回去。",
                "bound": "你已经绑过邀请人了，一人只能绑一次。",
                "cycle": "绑定会形成环，拒绝。",
            }
            return False, mapping.get(reason, "绑定失败：%s" % reason)

        # R2 / R4：同指纹短时间聚集，直接冻结，奖励不发
        fp_cap = int(self.conf.get("ip_daily_cap", 3))
        frozen = fp and self.store.invite_fp_count(fp, now - DAY) > fp_cap
        if frozen:
            self.store.invite_set_status(uid, "frozen")
            log.info("invite frozen fp=%s uid=%s inviter=%s", fp, uid, inviter)
            return True, "邀请关系已记录，但这个账号需要人工核验。"

        # A3：被邀请人立刻到账
        invitee_bonus = int(self.conf.get("signup_invitee", 0) or 0)
        if self.has_a() and invitee_bonus:
            self.store.add_credits(uid, invitee_bonus, reason="invite:signup_in")

        # A3：邀请人阶梯奖励，locked 等被邀请人真花钱
        if self.has_a():
            nth = int(self.store.invite_stat_of(inviter)["total_invited"])
            amount = self.signup_amount(nth)
            cap = int(self.conf.get("signup_cap", 50) or 0)
            if cap and nth > cap:
                log.info("invite signup cap reached inviter=%s nth=%s", inviter, nth)
            else:
                hold = int(self.conf.get("hold_hours", 72)) * 3600
                self.store.invite_add_reward(inviter, uid, "signup", amount, 1.0, amount,
                                             state="locked", hold=hold)
        log.info("invite bind inviter=%s invitee=%s code=%s fp=%s", inviter, uid, code, fp)
        total = self.store.invite_stat_of(inviter)["total_invited"]
        return True, "绑上了，你是第 %d 个被邀请来的人。" % int(total)

    # ---------------------------------------------------------------- 充值返佣
    async def on_pay(self, order):
        """B2 + D2：一笔支付成功，按等级给直推和上两级分润。order 是 mark_paid 返回的 dict。"""
        if not self.enabled() or not order:
            return {}
        invitee = int(order["uid"])
        credits = int(order["credits"] or 0)
        order_no = order.get("out_trade_no") or ""
        if credits <= 0:
            return {}

        hold = int(self.conf.get("hold_hours", 72)) * 3600
        out = {}

        uplines = self.store.invite_upline(invitee, 3 if self.has_d() else 1)
        for inviter, level in uplines:
            if level == 1:
                if not self.has_b():
                    continue
                valid = self.store.invite_valid_count(inviter)
                rate = self.pay_rate(valid)
                kind = "pay"
            else:
                if not self.has_d():
                    continue
                rates = self.conf.get("team_rates") or [0.0, 0.0]
                idx = level - 2
                if idx >= len(rates):
                    continue
                rate = float(rates[idx])
                kind = "team%d" % level
            if rate <= 0:
                continue
            delta = int(round(credits * rate))
            cap = int(self.conf.get("pay_cap_per_order", 0) or 0)
            if cap and delta > cap:
                delta = cap
            if delta <= 0:
                continue
            self.store.invite_add_reward(inviter, invitee, kind, credits, rate, delta,
                                         order_no=order_no, state="locked", hold=hold)
            out[inviter] = out.get(inviter, 0) + delta
            log.info("invite reward kind=%s inviter=%s invitee=%s base=%s rate=%s delta=%s level=%s",
                     kind, inviter, invitee, credits, rate, delta, level)
        return out

    # ---------------------------------------------------------------- 结算
    def _invitee_spend(self, uid, since):
        r = self.store.conn().execute(
            "SELECT COALESCE(SUM(-delta),0) n FROM credit_log "
            "WHERE user_id=? AND delta<0 AND ts>=?", (uid, int(since))).fetchone()
        return int(r["n"]) if r else 0

    async def settle_once(self):
        """把到期的 locked 结算成 settled；不达标的 void。返回 (settled, voided)。"""
        rows = self.store.invite_due(200)
        settled = voided = 0
        min_spend = int(self.conf.get("min_invitee_spend", 3) or 0)
        daily_cap = int(self.conf.get("daily_reward_cap", 0) or 0)
        grace = 7 * DAY

        for r in rows:
            inviter = int(r["inviter"])
            invitee = int(r["invitee"])
            rid = int(r["id"])
            rel = self.store.invite_rel_of(invitee)
            if not rel or rel["status"] == "void":
                if self.store.void_invite_reward(rid):
                    voided += 1
                continue
            if rel["status"] == "frozen":
                # 核验中不结算；超期仍未解冻就作废，避免永久重扫
                if time.time() - int(r["ts"]) > grace:
                    if self.store.void_invite_reward(rid):
                        voided += 1
                continue

            # A3 的拉新奖要等被邀请人真花钱
            if r["kind"] == "signup" and min_spend:
                spent = self._invitee_spend(invitee, rel["bound_at"])
                if spent < min_spend:
                    if time.time() - int(r["ts"]) > grace:
                        if self.store.void_invite_reward(rid):
                            self.store.invite_set_status(invitee, "void")
                            log.info("invite void idle invitee=%s spent=%s", invitee, spent)
                            voided += 1
                    continue

            # 日上限
            if daily_cap and self.store.invite_today_reward(inviter) + int(r["delta"]) > daily_cap:
                log.info("invite daily cap hit inviter=%s", inviter)
                continue

            avail = self.store.settle_invite_reward(
                rid, inviter, int(r["delta"]), reason="invite:%s" % r["kind"])
            if avail is None:
                log.info("invite reward already settled rid=%s", rid)
                continue
            if rel["status"] == "pending":
                self.store.invite_set_status(invitee, "active")
            settled += 1

        if settled or voided:
            log.info("invite settle settled=%s voided=%s", settled, voided)
        return settled, voided

    async def loop(self, interval=600):
        while True:
            try:
                await self.settle_once()
            except Exception:
                log.warning("invite settle failed", exc_info=True)
            await asyncio.sleep(interval)

    # ---------------------------------------------------------------- 展示
    def rule_text(self):
        """按当前配置渲染奖励条款，书面语，改配置文案跟着变。"""
        c = self.conf
        tiers = c.get("signup_tiers") or [[1, 10]]
        rates = c.get("pay_rate_tiers") or [[0, float(c.get("pay_rate", 0.10))]]
        team = c.get("team_rates") or []
        out = ["<b>邀请奖励规则</b>", ""]
        if self.has_a():
            seg = "；".join("累计满 %d 人起每人 %d 积分" % (int(s0), int(a)) for s0, a in tiers[1:])
            out.append("<b>一、拉新奖励</b>")
            out.append("好友通过邀请链接注册，对方获赠 %d 积分，邀请人获得 %d 积分。"
                       % (int(c.get("signup_invitee", 0)), int(tiers[0][1])))
            out.append("%s，计入上限 %d 人。" % (seg or "邀请人数累加计算",
                                              int(c.get("signup_cap", 0))))
            out.append("该奖励须待被邀请人累计消费满 %d 积分后解锁。"
                       % int(c.get("min_invitee_spend", 0)))
            out.append("")
        if self.has_b():
            seg = "；".join("有效邀请达 %d 人提升至 %g%%" % (int(s0), float(r) * 100)
                            for s0, r in rates[1:])
            out.append("<b>二、充值返佣</b>")
            out.append("被邀请人充值所获积分按 %g%% 返还；%s。单笔返还上限 %d 积分。"
                       % (float(rates[0][1]) * 100, seg or "比例不再上调",
                          int(c.get("pay_cap_per_order", 0))))
            out.append("")
        if self.has_d():
            seg = "、".join("%s %g%%" % (("二级", "三级")[i] if i < 2 else "%d 级" % (i + 2),
                                         float(r) * 100) for i, r in enumerate(team))
            out.append("<b>三、团队分润</b>")
            out.append("被邀请人再邀请的用户充值，按%s 分润。" % seg)
            out.append("")
        out.append("<b>结算</b>")
        out.append("奖励冻结 %d 小时后自动转为正式积分，单日入账上限 %d 积分。"
                   % (int(c.get("hold_hours", 72)), int(c.get("daily_reward_cap", 0))))
        out.append("每位用户仅可绑定一位邀请人；同设备或同指纹批量注册将被冻结核验，奖励作废。")
        return "\n".join(out)
