---
name: codex-orchestration
description: Delegate coding, read-only independent analysis and review to local GPT-6.2 Sol via Codex MCP; select effort, define scoped tasks, coordinate sequential workspace writes, manage event-driven background tasks and verify results.
---

# Codex MCP 执行协议（Windows / Antigravity）

本 Skill 负责「怎么委派」。是否委派、质量门槛、用户授权和最终责任以 GEMINI.md 为准。本 Skill 不扩大权限；如无法确认工具参数或执行状态，先核实，不猜测。

## 1. 模型、档位与调用
- 首次委派或配置不确定时调用 `codex_list_models`，读取实际 ID、支持的 reasoning_effort；只选择 GPT-6.2 Sol 的实际 ID，显式指定模型，避免默认配置漂移。不擅自改用 Astra/其他模型或切换 API Key 计费。若 Sol 不可用，Neon 接管或说明阻塞，不悄悄替换。
- `medium`：边界明确的常规实现、单测、中小重构；`high`：默认成块工程实现、独立方案、一般代码审查；`xhigh`：复杂算法、疑难根因、高风险审查（资金/鉴权/数据迁移/不可逆写入/并发一致性/外部动作/发布）或 High 有证据地无法收敛；`max`：仅实际支持且有明确收益理由时使用。`low` 仅机械工作，通常 Neon 自做更省。档位不可用时不猜，选合适的可用档位并说明。
- 短只读（预计 1 分钟内）用 `codex_ask`（同步直返）；所有编码写入，以及 High 及以上或长耗时的深度分析与独立审查，统一优先用 `codex_run_task`（编码显式 `sandbox="workspace-write"`，只读分析与审查显式 `sandbox="read-only"`），走 AGY 原生后台任务与事件驱动唤醒（配合 `mcp_config.json` 的 `timeoutSeconds: 3600`、`background: "always"` 与 `CODEX_MCP_NATIVE_BACKGROUND=auto` 或 `1`；其中 `auto` 仅在已验证支持原生后台的宿主且请求带有合法 `progressToken` 含整数 `0` 时启用原生后台，否则自动回退 120s 软交接）。仅在不支持原生 MCP 后台任务的宿主或降级场景，才回退使用 `codex_start_task` + `codex_task_status`。所有参数以当前工具 schema 为准，不传未经核实的字段。禁止完全访问、绕过审批、越权或秘密外传。
- 记录实际返回的 model、reasoning_effort、sandbox、thread_id，以及原生后台 `taskId`（或降级模式 `job_id`）；计划档位不是实际档位。若返回模型或权限不符合约束，停止继续派单、核实任务；运行中的越权任务按取消流程处理。汇报注明实际模型和档位，线程/任务 ID 在 Handoff 或排错中保留，不必每句面向用户的进度都重复。

## 2. 派单前：基线与互斥
- 核对 cwd、Git 根、HEAD、暂存/未暂存差异、未跟踪文件及用户原有改动。记录足以区分本次新增差异的基线（已有脏改动不能只记 HEAD）；无 Git 用实际文件清单/必要快照。不得 stash/reset/clean/提交来制造干净工作区。
- 在 Codex 写任务启动前至确认停止期间，同一工作树（Git worktree）只允许唯一一个写入方。Neon 可做不写入的独立调查，不得编辑任何工作区文件、格式化、装依赖、执行写缓存/生成物的命令或启动会写入的服务。不并行派同一工作区的写任务。白名单是任务约束，不是逐文件权限隔离；MCP 跨进程工作区锁仅覆盖获取同一把 Codex MCP 锁的调用方，**不**约束绕过 Codex MCP 直接写盘的外部编辑器、终端或 Orca worker。独立 worktree 并行须获授权且实际隔离共享资源及生成物。
- 只读任务允许并行，但需要独立审查或比较方案时保持目标基线稳定；如果基线变化，标明审查范围失效并重新核实。不得用旧快照审新代码。

## 3. 工单模板（短任务可压缩，关键项不省略）

