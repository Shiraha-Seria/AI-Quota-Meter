# AI Quota Meter

**1.1.0** · 在一个面板看 Gemini、ChatGPT 和本机 Ollama 的可用状态。额度卡显示剩余比例与本地重置时间。订阅名称可以自动识别，也可以点开填写。Python 3.10+，运行核心只用标准库。

| 入口 | 能做什么 |
| --- | --- |
| 支持 MCP Apps 的宿主和 Antigravity | 额度卡、订阅编辑、可选的本机 Codex 运行指标 |
| 独立桌面小窗（Tkinter） | 置顶、收起、查额度、编辑订阅 |
| Codex CLI 状态栏 | 看额度和本机就绪状态。订阅设置请用上面两个入口 |
| 聊天工具 `open_quota_meter` | 读取版本、额度、重置时间和就绪摘要。普通文本宿主可能只显示摘要 |

## 第一次使用

1. 按下面的步骤安装所需入口。沿用已登录的 Codex 或 Antigravity CLI。无需向聊天或配置文件提供密码、Cookie 或 API 密钥。
2. 打开 **订阅**，面板会先显示能确认的档位。可点 **重新识别** 主动查询一次。云查询关闭时只看本机设置。
3. 想补上周期或调整名称，可以直接点 MCP 额度卡上的套餐名，或在 **订阅 → 填写 / 修改** 里选择常用套餐。也可以自定义 1 到 20 个字，选择 **月付、年付或不标注**，点击 **保存**。桌面小窗的套餐框支持直接输入。
4. 以后在 **修改 → 恢复自动** 删除这一项手填标签。另一家、原来的账单参考、登录和刷新设置保持原样。

例如，服务报告 Plus 但没返回周期时，面板显示 **Plus**。如果你确认是月付，就选择 Plus 和月付，保存后显示 **Plus（月）**。服务没报告套餐时会提示填写。面板只改变本机显示，不能购买、续费或取消订阅。

| 显示来源 | 采用条件 |
| --- | --- |
| 手动填写 | 本机 `plan_labels` 里该服务有值，自动刷新和重新识别都不会覆盖 |
| 自动识别 | 从当前额度响应或有效缓存中读取明确的套餐字段。不同客户端和账号的返回字段会不同 |
| 本机订阅参考 | 采用已配置的 `subscriptions` 或可选账单参考里的套餐。仅在同一档位时补充明确的周期 |
| 未识别 | 没有可核对的来源。不会根据剩余额度、价格或模型名称推断档位和付费周期 |

## 安装与升级

只安装需要的入口。系统需要 Python 3.10+。独立小窗还需要 Python 自带的 Tkinter。云额度分别依赖已登录的 `agy` 和 `codex`，本机检查默认连接 `http://127.0.0.1:11434`。

### Windows 独立小窗

在仓库根目录运行以下命令。

```powershell
python desktop-widget/meter_widget.pyw
```

需要开机启动时可单独运行 `scripts/install_windows_startup.ps1`。本机配置里的 `auto_start_desktop_widget` 默认关闭。打开后，支持同一安装目录的 MCP 服务启动时可唤起独立窗口。Windows 下有单实例保护。

### Antigravity 插件

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_antigravity_plugin.ps1
```

在 Antigravity 的插件或侧栏中打开 **模型额度**。脚本会复制插件文件并重建该插件的 `mcp_config.json`。如有手动修改，先备份该文件。更新仓库后需要再次复制插件并重载插件连接。

### Codex

Windows 用户可以用下面的注册脚本。它只添加缺失的条目，已经存在的同名配置会保留。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_codex_statusline.ps1
```

macOS 或 Linux 可用绝对路径注册。

```bash
codex mcp add ai_quota_meter -- python3 -X utf8 /absolute/path/to/ai-quota-meter/mcp_server/server.py
```

如需底部状态栏，在支持的 Codex CLI 中运行 `/statusline`，选择 **Choose a status line provider → AI Quota Meter**。

### 怎样确认已更新

- 先确认 `codex mcp get ai_quota_meter` 指向本次更新的 `mcp_server/server.py`。请勿把包含个人路径或环境变量的完整输出粘贴到聊天里。
- 如客户端提供 MCP 重连或重新加载，请重载该连接并重新打开面板。写入新版文件不能替换已驻留内存的旧进程。按钮 **刷新** 只刷新数据。
- 在目标聊天调用 `open_quota_meter`，本版应返回 `meter_version` 为 `1.1.0`。在支持 MCP Apps 的界面里打开 **订阅**，确认能看到 **重新识别**。若旧会话仍停在早期版本，使用新聊天实测或在空闲时正常重开客户端。无需退出账号。
- 开发宿主时，可使用官方 [Codex App Server](https://learn.chatgpt.com/docs/app-server) 的 `config/mcpServer/reload`。在独立测试进程重载只影响那一个进程。

## 数据和隐私

- Gemini 使用 [Antigravity 只读用量命令](https://antigravity.google/docs/cli/commands/usage/) `agy usage --json`。ChatGPT 使用 Codex 的 `account/rateLimits/read` 或已配置的新鲜本机缓存，重新识别可跳过该缓存。Ollama 使用 `GET /api/tags`。额度探针不发起模型推理。
- 模型可见的摘要和 CLI 状态栏都不返回订阅、价格、个人头像、任务内容或本机模型文件名。MCP Apps 自用工具 `app_refresh_meter` 和 `app_set_subscription` 标为 `visibility: ["app"]`。请使用可信且支持该隔离约定的宿主，直接运行 stdio 的本地程序仍能访问工具。
- 默认只读探测。明确点击保存或恢复自动时，程序只调整个人 JSON 中对应服务的 `plan_labels`，采用同目录临时文件替换。配置损坏、路径不合适或没有写权限时会报错并保留原文件。请使用仓库外的个人配置。
- 个人配置一般在 Windows 的 `%LOCALAPPDATA%\ai-quota-meter\config.json` 或 macOS / Linux 的 `~/.config/ai-quota-meter/config.json`。也支持 `XDG_CONFIG_HOME`、`AI_QUOTA_METER_CONFIG` 和 `--config`。指定配置文件时请使用绝对路径。无需预先复制配置即可保存标签。已有配置请按需合并 [示例](config.example.json)，不要覆盖现有文件。
- 可选开启 `show_codex_activity`。MCP App 会在本机读取 Codex 运行记录，汇总近期输出速度、工具耗时、缓存与上下文占用。缺少有效记录时不显示估算。此项默认关闭。统计读数无法判断模型能力是否改变。
- 个人订阅参考、头像和登录资料均无需提交。仓库提供内联 SVG 徽章。可在本机设置 `portraits_dir`。设置 `enable_cloud_probes` 为 `false` 或 `AI_QUOTA_METER_LOCAL_ONLY=1` 可停用云额度查询。刷新周期和调度模型的选择相互独立。

## 本地验证

```bash
python -B scripts/test_dashboard.py
python -B scripts/test_subscriptions.py
python -B scripts/verify_all.py
```

测试使用虚构数据与临时配置。自检覆盖 stdio 握手、面板资源、订阅保存与恢复、模型摘要隔离、插件清单及状态栏。真实账号是否返回套餐，仍需在该账号的客户端中核对。

详细协议见 [复刻与验收指南](BOT_REPLICATION_GUIDE.md)。本项目使用 [MIT 许可](LICENSE)。
