# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""用户分组（tiers）：一个用户可以同时挂多个组，其中一个是当前生效组（active）。

组决定：可用模型 / 每日次数 / 扣费倍率 / API 速率 / 可建 key 数 / 每积分定价。
默认组 default（id=1）永远存在，没有生效组时回落到它。
"""
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups(
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT UNIQUE NOT NULL,
  models      TEXT DEFAULT '',
  daily_quota INTEGER DEFAULT 0,
  multiplier  REAL DEFAULT 1.0,
  rpm         INTEGER DEFAULT 0,
  max_keys    INTEGER DEFAULT 3,
  price       REAL DEFAULT 0.0,
  note        TEXT DEFAULT '',
  enabled     INTEGER DEFAULT 1,
  created_at  INTEGER
);
CREATE TABLE IF NOT EXISTS user_groups(
  user_id  INTEGER NOT NULL,
  group_id INTEGER NOT NULL,
  exp_at   INTEGER DEFAULT 0,
  active   INTEGER DEFAULT 0,
  added_at INTEGER,
  PRIMARY KEY(user_id, group_id)
);
CREATE TABLE IF NOT EXISTS user_group(
  user_id  INTEGER PRIMARY KEY,
  group_id INTEGER NOT NULL,
  exp_at   INTEGER DEFAULT 0
);
"""

FIELDS = ("models", "daily_quota", "multiplier", "rpm", "max_keys", "price", "note", "enabled")

SHORT = {"models": "models", "quota": "daily_quota", "mult": "multiplier",
         "multiplier": "multiplier", "rpm": "rpm", "keys": "max_keys",
         "max_keys": "max_keys", "price": "price", "note": "note", "enabled": "enabled"}


