# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""群发通知：读 notice.html，逐个用户发 sendMessage。

用法：
  python broadcast.py              全部未封禁用户
  python broadcast.py --dry        只统计，不发
  python broadcast.py --uid 123    只发一个
  python broadcast.py --file x.html --parse HTML|None

限速：每条间隔 0.12 秒；撞 429 读 retry_after 等待后重试，最多 3 次。
失败原因原样记录（403 用户拉黑 / 400 chat 不存在 / 429 限流）。
"""
import argparse
import asyncio
import json
import os
import sqlite3
import sys

import aiohttp

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(BASE, "config.json"), encoding="utf-8"))
API = ((CFG.get("tg_api_base") or "https://api.telegram.org").rstrip("/")
       + "/bot%s/" % CFG["bot_token"])


def targets(only_uid=None):
    conn = sqlite3.connect(CFG["db"])
    conn.row_factory = sqlite3.Row
    if only_uid:
        rows = conn.execute("SELECT user_id FROM users WHERE user_id=?", (int(only_uid),)).fetchall()
    else:
        rows = conn.execute(
            "SELECT user_id FROM users WHERE banned=0 ORDER BY last_seen DESC").fetchall()
    conn.close()
    return [r["user_id"] for r in rows]


async def send_one(s, uid, text, parse_mode):
    payload = {"chat_id": uid, "text": text, "disable_web_page_preview": True}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    for _ in range(3):
        try:
            async with s.post(API + "sendMessage", json=payload,
                              timeout=aiohttp.ClientTimeout(total=25)) as r:
                body = await r.json()
        except Exception as e:
            body = {"ok": False, "description": "EXC %s" % str(e)[:80]}
        if body.get("ok"):
            return True, "OK mid=%s" % ((body.get("result") or {}).get("message_id"))
        if body.get("error_code") == 429:
            wait = int((body.get("parameters") or {}).get("retry_after", 3)) + 1
            print("  429 uid=%s 等 %ss" % (uid, wait))
            await asyncio.sleep(wait)
            continue
        return False, "%s %s" % (body.get("error_code"), str(body.get("description") or "")[:80])
    return False, "429 重试耗尽"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=os.path.join(BASE, "notice.html"))
    ap.add_argument("--parse", default="HTML")
    ap.add_argument("--uid", default=None)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    text = open(a.file, encoding="utf-8").read().strip()
    uids = targets(a.uid)
    print("文案 %s ｜ %d 字符 ｜ 目标 %d 个" % (os.path.basename(a.file), len(text), len(uids)))
    if a.dry:
        print(text[:400])
        return 0
    ok = fail = 0
    detail = []
    async with aiohttp.ClientSession() as s:
        async with s.get(API + "getMe", timeout=aiohttp.ClientTimeout(total=20)) as r:
            me = await r.json()
            print("getMe:", me.get("ok"), (me.get("result") or {}).get("username"))
        for uid in uids:
            good, st = await send_one(s, uid, text, a.parse if a.parse != "None" else None)
            ok += 1 if good else 0
            fail += 0 if good else 1
            detail.append((uid, st))
            await asyncio.sleep(0.12)
    print("-" * 60)
    for uid, st in detail:
        print("  %-12s %s" % (uid, st))
    print("-" * 60)
    print("成功 %d ｜ 失败 %d" % (ok, fail))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
