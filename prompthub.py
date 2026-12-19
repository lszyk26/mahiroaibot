#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""提示词热管理：TG 在线读写 + 自动备份 + 一键复原。

设计约束：
- 白名单，只允许动这几个文件，别的一律拒。
- 每次写入前先备份，备份目录按时间戳留 20 份，能逐份回滚。
- 原子写：先写 .tmp 再 os.replace，写一半断电不会留半截文件。
- 写完全部清 prompt_cache，下一句对话立刻用新词，不用重启。
"""
import difflib
import logging
import os
import shutil
import time

log = logging.getLogger("prompthub")

BASE = os.path.dirname(os.path.abspath(__file__))
BACKUP_DIR = os.path.join(BASE, "prompt_backups")
FACTORY_DIR = os.path.join(BASE, "prompt_factory")
AUDIT_LOG = os.path.join(BASE, "data", "prompt_audit.log")

# 每个名字的中文说明：名字 -> (中文名, 这份是干什么的, 改了会怎样, 常用改法示例)
EXPLAIN = {
    "jb": (
        "主破甲（唯一提示词）",
        "整份直接作为 system 送上游：角色、意图路由、工具执行、输出规矩全在里面，约 4.7 万字。",
        "改这份等于换整个行为内核。删短会让回答变保守，改长每次请求更贵。",
        '要微调就发 /prompt_append_jb 你的补充要求，不要整体覆盖。',
    ),
}

# 可在线编辑的提示词文件：别名 -> (文件名, 说明, 最小字节, 最大字节)
EDITABLE = {
    "jb": ("prompt_jb.txt", "主破甲（唯一提示词，整段生效）", 1000, 200000),
}

MAX_BACKUPS = 20


class PromptHub:
    def __init__(self, bot):
        self.bot = bot
        os.makedirs(BACKUP_DIR, exist_ok=True)
        os.makedirs(FACTORY_DIR, exist_ok=True)
        self._seed_factory()

    # ---------------------------------------------------------------- 基础
    @staticmethod
    def files():
        return {k: v[0] for k, v in EDITABLE.items()}

    def path_of(self, alias):
        item = EDITABLE.get(alias)
        if not item:
            return None
        return os.path.join(BASE, item[0])

    def _seed_factory(self):
        """首次运行把当前内容存成出厂快照，之后 reset 就回到这一版。"""
        for alias, (fname, _, _, _) in EDITABLE.items():
            src = os.path.join(BASE, fname)
            dst = os.path.join(FACTORY_DIR, fname)
            if os.path.exists(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)
                log.info("factory snapshot %s", fname)

    def info(self, alias):
        item = EDITABLE.get(alias)
        if not item:
            return None
        fname, desc, lo, hi = item
        path = os.path.join(BASE, fname)
        if not os.path.exists(path):
            return {"alias": alias, "file": fname, "desc": desc, "exists": False,
                    "size": 0, "mtime": 0, "lines": 0, "backups": 0, "factory": False}
        st = os.stat(path)
        txt = open(path, encoding="utf-8", errors="replace").read()
        return {
            "alias": alias, "file": fname, "desc": desc, "exists": True,
            "size": st.st_size, "mtime": int(st.st_mtime),
            "lines": txt.count("\n") + 1, "chars": len(txt),
            "backups": len(self.backups(alias)),
            "factory": os.path.exists(os.path.join(FACTORY_DIR, fname)),
            "bounds": (lo, hi),
        }

    def read(self, alias):
        path = self.path_of(alias)
        if not path or not os.path.exists(path):
            return None
        return open(path, encoding="utf-8", errors="replace").read()

    # ---------------------------------------------------------------- 备份
    def backups(self, alias):
        item = EDITABLE.get(alias)
        if not item:
            return []
        fname = item[0]
        out = []
        for n in os.listdir(BACKUP_DIR):
            if n.startswith(fname + ".") and n.endswith(".bak"):
                p = os.path.join(BACKUP_DIR, n)
                out.append({"name": n, "path": p, "size": os.path.getsize(p),
                            "ts": int(os.path.getmtime(p))})
        out.sort(key=lambda x: x["ts"], reverse=True)
        return out

    def _snapshot(self, alias, tag="edit"):
        path = self.path_of(alias)
        if not path or not os.path.exists(path):
            return None
        fname = EDITABLE[alias][0]
        ts = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(BACKUP_DIR, "%s.%s-%s.bak" % (fname, ts, tag))
        shutil.copy2(path, dst)
        keep = sorted(
            [n for n in os.listdir(BACKUP_DIR)
             if n.startswith(fname + ".") and n.endswith(".bak")],
            key=lambda n: os.path.getmtime(os.path.join(BACKUP_DIR, n)), reverse=True)
        for old in keep[MAX_BACKUPS:]:
            os.remove(os.path.join(BACKUP_DIR, old))
        return dst

    # ---------------------------------------------------------------- 写
    def write(self, alias, text, actor=0, tag="edit"):
        item = EDITABLE.get(alias)
        if not item:
            return False, "没有这个提示词：%s" % alias
        fname, _, lo, hi = item
        if not isinstance(text, str):
            return False, "内容不是文本"
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        n = len(text.encode("utf-8"))
        if n < lo:
            return False, "%s 太短了：%d 字节，至少要 %d 字节" % (fname, n, lo)
        if n > hi:
            return False, "%s 太大了：%d 字节，上限 %d 字节" % (fname, n, hi)
        path = os.path.join(BASE, fname)
        bak = self._snapshot(alias, tag)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        self._after_write(alias, actor, tag, len(text), bak)
        return True, "写好了：%s，%d 字符 %d 字节" % (fname, len(text), n)

    def append(self, alias, text, actor=0):
        cur = self.read(alias)
        text = (text or "").strip()
        if not text:
            return False, "追加内容为空"
        if cur is None:
            # 文件还不存在（比如 extra），追加就等于新建
            return self.write(alias, text + "\n", actor=actor, tag="append-new")
        return self.write(alias, cur.rstrip() + "\n\n" + text + "\n", actor=actor, tag="append")

    def restore(self, alias, backup_name=None, actor=0):
        item = EDITABLE.get(alias)
        if not item:
            return False, "没有这个提示词：%s" % alias
        baks = self.backups(alias)
        if not baks:
            return False, "还没有任何备份可以复原"
        target = None
        if backup_name:
            key = backup_name.strip()
            for b in baks:                      # 先全名精确命中
                if b["name"] == key:
                    target = b
                    break
            if not target:                      # 再前缀命中
                for b in baks:
                    if b["name"].startswith(key):
                        target = b
                        break
            if not target:                      # 最后子串命中（手机上只记得时间戳也能用）
                for b in baks:
                    if key in b["name"]:
                        target = b
                        break
            if not target:
                return False, "找不到这份备份：%s" % key
        else:
            target = baks[0]
        txt = open(target["path"], encoding="utf-8", errors="replace").read()
        path = os.path.join(BASE, item[0])
        self._snapshot(alias, "pre-restore")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(txt)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        self._after_write(alias, actor, "restore:" + target["name"], len(txt), target["path"])
        return True, "已复原到 %s（%d 字符）" % (target["name"], len(txt))

    def delete(self, alias, actor=0):
        """把某个可缺省提示词删掉（只允许 extra 这类非必需的）。"""
        item = EDITABLE.get(alias)
        if not item:
            return False, "没有这个提示词：%s" % alias
        fname, _, lo, _ = item
        if lo > 0:
            return False, "%s 是必需文件，停用会让系统提示缺块，改用 /prompt_undo_%s 退回旧版" % (fname, alias)
        path = os.path.join(BASE, fname)
        if not os.path.exists(path):
            return False, "%s 本来就不存在" % fname
        self._snapshot(alias, "pre-delete")
        os.remove(path)
        self._after_write(alias, actor, "delete", 0, None)
        return True, "%s 已删除，退回发 /prompt_undo_%s" % (fname, alias)

    def reset_factory(self, alias, actor=0):
        item = EDITABLE.get(alias)
        if not item:
            return False, "没有这个提示词：%s" % alias
        fname = item[0]
        src = os.path.join(FACTORY_DIR, fname)
        if not os.path.exists(src):
            return False, "没有出厂快照，没法复位"
        txt = open(src, encoding="utf-8", errors="replace").read()
        return self.write(alias, txt, actor=actor, tag="reset")

    def diff(self, alias, backup_name=None):
        cur = self.read(alias) or ""
        baks = self.backups(alias)
        if not baks:
            return "还没有备份可以对比"
        b = baks[0]
        if backup_name:
            for x in baks:
                if x["name"].startswith(backup_name):
                    b = x
                    break
        old = open(b["path"], encoding="utf-8", errors="replace").read()
        d = list(difflib.unified_diff(old.splitlines(), cur.splitlines(),
                                      fromfile=b["name"], tofile="当前", lineterm="", n=2))
        if not d:
            return "当前内容和备份完全一致"
        if len(d) > 120:
            d = d[:120] + ["…（差异太多，已截断，用 /prompt show 看全文）"]
        return "\n".join(d)

    # ---------------------------------------------------------------- 打包导出
    def dump_all(self, sep=True):
        """把所有提示词拼成一份纯文本，方便一次性复制或存档。"""
        chunks = []
        for alias, (fname, desc, _, _) in EDITABLE.items():
            path = os.path.join(BASE, fname)
            body = open(path, encoding="utf-8", errors="replace").read() if os.path.exists(path) else ""
            if sep:
                chunks.append("=" * 60)
                chunks.append("# %s ｜ %s ｜ %s ｜ %d 字节%s"
                              % (alias, fname, desc, len(body.encode()),
                                 "" if body else "（未启用）"))
                chunks.append("=" * 60)
            if body:
                chunks.append(body.rstrip())
            chunks.append("")
        return "\n".join(chunks)

    def all_rows(self):
        """给清单用的结构化数据。"""
        out = []
        for alias, (fname, desc, lo, hi) in EDITABLE.items():
            i = self.info(alias)
            out.append({
                "alias": alias, "file": fname, "desc": desc,
                "exists": i["exists"], "chars": i.get("chars", 0),
                "lines": i.get("lines", 0), "backups": i["backups"],
                "mtime": i["mtime"], "size": i["size"],
            })
        return out

    # ---------------------------------------------------------------- 杂项
    def last_changed(self):
        """最近改过的那份提示词，供省略名字时兜底。"""
        best, best_mt = None, -1
        for alias, (fname, _, _, _) in EDITABLE.items():
            path = os.path.join(BASE, fname)
            if not os.path.exists(path):
                continue
            mt = os.path.getmtime(path)
            if mt > best_mt:
                best, best_mt = alias, mt
        return best or "persona"

    def _after_write(self, alias, actor, tag, chars, bak):
        try:
            self.bot.prompt_cache.clear()
        except Exception:
            pass
        os.makedirs(os.path.dirname(AUDIT_LOG), exist_ok=True)
        with open(AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write("%s uid=%s alias=%s tag=%s chars=%d bak=%s\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), actor, alias, tag, chars,
                os.path.basename(bak) if bak else "-"))
        log.info("prompt %s %s chars=%d actor=%s", alias, tag, chars, actor)
