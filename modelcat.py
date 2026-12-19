# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""模型目录与计价（全系统唯一真源）。

为什么要这个模块：
  旧版「模型」只是 channels.<key>.models 里的一串字符串，rule 渠道会被
  model_whitelist 整个顶掉；价格散在 channels.PRICING（硬编码）、
  channels.<key>.pricing、config.model_pricing 三处，聊天端和 API 端还各算一套。
  结果是「管理端加得进去、聊天端用不上」「设了价、扣的不是这个价」。

数据（config.json）：
  model_catalog  {对外名: {label, enabled, sort, routes:[{channel, upstream, weight}]}}
  model_pricing  {对外名: 5 | {mode: per_call, per_call: 5}
                           | {mode: per_token, token: {hit_in/miss_in/out: {off,peak}}}}

兼容：
  - model_pricing 的旧 int 值 = per_call
  - channels.<key>.pricing 的旧行 = per_token，优先级低于模型级
  - channels.<key>.models 由 catalog 派生（derive()），旧代码照样能读

计价优先级（高 -> 低）：
  1) model_pricing[model]
  2) channels[key].pricing[model]
  3) channels[key].pricing["_default"]
  4) DEFAULT_PRICING[model]
  5) DEFAULT_PRICING["_default"]（会返回 fallback=True，调用方应告警）
