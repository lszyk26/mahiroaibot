#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""工单系统存储层：建表、开单、追加消息、状态流转、分页。

状态机：
    open（待处理） → processing（处理中） → resolved（已解决） → closed（已关闭）
    closed 之后用户不能再追加，只能新开一单。

媒体存 file_id（不落地），media 字段是 JSON 数组：
    [{"t":"photo","fid":"AgAC..."},{"t":"video","fid":"..."},{"t":"doc","fid":"...","name":"a.log"}]
"""
import json
import time

TAGS = [("bug", "功能异常"), ("feature", "功能建议"), ("pay", "充值问题"), ("other", "其他")]
TAG_MAP = dict(TAGS)

PRIORITIES = [("low", "低"), ("normal", "中"), ("high", "高")]
PRIORITY_MAP = dict(PRIORITIES)

STATUS = {"open": "待处理", "processing": "处理中", "resolved": "已解决", "closed": "已关闭"}
STATUS_ORDER = ["open", "processing", "resolved", "closed"]

DDL = """
CREATE TABLE IF NOT EXISTS tickets(
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  uid        INTEGER NOT NULL,
  tag        TEXT,
  priority   TEXT DEFAULT 'normal',
  title      TEXT,
  status     TEXT DEFAULT 'open',
  admin_id   INTEGER,
  note       TEXT,
  created_at INTEGER,
  updated_at INTEGER,
  closed_at  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tk_uid ON tickets(uid, id);
CREATE INDEX IF NOT EXISTS idx_tk_state ON tickets(status, id);
CREATE TABLE IF NOT EXISTS ticket_msgs(
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tid        INTEGER NOT NULL,
  uid        INTEGER,
  role       TEXT,
  body       TEXT,
  media      TEXT,
  created_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tkm_tid ON ticket_msgs(tid, id);
"""


def _media(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return []


class Tickets:
    def __init__(self, store):
        self.store = store
        self.ensure()

    def ensure(self):
        c = self.store.conn()
        c.executescript(DDL)
        # 老库迁移：优先级列（低 / 中 / 高）
        try:
            c.execute("ALTER TABLE tickets ADD COLUMN priority TEXT DEFAULT 'normal'")
        except Exception:
            pass
        c.commit()

    # ------------------------------------------------------------ 写
    def create(self, uid, tag, body, media=None, title="", priority="normal"):
        now = int(time.time())
        c = self.store.conn()
        cur = c.execute(
            "INSERT INTO tickets(uid,tag,priority,title,status,created_at,updated_at) "
            "VALUES(?,?,?,?,'open',?,?)",
            (int(uid), tag or "other", priority or "normal",
             (title or (body or ""))[:80], now, now))
        tid = int(cur.lastrowid)
        c.execute("INSERT INTO ticket_msgs(tid,uid,role,body,media,created_at) VALUES(?,?,?,?,?,?)",
                  (tid, int(uid), "user", body or "", json.dumps(media or [], ensure_ascii=False), now))
        c.commit()
        return tid

    def add_msg(self, tid, uid, role, body="", media=None):
        now = int(time.time())
        c = self.store.conn()
        c.execute("INSERT INTO ticket_msgs(tid,uid,role,body,media,created_at) VALUES(?,?,?,?,?,?)",
                  (int(tid), int(uid or 0), role, body or "",
                   json.dumps(media or [], ensure_ascii=False), now))
        c.execute("UPDATE tickets SET updated_at=? WHERE id=?", (now, int(tid)))
        c.commit()

    def set_status(self, tid, status, admin_id=None, note=None):
        now = int(time.time())
        c = self.store.conn()
        if status == "closed":
            c.execute("UPDATE tickets SET status=?, admin_id=COALESCE(?,admin_id), "
                      "note=COALESCE(?,note), updated_at=?, closed_at=? WHERE id=?",
                      (status, admin_id, note, now, now, int(tid)))
        else:
            c.execute("UPDATE tickets SET status=?, admin_id=COALESCE(?,admin_id), "
                      "note=COALESCE(?,note), updated_at=?, closed_at=NULL WHERE id=?",
                      (status, admin_id, note, now, int(tid)))
        c.commit()

    # ------------------------------------------------------------ 读
    def get(self, tid):
        return self.store.conn().execute("SELECT * FROM tickets WHERE id=?", (int(tid),)).fetchone()

    def msgs(self, tid, limit=200):
        return self.store.conn().execute(
            "SELECT * FROM ticket_msgs WHERE tid=? ORDER BY id LIMIT ?",
            (int(tid), limit)).fetchall()

    def mine(self, uid, limit=8):
        return self.store.conn().execute(
            "SELECT * FROM tickets WHERE uid=? ORDER BY id DESC LIMIT ?",
            (int(uid), limit)).fetchall()

    def active_of(self, uid):
        """用户手上还没关闭的最新一单（用于「继续回复」）。"""
        return self.store.conn().execute(
            "SELECT * FROM tickets WHERE uid=? AND status!='closed' ORDER BY id DESC LIMIT 1",
            (int(uid),)).fetchone()

    def page(self, status="open", page=0, per=6):
        c = self.store.conn()
        if status in ("all", ""):
            rows = c.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT ? OFFSET ?",
                             (per, page * per)).fetchall()
            total = c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
        else:
            rows = c.execute("SELECT * FROM tickets WHERE status=? ORDER BY id DESC LIMIT ? OFFSET ?",
                             (status, per, page * per)).fetchall()
            total = c.execute("SELECT COUNT(*) FROM tickets WHERE status=?", (status,)).fetchone()[0]
        return rows, int(total or 0)

    def counts(self):
        c = self.store.conn()
        out = {}
        for k in STATUS_ORDER:
            out[k] = int(c.execute("SELECT COUNT(*) FROM tickets WHERE status=?", (k,)).fetchone()[0])
        out["all"] = sum(out.values())
        return out

    def media_of(self, row):
        return _media(row["media"] if row is not None else None)


def tag_name(tag):
    return TAG_MAP.get(tag or "", tag or "其他")


def status_name(st):
    return STATUS.get(st or "", st or "待处理")


def priority_name(p):
    return PRIORITY_MAP.get(p or "", "中")
