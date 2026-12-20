#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真寻AI 幸运大转盘 — 后端（只用标准库）。

接口（nginx 把 /lottery/api/ 反代到这里）:
    GET  /api/info     奖品库存 / 最近中奖
    POST /api/lookup   {q: 数字ID 或 @用户名}
    POST /api/draw     {uid: 数字ID}

数据直接写 bot 的 SQLite (/opt/wbbot2/data/bot.db):
    lottery_prizes   奖品与库存（total / left）
    lottery_draws    中奖记录（uid UNIQUE → 每个账号只能抽一次）

开奖口径：按「剩余库存」加权随机（库存越多概率越高），抽完即止。
奖品自动发放，口径与 storage.py 一致：
    积分        → users.credits（先抵欠款，写 credit_log，reason=lottery）
    VIP / SVIP  → vip_subs 激活 30 天（vip_activate 同款逻辑）
"""

import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("LOTTERY_DB", os.path.join(BASE_DIR, "data", "bot.db"))
CFG_PATH = os.environ.get("LOTTERY_CONFIG", os.path.join(BASE_DIR, "config.json"))
HOST = os.environ.get("LOTTERY_HOST", "127.0.0.1")
PORT = int(os.environ.get("LOTTERY_PORT", "8197"))
# 开发者账号：无限抽奖、不占库存、不发奖、不进中奖记录、不落 lottery_draws
DEV_UIDS = {int(x) for x in os.environ.get("LOTTERY_DEV_UIDS", "9263077176").replace(" ", "").split(",")
            if x.isdigit()}

# (label, 全名, kind, value, 数量)
#   kind=credits → value 是积分数；kind=vip/svip → value 是天数
PRIZE_DEFS = [
    ("100积分", "真寻AI机器人 100 积分", "credits", 100, 15),
    ("500积分", "真寻AI机器人 500 积分", "credits", 500, 5),
    ("1000积分", "真寻AI机器人 1000 积分", "credits", 1000, 3),
    ("10000积分", "真寻AI机器人 10000 积分", "credits", 10000, 2),
    ("VIP月卡", "真寻AI机器人 VIP 一个月", "vip", 30, 2),
    ("SVIP月卡", "真寻AI机器人 SVIP 一个月", "svip", 30, 1),
    ("谢谢参与", "谢谢参与", "none", 0, 0),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS lottery_prizes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL,
  name  TEXT NOT NULL,
  kind  TEXT NOT NULL,
  value INTEGER NOT NULL,
  total INTEGER NOT NULL,
  left  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lottery_draws(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid INTEGER NOT NULL UNIQUE,
  prize_id INTEGER NOT NULL,
  prize_name TEXT NOT NULL,
  prize_label TEXT NOT NULL,
  ts INTEGER NOT NULL,
  ip TEXT DEFAULT ''
);
"""

log_lock = threading.Lock()


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    with log_lock:
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except Exception:
            pass


def _connect():
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    return con


def init_db():
    con = _connect()
    try:
        con.executescript(SCHEMA)
        n = con.execute("SELECT COUNT(*) FROM lottery_prizes").fetchone()[0]
        if not n:
            for label, name, kind, value, total in PRIZE_DEFS:
                con.execute(
                    "INSERT INTO lottery_prizes(label,name,kind,value,total,left) "
                    "VALUES(?,?,?,?,?,?)",
                    (label, name, kind, value, total, total),
                )
            log("seeded %d prize types" % len(PRIZE_DEFS))
        if not con.execute("SELECT 1 FROM lottery_prizes WHERE kind='none'").fetchone():
            con.execute(
                "INSERT INTO lottery_prizes(label,name,kind,value,total,left) "
                "VALUES('谢谢参与','谢谢参与','none',0,0,0)"
            )
            log("added none prize")
    finally:
        con.close()


# ---------------- API ----------------

