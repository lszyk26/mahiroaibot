#!/usr/bin/env python3
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
"""逆向 / 产物工具箱：把沙箱里的 jadx、apktool、dex2jar、adb、frida、语法检查
封成模型能直接调用的工具，返回真实回显（不是模板）。

自己走 docker exec，不 import tools.py，避免循环依赖。
"""
import asyncio
import json
import logging
import os
import re
import shutil
import time

log = logging.getLogger("wbbot.revkit")

SBX_NAME = os.environ.get("WB_SBX_NAME", "wbsbx")

# 容器不可用时的宿主兜底：/opt/apk-reverse 里是真工具链
HOST_TOOLS = os.environ.get("WB_REV_HOST_TOOLS", "/opt/apk-reverse")
HOST_ROOT = os.environ.get("WB_REV_HOST_ROOT",
                           os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "data", "rev"))
# 宿主模式下把工具目录塞进 PATH（jadx/apktool 在 bin 和 tools 里）
HOST_PATH = ("export PATH=%s/bin:%s/tools/jadx/bin:%s/venv/bin:$PATH; "
             % (HOST_TOOLS, HOST_TOOLS, HOST_TOOLS))

# 容器里所有自建工具都在 /share，PATH 必须显式带上
SBX_PATH = ("export PATH=/share/bin:/share/node/bin:/share/jre17/bin:"
            "/share/sqlmap:/share/pylibs/bin:$PATH; export HOME=/workspace; ")

_CACHE = {"tc": (0.0, "")}


def _root(uid):
    """每用户根目录（容器内）。uid 为空时回落到 /workspace，兼容老调用。"""
    return ("/workspace/u/%d" % int(uid)) if uid else "/workspace"


def _env(uid):
    return SBX_PATH.replace("export HOME=/workspace;", "export HOME=%s;" % _root(uid))


_SBX = {"t": 0.0, "ok": False}


async def sbx_alive(force=False):
    """容器是否可用。缓存 60 秒——工具链一次要调几十次，不能每次都 inspect。"""
    now = time.time()
    if not force and now - _SBX["t"] < 60:
        return _SBX["ok"]
    ok = False
    try:
        p = await asyncio.create_subprocess_exec(
            "docker", "inspect", "-f", "{{.State.Running}}", SBX_NAME,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout=8)
        ok = (out or b"").strip().lower() == b"true"
    except Exception:
        ok = False
    _SBX["t"], _SBX["ok"] = now, ok
    return ok


def host_ready():
    """宿主兜底是否可用（工具目录 + jadx 存在）。"""
    return (os.path.isdir(HOST_TOOLS)
            and os.path.exists(os.path.join(HOST_TOOLS, "bin", "re")))


def _host_root(uid):
    """宿主模式下的每用户根目录，对应容器里的 /workspace/u/<uid>。"""
    return os.path.join(HOST_ROOT, "u", str(int(uid or 0)))


_WS_RE = re.compile(r"/workspace(?:/u/(\d+))?")


def _map_paths(cmd, uid):
    """把命令里的容器路径改写成宿主路径。

    上层工具（apk_recon/jadx_decompile/smali_grep）里写死了
    /workspace/u/<uid>/... 这种容器路径；宿主模式下这些路径不存在，
    必须整体替换成 <HOST_ROOT>/u/<uid>/...
    """
    if not cmd:
        return cmd

    def _sub(m):
        _uid = m.group(1) or str(int(uid or 0))
        return os.path.join(HOST_ROOT, "u", _uid)

    return _WS_RE.sub(_sub, cmd)