class Groups:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)
            n = c.execute("SELECT COUNT(*) n FROM groups").fetchone()["n"]
            if not n:
                c.execute(
                    "INSERT INTO groups(name,models,daily_quota,multiplier,rpm,max_keys,price,note,"
                    "enabled,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("default", "", 0, 1.0, 0, 3, 0.0, "默认组：全模型、不限次数", 1, int(time.time())))
            # 老单组绑定表迁移到多组表
            try:
                c.execute("INSERT OR IGNORE INTO user_groups(user_id,group_id,exp_at,active,added_at) "
                          "SELECT user_id,group_id,exp_at,1,? FROM user_group", (int(time.time()),))
            except sqlite3.OperationalError:
                pass

    # ---------- 连接 ----------
    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=15000")
            self._local.c = c
        return c

    @staticmethod
    def _row(r):
        if not r:
            return None
        d = dict(r)
        d["model_list"] = [x.strip() for x in (d.get("models") or "").split(",") if x.strip()]
        return d

    # ---------- 组定义 ----------
    def create(self, name, models="", daily_quota=0, multiplier=1.0, rpm=0,
               max_keys=3, price=0.0, note=""):
        name = (name or "").strip().lower()
        if not name:
            return None, "组名空"
        with self._lock:
            try:
                cur = self.conn().execute(
                    "INSERT INTO groups(name,models,daily_quota,multiplier,rpm,max_keys,price,note,"
                    "enabled,created_at) VALUES(?,?,?,?,?,?,?,?,1,?)",
                    (name, models, int(daily_quota), float(multiplier), int(rpm),
                     int(max_keys), float(price), note, int(time.time())))
            except sqlite3.IntegrityError:
                return None, "组名已存在"
            self.conn().commit()
            return self.get(cur.lastrowid), "OK"

    def get(self, gid):
        return self._row(self.conn().execute("SELECT * FROM groups WHERE id=?", (int(gid),)).fetchone())

    def by_name(self, name):
        return self._row(self.conn().execute(
            "SELECT * FROM groups WHERE name=?", ((name or "").strip().lower(),)).fetchone())

    def all(self, only_enabled=False):
        sql = "SELECT * FROM groups" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY id"
        return [self._row(r) for r in self.conn().execute(sql).fetchall()]

    def default(self):
        g = self.by_name("default")
        if g:
            return g
        cur = self.conn().execute(
            "INSERT INTO groups(name,models,daily_quota,multiplier,rpm,max_keys,price,note,"
            "enabled,created_at) VALUES('default','',0,1.0,0,3,0,'默认组',1,?)",
            (int(time.time()),))
        self.conn().commit()
        return self.get(cur.lastrowid)

    def update(self, gid, **kw):
        sets, vals = [], []
        for k, v in kw.items():
            k = SHORT.get(k, k)
            if k not in FIELDS:
                continue
            if k in ("daily_quota", "rpm", "max_keys", "enabled"):
                v = int(v)
            elif k in ("multiplier", "price"):
                v = float(v)
            elif k == "models" and isinstance(v, (list, tuple)):
                v = ",".join(v)
            sets.append("%s=?" % k)
            vals.append(v)
        if not sets:
            return None
        vals.append(int(gid))
        with self._lock:
            self.conn().execute("UPDATE groups SET %s WHERE id=?" % ",".join(sets), vals)
            self.conn().commit()
        return self.get(gid)

    def delete(self, gid):
        g = self.get(gid)
        if not g or g["name"] == "default":
            return False
        d = self.default()
        with self._lock:
            c = self.conn()
            c.execute("DELETE FROM user_groups WHERE group_id=?", (int(gid),))
            c.execute("INSERT OR IGNORE INTO user_groups(user_id,group_id,exp_at,active,added_at) "
                      "SELECT user_id,?,0,1,? FROM user_group", (d["id"], int(time.time())))
            c.execute("DELETE FROM groups WHERE id=?", (int(gid),))
            c.commit()
        return True

    # ---------- 成员资格 ----------
    def add(self, uid, gid, days=0, active=False):
        exp = int(time.time()) + int(days) * 86400 if days else 0
        with self._lock:
            c = self.conn()
            c.execute(
                "INSERT INTO user_groups(user_id,group_id,exp_at,active,added_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(user_id,group_id) DO UPDATE SET exp_at=?,active=MAX(active,?)",
                (int(uid), int(gid), exp, 1 if active else 0, int(time.time()), exp,
                 1 if active else 0))
            c.commit()
        if active:
            self.set_active(uid, gid)
        return self.group_of(uid)

    def assign(self, uid, gid, days=0):
        """老接口：加组并立刻切到该组。"""
        return self.add(uid, gid, days, active=True)

    def set_active(self, uid, gid):
        if not self.has(uid, gid):
            self.add(uid, gid, 0, active=False)
        with self._lock:
            c = self.conn()
            c.execute("UPDATE user_groups SET active=0 WHERE user_id=?", (int(uid),))
            c.execute("UPDATE user_groups SET active=1 WHERE user_id=? AND group_id=?",
                      (int(uid), int(gid)))
            c.commit()
        return self.group_of(uid)

    def has(self, uid, gid):
        r = self.conn().execute(
            "SELECT * FROM user_groups WHERE user_id=? AND group_id=?",
            (int(uid), int(gid))).fetchone()
        if not r:
            return False
        if r["exp_at"] and r["exp_at"] < int(time.time()):
            return False
        return True

    def remove(self, uid, gid=None):
        with self._lock:
            c = self.conn()
            if gid is None:
                c.execute("DELETE FROM user_groups WHERE user_id=?", (int(uid),))
            else:
                c.execute("DELETE FROM user_groups WHERE user_id=? AND group_id=?",
                          (int(uid), int(gid)))
            c.commit()
        return self.group_of(uid)

    def unassign(self, uid, gid=None):
        return self.remove(uid, gid)

    def memberships(self, uid):
        """该用户所有有效组（含过期过滤），按 active 优先、组 id 升序。"""
        out = []
        for r in self.conn().execute(
                "SELECT * FROM user_groups WHERE user_id=? ORDER BY active DESC, group_id",
                (int(uid),)).fetchall():
            if r["exp_at"] and r["exp_at"] < int(time.time()):
                continue
            g = self.get(r["group_id"])
            if not g or not g["enabled"]:
                continue
            g = dict(g)
            g["exp_at"] = r["exp_at"]
            g["active"] = r["active"]
            out.append(g)
        return out

    def group_of(self, uid):
        r = self.conn().execute(
            "SELECT * FROM user_groups WHERE user_id=? AND active=1", (int(uid),)).fetchone()
        if not r:
            return self.default()
        if r["exp_at"] and r["exp_at"] < int(time.time()):
            return self.default()
        g = self.get(r["group_id"])
        if not g or not g["enabled"]:
            return self.default()
        return g

    def group_for_key(self, uid, gid):
        """key 绑定的组：gid=0 表示跟随用户当前生效组。"""
        if not gid:
            return self.group_of(uid)
        g = self.get(gid)
        if not g or not g["enabled"]:
            return self.group_of(uid)
        return g

    def members(self, gid, limit=100):
        return [dict(x) for x in self.conn().execute(
            "SELECT * FROM user_groups WHERE group_id=? ORDER BY added_at DESC LIMIT ?",
            (int(gid), int(limit))).fetchall()]

    # ---------- 语义快捷 ----------
    def models_of(self, uid, whitelist, gid=None):
        lst = (self.group_for_key(uid, gid) if gid else self.group_of(uid))["model_list"]
        return [m for m in (lst or whitelist) if m in whitelist]

    def daily_quota(self, uid):
        return int(self.group_of(uid)["daily_quota"] or 0)

    def mult_of(self, uid):
        return float(self.group_of(uid)["multiplier"] or 1.0)

    def rpm_of(self, uid):
        return int(self.group_of(uid)["rpm"] or 0)

    def max_keys(self, uid):
        return int(self.group_of(uid)["max_keys"] or 3)

    def text(self, uid):
        g = self.group_of(uid)
        return ("分组：<b>%s</b>\n"
                "模型：%s\n"
                "每日次数：%s\n"
                "扣费倍率：%g×\n"
                "API 速率：%s\n"
                "可建 Key：%d\n"
                "备注：%s" % (
                    g["name"],
                    ", ".join(g["model_list"]) or "全部",
                    g["daily_quota"] or "不限",
                    g["multiplier"],
                    ("%d 次/分" % g["rpm"]) if g["rpm"] else "不限",
                    g["max_keys"],
                    g["note"] or "-"))

    def text_of(self, g):
        return ("<b>%s</b>\n模型：%s\n每日次数：%s\n倍率：%g×\n速率：%s\nKey 上限：%d\n"
                "定价：%g 元/积分\n备注：%s" % (
                    g["name"], ", ".join(g["model_list"]) or "全部",
                    g["daily_quota"] or "不限", g["multiplier"],
                    ("%d 次/分" % g["rpm"]) if g["rpm"] else "不限",
                    g["max_keys"], g["price"], g["note"] or "-"))