def api_info():
    con = _connect()
    try:
        all_ps = [dict(r) for r in con.execute("SELECT * FROM lottery_prizes ORDER BY id")]
        # 抽完的奖品自动下架：只下发还有库存的奖品 + 谢谢参与（total/left 仍按全部算）
        ps = [p for p in all_ps if p["kind"] == "none" or int(p["left"]) > 0]
        n = con.execute("SELECT COUNT(*) FROM lottery_draws").fetchone()[0]
        rows = con.execute(
            "SELECT d.prize_label, d.ts, u.first_name, u.username "
            "FROM lottery_draws d LEFT JOIN users u ON u.user_id=d.uid "
            "LEFT JOIN lottery_prizes p ON p.id=d.prize_id "
            "WHERE COALESCE(p.kind,'') <> 'none' "
            "ORDER BY d.id DESC LIMIT 12"
        ).fetchall()
        recent = []
        for r in rows:
            nm = (r["first_name"] or "").strip()
            if not nm:
                nm = ("@" + r["username"]) if r["username"] else "神秘用户"
            recent.append({"n": nm, "p": r["prize_label"], "ts": r["ts"]})
        return {
            "ok": True,
            "prizes": ps,
            "draws": n,
            "left": sum(int(p["left"]) for p in all_ps),
            "total": sum(int(p["total"]) for p in all_ps),
            "recent": recent,
        }
    finally:
        con.close()


def _find_user(con, q):
    q = (q or "").strip()
    if not q:
        return None
    q2 = q.lstrip("@").strip()
    if re.fullmatch(r"\d{4,20}", q2):
        return con.execute("SELECT * FROM users WHERE user_id=?", (int(q2),)).fetchone()
    if q2:
        rows = con.execute(
            "SELECT * FROM users WHERE lower(username)=lower(?) LIMIT 1", (q2,)
        ).fetchall()
        if rows:
            return rows[0]
    return None


def api_lookup(q):
    con = _connect()
    try:
        u = _find_user(con, q)
        if not u:
            return {
                "ok": False,
                "err": "没有找到这个账号。在机器人里发 /id 可以查看你的数字 ID。",
            }
        uid = int(u["user_id"])
        is_dev = uid in DEV_UIDS
        d = None if is_dev else con.execute(
            "SELECT * FROM lottery_draws WHERE uid=?", (uid,)
        ).fetchone()
        return {
            "ok": True,
            "uid": uid,
            "name": u["first_name"] or "",
            "username": u["username"] or "",
            "banned": bool(u["banned"]),
            "dev": is_dev,
            "drawn": (
                {
                    "name": d["prize_name"],
                    "label": d["prize_label"],
                    "ts": d["ts"],
                }
                if d
                else None
            ),
        }
    finally:
        con.close()


def _grant_credits(con, uid, n, now):
    """和 storage._add_credits_locked 同口径：先抵欠款，写 credit_log。"""
    r = con.execute("SELECT credits, debt FROM users WHERE user_id=?", (uid,)).fetchone()
    credits = int(r["credits"] or 0)
    debt = max(0, int(r["debt"] or 0))
    paid = min(debt, n)
    credits += n - paid
    debt -= paid
    con.execute("UPDATE users SET credits=?, debt=? WHERE user_id=?", (credits, debt, uid))
    con.execute(
        "INSERT INTO credit_log(user_id,delta,reason,actor,balance,ts) VALUES(?,?,?,?,?,?)",
        (uid, n, "lottery", None, credits, now),
    )
    if paid:
        con.execute(
            "INSERT INTO credit_log(user_id,delta,reason,actor,balance,ts) VALUES(?,?,?,?,?,?)",
            (uid, -paid, "lottery:debt", None, credits, now),
        )
    return max(0, credits - debt)


def _grant_vip(con, uid, plan, days, now, order_no):
    """和 storage._vip_activate_locked 同口径：顺延 / 新开 30 天，续费即解冻。"""
    con.execute(
        "UPDATE vip_subs SET status='renewed' WHERE user_id=? AND status IN ('overdue','breached')",
        (uid,),
    )
    r = con.execute(
        "SELECT * FROM vip_subs WHERE user_id=? AND status='active' AND expires_at>? "
        "ORDER BY expires_at DESC LIMIT 1",
        (uid, now),
    ).fetchone()
    if r:
        exp = int(r["expires_at"]) + days * 86400
        con.execute(
            "UPDATE vip_subs SET plan=?, expires_at=?, auto_renew=0, order_no=? WHERE id=?",
            (plan, exp, order_no, int(r["id"])),
        )
    else:
        exp = now + days * 86400
        con.execute(
            "INSERT INTO vip_subs(user_id,plan,started_at,expires_at,auto_renew,order_no,status) "
            "VALUES(?,?,?,?,0,?,'active')",
            (uid, plan, now, exp, order_no),
        )
    return exp