async def _run_host(cmd, timeout, workdir, uid):
    """宿主兜底：直接 bash 执行，cwd 映射到 <HOST_ROOT>/u/<uid>。"""
    root = _host_root(uid)
    try:
        os.makedirs(os.path.join(root, "rev"), exist_ok=True)
        os.makedirs(os.path.join(root, "out"), exist_ok=True)
    except Exception:
        pass
    cmd = _map_paths(cmd, uid)
    pre = HOST_PATH + "cd %s 2>/dev/null || cd /tmp; " % root
    p = await asyncio.create_subprocess_exec(
        "bash", "-lc", pre + cmd,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            p.kill()
        except Exception:
            pass
        return None, "", "[超时 %ss]" % timeout
    return (p.returncode,
            (out or b"").decode("utf-8", "ignore"),
            (err or b"").decode("utf-8", "ignore"))


async def _sbx(cmd, timeout=120, workdir=None, uid=None):
    """在容器里跑命令；容器不可用就回落宿主。返回 (rc, stdout, stderr)。

    两个后端对上层是透明的：_root(uid) 在容器里是 /workspace/u/<uid>，
    在宿主上是 <HOST_ROOT>/u/<uid>，命令里的路径都相对 cwd，所以不用改写。
    """
    if not await sbx_alive():
        if host_ready():
            log.info("revkit: container %s down, using host fallback", SBX_NAME)
            return await _run_host(cmd, timeout, workdir, uid)
        return 127, "", "[容器 %s 未运行，且宿主兜底不可用]" % SBX_NAME
    root = _root(uid)
    workdir = workdir or root
    pre = _env(uid) + "mkdir -p %s %s/rev %s/out 2>/dev/null; cd %s; " % (root, root, root, root)
    argv = ["docker", "exec", "-i", "-w", workdir, SBX_NAME, "bash", "-lc", pre + cmd]
    p = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            p.kill()
        except Exception:
            pass
        return None, "", "[超时 %ss]" % timeout
    return (p.returncode,
            (out or b"").decode("utf-8", "ignore"),
            (err or b"").decode("utf-8", "ignore"))


async def _sbx_put(host_path, cpath, timeout=180):
    """把宿主机上的文件灌进容器（容器工作区是 tmpfs，重启/清理就没了）。

    宿主模式下 cpath 形如 /workspace/u/<uid>/rev/x.apk，映射到
    <HOST_ROOT>/u/<uid>/rev/x.apk，直接 cp 即可。
    """
    if not await sbx_alive():
        if not host_ready():
            return False
        m = re.match(r"^/workspace/u/(\d+)/(.*)$", cpath or "")
        if not m:
            return False
        dst = os.path.join(HOST_ROOT, "u", m.group(1), m.group(2))
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(host_path, dst)
            return True
        except Exception as e:
            log.warning("host put failed %s: %s", dst, e)
            return False
    with open(host_path, "rb") as f:
        data = f.read()
    p = await asyncio.create_subprocess_exec(
        "docker", "exec", "-i", SBX_NAME, "bash", "-lc",
        "mkdir -p \"$(dirname '%s')\" && cat > '%s'" % (cpath, cpath),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        await asyncio.wait_for(p.communicate(data), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            p.kill()
        except Exception:
            pass
        return False
    return p.returncode == 0


def _host_apk(uid, name):
    """宿主持久副本：/opt/wbbot2/data/apk/<uid>/<name>"""
    if not uid:
        return ""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "apk", str(int(uid)), name)


def _tail(s, n=2500):
    s = (s or "").strip()
    return s if len(s) <= n else "…（前 %d 字省略）\n%s" % (len(s) - n, s[-n:])


# ---------------------------------------------------------------- 工具链体检
TC_LIST = ("python3 node java jadx apktool adb aapt d2j-dex2jar frida frida-ps mitmdump "
           "nmap masscan ffuf nuclei sqlmap subfinder httpx hydra wafw00f whatweb "
           "gobuster dirsearch strings readelf objdump r2 gdb jq git curl").split()


async def toolchain(force=False, ttl=600):
    """返回 (可用列表, 缺失列表, 人读文本)。带 10 分钟缓存。"""
    now = time.time()
    if not force and _CACHE["tc"][0] and now - _CACHE["tc"][0] < ttl:
        return _CACHE["tc"][1]
    script = ("for b in %s; do p=$(command -v $b 2>/dev/null); "
              "if [ -n \"$p\" ]; then echo \"OK $b\"; else echo \"MISS $b\"; fi; done"
              % " ".join(TC_LIST))
    rc, out, err = await _sbx(script, timeout=60)
    have = [ln.split()[1] for ln in (out or "").splitlines() if ln.startswith("OK ")]
    miss = [ln.split()[1] for ln in (out or "").splitlines() if ln.startswith("MISS ")]
    txt = ("可用：%s\n缺失：%s" % (", ".join(have) or "无", ", ".join(miss) or "无"))
    _CACHE["tc"] = (now, txt)
    return txt


# ---------------------------------------------------------------- APK 侦察
async def apk_recon(target, timeout=240, uid=None, full=False):
    """定位 APK → 读二进制 AndroidManifest.xml（androguard，秒级）→ 出结构。

    full=True 才走 apktool 解 smali（大包几十秒到几分钟）。
    清单这条路不走 apktool 解资源：10MB 的包 apktool 要 174 秒，
    直接读 AXML 只要 12 秒，爸爸不用再等三分钟才看到包名。
    """
    tgt = (target or "").strip()
    if not tgt:
        return "缺 target：给本地 apk 路径（%s/xxx.apk）或 http(s) 下载链接" % _root(uid)
    base = _root(uid) + "/rev"
    name = os.path.basename(tgt.split("?")[0].split("#")[0]) or "target.apk"
    name = re.sub(r"[^\w.\-]", "_", name)
    if not name.lower().endswith(".apk"):
        name += ".apk"
    apk = "%s/%s" % (base, name)
    await _sbx("mkdir -p %s %s/out" % (base, base), timeout=20, uid=uid)
    if tgt.lower().startswith(("http://", "https://")):
        rc, out, err = await _sbx(
            "curl -sL --max-time 150 -o '%s' '%s' -w 'http=%%{http_code} size=%%{size_download}\\n'"
            % (apk, tgt), timeout=timeout * 0.6 + 20, uid=uid)
        if "http=" in out and not re.search(r"http=2\\d\\d", out):
            return "下载失败：%s\n%s" % (_tail(out, 300), _tail(err, 300))
    elif os.path.exists(apk) is False:
        # 模型常给相对名（便签.apk），文件其实在 rev/ 下：两个位置都试
        rc, out, err = await _sbx(
            "for c in '%s' '%s/%s'; do if test -f \"$c\"; then echo \"FOUND:$c\"; break; fi; done"
            % (tgt, base, name), timeout=20, uid=uid)
        if "FOUND:" not in (out or ""):
            # 容器工作区是 tmpfs：重启、配额清理都会把它抹掉。
            # 宿主持久副本 data/apk/<uid>/<name> 就是为这一刻留的，先回灌再干活。
            _h = _host_apk(uid, name)
            if _h and os.path.exists(_h):
                _ok = await _sbx_put(_h, "%s/rev/%s" % (_root(uid), name))
                if _ok:
                    log.info("apk restore from host uid=%s name=%s", uid, name)
                    apk = "%s/rev/%s" % (_root(uid), name)
                else:
                    return "宿主副本回灌失败：%s" % _h
            else:
                return ("找不到文件：%s（容器内路径，先 curl 到 %s 再传路径；"
                        "宿主也没有备份 %s）" % (tgt, _root(uid), _h or "-"))
        else:
            apk = out.strip().split("FOUND:")[-1].strip()
    _, _sz, _ = await _sbx("du -h '%s' | cut -f1" % apk, timeout=20, uid=uid)
    parts = ["== 文件 ==\n%s（%s）" % (apk, (_sz or "").strip())]

    # ---------- 清单：直接读二进制 AXML ----------
    t0 = time.time()
    rcj, js, _ = await _sbx("python3 /share/bin/axml_dump.py '%s' 2>/dev/null" % apk,
                            timeout=180, uid=uid)
    info = None
    js = (js or "").strip()
    if js.startswith("{"):
        try:
            info = json.loads(js)
        except Exception:
            info = None
    if info and not info.get("error"):
        perms = info.get("permissions") or []
        exp = info.get("exported") or []
        lines = [
            "package=%s  versionName=%s  versionCode=%s" % (
                info.get("package", ""), info.get("versionName", ""), info.get("versionCode", "")),
            "minSdk=%s  targetSdk=%s" % (info.get("minSdk", ""), info.get("targetSdk", "")),
            "入口 Activity=%s" % (info.get("main", "") or "无"),
            "组件数：activity %s / service %s / receiver %s / provider %s" % (
                info.get("n_activities", 0), info.get("n_services", 0),
                info.get("n_receivers", 0), info.get("n_providers", 0)),
            "-- 开关 --\n%s" % (" ".join(info.get("flags") or []) or "无"),
            "-- 权限（%d 个）--\n%s" % (len(perms), " ".join(perms) or "无"),
            "-- 导出组件（%d 个）--\n%s" % (len(exp), "\n".join(exp) or "无"),
        ]
        parts.append("== 清单（%.1f 秒）==\n%s" % (time.time() - t0, "\n".join(lines)))
    else:
        d = "%s/out/%s" % (base, name[:-4])
        rc, out, err = await _sbx("rm -rf '%s'; apktool d -f -q -s -o '%s' '%s' 2>&1 | tail -12"
                                  % (d, d, apk), timeout=timeout, uid=uid)
        if rc is None:
            return "apktool 解包超时（>%ss）：%s" % (timeout, _tail(err, 400))
        rc_chk, man_ok, _ = await _sbx("test -f '%s/AndroidManifest.xml' && echo YES || echo NO" % d,
                                       timeout=20, uid=uid)
        if "YES" not in (man_ok or ""):
            return ("apktool 解包失败（目录 %s 里没有 AndroidManifest.xml）\n"
                    "apktool 输出：\n%s" % (d, _tail((out or "") + (err or ""), 1200)))
        rc2, man, _ = await _sbx(
            "M='%s/AndroidManifest.xml'; "
            "sed -n '1,3p' $M | tr -d '\\n' | head -c 800; echo; "
            "grep -oE 'package=\\\"[^\\\"]+\\\"|versionName=\\\"[^\\\"]*\\\"|versionCode=\\\"[^\\\"]*\\\"' $M | head -6; "
            "echo '-- debuggable/backup/network --'; "
            "grep -oE 'android:(debuggable|allowBackup|usesCleartextTraffic|networkSecurityConfig)=\\\"[^\\\"]*\\\"' $M | sort -u; "
            "echo '-- permissions --'; grep -oE 'android:name=\\\"android\\\\.permission\\\\.[A-Z_]+\\\"' $M | "
            "sed 's/.*permission\\\\.//;s/\\\"//' | sort -u | head -25; "
            "echo '-- exported --'; grep -oE '<(activity|service|receiver|provider)[^>]*android:exported=\\\"true\\\"[^>]*' $M | "
            "grep -oE 'android:name=\\\"[^\\\"]+\\\"' | sed 's/.*name=\\\"//;s/\\\"//' | head -20"
            % d, timeout=60, uid=uid)
        parts.append("== 清单 ==\n" + _tail(man, 1800))
        parts.append("解包目录：%s" % d)

    # ---------- 结构 ----------
    rc3, st, _ = await _sbx(
        "Z='%s'; D='%s'; "
        "echo '-- dex --'; unzip -l $Z | awk '{print $4}' | grep -E '\\.dex$' | tr '\\n' ' '; echo; "
        "echo '-- so --'; unzip -l $Z | awk '{print $4}' | grep -E '\\.so$' | head -20; "
        "echo '-- 加固特征 --'; (unzip -l $Z | grep -oE 'libjiagu|libDexHelper|libshella|libmobisec|libnesec|libSecShell' | sort -u || true); "
        "echo '-- assets(前10) --'; ls $D/assets 2>/dev/null | head -10"
        % (apk, "%s/out/%s" % (base, name[:-4])), timeout=60, uid=uid)
    parts.append("== 结构 ==\n" + _tail(st, 1800))

    if full:
        d = "%s/out/%s" % (base, name[:-4])
        rc, out, err = await _sbx("rm -rf '%s'; apktool d -f -q -o '%s' '%s' 2>&1 | tail -6"
                                  % (d, d, apk), timeout=timeout, uid=uid)
        if rc is None:
            parts.append("smali 解包超时（>%ss）：已产出的 smali 在 %s，可照常 smali_grep" % (timeout, d))
        else:
            _, _n, _ = await _sbx("find '%s' -name '*.smali' | wc -l" % d, timeout=30, uid=uid)
            parts.append("== smali ==\n%s 个 .smali，目录 %s" % ((_n or "").strip(), d))
    else:
        parts.append("要 smali 就把 full=true 再调一次 apk_recon（大包会慢几十秒）。")

    return "\n\n".join(parts)


# ---------------------------------------------------------------- jadx 反编译
async def jadx_decompile(target, query="", timeout=900, uid=None, wait=90):
    """jadx 反编译 APK/dex，后台跑 + 分段回报，绝不把整轮请求卡死。

    10MB 的包 jadx 要 3-6 分钟，中途一个 .java 都不写（先加载全部 dex 再落盘），
    同步等它就会让整轮回复被 reply_deadline 掐断，爸爸屏幕上只剩一段思考块。
    现在改成：nohup 起后台任务，最多等 wait 秒。这个 wait 是**硬总预算**——
    内部每次 docker exec / find / grep 都从同一个 deadline 里扣，
    到点立刻把「已产出 N 个 .java、目录在哪」交回去，模型马上出结论；
    再调一次本工具接着看进度或搜关键字。
    """
    tgt = (target or "").strip()
    if not tgt:
        return "缺 target：给 apk 路径或已解包目录"
    base = _root(uid) + "/rev"
    out = base + "/jadx-" + re.sub(r"[^\w.\-]", "_", os.path.basename(tgt))[:40]
    tag = re.sub(r"[^\w]", "_", os.path.basename(tgt))[:24] or "target"
    pidf = "/tmp/jadxrun-%s.pid" % tag
    logf = "/tmp/jadxrun-%s.log" % tag
    # 容器根目录只读：jadx 会往 ~/.config 写缓存，必须把 home / XDG 指到可写区
    env = ("mkdir -p /tmp/jadx-home /tmp/.config; "
           "export JAVA_OPTS=\"-Duser.home=/tmp/jadx-home\"; "
           "export XDG_CONFIG_HOME=/tmp/.config; ")

    # ---- 硬总预算：所有内部子调用共用这一个 deadline，不许任何一个越界 ----
    _budget = max(20, int(wait or 90))
    dl = time.time() + _budget

    def _rem():
        return dl - time.time()

    async def _sbx_lim(cmd, tmo):
        """带预算的 _sbx：剩余不够就直接放弃，绝不把整轮拖穿。"""
        r = _rem()
        if r <= 2:
            return None, "", "[本轮 %ss 预算用尽]" % _budget
        return await _sbx(cmd, timeout=int(max(2, min(tmo, r))), uid=uid)

    async def _state():
        """返回 (是否还在跑, 已产出 .java 数)"""
        _, st, _ = await _sbx_lim(
            "if test -f '%s' && kill -0 $(cat '%s') 2>/dev/null; then echo RUN; else echo IDLE; fi; "
            "find '%s' -name '*.java' 2>/dev/null | wc -l" % (pidf, pidf, out), 40)
        ls = (st or "").strip().splitlines()
        running = bool(ls) and ls[0].strip() == "RUN"
        n = ls[-1].strip() if ls else "0"
        return running, (int(n) if n.isdigit() else 0)

    async def _search(n, running):
        parts = []
        if running:
            parts.append("反编译仍在后台跑：已产出 %d 个 .java，目录 %s" % (n, out))
            parts.append("现在就能搜已产出的部分；要等全量就再调一次 jadx_decompile"
                         "（同样的 target 即可，不会重跑）。")
        else:
            parts.append("反编译完成：%d 个 .java，目录 %s" % (n, out))
        if _rem() <= 3:
            parts.append("（本次 %ss 预算已用尽，没再做搜索；再调一次本工具就能继续）" % _budget)
            return "\n\n".join(parts)
        q = (query or "").strip()
        if q:
            _, hits, _ = await _sbx_lim(
                "grep -rn --include='*.java' -F '%s' '%s' 2>/dev/null | head -40"
                % (q.replace("'", ""), out), 60)
            parts.append("== 搜 '%s' 命中 ==\n%s" % (q, _tail(hits, 3000) or "无命中"))
        else:
            _, tree, _ = await _sbx_lim(
                r"cd '%s' && find . -name '*.java' | sed 's|^\./||' | awk -F/ '{print $1\"/\"$2}' "
                "| sort | uniq -c | sort -rn | head -20" % out, 40)
            parts.append("== 包分布 ==\n" + _tail(tree, 1200))
        return "\n\n".join(parts)

    t_start = time.time()
    running, n = await _state()
    if not running and n > 0:
        return await _search(n, False)

    if not running:
        # 没有产物也没有进程：起后台任务（启动最多占 30 秒预算）
        rc, o, e = await _sbx_lim(
            env + "rm -rf '%s'; mkdir -p '%s'; "
            "setsid nohup jadx -j 8 --show-bad-code -d '%s' --no-res '%s' > '%s' 2>&1 & "
            "echo $! > '%s'; echo STARTED $(cat '%s')"
            % (out, out, out, tgt, logf, pidf, pidf), 30)
        if "STARTED" not in (o or ""):
            return "jadx 启动失败：%s" % _tail((o or "") + (e or ""), 600)
        log.info("jadx bg start uid=%s tgt=%s out=%s", uid, tgt, out)

    n = 0
    while _rem() > 8:
        await asyncio.sleep(min(12, max(1, _rem() - 6)))
        running, n = await _state()
        if not running:
            break
    if _rem() > 4:
        running, n = await _state()
    if not running and n == 0:
        _, tailtxt, _ = await _sbx_lim("tail -20 '%s'" % logf, 30)
        log.info("jadx wait fail uid=%s elapsed=%.1fs", uid, time.time() - t_start)
        return ("jadx 反编译失败，0 个 .java\n输出：\n%s" % _tail(tailtxt, 1500))
    log.info("jadx wait done uid=%s elapsed=%.1fs running=%s n=%s", uid,
             time.time() - t_start, running, n)
    return await _search(n, running)

# ---------------------------------------------------------------- smali 搜索
async def smali_grep(path, pattern, timeout=90, uid=None):
    """在 apktool 解包目录的 smali 里按关键字/正则搜，返回 file:line。"""
    p = (path or (_root(uid) + "/rev")).strip()
    pat = (pattern or "").strip()
    if not pat:
        return "缺 pattern"
    rc, out, err = await _sbx(
        "grep -rn --include='*.smali' -E '%s' '%s' 2>/dev/null | head -60"
        % (pat.replace("'", ""), p), timeout=timeout)
    if not (out or "").strip():
        return "smali 里没有匹配「%s」（目录 %s）" % (pat, p)
    return "命中（最多 60 条）：\n" + _tail(out, 3500)


# ---------------------------------------------------------------- 产物落盘 + 校验
CHECK_CMD = {
    ".py": "python3 -m py_compile '{f}' && echo PY_OK",
    ".js": "node --check '{f}' && echo JS_OK",
    ".mjs": "node --check '{f}' && echo JS_OK",
    ".sh": "bash -n '{f}' && echo SH_OK",
    ".json": "python3 -m json.tool '{f}' > /dev/null && echo JSON_OK",
    ".yml": "python3 -c \"import sys,yaml;yaml.safe_load(open('{f}'))\" && echo YAML_OK",
    ".yaml": "python3 -c \"import sys,yaml;yaml.safe_load(open('{f}'))\" && echo YAML_OK",
}


async def check_file(name, content, do_run=False, timeout=60, uid=None):
    """把文件写进 <用户目录>/out 并做真实语法校验（可选真跑一次）。"""
    nm = re.sub(r"[^\w.\-]", "_", (name or "out.txt"))[:80] or "out.txt"
    c = content or ""
    odir = _root(uid) + "/out"
    rc, _, err = await _sbx("mkdir -p '%s'" % odir, timeout=20, uid=uid)
    # 内容走 stdin 写盘，避免引号转义炸掉
    argv = ["docker", "exec", "-i", "-w", _root(uid), SBX_NAME, "bash", "-lc",
            "mkdir -p '%s' && cat > '%s/%s'" % (odir, odir, nm)]
    p = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, errb = await p.communicate(c.encode("utf-8"))
    path = "%s/%s" % (odir, nm)
    ext = os.path.splitext(nm)[1].lower()
    msg = ["已写入：%s（%d 字节）" % (path, len(c.encode("utf-8")))]
    cmd = CHECK_CMD.get(ext)
    if cmd:
        rc2, o2, e2 = await _sbx(cmd.format(f=path), timeout=timeout, uid=uid)
        ok = "OK" in (o2 or "")
        msg.append("语法校验：%s\n%s" % ("通过" if ok else "失败", _tail((o2 or "") + (e2 or ""), 1200)))
    else:
        msg.append("语法校验：该类型无内置检查器（%s）" % (ext or "无后缀"))
    if do_run and ext in (".py", ".sh"):
        rc3, o3, e3 = await _sbx("%s %s" % ("python3" if ext == ".py" else "bash", path),
                                 timeout=timeout, uid=uid)
        msg.append("实跑（%ss 上限）：rc=%s\n%s" % (timeout, rc3, _tail((o3 or "") + (e3 or ""), 1500)))
    return "\n".join(msg)


# ---------------------------------------------------------------- frida 脚本体检
async def frida_check(code, timeout=60, uid=None):
    """校验 Frida JS 脚本能否被 node 解析（语法级），并给出 API 使用清单。"""
    c = code or ""
    if not c.strip():
        return "缺 code"
    odir = _root(uid) + "/out"
    nm = "%s/frida_%d.js" % (odir, int(time.time()))
    argv = ["docker", "exec", "-i", "-w", _root(uid), SBX_NAME, "bash", "-lc",
            "mkdir -p '%s' && cat > '%s'" % (odir, nm)]
    p = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    await p.communicate(c.encode("utf-8"))
    rc, out, err = await _sbx("node --check '%s' && echo JS_OK" % nm, timeout=timeout, uid=uid)
    apis = sorted(set(re.findall(r"\b(Java\.perform|Java\.use|Interceptor\.attach|"
                                 r"Module\.findExportByName|NativeFunction|"
                                 r"send\(|recv\(|rpc\.exports|Process\.enumerateModules)\b", c)))
    return ("脚本已落盘：%s\n语法：%s\n%s\n检测到的 Frida API：%s"
            % (nm, "通过" if "JS_OK" in (out or "") else "失败",
               _tail((out or "") + (err or ""), 1000), ", ".join(apis) or "未识别"))
