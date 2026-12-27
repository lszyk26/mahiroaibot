# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""SQLite 存储层：用户/额度/兑换码/会话历史/用量。"""
import os
import random
import sqlite3
import threading
import time
from contextlib import contextmanager

import timebase as tb

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id    INTEGER PRIMARY KEY,
  username   TEXT,
  first_name TEXT,
  credits    INTEGER DEFAULT 0,
  banned     INTEGER DEFAULT 0,
  created_at INTEGER,
  last_seen  INTEGER,
  debt       INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS checkin(
  user_id INTEGER NOT NULL, day TEXT NOT NULL, ts INTEGER NOT NULL,
  streak INTEGER NOT NULL DEFAULT 1, reward INTEGER NOT NULL DEFAULT 0,
  bonus INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id, day)
);
CREATE TABLE IF NOT EXISTS daily(
  user_id INTEGER, day TEXT, used INTEGER DEFAULT 0, tokens_in INTEGER DEFAULT 0,
  tokens_out INTEGER DEFAULT 0, PRIMARY KEY(user_id, day)
);
CREATE TABLE IF NOT EXISTS chats(
  chat_id INTEGER PRIMARY KEY, model TEXT, sys_override TEXT, think TEXT
);
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, role TEXT, content TEXT,
  ts INTEGER
);
CREATE INDEX IF NOT EXISTS idx_hist_chat ON history(chat_id, id);
CREATE TABLE IF NOT EXISTS redeem(
  code TEXT PRIMARY KEY, credits INTEGER, used_by INTEGER, used_at INTEGER,
  created_at INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS orders(
  out_trade_no TEXT PRIMARY KEY, uid INTEGER, credits INTEGER, money REAL,
  pay_type TEXT, status TEXT DEFAULT 'pending', trade_no TEXT,
  created_at INTEGER, paid_at INTEGER
);
CREATE TABLE IF NOT EXISTS usage_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, chat_id INTEGER, model TEXT,
  tokens_in INTEGER, tokens_out INTEGER, ts INTEGER
);
CREATE TABLE IF NOT EXISTS credit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  delta   INTEGER NOT NULL,
  reason  TEXT,
  actor   INTEGER,
  balance INTEGER,
  ts      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_credlog_uid ON credit_log(user_id, id);
