# How coding agents implement hooks

> Generated from the [Chinese source](../zh-CN/agent_hooks.md). Initial review **2026-12-07**. Event use cases and official documentation checked **2026-12-12**. SessionStart and SessionEnd comparisons added **2026-12-19**. UserPromptSubmit comparison added **2026-12-21**.

## 1. Scope and evidence

This study examines all six code agent snapshots in `references/` and asks four questions.

1. Why do code agents need hooks?
2. How do major implementations organize them?
3. What can a hook accomplish?
4. How do developers add hooks to each project?

This static review compares six local snapshots with official online documentation and the developer guides at the corresponding commits. It involved no snapshot updates, live model calls or attempts to circumvent safeguards. The revisions below identify the code examined and may differ from current releases. Claude Code source links require the local third-party checkout in `references/claude-code/` at the revision below. Source links for the other five projects point to the corresponding commits in their official repositories.

| Project | Reviewed commit (HEAD) | Snapshot source |
| --- | --- | --- |
| Claude Code | `a371abbe75ffa0d0a3c92290e2bbf56a7ef54367` | Third-party TypeScript snapshot (`references/claude-code`) |
| Codex | `a288a05db820a4e4fa414141f69f8c1a3902d6b4` | Official `openai/codex` (Rust, `codex-rs`) |
| Grok Build | `2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8` | Official `xai-org/grok-build` (Rust) |
| Pi | `3b8a8661806cbbcbb33721d53c0b1177f2d852da` | Official `earendil-works/pi` (TypeScript) |
| OpenCode | `75567393ba878a3b82ed60031f98ec49a9c35de0` | Official `anomalyco/opencode` (V2, `@opencode/plugin` `2.4.5`) |
| DeepSeek Harness (DSH) | `da0d9842537f4ce472691d53ad9467eaa5a0b0a8` | Official `deepseek-ai/deepseek-harness` (TypeScript / Cordis) |

---

## 2. Why code agents need hooks

Once a chat assistant can edit files, run shell commands, call MCP, delegate and work across turns, prompts, `AGENTS.md` and static settings alone have limits. Six engineering needs recur in these projects.

1. **Enforce rules at runtime**
   - Policies in `CLAUDE.md` or `AGENTS.md` such as avoiding `rm -rf` and `.env` or running `cargo build` and `pytest` after edits may be lost to long contexts, compaction or prompt injection.
   - Runtime code can deny a tool before execution (`PreToolUse` or `tool_call`) and check actual tests before a turn closes (`Stop`, `agent/turn-stopping` or `experimental.idle`).

2. **Intervene in the main loop without forking it**
   - Recurring boundaries include session creation and exit, input admission, prompt construction, model requests, tool calls, permission checks, compaction, child creation and turn completion.
   - Formatters, audit sinks, custom summaries and argument repair can intercept, rewrite, short-circuit, resume or observe operations through scripts and plugins.

3. **Keep the core small and compose product features**
   - Several projects build core capabilities using the same extension points available to users.
     - **DeepSeek Harness** uses Cordis IoC for `auto-review`, `compaction-basic`, `timeout-policy`, `repeat-tool-reminder`, `spill-policy` and read-before-write checks in `fs-observation-policy`.
     - **Pi** builds `permission-gate`, `plan-mode`, `codemode`, `tool-search` and `mcp` on ExtensionAPI, leaving permission menus and planning policy to extensions.
     - **OpenCode V2** routes ToolInputRepairPlugin, PlanPlugin, GoalPlugin, GithubCopilotPlugin and ConfigPolicyPlugin through the same `hook()` and `transform()` APIs as external plugins.

4. **Enforce organization policy**
   - Organizations need mandatory review of sensitive operations and records of configuration changes and calls. Repository settings under `.claude/`, `.codex/` and `.grok/` must respect those constraints.
   - Claude Code, Codex and Grok Build layer managed settings over local ones with controls such as `allow_managed_hooks_only`. OpenCode V2 combines managed policies with a final ConfigPolicyPlugin.

5. **Supply current environment and context**
   - Projects depend on direnv, venv, nvm, Git branches, tickets, alternative VCSs such as Jujutsu and Sapling, containers and SSH environments.
   - SessionStart, CwdChanged, FileChanged with `CLAUDE_ENV_FILE`, WorktreeCreate, shell.create.before, user_bash and additionalContext can prepare state before inference or execution, saving model turns.

6. **Support hosts and reuse integrations across agents**
   - IDEs, SDKs and desktop apps can participate in approval and turn control through Claude SDK callbacks or Grok Build reverse ACP RPC (`x.ai/hooks/run`).
   - Codex, Grok Build and experimental DSH bridges implement parts of the Claude Code convention of PreToolUse, PostToolUse, Stop, stdin/stdout JSON and exit code 2. Compatibility layers and migration tools enable script reuse.

---

## 3. Architecture and comparison

### 3.1 Two approaches and their overlap

The six implementations divide into two families with some shared features.

| Family | Projects | Mechanism | Advantages | Costs |
| --- | --- | --- | --- | --- |
| Declarative, out of process | Claude Code, Codex, Grok Build | JSON or TOML selects events and matchers. Subprocesses exchange JSON and exit codes. Other backends include HTTP, MCP and separate model or agent calls. | Language freedom, process isolation and managed policy | Startup and network cost. Serialization limits access to streaming objects, TUI rendering and provider registration. |
| In-process extensions and microkernels | Pi, OpenCode V2, DeepSeek Harness | TS/JS modules register typed events, waterfall middleware or synchronous transforms. | Direct access to messages, HTTP frames, compaction, TUI, tools, providers and hot reload without spawning processes | Full host privileges and close coupling to SDK and language versions |

**Where the approaches overlap**
- Claude Code has SDK callbacks and session functions. Grok Build supports reverse ACP RPC. Codex can invoke an external MCP service through `mcp_tool`.
- DSH packages `@deepseek-ai/dsh-hooks-claude-code` and `@deepseek-ai/dsh-hooks-codex` as ordinary Cordis plugins to run external commands.

### 3.2 Comparison by feature

The “Failure defaults” row describes what happens to the current operation when a hook crashes, times out or otherwise fails to produce a valid result.

- **Fail-Open** lets the operation proceed. Any remaining permission checks still apply.
- **Fail-Closed** blocks the operation.

For example, if a `PreToolUse` hook times out, a fail-open policy passes the tool call to the next check and a fail-closed policy stops it. If the hook returns `deny`, both policies block the call because the hook explicitly refused it.

| Dimension | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness |
| --- | --- | --- | --- | --- | --- | --- |
| Abstraction | Declarations and SDK/session callbacks | Declarations and legacy notify | Declarations, ACP client and Pager | `pi.on` and registries | Runtime hook, State.transform and Bus | Five Cordis modes, monotonic guards and bridges |
| Coverage | 27 HOOK_EVENTS plus StatusLine, FileSuggestion and PostSamplingHook | 14 plus legacy AfterAgent/notify | 15 canonical events with Claude/Cursor aliases | 41 ExtensionEvent variants | 22 runtime hooks in six domains, 13 transform domains and Bus | Dozens across subsystems, over 20 in the core |
| Backends | command, prompt, agent, http, callback, function | command, mcp_tool. Rejects parsed prompt and agent. No HTTP. | command, http and reverse ACP RPC. No prompt or agent. | TS/JS via jiti | TS/JS in Bun or Node via Promise or Effect | Cordis TS/JS, experimental commands and node:vm |
| Filters | Exact/regex matcher and tool-specific `if` rules | Nine events with exact/regex matchers and tool aliases | 13 events with exact/regex matchers and bidirectional Claude aliases | Code with isToolCallEventType | Code and optional providerID | Code and hierarchical Cordis Scope |
| Scheduling | Parallel matches, async and asyncRewake | Parallel synchronous jobs merged in config order. Semaphore(8) for async work drained at safe points | Serial disk hooks, first tool/prompt denial wins. Parallel ACP gates and async TurnEndQueue | Serial registration order, six composition modes | Serial activation order, lazy synchronous transform replay | Sequential waterfall/serial/bail/emit, concurrent parallel and serial external bridges |
| Tool inputs | PreToolUse or PermissionRequest updatedInput | PreToolUse allow with updatedInput, fixed environment selectors | PreToolUse updatedInput, invalid edits fail closed | Mutate tool_call input | Edit input or redirect tool in tool.execute.before | deepFreeze before pre-execute, bridges ignore updatedInput |
| Tool outputs | updatedMCPToolOutput for MCP, feedback or context otherwise | Block or add feedback. Rejects updatedMCPToolOutput | updatedToolOutput or updatedMCPToolOutput changes model view only | Merge tool_result by field | Edit result or error in tool.execute.after | Replace content or value in tools/post-execute |
| Failure defaults | Fail open via non_blocking_error | Fail open with optional onFailure block. Required managed hooks fail closed at startup | Fail open except invalid updatedInput | Most fail open. tool_call and user_bash fail closed | Typed rejection in tool.execute.before. Failing transforms disable and roll back plugins | Pipeline and approval fail closed. Isolated tools/result and session/event observers. External bridges fail open |
| Trust | Workspace prompt, allowManagedHooksOnly, strictPluginOnlyCustomization and HTTP SSRF controls | Per-hook SHA-256, live plugin tree hashes, main worktree lookup and allow_managed_hooks_only | Folder trust, Linux bwrap and seccomp, HTTPS SSRF checks and allow_managed_hooks_only | Two phases, project_trust, `~/.pi/agent/trust.json` and invalidate() | Managed plugin.use and tool.use plus final ConfigPolicyPlugin, no trust dialog | Preview without strong isolation. tools.guard, deepFreeze, .env protection and explicit bridges |

### 3.3 Lifecycle map

