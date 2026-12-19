# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""config.json 的安全读写：文件锁 + 读-改-写 + 原子落盘 + 备份。

背景：
  admin.py 的 save_cfg 是「整份 json.dump」，rate_sync.py 也是「读全量→改一处→
  整份写回」。两个进程并发时，后来的写会用旧快照把先写的改动覆盖掉——
  管理端刚加完模型，汇率同步一跑就没了。

用法：
  cfg = configstore.mutate(PATH, lambda c: c["channels"]["wb"].update(...))
  # mutate 返回写盘后的新 dict，调用方用它替换内存里的 self.cfg
"""
import fcntl
import json
import os
import shutil
import time

BACKUP_KEEP = 3


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _backup(path, keep=BACKUP_KEEP):
    """轮转式备份：只保留最近 keep 份 .bak-models-*，不碰别的 .bak。"""
    if not os.path.exists(path):
        return ""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = "%s.bak-models-%s" % (path, stamp)
    try:
        shutil.copy2(path, dst)
    except Exception:
        return ""
    try:
        base = os.path.dirname(path) or "."
        name = os.path.basename(path) + ".bak-models-"
        olds = sorted(f for f in os.listdir(base) if f.startswith(name))
        for f in olds[:-keep]:
            os.remove(os.path.join(base, f))
    except Exception:
        pass
    return dst


def write(path, cfg, backup=True, keep=BACKUP_KEEP):
    """原子写：临时文件 + os.replace，避免写一半留下半个 JSON。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if backup:
        _backup(path, keep)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    return cfg


def mutate(path, fn, backup=True, keep=BACKUP_KEEP):
    """锁内读-改-写。fn(cfg) 就地修改；异常时不落盘。"""
    lock_path = path + ".lock"
    with open(lock_path, "a+") as lk:
        fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
        try:
            cfg = load(path)
            fn(cfg)
            write(path, cfg, backup=backup, keep=keep)
            return cfg
        finally:
            fcntl.flock(lk.fileno(), fcntl.LOCK_UN)


def snapshot(path):
    """只读快照（带文件锁，防止读到写一半）。"""
    lock_path = path + ".lock"
    with open(lock_path, "a+") as lk:
        fcntl.flock(lk.fileno(), fcntl.LOCK_SH)
        try:
            return load(path)
        finally:
            fcntl.flock(lk.fileno(), fcntl.LOCK_UN)