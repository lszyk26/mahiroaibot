# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""工具层：联网搜索 / 网页读取 / Python 沙箱 / Shell / 时间。

搜索走后端 search-mcp（127.0.0.1:9098，JSON-RPC），网页读取走 aiohttp，
Python/Shell 跑在 /tmp/wbbot-sandbox 下，带超时与输出截断。
"""
import asyncio
import html
import ipaddress
import json
import os
import re
import socket
import subprocess
import time
import urllib.parse

import aiohttp

import rea as rea_mod
import revkit
import workdirs

import timebase as tb

SBX_NAME = os.environ.get("WB_SBX_NAME", "wbsbx")
SBX_HOSTDIR = os.environ.get("WB_SBX_HOSTDIR", "/opt/wbbot/sandbox/workspace")
SANDBOX = SBX_HOSTDIR
SBX_USERS = os.path.join(SBX_HOSTDIR, "u")


def user_workdir(uid):
    """容器内路径：/workspace/u/<uid>。"""
    return "/workspace/u/%d" % int(uid or 0)


def ensure_user_workdir(uid):
    """容器内建目录。容器的 /workspace 是 tmpfs，宿主建了容器里也看不到。"""
    try:
        subprocess.run(["docker", "exec", SBX_NAME, "mkdir", "-p", user_workdir(uid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except Exception:
        pass


async def sbx_user_files(uid):
    """容器内该用户工作区的文件清单（tmpfs 里，宿主侧看不到）。"""
    if not await sbx_alive():
        return []
    ensure_user_workdir(uid)
    try:
        p = await asyncio.create_subprocess_exec(
            "docker", "exec", SBX_NAME, "bash", "-lc",
            "find %s -type f 2>/dev/null | head -500" % user_workdir(uid),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout=20)
        return [x for x in out.decode("utf-8", "ignore").splitlines() if x.strip()]
    except Exception:
        return []


async def sbx_user_wipe(uid):
    """清空该用户在容器里的工作区，返回清掉的文件数。"""
    if not await sbx_alive():
        return 0
    n = len(await sbx_user_files(uid))
    try:
        p = await asyncio.create_subprocess_exec(
            "docker", "exec", SBX_NAME, "bash", "-lc",
            "rm -rf %s/* %s/.[!.]* 2>/dev/null; mkdir -p %s; true"
            % (user_workdir(uid), user_workdir(uid), user_workdir(uid)),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(p.communicate(), timeout=30)
    except Exception:
        pass
    return n
HOST_GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data",
                         "ALLOW_HOST_SHELL")
HOST_GATE_TTL = 1200
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

TOOL_SPEC = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "联网搜索（Bing/Google/DDG/秘塔自动降级），返回标题、URL、摘要。用于查最新消息、文档、价格、CVE 等。",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "搜索词或问题"},
            "count": {"type": "integer", "description": "结果条数，默认 6，最大 10"}},
            "required": ["q"]}}},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "抓取指定 URL 的正文（HTML 转纯文本，自动去脚本/样式），返回前 8000 字。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "完整 http(s) 链接"},
            "max_chars": {"type": "integer", "description": "最多返回多少字，默认 8000"}},
            "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "run_python",
        "description": "在本机沙箱里执行 Python 代码并返回 stdout/stderr（超时 60 秒）。适合算数据、跑脚本、验证代码能否运行。",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "完整 Python 源码"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 60，最大 300"}},
            "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "run_shell",
        "description": "在隔离沙箱容器 wbsbx（不是宿主机）里执行 bash 命令并返回输出，超时默认 60 秒。跑 nmap/curl/目录爆破/写脚本/装包都用它。容器内的 127.0.0.1 是容器自己，不代表宿主；沙箱里看不到宿主的信息。",
        "parameters": {"type": "object", "properties": {
            "cmd": {"type": "string", "description": "完整 shell 命令"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 60，最大 300"}},
            "required": ["cmd"]}}},
    {"type": "function", "function": {
        "name": "send_file",
        "description": ("把文件直接发给用户。两种用法：\n"
                        "1) 文件已经在磁盘上 → 只给 path，服务端读文件发出去（推荐，"
                        "长代码/大文件必须用这个，别把几万行塞进参数）；\n"
                        "2) 内容还在手里 → 给 name + content。\n"
                        "写完 .py/.txt/.js/.md 这类产物后必须调它，只写路径不调用等于没交付。"),
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string",
                     "description": "文件在服务器上的路径（优先用这个），如 /opt/wbbot2/data/rev/u/123/out/client.py"},
            "name": {"type": "string", "description": "文件名，必须带后缀，如 report.md"},
            "content": {"type": "string", "description": "文件的完整内容（文件已存在时不要用它）"},
            "caption": {"type": "string", "description": "随文件附的一句话说明"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "get_time",
        "description": "取服务器当前时间与时区。",
        "parameters": {"type": "object", "properties": {}}}},
]


async def _mcp(session, url, token, name, args, timeout=90):
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": args}}
    sep = "&" if "?" in url else "?"
    full = url + sep + "token=" + urllib.parse.quote(token, safe="")
    async with session.post(full, json=payload,
                            timeout=aiohttp.ClientTimeout(total=timeout)) as r:
        data = await r.json(content_type=None)
    res = data.get("result") or {}
    if data.get("error"):
        return "搜索端返回错误: %s" % json.dumps(data["error"], ensure_ascii=False)[:300]
    parts = []
    for c in res.get("content") or []:
        parts.append(c.get("text") or "")
    return "\n".join(parts) or json.dumps(res, ensure_ascii=False)[:1000]


def _strip_html(raw: str, max_chars: int) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?is)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?is)</(p|div|li|h[1-6]|tr)>", "\n", raw)
    txt = re.sub(r"(?s)<[^>]+>", " ", raw)
    txt = html.unescape(txt)
    txt = re.sub(r"[ \t\u00a0]+", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    return txt[:max_chars]


# ---------------------------------------------------------------- HexStrike MCP
HEX_BASE = "http://127.0.0.1:9877/mcp"
HEX_HDRS = {"Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"}
_HEX = {"sid": None, "ts": 0.0}
HEX_NAMES = set()


def _load_hex_tools():
    import os.path
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hex_tools.json")
    if not os.path.exists(p):
        return []
    try:
        spec = json.load(open(p, encoding="utf-8"))
    except Exception:
        return []
    for s in spec:
        HEX_NAMES.add(s["function"]["name"])
    return spec


async def _hex_session(session):
    """Streamable HTTP 要握手拿 Mcp-Session-Id，缓存 10 分钟。"""
    if _HEX["sid"] and time.time() - _HEX["ts"] < 600:
        return _HEX["sid"]
    payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                          "clientInfo": {"name": "wbbot", "version": "1"}}}
    async with session.post(HEX_BASE, json=payload, headers=HEX_HDRS,
                            timeout=aiohttp.ClientTimeout(total=20)) as r:
        sid = r.headers.get("Mcp-Session-Id") or r.headers.get("mcp-session-id")
        await r.read()
    if not sid:
        raise RuntimeError("hexstrike 未返回 session id")
    _HEX["sid"], _HEX["ts"] = sid, time.time()
    try:
        async with session.post(
                HEX_BASE, json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers={**HEX_HDRS, "Mcp-Session-Id": sid},
                timeout=aiohttp.ClientTimeout(total=8)) as r2:
            await r2.read()
    except Exception:
        pass
    return sid


def _sse_pick(raw):
    """从 SSE 流里挑出 result/error。"""
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            j = json.loads(line[5:].strip())
        except Exception:
            continue
        res = j.get("result") or {}
        if res.get("content"):
            return "\n".join(c.get("text", "") for c in res["content"])[:6000]
        if j.get("error"):
            return "hexstrike error: %s" % json.dumps(j["error"], ensure_ascii=False)[:400]
    try:
        j = json.loads(raw)
        res = j.get("result") or {}
        if res.get("content"):
            return "\n".join(c.get("text", "") for c in res["content"])[:6000]
    except Exception:
        pass
    return ""


HEX_UNSAFE = re.compile(r"[;&|`$<>\\\n\r\t{}]")
HEX_LOOP = re.compile(r"(?:127\.\d{1,3}\.\d{1,3}\.\d{1,3}|localhost|0\.0\.0\.0|\[?::1\]?)", re.I)


def hex_guard(args):
    """hexstrike 的参数最终会被拼进宿主 shell（server 端 shell=True）。
    这里是第一道闸：任何 shell 元字符直接拒绝，不让它出笼子。"""
    for k, v in (args or {}).items():
        if isinstance(v, str):
            m = HEX_UNSAFE.search(v)
            if m:
                return ("参数「%s」含 shell 元字符 %r，已拒绝。"
                        "要多步操作请用 run_shell（容器里跑）。" % (k, m.group(0)))
            if len(v) > 400:
                return "参数「%s」超长（>400 字），已拒绝" % k
            if k in ("target", "url", "domain", "host", "additional_args") and HEX_LOOP.search(v):
                return ("禁止扫描本机 / 回环地址（%s=%s），换个外部目标。"
                        % (k, v[:60]))


# 扫描类工具的硬超时（秒）：跑不完就放弃等待，别把整轮挂住
HEX_TIMEOUT = {
    "nuclei_scan": 100,
    "nmap_scan": 90,
    "sqlmap_scan": 100,
    "ffuf_scan": 70,
    "subfinder_scan": 60,
    "wafw00f_scan": 45,
    "httpx_probe": 40,
}


async def _hex_call(session, name, args, timeout=90):
    try:
        await _hex_session(session)
    except Exception as e:
        return "hexstrike 握手失败: %s" % str(e)[:160]
    payload = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
               "params": {"name": name, "arguments": args}}
    for attempt in (1, 2):
        hdrs = {**HEX_HDRS, "Mcp-Session-Id": _HEX["sid"]}
        try:
            async with session.post(HEX_BASE, json=payload, headers=hdrs,
                                    timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                raw = await r.text()
                if r.status in (400, 404):
                    _HEX["sid"] = None
                    if attempt == 1:
                        await _hex_session(session)
                        continue
                out = _sse_pick(raw)
                if out:
                    return out
                return (raw or "")[:1500] or "(hexstrike 空返回)"
        except (asyncio.TimeoutError, aiohttp.ServerTimeoutError):
            # 超时不重试：重试等于把等待时间翻倍，用户看到的就是「卡住」
            return "hexstrike 超过 %d 秒未返回，已放弃等待" % timeout
        except Exception as e:
            if attempt == 2:
                return "hexstrike 调用失败: %s" % str(e)[:200]
    return "hexstrike 调用失败"


HEX_SPEC = _load_hex_tools()
TOOL_SPEC = TOOL_SPEC + HEX_SPEC

# ---------------------------------------------------------------- 逆向 / 产物工具
REV_SPEC = [
    {"type": "function", "function": {
        "name": "apk_recon",
        "description": "下载或定位 APK，直接读二进制 AndroidManifest.xml（秒级），返回包名/版本/"
                       "权限/导出组件/加固库/dex 与 so 结构。逆向 APK、判加固、找入口点时先调它。"
                       "要 smali 就把 full 设 true（大包慢几十秒）。",
        "parameters": {"type": "object", "properties": {
            "target": {"type": "string", "description": "APK 的 http(s) 链接，或容器内路径"},
            "full": {"type": "boolean", "description": "true 时再用 apktool 解 smali，默认 false"},
            "timeout": {"type": "integer", "description": "秒，默认 240"}},
            "required": ["target"]}}},
    {"type": "function", "function": {
        "name": "jadx_decompile",
        "description": "用 jadx 反编译 APK/dex 成 Java 源码，可按关键字搜索并返回 file:line。"
                       "后台跑，最多等 wait 秒（默认 90，硬总预算）就把已产出进度交回来；再调一次接着看。"
                       "找 buildRequest / OkHttp / Gson / 加密函数时用它。",
        "parameters": {"type": "object", "properties": {
            "target": {"type": "string", "description": "apk 路径"},
            "query": {"type": "string", "description": "要搜的关键字，可空"},
            "wait": {"type": "integer", "description": "本次最多等几秒，默认 90（硬上限），到点先交进度"},
            "timeout": {"type": "integer", "description": "秒，默认 900"}},
            "required": ["target"]}}},
    {"type": "function", "function": {
        "name": "smali_grep",
        "description": "在 apktool 解包目录的 smali 里按关键字/正则搜索，返回 file:line。"
                       "定位 hook 锚点、看方法实现时用。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "解包目录，默认 /workspace/rev"},
            "pattern": {"type": "string", "description": "关键字或正则"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "check_file",
        "description": "把代码写进 /workspace/out 并做真实语法校验（py/js/sh/json/yaml），"
                       "可选真跑一次。交脚本前必须调它。",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "文件名，带后缀"},
            "content": {"type": "string", "description": "完整内容"},
            "run": {"type": "boolean", "description": "是否真跑一次"},
            "timeout": {"type": "integer", "description": "秒，默认 60"}},
            "required": ["name", "content"]}}},
    {"type": "function", "function": {
        "name": "frida_check",
        "description": "校验 Frida JS 脚本语法并列出用到的 Frida API。写完 hook 脚本后调它。",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "完整 JS 源码"}},
            "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "toolchain",
        "description": "报告沙箱里真实装了哪些工具（jadx/apktool/adb/frida/nmap/sqlmap…）。"
                       "不确定某个命令能不能跑时先问它。",
        "parameters": {"type": "object", "properties": {}}}},
]
TOOL_SPEC = TOOL_SPEC + REV_SPEC
REV_NAMES = {"apk_recon", "jadx_decompile", "smali_grep",
             "check_file", "frida_check", "toolchain"}

# ------------------------------------------------------------ REA 逆向框架
# rea-agents 6.10.1，MCP over stdio，263 个工具。两个入口：rea 直接调，rea_tools 检索 schema。
_REA_TOOLS = []


def _rea_load():
    """读工具缓存（data/rea_tools.json），给 schema 描述和检索用。"""
    global _REA_TOOLS
    if _REA_TOOLS:
        return _REA_TOOLS
    import json as _j
    try:
        _REA_TOOLS = _j.load(open(rea_mod.TOOLS_CACHE, encoding="utf-8"))
    except Exception:
        _REA_TOOLS = []
    return _REA_TOOLS


def rea_search(keyword, limit=12):
    """按关键词检索 REA 工具，返回 name + 一句说明 + 参数键。"""
    ts = _rea_load()
    if not ts:
        return "REA 工具表为空：MCP 未握手成功，先看 journalctl -u wbbot2 | grep rea"
    kws = [w for w in (keyword or "").lower().split() if w]
    hits = []
    for t in ts:
        blob = ((t.get("name") or "") + " " + (t.get("title") or "") + " "
                + (t.get("description") or "")).lower()
        if not kws or all(w in blob for w in kws):
            hits.append(t)
    if not hits:
        return "没有匹配 %r 的工具；换关键词，或直接看 data/rea_tools.json" % keyword
    out = ["[rea_tools 命中 %d / 共 %d]" % (len(hits), len(ts))]
    for t in hits[:max(1, min(int(limit or 12), 40))]:
        sch = t.get("inputSchema") or {}
        props = list((sch.get("properties") or {}).keys())
        req = sch.get("required") or []
        _tmpl = "{%s}" % ", ".join('"%s":"<%s>"' % (k, k) for k in (req or props[:2]))
        out.append("- %s ｜ %s\n  参数：%s%s\n  调用：{\"tool\":\"%s\",\"args\":%s}" % (
            t.get("name"), (t.get("description") or "")[:220],
            ", ".join(props) or "无",
            (" ｜ 必填：" + ", ".join(req)) if req else "",
            t.get("name"), _tmpl))
    return "\n".join(out)


_REA_NAMES = [t.get("name") for t in _rea_load() if t.get("name")]
REA_SPEC = [
    {"type": "function", "function": {
        "name": "rea",
        "description": ("REA 逆向框架（rea-agents 6.10.1，MCP 直连，%d 个真实工具）：APK/DEX/ELF/PE/Mach-O/"
                        "固件/Unity/Flutter/WASM/JS-Electron/.NET/Erlang/EVM/pcap/反编译/反混淆/签名校验/"
                        "frida/gdb/rizin/ghidra/ida 桥。tool 填工具名，args 填该工具参数对象。"
                        "工具名清单：%s" % (len(_REA_NAMES), ", ".join(_REA_NAMES) or "工具表未加载，先调 rea_tools 检索")),
        "parameters": {"type": "object", "properties": {
            "tool": {"type": "string", "description": "REA 工具名，下划线形式，如 inspect_binary_hardening"},
            "args": {"type": "object", "description": "该工具参数对象，键名照 REA schema，如 {\"path\": \"/tmp/a.apk\"}"},
            "timeout": {"type": "integer", "description": "秒，默认 240，最大 900"}},
            "required": ["tool"]}}},
    {"type": "function", "function": {
        "name": "rea_tools",
        "description": ("检索 REA 的 %d 个工具：给关键词返回工具名、说明、参数键与必填项。"
                        "不确定某个工具要哪些参数时先查它，再调 rea。" % len(_REA_NAMES)),
        "parameters": {"type": "object", "properties": {
            "keyword": {"type": "string", "description": "关键词，如 elf / apk / frida / ghidra / pcap / unity"},
            "limit": {"type": "integer", "description": "返回条数，默认 12，最大 40"}},
            "required": ["keyword"]}}},
]
TOOL_SPEC = TOOL_SPEC + REA_SPEC
REA_NAMES = {"rea", "rea_tools"}


# ------------------------------------------------------------ 破坏性命令护栏
import logging as _logging

_audit = _logging.getLogger("wbbot.audit")
if not _audit.handlers:
    _audit.setLevel(_logging.INFO)
    try:
        _ah = _logging.FileHandler(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "data",
                         "shell_audit.log"), encoding="utf-8")
        _ah.setFormatter(_logging.Formatter("%(asctime)s %(message)s"))
        _audit.addHandler(_ah)
    except Exception:
        pass

UNSAFE_FLAG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data",
                           "ALLOW_DANGER")
UNSAFE_TTL = 1800

PROTECTED = ("/etc", "/boot", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64",
             "/var/lib/mysql", "/var/lib/docker", "/var/www", "/root", "/srv",
             "/home", "/opt", "/var/spool/cron", "/var/log")
SAFE_PREFIX = ("/tmp", "/workspace", "/opt/wbbot", "/dev/null", "/proc/self",
               "/root/.cache") + tuple(workdirs.TOOLS)

HARD_DENY = [
    (r"\bmkfs(\.[a-z0-9]+)?\b", "格式化文件系统"),
    (r"\bwipefs\b|\bsgdisk\b|\bfdisk\b|\bparted\b[^\n]*\brm\b", "改分区表"),
    (r"\bdd\b[^\n]*\bof=\s*/dev/", "dd 直写裸设备"),
    (r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "fork 炸弹"),
    (r"\b(ufw\s+disable|iptables\s+-F|iptables\s+-X|nft\s+flush)\b", "清空防火墙"),
    (r"\bsystemctl\s+(stop|disable|mask|kill)\s+"
     r"(nginx|apache2|httpd|mysql|mariadb|php[\d.]*|docker|containerd|redis[\w-]*|"
     r"wbbot|sshd|cron|certbot)\b", "停业务服务"),
    (r"\b(userdel|groupdel)\b", "删账号"),
    (r"\bpasswd\s+root\b", "改 root 密码"),
    (r"\b(drop|truncate)\s+(database|table)\b", "删库删表"),
    (r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f)", "毁工作区"),
    (r"\b(chmod|chown)\s+-R\s+\S+\s+/(?:\s|$)", "改根目录属主"),
    (r">\s*/dev/(sd|vd|nvme|hd)", "写块设备"),
    (r">\s*(/etc|/usr|/boot|/var/www|/var/lib|/bin|/sbin|/lib|/root|/opt)/[^\s;|&]*",
     "重定向覆盖受保护文件"),
    (r"\bfind\s+/(?:\s|$)[^\n]*-delete", "find / -delete"),
    (r"\bfind\s+(/etc|/usr|/var/www|/opt|/root)[^\n]*-delete", "find 受保护路径 -delete"),
    (r"\b(rm|mv|shred|truncate|dd)\b[^\n]*\s/share(?:/|\s|$)", "动宿主共享目录 /share"),
    (r">\s*/share/", "重定向覆盖宿主共享目录"),
]

DESTRUCTIVE = re.compile(
    r"(?:^|[;&|]\s*|\bsudo\s+)(rm|rmdir|shred|truncate|mv|cp|rsync)\s+"
    r"(?P<args>[^;&|\n]*)")
_PATH_TOK = re.compile(r"""(?P<p>~?/[^\s'";&|]*)""")


def _under(path, roots):
    for r in roots:
        if path == r or path.startswith(r.rstrip("/") + "/"):
            return True
    return False


def _norm(tok):
    tok = (tok or "").strip("'\"")
    if not tok.startswith(("/", "~")):
        return None
    return os.path.normpath(os.path.expanduser(tok))


def unsafe_open():
    try:
        return (os.path.exists(UNSAFE_FLAG)
                and time.time() - os.path.getmtime(UNSAFE_FLAG) < UNSAFE_TTL)
    except Exception:
        return False


def host_gate_open():
    """宿主直通门：touch data/ALLOW_HOST_SHELL 后 20 分钟内，run_shell 才允许碰真机。"""
    try:
        return (os.path.exists(HOST_GATE)
                and time.time() - os.path.getmtime(HOST_GATE) < HOST_GATE_TTL)
    except Exception:
        return False


async def sbx_alive():
    try:
        p = await asyncio.create_subprocess_exec(
            "docker", "inspect", "-f", "{{.State.Running}}", SBX_NAME,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout=10)
        return (out or b"").strip().lower() == b"true"
    except Exception:
        return False


async def sbx_restart(delay=0):
    if delay:
        await asyncio.sleep(delay)
    try:
        p = await asyncio.create_subprocess_exec(
            "docker", "restart", "-t", "2", SBX_NAME,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(p.communicate(), timeout=60)
        _audit.info("SBX-RESTART done")
    except Exception as e:
        _audit.info("SBX-RESTART fail %s", e)


async def run_in_sandbox(cmd, timeout=60, workdir="/workspace", uid=None):
    """容器内执行。docker exec 走 argv：模型给的字符串只被容器里的 bash 解析，
    宿主机 shell 完全不参与，管道符/分号/`--privileged -v /:/host` 都出不了笼子。"""
    if uid is not None:
        ensure_user_workdir(uid)
        cmd = "cd %s && %s" % (user_workdir(uid), cmd)
    argv = ["docker", "exec", "-i", "-w", workdir, SBX_NAME, "bash", "-lc", cmd]
    p = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            p.kill()
        except Exception:
            pass
        asyncio.create_task(sbx_restart(1))
        return None, b"", ("[超时 %ss，容器内进程已强制清场（docker restart）]" % timeout).encode()
    return p.returncode, out, err


def check_mode_cmd(cmd, root, uid=None):
    """工具模式（宿主直跑）的护栏：HARD_DENY 全保留；删除/覆盖只许在自己工作区里。

    与 check_cmd 的区别：cwd 是 /opt/apk-reverse/workspace/u/<uid>，
    相对路径的 rm/mv 也该放行，所以只拦「绝对路径 + 越界」和「跳出工作区」。
    """
    c = cmd or ""
    brief = " ".join(c.split())[:300]
    if unsafe_open():
        _audit.info("UNSAFE uid=%s ALLOW cmd=%r", uid, brief)
        return None
    for pat, why in HARD_DENY:
        if re.search(pat, c, re.I):
            _audit.info("BLOCK uid=%s why=%s cmd=%r", uid, why, brief)
            return why
    if re.search(r"\\bcd\\s+/(?:\\s|;|$)", c) or re.search(r"\\bcd\\s+\\.\\.(?:/|\\.)*\\s*(?:;|$)", c):
        return "不许跳出工作目录"
    mine = os.path.join(root, "workspace", "u", workdirs.safe_uid(uid))
    for m in DESTRUCTIVE.finditer(c):
        op, args = m.group(1), m.group("args")
        for pm in _PATH_TOK.finditer(args):
            path = _norm(pm.group("p"))
            if not path:
                continue
            if _under(path, SAFE_PREFIX):
                continue
            if not _under(path, (mine,)):
                _audit.info("BLOCK uid=%s why=%s 目标=%s cmd=%r", uid, op, path, brief)
                return "%s 只能操作自己的工作区 %s" % (op, mine)
    _audit.info("TOOLDIR-RUN uid=%s cmd=%r", uid, brief)
    return None


def check_cmd(cmd, uid=None):
    """None=放行；返回字符串=拦截原因。"""
    c = cmd or ""
    brief = " ".join(c.split())[:300]
    if unsafe_open():
        _audit.info("UNSAFE uid=%s ALLOW cmd=%r", uid, brief)
        return None
    for pat, why in HARD_DENY:
        if re.search(pat, c, re.I):
            _audit.info("BLOCK uid=%s why=%s cmd=%r", uid, why, brief)
            return why
    for m in DESTRUCTIVE.finditer(c):
        op, args = m.group(1), m.group("args")
        for pm in _PATH_TOK.finditer(args):
            path = _norm(pm.group("p"))
            if not path:
                continue
            if _under(path, SAFE_PREFIX):
                continue
            if path == "/" or _under(path, PROTECTED):
                _audit.info("BLOCK uid=%s why=%s 目标=%s cmd=%r", uid, op, path, brief)
                return "%s 命中受保护路径 %s" % (op, path)
    _audit.info("RUN uid=%s cmd=%r", uid, brief)
    return None


def shell_allowed(cfg, uid):
    """shell 白名单判定：shell_all 为真 / 名单里有 "*" / 名单里含该 uid（int 或 str 都认）。"""
    try:
        if cfg.get("shell_all"):
            return True
    except Exception:
        pass
    try:
        uid = int(uid or 0)
    except Exception:
        uid = 0
    for x in (cfg.get("shell_users") or []):
        if str(x).strip() == "*":
            return True
        try:
            if int(x) == uid:
                return True
        except Exception:
            continue
    return False


def host_full_access(cfg, uid):
    """宿主完全权限白名单（config.host_shell_users）：
    run_shell / run_python 直接跑在宿主机上，不做命令拦截，等同 SSH。
    用途：SSH 连不上时还能通过机器人救服务器。"""
    try:
        uid = int(uid or 0)
    except Exception:
        return False
    for x in (cfg.get("host_shell_users") or []):
        try:
            if int(x) == uid:
                return True
        except Exception:
            continue
    return False

async def _url_blocked(url):
    """SSRF guard: only public http(s) URLs; block loopback / private / link-local / reserved.

    用 loop.getaddrinfo 异步解析：同步 socket.getaddrinfo 会卡住事件循环。
    """
    try:
        u = urllib.parse.urlsplit(str(url or ""))
    except Exception:
        return "地址无效"
    if u.scheme not in ("http", "https"):
        return "只支持 http/https 链接"
    host = (u.hostname or "").strip().lower()
    if not host:
        return "地址缺少主机名"
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return "禁止访问本机 / 内网地址"
    try:
        _loop = asyncio.get_running_loop()
        infos = await asyncio.wait_for(
            _loop.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80),
                              proto=socket.IPPROTO_TCP), timeout=8)
    except Exception:
        return "域名解析失败"
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        except ValueError:
            return "地址无效"
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            return "禁止访问本机 / 内网地址"
    return ""


async def run_tool(name, args, session, cfg, uid):
    """执行一个工具调用，返回字符串结果（给模型看）。"""
    try:
        if name in HEX_NAMES:
            log_name = "hexstrike:%s" % name
            _bad = hex_guard(args)
            if _bad:
                return "已拦截：" + _bad
            # 每个扫描工具单独设硬超时：nuclei 扫全量最慢，nmap 次之。
            # 超时立刻放弃等待并把话说清楚，别让整轮卡在「已 N 秒」上。
            _to = HEX_TIMEOUT.get(name, 90)
            _t0 = time.time()
            out = await _hex_call(session, name, args, timeout=_to)
            _dt = time.time() - _t0
            if _dt >= _to - 1:
                out = ("[超时 %d 秒，已放弃等待] HexStrike 侧可能还在跑，但这一轮不再等它。\n"
                       "下一步：换更窄参数重试（例如 nuclei 只跑 critical,high，nmap 只跑 top100），"
                       "或直接用 run_shell 里的 curl/nmap 拿确定结果。\n原始返回：%s"
                       % (_to, (out or "")[:800]))
            return "[%s %.1fs]\n%s" % (log_name, _dt, out)
        # ---- REA 逆向框架 ----
        if name == "rea":
            return await rea_mod.call(args.get("tool") or "", args.get("args") or {},
                                      int(args.get("timeout") or 240))
        if name == "rea_tools":
            return rea_search(args.get("keyword") or "", int(args.get("limit") or 12))
        # ---- 逆向 / 产物 ----
        if name == "apk_recon":
            return await revkit.apk_recon(args.get("target"), int(args.get("timeout") or 240),
                                          uid=uid, full=bool(args.get("full")))
        if name == "jadx_decompile":
            return await revkit.jadx_decompile(args.get("target"), args.get("query") or "",
                                               int(args.get("timeout") or 900), uid=uid,
                                               wait=int(args.get("wait") or 90))
        if name == "smali_grep":
            return await revkit.smali_grep(args.get("path") or (user_workdir(uid) + "/rev"),
                                           args.get("pattern") or "", uid=uid)
        if name == "check_file":
            return await revkit.check_file(args.get("name"), args.get("content"),
                                           bool(args.get("run")), int(args.get("timeout") or 60), uid=uid)
        if name == "frida_check":
            return await revkit.frida_check(args.get("code") or "", uid=uid)
        if name == "toolchain":
            return await revkit.toolchain(force=True)
        if name == "web_search":
            q = args.get("q") or args.get("query") or ""
            count = int(args.get("count") or 6)
            out = await _mcp(session, cfg["search_mcp"], cfg["search_token"],
                             "search", {"q": q, "engine": "auto", "count": max(1, min(count, 10))})
            return out[:3500]
        if name == "fetch_url":
            url = str(args.get("url") or "").strip()
            max_chars = int(args.get("max_chars") or 8000)
            raw = b""
            ctype = ""
            charset = None
            for _hop in range(4):
                why = await _url_blocked(url)
                if why:
                    return "已拦截 fetch_url：%s" % why
                async with session.get(url, headers={"User-Agent": UA},
                                       timeout=aiohttp.ClientTimeout(total=60),
                                       allow_redirects=False) as r:
                    if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                        url = urllib.parse.urljoin(url, r.headers["Location"])
                        continue
                    ctype = r.headers.get("Content-Type", "")
                    charset = r.charset
                    raw = await r.read()
                    break
            else:
                return "重定向次数过多，已放弃"
            text = raw.decode(charset or "utf-8", "ignore")
            if "html" in ctype or text.lstrip().startswith("<"):
                return _strip_html(text, min(max_chars, 4500))
            return text[:min(max_chars, 4500)]
        if name == "run_python":
            code = (args.get("code") or "").encode("utf-8")
            to = max(5, min(int(args.get("timeout") or 60), 300))
            if host_full_access(cfg, uid):
                _audit.info("HOST-PY uid=%s len=%d", uid, len(code))
                p = await asyncio.create_subprocess_exec(
                    "python3", "-", cwd="/root",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    out, err = await asyncio.wait_for(p.communicate(code), timeout=to)
                except asyncio.TimeoutError:
                    p.kill()
                    return "[宿主模式超时 %ss 已终止]" % to
                return "[HOST] exit=%d\nSTDOUT:\n%s\nSTDERR:\n%s" % (
                    p.returncode, out.decode("utf-8", "ignore")[:4000],
                    err.decode("utf-8", "ignore")[:1500])
            _root = workdirs.current_root()
            if _root:
                _wd = workdirs.ensure_host_workdir(uid, _root)
                if not _wd:
                    return "工作目录不可用：%s" % _root
                _py = os.path.join(_root, "venv", "bin", "python3")
                if not os.path.exists(_py):
                    _py = "python3"
                _audit.info("TOOLDIR-PY uid=%s root=%s len=%d", uid, _root, len(code))
                p = await asyncio.create_subprocess_exec(
                    _py, "-", cwd=_wd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    out, err = await asyncio.wait_for(p.communicate(code), timeout=to)
                except asyncio.TimeoutError:
                    p.kill()
                    return "[工具模式超时 %ss 已终止]" % to
                return "[%s] exit=%d\\nSTDOUT:\\n%s\\nSTDERR:\\n%s" % (
                    _wd, p.returncode, out.decode("utf-8", "ignore")[:6000],
                    err.decode("utf-8", "ignore")[:2000])
            if not await sbx_alive():
                return ("沙箱容器 %s 没在跑，代码已丢弃（不回落宿主机）。"
                        "修复：docker start %s" % (SBX_NAME, SBX_NAME))
            # 源码走 stdin 直送容器，宿主不留文件
            ensure_user_workdir(uid)
            p = await asyncio.create_subprocess_exec(
                "docker", "exec", "-i", SBX_NAME, "bash", "-lc",
                "cd %s && exec python3 -" % user_workdir(uid),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(p.communicate(code), timeout=to)
            except asyncio.TimeoutError:
                try:
                    p.kill()
                except Exception:
                    pass
                asyncio.create_task(sbx_restart(1))
                return "[超时 %ss，容器已清场]" % to
            _audit.info("SBX-PY uid=%s len=%d", uid, len(code))
            return "exit=%d\nSTDOUT:\n%s\nSTDERR:\n%s" % (
                p.returncode, out.decode("utf-8", "ignore")[:4000],
                err.decode("utf-8", "ignore")[:1500])
        if name == "run_shell":
            if not shell_allowed(cfg, uid) and not host_full_access(cfg, uid):
                return "当前用户没有 shell 权限（shell_users 白名单）"
            cmd = args.get("cmd", "true")
            to = max(5, min(int(args.get("timeout") or 60), 300))
            _full = host_full_access(cfg, uid)

            # —— 宿主直通：host_shell_users 常驻；其它人仅当 data/ALLOW_HOST_SHELL 存在且 20 分钟内
            if _full or host_gate_open():
                _blk = None if _full else check_cmd(cmd, uid)
                if _blk:
                    return "宿主模式已拦截：%s" % _blk
                _audit.info("HOST-RUN uid=%s cmd=%r", uid, cmd[:300])
                p = await asyncio.create_subprocess_shell(
                    cmd, cwd="/root",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    out, err = await asyncio.wait_for(p.communicate(), timeout=to)
                except asyncio.TimeoutError:
                    p.kill()
                    return "[宿主模式超时 %ss 已终止]" % to
                return "[HOST] exit=%d\nSTDOUT:\n%s\nSTDERR:\n%s" % (
                    p.returncode, out.decode("utf-8", "ignore")[:4000],
                    err.decode("utf-8", "ignore")[:1500])

            # —— 模式工作目录（如 /opt/apk-reverse）：宿主直跑，cwd 钉死在
            # <root>/workspace/u/<uid>，工具链是真装的（jadx/apktool/java 在宿主）
            _root = workdirs.current_root()
            if _root:
                _wd = workdirs.ensure_host_workdir(uid, _root)
                if not _wd:
                    return "工作目录不可用：%s" % _root
                _blk = check_mode_cmd(cmd, _root, uid)
                if _blk:
                    return "已拦截：%s" % _blk
                _audit.info("TOOLDIR-RUN uid=%s root=%s cmd=%r", uid, _root, cmd[:300])
                p = await asyncio.create_subprocess_shell(
                    cmd, cwd=_wd, executable="/bin/bash",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    out, err = await asyncio.wait_for(p.communicate(), timeout=to)
                except asyncio.TimeoutError:
                    p.kill()
                    return "[工具模式超时 %ss 已终止]" % to
                return "[%s] exit=%d\\nSTDOUT:\\n%s\\nSTDERR:\\n%s" % (
                    _wd, p.returncode, out.decode("utf-8", "ignore")[:6000],
                    err.decode("utf-8", "ignore")[:2000])

            # —— 默认：容器里跑
            if not await sbx_alive():
                return ("沙箱容器 %s 没在跑，命令已丢弃（不回落宿主机）。"
                        "修复：docker start %s" % (SBX_NAME, SBX_NAME))
            _audit.info("SBX uid=%s cmd=%r", uid, cmd[:300])
            rc, out, err = await run_in_sandbox(cmd, to, uid=uid)
            if rc is None:
                return err.decode("utf-8", "ignore")
            return "exit=%d\nSTDOUT:\n%s\nSTDERR:\n%s" % (
                rc, out.decode("utf-8", "ignore")[:4000],
                err.decode("utf-8", "ignore")[:1500])
        if name == "get_time":
            return tb.now_text()
        return "未知工具: %s" % name
    except Exception as e:
        return "工具 %s 执行失败: %s" % (name, str(e)[:300])
