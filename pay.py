# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""易支付（ePay V1 接口）对接：下单 mapi.php + 主动查单 api.php + 回调验签。

上游按支付方式分流（config.epay.alt.<type> 覆盖主通道，没配就回主通道）：
  支付宝 -> https://mpay.0lt.top  pid=523935452（自建 MPAY V1）
  微信   -> https://gxszf.yulingkj.com.cn  pid=1021（原易支付平台）
mpay 的 mapi 返回 trade_no，查单只认 trade_no（按 out_trade_no 查会回「订单不存在」），
所以下单时把 out_trade_no -> (trade_no, 上游地址) 记在内存里，查单据此选上游。

签名规则（标准 ePay）：
  除 sign、sign_type 与空值外，参数按 key 升序拼 k=v&k=v，末尾直接拼商户密钥，md5 小写。

注意事项：
  1) 站点挂在腾讯 EdgeOne 后面，非浏览器 TLS 指纹会被 Bot 防护判 403，
     解决方式：固定 Chrome UA + 同 session 复用 cookie（先 GET /mapi.php 预热），403 自动重试。
  2) 平台强制「授权支付域名」，商户后台没加白名单时 mapi.php 返回
     {"code":-1,"msg":"该域名不可发起支付，原因：域名没过白..."}，这里会原样透传给用户。
  3) 到账判定双通道：平台回调 -> /notify；同时本地每 5 秒主动查单，任一命中即入账（mark_paid 幂等）。