def _draw_prize_payload(row):
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "label": row["label"],
        "kind": row["kind"],
        "value": int(row["value"]),
    }


def api_draw(uid, ip):
    now = int(time.time())
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            uid = int(uid)
            u = con.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
            if not u:
                con.execute("ROLLBACK")
                return {"ok": False, "err": "没有找到这个 ID，请确认后重试。"}
            if u["banned"]:
                con.execute("ROLLBACK")
                return {"ok": False, "err": "该账号已被封禁，无法参与抽奖。"}
            if uid in DEV_UIDS:
                # 开发者账号：按原始库存权重随便抽（谢谢参与占一半），
                # 不扣库存、不写 lottery_draws、不发奖、不通知 —— 想抽几次抽几次
                pool = [(r, int(r["left"] or 0)) for r in con.execute(
                    "SELECT * FROM lottery_prizes WHERE kind<>'none' AND left>0 ORDER BY id").fetchall()]
                nrow = con.execute(
                    "SELECT * FROM lottery_prizes WHERE kind='none' ORDER BY id LIMIT 1"
                ).fetchone()
                if nrow is not None:
                    pool.append((nrow, max(1, sum(w for _, w in pool))))
                total_w = sum(w for _, w in pool)
                k = secrets.randbelow(total_w) if total_w > 0 else 0
                pick = pool[-1][0]
                acc = 0
                for r, w in pool:
                    acc += w
                    if k < acc:
                        pick = r
                        break
                con.execute("ROLLBACK")
                log("dev draw uid=%s prize=%s ip=%s" % (uid, pick["label"], ip or "-"))
                return {
                    "ok": True,
                    "already": False,
                    "dev": True,
                    "uid": uid,
                    "ts": now,
                    "prize": _draw_prize_payload(pick),
                }
            d = con.execute("SELECT * FROM lottery_draws WHERE uid=?", (uid,)).fetchone()
            if d:
                con.execute("ROLLBACK")
                return {
                    "ok": True,
                    "already": True,
                    "uid": uid,
                    "ts": int(d["ts"]),
                    "prize": {
                        "id": int(d["prize_id"]),
                        "name": d["prize_name"],
                        "label": d["prize_label"],
                    },
                }
            rows = con.execute(
                "SELECT * FROM lottery_prizes WHERE left>0 AND kind<>'none' ORDER BY id"
            ).fetchall()
            total_left = sum(int(r["left"]) for r in rows)
            none_row = con.execute(
                "SELECT * FROM lottery_prizes WHERE kind='none' ORDER BY id LIMIT 1"
            ).fetchone()
            # 「谢谢参与」权重 = 剩余奖品总数 → 中奖 / 落空 各占一半；奖品抽完后就全是谢谢参与
            pick = None
            if total_left <= 0 or none_row is None or secrets.randbelow(total_left * 2) >= total_left:
                nrow = none_row
                nid = int(nrow["id"]) if nrow else 0
                nname = nrow["name"] if nrow else "谢谢参与"
                nlabel = nrow["label"] if nrow else "谢谢参与"
                cur = con.execute(
                    "INSERT INTO lottery_draws(uid,prize_id,prize_name,prize_label,ts,ip) "
                    "VALUES(?,?,?,?,?,?)",
                    (uid, nid, nname, nlabel, now, ip or ""),
                )
                con.execute("COMMIT")
                log("draw uid=%s prize=%s ip=%s" % (uid, nlabel, ip or "-"))
                return {
                    "ok": True,
                    "already": False,
                    "uid": uid,
                    "prize": {"id": nid, "name": nname, "label": nlabel,
                              "kind": "none", "value": 0},
                    "ts": now,
                }
            k = secrets.randbelow(total_left)
            acc = 0
            for r in rows:
                acc += int(r["left"])
                if k < acc:
                    pick = r
                    break
            con.execute(
                "UPDATE lottery_prizes SET left=left-1 WHERE id=? AND left>0", (int(pick["id"]),)
            )
            cur = con.execute(
                "INSERT INTO lottery_draws(uid,prize_id,prize_name,prize_label,ts,ip) "
                "VALUES(?,?,?,?,?,?)",
                (uid, int(pick["id"]), pick["name"], pick["label"], now, ip or ""),
            )
            did = int(cur.lastrowid)
            out = {
                "ok": True,
                "already": False,
                "uid": uid,
                "prize": _draw_prize_payload(pick),
                "ts": now,
            }
            if pick["kind"] == "credits":
                out["balance"] = _grant_credits(con, uid, int(pick["value"]), now)
            else:
                plan = "vip" if pick["kind"] == "vip" else "svip"
                exp = _grant_vip(con, uid, plan, int(pick["value"]), now, "LOTTERY%d" % did)
                out["vip_until"] = time.strftime("%Y-%m-%d", time.localtime(exp))
            con.execute("COMMIT")
            log("draw uid=%s prize=%s ip=%s" % (uid, pick["label"], ip or "-"))
            _notify_async(uid, pick["name"], out)
            return out
        except Exception:
            try:
                con.execute("ROLLBACK")
            except Exception:
                pass
            raise
    finally:
        con.close()


