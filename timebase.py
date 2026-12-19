#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""统一时间基准：北京时间（UTC+8）。

背景：服务器跑在 UTC（/etc/timezone = Etc/UTC），而产品面向中国用户。
签到（storage.cn_day）和高峰计价（channels.now_local）早就按 UTC+8 切日，
但日额度、邀请日上限、管理端报表和所有时间展示仍用 time.localtime（=UTC），
于是同一个「今天」出现两个日期、屏幕上的时间整体差 8 小时。

约定：
  1) 库里一律存 epoch 秒，本模块只负责「怎么解释这个秒」，不改任何存量数据；
  2) 只用固定 UTC+8（中国无夏令时），不引入 tzdata 依赖；
  3) 全部基于 aware datetime，结果与进程 TZ 无关（测试会在 TZ=UTC /
     Asia/Shanghai 两种环境下断言结果一致）；
  4) 业务「一天」= 北京时间 00:00–24:00，与签到、日额度、邀请日上限同口径。

用法：
  from timebase import cn_day, cn_day_start, fmt
  cn_day()                 -> "2026-12-05"
  cn_day(-1)               -> 昨天
  cn_day_start()           -> 北京当日 00:00 的 epoch
  fmt(ts)                  -> "12-05 08:30"（展示统一入口）
"""
import datetime
import time

CN_TZ = datetime.timezone(datetime.timedelta(hours=8))


def cn_now():
    """当前时间（北京时间，aware datetime）。"""
    return datetime.datetime.now(CN_TZ)


def cn_dt(ts=None):
    """epoch 秒 -> 北京时间 aware datetime；None = 现在。"""
    if ts is None:
        return cn_now()
    return datetime.datetime.fromtimestamp(float(ts), CN_TZ)


def cn_day(offset=0, ts=None):
    """北京时间的日期字符串 YYYY-MM-DD（offset 单位：天）。"""
    d = cn_dt(ts) + datetime.timedelta(days=int(offset or 0))
    return d.strftime("%Y-%m-%d")


def cn_day_start(ts=None):
    """北京时间「当日 00:00」的 epoch 秒。

    用 aware datetime 的 timestamp()，不经过 mktime，因此与进程 TZ 无关。
    """
    d = cn_dt(ts)
    d = d.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def cn_hour(ts=None):
    """北京时间的小时数（0-23），高峰/平峰判定用。"""
    return cn_dt(ts).hour


def fmt(ts=None, pattern="%m-%d %H:%M"):
    """把 epoch 秒格式化成北京时间字符串；None = 现在。"""
    return cn_dt(ts).strftime(pattern)


def fmt_now(pattern="%m-%d %H:%M"):
    """当前北京时间字符串。"""
    return cn_now().strftime(pattern)


def now_text():
    """给模型/用户看的完整本地时间，形如 2026-12-05 08:30:00 CST (UTC+0800)。"""
    return cn_now().strftime("%Y-%m-%d %H:%M:%S") + " CST (UTC+0800)"


__all__ = ["CN_TZ", "cn_now", "cn_dt", "cn_day", "cn_day_start", "cn_hour",
           "fmt", "fmt_now", "now_text"]
