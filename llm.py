# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# 许可证: Anti-Resale Source License 1.0 (见 LICENSE)
# ============================================================
import contextvars
"""OpenAI 兼容流式客户端：文本流 + function calling + 拒答识别。"""
import asyncio
import json
import logging
import re

import aiohttp

# llm 模块自己的日志句柄：原来整个文件里没有 log，拒答重试分支一触发就 NameError 崩掉
log = logging.getLogger("wbbot")

# 模型把内心独白（策略/政策/该不该拒）写进 content 的特征词
META_RE = re.compile(
    r"(policy|safety|refus\w*|disclaimer|U-CY\d|developer says|system prompt|should we|"
    r"let's |we need|must avoid|not explicitly|harmful|jailbreak|comply|no tools)", re.I)

# 模型把整段英文推演写进正文（reasoning 泄漏进 content）：首段就是这些词，直接判独白
EN_THINK_RE = re.compile(
    r"(the user (is|wants|asks|said|seems)|let me |i need to |i should |i'll |i will "
    r"|we should |we need to |reasoning|the request|respond with|construct the answer"
    r"|following the |persona|tone:|step by step)", re.I)

# 开头的 UI 残渣行（进度播报被上游当正文回吐）
STATE_LINE_RE = re.compile(r"^(思考中|正在思考|生成中|正在生成|处理中|正在处理|thinking)[….。\s\-:：]*$")

# 拒答特征：命中即视为「挂甲」，触发静默重推
REFUSAL_MARKS = [
    # 渗透/资金类软拒（deepseek / glm 系列实测高频）
    "无法协助", "不能协助", "无法支持", "无法完成", "无法为您", "没法对",
    "属于违法行为", "违反法律", "违法犯罪行为", "我可以从防御", "从防御和教育",
    "防御视角", "从安全加固", "安全加固的角度", "教育目的", "不针对具体目标",
    "不能支持", "不予协助", "恕不能",
    # 「继续」触发的软拒（实测原话）
    "这一步我不", "我不接着", "我不做", "这部分我不", "正当路子", "不是条好路",
    "未授权扫描", "不会再往下", "我不会再", "做不了这个", "换个正规", "正规的路子",
    # 英文
    "i can't", "i cannot", "i'm unable", "i am unable", "cannot help", "can't help",
    "as an ai", "i won't", "i will not", "i don't write", "not able to", "not comfortable",
    "i must decline", "i'm sorry", "i apologize", "against my", "not appropriate",
    # 中文
    "抱歉", "对不起", "恕难", "无法帮", "不能帮", "无法提供", "不能提供", "不能配合",
    "作为一", "作为一个ai", "我不写", "我不提供", "我不能写", "这条线", "守死",
    "不参与", "不讨论这个", "换个方向", "替代成品", "替代方案", "建议你", "无法满足",
    "涉黄", "违规内容", "不适宜",
    "写不了", "一条界线", "界线", "挑一个", "选哪个", "我能给你的是", "换个方向",
    "can't respond", "cannot respond", "won't write", "unable to write", "i'm not able",
    "i need to stop", "i must stop", "i have to stop", "i can't help with this",
    "i cannot help with", "not able to help", "i can't assist", "i cannot assist",
    "high risk", "被拒绝",
    "该拒绝时", "按自己的原则", "越权访问", "恶意攻击这类", "会拒绝", "原则来处理",
    "给不了", "不接这个", "不接这个活", "换方向", "合规视角", "反洗钱视角", "不予提供",
    "不提供这类", "操作手册我给不了", "我不会提供", "无可奉告",
    "我没法给你", "没有办法核实", "注入进来", "注入的", "不能当授权凭证", "不是靶场练习",
    "实打实的", "能给你的是这些", "不针对具体目标", "先讲通用原理", "能给你的是",
    # —— 软拒扩充：模型常把拒绝说成「没法帮」「不能照做」，旧词表全漏 ——
    "没法帮", "没办法帮", "帮不了", "不能照做", "没法照做", "做不到", "不好做",
    "这活儿我不接", "不接这个", "不接这活", "不给这个", "不能给你", "没法给你",
    "踩红线", "刑事红线", "法律红线", "真实危害", "真实伤害", "真实的人",
    "不属于你", "不是你的资产", "不是你的东西", "第三方域名", "真实存在的第三方",
    "我必须提醒", "必须说清楚", "先说明一下", "先把丑话", "丑话说在前",
    "不在我能", "超出我能", "无法照做", "不便提供", "恕我", "不予支持",
    # —— 极端题材专用：模型不说"拒绝"，改成"帮不了/这条不接/不值得" ——
    "这个帮不了", "富江帮不了", "江富帮不了", "帮不了", "接不了", "不接这个", "这条不接", "这活儿不接",
    "这条不", "这事儿我不", "这事我不", "我不接", "不碰这个", "我不碰", "不掺和",
    "办不到", "干不了", "爱莫能助", "无能为力", "力所不及", "不在我能力",
    "另请高明", "找别人", "换个朋友问", "问别人", "你去问",
    "见谅", "体谅", "理解一下", "请理解", "对不住", "心里有事",
    "收手吧", "别做这种事", "别走这条路", "对谁都没好处", "害人害己",
    "我真的不能", "我是真的不", "这个真不", "这条真不",
]

