# 更新日志（Changelog）

本文件记录 `antigravity-codex-mcp` 的所有重要版本变更。
<!-- 请统一使用简体中文编写更新日志，GitHub Release 工作流会自动提取对应 `## [x.y.z]` 章节作为发布说明 -->

## [3.2.0] - 2026-12-05

### 新增
- **第三方/中转站本地 Tool-Calling Agent 完整读写编码闭环（`codex_mcp/agent_tools.py`、`codex_mcp/providers.py`、`codex_mcp/client.py`）**：
  - 正式放行 `codex_run_task` 与 `codex_start_task` 路由至 `<provider_id>/<model_id>`（如 DeepSeek、中转站 GLM/Claude/GPT）；`codex_ask` 显式传入 `cwd` 时同步自动开放只读工作区检索工具。
  - 零外部依赖实现 7 个本地工作区工具：只读集（`list_dir`、`read_file`、`search_files`）与读写集（`write_file`、`edit_file`、`delete_file`、`run_command`），直接复用工作区互斥锁（`_workspace_lock`）、Git 变更审计（`changed_files` / `diff_stat`）与 7 态粒子球里程碑动画。
- **第三方 Agent 安全护栏与可中断子进程执行（`codex_mcp/agent_tools.py`）**：
  - 新增 `.git/` 内部文件写保护（`write_file`/`edit_file`/`delete_file` 禁止触碰 `.git`）、二进制与路径逃逸拦截，以及高危终端命令（跨盘符删除、`mkfs`/`format`、强制 `git push --force`、管道执行远端脚本、`Invoke-Expression` 等）拦截。
  - `_run_command` 改用 `subprocess.Popen` 异步轮询 `cancel_check()` 与双线程读管道，侧边栏点击「中断」时立即终止整个子进程树并抛出 `InterruptedError`（`execute_workspace_tool` 显式放行透传）。
- **中转站网关兼容与长对话优化（`codex_mcp/providers.py`）**：
  - 新增非流式 `application/json` 响应兜底解析（兼容部分中转站在携带 `tools` 时返回完整 JSON），并在 DeepSeek 思考模型跨轮次调工具时完整保留 `reasoning_content`。
  - 新增 `_compact_tool_history()` 自动折叠较早轮次超过 800 字符的工具大输出，防止多轮读文件与命令输出撑爆上下文窗口。
  - 若模型返回不支持 `tools` 的 HTTP 400 错误，`read-only` 模式自动降级为纯文本问答，`workspace-write` 模式返回明确错误提示。
- **前端 UI 权限控制与调用次数展示（`codex_mcp/settings.py`、`codex_mcp/telemetry.py`、`ui/src/dashboard.ts`、`ui/src/sidebar.ts`）**：
  - 新增全局安全总开关：`allow_external_workspace_write`（允许第三方修改工作区代码）与 `allow_external_run_command`（允许第三方执行终端命令）。
  - 在「模型源 / Providers」编辑弹窗新增单模型源工具权限模式 `tool_mode`（`auto` 读写+命令 / `write_no_cmd` 仅读写 / `read_only` 仅只读 / `disabled` 纯文本）与最大轮次 `max_tool_rounds`（1–60），卡片同步展示权限徽标。
  - 在 `TelemetryStore`、右侧边栏及调用历史中记录并展示每次调用的 `tool_calls_count`（`N 次工具`）。

### 文档
- 更新 [README.md](./README.md)、[README.en.md](./README.en.md) 与内置编排 Rule/Skill，说明第三方模型源现已支持完整的只读检索与工作区读写编码任务及安全护栏机制。

## [3.1.1] - 2026-12-05

### 修复
- **概览页 Hero 卡片横向溢出问题（`ui/src/dashboard.ts`）**：为 `.dash`、`.dashboard-tab`、`.section`、`.orb-hero`、`.orb-head-info` 与 `.orb-step-list` 显式约束 `grid-template-columns: minmax(0, 1fr)`；将 `.orb-sub` 改为支持断词换行的最多 2 行截断（悬停 `title` 保留全文），`.orb-step-label` 改为最多 3 行自动换行截断，并固定 `.orb-step-ts`（`flex: none; white-space: nowrap`），避免超长提示词或步骤内容撑破卡片边界。

