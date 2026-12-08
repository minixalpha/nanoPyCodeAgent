# Code Agent Hook 机制深度调研

> 本文件为**中文源文件**（source of truth）；对应英文版 `../en/agent_hooks.md` 尚未生成，合入 PR 前需按仓库规范据此全文翻译生成。调研日期：**2026-12-07**。

## 1. 调研范围与核验口径

本文对仓库 `references/` 目录下的全部六个 Code Agent 代码快照进行源码级调研，系统回答四个核心问题：

1. **为什么 Code Agent 需要 Hook 机制？**
2. **主流实现采用怎样的架构设计？**
3. **用 Hook 实际可以实现什么能力？**
4. **在各个项目中具体怎么添加 Hook？**

本次仅对本地干净的 `references/` 快照做只读核验，未执行 `git fetch` 或远端拉取，也不运行真实模型或安全绕过实验。下列 Git 提交固定了本文所核验的代码版本，**不代表调研日各项目的最新远端提交或最新正式发布版**。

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

尽管各项目事件命名与粒度不同，但核心挂载点都落在同一条 Agent 执行主干上：

```mermaid
flowchart LR
    S["会话启动 / 信任<br/>SessionStart · Setup<br/>project_trust · agent/created"]
    I["用户输入入队<br/>UserPromptSubmit<br/>input · session.prompt"]
    C["上下文与请求组装<br/>before_agent_start · context<br/>agent/pre-step · PreModelRequest"]
    M["模型调用与重试<br/>before_provider_request · llm/stream<br/>PostModelRequest · session.retry"]
    T1["工具调用前拦截<br/>PreToolUse · tool_call<br/>tool.execute.before · tools/pre-execute"]
    P["权限与审批门禁<br/>PermissionRequest · PermissionDenied<br/>permission.evaluate · tools.guard"]
    T2["工具执行与包装<br/>tools/execute · shell.create.before<br/>user_bash"]
    T3["工具调用后处理<br/>PostToolUse · PostToolUseFailure<br/>tool_result · tool.execute.after"]
    G["回合收敛门禁<br/>Stop · SubagentStop · turn_end<br/>experimental.idle · agent/turn-stopping"]
    K["维护与会话结束<br/>PreCompact · PostCompact<br/>ConfigChange · FileChanged · SessionEnd"]

    S --> I --> C --> M --> T1 --> P --> T2 --> T3 --> C
    M --> G
    G -- "阻断 / 注入续跑" --> C
    G -- "放行收敛" --> K
```

### 3.4 六大关键架构设计权衡

对比六个实现，可以看到设计 Hook 系统时必须显式做出的六个架构抉择：

1. **决策优先级与“不可绕过不变量”**
   - 多个 Hook 同时命中时，声明式流派统一采用严格性偏序：**`deny/block > ask > allow`**（Claude Code、Codex、Grok Build、DSH 外部桥）。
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
     - **Pi**：`tool_call` 与 `user_bash` 不捕获异常，直接导致工具调用报错拦截。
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

### 4.1 Claude Code

Claude Code 是声明式 Hook 协议的事实定义者，在本次核验快照中拥有最丰富的企业策略控制和最多样的执行后端。

#### 架构与加载管线
- **五层配置合并**：按 `userSettings`（`~/.claude/settings.json`）→ `projectSettings`（`.claude/settings.json`）→ `localSettings`（`.claude/settings.local.json`）→ `flagSettings`（`--settings`）→ `policySettings`（远端托管 > MDM > `managed-settings.json` + `managed-settings.d/*.json` > Windows HKCU）合并数组并去重（[constants.ts](../../../references/claude-code/src/utils/settings/constants.ts)、[settings.ts](../../../references/claude-code/src/utils/settings/settings.ts)）。
- **三类扩展挂载点**：运行时由 `getHooksConfig`（[hooks.ts](../../../references/claude-code/src/utils/hooks.ts)）按顺序汇总三部分：启动时通过 `captureHooksConfigSnapshot()` 冻结的配置快照（[hooksConfigSnapshot.ts](../../../references/claude-code/src/utils/hooks/hooksConfigSnapshot.ts)）、全局注册表 `STATE.registeredHooks`（插件 `hooks/hooks.json` + SDK `callback` + 内部回调）、以及 `appState.sessionHooks`（Skill 与 Subagent Markdown frontmatter 注入的会话级 Hook，[registerSkillHooks.ts](../../../references/claude-code/src/utils/hooks/registerSkillHooks.ts)、[registerFrontmatterHooks.ts](../../../references/claude-code/src/utils/hooks/registerFrontmatterHooks.ts)）。
- **去重策略**：按 `pluginRoot/skillRoot` 命名空间 + 类型特定签名（如 `command` 的 `shell + command + if`）去重，后声明者胜出；不同插件共享 `${CLAUDE_PLUGIN_ROOT}/hook.sh` 不会碰撞，而 `user`/`project`/`local` 重复声明的同一命令会折叠为一次执行。

