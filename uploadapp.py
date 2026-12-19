#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""大文件上传服务（Telegram Mini App + 普通浏览器）。

为什么需要它：官方 Bot API 的 getFile 对 >20MB 的文件直接拒绝
（Bad Request: file is too big），文件永远到不了服务器。
用户自己的浏览器不受这个限制 —— 让浏览器直传我们。

对外接口：
  GET  /up                 上传页（HTML）
  GET  /up/api/config      拿上限/已用量（前端展示）
  POST /up/api/upload      上传（multipart 或裸流），返回取件码
  GET  /up/api/list        当前用户已传列表
  GET  /up/dl/<code>       取件（浏览器下载）

安全设计：
  - token = HMAC(secret, uid|exp) —— 只有从 bot 点进来的用户才有，8 小时有效
  - 取件码 8 位、随机、全局唯一；知道码才能下（相当于分享链接）
  - 落盘 data/up/<uid>/<code>_<原文件名>，文件名做白名单清洗
  - 磁盘水位 >90% 拒绝上传，防止把机器写满
"""
import base64
import hashlib
import hmac
import inspect
import json
import logging
import os
import re
import secrets
import shutil
import time

log = logging.getLogger("uploadapp")

BASE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE, "webapp")

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉 I/O/0/1，避免看错
_SAFE_NAME = re.compile(r"[^\w.\-()+@ ]")
_DENY_EXT = (".php", ".phtml", ".cgi", ".pl", ".asp", ".aspx", ".jsp", ".htaccess")


def _now():
    return int(time.time())


def limit_mb(cfg):
    return int((cfg.get("upload") or {}).get("max_mb") or 2048)


def _secret(cfg):
    s = str((cfg.get("upload") or {}).get("secret") or "").strip()
    if s:
        return s.encode()
    # 没配就按 bot_token 派生（稳定、不落盘）
    return hashlib.sha256(("upload|%s" % cfg.get("bot_token")).encode()).digest()


def make_token(cfg, uid, ttl=8 * 3600):
    exp = _now() + int(ttl)
    msg = ("%d|%d" % (int(uid), exp)).encode()
    sig = hmac.new(_secret(cfg), msg, hashlib.sha256).digest()
    raw = base64.urlsafe_b64encode(sig).decode().rstrip("=")[:22]
    return "%d.%d.%s" % (int(uid), exp, raw)


def check_token(cfg, tok):
    """返回 uid；无效/过期返回 None。"""
    try:
        uid_s, exp_s, sig = (tok or "").split(".", 2)
        uid, exp = int(uid_s), int(exp_s)
    except Exception:
        return None
    if exp < _now():
        return None
    msg = ("%d|%d" % (uid, exp)).encode()
    want = base64.urlsafe_b64encode(
        hmac.new(_secret(cfg), msg, hashlib.sha256).digest()).decode().rstrip("=")[:22]
    if not hmac.compare_digest(want, sig):
        return None
    return uid


def page_url(cfg, uid):
    base = str((cfg.get("upload") or {}).get("public_url") or "").rstrip("/")
    if not base:
        return ""
    return "%s/up?t=%s" % (base, make_token(cfg, uid))


def _root(cfg):
    d = os.path.join(os.path.dirname(cfg.get("db") or os.path.join(BASE, "data", "bot.db")),
                     "up")
    os.makedirs(d, exist_ok=True)
    return d


def _user_dir(cfg, uid):
    d = os.path.join(_root(cfg), str(int(uid)))
    os.makedirs(d, exist_ok=True)
    return d


def _index_path(cfg):
    return os.path.join(_root(cfg), "index.json")


def _load_index(cfg):
    try:
        with open(_index_path(cfg), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_index(cfg, idx):
    p = _index_path(cfg)
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        log.warning("save index failed", exc_info=True)


def _disk_ok(cfg, need=0):
    """磁盘水位保护：按「剩余空间」判断，不按固定百分比。

    这台机器长期 97% 占用（38G/39G），固定 90% 阈值等于永久拒收。
    真正该守的是：剩余空间要够放下这次上传 + 留 300MB 余量。
    """
    try:
        t = shutil.disk_usage(_root(cfg))
        reserve = int((cfg.get("upload") or {}).get("disk_reserve_mb") or 300) * 1048576
        return t.free > (int(need or 0) + reserve)
    except Exception:
        return True


def _new_code(idx):
    for _ in range(40):
        c = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        if c not in idx:
            return c
    raise RuntimeError("取件码空间不足")


def _clean_name(name):
    n = os.path.basename(name or "file.bin")
    n = _SAFE_NAME.sub("_", n).strip("._ ") or "file.bin"
    return n[:120]


async def save_stream(cfg, uid, name, fp, size, code=None):
    """把文件流落到磁盘，返回 (code, path, size)。

    fp 有两种：
      - aiohttp 的 BodyPartReader（multipart）：read_chunk(n) 是 async，read() 是 keyword-only
      - request.content（StreamReader，裸流）：read(n) 是 async
    aiohttp 3.14 里两者都是协程，必须 await。这里做统一适配。
    """
    name = _clean_name(name)
    if name.lower().endswith(_DENY_EXT):
        raise ValueError("这个扩展名不允许上传")
    cap = limit_mb(cfg) * 1024 * 1024
    idx = _load_index(cfg)
    code = code or _new_code(idx)
    d = _user_dir(cfg, uid)
    path = os.path.join(d, "%s_%s" % (code, name))

    _rc = getattr(fp, "read_chunk", None)
    _rd = getattr(fp, "read", None)
    CH = 1 << 20
    left = size if size and size > 0 else None
    total = 0
    with open(path, "wb") as f:
        while True:
            n = CH if left is None else min(CH, left)
            if n <= 0:
                break
            if _rc is not None:
                chunk = _rc(n)
            elif _rd is not None:
                chunk = _rd(n)
            else:
                break
            if inspect.isawaitable(chunk):
                chunk = await chunk
            if not chunk:
                break
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8", "ignore")
            f.write(chunk)
            total += len(chunk)
            if total > cap:
                f.close()
                try:
                    os.remove(path)
                except OSError:
                    pass
                raise ValueError("文件超过 %d MB 上限" % limit_mb(cfg))
            if left is not None:
                left -= len(chunk)
        f.flush()
        os.fsync(f.fileno())
    got = os.path.getsize(path)
    idx[code] = {"uid": int(uid), "name": name, "size": got,
                 "path": path, "ts": _now()}
    _save_index(cfg, idx)
    return code, path, got


def lookup(cfg, code):
    idx = _load_index(cfg)
    it = idx.get((code or "").upper())
    if not it:
        return None
    if not os.path.exists(it.get("path") or ""):
        return None
    return it


def prune_index(cfg):
    """把 index 里指向「已不存在文件」的条目清掉。

    janitor 会按保留期删 data/up 下的文件；索引不同步的话，
    用户拿旧取件码会得到「找不到」但 index 里还留着脏数据。
    返回 (清掉的条数, 剩余条数)。
    """
    idx = _load_index(cfg)
    if not idx:
        return 0, 0
    gone = []
    for code, it in idx.items():
        p = it.get("path") or ""
        try:
            ok = bool(p) and os.path.exists(p) and os.path.getsize(p) > 0
        except Exception:
            ok = False
        if not ok:
            gone.append(code)
    for c in gone:
        idx.pop(c, None)
    if gone:
        _save_index(cfg, idx)
        log.info("upload index pruned: %d removed, %d left", len(gone), len(idx))
    return len(gone), len(idx)


def user_files(cfg, uid):
    idx = _load_index(cfg)
    out = [dict(v, code=k) for k, v in idx.items() if int(v.get("uid") or 0) == int(uid)]
    out.sort(key=lambda x: -int(x.get("ts") or 0))
    return out


def user_usage(cfg, uid):
    return sum(int(x.get("size") or 0) for x in user_files(cfg, uid))


# ---------------------------------------------------------------- HTTP
def mount(app, bot):
    from aiohttp import web

    def _cfg():
        return bot.cfg

    async def h_page(request):
        p = os.path.join(WEB_DIR, "upload.html")
        if not os.path.exists(p):
            return web.Response(text="upload page missing", status=500)
        return web.FileResponse(p, headers={"Cache-Control": "no-store"})

    async def h_config(request):
        cfg = _cfg()
        tok = request.query.get("t") or ""
        uid = check_token(cfg, tok)
        cap = limit_mb(cfg)
        body = {"ok": True, "max_mb": cap, "limit_mb": cap,
                "logged_in": bool(uid), "disk_ok": _disk_ok(cfg)}
        if uid:
            body["uid"] = uid
            body["used_mb"] = round(user_usage(cfg, uid) / 1048576.0, 2)
        return web.json_response(body)

    async def h_upload(request):
        cfg = _cfg()
        tok = request.query.get("t") or request.headers.get("X-Upload-Token") or ""
        uid = check_token(cfg, tok)
        if not uid:
            return web.json_response(
                {"ok": False, "error": "链接已过期，回机器人重新发 /upload"}, status=403)
        cap = limit_mb(cfg) * 1024 * 1024
        _declared = int(request.headers.get("Content-Length") or 0)
        if not _disk_ok(cfg, _declared):
            _free = shutil.disk_usage(_root(cfg)).free / 1048576.0
            return web.json_response(
                {"ok": False, "error": "服务器剩余空间不足（还剩 %.0f MB），暂时收不了这个文件" % _free},
                status=507)
        ctype = (request.headers.get("Content-Type") or "").lower()

        if "multipart/form-data" in ctype:
            try:
                rd = await request.multipart()
            except Exception as e:
                return web.json_response({"ok": False, "error": str(e)[:120]}, status=400)
            field = await rd.next()
            if field is None or field.name != "file":
                return web.json_response({"ok": False, "error": "没收到 file 字段"}, status=400)
            size = int(request.headers.get("Content-Length") or 0)
            if size and size > cap + 65536:
                return web.json_response(
                    {"ok": False, "error": "文件超过 %d MB 上限" % limit_mb(cfg)}, status=413)
            try:
                code, path, got = await save_stream(
                    cfg, uid, field.filename or "file.bin", field, 0)
            except ValueError as e:
                return web.json_response({"ok": False, "error": str(e)}, status=400)
            except Exception as e:
                log.warning("upload failed uid=%s", uid, exc_info=True)
                return web.json_response({"ok": False, "error": str(e)[:160]}, status=500)
            log.info("upload ok uid=%s code=%s name=%s bytes=%d",
                     uid, code, os.path.basename(path), got)
            return web.json_response({"ok": True, "code": code, "name": os.path.basename(path),
                                      "size": got})

        # 裸流：文件名走 ?name=
        name = request.query.get("name") or "file.bin"
        size = int(request.headers.get("Content-Length") or 0)
        if size > cap:
            return web.json_response(
                {"ok": False, "error": "文件超过 %d MB 上限" % limit_mb(cfg)}, status=413)
        try:
            code, path, got = await save_stream(cfg, uid, name, request.content, size or 0)
        except ValueError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        except Exception as e:
            log.warning("upload raw failed uid=%s", uid, exc_info=True)
            return web.json_response({"ok": False, "error": str(e)[:160]}, status=500)
        log.info("upload(raw) ok uid=%s code=%s bytes=%d", uid, code, got)
        return web.json_response({"ok": True, "code": code,
                                  "name": os.path.basename(path), "size": got})

    async def h_list(request):
        cfg = _cfg()
        uid = check_token(cfg, request.query.get("t") or "")
        if not uid:
            return web.json_response({"ok": False, "error": "token invalid"}, status=403)
        return web.json_response({"ok": True, "files": [
            {"code": x["code"], "name": x["name"], "size": x["size"], "ts": x["ts"]}
            for x in user_files(cfg, uid)]})

    async def h_dl(request):
        cfg = _cfg()
        code = (request.match_info.get("code") or "").upper()
        it = lookup(cfg, code)
        if not it:
            return web.Response(text="取件码不存在或文件已过期", status=404)
        return web.FileResponse(it["path"], headers={
            "Content-Disposition": 'attachment; filename="%s"' % it["name"]})

    app.router.add_get("/up", h_page)
    app.router.add_get("/up/", h_page)
    app.router.add_get("/up/api/config", h_config)
    app.router.add_post("/up/api/upload", h_upload)
    app.router.add_get("/up/api/list", h_list)
    app.router.add_get("/up/dl/{code}", h_dl)
    log.info("upload routes mounted at /up (max %d MB)", limit_mb(bot.cfg))