```text
目标/非目标：唯一可验收行为，不扩范围。
环境：真实 cwd、基线、有效项目规则、sandbox。
范围：可读范围、允许改动/新增路径、禁止路径、保留用户已有改动。
契约：Neon 已核实的关键依赖版本、公共接口/类型、架构红线、真实选择器及证据位置；局部符号由 Sol 自行读取验证。
实现约束：输入输出、边界/失败、安全、兼容、同类入口；契约内自主实现，有更优办法可提，冲突先报告，不编造接口或擅改公共契约。
验收：具体目标命令、预期行为及边界测试；不修改验收标准掩盖失败。
限制：仅允许轻量 CLI；不启动浏览器、不全量构建、不安装依赖、不联网、不提交/推送、不越界写入。
回执：实际改动路径和目的、关键证据、已运行命令及退出码/结果、未验证项、冲突和风险。简洁、可定位；允许承认未知。
```

- 已定稿 UI 附现有 token/组件、色值、字体、间距、断点、交互态、动效与逐字文案；仅涉及的项必填，不强行定义无关尺寸。探索性任务可以要求备选方案，不把模糊审美词当验收标准。
- 独立方案工单改用只读目标、用户原话、必要背景、实际代码/日志位置、约束和问题；不附 Neon 草案或倾向。审查使用新只读线程，给实际 diff/基线、需求和相关范围。Sol 不直接执行审查建议。
- Windows MCP 沙箱仅允许运行范围内、确实存在的轻量 CLI（目标单测、类型/架构检查等）；确认写入不越界。不启动浏览器、全量 `dist/` 构建、装依赖或需要宿主权限的操作。相关工作由 Neon 在写任务确认停止后按授权处理。ACL/EPERM 等失败保留真实错误，不反复盲重试、不升级权限。

## 4. 异步生命周期与恢复
- `codex_run_task` 调用后由 AGY 直接返回原生后台 `taskId` 与 `logUri`（服务端通过 MCP `notifications/progress` 实时写入步骤日志）；禁止使用 `schedule` 或循环调用 `manage_task(status)` / `codex_task_status` 轮询，也禁止把后台交接当成失败重新派发。期间可做独立只读工作，完成后直接结束本轮，等待 AGY 原生完成通知自动唤醒；如需抽查进展可读 `logUri` 或单次查 `manage_task(status)`，如需中止调用 `manage_task(kill)` 触发 MCP `notifications/cancelled` 自动中断 Codex turn。仅在回退使用 `codex_start_task`（或未开启 `CODEX_MCP_NATIVE_BACKGROUND=1` 触发软超时交接）时，按实际 schema 通过 `codex_task_status(job_id=..., wait_sec=120)` / `codex_cancel_task(job_id=...)` 管理。
- `completed` 表示执行完成而非验收通过；`failed`、`cancelled` 或 `manage_task(kill)` 中止后可能已有部分写入，须检查差异。`cancelling` 不是终态，取消请求后等待实际停止，不能假设已回滚。`interrupted`、连接中断、超时或服务重启后先核实后台任务/进程与工作区状态；无法确认旧任务停止则禁止新写任务或 Neon 接管。状态枚举以实际工具为准，不无限轮询未知状态，明确报告阻塞。
- 同一工单的定向返工或连续分段分析，优先复用实际 `thread_id` 或传入一致的 `session_key`（默认 `ephemeral` 临时会话自动按模块复用，不污染客户端历史；完成后可按需调用 `codex_manage_threads(action="close_project", project=...)` 清理），直接继续用 `codex_run_task` 走原生后台事件唤醒，保留原限制与本次 cwd，附真实失败输出、核实后的根因、具体修复及验收。不假定旧线程权限安全；新问题和独立审查使用新线程。
- 阶段切换/上下文压缩前记录：批准边界、cwd/基线、`taskId`/`job_id`/`thread_id`、实际模型/档位/sandbox、状态、已验证与未验证项、下一步。恢复后核实真实任务和 Git 状态才继续，禁止凭记忆重新派发。

