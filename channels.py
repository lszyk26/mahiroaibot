#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""渠道（上游线路）+ 计价。

两套渠道：
  wb       自建 WB 网关，按「每轮规则」扣积分（chat/tool/long 那套，1-10 分/轮）
  official DeepSeek 官方 API 官转，按 token 计费

2026-11-29 起，模型与价格以 config.model_catalog / config.model_pricing 为准
（见 modelcat.py）。本模块只负责：
  - 渠道定义与可用性
  - 高峰时段判定（读 config.channel_pricing，不再写死）
  - 把 modelcat 的计价结果转成面板/调用方要的形状
  - 模型名 -> 该渠道上游名的映射（目录优先，旧别名表兜底）
"""
import datetime
import json
import os

import modelcat
from modelcat import DEFAULT_PRICING as PRICING   # 旧名字保留，外部还在引用

BASE = os.path.dirname(os.path.abspath(__file__))
HOLIDAY_FILE = os.path.join(BASE, "data", "holidays.json")
TZ = datetime.timezone(datetime.timedelta(hours=8))

DEFAULT_CHANNELS = {
    "wb": {
        "name": "WB渠道",
        "short": "WB",
        "api_base": "",
        "api_key": "",
        "billing": "rule",
        "models": [],
        "desc": "自建网关，按轮计费，1-10 分/轮",
    },
    "official": {
        "name": "官转（官方API）",
        "short": "官转",
        "api_base": "https://api.deepseek.com/v1",
        "api_key": "",
        "billing": "token",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "price": {"input": 30, "output": 120},
        "peak": {"input": 45, "output": 150},
        "desc": "DeepSeek 官方线路，按 token 计费",
    },
}

# 文件缺失时的兜底表（data/ 不进 git，新机器上照样按法定节假日算）
DEFAULT_HOLIDAYS = ["2025-01-01", "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31", "2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04", "2025-04-04", "2025-04-05", "2025-04-06", "2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04", "2025-05-05", "2025-05-31", "2025-06-01", "2025-06-02", "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-04", "2025-10-05", "2025-10-06", "2025-10-07", "2025-10-08", "2026-01-01", "2026-01-02", "2026-01-03", "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-21", "2026-02-22", "2026-04-04", "2026-04-05", "2026-04-06", "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05", "2026-06-19", "2026-06-20", "2026-06-21", "2026-09-25", "2026-09-26", "2026-09-27", "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08", "2027-01-01", "2027-01-02", "2027-01-03", "2027-02-05", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11", "2027-04-04", "2027-04-05", "2027-04-06", "2027-05-01", "2027-05-02", "2027-05-03", "2027-05-04", "2027-05-05", "2027-06-09", "2027-06-10", "2027-06-11", "2027-09-15", "2027-09-16", "2027-09-17", "2027-10-01", "2027-10-02", "2027-10-03", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07"]

DEFAULT_PEAK_WEEKDAYS = [0, 1, 2, 3, 4]          # 周一至周五
DEFAULT_PEAK_RANGES = ["09:00-12:00", "14:00-18:00"]

_holidays = {"loaded": 0.0, "days": set(), "path": ""}


def channel_pricing(cfg):
    c = (cfg or {}).get("channel_pricing") or {}
    return c if isinstance(c, dict) else {}


def channels(cfg):
    """把 config 里的 channels 与默认值合并，缺字段用默认补齐。

    墓碑：管理端删渠道时不会真的抹掉 key，而是留一条 {"deleted": true}。
    """
    raw = (cfg or {}).get("channels") or {}
    dead = {k for k, v in raw.items() if (v or {}).get("deleted")}
    out = {}
    for k, d in DEFAULT_CHANNELS.items():
        if k in dead:
            continue
        one = dict(d)
        one.update({kk: vv for kk, vv in (raw.get(k) or {}).items() if kk != "deleted"})
        out[k] = one
    for k, one in raw.items():
        if k in out or k in dead:
            continue
        base = dict(DEFAULT_CHANNELS["wb"])
        base.update({kk: vv for kk, vv in (one or {}).items() if kk != "deleted"})
        out[k] = base
    return out


def get(cfg, key):
    return channels(cfg).get((key or "wb").strip().lower())


def ready(cfg, key):
    """这个渠道现在能不能用：有 key，且有 base。"""
    one = get(cfg, key)
    if not one:
        return False
    return bool((one.get("api_key") or "").strip()) and bool((one.get("api_base") or "").strip())


def usable_keys(cfg):
    return [k for k in channels(cfg) if ready(cfg, k)]


def default_key(cfg):
    """用户没选过渠道时走哪个：配置的 default_channel，否则第一个能用的，否则 wb。"""
    want = ((cfg or {}).get("default_channel") or "wb").strip().lower()
    if ready(cfg, want):
        return want
    for k in usable_keys(cfg):
        return k
    return want


# ---------------------------------------------------------------- 高峰判定
def holidays(cfg=None):
    """法定节假日集合（YYYY-MM-DD）。文件改了不用重启，靠 mtime 热加载。"""
    cp = channel_pricing(cfg)
    path = cp.get("holiday_file") or HOLIDAY_FILE
    if not os.path.isabs(path):
        path = os.path.join(BASE, path)
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return set(DEFAULT_HOLIDAYS)
    if mt == _holidays["loaded"] and path == _holidays["path"]:
        return _holidays["days"]
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        days = set()
        for k in ("holidays", "makeup_workdays"):
            for d in data.get(k) or []:
                days.add(str(d).strip())
        _holidays["days"] = days
        _holidays["loaded"] = mt
        _holidays["path"] = path
    except Exception:
        return _holidays["days"]
    return _holidays["days"]


def now_local(ts=None):
    if ts is None:
        return datetime.datetime.now(TZ)
    return datetime.datetime.fromtimestamp(float(ts), TZ)


def _peak_ranges(cfg=None):
    cp = channel_pricing(cfg)
    raw = cp.get("peak_ranges") or DEFAULT_PEAK_RANGES
    out = []
    for one in raw:
        s = str(one or "").strip()
        if "-" not in s:
            continue
        a, _, b = s.partition("-")
        try:
            ha, ma = [int(x) for x in a.strip().split(":")[:2]]
            hb, mb = [int(x) for x in b.strip().split(":")[:2]]
        except Exception:
            continue
        out.append(((ha, ma), (hb, mb)))
    return out or [((9, 0), (12, 0)), ((14, 0), (18, 0))]


def _peak_weekdays(cfg=None):
    raw = channel_pricing(cfg).get("peak_weekdays")
    if isinstance(raw, (list, tuple)):
        try:
            days = {int(x) for x in raw}
        except Exception:
            days = set()
        if days:
            return days
    return set(DEFAULT_PEAK_WEEKDAYS)


def is_peak(ts=None, cfg=None):
    """配置的高峰星期 + 时段，且不在法定节假日里。旧调用 is_peak(ts) 照样能用。"""
    d = now_local(ts)
    if d.weekday() not in _peak_weekdays(cfg):
        return False
    if d.strftime("%Y-%m-%d") in holidays(cfg):
        return False
    hm = (d.hour, d.minute)
    for a, b in _peak_ranges(cfg):
        if a <= hm < b:
            return True
    return False


def peak_note(ts=None, cfg=None):
    d = now_local(ts)
    if is_peak(ts, cfg):
        return "高峰"
    if d.weekday() not in _peak_weekdays(cfg):
        return "非高峰（周末）"
    if d.strftime("%Y-%m-%d") in holidays(cfg):
        return "非高峰（法定节假日）"
    return "非高峰"


def seg_of(ts=None, cfg=None):
    return "peak" if is_peak(ts, cfg) else "off"


# ---------------------------------------------------------------- 计价（转发 modelcat）
def pricing_table(cfg, key):
    """渠道自己的 pricing 覆盖全局表；深合并，避免半行覆盖把另外两段清空。"""
    tab = {k: json.loads(json.dumps(v)) for k, v in PRICING.items()}
    one = get(cfg, key) or {}
    for m, row in (one.get("pricing") or {}).items():
        if not isinstance(row, dict):
            continue
        base = tab.get(m) or {}
        if modelcat._is_token_row(row):
            merged = dict(base)
            for seg in modelcat.TOKEN_KEYS:
                if seg in row and isinstance(row[seg], dict):
                    cur = dict(merged.get(seg) or {})
                    cur.update(row[seg])
                    merged[seg] = cur
                elif seg in row and row[seg] is not None:
                    merged[seg] = {"off": row[seg], "peak": row[seg]}
            tab[m] = merged
        else:
            tab[m] = row
    return tab


def model_rates(cfg, key, model=None, ts=None):
    """返回 (命中输入价, 未命中输入价, 输出价, 是否高峰)，积分 / 百万 token。

    兼容旧调用。per_call 模型没有三段价，返回渠道默认价（仅供展示）。
    """
    one = get(cfg, key) or {}
    m = (model or "").strip()
    if not m:
        allow = models_allowed(cfg, key)
        m = allow[0] if allow else "deepseek-flash"
    seg = seg_of(ts, cfg)
    r = modelcat.rates(cfg, key, m, seg)
    if r is None:
        tab = pricing_table(cfg, key)
        row = tab.get(m) or tab.get("_default") or PRICING["_default"]
        r = tuple(float((row.get(k) or {}).get(seg, 0.0))
                  for k in modelcat.TOKEN_KEYS)
    return r[0], r[1], r[2], seg == "peak"


def rates(cfg, key, ts=None, model=None):
    """兼容老调用：返回 (未命中输入价, 输出价, 是否高峰)。"""
    _, rmiss, rout, pk = model_rates(cfg, key, model, ts)
    return rmiss, rout, pk


def token_cost(cfg, key, in_tokens, out_tokens, ts=None, model=None, hit_tokens=None):
    """三段计费（浮点，不取整；取整与累积在 storage.spend_frac 里做）。"""
    u = {"prompt_tokens": max(0, int(in_tokens or 0)),
         "completion_tokens": max(0, int(out_tokens or 0)),
         "prompt_cache_hit_tokens": max(0, int(hit_tokens or 0))}
    cost = modelcat.cost_per_token(cfg, key, model, u, seg_of(ts, cfg))
    return float(cost or 0.0)


def price_line(cfg, key, ts=None, model=None):
    """面板用的一行价目。"""
    one = get(cfg, key) or {}
    m = model or (models_allowed(cfg, key) or ["deepseek-flash"])[0]
    seg = seg_of(ts, cfg)
    return "%s ｜ %s" % (one.get("name", key), modelcat.price_line(cfg, key, m, seg))


def model_price_lines(cfg, key, ts=None):
    """按模型逐行列出价目，面板用。"""
    seg = seg_of(ts, cfg)
    names = models_allowed(cfg, key)
    if not names:
        names = [k for k in pricing_table(cfg, key) if not k.startswith("_")]
    return [modelcat.price_line(cfg, key, m, seg) for m in names]


# ---------------------------------------------------------------- 模型名映射
# 同一族模型在不同渠道的名字不一样。官转只认 deepseek-flash / deepseek-v4-pro。
MODEL_ALIAS = {
    "wb": {
        "deepseek-flash": "deepseek-v4.1-flash",
        "deepseek-chat": "deepseek-v4.1-flash",
        "deepseek-v4-flash": "deepseek-v4.1-flash",
        "deepseek-v4.1-flash": "deepseek-v4.1-flash",
        "deepseek-reasoner": "deepseek-v4-pro",
        "deepseek-v4-pro": "deepseek-v4-pro",
        "deepseek-v4.1-pro": "deepseek-v4-pro",
    },
    "official": {
        "deepseek-flash": "deepseek-flash",
        "deepseek-v4-flash": "deepseek-flash",
        "deepseek-v4.1-flash": "deepseek-flash",
        "deepseek-chat": "deepseek-flash",
        "deepseek-v4-pro": "deepseek-v4-pro",
        "deepseek-v4.1-pro": "deepseek-v4-pro",
        "deepseek-reasoner": "deepseek-v4-pro",
    },
}


def models_allowed(cfg, key):
    """该渠道允许的模型（对外名）。

    目录/渠道 models 非空 -> 只认这些（rule / token 一视同仁）；
    空且 token 渠道 -> 一个都没有（明确配置为空）；
    空且 rule 渠道 -> 兼容旧 WB，回落 model_whitelist。
    """
    ms = modelcat.models_of_channel(cfg, key)
    if ms:
        return ms
    one = get(cfg, key) or {}
    if (one.get("billing") or "rule") == "token":
        return []
    return [str(x).strip() for x in ((cfg or {}).get("model_whitelist") or [])
            if str(x).strip()]


def aliases(cfg, key):
    return (cfg or {}).get("model_aliases") or MODEL_ALIAS.get(
        (key or "").strip().lower()) or {}


def alias_model(cfg, key, model):
    """把模型名搬到目标渠道的叫法（返回上游名）。搬不过去返回空串。

    目录优先：model_catalog 里 routes[channel==key].upstream
    旧表兜底：MODEL_ALIAS / config.model_aliases
    同族兜底：deepseek-* 落到该渠道第一个 deepseek 模型
    """
    k = (key or "").strip().lower()
    m = (model or "").strip()
    if not m:
        return ""
    allow = modelcat.models_of_channel(cfg, k)
    # 已经是对外名且在目录里
    if modelcat.channel_has(cfg, k, m):
        return modelcat.upstream_of(cfg, k, m)
    # 传进来的是上游名 -> 先归一化
    canon = modelcat.canonical_for_channel(cfg, k, m)
    if canon:
        return modelcat.upstream_of(cfg, k, canon)
    tab = aliases(cfg, k)
    hit = tab.get(m)
    if hit and (not allow or hit in allow):
        return hit
    if allow:
        for a in allow:
            if modelcat.upstream_of(cfg, k, a) == m:
                return m
        if m.startswith("deepseek-"):
            for a in allow:
                if a.startswith("deepseek-"):
                    return modelcat.upstream_of(cfg, k, a)
        return ""
    # 没有目录也没有允许清单：旧版 WB 行为，认别名表，否则原样
    if not allow:
        return m
    return ""


def resolve_model(cfg, key, model):
    """对外名（任意写法）-> 该渠道上游名。空渠道清单时原样返回。"""
    up = alias_model(cfg, key, model)
    return up or (model or "").strip()


def panel_text(cfg, cur_key, ts=None):
    """渠道面板正文：一行一项，不折行。"""
    seg = seg_of(ts, cfg)
    rows = ["渠道与计费", ""]
    for k, one in channels(cfg).items():
        mark = "当前" if k == cur_key else ("可选" if ready(cfg, k) else "未开通")
        rows.append("%s：%s" % (one.get("name", k), mark))
        names = models_allowed(cfg, k)
        if not names:
            rows.append("（未配置模型）")
        for m in names[:8]:
            rows.append("  " + modelcat.price_line(cfg, k, m, seg))
        if len(names) > 8:
            rows.append("  …还有 %d 个" % (len(names) - 8))
        rows.append("当前时段：%s" % peak_note(ts, cfg))
        rows.append("")
    return "\n".join(rows).rstrip()


def price_summary(cfg, key, model, ts=None):
    """单模型的一句话价目（管理端/用户端共用）。"""
    return modelcat.price_line(cfg, key, model, seg_of(ts, cfg))