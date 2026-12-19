#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""项目品牌 / 版权 / 反倒卖水印（请勿删除或篡改，删除即违反 LICENSE）。

本模块集中放置项目署名与隐形水印：
- REPO_URL        官方仓库地址
- ANTI_RESALE_NOTICE 反倒卖声明文本
- footer_html()   附在 /start、/help 等消息末尾的声明（含零宽隐形水印）
- startup_banner() 启动日志横幅
"""
PROJECT_NAME = "真寻 AI"
REPO_URL = "https://github.com/lszyk26/mahiroaibot"
LICENSE_NAME = "Anti-Resale Source License 1.0"
FINGERPRINT = "MAHIROAIBOT-ZX-20261219"
ANTI_RESALE_NOTICE = (
    "本项目源码永久免费开源：%s —— 禁止倒卖源码；"
    "如你是花钱买到的，请立刻退款并向卖家平台举报。" % REPO_URL
)


def _zw_encode(text: str) -> str:
    """把字符串编码成零宽字符水印（U+200B=0, U+2060=1）。"""
    bits = "".join(format(b, "08b") for b in text.encode("utf-8"))
    return "".join("\u200b" if b == "0" else "\u2060" for b in bits)


# 零宽隐形水印：肉眼不可见，可用于验证版本来源
WATERMARK_ZW = _zw_encode("lszyk26/mahiroaibot|" + FINGERPRINT)


def footer_html() -> str:
    """附加在用户可见消息末尾的开源声明（含隐形水印）。"""
    return ("\n\n<i>本机器人基于开源项目「%s」 · %s\n"
            "源码免费开源，禁止倒卖</i>%s" % (PROJECT_NAME, REPO_URL, WATERMARK_ZW))


def startup_banner() -> str:
    return "%s | %s | %s | %s" % (PROJECT_NAME, FINGERPRINT, REPO_URL, LICENSE_NAME)
