# Anti-Resale Notice (NOTICE)

**English** | [简体中文](NOTICE.zh-CN.md)

**This project (Zhenxun AI - mahiroaibot) is permanently free and public. Reselling the source code in any form is prohibited.**

- Official repository: <https://github.com/lszyk26/mahiroaibot>
- License: Anti-Resale Source License 1.0 (see [LICENSE](LICENSE))
- You MAY: use, modify and deploy it for free, **and run a commercial bot service** (membership fees, credit sales, API quota sales, etc.).
- You MAY NOT: **sell, resell or distribute the source code itself for money** (including modified / rebranded versions, paid tutorials or templates).

## If you paid money for this source code

You were scammed: request a refund immediately, report the seller to their platform, and get the source only from the official repository.

## Built-in origin watermarks (do not remove)

To prevent rebranded resale, the project carries several origin markers:

1. **Source file headers**: every `.py` file / sandbox script starts with the project name, official repo and "resale prohibited" notice.
2. **`branding.py`**: holds `PROJECT_NAME`, `REPO_URL`, `ANTI_RESALE_NOTICE`, `FINGERPRINT`.
3. **No visible declaration in user messages**: `/start` and `/help` only carry an invisible zero-width watermark (next item).
4. **Zero-width watermark**: `branding.WATERMARK_ZW` encodes
   `lszyk26/mahiroaibot|MAHIROAIBOT-ZX-20261219` with U+200B / U+2060. It is appended to `/start` and `/help`
   messages - invisible to the eye, but verifiable programmatically after copying the text.
5. **Startup log**: the process prints
   `project: 真寻 AI | MAHIROAIBOT-ZX-20261219 | https://github.com/lszyk26/mahiroaibot | Anti-Resale Source License 1.0`.

If a sold copy has removed any of the above, it is almost certainly pirated - feel free to report it via an issue on the official repository.