#### 27 个标准事件与特色机制
完整事件列表定义于 [coreSchemas.ts](../../../references/claude-code/src/entrypoints/sdk/coreSchemas.ts)：
- **工具与权限（5）**：`PreToolUse`、`PostToolUse`、`PostToolUseFailure`、`PermissionRequest`、`PermissionDenied`（自动分类器拒绝时触发，返回 `retry: true` 可提示模型重试）。
- **会话、提示词与停止（7）**：`SessionStart`、`Setup`（`--init` / `--maintenance`）、`SessionEnd`、`UserPromptSubmit`、`Stop`、`StopFailure`（API 错误结束时触发，避免死循环重试）、`Notification`。
- **多代理与任务协作（5）**：`SubagentStart`、`SubagentStop`（Agent frontmatter 中的 `Stop` 自动转为 `SubagentStop`）、`TeammateIdle`、`TaskCreated`（阻断时直接删除刚建任务并抛错）、`TaskCompleted`。
- **压缩、MCP 交互与环境变化（10）**：`PreCompact`（源码中将 stdout 拼接为 `newCustomInstructions`，注意实现并未实际按 exit 2 阻断压缩）、`PostCompact`、`Elicitation`、`ElicitationResult`、`ConfigChange`（可阻断非 `policy_settings` 的实时配置变更）、`InstructionsLoaded`、`WorktreeCreate` / `WorktreeRemove`（可替换内置 Git worktree 逻辑）、`CwdChanged`、`FileChanged`（结合 `chokidar` 静态或通过 `watchPaths` 动态监听文件变化）。
- **其他非 `HOOK_EVENTS` 入口**：`StatusLine`、`FileSuggestion` 以及仅内部使用的 `PostSamplingHook`（[postSamplingHooks.ts](../../../references/claude-code/src/utils/hooks/postSamplingHooks.ts)，供 SessionMemory、MagicDocs、SkillImprovement 使用）。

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
- **Feature 开关**：`Feature::CodexHooks`（配置键 `hooks`，旧别名 `codex_hooks`），已为 `Stage::Stable` 且默认开启（[features/src/lib.rs](../../../references/codex/codex-rs/features/src/lib.rs)）。关闭时仍保留内部白名单 `builtin` 插件 Hook。
- **分层发现与去重策略**：按 `Managed Requirements` → 启用的 `ConfigLayerStack`（`PackagedDefaults` → `Mdm` → `System` → `EnterpriseManaged` → `User` → `Project` → `SessionFlags` → `LegacyManaged`）→ 启用插件 → 运行时动态覆盖（远端 `Environment` Hook 与 `ExecutorScoped` 清理 Hook）顺序追加，**普通 Hook 不做去重**（全部执行，[discovery.rs](../../../references/codex/codex-rs/hooks/src/engine/discovery.rs)、[dispatcher.rs](../../../references/codex/codex-rs/hooks/src/engine/dispatcher.rs)）。每层可写 `hooks.json` 或 `config.toml` 的 `[hooks]`（同时非空时两者都加载并发出警告）；链接 Git Worktree 会把项目 Hook 目录重定向回**主工作树根的 `.codex/`**（[config/src/loader/mod.rs](../../../references/codex/codex-rs/config/src/loader/mod.rs)）。

#### 14 个标准事件与执行模型
定义于 [codex-rs/hooks/src/lib.rs](../../../references/codex/codex-rs/hooks/src/lib.rs)：
- **9 个支持 Matcher 的事件**：`PreToolUse`、`PermissionRequest`、`PostToolUse`（仅工具成功时触发）、`PreCompact`、`PostCompact`、`SessionStart`、`SessionEnd`、`SubagentStart`、`SubagentStop`。工具匹配内置别名映射：`exec_command` → `Bash`，`apply_patch` 附加 Claude 兼容别名 `Write`/`Edit`，`spawn_agent` 附加 `Agent`，MCP 工具规范为 `mcp__<server>__<tool>`（[hook_names.rs](../../../references/codex/codex-rs/core/src/tools/hook_names.rs)）。
- **5 个忽略 Matcher 的事件**：`UserPromptSubmit`、`PreModelRequest`、`PostModelRequest`（覆盖 `sampling` 与前后台压缩请求，同步 MCP Hook 可通过 `structuredContent.extra_codex_rollout_budget_units` 上报额外预算消耗）、`Stop`、`Interrupt`。
- **传统兼容**：保留顶级 `notify = [...]`（`AfterAgent`），在 `Stop` 之后异步 fire-and-forget 触发（[legacy_notify.rs](../../../references/codex/codex-rs/hooks/src/legacy_notify.rs)）。
- **两类受支持后端**：
  - `command`：支持跨平台 `commandWindows` 覆盖、Unix 新会话进程组清理、Windows `JobObject` + PowerShell 退出码保留包装（防止 exit `2` 被吞为 `1`）、默认 600s 超时（`SessionEnd`/`Interrupt` 默认 1s 上限 3s）。
  - `mcp_tool`（除 `SessionEnd` 外全事件可用，[mcp_runner.rs](../../../references/codex/codex-rs/hooks/src/engine/mcp_runner.rs)）：支持 `${field.nested}` 参数模板替换（纯占位符保持原 JSON 类型），文本输出复用命令解析器；在同步 `SessionStart` 中还支持加密内容块 `EncryptedContent`（上限 40,000 字节）。
  - `prompt` 与 `agent` 仅做反序列化兼容，发现阶段报错拒绝；无 `http` 后端。
- **并发与输出解析**：同步 Hook 通过 `FuturesUnordered` 并行执行，再按 `configured_order` 归并（`PreToolUse` 的 `updatedInput` 取最后完成者；`PermissionRequest` 任意 `Deny` 立即胜出）；全部 24 份输入/输出 Draft-07 Schema 严格校验且 `deny_unknown_fields`（[schema.rs](../../../references/codex/codex-rs/hooks/src/schema.rs)）。支持 `onFailure: "block"` 显式切换 Fail-Closed，以及超过 `additionalContextLimit`（默认 2,500 tokens）时自动落盘截断（[output_spill.rs](../../../references/codex/codex-rs/hooks/src/output_spill.rs)）。

