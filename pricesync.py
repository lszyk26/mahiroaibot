# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""从外部价格源批量同步模型价格。

支持的源形状（自动识别）：
  1) OpenAI 兼容 /models + pricing
     {"data":[{"id":"glm-5.2","pricing":{"prompt":"0.00000006",
              "completion":"0.00000018","input_cache_read":"0.000000012"}}]}
  2) 简化价格表
     {"models":[{"id":"glm-5.2","input":0.06,"output":0.18,"cache":0.006}]}
     {"glm-5.2":{"input":0.06,"output":0.18}}
     [{"model":"glm-5.2","prompt":0.06,"completion":0.18}]

单位：
  usd_token     美元 / token（OpenRouter 默认）
  usd_mtoken    美元 / 百万 token
  cny_mtoken    元 / 百万 token
  credits_mtoken 积分 / 百万 token

换算：
  积分/百万 = 源值 × 单位系数 × usd_cny × (1 / price_per_credit) × 倍率
  缓存命中价：源里有 cache 就用；没有就按未命中价 × cache_ratio（默认 0.1）
  高峰价 = 平峰价 × peak_mult（默认 1.0）
"""
import json
import re

import aiohttp

DEFAULT_URL = "https://openrouter.ai/api/v1/models"

UNIT_CN = {
    "usd_token": "美元/token",
    "usd_mtoken": "美元/百万",
    "cny_mtoken": "元/百万",
    "credits_mtoken": "积分/百万",
}
UNITS = tuple(UNIT_CN)

UA = "wbbot-price-sync/1.0"


def _f(v):
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().replace("$", "").replace("￥", "").replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def _get(d, *keys):
    if not isinstance(d, dict):
        return None
    for k in keys:
        if d.get(k) is not None:
            return d.get(k)
    return None


def _one(it):
    """从一条记录里抠出 prompt/completion/cache（可能是 None）。"""
    pr = it.get("pricing") if isinstance(it.get("pricing"), dict) else {}
    prompt = _f(_first(_get(pr, "prompt", "input", "input_price", "prompt_price"),
                       _get(it, "input", "prompt", "input_price", "prompt_price")))
    comp = _f(_first(_get(pr, "completion", "output", "output_price", "completion_price"),
                     _get(it, "output", "completion", "output_price", "completion_price")))
    cache = _f(_first(_get(pr, "input_cache_read", "cache_read", "cached_input", "cache"),
                      _get(it, "cache", "cache_read", "input_cache_read")))
    return prompt, comp, cache


def parse(data):
    """返回 [{"id","prompt","completion","cache"}]，价格仍是源单位。"""
    items = []
    raw = data
    if isinstance(data, dict):
        raw = _first(data.get("data"), data.get("models"), data.get("items"),
                     data.get("list"))
        if raw is None:
            # {"模型名": {"input":..,"output":..}}
            looks = any(isinstance(v, (dict, int, float)) for v in data.values())
            if looks and not any(k in data for k in ("object", "error")):
                raw = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "prompt": v}
                       for k, v in data.items()]
    if isinstance(raw, dict):
        raw = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "prompt": v}
               for k, v in raw.items()]
    if not isinstance(raw, list):
        return []
    for it in raw:
        if not isinstance(it, dict):
            continue
        mid = _first(_get(it, "id", "model", "name"), None)
        if not mid:
            continue
        prompt, comp, cache = _one(it)
        if prompt is None and comp is None:
            continue
        items.append({"id": str(mid), "prompt": prompt,
                      "completion": comp, "cache": cache})
    return items


def detect_unit(items):
    """中位数小于 1e-4 视为 美元/token。

    不能用 max：OpenRouter 里个别贵模型 completion 会到 1e-4 以上，
    取最大值会把整张表误判成「美元/百万」，价格瞬间小 100 万倍。
    """
    vals = sorted(x for it in items for x in (it.get("prompt"), it.get("completion"))
                  if x is not None and x > 0)
    if vals:
        n = len(vals)
        med = (vals[(n - 1) // 2] + vals[n // 2]) / 2.0
        if med < 1e-4:
            return "usd_token"
    # 非「美元/token」的默认按人民币/百万：对人民币价格表最直观
    return "cny_mtoken"


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def _strip_ver(s):
    return re.sub(r"-(?:\d{4}|\d{2,4}|v\d+)$", "", str(s or "").lower())


def candidates(model):
    m = str(model or "").strip()
    low = m.lower()
    out = [m, low, low.split("/")[-1], low.replace(".", "-"), low.replace(".", "")]
    out += [_strip_ver(low), _strip_ver(low).replace(".", "-")]
    return list(dict.fromkeys(x for x in out if x))


def build_index(items):
    idx = {}
    for it in items:
        raw = it["id"]
        short = raw.split("/")[-1]
        keys = [raw, short, _norm(raw), _norm(short)]
        # 源侧也剥版本后缀：这样才能用「deepseek-v4-pro」匹配到
        # 源里的「deepseek/deepseek-v4-pro-0813」
        for base in (short, raw):
            sv = _strip_ver(base)
            keys += [sv, _norm(sv)]
        for key in keys:
            idx.setdefault(key, it)
    return idx


def match(idx, model):
    for c in candidates(model):
        it = idx.get(c) or idx.get(_norm(c))
        if it:
            return it
    return None


def defaults(cfg):
    ps = (cfg or {}).get("pricing_sync") or {}
    credits = (cfg or {}).get("credits") or {}
    cpc = _f(credits.get("price_per_credit")) or 0.1
    usd_cny = _f(ps.get("usd_cny")) or _f((cfg.get("okpay") or {}).get("cny_per_usdt")) or 7.2
    return {
        "usd_cny": usd_cny,
        "credits_per_cny": 1.0 / cpc if cpc > 0 else 10.0,
        "cache_ratio": _f(ps.get("cache_ratio")) if ps.get("cache_ratio") is not None else 0.1,
        "peak_mult": _f(ps.get("peak_mult")) if ps.get("peak_mult") is not None else 1.0,
        "markup": _f(ps.get("markup")) if ps.get("markup") is not None else 1.0,
    }


def to_credits(v, unit, usd_cny=7.2, credits_per_cny=10.0):
    if v is None:
        return None
    if unit == "usd_token":
        return v * 1000000.0 * usd_cny * credits_per_cny
    if unit == "usd_mtoken":
        return v * usd_cny * credits_per_cny
    if unit == "cny_mtoken":
        return v * credits_per_cny
    return v


def to_cny(v, unit, usd_cny=7.2, credits_per_cny=10.0):
    """任何单位先折成 元/百万，面板统一按人民币显示。"""
    if v is None:
        return None
    if unit == "usd_token":
        return v * 1000000.0 * usd_cny
    if unit == "usd_mtoken":
        return v * usd_cny
    if unit == "cny_mtoken":
        return v
    return v / credits_per_cny if credits_per_cny else v


def build_row(it, unit, markup, usd_cny=7.2, credits_per_cny=10.0,
              cache_ratio=0.1, peak_mult=1.0):
    miss = to_credits(it.get("prompt"), unit, usd_cny, credits_per_cny)
    out = to_credits(it.get("completion"), unit, usd_cny, credits_per_cny)
    miss = (miss or 0.0) * markup
    out = (out or 0.0) * markup
    if it.get("cache") is not None:
        hit = (to_credits(it.get("cache"), unit, usd_cny, credits_per_cny) or 0.0) * markup
    else:
        hit = miss * cache_ratio
    peak = peak_mult if peak_mult > 0 else 1.0
    return {
        "mode": "per_token",
        "token": {
            "hit_in": {"off": round(hit, 6), "peak": round(hit * peak, 6)},
            "miss_in": {"off": round(miss, 6), "peak": round(miss * peak, 6)},
            "out": {"off": round(out, 6), "peak": round(out * peak, 6)},
        },
    }


def plan(cfg, channel, items, unit, markup, models=None):
    """给渠道里的每个模型配价。返回 matched/unmatched/prices。"""
    import modelcat
    d = defaults(cfg)
    idx = build_index(items)
    models = list(models if models is not None else modelcat.models_of_channel(cfg, channel))
    matched, unmatched, prices = [], [], {}
    for m in models:
        it = match(idx, m)
        if not it:
            unmatched.append(m)
            continue
        row = build_row(it, unit, markup, d["usd_cny"], d["credits_per_cny"],
                        d["cache_ratio"], d["peak_mult"])
        prices[m] = row
        matched.append((m, it, row))
    return {"channel": channel, "unit": unit, "markup": markup,
            "matched": matched, "unmatched": unmatched, "prices": prices,
            "usd_cny": d["usd_cny"], "credits_per_cny": d["credits_per_cny"],
            "items_n": len(items)}


def apply(cfg, channel, prices):
    node = (cfg.setdefault("channels", {}) or {}).setdefault(channel, {})
    if not isinstance(node.get("pricing"), dict):
        node["pricing"] = {}
    node["pricing"].update(prices)
    import modelcat
    modelcat.derive(cfg)
    return len(prices)


def fmt_src(it, unit, usd_cny=7.2, credits_per_cny=10.0):
    p = to_cny(it.get("prompt"), unit, usd_cny, credits_per_cny) or 0
    c = to_cny(it.get("completion"), unit, usd_cny, credits_per_cny) or 0
    return "输入 ¥%.4g/1M ｜ 输出 ¥%.4g/1M" % (p, c)


def fmt_buy(row):
    t = (row.get("token") or {})
    def g(k):
        return float((t.get(k) or {}).get("off") or 0)
    return "命中 %.4g ／ 未命中 %.4g ／ 输出 %.4g 积分/1M" % (
        g("hit_in"), g("miss_in"), g("out"))


def valid_url(u):
    u = str(u or "").strip()
    return bool(re.match(r"^https?://[^\s]+$", u))


async def fetch(url, timeout=25, session=None):
    """拉价格表。返回 (items, err)。"""
    if not valid_url(url):
        return [], "地址要以 http(s):// 开头"
    own = session is None
    s = session or aiohttp.ClientSession()
    try:
        async with s.get(url, headers={"User-Agent": UA, "Accept": "application/json"},
                         timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            text = await r.text()
            code = r.status
    except Exception as e:
        if own:
            await s.close()
        return [], "连不上：%s" % str(e)[:160]
    finally:
        pass
    if own:
        await s.close()
    if code != 200:
        return [], "HTTP %d：%s" % (code, text[:160].replace("\n", " "))
    try:
        data = json.loads(text)
    except Exception:
        return [], "返回不是 JSON（前 120 字：%s）" % text[:120].replace("\n", " ")
    items = parse(data)
    if not items:
        return [], "解析不出价格：需要有 id/model + prompt/input + completion/output"
    return items, ""