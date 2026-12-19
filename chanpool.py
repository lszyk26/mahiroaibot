# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""chanpool.py — 管理端「渠道管理」「号池管理」两块面板（AdminBot 的 mixin）

两层渠道：
  1. 上游渠道（config.json 的 channels）—— 聊天端出请求走的线路，wb / official 这种。
     改完写回 config.json，再让聊天端热重载，不用重启。
  2. 网关号池（wb2api-v2 的 contrib_accounts）—— 真正拿去出请求的账号。
     号的增删改必须走网关的 /api/op/* 接口：号文件 enabled、hub 内存池、AES 凭据
     都在网关进程里，直接改库会出现「面板显示撤回了、请求还在跑」。

UI 约定跟 admin.py 一致：全中文、全按钮、callback 前缀 ch: / pl:。
"""
import html
import json
import re
import time

import aiohttp

import channels as chmod
import modelcat
import modelprobe
import pricesync

STATE_CN = {"ok": "正常", "pending": "待审", "cool": "冷却",
            "rejected": "已拒", "revoked": "已撤回", "ghost": "幽灵池"}
BILLING_CN = {"rule": "按轮计费", "token": "按 token 计费"}
CH_KEY_RE = re.compile(r"^[a-z][a-z0-9_\-]{1,15}$")


def mask(s, head=8):
    """密钥只给头尾，避免在聊天里留完整 key。"""
    s = (s or "").strip()
    if not s:
        return "—"
    if len(s) <= head + 6:
        return s[:3] + "…" + s[-2:]
    return s[:head] + "…" + s[-4:]


def cut(s, n=14):
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


class ChanPoolMixin:
    POOL_API = "http://127.0.0.1:8078"
    POOL_TOKEN_FILE = "/opt/wb2api-v2/server/data/op_token"
    POOL_PAGE = 6

    # ================================================================ 通用
    @staticmethod
    def api_err(data):
        e = (data or {}).get("error")
        msg = str(e.get("message") or "") if isinstance(e, dict) else str(e or "")
        if "<" in msg and ">" in msg:
            # 上游偶尔会把整页 HTML 错误页塞回来，聊天里只留压平后的前 160 字
            msg = " ".join(re.sub(r"<[^>]+>", " ", msg).split())[:160]
        return msg[:200]

    def _pool_token(self):
        try:
            with open(self.POOL_TOKEN_FILE, encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            return ""

    async def pool_call(self, path, body=None, params=None):
        """params 走 GET 查询串，body 走 POST JSON（列表/详情必须用 GET，
        网关那两个接口只读 URL 参数，POST 的 body 会被忽略掉筛选条件）。"""
        url = self.POOL_API + path
        headers = {"X-Op-Token": self._pool_token()}
        try:
            async with aiohttp.ClientSession() as s:
                if body is None:
                    async with s.get(url, headers=headers, params=params or None,
                                     timeout=aiohttp.ClientTimeout(total=20)) as r:
                        data = await r.json(content_type=None)
                else:
                    async with s.post(url, json=body, headers=headers,
                                      timeout=aiohttp.ClientTimeout(total=25)) as r:
                        data = await r.json(content_type=None)
        except Exception as e:
            return {"error": {"message": "网关接口不通：%s" % str(e)[:80]}}
        return data if isinstance(data, dict) else {"error": {"message": "返回格式异常"}}

    async def _show(self, chat_id, mid, text, kb):
        """mid 有值就原地编辑，没有就新发一条。"""
        if mid:
            return await self.edit(chat_id, mid, text, kb=kb)
        return await self.send(chat_id, text, kb=kb)

    # ================================================================ 上游渠道
    def chan_text(self):
        chs = chmod.channels(self.cfg)
        dft = chmod.default_key(self.cfg)
        lines = ["<b>上游渠道</b>",
                 "聊天端出请求走的线路。点下面的名字进去改。", ""]
        for k, c in chs.items():
            flags = ["可用" if chmod.ready(self.cfg, k) else "缺密钥"]
            if k == dft:
                flags.append("默认")
            lines.append("• <b>%s</b> <code>%s</code> — %s"
                         % (html.escape(str(c.get("name") or k)), k, "／".join(flags)))
            lines.append("   %s" % html.escape(str(c.get("api_base") or "没填地址")))
            lines.append("   密钥 %s" % html.escape(mask(c.get("api_key"))))
        if not chs:
            lines.append("一个渠道都没有。点「新增渠道」建一个。")
        return "\n".join(lines)

    def chan_kb(self):
        chs = chmod.channels(self.cfg)
        rows, line = [], []
        for k in chs:
            line.append({"text": cut(chs[k].get("short") or chs[k].get("name") or k, 10),
                         "callback_data": "ch:v:%s" % k})
            if len(line) == 3:
                rows.append(line)
                line = []
        if line:
            rows.append(line)
        rows.append([{"text": "新增渠道", "callback_data": "ch:add"},
                     {"text": "返回", "callback_data": "a:home"}])
        return self.kb(rows)

    def chan_detail_text(self, k):
        c = chmod.get(self.cfg, k)
        if not c:
            return "<b>渠道不存在</b>（可能刚被删了）"
        dft = chmod.default_key(self.cfg)
        lines = ["<b>%s</b> <code>%s</code>%s"
                 % (html.escape(str(c.get("name") or k)), k,
                    "　默认" if k == dft else "")]
        if c.get("desc"):
            lines.append("说明：%s" % html.escape(str(c["desc"])))
        seg = chmod.seg_of(cfg=self.cfg)
        ms = chmod.models_allowed(self.cfg, k)
        lines += [
            "",
            "状态：%s" % ("可用" if chmod.ready(self.cfg, k) else "不可用（缺密钥或地址）"),
            "地址：<code>%s</code>" % html.escape(str(c.get("api_base") or "—")),
            "密钥：<code>%s</code>" % html.escape(mask(c.get("api_key"))),
            "渠道默认计费：%s" % BILLING_CN.get(c.get("billing") or "rule",
                                            str(c.get("billing") or "—")),
            "模型：%d 个" % len(ms),
        ]
        for m in ms[:6]:
            p = self.store.probe_last(k, m) if getattr(self, "store", None) else None
            tag = ""
            if p:
                tag = ("｜可用 %dms" % int(p.get("ms") or 0)) if p.get("ok") else "｜测试失败"
            lines.append("  " + html.escape(modelcat.price_line(self.cfg, k, m, seg)) + tag)
        if len(ms) > 6:
            lines.append("  …还有 %d 个，进「模型管理」看全量" % (len(ms) - 6))
        if not ms:
            lines.append("  还没配模型，点「模型管理 → 添加模型」。")
        off = c.get("api_key_off")
        if off:
            lines.append("")
            lines.append("已停用，原密钥存在 <code>api_key_off</code>：%s"
                         % html.escape(mask(off)))
        pr = c.get("pricing") or {}
        if isinstance(pr, dict) and pr:
            lines.append("")
            lines.append("<b>报价</b>（积分/1M，非高峰／高峰）")
            for m, p in list(pr.items())[:8]:
                def pair(f):
                    d = p.get(f) or {}
                    return "%s/%s" % (d.get("off", "—"), d.get("peak", "—"))
                lines.append("  %s 入(%s) 入命中(%s) 出(%s)"
                             % (html.escape(str(m)), pair("miss_in"),
                                pair("hit_in"), pair("out")))
        return "\n".join(lines)

    def chan_detail_kb(self, k):
        c = chmod.get(self.cfg, k) or {}
        dft = chmod.default_key(self.cfg)
        rows = [
            [{"text": "改名称", "callback_data": "ch:ed:name:%s" % k},
             {"text": "改地址", "callback_data": "ch:ed:base:%s" % k}],
            [{"text": "改密钥", "callback_data": "ch:ed:key:%s" % k},
             {"text": "改模型", "callback_data": "ch:ed:models:%s" % k}],
            [{"text": "模型管理", "callback_data": "ch:ml:%s:0" % k},
             {"text": "改计费", "callback_data": "ch:ed:billing:%s" % k}],
            [{"text": "编辑说明", "callback_data": "ch:ed:desc:%s" % k},
             {"text": "测试连通", "callback_data": "ch:test:%s" % k}],
        ]
        if k != dft:
            rows.append([{"text": "设为默认", "callback_data": "ch:def:%s" % k}])
        rows.append([{"text": "恢复启用" if c.get("api_key_off") else "停用",
                      "callback_data": "ch:tg:%s" % k}])
        rows.append([{"text": "删除渠道", "callback_data": "ch:del:%s" % k}])
        rows.append([{"text": "返回列表", "callback_data": "ch:l"}])
        return self.kb(rows)

    async def chan_test(self, k):
        """渠道连通 + 第一个模型实打一次。只看 /models 证明不了模型能用。"""
        c = chmod.get(self.cfg, k) or {}
        base = str(c.get("api_base") or "").rstrip("/")
        key = str(c.get("api_key") or "").strip()
        if not base or not key:
            return "缺地址或密钥，测不了。"
        async with aiohttp.ClientSession() as s:
            models = await modelprobe.list_models(base, key, timeout=10, session=s)
            ms = chmod.models_allowed(self.cfg, k)
            target = ms[0] if ms else (models[0] if models else "")
            rows = ["/models：%s" % ("%d 个 ｜ 例：%s" % (len(models), "、".join(models[:6]))
                                     if models else "读不到（不阻断）")]
            if target:
                up = modelcat.upstream_of(self.cfg, k, target)
                r = await modelprobe.probe(base, key, up, timeout=15, session=s)
                self.store.probe_save(k, target, up, r["ok"], r["http"],
                                      r["ms"], r["err"], r["sample"])
                rows.append("实打 <code>%s</code> -> %s HTTP %d · %dms%s"
                            % (html.escape(target), "通" if r["ok"] else "不通",
                               int(r["http"]), int(r["ms"]),
                               ("\n" + html.escape(r["err"])) if r["err"] else ""))
                if r["sample"]:
                    rows.append("<pre>%s</pre>" % html.escape(r["sample"][:200]))
                if models and up not in models:
                    rows.append("提示：上游清单里没有 <code>%s</code>，模型名对不上；"
                                "点「同步上游模型」把真实名字加进来。" % html.escape(up))
            else:
                rows.append("这个渠道还没配模型，只测了 /models。")
        return "\n".join(rows)

    # ============================================================ 模型管理
    MPAGE = 6

    @property
    def sync_cache(self):
        if not hasattr(self, "_sync_cache"):
            self._sync_cache = {}
        return self._sync_cache

    def models_overview_text(self):
        seg = chmod.seg_of(cfg=self.cfg)
        rows = ["<b>模型与计费</b>",
                "模型是独立实体：一条模型 = 对外名 + 上游名 + 计费方式。",
                "点渠道进模型列表；价格改完立刻对聊天端和 API 端生效。", ""]
        total = 0
        for k, one in chmod.channels(self.cfg).items():
            ms = self._models(k)
            total += len(ms)
            rows.append("<b>%s</b>（%s ｜ %d 个）"
                        % (html.escape(str(one.get("name") or k)), k, len(ms)))
            for m in ms[:5]:
                rows.append("  " + html.escape(modelcat.price_line(self.cfg, k, m, seg)))
            if len(ms) > 5:
                rows.append("  …还有 %d 个" % (len(ms) - 5))
        if not total:
            rows.append("还没有模型。进渠道 → 模型管理 → 添加模型。")
        rows.append("")
        rows.append("当前时段：%s ｜ 高峰价按 config.channel_pricing 判定"
                    % chmod.peak_note(cfg=self.cfg))
        return "\n".join(rows)

    def models_overview_kb(self):
        rows = []
        for k, one in chmod.channels(self.cfg).items():
            rows.append([{"text": "%s（%d）" % (cut(one.get("name") or k, 16),
                                               len(self._models(k))),
                          "callback_data": "ch:ml:%s:0" % k}])
        rows.append([{"text": "返回", "callback_data": "a:home"}])
        return self.kb(rows)

    def _models(self, k):
        """这个渠道的模型（含停用，管理端列表用）。"""
        return modelcat.all_models_of_channel(self.cfg, k)

    def _model_at(self, k, idx):
        ms = self._models(k)
        try:
            i = int(idx)
        except (TypeError, ValueError):
            return ""
        if i < 0 or i >= len(ms):
            return ""
        return ms[i]

    def _probe_tag(self, k, m):
        try:
            p = self.store.probe_last(k, m)
        except Exception:
            p = None
        if not p:
            return "未测"
        if p.get("ok"):
            return "可用 %dms" % int(p.get("ms") or 0)
        return "失败：%s" % cut(p.get("err") or "未知", 18)

    # -------------------------------------------------------- 批量同步价格
    @property
    def price_sync_cache(self):
        if not hasattr(self, "_price_sync_cache"):
            self._price_sync_cache = {}
        return self._price_sync_cache

    def psync_text(self, k, uid=0):
        c = chmod.get(self.cfg, k) or {}
        d = pricesync.defaults(self.cfg)
        rows = ["<b>同步价格 · %s</b>" % html.escape(str(c.get("name") or k)),
                "从外部价格表批量生成 token 三段价，按倍率乘，不用逐个填。",
                "全部按人民币/百万显示：积分 = 元/百万 × %g × 倍率。"
                % d["credits_per_cny"],
                "美元源先按汇率 %g 折成人民币；缓存命中默认按未命中 ×%g。"
                % (d["usd_cny"], d["cache_ratio"]),
                ""]
        last = self.price_sync_cache.get(uid) or {}
        if last.get("url"):
            rows.append("上次源：<code>%s</code>（%s ×%g）"
                        % (cut(last.get("url"), 44),
                           pricesync.UNIT_CN.get(last.get("unit") or "", last.get("unit") or "自动"),
                           float(last.get("markup") or 1)))
            rows.append("")
        rows.append("价格源：OpenRouter 公开价覆盖最全（美元/token）；"
                    "自己的中转站就发它的 /models 地址。")
        return "\n".join(rows)

    def psync_kb(self, k, uid=0):
        last = self.price_sync_cache.get(uid) or {}
        rows = [[{"text": "OpenRouter 官方价",
                  "callback_data": "ch:psrc:%s:openrouter" % k},
                 {"text": "自定义地址", "callback_data": "ch:psrc:%s:custom" % k}]]
        if last.get("url"):
            rows.append([{"text": "沿用上次", "callback_data": "ch:psrc:%s:again" % k}])
        rows.append([{"text": "返回模型列表", "callback_data": "ch:ml:%s:0" % k}])
        return self.kb(rows)

    def psync_unit_kb(self, k, unit="auto", auto=""):
        rows = [
            [{"text": "元/百万（人民币）", "callback_data": "ch:psunit:%s:cny_mtoken" % k},
             {"text": "积分/百万", "callback_data": "ch:psunit:%s:credits_mtoken" % k}],
            [{"text": "美元/百万", "callback_data": "ch:psunit:%s:usd_mtoken" % k},
             {"text": "美元/token", "callback_data": "ch:psunit:%s:usd_token" % k}],
        ]
        if auto:
            rows.append([{"text": "自动识别（%s）" % pricesync.UNIT_CN.get(auto, auto),
                          "callback_data": "ch:psunit:%s:auto" % k}])
        rows.append([{"text": "取消", "callback_data": "ch:ml:%s:0" % k}])
        return self.kb(rows)

    def psync_preview_text(self, uid):
        c = self.price_sync_cache.get(uid) or {}
        p = c.get("plan") or {}
        unit = c.get("unit") or "usd_token"
        rows = ["<b>价格同步预览 · %s</b>"
                % html.escape(str((chmod.get(self.cfg, p.get("channel")) or {}).get("name")
                                  or p.get("channel") or "")),
                "源：<code>%s</code>" % html.escape(cut(c.get("url"), 52)),
                "计价：人民币/百万（源单位 %s ｜ 汇率 %g ｜ 1 元 = %g 积分 ｜ 倍率 ×%g）"
                % (pricesync.UNIT_CN.get(unit, unit), float(p.get("usd_cny") or 0),
                   float(p.get("credits_per_cny") or 0), float(c.get("markup") or 1)),
                "源里 %d 个价格；本渠道匹配 <b>%d</b> / %d 个模型"
                % (int(p.get("items_n") or 0), len(p.get("matched") or []),
                   len(p.get("matched") or []) + len(p.get("unmatched") or [])),
                ""]
        for m, it, row in (p.get("matched") or [])[:8]:
            rows.append("<b>%s</b>" % html.escape(m))
            rows.append("  %s" % html.escape(pricesync.fmt_src(
                it, unit, float(p.get("usd_cny") or 0),
                float(p.get("credits_per_cny") or 0))))
            rows.append("  → %s" % html.escape(pricesync.fmt_buy(row)))
        if len(p.get("matched") or []) > 8:
            rows.append("…还有 %d 个" % (len(p.get("matched") or []) - 8))
        if p.get("unmatched"):
            rows.append("")
            rows.append("未匹配（价格保持不变）：%s"
                        % html.escape("、".join(p.get("unmatched")[:10])))
        ch = chmod.get(self.cfg, p.get("channel")) or {}
        if (ch.get("billing") or "rule") != "token":
            rows.append("")
            rows.append("⚠️ 这个渠道现在按轮计费；应用后会改成按 token 记账。")
        return "\n".join(rows)

    def psync_preview_kb(self, k, uid=0):
        c = self.price_sync_cache.get(uid) or {}
        n = len((c.get("plan") or {}).get("matched") or [])
        if not n:
            return self.kb([[{"text": "换倍率", "callback_data": "ch:psrate:%s" % k}],
                            [{"text": "返回", "callback_data": "ch:psync:%s" % k}]])
        return self.kb([
            [{"text": "应用（%d 个）" % n, "callback_data": "ch:psapply:%s" % k}],
            [{"text": "应用到全部渠道", "callback_data": "ch:psapplyall:%s" % k}],
            [{"text": "换倍率", "callback_data": "ch:psrate:%s" % k},
             {"text": "取消", "callback_data": "ch:ml:%s:0" % k}],
        ])

    async def psync_apply(self, uid, all_channels=False):
        c = self.price_sync_cache.get(uid) or {}
        plan = c.get("plan") or {}
        if not plan:
            return 0, "没有可应用的预览"
        plans = [plan]
        if all_channels:
            plans = []
            for ch in chmod.channels(self.cfg):
                if not chmod.ready(self.cfg, ch):
                    continue
                plans.append(pricesync.plan(self.cfg, ch, c.get("items") or [],
                                            c.get("unit") or "usd_token",
                                            float(c.get("markup") or 1.0)))
        n = 0
        for p in plans:
            n += pricesync.apply(self.cfg, p["channel"], p.get("prices") or {})
        modelcat.derive(self.cfg)
        changed = await self.ch_save()
        return n, changed

    def chan_models_text(self, k, page=0):
        c = chmod.get(self.cfg, k) or {}
        ms = self._models(k)
        pages = max(1, (len(ms) + self.MPAGE - 1) // self.MPAGE)
        page = max(0, min(int(page or 0), pages - 1))
        rows = ["<b>模型管理 · %s</b>" % html.escape(str(c.get("name") or k)),
                "渠道默认计费：%s ｜ 共 <b>%d</b> 个模型"
                % (BILLING_CN.get(c.get("billing") or "rule", "—"), len(ms)), ""]
        if not ms:
            rows.append("还没有模型。点「添加模型」建一个，建完可以立刻测试。")
        seg = chmod.seg_of(cfg=self.cfg)
        for i, m in enumerate(ms[page * self.MPAGE:(page + 1) * self.MPAGE],
                              start=page * self.MPAGE):
            e = modelcat.entry(self.cfg, m) or {}
            off = "（停用）" if not e.get("enabled", True) else ""
            rows.append("%d. <b>%s</b>%s" % (i + 1, html.escape(m), off))
            rows.append("   %s ｜ %s" % (html.escape(modelcat.price_line(
                self.cfg, k, m, seg).split("：", 1)[-1]),
                html.escape(self._probe_tag(k, m))))
        rows.append("")
        rows.append("第 %d/%d 页" % (page + 1, pages))
        return "\n".join(rows)

    def chan_models_kb(self, k, page=0):
        ms = self._models(k)
        pages = max(1, (len(ms) + self.MPAGE - 1) // self.MPAGE)
        page = max(0, min(int(page or 0), pages - 1))
        rows, line = [], []
        for i, m in enumerate(ms[page * self.MPAGE:(page + 1) * self.MPAGE],
                              start=page * self.MPAGE):
            line.append({"text": "%d %s" % (i + 1, cut(m, 12)),
                         "callback_data": "ch:mv:%s:%d" % (k, i)})
            if len(line) == 2:
                rows.append(line)
                line = []
        if line:
            rows.append(line)
        nav = []
        if page > 0:
            nav.append({"text": "上一页", "callback_data": "ch:ml:%s:%d" % (k, page - 1)})
        if page < pages - 1:
            nav.append({"text": "下一页", "callback_data": "ch:ml:%s:%d" % (k, page + 1)})
        if nav:
            rows.append(nav)
        rows.append([{"text": "添加模型", "callback_data": "ch:ma:%s" % k},
                     {"text": "全部测试", "callback_data": "ch:mtall:%s:0" % k}])
        rows.append([{"text": "同步上游模型", "callback_data": "ch:msync:%s" % k},
                     {"text": "同步价格", "callback_data": "ch:psync:%s" % k}])
        rows.append([{"text": "返回渠道", "callback_data": "ch:v:%s" % k}])
        return self.kb(rows)

    def chan_model_text(self, k, idx):
        m = self._model_at(k, idx)
        if not m:
            return "<b>模型不存在</b>（列表可能刚变过，返回刷新）"
        e = modelcat.entry(self.cfg, m) or {}
        c = chmod.get(self.cfg, k) or {}
        seg = chmod.seg_of(cfg=self.cfg)
        p = modelcat.pricing_of(self.cfg, k, m)
        rows = ["<b>%s</b>" % html.escape(m),
                "渠道：%s" % html.escape(str(c.get("name") or k)),
                "状态：%s" % ("启用" if e.get("enabled", True) else "停用"),
                "上游名：<code>%s</code>" % html.escape(modelcat.upstream_of(self.cfg, k, m)),
                "计费：%s" % html.escape(modelcat.price_line(self.cfg, k, m, seg)),
                "价格来源：%s" % {"model": "模型级", "channel": "渠道覆盖",
                                  "channel_default": "渠道默认",
                                  "builtin": "内置表",
                                  "builtin_default": "内置默认（建议改）"}.get(
                                      p.get("source"), str(p.get("source") or "—"))]
        off, peak = modelcat.model_rate_rows(self.cfg, k, m)
        if p.get("mode") == "per_token":
            rows.append("平峰三段：命中 %g ／ 未命中 %g ／ 输出 %g（积分/百万）"
                        % off)
            rows.append("高峰三段：命中 %g ／ 未命中 %g ／ 输出 %g（积分/百万）"
                        % peak)
        try:
            last = self.store.probe_last(k, m)
        except Exception:
            last = None
        if last:
            rows.append("最近测试：%s HTTP %d · %dms%s"
                        % ("可用" if last.get("ok") else "失败",
                           int(last.get("http") or 0), int(last.get("ms") or 0),
                           ("\n  " + html.escape(str(last.get("err") or ""))[:160])
                           if last.get("err") else ""))
            if last.get("sample"):
                rows.append("<pre>%s</pre>" % html.escape(str(last["sample"])[:160]))
        else:
            rows.append("最近测试：没测过")
        return "\n".join(rows)

    def chan_model_kb(self, k, idx):
        m = self._model_at(k, idx) or ""
        e = modelcat.entry(self.cfg, m) or {}
        rows = [
            [{"text": "测试此模型", "callback_data": "ch:mt:%s:%d" % (k, idx)}],
            [{"text": "改上游名", "callback_data": "ch:mm:%s:%d:up" % (k, idx)},
             {"text": "改显示名", "callback_data": "ch:mm:%s:%d:label" % (k, idx)}],
            [{"text": "按次计费", "callback_data": "ch:mpm:%s:%d:call" % (k, idx)},
             {"text": "按token计费", "callback_data": "ch:mpm:%s:%d:token" % (k, idx)}],
            [{"text": "改价格", "callback_data": "ch:mpp:%s:%d" % (k, idx)},
             {"text": "跟随渠道", "callback_data": "ch:mpm:%s:%d:inherit" % (k, idx)}],
            [{"text": "停用" if e.get("enabled", True) else "启用",
              "callback_data": "ch:mtg:%s:%d" % (k, idx)}],
            [{"text": "删除模型", "callback_data": "ch:mdel:%s:%d" % (k, idx)}],
            [{"text": "返回列表", "callback_data": "ch:ml:%s:0" % k}],
        ]
        return self.kb(rows)

    async def chan_test_model(self, k, idx):
        m = self._model_at(k, idx)
        if not m:
            return "模型列表变了，返回刷新一下。"
        c = chmod.get(self.cfg, k) or {}
        base = str(c.get("api_base") or "").rstrip("/")
        key = str(c.get("api_key") or "").strip()
        if not base or not key:
            return "缺地址或密钥，测不了。"
        up = modelcat.upstream_of(self.cfg, k, m)
        r = await modelprobe.probe(base, key, up)
        self.store.probe_save(k, m, up, r["ok"], r["http"], r["ms"], r["err"], r["sample"])
        lines = ["<b>模型测试 · %s</b>" % html.escape(m),
                 "上游名：<code>%s</code>" % html.escape(up),
                 "结果：%s HTTP %d · %dms" % ("可用" if r["ok"] else "失败",
                                             int(r["http"]), int(r["ms"]))]
        if r["err"]:
            lines.append("原因：%s" % html.escape(str(r["err"])[:220]))
        if r["sample"]:
            lines.append("<pre>%s</pre>" % html.escape(str(r["sample"])[:300]))
        if r.get("usage"):
            lines.append("usage：%s" % html.escape(str(r["usage"])[:200]))
        return "\n".join(lines)

    async def chan_test_all(self, k, page=0):
        ms = self._models(k)
        if not ms:
            return "这个渠道还没有模型。"
        c = chmod.get(self.cfg, k) or {}
        base = str(c.get("api_base") or "").rstrip("/")
        key = str(c.get("api_key") or "").strip()
        if not base or not key:
            return "缺地址或密钥，测不了。"
        lines, okn = [], 0
        for m in ms[:4]:
            up = modelcat.upstream_of(self.cfg, k, m)
            r = await modelprobe.probe(base, key, up, timeout=12)
            self.store.probe_save(k, m, up, r["ok"], r["http"], r["ms"], r["err"], r["sample"])
            if r["ok"]:
                okn += 1
            lines.append("%s %s（%s）" % ("✓" if r["ok"] else "✗", html.escape(m),
                                         ("%dms" % int(r["ms"])) if r["ok"]
                                         else html.escape(str(r["err"] or "失败")[:60])))
        if len(ms) > 4:
            lines.append("…只测了前 4 个（共 %d 个）" % len(ms))
        return "<b>批量测试 · %s</b>\n通过 %d/%d\n\n%s" % (
            html.escape(str(c.get("name") or k)), okn, min(len(ms), 4), "\n".join(lines))

    def _save_pricing(self, k, m, row):
        """价格写到渠道级：同名模型挂多条渠道时，各渠道各算各的价。"""
        chs = self.cfg.setdefault("channels", {})
        node = chs.setdefault(k, {})
        if not isinstance(node.get("pricing"), dict):
            node["pricing"] = {}
        node["pricing"][m] = row
        modelcat.derive(self.cfg)

    def _ensure_model(self, name, channel, upstream=None, label=None):
        cat = self.cfg.setdefault("model_catalog", {})
        e = cat.get(name)
        if not isinstance(e, dict):
            e = {"label": label or name, "enabled": True, "sort": 999, "routes": []}
        e["enabled"] = True
        routes = [r for r in (e.get("routes") or [])
                  if isinstance(r, dict) and r.get("channel") != channel]
        routes.append({"channel": channel, "upstream": upstream or name, "weight": 10})
        e["routes"] = routes
        cat[name] = e
        return e

    def _drop_model_route(self, name, channel):
        cat = self.cfg.setdefault("model_catalog", {})
        e = cat.get(name)
        if not isinstance(e, dict):
            return
        e["routes"] = [r for r in (e.get("routes") or [])
                       if isinstance(r, dict) and r.get("channel") != channel]
        if not e["routes"]:
            cat.pop(name, None)
            mp = self.cfg.setdefault("model_pricing", {})
            mp.pop(name, None)
        node = (self.cfg.get("channels") or {}).get(channel) or {}
        pr = node.get("pricing") if isinstance(node.get("pricing"), dict) else {}
        pr.pop(name, None)
        modelcat.derive(self.cfg)

    def apply_model_list(self, k, names):
        """旧「改模型」入口：整串覆盖，但写进目录（不再只写 channels.models）。"""
        names = [x.strip() for x in names if x.strip()]
        old = self._models(k)
        for m in names:
            self._ensure_model(m, k, upstream=modelcat.upstream_of(self.cfg, k, m) or m)
        for m in old:
            if m not in names:
                self._drop_model_route(m, k)
        modelcat.derive(self.cfg)

    async def ch_save(self):
        """写回 config.json 并让聊天端热重载。"""
        try:
            modelcat.derive(self.cfg)
        except Exception:
            pass
        self.save_cfg()
        return await self.reload_chat()

    # ================================================================ 号池
    def pool_text(self, data, st, page, q=""):
        s = data.get("stats") or {}
        total = int(data.get("total") or 0)
        size = int(data.get("size") or self.POOL_PAGE)
        pages = max(1, (total + size - 1) // size)
        up = "正常" if s.get("upstream_ok") else "连不上"
        lines = ["<b>网关号池</b>",
                 "上游 hub：%s ｜ 共 %d 个（正常 %s · 待审 %s · 撤回 %s · 幽灵 %s）"
                 % (up, int(s.get("all") or 0), s.get("ok", 0), s.get("pending", 0),
                    s.get("revoked", 0), s.get("ghost", 0)),
                 "筛选：%s ｜ 第 %d/%d 页%s"
                 % ("全部" if st == "all" else STATE_CN.get(st, st), page, pages,
                    " ｜ 搜「%s」" % html.escape(q) if q else ""),
                 ""]
        accs = data.get("accounts") or []
        if not accs:
            lines.append("没有符合条件的号。")
        for a in accs:
            flags = [STATE_CN.get(a.get("state"), a.get("state") or "?")]
            if a.get("ghost"):
                flags.append("幽灵")
            hub = a.get("hub") or {}
            if a.get("hub_missing"):
                flags.append("号文件不见了")
            elif hub:
                flags.append("上游启用" if hub.get("enabled") else "上游停用")
            lines.append("#%d %s ｜ %s ｜ %s"
                         % (a.get("id"), html.escape(cut(a.get("label"), 16)),
                            a.get("realm") or "?", "／".join(flags)))
            lines.append("   余额 %s ｜ 24h %s 次 ｜ %s"
                         % (a.get("credits", 0), a.get("calls_24h", 0),
                            html.escape(cut(a.get("uid_ref"), 18))))
        if s.get("upstream_error"):
            lines.append("")
            lines.append("上游报错：%s" % html.escape(str(s["upstream_error"])[:160]))
        return "\n".join(lines)

    def pool_kb(self, data, st, page, q=""):
        rows = []
        for a in (data.get("accounts") or []):
            rows.append([{"text": "#%d %s" % (a.get("id"), cut(a.get("label"), 18)),
                          "callback_data": "pl:v:%d" % int(a.get("id"))}])
        nav = []
        if page > 1:
            nav.append({"text": "上一页", "callback_data": "pl:l:%s:%d" % (st, page - 1)})
        total = int(data.get("total") or 0)
        if page * int(data.get("size") or self.POOL_PAGE) < total:
            nav.append({"text": "下一页", "callback_data": "pl:l:%s:%d" % (st, page + 1)})
        if nav:
            rows.append(nav)
        rows.append([{"text": "正常", "callback_data": "pl:l:ok:1"},
                     {"text": "待审", "callback_data": "pl:l:pending:1"},
                     {"text": "已撤回", "callback_data": "pl:l:revoked:1"}])
        rows.append([{"text": "幽灵池", "callback_data": "pl:l:ghost:1"},
                     {"text": "全部", "callback_data": "pl:l:all:1"},
                     {"text": "搜索", "callback_data": "pl:q"}])
        rows.append([{"text": "新增账号", "callback_data": "pl:add"},
                     {"text": "返回", "callback_data": "a:home"}])
        return self.kb(rows)

    def pool_detail_text(self, a):
        hub = a.get("hub") or {}
        cred = a.get("cred") or {}
        lines = ["<b>#%d %s</b>" % (a.get("id"), html.escape(str(a.get("label") or ""))),
                 "",
                 "状态：%s%s" % (STATE_CN.get(a.get("state"), a.get("state")),
                                "（幽灵池）" if a.get("ghost") else ""),
                 "区服：%s ｜ 归属：%s" % (a.get("realm") or "?",
                                       "%s %s" % (a.get("user_id"), a.get("username") or "")),
                 "上游 uid：<code>%s</code>" % html.escape(str(a.get("uid_ref") or "—")),
                 "余额：%s ｜ 24h 调用 %s 次 ｜ 延迟 %s ms"
                 % (a.get("credits", 0), a.get("calls_24h", 0), a.get("latency", 0)),
                 "建档：%s ｜ 最后活动：%s"
                 % (a.get("created_at") or "—", a.get("last_seen") or "—")]
        if a.get("hub_missing"):
            lines.append("上游号文件：<b>不在池子里</b>（可点「恢复入池」重建）")
        elif hub:
            lines.append("上游号文件：%s ｜ 剩余 %s / %s ｜ 心跳 %s"
                         % ("启用" if hub.get("enabled") else "停用",
                            hub.get("remain", "—"), hub.get("size", "—"),
                            hub.get("last_checkin") or "—"))
            if hub.get("note"):
                lines.append("上游备注：%s" % html.escape(str(hub["note"])[:120]))
        if cred:
            lines.append("凭据：%s ｜ %s ｜ %s"
                         % (html.escape(str(cred.get("nickname") or "—")),
                            html.escape(str(cred.get("domain") or "—")),
                            html.escape(str(cred.get("token") or "—"))))
        if a.get("note"):
            lines.append("备注：%s" % html.escape(str(a["note"])[:200]))
        hist = a.get("health") or []
        if hist:
            lines.append("")
            lines.append("最近巡检：" + " · ".join(
                "%s %s" % (h.get("at"), "正常" if h.get("healthy") else "异常")
                for h in hist[:5]))
        return "\n".join(lines)

    def pool_detail_kb(self, a):
        i = int(a.get("id") or 0)
        rows = [
            [{"text": "改名", "callback_data": "pl:ren:%d" % i},
             {"text": "改备注", "callback_data": "pl:note:%d" % i}],
        ]
        if a.get("state") == "ok" and not a.get("hub_missing"):
            rows.append([{"text": "停用（移出池子）", "callback_data": "pl:off:%d" % i}])
        else:
            rows.append([{"text": "恢复入池", "callback_data": "pl:on:%d" % i}])
        if a.get("ghost"):
            rows.append([{"text": "取消幽灵（彻底停用）", "callback_data": "pl:gh:%d:0" % i}])
        else:
            rows.append([{"text": "设成幽灵（继续出请求）", "callback_data": "pl:gh:%d:1" % i}])
        rows.append([{"text": "删除", "callback_data": "pl:del:%d" % i},
                     {"text": "刷新", "callback_data": "pl:v:%d" % i}])
        rows.append([{"text": "返回列表", "callback_data": "pl:l:all:1"}])
        return self.kb(rows)

    async def pool_detail(self, chat_id, mid, i):
        data = await self.pool_call("/api/op/pool/item", params={"id": i})
        err = self.api_err(data)
        if err:
            return await self._show(chat_id, mid, "读不到 #%d：%s" % (i, html.escape(err)),
                                    self.kb([[{"text": "返回列表",
                                               "callback_data": "pl:l:all:1"}]]))
        return await self._show(chat_id, mid, self.pool_detail_text(data),
                                self.pool_detail_kb(data))

    # ================================================================ 回调路由
    async def chanpool_cb(self, chat_id, uid, cq, data):
        mid = cq["message"]["message_id"]
        # ---------------- 上游渠道
        if data == "ch:l":
            return await self._show(chat_id, mid, self.chan_text(), self.chan_kb())
        if data == "ch:add":
            self.pending[uid] = ("ch_add", {"step": "key"})
            await self.answer(cq, "先起个短名")
            return await self._show(
                chat_id, mid,
                "<b>新增渠道 · 第 1 步 / 5</b>\n"
                "发一个短名，只能小写字母开头、字母数字下划线，2-16 位。\n"
                "例如 <code>zhongzhuan1</code>。",
                self.kb([[{"text": "取消", "callback_data": "ch:l"}]]))
        if data.startswith("ch:ml:"):
            _, _, k, page = data.split(":", 3)
            return await self._show(chat_id, mid, self.chan_models_text(k, int(page or 0)),
                                    self.chan_models_kb(k, int(page or 0)))
        if data.startswith("ch:mv:"):
            _, _, k, idx = data.split(":", 3)
            return await self._show(chat_id, mid, self.chan_model_text(k, int(idx or 0)),
                                    self.chan_model_kb(k, int(idx or 0)))
        if data.startswith("ch:psync:"):
            k = data.split(":", 2)[-1]
            return await self._show(chat_id, mid, self.psync_text(k, uid),
                                    self.psync_kb(k, uid))
        if data.startswith("ch:psrc:"):
            _, _, k, src = data.split(":", 3)
            last = dict(self.price_sync_cache.get(uid) or {})
            if src == "openrouter":
                self.price_sync_cache[uid] = {"k": k, "url": pricesync.DEFAULT_URL,
                                              "unit": "usd_token"}
                self.pending[uid] = ("ch_ps_rate", {"k": k})
                await self.answer(cq, "发倍率")
                return await self._show(
                    chat_id, mid,
                    "<b>倍率</b>\n官方价 × 倍率 = 售价。\n"
                    "发 <code>1.0</code> 原价；<code>1.2</code> 加两成；"
                    "<code>0.9</code> 打九折。",
                    self.kb([[{"text": "取消", "callback_data": "ch:psync:%s" % k}]]))
            if src == "custom":
                self.pending[uid] = ("ch_ps_url", {"k": k})
                await self.answer(cq, "发价格地址")
                return await self._show(
                    chat_id, mid,
                    "<b>自定义价格地址</b>\n"
                    "发一个 JSON 地址，支持这几种形状：\n"
                    "• OpenAI 兼容 <code>/models</code> 带 <code>pricing.prompt/completion</code>\n"
                    "• <code>{\"模型\":{\"input\":0.06,\"output\":0.18}}</code>\n"
                    "• <code>[{\"model\":\"glm-5.2\",\"input\":0.06,\"output\":0.18}]</code>\n\n"
                    "地址要带 http(s)://，能公网访问。",
                    self.kb([[{"text": "取消", "callback_data": "ch:psync:%s" % k}]]))
            if src == "again":
                if not last.get("url"):
                    return await self.answer(cq, "还没有上次记录")
                self.price_sync_cache[uid] = {"k": k, "url": last["url"],
                                              "unit": last.get("unit") or "auto"}
                self.pending[uid] = ("ch_ps_rate", {"k": k})
                await self.answer(cq, "沿用上次")
                return await self._show(
                    chat_id, mid,
                    "沿用 <code>%s</code>（%s）。\n发倍率，例如 <code>1.0</code>。"
                    % (html.escape(cut(last["url"], 48)),
                       pricesync.UNIT_CN.get(last.get("unit") or "", "自动")),
                    self.kb([[{"text": "取消", "callback_data": "ch:psync:%s" % k}]]))
        if data.startswith("ch:psunit:"):
            _, _, k, unit = data.split(":", 3)
            c = dict(self.price_sync_cache.get(uid) or {})
            if c.get("k") != k or not c.get("url"):
                return await self.answer(cq, "状态过期，重新点同步价格")
            c["unit"] = unit if unit in pricesync.UNITS else "auto"
            self.price_sync_cache[uid] = c
            self.pending[uid] = ("ch_ps_rate", {"k": k})
            await self.answer(cq, "单位：%s" % pricesync.UNIT_CN.get(c["unit"], "自动"))
            return await self._show(
                chat_id, mid,
                "单位：%s。\n发倍率，例如 <code>1.0</code>。"
                % pricesync.UNIT_CN.get(c["unit"], "自动识别"),
                self.kb([[{"text": "取消", "callback_data": "ch:psync:%s" % k}]]))
        if data.startswith("ch:psrate:"):
            k = data.split(":", 2)[-1]
            if not (self.price_sync_cache.get(uid) or {}).get("url"):
                return await self.answer(cq, "状态过期")
            self.pending[uid] = ("ch_ps_rate", {"k": k})
            await self.answer(cq, "发倍率")
            return await self._show(chat_id, mid, "发新的倍率，例如 <code>1.2</code>。",
                                    self.kb([[{"text": "取消",
                                               "callback_data": "ch:psync:%s" % k}]]))
        if data.startswith("ch:psapplyall:"):
            k = data.split(":", 2)[-1]
            if not (self.price_sync_cache.get(uid) or {}).get("plan"):
                return await self.answer(cq, "没有预览")
            await self.answer(cq, "应用中…")
            n, changed = await self.psync_apply(uid, all_channels=True)
            return await self._show(
                chat_id, mid,
                "<b>已应用到全部渠道</b>\n写入 %d 条价格。\n聊天端热重载：%s"
                % (n, changed), self.chan_models_kb(k, 0))
        if data.startswith("ch:psapply:"):
            k = data.split(":", 2)[-1]
            if not (self.price_sync_cache.get(uid) or {}).get("plan"):
                return await self.answer(cq, "没有预览")
            await self.answer(cq, "应用中…")
            n, changed = await self.psync_apply(uid, all_channels=False)
            return await self._show(
                chat_id, mid,
                "<b>已应用价格</b>\n写入 %d 条。\n聊天端热重载：%s\n\n"
                "想让某个模型单独改，进模型详情点「改价格」。"
                % (n, changed), self.chan_models_kb(k, 0))
        if data.startswith("ch:msync:"):
            k = data.split(":", 2)[-1]
            c = chmod.get(self.cfg, k) or {}
            base = str(c.get("api_base") or "").rstrip("/")
            key = str(c.get("api_key") or "").strip()
            if not base or not key:
                return await self.answer(cq, "缺地址或密钥")
            await self.answer(cq, "拉取上游模型…")
            async with aiohttp.ClientSession() as s:
                ups = await modelprobe.list_models(base, key, session=s)
            have = set(self._models(k))
            todo = [m for m in ups if m not in have]
            self.sync_cache[uid] = {"k": k, "models": todo}
            if not todo:
                return await self._show(chat_id, mid,
                                        "上游共 %d 个模型，目录里都已经有了。" % len(ups),
                                        self.kb([[{"text": "回模型列表",
                                                   "callback_data": "ch:ml:%s:0" % k}]]))
            rows = ["<b>同步上游模型 · %s</b>" % html.escape(str(c.get("name") or k)),
                    "上游 %d 个，目录里缺 %d 个：" % (len(ups), len(todo)), ""]
            btns = []
            for i, m in enumerate(todo[:20]):
                rows.append("%d. <code>%s</code>" % (i + 1, html.escape(m)))
                btns.append([{"text": "+ %s" % cut(m, 22), "callback_data": "ch:msa:%s:%d" % (k, i)}])
            if len(todo) > 20:
                rows.append("…只列前 20 个")
            btns.append([{"text": "全部加入（%d）" % min(len(todo), 20),
                          "callback_data": "ch:msall:%s" % k}])
            btns.append([{"text": "返回", "callback_data": "ch:ml:%s:0" % k}])
            return await self._show(chat_id, mid, "\n".join(rows), self.kb(btns))
        if data.startswith("ch:msa:"):
            _, _, k, i = data.split(":", 3)
            cache = self.sync_cache.get(uid) or {}
            todo = cache.get("models") or []
            idx = int(i or 0)
            if idx < 0 or idx >= len(todo):
                return await self.answer(cq, "列表过期，重新同步")
            name = todo[idx]
            self._ensure_model(name, k, upstream=name, label=name)
            modelcat.derive(self.cfg)
            changed = await self.ch_save()
            await self.answer(cq, "已加入 %s" % name)
            return await self._show(chat_id, mid,
                                    "<b>已加入模型</b> <code>%s</code>\n"
                                    "上游名：<code>%s</code>\n"
                                    "计费：跟随渠道（可在模型详情里改）\n"
                                    "聊天端热重载：%s" % (html.escape(name),
                                                          html.escape(name), changed),
                                    self.kb([[{"text": "测试它",
                                               "callback_data": "ch:mt:%s:%d" % (
                                                   k, self._models(k).index(name)
                                                   if name in self._models(k) else 0)}],
                                             [{"text": "继续同步",
                                               "callback_data": "ch:msync:%s" % k}],
                                             [{"text": "回模型列表",
                                               "callback_data": "ch:ml:%s:0" % k}]]))
        if data.startswith("ch:msall:"):
            k = data.split(":", 2)[-1]
            cache = self.sync_cache.get(uid) or {}
            todo = (cache.get("models") or [])[:20]
            if not todo:
                return await self.answer(cq, "没有可加的")
            for name in todo:
                self._ensure_model(name, k, upstream=name, label=name)
            modelcat.derive(self.cfg)
            changed = await self.ch_save()
            await self.answer(cq, "已加入 %d 个" % len(todo))
            return await self._show(chat_id, mid,
                                    "<b>已加入 %d 个模型</b>\n计费默认跟随渠道。\n"
                                    "聊天端热重载：%s" % (len(todo), changed),
                                    self.chan_models_kb(k, 0))
        if data.startswith("ch:ma:"):
            k = data[6:]
            self.pending[uid] = ("ch_model_add", {"key": k, "step": "name"})
            await self.answer(cq, "发模型名")
            return await self._show(
                chat_id, mid,
                "<b>添加模型 · 第 1 步 / 5</b>\n"
                "发「对外模型名」——用户在 /model 里看到、计费用的名字。\n"
                "例如 <code>gpt-5.6-luna</code>。\n"
                "同一个模型可以挂到多条渠道，名字相同的会自动加一条路由。",
                self.kb([[{"text": "取消", "callback_data": "ch:ml:%s:0" % k}]]))
        if data.startswith("ch:mam:"):
            _, _, k, mode = data.split(":", 3)
            pend = self.pending.get(uid)
            if not pend or pend[0] != "ch_model_add":
                return await self.answer(cq, "流程已失效，重新点添加")
            d = dict(pend[1] or {})
            d["mode"] = {"call": "per_call", "token": "per_token",
                         "inherit": "inherit"}.get(mode, "inherit")
            if d["mode"] == "inherit":
                self.pending.pop(uid, None)
                self._ensure_model(d.get("name"), k, upstream=d.get("upstream"),
                                   label=d.get("label"))
                modelcat.derive(self.cfg)
                changed = await self.ch_save()
                return await self._show(
                    chat_id, mid,
                    "<b>已添加模型</b> <code>%s</code>\n计费：跟随渠道\n"
                    "聊天端热重载：%s\n\n建议点「测试此模型」实打一次。"
                    % (html.escape(d.get("name") or ""), changed),
                    self.chan_models_kb(k, 0))
            d["step"] = "price"
            self.pending[uid] = ("ch_model_add", d)
            tip = ("发每次积分，例如 <code>5</code>。"
                   if d["mode"] == "per_call" else
                   "发三段价：<code>命中 未命中 输出</code>，单位积分/百万 token。\n"
                   "例如 <code>0.4 20 55</code>；要单独设高峰价再跟 3 个数：\n"
                   "<code>0.4 20 55 0.6 29 110</code>。")
            return await self._show(chat_id, mid,
                                    "<b>第 4 步 / 5 · 定价</b>\n%s" % tip,
                                    self.kb([[{"text": "取消",
                                               "callback_data": "ch:ml:%s:0" % k}]]))
        if data.startswith("ch:mtall:"):
            _, _, k, page = data.split(":", 3)
            await self.answer(cq, "批量测试中…")
            res = await self.chan_test_all(k, int(page or 0))
            return await self._show(chat_id, mid, res,
                                    self.kb([[{"text": "回模型列表",
                                               "callback_data": "ch:ml:%s:0" % k}]]))
        if data.startswith("ch:mt:"):
            _, _, k, idx = data.split(":", 3)
            await self.answer(cq, "测试中…")
            res = await self.chan_test_model(k, int(idx or 0))
            return await self._show(chat_id, mid, res,
                                    self.chan_model_kb(k, int(idx or 0)))
        if data.startswith("ch:mpp:"):
            _, _, k, idx = data.split(":", 3)
            m = self._model_at(k, idx)
            if not m:
                return await self.answer(cq, "模型列表变了")
            mode = modelcat.pricing_of(self.cfg, k, m).get("mode")
            if mode == "per_token":
                self.pending[uid] = ("ch_price_token",
                                     {"key": k, "model": m, "idx": int(idx or 0)})
                await self.answer(cq, "发三段价")
                return await self._show(
                    chat_id, mid,
                    "<b>改 token 价 · %s</b>\n"
                    "发 <code>命中 未命中 输出</code>（积分/百万 token），"
                    "例如 <code>0.4 20 55</code>。\n"
                    "高峰价另发 3 个数：<code>0.4 20 55 0.6 29 110</code>。"
                    % html.escape(m),
                    self.kb([[{"text": "取消",
                               "callback_data": "ch:mv:%s:%s" % (k, idx)}]]))
            self.pending[uid] = ("ch_price_call",
                                 {"key": k, "model": m, "idx": int(idx or 0)})
            await self.answer(cq, "发每次积分")
            return await self._show(
                chat_id, mid,
                "<b>改按次价 · %s</b>\n发每次扣多少积分，例如 <code>5</code>。"
                % html.escape(m),
                self.kb([[{"text": "取消",
                           "callback_data": "ch:mv:%s:%s" % (k, idx)}]]))
        if data.startswith("ch:mpm:"):
            _, _, k, idx, mode = data.split(":", 4)
            m = self._model_at(k, idx)
            if not m:
                return await self.answer(cq, "模型列表变了")
            node = (self.cfg.get("channels") or {}).setdefault(k, {})
            if not isinstance(node.get("pricing"), dict):
                node["pricing"] = {}
            chp = node["pricing"]
            cur = modelcat.pricing_of(self.cfg, k, m)
            if mode == "inherit":
                chp.pop(m, None)
                modelcat.derive(self.cfg)
                changed = await self.ch_save()
                await self.answer(cq, "已跟随渠道")
                return await self._show(chat_id, mid,
                                        self.chan_model_text(k, int(idx or 0)) +
                                        "\n\n聊天端热重载：%s" % changed,
                                        self.chan_model_kb(k, int(idx or 0)))
            row = dict(chp.get(m) or {})
            row["mode"] = {"call": "per_call", "token": "per_token"}.get(mode, "per_call")
            if row["mode"] == "per_call":
                row.setdefault("per_call", cur.get("per_call") or 1)
            else:
                tok = row.get("token") if isinstance(row.get("token"), dict) else {}
                if not tok:
                    tok = (cur.get("token") or modelcat.normalize(
                        modelcat.DEFAULT_PRICING["_default"]).get("token"))
                row["token"] = tok
            chp[m] = row
            modelcat.derive(self.cfg)
            changed = await self.ch_save()
            await self.answer(cq, "已切换计费")
            return await self._show(chat_id, mid,
                                    self.chan_model_text(k, int(idx or 0)) +
                                    "\n\n聊天端热重载：%s" % changed,
                                    self.chan_model_kb(k, int(idx or 0)))
        if data.startswith("ch:mm:"):
            _, _, k, idx, field = data.split(":", 4)
            m = self._model_at(k, idx)
            if not m:
                return await self.answer(cq, "模型列表变了")
            self.pending[uid] = ("ch_model_edit",
                                 {"key": k, "model": m, "field": field,
                                  "idx": int(idx or 0)})
            tip = ("发新的上游模型名（要发给上游的那个名字）。"
                   if field == "up" else "发新的显示名（用户看到的名字）。")
            await self.answer(cq, "发新值")
            return await self._show(chat_id, mid,
                                    "<b>改 %s · %s</b>\n%s" % (field, html.escape(m), tip),
                                    self.kb([[{"text": "取消",
                                               "callback_data": "ch:mv:%s:%s" % (k, idx)}]]))
        if data.startswith("ch:mtg:"):
            _, _, k, idx = data.split(":", 3)
            m = self._model_at(k, idx)
            if not m:
                return await self.answer(cq, "模型列表变了")
            cat = self.cfg.setdefault("model_catalog", {})
            e = cat.get(m) or {"label": m, "routes": []}
            e["enabled"] = not bool(e.get("enabled", True))
            cat[m] = e
            modelcat.derive(self.cfg)
            changed = await self.ch_save()
            await self.answer(cq, "已%s" % ("启用" if e["enabled"] else "停用"))
            return await self._show(chat_id, mid,
                                    self.chan_model_text(k, int(idx or 0)) +
                                    "\n\n聊天端热重载：%s" % changed,
                                    self.chan_model_kb(k, int(idx or 0)))
        if data.startswith("ch:mdelok:"):
            _, _, k, idx = data.split(":", 3)
            m = self._model_at(k, idx)
            if m:
                self._drop_model_route(m, k)
                modelcat.derive(self.cfg)
                await self.ch_save()
            await self.answer(cq, "已删除")
            return await self._show(chat_id, mid, self.chan_models_text(k, 0),
                                    self.chan_models_kb(k, 0))
        if data.startswith("ch:mdel:"):
            _, _, k, idx = data.split(":", 3)
            m = self._model_at(k, idx)
            if not m:
                return await self.answer(cq, "模型列表变了")
            return await self._show(
                chat_id, mid,
                "删除模型 <code>%s</code>？\n"
                "只从渠道 <code>%s</code> 摘掉；如果它还挂在别的渠道，那边不受影响。\n"
                "用户端 /model 会立刻看不到它。" % (html.escape(m), html.escape(k)),
                self.kb([[{"text": "确认删除",
                           "callback_data": "ch:mdelok:%s:%s" % (k, idx)}],
                         [{"text": "取消", "callback_data": "ch:mv:%s:%s" % (k, idx)}]]))
        if data.startswith("ch:addbill:"):
            mode = data.split(":")[-1].strip().lower()
            pend = self.pending.get(uid)
            if not pend or pend[0] != "ch_add":
                return await self.answer(cq, "流程已失效，重新添加")
            p = dict(pend[1] or {})
            self.pending.pop(uid, None)
            k = p.get("key")
            chs = self.cfg.setdefault("channels", {})
            chs[k] = {"name": p.get("name") or k,
                      "short": (p.get("name") or k)[:6],
                      "api_base": p.get("base"),
                      "api_key": p.get("apikey"),
                      "billing": "token" if mode == "token" else "rule",
                      "models": [], "desc": ""}
            self.cfg["channels"] = chs
            changed = await self.ch_save()
            await self.answer(cq, "已建渠道")
            return await self._show(
                chat_id, mid,
                "<b>渠道已建好</b> <code>%s</code>\n地址：%s\n计费：%s\n聊天端热重载：%s\n\n"
                "下一步：点「模型管理 → 添加模型」，加完可以逐个测试。"
                % (k, html.escape(p.get("base") or ""),
                   BILLING_CN.get(chs[k]["billing"], chs[k]["billing"]), changed),
                self.chan_detail_kb(k))
        if data.startswith("ch:v:"):
            k = data[5:]
            return await self._show(chat_id, mid, self.chan_detail_text(k),
                                    self.chan_detail_kb(k))
        if data.startswith("ch:ed:"):
            _, _, field, k = data.split(":", 3)
            c = chmod.get(self.cfg, k) or {}
            tips = {
                "name": "发新的显示名（例如「XX 中转」）。",
                "base": "发新的地址，要带 http(s)://，一般以 /v1 结尾。\n例如 <code>https://api.xxx.com/v1</code>",
                "key": "发新的密钥（sk- 开头那串）。发完自动热重载。",
                "models": "发模型名，逗号或空格分隔；发 <code>-</code> 表示不限。\n当前：%s"
                          % ("、".join(c.get("models") or []) or "不限"),
                "billing": "计费方式：发 <code>rule</code>（按轮，适合自家网关）"
                           "或 <code>token</code>（按 token，适合中转）。",
                "desc": "发一句说明，显示在详情页。发 <code>-</code> 清空。",
            }
            self.pending[uid] = ("ch_set", {"field": field, "key": k})
            await self.answer(cq, "发新内容")
            return await self._show(chat_id, mid, "<b>改 %s</b>\n%s"
                                    % (field, tips.get(field, "发新内容。")),
                                    self.kb([[{"text": "取消",
                                               "callback_data": "ch:v:%s" % k}]]))
        if data.startswith("ch:test:"):
            k = data[8:]
            await self.answer(cq, "测试中…")
            res = await self.chan_test(k)
            return await self._show(chat_id, mid, "<b>连通测试 · %s</b>\n\n%s" % (k, res),
                                    self.kb([[{"text": "回到渠道",
                                               "callback_data": "ch:v:%s" % k}]]))
        if data.startswith("ch:def:"):
            k = data[7:]
            self.cfg["default_channel"] = k
            changed = await self.ch_save()
            await self.answer(cq, "已设为默认")
            return await self._show(chat_id, mid,
                                    "<b>已设为默认</b>：<code>%s</code>\n聊天端热重载：%s"
                                    % (k, changed), self.chan_detail_kb(k))
        if data.startswith("ch:tg:"):
            k = data[6:]
            chs = self.cfg.setdefault("channels", {})
            cur = chs.get(k) or {}
            if cur.get("api_key_off"):
                cur["api_key"] = cur.pop("api_key_off")
                msg = "已恢复启用。"
            else:
                if not (cur.get("api_key") or "").strip():
                    await self.answer(cq, "本来就没有密钥")
                    return await self._show(chat_id, mid, self.chan_detail_text(k),
                                            self.chan_detail_kb(k))
                cur["api_key_off"] = cur.get("api_key") or ""
                cur["api_key"] = ""
                msg = "已停用（密钥移到 api_key_off，随时能恢复）。"
            chs[k] = cur
            self.cfg["channels"] = chs
            changed = await self.ch_save()
            await self.answer(cq, "已保存")
            return await self._show(chat_id, mid, "<b>%s</b>\n%s\n聊天端热重载：%s"
                                    % (html.escape(str(cur.get("name") or k)), msg, changed),
                                    self.chan_detail_kb(k))
        if data.startswith("ch:del:"):
            k = data[7:]
            await self.answer(cq, "确认删除")
            return await self._show(
                chat_id, mid,
                "删除渠道 <code>%s</code>？\n删完用户就没法走这条线了，配置里的密钥也会一起消失。"
                % k,
                self.kb([[{"text": "确认删除", "callback_data": "ch:delok:%s" % k}],
                         [{"text": "取消", "callback_data": "ch:v:%s" % k}]]))
        if data.startswith("ch:delok:"):
            k = data[9:]
            chs = self.cfg.get("channels") or {}
            # 留墓碑而不是 pop：wb / official 是内置默认，条目一缺就会被补回来
            chs[k] = {"deleted": True}
            self.cfg["channels"] = chs
            if str(self.cfg.get("default_channel") or "") == k:
                left = list(chmod.channels(self.cfg))
                self.cfg["default_channel"] = left[0] if left else "wb"
            changed = await self.ch_save()
            await self.answer(cq, "已删除")
            left = list(chmod.channels(self.cfg))
            tip = "" if left else "\n注意：一条渠道都不剩了，聊天端会回落到顶层 api_base 配置。"
            return await self._show(chat_id, mid,
                                    "<b>已删除 %s</b>\n剩余：%s\n默认渠道：<code>%s</code>%s\n聊天端热重载：%s"
                                    % (k, "、".join(left) or "无",
                                       self.cfg.get("default_channel"), tip, changed),
                                    self.chan_kb())

        # ---------------- 号池
        if data.startswith("pl:l:"):
            _, _, st, page = (data.split(":") + ["1"])[:4]
            data_ = await self.pool_call("/api/op/pool/list",
                                        params={"state": st, "page": int(page or 1),
                                                "size": self.POOL_PAGE, "q": ""})
            err = self.api_err(data_)
            if err:
                await self.answer(cq, "读取失败")
                return await self._show(chat_id, mid,
                                        "号池读取失败：%s" % html.escape(err),
                                        self.kb([[{"text": "返回",
                                                   "callback_data": "a:home"}]]))
            return await self._show(chat_id, mid, self.pool_text(data_, st, int(page or 1)),
                                    self.pool_kb(data_, st, int(page or 1)))
        if data == "pl:q":
            self.pending[uid] = ("pl_find", 0)
            await self.answer(cq, "发关键词")
            return await self._show(chat_id, mid,
                                    "发关键词：账号名、uid 或备注的一部分，"
                                    "也可以直接发数字查编号。",
                                    self.kb([[{"text": "取消",
                                               "callback_data": "pl:l:all:1"}]]))
        if data == "pl:add":
            await self.answer(cq, "选区服")
            return await self._show(
                chat_id, mid,
                "<b>新增号池账号 · 第 1 步 / 2</b>\n这个号是哪个区服的？",
                self.kb([[{"text": "国内 cn", "callback_data": "pl:addcn"},
                          {"text": "国际 intl", "callback_data": "pl:addintl"}],
                         [{"text": "取消", "callback_data": "pl:l:all:1"}]]))
        if data in ("pl:addcn", "pl:addintl"):
            realm = "cn" if data.endswith("cn") else "intl"
            self.pending[uid] = ("pl_raw", {"realm": realm})
            await self.answer(cq, "贴凭据")
            return await self._show(
                chat_id, mid,
                "<b>新增账号 · 第 2 步 / 2</b>（%s）\n"
                "把浏览器授权页导出的那条 JSON 整段发过来，必须含 "
                "<code>accessToken</code>。\n"
                "收到后直接入池，名字先用昵称，进详情能改。" % realm,
                self.kb([[{"text": "取消", "callback_data": "pl:l:all:1"}]]))
        if data.startswith("pl:v:"):
            return await self.pool_detail(chat_id, mid, int(data[5:]))
        if data.startswith("pl:ren:"):
            i = int(data[7:])
            self.pending[uid] = ("pl_ren", i)
            await self.answer(cq, "发新名字")
            return await self._show(chat_id, mid, "发新的账号名（16 字以内好认）。",
                                    self.kb([[{"text": "取消",
                                               "callback_data": "pl:v:%d" % i}]]))
        if data.startswith("pl:note:"):
            i = int(data[8:])
            self.pending[uid] = ("pl_note", i)
            await self.answer(cq, "发备注")
            return await self._show(chat_id, mid, "发一句备注（发 <code>-</code> 清空）。",
                                    self.kb([[{"text": "取消",
                                               "callback_data": "pl:v:%d" % i}]]))
        if data.startswith(("pl:on:", "pl:off:")):
            i = int(data.split(":")[2])
            st = "ok" if data.startswith("pl:on:") else "revoked"
            res = await self.pool_call("/api/op/pool/update", {"id": i, "state": st})
            err = self.api_err(res)
            if err:
                await self.answer(cq, "失败")
                return await self._show(chat_id, mid, "操作失败：%s" % html.escape(err),
                                        self.kb([[{"text": "回到账号",
                                                   "callback_data": "pl:v:%d" % i}]]))
            await self.answer(cq, "已入池" if st == "ok" else "已停用")
            warn = res.get("warning")
            if warn:
                await self.send(chat_id, "注意：%s" % html.escape(str(warn)[:200]))
            return await self.pool_detail(chat_id, mid, i)
        if data.startswith("pl:gh:"):
            _, _, sid, on = data.split(":", 3)
            i = int(sid)
            res = await self.pool_call("/api/op/pool/ghost", {"id": i, "on": on == "1"})
            err = self.api_err(res)
            if err:
                await self.answer(cq, "失败")
                return await self._show(chat_id, mid, "操作失败：%s" % html.escape(err),
                                        self.kb([[{"text": "回到账号",
                                                   "callback_data": "pl:v:%d" % i}]]))
            await self.answer(cq, "已设幽灵" if on == "1" else "已彻底停用")
            return await self.pool_detail(chat_id, mid, i)
        if data.startswith("pl:del:"):
            i = int(data[7:])
            await self.answer(cq, "选删除方式")
            return await self._show(
                chat_id, mid,
                "<b>删除 #%d</b>\n"
                "「移出池子」= 停用上游、记录留着（可恢复）。\n"
                "「彻底删除」= 连凭据和号文件一起清掉，不可恢复。" % i,
                self.kb([[{"text": "移出池子", "callback_data": "pl:delok:%d" % i}],
                         [{"text": "彻底删除", "callback_data": "pl:delhard:%d" % i}],
                         [{"text": "取消", "callback_data": "pl:v:%d" % i}]]))
        if data.startswith(("pl:delok:", "pl:delhard:")):
            hard = data.startswith("pl:delhard:")
            i = int(data.split(":")[2])
            res = await self.pool_call("/api/op/pool/delete", {"id": i, "hard": hard})
            err = self.api_err(res)
            if err:
                await self.answer(cq, "失败")
                return await self._show(chat_id, mid, "删除失败：%s" % html.escape(err),
                                        self.kb([[{"text": "回到账号",
                                                   "callback_data": "pl:v:%d" % i}]]))
            await self.answer(cq, "已删除")
            d = await self.pool_call("/api/op/pool/list",
                                     params={"state": "all", "page": 1,
                                             "size": self.POOL_PAGE, "q": ""})
            txt = ("<b>#%d 已%s</b>\n\n" % (i, "彻底删除" if hard else "移出池子")
                   + (self.pool_text(d, "all", 1) if not self.api_err(d) else ""))
            return await self._show(chat_id, mid, txt,
                                    self.pool_kb(d, "all", 1) if not self.api_err(d)
                                    else self.kb([[{"text": "返回", "callback_data": "a:home"}]]))
        await self.answer(cq, "未知操作")
        return None

    # ================================================================ 文字输入
    async def chanpool_pending(self, chat_id, uid, action, payload, text):
        """处理本模块的 pending。返回 True 表示已经消费掉这条消息。"""
        t = (text or "").strip()

        # ---------------- 新增渠道（4 步）
        if action == "ch_add":
            step = (payload or {}).get("step")
            p = dict(payload or {})
            if step == "key":
                k = t.lower()
                if not CH_KEY_RE.match(k):
                    return await self.send(chat_id,
                                           "短名不合格：小写字母开头，字母数字下划线，2-16 位。再发一次。",
                                           self.kb([[{"text": "取消",
                                                      "callback_data": "ch:l"}]])) or True
                existing = set(chmod.channels(self.cfg))
                if k in existing:
                    return await self.send(chat_id, "短名 <code>%s</code> 已经有了，换一个。" % k,
                                           self.kb([[{"text": "取消",
                                                      "callback_data": "ch:l"}]])) or True
                self.pending[uid] = ("ch_add", {"step": "name", "key": k})
                return await self.send(
                    chat_id,
                    "<b>第 2 步 / 5</b>\n短名 <code>%s</code>。现在发显示名（用户看到的名字）。" % k,
                    self.kb([[{"text": "取消", "callback_data": "ch:l"}]])) or True
            if step == "name":
                p["name"] = t[:32] or p.get("key")
                p["step"] = "base"
                self.pending[uid] = ("ch_add", p)
                return await self.send(
                    chat_id,
                    "<b>第 3 步 / 5</b>\n发地址（api_base），带 http(s)://，一般以 /v1 结尾。\n"
                    "例如 <code>https://api.xxx.com/v1</code>",
                    self.kb([[{"text": "取消", "callback_data": "ch:l"}]])) or True
            if step == "base":
                if not re.match(r"^https?://[^\s]+$", t):
                    return await self.send(chat_id, "地址要以 http:// 或 https:// 开头，再发一次。",
                                           self.kb([[{"text": "取消",
                                                      "callback_data": "ch:l"}]])) or True
                p["base"] = t
                p["step"] = "apikey"
                self.pending[uid] = ("ch_add", p)
                return await self.send(
                    chat_id, "<b>第 4 步 / 5</b>\n发密钥（sk- 开头那串）。",
                    self.kb([[{"text": "取消", "callback_data": "ch:l"}]])) or True
            if step == "apikey":
                if len(t) < 8:
                    return await self.send(chat_id, "密钥太短了，再发一次。",
                                           self.kb([[{"text": "取消",
                                                      "callback_data": "ch:l"}]])) or True
                p["apikey"] = t
                p["step"] = "billing"
                self.pending[uid] = ("ch_add", p)
                return await self.send(
                    chat_id,
                    "<b>第 5 步 / 5 · 计费方式</b>\n"
                    "这条线怎么扣钱？\n"
                    "• 按轮：自建网关 / 按次规则，1-10 分一轮\n"
                    "• 按 token：中转 / 官方，按输入输出和缓存三段计价\n\n"
                    "选完建渠道，模型可以逐个加、逐个定价。",
                    self.kb([[{"text": "按轮（自建网关）",
                               "callback_data": "ch:addbill:rule"},
                              {"text": "按 token（中转）",
                               "callback_data": "ch:addbill:token"}],
                             [{"text": "取消", "callback_data": "ch:l"}]])) or True

        # ---------------- 批量同步价格
        if action == "ch_ps_url":
            k = (payload or {}).get("k")
            if not pricesync.valid_url(t):
                return await self.send(chat_id, "地址要以 http(s):// 开头，再发一次。",
                                       self.kb([[{"text": "取消",
                                                  "callback_data": "ch:psync:%s" % k}]])) or True
            self.price_sync_cache[uid] = {"k": k, "url": t.strip(), "unit": "auto"}
            auto = ""
            try:
                items, err = await pricesync.fetch(t.strip(), timeout=20)
                if not err:
                    auto = pricesync.detect_unit(items)
            except Exception:
                auto = ""
            return await self.send(
                chat_id,
                "<b>价格单位</b>\n这张表里的价格是什么单位？\n"
                "选错会差 100 万倍（美元/token 和 美元/百万 的区别）。\n"
                "%s" % (("自动探测像：<b>%s</b>（人民币价就选元/百万）"
                         % pricesync.UNIT_CN.get(auto, auto))
                        if auto else "自动探测失败，手动选一个。"),
                self.psync_unit_kb(k, auto=auto)) or True
        if action == "ch_ps_rate":
            k = (payload or {}).get("k")
            c = dict(self.price_sync_cache.get(uid) or {})
            if c.get("k") != k or not c.get("url"):
                return await self.send(chat_id, "同步状态过期，重新点一次「同步价格」。") or True
            try:
                rate = float(t.replace("×", "").replace("x", "").strip())
            except ValueError:
                rate = -1
            if not (0 < rate <= 100):
                return await self.send(chat_id, "倍率发 0 到 100 之间的数，例如 1.0。",
                                       self.kb([[{"text": "取消",
                                                  "callback_data": "ch:psync:%s" % k}]])) or True
            await self.send(chat_id, "正在拉取价格表…")
            items, err = await pricesync.fetch(c["url"], timeout=25)
            if err:
                return await self.send(chat_id, "拉价格失败：%s" % html.escape(err[:200]),
                                       self.kb([[{"text": "重试",
                                                  "callback_data": "ch:psync:%s" % k}]])) or True
            unit = c.get("unit") or "auto"
            if unit not in pricesync.UNITS:
                unit = pricesync.detect_unit(items)
            plan = pricesync.plan(self.cfg, k, items, unit, rate)
            c.update({"unit": unit, "markup": rate, "items": items, "plan": plan})
            self.price_sync_cache[uid] = c
            return await self.send(chat_id, self.psync_preview_text(uid),
                                   self.psync_preview_kb(k, uid)) or True

        # ---------------- 模型：添加 / 改上游名 / 改价
        if action == "ch_model_add":
            d = dict(payload or {})
            step = d.get("step")
            k = d.get("key")
            if step == "name":
                name = t.strip()
                if not name or len(name) > 64 or re.search(r"[\s/\\]", name):
                    return await self.send(
                        chat_id, "模型名不能为空、不能含空格或斜杠，再发一次。",
                        self.kb([[{"text": "取消",
                                   "callback_data": "ch:ml:%s:0" % k}]])) or True
                if modelcat.channel_has(self.cfg, k, name):
                    return await self.send(
                        chat_id, "渠道 <code>%s</code> 里已经有 <code>%s</code> 了。"
                        % (html.escape(k), html.escape(name)),
                        self.kb([[{"text": "回模型列表",
                                   "callback_data": "ch:ml:%s:0" % k}]])) or True
                d["name"] = name
                d["step"] = "upstream"
                self.pending[uid] = ("ch_model_add", d)
                return await self.send(
                    chat_id,
                    "<b>第 2 步 / 4 · 上游名</b>\n"
                    "发给上游的真实模型名。同名就发 <code>-</code>。\n"
                    "例如对外叫 <code>gpt-5.6-luna</code>，上游叫 "
                    "<code>gpt-5.6-luna-1106</code>，这里就发后者。",
                    self.kb([[{"text": "取消",
                               "callback_data": "ch:ml:%s:0" % k}]])) or True
            if step == "upstream":
                d["upstream"] = d.get("name") if t in ("-", "", "同名") else t[:64]
                d["step"] = "mode"
                self.pending[uid] = ("ch_model_add", d)
                return await self.send(
                    chat_id,
                    "<b>第 3 步 / 4 · 计费方式</b>\n"
                    "• 按次：每次成功对话固定扣 N 分（可再改）\n"
                    "• 按 token：输入/输出/缓存三段价\n"
                    "• 跟随渠道：用渠道默认（rule 按轮 / token 按内置价）",
                    self.kb([[{"text": "按次", "callback_data": "ch:mam:%s:call" % k},
                              {"text": "按 token", "callback_data": "ch:mam:%s:token" % k}],
                             [{"text": "跟随渠道",
                               "callback_data": "ch:mam:%s:inherit" % k}],
                             [{"text": "取消", "callback_data": "ch:ml:%s:0" % k}]])) or True
            if step == "price":
                mode = d.get("mode")
                name = d.get("name")
                if mode == "per_call":
                    try:
                        v = float(t.replace("分", "").strip())
                    except ValueError:
                        v = -1
                    if v <= 0 or v > 10000:
                        return await self.send(chat_id, "发一个正数，例如 5。") or True
                    row = {"mode": "per_call", "per_call": v}
                else:
                    nums = []
                    try:
                        nums = [float(x) for x in re.split(r"[,，\s]+", t.strip()) if x]
                    except ValueError:
                        nums = []
                    if len(nums) not in (3, 6):
                        return await self.send(
                            chat_id, "要 3 个数（命中 未命中 输出）或 6 个数"
                                     "（再加高峰三段），再发一次。") or True
                    off = nums[:3]
                    peak = nums[3:] if len(nums) == 6 else nums[:3]
                    row = {"mode": "per_token",
                           "token": {"hit_in": {"off": off[0], "peak": peak[0]},
                                     "miss_in": {"off": off[1], "peak": peak[1]},
                                     "out": {"off": off[2], "peak": peak[2]}}}
                self._ensure_model(name, k, upstream=d.get("upstream"),
                                   label=d.get("label"))
                self._save_pricing(k, name, row)
                modelcat.derive(self.cfg)
                changed = await self.ch_save()
                self.pending.pop(uid, None)
                ms = self._models(k)
                idx = ms.index(name) if name in ms else 0
                return await self.send(
                    chat_id,
                    "<b>已添加模型</b> <code>%s</code>\n%s\n聊天端热重载：%s\n\n"
                    "建议点「测试此模型」实打一次。"
                    % (html.escape(name), modelcat.price_line(
                        self.cfg, k, name, chmod.seg_of(cfg=self.cfg)), changed),
                    self.chan_model_kb(k, int(idx or 0))) or True
        if action == "ch_model_edit":
            d = dict(payload or {})
            k, m, field = d.get("key"), d.get("model"), d.get("field")
            cat = self.cfg.setdefault("model_catalog", {})
            e = cat.get(m)
            if not isinstance(e, dict):
                return await self.send(chat_id, "模型不存在了，回列表刷新。") or True
            if field == "up":
                e["routes"] = [r for r in (e.get("routes") or [])
                               if isinstance(r, dict) and r.get("channel") != k]
                e["routes"].append({"channel": k, "upstream": t[:64], "weight": 10})
            else:
                e["label"] = t[:40]
            cat[m] = e
            modelcat.derive(self.cfg)
            changed = await self.ch_save()
            idx = int(d.get("idx") or 0)
            return await self.send(chat_id,
                                   "已保存\n\n%s\n\n聊天端热重载：%s"
                                   % (self.chan_model_text(k, int(idx or 0)), changed),
                                   self.chan_model_kb(k, int(idx or 0))) or True
        if action in ("ch_price_call", "ch_price_token"):
            d = dict(payload or {})
            k, m = d.get("key"), d.get("model")
            node = (self.cfg.get("channels") or {}).setdefault(k, {})
            if not isinstance(node.get("pricing"), dict):
                node["pricing"] = {}
            row = dict(node["pricing"].get(m) or {})
            if action == "ch_price_call":
                try:
                    v = float(t.replace("分", "").strip())
                except ValueError:
                    v = -1
                if v <= 0 or v > 10000:
                    return await self.send(chat_id, "发一个正数，例如 5。") or True
                row["mode"] = "per_call"
                row["per_call"] = v
            else:
                nums = []
                try:
                    nums = [float(x) for x in re.split(r"[,，\s]+", t.strip()) if x]
                except ValueError:
                    nums = []
                if len(nums) not in (3, 6):
                    return await self.send(
                        chat_id, "要 3 个数（命中 未命中 输出）或 6 个数"
                                 "（再加高峰三段），再发一次。") or True
                off = nums[:3]
                peak = nums[3:] if len(nums) == 6 else nums[:3]
                row["mode"] = "per_token"
                cur_tok = row.get("token") if isinstance(row.get("token"), dict) else {}
                tok = {}
                for i, key in enumerate(("hit_in", "miss_in", "out")):
                    old_seg = cur_tok.get(key) if isinstance(cur_tok.get(key), dict) else {}
                    # 只发 3 个数 = 只改平峰，高峰保留（避免改一次价把高峰价抹掉）
                    pk = peak[i] if len(nums) == 6 else old_seg.get("peak", off[i])
                    tok[key] = {"off": off[i], "peak": pk}
                row["token"] = tok
            self._save_pricing(k, m, row)
            modelcat.derive(self.cfg)
            changed = await self.ch_save()
            idx = int(d.get("idx") or 0)
            return await self.send(chat_id,
                                   "已保存\n\n%s\n\n聊天端热重载：%s"
                                   % (self.chan_model_text(k, int(idx or 0)), changed),
                                   self.chan_model_kb(k, int(idx or 0))) or True

        # ---------------- 改渠道字段
        if action == "ch_set":
            field = (payload or {}).get("field")
            k = (payload or {}).get("key")
            chs = self.cfg.setdefault("channels", {})
            cur = chs.get(k)
            if cur is None:
                cur = dict(chmod.get(self.cfg, k) or {})
            if not t:
                return await self.send(chat_id, "内容是空的，再发一次。") or True
            if field == "base" and not re.match(r"^https?://[^\s]+$", t):
                return await self.send(chat_id, "地址要以 http:// 或 https:// 开头，再发一次。") or True
            if field == "billing":
                if t.lower() not in ("rule", "token"):
                    return await self.send(chat_id, "只能发 rule 或 token。") or True
                cur["billing"] = t.lower()
            elif field == "models":
                names = [] if t in ("-", "不限") else \
                    [x for x in re.split(r"[,，\s]+", t) if x]
                self.pending.pop(uid, None)
                self.apply_model_list(k, names)
                changed = await self.ch_save()
                return await self.send(
                    chat_id,
                    "<b>已保存</b>\n\n%s\n\n聊天端热重载：%s"
                    % (self.chan_detail_text(k), changed),
                    self.chan_detail_kb(k)) or True
            elif field == "desc":
                cur["desc"] = "" if t == "-" else t[:120]
            elif field == "key":
                cur["api_key"] = t
                cur.pop("api_key_off", None)
            elif field == "name":
                cur["name"] = t[:32]
            elif field == "base":
                cur["api_base"] = t
            chs[k] = cur
            self.cfg["channels"] = chs
            changed = await self.ch_save()
            return await self.send(chat_id,
                                   "<b>已保存</b>\n\n%s\n\n聊天端热重载：%s"
                                   % (self.chan_detail_text(k), changed),
                                   self.chan_detail_kb(k)) or True

        # ---------------- 号池：搜索
        if action == "pl_find":
            if t.isdigit():
                return await self.pool_detail(chat_id, None, int(t)) or True
            d = await self.pool_call("/api/op/pool/list",
                                     params={"state": "all", "page": 1, "size": 10, "q": t})
            err = self.api_err(d)
            if err:
                return await self.send(chat_id, "搜索失败：%s" % html.escape(err)) or True
            return await self.send(chat_id, self.pool_text(d, "all", 1, t),
                                   self.pool_kb(d, "all", 1)) or True

        # ---------------- 号池：新增
        if action == "pl_raw":
            realm = (payload or {}).get("realm") or "cn"
            if not t.startswith("{"):
                return await self.send(chat_id, "要发完整的 JSON（大括号开头），再发一次。") or True
            try:
                cred = json.loads(t)
            except Exception as e:
                return await self.send(chat_id, "JSON 解析失败：%s\n再发一次。"
                                       % html.escape(str(e)[:120])) or True
            if not str(cred.get("accessToken") or "").strip():
                return await self.send(chat_id, "这段 JSON 里没有 <code>accessToken</code>。") or True
            await self.send(chat_id, "收到，正在入池…")
            res = await self.pool_call("/api/op/pool/add",
                                       {"realm": realm, "label": "", "raw": t,
                                        "user_id": 0, "approve": True})
            err = self.api_err(res)
            if err:
                return await self.send(chat_id, "入池失败：%s" % html.escape(err)) or True
            i = int(res.get("id") or 0)
            state = res.get("state")
            tip = "已入池" if state == "ok" else "已建档，但入池失败：%s" % (res.get("error") or "")
            return await self.send(chat_id,
                                   "<b>已收下</b> #%d（%s）\n%s"
                                   % (i, realm, html.escape(str(tip))),
                                   self.kb([[{"text": "看这个号",
                                              "callback_data": "pl:v:%d" % i}],
                                            [{"text": "回号池列表",
                                              "callback_data": "pl:l:all:1"}]])) or True

        # ---------------- 号池：改名 / 备注
        if action in ("pl_ren", "pl_note"):
            i = int(payload or 0)
            body = {"id": i}
            if action == "pl_ren":
                body["label"] = t[:64]
            else:
                body["note"] = "" if t == "-" else t[:255]
            res = await self.pool_call("/api/op/pool/update", body)
            err = self.api_err(res)
            if err:
                return await self.send(chat_id, "保存失败：%s" % html.escape(err)) or True
            acc = res.get("account") or {}
            if acc:
                return await self.send(chat_id, self.pool_detail_text(acc),
                                       self.pool_detail_kb(acc)) or True
            return await self.pool_detail(chat_id, None, i) or True

        return False
