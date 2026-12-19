# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""模型连通探测：真正发一次 chat/completions，而不是只看 /models。

旧版 chan_test 只 GET {api_base}/models，200 只证明「地址和密钥能连」，
模型名对不对、能不能出字、上游是不是空回，一概不知道。

探测口径：
  POST {base}/chat/completions
  {"model": upstream, "messages":[{"role":"user","content":"ping"}],
   "max_tokens": 8, "temperature": 0, "stream": false}
  200 且 choices[0].message.content 非空（或 finish_reason 有值）= 可用。
"""
import time

import aiohttp

PING = "ping"
TIMEOUT = 25


def classify(http, body):
    b = (body or "").lower()
    if http in (401, 403):
        return "密钥失效或无权限"
    if http == 404:
        if "model" in b:
            return "模型名不对（上游没有这个模型）"
        return "接口路径不对（检查 api_base 是否带 /v1）"
    if http == 429:
        return "上游限流"
    if http >= 500:
        return "上游故障"
    if http == 400:
        if "model" in b:
            return "模型名不对或不被支持"
        if "stream" in b:
            return "上游不支持该请求参数"
        return "请求被上游拒绝"
    return ""


def _bases(base):
    b = str(base or "").rstrip("/")
    out = [b]
    if b and not b.endswith("/v1") and "/v1" not in b:
        out.append(b + "/v1")
    return out


async def probe(base, key, model, timeout=TIMEOUT, session=None):
    """返回 {ok,http,ms,err,sample,usage,url}。不抛异常。"""
    if not base or not key:
        return {"ok": False, "http": 0, "ms": 0, "err": "缺地址或密钥",
                "sample": "", "usage": {}, "url": ""}
    own = session is None
    s = session or aiohttp.ClientSession()
    body = {"model": model,
            "messages": [{"role": "user", "content": PING}],
            "max_tokens": 32, "temperature": 0, "stream": False}
    headers = {"Authorization": "Bearer " + str(key).strip(),
               "Content-Type": "application/json"}
    last = {"ok": False, "http": 0, "ms": 0, "err": "连不上", "sample": "",
            "usage": {}, "url": ""}
    try:
        for base_i in _bases(base):
            url = base_i + "/chat/completions"
            t0 = time.time()
            try:
                async with s.post(url, json=body, headers=headers,
                                  timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                    raw = await r.text()
                    code = r.status
            except Exception as e:
                last = {"ok": False, "http": 0, "ms": int((time.time() - t0) * 1000),
                        "err": "连接失败：%s" % str(e)[:160], "sample": "",
                        "usage": {}, "url": url}
                continue
            ms = int((time.time() - t0) * 1000)
            sample, usage, ok, err = "", {}, False, ""
            try:
                data = __import__("json").loads(raw)
            except Exception:
                data = {}
            if isinstance(data, dict):
                usage = data.get("usage") or {}
                err_obj = data.get("error")
                if isinstance(err_obj, dict):
                    err = str(err_obj.get("message") or err_obj.get("code") or "")[:200]
                elif err_obj:
                    err = str(err_obj)[:200]
                chs = data.get("choices") or []
                if chs:
                    ch0 = chs[0] or {}
                    msg = ch0.get("message") or {}
                    sample = str(msg.get("content") or "")[:160]
                    fr = str(ch0.get("finish_reason") or "")
                    _u = usage if isinstance(usage, dict) else {}
                    _ct = int(_u.get("completion_tokens") or 0)
                    ok = code == 200
                    if code == 200 and not sample and not msg.get("tool_calls"):
                        # 思考模型（hy3 / hy4-preview）先吐 reasoning，32 token 内正文为空；
                        # finish_reason=length 或 completion_tokens>0 说明上游确实动了
                        if fr == "length" or _ct > 0:
                            ok = True
                            sample = "(已响应，finish_reason=%s，completion_tokens=%d)" % (fr, _ct)
                        else:
                            ok = False
                            err = err or "HTTP 200 但正文为空"
            if code == 200 and not ok and not err:
                err = "返回里没有 choices"
            if code != 200 and not err:
                err = classify(code, raw) or ("HTTP %d" % code)
            last = {"ok": bool(ok), "http": code, "ms": ms, "err": err,
                    "sample": sample, "usage": usage if isinstance(usage, dict) else {},
                    "url": url}
            if code != 404 or base_i == _bases(base)[-1]:
                break
    finally:
        if own:
            await s.close()
    return last


async def list_models(base, key, timeout=15, session=None):
    """渠道 /models 清单（只提示，不作为可用判据）。失败返回 []。"""
    if not base or not key:
        return []
    own = session is None
    s = session or aiohttp.ClientSession()
    headers = {"Authorization": "Bearer " + str(key).strip()}
    out = []
    try:
        for base_i in _bases(base):
            try:
                async with s.get(base_i + "/models", headers=headers,
                                 timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                    if r.status != 200:
                        continue
                    data = await r.json(content_type=None)
            except Exception:
                continue
            if isinstance(data, dict):
                out = [str(m.get("id")) for m in (data.get("data") or [])
                       if isinstance(m, dict) and m.get("id")]
            if out:
                break
    finally:
        if own:
            await s.close()
    return out