## 5. 结果审计、审查与返工
- Neon 每单实际对照基线检查完整差异（含暂存、未跟踪文件和 HEAD 变化），并对比工具 changed_files/diff_stat。统计不是完整操作日志；不得把原有脏改动当作本次修改。发现越界、异常删除或用户同期编辑，停止推进，说明冲突，不擅自回滚用户改动。
- 独立运行本单目标检查及相关回归，读取真实退出码和结果。全量构建、浏览器及最终回归由 Neon 按 GEMINI.md 分级完成。失败先区分实现缺陷、环境问题和契约错误，不能以禁用测试、修改验收标准或扩大权限消除报错。
- 只读审查回执按「阻塞/建议/待核实」分类。每项阻塞附真实路径和符号/行号、触发条件、可达调用链、预期/实际差异、影响及复现或充分静态证据。无证据或低影响不阻塞，允许无发现。Neon 独立验证，不机械采纳。
- 同一实现工单最多两轮定向返工；小且确定的缺陷可由 Neon 在确认任务停止后接管。两轮未收敛则 Planner 重查前提/拆分/重新规划或报告阻塞。审查轮次遵循 GEMINI.md，真实阻塞未解除不放行。每单验收后在批准总览范围内自动推进，无需逐单再请示。
- 用户回执只报告实际档位、任务结果、关键检查、未验证事项与风险；多个档位按阶段简明区分。遥测与监控仅用于调度和诊断，不复制敏感内容；改变遥测或权限设置需授权。

## 6. Orca / CLI 无头宿主与双通道边界
- **路由分工**：短只读第二意见（`codex_ask`）或已隔离 worktree 内的短任务走 Codex MCP（已实测 Orca 下经 `call_mcp_tool` 调用 `codex_run_task` 支持原生后台、`notifications/progress` 实时日志与 `manage_task(kill)` -> `notifications/cancelled` 中断联动）；需要新建独立 worktree、长耗时多步开发、PR/Item 跨会话追踪或 Bot 协作的任务，走 Orca 原生 worker / Bot 编排通道。
- **严禁同仓双通道混写**：同一 Git worktree 严禁同时混用 Codex MCP `workspace-write` 与 Orca worker / Bot 写入；交接同一工作树写入权前须确认前序任务已实际停工、给出 HEAD 与测试基线。
- **无头模式与诊断**：`CODEX_MCP_HEADLESS=auto|1|0` 在已验证 CLI/Orca 宿主中隐藏桌面入口（`codex_open_monitor`、`codex_open_status`）与纯 app 工具，保留核心 7 个任务工具 + `codex_app_health`，并清空 `resources/list`（`tools/call` 保持向后兼容）。环境排错先调用 `codex_app_health` 核查 `host_runtime` 模式与命中原因、锁目录可写状态、`codex_exe` 来源与版本。
- **跨进程锁与共享任务语义**：协作的 MCP 服务若显式配置 `CODEX_MCP_LOCK_DIR`，须指向同一个有效目录，且运行期间保留 `.lock` 文件；共享 `codex-mcp-jobs.json` 支持跨服务查询 `codex_task_status`，但取消任务仍须发给启动该任务的服务。Windows 上 `codex app-server` 绑定独立不可继承 Job Object（`KILL_ON_JOB_CLOSE`），已发出的可写 turn 被取消或超时后会先终止对应代际的 Job 并确认进程与后代句柄归零再释放写锁；若无法确认进程树停工，会在锁目录写入共享 `.taint.json` 阻断同实例已排队任务及其他 MCP 实例继续写入，待人工核实无残留进程并移除标记后恢复。升级前须先退出旧版 MCP 服务。
- **写入路径护栏**：`workspace-write` 解析相对路径、大小写与 junction 后，默认拦截文件系统根、用户家目录根与 Orca bot home（`~/.orca/bots/...` 及含 `bot.json` + `SOUL.md` 的目录，含其子目录）；普通非 Git 临时目录保持兼容，如需收紧为仅 Git 仓库可写，可启用 `CODEX_MCP_REQUIRE_GIT_WRITE=1` 或设置 `require_git_for_write`。`read-only` 任务不受写护栏拦截。
