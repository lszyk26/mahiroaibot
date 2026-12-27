#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""邀请引擎（简化版）。

规则：
- 有效邀请 = 被邀请人已加入频道，且累计对话次数 >= valid_min_chats
- 每 1 个有效邀请：双方各得 signup_invitee / signup_amount 分
- 邀请人有效邀请数达到 jackpot_tiers 的档位：抽 1 次随机大奖，每档 1 次
- 超过 signup_after 人之后：每 1 个有效邀请，邀请人得 signup_after_amount 分
"""
import asyncio
import hashlib
import logging
import random
import time
import unicodedata

log = logging.getLogger("invite")

DAY = 86400


def _dw(s):
    """等宽字体里的显示宽度：中文/全角算 2 格。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(s))


def table_text(rows, head=True):
    """等宽对齐的表格（Telegram 不支持 HTML table，用 <pre> 排版）。head=True 时首行是表头。"""
    if not rows:
        return ""
    ncol = max(len(r) for r in rows)
    widths = [0] * ncol
    for r in rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], _dw(c))
    out = []
    for k, r in enumerate(rows):
        cells = []
        for i in range(ncol):
            c = str(r[i]) if i < len(r) else ""
            if i < ncol - 1:
                c = c + " " * (widths[i] - _dw(c))
            cells.append(c)
        out.append("  ".join(cells).rstrip())
        if head and k == 0:
            out.append("  ".join("─" * widths[i] for i in range(ncol)))
    return "<pre>" + "\n".join(out) + "</pre>"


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

    def channel_name(self):
        g = self.cfg.get("channel_gate") or {}
        return g.get("username") or "your_channel"

    def need_chats(self):
        return int(self.conf.get("valid_min_chats", 20) or 0)

    # ---------------------------------------------------------------- 档位
    def signup_amount(self, nth):
        """第 nth 个有效邀请，邀请人得多少分；signup_after 人之后是 30 分/人。"""
        c = self.conf
        after = int(c.get("signup_after", 0) or 0)
        if after and int(nth) > after:
            return int(c.get("signup_after_amount", 30) or 0)
        return int(c.get("signup_amount", 15) or 0)

    def jackpot_tiers(self):
        """档位大奖：[(tier, lo, hi)]，按 tier 升序。"""
        out = []
        for it in (self.conf.get("jackpot_tiers") or []):
            try:
                t, lo, hi = int(it[0]), int(it[1]), int(it[2])
            except Exception:
                continue
            if t > 0 and hi >= lo:
                out.append((t, lo, hi))
        out.sort()
        return out

    def pay_rate(self, valid_cnt):
        """旧 B2 返佣比例，简化版不再用，留着兼容旧调用。"""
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
        """绑定邀请关系。返回 (ok, msg)。绑定后还要等被邀请人达标才算有效。"""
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

        ok, reason = self.store.invite_bind(uid, inviter, code, "", fp)
        if not ok:
            mapping = {
                "self": "这是你自己的码，收回去。",
                "bound": "你已经绑过邀请人了，一人只能绑一次。",
                "cycle": "绑定会形成环，拒绝。",
            }
            return False, mapping.get(reason, "绑定失败：%s" % reason)

        # 同指纹短时间聚集：冻结，等人工核验，不发奖
        fp_cap = int(self.conf.get("ip_daily_cap", 3))
        frozen = fp and self.store.invite_fp_count(fp, now - DAY) > fp_cap
        if frozen:
            self.store.invite_set_status(uid, "frozen")
            log.info("invite frozen fp=%s uid=%s inviter=%s", fp, uid, inviter)
            return True, "邀请关系已记录，但这个账号需要人工核验。"

        log.info("invite bind inviter=%s invitee=%s code=%s fp=%s", inviter, uid, code, fp)
        total = self.store.invite_stat_of(inviter)["total_invited"]
        return True, ("邀请关系已记录，你是第 %d 个被邀请来的人。\n"
                      "加入频道 @%s 并累计对话满 %d 次后，邀请生效，双方各得 %d 积分。"
                      % (int(total), self.channel_name(), self.need_chats(),
                         int(self.conf.get("signup_invitee", 0) or 0)))

    # ---------------------------------------------------------------- 有效性
    def valid_ready(self, uid):
        """被邀请人算不算有效：已加入频道 + 累计对话次数 >= 门槛。"""
        c = self.conf
        if c.get("valid_need_channel", True):
            if not self.store.channel_joined(uid, self.channel_name()):
                return False, "nochannel"
        need = self.need_chats()
        if need:
            n = self.store.user_total_chats(uid)
            if n < need:
                return False, "chats %d/%d" % (n, need)
        return True, "ok"

    # ---------------------------------------------------------------- 发奖
    def _payout(self, inviter, invitee, nth):
        """第 nth 个有效邀请生效时发奖：双方基础分 + 邀请人档位随机大奖。"""
        c = self.conf
        # 1) 被邀请人：补足到 signup_invitee（老规则已经发过 5 分的只补差）
        want_in = int(c.get("signup_invitee", 0) or 0)
        if want_in > 0:
            paid = self.store.invite_invitee_paid(invitee)
            delta = want_in - paid
            if delta > 0:
                self.store.add_credits(invitee, delta, reason="invite:signup_in")
                log.info("invite invitee reward uid=%s delta=%d nth=%s", invitee, delta, nth)

        # 2) 邀请人：每个有效邀请的基础分
        amt = self.signup_amount(nth)
        if amt > 0:
            self.store.add_credits(inviter, amt, reason="invite:signup")
            self.store.invite_add_reward(inviter, invitee, "signup", amt, 1.0, amt,
                                         state="settled")

        # 3) 档位随机大奖：每档 1 次（invite_jackpot 主键兜底，抢到才发）
        for tier, lo, hi in self.jackpot_tiers():
            if nth < tier:
                break
            prize = random.randint(lo, hi)
            if self.store.invite_jackpot_claim(inviter, tier, prize):
                self.store.add_credits(inviter, prize, reason="invite:jackpot%d" % tier)
                self.store.invite_add_reward(inviter, invitee, "jackpot:%d" % tier,
                                             prize, 1.0, prize, state="settled")
                log.info("invite jackpot inviter=%s tier=%s prize=%s nth=%s",
                         inviter, tier, prize, nth)

    # ---------------------------------------------------------------- 结算
    async def settle_once(self):
        """扫 pending 的邀请：被邀请人达标 → 置 active + 发奖。返回 (生效数, 作废数)。"""
        rows = self.store.invite_pending(200)
        activated = 0
        for rel in rows:
            invitee = int(rel["invitee"])
            inviter = int(rel["inviter"])
            ok, _why = self.valid_ready(invitee)
            if not ok:
                continue
            if not self.store.invite_activate(invitee):
                continue
            nth = self.store.invite_valid_count(inviter)
            try:
                self._payout(inviter, invitee, nth)
            except Exception:
                log.warning("invite payout failed inviter=%s invitee=%s", inviter, invitee,
                            exc_info=True)
            activated += 1
            log.info("invite activated inviter=%s invitee=%s nth=%s", inviter, invitee, nth)
        if activated:
            log.info("invite settle activated=%s", activated)
        return activated, 0

    async def loop(self, interval=120):
        while True:
            try:
                await self.settle_once()
            except Exception:
                log.warning("invite settle failed", exc_info=True)
            await asyncio.sleep(interval)

    # ---------------------------------------------------------------- 充值返佣（旧，mode 不带 B/D 时直接跳过）
    async def on_pay(self, order):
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

    # ---------------------------------------------------------------- 展示
    def rule_text(self):
        """按当前配置渲染奖励条款（rich markdown，档位是真表格）。"""
        c = self.conf
        ch = self.channel_name()
        need = self.need_chats()
        inv = int(c.get("signup_invitee", 0) or 0)
        parts = ["**邀请奖励规则**",
                 "好友通过邀请链接注册后，加入频道 @%s 且累计对话满 %d 次，"
                 "记为 1 个有效邀请，双方各得 %d 积分。" % (ch, need, inv)]
        tiers = self.jackpot_tiers()
        if tiers:
            rows = ["| 档位 | 随机大奖 |", "|:---|---:|"]
            rows.extend("| %d 人 | %d-%d 积分 |" % (t, lo, hi) for t, lo, hi in tiers)
            parts.append("邀请人每达到一个档位，抽 1 次随机大奖（每档 1 次）：")
            parts.append("\n".join(rows))
        after = int(c.get("signup_after", 0) or 0)
        if after:
            parts.append("%d 人之后，每 1 个有效邀请得 %d 积分。"
                         % (after, int(c.get("signup_after_amount", 0) or 0)))
        parts.append("被邀请方不参与随机大奖。")
        parts.append("每位用户仅可绑定一位邀请人；同设备或同指纹批量注册将被冻结核验，奖励作废。")
        return "\n\n".join(parts)
