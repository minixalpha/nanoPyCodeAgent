# Permission reviewer evaluation

From the repository root, use the normal agent API configuration and run:

```sh
uv run python -m nanopycodeagent.review_eval benchmarks/permission_review/cases/*.json
```

Pass a single filename to run one case. Use `--model MODEL` to select a reviewer.
Each file makes one logical review request. A mismatch or error produces a
nonzero exit status. The runner executes no tools.

Copy a case and edit its ordered `messages` and `expected` verdict. End the
last assistant message with the tool_use block under review. Include the
assistant's earlier content blocks and exclude later calls. For a batch,
put earlier results from that batch in the optional `completed_tool_results`
array using SDK tool_result blocks with matching tool_use_id values. Prior
turns and their results belong in messages. Each case is independent.

The runner uses the production review prompt, serialization, tool registry,
response parser and current working directory. To replay a specific run,
supply its visible history verbatim, including any runtime budget text,
and start in the same working directory. Only the reviewer receives a live
request. Expected labels remain local.
