#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""REA（rea-agents）接入层：MCP stdio 客户端 + CLI 兜底。

REA 是 Node 写的逆向框架，对外两种入口：
  1) MCP server：node scripts/rea.mjs mcp，JSON-RPC 2.0 over stdio，tools/list + tools/call
  2) CLI：node scripts/rea.mjs <command> [args] --json

本模块做三件事：
  - 常驻一个 MCP 子进程，懒启动，握手一次，工具表缓存到 data/rea_tools.json
  - call(tool, args) 走 MCP；MCP 起不来或调用超时就落 CLI（同名命令 + --json）
  - 输出统一截断成给模型看的纯文本，原始 JSON 存到 data/rea_out/<ts>-<tool>.json
"""
import asyncio
import json
import logging
import os
import shutil
import time

log = logging.getLogger("rea")

BASE = os.path.dirname(os.path.abspath(__file__))
REA_HOME = os.environ.get("WB_REA_HOME", "/opt/rea")
REA_ENTRY = os.path.join(REA_HOME, "node_modules/rea-agents/scripts/rea.mjs")
_N22 = "/opt/node22/bin/node"
NODE = (os.environ.get("WB_REA_NODE")
        or (_N22 if os.path.exists(_N22) else (shutil.which("node") or "/usr/local/bin/node")))
DATA = os.path.join(BASE, "data")
TOOLS_CACHE = os.path.join(DATA, "rea_tools.json")
OUT_DIR = os.path.join(DATA, "rea_out")
PROTO = "2024-11-05"
MAX_TEXT = 6000


def installed():
    return os.path.exists(REA_ENTRY) and os.path.exists(NODE)


class ReaError(Exception):
    pass


class ReaMCP:
    """一个常驻 MCP 会话。进程死了自动重启，最多重试 1 次。"""

    def __init__(self):
        self.proc = None
        self.tools = []
        self.tools_ts = 0.0
        self.lock = asyncio.Lock()
        self._id = 0

    # ------------------------------------------------------------ 进程
    async def _spawn(self):
        if not installed():
            raise ReaError("REA 未安装：缺 %s 或 %s" % (REA_ENTRY, NODE))
        env = dict(os.environ)
        env.setdefault("REA_NO_TELEMETRY", "1")
        env.setdefault("NO_COLOR", "1")
        self.proc = await asyncio.create_subprocess_exec(
            NODE, REA_ENTRY, "mcp",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=REA_HOME, env=env, limit=64 * 1024 * 1024)
        r = await self._rpc("initialize", {
            "protocolVersion": PROTO,
            "capabilities": {},
            "clientInfo": {"name": "wbbot2", "version": "1"},
        }, timeout=60)
        await self._notify("notifications/initialized", {})
        log.info("rea mcp up server=%s", (r.get("serverInfo") or {}).get("name"))
        return r

    async def _kill(self):
        p, self.proc = self.proc, None
        if p and p.returncode is None:
            try:
                p.kill()
            except Exception:
                pass
        if p:
            try:
                await asyncio.wait_for(p.wait(), timeout=5)
            except Exception:
                pass

    async def ensure(self):
        if self.proc and self.proc.returncode is None:
            return
        await self._kill()
        await self._spawn()

    # ------------------------------------------------------------ RPC
    async def _send(self, obj):
        line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        self.proc.stdin.write(line)
        await self.proc.stdin.drain()

    async def _notify(self, method, params):
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def _rpc(self, method, params, timeout=120):
        self._id += 1
        mid = self._id
        await self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise ReaError("MCP %s 超时 %ss" % (method, timeout))
            raw = await asyncio.wait_for(self.proc.stdout.readline(), timeout=left)
            if not raw:
                err = b""
                try:
                    err = await asyncio.wait_for(self.proc.stderr.read(4000), timeout=3)
                except Exception:
                    pass
                raise ReaError("MCP 进程退出 %s: %s" % (self.proc.returncode,
                                                        err.decode("utf-8", "ignore")[:400]))
            line = raw.decode("utf-8", "ignore").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if msg.get("id") != mid:
                continue  # 通知或别的响应，丢掉
            if "error" in msg:
                e = msg["error"]
                raise ReaError("%s: %s" % (e.get("code"), (e.get("message") or "")[:400]))
            return msg.get("result") or {}

    # ------------------------------------------------------------ 工具
    async def list_tools(self, force=False):
        if self.tools and not force and time.time() - self.tools_ts < 3600:
            return self.tools
        await self.ensure()
        out, cursor = [], None
        for _ in range(20):
            params = {"cursor": cursor} if cursor else {}
            r = await self._rpc("tools/list", params, timeout=90)
            out.extend(r.get("tools") or [])
            cursor = r.get("nextCursor")
            if not cursor:
                break
        self.tools = out
        self.tools_ts = time.time()
        os.makedirs(DATA, exist_ok=True)
        json.dump(out, open(TOOLS_CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        log.info("rea tools listed n=%d", len(out))
        return out

    async def call(self, tool, args, timeout=240):
        await self.ensure()
        r = await self._rpc("tools/call", {"name": tool, "arguments": args or {}}, timeout=timeout)
        return r


_REA = ReaMCP()


def _cli(cmd, args, timeout=240):
    """CLI 兜底：node rea.mjs <cmd-dashed> --json [--key=value ...]"""
    argv = [NODE, REA_ENTRY, (cmd or "").replace("_", "-"), "--json"]
    for k, v in (args or {}).items():
        if v is True:
            argv.append("--%s" % k.replace("_", "-"))
        elif v in (False, None):
            continue
        else:
            argv.append("--%s=%s" % (k.replace("_", "-"), v))
    t0 = time.time()
    p = __import__("subprocess").run(argv, cwd=REA_HOME, capture_output=True,
                                     timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "ignore"), p.stderr.decode("utf-8", "ignore"), time.time() - t0


def _flatten(res):
    """MCP tools/call 结果 → 纯文本。"""
    parts = []
    for c in (res.get("content") or []):
        if isinstance(c, dict):
            if c.get("type") == "text":
                parts.append(c.get("text") or "")
            else:
                parts.append(json.dumps(c, ensure_ascii=False)[:2000])
    txt = "\n".join(p for p in parts if p)
    if not txt:
        txt = json.dumps(res, ensure_ascii=False)
    return txt


def _dump(tool, payload):
    os.makedirs(OUT_DIR, exist_ok=True)
    try:  # 只留最近 200 份全量结果，别把盘塞满
        olds = sorted(os.listdir(OUT_DIR))
        if len(olds) > 200:
            for n in olds[:len(olds) - 200]:
                os.remove(os.path.join(OUT_DIR, n))
    except Exception:
        pass
    name = "%s-%s.json" % (time.strftime("%Y%m%d-%H%M%S"), tool.replace("/", "_"))
    path = os.path.join(OUT_DIR, name)
    try:
        open(path, "w", encoding="utf-8").write(
            payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=1))
    except Exception:
        return ""
    return path


def _summ(txt, limit=MAX_TEXT):
    """Evidence JSON 动辄几十 KB：抽关键字段压成一行，全文另存。"""
    try:
        obj = json.loads(txt)
    except Exception:
        return txt
    if isinstance(obj, dict):
        keep = {}
        for k in ("evidence_id", "operation", "subject", "provider", "parameters",
                  "normalized_result", "unknowns", "limitations", "error"):
            if k in obj:
                keep[k] = obj[k]
        if keep:
            txt = json.dumps(keep, ensure_ascii=False, separators=(",", ":"))
    return txt


async def call(tool, args=None, timeout=240):
    """调用一个 REA 工具，返回给模型看的文本。MCP 失败落 CLI。"""
    args = args or {}
    t0 = time.time()
    try:
        res = await _REA.call(tool, args, timeout=timeout)
        txt = _flatten(res)
        path = _dump(tool, txt)
        txt = _summ(txt)
        flag = " ERROR" if res.get("isError") else ""
        head = "[rea:%s%s %.1fs%s]\n" % (tool, flag, time.time() - t0,
                                          (" 全量=" + path) if path else "")
        return head + (txt if len(txt) <= MAX_TEXT else
                       txt[:MAX_TEXT] + "\n…（截断，全文见 %s）" % path)
    except Exception as e:
        log.warning("rea mcp call failed tool=%s err=%s -> cli fallback", tool, e)
        rc, out, err, dt = _cli(tool, args, timeout=timeout)
        body = _summ(out.strip() or err.strip())
        path = _dump(tool, out.strip() or err.strip())
        head = "[rea-cli:%s rc=%d %.1fs%s]\n" % (tool, rc, dt,
                                                 (" 全量=" + path) if path else "")
        return head + (body if len(body) <= MAX_TEXT else
                       body[:MAX_TEXT] + "\n…（截断，全文见 %s）" % path)


async def tools(force=False):
    """工具清单 [{name, description, inputSchema}]；MCP 起不来读缓存。"""
    try:
        return await _REA.list_tools(force=force)
    except Exception as e:
        log.warning("rea list_tools failed: %s", e)
        if os.path.exists(TOOLS_CACHE):
            try:
                return json.load(open(TOOLS_CACHE, encoding="utf-8"))
            except Exception:
                return []
        return []


def tool_names():
    """同步取名字清单（只读缓存，给提示词/描述用）。"""
    try:
        data = json.load(open(TOOLS_CACHE, encoding="utf-8"))
        return [t.get("name") for t in data if t.get("name")]
    except Exception:
        return []


async def warm():
    """服务启动时预热：拉起 MCP、刷新工具表。"""
    if not installed():
        log.warning("rea not installed, skip warm")
        return 0
    n = len(await tools(force=True))
    log.info("rea warm done tools=%d", n)
    return n


async def shutdown():
    await _REA._kill()