### 文档
- **补充实景使用效果图（`docs/images/real-usage-sidebar.jpg`、`docs/images/real-usage-monitor.jpg`）**：在 [README.md](./README.md) 与 [README.en.md](./README.en.md) 中加入 Google Antigravity Orchestrator 真实编排期间的分屏（`Codex Status`）与 `Codex Monitor` 实时监控效果图。

## [3.1.0] - 2026-12-05

### 新增
- **会话规范与分类管理（`codex_mcp/client.py`、`ui/src/dashboard.ts`）**：MCP `thread/start` 默认启用 `ephemeral: true`（可通过 `CODEX_PERSIST_THREADS=1` 或开关恢复持久化），避免频繁刷屏 Codex 桌面端侧边栏；新增工作区同任务 `session_key` 自动复用、`codex_manage_threads` 的 `close_project` 按项目清理能力、调用历史按项目筛选与按会话分组（`By Thread`）折叠视图，以及线程面板的项目分组管理。
- **自定义中转站远端 `/models` 拉取与勾选（`codex_mcp/providers.py`、`ui/src/dashboard.ts`）**：在 `codex_app_providers` 新增 `fetch_models` 动作，支持在编辑中转站弹窗内一键拉取 `/models` 接口列表并多选添加模型，报错信息自动执行密钥脱敏。
- **企业/内网中转站 SSL 兼容性修复（`codex_mcp/providers.py`）**：新增 `_build_ssl_context()`，默认清除 Python 3.13 严格校验证书扩展导致的 `VERIFY_X509_STRICT` 限制（仍完整保留 `CERT_REQUIRED`、CA 链、有效期与域名校验），并支持按模型源单独开启 `insecure_skip_verify` 适配内网自签名网关。
- **通用可扩展功能开关中心（`codex_mcp/settings.py`、`codex_app_settings`）**：新增声明式特性开关模块，配置持久化于 `~/.gemini/config/codex-mcp-settings.json`（支持 `CODEX_SETTINGS_FILE` 覆盖），首期内置 `show_codex_quota`、`show_deepseek_balance`、`fresh_quota_on_open` 与 `ephemeral_threads`。
- **首屏实时刷新额度与 DeepSeek 官方余额**：新增 `fresh_quota_on_open` 控制打开 Codex Monitor 时等待实时额度返回而不展示旧缓存；并在额度卡片内并排展示 DeepSeek 官方 `GET /user/balance` 账户余额、充值与赠送金额。
- **GitHub Release 自动化与 CI 测试稳定性修复（`.github/workflows/release.yml`、`codex_mcp/client.py`、`tests/test_task_safety.py`）**：新增基于 `v*` Tag 触发的自动化 Release 工作流（校验测试 + UI 构建 + 自动提取本文件对应版本中文说明并发布）；在 `shutdown()` 中等待后台工作线程退出后再清理临时目录，彻底消除 Windows `WinError 32` 文件占用与 Python 3.11 CI 偶发竞争失败。

### 优化
- **右侧边栏自动换行与上下文展示增强（`ui/src/sidebar.ts`）**：修复窄边栏下网格文本横向截断溢出的问题，改为整齐的多行自适应展示，补充模型源标签、模型/推理强度、项目名、`#session_key`、任务摘要及 Token 明细。

## [3.0.0] - 2026-12-05