CREATE TABLE IF NOT EXISTS invite_code(
  uid        INTEGER PRIMARY KEY,
  code       TEXT UNIQUE NOT NULL,
  uses       INTEGER DEFAULT 0,
  created_at INTEGER,
  rebuilt_at INTEGER
);
CREATE TABLE IF NOT EXISTS invite_rel(
  invitee   INTEGER PRIMARY KEY,
  inviter   INTEGER NOT NULL,
  code      TEXT,
  bound_at  INTEGER,
  ip        TEXT,
  fp        TEXT,
  status    TEXT DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS idx_invrel_inviter ON invite_rel(inviter, status);
CREATE TABLE IF NOT EXISTS invite_reward(
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  inviter   INTEGER NOT NULL,
  invitee   INTEGER NOT NULL,
  kind      TEXT,
  base      INTEGER,
  rate      REAL,
  delta     INTEGER,
  order_no  TEXT,
  state     TEXT DEFAULT 'locked',
  settle_at INTEGER,
  ts        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_invrwd_inviter ON invite_reward(inviter, id);
CREATE INDEX IF NOT EXISTS idx_invrwd_invitee ON invite_reward(invitee, id);
CREATE INDEX IF NOT EXISTS idx_invrwd_state ON invite_reward(state, settle_at);
CREATE TABLE IF NOT EXISTS invite_stat(
  uid           INTEGER PRIMARY KEY,
  total_invited INTEGER DEFAULT 0,
  valid_invited INTEGER DEFAULT 0,
  total_reward  INTEGER DEFAULT 0,
  pay_reward    INTEGER DEFAULT 0,
  usage_reward  INTEGER DEFAULT 0,
  team_reward   INTEGER DEFAULT 0,
  level         INTEGER DEFAULT 0,
  updated_at    INTEGER
);
CREATE TABLE IF NOT EXISTS invite_jackpot(
  uid    INTEGER NOT NULL,
  tier   INTEGER NOT NULL,
  amount INTEGER,
  ts     INTEGER,
  PRIMARY KEY(uid, tier)
);
CREATE TABLE IF NOT EXISTS cast_log(
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  scope      TEXT,
  kind       TEXT DEFAULT 'text',
  body       TEXT,
  file_id    TEXT,
  total      INTEGER DEFAULT 0,
  offset     INTEGER DEFAULT 0,
  ok         INTEGER DEFAULT 0,
  fail       INTEGER DEFAULT 0,
  state      TEXT DEFAULT 'pending',
  actor      INTEGER,
  created_at INTEGER,
  updated_at INTEGER,
  finished_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_cast_state ON cast_log(state, id);
CREATE TABLE IF NOT EXISTS cast_fail(
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  cast_id INTEGER NOT NULL,
  uid     INTEGER,
  err     TEXT,
  ts      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_castfail_cast ON cast_fail(cast_id, id);
CREATE TABLE IF NOT EXISTS channel_bonus(
  uid     INTEGER PRIMARY KEY,
  channel TEXT,
  bonus   INTEGER,
  mode    TEXT,
  ts      INTEGER,
  revoked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS channel_skip(
  uid     INTEGER PRIMARY KEY,
  ts      INTEGER
);
CREATE TABLE IF NOT EXISTS modes(
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL,
  intro       TEXT,
  prompt      TEXT,
  price_type  TEXT DEFAULT 'free',
  price_value REAL DEFAULT 0,
  enabled     INTEGER DEFAULT 0,
  sort        INTEGER DEFAULT 0,
  used        INTEGER DEFAULT 0,
  created_at  INTEGER,
  updated_at  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_modes_on ON modes(enabled, sort, id);
CREATE TABLE IF NOT EXISTS model_probe(
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  channel  TEXT,
  model    TEXT,
  upstream TEXT,
  ok       INTEGER,
  http     INTEGER,
  ms       INTEGER,
  err      TEXT,
  sample   TEXT,
  ts       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_probe ON model_probe(channel, model, id);
CREATE TABLE IF NOT EXISTS billing_log(
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id  INTEGER,
  chat_id  INTEGER,
  channel  TEXT,
  model    TEXT,
  mode     TEXT,
  tin      INTEGER,
  tout     INTEGER,
  hit      INTEGER,
  miss     INTEGER,
  cost     REAL,
  charged  INTEGER,
  detail   TEXT,
  ts       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_bill_uid ON billing_log(user_id, id);
CREATE INDEX IF NOT EXISTS idx_bill_model ON billing_log(model, id);
CREATE TABLE IF NOT EXISTS mode_notice(
  chat_id INTEGER NOT NULL,
  mode_id INTEGER NOT NULL,
  ts      INTEGER,
  PRIMARY KEY(chat_id, mode_id)
);
CREATE TABLE IF NOT EXISTS vip_subs(
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id      INTEGER NOT NULL,
  plan         TEXT NOT NULL,
  started_at   INTEGER NOT NULL,
  expires_at   INTEGER NOT NULL,
  auto_renew   INTEGER DEFAULT 0,
  order_no     TEXT DEFAULT '',
  status       TEXT DEFAULT 'active',
  overdue_at   INTEGER DEFAULT 0,
  breach_until INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_vip_subs_uid ON vip_subs(user_id);
CREATE TABLE IF NOT EXISTS vip_usage(
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  ts      INTEGER NOT NULL,
  cost    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vip_usage_uid ON vip_usage(user_id, ts);
CREATE TABLE IF NOT EXISTS vip_coupon_use(
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  code     TEXT NOT NULL,
  user_id  INTEGER NOT NULL,
  order_no TEXT DEFAULT '',
  ts       INTEGER NOT NULL,
  UNIQUE(code, user_id)
);
CREATE TABLE IF NOT EXISTS vip_coupon_hold(
  user_id INTEGER PRIMARY KEY,
  code    TEXT NOT NULL,
  ts      INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)
            # 老库迁移：thinking 档位列
            try:
                c.execute("ALTER TABLE chats ADD COLUMN think TEXT")
            except sqlite3.OperationalError:
                pass
            # 上一轮的话题标签 + 实际用过的预填充（「继续」这类词靠它继承）
            # 自动续写开关（on/off），按会话存
            try:
                c.execute("ALTER TABLE chats ADD COLUMN cont TEXT")
            except sqlite3.OperationalError:
                pass
            for _col in ("last_tag", "last_pf"):
                try:
                    c.execute("ALTER TABLE chats ADD COLUMN %s TEXT" % _col)
                except sqlite3.OperationalError:
                    pass
            # 渠道（wb / official）：按会话存，跟模型一样可以单独切
            try:
                c.execute("ALTER TABLE chats ADD COLUMN channel TEXT")
            except sqlite3.OperationalError:
                pass
            # 按 token 计费的渠道会出现 0.3 分这种零头，整数余额放不下，
            # 单独留一列存小数累计，攒够 1 分再扣，不四舍五入吞钱。
            try:
                c.execute("ALTER TABLE users ADD COLUMN frac REAL DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 欠款：入口预检低估/工具轮次超预期时，spend_ex/spend_frac 只扣得起的
            # 整数，差额落在这里，充值/签到/邀请到账时先抵扣，避免欠费追不回来。
            try:
                c.execute("ALTER TABLE users ADD COLUMN debt INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 旧 frac 里可能攒了 >=1 的未付整数（旧 spend_frac 余额不足时不扣），
            # 迁到 debt，frac 只保留 <1 的小数零头。
            try:
                c.execute("UPDATE users SET debt=debt+CAST(frac AS INTEGER), "
                          "frac=frac-CAST(frac AS INTEGER) WHERE frac>=1")
            except sqlite3.OperationalError:
                pass
            # 退频道扣回标记：0 未扣，1 已扣（同一次奖励只扣一次）
            try:
                c.execute("ALTER TABLE channel_bonus ADD COLUMN revoked INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 用量明细：缓存命中/未命中、渠道、实扣分（对账用）
            _cols = {r[1] for r in c.execute("PRAGMA table_info(usage_log)").fetchall()}
            for _col, _typ in (("cache_hit", "INTEGER"), ("cache_miss", "INTEGER"),
                               ("channel", "TEXT"), ("cost", "REAL")):
                if _col not in _cols:
                    try:
                        c.execute("ALTER TABLE usage_log ADD COLUMN %s %s" % (_col, _typ))
                    except sqlite3.OperationalError:
                        pass
            # 当前启用的模式（0 = 未启用，走默认内核）
            try:
                c.execute("ALTER TABLE chats ADD COLUMN mode_id INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 群发不可达标记：1 = 从没给聊天机器人发过消息 / 拉黑过（chat not found 之类）
            try:
                c.execute("ALTER TABLE users ADD COLUMN cast_dead INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 新手引导是否已看过：0 = 还没看过（首次 /start 走引导页）
            # ALTER 成功的那一次顺手把老用户全标成 1：只有真新人才看引导，
            # 已经在用的人不会突然被塞一页教程。
            try:
                c.execute("ALTER TABLE users ADD COLUMN onboarded INTEGER DEFAULT 0")
                c.execute("UPDATE users SET onboarded=1")
            except sqlite3.OperationalError:
                pass
            # 主菜单显示样式：NULL=还没选过，0=全部显示，1=折叠成一个按钮
            try:
                c.execute("ALTER TABLE chats ADD COLUMN menu_fold INTEGER")
            except sqlite3.OperationalError:
                pass
            # 会员订单：plan 非空 = 这张单买的是 VIP 套餐（不是积分）
            for _col, _typ in (("plan", "TEXT DEFAULT ''"), ("days", "INTEGER DEFAULT 0"),
                               ("auto_renew", "INTEGER DEFAULT 0")):
                try:
                    c.execute("ALTER TABLE orders ADD COLUMN %s %s" % (_col, _typ))
                except sqlite3.OperationalError:
                    pass
            for _col, _typ in (("overdue_at", "INTEGER DEFAULT 0"),
                               ("breach_until", "INTEGER DEFAULT 0")):
                try:
                    c.execute("ALTER TABLE vip_subs ADD COLUMN %s %s" % (_col, _typ))
                except sqlite3.OperationalError:
                    pass
            try:
                c.execute("ALTER TABLE orders ADD COLUMN coupon TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass

    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self._local.c = c
        return c

    @contextmanager
    def _txn(self):
        """写事务边界：BEGIN IMMEDIATE … COMMIT，异常整体 ROLLBACK。

        连接是 isolation_level=None（autocommit），不加事务时「先改订单状态、
        再写积分」这类多语句操作中途失败会留下半截状态：订单已 paid 但积分没到账，
        而幂等判断读到 paid 又让平台重试永远返回 False。入账全部收口到这里；
        聊天端 / 管理端是两个进程、各一个 Store 实例，跨进程靠 SQLite 写锁串行化。
        已在外层事务里就复用（SQLite 不支持嵌套 BEGIN）。
        """
        c = self.conn()
        if c.in_transaction:
            yield c
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    # ---------- users ----------
    def touch_user(self, uid, username=None, first_name=None):
        now = int(time.time())
        c = self.conn()
        c.execute(
            "INSERT INTO users(user_id,username,first_name,created_at,last_seen) "
            "VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "username=COALESCE(excluded.username,users.username),"
            "first_name=COALESCE(excluded.first_name,users.first_name),last_seen=excluded.last_seen,"
            "cast_dead=0",
            (uid, username, first_name, now, now),
        )
        return self.get_user(uid)

    def get_user(self, uid):
        r = self.conn().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        return dict(r) if r else None

    def register_user(self, uid, username=None, first_name=None, gift=0):
        """原子建号：只有真正插入成功的那一次返回 True，避免多实例/并发重复发新人礼。"""
        now = int(time.time())
        gift = int(round(float(gift or 0)))
        with self._lock, self._txn() as c:
            cur = c.execute(
                "INSERT INTO users(user_id,username,first_name,created_at,last_seen,credits) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO NOTHING",
                (uid, username, first_name, now, now, 0),
            )
            created = (cur.rowcount == 1)
            c.execute(
                "UPDATE users SET username=COALESCE(?,username),first_name=COALESCE(?,first_name),"
                "last_seen=? WHERE user_id=?", (username, first_name, now, uid),
            )
            if created and gift:
                self._add_credits_locked(c, uid, gift, "signup", None)
            return created

    def is_banned(self, uid):
        u = self.get_user(uid)
        return bool(u and u["banned"])

    def is_onboarded(self, uid):
        u = self.get_user(uid)
        return bool(u and u.get("onboarded"))

    def set_onboarded(self, uid):
        self.conn().execute("UPDATE users SET onboarded=1 WHERE user_id=?", (int(uid),))

    def set_banned(self, uid, v):
        self.conn().execute("UPDATE users SET banned=? WHERE user_id=?", (1 if v else 0, uid))

    def _log_credit(self, c, uid, delta, reason, actor=None, balance=None):
        """积分流水：任何一次余额变动都必须落一条，禁止空中加减。"""
        c.execute(
            "INSERT INTO credit_log(user_id,delta,reason,actor,balance,ts) VALUES(?,?,?,?,?,?)",
            (int(uid), int(delta), reason, actor, balance, int(time.time())))

    def _add_credits_locked(self, c, uid, n, reason="manual", actor=None):
        """同一连接内加积分：先抵扣欠款，余额只增加净额；返回可用余额。

        欠款（users.debt）是 spend_ex/spend_frac 只扣得起的整数后留下的差额。
        充值/签到/邀请/兑换都从这里走，保证旧欠费在到账时自动抵扣，而不是
        只记在 billing_log.detail 里永远收不回来。
        """
        n = int(round(float(n or 0)))
        uid = int(uid)
        c.execute("INSERT INTO users(user_id,created_at) VALUES(?,?) "
                  "ON CONFLICT(user_id) DO NOTHING", (uid, int(time.time())))
        r = c.execute("SELECT credits, debt FROM users WHERE user_id=?", (uid,)).fetchone()
        credits = int(r["credits"] or 0) if r else 0
        debt = max(0, int(r["debt"] or 0)) if r else 0
        paid = min(debt, max(0, n)) if n > 0 else 0
        credits += n - paid
        debt -= paid
        c.execute("UPDATE users SET credits=?, debt=? WHERE user_id=?",
                  (credits, debt, uid))
        self._log_credit(c, uid, n, reason, actor, credits)
        if paid:
            self._log_credit(c, uid, -paid, (reason or "credit") + ":debt", actor, credits)
        return max(0, credits - debt)

    def add_credits(self, uid, n, reason="manual", actor=None):
        """加积分：读-改-写在同一个写事务里，避免和另一进程的 spend_ex 互相覆盖。"""
        n = int(round(float(n or 0)))
        with self._lock, self._txn() as c:
            return self._add_credits_locked(c, uid, n, reason, actor)

    # ---------- 频道奖励（一人一次，幂等） ----------
    def has_channel_bonus(self, uid, channel=""):
        c = self.conn()
        if channel:
            r = c.execute("SELECT 1 FROM channel_bonus WHERE uid=? AND channel=?",
                          (uid, channel)).fetchone()
        else:
            r = c.execute("SELECT 1 FROM channel_bonus WHERE uid=?", (uid,)).fetchone()
        return bool(r)

    def mark_channel_bonus(self, uid, channel, bonus, mode=""):
        """原子占位：抢到返回 True，重复调用返回 False。发分前必须先拿到这个锁。"""
        with self._lock:
            try:
                self.conn().execute(
                    "INSERT INTO channel_bonus(uid,channel,bonus,mode,ts) VALUES(?,?,?,?,?)",
                    (uid, channel, int(bonus), mode, int(time.time())))
                return True
            except sqlite3.IntegrityError:
                return False

    def revoke_channel_bonus(self, uid, channel=""):
        """退出频道：把已领记录翻成 revoked=1，只有第一次能翻成功，防重复扣分。"""
        with self._lock:
            c = self.conn()
            if channel:
                r = c.execute(
                    "UPDATE channel_bonus SET revoked=1 "
                    "WHERE uid=? AND channel=? AND COALESCE(revoked,0)=0", (uid, channel))
            else:
                r = c.execute(
                    "UPDATE channel_bonus SET revoked=1 "
                    "WHERE uid=? AND COALESCE(revoked,0)=0", (uid,))
            return r.rowcount > 0

    def channel_bonus_count(self, channel=""):
        c = self.conn()
        if channel:
            return c.execute("SELECT COUNT(*) FROM channel_bonus WHERE channel=?",
                             (channel,)).fetchone()[0]
        return c.execute("SELECT COUNT(*) FROM channel_bonus").fetchone()[0]

    # ---------- 频道门槛跳过（新用户可以选择不加入频道，直接跳过） ----------
    def has_channel_skip(self, uid):
        r = self.conn().execute("SELECT 1 FROM channel_skip WHERE uid=?",
                                (int(uid),)).fetchone()
        return bool(r)

    def mark_channel_skip(self, uid):
        """记一笔「这个用户点了跳过」，之后不再拿频道门槛拦他。幂等。"""
        with self._lock:
            self.conn().execute(
                "INSERT OR IGNORE INTO channel_skip(uid,ts) VALUES(?,?)",
                (int(uid), int(time.time())))
        return True

    # ---------- 群发可达性 ----------
    def mark_cast_dead(self, uid, dead=1):
        self.conn().execute("UPDATE users SET cast_dead=? WHERE user_id=?",
                            (1 if dead else 0, int(uid)))

    def cast_dead_count(self):
        return int(self.conn().execute(
            "SELECT COUNT(*) FROM users WHERE COALESCE(cast_dead,0)=1").fetchone()[0])

    def cast_dead_ids(self):
        return [int(r[0]) for r in self.conn().execute(
            "SELECT user_id FROM users WHERE COALESCE(cast_dead,0)=1").fetchall()]

    def credit_history(self, uid, limit=50):
        rows = self.conn().execute(
            "SELECT * FROM credit_log WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit)).fetchall()
        return [dict(x) for x in rows]

    # ---------- 签到 ----------
    @staticmethod
    def cn_day(offset=0):
        """北京时间的日期字符串（唯一口径，见 timebase）。

        服务器跑 UTC：签到、日额度、邀请日上限、统计都必须按北京时间切日，
        否则同一个「今天」会出现两个日期（00:00-08:00 被算进前一天）。
        """
        return tb.cn_day(offset)

    def checkin(self, uid, reward=15, bonus=15, cycle=7):
        """签到一次。

        返回 dict：
          ok      这次是否签到成功
          why     done / already
          day     北京时间的今天
          streak  连续天数
          reward  基础积分
          bonus   连签奖励
          total   本次总得
          balance 签到后余额
          next_in 距离下一次连签奖励还差几天（0 = 今天刚拿）
        """
        day = self.cn_day(0)
        yday = self.cn_day(-1)
        reward = int(reward)
        bonus = int(bonus)
        cycle = int(cycle or 0)
        with self._lock, self._txn() as c:
            got = c.execute("SELECT streak FROM checkin WHERE user_id=? AND day=?",
                            (int(uid), day)).fetchone()
            if got:
                row = c.execute(
                    "SELECT streak FROM checkin WHERE user_id=? ORDER BY day DESC LIMIT 1",
                    (int(uid),)).fetchone()
                streak = int(row["streak"]) if row else int(got["streak"])
                left = (cycle - streak % cycle) if cycle else 0
                u = c.execute("SELECT credits FROM users WHERE user_id=?",
                              (int(uid),)).fetchone()
                return {"ok": False, "why": "already", "day": day, "streak": streak,
                        "reward": 0, "bonus": 0, "total": 0,
                        "balance": int(u["credits"]) if u else 0,
                        "next_in": left}
            prev = c.execute("SELECT streak FROM checkin WHERE user_id=? AND day=?",
                             (int(uid), yday)).fetchone()
            streak = (int(prev["streak"]) + 1) if prev else 1
            bonus_got = bonus if (cycle and streak % cycle == 0) else 0
            total = reward + bonus_got
            now = int(time.time())
            c.execute("INSERT INTO checkin(user_id,day,ts,streak,reward,bonus) "
                      "VALUES(?,?,?,?,?,?)",
                      (int(uid), day, now, streak, reward, bonus_got))
            bal = self._add_credits_locked(c, int(uid), total, "checkin", None)
        left = (cycle - streak % cycle) if cycle else 0
        return {"ok": True, "why": "done", "day": day, "streak": streak,
                "reward": reward, "bonus": bonus_got, "total": total,
                "balance": bal, "next_in": left}

    def checkin_stat(self, uid):
        """签到状态：今天签没签、连了几天、一共签了多少次。"""
        day = self.cn_day(0)
        yday = self.cn_day(-1)
        c = self.conn()
        today = c.execute("SELECT streak, reward, bonus FROM checkin WHERE user_id=? AND day=?",
                          (int(uid), day)).fetchone()
        yest = c.execute("SELECT streak FROM checkin WHERE user_id=? AND day=?",
                         (int(uid), yday)).fetchone()
        tot = c.execute("SELECT COUNT(*) n, COALESCE(SUM(reward+bonus),0) s "
                        "FROM checkin WHERE user_id=?", (int(uid),)).fetchone()
        if today:
            streak = int(today["streak"])
        elif yest:
            streak = int(yest["streak"])          # 昨天签了，今天还没签，连签继续算
        else:
            streak = 0
        return {"day": day, "signed": bool(today), "streak": streak,
                "total_days": int(tot["n"]) if tot else 0,
                "total_credits": int(tot["s"]) if tot else 0}

    # ---------- quota ----------
    def daily_used(self, uid, day=None):
        day = day or tb.cn_day()
        r = self.conn().execute("SELECT used FROM daily WHERE user_id=? AND day=?", (uid, day)).fetchone()
        return r["used"] if r else 0

    def charge(self, uid, cost=1, free_daily=100):
        """先扣当日免费额度，再扣 credits。返回 (ok, mode, remaining)。"""
        with self._lock, self._txn() as c:
            day = tb.cn_day()
            used = self.daily_used(uid, day)
            if used + cost <= free_daily:
                c.execute(
                    "INSERT INTO daily(user_id,day,used) VALUES(?,?,?) ON CONFLICT(user_id,day) "
                    "DO UPDATE SET used=used+?", (uid, day, cost, cost))
                return True, "free", free_daily - used - cost
            u = self.get_user(uid) or {"credits": 0}
            if u["credits"] >= cost:
                c.execute("UPDATE users SET credits=credits-? WHERE user_id=?", (cost, uid))
                c.execute(
                    "INSERT INTO daily(user_id,day,used) VALUES(?,?,?) ON CONFLICT(user_id,day) "
                    "DO UPDATE SET used=used+?", (uid, day, cost, cost))
                self._log_credit(c, uid, -cost, "chat", None, int(u["credits"]) - cost)
                return True, "credit", u["credits"] - cost
            return False, "none", 0

    def bump_daily(self, uid, n=1):
        """按次数记当日用量：每日上限算的是「次数」，不是扣的积分。"""
        day = tb.cn_day()
        with self._lock:
            c = self.conn()
            c.execute("INSERT INTO daily(user_id,day,used) VALUES(?,?,?) "
                      "ON CONFLICT(user_id,day) DO UPDATE SET used=used+?",
                      (int(uid), day, int(n), int(n)))
            c.commit()

    def reset_daily(self, uid, day=None):
        day = day or tb.cn_day()
        with self._lock:
            self.conn().execute("UPDATE daily SET used=0 WHERE user_id=? AND day=?", (int(uid), day))
            self.conn().commit()

    def add_tokens(self, uid, tin, tout):
        day = tb.cn_day()
        self.conn().execute(
            "INSERT INTO daily(user_id,day,used,tokens_in,tokens_out) VALUES(?,?,0,?,?) "
            "ON CONFLICT(user_id,day) DO UPDATE SET tokens_in=tokens_in+?,tokens_out=tokens_out+?",
            (uid, day, tin, tout, tin, tout))

    def log_usage(self, uid, chat_id, model, tin, tout,
                  cache_hit=0, cache_miss=0, channel="", cost=0.0):
        self.conn().execute(
            "INSERT INTO usage_log(user_id,chat_id,model,tokens_in,tokens_out,"
            "cache_hit,cache_miss,channel,cost,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, chat_id, model, tin, tout, int(cache_hit or 0), int(cache_miss or 0),
             channel or "", float(cost or 0), int(time.time())))

    # ---------- 模型探测 / 计费流水 ----------
    def probe_save(self, channel, model, upstream, ok, http, ms, err="", sample=""):
        cur = self.conn().execute(
            "INSERT INTO model_probe(channel,model,upstream,ok,http,ms,err,sample,ts) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (channel, model, upstream, 1 if ok else 0, int(http or 0), int(ms or 0),
             (err or "")[:300], (sample or "")[:300], int(time.time())))
        self.conn().commit()
        return cur.lastrowid

    def probe_last(self, channel, model=None):
        if model:
            r = self.conn().execute(
                "SELECT * FROM model_probe WHERE channel=? AND model=? ORDER BY id DESC LIMIT 1",
                (channel, model)).fetchone()
        else:
            r = self.conn().execute(
                "SELECT * FROM model_probe WHERE channel=? ORDER BY id DESC LIMIT 1",
                (channel,)).fetchone()
        return dict(r) if r else None

    def probe_recent(self, channel, model=None, limit=10):
        if model:
            rows = self.conn().execute(
                "SELECT * FROM model_probe WHERE channel=? AND model=? ORDER BY id DESC LIMIT ?",
                (channel, model, int(limit))).fetchall()
        else:
            rows = self.conn().execute(
                "SELECT * FROM model_probe WHERE channel=? ORDER BY id DESC LIMIT ?",
                (channel, int(limit))).fetchall()
        return [dict(x) for x in rows]

    def bill_log(self, uid, chat_id, channel, model, mode, tin, tout,
                 hit, miss, cost, charged, detail=None):
        import json as _json
        self.conn().execute(
            "INSERT INTO billing_log(user_id,chat_id,channel,model,mode,tin,tout,"
            "hit,miss,cost,charged,detail,ts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (int(uid or 0), int(chat_id or 0), channel or "", model or "",
             mode or "", int(tin or 0), int(tout or 0), int(hit or 0), int(miss or 0),
             float(cost or 0), int(charged or 0),
             _json.dumps(detail or {}, ensure_ascii=False)[:2000], int(time.time())))
        self.conn().commit()

    def bill_stats(self, model=None, since=0):
        sql = ("SELECT COUNT(*) n, COALESCE(SUM(charged),0) charged, "
               "COALESCE(SUM(tin),0) tin, COALESCE(SUM(tout),0) tout, "
               "COALESCE(SUM(hit),0) hit, COALESCE(SUM(miss),0) miss "
               "FROM billing_log WHERE ts>=?")
        args = [int(since or 0)]
        if model:
            sql += " AND model=?"
            args.append(model)
        r = self.conn().execute(sql, args).fetchone()
        return dict(r) if r else {}

    # ---------- chat state ----------
    def chat_state(self, chat_id):
        r = self.conn().execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
        return dict(r) if r else {"chat_id": chat_id, "model": None, "sys_override": None}

    def set_model(self, chat_id, model):
        self.conn().execute(
            "INSERT INTO chats(chat_id,model) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET model=?",
            (chat_id, model, model))

    def set_channel(self, chat_id, key):
        self.conn().execute(
            "INSERT INTO chats(chat_id,channel) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET channel=?",
            (chat_id, key, key))

    def channel_of(self, chat_id):
        r = self.conn().execute("SELECT channel FROM chats WHERE chat_id=?",
                                (chat_id,)).fetchone()
        return (r["channel"] if r and r["channel"] else None)

    def frac_of(self, uid):
        r = self.conn().execute("SELECT frac FROM users WHERE user_id=?", (uid,)).fetchone()
        return float(r["frac"]) if r and r["frac"] is not None else 0.0

    def spend_frac(self, uid, cost, reason="spend"):
        """按 token 计费的扣费：小数零头留到下次，攒够 1 分才真扣。

        余额不够时只扣得起的整数，剩下的继续留在 frac 里（不静默吞差），
        返回 (本次真扣的整数积分, 剩余零头)。
        """
        cost = max(0.0, float(cost or 0))
        with self._lock:
            c = self.conn()
            try:
                c.execute("BEGIN IMMEDIATE")
                c.execute("INSERT INTO users(user_id,created_at) VALUES(?,?) "
                          "ON CONFLICT(user_id) DO NOTHING", (uid, int(time.time())))
                r = c.execute("SELECT frac, credits, debt FROM users WHERE user_id=?",
                              (uid,)).fetchone()
                old = float(r["frac"]) if r and r["frac"] is not None else 0.0
                have = int(r["credits"] or 0) if r else 0
                debt = max(0, int(r["debt"] or 0)) if r else 0
                frac = old + cost
                pay = int(frac)
                charged = min(pay, max(0, have))
                short = pay - charged
                frac -= pay
                credits = have - charged
                debt += short
                c.execute("UPDATE users SET frac=?, credits=?, debt=? WHERE user_id=?",
                          (frac, credits, debt, uid))
                if charged:
                    self._log_credit(c, uid, -charged, reason, None, credits)
                c.execute("COMMIT")
                return charged, frac, short
            except Exception:
                try:
                    c.execute("ROLLBACK")
                except Exception:
                    pass
                raise

    def set_think(self, chat_id, level):
        self.conn().execute(
            "INSERT INTO chats(chat_id,think) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET think=?",
            (chat_id, level, level))

    def set_cont(self, chat_id, val):
        val = "on" if (val is True or str(val).lower() in ("on", "1", "true", "yes")) else "off"
        self.conn().execute(
            "INSERT INTO chats(chat_id,cont) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET cont=?", (chat_id, val, val))

    def get_cont(self, chat_id):
        r = self.conn().execute("SELECT cont FROM chats WHERE chat_id=?",
                                (chat_id,)).fetchone()
        return (r["cont"] if r else None)

    # ---------- 主菜单显示样式：None=没选过 / 0=全部显示 / 1=折叠成一个按钮 ----------
    def set_menu_fold(self, chat_id, val):
        v = 1 if int(val or 0) else 0
        self.conn().execute(
            "INSERT INTO chats(chat_id,menu_fold) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET menu_fold=?",
            (int(chat_id), v, v))

    def get_menu_fold(self, chat_id):
        try:
            r = self.conn().execute("SELECT menu_fold FROM chats WHERE chat_id=?",
                                    (int(chat_id),)).fetchone()
        except Exception:
            return None
        if not r or r["menu_fold"] is None:
            return None
        return 1 if int(r["menu_fold"]) else 0

    # ---------- 模式（系统提示词预设） ----------
    MODE_FIELDS = ("name", "intro", "prompt", "price_type", "price_value", "enabled", "sort")

    def modes(self, only_on=False, limit=50, offset=0):
        sql = "SELECT * FROM modes"
        if only_on:
            sql += " WHERE enabled=1"
        sql += " ORDER BY sort ASC, id ASC LIMIT ? OFFSET ?"
        return [dict(x) for x in self.conn().execute(sql, (int(limit), int(offset))).fetchall()]

    def mode_count(self, only_on=False):
        sql = "SELECT COUNT(*) FROM modes" + (" WHERE enabled=1" if only_on else "")
        return int(self.conn().execute(sql).fetchone()[0])

    def mode_get(self, mid):
        r = self.conn().execute("SELECT * FROM modes WHERE id=?", (int(mid or 0),)).fetchone()
        return dict(r) if r else None

    def mode_add(self, name, intro="", prompt="", price_type="free", price_value=0,
                 enabled=0, sort=0):
        now = int(time.time())
        cur = self.conn().execute(
            "INSERT INTO modes(name,intro,prompt,price_type,price_value,enabled,sort,"
            "used,created_at,updated_at) VALUES(?,?,?,?,?,?,?,0,?,?)",
            (str(name)[:40], intro or "", prompt or "", price_type or "free",
             float(price_value or 0), 1 if enabled else 0, int(sort or 0), now, now))
        return int(cur.lastrowid)

    def mode_update(self, mid, **kw):
        sets, vals = [], []
        for k in self.MODE_FIELDS:
            if k in kw:
                v = kw[k]
                if k == "price_value":
                    v = float(v or 0)
                elif k == "enabled":
                    v = 1 if v else 0
                elif k == "sort":
                    v = int(v or 0)
                sets.append("%s=?" % k)
                vals.append(v)
        if not sets:
            return False
        sets.append("updated_at=?")
        vals.append(int(time.time()))
        vals.append(int(mid))
        self.conn().execute("UPDATE modes SET %s WHERE id=?" % ",".join(sets), vals)
        return True

    def mode_delete(self, mid):
        mid = int(mid or 0)
        self.conn().execute("DELETE FROM modes WHERE id=?", (mid,))
        self.conn().execute("UPDATE chats SET mode_id=0 WHERE mode_id=?", (mid,))

    def mode_bump(self, mid):
        self.conn().execute("UPDATE modes SET used=COALESCE(used,0)+1 WHERE id=?", (int(mid),))

    def set_mode(self, chat_id, mid):
        mid = int(mid or 0)
        self.conn().execute(
            "INSERT INTO chats(chat_id,mode_id) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET mode_id=?",
            (chat_id, mid, mid))

    # ---------- 模式附加费提醒：每会话每模式只提醒一次 ----------
    def mode_notice_taken(self, chat_id, mode_id):
        """这个会话是否已经为这个模式播报过附加费。"""
        try:
            r = self.conn().execute(
                "SELECT 1 FROM mode_notice WHERE chat_id=? AND mode_id=?",
                (int(chat_id), int(mode_id or 0))).fetchone()
            return bool(r)
        except Exception:
            return False

    def mode_notice_take(self, chat_id, mode_id):
        """标记已提醒，返回 True 表示本次是第一次（调用方据此决定要不要播报）。"""
        try:
            cur = self.conn().execute(
                "INSERT OR IGNORE INTO mode_notice(chat_id,mode_id,ts) VALUES(?,?,?)",
                (int(chat_id), int(mode_id or 0), int(time.time())))
            return cur.rowcount > 0
        except Exception:
            return True

    def mode_notice_reset(self, chat_id, mode_id=None):
        """重新进入/关闭模式时清记录，让下一次扣费能再提醒一遍。"""
        try:
            if mode_id is None:
                self.conn().execute("DELETE FROM mode_notice WHERE chat_id=?",
                                    (int(chat_id),))
            else:
                self.conn().execute(
                    "DELETE FROM mode_notice WHERE chat_id=? AND mode_id=?",
                    (int(chat_id), int(mode_id or 0)))
        except Exception:
            pass

    def mode_of(self, chat_id):
        r = self.conn().execute("SELECT mode_id FROM chats WHERE chat_id=?",
                                (chat_id,)).fetchone()
        try:
            return int(r["mode_id"] or 0) if r else 0
        except (IndexError, KeyError):
            return 0

    def set_ctx_tag(self, chat_id, tag, pf=""):
        """记本轮话题标签 + 预填充前缀；tag 传空串 = 真清空。

        旧版第一行是 `if not tag: return`，于是 reset_open / reset_all 里的
        `set_ctx_tag(chat_id, "", "")` 变成空操作：last_pf 里上一轮的正文前缀
        原样留着，下一轮又被当 assistant 预填充塞回 messages，模型顺着它接着写
        —— 屏幕上就是「清了上下文，它还接着上一轮说」。
        """
        if not tag:
            self.conn().execute(
                "UPDATE chats SET last_tag='', last_pf='' WHERE chat_id=?", (chat_id,))
            return
        self.conn().execute(
            "INSERT INTO chats(chat_id,last_tag,last_pf) VALUES(?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET last_tag=?, last_pf=?",
            (chat_id, tag, pf, tag, pf))

    def get_ctx_tag(self, chat_id):
        r = self.conn().execute("SELECT last_tag,last_pf FROM chats WHERE chat_id=?",
                                (chat_id,)).fetchone()
        if not r:
            return ("", "")
        return (r["last_tag"] or "", r["last_pf"] or "")

    def get_think(self, chat_id):
        r = self.conn().execute("SELECT think FROM chats WHERE chat_id=?",
                                (chat_id,)).fetchone()
        return (r["think"] if r and r["think"] else None)

    def set_sys(self, chat_id, text):
        self.conn().execute(
            "INSERT INTO chats(chat_id,sys_override) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET sys_override=?",
            (chat_id, text, text))

    # ---------- history ----------
    def add_msg(self, chat_id, role, content):
        self.conn().execute("INSERT INTO history(chat_id,role,content,ts) VALUES(?,?,?,?)",
                            (chat_id, role, content, int(time.time())))

    def history(self, chat_id, limit=20):
        rows = self.conn().execute(
            "SELECT role,content FROM history WHERE chat_id=? ORDER BY id DESC LIMIT ?",
            (chat_id, limit)).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def clear(self, chat_id):
        self.conn().execute("DELETE FROM history WHERE chat_id=?", (chat_id,))

    def count_history(self, chat_id):
        r = self.conn().execute("SELECT COUNT(*) FROM history WHERE chat_id=?",
                                (chat_id,)).fetchone()
        return int(r[0]) if r else 0

    def pop_last(self, chat_id, role=None):
        """抹掉「最后一条」消息，且必须是 role 指定的那条。

        /stop 用它撤掉发错的那句：只有最后一条还是 user（机器人尚未落库回复）
        才删，连点两次不会把上一轮的配对删歪。
        """
        c = self.conn()
        last = c.execute("SELECT id, role FROM history WHERE chat_id=? "
                         "ORDER BY id DESC LIMIT 1", (chat_id,)).fetchone()
        if not last:
            return False
        if role and last["role"] != role:
            return False
        c.execute("DELETE FROM history WHERE id=?", (last["id"],))
        return True

    # ---------- redeem ----------
    def make_code(self, code, credits, note=""):
        self.conn().execute(
            "INSERT INTO redeem(code,credits,created_at,note) VALUES(?,?,?,?)",
            (code, credits, int(time.time()), note))

    def use_code(self, code, uid):
        """核销并加积分：同一事务；CAS 保证并发下同一张码只有一个赢家。"""
        with self._lock, self._txn() as c:
            r = c.execute("SELECT * FROM redeem WHERE code=?", (code,)).fetchone()
            if not r:
                return None, "不存在"
            if r["used_by"]:
                return None, "已被使用"
            cur = c.execute("UPDATE redeem SET used_by=?,used_at=? "
                            "WHERE code=? AND used_by IS NULL",
                            (uid, int(time.time()), code))
            if cur.rowcount != 1:
                return None, "已被使用"
            c.execute("INSERT INTO users(user_id,created_at) VALUES(?,?) ON CONFLICT(user_id) DO NOTHING",
                      (uid, int(time.time())))
            self._add_credits_locked(c, uid, r["credits"], "redeem:%s" % code, uid)
            return r["credits"], "OK"

    # ---------- 积分 ----------
    def spend(self, uid, amount, reason="spend"):
        amount = int(round(float(amount or 0)))   # 只走整数，杜绝 9977.07 这种脏余额
        with self._lock, self._txn() as c:
            before = c.execute("SELECT credits FROM users WHERE user_id=?", (uid,)).fetchone()
            c.execute("UPDATE users SET credits=MAX(0,credits-?) WHERE user_id=?", (amount, uid))
            r = c.execute("SELECT credits FROM users WHERE user_id=?", (uid,)).fetchone()
            bal = int(r["credits"]) if r else 0
            if before:
                real = bal - int(before["credits"])
                if real:
                    self._log_credit(c, uid, real, reason, None, bal)
            return bal

    def balance(self, uid):
        u = self.get_user(uid)
        return int(u["credits"]) if u and u["credits"] is not None else 0

    def available(self, uid):
        """可用余额 = 余额 - 欠款；入口校验和展示都用它。"""
        u = self.get_user(uid)
        if not u:
            return 0
        credits = int(u.get("credits") or 0)
        debt = max(0, int(u.get("debt") or 0))
        return max(0, credits - debt)

    def spend_ex(self, uid, amount, reason="spend"):
        """严格扣款：只扣得起的部分，返回 (实扣, 余额, 欠款)。

        聊天/API 计费走这里，账单里能看见实扣与欠款；退频道扣回仍走
        spend() 的「扣到 0 不报错」语义，所以不直接改 spend。
        """
        amount = max(0, int(round(float(amount or 0))))
        with self._lock:
            c = self.conn()
            try:
                c.execute("BEGIN IMMEDIATE")
                c.execute("INSERT INTO users(user_id,created_at) VALUES(?,?) "
                          "ON CONFLICT(user_id) DO NOTHING", (uid, int(time.time())))
                r = c.execute("SELECT credits, debt FROM users WHERE user_id=?",
                              (uid,)).fetchone()
                have = int(r["credits"] or 0) if r else 0
                debt = max(0, int(r["debt"] or 0)) if r else 0
                charged = min(amount, max(0, have))
                short = amount - charged
                credits = have - charged
                debt += short
                c.execute("UPDATE users SET credits=?, debt=? WHERE user_id=?",
                          (credits, debt, uid))
                if charged:
                    self._log_credit(c, uid, -charged, reason, None, credits)
                c.execute("COMMIT")
                return charged, max(0, credits - debt), short
            except Exception:
                try:
                    c.execute("ROLLBACK")
                except Exception:
                    pass
                raise

    def add_order(self, out_trade_no, uid, credits, money, pay_type="alipay",
                  plan="", days=0, auto_renew=0, coupon=""):
        self.conn().execute(
            "INSERT INTO orders(out_trade_no,uid,credits,money,pay_type,created_at,"
            "plan,days,auto_renew,coupon) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (out_trade_no, uid, credits, money, pay_type, int(time.time()),
             plan or "", int(days or 0), int(auto_renew or 0), coupon or ""))

    def get_order(self, out_trade_no):
        r = self.conn().execute("SELECT * FROM orders WHERE out_trade_no=?", (out_trade_no,)).fetchone()
        return dict(r) if r else None

    def mark_paid(self, out_trade_no, trade_no=""):
        """入账：改单状态 + 加积分在同一个写事务里。

        幂等：已支付返回 False。CAS（status<>'paid'）+ rowcount 保证聊天端
        （回调/轮询）和管理端（手动补单，独立进程）同时处理同一单时只有一个赢家。
        """
        with self._lock, self._txn() as c:
            r = c.execute("SELECT * FROM orders WHERE out_trade_no=?", (out_trade_no,)).fetchone()
            if not r:
                return None
            if r["status"] == "paid":
                return False
            cur = c.execute(
                "UPDATE orders SET status='paid', trade_no=?, paid_at=? "
                "WHERE out_trade_no=? AND status<>'paid'",
                (trade_no, int(time.time()), out_trade_no))
            if cur.rowcount != 1:
                return False
            c.execute("INSERT INTO users(user_id,created_at) VALUES(?,?) ON CONFLICT(user_id) DO NOTHING",
                      (r["uid"], int(time.time())))
            if r["plan"]:
                # 会员单：不开积分，直接开通/续期订阅（同一个事务里，和订单状态一起生效）
                self._vip_activate_locked(c, r["uid"], r["plan"], r["days"] or 30,
                                          r["auto_renew"] or 0, out_trade_no)
                avail = 0
            else:
                avail = self._add_credits_locked(c, r["uid"], r["credits"],
                                                  "pay:%s" % out_trade_no, None)
            d = dict(r)
            d["available"] = avail
            return d

    # ---------- VIP 会员 ----------
    def _vip_activate_locked(self, c, uid, plan, days, auto_renew=0, order_no=""):
        now = int(time.time())
        days = max(1, int(days or 30))
        # 续费即解冻：旧的逾期 / 违约行一律作废（买任意套餐都算续费）
        c.execute("UPDATE vip_subs SET status='renewed' WHERE user_id=? "
                  "AND status IN ('overdue','breached')", (int(uid),))
        r = c.execute("SELECT * FROM vip_subs WHERE user_id=? AND status='active' "
                      "AND expires_at>? ORDER BY expires_at DESC LIMIT 1",
                      (int(uid), now)).fetchone()
        if r:
            c.execute("UPDATE vip_subs SET plan=?, expires_at=?, auto_renew=?, order_no=? "
                      "WHERE id=?",
                      (plan, int(r["expires_at"]) + days * 86400, int(auto_renew or 0),
                       order_no or "", int(r["id"])))
        else:
            c.execute("INSERT INTO vip_subs(user_id,plan,started_at,expires_at,auto_renew,"
                      "order_no,status) VALUES(?,?,?,?,?,?,'active')",
                      (int(uid), plan, now, now + days * 86400, int(auto_renew or 0),
                       order_no or ""))

    def vip_activate(self, uid, plan, days, auto_renew=0, order_no=""):
        """开通/续期：还在有效期内的订阅在原到期时间上顺延。"""
        with self._lock, self._txn() as c:
            self._vip_activate_locked(c, uid, plan, days, auto_renew, order_no)
            r = c.execute("SELECT * FROM vip_subs WHERE user_id=? ORDER BY id DESC LIMIT 1",
                          (int(uid),)).fetchone()
            return dict(r) if r else None

    def vip_sub(self, uid, now=None):
        """当前生效的订阅（未过期），没有返回 None。"""
        now = int(now or time.time())
        r = self.conn().execute(
            "SELECT * FROM vip_subs WHERE user_id=? AND status='active' AND expires_at>? "
            "ORDER BY expires_at DESC LIMIT 1", (int(uid), now)).fetchone()
        return dict(r) if r else None

    def vip_usage_sum(self, uid, since_ts):
        r = self.conn().execute(
            "SELECT COALESCE(SUM(cost),0) AS s FROM vip_usage WHERE user_id=? AND ts>=?",
            (int(uid), int(since_ts))).fetchone()
        return float(r["s"] or 0) if r else 0.0

    def vip_usage_add(self, uid, cost):
        with self._lock:
            c = self.conn()
            c.execute("INSERT INTO vip_usage(user_id,ts,cost) VALUES(?,?,?)",
                      (int(uid), int(time.time()), float(cost or 0)))
            c.commit()

    def vip_off(self, uid):
        with self._lock:
            c = self.conn()
            c.execute("UPDATE vip_subs SET status='cancelled' WHERE user_id=? "
                      "AND status='active'", (int(uid),))
            c.commit()

    # ---------- VIP 优惠券 ----------
    def vip_coupon_used(self, code, uid):
        r = self.conn().execute("SELECT 1 FROM vip_coupon_use WHERE code=? AND user_id=?",
                                (str(code), int(uid))).fetchone()
        return bool(r)

    def vip_coupon_mark(self, code, uid, order_no=""):
        with self._lock:
            c = self.conn()
            c.execute("INSERT OR IGNORE INTO vip_coupon_use(code,user_id,order_no,ts) "
                      "VALUES(?,?,?,?)",
                      (str(code), int(uid), order_no or "", int(time.time())))
            c.commit()

    def vip_coupon_hold_get(self, uid):
        r = self.conn().execute("SELECT * FROM vip_coupon_hold WHERE user_id=?",
                                (int(uid),)).fetchone()
        return dict(r) if r else None

    def vip_coupon_hold_set(self, uid, code):
        with self._lock:
            c = self.conn()
            c.execute("INSERT INTO vip_coupon_hold(user_id,code,ts) VALUES(?,?,?) "
                      "ON CONFLICT(user_id) DO UPDATE SET code=excluded.code, ts=excluded.ts",
                      (int(uid), str(code), int(time.time())))
            c.commit()

    def vip_coupon_hold_clear(self, uid):
        with self._lock:
            c = self.conn()
            c.execute("DELETE FROM vip_coupon_hold WHERE user_id=?", (int(uid),))
            c.commit()

    def vip_block(self, uid, now=None):
        """连续包月违约冻结中的用户 → 违约行 dict；没有返回 None。"""
        now = int(now or time.time())
        r = self.conn().execute(
            "SELECT * FROM vip_subs WHERE user_id=? AND status='breached' AND breach_until>? "
            "ORDER BY id DESC LIMIT 1", (int(uid), now)).fetchone()
        return dict(r) if r else None

    def vip_sweep(self, now, grace=86400, ban_days=7):
        """连续包月到期扫一遍：
        active 且到点未续 → overdue（宽限 grace 秒）→ 还不付 → breached（冻结 ban_days 天）
        → 冻结到期 → expired。
        返回 [(动作, 行dict)]，动作 ∈ overdue / breach / unblock。
        """
        out = []
        with self._lock, self._txn() as c:
            for r in c.execute("SELECT * FROM vip_subs WHERE status='active' "
                               "AND auto_renew=1 AND expires_at<=?", (now,)).fetchall():
                c.execute("UPDATE vip_subs SET status='overdue', overdue_at=? WHERE id=?",
                          (now, r["id"]))
                d = dict(r); d["status"] = "overdue"; d["overdue_at"] = now
                out.append(("overdue", d))
            for r in c.execute("SELECT * FROM vip_subs WHERE status='overdue' "
                               "AND overdue_at>0 AND overdue_at<=?",
                               (now - grace,)).fetchall():
                until = now + int(ban_days) * 86400
                c.execute("UPDATE vip_subs SET status='breached', breach_until=? WHERE id=?",
                          (until, r["id"]))
                d = dict(r); d["status"] = "breached"; d["breach_until"] = until
                out.append(("breach", d))
            for r in c.execute("SELECT * FROM vip_subs WHERE status='breached' "
                               "AND breach_until<=?", (now,)).fetchall():
                c.execute("UPDATE vip_subs SET status='expired' WHERE id=?", (r["id"],))
                d = dict(r); d["status"] = "expired"
                out.append(("unblock", d))
        return out

    def mark_expired(self, out_trade_no):
        """未支付订单到期作废：只动 pending，已支付或已作废返回 None。"""
        with self._lock, self._txn() as c:
            r = c.execute("SELECT * FROM orders WHERE out_trade_no=?", (out_trade_no,)).fetchone()
            if not r or r["status"] != "pending":
                return None
            cur = c.execute("UPDATE orders SET status='expired' "
                            "WHERE out_trade_no=? AND status='pending'", (out_trade_no,))
            if cur.rowcount != 1:
                return None
            return dict(r)

    def orders_of(self, uid, limit=5):
        rows = self.conn().execute(
            "SELECT * FROM orders WHERE uid=? ORDER BY created_at DESC LIMIT ?", (uid, limit)).fetchall()
        return [dict(x) for x in rows]

    # ---------- 邀请 / 裂变 ----------
    CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉 I O 0 1，防手抄错

    def invite_code_of(self, uid):
        """取自己的邀请码，没有就生成一个 6 位（不撞库）。"""
        with self._lock:
            c = self.conn()
            r = c.execute("SELECT code FROM invite_code WHERE uid=?", (uid,)).fetchone()
            if r:
                return r["code"]
            for _ in range(30):
                code = "".join(random.choice(self.CODE_ALPHABET) for _ in range(6))
                if c.execute("SELECT 1 FROM invite_code WHERE code=?", (code,)).fetchone():
                    continue
                c.execute("INSERT INTO invite_code(uid,code,uses,created_at) VALUES(?,?,0,?)",
                          (uid, code, int(time.time())))
                return code
            raise RuntimeError("invite code collision")

    def invite_rebuild(self, uid):
        """换一个码，旧码立即失效（旧码仍挂在已有关系上，不回收已得奖励）。"""
        with self._lock:
            c = self.conn()
            for _ in range(30):
                code = "".join(random.choice(self.CODE_ALPHABET) for _ in range(6))
                if c.execute("SELECT 1 FROM invite_code WHERE code=?", (code,)).fetchone():
                    continue
                c.execute("INSERT INTO invite_code(uid,code,uses,created_at,rebuilt_at) VALUES(?,?,0,?,?) "
                          "ON CONFLICT(uid) DO UPDATE SET code=excluded.code, rebuilt_at=excluded.rebuilt_at",
                          (uid, code, int(time.time()), int(time.time())))
                return code
            raise RuntimeError("invite code collision")

    def inviter_by_code(self, code):
        if not code:
            return None
        r = self.conn().execute("SELECT uid FROM invite_code WHERE code=?", (code.strip().upper(),)).fetchone()
        return int(r["uid"]) if r else None

    def invite_rel_of(self, invitee):
        r = self.conn().execute("SELECT * FROM invite_rel WHERE invitee=?", (invitee,)).fetchone()
        return dict(r) if r else None

    def invite_children(self, inviter, limit=50):
        rows = self.conn().execute(
            "SELECT r.*, u.first_name, u.username FROM invite_rel r "
            "LEFT JOIN users u ON u.user_id=r.invitee "
            "WHERE r.inviter=? ORDER BY r.bound_at DESC LIMIT ?", (inviter, limit)).fetchall()
        return [dict(x) for x in rows]

    def invite_bind(self, invitee, inviter, code, ip="", fp=""):
        """绑定上下级。返回 (ok, reason)。单人只能绑一次，永不覆盖。"""
        if not inviter or inviter == invitee:
            return False, "self"
        with self._lock:
            c = self.conn()
            if c.execute("SELECT 1 FROM invite_rel WHERE invitee=?", (invitee,)).fetchone():
                return False, "bound"
            # 反环：inviter 的上游链里出现 invitee，就拒绝
            cur, hops = inviter, 0
            while cur and hops < 8:
                if cur == invitee:
                    return False, "cycle"
                r = c.execute("SELECT inviter FROM invite_rel WHERE invitee=?", (cur,)).fetchone()
                cur = int(r["inviter"]) if r else 0
                hops += 1
            now = int(time.time())
            c.execute("INSERT INTO invite_rel(invitee,inviter,code,bound_at,ip,fp,status) "
                      "VALUES(?,?,?,?,?,?,'pending')",
                      (invitee, inviter, code, now, ip or "", fp or ""))
            c.execute("UPDATE invite_code SET uses=uses+1 WHERE uid=?", (inviter,))
            c.execute("INSERT INTO invite_stat(uid,total_invited,updated_at) VALUES(?,1,?) "
                      "ON CONFLICT(uid) DO UPDATE SET total_invited=total_invited+1, updated_at=excluded.updated_at",
                      (inviter, now))
            return True, "ok"

    def invite_upline(self, uid, depth=3):
        """往上找上级链，返回 [(uid, level)]，level 从 1 开始。

        只跳过 void / frozen，pending（还没花够钱）照算层级，
        否则中间一层没激活就会把上面两层的分润一起掐断。
        """
        out, cur = [], int(uid)
        for lv in range(1, depth + 1):
            r = self.conn().execute(
                "SELECT inviter FROM invite_rel WHERE invitee=? AND status IN ('active','pending')",
                (cur,)).fetchone()
            if not r:
                break
            up = int(r["inviter"])
            if up == cur:
                break
            out.append((up, lv))
            cur = up
        return out

    def invite_valid_count(self, inviter):
        r = self.conn().execute(
            "SELECT COUNT(*) n FROM invite_rel WHERE inviter=? AND status='active'", (inviter,)).fetchone()
        return int(r["n"]) if r else 0

    def invite_set_status(self, invitee, status):
        with self._lock:
            self.conn().execute("UPDATE invite_rel SET status=? WHERE invitee=?", (status, invitee))

    def invite_add_reward(self, inviter, invitee, kind, base, rate, delta,
                          order_no=None, state="locked", hold=0):
        """写一条奖励明细，默认 locked，到点由 settle 落账。"""
        delta = int(round(float(delta or 0)))
        if delta <= 0:
            return 0
        now = int(time.time())
        self.conn().execute(
            "INSERT INTO invite_reward(inviter,invitee,kind,base,rate,delta,order_no,state,settle_at,ts) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (int(inviter), int(invitee), kind, int(base or 0), float(rate or 0), delta,
             order_no, state, now + int(hold or 0), now))
        return delta

    def invite_due(self, limit=200):
        """到点可结算的奖励（locked 且 settle_at <= now）。"""
        rows = self.conn().execute(
            "SELECT * FROM invite_reward WHERE state='locked' AND settle_at<=? ORDER BY id LIMIT ?",
            (int(time.time()), limit)).fetchall()
        return [dict(x) for x in rows]

    def settle_invite_reward(self, rid, inviter, delta, reason="invite"):
        """结算一条邀请奖励：置 settled + 加积分在同一事务里，CAS 只发一次。

        返回可用余额；该条已被别的循环/进程结算或作废时返回 None（不重复发钱）。
        旧版先 UPDATE state='settled' 再 add_credits，中途失败会把奖励标成已结算
        但钱没到账，而且重扫时 state 已不是 locked，永远补不回来。
        """
        delta = int(round(float(delta or 0)))
        with self._lock, self._txn() as c:
            cur = c.execute("UPDATE invite_reward SET state='settled' "
                            "WHERE id=? AND state='locked'", (int(rid),))
            if cur.rowcount != 1:
                return None
            return self._add_credits_locked(c, int(inviter), delta, reason, None)

    def void_invite_reward(self, rid):
        """把一条 locked 奖励作废；已被结算的不会被翻回 void。"""
        with self._lock, self._txn() as c:
            cur = c.execute("UPDATE invite_reward SET state='void' "
                            "WHERE id=? AND state='locked'", (int(rid),))
            return cur.rowcount == 1

    def invite_reward_of(self, inviter, limit=20):
        rows = self.conn().execute(
            "SELECT * FROM invite_reward WHERE inviter=? ORDER BY id DESC LIMIT ?", (inviter, limit)).fetchall()
        return [dict(x) for x in rows]

    def invite_today_reward(self, inviter):
        day0 = tb.cn_day_start()
        r = self.conn().execute(
            "SELECT COALESCE(SUM(delta),0) n FROM invite_reward WHERE inviter=? AND state='settled' AND ts>=?",
            (inviter, day0)).fetchone()
        return int(r["n"]) if r else 0

    def invite_stat_of(self, uid):
        r = self.conn().execute("SELECT * FROM invite_stat WHERE uid=?", (uid,)).fetchone()
        d = dict(r) if r else {}
        d["valid_invited"] = self.invite_valid_count(uid)
        d["total_invited"] = self.conn().execute(
            "SELECT COUNT(*) n FROM invite_rel WHERE inviter=?", (uid,)).fetchone()["n"]
        d["total_reward"] = self.conn().execute(
            "SELECT COALESCE(SUM(delta),0) n FROM invite_reward WHERE inviter=? AND state='settled'",
            (uid,)).fetchone()["n"]
        d["pending_reward"] = self.conn().execute(
            "SELECT COALESCE(SUM(delta),0) n FROM invite_reward WHERE inviter=? AND state='locked'",
            (uid,)).fetchone()["n"]
        return d

    def invite_global_stat(self):
        c = self.conn()
        return {
            "codes": c.execute("SELECT COUNT(*) n FROM invite_code").fetchone()["n"],
            "rels": c.execute("SELECT COUNT(*) n FROM invite_rel").fetchone()["n"],
            "active": c.execute("SELECT COUNT(*) n FROM invite_rel WHERE status='active'").fetchone()["n"],
            "pending": c.execute("SELECT COUNT(*) n FROM invite_rel WHERE status='pending'").fetchone()["n"],
            "frozen": c.execute("SELECT COUNT(*) n FROM invite_rel WHERE status='frozen'").fetchone()["n"],
            "void": c.execute("SELECT COUNT(*) n FROM invite_rel WHERE status='void'").fetchone()["n"],
            "locked": c.execute("SELECT COALESCE(SUM(delta),0) n FROM invite_reward WHERE state='locked'").fetchone()["n"],
            "settled": c.execute("SELECT COALESCE(SUM(delta),0) n FROM invite_reward WHERE state='settled'").fetchone()["n"],
            "top": [dict(x) for x in c.execute(
                "SELECT r.inviter, u.first_name, u.username, COUNT(*) n "
                "FROM invite_rel r LEFT JOIN users u ON u.user_id=r.inviter "
                "GROUP BY r.inviter ORDER BY n DESC LIMIT 10").fetchall()],
        }

    def invite_ip_count(self, ip, since):
        if not ip:
            return 0
        r = self.conn().execute(
            "SELECT COUNT(*) n FROM invite_rel WHERE ip=? AND bound_at>=?", (ip, int(since))).fetchone()
        return int(r["n"]) if r else 0

    def invite_fp_count(self, fp, since):
        if not fp:
            return 0
        r = self.conn().execute(
            "SELECT COUNT(*) n FROM invite_rel WHERE fp=? AND bound_at>=?", (fp, int(since))).fetchone()
        return int(r["n"]) if r else 0

    # ---------- 邀请（简化版：有效邀请 + 档位大奖）----------
    def user_total_chats(self, uid):
        """累计对话轮数（daily.used 求和，和「今日已对话 N 轮」同一口径）。"""
        r = self.conn().execute(
            "SELECT COALESCE(SUM(used),0) n FROM daily WHERE user_id=?", (int(uid),)).fetchone()
        return int(r["n"]) if r else 0

    def channel_joined(self, uid, channel):
        """有没有加入频道（频道奖励记录没被退回）。"""
        r = self.conn().execute(
            "SELECT 1 FROM channel_bonus WHERE uid=? AND channel=? AND COALESCE(revoked,0)=0",
            (int(uid), channel)).fetchone()
        return bool(r)

    def invite_pending(self, limit=200):
        rows = self.conn().execute(
            "SELECT * FROM invite_rel WHERE status='pending' ORDER BY bound_at LIMIT ?",
            (int(limit),)).fetchall()
        return [dict(x) for x in rows]

    def invite_activate(self, invitee):
        """pending → active，并发下只有一个调用能成功。"""
        with self._lock:
            cur = self.conn().execute(
                "UPDATE invite_rel SET status='active' WHERE invitee=? AND status='pending'",
                (int(invitee),))
            return cur.rowcount == 1

    def invite_invitee_paid(self, uid):
        """被邀请人已经拿过的注册奖励（老规则发过 5 分的，只补差额）。"""
        r = self.conn().execute(
            "SELECT COALESCE(SUM(delta),0) n FROM credit_log "
            "WHERE user_id=? AND reason='invite:signup_in'", (int(uid),)).fetchone()
        return int(r["n"]) if r else 0

    def invite_jackpot_claim(self, uid, tier, amount):
        """档位大奖占位：每档只发一次，抢到返回 True。"""
        with self._lock:
            cur = self.conn().execute(
                "INSERT OR IGNORE INTO invite_jackpot(uid,tier,amount,ts) VALUES(?,?,?,?)",
                (int(uid), int(tier), int(amount), int(time.time())))
            return cur.rowcount == 1

    # ---------- stats ----------
    def stats(self):
        c = self.conn()
        day = tb.cn_day()
        return {
            "users": c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],
            "today_msgs": c.execute("SELECT COALESCE(SUM(used),0) n FROM daily WHERE day=?", (day,)).fetchone()["n"],
            "today_users": c.execute("SELECT COUNT(*) n FROM daily WHERE day=?", (day,)).fetchone()["n"],
            "tokens_today": c.execute(
                "SELECT COALESCE(SUM(tokens_in+tokens_out),0) n FROM daily WHERE day=?", (day,)).fetchone()["n"],
            "credits_total": c.execute("SELECT COALESCE(SUM(credits),0) n FROM users").fetchone()["n"],
            "codes_unused": c.execute("SELECT COUNT(*) n FROM redeem WHERE used_by IS NULL").fetchone()["n"],
            "orders_paid": c.execute("SELECT COUNT(*) n FROM orders WHERE status='paid'").fetchone()["n"],
            "revenue": c.execute("SELECT COALESCE(SUM(money),0) n FROM orders WHERE status='paid'").fetchone()["n"],
        }
