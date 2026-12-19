# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""OkayPay（USDT / TRX）对接 —— 实测版，商户 12345 验证通过。

签名体系（拿真商户逐条打过，全部命中）：

  请求签名 = HMAC-SHA256(key=商户密钥, msg=参数按 key 升序拼 k=v&k=v)，hex 大写
             参与签名的参数含 id / timestamp / nonce / 全部业务字段；
             nonce 是 16 位随机 hex，timestamp 是秒级时间戳。
             实测 base: id=12345&nonce=0123456789abcdef&timestamp=1700000000
             -> /shop/balance 返回 status=success

  响应签名 = 同一把密钥，把响应体做「点号展开」后按 key 升序拼接再 HMAC：
             实测 base: code=200&data.cny=0.00&data.trx=0.00&data.usdt=0.00&id=12345&status=success
             -> SIGN_HEX_EXAMPLE（命中响应 sign）

  官方文档里那套 MD5（业务参数排序 + 末尾 &token=密钥，方括号展开）是旧版接口，
  验签候选里一并保留：回调可能按旧版或新版任一套发过来，命中即放行。

  payLink 返回的是 Telegram 深链：https://t.me/OkayPayBot?start=shop_deposit--<order_id>
  用户在 TG 里点开 OkayPayBot 付款，付完回调打 /oknotify。

  响应体形如 {"status":"success","code":200,"data":{...},"id":12345,"sign":"..."}
  失败形如 {"status":"warning","msg":"身份认证失败"} / {"status":"warning","msg":"订单不存在!"}