#### 安全与信任边界
- **逐 Hook 哈希审批**：所有非托管、非内置 Hook 均按规范化 TOML 计算 SHA-256，持久化在用户级 `[hooks.state."<key>"]`（仅从 `User` 与 `SessionFlags` 层读取，项目与插件层无法自批准，[config_rules.rs](../../../references/codex/codex-rs/hooks/src/config_rules.rs)）。未审批（`Untrusted`）或内容变更（`Modified`）的 Hook 运行时跳过，自动化场景需显式传 `--dangerously-bypass-hook-trust`。
- **插件包运行时完整性校验**：插件 Hook 除声明哈希外，**每次执行时**都实时计算整个插件根目录的 SHA-256 树哈希（`codex-plugin-bundle-v1`，拒绝符号链接与特殊文件，[plugin_trust.rs](../../../references/codex/codex-rs/hooks/src/engine/plugin_trust.rs)、[plugin_fingerprint.rs](../../../references/codex/codex-rs/hooks/src/engine/plugin_fingerprint.rs)）。
- **未信任项目与企业策略**：未信任目录的 `ConfigLayerEntry` 被禁用，其 `.codex/hooks.json` 自动忽略；`requirements.toml` 中的 `allow_managed_hooks_only = true` 封锁所有非托管 Hook，且 `Required` 托管 Hook 任何加载错误都会在启动时 Fail-Closed。
- **环境变量清理**：子进程先 `env_clear()` 再重放快照，严格剥离 `NON_INHERITABLE_ENV_VARS`（含 exec-server、Guardian API Key、SPIFFE/OIDC 凭据等，[command_runner.rs](../../../references/codex/codex-rs/hooks/src/engine/command_runner.rs)）。

---

### 4.3 Grok Build

Grok Build 在 `xai-grok-hooks` 中构建了高度贴近 Claude Code 与 Cursor 生态的声明式系统，同时在**系统级安全隔离（`bwrap` + `seccomp` + SSRF）、模型视角输出替换以及 ACP 嵌入协议**上做得非常扎实。

#### 架构与加载管线
- **多源权威去重**：由 `assemble_hooks`（[discovery.rs](../../../references/grok-build/crates/codegen/xai-grok-hooks/src/discovery.rs)）按顺序聚合：5 层 TOML（`SystemManaged=7 > Requirements=6 > SignedRequirements=5 > Managed=4 > UserRequirements=3 > User=2`）、全局文件（`$GROK_HOME/hooks/*.json`、`$GROK_HOME/hooks-paths`、兼容 `~/.claude/settings*.json` 与 `~/.cursor/hooks.json`）、受信任仓库项目文件（`<git-root>/.grok/hooks`、`.claude/settings*.json`、`.cursor/hooks.json`），随后叠加插件 Hook 与 Subagent frontmatter Hook。
- **去重键**：`(canonical_event, command_raw, url_raw, configured_matcher)`，冲突时高权威等级胜出，同级先声明者胜出。
- **双向别名兼容**：事件键同时支持 `snake_case`、`PascalCase`、`camelCase` 以及 Cursor 事件名（如 `beforeSubmitPrompt`、`beforeShellExecution`、`afterFileEdit`）；工具 Matcher 通过 [claude_alias.rs](../../../references/grok-build/crates/codegen/xai-grok-tools/src/types/claude_alias.rs) 自动做 Claude ⇄ Grok 工具名双向扩展（如 `Bash` ⇄ `run_terminal_command`，`Edit`/`Write` ⇄ `search_replace`/`hashline_edit`）。

