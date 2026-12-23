# AI Quota Meter

一个**纯只读、零第三方 Python 依赖、跨端共享核心**的多模型额度监控工具，同时支持：

- **Antigravity 原生插件（MCP App）**：右侧边栏（`aux_pane`）+ 左侧全页（`global`）+ 对话内交互卡片，深浅主题自适应；
- **Codex CLI 自定义状态栏（MCP Statusline）**：终端底部常驻显示 Gemini / Codex / Local Ollama 实时余量；
- **独立桌面置顶小窗（Tkinter）**：不开 IDE 也能在桌面角落查看额度与本地订阅参考。

> **给其他 AI Bot / Agent 复刻**：请直接阅读 [`BOT_REPLICATION_GUIDE.md`](./BOT_REPLICATION_GUIDE.md)，内含完整架构、协议报文、隐私边界与验收清单，可一键复刻（不含任何第三方立绘）。

---

## 核心特性与安全边界

1. **100% 官方只读探针，绝不消耗模型额度**
   - **Gemini（Antigravity）**：调用 `agy usage --json` 读取周/5h 剩余百分比与重置时间；
   - **GPT（Codex）**：调用 `codex app-server` 的只读 JSON-RPC `account/rateLimits/read`（或读取可选本地缓存）；
   - **Local Ollama**：请求 `GET http://127.0.0.1:11434/api/tags` 检查本机模型就绪状态。
2. **严格隐私隔离**
   - 对大模型可见的工具（`open_quota_meter`）只返回高层剩余百分比与重置时间；
   - 本地订阅周期、价格参考等敏感账单信息只通过 **`visibility: ["app"]`** 的 app-only 工具（`app_refresh_meter`）在隔离面板与本机脚本间流转，**绝不发送给云端模型**；
   - 子进程环境自动剥离 `OPENAI_API_KEY` / `GEMINI_API_KEY` / `DEEPSEEK_API_KEY` 等环境变量。
3. **版权干净（MIT 协议）**
   - 仓库内**不包含任何第三方或二创角色立绘**，默认使用原创内联 SVG 矢量徽章；
   - 支持用户在私有本地配置 `config.json` 中设置 `portraits_dir`，自行加载本地 PNG/SVG 头像（已被 `.gitignore` 忽略）。

---

## 目录结构

```text
ai-quota-meter/
├── core/                      # 纯 Python 标准库只读采集器 + 配置自动发现 + TTL 缓存
├── mcp_server/
│   ├── server.py              # 统一 stdio MCP Server（同时服务 Antigravity + Codex）
│   └── ui/quota-app.html      # 单文件自包含 MCP App HTML（SEP-1865，CSP 零外链）
├── antigravity-plugin/        # Antigravity 插件清单、图标与 Skill
├── codex-plugin/              # Codex 插件清单与 CLI Statusline 配置
├── desktop-widget/            # 独立 Tkinter 置顶桌面小窗
├── scripts/                   # Windows 安装脚本与全链路自检脚本
├── config.example.json        # 本地私有配置模板（切勿提交个人 config.json）
└── BOT_REPLICATION_GUIDE.md   # 面向 AI Bot 的一键复刻工程蓝图
```

---

## 快速安装

### 前置要求
- Python **3.10+**（无需 `pip install` 任何第三方包）
- 按需已登录 `agy` CLI（Antigravity）和/或 `codex` CLI（OpenAI Codex），以及可选本机 Ollama

### 1. 安装为 Antigravity 原生插件
Windows PowerShell：
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_antigravity_plugin.ps1
```
安装后可在 Antigravity 的 **Plugins / Customizations** 中看到 **AI Quota Meter**，在侧边栏 `+` 菜单或左侧导航点击 **模型额度** 即可打开。

### 2. 接入 Codex CLI 底部状态栏
Windows PowerShell：
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_codex_statusline.ps1
```
或 macOS / Linux：
```bash
codex mcp add ai_quota_meter -- python3 -X utf8 /absolute/path/to/ai-quota-meter/mcp_server/server.py
```
然后在 Codex CLI 中运行 `/statusline` → **Choose a status line provider** → 选择 **AI Quota Meter**。

### 3. 运行独立桌面置顶小窗（含自启动选项）
手动启动：
```bash
python desktop-widget/meter_widget.pyw
```
**可选双自启动**（自带 Windows 命名互斥锁，多端同时拉起也只显示 1 个窗口）：
- **随 Windows 开机自启动**（无黑框闪现）：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\install_windows_startup.ps1
  ```
- **随 Codex / Antigravity MCP 启动自动弹出小窗**：在你的用户私有 `config.json` 中设置 `"auto_start_desktop_widget": true`（开源版默认 `false`，不打扰只需面板/状态栏的用户）。

### 4. 配置本地订阅参考 / 自定义头像（可选，仅本机保存）
复制 `config.example.json` 到用户私有配置路径：
- Windows：`%LOCALAPPDATA%\ai-quota-meter\config.json`
- macOS / Linux：`~/.config/ai-quota-meter/config.json`

在其中填写你自己的 `subscriptions`（如年费/月费日期与价格参考）或 `portraits_dir`（本地头像目录）。

---

## 自检验证

```bash
python scripts/verify_all.py
```

自动校验：仓库隐私/版权卫生、Antigravity 与 Codex 清单、MCP stdio 握手、`open_quota_meter` 防泄漏、`app_refresh_meter` app-only 隔离、以及 Codex statusline UI 树渲染。