"""
import asyncio
import hashlib
import json
import logging
import random
import re
import urllib.parse

import timebase as tb

import aiohttp

log = logging.getLogger("wbbot")

# 这些失败属于「上游本身坏了」，换备用通道能救；业务拒绝（金额太小、订单号重复）不换
SOFT_FAIL = ("非JSON", "网络错误", "HTTP 5", "没给支付链接", "收银台打不开")

UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
UA_MOBILE = ("Mozilla/5.0 (Linux; Android 13; SM-G991B) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")

PAID_STATES = ("1", "true", "success", "paid", "trade_success", "trade_finished")



# out_trade_no -> 上游单号（新网关查单只认自己的 trade_no）
_TRADE_NO = {}
# out_trade_no -> 下单用的上游地址（多上游时查单必须知道问哪一家）
_ORDER_GW = {}


def _gateways(cfg):
    """当前配置下所有可用上游：[(api, pid, key)]，主通道在前。"""
    ep = cfg.get("epay") or {}
    out = []
    if ep.get("api") and ep.get("pid") and ep.get("key"):
        out.append((str(ep["api"]).rstrip("/"), str(ep["pid"]), str(ep["key"])))
    for g in (ep.get("alt") or {}).values():
        if isinstance(g, dict) and g.get("api") and g.get("pid") and g.get("key"):
            item = (str(g["api"]).rstrip("/"), str(g["pid"]), str(g["key"]))
            if item not in out:
                out.append(item)
    b = ep.get("backup_ziyuanpay") or {}
    if b.get("api") and b.get("pid") and b.get("key"):
        item = (str(b["api"]).rstrip("/"), str(b["pid"]), str(b["key"]))
        if item not in out:
            out.append(item)
    return out


def alt_gateway(cfg, pay_type):
    """按支付方式取覆盖上游（config.epay.alt.alipay 之类），没配返回 None。"""
    ep = cfg.get("epay") or {}
    g = (ep.get("alt") or {}).get(str(pay_type or "").strip().lower()) or {}
    if g.get("api") and g.get("pid") and g.get("key"):
        return g
    return None


def _use_gateway(cfg, g):
    """返回一份 epay 换成指定上游的 cfg 副本（不动原 dict）。"""
    c2 = json.loads(json.dumps(cfg))
    c2["epay"].update({"api": str(g["api"]), "pid": str(g["pid"]), "key": str(g["key"])})
    return c2

def sign(params: dict, key: str) -> str:
    items = []
    for k in sorted(params.keys()):
        if k in ("sign", "sign_type"):
            continue
        v = params[k]
        if v is None or v == "":
            continue
        items.append("%s=%s" % (k, v))
    return hashlib.md5(("&".join(items) + key).encode("utf-8")).hexdigest()


def verify(params: dict, key: str) -> bool:
    got = (params.get("sign") or "").lower()
    if not got:
        return False
    return sign(params, key).lower() == got


def new_order_no(uid: int) -> str:
    """WB + 14 位秒级时间 + 6 位 UID 尾号 + 4 位随机数。

    末尾随机数是硬要求：同一用户同一秒内连点两次档位，旧格式会生成完全相同的
    单号，上游直接回「支付参数有变化，请更换订单号重新发起支付」。
    """
    return "WB%s%06d%04d" % (tb.fmt_now("%Y%m%d%H%M%S"), uid % 1000000,
                             random.randint(0, 9999))


def _url(cfg, path):
    return cfg["epay"]["api"].rstrip("/") + path


async def warmup(session, cfg):
    """过 EdgeOne Bot 防护：GET 一次拿 session cookie，后面复用。"""
    try:
        async with session.get(_url(cfg, "/mapi.php"),
                               timeout=aiohttp.ClientTimeout(total=12),
                               headers={"User-Agent": UA_BROWSER,
                                        "Accept-Language": "zh-CN,zh;q=0.9"}) as r:
            await r.read()
            return r.status
    except Exception:
        return 0


async def _post(session, cfg, path, data, retry=1, timeout=30):
    """POST，遇 403 自动预热重试。返回 (status, body)。"""
    last = (0, "网络错误")
    for i in range(retry + 1):
        try:
            async with session.post(_url(cfg, path), data=data,
                                    timeout=aiohttp.ClientTimeout(total=timeout),
                                    headers={"User-Agent": UA_BROWSER,
                                             "Referer": cfg["epay"]["api"].rstrip("/") + "/",
                                             "Accept-Language": "zh-CN,zh;q=0.9"}) as r:
                body = await r.text()
                last = (r.status, body)
                if r.status == 403:
                    await warmup(session, cfg)
                    continue
                return last
        except Exception as e:
            last = (0, "网络错误: %s" % str(e)[:120])
        if i < retry:
            await asyncio.sleep(1)
    return last


async def _get(session, cfg, path, params, retry=1, timeout=15):
    last = (0, "网络错误")
    for i in range(retry + 1):
        try:
            async with session.get(_url(cfg, path), params=params,
                                   timeout=aiohttp.ClientTimeout(total=timeout),
                                   headers={"User-Agent": UA_BROWSER,
                                            "Referer": cfg["epay"]["api"].rstrip("/") + "/"}) as r:
                body = await r.text()
                last = (r.status, body)
                if r.status == 403:
                    await warmup(session, cfg)
                    continue
                return last
        except Exception as e:
            last = (0, "网络错误: %s" % str(e)[:120])
        if i < retry:
            await asyncio.sleep(1)
    return last


def _backup_cfg(cfg):
    """备用通道：cfg.epay.backup_ziyuanpay 齐全就返回一份换好商户的 cfg。"""
    b = (cfg.get("epay") or {}).get("backup_ziyuanpay") or {}
    if not (b.get("pid") and b.get("key") and b.get("api")):
        return None
    c2 = json.loads(json.dumps(cfg))
    c2["epay"].update({"pid": b["pid"], "key": b["key"], "api": b["api"]})
    return c2


def normalize_type(p: dict, pay_type) -> str:
    """把客户选的方式收敛进商户白名单 config.epay.types。

    客户点 wxpay 就发 wxpay；没配 types、或选的值不在白名单，
    回落到 default_type，免得上游回「通道不存在」。
    """
    allow = [str(t).strip().lower() for t in (p.get("types") or []) if str(t).strip()]
    t = str(pay_type or "").strip().lower()
    if not allow:
        return t or str(p.get("default_type") or "alipay").strip().lower()
    if t in allow:
        return t
    return str(p.get("default_type") or allow[0]).strip().lower()

async def _submit(session, cfg, uid, money, pay_type, probe):
    """单次下单，返回 (ok, res, order_no, pay_type, real_money)。"""
    p = cfg["epay"]
    pay_type = normalize_type(p, pay_type)
    order_no = new_order_no(uid)
    params = {
        "pid": str(p["pid"]),
        "type": pay_type,
        "out_trade_no": order_no,
        "notify_url": p["notify_url"],
        "return_url": p["return_url"],
        "name": p.get("product_name") or "技术服务费",
        "money": "%.2f" % money,
        "sitename": p.get("sitename", "真寻AI"),
        "clientip": p.get("clientip", "127.0.0.1"),
        "device": p.get("device", "mobile"),
        "sign_type": "MD5",
    }
    params["sign"] = sign(params, p["key"])
    status, body = await _post(session, cfg, "/mapi.php", params)
    try:
        data = json.loads(body)
    except Exception:
        return False, "上游返回非JSON(HTTP %s): %s" % (status, (body or "")[:200]), order_no, pay_type, ""
    if int(data.get("code", 0)) != 1:
        return False, "上游返回: %s" % str(data.get("msg") or data)[:200], order_no, pay_type, ""
    payurl = data.get("payurl") or data.get("qrcode") or data.get("urlscheme") or ""
    if not payurl:
        return False, "上游没给支付链接: %s" % (body or "")[:200], order_no, pay_type, ""
    real_money = data.get("money") or ""
    _TRADE_NO[order_no] = str(data.get("trade_no") or "")
    _ORDER_GW[order_no] = str(p["api"]).rstrip("/")
    if probe:
        ok, reason, _ = await probe_url(session, payurl)
        if not ok:
            return False, "收银台打不开: %s" % reason, order_no, pay_type, real_money
    return True, payurl, order_no, pay_type, real_money


def submit_url(cfg, uid: int, money: float, pay_type: str = None):
    """页面下单：直接拼 submit.php 链接（带签名），浏览器打开 303 直接进收银台。
    不用请求 mapi.php，也拿不到上游 trade_no（查单走 api.php 的 orders 列表兜底）。
    """
    p = cfg["epay"]
    ptype = normalize_type(p, pay_type)
    order_no = new_order_no(uid)
    params = {
        "pid": str(p["pid"]),
        "type": ptype,
        "out_trade_no": order_no,
        "notify_url": p["notify_url"],
        "return_url": p.get("return_url") or "",
        "name": p.get("product_name") or "技术服务费",
        "money": "%.2f" % float(money),
        "sitename": p.get("sitename", "真寻AI"),
        "clientip": p.get("clientip", "127.0.0.1"),
        "device": p.get("device", "mobile"),
        "sign_type": "MD5",
    }
    params["sign"] = sign(params, p["key"])
    url = p["api"].rstrip("/") + "/submit.php?" + urllib.parse.urlencode(params)
    _ORDER_GW[order_no] = p["api"].rstrip("/")
    return url, order_no, ptype


async def create_order(session, cfg, uid: int, money: float, credits: int,
                       pay_type: str = None, probe: bool = False):
    """下单。返回 (ok, payurl|err, order_no, pay_type, real_money)。

    主通道遇到 5xx / 非 JSON / 网络错误 / 空链接，自动换 backup_ziyuanpay 再下一次，
    换通道后单号重新生成（上游对同一单号改参数会直接拒单）。
    """
    gw = alt_gateway(cfg, normalize_type(cfg.get("epay") or {}, pay_type))
    if gw and gw.get("submit"):
        # 这个上游走页面下单（submit.php 链接），不走 mapi.php
        _url, _no, _pt = submit_url(_use_gateway(cfg, gw), uid, money, pay_type)
        log.info("pay submit url uid=%s order=%s api=%s", uid, _no, gw.get("api"))
        return True, _url, _no, _pt, ""
    use = _use_gateway(cfg, gw) if gw else cfg
    ok, res, order_no, ptype, real_money = await _submit(session, use, uid, money,
                                                         pay_type, probe)
    if ok:
        return ok, res, order_no, ptype, real_money
    # 分流上游只服务一种方式：它挂了就回落主通道，别让客户付不了
    if gw:
        log.warning("pay alt gateway failed type=%s api=%s reason=%s, fallback to primary",
                    ptype, gw.get("api"), str(res)[:160])
        ok, res, order_no, ptype, real_money = await _submit(session, cfg, uid, money,
                                                            pay_type, probe)
        if ok:
            return ok, res, order_no, ptype, real_money
    if not any(k in str(res) for k in SOFT_FAIL):
        return ok, res, order_no, ptype, real_money
    c2 = _backup_cfg(cfg)
    if not c2:
        return ok, res, order_no, ptype, real_money
    log.warning("pay primary down, switch to backup uid=%s money=%s reason=%s",
                uid, money, str(res)[:160])
    ok2, res2, ono2, pt2, rm2 = await _submit(session, c2, uid, money, pay_type, probe)
    if ok2:
        log.info("pay backup ok uid=%s order=%s", uid, ono2)
        return ok2, res2, ono2, pt2, rm2
    log.warning("pay backup failed uid=%s reason=%s", uid, str(res2)[:160])
    return False, "%s ｜ 备用通道: %s" % (str(res)[:160], str(res2)[:160]), ono2, pt2, rm2


async def query_order(session, cfg, out_trade_no: str):
    """主动查单。返回 (ok, info)。

    info = {"paid": bool, "status": str, "trade_no": str, "money": str, "raw": dict}
    """
    p = cfg["epay"]
    tn = _TRADE_NO.get(out_trade_no) or ""
    # 多上游：先问下单时那家（内存里记着），再问配置里的其他上游；
    # 进程重启后内存清空，靠遍历照样能找到，不会把已付的单查成未付。
    gws = _gateways(cfg) or [(str(p["api"]).rstrip("/"), str(p["pid"]), str(p["key"]))]
    rec = _ORDER_GW.get(out_trade_no)
    if rec:
        gws.sort(key=lambda g: 0 if g[0] == rec else 1)
    data, status_code = None, 0
    for api, pid, key in gws:
        params = {"act": "order", "pid": pid, "key": key}
        if tn:
            params["trade_no"] = tn       # 新网关只支持按上游单号查
        else:
            params["out_trade_no"] = out_trade_no
        c2 = _use_gateway(cfg, {"api": api, "pid": pid, "key": key})
        status_code, body = await _get(session, c2, "/api.php", params)
        try:
            d = json.loads(body)
        except Exception:
            return False, {"paid": False, "status": "bad_json",
                           "raw": {"http": status_code, "body": (body or "")[:200]}}
        if int(d.get("code", 0)) != -1:
            data = d
            break
        # 没 trade_no 时（重启后丢映射）再翻最近订单列表兜底
        if not tn:
            hit = await _find_in_recent(c2, pid, key, out_trade_no)
            if hit:
                data = hit
                break
    if data is None:
        return False, {"paid": False, "status": "not_found", "raw": {"http": status_code}}
    st = str(data.get("status", "")).strip().lower()
    trade_status = str(data.get("trade_status", "")).strip().lower()
    paid = st in PAID_STATES or trade_status in PAID_STATES or data.get("paid") is True
    return True, {"paid": paid, "status": st or trade_status,
                  "trade_no": str(data.get("trade_no") or data.get("api_trade_no") or ""),
                  "money": str(data.get("money") or ""), "raw": data}


async def _find_in_recent(cfg2, pid, key, out_trade_no):
    """查不到单时翻最近 20 单：有的上游（MPAY）只认 trade_no。"""
    try:
        async with aiohttp.ClientSession() as s2:
            sc, body = await _get(s2, {"epay": dict(cfg2["epay"])}, "/api.php",
                                  {"act": "orders", "pid": pid, "key": key,
                                   "page": 1, "limit": 20})
        d = json.loads(body)
        for it in (d.get("data") or []):
            if str(it.get("out_trade_no") or "") == str(out_trade_no):
                return it
    except Exception:
        pass
    return None


async def merchant_info(session, cfg):
    """商户概览（余额/通道状态），用于 /paycheck。"""
    p = cfg["epay"]
    status_code, body = await _get(session, cfg, "/api.php",
                                   {"act": "query", "pid": str(p["pid"]), "key": p["key"]})
    try:
        return True, json.loads(body)
    except Exception:
        return False, {"http": status_code, "body": (body or "")[:200]}


BAD_MARKERS = ("访问被拦截", "暂时关闭维护", "请更换其他方式支付", "域名没过白",
               "页面不存在", "无法访问此网站")


async def probe_url(session, url: str, timeout: float = 8.0):
    if not url:
        return False, "空链接", ""
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout),
                               allow_redirects=True,
                               headers={"User-Agent": UA_MOBILE}) as r:
            body = await r.text(errors="ignore")
            code = r.status
    except Exception as e:
        return False, "不可达(%s)" % str(e)[:80], ""
    if code >= 400:
        return False, "HTTP %d" % code, body
    for m in BAD_MARKERS:
        if m in body:
            return False, "命中阻塞页(%s)" % m, body
    if len(body.strip()) < 100:
        return False, "响应过短(%d字节)" % len(body.strip()), body
    return True, "ok", body


def parse_params(raw: str) -> dict:
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