def _bot_send(uid, text):
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        base = (cfg.get("tg_api_base") or "https://api.telegram.org").rstrip("/")
        tok = cfg.get("bot_token") or ""
        if not tok:
            return
        url = "%s/bot%s/sendMessage" % (base, tok)
        data = json.dumps(
            {"chat_id": uid, "text": text, "disable_web_page_preview": True}
        ).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        log("notify fail uid=%s: %s" % (uid, e))


def _notify_async(uid, name, out):
    def run():
        lines = ["🎉 恭喜！你在「真寻AI 幸运大转盘」抽中了：%s" % name]
        if "balance" in out:
            lines.append("积分已到账，当前余额：%d 分。" % int(out["balance"]))
        if "vip_until" in out:
            lines.append("会员已自动开通，有效期至 %s。" % out["vip_until"])
        lines.append("发送 /quota 查看积分，发送 /vip 查看会员。")
        _bot_send(uid, "\n".join(lines))

    threading.Thread(target=run, daemon=True).start()


# ---------------- HTTP ----------------

class Handler(BaseHTTPRequestHandler):
    server_version = "Lottery/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log("%s %s" % (self.address_string(), fmt % args))

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(n, 8192)) if n > 0 else b"{}"
            d = json.loads(raw.decode("utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        try:
            if path == "/api/info":
                return self._json(200, api_info())
            if path == "/api/health":
                return self._json(200, {"ok": True})
            return self._json(404, {"ok": False, "err": "not found"})
        except Exception as e:
            log("GET %s error: %r" % (path, e))
            return self._json(500, {"ok": False, "err": "服务器开小差了，请稍后再试"})

    def do_POST(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        ip = (self.headers.get("X-Real-IP") or self.client_address[0] or "").strip()
        try:
            if path == "/api/lookup":
                return self._json(200, api_lookup(self._body().get("q")))
            if path == "/api/draw":
                uid = self._body().get("uid")
                if uid is None:
                    return self._json(400, {"ok": False, "err": "缺少 uid"})
                return self._json(200, api_draw(uid, ip))
            return self._json(404, {"ok": False, "err": "not found"})
        except Exception as e:
            log("POST %s error: %r" % (path, e))
            return self._json(500, {"ok": False, "err": "服务器开小差了，请稍后再试"})


def main():
    init_db()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    log("lottery server on %s:%d db=%s" % (HOST, PORT, DB_PATH))
    srv.serve_forever()


if __name__ == "__main__":
    main()
