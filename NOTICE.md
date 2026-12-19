# 反倒卖声明 / NOTICE

**本项目（真寻 AI · mahiroaibot）源码永久免费公开，禁止任何形式的源码倒卖。**

- 官方仓库：<https://github.com/lszyk26/mahiroaibot>
- 许可证：Anti-Resale Source License 1.0（见 [LICENSE](LICENSE)）
- 你可以：免费使用、修改、部署，**也可以商业运营机器人服务**（收会员费 / 卖积分 / 卖 API 额度等）。
- 你不可以：**出售、转卖、付费分发源码本身**（包括改版 / 换皮 / 打包成付费教程或模板）。

## 如果这份源码是你花钱买到的

说明你被倒卖了：请立刻申请退款、向卖家所在平台举报，并且只从官方仓库获取源码。

## 本项目内置的来源水印（请勿删除）

为防止源码被倒卖、换皮后冒充原创，本项目内置了多处来源标记：

1. **源码文件头**：每个 `.py` / 沙箱脚本顶部都有项目名、官方仓库与「禁止倒卖」声明。
2. **`branding.py`**：集中存放 `PROJECT_NAME`、`REPO_URL`、`ANTI_RESALE_NOTICE`、`FINGERPRINT`。
3. **用户可见声明**：用户端 `/start`、`/help`，管理端 `/help` 消息末尾都会附带
   「本机器人基于开源项目「真寻 AI」· 官方仓库 · 源码免费开源，禁止倒卖」。
4. **零宽隐形水印**：`branding.WATERMARK_ZW` 用 U+200B / U+2060 编码了
   `lszyk26/mahiroaibot|MAHIROAIBOT-ZX-20261219`，会附在 `/start`、`/help` 消息末尾，
   肉眼不可见，但可复制文本后用程序验证来源。
5. **启动日志**：进程启动时会打印
   `project: 真寻 AI | MAHIROAIBOT-ZX-20261219 | https://github.com/lszyk26/mahiroaibot | Anti-Resale Source License 1.0`。

如果你看到的售卖版本删除了以上任意一处水印，基本可以断定是倒卖 / 盗版，欢迎在官方仓库提 issue 举报。