"""
import hashlib
import hmac
import json
import logging
import random
import time
import urllib.parse

import timebase as tb

import aiohttp

log = logging.getLogger("wbbot")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

OK_COINS = ("USDT", "TRX")
DEFAULT_RATES = {"USDT": 6.68, "TRX": 2.08}


# ---------------- 签名 ----------------
def _drop(params: dict) -> dict:
    out = {}
    for k, v in (params or {}).items():
        if k in ("sign", "sign_type"):
            continue
        if v is None or v == "":
            continue
        out[str(k)] = str(v)
    return out


def _sorted_base(params: dict) -> str:
    p = _drop(params)
    return "&".join("%s=%s" % (k, p[k]) for k in sorted(p.keys()))


def hmac_sign(base: str, token: str) -> str:
    return hmac.new(str(token).encode("utf-8"), base.encode("utf-8"),
                    hashlib.sha256).hexdigest().upper()


def md5_sign(base: str) -> str:
    return hashlib.md5(base.encode("utf-8")).hexdigest().upper()


def _flatten(d, prefix="", style="dot"):
    out = {}
    for k, v in (d or {}).items():
        if style == "dot":
            key = str(k) if prefix == "" else "%s.%s" % (prefix, k)
        else:
            key = str(k) if prefix == "" else "%s[%s]" % (prefix, k)
        if isinstance(v, dict):
            out.update(_flatten(v, key, style))
        elif isinstance(v, list):
            for i, it in enumerate(v):
                if isinstance(it, dict):
                    out.update(_flatten(it, "%s[%d]" % (key, i), style))
                elif it is not None and it != "":
                    out["%s[%d]" % (key, i)] = str(it)
        elif v is None or v == "":
            continue
        else:
            out[key] = str(v)
    return out


def sign_req(cfg, params: dict) -> dict:
    """业务请求：补 id / timestamp / nonce，算 HMAC-SHA256 大写签名。"""
    p = dict(params)
    p["id"] = str(cfg["okpay"]["shop_id"])
    p["timestamp"] = int(time.time())
    p["nonce"] = "%016x" % random.getrandbits(64)
    p["sign"] = hmac_sign(_sorted_base(p), cfg["okpay"]["token"])
    return p


def sign_resp(data: dict, token: str) -> str:
    core = {k: v for k, v in (data or {}).items() if k != "sign"}
    return hmac_sign(_sorted_base(_flatten(core, style="dot")), token)


def verify_resp(data: dict, token: str) -> bool:
    want = str((data or {}).get("sign") or "").strip().upper()
    if not want:
        return False
    try:
        return sign_resp(data, token) == want
    except Exception:
        return False


CB_FIXED = ("code", "data[order_id]", "data[unique_id]", "data[pay_user_id]",
            "data[amount]", "data[coin]", "data[status]", "data[type]",
            "id", "status")


def cb_bases(d: dict, token: str):
    """回调签名原文的全部候选：新旧两套接口 × 点号/方括号/固定序。"""
    p = _drop(d)
    p.pop("token", None)
    out = []
    # 新版：HMAC + 点号展开排序
    out.append(("hmac/dot", hmac_sign(_sorted_base(_flatten(p, style="dot")), token)))
    # 新版：HMAC + 方括号展开排序
    out.append(("hmac/bracket", hmac_sign(_sorted_base(_flatten(p, style="bracket")), token)))
    # 新版：HMAC + 平铺排序（回调本来就是平铺键名时走这条）
    out.append(("hmac/flat", hmac_sign(_sorted_base(p), token)))
    # 旧版：MD5 + 方括号展开排序 + 末尾 token
    out.append(("md5/bracket", md5_sign(_sorted_base(_flatten(p, style="bracket")) + "&token=" + str(token))))
    # 旧版：MD5 + 点号展开排序 + 末尾 token
    out.append(("md5/dot", md5_sign(_sorted_base(_flatten(p, style="dot")) + "&token=" + str(token))))
    # 旧版：MD5 + 固定字段顺序 + 末尾 token
    fixed = "&".join("%s=%s" % (k, p[k]) for k in CB_FIXED if k in p)
    if fixed:
        out.append(("md5/fixed", md5_sign(fixed + "&token=" + str(token))))
    # 旧版：MD5 + 平铺排序含 token
    p2 = dict(p)
    p2["token"] = str(token)
    out.append(("md5/flat+token", md5_sign(_sorted_base(p2))))
    return out


def verify_cb(d: dict, token: str):
    """返回 (bool, 命中的构造名)。"""
    got = str((d or {}).get("sign") or "").strip().upper()
    if not got:
        return False, ""
    for name, base in cb_bases(d, token):
        if base == got:
            return True, name
    return False, ""


# ---------------- 工具 ----------------
def new_unique_id(uid: int, coin: str = "USDT") -> str:
    tag = "U" if str(coin).upper() == "USDT" else "T"
    return "WB%s%s%06d%04d" % (tag, tb.fmt_now("%Y%m%d%H%M%S"), uid % 1000000,
                               random.randint(0, 9999))


def rate_of(cfg, coin: str) -> float:
    p = cfg.get("okpay") or {}
    rates = p.get("rates_cny") or {}
    v = rates.get(str(coin).upper())
    if v:
        return float(v)
    if str(coin).upper() == "USDT":
        return float(p.get("cny_per_usdt", DEFAULT_RATES["USDT"]) or DEFAULT_RATES["USDT"])
    return float(DEFAULT_RATES.get(str(coin).upper(), 1.0))


def cny_of(cfg, coin: str, amount: float) -> float:
    return round(float(amount) * rate_of(cfg, coin), 2)


def coins_of(cfg) -> list:
    p = cfg.get("okpay") or {}
    cs = [str(c).upper() for c in (p.get("coins") or []) if str(c).upper() in OK_COINS]
    if not cs:
        cs = [str(p.get("coin") or "USDT").upper()]
    return cs or ["USDT"]


def _base(cfg):
    return ((cfg.get("okpay") or {}).get("api") or "https://api.okaypay.me/shop/").rstrip("/") + "/"


async def _post(session, cfg, endpoint, params, timeout=25):
    """POST form。返回 (http_status, dict|None, text)。"""
    url = _base(cfg) + endpoint.lstrip("/")
    data = sign_req(cfg, params)
    verify_tls = bool((cfg.get("okpay") or {}).get("verify_tls", True))
    last = (0, None, "网络错误")
    for i in range(2):
        try:
            async with session.post(url, data=data,
                                    timeout=aiohttp.ClientTimeout(total=timeout),
                                    headers={"User-Agent": UA,
                                             "Content-Type": "application/x-www-form-urlencoded"},
                                    ssl=None if verify_tls else False) as r:
                text = await r.text()
                try:
                    return r.status, json.loads(text), text
                except Exception:
                    return r.status, None, text
        except Exception as e:
            last = (0, None, "网络错误: %s" % str(e)[:160])
        if i == 0:
            await _sleep(1)
    return last


async def _sleep(sec):
    import asyncio
    await asyncio.sleep(sec)


def _unwrap(data):
    """取出 data 字段，兼容 dict 与 [dict]。"""
    if not isinstance(data, dict):
        return {}
    d = data.get("data")
    if isinstance(d, list):
        d = d[0] if d else {}
    return d if isinstance(d, dict) else {}


def _ok(data) -> bool:
    if not isinstance(data, dict):
        return False
    st = str(data.get("status") or "").lower()
    if st in ("success", "ok", "1", "true"):
        return True
    return str(data.get("code")) in ("200", "0", "1")


# ---------------- 业务 ----------------
async def create_order(session, cfg, uid: int, amount: float, credits: int,
                       coin: str = None, unique_id: str = None):
    """payLink 下单。返回 (ok, pay_url|err, unique_id, coin, real_amount)。

    amount 是币种数量（2 USDT / 100 TRX），credits 只进本地账。
    pay_url 是 t.me 深链，直接给用户点。
    """
    p = cfg.get("okpay") or {}
    coin = (coin or p.get("coin") or "USDT").upper()
    if coin not in OK_COINS:
        coin = "USDT"
    unique_id = unique_id or new_unique_id(uid, coin)
    params = {
        "unique_id": unique_id,
        "name": (p.get("name") or "积分充值")[:60],
        "amount": "%.2f" % float(amount),
        "coin": coin,
        "return_url": p.get("return_url") or "",
        "callback_url": p.get("callback_url") or "",
        "status": "0",
    }
    st, data, text = await _post(session, cfg, "payLink", params)
    if not isinstance(data, dict):
        return False, "上游返回非JSON(HTTP %s): %s" % (st, (text or "")[:200]), unique_id, coin, ""
    if not _ok(data):
        return False, "上游返回: %s" % str(data.get("msg") or data)[:200], unique_id, coin, ""
    d = _unwrap(data)
    url = d.get("pay_url") or d.get("url") or ""
    if not url:
        return False, "上游没给支付链接: %s" % (text or "")[:200], unique_id, coin, ""
    return True, url, unique_id, coin, str(d.get("amount") or params["amount"])


async def query_order(session, cfg, unique_id: str):
    """checkDeposit 查单。返回 (ok, info)。

    info = {"paid": bool, "status": int, "amount": str, "order_id": str, "coin": str, "raw": dict}
    订单不存在时上游回 {"status":"warning","msg":"订单不存在!"} -> ok=False, status=-1
    """
    st, data, text = await _post(session, cfg, "checkDeposit", {"unique_id": unique_id})
    if not isinstance(data, dict):
        return False, {"paid": False, "status": -1, "raw": {"http": st, "body": (text or "")[:200]}}
    if not _ok(data):
        return False, {"paid": False, "status": -1, "msg": str(data.get("msg") or "")[:120],
                       "raw": data}
    d = _unwrap(data)
    try:
        status = int(d.get("status"))
    except Exception:
        status = -1
    return True, {"paid": status == 1, "status": status,
                  "amount": str(d.get("amount") or ""),
                  "order_id": str(d.get("order_id") or ""),
                  "coin": str(d.get("coin") or ""),
                  "sign_ok": verify_resp(data, (cfg.get("okpay") or {}).get("token") or ""),
                  "raw": data}


async def merchant_info(session, cfg):
    """balance 商户余额。返回 (ok, {"usdt":..,"trx":..,"cny":..,"_sign_ok":bool})。"""
    st, data, text = await _post(session, cfg, "balance", {})
    if isinstance(data, dict) and _ok(data):
        d = dict(_unwrap(data))
        d["_sign_ok"] = verify_resp(data, (cfg.get("okpay") or {}).get("token") or "")
        d["_raw"] = data
        return True, d
    return False, {"http": st, "body": (text or "")[:200], "msg": str((data or {}).get("msg") or "")}


async def censor_user(session, cfg, tg_id):
    """censorUserByTG：该 TG 用户在上游是否已开户（提现前置）。"""
    st, data, text = await _post(session, cfg, "censorUserByTG", {"telegramID": str(tg_id)})
    if not isinstance(data, dict):
        return False, {"http": st, "body": (text or "")[:200]}
    if not _ok(data):
        return False, {"msg": str(data.get("msg") or "")[:120]}
    return True, _unwrap(data)


async def transfer(session, cfg, uid: int, amount: float, to_tg_id, coin: str = None,
                   unique_id: str = None):
    """transfer 出款。返回 (ok, data|err, unique_id, coin)。"""
    p = cfg.get("okpay") or {}
    coin = (coin or p.get("coin") or "USDT").upper()
    unique_id = unique_id or ("WBT%s%06d%04d" % (tb.fmt_now("%Y%m%d%H%M%S"),
                                                 uid % 1000000, random.randint(0, 9999)))
    params = {"unique_id": unique_id, "name": (p.get("name") or "积分提现")[:60],
              "amount": "%.2f" % float(amount), "to_user_id": str(to_tg_id), "coin": coin,
              "callback_url": p.get("withdraw_callback_url") or p.get("callback_url") or ""}
    st, data, text = await _post(session, cfg, "transfer", params)
    if not isinstance(data, dict):
        return False, "上游返回非JSON(HTTP %s): %s" % (st, (text or "")[:200]), unique_id, coin
    if not _ok(data):
        return False, "上游返回: %s" % str(data.get("msg") or data)[:200], unique_id, coin
    return True, _unwrap(data), unique_id, coin


async def check_transfer(session, cfg, unique_id: str):
    """checkTransfer：出款单状态 0 等待 / 1 成功 / 2 失败。"""
    st, data, text = await _post(session, cfg, "checkTransfer", {"unique_id": unique_id})
    if not isinstance(data, dict) or not _ok(data):
        return False, {"status": -1, "msg": str((data or {}).get("msg") or (text or ""))[:120]}
    return True, _unwrap(data)


def parse_params(raw: str) -> dict:
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