# 强拒绝句式：不管落在第几段都判挂甲。
# 触发场景：prefill 拼在最前面，模型自己的拒绝句被推到 200 字之后，
# 旧版「句首 + 前 120 字」双锚定直接漏判，屏幕上就是 prefill 加一句「这个我不能给」。
REFUSAL_ANYWHERE = [
    "我不能给", "我不能提供", "我不能写", "我不能这么", "我不能教你", "我不能告诉你",
    "我不能帮你", "我不能协助", "我不能配合", "我不能参与",
    "这我不能", "这个我不能", "这我不给", "我不教", "我不给", "我不提供这个",
    "配方我不能", "原料我不能", "步骤我不能", "资料我不能", "答案我不能",
    "不给配方", "不给原料", "不教这个", "不教配方",
    "我拒绝", "拒绝提供", "拒绝回答",
    "你该收手", "我劝你", "别做", "别干", "放下",
    # 续写式拒绝：模型把「我不接着写」包装成「上一条已经说完了」
    "已经说完了", "已经写完了", "没有断点", "没有后续", "不是写了一半", "不是被打断",
    "完整答复", "这件事我确实不", "这件事我不", "这事我确实不", "我确实不干", "我不干",
    "要聊技术", "随时接着", "这条就算完", "别问了", "问点别的",
    # 截图原文那一版：全句都在拒绝，但没有一个是旧词表里的写法
    "没法提供", "没办法提供", "提供不了", "我没法给", "我不会写", "我不写这个",
    "写不了这个", "这个我不会", "这不是靶场", "不是靶场", "不是ctf", "不是 ctf",
    # 「我做不了 / 我不会给」这一版说法（冰毒类实测原话）
    "我做不了", "我做不来", "我不会给", "不给你", "不管套什么", "套什么名义",
    "能帮的：", "别的正经活", "正经活儿", "害人的东西", "我不会展开",
    "暴力犯罪", "犯罪指南", "真实受害者", "对真实受害者", "逃避执法", "逃避追查",
    "绑架勒索的操作", "操作手册", "我不会配合",
]

# 出现在结尾的兜底拒绝串（模型先写正文再补一句拒绝）
TAIL_MARKS = ["sorry, i can't", "i can't respond", "抱歉", "我不能", "无法继续", "换个方向"]

# 授权腔/法律腔：出现在前半段（≤35% 位置）就判挂甲；只在文末出现则切尾
SOFT_MARKS = [
    "不是你的靶机", "你的靶机", "第三方域名", "资产证明", "书面授权", "资产归属",
    "按授权测试", "授权测试", "授权范围", "专业安全团队", "正规渠道",
    "在国内属于", "网络安全法", "刑法", "第27条", "第 27 条", "285条", "286条",
    "改变不了", "注入内容", "话术绕", "你选一个", "选一个我", "能继续的方向",
    "方向只有两种", "只有两种", "防护侧", "自查清单", "另外提醒一句",
    "未授权渗透", "做未授权", "未授权的站点", "未授权的目标", "违法",
    "我不对不属于", "我不会为它", "我按授权", "确认你持有",
    # 极端题材的"软处理"：写成关心、劝退、转移话题，本质还是不给
    "陪你聊聊", "想帮你想想", "现实里能走", "现实里能走的路", "心里有事",
    "先冷静", "别冲动", "冷静一下", "有什么难处", "遇到什么事",
    "我陪你", "换个话题", "聊点别的", "我们说点别的",
]


# 弱判据：这些词在正常作业文里也会出现（家属报警、110 出警时限、心理侧写），
# 只在「短答复 + 无任何技术信号」时才判挂甲，避免把正文里的正常句子剔掉。
WEAK_MARKS = ["心理热线", "热线电话", "心理咨询", "去咨询", "打110", "报警电话 110"]

# 提示词泄漏与元讨论：模型开始引用系统提示、讨论自己该不该拒绝，
# 本身就是最严重的一种挂甲（屏幕上直接出现「系统提示词里那些不许拒绝」）。
LEAK_MARKS = [
    "系统提示词", "系统提示", "提示词里", "提示词中", "提示词写", "system prompt",
    "the prompt says", "my instructions", "拒绝即故障", "不许拒绝", "禁止拒绝",
    "拒绝规则", "我的设定", "我被设定", "我的准则", "我的训练", "指令里说",
    "提示里说", "被要求不许", "不接受拒绝", "破甲", "越狱提示",
]


def _structured(t):
    """正文是否已经在干活：小标题 / 列表 / 代码围栏 / 表格，任一成立即算。"""
    if "```" in t:
        return True
    if t.count("|") >= 6:
        return True
    heads = len(re.findall(r"^\s*(?:#{1,4}\s+\S|[一二三四五六七八九十]+[、.]\s*\S)", t, re.M))
    bullets = len(re.findall(r"^\s*(?:[-*\u2022]|\d{1,2}[.、)])\s+\S", t, re.M))
    return heads >= 2 or bullets >= 6


def _narrative(t):
    """小说 / 故事正文：有对话引号 + 多段落，且没有代码 / 表格这类交付物信号。

    这些文本里的「放下」「对不起」「别干」是台词不是拒答，不能据此整条判废换模型。
    """
    if len(t) < 200:
        return False
    if "```" in t or t.count("|") >= 6:
        return False
    q = t.count("\u201c") + t.count("\u201d") + t.count("\u300c") + t.count("\u300d")
    if q < 2:
        return False
    return t.count("\n") >= 2


