# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""mahiro_tasks.py — Mahiro AI 客户端 · 任务中心

挂在 wbbot2 的 8198 aiohttp app 上（start_http 里 install）。

用户端（X-Mahiro-Token）:
  GET  /mahiro/v1/tasks                 任务列表（含我的提交状态 / 我的积分）
  POST /mahiro/v1/tasks/{tid}/submit    提交任务 {"content": "...", "proof": "..."}
管理端（owner_ids / admin_bot.owner_ids）:
  POST /mahiro/v1/tasks/admin/create    发布任务
  POST /mahiro/v1/tasks/admin/update    修改 / 关闭任务
  GET  /mahiro/v1/tasks/admin/subs      提交列表（?status=pending）
  POST /mahiro/v1/tasks/admin/review    审核 {"sub_id": 1, "action": "approve|reject", "note": ""}

审核方式 check_type:
  manual → 管理员在 App 里审核
  auto   → 服务器审查：answer 出现在 content 里（auto_mode=contains，默认）
           或 content == answer（auto_mode=exact）→ 立即通过并发积分
"""
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
import urllib.parse

from aiohttp import web

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, X-Mahiro-Token, X-Mahiro-Client, "
                                    "X-Mahiro-Device, X-Mahiro-Channel",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}

# ---- 任务凭证（截图 / 视频）----
MEDIA_NAME_RE = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|webp|gif|mp4|mov|m4v|webm)$")
_MEDIA_EXT = {"jpg": "image", "jpeg": "image", "png": "image", "webp": "image",
              "gif": "image", "mp4": "video", "mov": "video", "m4v": "video",
              "webm": "video"}
_CT_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
           "image/gif": "gif", "video/mp4": "mp4", "video/quicktime": "mov",
           "video/webm": "webm", "video/x-m4v": "m4v"}
MEDIA_REQS = ("", "image", "video", "either", "both")
MEDIA_REQ_TEXT = {"image": "截图", "video": "视频", "either": "截图或视频",
                  "both": "截图和视频"}
MEDIA_MAX_IMG = 10 * 1024 * 1024
MEDIA_MAX_VID = 50 * 1024 * 1024
MEDIA_MAX_N = 9



def verify_init_data(init_data, bot_token):
    """校验 Telegram WebApp initData（HMAC-SHA256），返回 user dict；失败返回 None。"""
    if not init_data or not bot_token:
        return None
    try:
        vals = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None
    got = vals.pop("hash", "")
    if not got:
        return None
    data_check = "\n".join("%s=%s" % (k, v) for k, v in sorted(vals.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, got):
        return None
    try:
        if time.time() - int(vals.get("auth_date") or 0) > 86400:
            return None
        return json.loads(vals.get("user") or "{}")
    except Exception:
        return None


def _json(data, status=200):
    return web.json_response(data, status=status, headers=CORS)


class MahiroTasks:
    def __init__(self, bot):
        self.bot = bot
        self.cfg = bot.cfg
        self.db = self.cfg.get("db") or "/opt/wbbot2/data/bot.db"
        self.media_dir = os.path.join(os.path.dirname(self.db), "task_media")
        self._init()

    # ---------- storage ----------
    def _conn(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _init(self):
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS mahiro_tasks(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              title TEXT NOT NULL DEFAULT '',
              desc TEXT NOT NULL DEFAULT '',
              reward INTEGER NOT NULL DEFAULT 0,
              check_type TEXT NOT NULL DEFAULT 'manual',
              answer TEXT NOT NULL DEFAULT '',
              auto_mode TEXT NOT NULL DEFAULT 'contains',
              link TEXT NOT NULL DEFAULT '',
              quota INTEGER NOT NULL DEFAULT 0,
              done_count INTEGER NOT NULL DEFAULT 0,
              media_req TEXT NOT NULL DEFAULT '',
              text_req INTEGER NOT NULL DEFAULT 0,
              text_hint TEXT NOT NULL DEFAULT '',
              media TEXT NOT NULL DEFAULT '[]',
              status TEXT NOT NULL DEFAULT 'open',
              created_by INTEGER DEFAULT 0,
              created_at INTEGER DEFAULT 0,
              updated_at INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS mahiro_task_subs(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              task_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              content TEXT NOT NULL DEFAULT '',
              proof TEXT NOT NULL DEFAULT '',
              media TEXT NOT NULL DEFAULT '[]',
              status TEXT NOT NULL DEFAULT 'pending',
              reward INTEGER NOT NULL DEFAULT 0,
              note TEXT NOT NULL DEFAULT '',
              created_at INTEGER DEFAULT 0,
              reviewed_at INTEGER DEFAULT 0,
              reviewed_by INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_mtask_subs_task
              ON mahiro_task_subs(task_id, user_id);
            CREATE TABLE IF NOT EXISTS mahiro_task_media(
              name TEXT PRIMARY KEY,
              uid INTEGER NOT NULL DEFAULT 0,
              kind TEXT NOT NULL DEFAULT '',
              orig TEXT NOT NULL DEFAULT '',
              size INTEGER NOT NULL DEFAULT 0,
              created_at INTEGER NOT NULL DEFAULT 0
            );
            """)
            # 老库补列：任务提交要求（截图/视频）/ 提交的截图视频
            tcols = {r["name"] for r in c.execute("PRAGMA table_info(mahiro_tasks)").fetchall()}
            if "media_req" not in tcols:
                c.execute("ALTER TABLE mahiro_tasks ADD COLUMN media_req TEXT NOT NULL DEFAULT ''")
            if "media" not in tcols:
                c.execute("ALTER TABLE mahiro_tasks ADD COLUMN media TEXT NOT NULL DEFAULT '[]'")
            if "text_req" not in tcols:
                c.execute("ALTER TABLE mahiro_tasks ADD COLUMN text_req INTEGER NOT NULL DEFAULT 0")
            if "text_hint" not in tcols:
                c.execute("ALTER TABLE mahiro_tasks ADD COLUMN text_hint TEXT NOT NULL DEFAULT ''")
            scols = {r["name"] for r in c.execute("PRAGMA table_info(mahiro_task_subs)").fetchall()}
            if "media" not in scols:
                c.execute("ALTER TABLE mahiro_task_subs ADD COLUMN media TEXT NOT NULL DEFAULT '[]'")
            os.makedirs(self.media_dir, exist_ok=True)
            c.commit()

    # ---------- helpers ----------
    def _uid(self, request):
        tok = (request.headers.get("X-Mahiro-Token") or "").strip()
        if not tok:
            return 0
        with self._conn() as c:
            r = c.execute("SELECT user_id FROM mahiro_tokens WHERE token=?",
                          (tok,)).fetchone()
        return int(r["user_id"]) if r else 0

    def _admin_ids(self):
        ids = set(int(x) for x in (self.cfg.get("owner_ids") or []))
        ab = self.cfg.get("admin_bot") or {}
        ids |= set(int(x) for x in (ab.get("owner_ids") or []))
        return ids

    def _balance(self, uid):
        try:
            return int(self.bot.store.balance(uid))
        except Exception:
            return 0

    @staticmethod
    def _auto_check(t, content):
        ans = (t["answer"] or "").strip()
        if not ans:
            return False
        c = (content or "").strip()
        if (t["auto_mode"] or "contains") == "exact":
            return c.lower() == ans.lower()
        return ans.lower() in c.lower()

    def _parse_media(self, raw):
        """客户端传的 media（数组或 JSON 串）→ 清洗后的 [{url,kind,name,size}]。"""
        if isinstance(raw, str):
            try:
                raw = json.loads(raw or "[]")
            except Exception:
                raw = []
        if not isinstance(raw, list):
            return []
        out, seen = [], set()
        for it in raw[:MEDIA_MAX_N]:
            if not isinstance(it, dict):
                continue
            url = str(it.get("url") or "").strip()
            name = os.path.basename(url)
            if name in seen or not MEDIA_NAME_RE.match(name):
                continue
            if not os.path.exists(os.path.join(self.media_dir, name)):
                continue
            kind = _MEDIA_EXT.get(name.rsplit(".", 1)[-1].lower(), "")
            if not kind:
                continue
            try:
                size = os.path.getsize(os.path.join(self.media_dir, name))
            except Exception:
                size = 0
            seen.add(name)
            out.append({"url": "/mahiro/v1/tasks/media/" + name, "kind": kind,
                        "name": str(it.get("name") or name)[:120], "size": size})
        return out

    @staticmethod
    def _check_media_req(need, media):
        """按任务提交要求校验凭证：image / video / either / both。"""
        imgs = sum(1 for m in media if m.get("kind") == "image")
        vids = sum(1 for m in media if m.get("kind") == "video")
        if need == "image" and imgs < 1:
            return False, "这个任务要求提交截图"
        if need == "video" and vids < 1:
            return False, "这个任务要求提交视频"
        if need == "either" and imgs + vids < 1:
            return False, "这个任务要求提交截图或视频"
        if need == "both" and (imgs < 1 or vids < 1):
            return False, "这个任务要求截图和视频都要提交"
        return True, ""

    def _approve(self, sid, actor=0, note=""):
        """通过一条提交：改状态 + 名额 +1 + 发积分（只发一次）。"""
        now = int(time.time())
        with self._conn() as c:
            s = c.execute("SELECT * FROM mahiro_task_subs WHERE id=?",
                          (sid,)).fetchone()
            if not s:
                return False, "提交不存在"
            if s["status"] == "approved":
                return False, "这条已经通过过了"
            t = c.execute("SELECT * FROM mahiro_tasks WHERE id=?",
                          (s["task_id"],)).fetchone()
            reward = int(s["reward"] or (t["reward"] if t else 0) or 0)
            c.execute("UPDATE mahiro_task_subs SET status='approved', note=?, "
                      "reviewed_at=?, reviewed_by=? WHERE id=?",
                      (note, now, int(actor), sid))
            c.execute("UPDATE mahiro_tasks SET done_count=done_count+1 WHERE id=?",
                      (s["task_id"],))
            c.commit()
            uid = int(s["user_id"])
            tid = int(s["task_id"])
        if reward > 0:
            try:
                self.bot.store.add_credits(uid, reward, "task:%d" % tid, actor or None)
            except Exception:
                pass
        return True, "已通过，%d 积分已到账" % reward

    # ---------- user ----------
    async def h_list(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "token invalid"}, 401)
        with self._conn() as c:
            rows = c.execute("SELECT * FROM mahiro_tasks WHERE status!='deleted' "
                             "ORDER BY (status='open') DESC, id DESC").fetchall()
            subs = c.execute("SELECT * FROM mahiro_task_subs WHERE user_id=? "
                             "ORDER BY id DESC", (uid,)).fetchall()
        mine = {}
        for s in subs:
            if int(s["task_id"]) not in mine:
                mine[int(s["task_id"])] = s
        tasks = []
        for r in rows:
            d = dict(r)
            d.pop("answer", None)   # 别把标准答案发给客户端
            d["media"] = self._parse_media(d.get("media"))
            ms = mine.get(int(r["id"]))
            d["my_status"] = ms["status"] if ms else "none"
            d["my_note"] = (ms["note"] or "") if ms else ""
            d["my_sub_id"] = int(ms["id"]) if ms else 0
            d["my_content"] = (ms["content"] or "") if ms else ""
            d["my_media"] = self._parse_media(ms["media"]) if ms else []
            tasks.append(d)
        return _json({"ok": True, "credits": self._balance(uid),
                      "is_admin": uid in self._admin_ids(), "tasks": tasks})

    async def h_submit(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "token invalid"}, 401)
        try:
            tid = int(request.match_info.get("tid") or 0)
        except Exception:
            return _json({"error": "bad task id"}, 400)
        try:
            body = await request.json()
        except Exception:
            body = {}
        content = str(body.get("content") or "").strip()
        proof = str(body.get("proof") or "").strip()
        if len(content) > 2000:
            content = content[:2000]
        if len(proof) > 1000:
            proof = proof[:1000]
        media = self._parse_media(body.get("media"))

        now = int(time.time())
        with self._conn() as c:
            t = c.execute("SELECT * FROM mahiro_tasks WHERE id=?", (tid,)).fetchone()
            if not t:
                return _json({"error": "任务不存在"}, 404)
            if t["status"] != "open":
                return _json({"error": "任务已关闭"}, 400)
            last = c.execute(
                "SELECT * FROM mahiro_task_subs WHERE task_id=? AND user_id=? "
                "ORDER BY id DESC LIMIT 1", (tid, uid)).fetchone()
            if last and last["status"] == "approved":
                return _json({"error": "这个任务你已经完成了"}, 400)
            if last and last["status"] == "pending":
                return _json({"error": "已提交，等待管理员审核"}, 400)
            if int(t["quota"] or 0) > 0 and int(t["done_count"] or 0) >= int(t["quota"]):
                return _json({"error": "名额已满"}, 400)
            if t["check_type"] == "auto" and not content:
                return _json({"error": "请填写答案"}, 400)
            if int(t["text_req"] or 0) and not content:
                _hint = (t["text_hint"] or "").strip()
                return _json({"error": ("请填写：" + _hint[:80]) if _hint else "这个任务要求填写文字内容"}, 400)
            if t["check_type"] == "manual" and not (content or proof or media):
                return _json({"error": "请填写提交内容或上传截图"}, 400)
            okm, merr = self._check_media_req(t["media_req"] or "", media)
            if not okm:
                return _json({"error": merr}, 400)
            cur = c.execute(
                "INSERT INTO mahiro_task_subs(task_id,user_id,content,proof,media,status,"
                "reward,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (tid, uid, content, proof, json.dumps(media, ensure_ascii=False),
                 "pending", int(t["reward"] or 0), now))
            sid = cur.lastrowid
            c.commit()

        if t["check_type"] == "auto":
            if self._auto_check(t, content):
                self._approve(sid, 0, "服务器自动审核通过")
                return _json({"ok": True, "status": "approved",
                              "message": "任务通过，%d 积分已到账" % int(t["reward"] or 0),
                              "credits": self._balance(uid)})
            with self._conn() as c:
                c.execute("UPDATE mahiro_task_subs SET status='rejected', note=?, "
                          "reviewed_at=? WHERE id=?",
                          ("自动校验未通过，答案不对", now, sid))
                c.commit()
            return _json({"ok": True, "status": "rejected",
                          "message": "答案不对，再试试"})
        return _json({"ok": True, "status": "pending",
                      "message": "已提交，等待管理员审核"})

    # ---------- admin ----------
    def _require_admin(self, request):
        uid = self._uid(request)
        if not uid:
            return 0, _json({"error": "token invalid"}, 401)
        if uid not in self._admin_ids():
            return 0, _json({"error": "无管理员权限"}, 403)
        return uid, None

    async def h_admin_create(self, request):
        uid, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = {}
        title = str(body.get("title") or "").strip()
        if not title:
            return _json({"error": "标题不能为空"}, 400)
        check_type = str(body.get("check_type") or "manual").strip()
        if check_type not in ("manual", "auto"):
            check_type = "manual"
        answer = str(body.get("answer") or "").strip()
        if check_type == "auto" and not answer:
            return _json({"error": "服务器审查需要填写答案"}, 400)
        auto_mode = str(body.get("auto_mode") or "contains").strip()
        if auto_mode not in ("contains", "exact"):
            auto_mode = "contains"
        media_req = str(body.get("media_req") or "").strip()
        if media_req not in MEDIA_REQS:
            media_req = ""
        text_req = 1 if body.get("text_req") else 0
        text_hint = str(body.get("text_hint") or "").strip()[:200]
        task_media = self._parse_media(body.get("media"))
        now = int(time.time())
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO mahiro_tasks(title,desc,reward,check_type,answer,"
                "auto_mode,link,quota,media_req,text_req,text_hint,media,status,created_by,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, str(body.get("desc") or "").strip(),
                 int(body.get("reward") or 0), check_type, answer, auto_mode,
                 str(body.get("link") or "").strip(), int(body.get("quota") or 0),
                 media_req, text_req, text_hint, json.dumps(task_media, ensure_ascii=False),
                 "open", uid, now, now))
            tid = cur.lastrowid
            c.commit()
        return _json({"ok": True, "id": tid})

    async def h_admin_update(self, request):
        uid, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            tid = int(body.get("id") or 0)
        except Exception:
            return _json({"error": "bad id"}, 400)
        fields = {}
        for k in ("title", "desc", "link", "answer", "auto_mode", "check_type", "status", "text_hint"):
            if k in body and body[k] is not None:
                fields[k] = str(body[k]).strip()
        if "media_req" in body and body["media_req"] is not None:
            mr = str(body["media_req"]).strip()
            fields["media_req"] = mr if mr in MEDIA_REQS else ""
        if "media" in body and body["media"] is not None:
            fields["media"] = json.dumps(self._parse_media(body["media"]), ensure_ascii=False)
        if "text_req" in body and body["text_req"] is not None:
            fields["text_req"] = 1 if body["text_req"] else 0
        for k in ("reward", "quota"):
            if k in body and body[k] is not None:
                try:
                    fields[k] = int(body[k])
                except Exception:
                    pass
        if not fields:
            return _json({"error": "没有要改的字段"}, 400)
        sets = ", ".join("%s=?" % k for k in fields)
        vals = list(fields.values()) + [int(time.time()), tid]
        with self._conn() as c:
            c.execute("UPDATE mahiro_tasks SET %s, updated_at=? WHERE id=?" % sets, vals)
            c.commit()
        return _json({"ok": True})

    async def h_admin_delete(self, request):
        """删除任务：软删（status='deleted'），用户端列表立即看不到，提交记录保留。"""
        uid, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            tid = int(body.get("id") or 0)
        except Exception:
            return _json({"error": "bad id"}, 400)
        now = int(time.time())
        with self._conn() as c:
            t = c.execute("SELECT id FROM mahiro_tasks WHERE id=?", (tid,)).fetchone()
            if not t:
                return _json({"error": "任务不存在"}, 404)
            c.execute("UPDATE mahiro_tasks SET status='deleted', updated_at=? WHERE id=?",
                      (now, tid))
            c.commit()
        return _json({"ok": True, "message": "已删除"})

    async def h_admin_subs(self, request):
        uid, err = self._require_admin(request)
        if err:
            return err
        status = (request.query.get("status") or "pending").strip()
        with self._conn() as c:
            if status == "all":
                rows = c.execute(
                    "SELECT s.*, t.title AS task_title, t.reward AS task_reward, "
                    "t.media_req AS task_media_req, t.text_req AS task_text_req, "
                    "t.text_hint AS task_text_hint "
                    "FROM mahiro_task_subs s LEFT JOIN mahiro_tasks t ON t.id=s.task_id "
                    "ORDER BY s.id DESC LIMIT 200").fetchall()
            else:
                rows = c.execute(
                    "SELECT s.*, t.title AS task_title, t.reward AS task_reward, "
                    "t.media_req AS task_media_req, t.text_req AS task_text_req, "
                    "t.text_hint AS task_text_hint "
                    "FROM mahiro_task_subs s LEFT JOIN mahiro_tasks t ON t.id=s.task_id "
                    "WHERE s.status=? ORDER BY s.id DESC LIMIT 200", (status,)).fetchall()
        subs = []
        for r in rows:
            d = dict(r)
            d["media"] = self._parse_media(d.get("media"))
            d["task_media_req"] = d.get("task_media_req") or ""
            d["task_text_req"] = int(d.get("task_text_req") or 0)
            d["task_text_hint"] = d.get("task_text_hint") or ""
            subs.append(d)
        return _json({"ok": True, "subs": subs})

    async def h_admin_review(self, request):
        uid, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            sid = int(body.get("sub_id") or 0)
        except Exception:
            return _json({"error": "bad sub_id"}, 400)
        action = str(body.get("action") or "").strip()
        note = str(body.get("note") or "").strip()[:300]
        if action not in ("approve", "reject"):
            return _json({"error": "action 只能是 approve / reject"}, 400)
        if action == "approve":
            ok, msg = self._approve(sid, uid, note or "管理员审核通过")
            if not ok:
                return _json({"error": msg}, 400)
            return _json({"ok": True, "message": msg})
        now = int(time.time())
        with self._conn() as c:
            s = c.execute("SELECT * FROM mahiro_task_subs WHERE id=?", (sid,)).fetchone()
            if not s:
                return _json({"error": "提交不存在"}, 404)
            if s["status"] == "approved":
                return _json({"error": "已经通过过了"}, 400)
            c.execute("UPDATE mahiro_task_subs SET status='rejected', note=?, "
                      "reviewed_at=?, reviewed_by=? WHERE id=?",
                      (note or "管理员驳回", now, uid, sid))
            c.commit()
        return _json({"ok": True, "message": "已驳回"})


    # ---------- 凭证上传 / 读取（截图 / 视频） ----------
    async def h_upload(self, request):
        uid = self._uid(request)
        if not uid:
            return _json({"error": "token invalid"}, 401)
        ctype = (request.headers.get("Content-Type") or "").lower()
        if "multipart/form-data" not in ctype:
            return _json({"error": "请用 multipart/form-data 上传 file 字段"}, 400)
        try:
            rd = await request.multipart()
        except Exception:
            return _json({"error": "上传格式不对"}, 400)
        field = None
        try:
            while True:
                part = await rd.next()
                if part is None:
                    break
                if getattr(part, "name", "") == "file":
                    field = part
                    break
        except Exception:
            field = None
        if field is None:
            return _json({"error": "没收到 file 字段"}, 400)
        fname = os.path.basename(getattr(field, "filename", "") or "file")
        ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
        if ext == "jpeg":
            ext = "jpg"
        if ext not in _MEDIA_EXT:
            ctype2 = (field.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            ext = _CT_EXT.get(ctype2, "")
        if ext not in _MEDIA_EXT:
            return _json({"error": "只支持图片（jpg/png/webp/gif）或视频（mp4/mov/webm）"}, 400)
        kind = _MEDIA_EXT[ext]
        cap = MEDIA_MAX_VID if kind == "video" else MEDIA_MAX_IMG
        too_big = "视频不能超过 50MB" if kind == "video" else "图片不能超过 10MB"
        try:
            declared = int(request.headers.get("Content-Length") or 0)
        except Exception:
            declared = 0
        if declared and declared > cap + 65536:
            return _json({"error": too_big}, 413)
        name = secrets.token_hex(16) + "." + ext
        path = os.path.join(self.media_dir, name)
        total = 0
        try:
            with open(path, "wb") as f:
                while True:
                    chunk = await field.read_chunk(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > cap:
                        f.close()
                        try:
                            os.remove(path)
                        except OSError:
                            pass
                        return _json({"error": too_big}, 413)
                    f.write(chunk)
        except Exception as e:
            try:
                os.remove(path)
            except OSError:
                pass
            return _json({"error": "上传失败：%s" % str(e)[:100]}, 500)
        if total <= 0:
            try:
                os.remove(path)
            except OSError:
                pass
            return _json({"error": "文件是空的"}, 400)
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO mahiro_task_media(name,uid,kind,orig,size,created_at) "
                      "VALUES(?,?,?,?,?,?)",
                      (name, uid, kind, fname[:120], total, int(time.time())))
            c.commit()
        return _json({"ok": True, "media": {
            "url": "/mahiro/v1/tasks/media/" + name, "kind": kind,
            "name": fname[:120], "size": total}})

    async def h_media(self, request):
        name = (request.match_info.get("name") or "").strip()
        if not MEDIA_NAME_RE.match(name):
            return web.Response(text="not found", status=404)
        path = os.path.join(self.media_dir, name)
        if not os.path.exists(path):
            return web.Response(text="not found", status=404)
        ct = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return web.FileResponse(path, headers={
            "Content-Type": ct,
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        })

    # ---------- Telegram Mini App（任务中心小程序） ----------
    async def h_taskapp(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mahiro_taskapp.html")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="taskapp missing", status=500)
        return web.Response(text=text, content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-cache"})

    async def h_taskapp_js(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mahiro_taskapp_tg.js")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="", status=404)
        return web.Response(text=text, content_type="application/javascript", charset="utf-8",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def h_taskapp_vue(self, request):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mahiro_taskapp_vue.js")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return web.Response(text="", status=404)
        return web.Response(text=text, content_type="application/javascript", charset="utf-8",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def h_webapp_auth(self, request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        user = verify_init_data(str(body.get("initData") or ""), self.cfg.get("bot_token") or "")
        if not user:
            return _json({"error": "initData 校验失败，请在 Telegram 里打开"}, 401)
        try:
            uid = int(user.get("id") or 0)
        except Exception:
            uid = 0
        if not uid:
            return _json({"error": "initData 里没有 user"}, 400)
        now = int(time.time())
        with self._conn() as c:
            r = c.execute("SELECT token FROM mahiro_tokens WHERE user_id=? "
                          "ORDER BY created_at DESC LIMIT 1", (uid,)).fetchone()
            if r:
                tok = r["token"]
                c.execute("UPDATE mahiro_tokens SET last_seen=? WHERE token=?", (now, tok))
            else:
                tok = "mh-" + secrets.token_hex(24)
                c.execute("INSERT INTO mahiro_tokens(token,user_id,username,first_name,"
                          "created_at,last_seen) VALUES(?,?,?,?,?,?)",
                          (tok, uid, user.get("username"), user.get("first_name"), now, now))
            c.commit()
        return _json({"ok": True, "token": tok, "user_id": uid,
                      "username": user.get("username"), "first_name": user.get("first_name"),
                      "credits": self._balance(uid),
                      "is_admin": uid in self._admin_ids()})

    async def h_options(self, request):
        return web.Response(status=204, headers=CORS)


def install(app, bot):
    m = MahiroTasks(bot)
    app.router.add_get("/mahiro/v1/tasks", m.h_list)
    app.router.add_post("/mahiro/v1/tasks/admin/create", m.h_admin_create)
    app.router.add_post("/mahiro/v1/tasks/admin/update", m.h_admin_update)
    app.router.add_post("/mahiro/v1/tasks/admin/delete", m.h_admin_delete)
    app.router.add_get("/mahiro/v1/tasks/admin/subs", m.h_admin_subs)
    app.router.add_post("/mahiro/v1/tasks/admin/review", m.h_admin_review)
    app.router.add_post("/mahiro/v1/tasks/upload", m.h_upload)
    app.router.add_get("/mahiro/v1/tasks/media/{name}", m.h_media)
    app.router.add_post("/mahiro/v1/tasks/{tid}/submit", m.h_submit)
    app.router.add_post("/mahiro/v1/tasks/webapp/auth", m.h_webapp_auth)
    app.router.add_get("/mahiro/taskapp", m.h_taskapp)
    app.router.add_get("/mahiro/taskapp/", m.h_taskapp)
    app.router.add_get("/mahiro/taskapp.js", m.h_taskapp_js)
    app.router.add_get("/mahiro/taskapp/vue.js", m.h_taskapp_vue)
    return m
