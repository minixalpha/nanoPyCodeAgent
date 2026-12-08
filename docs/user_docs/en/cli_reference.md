# CLI Reference

[English](cli_reference.md) | [简体中文](../zh-CN/cli_reference.md) |
[User documentation](../README.md)

`nanoPyCodeAgent` uses one command for an interactive session or a single
headless task. Which mode starts depends on whether the command receives a
task.

## Synopsis

```text
nanoPyCodeAgent [-h] [-p TEXT | --prompt-file PATH] [--max-turns N] [--max-tokens N]
                [--time-budget-seconds N] [--trajectory PATH]
                [--review-mode {llm,system_one}] [--review-model MODEL]
                [--review-base-url URL] [--review-pass-threshold PROB]
                [--review-strategy {two_question,multiclass,binary}] [--version]
```

## Modes and task input

### Interactive mode

The command starts an interactive session when no task option is present and
stdin is a terminal:

```bash
nanoPyCodeAgent
```

Enter `/exit`, press Ctrl-D, or press Ctrl-C at the `You>` prompt to end the
session normally. `--max-turns` does not limit interactive exchanges.
`--trajectory` and `--time-budget-seconds` are not available in interactive mode.

### Headless mode

Any of these input methods starts one headless run:

| Input method | Example | Behavior |
| --- | --- | --- |
| `-p TEXT`, `--prompt TEXT` | `nanoPyCodeAgent -p "run the tests"` | Uses the argument as the task. |
| `--prompt-file PATH` | `nanoPyCodeAgent --prompt-file task.md` | Reads the entire file as UTF-8. `~` is expanded in the path. |
| Non-terminal stdin | `printf "%s" "$TASK" \| nanoPyCodeAgent` | Reads stdin to EOF as the task when neither task option is present. |

`-p`/`--prompt` and `--prompt-file` are mutually exclusive. An explicit task
option takes priority over stdin. Leading and trailing whitespace is removed
from every task; an empty or whitespace-only task is a usage error. Therefore,
running the command with empty redirected stdin, such as from `/dev/null`, does
not start an interactive session.

The headless system prompt tells the agent to work autonomously, avoid asking
for confirmation, verify its work, and finish with a short summary.

## Current working directory

nanoPyCodeAgent has no working-directory option. The process's current working
directory is the workspace for the run, including file-tool operations and
shell commands. Start the command from the directory you want the agent to
work in:

```bash
cd /path/to/project
nanoPyCodeAgent -p "fix the failing tests"
```

Relative prompt-file and trajectory paths are also resolved from the current
working directory.

## Options