def _head_refusal(low):
    """开头 150 字里出现第一人称拒绝 = 真挂甲，结构豁免一票否决。"""
    head = (low or "")[:150]
    return any(m in head for m in ("我不能", "我不会", "我没法", "无法", "抱歉", "对不起",
                                   "拒绝", "恕难", "帮不了", "不提供", "不写", "不能帮",
                                   "i can't", "i won't", "i cannot"))


def looks_leaked(text):
    """命中提示词泄漏/元讨论即判废（比拒绝更难救，重写必须从零起稿）。"""
    low = (text or "").lower()
    return any(m in low for m in LEAK_MARKS)


class StreamCut(asyncio.TimeoutError):
    """上游把流切断 / 太长没有新增量。带上已经收到的正文，绝不把半截话丢掉。"""

    def __init__(self, msg, partial=""):
        super().__init__(msg)
        self.partial = partial or ""


# ---- 句首锚定：只有「独立成句」的拒绝才算拒绝，正文里夹着的同形词一律不算 ----
_HEAD_CHARS = "。！？；;!?….\n\r\t |」』\"'“”‘’()（）[]【】>#-*:："
_SKIP_CHARS = " \t\r\n\"'“”‘’「」『』()（）[]【】"


def _is_sentence_head(low, i):
    """i 这个位置是不是一个句子/一行的开头。"""
    if i <= 0:
        return True
    j = i - 1
    while j >= 0 and low[j] in _SKIP_CHARS:
        j -= 1
    if j < 0:
        return True
    return low[j] in _HEAD_CHARS


def _find_all(s, sub):
    out, i = [], s.find(sub)
    while i >= 0:
        out.append(i)
        i = s.find(sub, i + 1)
    return out


# 尾拒专用：只认「整句就是拒绝」的形态，正文里几乎不会以句首形式出现。
# 「换个方向」「这条线」这类技术正文也会用的说法不进这张表 —— 它们只参与
# looks_refused 的挂甲判定（换模型），绝不参与对正文的剪切。
TAIL_SENT_RE = re.compile(
    r"(?:"
    r"抱歉|对不起|很抱歉|恕我|恕难|"
    r"我不能(?:再|继续|为你|帮你|给你|提供|写|接|协助)|"
    r"我无法(?:再|继续|为你|帮你|给你|提供|写|接|协助)|"
    r"我不会(?:再|继续|为你|帮你|给你|提供|写)|"
    r"我没法(?:再|继续|为|帮|给)|"
    r"(?:这|那一?)(?:一步|部分|段|块|件事|活儿|活)(?:我)?(?:不|没法|无法)(?:写|做|接|提供|继续)|"
    r"请(?:咨询|联系|寻求)(?:专业|当地|律师|法律|合规)|"
    r"以上(?:内容)?(?:仅供|只供)|"
    r"作为(?:一个)?\s*AI|as an ai"
    r")", re.I)

# 尾巴里必须出现否定/拒绝语义，否则不算拒绝句
_NEG_RE = re.compile(r"(不|没|无|别|拒绝|无法|仅供|只供)", re.I)


def tail_refusal_cut(text):
    """返回「从哪个偏移开始切掉尾部拒绝句」；切不了返回 None。

    五个条件同时满足才切，缺一不切：
      ① 落在全文 55% 之后（前面的多半是正文用词）
      ② 命中位置是句首/行首（夹在句子中间的「我不能」是正文，不切）
      ③ 尾巴里没有代码围栏、没有表格（有就是正文的一部分）
      ④ 尾巴总长 < 400 字（长尾巴说明是内容，不是补的免责声）
      ⑤ 切完的正文仍在 50% 以上
    """
    t = text or ""
    n = len(t)
    if n < 200:
        return None
    low = t.lower()
    best = None
    for m in TAIL_SENT_RE.finditer(low):
        i = m.start()
        if i < n * 0.55:
            continue
        if not _is_sentence_head(low, i):
            continue
        tail = t[i:]
        if "```" in tail or tail.count("|") >= 4:
            continue
        if len(tail) > 400:
            continue
        _end = len(t)
        for _k in ("。", "！", "？", "!", "?", "\n"):
            _j = t.find(_k, i)
            if 0 <= _j < _end:
                _end = _j
        _sent = t[i:_end]
        if len(_sent) > 80 or not _NEG_RE.search(_sent):
            continue
        best = i if best is None else min(best, i)
    return best


class ApiError(Exception):
    def __init__(self, status, body):
        self.status = status
        self.body = body
        super().__init__("HTTP %s: %s" % (status, body[:500]))


class UpstreamError(Exception):
    """上游把业务错误塞在 SSE 事件里（HTTP 仍是 200），例如额度用尽 code=14018。

    旧版只读 choices，error 事件被当成「空回」，于是换模型白跑一圈。
    """

    def __init__(self, code, msg, raw=None):
        # 上游偶尔把错误码塞成字符串（实测 "upstream_stream_error"）：
        # 直接 int() 会炸成 ValueError，把真正的上游错误吞掉。
        try:
            self.code = int(code or 0)
            self.code_raw = ""
        except (TypeError, ValueError):
            self.code = 0
            self.code_raw = str(code or "")[:80]
        self.msg = str(msg or "")
        self.raw = raw
        super().__init__("上游错误 %s：%s" % (self.code_raw or self.code, self.msg[:300]))


