<div align="center">

# Antigravity Codex MCP (`antigravity-codex-mcp`)

**让 Google Antigravity（尤其是 Orchestrator 编排模式）无缝调度本机官方 OpenAI Codex，内置右侧 Frosted Graphite 监控面板、3D 旋转连线粒子球与中英文实时切换**

**简体中文** · [English](./README.en.md)

[![CI](https://github.com/poliucode/antigravity-codex-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/poliucode/antigravity-codex-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B%20(Zero%20Deps)-3776ab?style=flat-square)](https://www.python.org/)
[![Protocol](https://img.shields.io/badge/Protocol-Official%20codex%20app--server-10b981?style=flat-square)](https://openai.com/codex/)
[![MCP Apps](https://img.shields.io/badge/MCP-Tools%20%2B%20SEP--1865%20Apps-6366f1?style=flat-square)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-10b981?style=flat-square)](./LICENSE)

</div>

---

## 官方协议直连与使用边界

> [!IMPORTANT]
> **本项目 100% 基于 OpenAI 官方本地客户端与官方 `codex app-server --stdio` 协议运行，绝非逆向网页版、抓包 Cookie、劫持 OAuth 或第三方中转反代。**

本项目的接入方式如下；账号是否受到限制仍取决于官方政策、配额及实际使用行为。

1. **纯官方二进制与官方协议**：服务端直接拉起你本机安装的 OpenAI 官方 Codex 可执行文件执行 `codex app-server --stdio`——这是 OpenAI 官方 Codex 桌面端与官方 IDE 插件自身使用的标准本地 JSON-RPC 接口。
2. **零凭证接触**：代码**不会**读取、解析或上传 `~/.codex` 中的任何 Cookie、Session 或 Token；所有登录与鉴权完全交由 OpenAI 官方客户端自身维护。
3. **零外部网络请求、零第三方中转**：本 MCP 服务本身不发起任何对外 HTTP 请求，不伪造请求头，也不经过任何中转服务器；网络通信 100% 由官方 `codex` 进程直连 OpenAI 官方服务，**与你在终端中正常使用官方 `codex` 完全等价**。
4. **遥测数据仅存本机**：所有调用统计仅保存在本机 `~/.gemini/config/codex-mcp-telemetry.jsonl`，不上传任何第三方。

| 安全维度 | 本项目 (`antigravity-codex-mcp`) | 常见非官方反代 / Cookie 逆向工具 |
| :--- | :--- | :--- |
| **底层协议** | OpenAI 官方 `codex app-server --stdio` | 逆向网页接口 / 非公开私有 API |
| **凭证处理** | 不接触任何凭证，完全由官方 CLI 管理 | 提取并转发 ChatGPT Cookie / OAuth Token |
| **网络链路** | 本机官方 `codex` 进程直连 OpenAI | 经由第三方代理服务器 / 共享号池 |
| **遥测隐私** | 仅存本机 JSONL 文件，零外传 | 常在远程中转端留存请求日志 |
| **账号安全性** | 使用官方客户端；不保证账号不会受到限制 | 高风控，极易触发异常风控或封号 |

> 提示：使用时应遵循 OpenAI 官方条款与配额；本项目无法保证免受风控或账号限制；如果你有超高频自动化批处理需求，希望使用更高的按量配额上限，可设置环境变量 `CODEX_ALLOW_API_KEY=1` 切换为官方 API Key 计费模式。

---

## 本分支核心升级：全链路事件驱动改造 & 关键修复（基于上游 `v3.2.0`）

上游最新 `main`（v3.2.0）已支持双引擎第三方/中转模型路由与 Agent Loop、120s/150s 软超时交接、任务执行边界加固、设置中心、配额 SWR 缓存与三段式刷新动效。但若宿主每次仍受限于 180s MCP 超时，长任务在 120s 后依然会退回到 `codex_task_status` 循环轮询，且右侧面板/全局大盘每 2.5s–3s 都在空转刷新 `codex_get_telemetry`。本分支在完整保留上游 v3.2.0 全部新特性的前提下，从协议层、服务端、UI 与编排规范四层补齐**真正零轮询的事件驱动闭环**：

### 修了什么？

1. **AGY 原生后台事件唤醒（`CODEX_MCP_NATIVE_BACKGROUND=1`，零 Agent 轮询）**
   - 在 [examples/mcp_config.json](./examples/mcp_config.json) 中配置 `"timeoutSeconds": 3600`、`"env": {"CODEX_MCP_NATIVE_BACKGROUND": "1"}` 及 `"tools": {"codex_run_task": {"background": "always"}}`。
   - 开启后，`codex_run_task` 不再在 120s 强行软交接返回 `running`，而是直接由 AGY 接管为原生后台任务并流式输出 `notifications/progress` 到任务日志，任务完成瞬间由 AGY 自动事件唤醒——**零轮询、零额外 LLM Turn**（对官方 Codex 与第三方 Agent Loop 均适用）；同时未配置该环境变量的老宿主仍 100% 兼容上游默认的 120s 软交接机制。
2. **标准 MCP 协作式取消联动（`notifications/cancelled`）**
   - `run_server.py` 与 `codex_mcp/client.py` 新增协作式 `CancellationToken` 并监听 MCP `notifications/cancelled`。
   - 当用户在 AGY 中止后台任务（`manage_task(kill)`）或关闭面板时，服务端毫秒级唤醒阻塞等待、自动向 `codex app-server` 发 `turn/interrupt`（或中断第三方 SSE / 子进程树），并按 MCP 规范静默结束不回脏包。
3. **Sidebar / Dashboard UI 事件长轮询（取代 2.5s / 3s 定时空转）**
   - `TelemetryStore` 新增单调序列号 `seq` 与 `threading.Condition`；`codex_get_telemetry` 新增 `since_seq` / `wait_ms` 长轮询，EOF 时立即优雅唤醒退出。
   - `ui/src/sidebar.ts` 与 `ui/src/dashboard.ts` 在完整保留上游 v3.2.0 双引擎/设置中心/SWR 配额缓存与三段式刷新动效的基础上，移除 `setInterval(2500/3000)`，改为 `since_seq + wait_ms=25000` 事件长轮询：状态变动毫秒级直达，空闲请求量压降约 **10 倍**。
4. **Windows 子进程管道全面隔离（`discovery.py` + `git_audit.py` + `agent_tools.py`）**
   - 在 `git_audit.py`、`discovery.py` 与 `agent_tools.py` 统一补齐 `stdin=subprocess.DEVNULL`、Windows `CREATE_NO_WINDOW` 与 `GIT_TERMINAL_PROMPT=0`，彻底杜绝静默 `stdin` 下的命名管道内核死锁与弹窗闪烁。
5. **收敛单源编排协议（移除冗余 `examples/rules/codex-orchestrator.md`）**
   - 删除原 `examples/rules/codex-orchestrator.md`（避免常驻 `always_on` 规则与全局 `GEMINI.md` / `SKILL.md` 多头冲突并消耗每轮固定 Token），统一以更新后的 [examples/skills/codex-orchestration/SKILL.md](./examples/skills/codex-orchestration/SKILL.md) 作为唯一 Codex 执行协议。

### 对比上游的核心优势

| 维度 | 上游默认（120s 软交接 + 轮询） | 本分支（原生事件驱动 + 兼容降级） |
| :--- | :--- | :--- |
| **Agent 等待长任务** | 超过 120s 软交接返回 `job_id`，需反复调 `codex_task_status`（烧上下文与安全审查） | `CODEX_MCP_NATIVE_BACKGROUND=1` + `background: "always"`：**0 轮询、0 中间 Turn、完成即唤醒** |
| **任务中断响应** | 未处理 `notifications/cancelled`，需额外调 `codex_cancel_task` | AGY `manage_task(kill)` → `notifications/cancelled` → **毫秒级 `turn/interrupt` / 进程树中止** |
| **UI 面板刷新** | 每 2.5s / 3s 定时空转，平均延迟 ~1.5s | `since_seq + wait_ms` 事件长轮询：**变化毫秒级直达，空闲请求量降 ~10 倍** |
| **Windows 静默管道安全** | 仅 `git_audit.py` 传 `stdin=DEVNULL`，其余子进程可能继承管道或闪窗 | `git_audit.py` + `discovery.py` + `agent_tools.py` 全面 `stdin=DEVNULL` + `CREATE_NO_WINDOW` |
| **规则与 Token 开销** | 额外常驻 `codex-orchestrator.md` 易与全局规则打架 | 移除冗余 Rule，按需加载单源 `codex-orchestration/SKILL.md` |

---

## 界面预览（v3.2 双引擎架构 · 模型源路由 + DeepSeek 支持 + 7 态物理变形粒子球）

右侧辅助面板与左侧全局视图**职责彻底分离**，聊天对话内零卡片干扰、同时精简模型返回载荷节省 Token；两套视图均自动跟随宿主深/浅主题（零首帧白闪），支持一键 **`EN / 中文`** 切换。

### 1. 右侧辅助面板（极简任务执行视图 · 36px 7 态变形粒子球）

只保留当前 / 最近一次任务执行信息（零冗余）：根据 Codex 实时阶段自动切换 **7 种专属粒子物理动效**（等待响应声呐脉冲 / 深度思考 3D 星网 / 修改代码双轨流 / 执行测试动能核心 / 已完成弹性收敛为虚线点环+对勾 `✓` / 失败阻尼微震红环+`×`），配合按动作类型分色的线性步骤图标与一键复制回弹反馈。

![Codex Monitor Right Sidebar](./docs/images/dashboard-sidebar.png)

### 2. Codex 官方 5 小时额度 & 周额度实时监控（28px 环形微仪表 · 中英切换）

直接通过 OpenAI 官方本地 `codex app-server --stdio` 的原生 **`account/rateLimits/read`** RPC 读取订阅配额（**零逆向、零抓包、不接触凭证**），内置 60 秒本地内存缓存，全程经由 `app`-only 工具 `codex_app_quota` 拉取，**不消耗主模型 Token**：

- **5 小时滑动窗口额度**：实时展示剩余百分比、已用占比、语义水位条（正常蓝 / `>=70%` 暖琥珀 / `>=90%` 珊瑚红）及精确重置倒计时（如 `2h 18m 后重置`）。
- **周额度（7 天窗口）**：实时展示剩余与已用占比，以及精确重置日期时间（如 `12-03 20:27 重置`）。
- **订阅与免费重置券**：自动识别当前官方订阅类型（如 `PLUS` / `PRO` / `TEAM`）与官方赠送的免费重置券次数；若开启 `CODEX_ALLOW_API_KEY=1` 走官方 API Key 按量计费，则自动友好提示无窗口限制。

![Official Codex Quota](./docs/images/quota-overview.png)

### 3. 左侧全局大盘 — 浅色主题（Light）

![Codex Monitor Light](./docs/images/dashboard-light.png)

### 4. 左侧全局大盘 — 深色主题（Dark）

![Codex Monitor Dark](./docs/images/dashboard-dark.png)

### 5. 模型源（Providers）与 DeepSeek / 第三方中转支持（v3.0–v3.2）

支持在不改写 `~/.codex/config.toml`、完全不干扰官方 Codex 通道的前提下，通过独立双引擎扩展**第三方 OpenAI 兼容 API（内置 DeepSeek 官方预设 + 任意中转站）**，现已支持**只读代码分析（`codex_ask` + `cwd`）与工作区读写编码（`codex_run_task` / `codex_start_task`）**：

- **零外部依赖标准库客户端 + 本地 Tool-Calling Agent 循环（`codex_mcp/providers.py`、`codex_mcp/agent_tools.py`）**：原生支持 `/v1/chat/completions` SSE 流式与非流式 JSON 兼容响应、DeepSeek `reasoning_content` 跨轮思考链保留、历史工具输出自动折叠，以及工作区隔离工具集（只读 `list_dir` / `read_file` / `search_files` 与读写 `write_file` / `edit_file` / `delete_file` / 可中断 `run_command`），并严格保护 `.git/` 目录、拦截高危命令与接入 Git 变更审计。
- **密钥隔离与细粒度权限控制**：配置独立保存于本机 `~/.gemini/config/codex-mcp-providers.json`（支持 `env:VAR_NAME` 环境变量引用与脱敏返回，**主大模型永不接触明文 Key**）；可在前端弹窗单独配置每个模型源的工具权限 `tool_mode`（`读写+命令` / `仅读写` / `仅只读` / `纯文本`）与最大轮次 `max_tool_rounds`，并在「系统与线程」开关中心提供全局工作区写入与命令执行总开关。
- **全链路统一监控与会话分类管理**：所有第三方/中转调用与官方 Codex 一样进入 `TelemetryStore`，记录工具调用次数并联动 7 态粒子球；「调用历史」支持**按项目筛选**与**按会话（`thread_id`）分组折叠**；MCP 默认以临时会话（`ephemeral: true`）运行并支持 `session_key` 自动复用线程，不再向 Codex 客户端「最近」列表刷屏。

![Codex Monitor Providers](./docs/images/dashboard-providers.png)

### 6. Antigravity 实景使用效果（Real-World Usage）

在 Google Antigravity Orchestrator 真实编排多阶段开发任务时，右侧 `Codex Status` 边栏与主监控视图 `Codex Monitor` 的联动实拍：

- **Antigravity + 右侧 `Codex Status` 实时编排分屏**：主对话保持干净进度编排，右侧边栏紧凑展示 7 态粒子球、引擎/模型标签、会话标签（`#session_key`）与步骤时间线：

![Real Usage Sidebar](./docs/images/real-usage-sidebar.jpg)

- **`Codex Monitor` 全局监控实时运行态**：实时刷新任务进度、步骤明细、OpenAI 官方 5 小时/周额度与 7 天消耗趋势：

![Real Usage Monitor](./docs/images/real-usage-monitor.jpg)

**核心功能说明**：
- **7 态形态变换粒子球（36px 侧栏 / 40px 大盘）**：联动 Codex 事件流自动平滑变形——`idle`（慢旋星轨呼吸环）⇄ `connecting`（声呐脉冲）⇄ `thinking`（3D 神经星网+突触闪光）⇄ `coding`（双轨粒子流）⇄ `executing`（高频动能核心）⇄ `completed`（弹性舒张收敛为虚线点环+描边 `✓`）⇄ `failed`（阻尼微震红环+`×`），后台不可见时自动休眠 0% CPU。
- **线性图标体系与克制微动效**：统一 `1.5px` 线性 SVG 图标、刷新 360° 旋动、复制弹性变绿 `✓`、玻璃流光进度条、卡片微浮与 DOM 签名脏检查（零闪烁）。
- **Codex 官方 5 小时额度 & 周额度**：通过 OpenAI 官方原生 `account/rateLimits/read` RPC 直接读取（60 秒缓存，零逆向），配 28px SVG 环形微仪表、重置倒计时与免费重置券统计。
- **KPI 指标与近 7 天趋势**：近 7 天柱状图配 3 条参考虚线、纵向微渐变、自定义毛玻璃悬浮 Tooltip 与 **`调用数 / Token 量`** 切换，并与右侧卡片等高对齐。
- **官方协议与环境健康卡**：实时展示 `codex app-server --stdio` 协议状态、官方认证模式、无外部代理状态与本机 JSONL 存储说明；在「系统与线程」中可管理本机模型矩阵与活跃线程（全通过 `app`-only 工具事件长轮询拉取，**不消耗主模型 Token**）。

---

## 架构与 Orchestrator 工作流

```mermaid
flowchart LR
    subgraph AGY["Google Antigravity (Orchestrator)"]
        P["主控 Agent (规划 / 验收)<br/>遵循 GEMINI.md + codex-orchestration Skill"]
        BG["原生后台任务调度<br/>background: always · Reactive Wakeup"]
        UI["右侧辅助面板<br/>Codex Monitor (事件长轮询 · 7 态粒子球)"]
    end

    subgraph MCP["antigravity-codex-mcp (零依赖 Python)"]
        SRV["run_server.py<br/>notifications/progress · notifications/cancelled"]
        PKG["codex_mcp/ 模块包<br/>client · discovery · git_audit · telemetry(seq)"]
    end

    CODEX["本机 OpenAI 官方 Codex<br/>codex app-server --stdio<br/>(官方进程直连，零代理)"]

    P -->|"委派 codex_run_task (零轮询)"| BG
    BG <-->|"MCP stdio (进度流 + 完成唤醒 + 取消联动)"| SRV
    SRV <-->|"since_seq + wait_ms 长轮询"| UI
    SRV <--> PKG
    PKG <-->|"官方本地 JSON-RPC"| CODEX
```

---

## 快速开始

### 1. 前置条件
- Python **3.11+**（推荐 Python 3.13，**零外部依赖**，无需 `pip install`）
- 本机已安装并登录 **OpenAI 官方 Codex**（桌面版或 CLI 均可，确认 `codex login` 状态正常）

### 2. 克隆仓库并注册 MCP

```powershell
git clone https://github.com/poliucode/antigravity-codex-mcp.git
```

打开 Antigravity 全局 MCP 配置文件 `~/.gemini/config/mcp_config.json`，参考 [examples/mcp_config.json](./examples/mcp_config.json) 添加 `"codex"` 服务（将路径替换为实际克隆路径）：

```json
{
  "mcpServers": {
    "codex": {
      "command": "python",
      "args": [
        "C:/path/to/antigravity-codex-mcp/run_server.py"
      ],
      "enabled": true,
      "timeoutSeconds": 3600,
      "env": {
        "CODEX_MCP_NATIVE_BACKGROUND": "1"
      },
      "tools": {
        "codex_list_models": { "approval_mode": "approve" },
        "codex_ask": { "approval_mode": "approve" },
        "codex_run_task": { "approval_mode": "approve", "background": "always" },
        "codex_start_task": { "approval_mode": "approve" },
        "codex_task_status": { "approval_mode": "approve" },
        "codex_cancel_task": { "approval_mode": "approve" },
        "codex_manage_threads": { "approval_mode": "approve" },
        "codex_open_monitor": { "approval_mode": "approve" },
        "codex_open_status": { "approval_mode": "approve" },
        "codex_get_telemetry": { "approval_mode": "approve" },
        "codex_clear_telemetry": { "approval_mode": "approve" },
        "codex_app_health": { "approval_mode": "approve" },
        "codex_app_quota": { "approval_mode": "approve" },
        "codex_app_providers": { "approval_mode": "approve" },
        "codex_app_settings": { "approval_mode": "approve" },
        "codex_app_models": { "approval_mode": "approve" },
        "codex_app_threads": { "approval_mode": "approve" }
      }
    }
  }
}
```

运行一键环境自检：

```powershell
python run_server.py --doctor
```

### 3. 开启事件驱动编排协议（推荐）
将仓库自带的单源 Skill 模板复制到你的 Antigravity 全局配置目录：
- Skill：[examples/skills/codex-orchestration/SKILL.md](./examples/skills/codex-orchestration/SKILL.md) → `~/.gemini/config/skills/codex-orchestration/SKILL.md`

> 注：本分支已移除原先多余的 `examples/rules/codex-orchestrator.md`（若你本机 `~/.gemini/config/rules/codex-orchestrator.md` 仍存在旧文件，建议一并删除），避免常驻 `always_on` 规则与全局 `GEMINI.md` 及 `codex-orchestration/SKILL.md` 冲突并浪费每轮 Token。

刷新或重启 Antigravity MCP Servers 后即可生效。

---

## MCP 工具与资源一览

| 名称 | 类型 | 可见性 | 说明 |
| :--- | :--- | :--- | :--- |
| `codex_list_models` | 只读查询 | Model | 列出本机官方 Codex 可用模型及已启用的第三方/中转模型（`<provider_id>/<model_id>`） |
| `codex_ask` | 只读问答 | Model | 只读技术咨询、架构二审、根因分析与代码评审（聊天内零卡片干扰），支持自动路由至 DeepSeek 等已启用模型源 |
| `codex_run_task` | 原生后台任务 | Model | **主力委派入口**：配合 `background: "always"` + `CODEX_MCP_NATIVE_BACKGROUND=1` 走 AGY 事件驱动唤醒，支持官方 Codex 及第三方 Agent Loop，实时推送 `notifications/progress` 与 `manage_task(kill)` 联动中断，返回 `changed_files` 与 `diff_stat` |
| `codex_start_task` | 兼容异步任务 | Model | 传统 `job_id` 异步启动入口（仅在不支持原生 MCP 后台任务的旧宿主中降级使用） |
| `codex_task_status` | 兼容状态查询 | Model | 仅配合 `codex_start_task` 或软超时交接使用的降级状态查询（支持 `wait_sec`） |
| `codex_cancel_task` | 任务控制 | Model + App | 中断运行中的异步任务 |
| `codex_manage_threads` | 会话管理 | Model | 查看活跃 `thread_id`（按项目分组）、关闭单个线程或整项目线程（`close_project`），或重置 `app-server` |
| `codex_open_monitor` | Dashboard | Model + 左侧全局 | 打开完整全局 **Codex Monitor**（5h/周官方额度、KPI、7 天趋势、历史、线程管控） |
| `codex_open_status` | Sidebar | Model + 右侧面板 | 在右侧辅助面板打开极简 **Codex Status**（仅展示当前任务执行进度与 7 态变形粒子球） |
| `codex_get_telemetry` | 事件长轮询 | App-only | 供面板通过 `since_seq` + `wait_ms` 事件驱动拉取实时调用、趋势、统计与历史（零主模型 Token） |
| `codex_clear_telemetry` | 数据清理 | App-only | 清空本地持久化遥测记录 |
| `codex_app_health` | 健康诊断 | App-only | 供面板展示官方协议直连状态、认证模式、二进制路径与 UI 产物健康度 |
| `codex_app_quota` | 官方额度 | App-only | 通过官方 `account/rateLimits/read` 读取 5 小时额度与周额度（60s 缓存，零主模型 Token） |
| `codex_app_providers` | 模型源管控 | App-only | 供「模型源」面板增删改查、启用开关、连通性测试及拉取中转可用模型列表（API Key 自动脱敏且对主模型不可见） |
| `codex_app_settings` | 功能开关 | App-only | 供「系统与线程」面板读写通用可扩展开关配置（如额度显示开关、DeepSeek 余额显示、首屏实时刷新、默认临时会话等） |
| `codex_app_models` | 模型列表 | App-only | 供「系统与线程」面板读取本机 Codex 模型矩阵 |
| `codex_app_threads` | 线程管控 | App-only | 供「系统与线程」面板列出、关闭或重置 `app-server` 线程 |

`codex_ask` 和 `codex_run_task` 的 `sync_wait_sec` 默认是 120 秒，上限 150 秒。设为 `0` 可立即获取结果或后台交接。达到同步等待期限时，服务会在 180 秒 MCP 超时前返回 `status="running"` 和 `job_id`，Codex 继续在后台运行。使用 `codex_task_status(job_id=..., wait_sec=120)` 长轮询直到任务进入终态。省略 `wait_sec` 或设为 `0` 时立即返回当前状态。

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `CODEX_BIN` | 自动探测 | 显式指定官方 `codex.exe`（或 `codex`）可执行文件路径 |
| `CODEX_ALLOW_API_KEY` | 未开启 | 设为 `1` / `true` 时使用官方 `OPENAI_API_KEY` / `CODEX_API_KEY` 按量计费 |
| `CODEX_PERSIST_THREADS` | 未开启 | 默认采用 `ephemeral: true` 临时会话避免污染 Codex 客户端历史；设为 `1` 可切回持久化线程 |
| `CODEX_TELEMETRY_FILE` | `~/.gemini/config/codex-mcp-telemetry.jsonl` | 自定义本机遥测历史文件路径 |
| `CODEX_MCP_LOCK_DIR` | `~/.gemini/config/locks`（自定义状态文件的锁默认在同目录的 `locks`） | 覆盖跨进程锁目录。协作服务须使用同一个有效锁目录，运行期间保留其中的 `.lock` 文件 |
| `CODEX_PROVIDERS_FILE` | `~/.gemini/config/codex-mcp-providers.json` | 自定义第三方模型源配置文件路径 |
| `CODEX_SETTINGS_FILE` | `~/.gemini/config/codex-mcp-settings.json` | 自定义通用功能开关配置文件路径 |
| `CODEX_DEFAULT_TIMEOUT_SEC` | `ask=600` / `run=900` / `start=1800` | 全局覆盖默认空闲无响应超时（秒）；Codex 持续输出推理或工具事件时会自动续期，不误杀长思考任务 |
| `CODEX_MCP_SYNC_WAIT_SEC` | `120` | 未开启原生后台且未传 `sync_wait_sec` 时的软交接等待秒数，范围 0–150 |
| `CODEX_MCP_NATIVE_BACKGROUND` | 未开启 | 设为 `1` / `true` 时关闭 120s/150s 软超时交接，配合 AGY `timeoutSeconds: 3600` 与 `background: "always"` 实现真正零轮询事件唤醒 |

---

## 二次开发与测试

```powershell
# 运行 Python 单元测试（零依赖）
python -m unittest discover -s tests -v

# 修改 ui/src/ 后重新打包单文件 UI
cd ui && npm install && npm run build
```

版本变更记录请参见 [CHANGELOG.md](./CHANGELOG.md)。

## 任务与数据边界

写任务按规范化后的 Git 根目录在当前 MCP 服务进程内串行；其他进程或编辑器的写入仍需自行协调。复用线程时会在 turn/start 中显式应用本次请求的 cwd、sandboxPolicy 和禁止审批策略，防止继承旧线程的权限与目录。

每个服务最多接收 16 个未完成任务，共享的 `codex-mcp-jobs.json` 保留最近 200 条终态记录和仍活跃的记录。可从另一个使用同一状态文件的服务查询任务。取消活跃任务需发给启动它的服务。Windows 使用 PID 和进程创建时间识别任务归属。只有确认原进程退出或 PID 已复用，未完成任务才会显示 `interrupted`。旧格式缺少归属信息、查询权限不足或身份无法确认时，记录保持原状态。升级前请先退出仍在使用旧格式写入的 MCP 服务。恢复不会重跑任务，重试前先检查工作区。

`workspace-write` 会锁定实际 Git 工作树。同一工作树的子目录、Windows 大小写变体和目录联接共享写锁。等待写锁的任务可以取消，最长等待取任务超时和 30 分钟中的较小值。Windows 上每个 MCP 实例的 `codex app-server` 在挂起启动时即纳管到独占且不可继承的 Job Object（`KILL_ON_JOB_CLOSE`）；若纳管失败则显式拒绝 `workspace-write`。已发出的 Windows 可写 turn 一旦被取消或超时（含已收到 `interrupted`、取消后竟态 `completed` 或终态待确认路径），服务会保持工作树写锁直到主动终止对应代际的 Job 并确认 `ActiveProcesses == 0` 且已跟踪后代进程句柄退出后再释放锁；若进程树退出无法确认，会在释放写锁前向锁目录写入共享 `.taint.json` 阻断标记，拦截同实例已排队任务与其他 MCP 实例对该工作树的后续写入，直至人工核实无残留进程并移除该标记。同实例其他并发 turn 会收到明确断开/中断结果，下一单自动拉起新的 app-server。宿主若被强制终止，OS 会在关闭句柄时触发锁释放与 `KILL_ON_JOB_CLOSE` 清理，仍建议先确认工作树无残留写入后再继续。

遥测追加、读取、裁剪和清空共用一个跨进程锁。超过 2200 条时裁剪到最新 2000 条。实时调用和长轮询序号由各服务独立维护。

遥测默认保存提示词与回答片段、步骤、文件路径。`CODEX_TELEMETRY=0` 禁止写入遥测历史，`CODEX_TELEMETRY_CONTENT=0` 隐藏遥测中的提示词、回答与步骤内容；不会删除既有记录。异步任务记录独立保存任务结果，以上开关不清除它们。

Git 审计比较执行前后状态及 HEAD，覆盖任务期间提交的文件。它不是完整操作日志；未跟踪文件内容不计入 diff_stat，统计可能含同一路径原有改动。
