# Code Agent Hook 机制深度调研

> 本文为[英文版](../en/agent_hooks.md)的中文源文件。初次调研于 **2026-12-07**，逐事件用途与官方文档核对更新于 **2026-12-12**。**2026-12-19** 补充 SessionStart 和 SessionEnd 跨项目对比。**2026-12-21** 补充 UserPromptSubmit 跨项目对比。

## 1. 调研范围与核验口径

本文对仓库 `references/` 目录下的全部六个 Code Agent 代码快照进行源码级调研，系统回答四个核心问题：

1. **为什么 Code Agent 需要 Hook 机制？**
2. **主流实现采用怎样的架构设计？**
3. **用 Hook 实际可以实现什么能力？**
4. **在各个项目中具体怎么添加 Hook？**

本文以本地 `references/` 的六个固定快照为准，补充查阅官方在线文档及对应提交随附的开发指南。仅做静态核验，未更新快照、运行真实模型或进行安全绕过实验。下列提交不代表最新发布版。 Claude Code 的源码链接指向本地第三方快照，需要在 `references/claude-code/` 下检出下表对应版本。其余五个项目的源码链接固定到官方仓库的对应提交。

| 项目 | 本次核验提交（HEAD） | 快照来源说明 |
| --- | --- | --- |
| Claude Code | `a371abbe75ffa0d0a3c92290e2bbf56a7ef54367` | 本地第三方 TypeScript 源码快照（`references/claude-code`） |
| Codex | `a288a05db820a4e4fa414141f69f8c1a3902d6b4` | 官方仓库 `openai/codex`（Rust `codex-rs`） |
| Grok Build | `2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8` | 官方仓库 `xai-org/grok-build`（Rust） |
| Pi | `3b8a8661806cbbcbb33721d53c0b1177f2d852da` | 官方仓库 `earendil-works/pi`（TypeScript） |
| OpenCode | `75567393ba878a3b82ed60031f98ec49a9c35de0` | 官方仓库 `anomalyco/opencode`（V2 架构，`@opencode/plugin` `2.4.5`） |
| DeepSeek Harness（DSH） | `da0d9842537f4ce472691d53ad9467eaa5a0b0a8` | 官方仓库 `deepseek-ai/deepseek-harness`（TypeScript / Cordis） |

---

## 2. 为什么 Code Agent 需要 Hook 机制？

当一个代码代理从“对话补全”演进为“能读写文件、执行 Shell、调用 MCP、派生子代理并自主跑完多轮任务”的工程系统时，仅靠 System Prompt、`AGENTS.md` 或内置静态配置很快会遇到能力天花板。六个项目的源码共同印证了 Hook 机制背后的六大工程动因：

1. **把“概率性提示”升级为“确定性护栏”（Deterministic Control over Probabilistic Reasoning）**
   - 写在 `CLAUDE.md` / `AGENTS.md` 中的规范（例如“禁止 `rm -rf`”“修改后必须跑 `cargo build` / `pytest`”“不要碰 `.env`”）本质上是软建议，长上下文衰减、压缩截断或提示词注入都可能导致模型违背。
   - Hook 将这些约束下沉到运行时确定性代码路径：在工具执行前硬阻断（`PreToolUse` / `tool_call`）、在代理准备结束回合时跑完真实测试再决定是否放行（`Stop` / `agent/turn-stopping` / `experimental.idle`），不依赖模型“自觉遵守”。

2. **在不 Fork 内核的前提下介入主循环控制流（Lifecycle Interception）**
   - Code Agent 的执行循环包含清晰且反复出现的横切点：会话起止、提示词入队、上下文/系统提示词组装、模型请求前后、工具调用前后、权限判定、上下文压缩、子代理派生与回合收敛。
   - 没有 Hook，团队想加一个“自动格式化器”“内部审计上报”“自定义压缩策略”或“工具参数自动纠偏”就只能维护私有分支。Hook 把控制反转交给外部脚本或插件，允许在不修改主循环的前提下完成**拦截、改写、短路、续跑、观测**五类动作。

3. **保持核心极简，把产品特性做成可组合扩展（Microkernel & Modularity）**
   - 多个项目已不再把 Hook 仅当作“用户外挂”，而是直接用它构建自身核心功能：
     - **DeepSeek Harness** 基于 Cordis IoC 微内核，将自动审核（`auto-review`）、上下文压缩（`compaction-basic`）、超时策略（`timeout-policy`）、重复调用提醒（`repeat-tool-reminder`）、大输出落盘（`spill-policy`）、读后写新鲜度检查（`fs-observation-policy`）全部做成挂在 Hook 点上的插件。
     - **Pi** 核心不内置多档权限菜单或 Plan 模式，而是把 `permission-gate`、`plan-mode`、`codemode`、`tool-search`、`mcp` 等都统一建在 `ExtensionAPI` 之上。
     - **OpenCode V2** 的内置插件（如 `ToolInputRepairPlugin`、`PlanPlugin`、`GoalPlugin`、`GithubCopilotPlugin`、`ConfigPolicyPlugin`）与外部用户插件走完全相同的 `hook()` / `transform()` 通道。

4. **满足企业合规治理与不可绕过策略（Enterprise Governance）**
   - 个人开发者需要灵活扩展，而组织管理员需要强制执行安全红线、敏感操作审批、配置变更审计与调用留痕，且不能被仓库里的 `.claude/`、`.codex/`、`.grok/` 配置覆盖或关闭。
   - 因此 Claude Code、Codex、Grok Build 都设计了分层策略与 `allow_managed_hooks_only`（OpenCode V2 则在托管 `policies` 与最后执行的 `ConfigPolicyPlugin` 中实施硬约束），把组织级策略与用户/项目级 Hook 清晰隔离。

5. **把外部环境与动态上下文无缝接入运行时（Dynamic Environment & Context Bridging）**
   - 工程项目高度依赖本地环境（`direnv`、`venv`、`nvm`、当前 Git 分支、工单状态、非 Git 版本控制如 Jujutsu/Sapling、远端容器/SSH 执行环境）。
   - 通过 `SessionStart`、`CwdChanged`、`FileChanged` + `CLAUDE_ENV_FILE`、`WorktreeCreate`、`shell.create.before`、`user_bash`、`additionalContext` 等机制，Hook 能在模型介入之前就把最新环境变量和上下文注入运行时，避免浪费模型轮次。

6. **打通多端嵌入与跨 Agent 生态复用（Embedding & Ecosystem Portability）**
   - IDE、SDK 宿主与桌面端需要在运行时参与工具审批和回合控制，催生了 Claude SDK `callback` 和 Grok Build ACP 反向 RPC（`x.ai/hooks/run`）等宿主回调机制。
   - 与此同时，以 Claude Code 的声明式协议（`PreToolUse` / `PostToolUse` / `Stop` + stdin/stdout JSON + Exit Code `2` 阻断）为基准，Codex、Grok Build 以及 DeepSeek Harness 的实验桥接插件都不同程度提供了格式兼容或迁移器，使用户编写的守卫脚本可以跨 Agent 复用。

---

## 3. 架构设计全景与横向对比

### 3.1 两大架构流派与混合演进

六个项目的 Hook 机制清晰分化为两大技术流派，并在边界处出现融合：

| 流派 | 代表项目 | 核心特征 | 主要优势 | 主要代价 |
| --- | --- | --- | --- | --- |
| **流派 A：声明式 / 进程外协议** | Claude Code、Codex、Grok Build | 配置文件（JSON/TOML）声明事件与 Matcher，通过子进程（stdin/stdout JSON + 退出码）、HTTP Webhook、MCP 工具或独立 LLM/Agent 调用执行 | 语言无关（Bash/Python/Go/HTTP 皆可）；进程级崩溃隔离；天然适合企业策略锁定与跨 Agent 协议兼容 | 每次触发存在进程/网络开销；受限于 JSON 序列化边界，无法直接操控流式对象、TUI 渲染或注册新模型 Provider |
| **流派 B：进程内编程扩展 / 微内核总线** | Pi、OpenCode V2、DeepSeek Harness | TS/JS 模块直接加载到宿主进程，通过强类型事件订阅、`waterfall` 中间件或同步状态 `transform` 操控运行时对象 | 零进程开销；可深入改写消息数组、HTTP 帧、压缩算法、TUI 渲染、自定义工具与 Provider；支持热重载 | 无操作系统级进程隔离（拥有宿主完整权限）；强绑定宿主语言与 SDK API 版本 |

**混合趋势**：
- **流派 A 向进程内/宿主回调延伸**：Claude Code 提供 SDK `callback` 与会话内 `function` Hook；Grok Build 提供 ACP 反向 RPC 客户端 Hook；Codex 引入 `mcp_tool` 后端，把外部 MCP 服务接入 Hook 流水线。
- **流派 B 向声明式生态桥接**：DeepSeek Harness 在 Cordis 微内核之上，以普通插件形式封装了 `@deepseek-ai/dsh-hooks-claude-code` 与 `@deepseek-ai/dsh-hooks-codex`，让外部 Shell Hook 可以直接挂载到 Cordis 事件上。

### 3.2 六项目核心维度总览

下表的“默认失败语义”指 Hook 因崩溃、超时等原因无法给出有效结果时，系统如何处理当前操作。

- **Fail-Open（失败放行）**：流程继续，后续权限检查仍然生效。
- **Fail-Closed（失败阻断）**：系统阻止当前操作。

例如，`PreToolUse` 超时时，前者让工具调用进入下一步检查，后者直接阻止调用。如果 Hook 正常返回 `deny`，两种策略都会阻止调用，因为此时 Hook 已明确拒绝。

| 维度 | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness |
| --- | --- | --- | --- | --- | --- | --- |
| **核心抽象** | 声明式 Hook + SDK/会话回调 | 声明式 Hook（+ 传统 `notify`） | 声明式 Hook + ACP 客户端 Hook + Pager 通知 | 统一 Extension（`pi.on` + 注册表） | 3 层：Runtime `hook` + `State.transform` + `Bus` | Cordis IoC 5 模总线 + 单调 `guard` + 外部桥 |
| **事件 / Hook 规模** | 27 个 `HOOK_EVENTS`（+ `StatusLine`/`FileSuggestion`/`PostSamplingHook`） | 14 个标准事件（+ 传统 `AfterAgent`/`notify`） | 15 个规范事件（含 Claude/Cursor 别名） | 41 个 `ExtensionEvent` | 6 域 22 个运行时 Hook + 13 域 `transform` + `Bus` | 数十个跨子系统 Cordis 事件（核心约 20+） |
| **执行后端** | `command`、`prompt`、`agent`、`http`、`callback`、`function` | `command`、`mcp_tool`（`prompt`/`agent` 解析但暂拒绝；无 `http`） | `command`、`http`、ACP 反向 RPC（无 `prompt`/`agent`） | 进程内 TS/JS（`jiti` 即时转译） | 进程内 TS/JS（Bun / Node，Promise 或 Effect API） | 进程内 TS/JS（Cordis）；实验支持外部 `command` 桥与 `node:vm` |
| **过滤方式** | `matcher`（精确/正则）+ 工具事件专用 `if` 权限规则表达式 | 9 个事件支持 `matcher`（精确/正则）+ 工具别名 | 13 个事件支持 `matcher`（精确/正则）+ Claude 双向工具别名 | 代码内条件判断（提供 `isToolCallEventType` 类型守卫） | 代码内判断 + 可选 `{ providerID }` 过滤 | 代码内判断 + Cordis 层级 `Scope` 过滤 |
| **并发与调度** | 同事件匹配 Hook **并行**；支持 `async` 与 `asyncRewake` | 同步 Hook **并行**后按配置序归并；`async` 由 `Semaphore(8)` 限流并在安全边界 drain | 磁盘 Hook **串行**（工具/提示词首拒短路）；ACP 客户端 Gate Hook **并行**；`TurnEndQueue` 异步 | **串行**按加载与注册序；支持 6 种组合语义 | **串行**按插件激活序；`transform` 惰性同步重放 | 视模式而定：`waterfall`/`serial`/`bail`/`emit` 串行，`parallel` 并行；外部桥串行 |
| **工具输入改写** | 支持（`PreToolUse` / `PermissionRequest` `updatedInput`） | 支持（`PreToolUse` `allow` + `updatedInput`，不可改环境选择器） | 支持（`PreToolUse` `updatedInput`，校验失败 **Fail-Closed**） | 支持（原地修改 `tool_call` 的 `event.input`） | 支持（`tool.execute.before` 可改 `event.input` 与重定向 `event.tool`） | **故意禁止**（参数在 `pre-execute` 前 `deepFreeze`；外部桥拒 `updatedInput`） |
| **工具输出改写** | 仅 MCP 工具（`updatedMCPToolOutput`）；通用工具可注入反馈/上下文 | 不支持直接替换输出（`updatedMCPToolOutput` 报错）；可阻断或注入反馈 | 支持（`updatedToolOutput` / `updatedMCPToolOutput`，**仅改模型视角**） | 支持（`tool_result` 字段级链式合并） | 支持（`tool.execute.after` 原地改 `result` 或 `error`） | 支持（`tools/post-execute` 返回替换 `content` 或 `value`） |
| **默认失败语义** | Fail-Open（`non_blocking_error`） | 默认 Fail-Open；支持显式 `onFailure: "block"`；Required Managed 启动 Fail-Closed | 默认 Fail-Open；非法 `updatedInput` Fail-Closed | 多数事件 Fail-Open；**`tool_call` 与 `user_bash` 异常 Fail-Closed** | 仅 `tool.execute.before` 有类型化拒绝通道；`transform` 异常自动禁用该插件并回滚 | 管道/审批缺省 Fail-Closed；`tools/result` 与 `session/event` 隔离观察者错误；外部桥 Fail-Open |
| **信任与安全边界** | 工作区信任弹窗 + `allowManagedHooksOnly` + `strictPluginOnlyCustomization` + HTTP SSRF | **逐 Hook SHA-256 信任审批** + **插件目录树每次执行重算哈希** + Worktree 回根 + `allow_managed_hooks_only` | 文件夹信任 + **Linux `bwrap` 只读防篡改 + `seccomp` 禁网** + HTTPS SSRF + `allow_managed_hooks_only` | 两阶段启动 + `project_trust` 事件 + `~/.pi/agent/trust.json` + `invalidate()` | **无工作区信任弹窗**；依赖托管 `policies`（`plugin.use` / `tool.use`）与最后执行的 `ConfigPolicyPlugin` | 明确标注预览无强隔离；靠单调 `tools.guard`、`deepFreeze`、`.env` 防劫持、显式配置外部桥 |

### 3.3 生命周期挂载点统一视图