#### 15 个规范事件与执行后端
定义于 [xai-grok-hooks/src/event.rs](../../../references/grok-build/crates/codegen/xai-grok-hooks/src/event.rs)：
- **事件全集**：`SessionStart`、`UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`PostToolUseFailure`、`PermissionDenied`、`Stop`、`StopFailure`、`StopCancelled`、`Notification`、`SubagentStart`、`SubagentStop`（折叠旧别名 `SubagentEnd`）、`PreCompact`、`PostCompact`、`SessionEnd`。
- **互斥回合终结与续跑上限**：同一回合内 `Stop`、`StopFailure`、`StopCancelled` 互斥最多触发一次；`Stop`/`SubagentStop` 续跑硬上限 `MAX_STOP_HOOK_CONTINUATIONS_PER_TURN = 8`（[stop_gate.rs](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session_impl/stop_gate.rs)）；`StopFailure`/`StopCancelled` 走异步 FIFO `TurnEndQueue` 防止卡死用户中断。
- **两大用户后端 + 两类配套机制**：
  1. `command`（[runner/command.rs](../../../references/grok-build/crates/codegen/xai-grok-hooks/src/runner/command.rs)）：含 Shell 元字符时先做未解析环境变量预检再交由 Shell 执行，否则按相对 `source_dir` 直接 `exec`；独立进程组退出/超时强杀整棵进程树。
  2. `http`（[runner/http.rs](../../../references/grok-build/crates/codegen/xai-grok-hooks/src/runner/http.rs)）：仅限 HTTPS、禁止重定向、SSRF 私网拦截，请求体采用 camelCase + Claude snake_case 双字段兼容信封（`hookEventName: "pre_tool_use"` 与 `hook_event_name: "PreToolUse"` 并存）。
  3. **ACP 客户端 Hook**（[acp_session/hooks.rs](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session/hooks.rs)）：嵌入方通过 `session/new` `_meta["x.ai/hooks"]` 注册，Gate 事件并行反向 RPC `x.ai/hooks/run`，Observe 事件发 `x.ai/hooks/event` 通知。
  4. **Pager 通知 Hook**：`[[ui.notifications.hooks]]` 独立通道（[notifications/hooks.rs](../../../references/grok-build/crates/codegen/xai-grok-pager/src/notifications/hooks.rs)）。
- **精细化语义**：
  - `PreToolUse` 支持 `allow`/`deny`/`ask`/`defer`、`updatedInput`（校验失败 Fail-Closed，且若 MCP 参数强转改动了输入会重跑 `PreToolUse`）以及 `additionalContext`（工具执行后以 `<system-reminder>` 递送并转义防注入）。
  - `PostToolUse` 支持 `updatedToolOutput` / `updatedMCPToolOutput`，**只替换送给模型的文本视图**，终端回滚区、会话记录与遥测保留真实输出（[post_tool_use_delivery.rs](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session_impl/post_tool_use_delivery.rs)）。

#### 纵深安全与防篡改
- **文件夹信任与插件隔离**：项目 Hook 依赖 `~/.grok/trusted_folders.toml`；插件 Agent frontmatter 中的内联 `hooks:` 被无条件忽略；`/hooks-add` 强制校验路径规范化后位于 `$GROK_HOME/` 内（防 CWE-427）。
- **托管策略**：`SignedRequirements` 在单次读取的精确字节上做服务端签名校验（防 TOCTOU）；`allow_managed_hooks_only` 为只紧不松的 `PolicyPin`。
- **Linux 沙箱写保护与禁网**：[hook_write_deny.rs](../../../references/grok-build/crates/codegen/xai-grok-sandbox/src/hook_write_deny.rs) 在 `bwrap` 中将 `$GROK_HOME/hooks/`、`hooks-paths` 及信任配置文件全部只读绑定（拒绝符号链接与硬链接、校验 `statvfs ST_RDONLY` + `seccomp` 拦截命名空间/挂载系统调用）；[child_net.rs](../../../references/grok-build/crates/codegen/xai-grok-sandbox/src/child_net.rs) 在限制联网模式下通过 `pre_exec` `seccomp` BPF 拦截 Hook 子进程的 `connect`/`bind`/`sendto`/`io_uring_*` 等网络调用。

---

### 4.4 Pi

Pi 将早期的独立 `hooks/` 与 `tools/` 合并为统一的 **Extensions** 体系，是进程内高表达力扩展流派的标杆实现。

#### 架构与核心管线
- **统一扩展模型**：每个扩展是一个导出默认工厂函数 `(pi: ExtensionAPI) => void | Promise<void>` 的 TS/JS 模块，通过 `jiti` 在进程内即时转译加载（编译二进制中通过 `jiti/static` 与虚拟模块表共享宿主依赖，无需用户手动构建，[loader.ts](../../../references/pi/packages/coding-agent/src/core/extensions/loader.ts)）。
- **事务性加载与全能力面**：工厂执行期间 `ExtensionAPI` 处于 `loading` 状态，注册动作暂存并在工厂成功返回后原子 `commit()`，抛错则 `discard()` 回滚。同一个扩展不仅可以通过 `pi.on(...)` 挂载事件 Hook，还能同时注册 LLM 工具、斜杠命令、快捷键、CLI 参数、自定义渲染器、Model Provider、虚拟模型、MCP 服务器以及跨扩展事件总线 `pi.events`（[types.ts](../../../references/pi/packages/coding-agent/src/core/extensions/types.ts)）。
- **发现与优先级**：CLI `-e` → `settings.json` `packages` → `settings.json` `extensions` → 自动扫描 `<cwd>/.pi/extensions/`（需信任）与 `~/.pi/agent/extensions/` → 4 个内置扩展（`builtin:llama.cpp`、`codemode`、`tool-search`、`mcp`，后三者 `replaceable: true` 可被同名用户扩展静默替代）→ SDK 内联工厂（[package-manager.ts](../../../references/pi/packages/coding-agent/src/core/package-manager.ts)、[resource-loader.ts](../../../references/pi/packages/coding-agent/src/core/resource-loader.ts)）。

#### 41 个事件与六种组合语义
`ExtensionRunner`（[runner.ts](../../../references/pi/packages/coding-agent/src/core/extensions/runner.ts)）按加载序与注册序**串行 `await`** 所有匹配处理器，并针对不同事件定义了六种清晰的组合契约：
1. **纯通知（忽略返回值）**：`session_start`、`session_shutdown`、`session_compact`、`agent_start`、`agent_end`、`agent_settled`、`turn_start`、`message_start`/`update`、`tool_execution_start`/`update`/`end`、`after_provider_response`、`provider_stream_event`、`model_select`、`thinking_level_select`、`ui_prompt_start`/`end` 等。
2. **原地修改**：`before_provider_headers`（改 `event.headers`）、`before_agent_start`（改 `event.systemPromptOptions`）、`tool_call`（原地改 `event.input`）、`context`。
3. **链式管道变换**：`input`（`action: "transform"` 串联，`"handled"` 短路）、`context`（剔除 system 消息深拷贝链式变换并自动恢复 system）与 `context_with_system`（全量含 system 变换）、`before_provider_request`（改写原始 HTTP JSON 载荷）、`message_end`（保持 `role` 不变替换消息）、`tool_result`（字段级链式合并）。
4. **门禁 / 短路**：`project_trust`（首个 `"yes"`/`"no"` 胜出）、`session_before_switch`/`fork`/`compact`/`tree`（首个 `{ cancel: true }` 短路，否则最后返回自定义结果的胜出）、`tool_call`（首个 `{ block: true }` 短路，另支持 `terminate: true` 终止批处理）、`user_bash`（首个返回 `{ operations }` 或 `{ result }` 胜出）。
5. **可行动边界（Actionable Boundary）**：`turn_end` 与 `agent_before_settle` 串联编辑草稿条目与 `continue` 标志，并在每步后重算预览上下文，最终校验不合法则整组丢弃。
6. **累积 / 末尾覆盖**：`before_agent_start` 累积所有注入消息、`systemPrompt` 末者覆盖；`resources_discover` 合并所有动态技能/提示词/主题路径；`cache_warming_decision` 末者覆盖。

#### 安全、错误处理与生命周期隔离
- **无内置沙箱的透明立场**：[docs/security.md](../../../references/pi/packages/coding-agent/docs/security.md) 明确声明扩展与宿主同权限运行，真正隔离需依靠外部容器/VM。
- **两阶段项目信任**：启动第一阶段只加载全局、CLI `-e` 和内联扩展，触发 `project_trust` 事件并结合 CLI `--approve`/`--no-approve`、`~/.pi/agent/trust.json`、`defaultProjectTrust`（默认 `ask`，非交互模式退化为拒绝）解析信任结果；确认后第二阶段才加载 `.pi/extensions/` 等受保护项目资源（[project-trust.ts](../../../references/pi/packages/coding-agent/src/core/project-trust.ts)）。
- **关键路径 Fail-Closed**：通用事件异常记录错误并继续，但 **`tool_call` 与 `user_bash` 不捕获异常**，异常会直接阻断工具执行或阻止回退到本地 Shell。
- **陈旧上下文失效**：`/reload`、`/new`、`/resume`、`/fork` 时对旧 runner/runtime 调用 `invalidate()`，阻止后台悬空异步任务误操作新会话。

---

### 4.5 OpenCode V2

OpenCode V2（`packages/core` + `packages/plugin`）彻底重构了旧版 V1 “返回静态 `Hooks` 对象 + `Plugin.trigger(name, input, output)`” 的设计，演化为**三层正交的响应式插件架构**（双 API：面向普通开发者的 Promise API `@opencode/plugin` 与原生 Effect API `@opencode/plugin/effect`）。

#### 三层正交机制
1. **运行时拦截 Hook（`ctx.<domain>.hook`，6 域共 22 个，[plugin/hooks.ts](../../../references/opencode/packages/core/src/plugin/hooks.ts)）**：
   - `session`（15 个）：`fork`、`prompt`、`context`（可改 `system`/`messages`/`options`/`tools` 甚至重命名或隐藏工具）、`compaction`（设 `event.result` 短路模型调用）、`generate`、`title`（设 `event.result` 短路）、`experimental.model.resolve`（同 Provider 内改选模型）、`model.request`（改 `baseURL`/`headers`）、`http.request`（设 `event.response` 短路网络）、`http.response`、`experimental.ws.handshake`/`send`/`receive`、`retry`（改写重试策略与延迟）、`experimental.idle`（空闲前钩子，调用 `ctx.session.synthetic(...)` 可继续执行）。带 `model` 字段的 Hook 支持 `{ providerID }` 过滤。
   - `tool`（2 个）：`execute.before`（可改 `event.input`、重定向 `event.tool`，是**唯一拥有类型化错误通道 `Tool.Error` 的 Hook**，抛错即可拒绝执行而不崩溃会话）、`execute.after`（同时覆盖成功 `result` 与失败 `error`）。
   - `aisdk`（2 个）：`sdk`、`language`（按需动态加载或替换 AI SDK Provider / `LanguageModelV3`）。
   - `permission`（1 个）：`evaluate`（修改 `event.effect` 与 `message`）。
   - `shell`（1 个）：`create.before`（修改 `command`/`cwd`/`timeout`/`shell`/`env`）。
   - `experimental.push`（1 个）：`send`（修改或设 `skip = true` 丢弃推送通知）。
2. **领域状态变换 Hook（`ctx.<domain>.transform`，13 个域，[plugin/src/effect/plugin.ts](../../../references/opencode/packages/plugin/src/effect/plugin.ts)）**：
   - 覆盖 `agent`、`command`、`integration`、`mcp`、`model`、`provider`、`reference`、`skill`、`tool`、`vcs`、`websearch`、`worktree`、`experimental.artifact`。
   - 回调必须**严格同步** `(editor) => void`，读取状态时从干净初值惰性按序重放；异步数据由插件提前拉取后调用 `ctx.<domain>.reload()` 触发重算（[state.ts](../../../references/opencode/packages/core/src/state.ts)）。
3. **事件总线订阅（`ctx.event.subscribe`，[bus.ts](../../../references/opencode/packages/core/src/bus.ts)）**：
   - 基于 `Effect.Stream` / `PubSub` 的异步只读观察通道，不能阻塞或修改触发源操作。

#### 加载、确定性顺序与故障自愈
- **固定五段激活顺序**（[supervisor.ts](../../../references/opencode/packages/core/src/plugin/supervisor.ts)）：`internal.pre`（内置修参/Plan/Goal/Provider 等）→ `SdkPlugins` → `InstancePlugins` → **用户与外部插件**（先扫描全局/项目/系统 `plugin/` 与 `plugins/` 目录，再应用 `opencode.json` `plugins` 数组，使 `"-<id>"` 可禁用已发现或内置插件）→ `internal.post`（配置覆盖、动态 Provider、以及**永远排在最后的 `ConfigPolicyPlugin`**）。
- **两阶段启动与前缀保留热重载**：先 `install: false` 立刻激活本地与已缓存插件，再异步安装远端 npm/Git 包；监听配置与本地插件传递导入图（100ms 防抖），重载时保留未变化的前缀插件，仅逆序关闭并重载变更后缀，新版本失败自动保留旧健康版本并对失败的自动更新包调用 `npm.reject`（[plugin.ts](../../../references/opencode/packages/core/src/plugin.ts)）。
- **单插件 `transform` 崩溃自隔离**：每个插件的所有 `transform` 归属同一 `State.group`；一旦某插件在重算时抛错，`State.disable()` 同步摘除该插件全部变换并从干净初值重放，后台将其标为 `failed` 并关闭其 `Scope` 释放所有运行时 Hook，保障内核不崩。

#### 安全与兼容性事实
- **无工作区信任弹窗**：项目 `.opencode/plugins/` 与项目 `opencode.json` 声明的插件会自动执行；安全治理依靠系统/MDM/组织托管 `policies`（加载前拦截 `plugin.use`、权限评估前短路 `tool.use` `deny`、评估后强制 `experimental.tool.auto`、`ConfigPolicyPlugin` 末位裁剪）以及受保护不可禁用的内置插件（`opencode.provider.opencode`、`opencode.config.policy`）。
- **不兼容 V1 JS Hook 代码与 Claude Shell Hook**：`opencode.json` 中的旧键 `plugin` 会自动规范化为 `plugins`，但返回 `{ "tool.execute.before": ... }` 的 V1 插件模块已不再受支持（[module.ts](../../../references/opencode/packages/core/src/plugin/module.ts)、[promise/adapter.ts](../../../references/opencode/packages/plugin/src/promise/adapter.ts)）；仓库中也不提供配置文件声明的 Shell Hook。

---

### 4.6 DeepSeek Harness（DSH）

DeepSeek Harness 采用最彻底的**微内核 + IoC 插件架构**：没有把“系统功能”和“用户 Hook”做成两套系统，一切能力都构建在自托管的 Cordis 框架与分层作用域之上。

#### 四层扩展体系
1. **Cordis 五模事件总线**（[vendor/cordis/src/events.ts](../../../references/deepseek-harness/vendor/cordis/src/events.ts)）：
   - `emit`（同步遍历通知）、`parallel`（`Promise.allSettled` 并发）、`serial`（顺序异步，首个真值短路）、`bail`（同步短路）、`waterfall`（洋葱模型中间件，调用 `next()` 继续，不调用即短路，多次调用 `next()` 抛错）。支持 `{ prepend: true }` 置顶注册与 `{ global: true }` 跨作用域监听；卸载或热重载时通过 `ctx.fiber.effect` 自动反注册。
   - **层级作用域（`@deepseek-ai/dsh-scope`）**：每个 Agent 拥有独立 `agent.ctx`，事件向上沿祖先链传播，工具/守卫注册向下沿子代理继承（[scope/src/index.ts](../../../references/deepseek-harness/packages/core/scope/src/index.ts)）。
2. **工具九阶段管道与单调 `tools.guard()`**（[tools/src/pipeline.ts](../../../references/deepseek-harness/packages/core/tools/src/pipeline.ts)、[tools/src/events.ts](../../../references/deepseek-harness/packages/core/tools/src/events.ts)）：
   - 精确管线：`createExecution`（无损快照并 **`deepFreeze` 参数**）→ **`tools/pre-execute`**（`waterfall`，返回 `allow`/`deny`/`cancel`/`ask`）→ 用户审批 `ctx.approval`（通过 `approval/request` `waterfall`，无应答器则 Fail-Closed）→ **单调 `ctx.tools.guard()`**（同步链，只能拒绝或弃权，保证安全不变量不被监听顺序绕过）→ **`tools/execute`**（`waterfall`，仅允许包装 `exec.signal` 且底层重融合原取消信号防脱钩）→ `tool.projectContent` → **`tools/post-execute`**（`waterfall`，可接受、替换 `content`/`value`、附加 `additionalContexts` 或 `block`）→ `tool.finalizeContent` → **`tools/result`**（错误隔离通知）。
   - 主循环与子系统核心事件还包括：`agent/created`、`agent/disposed`、`agent/pre-step`（`waterfall`，可拒绝或改写消息）、`agent/request-error`（返回 `{ kind: 'retry' }` 在当前步重试）、`agent/turn-stopping`（`serial`，想续跑就调用 `agent.steer(...)`）、`system-prompt/assemble`、`llm/stream`、`compaction/summary-error`、`fs/write-intent`/`edit-intent`/`delete-intent`/`observed`、`subagent/start`/`end`、`working-directory/access`、`webserver/*` 等。
3. **外部声明式 Hook 桥接插件（实验）**：
   - `@deepseek-ai/dsh-hook-protocol` + `@deepseek-ai/dsh-hooks-claude-code`（[index.ts](../../../references/deepseek-harness/packages/experimental/hooks-claude-code/src/index.ts)）与 `@deepseek-ai/dsh-hooks-codex`（[index.ts](../../../references/deepseek-harness/packages/experimental/hooks-codex/src/index.ts)）：以普通 Cordis 插件身份把外部同步 `command` 脚本映射到 `agent/created`、`agent/pre-step`、`tools/pre-execute`、`tools/post-execute`、`agent/turn-stopping`、`subagent/start`/`end`。
   - 经由 `ctx.shell` 执行（继承凭据脱敏、超时、进程组清理与壳层沙箱），串行执行并按 `deny/block > ask > allow > none` 归并，并记录 `hook/invoked` / `hook/result` 日志事件。当前仅启动时读取显式配置的 `configPath`（不自动扫项目目录），且**不执行 `updatedInput`**（与内核参数冻结一致）。另有 `@deepseek-ai/dsh-experimental-claude-code-mods` 桥接 JS Mod。
4. **动态运行时 Cordis 扩展（实验）**：
   - `cordis-host-runner` + `tool-cordis` 允许在 `node:vm` 中通过白名单代理 `ctx` 动态挂载插件（移除 `tools.get().execute` 防绕过管线、禁止泄露原始 `Context`；源码明确注明 `node:vm` 非强安全边界，含客户端代码时需人工审批）。

---

## 5. 用 Hook 可以实现什么？（八大场景与仓库实证）

结合六个仓库的内置插件、官方示例与测试固件，Hook 的工程落地可归为八大类：

| 场景分类 | 典型目标 | 关键 Hook 点 | 仓库中的真实代码实证 |
| --- | --- | --- | --- |
| **1. 确定性安全护栏** | 拦截 `rm -rf /`、磁盘覆写、敏感文件编辑、OOM 递归 grep、脏 Git 切会话 | `PreToolUse`、`tool_call`、`tools/pre-execute`、`session_before_switch` | Grok Build [`safe-shell-guard.sh`](../../../references/grok-build/crates/codegen/xai-grok-hooks/examples/hooks/bin/safe-shell-guard.sh)、[`no-recursive-grep-guard.py`](../../../references/grok-build/crates/codegen/xai-grok-hooks/examples/hooks/bin/no-recursive-grep-guard.py)；Pi [`permission-gate.ts`](../../../references/pi/packages/coding-agent/examples/extensions/permission-gate.ts)、[`protected-paths.ts`](../../../references/pi/packages/coding-agent/examples/extensions/protected-paths.ts)、[`dirty-repo-guard.ts`](../../../references/pi/packages/coding-agent/examples/extensions/dirty-repo-guard.ts) |
| **2. 自动化审批与 AI 审核** | 接入策略服务或独立审核模型自动 `allow`/`deny`，或在 `auto` 下强制升级人工确认 | `PermissionRequest`、`PermissionDenied`、`PreToolUse`(`ask`)、`permission.evaluate`、`tools/pre-execute` | DSH [`auto-review`](../../../references/deepseek-harness/packages/experimental/auto-review/src/index.ts)（冻结角色历史 + 独立模型审查 + 拒绝时升级 `ask`）；Codex/Claude `PermissionRequest`；Claude `PermissionDenied`（`retry: true`）；Grok `HookAsk` 强制跳过自动放行 |
| **3. 工具参数纠偏与输出脱敏/落盘** | 自动修复模型传错的参数名/类型、追加安全标志、对模型隐藏敏感输出或自动落盘超大结果 | `PreToolUse`(`updatedInput`)、`PostToolUse`(`updatedToolOutput`)、`tool.execute.before/after`、`tools/post-execute` | OpenCode [`ToolInputRepairPlugin`](../../../references/opencode/packages/core/src/plugin/tool-input-repair.ts)（将 `Bash` 重定向到 `shell`、`cwd`→`workdir`、按 Schema 强转）；DSH [`spill-policy`](../../../references/deepseek-harness/packages/spill/spill-policy/src/index.ts)；Grok `updatedToolOutput`（仅改模型视图，保留真实回滚日志）；Claude `updatedMCPToolOutput` |
| **4. 质量门禁与自主续跑闭环（Stop Gate）** | 在代理停止前自动跑构建/单测/结构化输出校验，失败则反馈原因迫使模型继续修复 | `Stop`、`SubagentStop`、`TaskCompleted`、`agent/turn-stopping`、`experimental.idle`、`turn_end` | Grok [`stop-verify.sh`](../../../references/grok-build/crates/codegen/xai-grok-hooks/examples/hooks/bin/stop-verify.sh)（跑 `cargo build`）；Claude [`registerStructuredOutputEnforcement`](../../../references/claude-code/src/utils/hooks/hookHelpers.ts) 与 `agent` 多轮验证型 Stop Hook；OpenCode [`GoalPlugin`](../../../references/opencode/packages/core/src/plugin/goal.ts)（`experimental.idle` 注入续跑）；DSH `agent/turn-stopping` + `agent.steer` |
| **5. 动态环境、记忆与上下文注入** | 自动加载 `direnv`/虚拟环境、在启动/分叉/压缩后注入项目状态或加密记忆 | `SessionStart`、`CwdChanged`、`FileChanged`、`UserPromptSubmit`、`session.fork`、`before_agent_start` | Claude `CLAUDE_ENV_FILE` + `FileChanged`(`watchPaths`)；Codex `codex-dream-memory`（`SessionStart` MCP 加密上下文，[bundled_hooks.rs](../../../references/codex/codex-rs/plugin/src/bundled_hooks.rs)）；OpenCode [`ForkNoticePlugin`](../../../references/opencode/packages/core/src/plugin/fork-notice.ts)；Pi [`claude-rules.ts`](../../../references/pi/packages/coding-agent/examples/extensions/claude-rules.ts) |
| **6. 工作流模式、压缩与动态路由** | 实现 Plan 只读模式、自定义低成本模型压缩、超时/死循环护栏、动态模型路由与标题生成短路 | `PreCompact`/`session_before_compact`、`agent/pre-step`、`agent/request-error`、`tools/execute`、`session.experimental.model.resolve` | Pi [`plan-mode`](../../../references/pi/packages/coding-agent/examples/extensions/plan-mode/index.ts)、[`custom-compaction.ts`](../../../references/pi/packages/coding-agent/examples/extensions/custom-compaction.ts)；DSH [`compaction-basic`](../../../references/deepseek-harness/packages/compaction/compaction-basic/src/index.ts)、[`timeout-policy`](../../../references/deepseek-harness/packages/guard/timeout-policy/src/index.ts)、[`repeat-tool-reminder`](../../../references/deepseek-harness/packages/guard/repeat-tool-reminder/src/index.ts)；OpenCode [`GithubCopilotPlugin`](../../../references/opencode/packages/core/src/plugin/provider/github-copilot.ts) |
| **7. 自定义隔离环境与非 Git VCS** | 把工具与终端重定向到微虚拟机/SSH 主机，或用 Jujutsu/Sapling 替代内置 Git worktree | `WorktreeCreate`/`WorktreeRemove`、`user_bash`、`shell.create.before`、`Environment` Hook | Claude `WorktreeCreate`/`WorktreeRemove`；Pi [`gondolin`](../../../references/pi/packages/coding-agent/examples/extensions/gondolin) 微虚拟机与 [`ssh.ts`](../../../references/pi/packages/coding-agent/examples/extensions/ssh.ts)；Codex 远端 exec-server `Environment` Hook |
| **8. 企业审计、变更防护与资源清理** | 审计所有工具/规则加载、阻断运行中篡改配置、桌面/移动端推送、回合结束自动释放浏览器/REPL 资源 | `ConfigChange`、`InstructionsLoaded`、`Notification`、`SessionEnd`、`Stop`、`experimental.push.send` | Claude `ConfigChange` / `InstructionsLoaded` / [`sessionFileAccessHooks.ts`](../../../references/claude-code/src/utils/sessionFileAccessHooks.ts)；Grok [`session-log.sh`](../../../references/grok-build/crates/codegen/xai-grok-hooks/examples/hooks/bin/session-log.sh) 与 HTTP Webhook；Codex 内置 `browser`/`chrome`/`computer-use` 在 `Stop`/`Interrupt` 调用 `turn_ended` 清理 MCP 会话 |

---

## 6. 怎么添加 Hook？（六项目实操指南）

### 6.1 Claude Code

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

### 6.2 Codex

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

### 6.3 Grok Build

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

### 6.4 Pi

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

### 6.5 OpenCode V2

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

### 6.6 DeepSeek Harness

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

## 7. 对 `nanoPyCodeAgent` 的架构启示

结合 `nanoPyCodeAgent` 当前的纯 Python 精简结构（`agent.py`、`permissions.py`、`reviewers.py`、`event_journal.py`、`settings.py`），如果未来为本仓库引入 Hook 机制，上述六项目经验指向一套清晰且克制的分阶段路线：

1. **优先选择“声明式外部协议 + 少量进程内 Python 回调接口”的混合极简路线**
   - 外部用户侧对齐 **Claude Code / Codex 事实标准**（`hooks.json` + stdin/stdout JSON + Exit Code `2` 阻断 + `matcher`），可零门槛复现安全护栏、Linter、Stop 验证闭环，并兼容现有生态脚本。
   - 内部/SDK/Benchmark 集成侧保留轻量 Python 协议回调（类似 Claude `callback` / Pi `ExtensionRunner`），用于接入自定义审核器、轨迹采集或测试夹具，避免把整个项目推向复杂的插件包管理器。

2. **第一阶段只切 6 个高价值核心事件，避免事件爆炸**
   - `SessionStart`、`UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`Stop`、`SessionEnd` 足以覆盖 80% 以上真实场景（上下文注入、安全拦截、自动校验、Stop 续跑、审计清理）；待权限交互或压缩成熟后再按需扩展 `PermissionRequest`、`PreCompact`、`PostToolUseFailure`。

3. **从第一天就把“安全不变量”和“信任边界”写死在契约里**
   - 借鉴 **Claude Code + DeepSeek Harness + Codex**：Hook 返回 `allow` 绝不能绕过静态 `deny` 规则与单调安全守卫；如需支持 `updatedInput`，须借鉴 **Grok Build** 在改写后重新走 Schema 校验且校验失败即 Fail-Closed。
   - 对项目级 `.nanopy/hooks.json`（或兼容配置）默认要求显式信任或逐 Hook 哈希审批，Headless / Benchmark 模式默认跳过未显式允许的项目 Hook，并统一剥离敏感 API Key 环境变量、为子进程建独立进程组保证超时强杀。
   - 为 `Stop` 续跑强制提供 `stop_hook_active` 与最大续跑轮次上限（如 8 次），并为 `additionalContext` 设立截断/落盘上限，防止失控循环与上下文爆炸。