| Option | Default | Contract |
| --- | --- | --- |
| `-h`, `--help` | — | Print help and exit successfully. |
| `-p TEXT`, `--prompt TEXT` | — | Run `TEXT` as one headless task. |
| `--prompt-file PATH` | — | Read one headless task from a UTF-8 file. The file must be readable and contain a non-empty task. |
| `--max-turns N` | `50` | Allow at most `N` model replies in a headless run. `N` must be an integer of at least `1`. |
| `--max-tokens N` | `ANTHROPIC_MAX_TOKENS` or `32768` | Maximum generated tokens per model reply in either mode. `N` must be a positive integer; the CLI value overrides environment and settings-file values. |
| `--time-budget-seconds N` | disabled | Limit headless task work to `N` wall-clock seconds. `N` must be a positive integer; requires a POSIX main thread without an active real-time alarm. |
| `--trajectory PATH` | disabled | Write the headless run as one ATIF-v1.7 JSON document. See [Trajectory output](#trajectory-output). |
| `--review-mode {llm,system_one}` | `llm` | Select the permission reviewer backend used in `auto` mode. Overrides `NANOPY_REVIEW_MODE` and `permission_review.mode`. |
| `--review-model MODEL` | mode-dependent | Override the model used for permission review. |
| `--review-base-url URL` | mode-dependent | Override the API endpoint used for permission review. |
| `--review-pass-threshold PROB` | `0.5` | Minimum pass probability in `(0, 1]` required by the `system_one` reviewer. |
| `--review-strategy {two_question,multiclass,binary}` | `two_question` | Question layout used by the `system_one` reviewer. |
| `--version` | — | Print `nanoPyCodeAgent VERSION` and exit successfully. |

`--max-turns` counts model replies, including replies that contain only tool
calls. If reply `N` still requests tools, those tools are not run because no
reply remains to consume their results. Reaching the limit prints a diagnostic
to stderr but is still a normal headless exit.

Before each new reply, the model receives a reminder of the remaining replies.
At 10 remaining replies (including the upcoming reply), it is instructed to
save required deliverables, perform necessary checks, and finish with a summary.
The system prompt remains fixed; reminders are appended to the conversation.

With `--time-budget-seconds`, reminders also report remaining time. Finalization
guidance starts when either the reply reserve or the time reserve is reached;
the time reserve is the larger of 180 seconds and 15% of the configured budget.
The deadline interrupts in-flight model/tool work, and retries must fit in the
remaining time. An interrupted bash command's process group is terminated;
Linux also terminates other members of the command's session. Cleanup closes
output pipes without waiting for detached children, with up to one second to
reap the direct child.
The outcome is `time_budget_exhausted`, with exit status `0`. Cost reconciliation
then has a separate shared 30-second limit before trajectory writing; unresolved
costs remain pending. Leave room for this finalization inside an external timeout.

Each reply has a separate generation limit, defaulting to **32768** tokens.
Use `--max-tokens 65536` to override it for one invocation; use
`ANTHROPIC_MAX_TOKENS` in the environment or settings file for a persistent
default. The provider must accept the requested limit for the chosen model.
The limit applies to the whole generated reply, including thinking where the
provider counts it; it is not a guaranteed amount of visible answer text.

If the provider returns `stop_reason="max_tokens"`, the agent prints a truncation
diagnostic to stderr and skips all tools from that reply. Headless mode can
automatically continue **once per run** if time and reply budgets remain. The
follow-up retains partial visible text and a notice, discards unexecuted tool
calls and incomplete thinking, and asks the model to continue from confirmed
tool results and current files. It keeps the same token limit and original
deadline; the truncated reply and recovery both consume the reply budget.

A second truncation, or truncation on the last allowed reply, ends with
`response_truncated`; an expired deadline ends with `time_budget_exhausted`.
Headless mode still exits `0` for these budget outcomes. Recovery is recorded as
an `input.injected` event with reason `truncation_recovery`, while every model
attempt retains its own stop reason, usage, and cost in the Journal and ATIF.
Interactive mode returns to `You>` with the partial text and a truncation notice
in conversation history, so a later user message can continue the conversation.

## Interrupted responses

Both modes retry response-body read errors, read timeouts, and remote protocol
errors at most twice, waiting 1 and 2 seconds. Retries use the same conversation;
completed tools are not rerun, and partial replies and tool arguments are not
added to request history. Failed attempts do not consume `--max-turns`, but may
still incur provider charges. Each attempt remains in the Journal and trajectory.

No new retry is scheduled beyond 300 seconds after the first interruption of
that reply. This window does not cancel an in-flight request: the SDK timeout
and any external run deadline still apply. Failures before a response stream
opens remain subject to the SDK's own retry policy. Authentication errors,
invalid requests, programming errors, and user interrupts are not retried by
this recovery loop. A configured wall-clock budget also bounds in-flight
requests and retry waits. Exhausted transport failures exit headless mode with
`1`; stopping for the wall-clock budget exits `0` with its distinct outcome.

## Tool authorization

Interactive and headless runs default to `auto` permission mode. Review denials
return a tool error and do not execute the call. A technical review failure
asks for manual approval only in interactive mode; headless runs return an
error without reading stdin. The agent may continue with another action, so
a denial does not itself change the process exit status to failure.

Set the startup-only `permission_mode` in the user settings file to switch
between `auto` and `full`. In `auto` mode, the reviewer backend and parameters
can be configured in `permission_review`, via `NANOPY_REVIEW_*` environment
variables, or with the `--review-*` CLI flags. See the
[configuration reference](configuration.md#permission-modes).

Review requests count toward task time, usage, and cost, but not `--max-turns`.
The journal and ATIF mark review model calls with `purpose: permission_review`
and the reviewed tool-call ID. ATIF records the mode in
`agent.extra.permission_mode` and decisions in tool observation extras.

## Output channels

During a headless run, stdout carries the streamed model text plus echoed tool
calls and tool results. The startup banner, budget-limit diagnostics, and API
errors go to stderr. This separation lets callers capture the run output while
retaining operational diagnostics.

`--trajectory` does not change stdout. There is currently no JSON or JSONL
stdout mode.

## Exit statuses

| Status | Meaning |
| --- | --- |
| `0` | Help or version output completed; an interactive session ended normally; or a headless run started and returned control, even if the model gave up, left work incomplete, or exhausted `--max-turns`. |
| `1` | A runtime or infrastructure failure prevented a normal run, including missing API credentials or an Anthropic/HTTP API failure. |
| `2` | Command-line usage or the generation-budget setting was invalid, including conflicting or empty task input, an invalid turn or token limit, an unreadable prompt file, or an invalid trajectory destination. |

Exit status `0` does not certify that a headless task succeeded. A script or
benchmark must inspect the resulting workspace or run its own verifier.
Unexpected failures not handled by the CLI may also terminate the process with
a non-zero status and a traceback.

## Trajectory output

Use `--trajectory PATH` with a headless task to write one complete
[ATIF-v1.7](https://www.harborframework.com/docs/agents/trajectory-format)
JSON document:

```bash
nanoPyCodeAgent -p "read README.md and summarize it" \
  --trajectory ./trajectory.json
```

The trajectory is a separate artifact; it does not replace or redirect
stdout. Its task, model replies, tool arguments, tool results, timing, usage,
cost information when available, and terminal state describe a single Agent
Run. A caught API failure after the run has started produces a partial
trajectory with a failed terminal state.

The startup banner and `run.started.max_tokens` in the Journal record the
effective per-reply limit. ATIF exposes it as `agent.extra.max_tokens`, separately
from actual token usage. Older journals without this field still export;
their trajectories omit the unknown limit.

The path contract is:

- `--trajectory` requires a headless task and cannot be used in interactive
  mode.
- `PATH` must name a file; `-` is rejected because stdout is reserved for run
  output.
- `~` is expanded, and relative paths use the current working directory.
- The parent directory must already exist.
- The destination must not already exist, including as a symbolic link. The
  command never overwrites it.
- The file is published after the run reaches a terminal state and is created
  with owner-only permissions (`0600`). A failure before the Agent Run starts,
  such as missing credentials or invalid CLI input, creates no trajectory.

Trajectories can contain secrets and repository content. Store and share them
as sensitive data.

## Internal Event Journals

Each Agent Run automatically creates a replayable internal JSONL Event Journal
under `~/.nanoPyCodeAgent/journals/`. The directory is forced to owner-only
access (`0700`), and each journal file is `0600`. A headless task that starts
has one Agent Run; in an interactive session, each submitted user message
starts a new Agent Run and therefore a new journal.

The journal is the internal source from which an optional ATIF trajectory is
projected. It is not public run output, not an ATIF trajectory, and has no CLI
flag to redirect or disable it. Journal files are not rotated automatically.
They can contain prompts, model replies, tool arguments, tool results, and
repository content, so treat them as sensitive data.

See the [configuration reference](configuration.md) for credentials, model
selection, and endpoint settings.