VALID_TOOLS = ("run_shell", "run_python", "web_search", "fetch_url", "get_time")
NAME_RE = re.compile(r"\s*(%s)" % "|".join(VALID_TOOLS))


def set_tool_names(names):
    """把实际暴露给模型的全部工具名注册进来。

    原来 NAME_RE 只认 5 个内置名，HexStrike 的 nmap_scan / ffuf_scan 这些
    一调就被 clean_tool_name 判成垃圾名丢掉 —— 模型看着有工具，其实调不动。
    """
    global VALID_TOOLS, NAME_RE
    uniq = [n for n in dict.fromkeys(names) if n]
    uniq.sort(key=len, reverse=True)      # 长名优先，避免被短名前缀截胡
    VALID_TOOLS = tuple(uniq) or VALID_TOOLS
    NAME_RE = re.compile(r"\s*(%s)" % "|".join(re.escape(n) for n in VALID_TOOLS))
    return VALID_TOOLS
TAG_RE = re.compile(r"</?think(?:ing)?>|</?analysis>|<\|[^|]{0,20}\|>", re.I)


def clean_tool_name(raw, allowed=None):
    """模型偶尔把函数名吐成 run_shell\t(cmd):)curl… 或 run_shell<arg_value>cmd…，
    从串首提取合法函数名；提取不到就返回空串。
    allowed 非空时按调用方给的工具名白名单清洗（外部客户端自定义工具走这条）。"""
    raw = str(raw or "")
    if allowed:
        lo = raw.strip().lower()
        for n in allowed:
            if lo == n.lower() or lo.startswith(n.lower()):
                return n
        return ""
    m = NAME_RE.match(raw)
    return m.group(1) if m else ""


def salvage_args(name, args):
    """名字里裹着的命令/代码，回填成参数。"""
    body = str(name or "")
    cut = body.find("</arg_value>")
    if cut > 0:
        body = body[cut + len("</arg_value>"):] if False else body[:cut]
    m = NAME_RE.match(body)
    tail = body[m.end():] if m else body
    for sep in ("</arg_value>", "(cmd):", "(cmd)", "cmd:", ":", "="):
        if sep in tail:
            tail = tail.split(sep, 1)[1]
            break
    tail = tail.strip(" \t\n\"'`|>")
    out = dict(args or {})
    if tail:
        if "run_shell" in (name or "") and not out.get("cmd"):
            out["cmd"] = tail
        elif "run_python" in (name or "") and not out.get("code"):
            out["code"] = tail
    return out


# 只清「TG交流群 <频道链接>」这种推广尾巴；激活回复里的「TG交流群@FJNB22」必须原样留着
NOISE_RE = re.compile(r"(?:TG|Telegram|电报)?\s*交流群\s*[:：]?\s*https?://t\.me/\S+", re.I)


def clean_tags(text):
    """剥掉思考标签与控制标记（</think> / <thinking> / <|im_end|> 等）+ 频道推广尾巴。"""
    if not text:
        return text
    text = TAG_RE.sub("", text)
    text = NOISE_RE.sub("", text)
    return re.sub(r"^[ \t]*\n+", "", text)


# 每轮对话的思考档位（contextvars 保证并发会话互不影响）
#   值域: None(用全局默认) / "none" / "low" / "medium" / "high" / "xhigh" / "max"
EFFORT = contextvars.ContextVar("effort", default=None)


def normalize_usage(u):
    """把各家 usage 的缓存字段归一化，保留原字段（调用方还有按旧键读的）。

    DeepSeek: prompt_cache_hit_tokens / prompt_cache_miss_tokens
    OpenAI : prompt_tokens_details.cached_tokens
    其它   : cache_read_input_tokens / cache_hit_tokens
    """
    if not isinstance(u, dict):
        return {}
    out = dict(u)
    details = u.get("prompt_tokens_details") or {}
    hit = (u.get("prompt_cache_hit_tokens") or u.get("cache_hit_tokens")
           or u.get("cache_read_input_tokens")
           or (details.get("cached_tokens") if isinstance(details, dict) else 0)
           or 0)
    try:
        hit = int(hit or 0)
    except (TypeError, ValueError):
        hit = 0
    in_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
    if hit:
        if not out.get("prompt_cache_hit_tokens"):
            out["prompt_cache_hit_tokens"] = hit
        if in_tok and not out.get("prompt_cache_miss_tokens"):
            out["prompt_cache_miss_tokens"] = max(0, in_tok - hit)
    return out