为了从不同视角看清各 Code Agent 的事件触发时机，本节依次提供三种互补视图：**宏观主干图**（看整体闭环）、**时间轴对齐矩阵**（横向对比同一时刻六家各自叫什么、能做什么）、以及**跨角色时序图**（看清 `User` / `Agent Loop` / `LLM` / `Approval & Guard` / `Tool` 之间的因果顺序与门禁差异）；各项目内部更细粒度的嵌套分支与旁路事件，则在 [第 4 节](#4-各项目-hook-机制深度剖析) 为每个项目单独绘制纵向生命周期流程图。

#### 3.3.1 宏观执行主干

尽管各项目事件命名与粒度不同，但核心挂载点都落在同一条 Agent 执行主干上：

```mermaid
flowchart LR
    S["会话启动 / 信任<br/>SessionStart · Setup<br/>project_trust · agent/created"]
    I["用户输入入队<br/>UserPromptSubmit<br/>input · session.prompt"]
    C["上下文与请求组装<br/>before_agent_start · context<br/>agent/pre-step · PreModelRequest"]
    M["模型调用与重试<br/>before_provider_request · llm/stream<br/>PostModelRequest · session.retry"]
    T1["工具调用前拦截<br/>PreToolUse · tool_call<br/>tool.execute.before · tools/pre-execute"]
    P["权限与审批门禁<br/>PermissionRequest · PermissionDenied<br/>permission.evaluate · tools.guard"]
    T2["工具执行与包装<br/>tools/execute · shell.create.before"]
    T3["工具调用后处理<br/>PostToolUse · PostToolUseFailure<br/>tool_result · tool.execute.after"]
    G["回合收敛门禁<br/>Stop · SubagentStop · turn_end<br/>experimental.idle · agent/turn-stopping"]
    K["维护与会话结束<br/>PreCompact · PostCompact<br/>ConfigChange · FileChanged · SessionEnd"]

    S --> I --> C --> M --> T1 --> P --> T2 --> T3 --> C
    M --> G
    G -- "阻断 / 注入续跑" --> C
    G -- "放行收敛" --> K
```

#### 3.3.2 生命周期阶段 × 六项目事件对齐矩阵

下表按典型执行阶段横向对齐六个项目。压缩、子代理和环境变化可在多个阶段发生。具体顺序与每个事件的**用途**见[第 4 节](#4-各项目-hook-机制深度剖析)。

> 图例：`⛔` 可阻断 / 取消 / 强制续跑；`✏️` 可改写输入输出或注入上下文/环境；`👁` 纯观测 / 通知；`—` 无对应 Hook。

| 执行阶段 | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness（DSH） |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. 启动与信任初始化** | `Setup` ✏️ *(初始化/维护)*；工作区信任弹窗 | 逐 Hook SHA-256 审批 + 插件目录树哈希校验 | 文件夹信任检查 | `project_trust` ⛔ → `resources_discover` ✏️ | 13 域 `*.transform` ✏️ *(惰性同步重放)* | `agent/created` ⛔ *(抛错中止创建)* |
| **2. 会话建立 / 恢复 / 分叉** | `SessionStart` ✏️ *(含 `CLAUDE_ENV_FILE`)* | `SessionStart` ⛔✏️ *(可中止回合)* | `SessionStart` 👁 *(后台异步，不阻塞建会话)* | `session_start` 👁；分叉/切换前 `session_before_fork/switch` ⛔ | `session.fork` 👁 | `session/created` ⛔ *(抛错回滚)* |
| **3. 用户输入提交** | `UserPromptSubmit` ⛔✏️ | `UserPromptSubmit` ⛔✏️ *(含中途 steer)* | `UserPromptSubmit` ⛔ *(仅人类主会话可阻断)* | `input` ⛔✏️ *(可吞掉或链式改写)*；`user_bash` ⛔✏️ | `session.prompt` ✏️ *(可改写/设 `steer`)* | `agent/inbox/inserted` → `claimed` / `discarded` 👁 |
| **4. 轮次启动与上下文组装** | — *(由 `SessionStart`/`UserPromptSubmit` 注入)* | `PreModelRequest` 👁 *(每次模型尝试前)* | — | `before_agent_start` ✏️ → `agent_start` 👁 → `turn_start` 👁 → `context` ✏️ → `context_with_system` ✏️ | `session.experimental.model.resolve` ✏️ → `session.context` ✏️ | `system-prompt/assemble` ✏️ → `agent/pre-step` ⛔✏️ → `agent/request` ✏️ *(弃用)* |
| **5. 传输层与模型调用** | `PostSamplingHook` 👁 *(仅内部)* | `PostModelRequest` 👁 *(完成后，可计预算)* | — | `before_provider_headers` ✏️ → `before_provider_request` ✏️ → `after_provider_response` 👁 → `provider_stream_event` 👁 | `aisdk.sdk/language` ✏️ → `session.model.request` ✏️ → `session.http.request/response` ✏️ 或 `ws.*` ✏️ → `session.retry` ✏️ | `llm-pi-ai/request-headers` ✏️ → `llm/stream` ✏️ → `agent/assistant-stream` 👁 → `agent/request-error` ✏️ *(步内重试)* |
| **6. 消息流与缓存决策** | — | — | — | `message_start/update` 👁 → `message_end` ✏️；`cache_warming_decision` ✏️ | `session.title` ✏️ / `session.generate` ✏️ | `session/event` 👁 |
| **7. 工具调用前拦截** | `PreToolUse` ⛔✏️ *(支持 `if` 预过滤)* | `PreToolUse` ⛔✏️ *(支持 `updatedInput`)* | `PreToolUse` ⛔✏️ *(校验失败 Fail-Closed)* | `tool_execution_start` 👁 → `tool_call` ⛔✏️ *(异常 Fail-Closed)* | `tool.execute.before` ⛔✏️ *(可改参/重定向工具)* | `tools/pre-execute` ⛔ *(参数已 `deepFreeze` 不可改)* |
| **8. 权限审批与不可绕过守卫** | `settings` 规则复核 → `PermissionRequest` ⛔✏️；自动分类拒权触发 `PermissionDenied` ✏️ | `PermissionRequest` ⛔ *(在 Guardian/弹窗前)* | Plan 门禁 + `PermissionManager` → 拒权触发 `PermissionDenied` 👁 | *(由扩展在 `tool_call` 内自行弹窗实现)* | 静态/托管 `deny` → `permission.evaluate` ⛔✏️ → 托管 `auto` 限制 | `approval/request` ⛔ → **`ctx.tools.guard` ⛔** *(单调链，仅能拒绝/弃权)* |
| **9. 工具实际执行包裹** | — | — | — | `tool_execution_update` 👁 *(流式进度)* | `shell.create.before` ✏️ *(Shell 启动前改参/环境)* | `tools/execute` ✏️ *(洋葱环绕，融合 `signal`，文件工具内触发 `fs/*-intent`)* |
| **10. 工具调用后处理** | 成功：`PostToolUse` ⛔✏️ *(MCP 可改输出)*；失败：`PostToolUseFailure` ✏️ | 仅成功：`PostToolUse` ⛔✏️ *(失败不触发)* | 成功：`PostToolUse` ⛔✏️ *(仅改模型视图)*；失败：`PostToolUseFailure` ✏️ *(仅上下文)* | `tool_result` ✏️ *(字段链式合并)* → `tool_execution_end` 👁 | `tool.execute.after` ✏️ *(成功与失败均触发)* | `tools/post-execute` ⛔✏️ *(含拒绝/报错)* → `tools/result` 👁 *(终态观测)* |
| **11. 正常回合收敛门禁** | `Stop` ⛔ → *(团队模式)* `TeammateIdle` ⛔ | `Stop` ⛔ → *(放行后异步)* `AfterAgent` 👁 | `Stop` ⛔ *(单回合最多续跑 8 次)* | `turn_end` ✏️ → `agent_end` 👁 → `agent_before_settle` ✏️ → `agent_settled` 👁 | `session.experimental.idle` ⛔ *(调用 `synthetic` 续跑)* | `agent/turn-stopping` ⛔ *(调用 `agent.steer` 续跑)* |
| **12. 异常 / 中断回合结束** | `StopFailure` 👁 *(API 错误，替代 `Stop`)* | `Interrupt` 👁 *(用户中断)* | `StopFailure` 👁 *(API 错误)* / `StopCancelled` 👁 *(中断/拒权/达上限，异步队列)* | `agent_settled` 👁 *(`aborted: true`，跳过 `agent_before_settle`)* | *(跳过 `experimental.idle`)* | `agent/error` 👁 |
| **13. 子代理与任务协作** | `SubagentStart` ✏️ / `SubagentStop` ⛔；`TaskCreated` ⛔ / `TaskCompleted` ⛔ | `SubagentStart` ✏️ / `SubagentStop` ⛔ | `SubagentStart` 👁 / `SubagentStop` ⛔ *(最多续跑 8 次)* | *(由扩展自定义或组合)* | *(子会话共享 `session.*` 通道)* | `subagent/start` 👁 / `subagent/end` 👁 *(作用域继承)* |
| **14. 上下文压缩** | `PreCompact` ✏️ → `PostCompact` 👁 | `PreCompact` ⛔ → `PostCompact` ⛔ → *(自动压缩后)* `SessionStart(compact)` | `PreCompact` 👁 → `PostCompact` 👁 | `session_before_compact` ⛔✏️ → `session_compact` 👁 / `session_compact_failed` 👁 | `session.compaction` ✏️ *(可赋值 `result` 短路)* | `compaction/summary-error` ✏️ *(压缩失败恢复重试)* |
| **15. 旁路环境 / 配置 / UI** | `CwdChanged` ✏️、`FileChanged` ✏️、`ConfigChange` ⛔、`InstructionsLoaded` 👁、`WorktreeCreate/Remove` ✏️、`Elicitation*` ⛔✏️、`Notification` 👁 | — *(无文件/目录监听事件)* | `Notification` 👁；Pager 独立通知 Hook | `session_before_tree`/`session_tree`、`model_select`、`thinking_level_select`、`ui_prompt_start/end`、`mcp_servers_change` | `experimental.push.send` ⛔✏️；`ctx.event.subscribe` 👁 *(异步总线)* | `working-directory/access`、`fs/observed`、`tools/change`、`webserver/*`、`workspace/session-stop`、`workspace/session-archived` |
| **16. 会话销毁** | `SessionEnd` 👁 *(默认 1.5s)* | `SessionEnd` 👁 *(默认 1s，不支持 MCP)* | `SessionEnd` 👁 *(默认 1.5s)* → 主会话补发观测 `Stop` | `session_shutdown` 👁 | 插件 `Scope` 自动释放 | `agent/disposed` 👁 → `session/disposed` 👁；`session/flush` |

#### 3.3.3 跨角色交互时序图

流程图擅长看全局路径，而**时序图（`sequenceDiagram`）**最擅长看清 **`User`、`Agent Loop`、`LLM`、`Permission / Guard`、`Tool`** 五个角色之间“谁调用谁、谁在等谁、循环包在哪里”。

**图 A：标准 Code Agent 单回合跨角色交互骨架**

```mermaid
sequenceDiagram
    autonumber
    participant U as User / Host
    participant A as Agent Loop
    participant L as LLM / Provider
    participant G as Permission & Guard
    participant T as Tool / Shell

    Note over U,A: 会话启动阶段：SessionStart / Setup / project_trust / agent/created
    U->>A: 提交用户输入
    A->>A: 【输入门禁】UserPromptSubmit / input / session.prompt
    alt 被阻断或吞掉 (block / handled)
        A-->>U: 拒绝本次输入，不进入模型循环
    else 放行 (可附加 additionalContext / 改写)
        loop 回合主循环（直至正常收敛或异常终止）
            A->>A: 【上下文组装】before_agent_start / context / agent/pre-step / session.context
            A->>L: 【请求前】PreModelRequest / before_provider_request / llm/stream / http.request
            alt 模型调用失败 (API Error / Rate Limit)
                L-->>A: Error
                A->>A: 【重试判定】session.retry / agent/request-error
                Note right of A: 若重试耗尽：触发 StopFailure / agent/error 并退出循环
            else 模型返回成功
                L-->>A: 【响应/流式】PostModelRequest / after_provider_response / assistant-stream
                opt 模型请求调用工具（可多次/并行）
                    A->>G: 【工具前拦截】PreToolUse / tool_call / tool.execute.before / tools/pre-execute
                    G->>G: 【权限与守卫】PermissionRequest / permission.evaluate / approval/request → tools.guard
                    alt 被 Hook、策略或人工拒绝
                        G-->>A: Deny (触发 PermissionDenied 或走 PostToolUseFailure / tools/post-execute)
                    else 放行（可能已改写参数）
                        G->>T: 【执行包裹】tools/execute / shell.create.before
                        T-->>A: 工具返回（成功或报错）
                        A->>A: 【工具后处理】PostToolUse / PostToolUseFailure / tool_result / tool.execute.after
                    end
                    Note over A,L: 工具结果写回上下文，进入下一轮 LLM 推理
                end
                opt 本步无工具调用，准备结束回合
                    A->>A: 【收敛门禁】Stop / turn_end / experimental.idle / agent/turn-stopping
                    alt Hook 阻断并注入反馈 / steer（受防死循环上限约束）
                        Note right of A: 将反馈注入上下文，继续下一轮 loop
                    else 放行收敛
                        A-->>U: 结束回合（触发 AfterAgent / agent_settled / TeammateIdle）
                    end
                end
            end
        end
    end
    Note over U,A: 会话退出阶段：SessionEnd / session_shutdown / session/disposed
```

**图 B：关键差异聚焦——工具审批与“不可绕过守卫”四家时序对比**

各项目最容易混淆的时机差异集中在**“工具调用前拦截”与“系统安全审批”的先后顺序**。下图直接对比四种代表性设计，展示为什么 Hook 抢先返回 `allow` 仍无法击穿系统红线：

```mermaid
sequenceDiagram
    participant H as User / Policy Hook
    participant P as Core Permission / Static Policy
    participant U as Human / Auto Reviewer
    participant G as Monotonic Guard (不可绕过)
    participant T as Tool Execution

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 1. Claude Code：Hook 在前，但 allow 必须经 settings.json 复核
        H->>P: ① PreToolUse (allow / deny / ask / updatedInput)
        Note right of P: 若 PreToolUse=allow，仍须复核 settings.json 的 deny/ask
        P->>H: ② 若需弹窗审批：触发 PermissionRequest (可代答 allow/deny)
        P->>U: ③ 若未决：人工弹窗或自动分类器（被分类器拒权 → PermissionDenied）
        U->>T: ④ 执行工具 → PostToolUse / PostToolUseFailure
    end

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 2. Codex：PreToolUse 拒/改参 → PermissionRequest 位于 Guardian/弹窗之前
        H->>P: ① PreToolUse (deny 或 allow+updatedInput；禁改环境选择器)
        P->>H: ② 若需审批：先触发 PermissionRequest (Environment Hook 禁 allow；needs_verdict 禁跳过)
        H->>U: ③ 若未决：Guardian 自动审查或人工审批
        U->>T: ④ 执行工具 → 仅成功时触发 PostToolUse
    end

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 3. OpenCode V2：先修参/重定向，执行体内再走“托管 deny → Hook → 托管 auto”夹心门禁
        H->>T: ① tool.execute.before (修参/重定向工具，或抛 Tool.Error 拒绝)
        T->>P: ② 工具体内调用 ctx.ask：先短路基础 deny 与托管 tool.use deny
        P->>H: ③ 触发 permission.evaluate (修改 allow/ask/deny)
        H->>G: ④ 强制执行托管 experimental.tool.auto 限制（ConfigPolicyPlugin 末位兜底）
        G->>T: ⑤ shell.create.before → 执行 → tool.execute.after (成败均触发)
    end

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 4. DeepSeek Harness：参数先 deepFreeze，单调 Guard 压轴（无 allow 返回值）
        H->>U: ① tools/pre-execute (waterfall，参数已冻结不可改；返回 allow/deny/ask)
        U->>G: ② 若为 ask：路由 approval/request（无应答器则 Fail-Closed）
        G->>T: ③ ctx.tools.guard 单调链（只能拒绝或弃权，彻底杜绝顺序绕过）
        T->>T: ④ tools/execute → tools/post-execute → tools/result
    end
```

### 3.4 六大关键架构设计权衡

对比六个实现，可以看到设计 Hook 系统时必须显式做出的六个架构抉择：

1. **决策优先级与“不可绕过不变量”**
   - 多个 Hook 同时命中时，常见的决策优先级为：**`deny/block > ask > allow`**（各事件支持的决策不同，例如 Codex 的 `PreToolUse` 不支持单独的 `allow` 或 `ask`）。
   - 更深一层的问题是：**如果一个恶意或有缺陷的 Hook 抢先返回 `allow`，能否绕过系统安全策略？** 四个项目给出了殊途同归的防绕过设计：
     - **DeepSeek Harness** 将政策钩子拆成两段：可重排的 `tools/pre-execute` waterfall 在前，**单调的 `ctx.tools.guard()` 在 `pre-execute` 和用户审批之后执行**，且 `guard` 只能返回“拒绝”或“弃权”，不存在 `allow` 返回值，从机制上杜绝顺序劫持。
     - **Claude Code** 明确规定 `PreToolUse` Hook 返回 `allow` 仅跳过交互提示，仍必须经过 `settings.json` 的 `deny`/`ask` 规则复核（`resolveHookPermissionDecision`）。
     - **OpenCode V2** 在 `Permission.Service` 中先对基础 `deny` 和托管 `tool.use` `deny` 做短路，再调用 `permission.evaluate`；并在钩子之后强制执行托管 `experimental.tool.auto` 限制；同时将 `ConfigPolicyPlugin` 固定排在 `internal.post` 末尾。
     - **Codex** 禁止 `Environment` 来源的 Hook 在 `PermissionRequest` 上授予 `allow`（仅允许 `deny`），且在需要人工裁决的 `needs_verdict` 场景下禁止 Hook 跳过审批。

2. **工具参数可变性 vs 审计一致性**
   - Claude Code、Codex、Grok Build、Pi、OpenCode V2 都允许在执行前改写工具参数（`updatedInput` / `event.input`），以实现参数纠偏、注入安全参数或重定向工具。
   - **Grok Build** 为此增加了严格的 Schema 校验与目标不可变约束（禁止通过 `updatedInput` 偷换目标工具名），校验失败直接 **Fail-Closed** 阻断；**Codex** 同样禁止改写 `environment_id` / `server` 等环境选择器字段。
   - **DeepSeek Harness** 则反向取舍：在 `tools/pre-execute` 之前就对参数做无损 JSON 快照并 `deepFreeze`，明确放弃执行前参数改写，以换取“策略判断、审批展示、审计日志与实际执行永远面对同一份不可变参数”的强一致性。

3. **失败语义（Fail-Open vs Fail-Closed）**
   - 通用 Hook 崩溃或超时若一律阻断，会严重破坏开发体验，因此绝大多数声明式 Hook 默认 **Fail-Open**。
   - 但在安全与强制策略路径上，各项目都在补齐 **Fail-Closed** 选项：
     - **Pi**：`tool_call` 异常直接向上传播，`user_bash` 记录异常后重新抛出，两者均阻止执行。
     - **Codex**：单条 Hook 可声明 `onFailure: "block"`（转为阻断）；`requirements.toml` 里的托管 Hook 设为 `Required`，加载失败直接阻止创建会话。
     - **DeepSeek Harness**：`auto-review` 审核模型出错直接返回 `AUTO_REVIEW_FAILED` 拒绝执行；缺审批应答器时 `ask` 直接失败关闭。

4. **信任模型与防自篡改（Self-Modification Defense）**
   - 恶意仓库在 `.claude/settings.json`、`.codex/hooks.json`、`.grok/hooks/` 或 `.pi/extensions/` 中埋入 Hook，是最直接的 RCE 攻击面。各项目的防御梯度如下：
     - **无门禁**：OpenCode V2 自动加载项目 `.opencode/plugins/`，依赖组织级 `policies` 的 `plugin.use` 限制。
     - **仓库级信任**：Claude Code（交互模式下未确认信任前零 Hook 执行）、Grok Build（`trusted_folders.toml`）、Pi（两阶段启动：先只加载全局与 CLI 扩展跑 `project_trust`，确认后再加载项目 `.pi/`）。
     - **逐 Hook 哈希 + 实时目录树校验**：Codex 不仅在用户层 `[hooks.state]` 保存每条 Hook 的规范化 TOML SHA-256（项目/插件无法自批准），而且在**每次执行插件 Hook 时实时重算整个插件目录树的 SHA-256**（拒绝符号链接与特殊文件），防止运行中篡改脚本。
     - **操作系统级防篡改沙箱**：Grok Build 通过 Linux `bwrap` 把 `~/.grok/hooks/`、`hooks-paths` 及信任边界文件只读挂载，预检 inode 与硬链接，叠加 `seccomp` 拦截 `mount`/`unshare`/`clone(CLONE_NEW*)` 与子进程网络系统调用，防止被注入的 Agent 自己改写用户的 Hook 配置。

5. **异步后台执行与结果回注**
   - 耗时较长的扫描、测试或通知不应卡死主循环。
   - **Claude Code** 支持配置级 `async: true`、协议级首行 `{"async": true}`，以及特殊的 `asyncRewake: true`（后台跑完若返回 Exit 2，主动通过通知队列唤醒已空闲的模型）。
   - **Codex** 用会话级 `Semaphore(8)` 限制异步 Hook 并发，明确剥离异步 Hook 的控制权限（不可阻断/停止），在回合安全边界统一 `drain` 注入上下文。
   - **Grok Build** 将 `SessionStart` 放到局部后台任务、将 `StopFailure` / `StopCancelled` 放进单工作线程 FIFO `TurnEndQueue`（退出时 250ms 排空预算），避免阻塞用户中断操作。

6. **防死循环、输出预算与生命周期清理**
   - **Stop 续跑防死循环**：Claude Code、Codex、Grok Build 都向 `Stop` 传入 `stop_hook_active` 标记；Grok Build 额外施加硬上限 `MAX_STOP_HOOK_CONTINUATIONS_PER_TURN = 8`；DeepSeek Harness 让 `agent/turn-stopping` 通过向收件箱 `agent.steer(...)` 写入数据而非依赖回调顺序来决定是否续跑。
   - **大输出预算控制**：Codex 的 `output_spill` 会在 `additionalContext`/反馈超过 2,500 tokens 时自动落盘到临时文件并替换为头尾预览；Grok Build 对输入载荷（128 KiB）、反馈（10,000 字符）、输出替换（64 KiB）均设硬上限；Claude Code 对 `UserPromptSubmit` 注入做 10,000 字符截断。
   - **热重载与防陈旧引用**：Claude Code 通过 `captureHooksConfigSnapshot()` 快照配置并在 `ConfigChange` 通过后刷新；OpenCode V2 用前缀保留 diff 重载，新版本失败自动回滚保留旧激活态，且单个 `transform` 崩溃会立即通过 `State.group` 摘除整个故障插件；Pi 在 `/reload` 或切换会话时调用 `invalidate()`，让任何残留异步回调访问旧 `ctx` 或 `pi` API 时立即抛错。

---

## 4. 各项目 Hook 机制深度剖析

每个条目的**用途**给出在该时点可以解决的具体问题。示例根据事件载荷、处理器返回值和调用方如何使用结果推导，属于可行用法。第 6 节另列已有实现。选择时先看副作用是否已经发生，再看调用方会不会等待并采纳返回值。例如，阻止写入要赶在工具执行前，检查落盘内容要等工具成功，验收整批改动则要等代理准备停止。

| 项目 | 官方资料与关键源码 | 选点时要注意的区别 |
| --- | --- | --- |
| [Claude Code](#41-claude-code) | [官方事件参考](https://code.claude.com/docs/en/hooks#precompact) · [快照中的执行器](../../../references/claude-code/src/utils/hooks.ts#L3961-L4025) | 在线文档允许 `PreCompact` 阻断压缩。第三方快照只把成功输出拼成摘要指令，不能依赖它阻断。 |
| [Codex](#42-codex) | [官方 Hooks 指南](https://developers.openai.com/codex/hooks/) · [请求载荷](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/events/model_request.rs) · [压缩测试](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/events/compact.rs) | 一次生成可能有多次请求尝试。按尝试计量用模型事件，判断整轮能否结束用 `Stop`。 |
| [Grok Build](#43-grok-build) | [随仓用户指南](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/docs/user-guide/10-hooks.md) · [官方示例](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/README.md) · [启动调度](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/run_loop.rs#L1918-L1956) | `SessionStart` 异步执行。内置 Shell 非零退出仍走 `PostToolUse`，分发失败或 MCP 错误才走 `PostToolUseFailure`。 |
| [Pi](#44-pi) | [官方扩展文档](https://docs.pi.dev/latest/extensions) · [快照版生命周期和组合规则](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/docs/extensions.md#agent_start--agent_end--agent_before_settle--agent_settled) | 一次底层运行结束后仍可能重试。要决定是否继续用 `agent_before_settle`，要通知最终空闲用 `agent_settled`。 |
| [OpenCode V2](#45-opencode-v2) | [官方插件开发指南](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/README.md) · [会话类型](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/effect/session.ts) | 修改单次请求用 `hook`，改变可选能力用 `transform`，只跟踪进度用 `subscribe`。 |
| [DeepSeek Harness](#46-deepseek-harnessdsh) | [官方事件索引](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/event-producer-consumer.md) · [代理生命周期](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/agent-lifecycle.md) · [工具管道](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/tools.md) | 本文选取与代理执行相关的事件。即时显示读流式帧，回放读已提交事件，修改工具结果须早于只读的 `tools/result`。 |

### 4.1 Claude Code

Claude Code 是声明式 Hook 协议的事实定义者，在本次核验快照中拥有最丰富的企业策略控制和最多样的执行后端。

#### 架构与加载管线
- **五层配置合并**：按 `userSettings`（`~/.claude/settings.json`）→ `projectSettings`（`.claude/settings.json`）→ `localSettings`（`.claude/settings.local.json`）→ `flagSettings`（`--settings`）→ `policySettings`（远端托管 > MDM > `managed-settings.json` + `managed-settings.d/*.json` > Windows HKCU）合并数组并去重（[constants.ts](../../../references/claude-code/src/utils/settings/constants.ts)、[settings.ts](../../../references/claude-code/src/utils/settings/settings.ts)）。
- **三类扩展挂载点**：运行时由 `getHooksConfig`（[hooks.ts](../../../references/claude-code/src/utils/hooks.ts)）按顺序汇总三部分：启动时通过 `captureHooksConfigSnapshot()` 冻结的配置快照（[hooksConfigSnapshot.ts](../../../references/claude-code/src/utils/hooks/hooksConfigSnapshot.ts)）、全局注册表 `STATE.registeredHooks`（插件 `hooks/hooks.json` + SDK `callback` + 内部回调）、以及 `appState.sessionHooks`（Skill 与 Subagent Markdown frontmatter 注入的会话级 Hook，[registerSkillHooks.ts](../../../references/claude-code/src/utils/hooks/registerSkillHooks.ts)、[registerFrontmatterHooks.ts](../../../references/claude-code/src/utils/hooks/registerFrontmatterHooks.ts)）。
- **去重策略**：按 `pluginRoot/skillRoot` 命名空间 + 类型特定签名（如 `command` 的 `shell + command + if`）去重，后声明者胜出；不同插件共享 `${CLAUDE_PLUGIN_ROOT}/hook.sh` 不会碰撞，而 `user`/`project`/`local` 重复声明的同一命令会折叠为一次执行。

#### 事件触发时机全景图

> 图例：`⛔` 可阻断 / 取消 / 续跑；`✏️` 可改写或注入上下文/环境；`👁` 纯观测 / 通知。

```mermaid
flowchart TD
    cc_boot(["启动 / 工作区信任检查"]) --> cc_setup["Setup ✏️<br/>(--init / --maintenance，含 CLAUDE_ENV_FILE)"]
    cc_setup --> cc_ss["SessionStart ✏️<br/>(startup / resume / clear / compact)"]
    cc_ss --> cc_ups{"UserPromptSubmit ⛔✏️<br/>(斜杠解析后、入模型前)"}
    cc_ups -- "Exit 2 / block" --> cc_drop(["显示警告，中止本轮"])

    subgraph cc_turn ["回合主循环（Turn）"]
        cc_llm["LLM 采样推理<br/>(完成后触发内部 PostSamplingHook 👁)"]
        cc_sf["StopFailure 👁<br/>(替代 Stop 防死循环)"]
        cc_stop{"Stop ⛔<br/>(传入 stop_hook_active)"}
        cc_ti{"TeammateIdle ⛔"}

        subgraph cc_tool ["单次工具调用（Tool Call）"]
            cc_ptu{"PreToolUse ⛔✏️<br/>(matcher + if 预过滤 / updatedInput)"}
            cc_ptu -- "deny / Exit 2" --> cc_rej["拒绝执行并反馈模型"]
            cc_ptu -- "allow / ask / 无裁决" --> cc_pol{"settings.json<br/>deny / ask 规则复核"}
            cc_pol -- "需要审批" --> cc_pr{"PermissionRequest ⛔✏️<br/>(首答裁定 allow / deny)"}
            cc_pr -- "未决且自动分类器拒绝" --> cc_pd["PermissionDenied ✏️<br/>(可返回 retry: true)"]
            cc_pr -- "deny" --> cc_rej
            cc_pol -- "放行" --> cc_exec["执行工具"]
            cc_pr -- "allow" --> cc_exec
            cc_exec -- "成功" --> cc_post["PostToolUse ⛔✏️<br/>(可改 MCP 输出 / 注入反馈)"]
            cc_exec -- "失败或中断" --> cc_postf["PostToolUseFailure ✏️<br/>(可注入上下文/反馈)"]
        end

        cc_llm -- "API 报错" --> cc_sf
        cc_llm -- "产生工具调用" --> cc_ptu
        cc_rej --> cc_llm
        cc_pd --> cc_llm
        cc_post --> cc_llm
        cc_postf --> cc_llm

        cc_llm -- "无待执行工具" --> cc_stop
        cc_stop -- "Exit 2 / block 续跑" --> cc_llm
        cc_stop -- "放行（团队协作模式）" --> cc_ti
        cc_ti -- "阻断继续工作" --> cc_llm
    end

    cc_ups -- "放行 + 注入上下文" --> cc_llm
    cc_ti -- "进入空闲 / 退出" --> cc_se(["SessionEnd 👁<br/>(默认 1.5s，清理会话级 Hook)"])
    cc_sf --> cc_se

    subgraph cc_side ["旁路 / 按需事件（非主干固定顺序）"]
        direction TB
        cc_s1["压缩：PreCompact ✏️ (仅拼装指令) → PostCompact 👁"]
        cc_s2["子代理：SubagentStart ✏️ → (子代理独立循环) → SubagentStop ⛔"]
        cc_s3["任务：TaskCreated ⛔ (阻断即删除任务) · TaskCompleted ⛔"]
        cc_s4["环境与配置：CwdChanged ✏️ · FileChanged ✏️ (watchPaths) · ConfigChange ⛔ (policy 不可阻断) · InstructionsLoaded 👁 · WorktreeCreate ✏️ / WorktreeRemove 👁"]
        cc_s5["交互与扩展入口：Elicitation ⛔✏️ → ElicitationResult ⛔✏️ · Notification 👁 · StatusLine · FileSuggestion"]
    end
```

#### 27 个标准事件语义（及非 `HOOK_EVENTS` 入口）
完整事件列表定义于 [coreSchemas.ts](../../../references/claude-code/src/entrypoints/sdk/coreSchemas.ts)，逐事件语义如下：

- **工具与权限（5）**
  - `PreToolUse`：在权限检查与工具执行前触发，按 `tool_name` 匹配并支持 `if` 权限规则预过滤；可返回 `allow` / `deny` / `ask`（优先级 `deny > ask > allow`，但 `allow` 不绕过 `settings.json` 的 `deny`/`ask` 规则）、改写 `updatedInput`、注入 `additionalContext`，或通过 `continue: false` 终止后续循环。
    **用途**　在写入前检查目标路径，拒绝覆盖生成文件，或把测试命令限定到当前包。
  - `PostToolUse`：工具成功执行后触发，按 `tool_name` 匹配并支持 `if` 预过滤；可向模型返回阻断性反馈、`additionalContext`、中止续跑（`continue: false`），或通过 `updatedMCPToolOutput` 替换 MCP 工具输出。
    **用途**　文件已经落盘，此时可对实际改动跑 lint，把行号和修复建议交给模型。阻断反馈无法撤销写入。
  - `PostToolUseFailure`：工具调用失败或报错后触发，按 `tool_name` 匹配并支持 `if` 预过滤；接收 `error` 与 `is_interrupt?`，可注入 `additionalContext` 或阻断反馈。
    **用途**　区分用户中断和命令报错。依赖缺失时提示安装步骤，用户主动中断时避免建议重试。
  - `PermissionRequest`：交互/无头/SDK 准备弹出权限请求时触发，按 `tool_name` 匹配并支持 `if` 预过滤；接收 `permission_suggestions?`，首个返回 `permissionRequestResult` 的 Hook 直接裁定 `allow`（可带 `updatedInput`/`updatedPermissions`）或 `deny`（可带 `message` 与 `interrupt: true` 中断回合）。
    **用途**　只把原本需要询问的操作交给审批服务，例如核对临时授权的目录和有效期，减少重复弹窗。
  - `PermissionDenied`：自动模式分类器拒绝工具调用时触发，按 `tool_name` 匹配；接收 `reason`，返回 `hookSpecificOutput.retry: true` 会注入元消息提示模型可重试。
    **用途**　记录自动分类误拒。外部前置条件修复后可提示模型重试，原调用仍被拒绝。 [`toolExecution.ts`](../../../references/claude-code/src/services/tools/toolExecution.ts#L1073-L1103)
- **会话、提示词与停止（7）**
  - `SessionStart`：会话启动、恢复、清空或压缩后触发，按 `source`（`startup|resume|clear|compact`）匹配；忽略阻断错误，收集 `additionalContext`、`initialUserMessage`、`watchPaths`，提供 `CLAUDE_ENV_FILE`（跳过 `http` 后端）。
    **用途**　恢复会话或压缩后重新注入分支和未完成事项，让下一次推理拿到最新状态。
  - `Setup`：通过 `--init`、`--init-only`、`--maintenance` 启动初始化或维护流程时触发，按 `trigger`（`init|maintenance`）匹配；收集 `additionalContext` 并提供 `CLAUDE_ENV_FILE`（跳过 `http` 后端）。
    **用途**　把耗时的依赖检查或索引重建放到显式初始化或维护流程，避免每次恢复会话都执行。
  - `UserPromptSubmit`：基础处理和斜杠命令解析后、发往模型前触发，无 Matcher。Exit 2 或 `decision: "block"` 中止本轮请求，快照中的警告仍包含原文。Exit 0 的 stdout 与 `additionalContext` 可注入上下文（每项上限 10,000 字符）。
    **用途**　在请求发出前拦下误贴的密钥，或根据工单号补充验收条件。
  - `Stop`：主线程回合完成且无待执行工具时触发（API 报错时不触发），无 Matcher；接收 `stop_hook_active` 与 `last_assistant_message?`，Exit 2 或阻断错误会以元消息反馈并迫使主循环继续执行。
    **用途**　等本轮改动齐备再跑整套测试。失败时反馈首个可修复错误，用 `stop_hook_active` 限制续跑。
  - `StopFailure`：回合因 API 错误结束时触发（替代 `Stop` 以防死循环重试），按 `error`（`rate_limit|authentication_failed|billing_error|invalid_request|server_error|max_output_tokens|unknown`）匹配；fire-and-forget 观测事件。
    **用途**　把限流和鉴权失败分开告警，避免将 API 故障当成任务完成去跑验收。
  - `SessionEnd`：会话退出、清空或恢复切换前触发，按 `reason`（`clear|resume|logout|prompt_input_exit|other|bypass_permissions_disabled`）匹配；使用更短超时（默认 1,500ms），执行后清空会话级 Hook。
    **用途**　退出时释放会话锁，切换时写交接记录。短超时内只做有界清理。
  - `Notification`：权限提示、空闲提示、认证成功或 MCP Elicitation 通知发出时触发，按 `notification_type` 匹配；纯观测/外部副作用通知。
    **用途**　只把需要人处理的权限等待或 MCP 提问转成桌面提醒。
- **多代理与任务协作（5）**
  - `SubagentStart`：派生子代理启动前触发，按 `agent_type` 匹配；可将 `additionalContext` 注入子代理的初始消息列表。
    **用途**　只给审查子代理注入检查清单，节省主会话和其他子代理的上下文。
  - `SubagentStop`：子代理回合结束时触发，按 `agent_type` 匹配；接收 `stop_hook_active`、`agent_id`、`agent_transcript_path`、`agent_type`、`last_assistant_message?`，阻断错误会迫使子代理继续执行（Agent frontmatter 中的 `Stop` 自动映射为此事件）。
    **用途**　在结果交回父代理前检查报告是否包含文件位置和证据，有遗漏时让该子代理补齐。
  - `TeammateIdle`：团队协作模式下的 teammate 准备进入空闲时（在 `Stop` 通过后）触发，无 Matcher；接收 `teammate_name`、`team_name`，阻断错误会让 teammate 继续工作。
    **用途**　检查队友是否已发送交接说明，缺失时让该队友先完成交接。
  - `TaskCreated`：创建任务后立即触发，无 Matcher；若任一 Hook 返回阻断错误，会删除刚创建的任务并抛错。
    **用途**　任务已有标识，可核对是否与现有工单重复，阻止重复任务留在队列。
  - `TaskCompleted`：任务被标记为 `completed` 或 teammate 停止检查未完成任务时触发，无 Matcher；阻断错误会拒绝标记完成或迫使继续执行。
    **用途**　逐任务核对验收证据，例如要求关联测试报告，防止只凭回复就关闭任务。
- **压缩、MCP 交互与环境变化（10）**
  - `PreCompact`：手动或自动上下文压缩前触发，按 `trigger`（`manual|auto`）匹配；成功输出的 stdout 会拼接为 `newCustomInstructions`（注：核验源码的 `executePreCompactHooks` 未检查 `hasBlockingResult`，实际不阻断压缩）。
    **用途**　趁原始上下文还在，要求摘要保留失败用例、关键决策和下一步。
  - `PostCompact`：上下文压缩完成后触发，按 `trigger`（`manual|auto`）匹配；接收 `compact_summary`，仅用于观测与展示。
    **用途**　将实际生成的摘要与待办清单比对，记录漏项以改进下一次压缩指令。
  - `Elicitation`：MCP 服务器请求用户输入时触发，按 `mcp_server_name` 匹配；可自动回复 `accept` / `decline` / `cancel` 及 `content`，阻断则转为 `decline`。
    **用途**　对已知服务器的固定问题自动填写项目编号，遇到需要用户判断的请求则交给用户。
  - `ElicitationResult`：用户完成 MCP Elicitation 回复后触发，按 `mcp_server_name` 匹配；可改写 `action`/`content`，阻断则转为 `decline`。
    **用途**　在答复回传服务器前检查用户实际填入的字段，发现误填的敏感数据时拒绝发送。
  - `ConfigChange`：检测到设置文件或技能变更时触发，按 `source`（`user_settings|project_settings|local_settings|policy_settings|skills`）匹配；Exit 2 或 `decision: "block"` 阻止应用变更，但 `policy_settings` 强制不可阻断。
    **用途**　在新配置生效前检查项目是否放宽了权限。对强制策略变更只记录审计信息。
  - `InstructionsLoaded`：加载 `CLAUDE.md` 或 `.claude/rules/*.md` 时触发，按 `load_reason`（`session_start|nested_traversal|path_glob_match|include|compact`）匹配；fire-and-forget 观测事件，附带 `memory_type`、`globs?` 等元信息。
    **用途**　追踪某条规则为何只在访问特定子目录后出现，排查指令冲突。
  - `WorktreeCreate`：需要创建隔离工作树时触发，无 Matcher；替代内置 Git worktree 创建，首个成功非空 stdout（或 `hookSpecificOutput.worktreePath`）作为工作树目录路径返回。
    **用途**　在非 Git 仓库中分配隔离目录，把真实路径交给代理使用。
  - `WorktreeRemove`：清理隔离工作树时触发，无 Matcher；接收 `worktree_path`，替代或自定义工作树清理逻辑。
    **用途**　根据创建时登记的路径回收对应的临时工作区和关联资源。
  - `CwdChanged`：Shell 工作目录变更时触发，无 Matcher；清空旧目录环境文件、提供 `CLAUDE_ENV_FILE`、失效会话环境缓存、更新 `FileChanged` 的动态 `watchPaths` 并呈现 `systemMessage`。
    **用途**　在单仓多包项目中随目录切换虚拟环境，并更新该包依赖的监听文件。
  - `FileChanged`：由 `chokidar` 监听到匹配文件 `change|add|unlink` 时触发，按 `basename(file_path)` 匹配（Matcher 同时声明静态监听文件名）；提供 `CLAUDE_ENV_FILE`、刷新环境缓存并可动态替换 `watchPaths`。
    **用途**　目录未变但版本文件被修改时重新选择运行时，例如更新 `.nvmrc` 后刷新 Node 环境。
- **非 `HOOK_EVENTS` 关联入口（3）**
  - `StatusLine`：顶级配置 `settings.statusLine` 的命令 Hook（默认 5s 超时），用于生成底部状态栏文本。
    **用途**　常驻展示分支名和剩余上下文，减少查询状态的交互。
  - `FileSuggestion`：顶级配置 `settings.fileSuggestion` 的命令 Hook（默认 5s 超时），用于自定义文件补全候选。
    **用途**　从项目索引生成候选，优先展示源文件并过滤构建产物。
  - `PostSamplingHook`：仅内部使用的模型采样后 fire-and-forget 回调（[postSamplingHooks.ts](../../../references/claude-code/src/utils/hooks/postSamplingHooks.ts)），不暴露到 `settings.json`，供 SessionMemory、MagicDocs 与 SkillImprovement 使用。
    **用途**　利用刚生成的回复更新会话记忆，避免在工具级回调里反复处理不完整的回答。

#### 六种执行后端与特色协议
定义于 [schemas/hooks.ts](../../../references/claude-code/src/schemas/hooks.ts) 与 [types/hooks.ts](../../../references/claude-code/src/types/hooks.ts)：
1. **`command`**（默认 600s，`SessionEnd` 默认 1.5s）：支持 `bash` / `powershell`，支持 `if` 权限规则表达式在**起进程前预过滤**（如 `"if": "Bash(git *)"`，仅限 4 个工具事件），支持 `once: true`（Skill Hook 首次成功后自删）、`async: true`、首行 `{"async": true}`、`asyncRewake: true`，并在 `SessionStart` / `Setup` / `CwdChanged` / `FileChanged` 提供 `CLAUDE_ENV_FILE` 自动写入后续 Bash 环境。
2. **`prompt`**（默认 30s，[execPromptHook.ts](../../../references/claude-code/src/utils/hooks/execPromptHook.ts)）：单轮小模型结构化 JSON 输出 `{ ok: boolean, reason?: string }`，`ok: false` 直接阻断。仅在 REPL 主循环路径可用。
3. **`agent`**（默认 60s，[execAgentHook.ts](../../../references/claude-code/src/utils/hooks/execAgentHook.ts)）：多轮子代理验证器（最多 50 轮，`dontAsk` 模式，附带只读 transcript 规则，禁止嵌套派生子代理），通过 `SyntheticOutputTool` 强制返回 `{ ok, reason? }`。
4. **`http`**（默认 600s，[execHttpHook.ts](../../../references/claude-code/src/utils/hooks/execHttpHook.ts)）：`POST` JSON，禁止重定向，Header 环境变量受 `hook.allowedEnvVars ∩ policy.httpHookAllowedEnvVars` 交集限制并防 CRLF 注入，且在 `SessionStart`/`Setup` 上跳过。
5. **`callback`**（SDK / 内部回调）与 **`function`**（会话内同步/异步布尔谓词，默认 5s，[sessionHooks.ts](../../../references/claude-code/src/utils/hooks/sessionHooks.ts)）。
6. **双向交互（`HOOK_PROMPTS`）**：在 `PreToolUse` / `UserPromptSubmit` 中保持 stdin 打开，允许 Hook 脚本输出 `{ prompt, message, options }` 请求宿主弹窗并从 stdin 读回用户选项。

#### 安全与信任边界
- **工作区信任**：交互模式下未接受信任弹窗前，集中拦截所有 Hook 执行（`shouldSkipHookDueToTrust`）；`-p`/SDK 非交互模式隐式信任；`--bare` / `CLAUDE_CODE_SIMPLE=1` 跳过全部 Hook。
- **策略层级**：非托管 `disableAllHooks: true` 无法关闭托管 Hook；`policySettings.disableAllHooks: true` 才关闭全部；`allowManagedHooksOnly: true` 仅放行托管 Hook 与 SDK 回调；`strictPluginOnlyCustomization` 封锁本地 settings Hook 且限制 frontmatter 来源。
- **HTTP SSRF 与沙箱代理**：[ssrfGuard.ts](../../../references/claude-code/src/utils/hooks/ssrfGuard.ts) 在连接时通过自定义 DNS `lookup` 拦截私网/云元数据地址（允许回环 `127.0.0.0/8`、`::1`）；启用 Sandbox 时走本地网络代理执行域名白名单。命令 Hook 本身不跑在 BashTool 沙箱内，开启 `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` 时剥离 21 类凭据变量（[subprocessEnv.ts](../../../references/claude-code/src/utils/subprocessEnv.ts)）。

---

### 4.2 Codex

Codex 的 Hook 引擎独立封装在 `codex-rs/hooks` crate 中，设计重点是**强 Schema 契约、跨层配置融合、MCP 工具后端以及极其严格的逐 Hook/插件完整性信任验证**。

#### 架构与加载管线
- **模块划分**：`codex-rs/protocol/src/hooks.rs`（线协议）、`codex-rs/config/src/hook_config.rs`（JSON/TOML 配置）、`codex-rs/hooks/src/`（发现、匹配、并行调度、执行器、输出解析、溢出落盘、插件指纹验证）、`codex-rs/core/src/hook_runtime.rs`（会话/回合接入、OTEL 指标与记忆污染标记）。
- **Feature 开关**：`Feature::CodexHooks`（配置键 `hooks`，旧别名 `codex_hooks`），已为 `Stage::Stable` 且默认开启（[features/src/lib.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/features/src/lib.rs)）。关闭时仍保留内部白名单 `builtin` 插件 Hook。
- **分层发现与去重策略**：按 `Managed Requirements` → 启用的 `ConfigLayerStack`（`PackagedDefaults` → `Mdm` → `System` → `EnterpriseManaged` → `User` → `Project` → `SessionFlags` → `LegacyManaged`）→ 启用插件 → 运行时动态覆盖（远端 `Environment` Hook 与 `ExecutorScoped` 清理 Hook）顺序追加，**普通 Hook 不做去重**（全部执行，[discovery.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/discovery.rs)、[dispatcher.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/dispatcher.rs)）。每层可写 `hooks.json` 或 `config.toml` 的 `[hooks]`（同时非空时两者都加载并发出警告）；链接 Git Worktree 会把项目 Hook 目录重定向回**主工作树根的 `.codex/`**（[config/src/loader/mod.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/config/src/loader/mod.rs)）。

#### 事件触发时机全景图

```mermaid
flowchart TD
    cx_boot(["启动：逐 Hook SHA-256 审批<br/>与插件目录树完整性校验"]) --> cx_ss{"SessionStart ⛔✏️<br/>(startup / resume / clear / compact / fork)"}
    cx_ss -- "continue: false" --> cx_abort(["中止当前回合"])
    cx_ss -- "放行 + developer 上下文" --> cx_ups{"UserPromptSubmit ⛔✏️<br/>(初始输入或中途 steering 落盘前)"}
    cx_ups -- "block / Exit 2 / continue: false" --> cx_abort

    subgraph cx_turn ["回合主循环（Turn）"]
        cx_pmr["PreModelRequest 👁<br/>(每次 sampling / compaction 尝试前)"]
        cx_pmr --> cx_llm["LLM 调用"]
        cx_llm --> cx_postmr["PostModelRequest 👁<br/>(完成/失败/取消；MCP 可计预算)"]
        cx_int["Interrupt 👁<br/>(仅根会话，1s–3s)"]
        cx_stop{"Stop ⛔<br/>(根会话收敛门禁)"}
        cx_aa["AfterAgent 👁<br/>(传统 notify，异步 fire-and-forget)"]
        cx_done["立即停止（压制 AfterAgent）"]

        subgraph cx_tool ["单次工具调用（Tool Call）"]
            cx_ptu{"PreToolUse ⛔✏️<br/>(deny 或 allow + updatedInput；禁改环境选择器)"}
            cx_ptu -- "deny / Exit 2" --> cx_rej["拒绝执行并反馈模型"]
            cx_ptu -- "放行 / 已改参" --> cx_need{"是否需要审批？"}
            cx_need -- "是" --> cx_pr{"PermissionRequest ⛔<br/>(在 Guardian / 人工弹窗之前；任意 Deny 胜出)"}
            cx_pr -- "deny / Exit 2" --> cx_rej
            cx_pr -- "未决" --> cx_guard["Guardian 自动审查 / 人工审批"]
            cx_guard -- "拒绝" --> cx_rej
            cx_guard -- "放行" --> cx_exec["执行工具"]
            cx_pr -- "allow (非 Environment 且非 needs_verdict)" --> cx_exec
            cx_need -- "否" --> cx_exec
            cx_exec -- "成功" --> cx_post["PostToolUse ⛔✏️<br/>(可替换反馈；失败不触发)"]
            cx_exec -- "失败" --> cx_err["直接返回工具错误（跳过 PostToolUse）"]
        end

        cx_postmr -- "用户中断 (TurnAbortReason::Interrupted)" --> cx_int
        cx_postmr -- "产生工具调用" --> cx_ptu
        cx_rej --> cx_pmr
        cx_post --> cx_pmr
        cx_err --> cx_pmr

        cx_postmr -- "无后续工具调用" --> cx_stop
        cx_stop -- "block / Exit 2 (置 stop_hook_active=true)" --> cx_pmr
        cx_stop -- "放行且非 continue: false" --> cx_aa
        cx_stop -- "continue: false" --> cx_done
    end

    cx_ups -- "放行 + 附加消息" --> cx_pmr
    cx_aa --> cx_se(["SessionEnd 👁<br/>(根会话关闭 MCP/exec 后清理，不支持 mcp_tool)"])
    cx_done --> cx_se
    cx_int --> cx_se

    subgraph cx_side ["旁路 / 按需事件（非主干固定顺序）"]
        direction TB
        cx_s1["压缩：PreCompact ⛔ → (Pre/PostModelRequest) → PostCompact ⛔ → 回合内自动压缩后补发 SessionStart(compact)"]
        cx_s2["子代理：SubagentStart ✏️ (跳过内部系统子代理) → (子代理独立循环) → SubagentStop ⛔"]
    end
```

#### 14 个标准事件语义（及传统 `AfterAgent`/`notify`）
定义于 [codex-rs/hooks/src/lib.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/lib.rs)，其中 9 个事件支持 Matcher（工具匹配内置别名映射：`exec_command` → `Bash`，`apply_patch` 附加 `Write`/`Edit`，`spawn_agent` 附加 `Agent`，MCP 工具为 `mcp__<server>__<tool>`，[hook_names.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/core/src/tools/hook_names.rs)），其余 5 个忽略 Matcher：

- **会话与子代理启动/结束（4）**
  - `SessionStart`（支持 Matcher，匹配 `source`：`startup|resume|clear|compact|fork`）：根会话回合开始及回合内自动压缩后触发；可将 `additionalContext`、纯文本 stdout 或同步 MCP 加密块 `EncryptedContent` 写入 `developer` 上下文消息，返回 `continue: false` 会中止当前回合。
    **用途**　首次启动时载入项目约定，分叉或压缩后按需恢复长期记忆，避免每条输入重复查询。
  - `SubagentStart`（支持 Matcher，匹配 `agent_type`）：`ThreadSpawn` 子代理或托管 worker 启动/分叉时触发（内部系统子代理跳过）；可将 `additionalContext` 或纯文本 stdout 注入子代理会话，忽略 `continue: false`。
    **用途**　按角色给测试 worker 补充验收范围，避免把同一份指令发给所有子线程。
  - `SessionEnd`（支持 Matcher，匹配 `reason`，当前固定 `"other"`）：仅根会话在 MCP/exec 关闭后的清理阶段触发（先刷盘 rollout），不支持 `mcp_tool` 后端，超时默认 1s 上限 3s；纯清理观测，忽略 stdout。
    **用途**　用刷盘后的轨迹路径登记归档任务，此时 MCP 已关闭，适合让本地命令快速收尾。
  - `Interrupt`（忽略 Matcher）：仅根会话回合被 `TurnAbortReason::Interrupted` 中断时触发（先刷盘 rollout），超时默认 1s 上限 3s；观测用途，JSON 仅允许返回 `systemMessage`。
    **用途**　用户打断时释放本轮占用的浏览器资源，同时保留会话供下一轮继续使用。
- **用户输入与模型请求（3）**
  - `UserPromptSubmit`（忽略 Matcher）：每条用户初始输入或中途 steering 输入落盘前触发；`decision: "block"`、Exit 2 + stderr 或 `continue: false` 会阻止记录与发送该提示词，纯文本 stdout 或 `additionalContext` 作为 `developer` 上下文附加。
    **用途**　同一套检查覆盖首条输入和临时追加的指令，避免敏感内容先进入会话记录。
  - `PreModelRequest`（忽略 Matcher）：每次发起模型请求尝试前触发（覆盖 `sampling`、`foreground_compaction`、`background_compaction`）；纯观测，不可阻断（配置 `onFailure: "block"` 会在发现期被拒）。
    **用途**　用 `request_id` 和 `attempt_number` 标记每次尝试的开始，分开统计普通生成和压缩请求的重试次数。
  - `PostModelRequest`（忽略 Matcher）：每次模型请求完成、失败或取消后触发，接收 `status`、`error`、`token_usage`、`response_id`；不可阻断，但同步 MCP Hook 可通过 `structuredContent.extra_codex_rollout_budget_units` 累加预算消耗。
    **用途**　与请求前的记录配对，统计延迟、失败率和已知用量。取消时 `token_usage` 可为空，应标为未知。
- **工具与审批（3）**
  - `PreToolUse`（支持 Matcher，匹配规范 `tool_name` 及别名）：每次函数/MCP/exec/patch 工具执行前触发（也支持仅同步控制型 Hook 的 `review_only` 审计模式）；`permissionDecision: "deny"`、旧 `decision: "block"` 或 Exit 2 + stderr 阻断调用，`permissionDecision: "allow"` + `updatedInput` 改写参数（不可改 `environment_id`/`server`；单独 `allow`/`ask` 不支持并报错），另支持 `additionalContext`，禁止 `continue: false`。
    **用途**　在命令执行前收窄参数，例如给裸 `pytest` 追加 `-q`，保留原执行环境和后续审批。
  - `PermissionRequest`（支持 Matcher，匹配规范 `tool_name` 及别名）：在 Guardian 自动审查或人工审批弹窗**之前**触发；`decision.behavior: "allow"` 直接放行（除非 `needs_verdict` 为真或来源为 `Environment` Hook），`behavior: "deny"` 或 Exit 2 + stderr 立即拒绝（任一 `Deny` 胜出）。
    **用途**　把已进入审批流程的请求交给组织规则判断，例如直接拒绝越出许可目录的写入。
  - `PostToolUse`（支持 Matcher，匹配规范 `tool_name` 及别名）：**仅在工具成功执行后**触发；`decision: "block"` 或 Exit 2 + stderr 拒绝并替换发给模型的工具结果，`continue: false` 以反馈对象替换模型可见输出，支持 `additionalContext`（不支持 `updatedMCPToolOutput`）。
    **用途**　补丁成功后检查受影响的文件，向模型反馈诊断。此时不能回滚补丁，也不能靠该事件统计工具失败。
- **压缩与回合停止（4 + 1 传统）**
  - `PreCompact`（支持 Matcher，匹配 `trigger`：`manual|auto`）：上下文压缩执行前触发；返回 `continue: false` 会中止压缩与回合。
    **用途**　需要保留原始轨迹时先做检查点，保存失败可中止本轮，避免继续压缩。
  - `PostCompact`（支持 Matcher，匹配 `trigger`：`manual|auto`）：上下文压缩成功后触发；返回 `continue: false` 会中止回合。
    **用途**　压缩成功后使依赖旧上下文的外部缓存失效。若要补回说明，可用来源为 `compact` 的 `SessionStart`。
  - `Stop`（忽略 Matcher）：根会话模型完成回合且无工具后续调用时触发（记忆整合线程仅跑策略/执行器 Hook）；`decision: "block"` + `reason` 或 Exit 2 + stderr 注入续跑提示并置 `stop_hook_active = true` 继续循环，`continue: false` 强制立即停止并压制传统 `notify`。
    **用途**　在准备交付时核对构建结果，失败用 `block` 要求修复。需要立即停机才用 `continue: false`。
  - `SubagentStop`（支持 Matcher，匹配 `agent_type`）：`ThreadSpawn` 子代理或托管 worker 完成回合时触发，附带 `agent_id`、`agent_type`、`agent_transcript_path`；支持与 `Stop` 相同的续跑阻断与强制停止语义。
    **用途**　在 worker 结束前检查格式或证据，缺项时由该 worker 补交，避免父线程重新调查。
  - `AfterAgent`（传统 `notify = [...]` 配置，无 Matcher）：在 `Stop` 之后异步 fire-and-forget 启动（若 `Stop` 返回 `should_stop: true` 则跳过），以命令行末尾 JSON 参数传递回合完成通知（[legacy_notify.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/legacy_notify.rs)）。
    **用途**　在停止检查通过后发送桌面完成提醒，避免每次要求返工都通知用户。

#### 执行后端与并发解析模型
- **两类受支持后端**：
  - `command`：支持跨平台 `commandWindows` 覆盖、Unix 新会话进程组清理、Windows `JobObject` + PowerShell 退出码保留包装（防止 exit `2` 被吞为 `1`）、默认 600s 超时（`SessionEnd`/`Interrupt` 默认 1s 上限 3s）。
  - `mcp_tool`（除 `SessionEnd` 外全事件可用，[mcp_runner.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/mcp_runner.rs)）：支持 `${field.nested}` 参数模板替换（纯占位符保持原 JSON 类型），文本输出复用命令解析器；在同步 `SessionStart` 中还支持加密内容块 `EncryptedContent`（上限 40,000 字节）。
  - `prompt` 与 `agent` 仅做反序列化兼容，发现阶段报错拒绝；无 `http` 后端。
- **并发与输出解析**：同步 Hook 通过 `FuturesUnordered` 并行执行，再按 `configured_order` 归并（`PreToolUse` 的 `updatedInput` 取最后完成者；`PermissionRequest` 任意 `Deny` 立即胜出）；全部 24 份输入/输出 Draft-07 Schema 严格校验且 `deny_unknown_fields`（[schema.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/schema.rs)）。支持 `onFailure: "block"` 显式切换 Fail-Closed，以及超过 `additionalContextLimit`（默认 2,500 tokens）时自动落盘截断（[output_spill.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/output_spill.rs)）。

#### 安全与信任边界
- **逐 Hook 哈希审批**：所有非托管、非内置 Hook 均按规范化 TOML 计算 SHA-256，持久化在用户级 `[hooks.state."<key>"]`（仅从 `User` 与 `SessionFlags` 层读取，项目与插件层无法自批准，[config_rules.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/config_rules.rs)）。未审批（`Untrusted`）或内容变更（`Modified`）的 Hook 运行时跳过，自动化场景需显式传 `--dangerously-bypass-hook-trust`。
- **插件包运行时完整性校验**：插件 Hook 除声明哈希外，**每次执行时**都实时计算整个插件根目录的 SHA-256 树哈希（`codex-plugin-bundle-v1`，拒绝符号链接与特殊文件，[plugin_trust.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/plugin_trust.rs)、[plugin_fingerprint.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/plugin_fingerprint.rs)）。
- **未信任项目与企业策略**：未信任目录的 `ConfigLayerEntry` 被禁用，其 `.codex/hooks.json` 自动忽略；`requirements.toml` 中的 `allow_managed_hooks_only = true` 封锁所有非托管 Hook，且 `Required` 托管 Hook 任何加载错误都会在启动时 Fail-Closed。
- **环境变量清理**：子进程先 `env_clear()` 再重放快照，严格剥离 `NON_INHERITABLE_ENV_VARS`（含 exec-server、Guardian API Key、SPIFFE/OIDC 凭据等，[command_runner.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/command_runner.rs)）。

---

### 4.3 Grok Build

Grok Build 在 `xai-grok-hooks` 中构建了高度贴近 Claude Code 与 Cursor 生态的声明式系统，同时在**系统级安全隔离（`bwrap` + `seccomp` + SSRF）、模型视角输出替换以及 ACP 嵌入协议**上做得非常扎实。

#### 架构与加载管线
- **多源权威去重**：由 `assemble_hooks`（[discovery.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/discovery.rs)）按顺序聚合：分层 TOML（`SystemManaged=7 > Requirements=6 > SignedRequirements=5 > Managed=4 > UserRequirements=3 > User=2`）、全局文件（`$GROK_HOME/hooks/*.json`、`$GROK_HOME/hooks-paths`、兼容 `~/.claude/settings*.json` 与 `~/.cursor/hooks.json`）、受信任仓库项目文件（`<git-root>/.grok/hooks`、`.claude/settings*.json`、`.cursor/hooks.json`），随后叠加插件 Hook 与 Subagent frontmatter Hook。
- **去重键**：`(canonical_event, command_raw, url_raw, configured_matcher)`，冲突时高权威等级胜出，同级先声明者胜出。
- **双向别名兼容**：事件键同时支持 `snake_case`、`PascalCase`、`camelCase` 以及 Cursor 事件名（如 `beforeSubmitPrompt`、`beforeShellExecution`、`afterFileEdit`）；工具 Matcher 通过 [claude_alias.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-tools/src/types/claude_alias.rs) 自动做 Claude ⇄ Grok 工具名双向扩展（如 `Bash` ⇄ `run_terminal_command`，`Edit`/`Write` ⇄ `search_replace`/`hashline_edit`）。

#### 事件触发时机全景图

```mermaid
flowchart TD
    gb_boot(["会话新建（trusted_folders 校验）"]) --> gb_ss["SessionStart 👁<br/>(spawn_local 后台异步，不阻塞 session/new)"]
    gb_boot --> gb_ups{"UserPromptSubmit ⛔<br/>(兼容 beforeSubmitPrompt；合成/子代理仅观测)"}
    gb_ups -- "人类主会话 block / Exit 2" --> gb_drop(["拒绝提示词且不入历史，暂停排队输入"])

    subgraph gb_turn ["回合主循环（Turn）"]
        gb_llm["LLM 推理"]
        gb_stop{"Stop ⛔<br/>(单回合最多续跑 8 次)"}
        gb_sf["StopFailure 👁<br/>(异步 FIFO TurnEndQueue)"]
        gb_sc["StopCancelled 👁<br/>(异步 FIFO TurnEndQueue)"]

        subgraph gb_tool ["单次工具调用（Tool Call）"]
            gb_ptu{"PreToolUse ⛔✏️<br/>(首拒短路 / ask / updatedInput 校验失败 Fail-Closed)"}
            gb_ptu -- "deny / Exit 2 / 校验失败" --> gb_rej["阻断调用"]
            gb_ptu -- "放行 / ask (强制确认)" --> gb_pm{"Plan 编辑门禁 +<br/>PermissionManager"}
            gb_pm -- "PolicyDeny / 用户 Reject" --> gb_pd["PermissionDenied 👁<br/>(Cancelled 不触发)"]
            gb_pm -- "放行" --> gb_exec["执行工具"]
            gb_exec -- "Ok 且非 MCP 错误<br/>(含非零退出内置 Shell)" --> gb_post["PostToolUse ⛔✏️<br/>(updatedToolOutput 仅改模型视图)"]
            gb_exec -- "MCP 错误或硬 Err" --> gb_postf["PostToolUseFailure ✏️<br/>(仅递送 additionalContext)"]
        end

        gb_llm -- "产生工具调用" --> gb_ptu
        gb_rej --> gb_llm
        gb_pd --> gb_llm
        gb_post --> gb_llm
        gb_postf --> gb_llm

        gb_llm -- "正常完成（三者互斥）" --> gb_stop
        gb_stop -- "block / Exit 2 / additionalContext" --> gb_llm
        gb_llm -- "API 报错" --> gb_sf
        gb_llm -- "中断 / 拒权 / 达上限" --> gb_sc
    end

    gb_ups -- "放行" --> gb_llm
    gb_stop -- "放行 / continue: false" --> gb_end_prep["会话关闭时等待未完成的 SessionStart<br/>→ SessionEnd 👁（默认 1.5s，上限 60s）"]
    gb_sf --> gb_end_prep
    gb_sc --> gb_end_prep
    gb_end_prep --> gb_se(["主会话补发 Stop 👁<br/>(shutdown / channel_closed)"])

    subgraph gb_side ["旁路 / 按需事件（非主干固定顺序）"]
        direction TB
        gb_s1["压缩：PreCompact 👁 → PostCompact 👁 (manual / auto)"]
        gb_s2["子代理：SubagentStart 👁 → (子代理独立循环) → SubagentStop ⛔ (同样受 8 次续跑上限)"]
        gb_s3["通知：Notification 👁 (permission_prompt / agent_error / idle_prompt) · Pager 独立通知 Hook"]
    end
```

#### 15 个规范事件语义
定义于 [xai-grok-hooks/src/event.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/event.rs)，除 `UserPromptSubmit` 与 `Stop` 忽略 Matcher 外，其余 13 个事件均支持 Matcher：

- **会话与输入（3）**
  - `SessionStart`（匹配 `source`，历史为空时用 `new`，否则用 `load`）：主会话启动时在独立 `spawn_local` 后台任务中触发（不阻塞 `session/new`，子代理不触发）；`Observe` 门型，仅用于审计/初始化副作用（可展示 `systemMessage`）。
    **用途**　异步记录会话起点和工作目录。首轮不会等它完成，因此不能依赖它先准备好运行环境。
  - `UserPromptSubmit`（忽略 Matcher；兼容别名 `beforeSubmitPrompt`）：用户提示词提交时触发（`ModelAuthoredUntrusted` 跳过）；**仅对人类主会话输入生效阻断**（`decision: "block"` 或 Exit 2 拒绝且不入历史、暂停排队输入），合成唤醒回合与子代理仅观测，不消费 `additionalContext`。
    **用途**　在人类输入写入历史前拦截误贴内容，向提交者解释原因。合成唤醒不能依靠这里阻断。
  - `SessionEnd`（匹配 `reason`，如 `shutdown` / `channel_closed`）：会话销毁前在合入未完成的 `SessionStart` 后触发，默认预算 1.5s（上限 60s）；`Observe` 门型，纯清理与日志。
    **用途**　对照启动记录补写关闭原因，区分正常关机和客户端断连。
- **工具执行与权限（4）**
  - `PreToolUse`（匹配解析后的目标 `tool_name`；兼容别名 `beforeShellExecution`/`beforeMCPExecution`/`beforeReadFile`）：在 Plan 模式编辑门禁与 `PermissionManager` 之前触发（若 MCP 参数强转改动输入会重跑）；`Tool` 门型，支持 `allow` / `deny`（首拒短路）/ `ask`（强制进入人工确认并跳过自动放行）/ `defer`、`updatedInput`（校验失败 Fail-Closed，禁止偷换目标工具名）以及 `additionalContext`（工具执行后以转义 `<system-reminder>` 递送）。
    **用途**　对高成本命令要求人工确认。参数强转可能导致重复检查，计数和告警要去重。
  - `PermissionDenied`（匹配 `tool_name`）：权限管理器返回 `PolicyDeny` 或用户 `Reject` 时触发（取消 `Cancelled` 不触发）；`Observe` 门型，用于审计或告警。
    **用途**　比较策略拒绝与用户拒绝的频率，定位规则过严或提示不清的问题。
  - `PostToolUse`（匹配 `tool_name`；兼容别名 `afterShellExecution`/`afterMCPExecution`/`afterFileEdit` 等）：工具返回 `Ok` 且非 MCP 错误时触发（含非零退出码的内置 Shell）；`PostTool` 门型，支持 `decision: "block"` / Exit 2 反馈、`additionalContext`，以及 `updatedToolOutput` / `updatedMCPToolOutput`（**仅替换送给模型的文本视图**，终端回滚区、会话记录与遥测保留真实输出，[post_tool_use_delivery.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/post_tool_use_delivery.rs)）。
    **用途**　提取测试日志里的失败行给模型。内置 Shell 非零退出也走这里，原始日志仍需单独保护。
  - `PostToolUseFailure`（匹配 `tool_name`）：工具返回 MCP 错误或硬分发错误 `Err` 时触发；上下文专用，仅递送 `additionalContext`，忽略阻断与输出替换。
    **用途**　MCP 服务不可用时补充可选的本地工具或恢复步骤，避免模型反复调用同一失败服务。
- **回合结束、子代理、通知与压缩（8）**
  - `Stop`（忽略 Matcher）：主会话正常完成回合时触发（与 `StopFailure`/`StopCancelled` 互斥）；`Stop` 门型，支持 `decision: "block"` / Exit 2 / `additionalContext` 触发续跑（单回合硬上限 `MAX_STOP_HOOK_CONTINUATIONS_PER_TURN = 8`，[stop_gate.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/stop_gate.rs)），`continue: false` 强制立即停止；会话关闭时也会以 `reason: "shutdown"|"channel_closed"` 仅观测方式补发一次（5s 预算）。
    **用途**　只在正常结束时运行构建验收，过滤关闭时补发的通知，避免多跑一次构建。
  - `StopFailure`（匹配 `error`：`rate_limit|authentication_failed|invalid_request|server_error|max_output_tokens|unknown`）：回合因 API 错误结束时通过异步 FIFO `TurnEndQueue` 触发；`Observe` 门型。
    **用途**　按错误类型统计 API 故障，把鉴权错误转给配置维护者。
  - `StopCancelled`（匹配 `reason`：`user_interrupt|permission_rejected|permission_cancelled|max_turns|no_progress|unknown`）：回合被中断、拒权或触达上限结束时通过 `TurnEndQueue` 异步触发（覆盖发送、销毁与子代理继承中断被抑制）；`Observe` 门型。
    **用途**　区分用户叫停和运行时无进展，单独统计卡住的回合，避免给主动取消的任务发成功通知。
  - `Notification`（匹配 `notification_type`：`permission_prompt|agent_error|idle_prompt`）：出现权限等待、重试耗尽报错或回合后空闲约 1 分钟时触发（排除 Hook 自身产生的更新以防递归）；`Observe` 门型。
    **用途**　权限等待时立即提醒操作者，空闲提示则可合并，减少长任务的打扰。
  - `SubagentStart`（匹配 `subagent_type`）：子代理启动更新到达时触发；`Observe` 门型。
    **用途**　按子代理 ID 创建进度条或计时记录，便于追踪并行任务。此处不能注入子代理指令。
  - `SubagentStop`（匹配 `subagent_type`；折叠旧别名 `SubagentEnd`）：子代理回合完成时触发（Agent frontmatter 中的 `Stop` 自动映射为此事件）；`Stop` 门型，支持续跑阻断（同样受 8 次上限约束）或 `continue: false` 强制停止。
    **用途**　检查子代理最后的答复是否覆盖分配的问题，必要时要求它在上限内再查一次。
  - `PreCompact`（匹配 `source`：`manual|auto`）：对话压缩前触发；`Observe` 门型。
    **用途**　按手动或自动来源记录压缩起点，用于分析上下文压力。
  - `PostCompact`（匹配 `source`：`manual|auto`）：对话压缩后触发；`Observe` 门型。
    **用途**　将完成记录与压缩起点配对估算耗时。载荷只有来源，不能从中读取或替换摘要。

#### 执行后端与配套机制
- **两大用户后端 + 两类配套机制**：
  1. `command`（[runner/command.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/runner/command.rs)）：含 Shell 元字符时先做未解析环境变量预检再交由 Shell 执行，否则按相对 `source_dir` 直接 `exec`；独立进程组退出/超时强杀整棵进程树。
  2. `http`（[runner/http.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/runner/http.rs)）：仅限 HTTPS、禁止重定向、SSRF 私网拦截，请求体采用 camelCase + Claude snake_case 双字段兼容信封（`hookEventName: "pre_tool_use"` 与 `hook_event_name: "PreToolUse"` 并存）。
  3. **ACP 客户端 Hook**（[acp_session/hooks.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session/hooks.rs)）：嵌入方通过 `session/new` `_meta["x.ai/hooks"]` 注册，Gate 事件并行反向 RPC `x.ai/hooks/run`，Observe 事件发 `x.ai/hooks/event` 通知。
  4. **Pager 通知 Hook**：`[[ui.notifications.hooks]]` 独立通道（[notifications/hooks.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/src/notifications/hooks.rs)）。
     **用途**　通过 `GROK_EVENT`、`GROK_MESSAGE` 和可选的 `GROK_SESSION_ID` 调用本地桌面通知脚本，脚本输出不参与回合决策。

#### 纵深安全与防篡改
- **文件夹信任与插件隔离**：项目 Hook 依赖 `~/.grok/trusted_folders.toml`；插件 Agent frontmatter 中的内联 `hooks:` 被无条件忽略；`/hooks-add` 强制校验路径规范化后位于 `$GROK_HOME/` 内（防 CWE-427）。
- **托管策略**：`SignedRequirements` 在单次读取的精确字节上做服务端签名校验（防 TOCTOU）；`allow_managed_hooks_only` 为只紧不松的 `PolicyPin`。
- **Linux 沙箱写保护与禁网**：[hook_write_deny.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-sandbox/src/hook_write_deny.rs) 在 `bwrap` 中将 `$GROK_HOME/hooks/`、`hooks-paths` 及信任配置文件全部只读绑定（拒绝符号链接与硬链接、校验 `statvfs ST_RDONLY` + `seccomp` 拦截命名空间/挂载系统调用）；[child_net.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-sandbox/src/child_net.rs) 在限制联网模式下通过 `pre_exec` `seccomp` BPF 拦截 Hook 子进程的 `connect`/`bind`/`sendto`/`io_uring_*` 等网络调用。

---

### 4.4 Pi

Pi 将早期的独立 `hooks/` 与 `tools/` 合并为统一的 **Extensions** 体系，是进程内高表达力扩展流派的标杆实现。

#### 架构与核心管线
- **统一扩展模型**：每个扩展是一个导出默认工厂函数 `(pi: ExtensionAPI) => void | Promise<void>` 的 TS/JS 模块，通过 `jiti` 在进程内即时转译加载（编译二进制中通过 `jiti/static` 与虚拟模块表共享宿主依赖，无需用户手动构建，[loader.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/loader.ts)）。
- **事务性加载与全能力面**：工厂执行期间 `ExtensionAPI` 处于 `loading` 状态，注册动作暂存并在工厂成功返回后原子 `commit()`，抛错则 `discard()` 回滚。同一个扩展不仅可以通过 `pi.on(...)` 挂载事件 Hook，还能同时注册 LLM 工具、斜杠命令、快捷键、CLI 参数、自定义渲染器、Model Provider、虚拟模型、MCP 服务器以及跨扩展事件总线 `pi.events`（[types.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/types.ts)）。
- **发现与优先级**：CLI `-e` → `settings.json` `packages` → `settings.json` `extensions` → 自动扫描 `<cwd>/.pi/extensions/`（需信任）与 `~/.pi/agent/extensions/` → 4 个内置扩展（`builtin:llama.cpp`、`codemode`、`tool-search`、`mcp`，后三者 `replaceable: true` 可被同名用户扩展静默替代）→ SDK 内联工厂（[package-manager.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/package-manager.ts)、[resource-loader.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/resource-loader.ts)）。

#### 事件触发时机全景图

```mermaid
flowchart TD
    pi_p1(["第一阶段启动：仅加载全局 / CLI -e 扩展"]) --> pi_trust{"project_trust ⛔<br/>(首个 yes / no 胜出)"}
    pi_trust -- "trusted: yes" --> pi_p2["第二阶段：加载项目 .pi/extensions/"]
    pi_trust -- "trusted: no" --> pi_ss
    pi_p2 --> pi_ss["session_start 👁"]
    pi_ss --> pi_res["resources_discover ✏️<br/>(累加 skill / prompt / theme 路径)"]

    pi_res --> pi_in_type{"用户输入类型"}
    pi_in_type -- "直接 ! Shell 命令" --> pi_ub["user_bash ⛔✏️<br/>(抛错 Fail-Closed，可接管 operations/result)"]
    pi_in_type -- "普通提示词 / RPC / 扩展" --> pi_in{"input ⛔✏️<br/>(transform 链式改写 / handled 吞掉)"}
    pi_in -- "handled" --> pi_idle_wait(["吞掉输入，等待下次输入"])

    subgraph pi_run ["Agent 轮次（Agent Run）"]
        pi_bas["before_agent_start ✏️<br/>(注入 message / 覆写 systemPrompt)"] --> pi_as["agent_start 👁"]
        pi_ae["agent_end 👁"]
        pi_abs{"agent_before_settle ✏️<br/>(可追加条目并设 continue: true)"}
        pi_settled["agent_settled 👁<br/>(真正进入空闲态)"]

        subgraph pi_turn ["单回合（Turn）"]
            pi_ts["turn_start 👁"] --> pi_ctx["context ✏️ (不含 system)<br/>→ context_with_system ✏️"]
            pi_ctx --> pi_http["cache_warming_decision ✏️<br/>→ before_provider_headers ✏️<br/>→ before_provider_request ✏️"]
            pi_http --> pi_resp["after_provider_response 👁<br/>→ provider_stream_event 👁"]
            pi_resp --> pi_msg["message_start 👁 → message_update 👁<br/>→ message_end ✏️ (锁定 role)"]
            pi_te["turn_end ✏️<br/>(可行动边界：编辑草稿 entries 与 continue)"]

            subgraph pi_tool ["单次工具调用（Tool Call）"]
                pi_tes["tool_execution_start 👁"] --> pi_tc{"tool_call ⛔✏️<br/>(异常 Fail-Closed；可改 input / block / terminate)"}
                pi_tc -- "放行" --> pi_exec["执行工具 → tool_execution_update 👁"]
                pi_exec --> pi_tr["tool_result ✏️ (字段级链式合并)"]
                pi_tc -- "block" --> pi_tee
                pi_tr --> pi_tee["tool_execution_end 👁"]
            end

            pi_msg -- "含工具调用" --> pi_tes
            pi_tee --> pi_te
            pi_msg -- "无工具调用" --> pi_te
        end

        pi_as --> pi_ts
        pi_te -- "有工具结果或 continue: true" --> pi_ts
        pi_te -- "回合结束" --> pi_ae
        pi_ae -- "未被中断" --> pi_abs
        pi_abs -- "continue: true 续跑" --> pi_ts
        pi_ae -- "被中断 (aborted: true)" --> pi_settled
        pi_abs -- "放行" --> pi_settled
    end

    pi_in -- "continue / transform" --> pi_bas
    pi_settled -- "退出 / 重载 / 切换 / 分叉" --> pi_shut(["session_shutdown 👁<br/>(触发 invalidate 失效旧上下文)"])

    subgraph pi_side ["会话切换、压缩与 UI 旁路事件（41 事件其余部分）"]
        direction TB
        pi_s1["会话操作：session_before_switch ⛔ · session_before_fork ⛔ · session_before_tree ⛔✏️ → session_tree 👁 · session_info_changed 👁"]
        pi_s2["压缩：session_before_compact ⛔✏️ (可替换压缩实现) → session_compact 👁 / session_compact_failed 👁"]
        pi_s3["配置与交互：model_select 👁 · thinking_level_select 👁 · ui_prompt_start / ui_prompt_end 👁 · mcp_servers_change 👁"]
    end
```

#### 41 个事件语义与六种组合模式
`ExtensionRunner`（[runner.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/runner.ts)）按加载序与注册序**串行 `await`** 所有处理器，共支持 41 个 `ExtensionEvent`（[types.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/types.ts)），逐事件语义如下：

- **启动与资源事件（3）**
  - `project_trust`：两阶段启动决策工作区是否受信任时触发（仅接收精简 `ProjectTrustContext`）；首个返回 `trusted: "yes" | "no"` 的处理器胜出（可选 `remember: true` 持久化），`"undecided"` 继续下传。
    **用途**　在项目扩展加载前按已审核的目录清单判断信任，未知目录留给后续交互。
  - `resources_discover`：紧随 `session_start` 在启动或 `/reload` 时触发；累加所有处理器返回的 `skillPaths`、`promptPaths`、`themePaths`。
    **用途**　按当前项目加载团队共享的技能、提示模板和主题，重载即可更新。
  - `mcp_servers_change`：运行期动态注册或反注册 MCP 服务器后触发；纯通知事件。
    **用途**　服务器增删后刷新工具选择器，避免展示已经断开的服务。
- **会话生命周期事件（10）**
  - `session_start`：会话启动、重载、新建、恢复或分叉时触发（带 `reason` 与 `previousSessionFile?`）；纯通知事件。
    **用途**　从当前会话历史重建扩展的内存状态，分叉时避免沿用旧分支缓存。
  - `session_info_changed`：会话名称变更时触发；纯通知事件。
    **用途**　会话改名后同步更新终端标题和会话索引。
  - `session_before_switch`：切换到新会话或恢复旧会话前触发；首个返回 `{ cancel: true }` 短路取消切换。
    **用途**　离开当前会话前检查未提交的改动，允许用户取消切换并先处理改动。
  - `session_before_fork`：从某条历史节点分叉前触发；首个返回 `{ cancel: true }` 短路取消，也支持返回 `skipConversationRestore: true`。
    **用途**　在复制历史前检查分叉点是否合适，例如阻止从缺少必要前置步骤的节点分叉。
  - `session_before_compact`：手动、达阈值或溢出触发压缩前触发；首个 `{ cancel: true }` 短路取消，否则可返回自定义 `compaction: CompactionResult` 替代内置压缩（末者胜出）。
    **用途**　对照原始分支条目生成保留文件路径和失败测试的定制摘要。
  - `session_compact`：压缩完成后触发（标记 `fromExtension`）；纯通知事件。
    **用途**　根据已保存的摘要重建检索索引，按 `fromExtension` 区分内置和自定义策略。
  - `session_compact_failed`：压缩失败或中止时触发；纯通知事件。
    **用途**　在摘要没有生成时保留旧索引，提示用户区分取消和生成失败。
  - `session_shutdown`：退出、重载、切换或分叉销毁当前会话时触发；纯通知事件，用于清理资源。
    **用途**　切换或重载前关闭旧扩展的连接和定时器，避免重复订阅。
  - `session_before_tree`：会话树导航/分支切换前触发；首个 `{ cancel: true }` 短路取消，否则可返回自定义分支摘要 `summary`、`customInstructions` 或 `label`（末者胜出）。
    **用途**　在离开分支前提炼已尝试但无效的方案，让新分支少走弯路。
  - `session_tree`：会话树切换完成后触发（带新旧叶节点 ID）；纯通知事件。
    **用途**　按新叶节点恢复书签、进度和工具状态，避免串用旧分支数据。
- **用户输入与用户 Shell 事件（2）**
  - `input`：交互终端、RPC 或扩展提交输入时触发（附带 `source` 与 `streamingBehavior`）；返回 `{ action: "transform", text, images? }` 链式改写输入，返回 `{ action: "handled" }` 短路吞掉输入，`"continue"` 透传。
    **用途**　把工单简写展开成完整需求，或在本地处理状态查询，省去一次模型调用。
  - `user_bash`：用户直接通过 `!` 执行 Shell 命令时触发；首个返回有效 `{ operations }`（自定义执行后端如 SSH/VM）或 `{ result }` 胜出，**抛错或返回非法结构 Fail-Closed**，阻止回退到本地 Shell。
    **用途**　将用户手输的 `!` 命令送往远端开发机。模型发起的 Bash 调用要另在 `tool_call` 处理。 [`runner.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/runner.ts#L1282-L1310)
- **Agent、回合与边界事件（7）**
  - `before_agent_start`：每次用户消息或自定义消息启动 Agent 轮次前触发；可累积注入 `message`、原地修改 `systemPromptOptions`，或返回 `systemPrompt` 覆盖系统提示词（末者胜出）。
    **用途**　按本次任务装配专用规则，例如审查请求只附加审查清单。
  - `agent_start`：Agent 轮次开始时触发；纯通知事件。
    **用途**　为一次底层运行开启计时，汇总其包含的多个模型回合。
  - `turn_start`：单次模型思考+工具回合开始时触发；纯通知事件。
    **用途**　为本次模型响应和随后的工具调用分配同一个追踪编号。
  - `turn_end`：单回合结束时触发（可行动边界事件）；链式编辑草稿会话条目 `entries` 与续跑标记 `continue`，每步重算上下文预览，最终校验非法则整组丢弃。
    **用途**　工具结果已齐，可以在下一次推理前追加诊断。`continue: true` 可确保有下一次请求，已有后续工作时不会多发一次。
  - `agent_end`：Agent 轮次结束时触发（附带本轮 `messages`）；纯通知事件。
    **用途**　汇总这次运行的消息和成本。后面仍可能自动重试或处理排队输入，此时宣布全部完成会过早。
  - `agent_before_settle`：Agent 即将进入最终空闲前触发（被中断时跳过）；与 `turn_end` 相同的可行动边界语义，可追加条目并设 `continue: true` 续跑。
    **用途**　自动恢复和排队工作处理后做最后一次交付检查，只在缺项时追加提醒并续跑。 [`agent-session.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/agent-session.ts#L2126-L2144)
  - `agent_settled`：Agent 真正进入最终空闲态时触发（带 `aborted` 标志）；纯通知事件，常用于安全触发 `/reload` 或外部通知。
    **用途**　在确定不再自动续跑后通知用户，并用 `aborted` 区分中断与正常结束。
- **上下文、Provider 与缓存预热事件（7）**
  - `context`：发送给模型前触发，传入**不含 `role === "system"` 的深拷贝消息数组**；支持链式返回或原地修改 `messages`，每步后由 Pi 自动还原系统消息。
    **用途**　只为本次请求裁剪陈旧工具输出，保留历史记录和系统约束。
  - `context_with_system`：紧随 `context` 之后触发，传入含 system 消息的完整对话；链式变换后原样送出（若误删首条 system 消息会发错误诊断）。
    **用途**　检查系统规则与对话拼接后的完整顺序，为特定模型调整系统消息。
  - `before_provider_headers`：发送 Provider HTTP 请求前触发；原地修改 `event.headers`（设为 `null` 删除指定头）。
    **用途**　给网关请求加入追踪头，或删除目标提供方不接受的头。
  - `before_provider_request`：发送 Provider HTTP 请求前触发；链式替换原始请求 JSON 载荷 `payload`。
    **用途**　在消息已转换成厂商格式后补充专属请求选项，避免改动通用历史。
  - `after_provider_response`：收到 Provider HTTP 响应状态码与响应头后触发；纯通知事件。
    **用途**　读取限流响应头更新配额面板，无需等待整个响应体。
  - `provider_stream_event`：收到 Provider 原始流式事件帧（归一化前）时触发；纯通知事件，便于底层调试。
    **用途**　对照原始帧和界面增量，定位流式解析时的丢字或重复。
  - `cache_warming_decision`：决定是否执行提示词缓存预热时触发（附带成本与续跑概率估算）；返回 `{ action }` 覆盖默认决策（末者胜出）。
    **用途**　比较预热成本与预计的缓存未命中损失，续聊概率低时停止预热。
- **消息流式事件（3）**
  - `message_start`：一条新消息开始生成/记录时触发；纯通知事件。
    **用途**　在第一段内容到达前为新消息预留界面位置。
  - `message_update`：助手消息流式增量更新时触发；纯通知事件。
    **用途**　逐段刷新助手回复，长回答无需等到整条消息完成。
  - `message_end`：单条消息结束时触发；链式返回 `{ message }` 原地替换消息内容，但**强制保留原 `role`**（改动 `role` 会被拒绝并报错）。
    **用途**　等跨分片的内容拼齐后统一规范化文本格式，并保留原角色。
- **工具生命周期与拦截事件（5）**
  - `tool_execution_start`：工具调用进入执行序列最先触发（嵌套调用携带 `parentToolCallId`）；纯通知事件。
    **用途**　按 `parentToolCallId` 展示嵌套工具树。出现开始事件仍可能被后续检查拦下。
  - `tool_call`：工具主体运行前触发（按内置工具名区分类型联合）；可原地修改 `event.input`，返回 `{ block: true, reason }` 立即短路阻断，或返回 `terminate: true` 指示批处理结束后终止 Agent；**不捕获异常（Fail-Closed）**。
    **用途**　在副作用发生前校验目标路径、弹出确认或修正输入。
  - `tool_execution_update`：工具流式产生 `partialResult` 时触发；纯通知事件。
    **用途**　把长时间构建的最新进度显示给用户，避免将中间输出误报为最终结果。
  - `tool_result`：工具主体返回后触发；字段级链式合并 `content`、`details`、`structuredContent`、`isError`、`usage`（仅替换 `content` 时会清除旧 `structuredContent`）。
    **用途**　将冗长输出压缩成错误摘要，同时更新关联的结构化结果以免两者矛盾。
  - `tool_execution_end`：工具完整结束时触发（附带 `result`、`isError`、`durationMs`）；纯通知事件。
    **用途**　根据最终错误标志和耗时统计慢工具，关闭进度条。
- **模型、思考级别与 UI 提示事件（4）**
  - `model_select`：切换或恢复当前模型时触发（带 `source`: `set|cycle|restore`）；纯通知事件。
    **用途**　恢复历史模型后刷新上下文窗口与价格提示。
  - `thinking_level_select`：切换思考力度档位时触发；纯通知事件。
    **用途**　在状态栏显示当前推理档位，便于解释切换后的延迟变化。
  - `ui_prompt_start`：扩展或核心打开交互式 `select`/`confirm`/`input`/`editor`/`custom` 对话框前异步微任务通知；纯通知事件。
    **用途**　将宿主状态切换为“等待用户”，暂停计算代理主动耗时。
  - `ui_prompt_end`：交互式对话框关闭后异步微任务通知；纯通知事件。
    **用途**　最外层交互结束后恢复计时，避免重叠弹窗重复计算等待时间。

#### 安全、错误处理与生命周期隔离
- **无内置沙箱的透明立场**：[docs/security.md](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/docs/security.md) 明确声明扩展与宿主同权限运行，真正隔离需依靠外部容器/VM。
- **两阶段项目信任**：启动第一阶段只加载全局、CLI `-e` 和内联扩展，触发 `project_trust` 事件并结合 CLI `--approve`/`--no-approve`、`~/.pi/agent/trust.json`、`defaultProjectTrust`（默认 `ask`，非交互模式退化为拒绝）解析信任结果；确认后第二阶段才加载 `.pi/extensions/` 等受保护项目资源（[project-trust.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/project-trust.ts)）。
- **关键路径 Fail-Closed**：通用事件异常记录错误并继续。`tool_call` 的异常阻止工具执行，`user_bash` 记录错误后重新抛出，阻止回退到本地 Shell。
- **陈旧上下文失效**：`/reload`、`/new`、`/resume`、`/fork` 时对旧 runner/runtime 调用 `invalidate()`，阻止后台悬空异步任务误操作新会话。

---

### 4.5 OpenCode V2

OpenCode V2（`packages/core` + `packages/plugin`）彻底重构了旧版 V1 “返回静态 `Hooks` 对象 + `Plugin.trigger(name, input, output)`” 的设计，演化为**三层正交的响应式插件架构**（双 API：面向普通开发者的 Promise API `@opencode/plugin` 与原生 Effect API `@opencode/plugin/effect`）。

#### 事件触发时机全景图

```mermaid
flowchart TD
    oc_boot(["五段激活顺序加载插件<br/>internal.pre → Sdk → Instance → User → internal.post(ConfigPolicyPlugin)"]) --> oc_tr["13 域 *.transform ✏️<br/>(读取领域状态时从初值同步重放；抛错则自动禁用该插件)"]
    oc_tr --> oc_prompt["session.prompt ✏️<br/>(物化附件/技能并入队 SessionInbox 前改写或设 steer)"]

    subgraph oc_turn ["会话主循环（Session Loop）"]
        oc_mr["session.experimental.model.resolve ✏️<br/>(同 providerID 内动态选模型)"] --> oc_ctx["session.context ✏️<br/>(修改 system / messages / options / tools)"]
        oc_idle{"session.experimental.idle ⛔<br/>(中断 / 失败 / 纯控制跳过)"}

        subgraph oc_net ["模型与传输层（可按 providerID 过滤）"]
            oc_sdk["aisdk.sdk ✏️ → aisdk.language ✏️<br/>→ session.model.request ✏️ (改 baseURL / headers)"]
            oc_sdk -- "HTTP 传输" --> oc_http["session.http.request ✏️ (可赋值 response 短路)<br/>→ session.http.response ✏️"]
            oc_sdk -- "WebSocket 传输" --> oc_ws["session.experimental.ws.handshake ✏️<br/>→ ws.send ✏️ / ws.receive ✏️"]
            oc_http -- "步骤失败" --> oc_retry{"session.retry ✏️<br/>(改写 retry / delay)"}
            oc_ws -- "步骤失败" --> oc_retry
            oc_retry -- "retry: true" --> oc_sdk
        end

        subgraph oc_tool ["单次工具调用（直接 / Code Mode / 嵌套 tool.call）"]
            oc_tb{"tool.execute.before ⛔✏️<br/>(改 input / 重定向 tool / 抛 Tool.Error 拒绝)"}
            oc_tb -- "放行或重定向" --> oc_perm["工具体内 ctx.ask 夹心门禁：<br/>① 基础与托管 tool.use deny 短路<br/>② permission.evaluate ⛔✏️<br/>③ 托管 experimental.tool.auto 强制校验"]
            oc_perm -- "放行（若调用 Shell）" --> oc_sh["shell.create.before ✏️<br/>(改 command / cwd / env / timeout)"]
            oc_perm -- "放行（非 Shell）" --> oc_exec["执行工具主体"]
            oc_sh --> oc_exec
            oc_perm -- "拒绝（Error）" --> oc_ta
            oc_exec --> oc_ta["tool.execute.after ✏️<br/>(completed 与 error 路径均触发)"]
        end

        oc_ctx --> oc_sdk
        oc_http -- "产生工具调用" --> oc_tb
        oc_ws -- "产生工具调用" --> oc_tb
        oc_tb -- "抛 Tool.Error" --> oc_ctx
        oc_ta --> oc_ctx

        oc_http -- "无待处理输入（正常收敛）" --> oc_idle
        oc_ws -- "无待处理输入（正常收敛）" --> oc_idle
        oc_idle -- "调用 ctx.session.synthetic 注入续跑" --> oc_ctx
    end

    oc_prompt --> oc_mr
    oc_idle -- "放行" --> oc_done(["进入空闲态"])
    oc_retry -- "retry: false" --> oc_done

    subgraph oc_side ["辅助模型、分支、推送与只读事件总线"]
        direction TB
        oc_s1["辅助模型调用：session.compaction ✏️ (赋值 result 短路) · session.title ✏️ (赋值 result 短路) · session.generate ✏️"]
        oc_s2["分支与推送：session.fork 👁 · experimental.push.send ⛔✏️ (可设 skip=true)"]
        oc_s3["异步只读总线：ctx.event.subscribe 👁 (Effect.Stream / PubSub，不可阻断或修改触发源)"]
        oc_s4["13 域状态变换：agent · command · integration · mcp · model · provider · reference · skill · tool · vcs · websearch · worktree · experimental.artifact"]
    end
```

#### 三层正交机制与全量 Hook 语义
1. **运行时拦截 Hook（`ctx.<domain>.hook`，6 域共 22 个，[plugin/hooks.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/hooks.ts)）**：
   所有运行时 Hook 均按插件激活顺序**串行修改同一个可变事件对象**；含 `model` 字段的 Hook 支持 `{ providerID }` 过滤：
   - **`session` 域（15 个）**
     - `session.fork`：会话分叉并发布 `SessionEvent.Forked` 后立即触发（异常捕获记警告）；常用于向新分支注入提示消息（如 `ForkNoticePlugin`）。
       **用途**　在新分支里留一条分叉提示，提醒用户这里的后续修改属于独立会话。
     - `session.prompt`：在 `SessionPrompt.prepare` 附件/技能物化并入队 `SessionInbox` 之前触发；可原地改写 `prompt`（`text`/`files`/`agents`/`skills`）、`metadata` 与 `delivery`（如 `"steer"`）。
       **用途**　在附件和技能展开前补齐工单引用，或把紧急纠正作为 `steer` 送入当前执行。
     - `session.context`：主循环发往模型 Provider 前触发；可修改 `system`、`messages`、`options` 与 `tools`（支持删工具、改 Schema/描述、把工具定义移到新键名以重命名，新增未知工具会被丢弃）。
       **用途**　按当前阶段精简模型可见的工具和历史，降低干扰。隐藏工具不能替代执行时的权限检查。
     - `session.compaction`：发起压缩模型请求前触发；继承 `session.context` 可变字段，若直接赋值 `event.result` 则短路跳过压缩 LLM 调用。
       **用途**　将未完成的目标写入压缩提示，已有可用摘要时直接返回以节省一次调用。
     - `session.generate`：`session.generate` 发往模型前触发；与 `session.context` 相同可修改上下文与选项。
       **用途**　单独限制辅助生成请求的输出长度，避免影响主对话。
     - `session.title`：生成会话标题前触发；若赋值 `event.result` 则短路跳过标题模型调用（如 Copilot 插件切至免费轻量模型）。
       **用途**　用工单标题直接命名会话，省去专门生成标题的模型调用。
     - `session.experimental.model.resolve`：为 `primary|compaction|title|generate` 解析目标模型时触发；可在**同一 `providerID` 内**动态改写 `event.model`（跨 Provider 不被允许）。
       **用途**　在同一提供方内给摘要和标题选轻量模型，为主任务保留高能力模型。
     - `session.model.request`：构造完 `ai.request(...)` 后、传输层执行前触发；可改写 `baseURL` 与 `headers`。
       **用途**　确定模型后为该请求选择网关地址并添加路由头。
     - `session.http.request`：出站 `fetch` 前触发（亦通过 `AsyncLocalStorage` 桥接 AI SDK 自定义 `fetch`）；可替换 `event.request`，或直接赋值 `event.response` 短路真实网络请求。
       **用途**　测试时按最终请求匹配录制样本，直接回放响应以避免访问真实服务。
     - `session.http.response`：收到 HTTP 响应（或被 `http.request` 短路）后触发；可替换或包装 `event.response`。
       **用途**　在驱动解析前包装响应流，统计实际传输字节或统一非标准响应格式。
     - `session.experimental.ws.handshake`：建立或复用 WebSocket 模型会话连接前触发；修改 `url` 或 `headers` 会重建连接。
       **用途**　凭据轮换后更新握手头，让旧连接按新身份重新建立。
     - `session.experimental.ws.send`：发送出站 WebSocket 帧前触发；可改写 `event.frame`。
       **用途**　给复用连接上的每次出站请求附加网关要求的帧级标识。
     - `session.experimental.ws.receive`：收到入站 WebSocket 帧、交给驱动前触发；可改写 `event.frame`。
       **用途**　将代理网关返回的自定义帧转换为驱动识别的事件格式。
     - `session.retry`：模型步骤失败决定是否重试时触发（附带 `error` 与 `attempt`）；可改写 `decision`（`{ retry: false }` 或 `{ retry: true, delay }`）。
       **用途**　根据错误类型和尝试次数设置退避时间，永久性错误则停止重试。
     - `session.experimental.idle`：回合间隙无待处理输入、准备转入空闲前触发（中断/失败/纯控制动作跳过，附带后台任务列表 `background`）；若 Hook 通过 `ctx.session.synthetic(...)` 注入新输入则继续执行而不空闲。
       **用途**　目标尚未达成而后台也没有相关任务时才追加下一步，避免重复启动仍在运行的工作。
   - **`tool` 域（2 个）**
     - `tool.execute.before`：直接调用、Code Mode 或嵌套 `tool.call` 执行前触发；可改写 `event.input`、重定向 `event.tool` 到其他可用工具，且是**唯一拥有类型化错误通道 `Tool.Error` 的 Hook**（抛错即可拒绝本次调用而不崩溃会话）。
       **用途**　把模型沿用的旧工具名和旧参数映射到真实工具，例如 `Bash` → `shell`、`cwd` → `workdir`。 [`tool-input-repair.ts`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/tool-input-repair.ts#L41-L61)
     - `tool.execute.after`：工具执行收敛后触发（成功与报错路径均触发）；可原地修改 `status === "completed"` 的 `event.result` 或 `status === "error"` 的 `event.error`。
       **用途**　成功时裁剪冗长日志，失败时把底层错误整理成模型可操作的修复提示。
   - **`aisdk` 域（2 个）**
     - `aisdk.sdk`：按需实例化缓存的 AI SDK Provider 时触发（支持 `{ providerID }` 过滤）；赋值 `event.sdk` 可注入动态加载或自定义的 SDK 实例。
       **用途**　首次使用某提供方时才加载内部 SDK，复用实例以降低启动开销。
     - `aisdk.language`：从 SDK 解析缓存的 `LanguageModelV3` 时触发；赋值 `event.language` 可接管底层语言模型对象。
       **用途**　为单个模型包装调用统计或兼容层，保留同一 SDK 下其他模型的行为。
   - **`permission` 域（1 个）**
     - `permission.evaluate`：权限引擎在基础 `deny` 与托管 `tool.use` `deny` 短路之后、托管 `experimental.tool.auto` 之前触发；可修改 `event.effect`（`allow|ask|deny`）与拒绝 `message`。
       **用途**　将基础规则尚未拒绝的高风险请求升级为人工确认，并附上原因。
   - **`shell` 域（1 个）**
     - `shell.create.before`：`Shell.create` 启动任意 Shell 进程前触发；可原地修改 `command`、`cwd`、`timeout`、`shell` 与 `env`。
       **用途**　统一为新进程设置虚拟环境和超时，覆盖所有经 `Shell.create` 启动的路径。
   - **`experimental.push` 域（1 个）**
     - `experimental.push.send`：发送回合/表单/权限/插件推送通知前触发；可编辑 `attention`/`data`/`title`/`body`，或设 `skip = true` 丢弃通知（Watcher 路径下异常被隔离记录警告）。
       **用途**　推送前移除正文里的敏感片段，或在免打扰时段跳过低优先级通知。
2. **领域状态变换 Hook（`ctx.<domain>.transform`，13 个域，[plugin/src/effect/plugin.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/effect/plugin.ts)）**：
   回调必须**严格同步** `(editor) => void`，读取状态时从干净初值惰性按序重放；异步数据由插件提前拉取后调用 `ctx.<domain>.reload()` 触发重算（[state.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/state.ts)）：
   - `agent.transform`：列出、新增/更新、移除或设定默认 Agent 配置（如 `PlanPlugin` 注册只读 `plan` 代理）。
     **用途**　为审查工作预设只读代理，避免每次手动选择工具组合。
   - `command.transform`：注册自定义斜杠命令（`name`、`description?`、`execute`）。
     **用途**　把团队常用检查封装为 `/verify` 命令。
   - `integration.transform`：注册外部集成与认证方式（`oauth`/`command`/`key`/`external`/`env`）。
     **用途**　为内部服务接入统一登录流程。
   - `mcp.transform`：增删改查 MCP 服务器定义。
     **用途**　按工作区提供对应的 MCP 文档服务。
   - `model.transform`：筛选、覆写活跃 Provider 的模型目录及默认模型。
     **用途**　从已启用提供方的目录中过滤不合规型号，设置团队默认模型。
   - `provider.transform`：增删改模型 Provider 与源模型清单。
     **用途**　注册组织网关及其原始模型清单，供后续 `model.transform` 筛选。
   - `reference.transform`：增删改本地或 Git 上下文引用源。
     **用途**　把单独维护的规范仓库加入可引用上下文。
   - `skill.transform`：增删改查技能定义。
     **用途**　只向相关项目提供适用的迁移技能。
   - `tool.transform`：增删改查可执行工具及其命名空间。
     **用途**　注册带命名空间的内部测试工具，避免与内置名称冲突。
   - `vcs.transform`：注册版本控制后端并指定默认后端。
     **用途**　为使用其他版本控制系统的仓库提供变更查询。
   - `websearch.transform`：注册网页搜索提供方并指定默认提供方。
     **用途**　把默认搜索请求交给团队批准的搜索服务。
   - `worktree.transform`：注册工作树管理策略（最后激活者胜出）。
     **用途**　接入团队的隔离工作区分配和回收流程。
   - `experimental.artifact.transform`：增删产物发布提供方并指定默认提供方。
     **用途**　将报告发布到内部产物库，统一管理默认发布目标。
3. **事件总线订阅（`ctx.event.subscribe`，[bus.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/bus.ts)）**：
   - 基于 `Effect.Stream` / `PubSub` 的异步只读观察通道（按 Location 过滤服务端事件与 `rpc.*` 事件），不能阻塞或修改触发源操作。
     **用途**　在独立面板里显示会话进度，慢消费者无需占用操作本身的决策路径。

#### 加载、确定性顺序与故障自愈
- **固定五段激活顺序**（[supervisor.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/supervisor.ts)）：`internal.pre`（内置修参/Plan/Goal/Provider 等）→ `SdkPlugins` → `InstancePlugins` → **用户与外部插件**（先扫描全局/项目/系统 `plugin/` 与 `plugins/` 目录，再应用 `opencode.json` `plugins` 数组，使 `"-<id>"` 可禁用已发现或内置插件）→ `internal.post`（配置覆盖、动态 Provider、以及**永远排在最后的 `ConfigPolicyPlugin`**）。
- **两阶段启动与前缀保留热重载**：先 `install: false` 立刻激活本地与已缓存插件，再异步安装远端 npm/Git 包；监听配置与本地插件传递导入图（100ms 防抖），重载时保留未变化的前缀插件，仅逆序关闭并重载变更后缀，新版本失败自动保留旧健康版本并对失败的自动更新包调用 `npm.reject`（[plugin.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin.ts)）。
- **单插件 `transform` 崩溃自隔离**：每个插件的所有 `transform` 归属同一 `State.group`；一旦某插件在重算时抛错，`State.disable()` 同步摘除该插件全部变换并从干净初值重放，后台将其标为 `failed` 并关闭其 `Scope` 释放所有运行时 Hook，保障内核不崩。

#### 安全与兼容性事实
- **无工作区信任弹窗**：项目 `.opencode/plugins/` 与项目 `opencode.json` 声明的插件会自动执行；安全治理依靠系统/MDM/组织托管 `policies`（加载前拦截 `plugin.use`、权限评估前短路 `tool.use` `deny`、评估后强制 `experimental.tool.auto`、`ConfigPolicyPlugin` 末位裁剪）以及受保护不可禁用的内置插件（`opencode.provider.opencode`、`opencode.config.policy`）。
- **不兼容 V1 JS Hook 代码与 Claude Shell Hook**：`opencode.json` 中的旧键 `plugin` 会自动规范化为 `plugins`，但返回 `{ "tool.execute.before": ... }` 的 V1 插件模块已不再受支持（[module.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/module.ts)、[promise/adapter.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/promise/adapter.ts)）；仓库中也不提供配置文件声明的 Shell Hook。

---

### 4.6 DeepSeek Harness（DSH）

DeepSeek Harness 采用最彻底的**微内核 + IoC 插件架构**：没有把“系统功能”和“用户 Hook”做成两套系统，一切能力都构建在自托管的 Cordis 框架与分层作用域之上。

#### 事件触发时机全景图

```mermaid
flowchart TD
    dsh_sc["session/created ⛔<br/>(同步抛错回滚)"] --> dsh_ac["agent/created ⛔<br/>(serial，完成前挂起收件箱)"]
    dsh_ac --> dsh_in["agent/inbox/inserted 👁<br/>→ agent/inbox/claimed 👁 (或 discarded 👁)<br/>(伴随 agent/status: running 👁)"]

    subgraph dsh_turn ["Agent 回合循环（Turn）"]
        dsh_spa["system-prompt/assemble ✏️ (waterfall)"] --> dsh_ps{"agent/pre-step ⛔✏️<br/>(waterfall；step/start 之前)"}
        dsh_ps -- "kind: 'reject'" --> dsh_blk["回合记为 blocked（不消耗步骤）"]
        dsh_ps -- "kind: 'enter' (可改消息)" --> dsh_req["agent/request ✏️ (已弃用)<br/>→ llm-pi-ai/request-headers ✏️<br/>→ llm/stream ✏️ (waterfall)"]
        dsh_req --> dsh_as["agent/assistant-stream 👁<br/>(start / chunk / end 瞬态帧)"]
        dsh_req -- "模型/流式失败" --> dsh_re{"agent/request-error ✏️<br/>(waterfall)"}
        dsh_re -- "kind: 'retry'<br/>(步内重试，不重跑 pre-step)" --> dsh_req
        dsh_re -- "未恢复" --> dsh_err["agent/error 👁"]
        dsh_ts{"agent/turn-stopping ⛔<br/>(serial，监听方通过 agent.steer 续跑)"}

        subgraph dsh_tool ["工具九阶段管道（参数先 deepFreeze 不可改写）"]
            dsh_tpe{"tools/pre-execute ⛔<br/>(waterfall：allow / deny / cancel / ask)"}
            dsh_tpe -- "ask" --> dsh_app{"approval/request ⛔<br/>(waterfall；无应答器 Fail-Closed)"}
            dsh_tpe -- "allow" --> dsh_grd
            dsh_app -- "allowed-once" --> dsh_grd{"ctx.tools.guard ⛔<br/>(同步单调链：仅能拒绝或弃权，不可绕过)"}
            dsh_grd -- "放行" --> dsh_tex["tools/execute ✏️ (waterfall 环绕，融合 signal)<br/>(文件工具触发 fs/write|edit|delete-intent ✏️ 与 fs/observed 👁)"]
            dsh_tpe -- "deny / cancel" --> dsh_tpost
            dsh_app -- "rejected / cancelled" --> dsh_tpost
            dsh_grd -- "拒绝" --> dsh_tpost
            dsh_tex --> dsh_tpost["tools/post-execute ⛔✏️<br/>(waterfall，含拒绝/报错；accept 或 block)"]
            dsh_tpost --> dsh_tres["tools/result 👁<br/>(深冻结终态观测，错误隔离)"]
        end

        dsh_as -- "产生工具调用" --> dsh_tpe
        dsh_tres --> dsh_spa
        dsh_as -- "无活跃工具且 inbox 为空" --> dsh_ts
    end

    dsh_in --> dsh_spa
    dsh_ts -- "收件箱收到 steer" --> dsh_in
    dsh_ts -- "收件箱仍空" --> dsh_idle["agent/status: idle 👁"]
    dsh_blk --> dsh_idle
    dsh_err --> dsh_idle

    subgraph dsh_side ["压缩、子代理、注册表与宿主服务事件"]
        direction TB
        dsh_s1["压缩与子代理：compaction/summary-error ✏️ · subagent/start / subagent/end 👁 · subagent/provider-added / removed 👁"]
        dsh_s2["持久化与目录变更：session/event 👁 · tools/change 👁 · tools/ptc-dispatch-log ✏️ · system-prompt/change 👁 · llm/adapters|models-updated 👁 · permission-presets/catalog-changed 👁"]
        dsh_s3["工作区与 Web 宿主：working-directory/access ✏️ · workspace/session-activity ✏️ · workspace/session-stop / archived / unarchiving · webserver/authorize ⛔ · webserver/request / upgrade ✏️ · webserver/entry-url / index-inject 👁 · agent-loop/config-start-failed 👁"]
        dsh_disp["销毁与刷盘：agent/disposed 👁 → session/disposed 👁 · session/flush"]
    end
```

#### 四层扩展体系
1. **Cordis 五模事件总线**（[vendor/cordis/src/events.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/events.ts)）：
   - `emit`（同步遍历通知）、`parallel`（`Promise.allSettled` 并发）、`serial`（顺序异步，首个真值短路）、`bail`（同步短路）、`waterfall`（洋葱模型中间件，调用 `next()` 继续，不调用即短路，多次调用 `next()` 抛错）。支持 `{ prepend: true }` 置顶注册与 `{ global: true }` 跨作用域监听；卸载或热重载时通过 `ctx.fiber.effect` 自动反注册。
   - **层级作用域（`@deepseek-ai/dsh-scope`）**：每个 Agent 拥有独立 `agent.ctx`，事件向上沿祖先链传播，工具/守卫注册向下沿子代理继承（[scope/src/index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/scope/src/index.ts)）。
2. **核心 Cordis 事件与工具管道语义**（[tools/src/pipeline.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts)、[tools/src/events.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/events.ts)、[agent/src/runtime-types.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent/src/runtime-types.ts)）：
   - **Agent 生命周期与回合循环（13）**
     - `agent/created`（`serial`，作用域过滤）：Agent 工厂初始化后触发，在全部监听完成前挂起输入队列；抛错会导致创建失败。
       **用途**　在第一条排队消息被消费前为每个代理恢复独立策略和状态。
     - `agent/disposed`（`emit`，错误隔离）：Agent 静默并反注册作用域资源后、脱离会话前触发；用于资源清理。
       **用途**　趁会话仍关联时清除以代理为键的缓存，避免长期占用内存。
     - `agent/status`（`emit`）：Agent 在 `idle` 与 `running` 之间切换时触发。
       **用途**　更新运行指示器，统计代理忙碌时间。
     - `agent/inbox/inserted`（`emit`）：一条 `UserMessage` 以 `followup` / `steer` / `inject` 模式写入收件箱时触发。
       **用途**　立刻显示“已排队”并开始计时，尤其适用于不会主动唤醒代理的 `inject`。
     - `agent/inbox/claimed`（`emit`）：开放回合内消费收件箱消息时触发。
       **用途**　将消息关联到取走它的回合，计算排队延迟。后续步骤仍可能被拒绝，不能据此认定已发给模型。
     - `agent/inbox/discarded`（`emit`）：待处理收件箱消息被丢弃时触发。
       **用途**　从待处理列表移除取消时丢弃的消息，避免界面一直显示等待。
     - `agent/pre-step`（`waterfall`）：完成工具快照与系统提示词组装后、`step/start` 之前触发；返回 `{ kind: 'reject' }` 将回合记为 `blocked` 且不消耗步骤，或返回 `{ kind: 'enter', messages, startsRequestSeries? }` 改写本步输入消息。
       **用途**　在本步尚未计数前检查归档状态或上下文压力，必要时拒绝新步骤或先压缩。
     - `agent/request`（`waterfall`，已弃用）：`step/start` 后、`llm.prepareCall` 前触发；可调整 `LlmCallConfig` 控制项，但修改 `provider`/`model`/`reasoningEffort` 会直接抛错。
       **用途**　供旧插件兼容请求参数覆盖。新代码应在准备步骤前用 `agent.model.select()` 选模型，用 `AgentOptions.maxTokens` 限制输出。
     - `agent/assistant-stream`（`emit`）：模型流式输出 `start` / `chunk` / `end` 进程内瞬态帧通知。
       **用途**　实时绘制回复和首字延迟，需可靠回放的内容另从已提交的会话事件读取。
     - `agent/request-error`（`waterfall`）：模型适配器或流式终端失败并记录 `assistant/attempt` 后触发；返回 `{ kind: 'retry' }` 在当前开放步内重试（不重跑 `pre-step`），否则抛出 `LlmError`。
       **用途**　请求超出上下文时先缩减内容再重试，保持同一步编号，避免重复消费用户输入。
     - `agent/turn-stopping`（`serial`）：无活跃工具且 `inbox.nextStep` 为空、回合准备关闭前触发；想续跑的监听器调用 `agent.steer(...)`，随后主循环复查收件箱决定是否进入下一步。
       **用途**　在回合关闭前检查工作区变更，若测试缺失，用 `steer` 把具体缺项送入下一步。 [`agent.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L375-L391)
     - `agent/error`（`emit`）：步骤或回合失败通知。
       **用途**　将异常与回合号、步骤号关联，补录未能写入会话轨迹的错误。
     - `agent-loop/config-start-failed`（`emit`，错误隔离）：循环配置启动失败通知。
       **用途**　启动失败时提示用户修正循环配置，避免把未启动误判为模型无响应。
   - **工具九阶段管道与单调守卫（6 + `ctx.tools.guard`）**
     - `tools/pre-execute`（`waterfall`，参数已提前 `deepFreeze` 不可改写）：工具分发前策略门禁，返回 `{ kind: 'allow' }`、`{ kind: 'deny', reason, info? }`、`{ kind: 'cancel' }` 或 `{ kind: 'ask', reason?, displayReason? }`（如 `auto-review` 以 `prepend: true` 挂载于此）。
       **用途**　对冻结的参数做策略分类，低风险读取直接通过，需判断的写入转交审批。
     - `ctx.tools.guard(fn)`（同步单调链，非总线事件）：在 `tools/pre-execute` 与 `ctx.approval` **之后**按全局→作用域链执行；仅能返回拒绝原因或 `undefined`（弃权），杜绝监听器顺序绕过安全不变量。
       **用途**　即使前面已批准，也在执行前拒绝对受保护路径的写入，保证所有放行路径都满足同一约束。 [`index.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L583-L604)
     - `tools/execute`（`waterfall`）：包裹 `tool.execute()` 的环绕中间件（用于超时、重试、指标）；仅允许替换 `exec.signal` 且底层会重新融合原调用方信号，防止脱离外部取消。
       **用途**　只给工具实际执行阶段设置超时，将用户等待审批的时间排除在外。
     - `tools/post-execute`（`waterfall`）：工具结果（含拒绝与报错）归一化并经过 `projectContent` 后触发；返回 `{ kind: 'accept', content? | value?, additionalContexts? }`（不可同时替换两者，报错时不可替换 `value`）或 `{ kind: 'block', feedback, info?, additionalContexts? }`。
       **用途**　在模型收到结果前将大输出存到文件，返回摘要和路径。错误结果可补充修复建议。
     - `tools/result`（`emit`，错误隔离）：经 `finalizeContent` 物化后的深冻结终态观测事件；观察者异常捕获记警告，不影响结果。
       **用途**　对最终交付的内容计量或审计，避免把后续还会被裁剪的中间结果算进去。
     - `tools/change`（`emit`，无作用域过滤）：工具增删、可见性限制或根注册表切换通知；新增时抛错会回滚该次贡献。
       **用途**　工具注册或可见范围变化后刷新能力清单，避免缓存旧工具。
     - `tools/ptc-dispatch-log`（`waterfall`）：程序化工具调用（PTC）内部子调用日志落盘前的内容变换（如大结果溢出落盘）。
       **用途**　将嵌套子调用的大结果单独落盘，避免程序化调用日志被少数超大结果占满。
   - **提示词、LLM、压缩与会话（11）**
     - `system-prompt/assemble`（`waterfall`，作用域过滤）：协作式整段改写系统提示词的分节、上下文与变量。
       **用途**　按本步作用域拼入项目约定，让主代理和子代理获得各自需要的规则。
     - `system-prompt/change`（`emit`）：提示词提供方变更通知。
       **用途**　提供方增删后让提示词缓存失效，下一次组装读取新内容。
     - `llm/stream`（`waterfall`）：包裹每次 `AsyncIterable<StreamChunk>` 模型流调用（用于回放、遥测、标题、检查点；循环构造的 `options` 已深冻结）。
       **用途**　在统一流接口记录首帧耗时或回放测试样本，无需为每个模型单独实现。
     - `llm-pi-ai/request-headers`（`waterfall`）：自定义 `pi-ai` 适配器的 HTTP 请求头。
       **用途**　只为 `pi-ai` 适配器补充组织网关需要的请求头。
     - `llm/adapters-updated` / `llm/models-updated`（`emit`）：适配器或模型目录更新通知。
       **用途**　前者用于刷新可用后端列表，后者用于刷新模型选择器，避免切换到已下线的型号。
     - `compaction/summary-error`（`waterfall`）：压缩摘要失败时的恢复钩子（如卸载图片）；完成持久化进展后返回 `true` 触发重试。
       **用途**　摘要因图片过大失败时先将图片移出请求并保存引用，确认内容已变再重试，避免原样反复失败。
     - `session/created`（`emit`）：会话创建通知（同步抛错会回滚创建）。
       **用途**　在首条事件到来前初始化会话索引，关键初始化失败可阻止不完整会话留下。
     - `session/disposed`（`emit`，错误隔离）：会话销毁通知。
       **用途**　关闭会话级订阅和文件句柄，不影响同一宿主中的其他会话。
     - `session/event`（`emit`，错误隔离）：会话事件追加到日志后的订阅流，持久化后端可能仍有待写数据。
       **用途**　用已提交记录增量更新回放视图，避免把临时流式帧当成最终消息。
     - `session/flush`（`parallel`）：跨持久化后端的刷盘一致性检查点。
       **用途**　在导出或交接前等待 JSONL、SQLite 等已启用后端刷完待写数据。
   - **文件系统、审批、子代理、工作区与宿主服务（20）**
     - `fs/write-intent` / `fs/edit-intent` / `fs/delete-intent`（`waterfall`）：文件写、编辑、删除前的单槽 CAS/版本守卫推导（如读后写新鲜度检查）。
       **用途**　写入时可要求目标仍不存在，编辑时校验读过的版本，删除时防止误删已被他人替换的文件。 [`index.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/fs/fs-observation-policy/src/index.ts#L125-L133)
     - `fs/observed`（`emit`）：同步记录文件存在/缺失观测事实（抛错会导致工具调用失败）。
       **用途**　记录代理上次看到的文件版本或缺失事实，为后续写入检查提供依据。
     - `approval/request`（`waterfall`）：将一次性审批请求路由给 Web UI、ACP 或 SDK 应答器，返回 `'allowed-once' | 'rejected' | 'cancelled' | 'unavailable'`（无应答器即 Fail-Closed）。
       **用途**　同一个工具审批请求可交由 Web、IDE 或嵌入宿主应答，无应答渠道时不执行。
     - `permission-presets/catalog-changed`（`emit`）：权限预设目录变更通知（如实验性 `auto` 预设注册/卸载）。
       **用途**　自动审核插件卸载时立即移除界面中已不可选的权限档位。
     - `subagent/start` / `subagent/end`（`emit`，错误隔离）：子代理启停生命周期通知，路由到子代理树根作用域。
       **用途**　启动时在根会话的任务树添加节点，结束时关闭节点并统计耗时。
     - `subagent/provider-added` / `subagent/provider-removed`（`emit`）：子代理提供方注册变更通知。
       **用途**　注册时把新角色加入委派菜单，卸载时撤下入口，避免派给不存在的提供方。
     - `working-directory/access`（`waterfall`）：协调工作目录校验发布与 Git/Worktree 检出操作。
       **用途**　协调目录校验与检出操作，避免代理在工作树尚未就绪时使用旧目录。
     - `workspace/session-activity`（`waterfall`）：聚合 Agent、作业、定时任务与子代理的活跃状态。
       **用途**　归档前汇总仍在运行的作业、定时任务和子代理，识别表面空闲但仍有工作的会话。
     - `workspace/session-stop` / `workspace/session-archived` / `workspace/session-unarchiving`（`parallel`）：协调会话停止与归档/解档生命周期。
       **用途**　带 `stopActivity` 归档时发起停止请求，归档成功后排入工作树清理任务，解档前取消或等待清理完成。 [`archive.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/worktree/src/archive.ts#L94-L104)
     - `webserver/authorize`（`bail`）：宿主 Web 服务同步鉴权决策。
       **用途**　按路由已声明的策略验证访问者身份。路由本身已拒绝的请求不会触发此事件。
     - `webserver/request` / `webserver/upgrade`（`waterfall`）：宿主 HTTP 与 WebSocket 中间件。
       **用途**　前者可为 HTTP 请求加访问日志，后者可在 WebSocket 升级时登记长连接。
     - `webserver/entry-url` / `webserver/index-inject`（`emit`）：入口 URL 与前端 HTML 注入钩子。
       **用途**　前者登记启动时展示的访问地址，后者按当前访问者为页面提供所需的初始化数据。
3. **外部声明式 Hook 桥接插件（实验）**：
   - `@deepseek-ai/dsh-hook-protocol` + `@deepseek-ai/dsh-hooks-claude-code`（[index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/hooks-claude-code/src/index.ts)）与 `@deepseek-ai/dsh-hooks-codex`（[index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/hooks-codex/src/index.ts)）：以普通 Cordis 插件身份把外部同步 `command` 脚本映射到 `agent/created`、`agent/pre-step`、`tools/pre-execute`、`tools/post-execute`、`agent/turn-stopping`、`subagent/start`/`end`。
   - 经由 `ctx.shell` 执行（继承凭据脱敏、超时、进程组清理与壳层沙箱），串行执行并按 `deny/block > ask > allow > none` 归并，并记录 `hook/invoked` / `hook/result` 日志事件。当前仅启动时读取显式配置的 `configPath`（不自动扫项目目录），且**不执行 `updatedInput`**（与内核参数冻结一致）。另有 `@deepseek-ai/dsh-experimental-claude-code-mods` 桥接 JS Mod。
     **用途**　用 `hook/invoked` 核对匹配到的处理器，用 `handlerId` 配对后从 `hook/result` 读取退出状态和诊断摘要，排查脚本未匹配或执行失败。 [`types.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/hook-protocol/src/types.ts#L12-L39)
4. **动态运行时 Cordis 扩展（实验）**：
   - `cordis-host-runner` + `tool-cordis` 允许在 `node:vm` 中通过白名单代理 `ctx` 动态挂载插件（移除 `tools.get().execute` 防绕过管线、禁止泄露原始 `Context`；源码明确注明 `node:vm` 非强安全边界，含客户端代码时需人工审批）。

---

## 5. Hook 事件总结

### 5.1 SessionStart

`SessionStart` 可以理解为**会话建立或上下文重建时的初始化事件**。不同 Agent 对它的定义略有区别，尤其是压缩后是否重新触发、能否注入上下文、能否阻断执行。

#### 1. 各 Agent 的触发时机

结合仓库 `references/` 下的源码和最新官方文档。

| 触发场景 | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness |
|---|---|---|---|---|---|---|
| 启动新会话 | `startup` | `startup` | `new` | `startup` | `session.created` | `startup` |
| 运行中新建会话 | `clear`¹ | `clear`¹ | `new` | `new` | `session.created` | `startup` |
| 恢复历史会话 | `resume` | `resume` | `load` | `resume` | — | `resume` |
| 清空上下文 | `clear` | `clear` | — | — | — | — |
| 手动压缩后 | `compact` | `compact` | — | 独立事件 | 独立事件 | — |
| 自动压缩后 | `compact` | `compact` | — | 独立事件 | 独立事件 | — |
| 分叉会话 | `fork` | `fork` | — | `fork` | `session.fork` | — |
| 重载扩展 | — | — | — | `reload` | — | — |

¹ 指通过清空当前会话开始新的对话。表中 `—` 表示未发现对应的 SessionStart 触发路径。OpenCode 和 DeepSeek Harness 列出的是相近机制。

有两个值得注意的源码与文档差异。

- Claude Code 仓库快照只有四种 `source`，但[最新官方文档](https://code.claude.com/docs/en/hooks#sessionstart)已经增加了 `fork`。
- Grok Build 文档举例使用 `startup`、`resume`，但[实际调用代码](../../../references/grok-build/crates/codegen/xai-grok-shell/src/agent/mvp_agent/agent_ops.rs#L5075)根据历史消息是否为空传入 `new`、`load`。

#### 2. 各 Agent 的实现差异

| Agent | 执行时机 | 注入模型上下文 | 阻断执行 |
|---|---|---|---|
| Claude Code | 启动阶段执行，首条消息发送前等待同步 Hook | ✅ | 不支持通过阻断错误拒绝启动 |
| Codex | 首个回合开始时，`UserPromptSubmit` 之前 | ✅ | ✅ 可中止当前回合 |
| Grok Build | 主会话建立时后台异步执行 | ❌ | ❌ |
| Pi | 会话加载完成、扩展绑定后 | 通过扩展 API 或其他事件 | ❌ |
| OpenCode V2 | 分散在会话事件和请求组装阶段 | 通过 `session.context` | 依具体事件 |
| DeepSeek Harness | Agent 创建完成，释放输入队列前 | ✅ | 原生监听器抛错可导致创建失败 |

其中几个实现比较有参考价值。

##### Claude Code

支持通过 Hook 返回以下内容。

- `additionalContext`，向模型注入上下文。
- `initialUserMessage`，提供初始用户消息。
- `CLAUDE_ENV_FILE`，设置后续 Shell 工具使用的环境变量。
- `watchPaths`，注册需要监听变化的文件。

[官方文档](https://code.claude.com/docs/en/hooks#sessionstart) · [本地源码](../../../references/claude-code/src/utils/sessionStart.ts#L35)

##### Codex

Codex 的实现采用待处理事件队列。创建会话时记录 `source`，真正开始处理用户请求时才执行 Hook。

```text
创建或恢复会话
    ↓
记录 pending SessionStart
    ↓
等待用户输入
    ↓
执行 SessionStart
    ↓
执行 UserPromptSubmit
    ↓
请求模型
```

如果在回合中间发生自动压缩，则在下一次模型请求前执行 `SessionStart(compact)`，无需等待下一条用户消息。

这意味着即使用户只发送了一条消息，也可能触发多次 `SessionStart`。

[官方文档](https://learn.chatgpt.com/docs/hooks#sessionstart) · [事件调度源码](../../../references/codex/codex-rs/core/src/hook_runtime.rs#L143) · [生命周期测试](../../../references/codex/codex-rs/core/tests/suite/hooks.rs#L1734)

##### Pi

Pi 将会话初始化与模型上下文注入分开。

- `session_start` 负责初始化扩展状态。
- `before_agent_start` 负责修改系统提示词。
- `session_compact` 负责响应压缩完成。
- `session_shutdown` 负责释放资源。

例如官方的 [claude-rules.ts](../../../references/pi/packages/coding-agent/examples/extensions/claude-rules.ts#L54) 扩展，在 `session_start` 扫描规则文件，在 `before_agent_start` 将规则列表注入系统提示词。

[Pi 官方扩展文档](https://docs.pi.dev/latest/extensions#session_start)

#### 3. SessionStart 可以用来做什么

我认为可以归纳为以下八类。

| 用途 | 具体例子 | 适合的 `source` |
|---|---|---|
| **注入环境信息** | Git 分支、未提交修改、操作系统、Python 版本、当前工作目录 | 全部 |
| **设置 Shell 环境** | 激活虚拟环境、设置 PATH、加载 direnv | `startup`、`resume`、`fork` |
| **加载项目规则** | 动态加载编码规范、项目约束、目录相关规则 | 全部 |
| **加载长期记忆** | 用户偏好、历史经验、项目知识、上次任务摘要 | `startup`、`resume`、`fork` |
| **恢复运行状态** | 恢复 Todo 列表、任务进度、扩展内部状态 | `resume`、`fork` |
| **补充压缩丢失的信息** | 重新注入关键约束、未完成任务、重要决策 | `compact` |
| **初始化外部资源** | 创建临时目录、启动文件监听器、建立数据库连接、预热缓存 | `startup`、`resume`、`fork` |
| **审计与通知** | 记录会话开始时间、模型、工作目录、会话来源，展示启动提示 | 全部 |

其中有几个比较容易忽略的用途。

##### 3.1 压缩后恢复关键约束

上下文压缩可能丢失一些用户早期提出的要求，例如：

- 不允许修改数据库 Schema。
- 当前任务只允许修改某个模块。
- 每次修改后必须执行指定测试。
- 已经确定的设计决策。

可以借助 `SessionStart(compact)` 从持久化状态重新注入这些信息，降低对压缩摘要完整性的依赖。

##### 3.2 从历史消息重建扩展状态

例如 Pi 的 [Todo 扩展](../../../references/pi/packages/coding-agent/examples/extensions/todo.ts#L132)，在 `session_start` 中遍历历史工具调用结果，重建当前 Todo 列表。

这样扩展自身无需额外维护一套持久化机制，恢复会话、分叉会话时也能得到对应的状态。

##### 3.3 分叉后的差异化初始化

分叉会话会继承父会话的历史，但可能承担不同任务。

可以在 `SessionStart(fork)` 中：

- 注入父会话 ID 和分叉来源。
- 创建独立的临时工作目录。
- 初始化独立的任务状态。
- 告知模型当前处于分叉会话中。
- 避免继承父会话中已经失效的运行时资源。

##### 3.4 提前完成确定性工作

例如每次开始任务，Agent 都可能需要调用工具获取：

```bash
git branch --show-current
git status --short
python --version
```

通过 `SessionStart` 直接收集并注入这些信息，可以减少模型推理轮次和工具调用次数。

#### 4. 对 nanoPyCodeAgent 的设计建议

结合你正在写的 [0.13.x 开发笔记](../../dev_notes/zh-CN/0.13.x.md#L21)，建议采用 Claude Code 和 Codex 的五种 `source`，同时借鉴 Pi 的扩展状态管理方式。

##### 触发时机

| source | 定义 |
|---|---|
| `startup` | 新会话创建并完成基础初始化后 |
| `resume` | 历史会话加载完成后 |
| `clear` | 当前会话上下文清空后 |
| `compact` | 手动或自动压缩成功，新上下文建立后 |
| `fork` | 分叉会话创建完成，历史消息继承后 |

统一保证**会话相关状态已经就绪，下一次模型请求尚未发出**。

##### 建议支持的能力

- `matcher` 按 `source` 匹配。
- `additionalContext` 向模型注入额外上下文。
- `env` 设置当前会话后续 Shell 工具的环境变量。
- `systemMessage` 向用户展示消息。
- 允许 Hook 执行初始化、审计等外部副作用。

需要注意，Hook 子进程中直接执行 `export` 无法改变父进程的环境变量，需要 Agent 提供专门的环境变量传递机制。

##### 生命周期设计

```mermaid
flowchart TD
    A[新建会话] --> S
    B[恢复会话] --> S
    C[清空会话] --> S
    D[分叉会话] --> S

    S[SessionStart] --> W[等待用户输入]
    W --> U[UserPromptSubmit]
    U --> M[请求模型]
    M --> T{需要调用工具?}
    T -->|是| E[执行工具]
    E --> P{需要压缩?}
    P -->|否| M
    P -->|是| K[压缩上下文]
    K --> SC["SessionStart(compact)"]
    SC --> M
    T -->|否| F[TurnStop]
    F --> W
```

**最值得注意的一点是，`SessionStart` 在同一个会话中可能触发多次。** 因此应该支持按 `source` 匹配，并建议 Hook 实现保持幂等性，避免每次压缩都重复创建资源、启动后台进程或重复加载环境变量。

### 5.2 SessionEnd

`SessionEnd` 的核心语义是：**当前会话即将被销毁，为 Hook 提供最后一次访问当前会话状态、执行清理工作的机会。**

它与 `TurnStop` 的区别在于，一个会话可以包含多个回合，`TurnStop` 可以触发多次，而 `SessionEnd` 通常在一次会话实例的生命周期内只触发一次。

#### 各 Agent 的触发时机

| 触发场景 | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness |
| --- | --- | --- | --- | --- | --- | --- |
| 在输入提示符处正常退出 | `prompt_input_exit` | `other` | `shutdown` | `quit` | — | — |
| 登出 | `logout` | — | — | — | — | — |
| 清空上下文并开始新对话 | `clear` | — | — | — | — | — |
| 运行中执行 `/new` | — | — | — | `new` | — | — |
| 切换到历史会话¹ | `resume` | — | — | `resume` | — | — |
| 分叉或克隆并替换当前实例 | — | — | — | `fork` | — | — |
| 重载扩展 | — | — | — | `reload` | — | — |
| 归档仍打开的会话 | — | `other` | — | — | `session.archived` | — |
| 删除仍打开的会话 | — | `other` | — | — | `session.deleted` | — |
| 空闲且无客户端打开满 30 分钟¹ | — | `other` | — | — | — | — |
| 会话命令通道关闭 | — | — | `channel_closed` | — | — | — |
| 已通知创建的会话移出 Session Store | — | — | — | — | — | `session/disposed` |
| 回合结束后继续等待输入 | — | — | — | — | — | — |
| 手动或自动压缩后 | — | — | — | — | — | — |

¹ Codex 切换会话时不会立即触发 `SessionEnd`。旧会话满足空闲回收条件后才会因超时触发，只有根会话收到该事件。

表中前四列列出 `SessionEnd` 或 Pi 的 `session_shutdown` 的 `reason`。OpenCode V2 和 DeepSeek Harness 列出各自的独立事件。**—** 表示未发现该操作直接触发结束通知的路径。若操作同时导致会话关闭或移出 Session Store，按实际销毁路径判断。

#### 一、各 Agent 的触发时机

核对了仓库 `references/` 下六个 Agent 的源码，以及 Claude Code、Codex 的官方文档。

| Agent | 事件名称 | 触发时机 | 能否阻止结束 |
|---|---|---|---|
| Claude Code | `SessionEnd` | 退出、清空会话、切换会话、登出 | 否 |
| Codex | `SessionEnd` | 主会话运行实例被关闭或回收 | 否 |
| Grok Build | `SessionEnd` | 显式关闭会话、命令通道关闭 | 否 |
| Pi | `session_shutdown` | 退出、重载扩展、新建、恢复、分叉会话 | 否 |
| OpenCode | 无直接对应的 Hook | 通过插件 Scope 释放资源，另有归档、删除等事件 | — |
| DeepSeek Harness | `session/disposed` | 会话实例从 Session Store 移除时 | 否 |

##### 1. Claude Code

通过 `reason` 区分结束原因。

| reason | 触发场景 |
|---|---|
| `clear` | 执行 `/clear` |
| `resume` | 通过交互式 `/resume` 切换到其他会话 |
| `logout` | 用户登出 |
| `prompt_input_exit` | 在输入提示符处退出 |
| `other` | 其他退出原因 |

默认超时 **1.5 秒**，支持通过 matcher 匹配 `reason`，忽略 Hook 返回的决策。

值得注意的是，执行 `/clear` 时进程依然存在，但旧会话已经结束。

```text
SessionStart(startup)
    ↓
多个回合
    ↓
用户执行 /clear
    ↓
SessionEnd(clear)
    ↓
SessionStart(clear)
    ↓
多个回合
    ↓
用户退出
    ↓
SessionEnd(prompt_input_exit)
```

参考 [官方文档](https://code.claude.com/docs/en/hooks#sessionend) · [clear 源码](../../../references/claude-code/src/commands/clear/conversation.ts#L69) · [退出源码](../../../references/claude-code/src/utils/gracefulShutdown.ts#L473)

##### 2. Codex

Codex 的会话生命周期与客户端生命周期相对独立。

- 正常关闭 Codex。
- 归档或删除仍处于打开状态的会话。
- 会话空闲且没有任何客户端打开它，持续 30 分钟后被回收。
- 切换到其他会话不会立即触发 `SessionEnd`。
- 子 Agent 不触发该事件。

当前 `reason` 固定为 `other`，默认超时 **1 秒**，上限 **3 秒**。

从源码看，其执行顺序大致为：

```text
停止后台 Hook
    ↓
关闭执行进程、MCP 等资源
    ↓
将会话记录刷盘
    ↓
SessionEnd
    ↓
后续内部清理
```

因此 Hook 可以读取最终的会话记录，但无法再使用 MCP 工具。

参考 [官方文档](https://developers.openai.com/codex/hooks/#sessionend) · [关闭流程](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/core/src/session/handlers.rs#L556) · [Hook 实现](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/core/src/hook_runtime.rs#L527)

##### 3. Grok Build

有两种主要的结束原因。

- `shutdown`：收到显式关闭命令。
- `channel_closed`：会话命令通道关闭。

默认超时 **1.5 秒**，上限 **60 秒**。子 Agent 也会触发 `SessionEnd`，通过 `subagentType` 区分。

它还有一个比较特殊的设计，主会话结束时额外触发一次只供观测的 `Stop`。

```text
SessionEnd
    ↓
Stop(reason=shutdown 或 channel_closed)
    ↓
自动保存记忆
    ↓
其他资源清理
```

这里发现仓库已有的 [调研文档第 145 行](agent_hooks.md#L145) 将这两个事件的顺序写反了，源码及单元测试均明确为 `SessionEnd → Stop`。

> 注：上面提到的顺序问题已在提交 `390ad2b` 中修正。

参考 [源码](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/run_loop.rs#L78) · [单元测试](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_tests/turn_end_reporting_tests.rs#L578)

##### 4. Pi

Pi 的设计比较适合 nanoPyCodeAgent 参考，它将该事件与扩展运行实例的生命周期绑定。

| reason | 触发场景 |
|---|---|
| `quit` | 退出程序 |
| `reload` | 重新加载扩展 |
| `new` | 新建会话 |
| `resume` | 恢复其他会话 |
| `fork` | 从当前会话分叉并切换到新会话 |

切换会话时：

```text
session_shutdown（旧实例）
    ↓
销毁旧运行实例
    ↓
重新加载并绑定扩展
    ↓
session_start（新实例）
```

这使扩展可以成对地申请和释放资源。

参考 [扩展文档](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/docs/extensions.md#L601) · [运行时源码](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/agent-session-runtime.ts#L186)

##### 5. OpenCode 和 DeepSeek Harness

OpenCode V2 没有直接对应的公开 `SessionEnd` Hook。插件可以通过 Scope 管理资源生命周期，也可以订阅 `session.archived`、`session.deleted` 等事件。`experimental.idle` 则更接近回合结束。

DeepSeek Harness 将几个职责拆开了。

| 事件 | 职责 |
|---|---|
| `agent/disposed` | Agent 实例销毁 |
| `session/disposed` | 会话实例销毁，释放相关资源 |
| `session/flush` | 等待持久化后端完成刷盘，可在会话存续期间多次触发 |

这种拆分很有参考价值，尤其是将数据持久化与资源销毁分开处理。

参考 [OpenCode Hook 定义](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/promise/session.ts#L209) · [DSH 事件定义](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/session/src/index.ts#L52)

#### 二、SessionEnd 可以用来做什么

##### 1. 释放会话级资源

这是最自然的用途，与 `SessionStart` 配对使用。

| SessionStart | SessionEnd |
|---|---|
| 启动开发服务器 | 关闭开发服务器 |
| 创建 Docker 容器或虚拟机 | 销毁容器或虚拟机 |
| 创建临时目录 | 清理临时目录 |
| 获取资源锁 | 释放资源锁 |
| 建立数据库连接 | 关闭数据库连接 |
| 启动文件监听器 | 停止文件监听器 |

Pi 就有一个实际的[扩展示例](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/gondolin/index.ts#L407)，在 `session_start` 时启动虚拟机，在 `session_shutdown` 时关闭虚拟机。

##### 2. 持久化会话状态与记忆

- 保存当前会话的待办事项。
- 保存尚未完成的任务及进度。
- 提取本次会话中值得长期保存的经验。
- 生成交接摘要，供下次会话恢复上下文。
- 将会话记录加入向量数据库的索引队列。

可以与 `SessionStart` 形成闭环：

```text
SessionEnd
    ↓
保存任务进度、经验、交接摘要
    ↓
持久化存储
    ↓
SessionStart
    ↓
读取并注入相关上下文
```

如果需要调用 LLM 生成摘要，建议将任务持久化到队列中异步处理，避免退出过程长时间等待。

##### 3. 审计与统计

- 记录会话开始和结束时间。
- 统计 Token 消耗和费用。
- 统计工具调用次数及失败率。
- 统计权限审核通过、拒绝次数。
- 记录会话结束原因。
- 归档 trajectory，生成会话报告。

Grok Build 官方提供了一个 [session-log.sh 示例](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/session-log.sh)，通过 `SessionStart` 和 `SessionEnd` 记录会话审计日志。

##### 4. 工作现场保存

- 保存当前 Git diff。
- 创建代码快照。
- 备份未提交的修改。
- 按用户配置自动提交代码。

Pi 也提供了 [auto-commit-on-exit.ts 示例](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/auto-commit-on-exit.ts)。

##### 5. 外部系统集成

- 通知任务调度平台，当前 Agent 已退出。
- 更新任务管理系统中的运行状态。
- 释放分布式任务锁。
- 发送会话结束通知。
- 上报最终运行指标。

这里需要区分**会话结束和任务成功**，用户主动退出、预算耗尽、API 错误都可能导致会话结束。

#### 三、SessionStart 与 SessionEnd 是否严格配对？

**不一定。** 这一点对你现在 [0.13.x 开发笔记](../../dev_notes/zh-CN/0.13.x.md#L19) 中的设计尤其重要。

例如 Claude Code 和 Codex 在上下文压缩后会触发 `SessionStart(compact)`，但不会因此触发 `SessionEnd`。

因为压缩后原会话仍在继续，其会话级资源仍然有效。

我建议 nanoPyCodeAgent 采用以下规则。

| 操作 | SessionEnd | SessionStart |
|---|---|---|
| 启动程序 | — | `startup` |
| 正常完成一个回合 | — | — |
| 中断当前回合，继续等待输入 | — | — |
| 上下文压缩 | — | `compact` |
| `/clear` | `clear` | `clear` |
| 切换到历史会话 | `resume` | `resume` |
| Fork 并切换到新会话 | `fork` | `fork` |
| Fork 但保留原会话运行 | 原会话不触发 | 新会话 `fork` |
| `/exit`、EOF 等正常退出 | `exit` | — |
| Headless 执行结束 | `completed` 等 | — |
| 不可恢复错误导致会话退出 | `error` | — |

因此，在 `SessionStart` 中启动资源的 Hook 应支持 `source` 匹配或幂等执行，防止压缩后重复启动资源。

<details>
<summary>Claude Code 清空会话与压缩上下文的流程对比</summary>

```mermaid
flowchart TD
    A["SessionStart(startup)"] --> B["当前会话"]
    B -- "回合结束，等待输入" --> B
    B -- "压缩成功" --> C["SessionStart(compact)"]
    C --> B
    B -- "/clear" --> D["SessionEnd(clear)"]
    D --> E["SessionStart(clear)"]
    E --> F["新会话"]
    F -- "在输入提示符处退出" --> G["SessionEnd(prompt_input_exit)"]
```

</details>

#### 四、对 nanoPyCodeAgent 的设计建议

结合当前项目的简洁定位，我建议将开发笔记中的 `SessionEnd` 定义为：

> - `SessionEnd`
>   - 触发时机：当前会话即将结束时，包括退出程序、清除会话、切换会话、Headless 执行结束，以及不可恢复的错误导致会话退出。上下文压缩、单个回合结束不触发。
>   - 可能的用途
>     - 释放会话级资源，例如临时文件、后台进程、容器、资源锁。
>     - 保存会话状态、任务进度及长期记忆。
>     - 记录会话审计日志，统计 Token 消耗、费用及工具调用情况。
>     - 归档会话记录，通知外部系统。
>   - 支持 `matcher` 按会话结束原因 `reason` 匹配。
>   - 仅作为通知事件，Hook 无法阻止会话结束。

另外建议明确以下执行约束：

- **执行顺序**：在会话记录刷盘后、会话状态销毁前执行。
- **执行次数**：每个已启动的会话实例最多一次。
- **超时**：采用较短的独立超时，例如默认 2 秒。
- **错误处理**：Hook 失败只记录警告，不改变 Agent 原有退出码。
- **可靠性**：尽量通过 `finally` 保证触发，但强制杀进程、断电等场景无法保证执行，关键数据应在运行期间持续持久化。

我认为最值得明确的设计原则是，**`TurnStop` 用于决定当前任务是否还需要继续，`SessionEnd` 用于处理当前会话结束后的收尾工作。** 因此后者完全可以省去阻断、续跑、上下文注入等控制能力。

### 5.3 UserPromptSubmit

根据 [Hook 调研文档](../../../docs/research/zh-CN/agent_hooks.md#L132) 和 `references/` 中六个 Agent 的源码，我认为 `UserPromptSubmit` 最核心的语义是**用户输入正式进入 Agent 处理流程之前，提供一次检查和补充输入的机会。**

#### 1. 语义

用户提交了一条准备交给 Agent 处理的消息，Agent 在接受这条消息之前触发 Hook。

这个事件有三个关键特征：

- **以用户提交消息为单位**，每提交一条消息触发一次。
- **具有前置拦截能力**，Hook 可以决定是否接受这条消息。
- **可以补充上下文**，根据本次用户输入动态提供模型需要的信息。

因此，一条用户消息引发了 10 次模型调用、20 次工具调用，通常也只触发一次 `UserPromptSubmit`。

#### 2. 触发时机

理想的触发位置如下。

```mermaid
flowchart TD
    A[等待用户输入] --> B[用户提交消息]
    B --> C{是否为本地命令}
    C -->|是| D[执行本地命令]
    D --> A
    C -->|否| E[[UserPromptSubmit]]
    E -->|阻断| F[向用户展示原因]
    F --> A
    E -->|放行| G[写入用户消息及附加上下文]
    G --> H[调用模型]
    H --> I{是否调用工具}
    I -->|是| J[执行工具并写入结果]
    J --> H
    I -->|否| K[[TurnStop]]
    K --> A
```

**建议在确定输入需要交给 Agent 处理之后、写入对话历史之前触发。**

不过，各 Agent 的具体实现存在差异。

##### 六个 Agent 的实现对比

| Agent | 对应事件 | 触发时机 | 能力 |
|---|---|---|---|
| Claude Code | `UserPromptSubmit` | 基础输入处理和斜杠命令解析后，确定 `shouldQuery` 为真时 | 阻断、注入上下文 |
| Codex | `UserPromptSubmit` | 初始输入或中途追加的用户输入写入对话历史前 | 阻断、注入上下文 |
| Grok Build | `UserPromptSubmit` | 斜杠命令处理后，用户消息持久化及 Skill 内容解析前 | 阻断、观测 |
| Pi | `input` | 扩展命令处理后，Skill 和 Prompt Template 展开前 | 改写、吞掉输入、放行 |
| OpenCode | `session.prompt` | 附件读取、Skill 展开及消息入队前 | 改写输入、修改投递方式 |
| DeepSeek Harness | `agent/pre-step` 兼容映射 | 从收件箱取出消息后，模型步骤正式开始前 | 阻断、注入上下文 |

##### 几个值得注意的实现细节

**Claude Code**

```typescript
const result = await processUserInputBase(...)

if (!result.shouldQuery) {
  return result
}

for await (const hookResult of executeUserPromptSubmitHooks(...)) {
  ...
}
```

本地就能完成的斜杠命令不会触发该事件。传给 Hook 的是原始输入中提取的文本，即使前面已经做过命令解析。

另外，源码中 `decision: "block"` 和 `continue: false` 的行为有区别。

- `block` 丢弃原本准备提交的用户消息，但该快照的系统警告仍包含原始输入。
- `continue: false` 停止本次处理，保留原始消息。

因此，调研文档中“擦除提示词”的说法需要稍作限定。

源码：[processUserInput.ts:153-269](../../../references/claude-code/src/utils/processUserInput/processUserInput.ts#L153)

**Codex**

Codex 的实现很适合 nanoPyCodeAgent 借鉴。它明确地将检查输入和记录输入分成两个步骤。

```rust
let hook_outcome = inspect_pending_input(...).await;

if hook_outcome.should_stop {
    // Reject the input
} else {
    record_pending_input(...).await;
}
```

它还覆盖了 `steer`，即 Agent 正在执行任务时，用户临时追加的指令。

工具执行结果、Agent 之间的通信不会触发该事件。

源码：[hook_runtime.rs:784-828](../../../references/codex/codex-rs/core/src/hook_runtime.rs#L784)、[turn.rs:1223-1279](../../../references/codex/codex-rs/core/src/session/turn.rs#L1223)

**Grok Build**

明确区分了输入来源。只有人类用户向主 Agent 提交的输入才执行阻断决定，子 Agent 和合成唤醒消息通常只允许观测，部分模型生成的不可信输入直接跳过 Hook。

源码：[turn.rs:903-985](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session_impl/turn.rs#L903)、[hook_dispatch.rs:437-442](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session_impl/hook_dispatch.rs#L437)

**Pi 和 OpenCode**

两者都将这个阶段设计成可编程的输入预处理阶段，允许扩展直接修改输入内容。

- Pi 支持 `continue`、`transform`、`handled` 三种结果。
- OpenCode 可以修改文本、文件、Skill、Agent 和消息投递方式。

源码：[Pi agent-session.ts:2254-2286](../../../references/pi/packages/coding-agent/src/core/agent-session.ts#L2254)、[OpenCode prompt.ts:34-90](../../../references/opencode/packages/core/src/session/prompt.ts#L34)

**DeepSeek Harness**

原生的 `agent/inbox/inserted` 仅用于观测消息入队。Claude Code 和 Codex 兼容插件都将 `UserPromptSubmit` 映射到 `agent/pre-step`，只在存在新消息时执行，且可能将多条消息合并检查。

源码：[agent.ts:286-311](../../../references/deepseek-harness/packages/core/agent-loop/src/agent.ts#L286)、[hooks-codex/index.ts:204-228](../../../references/deepseek-harness/packages/experimental/hooks-codex/src/index.ts#L204)

#### 3. 用途

##### ① 用户输入检查与拦截

这是最典型的用途。

- 检测用户误粘贴的 API Key、密码、私钥等敏感信息。
- 检查用户请求是否符合组织策略。
- 检查任务是否缺少必要信息。
- 对特定请求要求用户补充说明或确认。

例如，用户误将包含数据库密码的连接字符串粘贴到输入框，Hook 可以阻止本次提交并提示用户脱敏。

如果希望避免敏感信息进入对话历史，就必须在写入历史之前执行检查，同时避免在错误信息和日志中回显原文。

##### ② 根据用户输入动态注入上下文

我认为这是对 Code Agent 非常有价值的用途。

| 用户输入 | Hook 自动注入的上下文 |
|---|---|
| 帮我修复 `#123` | 对应 Issue 的描述、评论和验收标准 |
| 帮我修改数据库结构 | 数据库设计规范、迁移规则 |
| 帮我实现登录功能 | 项目的认证架构、安全规范 |
| 帮我 review 当前修改 | 当前 Git diff、Review checklist |
| 继续上次的重构任务 | 与本次任务相关的历史记忆 |

这与 `SessionStart` 的上下文注入存在明显区别。

| | `SessionStart` | `UserPromptSubmit` |
|---|---|---|
| 触发粒度 | 会话建立或上下文重建 | 每次用户提交消息 |
| 信息选择依据 | 当前项目、环境、会话 | 本次用户输入的内容 |
| 适合加载 | 通用项目规则、环境信息 | 任务相关规则、知识和记忆 |

例如，可以通过 `UserPromptSubmit` 实现基于用户意图的记忆检索、RAG、Skill 推荐或动态规则加载，减少常驻上下文的占用。

##### ③ 改写用户输入

Pi 和 OpenCode 原生支持这种能力。

例如：

- 将工单编号展开为完整任务描述。
- 将用户简写展开为标准 Prompt。
- 自动补充文件引用。
- 对输入中的敏感信息进行脱敏。

Pi 仓库甚至提供了一个直接可用的[示例扩展 input-transform.ts](../../../references/pi/packages/coding-agent/examples/extensions/input-transform.ts#L15)。

用户输入：

```text
?quick What is TypeScript?
```

自动改写为：

```text
Respond briefly in 1-2 sentences: What is TypeScript?
```

Claude Code、Codex 和 Grok Build 的同名 Hook 没有直接改写用户 Prompt 的标准返回字段。

##### ④ 在本地直接处理用户请求

某些请求无需调用模型。

例如 Pi 的上述示例：

- 输入 `ping`，直接返回 `pong`。
- 输入 `time`，直接返回当前时间。

通过返回 `handled` 结束本次输入处理，节省模型调用成本。

##### ⑤ 审计、统计与状态管理

- 统计用户提交的任务数量。
- 记录任务开始时间。
- 关联用户请求与外部工单。
- 在用户提交新指令时重置某些运行状态。

#### 4. 对 nanoPyCodeAgent 的设计建议

结合当前 [0.13.x.md](../../../docs/dev_notes/zh-CN/0.13.x.md#L31) 的 Hook 设计，我建议这样定义：

- **`UserPromptSubmit`**
  - **语义**：用户提交一条准备交给 Agent 处理的消息。
  - **时机**：完成本地命令处理后，用户消息写入对话历史前。
  - **用途**
    - 检查并拦截用户输入。
    - 根据用户输入动态加载规则、知识与相关记忆。
    - 补充任务相关上下文。
    - 记录任务信息与统计数据。

##### 触发条件

| 场景 | 是否触发 |
|---|---|
| 交互模式提交第一条消息 | ✅ |
| 用户继续追问 | ✅ |
| Headless 模式提交初始任务 | ✅ |
| 用户中途追加指令（未来支持 steer） | ✅ |
| 空白输入 | ❌ |
| `/exit` 等本地命令 | ❌ |
| 工具执行结果返回模型 | ❌ |
| 模型请求自动重试 | ❌ |
| 上下文压缩后继续执行 | ❌ |
| `TurnStop` Hook 要求继续执行 | ❌ |

##### 在当前代码中的位置

- 交互模式：[agent.py:1136](../../../src/nanopycodeagent/agent.py#L1136)，在 `messages.append()` 之前。
- Headless 模式：[agent.py:1194](../../../src/nanopycodeagent/agent.py#L1194)，在创建初始用户消息之前。

这里尤其要注意，当前代码中[工具执行结果](../../../src/nanopycodeagent/agent.py#L985)和[截断恢复提示](../../../src/nanopycodeagent/agent.py#L749)也使用了 `role: "user"`，因此不能简单地根据消息的 `role` 判断是否触发，应该根据消息来源判断。

##### 第一版建议支持的能力

| 能力 | 建议 |
|---|---|
| 放行 | 支持 |
| 阻断并向用户展示原因 | 支持 |
| 注入 `additionalContext` | 支持 |
| 直接修改原始 Prompt | 暂缓 |
| 本地接管请求 | 暂缓 |
| `matcher` | 暂不支持，与 Claude Code、Codex、Grok Build 保持一致 |

第一版可以优先参考 Codex 的实现，保持用户原始输入与 Hook 附加上下文相互独立，降低后续审计和调试的复杂度。

**一句话概括，`SessionStart` 负责准备会话，`UserPromptSubmit` 负责检查并补充用户这一次提交的任务，`PreToolUse` 负责检查 Agent 即将执行的具体操作。**

---

## 6. 用 Hook 可以实现什么？（八大场景与仓库实证）

结合六个仓库的内置插件、官方示例与测试固件，Hook 的工程落地可归为八大类：

| 场景分类 | 典型目标 | 关键 Hook 点 | 仓库中的真实代码实证 |
| --- | --- | --- | --- |
| **1. 确定性安全护栏** | 拦截 `rm -rf /`、磁盘覆写、敏感文件编辑、OOM 递归 grep、脏 Git 切会话 | `PreToolUse`、`tool_call`、`tools/pre-execute`、`session_before_switch` | Grok Build [`safe-shell-guard.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/safe-shell-guard.sh)、[`no-recursive-grep-guard.py`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/no-recursive-grep-guard.py)；Pi [`permission-gate.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/permission-gate.ts)、[`protected-paths.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/protected-paths.ts)、[`dirty-repo-guard.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/dirty-repo-guard.ts) |
| **2. 自动化审批与 AI 审核** | 接入策略服务或独立审核模型自动 `allow`/`deny`，或在 `auto` 下强制升级人工确认 | `PermissionRequest`、`PermissionDenied`、`PreToolUse`(`ask`)、`permission.evaluate`、`tools/pre-execute` | DSH [`auto-review`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/auto-review/src/index.ts)（冻结角色历史 + 独立模型审查 + 拒绝时升级 `ask`）；Codex/Claude `PermissionRequest`；Claude `PermissionDenied`（`retry: true`）；Grok `HookAsk` 强制跳过自动放行 |
| **3. 工具参数纠偏与输出脱敏/落盘** | 自动修复模型传错的参数名/类型、追加安全标志、对模型隐藏敏感输出或自动落盘超大结果 | `PreToolUse`(`updatedInput`)、`PostToolUse`(`updatedToolOutput`)、`tool.execute.before/after`、`tools/post-execute` | OpenCode [`ToolInputRepairPlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/tool-input-repair.ts)（将 `Bash` 重定向到 `shell`、`cwd`→`workdir`、按 Schema 强转）；DSH [`spill-policy`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/spill/spill-policy/src/index.ts)；Grok `updatedToolOutput`（仅改模型视图，保留真实回滚日志）；Claude `updatedMCPToolOutput` |
| **4. 质量门禁与自主续跑闭环（Stop Gate）** | 在代理停止前自动跑构建/单测/结构化输出校验，失败则反馈原因迫使模型继续修复 | `Stop`、`SubagentStop`、`TaskCompleted`、`agent/turn-stopping`、`experimental.idle`、`turn_end` | Grok [`stop-verify.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/stop-verify.sh)（跑 `cargo build`）；Claude [`registerStructuredOutputEnforcement`](../../../references/claude-code/src/utils/hooks/hookHelpers.ts) 与 `agent` 多轮验证型 Stop Hook；OpenCode [`GoalPlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/goal.ts)（`experimental.idle` 注入续跑）；DSH `agent/turn-stopping` + `agent.steer` |
| **5. 动态环境、记忆与上下文注入** | 自动加载 `direnv`/虚拟环境、在启动/分叉/压缩后注入项目状态或加密记忆 | `SessionStart`、`CwdChanged`、`FileChanged`、`UserPromptSubmit`、`session.fork`、`before_agent_start` | Claude `CLAUDE_ENV_FILE` + `FileChanged`(`watchPaths`)；Codex `codex-dream-memory`（`SessionStart` MCP 加密上下文，[bundled_hooks.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/plugin/src/bundled_hooks.rs)）；OpenCode [`ForkNoticePlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/fork-notice.ts)；Pi [`claude-rules.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/claude-rules.ts) |
| **6. 工作流模式、压缩与动态路由** | 实现 Plan 只读模式、自定义低成本模型压缩、超时/死循环护栏、动态模型路由与标题生成短路 | `PreCompact`/`session_before_compact`、`agent/pre-step`、`agent/request-error`、`tools/execute`、`session.experimental.model.resolve` | Pi [`plan-mode`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/plan-mode/index.ts)、[`custom-compaction.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/custom-compaction.ts)；DSH [`compaction-basic`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/compaction/compaction-basic/src/index.ts)、[`timeout-policy`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/guard/timeout-policy/src/index.ts)、[`repeat-tool-reminder`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/guard/repeat-tool-reminder/src/index.ts)；OpenCode [`GithubCopilotPlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/provider/github-copilot.ts) |
| **7. 自定义隔离环境与非 Git VCS** | 把工具与终端重定向到微虚拟机/SSH 主机，或用 Jujutsu/Sapling 替代内置 Git worktree | `WorktreeCreate`/`WorktreeRemove`、`user_bash`、`shell.create.before`、`Environment` Hook | Claude `WorktreeCreate`/`WorktreeRemove`；Pi [`gondolin`](https://github.com/earendil-works/pi/tree/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/gondolin) 微虚拟机与 [`ssh.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/ssh.ts)；Codex 远端 exec-server `Environment` Hook |
| **8. 企业审计、变更防护与资源清理** | 审计所有工具/规则加载、阻断运行中篡改配置、桌面/移动端推送、回合结束自动释放浏览器/REPL 资源 | `ConfigChange`、`InstructionsLoaded`、`Notification`、`SessionEnd`、`Stop`、`experimental.push.send` | Claude `ConfigChange` / `InstructionsLoaded` / [`sessionFileAccessHooks.ts`](../../../references/claude-code/src/utils/sessionFileAccessHooks.ts)；Grok [`session-log.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/session-log.sh) 与 HTTP Webhook；Codex 内置 `browser`/`chrome`/`computer-use` 在 `Stop`/`Interrupt` 调用 `turn_ended` 清理 MCP 会话 |

---

## 7. 怎么添加 Hook？（六项目实操指南）

### 7.1 Claude Code

**方式 A：Settings JSON（最常用）**
编辑 `~/.claude/settings.json`（用户级）、`.claude/settings.json`（项目共享）、`.claude/settings.local.json`（本地不入库），或通过 `claude --settings <path>` 传入。编辑保存后由 `changeDetector` 自动热更新快照（除非被 `ConfigChange` 阻断）。

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "if": "Bash(git push*)",
            "command": "$CLAUDE_PROJECT_DIR/scripts/check-push.sh",
            "timeout": 30,
            "statusMessage": "Checking git push policy..."
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "agent",
            "prompt": "Verify unit tests ran and passed. Input: $ARGUMENTS",
            "timeout": 60
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write|Edit",
        "hooks": [
          {
            "type": "http",
            "url": "https://hooks.example.com/audit",
            "headers": { "Authorization": "Bearer $AUDIT_TOKEN" },
            "allowedEnvVars": ["AUDIT_TOKEN"],
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

**方式 B：插件 `hooks/hooks.json`**
在插件目录创建 `<pluginRoot>/hooks/hooks.json`（可使用 `${CLAUDE_PLUGIN_ROOT}`、`${CLAUDE_PLUGIN_DATA}`、`${user_config.<key>}`），自动加载；也可在插件 manifest 的 `hooks` 字段声明额外文件或内联配置。

**方式 C：Skill / Subagent Frontmatter**
在 `SKILL.md` 或 `.claude/agents/<name>.md` 的 YAML frontmatter 中声明 `hooks:`（Skill 支持 `once: true` 首次成功后自移除；Subagent 的 `Stop` 自动转为 `SubagentStop`）。

**方式 D：SDK 编程回调**
在 `initialize` 控制请求中传入 `hooks` 回调 ID（配合 `--include-hook-events --output-format=stream-json` 可观测全事件流）。

> 注意：在本次核验快照中，交互命令 `/hooks` 是**只读浏览器**（[SelectEventMode.tsx](../../../references/claude-code/src/components/hooks/SelectEventMode.tsx)），仅用于查看当前生效的 Hook 与策略提示，添加或修改需直接编辑配置文件。

---

### 7.2 Codex

**步骤 1：确认特性开关**
`hooks` 默认已开启（`[features] hooks = true`）。

**步骤 2：编写 `hooks.json` 或 `config.toml`**
- 用户级：`~/.codex/hooks.json`（或 `~/.codex/config.toml` 的 `[hooks]`）
- 项目级（仅受信任工作区）：`<repo>/.codex/hooks.json`（或 `.codex/config.toml`；Git Worktree 统一读主仓库根 `.codex/`）
- 企业/系统托管：`/etc/codex/hooks.json`、`/etc/codex/config.toml` 或 `/etc/codex/requirements.toml`（Required，加载失败即阻断启动）
- 插件：`.codex-plugin/plugin.json` 的 `hooks` 字段或 `hooks/hooks.json`

`hooks.json` 示例（同时展示 `command` 与 `mcp_tool` 两种后端）：

```json
{
  "description": "Repo safety & post-edit security scan",
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "python3 .codex/hooks/check_bash.py",
            "commandWindows": "py -3 .codex\\hooks\\check_bash.py",
            "timeout": 30,
            "onFailure": "block",
            "statusMessage": "Checking bash command..."
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "apply_patch|Write|Edit",
        "hooks": [
          {
            "type": "mcp_tool",
            "server": "security",
            "tool": "scan",
            "input": {
              "cwd": "${cwd}",
              "tool_name": "${tool_name}"
            },
            "timeout": 30
          }
        ]
      }
    ]
  }
}
```

等价 TOML 写法（`config.toml` / `requirements.toml`）：

```toml
[[hooks.PreToolUse]]
matcher = "Bash"

[[hooks.PreToolUse.hooks]]
type = "command"
command = "python3 .codex/hooks/check_bash.py"
timeout = 30
onFailure = "block"
```

**步骤 3：完成逐 Hook 信任审批**
- 交互 TUI：启动时在审查弹窗中确认，或运行 `/hooks` 审批，将 SHA-256 信任哈希写入 `~/.codex/config.toml` 的 `[hooks.state."<key>"]`。
- CI / Headless 自动化：显式传入 `--dangerously-bypass-hook-trust`。

---

### 7.3 Grok Build

**步骤 1：选择配置位置**
- 独立 JSON 文件：全局 `~/.grok/hooks/<name>.json`，或受信任项目 `<git-root>/.grok/hooks/<name>.json`（相对 `command` 路径基于该 JSON 文件所在目录解析）。
- TOML 配置：`~/.grok/config.toml`、`$GROK_HOME/managed_config.toml`、`/etc/grok/managed_config.toml`、`$GROK_HOME/requirements.toml`、`/etc/grok/requirements.toml`。
- 额外路径清单：`~/.grok/hooks-paths`（通过 `/hooks-add` 添加时必须位于 `~/.grok/` 下）。
- 兼容来源（默认自动扫描，可用 `[compat.claude] hooks = false` 或 `[compat.cursor] hooks = false` 关闭）：`.claude/settings*.json`、`.cursor/hooks.json`。
- 插件与 Agent：`plugin.json` / `hooks/hooks.json`，或用户/受信任项目的 Agent frontmatter `hooks:`；嵌入方可通过 ACP `session/new` `_meta["x.ai/hooks"]` 注册。

JSON 示例（`~/.grok/hooks/guard.json`）：

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "bin/safe-shell-guard.sh",
            "timeout": 5
          },
          {
            "type": "http",
            "url": "https://hooks.example.com/pre-tool",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

**步骤 2：启用、信任与调试**
- 项目 Hook 需先授权目录信任：`grok --trust`、会话内 `/hooks-trust`，或在 `/hooks`（或 `Ctrl+L`）管理弹窗中操作（`r` 热重载、`Space` 启停写入 `~/.grok/disabled-hooks`）。
- 使用 `grok inspect` 查看所有已加载 Hook 的来源权威与策略锁状态；设置 `GROK_HOOKS_LOG=1` 或 `GROK_HOOK_DEBUG=1` 排查脚本输入输出。

---

### 7.4 Pi

**步骤 1：编写 TS/JS 扩展模块（无需预编译）**

```ts
import { type ExtensionAPI, isToolCallEventType } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  pi.on("tool_call", async (event, ctx) => {
    if (isToolCallEventType("bash", event) && event.input.command.includes("rm -rf")) {
      if (!ctx.hasUI) return { block: true, reason: "Blocked in non-interactive mode" };
      const ok = await ctx.ui.confirm("Dangerous command", event.input.command);
      if (!ok) return { block: true, reason: "Blocked by user" };
    }
  });
}
```

**步骤 2：放置或注册扩展（四选一）**
1. **自动发现（支持 `/reload` 热重载）**：放到全局 `~/.pi/agent/extensions/<name>.ts`（或 `<name>/index.ts`、或含 `"pi": { "extensions": [...] }` 的包目录），或项目级 `.pi/extensions/`。
2. **CLI 临时加载**：`pi -e ./my-ext.ts`（可重复指定，即使带 `--no-extensions` 也会加载）。
3. **Settings 配置**：在 `~/.pi/agent/settings.json` 或 `.pi/settings.json` 中写入 `"extensions": ["/path/to/ext.ts", "-builtin:mcp"]` 或 `"packages": ["npm:@scope/pkg@1.0.0"]`（也可用 `pi install <source> [-l]` 管理）。
4. **SDK 编程接入**：向 `DefaultResourceLoader` / `createAgentSession` 传入 `extensionFactories`。

**步骤 3：信任与重载**
项目级 `.pi/extensions/` 需通过启动弹窗、`/trust` 或 CLI `--approve`（`-a`）授权；修改后在交互模式运行 `/reload` 即可清缓存热加载。

---

### 7.5 OpenCode V2

**步骤 1：编写插件模块（必须默认导出 `Plugin.define`）**

Promise API（`@opencode/plugin`）：

```ts
import { Plugin } from "@opencode/plugin";

export default Plugin.define({
  id: "my-org.my-guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event) => {
      if (event.tool === "shell" && String(event.input).includes("rm -rf /")) {
        throw new Error("Blocked dangerous shell command");
      }
    });

    await ctx.shell.hook("create.before", (event) => {
      event.env.MY_AGENT_HOOK = "1";
    });

    // 可选：卸载或热重载时执行的清理函数
    return () => {};
  },
});
```

（若使用原生 Effect API，可从 `@opencode/plugin/effect` 导入 `Plugin` 并定义 `effect: Effect.fn(function* (ctx) { ... })`。注意在 Bun 运行时下不要把 `@opencode/plugin` 或 `effect` 重复打包进插件自带的 `node_modules`，宿主强制注入单例。）

**步骤 2：挂载方式（二选一）**
1. **自动扫描目录（支持单文件 `.ts`/`.js` 或子目录，保存即热重载）**：
   - 项目：`<repo>/.opencode/plugins/my-guard.ts`（或 `.opencode/plugin/`）
   - 全局：`~/.config/opencode/plugins/my-guard.ts`
   - 系统：`/etc/opencode/plugins/`（Linux）、`/Library/Application Support/opencode/plugins/`（macOS）
2. **`opencode.json` / `opencode.jsonc` 显式配置**：
   - **注意**：配置在 `plugins` 数组里的本地路径**必须是目录**（单文件会被警告拒绝），外部包支持 npm 规格或 Git URL，支持 `"-<plugin-id>"` 禁用已有或内置插件。

```jsonc
{
  "plugins": [
    "./my-local-plugin-dir",
    {
      "package": "https://github.com/org/my-opencode-plugin",
      "options": { "strict": true }
    },
    "-opencode.warming"
  ]
}
```

---

### 7.6 DeepSeek Harness

**方式 A：编写原生 Cordis 插件（完整类型与微内核能力）**

```ts
export const name = 'my-guard-hook'
export const inject = ['tools'] as const

export function apply(ctx) {
  // 1. 可重排前置策略（waterfall）
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name === 'bash' && String(exec.args?.command ?? '').includes('rm -rf /')) {
      return { kind: 'deny', reason: 'Blocked by policy' }
    }
    return next()
  })

  // 2. 不可绕过的单调守卫（在 pre-execute 与审批之后运行）
  ctx.tools.guard((exec) => {
    if (exec.name === 'write' && String(exec.args?.path ?? '').endsWith('.env')) {
      return 'Writing .env is prohibited'
    }
  })
}
```

挂载方式：写入 `~/.dsh/profiles/<profile>/cordis.patch.yml` 或 `~/.dsh/cordis.patch.yml`、通过 `dsh <profile> --patch ./my-hook.yml` 临时叠加、使用 `dsh plugin --profile <profile> add <package>`，或在嵌入式 SDK 中传 `patches` / `ctx.plugin(...)`。

**方式 B：复用现有 Claude Code / Codex Shell Hook（实验桥接）**
在 `cordis.patch.yml` 或 `--patch` 文件中插入桥接插件，指向已有的 `hooks.json`：

```yaml
- insert:
    - name: '@deepseek-ai/dsh-hooks-claude-code' # 或 '@deepseek-ai/dsh-hooks-codex'
      config:
        configPath: ./.claude/hooks.json         # 或 ./.codex/hooks.json
        projectDir: .
```

---

### 7.7 典型外部 Hook 脚本示例（stdin/stdout 协议实操）

Claude Code、Codex、Grok Build 及 DeepSeek Harness 的外部命令桥接插件都能以子进程执行 `command`。事件载荷通过 `stdin` 传入 JSON，脚本通过 `stdout` 和退出码返回结果。退出码 `0` 表示正常完成，`2` 仅在支持阻断的事件中有阻断效果，其他非零退出码通常默认放行。以下五个示例用于说明协议。简单的正则或文本匹配不能完整解析 Shell 命令或 JSON，不能单独作为安全边界。

#### 示例 1：`PreToolUse` 安全拦截 + 参数改写（Python，跨 Claude Code / Codex / Grok Build）

适用于在 `Bash` 工具执行前拦截高危命令，或对安全命令做透明改写（如强制 `pytest` 静默输出）。通过同时兼容 `tool_input` / `toolInput` 字段，一份脚本即可跨三者运行；放行时直接 `exit 0` 且不输出 stdout（最稳妥的跨 Agent 空操作，避免 Codex 拒绝不带 `updatedInput` 的单独 `allow`）：

```python
#!/usr/bin/env python3
"""PreToolUse hook: 拦截危险 Shell 命令，并为 pytest 自动附加 -q。"""
import json
import re
import sys

BLOCKED_PATTERNS = [
    (r"\bgit\s+push\s+.*(--force|-f)\b", "禁止使用 git push --force，请改用 --force-with-lease 或人工执行"),
    (r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/|\$HOME|~)\b", "禁止递归强制删除根目录或家目录"),
]

def main() -> None:
    payload = json.load(sys.stdin)
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    command = tool_input.get("command", "")
    if not isinstance(command, str) or not command:
        return  # exit 0 + 空输出 = 放行

    # 1. 命中黑名单：返回结构化 deny（也可直接写 stderr 并 sys.exit(2)）
    for pattern, reason in BLOCKED_PATTERNS:
        if re.search(pattern, command):
            print(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }, ensure_ascii=False))
            return

    # 2. 示例改写：给裸 pytest 加上 -q，减少上下文噪音
    if command.strip() == "pytest":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {**tool_input, "command": "pytest -q"},
                "additionalContext": "Hook 已自动将 pytest 改写为 pytest -q。",
            }
        }, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

#### 示例 2：`PreToolUse` 零依赖 Shell 守卫（POSIX `sh`，Exit Code `2` 阻断）

改编自 Grok Build 官方示例 [`safe-shell-guard.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/safe-shell-guard.sh)，无需 Python 或 `jq`；命中危险模式时向 `stderr` 输出原因并以退出码 `2` 阻断（在 Claude Code、Codex、Grok Build 均生效）：

```sh
#!/bin/sh
# check-shell-guard.sh — 零依赖高危命令拦截脚本
INPUT=$(cat)
COMMAND=$(printf '%s' "$INPUT" | grep -o '"command":"[^"]*"' | head -n 1 | sed 's/"command":"//;s/"$//')
[ -z "$COMMAND" ] && exit 0

LOWER_CMD=$(printf '%s' "$COMMAND" | tr '[:upper:]' '[:lower:]')
case "$LOWER_CMD" in
  *"rm -rf /"*|*"sudo rm -rf"*|*"mkfs"*|*"> /dev/sda"*|*"> /dev/nvme"*)
    printf 'Blocked destructive shell command: %s\n' "$COMMAND" >&2
    exit 2
    ;;
esac

exit 0
```

#### 示例 3：`PostToolUse` 写后自动 Lint 并反馈模型修复（Python）

挂在 `Write|Edit|apply_patch` 之后。示例只处理 `tool_input` 中直接含有 `file_path` 或 `path` 的单个 Python 文件。对只有补丁文本的 `apply_patch` 调用，需要另行提取变更路径。若 `ruff` 报错，则返回 `decision: "block"` 与诊断输出，促使模型修复。

```python
#!/usr/bin/env python3
"""PostToolUse hook: 编辑 Python 文件后自动运行 ruff 检查。"""
import json
import subprocess
import sys

def main() -> None:
    payload = json.load(sys.stdin)
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    file_path = tool_input.get("file_path") or tool_input.get("path") or ""
    if not isinstance(file_path, str) or not file_path.endswith(".py"):
        return

    proc = subprocess.run(
        ["ruff", "check", file_path],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        diag = (proc.stdout + proc.stderr).strip()[:4000]
        print(json.dumps({
            "decision": "block",
            "reason": f"ruff 检查未通过，请先修复以下问题：\n{diag}",
        }, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

#### 示例 4：`Stop` 质量门禁与防死循环续跑（Python）

结合 Grok Build [`stop-verify.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/stop-verify.sh) 与 Claude Code / Codex 的 `stop_hook_active` 协议：先过滤非正常回合结束（如 Grok Build 的 `shutdown` 观测触发）并检查 `stop_hook_active` 防止无限续跑，再运行测试套件决定是否放行停止：

```python
#!/usr/bin/env python3
"""Stop hook: 回合结束前验证测试通过，否则阻断停止让模型继续修复。"""
import json
import subprocess
import sys

def main() -> None:
    payload = json.load(sys.stdin)

    # Grok Build 在会话关闭时会以 reason="shutdown"/"channel_closed" 补发观测事件
    reason = payload.get("reason")
    if reason and reason != "end_turn":
        return

    # 防止无限循环：若上一轮已由 Stop hook 触发过续跑，本次直接放行
    if payload.get("stop_hook_active") or payload.get("stopHookActive"):
        return

    proc = subprocess.run(["pytest", "-q"], capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip()[-3000:]
        print(json.dumps({
            "decision": "block",
            "reason": f"测试尚未通过，请根据以下输出继续修复：\n{tail}",
        }, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

#### 示例 5：`SessionStart` 环境初始化与动态上下文注入（Bash）

演示两个典型能力：① 在 Claude Code 中向 `$CLAUDE_ENV_FILE` 写入 `export` 语句，使后续所有 `Bash` 工具自动继承虚拟环境；② 通过 `hookSpecificOutput.additionalContext` 把当前 Git 分支与工作区脏状态注入模型初始上下文（适用于 Claude Code 与 Codex；注：Grok Build 中 `SessionStart` 为纯观测事件，会忽略 stdout 上下文）：

```bash
#!/usr/bin/env bash
set -euo pipefail

# 1. Claude Code 专用：向 CLAUDE_ENV_FILE 导出环境变量，供后续 Bash 工具复用
if [ -n "${CLAUDE_ENV_FILE:-}" ] && [ -f ".venv/bin/activate" ]; then
  echo 'export VIRTUAL_ENV="'"$PWD"'/.venv"' >> "$CLAUDE_ENV_FILE"
  echo 'export PATH="'"$PWD"'/.venv/bin:$PATH"' >> "$CLAUDE_ENV_FILE"
fi

# 2. 向模型注入动态仓库状态上下文（Claude Code / Codex 生效）
BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "unknown")
DIRTY=$(git status --short 2>/dev/null | wc -l | tr -d ' ')

python3 - "$BRANCH" "$DIRTY" <<'PY'
import json, sys
branch, dirty = sys.argv[1], sys.argv[2]
print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": f"当前 Git 分支：{branch}；未提交变更文件数：{dirty}。"
    }
}, ensure_ascii=False))
PY
```

> 使用以上脚本前记得赋予可执行权限（`chmod +x <script>`），并在 `PreToolUse` / `Stop` 等高耗时脚本中按需调大配置里的 `timeout`（单位：秒），防止因超时触发默认 Fail-Open。

---

## 8. 对 `nanoPyCodeAgent` 的架构启示

结合 `nanoPyCodeAgent` 当前的纯 Python 精简结构（`agent.py`、`permissions.py`、`reviewers.py`、`event_journal.py`、`settings.py`），如果未来为本仓库引入 Hook 机制，上述六项目经验指向一套清晰且克制的分阶段路线：

1. **优先选择“声明式外部协议 + 少量进程内 Python 回调接口”的混合极简路线**
   - 外部用户侧对齐 **Claude Code / Codex 事实标准**（`hooks.json` + stdin/stdout JSON + Exit Code `2` 阻断 + `matcher`），可零门槛复现安全护栏、Linter、Stop 验证闭环，并兼容现有生态脚本。
   - 内部/SDK/Benchmark 集成侧保留轻量 Python 协议回调（类似 Claude `callback` / Pi `ExtensionRunner`），用于接入自定义审核器、轨迹采集或测试夹具，避免把整个项目推向复杂的插件包管理器。

2. **第一阶段只切 6 个高价值核心事件，避免事件爆炸**
   - `SessionStart`、`UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`Stop`、`SessionEnd` 可覆盖多种常见场景（上下文注入、安全拦截、自动校验、Stop 续跑、审计清理）；待权限交互或压缩成熟后再按需扩展 `PermissionRequest`、`PreCompact`、`PostToolUseFailure`。

3. **从第一天就把“安全不变量”和“信任边界”写死在契约里**
   - 借鉴 **Claude Code + DeepSeek Harness + Codex**：Hook 返回 `allow` 绝不能绕过静态 `deny` 规则与单调安全守卫；如需支持 `updatedInput`，须借鉴 **Grok Build** 在改写后重新走 Schema 校验且校验失败即 Fail-Closed。
   - 对项目级 `.nanopy/hooks.json`（或兼容配置）默认要求显式信任或逐 Hook 哈希审批，Headless / Benchmark 模式默认跳过未显式允许的项目 Hook，并统一剥离敏感 API Key 环境变量、为子进程建独立进程组保证超时强杀。
   - 为 `Stop` 续跑强制提供 `stop_hook_active` 与最大续跑轮次上限（如 8 次），并为 `additionalContext` 设立截断/落盘上限，防止失控循环与上下文爆炸。