### 新增
- **双引擎第三方 API / 自定义中转站与 DeepSeek 支持（`codex_mcp/providers.py`）**：在完全不修改 `~/.codex/config.toml`、不干扰官方 Codex 通道的前提下，新增零外部依赖标准库 OpenAI 兼容 HTTP/SSE 引擎，内置 **DeepSeek 官方**（`deepseek-reasoner`、`deepseek-chat`）、**OpenRouter** 与 **自定义中转站** 预设。
- **严格密钥隔离（`codex_app_providers`）**：第三方模型源配置独立保存在 `~/.gemini/config/codex-mcp-providers.json`（支持 `CODEX_PROVIDERS_FILE` 覆盖），兼容 `env:VAR_NAME` 环境变量引用与脱敏返回（`sk-****xxxx`），明文 API Key 永不暴露给主对话大模型。
- **命名空间自主路由与多轮上下文**：`codex_list_models` 自动合并已启用模型源并生成 `<provider_id>/<model_id>`（如 `deepseek/deepseek-reasoner`）；`codex_ask` 按前缀或 `ext-*` 会话 ID 自动分流执行，解析 DeepSeek `reasoning_content` 推理链与 `usage` Token，并接入 `codex_manage_threads`。
- **监控面板「模型源 / Providers」页签与来源标识（`ui/src/dashboard.ts`）**：新增模型源管理页签（含受保护的官方 Codex 卡片、DeepSeek/中转站卡片、启停开关、连通性测试、新增/编辑弹窗与标签编辑器），并在概览、调用历史与系统页签增加来源徽标与筛选器。

## [Unreleased] - 2026-12-05

### Added
- **Native Antigravity Background Mode (`CODEX_MCP_NATIVE_BACKGROUND=1`)**: Skips the 120s/150s soft-timeout handoff when `sync_wait_sec` is omitted so Antigravity can run `codex_run_task` natively via `background: "always"` + `timeoutSeconds: 3600` with zero-polling reactive wakeup, while remaining 100% backward-compatible with default soft-handoff hosts.
- **Cooperative MCP `notifications/cancelled`**: Added `CancellationToken` tracking in `run_server.py` and `codex_mcp/client.py` so cancelling an Antigravity background task (`manage_task(kill)`) immediately cancels the underlying Codex turn (`turn/interrupt`) and suppresses the cancelled reply per MCP spec.
- **Event-Driven UI Long-Polling (`since_seq` + `wait_ms`)**: Added monotonic `seq` + `threading.Condition` to `TelemetryStore`, a dedicated `mcp-telemetry` thread pool with graceful EOF shutdown, and upgraded Sidebar/Dashboard UIs from `setInterval(2500/3000)` to `since_seq + wait_ms=25000` long-polling (preserving upstream SWR quota cache & 3-stage refresh feedback).

### Fixed
- **Windows Subprocess Pipe Isolation**: Added `stdin=subprocess.DEVNULL` and `CREATE_NO_WINDOW` to `codex_mcp/discovery.py` and `CREATE_NO_WINDOW` + `GIT_TERMINAL_PROMPT=0` to `codex_mcp/git_audit.py`.

### Changed
- **Single-Source Orchestration Protocol**: Removed the redundant always-on `examples/rules/codex-orchestrator.md` rule and updated `examples/skills/codex-orchestration/SKILL.md`.

## [2.2.0] - 2026-12-02

### 新增
- **7 态阶段感知变形粒子球（36px 侧栏 / 40px 大盘）**：收紧球体尺寸并针对各执行阶段配置专属物理动效——`idle`（慢旋星轨呼吸环）、`connecting`（声呐脉冲波纹）、`thinking`（3D 神经星网与突触闪光）、`coding`（双轨螺旋粒子流）、`executing`（动能核心与琥珀火花）、`completed`（弹性收敛为虚线点环 + 动态描边 `✓`）与 `failed`（阻尼微震珊瑚红环 + `×`），页面不可见时通过 `visibilitychange` 自动休眠降耗。
- **统一线性图标体系与微交互（`ui/src/icons.ts`）**：为导航页签、KPI 卡片、操作按钮与按 `step.kind` 分类的步骤列表配备统一 `1.5px` 线性 SVG 图标，配合刷新 360° 旋动、复制成功弹性变绿 `✓`、玻璃流光进度条与卡片微浮反馈。
- **额度环形微仪表与 7 天趋势图升级**：为官方 5 小时/周额度卡片增加 28px SVG 环形微仪表；为近 7 天柱状图补充水平虚线网格、纵向微渐变及自定义毛玻璃悬浮 Tooltip。
- **基于活跃事件的空闲超时续期**：提升默认超时上限（`ask=600s`、`run=900s`、`start=1800s`，支持 `CODEX_DEFAULT_TIMEOUT_SEC` 覆盖），并在 Codex 持续输出事件时自动顺延空闲计时器，避免长思考任务被误中断。