"""
import copy
import math

MODE_CALL = "per_call"
MODE_TOKEN = "per_token"
MODE_INHERIT = "inherit"

# 与旧 channels.PRICING 完全一致（积分/百万 token，off=平峰，peak=高峰）
DEFAULT_PRICING = {
    "deepseek-flash": {
        "hit_in":  {"off": 0.4,  "peak": 0.6},
        "miss_in": {"off": 20.0, "peak": 29.0},
        "out":     {"off": 55.0, "peak": 110.0},
    },
    "deepseek-v4-pro": {
        "hit_in":  {"off": 1.5,  "peak": 3.0},
        "miss_in": {"off": 55.0, "peak": 99.0},
        "out":     {"off": 150.0, "peak": 300.0},
    },
    "_default": {
        "hit_in":  {"off": 0.4,  "peak": 0.6},
        "miss_in": {"off": 20.0, "peak": 29.0},
        "out":     {"off": 55.0, "peak": 110.0},
    },
}

TOKEN_KEYS = ("hit_in", "miss_in", "out")


# ---------------------------------------------------------------- 目录
def catalog(cfg):
    cat = (cfg or {}).get("model_catalog") or {}
    return cat if isinstance(cat, dict) else {}


def entry(cfg, model):
    e = catalog(cfg).get(model)
    return e if isinstance(e, dict) else None


def is_enabled(cfg, model):
    e = entry(cfg, model)
    if e is None:
        return True          # 不在目录里 = 旧模型，按可用处理
    return bool(e.get("enabled", True))


def routes(cfg, model):
    e = entry(cfg, model) or {}
    out = []
    for r in (e.get("routes") or []):
        if not isinstance(r, dict):
            continue
        k = str(r.get("channel") or "").strip().lower()
        if not k:
            continue
        out.append({"channel": k,
                    "upstream": str(r.get("upstream") or model).strip() or model,
                    "weight": int(r.get("weight") or 10)})
    return out


def channel_has(cfg, key, model):
    k = (key or "").strip().lower()
    return any(r["channel"] == k for r in routes(cfg, model))


def models_of_channel(cfg, key):
    """该渠道的模型（对外名）。目录优先；目录里没有该渠道时回落 channels.models。"""
    k = (key or "").strip().lower()
    cat = catalog(cfg)
    out = []
    for name, e in cat.items():
        if not isinstance(e, dict) or not e.get("enabled", True):
            continue
        if channel_has(cfg, k, name):
            out.append(name)
    if out:
        wl = [str(x).strip() for x in ((cfg or {}).get("model_whitelist") or [])
              if str(x).strip()]
        order = {m: i for i, m in enumerate(wl)}
        out.sort(key=lambda m: (order.get(m, 9999),
                                int((entry(cfg, m) or {}).get("sort") or 999),
                                m))
        return out
    one = ((cfg or {}).get("channels") or {}).get(k) or {}
    return [str(x).strip() for x in (one.get("models") or []) if str(x).strip()]


def all_models_of_channel(cfg, key):
    """该渠道的全部模型（含停用），管理端列表用。"""
    k = (key or "").strip().lower()
    out = [name for name, e in catalog(cfg).items()
           if isinstance(e, dict) and channel_has(cfg, k, name)]
    wl = [str(x).strip() for x in ((cfg or {}).get("model_whitelist") or [])
          if str(x).strip()]
    order = {m: i for i, m in enumerate(wl)}
    # 启用的排前面：管理端第一页先看到能用的，停用的沉底但仍可点进去恢复
    out.sort(key=lambda m: (0 if (entry(cfg, m) or {}).get("enabled", True) else 1,
                            order.get(m, 9999),
                            int((entry(cfg, m) or {}).get("sort") or 999), m))
    return out


def upstream_of(cfg, key, model):
    """对外名 -> 该渠道的上游名。找不到就用模型名本身。"""
    k = (key or "").strip().lower()
    for r in routes(cfg, model):
        if r["channel"] == k:
            return r["upstream"]
    return model


def canonical(cfg, model):
    """把上游名/别名归一化回目录里的对外名；找不到原样返回。"""
    m = (model or "").strip()
    if not m:
        return m
    if entry(cfg, m) is not None:
        return m
    for name in catalog(cfg):
        for r in routes(cfg, name):
            if r["upstream"] == m:
                return name
    return m


def canonical_for_channel(cfg, key, model):
    """把任意名字压进该渠道的对外名；压不进去返回空串。"""
    k = (key or "").strip().lower()
    m = (model or "").strip()
    if not m:
        return ""
    if channel_has(cfg, k, m):
        return m
    c = canonical(cfg, m)
    if channel_has(cfg, k, c):
        return c
    for name in models_of_channel(cfg, k):
        if upstream_of(cfg, k, name) == m:
            return name
    return ""


def derive(cfg):
    """按目录重建 channels.<key>.models（旧字段兼容）。

    只重建「目录里出现过模型」的渠道；目录没覆盖的渠道保持原样，
    避免把手工写的旧清单一把抹掉。
    """
    cat = catalog(cfg)
    chs = (cfg or {}).get("channels")
    if not isinstance(chs, dict):
        return
    per, seen = {}, set()
    for name, e in cat.items():
        if not isinstance(e, dict):
            continue
        for r in (e.get("routes") or []):
            if not isinstance(r, dict):
                continue
            k = str(r.get("channel") or "").strip().lower()
            if not k:
                continue
            seen.add(k)
            if e.get("enabled", True):
                per.setdefault(k, []).append(name)
    for k in seen:
        node = chs.setdefault(k, {})
        if not isinstance(node, dict):
            continue
        # 某渠道的模型全部停用时要写成空列表，不能留着旧清单骗人
        node["models"] = list(dict.fromkeys(per.get(k) or []))


def enabled_models(cfg):
    """目录里启用的模型（对外名）；没有目录时回落白名单。"""
    cat = catalog(cfg)
    if not cat:
        return [str(x).strip() for x in ((cfg or {}).get("model_whitelist") or [])
                if str(x).strip()]
    out = [m for m, e in cat.items()
           if isinstance(e, dict) and e.get("enabled", True)]
    return out or [str(x).strip() for x in ((cfg or {}).get("model_whitelist") or [])
                   if str(x).strip()]


def display(cfg, model):
    e = entry(cfg, model) or {}
    return str(e.get("label") or model)


# ---------------------------------------------------------------- 定价
def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _is_token_row(d):
    return any(k in d for k in TOKEN_KEYS)


def _norm_token_row(row):
    out = {}
    for k in TOKEN_KEYS:
        seg = row.get(k)
        if isinstance(seg, dict):
            out[k] = {"off": _num(seg.get("off"), _num(seg.get("peak"), 0.0)),
                      "peak": _num(seg.get("peak"), _num(seg.get("off"), 0.0))}
        elif seg is not None:
            v = _num(seg, 0.0)
            out[k] = {"off": v, "peak": v}
    return out


def normalize(v, default_mode=None):
    """把配置里的任意写法归一化。返回 {mode, per_call, per_tool, token, min_charge}"""
    if v is None:
        return {"mode": default_mode or MODE_INHERIT}
    if isinstance(v, (int, float)):
        # 旧版 model_pricing 的 int 是「按轮最低扣分」，不是「每次固定几分」。
        # 标记出来：rule 渠道按 max(规则价, N) 兼容，token 渠道忽略它。
        return {"mode": MODE_CALL, "per_call": _num(v, 0.0), "per_tool": 0.0,
                "legacy_int": True}
    if not isinstance(v, dict):
        return {"mode": default_mode or MODE_INHERIT}
    mode = str(v.get("mode") or "").strip().lower()
    if mode not in (MODE_CALL, MODE_TOKEN, MODE_INHERIT):
        if v.get("token") or _is_token_row(v):
            mode = MODE_TOKEN
        elif v.get("per_call") is not None:
            mode = MODE_CALL
        else:
            mode = default_mode or MODE_INHERIT
    out = {"mode": mode,
           "per_call": _num(v.get("per_call"), 0.0),
           "per_tool": _num(v.get("per_tool"), 0.0),
           "min_charge": _num(v.get("min_charge"), 0.0)}
    tok = v.get("token")
    if isinstance(tok, dict):
        out["token"] = _norm_token_row(tok)
    elif _is_token_row(v):
        out["token"] = _norm_token_row(v)
    return out


def _merge_token(base, over):
    out = copy.deepcopy(base or {})
    for k in TOKEN_KEYS:
        if k in (over or {}):
            out.setdefault(k, {}).update((over or {})[k] or {})
    return out


def pricing_of(cfg, key, model):
    """按优先级取模型定价。返回 normalize() 结构，附 source/fallback。"""
    k = (key or "").strip().lower()
    m = canonical(cfg, model)
    chs = (cfg or {}).get("channels") or {}
    node = chs.get(k) or {}
    tab = (cfg or {}).get("model_pricing") or {}
    chp = node.get("pricing") if isinstance(node.get("pricing"), dict) else {}

    model_row = tab.get(m) if isinstance(tab, dict) else None
    ch_row = chp.get(m) if isinstance(chp, dict) else None
    ch_def = chp.get("_default") if isinstance(chp, dict) else None

    legacy_int = (isinstance(model_row, (int, float))
                  and not isinstance(model_row, bool))
    if legacy_int and (node.get("billing") or "rule") == "token":
        model_row = None          # 旧 int 只对 rule 渠道有意义，别把 token 单压成按次
    # 渠道级最具体：同名模型挂在 wb 和 baidu 时，两边的价必须各算各的。
    if ch_row is not None:
        p = normalize(ch_row, MODE_TOKEN if node.get("billing") == "token" else MODE_INHERIT)
        p["source"] = "channel"
        return p
    if model_row is not None:
        p = normalize(model_row, MODE_CALL)
        p["source"] = "model"
        # 模型级只写了一段、渠道/内置还有更细的：深合并补齐
        base = normalize(ch_def if ch_def is not None else (
            DEFAULT_PRICING.get(m) or DEFAULT_PRICING["_default"]))
        if p["mode"] == MODE_TOKEN:
            p["token"] = _merge_token(base.get("token") or {}, p.get("token") or {})
        return p
    if ch_def is not None:
        p = normalize(ch_def, MODE_TOKEN if node.get("billing") == "token" else MODE_CALL)
        p["source"] = "channel_default"
        return p
    builtin = DEFAULT_PRICING.get(m) or DEFAULT_PRICING["_default"]
    if (node.get("billing") or "rule") == "token":
        p = {"mode": MODE_TOKEN, "token": _norm_token_row(builtin)}
    else:
        # rule 渠道没有专属价 -> 继续走按轮规则；内置三段价只用于面板展示
        p = {"mode": MODE_INHERIT, "token": _norm_token_row(builtin)}
    p["source"] = "builtin" if m in DEFAULT_PRICING else "builtin_default"
    p["fallback"] = m not in DEFAULT_PRICING
    return p


def mode_of(cfg, key, model):
    return pricing_of(cfg, key, model).get("mode") or MODE_INHERIT


def rates(cfg, key, model, seg="off"):
    """token 三段价（积分/百万）。per_call 模式返回 None。"""
    p = pricing_of(cfg, key, model)
    if p.get("mode") != MODE_TOKEN:
        return None
    row = p.get("token") or {}
    seg = "peak" if seg == "peak" else "off"
    return tuple(_num((row.get(k) or {}).get(seg), 0.0) for k in TOKEN_KEYS)


def model_rate_rows(cfg, key, model):
    """(平峰三段, 高峰三段)，面板用。"""
    p = pricing_of(cfg, key, model)
    row = p.get("token") or {}

    def one(seg):
        return tuple(_num((row.get(k) or {}).get(seg), 0.0) for k in TOKEN_KEYS)
    return one("off"), one("peak")


# ---------------------------------------------------------------- 用量
def usage_parts(usage):
    """归一化上游 usage。返回 (in, out, hit, miss)。"""
    u = usage or {}
    if not isinstance(u, dict):
        u = {}
    in_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
    out_tok = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
    details = u.get("prompt_tokens_details") or {}
    hit = int(u.get("prompt_cache_hit_tokens")
              or u.get("cache_hit_tokens")
              or u.get("cache_read_input_tokens")
              or (details.get("cached_tokens") if isinstance(details, dict) else 0)
              or 0)
    miss = int(u.get("prompt_cache_miss_tokens") or 0)
    if hit < 0:
        hit = 0
    if in_tok <= 0 and (hit or miss):
        in_tok = hit + miss
    if hit > in_tok:
        hit = in_tok
    if not miss:
        miss = max(0, in_tok - hit)
    return max(0, in_tok), max(0, out_tok), hit, miss


def estimate_usage(messages, out_chars=0):
    """usage 缺失时的估算。中文按 1.6 字符/token，输出至少 1 token。"""
    chars = 0
    for m in messages or []:
        c = m.get("content") if isinstance(m, dict) else ""
        if isinstance(c, list):
            c = "".join((p.get("text") or "") for p in c if isinstance(p, dict))
        chars += len(c or "")
    return {"prompt_tokens": max(1, int(chars / 1.6)),
            "completion_tokens": max(1, int((out_chars or 0) / 1.6)),
            "estimated": True}


def cost_per_call(cfg, key, model, tools=0):
    p = pricing_of(cfg, key, model)
    if p.get("mode") != MODE_CALL:
        return None
    return _num(p.get("per_call"), 0.0) + _num(p.get("per_tool"), 0.0) * max(0, int(tools or 0))


def cost_per_token(cfg, key, model, usage, seg="off"):
    r = rates(cfg, key, model, seg)
    if r is None:
        return None
    rh, rm, ro = r
    in_tok, out_tok, hit, miss = usage_parts(usage)
    return (hit * rh + miss * rm + out_tok * ro) / 1000000.0


def bill(cfg, key, model, usage=None, tools=0, seg="off",
         messages=None, out_chars=0, missing_policy=None):
    """统一计价。返回 dict：cost/mode/price/明细/estimated/fallback。"""
    m = canonical(cfg, model)
    p = pricing_of(cfg, key, m)
    mode = p.get("mode") or MODE_INHERIT
    out = {"model": m, "mode": mode, "price": p,
           "source": p.get("source"), "fallback": bool(p.get("fallback")),
           "estimated": False}
    in_tok, out_tok, hit, miss = usage_parts(usage)
    if mode == MODE_TOKEN:
        est = False
        u = usage
        if in_tok <= 0 and out_tok <= 0:
            policy = (missing_policy
                      or ((cfg or {}).get("billing") or {}).get("usage_missing")
                      or "estimate")
            policy = str(policy).strip().lower()
            if policy == "zero":
                cost = 0.0
            else:
                u = estimate_usage(messages, out_chars)
                in_tok, out_tok, hit, miss = usage_parts(u)
                est = True
                cost = cost_per_token(cfg, key, m, u, seg) or 0.0
                if cost <= 0 and policy != "zero":
                    cost = max(_num(p.get("min_charge"), 1.0), 1.0)
        else:
            cost = cost_per_token(cfg, key, m, usage, seg) or 0.0
        out.update({"cost": float(cost), "in": in_tok, "out": out_tok,
                    "hit": hit, "miss": miss, "estimated": est})
    elif mode == MODE_CALL:
        cost = cost_per_call(cfg, key, m, tools) or 0.0
        out.update({"cost": float(cost), "in": in_tok, "out": out_tok,
                    "hit": hit, "miss": miss})
    else:
        out.update({"cost": None, "in": in_tok, "out": out_tok,
                    "hit": hit, "miss": miss})
    return out


def fmt_rates(r, unit="积分/百万"):
    if not r:
        return "—"
    return "命中 %g ／ 未命中 %g ／ 输出 %g %s" % (r[0], r[1], r[2], unit)


def price_line(cfg, key, model, seg="off"):
    """管理端/用户端一行价目。"""
    p = pricing_of(cfg, key, model)
    if p.get("mode") == MODE_CALL:
        if p.get("legacy_int"):
            return "%s：按轮计费，每轮最低 %g 分" % (model, _num(p.get("per_call"), 0.0))
        return "%s：每次 %g 分%s" % (model, _num(p.get("per_call"), 0.0),
                                     ("＋工具每次 %g 分" % _num(p.get("per_tool"), 0.0))
                                     if p.get("per_tool") else "")
    if p.get("mode") == MODE_TOKEN:
        off, peak = model_rate_rows(cfg, key, model)
        pick = peak if seg == "peak" else off
        return "%s：%s（%s）" % (model, fmt_rates(pick),
                                "高峰" if seg == "peak" else "平峰")
    return "%s：按渠道规则计费" % model


# ---------------------------------------------------------------- 迁移
# 旧版渠道别名（与 channels.MODEL_ALIAS 一致；迁移专用，运行期以目录为准）
_OLD_ALIAS = {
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


def _upstream_old(cfg, key, model):
    k = (key or "").strip().lower()
    tab = _OLD_ALIAS.get(k) or {}
    return tab.get(model, model)


def migrate(cfg, dry_run=False):
    """旧 config -> 目录 + 模型级价格。幂等；返回 {changed, diff, skipped}。"""
    if int((cfg or {}).get("config_schema") or 1) >= 2 and catalog(cfg):
        return {"skipped": True, "changed": [], "diff": []}

    old_cat = dict(catalog(cfg))
    old_price = dict((cfg or {}).get("model_pricing") or {})
    chs = (cfg or {}).get("channels") or {}
    dft = str((cfg or {}).get("default_channel") or "wb").strip().lower()

    cat = dict(old_cat)
    price = dict(old_price)
    owner = {}

    # 1) 各渠道已登记模型
    for k, node in chs.items():
        if not isinstance(node, dict) or node.get("deleted"):
            continue
        for m in (node.get("models") or []):
            m = str(m).strip()
            if not m or m in owner:
                continue
            owner[m] = k
            cat.setdefault(m, {"label": m, "enabled": True,
                               "routes": [{"channel": k,
                                           "upstream": _upstream_old(cfg, k, m),
                                           "weight": 10}]})
        ptab = node.get("pricing") if isinstance(node.get("pricing"), dict) else {}
        for m, row in ptab.items():
            if m == "_default" or not isinstance(row, dict):
                continue
            price.setdefault(m, {"mode": MODE_TOKEN, "token": _norm_token_row(row)})

    # 2) 白名单里没归属的 -> 默认渠道
    for m in (cfg or {}).get("model_whitelist") or []:
        m = str(m).strip()
        if not m or m in owner:
            continue
        owner[m] = dft
        cat.setdefault(m, {"label": m, "enabled": True,
                           "routes": [{"channel": dft,
                                       "upstream": _upstream_old(cfg, dft, m),
                                       "weight": 10}]})

    # 3) 目录里有、但渠道已删的：禁用（不静默丢）
    for m, e in list(cat.items()):
        if not isinstance(e, dict):
            continue
        keep = []
        for r in (e.get("routes") or []):
            k = str((r or {}).get("channel") or "").strip().lower()
            node = chs.get(k)
            if node is not None and (node or {}).get("deleted"):
                continue
            keep.append(r)
        if not keep:
            e["enabled"] = False
            e["routes"] = []

    diff = []
    for m, e in cat.items():
        if m not in old_cat:
            diff.append("+ %s -> %s" % (m, ",".join(
                r.get("channel", "") for r in (e.get("routes") or []))))
    for m in old_cat:
        if m not in cat:
            diff.append("- %s" % m)

    result = {"skipped": False, "diff": diff,
              "models_before": sorted(old_cat.keys()),
              "models_after": sorted(cat.keys())}
    if dry_run:
        result["changed"] = ["model_catalog", "model_pricing", "channels.*.models"]
        return result

    cfg["model_catalog"] = cat
    cfg["model_pricing"] = price
    cfg["config_schema"] = 2
    derive(cfg)
    result["changed"] = ["model_catalog", "model_pricing", "channels.*.models",
                         "config_schema"]
    return result


def selfcheck(cfg):
    """启动自检：目录引用了不存在的渠道 / 价格缺失。返回告警列表。"""
    out = []
    chs = (cfg or {}).get("channels") or {}
    for m, e in catalog(cfg).items():
        if not isinstance(e, dict) or not e.get("enabled", True):
            continue
        rs = e.get("routes") or []
        if not rs:
            out.append("模型 %s 没有任何渠道路由" % m)
        for r in rs:
            k = str((r or {}).get("channel") or "").strip().lower()
            node = chs.get(k)
            if k not in chs or (node or {}).get("deleted"):
                out.append("模型 %s 指向不存在的渠道 %s" % (m, k))
        p = pricing_of(cfg, (rs[0] or {}).get("channel") if rs else "", m)
        if p.get("fallback"):
            out.append("模型 %s 没有专属价，回落内置默认价" % m)
    return out


def ceil_credits(cost, mult=1.0):
    """最终积分：四舍五入，至少 1 分。token 单不走这里（走 spend_frac）。"""
    c = _num(cost, 0.0) * _num(mult, 1.0)
    if c <= 0:
        return 0
    return max(1, int(round(c)))


def safe_float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def floor_frac(v):
    return int(math.floor(_num(v, 0.0)))