The overview shows the main loop, the matrix aligns the six projects and the sequence diagrams show interactions between user, loop, model, approval and tools. [Section 4](#4-hooks-by-project) traces individual branches and side events.

#### 3.3.1 Main loop

The following stages recur across projects at different granularities.

```mermaid
flowchart LR
    S["Start session / trust<br/>SessionStart · Setup<br/>project_trust · agent/created"]
    I["Queue user input<br/>UserPromptSubmit<br/>input · session.prompt"]
    C["Build context and request<br/>before_agent_start · context<br/>agent/pre-step · PreModelRequest"]
    M["Call model and retry<br/>before_provider_request · llm/stream<br/>PostModelRequest · session.retry"]
    T1["Intercept tool call<br/>PreToolUse · tool_call<br/>tool.execute.before · tools/pre-execute"]
    P["Check permissions and approvals<br/>PermissionRequest · PermissionDenied<br/>permission.evaluate · tools.guard"]
    T2["Wrap tool execution<br/>tools/execute · shell.create.before"]
    T3["Process tool results<br/>PostToolUse · PostToolUseFailure<br/>tool_result · tool.execute.after"]
    G["Decide whether to stop<br/>Stop · SubagentStop · turn_end<br/>experimental.idle · agent/turn-stopping"]
    K["Maintain and close session<br/>PreCompact · PostCompact<br/>ConfigChange · FileChanged · SessionEnd"]

    S --> I --> C --> M --> T1 --> P --> T2 --> T3 --> C
    M --> G
    G -- "Block and resume with feedback" --> C
    G -- "Finish" --> K
```

#### 3.3.2 Events by lifecycle stage

Rows align typical stages. Compaction, child agents and environment changes can occur at several points. See [Section 4](#4-hooks-by-project) for specific ordering and **use cases**.

> `⛔` can block, cancel or continue. `✏️` can edit or inject context or environment. `👁` observes. `—` indicates no equivalent.

| Stage | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness (DSH) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Startup and trust** | `Setup` ✏️ (init/maintenance), workspace prompt | SHA-256 approval and plugin tree checks | Folder trust | `project_trust` ⛔ → `resources_discover` ✏️ | 13 lazy synchronous `*.transform` domains ✏️ | `agent/created` ⛔ (throws abort creation) |
| **2. Create, resume or fork** | `SessionStart` ✏️ (`CLAUDE_ENV_FILE`) | `SessionStart` ⛔✏️ (can abort turn) | `SessionStart` 👁 (background) | `session_start` 👁, `session_before_fork` / `session_before_switch` ⛔ | `session.fork` 👁 | `session/created` ⛔ (rollback on throw) |
| **3. Submit input** | `UserPromptSubmit` ⛔✏️ | `UserPromptSubmit` ⛔✏️ (including steering) | `UserPromptSubmit` ⛔ (primary humans only) | `input` ⛔✏️ (consume or transform), `user_bash` ⛔✏️ | `session.prompt` ✏️ (edit or steer) | `agent/inbox/inserted` → `claimed` / `discarded` 👁 |
| **4. Start and build context** | — (via `SessionStart` or `UserPromptSubmit`) | `PreModelRequest` 👁 (each attempt) | — | `before_agent_start` ✏️ → `agent_start` 👁 → `turn_start` 👁 → `context` ✏️ → `context_with_system` ✏️ | `session.experimental.model.resolve` ✏️ → `session.context` ✏️ | `system-prompt/assemble` ✏️ → `agent/pre-step` ⛔✏️ → `agent/request` ✏️ (deprecated) |
| **5. Transport and inference** | `PostSamplingHook` 👁 (internal) | `PostModelRequest` 👁 (budget accounting) | — | `before_provider_headers` ✏️ → `before_provider_request` ✏️ → `after_provider_response` 👁 → `provider_stream_event` 👁 | `aisdk.sdk/language` ✏️ → `session.model.request` ✏️ → `session.http.request/response` ✏️ or `ws.*` ✏️ → `session.retry` ✏️ | `llm-pi-ai/request-headers` ✏️ → `llm/stream` ✏️ → `agent/assistant-stream` 👁 → `agent/request-error` ✏️ (retry in step) |
| **6. Streams and caching** | — | — | — | `message_start/update` 👁 → `message_end` ✏️, `cache_warming_decision` ✏️ | `session.title` ✏️ / `session.generate` ✏️ | `session/event` 👁 |
| **7. Before tools** | `PreToolUse` ⛔✏️ (`if`) | `PreToolUse` ⛔✏️ (`updatedInput`) | `PreToolUse` ⛔✏️ (invalid edits fail closed) | `tool_execution_start` 👁 → `tool_call` ⛔✏️ (fail closed) | `tool.execute.before` ⛔✏️ (repair or redirect) | `tools/pre-execute` ⛔ (`deepFreeze`) |
| **8. Approval and guards** | `settings` → `PermissionRequest` ⛔✏️, classifier denial → `PermissionDenied` ✏️ | `PermissionRequest` ⛔ (before Guardian or prompt) | Plan + PermissionManager → `PermissionDenied` 👁 | Extensions prompt inside `tool_call` | Static/managed deny → `permission.evaluate` ⛔✏️ → managed auto | `approval/request` ⛔ → `ctx.tools.guard` ⛔ (deny or abstain) |
| **9. Execution** | — | — | — | `tool_execution_update` 👁 (progress) | `shell.create.before` ✏️ (arguments/environment) | `tools/execute` ✏️ (merged signal, `fs/*-intent` inside file tools) |
| **10. Tool results** | `PostToolUse` ⛔✏️ (MCP edits), `PostToolUseFailure` ✏️ | `PostToolUse` ⛔✏️ (success only) | `PostToolUse` ⛔✏️ (model only), `PostToolUseFailure` ✏️ (context) | `tool_result` ✏️ (field merge) → `tool_execution_end` 👁 | `tool.execute.after` ✏️ (both outcomes) | `tools/post-execute` ⛔✏️ (including denial/errors) → `tools/result` 👁 |
| **11. Normal completion** | `Stop` ⛔ → team `TeammateIdle` ⛔ | `Stop` ⛔ → async `AfterAgent` 👁 | `Stop` ⛔ (up to 8 continuations) | `turn_end` ✏️ → `agent_end` 👁 → `agent_before_settle` ✏️ → `agent_settled` 👁 | `session.experimental.idle` ⛔ (synthetic input) | `agent/turn-stopping` ⛔ (`agent.steer`) |
| **12. Error or interrupt** | `StopFailure` 👁 (API errors replace Stop) | `Interrupt` 👁 (user) | `StopFailure` 👁 (API) / `StopCancelled` 👁 (interrupt/denial/limit, async) | `agent_settled` 👁 (aborted, skips `agent_before_settle`) | Skip `experimental.idle` | `agent/error` 👁 |
| **13. Children and tasks** | `SubagentStart` ✏️ / `SubagentStop` ⛔, `TaskCreated` ⛔ / `TaskCompleted` ⛔ | `SubagentStart` ✏️ / `SubagentStop` ⛔ | `SubagentStart` 👁 / `SubagentStop` ⛔ (up to 8 continuations) | Extension-defined | Shared `session.*` | `subagent/start` 👁 / `subagent/end` 👁 (scope inheritance) |
| **14. Compaction** | `PreCompact` ✏️ → `PostCompact` 👁 | `PreCompact` ⛔ → `PostCompact` ⛔ → automatic `SessionStart(compact)` | `PreCompact` 👁 → `PostCompact` 👁 | `session_before_compact` ⛔✏️ → `session_compact` 👁 / `session_compact_failed` 👁 | `session.compaction` ✏️ (supply result) | `compaction/summary-error` ✏️ (recover and retry) |
| **15. Environment, settings and UI** | `CwdChanged` ✏️, `FileChanged` ✏️, `ConfigChange` ⛔, `InstructionsLoaded` 👁, `WorktreeCreate/Remove` ✏️, `Elicitation*` ⛔✏️, `Notification` 👁 | — (no file/directory events) | `Notification` 👁 and Pager | `session_before_tree`/`session_tree`, `model_select`, `thinking_level_select`, `ui_prompt_start/end`, `mcp_servers_change` | `experimental.push.send` ⛔✏️, `ctx.event.subscribe` 👁 (async) | `working-directory/access`, `fs/observed`, `tools/change`, `webserver/*`, `workspace/session-stop`, `workspace/session-archived` |
| **16. Teardown** | `SessionEnd` 👁 (1.5 s default) | `SessionEnd` 👁 (1 s default, no MCP) | `SessionEnd` 👁 (1.5 s default) → observe `Stop` in the main session | `session_shutdown` 👁 | Automatic Scope cleanup | `agent/disposed` 👁 → `session/disposed` 👁, `session/flush` |

#### 3.3.3 Sequence diagrams

The diagrams show which participant calls or waits for another and where loops begin and end.

**A. A typical turn**

```mermaid
sequenceDiagram
    autonumber
    participant U as User / Host
    participant A as Agent Loop
    participant L as LLM / Provider
    participant G as Permission & Guard
    participant T as Tool / Shell

    Note over U,A: Startup · SessionStart / Setup / project_trust / agent/created
    U->>A: Submit input
    A->>A: Check input · UserPromptSubmit / input / session.prompt
    alt Blocked or consumed (block / handled)
        A-->>U: Reject before inference
    else Allowed with optional additionalContext or edits
        loop Until completion or error
            A->>A: Build context · before_agent_start / context / agent/pre-step / session.context
            A->>L: Before request · PreModelRequest / before_provider_request / llm/stream / http.request
            alt Model request fails (API error / rate limit)
                L-->>A: Error
                A->>A: Retry decision · session.retry / agent/request-error
                Note right of A: Exhaustion triggers StopFailure / agent/error and exits
            else Model succeeds
                L-->>A: Response stream · PostModelRequest / after_provider_response / assistant-stream
                opt One or more tool calls, possibly parallel
                    A->>G: Before tool · PreToolUse / tool_call / tool.execute.before / tools/pre-execute
                    G->>G: Permissions · PermissionRequest / permission.evaluate / approval/request → tools.guard
                    alt Hook, policy or human denies
                        G-->>A: Deny (PermissionDenied or PostToolUseFailure / tools/post-execute)
                    else Approved with possible edits
                        G->>T: Wrap execution · tools/execute / shell.create.before
                        T-->>A: Return success or error
                        A->>A: Process result · PostToolUse / PostToolUseFailure / tool_result / tool.execute.after
                    end
                    Note over A,L: Add results to context for the next request
                end
                opt No tools pending, ready to finish
                    A->>A: Stop gate · Stop / turn_end / experimental.idle / agent/turn-stopping
                    alt Hook blocks with feedback or steering, subject to limits
                        Note right of A: Add feedback and resume
                    else Allow completion
                        A-->>U: End turn (AfterAgent / agent_settled / TeammateIdle)
                    end
                end
            end
        end
    end
    Note over U,A: Exit · SessionEnd / session_shutdown / session/disposed
```

**B. Tool approval and mandatory guards in four agents**

The order of interception and approval determines which constraints still apply after an early allow.

```mermaid
sequenceDiagram
    participant H as User / Policy Hook
    participant P as Core Permission / Static Policy
    participant U as Human / Auto Reviewer
    participant G as Monotonic Guard (mandatory)
    participant T as Tool Execution

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 1. Claude Code checks settings.json after hook approval
        H->>P: ① PreToolUse (allow / deny / ask / updatedInput)
        Note right of P: Recheck settings.json deny/ask even after PreToolUse=allow
        P->>H: ② PermissionRequest can answer allow/deny before prompting
        P->>U: ③ If undecided, ask a human or classifier (classifier denial → PermissionDenied)
        U->>T: ④ Run tool → PostToolUse / PostToolUseFailure
    end

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 2. Codex PreToolUse can deny or edit → PermissionRequest precedes Guardian / prompt
        H->>P: ① PreToolUse (deny or allow+updatedInput, environment fixed)
        P->>H: ② PermissionRequest first (Environment cannot allow, needs_verdict requires review)
        H->>U: ③ Guardian or manual approval if undecided
        U->>T: ④ Run tool → PostToolUse only on success
    end

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 3. OpenCode V2 repairs or redirects first, then managed deny → hook → managed auto
        H->>T: ① tool.execute.before (repair, redirect or throw Tool.Error)
        T->>P: ② ctx.ask checks base and managed tool.use denies first
        P->>H: ③ permission.evaluate (edit allow/ask/deny)
        H->>G: ④ Enforce managed experimental.tool.auto with ConfigPolicyPlugin last
        G->>T: ⑤ shell.create.before → execute → tool.execute.after on either outcome
    end

    rect rgba(120, 120, 120, 0.08)
        Note over H,T: 4. DeepSeek Harness freezes arguments before a final guard with no allow
        H->>U: ① tools/pre-execute (waterfall, frozen arguments, allow/deny/ask)
        U->>G: ② ask → approval/request (missing responder fails closed)
        G->>T: ③ ctx.tools.guard can only deny or abstain, regardless of order
        T->>T: ④ tools/execute → tools/post-execute → tools/result
    end
```

### 3.4 Six architecture trade-offs

Each system makes choices about the following issues.

1. **Decision precedence and mandatory constraints**
   - A common ordering is `deny/block > ask > allow`. Supported decisions vary. Codex PreToolUse rejects a standalone allow or ask.
   - Four implementations address the risk of an early allow overriding system policy.
     - **DSH** runs the reorderable `tools/pre-execute` waterfall before approval. Afterwards, `ctx.tools.guard()` can only deny or abstain, preserving constraints across listener orderings.
     - **Claude Code** checks `settings.json` deny and ask rules in `resolveHookPermissionDecision` even if PreToolUse allows.
     - **OpenCode V2** checks base and managed tool.use denials in Permission.Service before permission.evaluate, enforces experimental.tool.auto afterwards and places ConfigPolicyPlugin last in internal.post.
     - **Codex** lets Environment hooks deny but never grant PermissionRequest. A required `needs_verdict` review still applies.

2. **Argument flexibility and audit consistency**
   - Claude Code, Codex, Grok Build, Pi and OpenCode V2 permit `updatedInput` or `event.input` edits before execution for repairs, safety flags or routing.
   - Grok Build validates the edited schema, fixes the target tool and fails closed on invalid edits. Codex protects `environment_id` and `server`.
   - DSH snapshots lossless JSON and applies `deepFreeze` before tools/pre-execute. Policy, approval, audit and execution all receive the same immutable input.

3. **Failure handling**
   - Most declarative hooks fail open by default so that a crash or timeout does not stall development.
   - Sensitive paths can fail closed.
     - **Pi** blocks tool_call or local user_bash fallback on errors.
     - **Codex** supports `onFailure: "block"` and refuses to start if a Required hook in requirements.toml fails to load.
     - **DSH** rejects review model failures with `AUTO_REVIEW_FAILED` and fails closed when ask lacks a responder.

4. **Trust and protection from self-modification**
   - A repository can introduce executable hooks via `.claude/settings.json`, `.codex/hooks.json`, `.grok/hooks/` or `.pi/extensions/`. Defenses vary.
     - OpenCode V2 automatically loads `.opencode/plugins/` subject to managed plugin.use policy.
     - Claude Code waits for interactive trust, Grok Build uses trusted_folders.toml and Pi runs project_trust with global and CLI extensions before loading project resources.
     - Codex stores normalized TOML SHA-256 approvals in user `[hooks.state]`, prevents project or plugin self-approval and rehashes the plugin tree at execution, rejecting symlinks and special files.
     - Grok Build uses Linux bwrap to mount `~/.grok/hooks/`, hooks-paths and trust files read-only. It checks inodes and hard links and filters mount, unshare, clone(CLONE_NEW*) and child networking with seccomp.

5. **Background work and reinjection**
   - Long scans, tests and notifications can run outside the main loop.
   - Claude Code accepts `async: true` or a first line of `{"async": true}`. With `asyncRewake: true` an exit 2 can wake an idle model through the notification queue.
   - Codex limits async concurrency with a session Semaphore(8), removes veto and stop powers and drains context at safe turn boundaries.
   - Grok Build starts SessionStart in a local task. StopFailure and StopCancelled use a single-worker FIFO TurnEndQueue with a 250 ms shutdown drain to keep interrupts responsive.

6. **Loop prevention, output budgets and cleanup**
   - Claude Code, Codex and Grok Build expose a stop_hook_active flag. Grok Build caps continuations at eight. DSH rechecks steering sent through agent.steer at agent/turn-stopping.
   - Codex output_spill moves context or feedback above 2,500 tokens to temporary files with head/tail previews. Grok Build caps input at 128 KiB, feedback at 10,000 characters and replacement at 64 KiB. Claude Code truncates UserPromptSubmit injection at 10,000 characters.
   - Claude Code refreshes captureHooksConfigSnapshot after accepted ConfigChange. OpenCode V2 preserves the unchanged prefix on reload, keeps working versions on failure and removes failing transforms via State.group. Pi invalidates stale ctx and pi references on reload or switch.

---

## 4. Hooks by project

Each **use case** describes a possible application inferred from the payload, handler result and how the caller consumes it. Section 6 lists existing implementations. Ask whether the side effect has happened and whether the caller waits for and acts on the result. Prevent writes before execution, inspect files after success and validate the entire change when the agent is ready to stop.

| Project | Official documentation and implementation | Choosing a hook |
| --- | --- | --- |
| [Claude Code](#41-claude-code) | [Hooks reference](https://code.claude.com/docs/en/hooks#precompact) · [Snapshot executor](../../../references/claude-code/src/utils/hooks.ts#L3961-L4025) | Online documentation allows `PreCompact` to block compaction. The third-party snapshot only concatenates successful output into instructions. |
| [Codex](#42-codex) | [Hooks guide](https://developers.openai.com/codex/hooks/) · [Request payload](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/events/model_request.rs) · [Compaction tests](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/events/compact.rs) | One generation may take several attempts. Track each with model request events and use `Stop` to evaluate the turn. |
| [Grok Build](#43-grok-build) | [Bundled user guide](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/docs/user-guide/10-hooks.md) · [Official examples](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/README.md) · [Startup dispatch](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/run_loop.rs#L1918-L1956) | `SessionStart` runs asynchronously. Nonzero built-in shell exits still use `PostToolUse`. Dispatch failures and MCP errors use `PostToolUseFailure`. |
| [Pi](#44-pi) | [Extension guide](https://docs.pi.dev/latest/extensions) · [Lifecycle and composition at this revision](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/docs/extensions.md#agent_start--agent_end--agent_before_settle--agent_settled) | Retries may follow a low-level run. Use `agent_before_settle` to continue and `agent_settled` to announce final idle. |
| [OpenCode V2](#45-opencode-v2) | [Plugin authoring guide](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/README.md) · [Session types](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/effect/session.ts) | Use `hook` for one request, `transform` for available capabilities and `subscribe` for progress. |
| [DeepSeek Harness](#46-deepseek-harness-dsh) | [Event index](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/event-producer-consumer.md) · [Agent lifecycle](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/agent-lifecycle.md) · [Tool pipeline](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/tools.md) | This selection covers agent operations. Display transient frames live, replay committed events and edit tool results before read-only `tools/result`. |

### 4.1 Claude Code

Claude Code established much of the declarative protocol. This snapshot has the broadest range of backends and enterprise controls in the comparison.

#### Architecture and loading
- **Settings** merge and deduplicate arrays from userSettings (`~/.claude/settings.json`), projectSettings (`.claude/settings.json`), localSettings (`.claude/settings.local.json`), flagSettings (`--settings`) and policySettings (remote managed > MDM > managed-settings.json plus managed-settings.d/*.json > Windows HKCU). [constants.ts](../../../references/claude-code/src/utils/settings/constants.ts), [settings.ts](../../../references/claude-code/src/utils/settings/settings.ts)
- **Sources** feed getHooksConfig in order. The startup captureHooksConfigSnapshot freezes settings. STATE.registeredHooks collects plugin hooks/hooks.json, SDK callbacks and internal registrations. appState.sessionHooks receives skill and child frontmatter. [hooks.ts](../../../references/claude-code/src/utils/hooks.ts), [hooksConfigSnapshot.ts](../../../references/claude-code/src/utils/hooks/hooksConfigSnapshot.ts), [registerSkillHooks.ts](../../../references/claude-code/src/utils/hooks/registerSkillHooks.ts), [registerFrontmatterHooks.ts](../../../references/claude-code/src/utils/hooks/registerFrontmatterHooks.ts)
- **Deduplication** uses the pluginRoot/skillRoot namespace and type signature such as shell + command + if. Later declarations win. Identical `${CLAUDE_PLUGIN_ROOT}/hook.sh` paths in different plugins remain distinct. Duplicate user, project and local commands run once.

#### Event timing

> `⛔` can block, cancel or continue. `✏️` can edit or inject. `👁` observes or notifies.

```mermaid
flowchart TD
    cc_boot(["Startup / workspace trust"]) --> cc_setup["Setup ✏️<br/>(--init / --maintenance with CLAUDE_ENV_FILE)"]
    cc_setup --> cc_ss["SessionStart ✏️<br/>(startup / resume / clear / compact)"]
    cc_ss --> cc_ups{"UserPromptSubmit ⛔✏️<br/>(after slash parsing, before inference)"}
    cc_ups -- "Exit 2 / block" --> cc_drop(["Show warning and abort turn"])

    subgraph cc_turn ["Turn loop"]
        cc_llm["Sample LLM<br/>(internal PostSamplingHook 👁 on completion)"]
        cc_sf["StopFailure 👁<br/>(replaces Stop to prevent loops)"]
        cc_stop{"Stop ⛔<br/>(receives stop_hook_active)"}
        cc_ti{"TeammateIdle ⛔"}

        subgraph cc_tool ["Tool call"]
            cc_ptu{"PreToolUse ⛔✏️<br/>(matcher + if prefilter / updatedInput)"}
            cc_ptu -- "deny / Exit 2" --> cc_rej["Deny and send feedback"]
            cc_ptu -- "allow / ask / undecided" --> cc_pol{"settings.json<br/>recheck deny / ask"}
            cc_pol -- "Approval needed" --> cc_pr{"PermissionRequest ⛔✏️<br/>(first answer decides allow / deny)"}
            cc_pr -- "Undecided, classifier denies" --> cc_pd["PermissionDenied ✏️<br/>(can return retry: true)"]
            cc_pr -- "deny" --> cc_rej
            cc_pol -- "Pass" --> cc_exec["Run tool"]
            cc_pr -- "allow" --> cc_exec
            cc_exec -- "Success" --> cc_post["PostToolUse ⛔✏️<br/>(edit MCP output / add feedback)"]
            cc_exec -- "Failure or interrupt" --> cc_postf["PostToolUseFailure ✏️<br/>(add context or feedback)"]
        end

        cc_llm -- "API error" --> cc_sf
        cc_llm -- "Tool requested" --> cc_ptu
        cc_rej --> cc_llm
        cc_pd --> cc_llm
        cc_post --> cc_llm
        cc_postf --> cc_llm

        cc_llm -- "No pending tools" --> cc_stop
        cc_stop -- "Resume on exit 2 / block" --> cc_llm
        cc_stop -- "Pass in team mode" --> cc_ti
        cc_ti -- "Block and keep working" --> cc_llm
    end

    cc_ups -- "Pass and add context" --> cc_llm
    cc_ti -- "Idle / exit" --> cc_se(["SessionEnd 👁<br/>(default 1.5 s, clear session hooks)"])
    cc_sf --> cc_se

    subgraph cc_side ["On-demand events outside the main sequence"]
        direction TB
        cc_s1["Compaction · PreCompact ✏️ (instructions only) → PostCompact 👁"]
        cc_s2["Children · SubagentStart ✏️ → child loop → SubagentStop ⛔"]
        cc_s3["Tasks · TaskCreated ⛔ (block deletes task) · TaskCompleted ⛔"]
        cc_s4["Environment · CwdChanged ✏️ · FileChanged ✏️ (watchPaths) · ConfigChange ⛔ (policy exempt) · InstructionsLoaded 👁 · WorktreeCreate ✏️ / WorktreeRemove 👁"]
        cc_s5["Input and extensions · Elicitation ⛔✏️ → ElicitationResult ⛔✏️ · Notification 👁 · StatusLine · FileSuggestion"]
    end
```

#### 27 standard events and related entry points
See the event list in [coreSchemas.ts](../../../references/claude-code/src/entrypoints/sdk/coreSchemas.ts).

- **Tools and permissions (5)**
  - `PreToolUse` — Before permission checks and execution, match `tool_name` and optionally prefilter with `if`. Decisions rank `deny > ask > allow`. An allow still respects settings denies and prompts. Supply `updatedInput` or `additionalContext`, or set `continue: false` to end the loop.
    **Use case** — Check the destination before a write to protect generated files, or scope a test command to the current package.
  - `PostToolUse` — After success, match `tool_name` and optionally `if`. Send blocking feedback or `additionalContext`, halt with `continue: false`, or replace MCP output through `updatedMCPToolOutput`.
    **Use case** — Lint the actual file on disk and return line numbers and fixes. Blocking feedback cannot undo a write.
  - `PostToolUseFailure` — After a tool error, match `tool_name` and optionally `if`. Read `error` and optional `is_interrupt` and supply `additionalContext` or blocking feedback.
    **Use case** — Offer setup instructions for a missing dependency and suppress retry advice after a user interrupt.
  - `PermissionRequest` — When interactive, headless or SDK execution needs approval, match `tool_name` and optionally `if`. Given optional `permission_suggestions`, the first `permissionRequestResult` decides. An allow can carry `updatedInput` and `updatedPermissions`. A deny can include `message` and `interrupt: true`.
    **Use case** — Check a temporary grant’s path and expiry only when approval would otherwise interrupt work.
  - `PermissionDenied` — On an auto-mode classifier denial, match `tool_name` and inspect `reason`. Returning `hookSpecificOutput.retry: true` adds a retry hint.
    **Use case** — Track false positives and suggest another attempt once a prerequisite is fixed. The original denial stands. [`toolExecution.ts`](../../../references/claude-code/src/services/tools/toolExecution.ts#L1073-L1103)
- **Sessions, prompts and stopping (7)**
  - `SessionStart` — Match `source` on `startup|resume|clear|compact`. Blocking errors are ignored. Collect `additionalContext`, `initialUserMessage` and `watchPaths`. Supply `CLAUDE_ENV_FILE` and skip HTTP hooks.
    **Use case** — Refresh branch information and unfinished work after resume or compaction, before the next inference.
  - `Setup` — On `--init`, `--init-only` or `--maintenance`, match `trigger` on `init|maintenance`. Collect `additionalContext` and supply `CLAUDE_ENV_FILE`. HTTP hooks are skipped.
    **Use case** — Reserve slow dependency checks or reindexing for explicit setup or maintenance.
  - `UserPromptSubmit` — Runs after basic input and slash-command parsing, before inference, with no matcher. Exit 2 or `decision: "block"` stops the request. The snapshot still quotes the input in a warning. Exit 0 stdout and `additionalContext` supply up to 10,000 characters per item.
    **Use case** — Catch pasted credentials before transmission or expand a ticket number into acceptance criteria.
  - `Stop` — At normal completion on the main thread with no pending tools, without a matcher. Receives `stop_hook_active` and optional `last_assistant_message`. Exit 2 or a blocking error sends a meta message and continues the loop. API errors skip this event.
    **Use case** — Run the full suite once edits are complete. Return the first actionable failure and use `stop_hook_active` to bound retries.
  - `StopFailure` — Replaces Stop on API failure to avoid loops. Match `error` on `rate_limit|authentication_failed|billing_error|invalid_request|server_error|max_output_tokens|unknown`. Dispatch is fire-and-forget.
    **Use case** — Route quota and authentication alerts separately and skip completion checks on API failures.
  - `SessionEnd` — On exit, clear or resume switch, match `reason` on `clear|resume|logout|prompt_input_exit|other|bypass_permissions_disabled`. The default timeout is 1,500 ms. Session hooks are then cleared.
    **Use case** — Release a lock on exit or save a short handoff before switching. Keep cleanup bounded.
  - `Notification` — Observe permission, idle, authentication success and MCP elicitation notices by `notification_type`.
    **Use case** — Send desktop alerts selectively when approvals or MCP questions need attention.
- **Collaboration and tasks (5)**
  - `SubagentStart` — Before a child starts, match `agent_type` and inject `additionalContext` into its initial messages.
    **Use case** — Give a review checklist only to the reviewer, saving context elsewhere.
  - `SubagentStop` — At child completion, match `agent_type`. Receives `stop_hook_active`, `agent_id`, `agent_transcript_path`, `agent_type` and optional `last_assistant_message`. Blocking errors continue the child. Agent frontmatter maps Stop here.
    **Use case** — Require file locations and evidence before handoff and let the same child fill gaps.
  - `TeammateIdle` — After Stop passes, before a teammate idles, with no matcher. Receives `teammate_name` and `team_name`. A blocking error keeps that teammate working.
    **Use case** — Require a handoff note before a teammate goes idle.
  - `TaskCreated` — Immediately after creation, without a matcher. A blocking error deletes the new task and throws.
    **Use case** — Compare the new record with existing tickets and keep duplicates out of the queue.
  - `TaskCompleted` — On marking a task `completed` or checking unfinished tasks when a teammate stops. No matcher. A blocking error rejects completion or keeps work going.
    **Use case** — Require evidence such as a test report for each task before closing it.
- **Compaction, MCP and environment (10)**
  - `PreCompact` — Before manual or automatic compaction, match `trigger` on `manual|auto`. Successful stdout becomes `newCustomInstructions`. This snapshot’s `executePreCompactHooks` skips `hasBlockingResult` and cannot veto compaction.
    **Use case** — Tell the summarizer to preserve failing tests, decisions and next steps while the original context is available.
  - `PostCompact` — After compaction, match `trigger` on `manual|auto`. Receive `compact_summary` for observation and display only.
    **Use case** — Compare the actual summary against the task list and record omissions to improve future instructions.
  - `Elicitation` — When an MCP server asks for input, match `mcp_server_name`. Reply with `accept`, `decline` or `cancel` and optional `content`. Blocking becomes a decline.
    **Use case** — Prefill a project ID for a known server and leave judgment calls to the user.
  - `ElicitationResult` — After the user replies, match `mcp_server_name` and optionally rewrite `action` or `content`. Blocking becomes a decline.
    **Use case** — Check the completed form for accidentally included sensitive data before returning it to the server.
  - `ConfigChange` — On detected settings or skill changes, match `source` on `user_settings|project_settings|local_settings|policy_settings|skills`. Exit 2 or `decision: "block"` prevents application except for mandatory policy settings.
    **Use case** — Check for relaxed project permissions before reload and audit mandatory policy changes.
  - `InstructionsLoaded` — When loading `CLAUDE.md` or `.claude/rules/*.md`, match `load_reason` on `session_start|nested_traversal|path_glob_match|include|compact`. Observe `memory_type` and optional `globs` asynchronously.
    **Use case** — Trace which directory visit activated a rule when instructions conflict.
  - `WorktreeCreate` — Replaces built-in Git worktree creation. No matcher. The first successful nonempty stdout or `hookSpecificOutput.worktreePath` supplies the directory.
    **Use case** — Provision an isolated directory for another VCS and return its actual path.
  - `WorktreeRemove` — On isolated workspace cleanup, use `worktree_path` to replace or customize removal. No matcher.
    **Use case** — Use the registered path to release the temporary workspace and its associated resources.
  - `CwdChanged` — On a shell directory change, clear the old environment file, expose `CLAUDE_ENV_FILE`, invalidate cached environment data, update `watchPaths` for FileChanged and display `systemMessage`. No matcher.
    **Use case** — Switch virtual environments and watched dependencies when moving between packages in a monorepo.
  - `FileChanged` — On a chokidar `change|add|unlink`, match `basename(file_path)`. The matcher also names static watches. Refresh the environment cache with `CLAUDE_ENV_FILE` and optionally replace `watchPaths`.
    **Use case** — Refresh Node after an edit to `.nvmrc` even if the directory stays the same.
- **Outside `HOOK_EVENTS` (3)**
  - `StatusLine` — The top-level `settings.statusLine` command renders the bottom status line with a 5 s default timeout.
    **Use case** — Keep the branch and remaining context visible.
  - `FileSuggestion` — The top-level `settings.fileSuggestion` command customizes file completion with a 5 s default timeout.
    **Use case** — Rank source files above generated artifacts using a project index.
  - `PostSamplingHook` — An internal fire-and-forget callback after sampling for SessionMemory, MagicDocs and SkillImprovement. It is absent from `settings.json`. [postSamplingHooks.ts](../../../references/claude-code/src/utils/hooks/postSamplingHooks.ts)
    **Use case** — Refresh session memory from the completed reply without processing partial answers in tool callbacks.

#### Six backends and their protocols
Definitions appear in [schemas/hooks.ts](../../../references/claude-code/src/schemas/hooks.ts), [types/hooks.ts](../../../references/claude-code/src/types/hooks.ts).
1. **`command`** uses Bash or PowerShell with a 600 s default (1.5 s for SessionEnd). Four tool events support pre-spawn `if` filtering such as `"if": "Bash(git *)"`. Skill hooks with `once: true` remove themselves after success. Supports `async: true`, first-line `{"async": true}`, `asyncRewake: true` and `CLAUDE_ENV_FILE` on SessionStart, Setup, CwdChanged and FileChanged for later Bash sessions.
2. **`prompt`** defaults to 30 s. A small model returns `{ ok: boolean, reason?: string }` in one turn. False blocks. Available on the REPL loop only. [execPromptHook.ts](../../../references/claude-code/src/utils/hooks/execPromptHook.ts)
3. **`agent`** defaults to 60 s. A verifier child uses dontAsk, a read-only transcript and up to 50 turns without nested delegation. SyntheticOutputTool requires `{ ok, reason? }`. [execAgentHook.ts](../../../references/claude-code/src/utils/hooks/execAgentHook.ts)
4. **`http`** defaults to 600 s. POST JSON without redirects. Header variables use `hook.allowedEnvVars ∩ policy.httpHookAllowedEnvVars` with CRLF protection. Skips SessionStart and Setup. [execHttpHook.ts](../../../references/claude-code/src/utils/hooks/execHttpHook.ts)
5. **`callback`** supports SDK and internal callbacks. **`function`** supports session-local synchronous or asynchronous boolean predicates with a 5 s default. [sessionHooks.ts](../../../references/claude-code/src/utils/hooks/sessionHooks.ts)
6. **Bidirectional `HOOK_PROMPTS`** keeps stdin open for PreToolUse and UserPromptSubmit. Scripts emit `{ prompt, message, options }` for a host dialog and read the answer from stdin.

#### Security and trust
- **Workspace trust** uses shouldSkipHookDueToTrust before interactive approval. Noninteractive `-p` and SDK modes assume trust. `--bare` and `CLAUDE_CODE_SIMPLE=1` skip hooks.
- **Policy** protects managed hooks from local disableAllHooks. Only `policySettings.disableAllHooks: true` disables everything. allowManagedHooksOnly permits managed hooks and SDK callbacks. strictPluginOnlyCustomization blocks local settings hooks and limits frontmatter sources.
- **HTTP and sandbox** checks use a custom DNS lookup at connect time to reject private and metadata addresses while allowing `127.0.0.0/8` and `::1`. Sandbox mode uses a local allowlisting proxy. Commands run outside the BashTool sandbox. CLAUDE_CODE_SUBPROCESS_ENV_SCRUB removes 21 credential categories. [ssrfGuard.ts](../../../references/claude-code/src/utils/hooks/ssrfGuard.ts), [subprocessEnv.ts](../../../references/claude-code/src/utils/subprocessEnv.ts)

---

### 4.2 Codex

The separate `codex-rs/hooks` crate emphasizes schemas, layered discovery, MCP and per-hook and plugin integrity checks.

#### Architecture and loading
- **Modules** include `codex-rs/protocol/src/hooks.rs` for wire types, `codex-rs/config/src/hook_config.rs` for JSON/TOML, `codex-rs/hooks/src/` for discovery, matching, concurrency, execution, parsing, spill and fingerprints, and `codex-rs/core/src/hook_runtime.rs` for session and turn integration, OTEL metrics and memory contamination markers.
- **Feature flag** `Feature::CodexHooks` (key `hooks`, legacy `codex_hooks`) is Stage::Stable and enabled by default. Disabling it retains allowlisted builtin hooks. [features/src/lib.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/features/src/lib.rs)
- **Discovery** appends managed requirements, active ConfigLayerStack (PackagedDefaults → Mdm → System → EnterpriseManaged → User → Project → SessionFlags → LegacyManaged), enabled plugins and runtime overrides (remote Environment and ExecutorScoped cleanup). Ordinary hooks all run without deduplication. Each layer can use hooks.json or config.toml’s `[hooks]`. Two nonempty sources load with a warning. Linked Git worktrees use the main checkout’s `.codex/`. [discovery.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/discovery.rs), [dispatcher.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/dispatcher.rs), [config/src/loader/mod.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/config/src/loader/mod.rs)

#### Event timing

```mermaid
flowchart TD
    cx_boot(["Approve each SHA-256 at startup<br/>and verify plugin trees"]) --> cx_ss{"SessionStart ⛔✏️<br/>(startup / resume / clear / compact / fork)"}
    cx_ss -- "continue: false" --> cx_abort(["Abort turn"])
    cx_ss -- "Pass with developer context" --> cx_ups{"UserPromptSubmit ⛔✏️<br/>(before saving initial or steering input)"}
    cx_ups -- "block / Exit 2 / continue: false" --> cx_abort

    subgraph cx_turn ["Turn loop"]
        cx_pmr["PreModelRequest 👁<br/>(each sampling / compaction attempt)"]
        cx_pmr --> cx_llm["Call LLM"]
        cx_llm --> cx_postmr["PostModelRequest 👁<br/>(completed / failed / cancelled, MCP budget)"]
        cx_int["Interrupt 👁<br/>(root only, 1–3 s)"]
        cx_stop{"Stop ⛔<br/>(root stop gate)"}
        cx_aa["AfterAgent 👁<br/>(legacy notify, fire-and-forget)"]
        cx_done["Stop now and suppress AfterAgent"]

        subgraph cx_tool ["Tool call"]
            cx_ptu{"PreToolUse ⛔✏️<br/>(deny or allow + updatedInput, fixed environment)"}
            cx_ptu -- "deny / Exit 2" --> cx_rej["Deny and send feedback"]
            cx_ptu -- "Pass / edited" --> cx_need{"Approval needed?"}
            cx_need -- "Yes" --> cx_pr{"PermissionRequest ⛔<br/>(before Guardian / human, any deny wins)"}
            cx_pr -- "deny / Exit 2" --> cx_rej
            cx_pr -- "Undecided" --> cx_guard["Guardian / human review"]
            cx_guard -- "Deny" --> cx_rej
            cx_guard -- "Pass" --> cx_exec["Run tool"]
            cx_pr -- "allow (excludes Environment and needs_verdict)" --> cx_exec
            cx_need -- "No" --> cx_exec
            cx_exec -- "Success" --> cx_post["PostToolUse ⛔✏️<br/>(replace with feedback, success only)"]
            cx_exec -- "Failure" --> cx_err["Return error and skip PostToolUse"]
        end

        cx_postmr -- "User interrupt (TurnAbortReason::Interrupted)" --> cx_int
        cx_postmr -- "Tool requested" --> cx_ptu
        cx_rej --> cx_pmr
        cx_post --> cx_pmr
        cx_err --> cx_pmr

        cx_postmr -- "No further tools" --> cx_stop
        cx_stop -- "block / exit 2 (set stop_hook_active=true)" --> cx_pmr
        cx_stop -- "Pass without continue: false" --> cx_aa
        cx_stop -- "continue: false" --> cx_done
    end

    cx_ups -- "Pass with extra message" --> cx_pmr
    cx_aa --> cx_se(["SessionEnd 👁<br/>(root after MCP/exec shutdown, no mcp_tool)"])
    cx_done --> cx_se
    cx_int --> cx_se

    subgraph cx_side ["On-demand events outside the main sequence"]
        direction TB
        cx_s1["Compaction · PreCompact ⛔ → Pre/PostModelRequest → PostCompact ⛔ → SessionStart(compact) after automatic in-turn compaction"]
        cx_s2["Children · SubagentStart ✏️ (skip system children) → child loop → SubagentStop ⛔"]
    end
```

#### 14 standard events and legacy AfterAgent/notify
Nine events support matchers and five ignore them. Tool aliases map exec_command to Bash, add Write/Edit for apply_patch and Agent for spawn_agent, and use `mcp__<server>__<tool>` for MCP. [codex-rs/hooks/src/lib.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/lib.rs), [hook_names.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/core/src/tools/hook_names.rs)

- **Session and child lifecycle (4)**
  - `SessionStart` — Match `source` on `startup|resume|clear|compact|fork` at root turn startup or after automatic compaction. Add `additionalContext`, stdout or a synchronous MCP `EncryptedContent` block as developer context. `continue: false` aborts the turn.
    **Use case** — Load project conventions once and restore long-term memory after a fork or compaction.
  - `SubagentStart` — Match `agent_type` for a new or forked `ThreadSpawn` child or managed worker. Internal system agents skip it. Supply `additionalContext` or stdout. `continue: false` is ignored.
    **Use case** — Give only test workers the relevant acceptance criteria.
  - `SessionEnd` — Match `reason` (currently `other`) at root cleanup after rollout flush and MCP/exec shutdown. No `mcp_tool`. The timeout defaults to 1 s and caps at 3 s. Stdout is ignored.
    **Use case** — Queue the flushed transcript for archiving with a short local command after MCP shuts down.
  - `Interrupt` — Only a root `TurnAbortReason::Interrupted` after rollout flush. No matcher. The timeout defaults to 1 s and caps at 3 s. Only `systemMessage` is accepted in JSON.
    **Use case** — Release the interrupted turn’s browser resources while keeping the session available.
- **Input and inference (3)**
  - `UserPromptSubmit` — Before recording initial or steering input, without a matcher. `decision: "block"`, exit 2 with stderr or `continue: false` prevents recording and sending. Plain stdout or `additionalContext` adds developer context.
    **Use case** — Check both initial and mid-turn input for sensitive content before storing it.
  - `PreModelRequest` — Observe every `sampling`, `foreground_compaction` or `background_compaction` attempt before dispatch. No matcher. Discovery rejects `onFailure: "block"`.
    **Use case** — Start timing by `request_id` and `attempt_number` and count retries separately for generation and compaction.
  - `PostModelRequest` — After completion, failure or cancellation, read `status`, `error`, `token_usage` and `response_id`. No matcher or veto. Synchronous MCP can charge `structuredContent.extra_codex_rollout_budget_units`.
    **Use case** — Pair attempts to measure latency, failure rates and known usage. Treat missing `token_usage` on cancellation as unknown.
- **Tools and approval (3)**
  - `PreToolUse` — Match canonical `tool_name` or aliases before function, MCP, exec or patch calls. `review_only` runs only synchronous control hooks. Deny via `permissionDecision: "deny"`, legacy `decision: "block"` or exit 2 with stderr. Use `allow` with `updatedInput`, preserving `environment_id` and `server`. Supports `additionalContext`. Bare allow, ask and `continue: false` are invalid.
    **Use case** — Add `-q` to bare `pytest` while preserving the environment and downstream approvals.
  - `PermissionRequest` — Match `tool_name` or aliases before Guardian or human review. `decision.behavior: "allow"` grants unless `needs_verdict` is set or the source is Environment. Any deny or exit 2 with stderr wins.
    **Use case** — Apply organization rules to requests that reach approval, such as writes outside permitted directories.
  - `PostToolUse` — Match `tool_name` or aliases only after success. `decision: "block"` or exit 2 with stderr rejects and replaces the model-facing result. `continue: false` substitutes feedback. Supports `additionalContext` but rejects `updatedMCPToolOutput`.
    **Use case** — Check affected files after a successful patch and return diagnostics. This cannot undo the patch or count failed calls.
- **Compaction and stopping (4 plus one legacy)**
  - `PreCompact` — Before compaction, match `trigger` on `manual|auto`. `continue: false` stops both compaction and the turn.
    **Use case** — Checkpoint the original history and halt if preservation fails.
  - `PostCompact` — After successful compaction, match `trigger` on `manual|auto`. `continue: false` stops the turn.
    **Use case** — Invalidate caches tied to the old context. Use SessionStart with source `compact` to restore instructions.
  - `Stop` — No matcher. Runs at root completion without more tool calls. Memory consolidation runs policy/executor hooks only. `decision: "block"` with `reason` or exit 2 with stderr feeds back a continuation and sets `stop_hook_active = true`. `continue: false` forces a stop and suppresses legacy notify.
    **Use case** — Check the build before delivery. Use block to request fixes and continue false for an immediate halt.
  - `SubagentStop` — Match `agent_type` at `ThreadSpawn` or managed worker completion. Includes `agent_id`, `agent_type` and `agent_transcript_path`. Same continuation and forced-stop rules as Stop.
    **Use case** — Have the same worker repair missing evidence or formatting before handoff.
  - `AfterAgent` — Legacy `notify = [...]`, no matcher. After Stop, launch asynchronously with JSON as the last argument unless Stop returns `should_stop: true`. [legacy_notify.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/legacy_notify.rs)
    **Use case** — Send a completion notification after the gate passes so each revision request stays quiet.

#### Backends, scheduling and output
- **Two supported backends**
  - `command` supports commandWindows overrides, Unix session group cleanup, Windows JobObject and a PowerShell wrapper preserving exit 2. Default timeout is 600 s except SessionEnd and Interrupt (1 s default, 3 s cap).
  - `mcp_tool` supports every event except SessionEnd, substitutes `${field.nested}` templates while preserving JSON types for whole placeholders, and parses text like commands. Synchronous SessionStart supports EncryptedContent up to 40,000 bytes. [mcp_runner.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/mcp_runner.rs)
  - Discovery rejects prompt and agent after deserialization. There is no HTTP backend.
- **Concurrency and output** use FuturesUnordered for synchronous hooks and merge in configured_order. The last completed PreToolUse edit wins. Any PermissionRequest denial prevails. The 24 Draft-07 input/output schemas enforce deny_unknown_fields. Use `onFailure: "block"` where supported. Excess additionalContextLimit output (default 2,500 tokens) spills to disk. [schema.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/schema.rs), [output_spill.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/output_spill.rs)

#### Security and trust
- **Per-hook approval** hashes normalized TOML with SHA-256 for unmanaged, non-builtin hooks. Only User and SessionFlags may supply `[hooks.state."<key>"]`. Untrusted or Modified hooks are skipped. Automation can explicitly bypass trust with `--dangerously-bypass-hook-trust`. [config_rules.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/config_rules.rs)
- **Plugin integrity** also hashes the entire plugin root on each run with codex-plugin-bundle-v1, rejecting symlinks and special files. [plugin_trust.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/plugin_trust.rs), [plugin_fingerprint.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/plugin_fingerprint.rs)
- **Project and enterprise settings** disable untrusted ConfigLayerEntry sources including .codex/hooks.json. The requirements.toml setting `allow_managed_hooks_only = true` excludes unmanaged hooks. Required loading errors fail closed at startup.
- **Child environments** start with env_clear(), replay the snapshot and remove NON_INHERITABLE_ENV_VARS such as exec-server, Guardian API keys and SPIFFE/OIDC credentials. [command_runner.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/hooks/src/engine/command_runner.rs)

---

### 4.3 Grok Build

Grok Build’s `xai-grok-hooks` follows Claude Code and Cursor conventions with system isolation (bwrap, seccomp and SSRF controls), model-facing output replacement and ACP embedding.

#### Architecture and loading
- **Sources** in assemble_hooks include TOML (SystemManaged=7 > Requirements=6 > SignedRequirements=5 > Managed=4 > UserRequirements=3 > User=2), global `$GROK_HOME/hooks/*.json`, hooks-paths, `~/.claude/settings*.json`, `~/.cursor/hooks.json` and trusted project `.grok/hooks`, `.claude/settings*.json` and `.cursor/hooks.json`. Plugins and child frontmatter follow. [discovery.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/discovery.rs)
- **Deduplication** uses `(canonical_event, command_raw, url_raw, configured_matcher)`. Higher authority wins, then the earliest declaration.
- **Aliases** accept snake_case, PascalCase, camelCase and Cursor names such as beforeSubmitPrompt, beforeShellExecution and afterFileEdit. Tool names expand both ways between Bash and run_terminal_command or Edit/Write and search_replace/hashline_edit. [claude_alias.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-tools/src/types/claude_alias.rs)

#### Event timing

```mermaid
flowchart TD
    gb_boot(["Create session (trusted_folders check)"]) --> gb_ss["SessionStart 👁<br/>(background spawn_local, session/new proceeds)"]
    gb_boot --> gb_ups{"UserPromptSubmit ⛔<br/>(beforeSubmitPrompt alias, synthetic/children observe)"}
    gb_ups -- "Primary human input blocked / exit 2" --> gb_drop(["Drop before history and pause queue"])

    subgraph gb_turn ["Turn loop"]
        gb_llm["LLM inference"]
        gb_stop{"Stop ⛔<br/>(up to 8 continuations per turn)"}
        gb_sf["StopFailure 👁<br/>(async FIFO TurnEndQueue)"]
        gb_sc["StopCancelled 👁<br/>(async FIFO TurnEndQueue)"]

        subgraph gb_tool ["Tool call"]
            gb_ptu{"PreToolUse ⛔✏️<br/>(first deny / ask / invalid updatedInput fails closed)"}
            gb_ptu -- "deny / exit 2 / validation failure" --> gb_rej["Block call"]
            gb_ptu -- "Pass / ask (force confirmation)" --> gb_pm{"Plan edit gate +<br/>PermissionManager"}
            gb_pm -- "PolicyDeny / user Reject" --> gb_pd["PermissionDenied 👁<br/>(excludes Cancelled)"]
            gb_pm -- "Pass" --> gb_exec["Run tool"]
            gb_exec -- "Ok without MCP error<br/>(includes nonzero built-in shell exits)" --> gb_post["PostToolUse ⛔✏️<br/>(updatedToolOutput for model only)"]
            gb_exec -- "MCP error or hard Err" --> gb_postf["PostToolUseFailure ✏️<br/>(additionalContext only)"]
        end

        gb_llm -- "Tool requested" --> gb_ptu
        gb_rej --> gb_llm
        gb_pd --> gb_llm
        gb_post --> gb_llm
        gb_postf --> gb_llm

        gb_llm -- "Normal completion (exclusive)" --> gb_stop
        gb_stop -- "block / Exit 2 / additionalContext" --> gb_llm
        gb_llm -- "API error" --> gb_sf
        gb_llm -- "Interrupt / rejection / limit" --> gb_sc
    end

    gb_ups -- "Pass" --> gb_llm
    gb_stop -- "Pass / continue: false" --> gb_end_prep["Join pending SessionStart on shutdown<br/>→ SessionEnd 👁 (1.5 s default, 60 s cap)"]
    gb_sf --> gb_end_prep
    gb_sc --> gb_end_prep
    gb_end_prep --> gb_se(["Main session emits Stop 👁<br/>(shutdown / channel_closed)"])

    subgraph gb_side ["On-demand events outside the main sequence"]
        direction TB
        gb_s1["Compaction · PreCompact 👁 → PostCompact 👁 (manual / auto)"]
        gb_s2["Children · SubagentStart 👁 → child loop → SubagentStop ⛔ (8 continuations max)"]
        gb_s3["Notification 👁 (permission_prompt / agent_error / idle_prompt) · separate Pager hooks"]
    end
```

#### 15 canonical events
Thirteen events accept matchers. UserPromptSubmit and Stop ignore them. [xai-grok-hooks/src/event.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/event.rs)

- **Sessions and input (3)**
  - `SessionStart` — Match `source` on `new` for empty history or `load` otherwise. An independent `spawn_local` Observe task runs for the primary session without blocking `session/new`. Children skip it. Can display `systemMessage`.
    **Use case** — Record startup and the working directory asynchronously. The first turn cannot rely on setup having finished.
  - `UserPromptSubmit` — No matcher. Alias `beforeSubmitPrompt`. Skip `ModelAuthoredUntrusted`. Only human primary input can be blocked by `decision: "block"` or exit 2, preventing history insertion and pausing queued input. Synthetic wakes and children are observational. No `additionalContext`.
    **Use case** — Reject accidental pastes before storage and explain why to the sender. Synthetic wakes cannot be gated here.
  - `SessionEnd` — Match `reason` such as `shutdown` or `channel_closed`. Join outstanding startup work before teardown. Observe only, with a 1.5 s default and 60 s cap.
    **Use case** — Close the audit record and distinguish a normal shutdown from a client disconnect.
- **Tools and permissions (4)**
  - `PreToolUse` — Match resolved `tool_name` before plan checks and PermissionManager. Aliases include `beforeShellExecution`, `beforeMCPExecution` and `beforeReadFile`. MCP coercion may rerun the Tool gate. Allow, deny (first wins), ask for human review or defer. Invalid `updatedInput` fails closed and cannot change the target. Escaped `additionalContext` arrives after execution in a `<system-reminder>`.
    **Use case** — Require confirmation for expensive commands. Deduplicate counters and alerts across coercion checks.
  - `PermissionDenied` — Match `tool_name` after `PolicyDeny` or user `Reject`, excluding `Cancelled`. Observe only.
    **Use case** — Compare policy and user rejections when investigating overly strict rules or unclear prompts.
  - `PostToolUse` — Match `tool_name` after `Ok` without MCP error, including nonzero built-in shell exits. Aliases include `afterShellExecution`, `afterMCPExecution` and `afterFileEdit`. PostTool accepts `decision: "block"` or exit 2 feedback, `additionalContext` and `updatedToolOutput` or `updatedMCPToolOutput`. Only model text changes. Scrollback, history and telemetry retain the original. [post_tool_use_delivery.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/post_tool_use_delivery.rs)
    **Use case** — Extract failing test lines even on nonzero shell exit. Protect original logs separately.
  - `PostToolUseFailure` — Match `tool_name` on MCP errors or hard dispatch `Err`. Deliver only `additionalContext`. Blocking and output replacement are ignored.
    **Use case** — Suggest a local alternative or recovery instructions when an MCP service is unavailable.
- **Completion, children, notifications and compaction (8)**
  - `Stop` — No matcher. Normal primary completion excludes failure and cancellation. The Stop gate continues on `decision: "block"`, exit 2 or `additionalContext` up to `MAX_STOP_HOOK_CONTINUATIONS_PER_TURN = 8`. `continue: false` forces a stop. Shutdown or channel closure also sends an observation with a 5 s budget. [stop_gate.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/stop_gate.rs)
    **Use case** — Run a build on normal completion and filter teardown events to avoid a duplicate build.
  - `StopFailure` — Match `error` on `rate_limit|authentication_failed|invalid_request|server_error|max_output_tokens|unknown`. API failures enter the asynchronous FIFO TurnEndQueue for observation.
    **Use case** — Group API incidents by type and route authentication problems to configuration owners.
  - `StopCancelled` — Match `reason` on `user_interrupt|permission_rejected|permission_cancelled|max_turns|no_progress|unknown`. Observe asynchronously through TurnEndQueue. Supersession, teardown and inherited child interrupts are suppressed.
    **Use case** — Track stalled turns separately from deliberate cancellations and suppress false success notices.
  - `Notification` — Match `notification_type` on `permission_prompt|agent_error|idle_prompt` for approval waits, exhausted retries or about a minute of idle time. Observe only. Hook updates are excluded to avoid recursion.
    **Use case** — Page the operator promptly for approvals and batch idle reminders.
  - `SubagentStart` — Match `subagent_type` on a child startup update. Observe only.
    **Use case** — Start progress or timing by child ID for parallel work. This cannot inject child instructions.
  - `SubagentStop` — Match `subagent_type` at child completion. Legacy `SubagentEnd` and agent frontmatter Stop map here. The Stop gate supports up to eight continuations or a forced stop with `continue: false`.
    **Use case** — Check each child’s last answer against its assignment and request a bounded follow-up.
  - `PreCompact` — Observe `source` (`manual|auto`) before compaction.
    **Use case** — Count manual and automatic starts to investigate context pressure.
  - `PostCompact` — Observe `source` (`manual|auto`) after compaction.
    **Use case** — Pair completion with start to estimate duration. The source alone cannot reveal or replace the summary.

#### Backends and supporting integrations
- **Two user backends and two integrations**
  1. `command` checks unresolved environment variables before using the shell for metacharacters. Otherwise it executes directly relative to source_dir. Process groups enable tree cleanup on exit or timeout. [runner/command.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/runner/command.rs)
  2. `http` requires HTTPS, disables redirects and rejects private network destinations. The envelope carries both `hookEventName: "pre_tool_use"` and `hook_event_name: "PreToolUse"`. [runner/http.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/src/runner/http.rs)
  3. **ACP** hosts register via `session/new` with `_meta["x.ai/hooks"]`. Gates use parallel reverse RPC `x.ai/hooks/run` and observations use `x.ai/hooks/event`. [acp_session/hooks.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session/hooks.rs)
  4. **Pager** has a separate `[[ui.notifications.hooks]]` channel. [notifications/hooks.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-pager/src/notifications/hooks.rs)
     **Use case** — Send desktop notices using `GROK_EVENT`, `GROK_MESSAGE` and optional `GROK_SESSION_ID`. Script output cannot affect the turn.

#### Security and tamper protection
- **Trust** uses `~/.grok/trusted_folders.toml` for project hooks, ignores inline plugin agent frontmatter hooks and confines canonical paths from /hooks-add to `$GROK_HOME/` (CWE-427).
- **Managed policy** verifies SignedRequirements against the exact bytes read once to avoid TOCTOU. The allow_managed_hooks_only PolicyPin only tightens.
- **Linux isolation** uses bwrap read-only binds for `$GROK_HOME/hooks/`, hooks-paths and trust files. It rejects symlinks and hard links, checks statvfs ST_RDONLY and filters namespace and mount calls. Restricted mode adds pre_exec seccomp BPF for connect, bind, sendto and io_uring calls. [hook_write_deny.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-sandbox/src/hook_write_deny.rs), [child_net.rs](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-sandbox/src/child_net.rs)

---

### 4.4 Pi

Pi unified its former `hooks/` and `tools/` systems into in-process **Extensions**.

#### Architecture and core pipeline
- **Extension modules** export a default TS/JS factory `(pi: ExtensionAPI) => void | Promise<void>`. jiti transpiles in process. Compiled binaries share dependencies through jiti/static and virtual modules without a user build. [loader.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/loader.ts)
- **Transactional loading** stages registrations during ExtensionAPI loading, calls commit() on success and discard() on failure. Alongside pi.on, extensions register tools, slash commands, shortcuts, CLI flags, renderers, providers, virtual models, MCP servers and pi.events for cross-extension communication. [types.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/types.ts)
- **Discovery order** is CLI -e, settings.json packages, settings.json extensions, trusted `<cwd>/.pi/extensions/` and `~/.pi/agent/extensions/`, four built-ins (builtin:llama.cpp, codemode, tool-search and mcp), then SDK factories. The last three built-ins allow same-name replacements. [package-manager.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/package-manager.ts), [resource-loader.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/resource-loader.ts)

#### Event timing

```mermaid
flowchart TD
    pi_p1(["Phase one loads global and CLI -e extensions"]) --> pi_trust{"project_trust ⛔<br/>(first yes / no wins)"}
    pi_trust -- "trusted: yes" --> pi_p2["Phase two loads project .pi/extensions/"]
    pi_trust -- "trusted: no" --> pi_ss
    pi_p2 --> pi_ss["session_start 👁"]
    pi_ss --> pi_res["resources_discover ✏️<br/>(combine skill / prompt / theme paths)"]

    pi_res --> pi_in_type{"Input type"}
    pi_in_type -- "Direct ! shell command" --> pi_ub["user_bash ⛔✏️<br/>(errors fail closed, supply operations/result)"]
    pi_in_type -- "Prompt / RPC / extension" --> pi_in{"input ⛔✏️<br/>(chain transform / consume via handled)"}
    pi_in -- "handled" --> pi_idle_wait(["Consume and wait"])

    subgraph pi_run ["Agent run"]
        pi_bas["before_agent_start ✏️<br/>(inject message / override systemPrompt)"] --> pi_as["agent_start 👁"]
        pi_ae["agent_end 👁"]
        pi_abs{"agent_before_settle ✏️<br/>(append entries and set continue: true)"}
        pi_settled["agent_settled 👁<br/>(finally idle)"]

        subgraph pi_turn ["Turn"]
            pi_ts["turn_start 👁"] --> pi_ctx["context ✏️ (without system)<br/>→ context_with_system ✏️"]
            pi_ctx --> pi_http["cache_warming_decision ✏️<br/>→ before_provider_headers ✏️<br/>→ before_provider_request ✏️"]
            pi_http --> pi_resp["after_provider_response 👁<br/>→ provider_stream_event 👁"]
            pi_resp --> pi_msg["message_start 👁 → message_update 👁<br/>→ message_end ✏️ (fixed role)"]
            pi_te["turn_end ✏️<br/>(edit draft entries and continue)"]

            subgraph pi_tool ["Tool call"]
                pi_tes["tool_execution_start 👁"] --> pi_tc{"tool_call ⛔✏️<br/>(errors fail closed, edit input / block / terminate)"}
                pi_tc -- "Pass" --> pi_exec["Run tool → tool_execution_update 👁"]
                pi_exec --> pi_tr["tool_result ✏️ (merge by field)"]
                pi_tc -- "block" --> pi_tee
                pi_tr --> pi_tee["tool_execution_end 👁"]
            end

            pi_msg -- "Tool calls" --> pi_tes
            pi_tee --> pi_te
            pi_msg -- "No tools" --> pi_te
        end

        pi_as --> pi_ts
        pi_te -- "Tool results or continue: true" --> pi_ts
        pi_te -- "Turn ends" --> pi_ae
        pi_ae -- "Uninterrupted" --> pi_abs
        pi_abs -- "Resume on continue: true" --> pi_ts
        pi_ae -- "Interrupted (aborted: true)" --> pi_settled
        pi_abs -- "Pass" --> pi_settled
    end

    pi_in -- "continue / transform" --> pi_bas
    pi_settled -- "Exit / reload / switch / fork" --> pi_shut(["session_shutdown 👁<br/>(invalidate old context)"])

    subgraph pi_side ["Other session, compaction and UI events"]
        direction TB
        pi_s1["Sessions · session_before_switch ⛔ · session_before_fork ⛔ · session_before_tree ⛔✏️ → session_tree 👁 · session_info_changed 👁"]
        pi_s2["Compaction · session_before_compact ⛔✏️ (replace implementation) → session_compact 👁 / session_compact_failed 👁"]
        pi_s3["Settings and UI · model_select 👁 · thinking_level_select 👁 · ui_prompt_start / ui_prompt_end 👁 · mcp_servers_change 👁"]
    end
```

#### 41 events and six composition patterns
ExtensionRunner awaits handlers serially in load and registration order across 41 ExtensionEvent variants. [runner.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/runner.ts), [types.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/types.ts)

- **Startup and resources (3)**
  - `project_trust` — During two-phase startup, only a small `ProjectTrustContext` is available. The first `trusted: "yes" | "no"` wins, optionally persisted via `remember: true`. `"undecided"` delegates.
    **Use case** — Check reviewed paths before loading project extensions and leave unknown paths for interactive review.
  - `resources_discover` — After session_start at startup or reload, accumulate `skillPaths`, `promptPaths` and `themePaths` from all handlers.
    **Use case** — Load shared skills, templates and themes for this project and refresh on reload.
  - `mcp_servers_change` — Observe runtime MCP registration and removal.
    **Use case** — Refresh the tool picker when servers come and go.
- **Session lifecycle (10)**
  - `session_start` — Observe startup, reload, new, resume and fork through `reason` and optional `previousSessionFile`.
    **Use case** — Rebuild extension state from this history and avoid stale caches after a fork.
  - `session_info_changed` — Observe a session name change.
    **Use case** — Update the terminal title and session index.
  - `session_before_switch` — Before new or resume, the first `{ cancel: true }` aborts switching.
    **Use case** — Offer to stay and handle uncommitted changes before leaving.
  - `session_before_fork` — Before branching from history, the first `{ cancel: true }` aborts. Also supports `skipConversationRestore: true`.
    **Use case** — Reject a branch point missing prerequisite steps.
  - `session_before_compact` — Before manual, threshold or overflow compaction, the first cancellation wins. Otherwise the last custom `compaction: CompactionResult` can replace the built-in summary.
    **Use case** — Build a custom summary from the original branch that preserves paths and failing tests.
  - `session_compact` — Observe saved compaction with `fromExtension`.
    **Use case** — Reindex the saved summary and compare built-in and extension strategies.
  - `session_compact_failed` — Observe failed or aborted compaction.
    **Use case** — Keep the old index and distinguish cancellation from failure in the UI.
  - `session_shutdown` — Observe teardown on exit, reload, switch or fork.
    **Use case** — Close connections and timers before rebinding to avoid duplicate subscriptions.
  - `session_before_tree` — Before tree navigation, the first cancellation wins. Otherwise the last custom branch `summary`, `customInstructions` or `label` applies.
    **Use case** — Summarize failed approaches before leaving a branch so the next one can avoid them.
  - `session_tree` — Observe old and new leaf IDs after navigation.
    **Use case** — Restore bookmarks, progress and tool state for the new leaf.
- **Input and user shell (2)**
  - `input` — For terminal, RPC or extension input, inspect `source` and `streamingBehavior`. Chain `{ action: "transform", text, images? }`, consume via `"handled"` or pass via `"continue"`.
    **Use case** — Expand ticket shorthand or answer a status query locally to save a model call.
  - `user_bash` — For direct `!` shell input, the first valid `{ operations }` (such as SSH or VM) or `{ result }` wins. Errors or invalid returns prevent local fallback.
    **Use case** — Route human shell commands to the remote workspace. Handle model Bash calls separately in tool_call. [`runner.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/extensions/runner.ts#L1282-L1310)
- **Agent, turns and boundaries (7)**
  - `before_agent_start` — Before a user or custom message launches a run, accumulate `message`, mutate `systemPromptOptions` or replace `systemPrompt` (last wins).
    **Use case** — Attach a review checklist only for review tasks.
  - `agent_start` — Observe the start of a low-level run.
    **Use case** — Time the entire run across its model turns.
  - `turn_start` — Observe the start of one model response and its tools.
    **Use case** — Group a response and its tools under one trace ID.
  - `turn_end` — Chain draft `entries` and `continue` after a turn. Rebuild the preview after each handler and discard the whole proposal if final validation fails.
    **Use case** — Append diagnostics once tool results are available. A pending next request already satisfies `continue: true`.
  - `agent_end` — Observe the messages from the completed low-level run.
    **Use case** — Total messages and costs per run. Retries or queued work may still follow, so defer final notifications.
  - `agent_before_settle` — The last actionable boundary before idle uses the same draft protocol as turn_end. Skipped on abort. Add entries and set `continue: true` to resume.
    **Use case** — Check deliverables once recovery and queued work finish. Continue only for unmet requirements. [`agent-session.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/agent-session.ts#L2126-L2144)
  - `agent_settled` — Observe final idle with `aborted`. A suitable point for reload or external notifications.
    **Use case** — Send the final notice once automatic work ends, distinguishing interruption from normal completion.
- **Context, provider and cache warming (7)**
  - `context` — Before inference, chain or mutate deep-copied non-system `messages`. Pi restores system messages after each handler.
    **Use case** — Trim stale tool output for this request while preserving history and system instructions.
  - `context_with_system` — Immediately after context, transform the full conversation including system messages. Pi forwards it as returned and diagnoses a missing initial system message.
    **Use case** — Inspect final message order and adapt system messages to the selected model.
  - `before_provider_headers` — Before provider HTTP dispatch, mutate `event.headers` in place. Set a value to `null` to remove it.
    **Use case** — Add gateway tracing or remove unsupported headers.
  - `before_provider_request` — Before dispatch, chain replacements of the raw provider JSON `payload`.
    **Use case** — Set vendor-specific options after serialization without changing shared history.
  - `after_provider_response` — Observe provider HTTP status and headers as they arrive.
    **Use case** — Update quota displays from rate-limit headers before the body finishes.
  - `provider_stream_event` — Observe raw provider frames before normalization.
    **Use case** — Compare wire frames with displayed deltas to diagnose missing or duplicate text.
  - `cache_warming_decision` — Before refresh, review estimated cost and continuation probability. Last returned `action` wins.
    **Use case** — Stop warming when expected savings from likely follow-ups fall below refresh cost.
- **Message streaming (3)**
  - `message_start` — Observe the beginning of a new message.
    **Use case** — Allocate a display row before content arrives.
  - `message_update` — Observe streamed assistant message deltas.
    **Use case** — Render long answers incrementally.
  - `message_end` — Chain `{ message }` replacements on completion. Role changes are rejected and reported.
    **Use case** — Normalize text split across chunks once complete, preserving the original role.
- **Tool lifecycle and interception (5)**
  - `tool_execution_start` — Observe entry into the execution sequence with `parentToolCallId` for nested calls.
    **Use case** — Display nested calls as a tree. A later check can still block execution.
  - `tool_call` — Before the tool body, narrow by built-in name, mutate `event.input`, block via `{ block: true, reason }` or request termination after the batch via `terminate: true`. Exceptions propagate and fail closed.
    **Use case** — Validate paths, ask for confirmation or repair inputs before side effects.
  - `tool_execution_update` — Observe streamed `partialResult` updates.
    **Use case** — Display build progress while reserving the final status for completion.
  - `tool_result` — After the tool body, merge `content`, `details`, `structuredContent`, `isError` and `usage` field by field. Changing content alone clears stale structured content.
    **Use case** — Summarize long errors and keep structured results consistent with the text.
  - `tool_execution_end` — Observe final `result`, `isError` and `durationMs`.
    **Use case** — Report slow tools and final failures and close progress indicators.
- **Model, reasoning level and prompts (4)**
  - `model_select` — Observe model changes with `source` of `set|cycle|restore`.
    **Use case** — Refresh context limits and pricing after model restoration.
  - `thinking_level_select` — Observe reasoning level changes.
    **Use case** — Display the active level to help explain changes in latency.
  - `ui_prompt_start` — Best-effort microtask notification when a blocking select, confirm, input, editor or custom prompt opens.
    **Use case** — Show waiting for user and pause active-work timing.
  - `ui_prompt_end` — Observe the end of the prompt span asynchronously.
    **Use case** — Resume timing after the outermost prompt closes to avoid double-counting overlapping waits.

#### Security, error handling and isolation
- **Privileges** match the host. Strong isolation requires a container or VM. [docs/security.md](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/docs/security.md)
- **Trust** starts with global, CLI -e and inline extensions. Resolve project_trust with --approve/--no-approve, `~/.pi/agent/trust.json` and defaultProjectTrust (ask by default, deny when noninteractive). Only then load protected project resources such as .pi/extensions/. [project-trust.ts](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/project-trust.ts)
- **Failure handling** logs most errors and continues. Failures in tool_call block execution and user_bash errors prevent local fallback.
- **Stale references** are invalidated via invalidate() on /reload, /new, /resume and /fork so old async work cannot affect the new session.

---

### 4.5 OpenCode V2

OpenCode V2 (`packages/core` and `packages/plugin`) replaces V1’s static Hooks object and `Plugin.trigger(name, input, output)` with three independent layers. It offers a Promise API (`@opencode/plugin`) and native Effect API (`@opencode/plugin/effect`).

#### Event timing

```mermaid
flowchart TD
    oc_boot(["Activate plugins in five stages<br/>internal.pre → Sdk → Instance → User → internal.post(ConfigPolicyPlugin)"]) --> oc_tr["*.transform ✏️ across 13 domains<br/>(replay on read, disable failing plugin)"]
    oc_tr --> oc_prompt["session.prompt ✏️<br/>(rewrite or steer before attachments, skills and SessionInbox)"]

    subgraph oc_turn ["Session loop"]
        oc_mr["session.experimental.model.resolve ✏️<br/>(choose within providerID)"] --> oc_ctx["session.context ✏️<br/>(edit system / messages / options / tools)"]
        oc_idle{"session.experimental.idle ⛔<br/>(skip interrupts, failures and control work)"}

        subgraph oc_net ["Model and transport (providerID filter)"]
            oc_sdk["aisdk.sdk ✏️ → aisdk.language ✏️<br/>→ session.model.request ✏️ (edit baseURL / headers)"]
            oc_sdk -- "HTTP" --> oc_http["session.http.request ✏️ (supply response to skip fetch)<br/>→ session.http.response ✏️"]
            oc_sdk -- "WebSocket" --> oc_ws["session.experimental.ws.handshake ✏️<br/>→ ws.send ✏️ / ws.receive ✏️"]
            oc_http -- "Step failed" --> oc_retry{"session.retry ✏️<br/>(edit retry / delay)"}
            oc_ws -- "Step failed" --> oc_retry
            oc_retry -- "retry: true" --> oc_sdk
        end

        subgraph oc_tool ["Tool call (direct / Code Mode / nested tool.call)"]
            oc_tb{"tool.execute.before ⛔✏️<br/>(edit input / redirect tool / throw Tool.Error)"}
            oc_tb -- "Pass or redirect" --> oc_perm["ctx.ask inside the tool<br/>① Base and managed tool.use deny first<br/>② permission.evaluate ⛔✏️<br/>③ Enforce managed experimental.tool.auto"]
            oc_perm -- "Pass (shell)" --> oc_sh["shell.create.before ✏️<br/>(edit command / cwd / env / timeout)"]
            oc_perm -- "Pass (other tools)" --> oc_exec["Run tool body"]
            oc_sh --> oc_exec
            oc_perm -- "Deny (Error)" --> oc_ta
            oc_exec --> oc_ta["tool.execute.after ✏️<br/>(completed and error paths)"]
        end

        oc_ctx --> oc_sdk
        oc_http -- "Tool requested" --> oc_tb
        oc_ws -- "Tool requested" --> oc_tb
        oc_tb -- "Throw Tool.Error" --> oc_ctx
        oc_ta --> oc_ctx

        oc_http -- "No pending input (normal completion)" --> oc_idle
        oc_ws -- "No pending input (normal completion)" --> oc_idle
        oc_idle -- "Continue via ctx.session.synthetic" --> oc_ctx
    end

    oc_prompt --> oc_mr
    oc_idle -- "Pass" --> oc_done(["Idle"])
    oc_retry -- "retry: false" --> oc_done

    subgraph oc_side ["Auxiliary models, forks, push and read-only bus"]
        direction TB
        oc_s1["Auxiliary · session.compaction ✏️ (supply result) · session.title ✏️ (supply result) · session.generate ✏️"]
        oc_s2["Fork and push · session.fork 👁 · experimental.push.send ⛔✏️ (skip=true)"]
        oc_s3["Async observation · ctx.event.subscribe 👁 (Effect.Stream / PubSub, no veto or edits)"]
        oc_s4["13 transforms · agent · command · integration · mcp · model · provider · reference · skill · tool · vcs · websearch · worktree · experimental.artifact"]
    end
```

#### Three layers of extension points
1. **Runtime hooks** use `ctx.<domain>.hook` for 22 hooks across six domains. [plugin/hooks.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/hooks.ts)
   Plugins edit one mutable object serially in activation order. Hooks carrying a model can filter by `{ providerID }`.
   - **`session` (15)**
     - `session.fork` — Runs just after SessionEvent.Forked. Errors become warnings. ForkNoticePlugin adds a notice to the new session.
       **Use case** — Mark the new branch so users know subsequent edits belong to a separate session.
     - `session.prompt` — Before SessionPrompt.prepare materializes attachments and skills and queues the prompt in SessionInbox, edit `prompt` (text, files, agents, skills), `metadata` or `delivery`.
       **Use case** — Expand a ticket reference early or deliver an urgent correction as `steer`.
     - `session.context` — Before primary inference edit `system`, `messages`, `options` and `tools`. Remove or rename tools by key and change schemas or descriptions. Unknown additions are discarded.
       **Use case** — Reduce visible tools and history by phase. Keep execution permission checks independent.
     - `session.compaction` — Before summary inference, edit the same fields as context or set `event.result` to bypass inference.
       **Use case** — Preserve open goals in the summary instructions or reuse a prepared summary to save a call.
     - `session.generate` — Before `session.generate`, edit the same context and options as for the main request.
       **Use case** — Limit output for auxiliary generation independently of the main conversation.
     - `session.title` — Before title generation, set `event.result` to skip inference. Copilot can select a lightweight free model.
       **Use case** — Use the ticket title directly to avoid a dedicated request.
     - `session.experimental.model.resolve` — Resolve `primary|compaction|title|generate` by changing `event.model` within the same `providerID` only.
       **Use case** — Select smaller models for titles and summaries while reserving capacity for primary work.
     - `session.model.request` — After `ai.request(...)` construction and before transport, edit `baseURL` and `headers`.
       **Use case** — Choose the gateway and routing headers once the model is known.
     - `session.http.request` — Before fetch, including AI SDK custom fetch bridged by AsyncLocalStorage, replace `event.request` or supply `event.response` to bypass the network.
       **Use case** — Match the final request to a recorded fixture for offline replay.
     - `session.http.response` — Wrap or replace `event.response` after a real or short-circuited request.
       **Use case** — Measure bytes in the stream or normalize responses before parsing.
     - `session.experimental.ws.handshake` — Before opening or reusing a WebSocket, changing `url` or `headers` rebuilds the connection.
       **Use case** — Rotate handshake credentials and reconnect with the new identity.
     - `session.experimental.ws.send` — Edit `event.frame` before sending a WebSocket frame.
       **Use case** — Tag individual outbound requests on a shared connection for a gateway.
     - `session.experimental.ws.receive` — Edit `event.frame` on receipt before driver processing.
       **Use case** — Normalize gateway-specific frames for the driver.
     - `session.retry` — On a failed model step, inspect `error` and `attempt` and set `decision` to `{ retry: false }` or `{ retry: true, delay }`.
       **Use case** — Back off transient errors by attempt and stop retrying permanent failures.
     - `session.experimental.idle` — Before idle with no pending input, inspect `background`. Interrupts, failures and control-only work skip this hook. Input through `ctx.session.synthetic(...)` continues execution.
       **Use case** — Continue an unfinished goal only if no related work is already running.
   - **`tool` (2)**
     - `tool.execute.before` — Before direct, Code Mode or nested `tool.call` execution, edit `event.input` or redirect `event.tool` to an available tool. Only this hook has a typed `Tool.Error` channel to reject a call without crashing the session.
       **Use case** — Map legacy names and arguments such as `Bash` to `shell` and `cwd` to `workdir`. [`tool-input-repair.ts`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/tool-input-repair.ts#L41-L61)
     - `tool.execute.after` — After success or error, edit `event.result` for `completed` or `event.error` for `error`.
       **Use case** — Trim verbose successes and turn low-level errors into actionable instructions.
   - **`aisdk` (2)**
     - `aisdk.sdk` — When instantiating a cached provider, filter by `providerID` and supply `event.sdk` dynamically.
       **Use case** — Load an internal SDK lazily and reuse it to reduce startup work.
     - `aisdk.language` — When resolving a cached `LanguageModelV3` from the SDK, assign `event.language` to take over the model object.
       **Use case** — Wrap a specific model for metrics or compatibility without affecting its siblings.
   - **`permission` (1)**
     - `permission.evaluate` — After base and managed `tool.use` deny checks and before managed `experimental.tool.auto`, edit `event.effect` (`allow|ask|deny`) and denial `message`.
       **Use case** — Escalate risky requests still eligible for review to a human and explain the concern.
   - **`shell` (1)**
     - `shell.create.before` — Before any `Shell.create` process, edit `command`, `cwd`, `timeout`, `shell` and `env`.
       **Use case** — Apply virtual environments and timeouts consistently to processes using this launcher.
   - **`experimental.push` (1)**
     - `experimental.push.send` — Before turn, form, permission or plugin pushes, edit `attention`, `data`, `title` or `body`, or set `skip = true`. Watcher errors are isolated and logged.
       **Use case** — Redact the outgoing body or suppress routine pushes during quiet hours.
2. **State transforms** use `ctx.<domain>.transform` across 13 domains. [plugin/src/effect/plugin.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/effect/plugin.ts)
   Callbacks must be synchronous `(editor) => void`. Reads lazily replay them in order from fresh state. Fetch asynchronous data in advance and trigger recomputation with `ctx.<domain>.reload()`. [state.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/state.ts)
   - `agent.transform` — List, add, update, remove or select default agents, as PlanPlugin does for read-only plan mode.
     **Use case** — Offer a read-only review profile without manual tool selection each time.
   - `command.transform` — Register slash commands with `name`, optional `description` and `execute`.
     **Use case** — Expose shared checks through `/verify`.
   - `integration.transform` — Register integrations with oauth, command, key, external or env authentication.
     **Use case** — Connect an internal service to single sign-on.
   - `mcp.transform` — Manage MCP server definitions.
     **Use case** — Select a documentation server for each workspace.
   - `model.transform` — Filter or override the active model catalog and defaults.
     **Use case** — Filter unsuitable models and select a team default.
   - `provider.transform` — Manage providers and their source model lists.
     **Use case** — Register an organization gateway and its initial catalog for later filtering.
   - `reference.transform` — Manage local or Git context references.
     **Use case** — Make a separate standards repository available as context.
   - `skill.transform` — Manage skill definitions.
     **Use case** — Offer migration skills only in relevant projects.
   - `tool.transform` — Manage executable tools and namespaces.
     **Use case** — Register internal test tools without colliding with built-ins.
   - `vcs.transform` — Register VCS backends and set the default.
     **Use case** — Expose change queries for repositories using a different VCS.
   - `websearch.transform` — Register web search providers and set the default.
     **Use case** — Route searches through an approved service.
   - `worktree.transform` — Register a worktree strategy. The last active contribution wins.
     **Use case** — Integrate workspace allocation and cleanup.
   - `experimental.artifact.transform` — Manage artifact publishers and select a default.
     **Use case** — Publish reports to the internal artifact store.
3. **Event bus subscriptions** use `ctx.event.subscribe`. [bus.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/bus.ts)
   - Observe server and `rpc.*` events asynchronously through Effect.Stream and PubSub with Location filtering. Subscribers cannot block or mutate the originating operation.
     **Use case** — Stream progress to a separate dashboard without putting a slow subscriber in the decision path.

#### Loading, ordering and recovery
- **Five activation stages** run internal.pre (repair, Plan, Goal, providers), SdkPlugins, InstancePlugins, external users, then internal.post (configuration overrides, dynamic providers and ConfigPolicyPlugin last). Global, project and system plugin/ and plugins/ scans precede the opencode.json plugins array, so `"-<id>"` can disable discovered or built-in entries. [supervisor.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/supervisor.ts)
- **Two-phase startup and reload** activate cached and local plugins with `install: false` before asynchronous npm/Git installation. A 100 ms debounce watches configuration and transitive imports. Reload preserves the unchanged prefix and closes the changed suffix in reverse. Failures retain the healthy version and call npm.reject on failed automatic upgrades. [plugin.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin.ts)
- **Isolation** groups a plugin’s transforms in State.group. On failure State.disable() removes the whole group and replays from fresh state. Background work marks the plugin failed and closes its Scope to release runtime hooks.

#### Security and compatibility
- **Workspace loading** runs project .opencode/plugins/ and opencode.json plugins without a trust prompt. System, MDM and organization policies check plugin.use before load, enforce tool.use deny before review and experimental.tool.auto afterwards, and apply ConfigPolicyPlugin last. opencode.provider.opencode and opencode.config.policy are protected.
- **Compatibility** normalizes the old plugin key to plugins. V1 modules returning `{ "tool.execute.before": ... }` and Claude-style declarative shell hooks are unsupported. [module.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/module.ts), [promise/adapter.ts](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/promise/adapter.ts)

---

### 4.6 DeepSeek Harness (DSH)

DSH builds both system features and user hooks on a Cordis microkernel with inversion of control and hierarchical scopes.

#### Event timing

```mermaid
flowchart TD
    dsh_sc["session/created ⛔<br/>(roll back synchronous throws)"] --> dsh_ac["agent/created ⛔<br/>(serial, hold inbox until done)"]
    dsh_ac --> dsh_in["agent/inbox/inserted 👁<br/>→ agent/inbox/claimed 👁 (or discarded 👁)<br/>(agent/status: running 👁)"]

    subgraph dsh_turn ["Agent turn loop"]
        dsh_spa["system-prompt/assemble ✏️ (waterfall)"] --> dsh_ps{"agent/pre-step ⛔✏️<br/>(waterfall before step/start)"}
        dsh_ps -- "kind: 'reject'" --> dsh_blk["Turn blocked without spending a step"]
        dsh_ps -- "kind: 'enter' (edit messages)" --> dsh_req["agent/request ✏️ (deprecated)<br/>→ llm-pi-ai/request-headers ✏️<br/>→ llm/stream ✏️ (waterfall)"]
        dsh_req --> dsh_as["agent/assistant-stream 👁<br/>(transient start / chunk / end frames)"]
        dsh_req -- "Model or stream error" --> dsh_re{"agent/request-error ✏️<br/>(waterfall)"}
        dsh_re -- "kind: 'retry'<br/>(retry same step without pre-step)" --> dsh_req
        dsh_re -- "Unrecovered" --> dsh_err["agent/error 👁"]
        dsh_ts{"agent/turn-stopping ⛔<br/>(serial, continue via agent.steer)"}

        subgraph dsh_tool ["Nine tool stages (deepFreeze inputs first)"]
            dsh_tpe{"tools/pre-execute ⛔<br/>(waterfall：allow / deny / cancel / ask)"}
            dsh_tpe -- "ask" --> dsh_app{"approval/request ⛔<br/>(waterfall, missing responder fails closed)"}
            dsh_tpe -- "allow" --> dsh_grd
            dsh_app -- "allowed-once" --> dsh_grd{"ctx.tools.guard ⛔<br/>(mandatory synchronous chain, deny or abstain)"}
            dsh_grd -- "Pass" --> dsh_tex["tools/execute ✏️ (waterfall merges signal)<br/>(file tools emit fs/write|edit|delete-intent ✏️ and fs/observed 👁)"]
            dsh_tpe -- "deny / cancel" --> dsh_tpost
            dsh_app -- "rejected / cancelled" --> dsh_tpost
            dsh_grd -- "Deny" --> dsh_tpost
            dsh_tex --> dsh_tpost["tools/post-execute ⛔✏️<br/>(waterfall including denial/error, accept or block)"]
            dsh_tpost --> dsh_tres["tools/result 👁<br/>(frozen result, errors isolated)"]
        end

        dsh_as -- "Tool requested" --> dsh_tpe
        dsh_tres --> dsh_spa
        dsh_as -- "No active tools or queued input" --> dsh_ts
    end

    dsh_in --> dsh_spa
    dsh_ts -- "Steering queued" --> dsh_in
    dsh_ts -- "Inbox empty" --> dsh_idle["agent/status: idle 👁"]
    dsh_blk --> dsh_idle
    dsh_err --> dsh_idle

    subgraph dsh_side ["Compaction, children, registries and host services"]
        direction TB
        dsh_s1["Compaction and children · compaction/summary-error ✏️ · subagent/start / subagent/end 👁 · subagent/provider-added / removed 👁"]
        dsh_s2["Storage and catalogs · session/event 👁 · tools/change 👁 · tools/ptc-dispatch-log ✏️ · system-prompt/change 👁 · llm/adapters|models-updated 👁 · permission-presets/catalog-changed 👁"]
        dsh_s3["Workspace and host · working-directory/access ✏️ · workspace/session-activity ✏️ · workspace/session-stop / archived / unarchiving · webserver/authorize ⛔ · webserver/request / upgrade ✏️ · webserver/entry-url / index-inject 👁"]
        dsh_disp["Disposal and flush · agent/disposed 👁 → session/disposed 👁 · session/flush"]
    end
```

#### Four extension layers
1. **Five Cordis dispatch modes** [vendor/cordis/src/events.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/events.ts)
   - `emit` iterates synchronously, `parallel` uses Promise.allSettled, `serial` awaits in order until a truthy result, `bail` short-circuits synchronously and `waterfall` wraps downstream middleware. Call next() once to delegate, omit it to short-circuit and expect an error on repeated calls. Use prepend for priority and global for cross-scope listeners. ctx.fiber.effect unregisters on unload or reload.
   - **Hierarchical scopes** in `@deepseek-ai/dsh-scope` give each agent its own agent.ctx. Events propagate to ancestors while tools and guards pass down to children. [scope/src/index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/scope/src/index.ts)
2. **Core Cordis events and the tool pipeline** [tools/src/pipeline.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts), [tools/src/events.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/events.ts), [agent/src/runtime-types.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent/src/runtime-types.ts)
   - **Agent lifecycle and turns (13)**
     - `agent/created` — Serial, scoped. After factory setup, queued input waits for all listeners. A throw fails creation.
       **Use case** — Restore each agent’s policies and state before it consumes queued messages.
     - `agent/disposed` — Isolated emit after the driver quiets and scoped registrations unwind, before detachment.
       **Use case** — Evict per-agent caches while the session is still attached.
     - `agent/status` — Emit on transitions between `idle` and `running`.
       **Use case** — Drive a busy indicator and measure active time.
     - `agent/inbox/inserted` — Emit when a `UserMessage` enters the inbox as `followup`, `steer` or `inject`.
       **Use case** — Show queued status and start timing, especially for injection that does not wake the agent.
     - `agent/inbox/claimed` — Emit when a message is taken within an open turn.
       **Use case** — Associate the message with its turn and measure queue delay. A subsequent rejection can still prevent model delivery.
     - `agent/inbox/discarded` — Emit when pending input is discarded.
       **Use case** — Clear cancelled items from the waiting list.
     - `agent/pre-step` — Waterfall after tool snapshot and system prompt assembly, before `step/start`. `{ kind: 'reject' }` blocks the turn without consuming a step. `{ kind: 'enter', messages, startsRequestSeries? }` edits input.
       **Use case** — Check archival or context pressure before counting a step. Reject work or compact as needed.
     - `agent/request` — Deprecated waterfall after `step/start` and before `llm.prepareCall`. Adjust LlmCallConfig controls. Changing provider, model or reasoningEffort throws.
       **Use case** — Maintain legacy request overrides. New code should use `agent.model.select()` before step preparation and `AgentOptions.maxTokens` for output limits.
     - `agent/assistant-stream` — Emit transient process-local start, chunk and end frames.
       **Use case** — Render live text and time the first token. Replay from committed session events.
     - `agent/request-error` — Waterfall after adapter or terminal stream failure records `assistant/attempt`. Return `{ kind: 'retry' }` within the open step without rerunning pre-step, otherwise propagate LlmError.
       **Use case** — Shrink context after overflow and retry within the same step without consuming user input twice.
     - `agent/turn-stopping` — Serial before closure with no live tools or pending `inbox.nextStep`. Call `agent.steer(...)` to continue. The loop rechecks the inbox.
       **Use case** — Inspect changes before closure and steer with the specific tests still missing. [`agent.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L375-L391)
     - `agent/error` — Emit on step or turn failure.
       **Use case** — Correlate failures with step and turn even when no durable record was possible.
     - `agent-loop/config-start-failed` — Isolated emit when loop configuration fails to start.
       **Use case** — Surface setup failures before users mistake them for model timeouts.
   - **Nine tool stages and monotonic guards (6 events plus `ctx.tools.guard`)**
     - `tools/pre-execute` — Waterfall before dispatch over deep-frozen arguments. Decide allow, deny with reason and optional info, cancel or ask with optional reason and displayReason. Auto-review registers with `prepend: true`.
       **Use case** — Classify immutable inputs, allowing routine reads and referring uncertain writes for review.
     - `ctx.tools.guard(fn)` — Synchronous monotonic chain outside the bus. Runs global to scoped after pre-execute and approval. Return a denial reason or abstain with `undefined`.
       **Use case** — Enforce protected paths even after approval across all admission paths. [`index.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L583-L604)
     - `tools/execute` — Waterfall wraps `tool.execute()` for timeouts, retries or metrics. Only `exec.signal` may change and the caller signal is merged back.
       **Use case** — Time out the execution body separately from the approval wait.
     - `tools/post-execute` — Waterfall after normalization and `projectContent`, including denial and failure. Accept with optional content or value and additionalContexts, or block with feedback and optional info and additionalContexts. Content and value are exclusive. Error values cannot be replaced.
       **Use case** — Spill large output to a file and return a summary and path. Add recovery advice to errors.
     - `tools/result` — Isolated emit after `finalizeContent`. The result is deeply frozen and observer failures become warnings.
       **Use case** — Audit or measure final content after all trimming.
     - `tools/change` — Unscoped emit on registration, removal, visibility or root changes. A listener failure during addition rolls back the contribution.
       **Use case** — Refresh cached capabilities when tools or visibility change.
     - `tools/ptc-dispatch-log` — Waterfall transforms programmatic tool call (PTC) subcall logs before storage.
       **Use case** — Spill large nested results separately to bound log size.
   - **Prompts, LLM, compaction and sessions (11)**
     - `system-prompt/assemble` — Scoped waterfall over system prompt sections, context and variables.
       **Use case** — Compose only the relevant project rules for each agent and step.
     - `system-prompt/change` — Emit on prompt provider changes.
       **Use case** — Invalidate the assembled prompt cache before the next build.
     - `llm/stream` — Waterfall wraps each `AsyncIterable<StreamChunk>` for replay, telemetry, titles or checkpoints. Loop options are deeply frozen.
       **Use case** — Measure first-frame latency or replay fixtures once across providers.
     - `llm-pi-ai/request-headers` — Waterfall customizes pi-ai HTTP headers.
       **Use case** — Attach organization gateway headers only to this adapter.
     - `llm/adapters-updated` / `llm/models-updated` — Emit when adapters or the model catalog change, respectively.
       **Use case** — Refresh available backends on adapter changes and the model picker on catalog changes.
     - `compaction/summary-error` — Recovery waterfall for failed summaries. Return true after durable progress to retry.
       **Use case** — Offload large images and persist references before retrying so the same failing request cannot loop.
     - `session/created` — Emit at creation. Synchronous throws roll back creation.
       **Use case** — Build the session index before the first event and fail creation if essential initialization fails.
     - `session/disposed` — Isolated emit on disposal.
       **Use case** — Close session subscriptions and handles without disturbing other sessions.
     - `session/event` — Isolated emit after an event is appended to the session log. Storage backends may still have pending writes.
       **Use case** — Build replay incrementally from committed records, keeping transient frames separate.
     - `session/flush` — Parallel persistence checkpoint across backends.
       **Use case** — Wait for pending JSONL and SQLite writes before export or handoff.
   - **Files, approvals, children, workspace and host services (20)**
     - `fs/write-intent` / `fs/edit-intent` / `fs/delete-intent` — Waterfalls derive a single compare-and-swap or version guard before write, edit or deletion.
       **Use case** — Require absence on creation, a previously read version on edit and an unchanged target on deletion. [`index.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/fs/fs-observation-policy/src/index.ts#L125-L133)
     - `fs/observed` — Synchronous emit records observed presence or absence. Throws fail the tool call.
       **Use case** — Remember the last observed version or absence for later write checks.
     - `approval/request` — Waterfall routes one-time review to Web UI, ACP or SDK. Returns allowed-once, rejected, cancelled or unavailable. Missing responders fail closed.
       **Use case** — Let a web, IDE or embedded host answer the same request and withhold execution when none responds.
     - `permission-presets/catalog-changed` — Emit when permission presets such as experimental auto are added or removed.
       **Use case** — Remove obsolete permission options when an auto-review plugin unloads.
     - `subagent/start` / `subagent/end` — Isolated emits routed to the root scope of the child tree.
       **Use case** — Open a task node at startup and close it with elapsed time at completion.
     - `subagent/provider-added` / `subagent/provider-removed` — Emit when a child provider registers or leaves.
       **Use case** — Add delegation options on registration and remove stale choices on unload.
     - `working-directory/access` — Waterfall coordinates publication of validated directories with Git or worktree checkout.
       **Use case** — Keep agents from using a stale directory during checkout.
     - `workspace/session-activity` — Waterfall combines activity from agents, jobs, schedules and children.
       **Use case** — Detect background work before archiving an apparently idle session.
     - `workspace/session-stop` / `workspace/session-archived` / `workspace/session-unarchiving` — Parallel hooks coordinate stops, durable archival and preparation for unarchiving.
       **Use case** — Request cancellation on archival with `stopActivity`, schedule worktree cleanup after archival and cancel or drain cleanup before restoring. [`archive.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/worktree/src/archive.ts#L94-L104)
     - `webserver/authorize` — Synchronous bail decides host web access.
       **Use case** — Validate identity against the resolved route policy. Routes already marked deny skip this event.
     - `webserver/request` / `webserver/upgrade` — Waterfalls wrap host HTTP requests and WebSocket upgrades.
       **Use case** — Log HTTP access in the first and register long-lived connections at upgrade in the second.
     - `webserver/entry-url` / `webserver/index-inject` — Emit to collect entry URLs and index-page injections.
       **Use case** — Advertise a launch URL in the first and supply per-viewer boot data in the second.
3. **Experimental external hook bridges**
   - `@deepseek-ai/dsh-hook-protocol`, `@deepseek-ai/dsh-hooks-claude-code` and `@deepseek-ai/dsh-hooks-codex` map external synchronous commands onto agent/created, agent/pre-step, tools/pre-execute, tools/post-execute, agent/turn-stopping and subagent/start and end as ordinary Cordis plugins. [index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/hooks-claude-code/src/index.ts), [index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/hooks-codex/src/index.ts)
   - ctx.shell supplies credential scrubbing, timeouts, process group cleanup and shell sandboxing. Serial decisions merge as `deny/block > ask > allow > none` with hook/invoked and hook/result records. Only an explicit configPath is loaded at startup. No project scan occurs and updatedInput is ignored because arguments are frozen. `@deepseek-ai/dsh-experimental-claude-code-mods` bridges JS mods.
     **Use case** — Match `hook/invoked` to `hook/result` by `handlerId` to distinguish unmatched handlers from failed invocations using exit status and diagnostic summaries. [`types.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/hook-protocol/src/types.ts#L12-L39)
4. **Experimental dynamic Cordis extensions**
   - cordis-host-runner and tool-cordis load plugins in node:vm through an allowlisted ctx proxy. They remove tools.get().execute and withhold raw Context. The source warns that node:vm lacks strong isolation and requires manual approval for client code.

---

## 5. Hook events across projects

### 5.1 SessionStart

`SessionStart` is **an initialization event for session creation or context reconstruction**. Agents differ in whether compaction triggers it again, whether it can inject context and whether it can block execution.

#### 1. When each agent fires the event

This comparison draws on the source code under `references/` and the latest official documentation.

| Trigger | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness |
|---|---|---|---|---|---|---|
| Start a new session | `startup` | `startup` | `new` | `startup` | `session.created` | `startup` |
| Create a session while running | `clear`¹ | `clear`¹ | `new` | `new` | `session.created` | `startup` |
| Resume a previous session | `resume` | `resume` | `load` | `resume` | — | `resume` |
| Clear context | `clear` | `clear` | — | — | — | — |
| After manual compaction | `compact` | `compact` | — | Separate event | Separate event | — |
| After automatic compaction | `compact` | `compact` | — | Separate event | Separate event | — |
| Fork a session | `fork` | `fork` | — | `fork` | `session.fork` | — |
| Reload extensions | — | — | — | `reload` | — | — |

¹ Start a new conversation by clearing the current session. A `—` means the review found no corresponding SessionStart trigger. The OpenCode and DeepSeek Harness columns show comparable mechanisms.

Two differences between the source and the documentation stand out.

- The Claude Code snapshot has four `source` values. The [latest official documentation](https://code.claude.com/docs/en/hooks#sessionstart) also includes `fork`.
- The Grok Build documentation uses `startup` and `resume` as examples. The [actual call site](../../../references/grok-build/crates/codegen/xai-grok-shell/src/agent/mvp_agent/agent_ops.rs#L5075) passes `new` or `load` depending on whether the message history is empty.

#### 2. Implementation differences

| Agent | Execution timing | Inject model context | Block execution |
|---|---|---|---|
| Claude Code | Runs at startup and waits for synchronous hooks before sending the first message | ✅ | Blocking errors cannot prevent startup |
| Codex | At the start of the first turn, before `UserPromptSubmit` | ✅ | ✅ Can stop the current turn |
| Grok Build | Runs asynchronously in the background when the main session starts | ❌ | ❌ |
| Pi | After the session loads and extensions are bound | Through the extension API or other events | ❌ |
| OpenCode V2 | Distributed across session events and request assembly | Through `session.context` | Depends on the event |
| DeepSeek Harness | After agent creation, before releasing queued input | ✅ | An exception from a native listener can cause creation to fail |

Several implementations are worth a closer look.

##### Claude Code

Hooks can supply the following.

- `additionalContext` injects context for the model.
- `initialUserMessage` supplies an initial user message.
- `CLAUDE_ENV_FILE` sets environment variables for later shell tools.
- `watchPaths` registers files to watch for changes.

[Official documentation](https://code.claude.com/docs/en/hooks#sessionstart) · [Local source](../../../references/claude-code/src/utils/sessionStart.ts#L35)

##### Codex

Codex queues pending events. It records the `source` when creating a session and runs the hook when it starts handling the user request.

```text
Create or resume a session
    ↓
Queue pending SessionStart
    ↓
Wait for user input
    ↓
Run SessionStart
    ↓
Run UserPromptSubmit
    ↓
Request a model response
```

If automatic compaction occurs mid-turn, Codex runs `SessionStart(compact)` before the next model request without waiting for another user message.

A single user message can therefore trigger `SessionStart` several times.

[Official documentation](https://learn.chatgpt.com/docs/hooks#sessionstart) · [Event dispatch](../../../references/codex/codex-rs/core/src/hook_runtime.rs#L143) · [Lifecycle tests](../../../references/codex/codex-rs/core/tests/suite/hooks.rs#L1734)

##### Pi

Pi separates session initialization from model context injection.

- `session_start` initializes extension state.
- `before_agent_start` modifies the system prompt.
- `session_compact` handles completed compaction.
- `session_shutdown` releases resources.

For example, the official [claude-rules.ts](../../../references/pi/packages/coding-agent/examples/extensions/claude-rules.ts#L54) extension scans rule files in `session_start` and adds the list of rules to the system prompt in `before_agent_start`.

[Official Pi extension documentation](https://docs.pi.dev/latest/extensions#session_start)

#### 3. What SessionStart can do

I would group the uses into eight categories.

| Use | Examples | Suitable `source` values |
|---|---|---|
| **Supply environment information** | Git branch, uncommitted changes, operating system, Python version and working directory | All |
| **Configure the shell** | Activate a virtual environment, set PATH and load direnv | `startup`, `resume`, `fork` |
| **Load project rules** | Dynamically load coding conventions, project constraints and directory-specific rules | All |
| **Load long-term memory** | User preferences, past experience, project knowledge and the previous task summary | `startup`, `resume`, `fork` |
| **Restore runtime state** | Restore the task list, progress and internal extension state | `resume`, `fork` |
| **Restore information lost during compaction** | Reintroduce key constraints, unfinished tasks and important decisions | `compact` |
| **Initialize external resources** | Create temporary directories, start file watchers, establish database connections and warm caches | `startup`, `resume`, `fork` |
| **Audit and notify** | Record the session start time, model, working directory and source, and display a startup message | All |

Several uses are easy to overlook.

##### 3.1 Restore key constraints after compaction

Compaction can lose requirements the user specified earlier in the conversation.

- Do not modify the database schema.
- Change only the module in scope for the current task.
- Run the specified tests after every change.
- Preserve agreed design decisions.

Use `SessionStart(compact)` to restore these details from persistent state, reducing dependence on the completeness of the summary.

##### 3.2 Reconstruct extension state from message history

Pi’s [Todo extension](../../../references/pi/packages/coding-agent/examples/extensions/todo.ts#L132) walks previous tool results in `session_start` to rebuild the current task list.

The extension can recover the right state when resuming or forking a session without maintaining its own persistence mechanism.

##### 3.3 Customize initialization for forks

A fork inherits its parent’s history but may have a different task.

A `SessionStart(fork)` handler can perform several actions.

- Inject the parent session ID and fork origin.
- Create a separate temporary working directory.
- Initialize independent task state.
- Tell the model it is working in a fork.
- Avoid inheriting stale runtime resources from the parent session.

##### 3.4 Perform deterministic work up front

An agent may need to run these commands at the start of every task.

```bash
git branch --show-current
git status --short
python --version
```

Collecting and injecting the results through `SessionStart` can save inference rounds and tool calls.

#### 4. Design suggestions for nanoPyCodeAgent

For the [0.13.x development notes](../../dev_notes/zh-CN/0.13.x.md#L21) you are writing, I suggest adopting the five `source` values from Claude Code and Codex along with Pi’s approach to extension state.

##### Timing

| source | Definition |
|---|---|
| `startup` | After creating a session and completing basic initialization |
| `resume` | After loading a previous session |
| `clear` | After clearing the current session’s context |
| `compact` | After manual or automatic compaction succeeds and the new context is ready |
| `fork` | After creating a fork and inheriting message history |

In every case, **session state should be ready and the next model request should still be pending**.

##### Suggested capabilities

- `matcher` filters on `source`.
- `additionalContext` injects extra model context.
- `env` sets environment variables for later shell tools in the current session.
- `systemMessage` displays a message to the user.
- Allow hooks to perform initialization, auditing and other external side effects.

Running `export` in a hook subprocess cannot change the parent process’s environment. The agent needs a mechanism to pass environment variables to subsequent commands.

##### Lifecycle design

```mermaid
flowchart TD
    A[New session] --> S
    B[Resume session] --> S
    C[Clear session] --> S
    D[Fork session] --> S

    S[SessionStart] --> W[Wait for user input]
    W --> U[UserPromptSubmit]
    U --> M[Request model response]
    M --> T{Tool call needed?}
    T -->|Yes| E[Execute tool]
    E --> P{Compaction needed?}
    P -->|No| M
    P -->|Yes| K[Compact context]
    K --> SC["SessionStart(compact)"]
    SC --> M
    T -->|No| F[TurnStop]
    F --> W
```

**The key point is that `SessionStart` can fire several times in the same session.** Support matching by `source` and make hooks idempotent to avoid recreating resources, starting duplicate background processes or reloading environment variables after every compaction.

### 5.2 SessionEnd

The core meaning of `SessionEnd` is that **the host is about to dispose of the current session, giving hooks a final chance to access its state and perform cleanup.**

Compared with `TurnStop`, the key difference is frequency. A session can contain many turns. `TurnStop` can fire many times, while `SessionEnd` typically fires once in the lifetime of a session instance.

#### When each agent fires the event

| Trigger | Claude Code | Codex | Grok Build | Pi | OpenCode V2 | DeepSeek Harness |
| --- | --- | --- | --- | --- | --- | --- |
| Exit normally at the prompt | `prompt_input_exit` | `other` | `shutdown` | `quit` | — | — |
| Sign out | `logout` | — | — | — | — | — |
| Clear context and start a new conversation | `clear` | — | — | — | — | — |
| Run `/new` during a session | — | — | — | `new` | — | — |
| Switch to a previous session¹ | `resume` | — | — | `resume` | — | — |
| Replace the current instance with a fork or clone | — | — | — | `fork` | — | — |
| Reload extensions | — | — | — | `reload` | — | — |
| Archive an open conversation | — | `other` | — | — | `session.archived` | — |
| Delete an open conversation | — | `other` | — | — | `session.deleted` | — |
| Idle and unopened by any client for 30 minutes¹ | — | `other` | — | — | — | — |
| Close the session command channel | — | — | `channel_closed` | — | — | — |
| Remove an announced session from the Session Store | — | — | — | — | — | `session/disposed` |
| Finish a turn and wait for input | — | — | — | — | — | — |
| After manual or automatic compaction | — | — | — | — | — | — |

¹ Switching conversations in Codex does not immediately fire `SessionEnd`. The old conversation must meet both idle conditions for the timeout to fire. Only root sessions receive the event.

The first four agent columns show the `reason` for `SessionEnd` or Pi’s `session_shutdown`. OpenCode V2 and DeepSeek Harness list separate events. **—** means we found no direct end notification for that action. If the action also closes the session or removes it from the Session Store, follow the corresponding disposal path.

#### I. When each agent fires the event

I checked the source of all six agents under `references/` and the official Claude Code and Codex documentation.

| Agent | Event | When it fires | Can it prevent shutdown? |
|---|---|---|---|
| Claude Code | `SessionEnd` | Exit, clear, switch sessions or sign out | No |
| Codex | `SessionEnd` | The main session instance shuts down or is reclaimed | No |
| Grok Build | `SessionEnd` | Explicit shutdown or command channel closure | No |
| Pi | `session_shutdown` | Exit, reload extensions, create, resume or fork a session | No |
| OpenCode | No direct equivalent | Plugin Scope releases resources. Separate events cover archiving and deletion | — |
| DeepSeek Harness | `session/disposed` | The session instance leaves the Session Store | No |

##### 1. Claude Code

The `reason` field distinguishes why a session ended.

| reason | Trigger |
|---|---|
| `clear` | Run `/clear` |
| `resume` | Switch to another session through interactive `/resume` |
| `logout` | Sign out |
| `prompt_input_exit` | Exit at the prompt |
| `other` | Other exit reasons |

The default timeout is **1.5 seconds**. A matcher can filter on `reason`. Claude Code ignores decisions returned by the hook.

When the user runs `/clear`, the process stays alive even though the old session has ended.

```text
SessionStart(startup)
    ↓
Several turns
    ↓
User runs /clear
    ↓
SessionEnd(clear)
    ↓
SessionStart(clear)
    ↓
Several turns
    ↓
User exits
    ↓
SessionEnd(prompt_input_exit)
```

See the [official documentation](https://code.claude.com/docs/en/hooks#sessionend) · [clear implementation](../../../references/claude-code/src/commands/clear/conversation.ts#L69) · [exit implementation](../../../references/claude-code/src/utils/gracefulShutdown.ts#L473)

##### 2. Codex

The Codex session lifecycle is largely independent of the client lifecycle.

- Codex shuts down normally.
- The user archives or deletes an open conversation.
- Codex reclaims a conversation after it has been idle and unopened by any client for 30 minutes.
- Switching to another conversation does not immediately fire `SessionEnd`.
- Subagents do not fire this event.

Currently `reason` is always `other`. The default timeout is **1 second**, with a **3 second** limit.

The source shows the following approximate execution order.

```text
Stop background hooks
    ↓
Shut down execution processes, MCP and other resources
    ↓
Flush the transcript to disk
    ↓
SessionEnd
    ↓
Further internal cleanup
```

The hook can therefore read the final transcript, but MCP tools are no longer available.

See the [official documentation](https://developers.openai.com/codex/hooks/#sessionend) · [shutdown sequence](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/core/src/session/handlers.rs#L556) · [hook implementation](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/core/src/hook_runtime.rs#L527)

##### 3. Grok Build

There are two main reasons for shutdown.

- `shutdown` means the session received an explicit shutdown command.
- `channel_closed` means the session command channel closed.

The default timeout is **1.5 seconds**, with a **60 second** limit. Child agents also fire `SessionEnd`, identified by `subagentType`.

One distinctive feature is that Grok emits an extra observe-only `Stop` when the main session ends.

```text
SessionEnd
    ↓
Stop(reason=shutdown or channel_closed)
    ↓
Automatically save memory
    ↓
Clean up other resources
```

I found that [line 145 of the existing survey](agent_hooks.md#L145) had the order of these two events reversed. Both the source and unit tests establish the order as `SessionEnd → Stop`.

> Note that commit `390ad2b` corrected the ordering issue described above.

See the [source](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_impl/run_loop.rs#L78) · [unit test](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-shell/src/session/acp_session_tests/turn_end_reporting_tests.rs#L578)

##### 4. Pi

Pi offers a useful model for nanoPyCodeAgent. It ties this event to the lifetime of an extension runtime instance.

| reason | Trigger |
|---|---|
| `quit` | Exit the program |
| `reload` | Reload extensions |
| `new` | Create a new session |
| `resume` | Resume another session |
| `fork` | Fork the current session and switch to the new one |

When the user switches sessions, Pi follows this sequence.

```text
session_shutdown (old instance)
    ↓
Dispose of the old runtime instance
    ↓
Reload and bind extensions
    ↓
session_start (new instance)
```

This lets extensions pair resource allocation with cleanup.

See the [extension documentation](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/docs/extensions.md#L601) · [runtime source](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/src/core/agent-session-runtime.ts#L186)

##### 5. OpenCode and DeepSeek Harness

OpenCode V2 has no direct public equivalent of `SessionEnd`. Plugins can use Scope to manage resource lifetimes and subscribe to events such as `session.archived` and `session.deleted`. The `experimental.idle` hook is closer to the end of a turn.

DeepSeek Harness separates several responsibilities.

| Event | Responsibility |
|---|---|
| `agent/disposed` | Dispose of an agent instance |
| `session/disposed` | Dispose of a session instance and release related resources |
| `session/flush` | Wait for storage backends to flush. This can happen several times during a session |

The separation of persistence from resource disposal is particularly useful here.

See the [OpenCode hook definitions](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/plugin/src/promise/session.ts#L209) · [DSH event definitions](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/session/src/index.ts#L52)

#### II. What can SessionEnd do?

##### 1. Release session resources

This is the most natural use case, paired with `SessionStart`.

| SessionStart | SessionEnd |
|---|---|
| Start a development server | Stop the development server |
| Create a Docker container or VM | Destroy the container or VM |
| Create a temporary directory | Clean up the temporary directory |
| Acquire a resource lock | Release the lock |
| Open a database connection | Close the connection |
| Start a file watcher | Stop the file watcher |

Pi has a working [extension example](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/gondolin/index.ts#L407) that starts a VM on `session_start` and closes it on `session_shutdown`.

##### 2. Persist session state and memory

- Save the current session’s to-do list.
- Save unfinished tasks and their progress.
- Extract lessons worth retaining from the session.
- Generate a handoff summary for restoring context when the session resumes.
- Queue the transcript for indexing in a vector database.

This can work together with `SessionStart` to restore context.

```text
SessionEnd
    ↓
Save task progress, lessons and a handoff summary
    ↓
Persistent storage
    ↓
SessionStart
    ↓
Read and inject relevant context
```

If generating the summary requires an LLM call, put the job on a durable queue for asynchronous processing to avoid a long delay at shutdown.

##### 3. Audit and collect statistics

- Record session start and end times.
- Track token usage and costs.
- Count tool calls and measure their failure rate.
- Count permission approvals and denials.
- Record the session end reason.
- Archive the trajectory and generate a session report.

Grok Build provides an official [session-log.sh example](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/session-log.sh) that logs session activity through `SessionStart` and `SessionEnd`.

##### 4. Preserve work in progress

- Save the current Git diff.
- Take a code snapshot.
- Back up uncommitted changes.
- Automatically commit code according to the user’s configuration.

Pi also provides an [auto-commit-on-exit.ts example](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/auto-commit-on-exit.ts).

##### 5. Integrate with external systems

- Notify the scheduler that the current agent has exited.
- Update the run status in a task management system.
- Release distributed task locks.
- Send a session end notification.
- Report final runtime metrics.

Distinguish **session termination from task success**. A user exit, an exhausted budget or an API error can all end a session.

#### III. Do SessionStart and SessionEnd always come in pairs?

**Not always.** This is particularly relevant to the design in your current [0.13.x development notes (Chinese)](../../dev_notes/zh-CN/0.13.x.md#L19).

For example, Claude Code and Codex fire `SessionStart(compact)` after context compaction without firing `SessionEnd` for it.

The original session continues after compaction, and its resources remain valid.

I suggest the following rules for nanoPyCodeAgent.

| Operation | SessionEnd | SessionStart |
|---|---|---|
| Start the program | — | `startup` |
| Finish a turn normally | — | — |
| Interrupt the turn and keep waiting for input | — | — |
| Compact context | — | `compact` |
| `/clear` | `clear` | `clear` |
| Switch to a previous session | `resume` | `resume` |
| Fork and switch to the new session | `fork` | `fork` |
| Fork while keeping the original session running | No event for the original session | `fork` for the new session |
| Exit normally via `/exit`, EOF or similar | `exit` | — |
| End a headless run | `completed` or another reason | — |
| Exit due to an unrecoverable error | `error` | — |

Hooks that start resources on `SessionStart` should filter on `source` or be idempotent to avoid starting duplicate resources after compaction.

<details>
<summary>Clearing a session and compacting context in Claude Code</summary>

```mermaid
flowchart TD
    A["SessionStart(startup)"] --> B["Current session"]
    B -- "Turn ends, wait for input" --> B
    B -- "Compaction succeeds" --> C["SessionStart(compact)"]
    C --> B
    B -- "/clear" --> D["SessionEnd(clear)"]
    D --> E["SessionStart(clear)"]
    E --> F["New session"]
    F -- "Exit at the prompt" --> G["SessionEnd(prompt_input_exit)"]
```

</details>

#### IV. Design suggestions for nanoPyCodeAgent

To keep the project simple, I suggest the following definition of `SessionEnd` in the development notes.

> - `SessionEnd`
>   - Fires when the current session is about to end, including program exit, clearing or switching sessions, the end of a headless run and exit due to an unrecoverable error. Compaction and individual turn endings do not trigger it.
>   - Possible uses
>     - Release session resources such as temporary files, background processes, containers and locks.
>     - Save session state, task progress and long-term memory.
>     - Write audit logs and track token usage, costs and tool calls.
>     - Archive the transcript and notify external systems.
>   - Support a `matcher` on the session end `reason`.
>   - Treat this as a notification. The hook cannot prevent the session from ending.

I also suggest making these execution constraints explicit.

- **Order**. Run after flushing the transcript and before disposing of session state.
- **Frequency**. Fire at most once per started session instance.
- **Timeout**. Use a short, independent timeout, for example a default of 2 seconds.
- **Errors**. Log a warning if the hook fails and preserve the agent’s original exit code.
- **Reliability**. Use `finally` to dispatch the event whenever possible. A forced kill or power loss can prevent it from running, so persist critical data throughout the session.

The design principle I would emphasize is that **`TurnStop` decides whether the current task should continue, while `SessionEnd` handles cleanup when the current session ends.** The latter can therefore omit blocking, continuation and context injection.

### 5.3 UserPromptSubmit

Based on the [hook study](../../../docs/research/en/agent_hooks.md#L132) and the source code of the six agents in `references/`, I think the central idea of `UserPromptSubmit` is to **give extensions a chance to check and supplement user input before the agent accepts it for processing.**

#### 1. Meaning

The user has submitted a message for the agent to process. The agent fires the hook before accepting that message.

This event has three key properties.

- **Each user submission is a separate event.** The hook fires once per submitted message.
- **The hook can intervene before processing.** It can decide whether to accept the message.
- **The hook can add context.** It can supply information the model needs based on the current input.

A single user message that leads to 10 model calls and 20 tool calls will typically trigger `UserPromptSubmit` only once.

#### 2. Timing

The following diagram shows the recommended position in the flow.

```mermaid
flowchart TD
    A[Wait for user input] --> B[User submits a message]
    B --> C{Local command?}
    C -->|Yes| D[Run local command]
    D --> A
    C -->|No| E[[UserPromptSubmit]]
    E -->|Block| F[Show the reason to the user]
    F --> A
    E -->|Allow| G[Record the user message and added context]
    G --> H[Call the model]
    H --> I{Tool calls?}
    I -->|Yes| J[Run tools and record results]
    J --> H
    I -->|No| K[[TurnStop]]
    K --> A
```

**I recommend firing the hook after determining that the agent needs to process the input and before writing it to conversation history.**

Implementations vary across agents.

##### Comparing the six agents

| Agent | Corresponding event | Timing | Capabilities |
|---|---|---|---|
| Claude Code | `UserPromptSubmit` | After basic input handling and slash-command parsing, once `shouldQuery` is true | Block, inject context |
| Codex | `UserPromptSubmit` | Before writing initial or mid-turn user input to conversation history | Block, inject context |
| Grok Build | `UserPromptSubmit` | After handling slash commands, before persisting user messages and parsing skill content | Block, observe |
| Pi | `input` | After handling extension commands, before expanding skills and prompt templates | Rewrite, consume or pass through |
| OpenCode | `session.prompt` | Before reading attachments, expanding skills and queuing messages | Rewrite input, change delivery |
| DeepSeek Harness | Compatibility mapping to `agent/pre-step` | After claiming messages from the inbox, before the model step starts | Block, inject context |

##### Implementation details worth noting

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

Slash commands handled entirely locally skip this event. Even after command parsing, the hook receives text extracted from the original input.

The source also distinguishes `decision: "block"` from `continue: false`.

- `block` discards the user message prepared for submission, but the system warning in this snapshot still contains the original input.
- `continue: false` stops processing and keeps the original message.

The study’s description of “erasing the prompt” therefore needs a qualification.

See [processUserInput.ts:153-269](../../../references/claude-code/src/utils/processUserInput/processUserInput.ts#L153).

**Codex**

Codex provides a useful model for nanoPyCodeAgent. It explicitly separates input inspection from recording.

```rust
let hook_outcome = inspect_pending_input(...).await;

if hook_outcome.should_stop {
    // Reject the input
} else {
    record_pending_input(...).await;
}
```

This also covers `steer`, an instruction the user adds while the agent is working on a task.

Tool results and communication between agents skip this event.

See [hook_runtime.rs:784-828](../../../references/codex/codex-rs/core/src/hook_runtime.rs#L784) and [turn.rs:1223-1279](../../../references/codex/codex-rs/core/src/session/turn.rs#L1223).

**Grok Build**

Grok distinguishes input sources. It enforces a block only for human input submitted to the main agent. Subagent inputs and synthetic wake messages generally allow observation only. Some untrusted model-generated inputs skip the hook entirely.

See [turn.rs:903-985](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session_impl/turn.rs#L903) and [hook_dispatch.rs:437-442](../../../references/grok-build/crates/codegen/xai-grok-shell/src/session/acp_session_impl/hook_dispatch.rs#L437).

**Pi and OpenCode**

Both provide a programmable input preprocessing stage where extensions can modify the input directly.

- Pi supports three results, `continue`, `transform` and `handled`.
- OpenCode can change text, files, skills, agents and message delivery.

See [Pi agent-session.ts:2254-2286](../../../references/pi/packages/coding-agent/src/core/agent-session.ts#L2254) and [OpenCode prompt.ts:34-90](../../../references/opencode/packages/core/src/session/prompt.ts#L34).

**DeepSeek Harness**

The native `agent/inbox/inserted` event only reports that a message entered the queue. Both the Claude Code and Codex compatibility plugins map `UserPromptSubmit` to `agent/pre-step`. They run only when new messages are present and may check several messages together.

See [agent.ts:286-311](../../../references/deepseek-harness/packages/core/agent-loop/src/agent.ts#L286) and [hooks-codex/index.ts:204-228](../../../references/deepseek-harness/packages/experimental/hooks-codex/src/index.ts#L204).

#### 3. Uses

##### ① Check and block user input

This is the most typical use.

- Detect accidentally pasted API keys, passwords, private keys and other sensitive information.
- Check whether the request complies with organizational policies.
- Check for missing task information.
- Ask for clarification or confirmation on specific requests.

If a user accidentally pastes a connection string containing a database password, the hook can block the submission and ask the user to redact it.

To keep sensitive information out of conversation history, run the check before writing to history and avoid echoing the original text in errors and logs.

##### ② Inject context dynamically based on user input

I find this particularly useful for coding agents.

| User input | Context the hook adds automatically |
|---|---|
| Help me fix `#123` | Issue description, comments and acceptance criteria |
| Help me change the database schema | Database design conventions and migration rules |
| Help me implement login | Project authentication architecture and security guidelines |
| Review my current changes | Current Git diff and review checklist |
| Continue the last refactoring task | Memories relevant to the current task |

This differs from context injection at `SessionStart`.

| | `SessionStart` | `UserPromptSubmit` |
|---|---|---|
| Trigger | Session creation or context reconstruction | Each user submission |
| Basis for selecting information | Current project, environment and session | Content of the current user input |
| Suitable information | General project rules and environment details | Task-specific rules, knowledge and memories |

For example, `UserPromptSubmit` can retrieve memories based on user intent, run retrieval-augmented generation (RAG), recommend skills or load rules dynamically. This reduces the amount of context that needs to stay loaded.

##### ③ Rewrite user input

Pi and OpenCode support this natively.

Examples include the following.

- Expand an issue number into a complete task description.
- Expand user shorthand into a standard prompt.
- Add file references automatically.
- Redact sensitive information from input.

The Pi repository includes a ready-to-use [example extension, input-transform.ts](../../../references/pi/packages/coding-agent/examples/extensions/input-transform.ts#L15).

The user enters

```text
?quick What is TypeScript?
```

The extension rewrites it automatically to

```text
Respond briefly in 1-2 sentences: What is TypeScript?
```

The hooks of the same name in Claude Code, Codex and Grok Build provide no standard return field for directly rewriting the user prompt.

##### ④ Handle requests locally

Some requests need no model call.

The Pi example above handles two such requests.

- Enter `ping` to receive `pong` immediately.
- Enter `time` to receive the current time immediately.

Returning `handled` ends input processing and saves the cost of a model call.

##### ⑤ Auditing, statistics and state management

- Count tasks submitted by users.
- Record task start times.
- Associate user requests with external tickets.
- Reset selected runtime state when the user submits a new instruction.

#### 4. Design suggestions for nanoPyCodeAgent

Given the current hook design in [0.13.x.md](../../../docs/dev_notes/zh-CN/0.13.x.md#L31), I suggest the following definition.

- **`UserPromptSubmit`**
  - **Meaning** — The user submits a message for the agent to process.
  - **Timing** — After local command handling and before writing the user message to conversation history.
  - **Uses**
    - Check and block user input.
    - Dynamically load rules, knowledge and relevant memories based on the input.
    - Supply context for the task.
    - Record task information and statistics.

##### Trigger conditions

| Scenario | Fires? |
|---|---|
| First message in interactive mode | ✅ |
| User asks a follow-up question | ✅ |
| Initial task in headless mode | ✅ |
| User adds a mid-turn instruction (future steer support) | ✅ |
| Blank input | ❌ |
| Local commands such as `/exit` | ❌ |
| Tool results returned to the model | ❌ |
| Automatic retry of a model request | ❌ |
| Continued execution after context compaction | ❌ |
| A `TurnStop` hook requests continuation | ❌ |

##### Where to place it in the current code

- Interactive mode — [agent.py:1136](../../../src/nanopycodeagent/agent.py#L1136), before `messages.append()`.
- Headless mode — [agent.py:1194](../../../src/nanopycodeagent/agent.py#L1194), before creating the initial user message.

Both [tool results](../../../src/nanopycodeagent/agent.py#L985) and [truncation recovery prompts](../../../src/nanopycodeagent/agent.py#L749) currently use `role: "user"`. The `role` field alone cannot determine whether the hook should fire. Check the message source.

##### Suggested capabilities for the first version

| Capability | Recommendation |
|---|---|
| Allow input | Support |
| Block and show the reason to the user | Support |
| Inject `additionalContext` | Support |
| Modify the original prompt directly | Defer |
| Handle requests locally | Defer |
| `matcher` | Omit for now, consistent with Claude Code, Codex and Grok Build |

For the first version, follow Codex’s approach and keep original user input separate from hook-supplied context to simplify future auditing and debugging.

**In short, `SessionStart` prepares the session, `UserPromptSubmit` checks and supplements the task the user just submitted, and `PreToolUse` checks the specific action the agent is about to take.**

---

## 6. Eight uses backed by repository examples

Built-in plugins, official examples and test fixtures illustrate these patterns.

| Scenario | Objective | Hook points | Repository evidence |
| --- | --- | --- | --- |
| **1. Runtime safeguards** | Block destructive commands, disk overwrites, sensitive edits, expensive recursive grep or switching with a dirty checkout | `PreToolUse`, `tool_call`, `tools/pre-execute`, `session_before_switch` | [`safe-shell-guard.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/safe-shell-guard.sh), [`no-recursive-grep-guard.py`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/no-recursive-grep-guard.py), [`permission-gate.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/permission-gate.ts), [`protected-paths.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/protected-paths.ts), [`dirty-repo-guard.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/dirty-repo-guard.ts) |
| **2. Automated review** | Ask policy services or a model for a decision, or escalate to a human even in auto mode | `PermissionRequest`, `PermissionDenied`, `PreToolUse`(`ask`), `permission.evaluate`, `tools/pre-execute` | DSH [`auto-review`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/auto-review/src/index.ts) uses frozen role history and independent review with escalation to ask. Claude and Codex have PermissionRequest. Claude can suggest retry. Grok HookAsk forces review. |
| **3. Repair and redact** | Fix argument names or types, add safety flags, conceal sensitive output from the model or spill large results | `PreToolUse`(`updatedInput`), `PostToolUse`(`updatedToolOutput`), `tool.execute.before/after`, `tools/post-execute` | [`ToolInputRepairPlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/tool-input-repair.ts), [`spill-policy`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/spill/spill-policy/src/index.ts) show OpenCode mapping Bash to shell and cwd to workdir with schema coercion, and DSH spill. Grok updatedToolOutput preserves scrollback. Claude supports updatedMCPToolOutput. |
| **4. Completion checks** | Build, test or check structured output before stopping and request repairs on failure | `Stop`, `SubagentStop`, `TaskCompleted`, `agent/turn-stopping`, `experimental.idle`, `turn_end` | [`stop-verify.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/stop-verify.sh), [`registerStructuredOutputEnforcement`](../../../references/claude-code/src/utils/hooks/hookHelpers.ts), [`GoalPlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/goal.ts) illustrate cargo build, Claude structured output enforcement and OpenCode idle continuation. Claude also supports multi-turn agent verification. DSH pairs agent/turn-stopping with agent.steer. |
| **5. Environment and memory** | Load direnv or a virtual environment, project status or encrypted memory at startup, fork or compaction | `SessionStart`, `CwdChanged`, `FileChanged`, `UserPromptSubmit`, `session.fork`, `before_agent_start` | Claude uses CLAUDE_ENV_FILE and watchPaths. Codex uses encrypted MCP context for codex-dream-memory. OpenCode and Pi add fork notices and rules. [bundled_hooks.rs](https://github.com/openai/codex/blob/a288a05db820a4e4fa414141f69f8c1a3902d6b4/codex-rs/plugin/src/bundled_hooks.rs), [`ForkNoticePlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/fork-notice.ts), [`claude-rules.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/claude-rules.ts) |
| **6. Workflow and routing** | Read-only plans, lower-cost compaction, timeouts, loop checks, dynamic routing and title shortcuts | `PreCompact`/`session_before_compact`, `agent/pre-step`, `agent/request-error`, `tools/execute`, `session.experimental.model.resolve` | [`plan-mode`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/plan-mode/index.ts), [`custom-compaction.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/custom-compaction.ts), [`compaction-basic`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/compaction/compaction-basic/src/index.ts), [`timeout-policy`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/guard/timeout-policy/src/index.ts), [`repeat-tool-reminder`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/guard/repeat-tool-reminder/src/index.ts), [`GithubCopilotPlugin`](https://github.com/anomalyco/opencode/blob/75567393ba878a3b82ed60031f98ec49a9c35de0/packages/core/src/plugin/provider/github-copilot.ts) |
| **7. Isolation and alternative VCSs** | Route shell and tools to microVMs or SSH, use Jujutsu or Sapling for workspaces | `WorktreeCreate`/`WorktreeRemove`, `user_bash`, `shell.create.before`, `Environment` Hook | Claude worktree lifecycle, Pi [`gondolin`](https://github.com/earendil-works/pi/tree/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/gondolin), [`ssh.ts`](https://github.com/earendil-works/pi/blob/3b8a8661806cbbcbb33721d53c0b1177f2d852da/packages/coding-agent/examples/extensions/ssh.ts) and Codex remote exec-server Environment hooks |
| **8. Auditing and cleanup** | Audit rules and tools, block configuration tampering, send push notices and release browser or REPL resources | `ConfigChange`, `InstructionsLoaded`, `Notification`, `SessionEnd`, `Stop`, `experimental.push.send` | Claude settings and instruction events, Grok logging and HTTP webhooks, Codex browser/chrome/computer-use turn_ended on Stop or Interrupt. [`sessionFileAccessHooks.ts`](../../../references/claude-code/src/utils/sessionFileAccessHooks.ts), [`session-log.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/session-log.sh) |

---

## 7. Adding hooks to the six projects

### 7.1 Claude Code

**A. Settings JSON**
Edit `~/.claude/settings.json` (user), `.claude/settings.json` (shared) or `.claude/settings.local.json` (private), or supply `claude --settings <path>`. changeDetector reloads saved changes unless ConfigChange blocks them.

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

**B. Plugin `hooks/hooks.json`**
Create `<pluginRoot>/hooks/hooks.json` for automatic loading. Variables include `${CLAUDE_PLUGIN_ROOT}`, `${CLAUDE_PLUGIN_DATA}` and `${user_config.<key>}`. A plugin manifest’s hooks field can add files or inline configuration.

**C. Skill or agent frontmatter**
Declare `hooks:` in YAML frontmatter in `SKILL.md` or `.claude/agents/<name>.md`. Skills support `once: true` for removal after first success. Child Stop maps to SubagentStop.

**D. SDK callbacks**
Pass hook callback IDs via `hooks` in the initialize control request. Observe the stream with `--include-hook-events --output-format=stream-json`.

> In this snapshot `/hooks` is a read-only viewer of active hooks and policies. Edit configuration files to make changes. [SelectEventMode.tsx](../../../references/claude-code/src/components/hooks/SelectEventMode.tsx)

---

### 7.2 Codex

**Step 1. Check the feature**
The `hooks` feature defaults to true under `[features]`.

**Step 2. Write `hooks.json` or `config.toml`**
- User settings live in `~/.codex/hooks.json` or `[hooks]` in `~/.codex/config.toml`.
- Trusted projects use `<repo>/.codex/hooks.json` or `.codex/config.toml`. Linked worktrees use the primary root’s `.codex/`.
- Managed settings live in `/etc/codex/hooks.json`, `/etc/codex/config.toml` or `/etc/codex/requirements.toml`. Required loading failures block startup.
- Plugins use the hooks field in `.codex-plugin/plugin.json` or `hooks/hooks.json`.

This `hooks.json` example uses both command and mcp_tool.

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

The command portion in TOML works in config.toml or requirements.toml.

```toml
[[hooks.PreToolUse]]
matcher = "Bash"

[[hooks.PreToolUse.hooks]]
type = "command"
command = "python3 .codex/hooks/check_bash.py"
timeout = 30
onFailure = "block"
```

**Step 3. Approve individual hooks**
- Confirm in the startup dialog or use `/hooks` to save SHA-256 approvals in `[hooks.state."<key>"]` in `~/.codex/config.toml`.
- Headless automation can explicitly bypass review via `--dangerously-bypass-hook-trust`.

---

### 7.3 Grok Build

**Step 1. Choose a configuration source**
- Use `~/.grok/hooks/<name>.json` globally or `<git-root>/.grok/hooks/<name>.json` in trusted projects. Relative commands resolve against the JSON directory.
- TOML sources include `~/.grok/config.toml`, `$GROK_HOME/managed_config.toml`, `/etc/grok/managed_config.toml`, `$GROK_HOME/requirements.toml` and `/etc/grok/requirements.toml`.
- Additional paths live in `~/.grok/hooks-paths`. Additions via `/hooks-add` must reside under `~/.grok/`.
- Compatibility scans `.claude/settings*.json` and `.cursor/hooks.json` by default. Disable with `[compat.claude] hooks = false` or `[compat.cursor] hooks = false`.
- Use plugin.json, hooks/hooks.json or `hooks:` in user or trusted project agent frontmatter. ACP hosts register via `session/new` and `_meta["x.ai/hooks"]`.

Example for `~/.grok/hooks/guard.json`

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

**Step 2. Enable, trust and debug**
- Trust the project through `grok --trust`, `/hooks-trust` or the `/hooks` (Ctrl+L) dialog. Press r to reload or Space to toggle entries in `~/.grok/disabled-hooks`.
- Check authority and policy locks via `grok inspect`. Debug input/output with `GROK_HOOKS_LOG=1` or `GROK_HOOK_DEBUG=1`.

---

### 7.4 Pi

**Step 1. Write a TS/JS extension without precompilation**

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

**Step 2. Register it in one of four ways**
1. Place a file in `~/.pi/agent/extensions/<name>.ts`, use `<name>/index.ts` or a package with `"pi": { "extensions": [...] }`, or use project `.pi/extensions/`. Discovery supports /reload.
2. Pass `pi -e ./my-ext.ts` repeatedly if needed, even with --no-extensions.
3. In `~/.pi/agent/settings.json` or `.pi/settings.json` specify `"extensions": ["/path/to/ext.ts", "-builtin:mcp"]` or `"packages": ["npm:@scope/pkg@1.0.0"]`. Alternatively use `pi install <source> [-l]`.
4. Pass `extensionFactories` to DefaultResourceLoader or createAgentSession.

**Step 3. Trust and reload**
Approve project extensions at startup, via `/trust` or with `--approve` (`-a`). Run `/reload` interactively to clear caches after editing.

---

### 7.5 OpenCode V2

**Step 1. Export a plugin with `Plugin.define` as the default**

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

    // Optional cleanup on unload or hot reload
    return () => {};
  },
});
```

With native Effect, import Plugin from `@opencode/plugin/effect` and define `effect: Effect.fn(function* (ctx) { ... })`. Bun injects singleton host modules. Avoid bundling duplicate @opencode/plugin or effect modules in node_modules.

**Step 2. Choose a registration method**
1. Automatic discovery accepts .ts/.js files or directories and reloads on save.
   - Project paths include `<repo>/.opencode/plugins/my-guard.ts` and `.opencode/plugin/`.
   - A global path is `~/.config/opencode/plugins/my-guard.ts`.
   - System paths include `/etc/opencode/plugins/` (Linux) and `/Library/Application Support/opencode/plugins/` (macOS).
2. Configure `opencode.json` or `opencode.jsonc` explicitly.
   - Local paths in the plugins array **must be directories**. Single files are rejected with a warning. External packages may use npm specifications or Git URLs. `"-<plugin-id>"` disables existing or built-in plugins unless protected.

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

**A. Write a native Cordis plugin with full types and microkernel access**

```ts
export const name = 'my-guard-hook'
export const inject = ['tools'] as const

export function apply(ctx) {
  // 1. Reorderable preflight policy (waterfall)
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name === 'bash' && String(exec.args?.command ?? '').includes('rm -rf /')) {
      return { kind: 'deny', reason: 'Blocked by policy' }
    }
    return next()
  })

  // 2. Mandatory monotonic guard after pre-execute and approval
  ctx.tools.guard((exec) => {
    if (exec.name === 'write' && String(exec.args?.path ?? '').endsWith('.env')) {
      return 'Writing .env is prohibited'
    }
  })
}
```

Use `~/.dsh/profiles/<profile>/cordis.patch.yml` or `~/.dsh/cordis.patch.yml`, temporarily overlay `dsh <profile> --patch ./my-hook.yml`, install with `dsh plugin --profile <profile> add <package>` or use SDK patches or `ctx.plugin(...)`.

**B. Reuse Claude Code or Codex shell hooks through an experimental bridge**
Insert a bridge plugin in cordis.patch.yml or a --patch file and reference an existing hooks.json.

```yaml
- insert:
    - name: '@deepseek-ai/dsh-hooks-claude-code' # or '@deepseek-ai/dsh-hooks-codex'
      config:
        configPath: ./.claude/hooks.json         # or ./.codex/hooks.json
        projectDir: .
```

---

### 7.7 External scripts using stdin and stdout

Claude Code, Codex, Grok Build and DSH bridges run command hooks as subprocesses. They receive JSON on stdin and return structured JSON or text on stdout plus an exit code. Zero indicates normal completion, 2 can block supported events and other failures generally fail open. The following five scripts illustrate the protocol. Simple text and regex checks cannot fully parse shell commands or JSON and should never serve as the sole security boundary.

#### Example 1. PreToolUse checks and argument edits in Python for Claude Code, Codex and Grok Build

Check Bash commands and add quiet output to pytest. Accept tool_input and toolInput. Exit 0 silently for a pass-through to avoid a bare allow without updatedInput in Codex.

```python
#!/usr/bin/env python3
"""PreToolUse hook to check shell commands and append -q to pytest."""
import json
import re
import sys

BLOCKED_PATTERNS = [
    (r"\bgit\s+push\s+.*(--force|-f)\b", "Avoid git push --force. Review the operation manually or use --force-with-lease."),
    (r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/|\$HOME|~)\b", "Recursive forced deletion of the root or home directory is prohibited."),
]

def main() -> None:
    payload = json.load(sys.stdin)
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    command = tool_input.get("command", "")
    if not isinstance(command, str) or not command:
        return  # Exit 0 with no output passes through

    # 1. Return structured denial or write stderr and exit 2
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

    # 2. Add -q to bare pytest to reduce noise
    if command.strip() == "pytest":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {**tool_input, "command": "pytest -q"},
                "additionalContext": "The hook changed pytest to pytest -q.",
            }
        }, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

#### Example 2. A standalone PreToolUse guard in POSIX sh using exit 2

Adapted from Grok Build’s [`safe-shell-guard.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/safe-shell-guard.sh). This example uses neither Python nor jq. Matched patterns write a reason to stderr and exit 2 in Claude Code, Codex and Grok Build.

```sh
#!/bin/sh
# check-shell-guard.sh — standalone shell guard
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

#### Example 3. PostToolUse lint feedback in Python

After Write, Edit or apply_patch, check a single Python file when tool_input supplies file_path or path. Patch-only inputs require separate path extraction. Return `decision: "block"` with ruff diagnostics to request fixes.

```python
#!/usr/bin/env python3
"""Run ruff after editing a Python file."""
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
            "reason": f"Fix the following ruff errors first:\n{diag}",
        }, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

#### Example 4. A bounded Stop check in Python

Combine Grok Build’s [`stop-verify.sh`](https://github.com/xai-org/grok-build/blob/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8/crates/codegen/xai-grok-hooks/examples/hooks/bin/stop-verify.sh) with the Claude Code and Codex stop_hook_active flag. Filter shutdown observations and guard against repeated continuation before running tests.

```python
#!/usr/bin/env python3
"""Check tests before stopping and request fixes on failure."""
import json
import subprocess
import sys

def main() -> None:
    payload = json.load(sys.stdin)

    # Grok Build also observes shutdown and channel_closed at teardown
    reason = payload.get("reason")
    if reason and reason != "end_turn":
        return

    # Allow completion after a previous hook continuation
    if payload.get("stop_hook_active") or payload.get("stopHookActive"):
        return

    proc = subprocess.run(["pytest", "-q"], capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip()[-3000:]
        print(json.dumps({
            "decision": "block",
            "reason": f"Tests still fail. Use this output to fix them:\n{tail}",
        }, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

#### Example 5. SessionStart environment and context injection in Bash

Claude Code reads exports from `$CLAUDE_ENV_FILE` for later Bash tools. Claude Code and Codex accept the Git branch and working tree status in hookSpecificOutput.additionalContext. Grok Build observes startup and ignores stdout context.

```bash
#!/usr/bin/env bash
set -euo pipefail

# 1. Export to CLAUDE_ENV_FILE for subsequent Claude Code Bash tools
if [ -n "${CLAUDE_ENV_FILE:-}" ] && [ -f ".venv/bin/activate" ]; then
  echo 'export VIRTUAL_ENV="'"$PWD"'/.venv"' >> "$CLAUDE_ENV_FILE"
  echo 'export PATH="'"$PWD"'/.venv/bin:$PATH"' >> "$CLAUDE_ENV_FILE"
fi

# 2. Supply repository context to Claude Code and Codex
BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "unknown")
DIRTY=$(git status --short 2>/dev/null | wc -l | tr -d ' ')

python3 - "$BRANCH" "$DIRTY" <<'PY'
import json, sys
branch, dirty = sys.argv[1], sys.argv[2]
print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": f"Current Git branch: {branch}. Uncommitted files: {dirty}."
    }
}, ensure_ascii=False))
PY
```

> Make scripts executable with `chmod +x <script>` and adjust timeout in seconds for slow checks such as PreToolUse or Stop to avoid default fail-open behavior.

---

## 8. Implications for `nanoPyCodeAgent`

The current Python design in `agent.py`, `permissions.py`, `reviewers.py`, `event_journal.py` and `settings.py` suggests a phased approach to adding hooks.

1. **Combine declarative external commands with a few Python callbacks**
   - Match Claude Code and Codex conventions for hooks.json, stdin/stdout JSON, exit 2 and matchers. Reuse existing scripts for safeguards, linting and stop checks.
   - Keep lightweight Python protocols like Claude callbacks or Pi ExtensionRunner for SDK and benchmark reviewers, trajectory capture and test fixtures without a full package manager.

2. **Start with six events**
   - SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop and SessionEnd cover context, safeguards, validation, continuation, audit and cleanup. Add PermissionRequest, PreCompact and PostToolUseFailure as approval and compaction needs develop.

3. **Define trust and mandatory rules in the contract**
   - Follow Claude Code, DSH and Codex by keeping static denials and monotonic guards mandatory after allow. Revalidate updatedInput after edits and fail closed on schema errors as Grok Build does.
   - Require explicit trust or per-hook hashes for project `.nanopy/hooks.json` or equivalents. Skip unapproved project hooks by default in headless and benchmark runs. Remove secret key variables and use separate process groups for timeout cleanup.
   - Provide stop_hook_active and a hard continuation cap such as eight. Limit additionalContext by truncating or spilling excess to disk.