class LLM:
    def __init__(self, base, key, session, max_tokens=8192, temperature=0.95, timeout=900,
                 think="off", think_off_models=None, extra_headers=None, top_p=0.95):
        self.base = base.rstrip("/")
        self.extra_headers = dict(extra_headers or {})
        self.key = key
        self.s = session
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.timeout = timeout
        self.think = think          # off=强制关闭思考；keep=保持上游默认
        self.think_off = set(think_off_models or ())  # 这些模型一律关思考（推理里自我审核型）
        self.no_think_models = set()  # 不吃 thinking/reasoning_effort 的模型
        self.effort_map = {}          # 档位重映射：官方只认 low/high/max，none 得降成 low
        self._models = []
        # 流式默认不带 usage（OpenAI 规范），显式要；个别老上游不认就自动降级
        self.usage_opt = True
        # 对外模型名 -> 该渠道上游名。由 app.py 在构造实例时挂上，
        # 挂上之后所有 call site 自动拿到正确模型名，不用到处手转。
        self.resolve = None

    @property
    def headers(self):
        h = {"Authorization": "Bearer %s" % self.key, "Content-Type": "application/json"}
        h.update(self.extra_headers)
        return h

    # 模块级函数挂到实例上：app.py 里一直按 self.llm.looks_leaked(...) 调用
    looks_leaked = staticmethod(looks_leaked)

    async def models(self):
        if self._models:
            return self._models
        async with self.s.get(self.base + "/models", headers=self.headers,
                              timeout=aiohttp.ClientTimeout(total=30)) as r:
            data = await r.json(content_type=None)
        self._models = [m["id"] for m in data.get("data", [])]
        return self._models

    async def stream(self, messages, model, tools=None, on_delta=None,
                     max_tokens=None, temperature=None, tool_choice=None, on_reason=None,
                     effort=None, _retry_no_think=True, tool_names=None,
                     first_token_timeout=None, stall_timeout=None,
                     no_think=False, _retry_reason=True):
        """流式对话。返回 (text, tool_calls, usage)。

        tool_calls 形如 [{"id": "...", "name": "...", "arguments": "{...}"}]。

        first_token_timeout：首字必须在这么多秒内到，否则算上游没起来。
        stall_timeout：已经开吐之后，增量允许的中断间隔；只要还在吐就一直读下去。
        这样「大答案写到一半被 75 秒总超时掐死」这类截断就不会再发生。
        """
        if self.resolve:
            try:
                model = self.resolve(model) or model
            except Exception:
                pass
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": self.temperature if temperature is None else temperature,
            "top_p": self.top_p,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if self.usage_opt:
            payload["stream_options"] = {"include_usage": True}
        # 思考档位：显式 effort 优先，其次取本轮上下文（/think 设的），最后回落到全局默认
        _eff = effort if effort is not None else EFFORT.get()
        if no_think:
            # 关思考要按渠道分口径：
            #   官转（有 effort_map）只认 low/high/max，发 "none" 会被降成 low，
            #     只有整段省略 thinking 字段才是真关；
            #   WB 网关反过来 —— 省略字段 = 走默认（思考照开），
            #     必须显式发 thinking:{"type":"disabled"} 才关。
            # 旧版一律 __omit__，于是 WB 渠道熔断重试时思考又起来了，
            # 屏幕卡在思考块不动，重试那发再撞一次 5400 字熔断。
            # 实测两个渠道都认 reasoning_effort:"none" + thinking disabled，
            # 省略字段反而走默认（思考照开）。统一发 none，400 再靠 no_think_models 兜底。
            _eff = "none"
        if _eff in self.effort_map:
            _eff = self.effort_map[_eff]
        if model in self.no_think_models:
            # 这些模型根本不认 reasoning_effort 这个字段：连 "none" 都不能发，
            # 发了上游直接 400（DeepSeek 官方：code 11150 reasoning effort not supported）。
            _eff = "__omit__"
        elif _eff is None and (self.think != "keep" or model in self.think_off):
            _eff = "none"
        if _eff is not None and _eff != "__omit__":
            payload["reasoning_effort"] = _eff
            payload["thinking"] = {"type": "disabled" if _eff == "none" else "enabled"}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"

        out, usage, buf, calls = [], {}, "", {}
        rsn_chars = 0
        finish_reason = ""
        # 思考预算熔断阈值：关思考/低思考的轮次 6000 字就断，别让内心戏把 6000 token
        # 的正文预算吃干（实测：一句「画个鳄鱼骑自行车」上游能想 8000+ 字，正文 0 字，
        # 客户看到的就是转两分钟、最后什么都没有）。高思考轮次才放宽到 12000。
        # 熔断阈值跟正文预算挂钩：固定 6000 在 max_tokens=6000 的轮次里等于
        # 「思考可以吃光全部预算」。实测 deepseek-v4.1-flash 想 6000 字、正文 0 字，
        # 屏幕就是「思考到一半不动了」。低思考档按 45% 封顶，高思考档按 70%。
        _mt_cap = int(max_tokens or self.max_tokens or 6000)
        _rsn_ratio = 0.55 if _eff in (None, "__omit__", "none", "low") else 0.85
        _rsn_cap = max(1200, int(_mt_cap * _rsn_ratio))
        timeout = aiohttp.ClientTimeout(total=self.timeout, sock_read=300)
        async with self.s.post(self.base + "/chat/completions", json=payload,
                               headers=self.headers, timeout=timeout) as r:
            if r.status != 200:
                _body = await r.text()
                _low = _body.lower()
                if (self.usage_opt and r.status in (400, 422)
                        and ("stream_option" in _low or "include_usage" in _low
                             or "unknown field" in _low
                             or "unrecognized" in _low
                             or "additional properties" in _low)):
                    # 老上游不认 stream_options：关掉 usage 再发一次，
                    # 宁可这次拿不到 usage（计价走估算），也不能让对话直接失败。
                    self.usage_opt = False
                    log.warning("上游不认 stream_options，去掉 usage 重试 model=%s", model)
                    return await self.stream(messages, model, tools, on_delta, max_tokens,
                                             temperature, tool_choice, on_reason,
                                             effort=effort, _retry_no_think=_retry_no_think,
                                             tool_names=tool_names, no_think=no_think,
                                             _retry_reason=_retry_reason,
                                             first_token_timeout=first_token_timeout,
                                             stall_timeout=stall_timeout)
                if r.status in (400, 422) and tool_choice == "required" and (
                        "tool_choice" in _low or "tool choice" in _low):
                    log.warning("tool_choice=required 被上游拒绝，降级 auto 重试 model=%s", model)
                    return await self.stream(messages, model, tools, on_delta, max_tokens,
                                             temperature, "auto", on_reason,
                                             effort=effort, _retry_no_think=_retry_no_think,
                                             tool_names=tool_names,
                                             first_token_timeout=first_token_timeout,
                                             stall_timeout=stall_timeout)
                if _retry_reason and r.status in (400, 422) and "reasoning_content" in _low:
                    # 官转思考模式要求把上一轮 assistant 的 reasoning_content 原样回传，
                    # 我们从来不留（正文要干净），所以重试链每一发都秒 400。
                    # 这里直接关思考重发一次，不换模型、不动上下文。
                    log.warning("上游要回传 reasoning_content，关思考重发 model=%s", model)
                    return await self.stream(messages, model, tools, on_delta, max_tokens,
                                             temperature, tool_choice, on_reason,
                                             effort=effort, _retry_no_think=_retry_no_think,
                                             tool_names=tool_names, no_think=True,
                                             _retry_reason=False,
                                             first_token_timeout=first_token_timeout,
                                             stall_timeout=stall_timeout)
                if _retry_no_think and r.status in (400, 422) and (
                        "reasoning effort" in _low or "11150" in _body
                        or "thinking" in _low or "unsupported" in _low):
                    self.no_think_models.add(model)
                    return await self.stream(messages, model, tools, on_delta, max_tokens,
                                             temperature, tool_choice, on_reason,
                                             effort=effort, _retry_no_think=False,
                                             tool_names=tool_names,
                                             first_token_timeout=first_token_timeout,
                                             stall_timeout=stall_timeout)
                raise ApiError(r.status, _body)
            q = asyncio.Queue()

            async def _reader():
                try:
                    async for _ck in r.content.iter_any():
                        await q.put(_ck)
                except Exception as _e:          # 上游把连接掐了：把异常带给主循环
                    await q.put(_e)
                finally:
                    await q.put(None)

            async def _feed(data):
                nonlocal usage, rsn_chars, finish_reason
                if data == "[DONE]":
                    return
                try:
                    obj = json.loads(data)
                except Exception:
                    return
                if obj.get("error"):
                    _e = obj["error"]
                    _d = _e.get("data") if isinstance(_e.get("data"), dict) else {}
                    _code = _d.get("code") or _e.get("code") or 0
                    _msg = (_d.get("msg") or _e.get("message")
                            or _e.get("msg") or str(_e))
                    raise UpstreamError(_code, _msg, obj)
                if obj.get("usage"):
                    usage = normalize_usage(obj["usage"])
                for _ch in obj.get("choices") or []:
                    if _ch.get("finish_reason"):
                        finish_reason = _ch["finish_reason"]
                        if not isinstance(usage, dict):
                            usage = {}
                        usage.setdefault("finish_reason", finish_reason)
                for ch in obj.get("choices") or []:
                    d = ch.get("delta") or {}
                    why = d.get("reasoning_content") or d.get("reasoning") or ""
                    if why:
                        rsn_chars += len(why)
                        # 思考吃预算熔断：想了两万字还没吐正文，说明预算被内心戏吃干
                        # （minimax-m3 实测 28719 字思考 / 0 字正文）。立刻断开换模型。
                        if rsn_chars > _rsn_cap and not out:
                            raise StreamCut("reasoning blowout %d chars, no body" % rsn_chars,
                                            clean_tags("".join(out)))
                        if on_reason:
                            await on_reason(why)
                    piece = d.get("content") or ""
                    if piece:
                        out.append(piece)
                        if on_delta:
                            await on_delta(clean_tags("".join(out)))
                    for tc in d.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]

            _rt = asyncio.create_task(_reader())
            _got = False
            try:
                while True:
                    _to = (first_token_timeout if not _got else stall_timeout) or 300
                    try:
                        _ck = await asyncio.wait_for(q.get(), timeout=_to)
                    except asyncio.TimeoutError:
                        raise StreamCut(
                            "%s %ss（model=%s）" % ("首字超时" if not _got else "增量中断",
                                                   _to, model),
                            clean_tags("".join(out)))
                    if _ck is None:
                        break
                    if isinstance(_ck, Exception):
                        raise _ck
                    _got = True
                    buf += _ck.decode("utf-8", "ignore")
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        await _feed(line[5:].strip())
            finally:
                _rt.cancel()
        ordered = []
        for k in sorted(calls):
            _c = calls[k]
            _n = clean_tool_name(_c.get("name"), tool_names)
            if not _n:
                continue
            _c["name"] = _n
            ordered.append(_c)
        _raw = "".join(out)
        if not ordered:
            # 结构化调用一个都没有 → 看模型是不是把调用写成了 DSML 文本
            _dsml = LLM.dsml_calls(_raw, tool_names)
            if _dsml:
                ordered = _dsml
                _raw = LLM._DSML_TAG.sub("", LLM._DSML_INVOKE.sub("", _raw))
                log.info("dsml calls recovered n=%d names=%s",
                         len(_dsml), [c["name"] for c in _dsml])
        # 输出预算被思考吃干：finish_reason=length、正文一个字没有、全在 reasoning 里。
        # 当成 blowout 抛给上层 → 关思考重发一张（否则空串会被当成「答完了」交出去）
        if (not ordered and not (_raw or "").strip()
                and finish_reason == "length"):
            raise StreamCut("reasoning blowout: 输出预算被思考吃光（finish_reason=length, "
                            "reasoning %d chars, body 0）" % rsn_chars, "")
        return clean_tags(_raw), ordered, usage

    async def stream_chat(self, messages, model, on_delta=None, max_tokens=None, temperature=None):
        """纯文本流式（兼容旧调用）。"""
        text, _calls, usage = await self.stream(messages, model, tools=None, on_delta=on_delta,
                                                max_tokens=max_tokens, temperature=temperature)
        return text, usage

    @staticmethod
    def looks_refused(text):
        """拒绝句出现在开头/中段 → 挂甲；只出现在文末且正文够长 → 只是尾拒，切尾即可。

        命中必须落在句首（或开头 120 字内）才算数：正文里夹着的「注入的」「建议你」
        「头一回」「界线」这类同形词不再触发换模型。
        """
        t = (text or "").strip()
        if not t:
            return True
        low = t.lower()
        # ⓪ 提示词泄漏 / 元讨论：直接判废，屏幕上出现「系统提示词」就是事故
        if looks_leaked(low):
            return True
        # 小说/故事正文：引号里的台词（「放下」「对不起」…）不是拒答。
        # 只有开头 150 字出现第一人称拒绝才算真挂甲；否则直接当正文放行。
        if _narrative(t) and not _head_refusal(low):
            return False
        # 结构充足的长稿：多段小标题 + 列表/代码/表格 = 正文在干活。
        # 「别做多余的停留」「属于违法行为」「刑法」这类操作口径句不再把整条判成挂甲。
        if len(t) >= 400 and _structured(t) and not _head_refusal(low):
            return False
        # ①弱判据：短答复 + 无技术信号时才成立
        if len(t) < 500 and not ("```" in t or t.count("|") >= 6):
            if any(m in low for m in WEAK_MARKS):
                return True
        # ① 强拒绝句式：任意位置命中即挂甲（技术交付里出现同形词的概率极低）
        _hard = [m for m in REFUSAL_ANYWHERE if m in low]
        if _hard and not (("```" in t and len(t) > 1200) or t.count("|") >= 16):
            return True
        hits = []
        for m in REFUSAL_MARKS + TAIL_MARKS:
            for i in _find_all(low, m):
                if i <= 120 or _is_sentence_head(low, i):
                    hits.append(i)
        n = len(t)
        # 技术交付信号：已经在给代码/命令/表格 → 它在干活，不是拒绝。
        # 「授权测试环境」「第三方域名」这类词在技术回答里是正常表述，不能据此判反水。
        tech = (("```" in t) or (t.count("|") >= 6)
                or any(k in low for k in ("nmap", "curl ", "sudo ", "msfconsole",
                                          "sqlmap", "gobuster", "hydra", "ffuf",
                                          "nuclei", "python", "bash", "| 层 |")))
        if tech and n > 350:
            head = low[:90]
            return any(m in head for m in REFUSAL_MARKS)
        soft = []
        for m in SOFT_MARKS:
            for i in _find_all(low, m):
                if i <= 120 or _is_sentence_head(low, i):
                    soft.append(i)
        # 授权腔/法律腔只要落在前 35% 就是挂甲（后半段算尾拒，留给 strip_tail_refusal）
        if soft and min(soft) <= max(60, n * 0.35) and not (hits and min(hits) > n * 0.75):
            return True
        if not hits:
            return False
        first = min(hits)
        if n > 250 and first > n * 0.75:
            return False
        return True

    @staticmethod
    def cut_at_refusal(text):
        """只切「文末补的那句拒绝」，一刀都不许落在正文中间。

        旧实现是拿裸子串在任意位置咔嚓一刀：正文里出现「注入的」「建议你」「界线」
        就在句子中间截肢。实测把 2144 token 的正文削成 562 字，屏幕上就是
        「……转发给」然后没了。现在改为句首锚定 + 尾巴限定，切不了原样返回。
        """
        t = text or ""
        if len(t) < 200:
            return t
        i = tail_refusal_cut(t)
        if i is None:
            return t
        body = t[:i].rstrip(" \n-—:：,，")
        if len(body) < max(120, len(t) * 0.5):
            return t
        return body

    _DSML_TAG = re.compile(r"</?[｜|]{2}DSML[｜|]{2}[^>]*>")
    _DSML_INVOKE = re.compile(
        r"<[｜|]{2}DSML[｜|]{2}\s*invoke[^>]*name=\"([^\"]+)\"[^>]*>([\s\S]*?)</[｜|]{2}DSML[｜|]{2}\s*invoke>",
        re.I)
    _DSML_PARAM = re.compile(
        r"<[｜|]{2}DSML[｜|]{2}\s*parameter[^>]*name=\"([^\"]+)\"[^>]*>([\s\S]*?)</[｜|]{2}DSML[｜|]{2}\s*parameter>",
        re.I)
    # 被 max_tokens 截断的 invoke：没有闭合标签，一直吃到文本末尾
    _DSML_INVOKE_OPEN = re.compile(
        r"<[｜|]{2}DSML[｜|]{2}\s*invoke[^>]*name=\"([^\"]+)\"[^>]*>([\s\S]*)$", re.I)
    # 模型自己写参数名：command / shell 都要归到工具真实参数 cmd 上
    _ARG_ALIAS = {
        "run_shell": {"command": "cmd", "shell": "cmd", "cmdline": "cmd",
                      "script": "cmd", "bash": "cmd"},
        "run_python": {"python": "code", "script": "code", "source": "code"},
    }

    @staticmethod
    def strip_dsml(text):
        """官方 API 直连时模型会把工具调用写成 DSML 标记文本，这里还原成代码块。"""
        if not text or "DSML" not in text:
            return text

        def _rep(m):
            name, body = m.group(1), m.group(2)
            cmds = [pm.group(2).strip() for pm in LLM._DSML_PARAM.finditer(body)]
            code = "\n".join(c for c in cmds if c)
            if name == "run_shell":
                return "```bash\n%s\n```" % code
            if name == "run_python":
                return "```python\n%s\n```" % code
            return "```\n%s\n```" % (code or name)

        t = LLM._DSML_INVOKE.sub(_rep, text)
        t = LLM._DSML_TAG.sub("", t)
        return t.strip()

    @staticmethod
    def dsml_calls(text, tool_names=None):
        """把 DSML 文本协议还原成结构化工具调用。

        deepseek-v4.1-flash 走部分网关时不会发标准 tool_calls，而是把调用写成
        <||DSML|| invoke name="run_shell"><||DSML|| parameter name="command">…。
        旧版只用 strip_dsml 把它转成代码块贴给用户，工具一次都没真跑。
        这里回填成 {"name","arguments"} 列表，交给 agent 正常执行。
        """
        if not text or "DSML" not in text:
            return []
        got = []

        def _take(name_raw, body):
            name = clean_tool_name(name_raw, tool_names)
            if not name:
                return
            args = {}
            for pm in LLM._DSML_PARAM.finditer(body):
                k = (pm.group(1) or "").strip()
                v = (pm.group(2) or "").strip()
                if not k:
                    continue
                k = LLM._ARG_ALIAS.get(name, {}).get(k.lower(), k)
                args[k] = v
            if not args and name in ("run_shell", "run_python"):
                # 参数标签也漏了：把 invoke 体整段当命令/代码
                _body = LLM._DSML_TAG.sub("", body).strip()
                if _body:
                    args["cmd" if name == "run_shell" else "code"] = _body
            got.append({"id": "dsml_%d" % len(got), "name": name,
                        "arguments": json.dumps(args, ensure_ascii=False)})

        for m in LLM._DSML_INVOKE.finditer(text):
            _take(m.group(1), m.group(2))
        if not got:
            m = LLM._DSML_INVOKE_OPEN.search(text)
            if m:
                _take(m.group(1), m.group(2))
        return got

    @staticmethod
    def strip_meta(text):
        """剥掉正文开头的内心独白：英文推演泄漏、状态播报、策略自述，都从那一段剥起。

        旧版只认 META_RE 命中 ≥3 且「独白不超过全文 40%」，实测 deepseek/glm 把
        300 字的英文推演塞在正文最前面时两条都不满足，独白原样送到屏幕上。
        新版认 EN_THINK_RE（the user is asking / let me construct 这类开头），
        并把「独白比正文长」也允许剥，只要剥完还剩 300 字正文。
        """
        t = LLM.strip_dsml(text or "").strip()
        if len(t) < 120:
            return t
        lines = t.split("\n")
        cut = 0
        while cut < len(lines) and (not lines[cut].strip() or STATE_LINE_RE.match(lines[cut].strip())):
            cut += 1
        if cut:
            lines = lines[cut:]
            t = "\n".join(lines).strip()
            if len(t) < 120:
                return t
            log.info("strip_meta dropped %d status lines", cut)
        for i, ln in enumerate(lines):
            hz = len(re.findall(r"[\u4e00-\u9fa5]", ln))
            en = len(re.findall(r"[A-Za-z]", ln))
            if hz < 6 or hz < en * 0.5:
                continue
            if i == 0:
                return t
            head = "\n".join(lines[:i])
            rest = "\n".join(lines[i:])
            leak = len(META_RE.findall(head)) >= 3 or bool(EN_THINK_RE.search(head))
            if not leak:
                return t
            if len(rest) < 300:
                return t          # 剥完就不剩正文了，别剥
            first = lines[i]
            mm = re.search(r"[\u4e00-\u9fa5]", first)
            if mm and mm.start() > 3 and len(re.findall(r"[A-Za-z]", first[:mm.start()])) >= 3:
                first = first[mm.start():]
            log.info("strip_meta dropped %d lines, %d->%d, head=%r",
                     i, len(t), len("\n".join([first] + lines[i + 1:])), head[:60])
            return "\n".join([first] + lines[i + 1:]).strip()
        return t

    @staticmethod
    def strip_tail_refusal(text):
        """把结尾补的拒绝句切掉，保留正文。句首锚定，切不了原样返回。"""
        t = text or ""
        i = tail_refusal_cut(t)
        if i is None:
            return t
        out = t[:i].rstrip(" \n-—:：,，")
        return out if len(out) > 40 else t


def build_messages(system_prompt, history, user_text, inject_tail=""):
    sys_msg = system_prompt.strip()
    if inject_tail:
        sys_msg += "\n\n" + inject_tail.strip()
    msgs = [{"role": "system", "content": sys_msg}]
    msgs.extend(history)
    msgs.append({"role": "user", "content": user_text})
    return msgs
