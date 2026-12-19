#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""模式级工作目录：切到某个模式时，把沙箱工作目录换到指定宿主目录（如 /opt/apk-reverse）。

用法（tool 层）：
    tools.set_workdir_root(chat_id, "/opt/apk-reverse")   # 进入模式
    tools.set_workdir_root(chat_id, None)                 # 退出模式 -> 回默认 /workspace/u/<uid>

规则：
  1. 只认 TOOLS 白名单里的根目录，别的路径一律忽略（模型/用户都无法指到任意目录）；
  2. 子目录固定为 <root>/workspace/u/<uid>，不同用户互不可见；
  3. 模式根目录直接跑在宿主上（不套容器）：那里放的是真工具链（jadx/apktool/java），
     沙箱容器里没有；套容器等于让模型「有环境」却跑不动；
  4. 同一 chat 并发跑多条时用 ContextVar，避免模式会话与普通会话互相污染。
"""
import os
import re
import contextvars
import shlex

# 允许被模式接管的工作根目录（宿主绝对路径，末尾不带 /）
TOOLS = {
    "/opt/apk-reverse": "APK 逆向 / Web 渗透工具箱（jadx、apktool、ghidra、nuclei…）",
}

_ROOT = contextvars.ContextVar("workdir_root", default=None)
_CHAT = contextvars.ContextVar("workdir_chat", default=0)

_SAFE = re.compile(r"^[A-Za-z0-9._@+-]+$")


def set_workdir_root(chat_id, root):
    """登记某个会话的工作根目录；root 不在白名单就清空（回默认沙箱）。"""
    cid = int(chat_id or 0)
    if root and root in TOOLS:
        _WORKDIRS[cid] = root
    else:
        _WORKDIRS.pop(cid, None)


_WORKDIRS = {}


def root_of(chat_id):
    return _WORKDIRS.get(int(chat_id or 0))


def bind(chat_id):
    """在工具执行前调用：把当前会话的根目录绑进 ContextVar。"""
    _ROOT.set(_WORKDIRS.get(int(chat_id or 0)))
    _CHAT.set(int(chat_id or 0))


def current_root():
    return _ROOT.get()


def safe_uid(uid):
    """uid 只允许数字/字母/下划线，挡掉路径穿越。"""
    s = str(uid or "0")
    return s if _SAFE.match(s) else re.sub(r"[^A-Za-z0-9_]", "", s) or "0"


def host_workdir(uid, root=None):
    """该 uid 在指定根目录下的宿主工作目录：<root>/workspace/u/<uid>。"""
    r = root or current_root()
    if not r:
        return None
    return os.path.join(r, "workspace", "u", safe_uid(uid))


def ensure_host_workdir(uid, root=None):
    """宿主侧建目录并校验可写；失败返回 None。"""
    p = host_workdir(uid, root)
    if not p:
        return None
    try:
        os.makedirs(p, exist_ok=True)
        probe = os.path.join(p, ".probe")
        with open(probe, "w") as f:
            f.write("1")
        os.remove(probe)
    except Exception:
        return None
    return p


def describe(root=None):
    r = root or current_root()
    return TOOLS.get(r, "")