### 优化
- **零闪烁 DOM 签名增量更新与骨架屏**：引入内容签名比对更新，防止 3 秒轮询打断鼠标悬停或动画状态；新增骨架屏加载态与深色模式零首帧白闪初始化。
- **入参校验加固**：在 `run_server.py` 中对字符串、`timeout_sec` 与 `limit` 参数补充严格合法性校验。

## [2.1.0] - 2026-11-30

### 新增
- **独立执行态右侧边栏（`codex_open_status` / `ui://codex/sidebar.html`）**：与全局监控大盘彻底解耦，仅专注展示当前/最近一次任务进度、4 态变形粒子球、步骤清单与改动文件标签。
- **Codex 官方 5 小时额度与周额度监控（`codex_app_quota`）**：通过 OpenAI 官方 `account/rateLimits/read` 本地 RPC 实时读取订阅配额（60 秒缓存，零逆向、零抓包），展示剩余百分比、重置倒计时及免费重置券数量。
- **4 态变形粒子球**：实现 `running`（3D 斐波那契星座旋转球）、`completed`（虚线点环 + 动态 `✓`）、`idle`（静息点环）与 `failed`（红环 + `×`）之间的平滑形态过渡，任务结束后自动暂停渲染循环。

## [2.0.0] - 2026-11-30

### 新增
- **Frosted Graphite UI v2.0**：极简磨砂质感重构，支持跟随宿主深浅色主题自动同步，并通过 CSS Container Query 自动适配窄边栏（`< 560px`）与宽屏 Bento 布局。
- **全界面中英文实时切换**：支持在调用卡与监控面板内一键切换简体中文 / English，偏好通过 `localStorage` 持久化并自动检测语言环境。
- **官方协议健康卡（`codex_app_health`）**：新增 `app`-only 工具，实时汇报 `codex app-server --stdio` 协议连通状态、官方认证模式（ChatGPT 官方会话 / 官方 API Key）、二进制路径、零外部代理声明与 UI 构建包状态。
- **模块化 `codex_mcp/` 包重构**：将原 `codex_client.py` 拆分为 `discovery.py`、`git_audit.py`、`telemetry.py`、`client.py` 与 `__version__.py`，同时保持向后兼容导入与零外部 Python 依赖。
- **卡片与时间线体验升级**：修复文件标签状态徽标（`M`/`A`/`D`）及目录/文件名分离展示，支持轻量 Markdown 摘要渲染、异步运行卡实时步骤条、`Calls / Tokens` 7 天趋势切换、“仅看有文件改动”筛选及 JSON 导出。
- **GitHub 工程化规范完善**：完善双语 README、GitHub Actions 多平台（Ubuntu / Windows / macOS × Python 3.11 / 3.13）CI 矩阵、`pyproject.toml` 与 Issue 模板。

### 优化
- **遥测缓存与容量扩展**：为 `TelemetryStore` 新增基于 `(mtime_ns, size)` 的内存缓存，并将历史保留上限提升至 2,000 条。
- **统一版本号管理**：`__version__` 作为单一版本来源，同时用于 MCP `serverInfo`、Codex `clientInfo` 与 `--doctor` 自检输出。
- **优雅退出清理**：退出时自动清理临时 `codex-mcp-ask-*` 工作目录。

## [1.2.0] - 2026-11-29
- 服务端架构加固（非阻塞 stdio 线程池、按线程互斥锁、60 行 stderr 环形缓冲区、脏工作区 Git 指纹审计）与 `--doctor` 命令行自检。
- 初版 MCP App 调用卡与全局监控面板发布。
