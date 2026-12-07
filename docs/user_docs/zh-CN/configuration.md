# 配置参考

[English](../en/configuration.md) | [简体中文](configuration.md) |
[用户文档](../README.md)

nanoPyCodeAgent 从进程环境中读取凭据、API endpoint 和模型。可选的用户级 settings
文件可以填补环境中缺失的值。

## 配置来源与优先级

优先级从高到低为:

1. nanoPyCodeAgent 进程中已经存在的环境变量。
2. `~/.nanoPyCodeAgent/settings.json` 的 `env` 对象。
3. 有内置默认值的设置使用其默认值。

Settings 文件只会填补环境中完全没有设置的键,绝不会替换已经存在的键。
nanoPyCodeAgent 不加载项目 `.env` 文件,也没有项目级 settings 文件。主模型的凭据、
endpoint 和模型通过环境变量或 settings 文件配置;权限审核后端支持通过
`settings.json`、环境变量与 CLI 参数覆盖(见[权限审核后端](#权限审核后端))。

Settings 文件在 Anthropic client 创建和模型选择之前加载,所以交互模式与 headless
模式遵循同一套优先级。

单次回复的生成上限还支持 `--max-tokens N`。此设置的优先级为
**CLI > 环境变量 > 配置文件 > 32768**。启动时解析一次,本次调用中的每次模型回复
都使用同一上限。权限审核使用独立的固定输出上限，见下文。

## 权限模式

在 `~/.nanoPyCodeAgent/settings.json` 顶层设置 `permission_mode`，不要放入 `env`。
默认值为 `auto`，另一个可选值为 `full`，其他值会导致启动失败。没有 CLI 或环境变量
覆盖入口。该值在本次调用期间固定，包括交互模式下的所有对话轮次；运行时修改文件，
只影响下一次启动。

- `auto`：每个参数有效的工具调用，都通过配置的权限审核后端发起独立请求审核（默认
  使用 `llm` 模式复用主模型与 endpoint，不提供工具；也可切换为 `system_one` 决策
  模型）。`pass` 允许执行；`not_pass` 不执行，并将拒绝结果及原因返回主模型。审核
  技术异常在交互模式请求单次人工批准，仅 `y` 或 `yes` 表示批准；headless 模式不读取
  输入、不执行工具，而是返回错误。
- `full`：一般调用跳过模型审核，适用于希望在选定环境中不限制工具执行的情况。

两种模式都会校验参数，并阻止部分字面量形式的极端风险操作，例如根目录删除或原始
磁盘破坏。有限的命令检查不能分析任意脚本或其他语言中的等价操作。两种模式均不提供
沙箱，也不保证安全。

审核会增加模型用量和延迟。每次审核请求超时为 60 秒，且不超过任务剩余时间（`llm`
模式同时有 2048 tokens 输出上限并沿用 SDK 自带重试）。审核不消耗 `--max-turns`，
但耗时计入 `--time-budget-seconds`，用量和费用也记录在 journal 和 trajectory 中。
任务总时间耗尽时直接结束，不转人工。

## 权限审核后端

在 `auto` 模式下，nanoPyCodeAgent 支持两种权限审核后端：

- `llm`（默认）：调用 Anthropic-compatible Messages 模型，使用审核提示词与 JSON 契约。
  默认复用主模型、主 endpoint 和主凭据，也可单独指定模型或供应商。
- `system_one`：通过 OpenRouter Decisions API 调用 System One 决策模型（默认
  `typesafe/jev-1.14`，地址 `https://openrouter.ai/api/alpha/decisions`），使用结构化
  `choice` 问题和可配置放行阈值 `pass_threshold`（默认 `0.5`）。

可在 `~/.nanoPyCodeAgent/settings.json` 顶层的 `permission_review` 对象中设置默认值，
并支持环境变量和 CLI 覆盖。优先级为 **CLI > 环境变量 > 配置文件 > 默认值**：

| 配置项 | 环境变量 | CLI 选项 | 默认值 |
| --- | --- | --- | --- |
| `mode` | `NANOPY_REVIEW_MODE` | `--review-mode` | `llm` |
| `model` | `NANOPY_REVIEW_MODEL` | `--review-model` | `llm`：主模型；`system_one`：`typesafe/jev-1.14` |
| `base_url` | `NANOPY_REVIEW_BASE_URL` | `--review-base-url` | `llm`：主 endpoint；`system_one`：`https://openrouter.ai/api/alpha/decisions` |
| `pass_threshold` | `NANOPY_REVIEW_PASS_THRESHOLD` | `--review-pass-threshold` | `0.5`（`(0, 1]` 区间数值，用于 `system_one`） |
| `strategy` | `NANOPY_REVIEW_STRATEGY` | `--review-strategy` | `two_question`（`two_question` / `multiclass` / `binary`） |
| `api_key` / `auth_token` | `NANOPY_REVIEW_API_KEY` / `NANOPY_REVIEW_AUTH_TOKEN`（`system_one` 指向 `https://openrouter.ai` 且未单独配置密钥时回退读取 `OPENROUTER_API_KEY`） | 无 | `llm` 未单独配置端点/凭据时复用主 client |

跨供应商示例（主模型使用 DeepSeek 官方 `deepseek-flash`，审核使用 OpenRouter
`typesafe/jev-1.14`）：

```json
{
  "permission_mode": "auto",
  "permission_review": {
    "mode": "system_one",
    "model": "typesafe/jev-1.14",
    "base_url": "https://openrouter.ai/api/alpha/decisions",
    "api_key": "",
    "pass_threshold": 0.5,
    "strategy": "two_question"
  },
  "env": {
    "ANTHROPIC_API_KEY": "your-deepseek-key",
    "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
    "ANTHROPIC_MODEL": "deepseek-flash"
  }
}
```

在 `auto` 模式下，缺少审核凭据会在任意模型调用前报错并以状态 `1` 退出；
`permission_review` 中出现未知字段或非法值会直接阻止启动。

## 支持的设置

| 变量 | 是否必需 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `ANTHROPIC_API_KEY` | 两种凭据至少提供一种 | 无 | Anthropic API key,或兼容的第三方服务接受的 API key。 |
| `ANTHROPIC_AUTH_TOKEN` | 两种凭据至少提供一种 | 无 | 需要以 `Authorization: Bearer` 认证的服务所使用的 bearer token,例如 OpenRouter 的 Anthropic-compatible endpoint。 |
| `ANTHROPIC_BASE_URL` | 否 | `https://api.anthropic.com` | Anthropic SDK 使用的 base URL。兼容的 proxy 或第三方 endpoint 需要设置此项;使用官方 API 时保持未设置。 |
| `ANTHROPIC_MODEL` | 否 | `claude-sonnet-4-6` | 每次 Messages API 调用所使用的模型。 |
| `ANTHROPIC_MAX_TOKENS` | 否 | `32768` | 控制每次模型回复生成 token 数的正整数,可由 `--max-tokens` 覆盖。 |

`ANTHROPIC_API_KEY` 与 `ANTHROPIC_AUTH_TOKEN` 中至少要有一个提供可用凭据。两者都
不可用时,命令会在 stderr 报告缺少凭据,并在 Agent Run 启动前以状态 `1` 退出。

Settings 文件 loader 接受名称以 `ANTHROPIC_` 开头的任何键。上面的五个变量是
nanoPyCodeAgent 的配置契约;其他变量是否生效由安装的 Anthropic Python SDK 决定,
并可能随着该依赖变化。

## 环境变量

请在启动 agent 的 shell 中设置变量。使用官方 Anthropic API 时,最小配置如下:

```bash
export ANTHROPIC_API_KEY="your-api-key"
nanoPyCodeAgent
```

使用 Anthropic-compatible 服务时,请设置该服务要求的凭据形式、base URL 和它提供的
模型。例如:

```bash
export ANTHROPIC_AUTH_TOKEN="your-token"
export ANTHROPIC_BASE_URL="https://example.com/anthropic"
export ANTHROPIC_MODEL="provider/model-name"
nanoPyCodeAgent -p "run the test suite"
```

环境变量按照操作系统的一般规则继承。Agent 不会持久化这些变量。

## Settings 文件

可选 settings 文件使用固定的用户级路径:

```text
~/.nanoPyCodeAgent/settings.json
```

它必须是顶层为对象的 UTF-8 JSON。配置值放在 `env` 对象中;如果提供 `env`,它也
必须是对象。其结构与 [Claude Code settings](https://code.claude.com/docs/en/settings)
的 `env` 字段一致:

```json
{
  "permission_mode": "auto",
  "env": {
    "ANTHROPIC_API_KEY": "",
    "ANTHROPIC_AUTH_TOKEN": "",
    "ANTHROPIC_BASE_URL": "",
    "ANTHROPIC_MODEL": "",
    "ANTHROPIC_MAX_TOKENS": ""
  }
}
```

这些空字符串是占位符。请替换需要使用的值,其余项可以留空或删除。例如:

```json
{
  "env": {
    "ANTHROPIC_AUTH_TOKEN": "your-token",
    "ANTHROPIC_BASE_URL": "https://example.com/anthropic",
    "ANTHROPIC_MODEL": "provider/model-name",
    "ANTHROPIC_MAX_TOKENS": "32768"
  }
}
```

Settings 文件遵循以下规则:

- 文件不存在是正常情况,会被静默忽略。
- 缺少 `env` 字段时不会提供环境变量值。`permission_mode` 单独读取，其他顶层字段会被忽略。
- 只有以 `ANTHROPIC_` 开头的键符合条件,其他环境变量键会被忽略。
- 值必须是字符串,非字符串值会被忽略。
- Settings 文件中的值会去除首尾空白;空值与纯空白值会被忽略。
- 文件不可读、不是有效 UTF-8 或 JSON、顶层不是对象,或者 `env` 不是对象,都属于
  配置错误,会让启动过程因异常而停止。

Loader 不会强制文件权限。这个文件可能包含凭据,请将访问限制在当前用户,例如:

```bash
chmod 600 ~/.nanoPyCodeAgent/settings.json
```

## 空值与优先级

对于环境变量,“未设置”和“设置为空字符串”并不相同。Settings loader 根据键是否存在
来决定优先级:

| 环境状态 | Settings 文件中的值 | 结果 |
| --- | --- | --- |
| 键未设置 | 非空字符串 | 加载去除首尾空白后的 settings 文件值。 |
| 键未设置 | 空值、纯空白值或非字符串值 | 忽略该条目;如有内置默认值,可以继续使用默认值。 |
| 键存在且非空 | 任意值 | 环境变量胜出。 |
| 键存在但为空或纯空白 | 任意值 | 这个环境变量键仍会阻止 settings 文件值回填。 |

`ANTHROPIC_MODEL` 的最终环境值为空或纯空白时,会回退到
`claude-sonnet-4-6`。为空的 credential 或 base-URL 环境变量没有这种回退,可能导致
认证或请求失败。如果希望由 settings 文件提供值,请先 unset 空环境变量:

```bash
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL ANTHROPIC_MODEL
```

`ANTHROPIC_MAX_TOKENS` 的最终环境值为空、非整数、零或负数时,会在任何模型请求前
报用法错误并以状态 `2` 退出。有效的 CLI 覆盖值优先于环境中的非法预算值。
配置文件仍遵循上述字符串与占位符规则;预算应写成 `"32768"`,而不是 JSON 数字。

## 优先级示例

假设文件内容如下:

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://settings.example/v1",
    "ANTHROPIC_MODEL": "settings-model"
  }
}
```

同时环境中设置了:

```bash
export ANTHROPIC_MODEL="environment-model"
```

本次 run 会使用 `environment-model` 和 `https://settings.example/v1`:环境变量保留
model,settings 文件填补原本未设置的 base URL。

命令模式、选项、输出和退出状态请参阅 [CLI 参考](cli_reference.md)。
