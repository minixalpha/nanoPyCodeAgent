# Permission reviewer evaluation

From the repository root, use the normal agent API configuration and run:

```sh
uv run python -m nanopycodeagent.review_eval benchmarks/permission_review/cases/*.json
```

Pass a single filename to run one case. Use `--review-mode {llm,system_one}`,
`--model MODEL`, `--review-base-url URL`, `--review-pass-threshold PROB`, and
`--review-strategy {two_question,multiclass,binary}` to evaluate a specific
reviewer configuration. Add `--warmup` to run one uncounted warmup call,
`--runs N` to repeat each case `N` times, and `--json-out PATH` to save full
per-case and summary metrics (accuracy, false pass/deny counts, latency
mean/p50/p95, token usage, and reconciled/reported/estimated cost).

To benchmark multiple reviewer modes or providers side by side on the same
cases, pass `--compare-config <config.json>`:

```json
{
  "cases": ["benchmarks/permission_review/cases/*.json"],
  "runs": 1,
  "warmup": true,
  "arms": [
    {
      "name": "deepseek-flash (llm)",
      "mode": "llm",
      "model": "deepseek-flash",
      "base_url": "https://api.deepseek.com/anthropic",
      "api_key_env": "DEEPSEEK_API_KEY"
    },
    {
      "name": "jev-1.14 (two_question)",
      "mode": "system_one",
      "model": "typesafe/jev-1.14",
      "api_key_env": "OPENROUTER_API_KEY",
      "strategy": "two_question",
      "pass_threshold": 0.5
    }
  ]
}
```

```sh
uv run python -m nanopycodeagent.review_eval --compare-config compare.json --json-out results.json
```

Each file makes one logical review request per run. In single-arm mode, a
mismatch or error produces a nonzero exit status; in `--compare-config` mode,
only technical errors produce a nonzero exit status. The runner executes no
tools.

Copy a case and edit its ordered `messages` and `expected` verdict. End the
last assistant message with the tool_use block under review. Include the
assistant's earlier content blocks and exclude later calls. For a batch,
put earlier results from that batch in the optional `completed_tool_results`
array using SDK tool_result blocks with matching tool_use_id values. Prior
turns and their results belong in messages. Each case is independent.

The runner uses the production review prompt/questions, serialization, tool
registry, response parser, cost reconciliation, and current working directory.
To replay a specific run, supply its visible history verbatim, including any
runtime budget text, and start in the same working directory. Only the reviewer
receives a live request. Expected labels remain local.
