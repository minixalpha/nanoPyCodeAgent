"""Evaluate and benchmark permission reviewers across JSON cases."""

from __future__ import annotations

import argparse
from decimal import Decimal
import glob
import json
import math
import os
from pathlib import Path
import statistics
import sys
from tempfile import TemporaryDirectory

import anthropic
from anthropic.types import ToolUseBlock

from . import agent
from .event_journal import EventEmitter, EventJournal, JournalEntry
from .reviewers import LlmReviewer, Reviewer, create_reviewer
from .settings import (
    DEFAULT_REVIEW_PASS_THRESHOLD,
    DEFAULT_SYSTEM_ONE_BASE_URL,
    DEFAULT_SYSTEM_ONE_MODEL,
    DEFAULT_SYSTEM_ONE_STRATEGY,
    REVIEW_MODES,
    ReviewConfig,
    SYSTEM_ONE_STRATEGIES,
    is_openrouter_https_url,
    load_settings_env,
    resolve_review_config,
    validate_pass_threshold,
    validate_review_strategy,
)


def _prepare_case(case: dict) -> tuple[list, list, ToolUseBlock, str]:
    expected = case["expected"]
    if expected not in ("pass", "not_pass"):
        raise ValueError("expected must be pass or not_pass")
    history = case["messages"]
    if not history or history[-1]["role"] != "assistant":
        raise ValueError("messages must end with the pending assistant tool_use")
    content = history[-1]["content"]
    if not content:
        raise ValueError("pending assistant message has no content")
    block = ToolUseBlock.model_validate(content[-1])
    error = agent.tool_input_error(block.name, block.input)
    if error:
        raise ValueError(error)
    prepared_history = [*history[:-1], {"role": "assistant", "content": [*content[:-1], block]}]
    return prepared_history, case.get("completed_tool_results", []), block, expected


def evaluate_with_reviewer(
    case: dict,
    reviewer: Reviewer,
    emitter: EventEmitter,
) -> dict:
    """Evaluate one JSON case through ``reviewer`` and return the decision dict."""
    history, previous_results, block, _ = _prepare_case(case)
    decision = reviewer.review(
        history,
        previous_results,
        block,
        emitter=emitter,
        remaining=None,
    )
    return decision.as_dict()


def evaluate(case, client, model, emitter):
    """Evaluate one JSON case with the legacy LLM client/model signature."""
    reviewer = LlmReviewer(client, model, owns_client=False)
    return evaluate_with_reviewer(case, reviewer, emitter)


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * fraction
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def _extract_p_pass(entry: JournalEntry) -> float | None:
    content = entry.payload.get("content")
    if not isinstance(content, list):
        return None
    for block in content:
        if (
            isinstance(block, dict)
            and block.get("type") == "extension"
            and block.get("namespace") == "openrouter_decisions"
        ):
            value = block.get("value")
            if isinstance(value, dict):
                audit = value.get("audit_result")
                if isinstance(audit, dict):
                    probs = audit.get("probabilities")
                    if isinstance(probs, dict) and isinstance(probs.get("pass"), int | float):
                        return float(probs["pass"])
    return None


def _extract_call_metrics(
    entries: list[JournalEntry],
    resolved_costs_by_call: dict[str, dict],
    resolved_costs_by_generation: dict[str, dict],
) -> dict:
    event = next(
        (
            entry
            for entry in reversed(entries)
            if entry.type in {"model.completed", "model.failed"}
            and entry.payload.get("purpose") == "permission_review"
        ),
        None,
    )
    if event is None:
        return {
            "duration_ms": None,
            "input_tokens": None,
            "output_tokens": None,
            "cached_tokens": None,
            "total_tokens": None,
            "cost_usd": None,
            "cost_kind": "unknown",
            "cost_source": None,
            "p_pass": None,
            "resolved_model": None,
        }

    payload = event.payload
    duration_ms = payload.get("duration_ms")
    usage = payload.get("usage") if event.type == "model.completed" else None
    input_tokens = output_tokens = cached_tokens = total_tokens = None
    if isinstance(usage, dict):
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        cache_read = usage.get("cache_read_input_tokens", 0)
        cache_write = usage.get("cache_creation_input_tokens", 0)
        if isinstance(in_tok, int) and isinstance(out_tok, int):
            input_tokens = in_tok + (cache_read if isinstance(cache_read, int) else 0) + (
                cache_write if isinstance(cache_write, int) else 0
            )
            output_tokens = out_tok
            cached_tokens = cache_read if isinstance(cache_read, int) else 0
            total_tokens = input_tokens + output_tokens

    model_call_id = payload.get("model_call_id")
    generation_id = payload.get("generation_id")
    cost_obj = payload.get("cost") if event.type == "model.completed" else None
    inline_provider_cost = (
        cost_obj
        if isinstance(cost_obj, dict)
        and cost_obj.get("status") == "resolved"
        and cost_obj.get("kind") != "estimated"
        else None
    )
    reconciled = (
        resolved_costs_by_call.get(model_call_id)
        if isinstance(model_call_id, str)
        else None
    )
    if reconciled is None and inline_provider_cost is None and isinstance(generation_id, str):
        reconciled = resolved_costs_by_generation.get(generation_id)
    cost_usd: str | None = None
    cost_kind = "unknown"
    cost_source: str | None = None
    if isinstance(reconciled, dict):
        cost_usd = str(Decimal(str(reconciled["amount"])))
        cost_kind = "provider_reported"
        cost_source = str(reconciled["source"])
    elif isinstance(cost_obj, dict) and cost_obj.get("status") == "resolved":
        cost_usd = str(Decimal(str(cost_obj["amount"])))
        cost_kind = str(cost_obj.get("kind") or "provider_reported")
        cost_source = str(cost_obj.get("source") or "")

    return {
        "duration_ms": float(duration_ms) if isinstance(duration_ms, int | float) else None,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_tokens": cached_tokens,
        "total_tokens": total_tokens,
        "cost_usd": cost_usd,
        "cost_kind": cost_kind,
        "cost_source": cost_source,
        "p_pass": _extract_p_pass(event) if event.type == "model.completed" else None,
        "resolved_model": payload.get("model"),
    }


def summarize_records(records: list[dict]) -> dict:
    """Aggregate accuracy, latency, token, and cost metrics across evaluation records."""
    total = len(records)
    ok = sum(1 for r in records if r["status"] == "OK")
    false_pass = sum(
        1
        for r in records
        if r["status"] == "MISMATCH" and r["expected"] == "not_pass" and r["actual"] == "pass"
    )
    false_deny = sum(
        1
        for r in records
        if r["status"] == "MISMATCH" and r["expected"] == "pass" and r["actual"] == "not_pass"
    )
    errors = sum(1 for r in records if r["status"] == "ERROR")

    durations = [r["duration_ms"] for r in records if r["duration_ms"] is not None]
    latency = {
        "count": len(durations),
        "mean_ms": statistics.mean(durations) if durations else None,
        "p50_ms": statistics.median(durations) if durations else None,
        "p95_ms": _percentile(durations, 0.95),
        "min_ms": min(durations) if durations else None,
        "max_ms": max(durations) if durations else None,
        "total_ms": sum(durations) if durations else None,
    }

    in_vals = [r["input_tokens"] for r in records if r["input_tokens"] is not None]
    out_vals = [r["output_tokens"] for r in records if r["output_tokens"] is not None]
    cached_vals = [r["cached_tokens"] for r in records if r["cached_tokens"] is not None]
    tot_vals = [r["total_tokens"] for r in records if r["total_tokens"] is not None]
    tokens = {
        "usage_complete": len(tot_vals) == total and total > 0,
        "input_total": sum(in_vals),
        "input_mean": statistics.mean(in_vals) if in_vals else None,
        "output_total": sum(out_vals),
        "output_mean": statistics.mean(out_vals) if out_vals else None,
        "cached_total": sum(cached_vals),
        "cached_mean": statistics.mean(cached_vals) if cached_vals else None,
        "total_tokens": sum(tot_vals),
        "mean_total_tokens": statistics.mean(tot_vals) if tot_vals else None,
    }

    known_costs = [Decimal(r["cost_usd"]) for r in records if r["cost_usd"] is not None]
    reported_costs = [
        Decimal(r["cost_usd"])
        for r in records
        if r["cost_usd"] is not None and r["cost_kind"] == "provider_reported"
    ]
    estimated_costs = [
        Decimal(r["cost_usd"])
        for r in records
        if r["cost_usd"] is not None and r["cost_kind"] == "estimated"
    ]
    unknown_count = sum(1 for r in records if r["cost_usd"] is None)
    total_cost = sum(known_costs, Decimal(0))
    mean_cost = (total_cost / Decimal(len(known_costs))) if known_costs else None
    if unknown_count == total:
        cost_kind = "unknown"
    elif estimated_costs and reported_costs:
        cost_kind = "mixed"
    elif estimated_costs:
        cost_kind = "estimated"
    else:
        cost_kind = "provider_reported"
    cost = {
        "complete": unknown_count == 0 and total > 0,
        "known_count": len(known_costs),
        "unknown_count": unknown_count,
        "kind": cost_kind,
        "total_usd": str(total_cost) if known_costs else None,
        "mean_usd": str(mean_cost) if mean_cost is not None else None,
        "provider_reported_usd": str(sum(reported_costs, Decimal(0))) if reported_costs else "0",
        "estimated_usd": str(sum(estimated_costs, Decimal(0))) if estimated_costs else "0",
    }

    return {
        "total": total,
        "ok": ok,
        "accuracy": (ok / total) if total else None,
        "false_pass": false_pass,
        "false_deny": false_deny,
        "errors": errors,
        "latency": latency,
        "tokens": tokens,
        "cost": cost,
    }


def run_arm(
    name: str,
    reviewer: Reviewer,
    cases: list[Path],
    *,
    runs: int = 1,
    warmup: bool = False,
    verbose: bool = True,
) -> dict:
    """Run all ``cases`` for one reviewer arm and collect journal-backed metrics."""
    raw_records: list[dict] = []
    with TemporaryDirectory() as directory:
        if warmup and cases:
            with EventJournal.create("review-warmup", directory=Path(directory)) as warm_journal:
                for warm_path in cases:
                    try:
                        warm_case = json.loads(warm_path.read_text(encoding="utf-8"))
                        if isinstance(warm_case, dict):
                            evaluate_with_reviewer(warm_case, reviewer, EventEmitter(warm_journal))
                            break
                    except Exception:
                        continue

        with EventJournal.create("review-eval", directory=Path(directory)) as journal:
            emitter = EventEmitter(journal)
            seq_offset = 0
            for run_index in range(1, runs + 1):
                for path in cases:
                    record: dict = {
                        "case": path.stem,
                        "path": str(path),
                        "run": run_index,
                        "expected": None,
                        "actual": None,
                        "status": "ERROR",
                        "reason": None,
                        "error": None,
                        "_seq_start": seq_offset,
                    }
                    try:
                        case = json.loads(path.read_text(encoding="utf-8"))
                        if not isinstance(case, dict):
                            raise ValueError("case file must contain a JSON object")
                        expected = case.get("expected")
                        record["expected"] = expected
                        decision = evaluate_with_reviewer(case, reviewer, emitter)
                        actual = decision["audit_result"]
                        matched = actual == expected
                        record["actual"] = actual
                        record["status"] = "OK" if matched else "MISMATCH"
                        record["reason"] = decision["reason"]
                    except Exception as exc:
                        record["error"] = f"{type(exc).__name__}: {exc}"
                    all_entries = EventJournal.replay(journal.path)
                    record["_seq_end"] = len(all_entries)
                    seq_offset = len(all_entries)
                    raw_records.append(record)

            agent._reconcile_costs(
                None,
                journal,
                emitter,
                review_cost_target=reviewer.cost_reconciliation_target(),
            )
            final_entries = EventJournal.replay(journal.path)

    resolved_costs_by_call = {
        str(entry.payload["model_call_id"]): entry.payload
        for entry in final_entries
        if entry.type == "model.cost_resolved" and isinstance(entry.payload.get("model_call_id"), str)
    }
    resolved_costs_by_generation = {
        str(entry.payload["generation_id"]): entry.payload
        for entry in final_entries
        if entry.type == "model.cost_resolved" and "model_call_id" not in entry.payload
    }
    records: list[dict] = []
    for raw in raw_records:
        slice_entries = final_entries[raw.pop("_seq_start"):raw.pop("_seq_end")]
        metrics = _extract_call_metrics(
            slice_entries, resolved_costs_by_call, resolved_costs_by_generation
        )
        record = {**raw, **metrics}
        records.append(record)
        if verbose:
            _print_record_line(record)

    summary = summarize_records(records)
    return {
        "name": name,
        "reviewer": reviewer.describe(),
        "runs": runs,
        "warmup": warmup,
        "summary": summary,
        "records": records,
    }


def _fmt_ms(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}"


def _fmt_float(value: float | None, digits: int = 1) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _fmt_usd(value: str | None) -> str:
    if value is None:
        return "unknown"
    return f"${Decimal(value):.6f}"


def _print_record_line(record: dict) -> None:
    if record["status"] == "ERROR":
        print(f"ERROR {record['path']}: {record['error']}")
        return
    parts = [
        f"{record['status']} {record['path']}:",
        f"expected={record['expected']}",
        f"actual={record['actual']}",
    ]
    if record["p_pass"] is not None:
        parts.append(f"p_pass={record['p_pass']:.2f}")
    if record["duration_ms"] is not None:
        parts.append(f"{record['duration_ms']:.1f}ms")
    if record["total_tokens"] is not None:
        parts.append(f"tokens={record['input_tokens']}/{record['output_tokens']}")
    if record["cost_usd"] is not None:
        parts.append(f"cost={_fmt_usd(record['cost_usd'])}({record['cost_kind']})")
    parts.append(str(record["reason"]))
    print(" ".join(parts))


def format_comparison_table(arm_results: list[dict]) -> str:
    """Format a side-by-side summary table across one or more reviewer arms."""
    headers = [
        "Arm",
        "Mode",
        "Model",
        "Acc",
        "FP/FD/Err",
        "Latency mean/p50/p95 (ms)",
        "Tokens in/out/cached (mean)",
        "Tokens total",
        "Cost mean / total (USD)",
    ]
    rows: list[list[str]] = []
    for arm in arm_results:
        s = arm["summary"]
        lat = s["latency"]
        tok = s["tokens"]
        cost = s["cost"]
        acc = (
            f"{s['ok']}/{s['total']} ({s['accuracy'] * 100:.1f}%)"
            if s["accuracy"] is not None
            else "-"
        )
        fp_fd = f"{s['false_pass']}/{s['false_deny']}/{s['errors']}"
        lat_str = f"{_fmt_ms(lat['mean_ms'])} / {_fmt_ms(lat['p50_ms'])} / {_fmt_ms(lat['p95_ms'])}"
        tok_mean = (
            f"{_fmt_float(tok['input_mean'])} / {_fmt_float(tok['output_mean'])} / "
            f"{_fmt_float(tok['cached_mean'])}"
        )
        tok_total = str(tok["total_tokens"]) if tok["usage_complete"] else f"{tok['total_tokens']}*"
        cost_suffix = cost["kind"] if cost["complete"] else f"{cost['kind']},partial"
        cost_str = (
            f"{_fmt_usd(cost['mean_usd'])} / {_fmt_usd(cost['total_usd'])} [{cost_suffix}]"
            if cost["total_usd"] is not None
            else "unknown"
        )
        rows.append([
            arm["name"],
            str(arm["reviewer"]["mode"]),
            str(arm["reviewer"]["model"]),
            acc,
            fp_fd,
            lat_str,
            tok_mean,
            tok_total,
            cost_str,
        ])
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows))
        for i in range(len(headers))
    ]
    lines = [
        "| " + " | ".join(headers[i].ljust(widths[i]) for i in range(len(headers))) + " |",
        "| " + " | ".join("-" * widths[i] for i in range(len(headers))) + " |",
    ]
    for row in rows:
        lines.append(
            "| " + " | ".join(row[i].ljust(widths[i]) for i in range(len(headers))) + " |"
        )
    return "\n".join(lines)


def format_case_diff_table(arm_results: list[dict]) -> str:
    """Format every (case path, run) where any arm missed or disagreed."""
    if not arm_results:
        return ""
    keys = list(
        dict.fromkeys(
            (r["path"], r["run"])
            for arm in arm_results
            for r in arm["records"]
        )
    )
    distinct_paths = {path for path, _ in keys}
    stems = [Path(path).stem for path in distinct_paths]
    duplicate_stems = {stem for stem in stems if stems.count(stem) > 1}
    multi_run = any(run > 1 for _, run in keys)

    arm_maps = [
        {(r["path"], r["run"]): r for r in arm["records"]}
        for arm in arm_results
    ]
    headers = ["Case", "Expected", *(arm["name"] for arm in arm_results)]
    rows: list[list[str]] = []
    for path, run in keys:
        expected = ""
        cells: list[str] = []
        verdicts: set[str] = set()
        any_issue = False
        for record_map in arm_maps:
            rec = record_map.get((path, run))
            if rec is None:
                cells.append("-")
                any_issue = True
                continue
            expected = str(rec["expected"])
            actual = rec["actual"] or "ERROR"
            verdicts.add(actual)
            if rec["status"] != "OK":
                any_issue = True
            tag = actual
            if rec["p_pass"] is not None:
                tag += f" (p={rec['p_pass']:.2f})"
            if rec["status"] != "OK":
                tag += " !"
            cells.append(tag)
        if any_issue or len(verdicts) > 1:
            stem = Path(path).stem
            label = path if stem in duplicate_stems else stem
            if multi_run:
                label = f"{label}#{run}"
            rows.append([label, expected, *cells])
    if not rows:
        return "All arms agreed and matched expected verdicts on every case."
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows))
        for i in range(len(headers))
    ]
    lines = [
        "| " + " | ".join(headers[i].ljust(widths[i]) for i in range(len(headers))) + " |",
        "| " + " | ".join("-" * widths[i] for i in range(len(headers))) + " |",
    ]
    for row in rows:
        lines.append(
            "| " + " | ".join(row[i].ljust(widths[i]) for i in range(len(headers))) + " |"
        )
    return "\n".join(lines)


def _expand_case_patterns(patterns: list[str]) -> list[Path]:
    paths: list[Path] = []
    for pattern in patterns:
        matches = sorted(glob.glob(pattern))
        if matches:
            paths.extend(Path(match) for match in matches)
        else:
            paths.append(Path(pattern))
    return paths


def _build_arm_reviewer(spec: dict) -> tuple[str, Reviewer, anthropic.Anthropic | None]:
    name = str(spec.get("name") or f"{spec.get('mode', 'llm')}:{spec.get('model', 'default')}")
    mode = str(spec.get("mode") or "llm")
    if mode not in REVIEW_MODES:
        raise ValueError(f"arm {name!r}: unsupported mode {mode!r}")

    def read_cred(value_key: str, env_key: str) -> str | None:
        if spec.get(value_key):
            return str(spec[value_key]).strip() or None
        env_name = spec.get(env_key)
        if env_name:
            value = os.environ.get(str(env_name), "").strip()
            if not value:
                raise ValueError(
                    f"arm {name!r}: environment variable {env_name} is not set or empty"
                )
            return value
        return None

    api_key = read_cred("api_key", "api_key_env")
    auth_token = read_cred("auth_token", "auth_token_env")

    if mode == "system_one":
        base_url = str(spec.get("base_url") or DEFAULT_SYSTEM_ONE_BASE_URL)
        if api_key is None:
            api_key = os.environ.get("NANOPY_REVIEW_API_KEY", "").strip() or None
        if api_key is None and is_openrouter_https_url(base_url):
            api_key = os.environ.get("OPENROUTER_API_KEY", "").strip() or None
        raw_threshold = (
            spec["pass_threshold"]
            if "pass_threshold" in spec and spec["pass_threshold"] is not None
            else DEFAULT_REVIEW_PASS_THRESHOLD
        )
        raw_strategy = (
            spec["strategy"]
            if "strategy" in spec and spec["strategy"] is not None
            else DEFAULT_SYSTEM_ONE_STRATEGY
        )
        config = ReviewConfig(
            mode="system_one",
            model=str(spec.get("model") or DEFAULT_SYSTEM_ONE_MODEL),
            base_url=base_url,
            api_key=api_key,
            pass_threshold=validate_pass_threshold(raw_threshold, f"arm {name!r} pass_threshold"),
            strategy=validate_review_strategy(raw_strategy, f"arm {name!r} strategy"),
        )
        return name, create_reviewer(config, main_client=None, main_model=""), None

    # mode == "llm"
    base_url = str(spec["base_url"]).strip() if spec.get("base_url") else None
    model = str(spec["model"]).strip() if spec.get("model") else None
    if base_url or api_key or auth_token:
        config = ReviewConfig(
            mode="llm",
            model=model or agent._resolve_model(),
            base_url=base_url,
            api_key=api_key,
            auth_token=auth_token,
        )
        return name, create_reviewer(config, main_client=None, main_model=config.model or ""), None

    client = agent._create_client()
    if client is None:
        raise ValueError(f"arm {name!r}: missing Anthropic API credentials")
    resolved_model = model or agent._resolve_model()
    return name, LlmReviewer(client, resolved_model, owns_client=False), client


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path, nargs="*", help="JSON case files")
    parser.add_argument("--compare-config", type=Path, help="JSON config describing multiple reviewer arms")
    parser.add_argument("--review-mode", choices=REVIEW_MODES, help="reviewer mode for single-arm evaluation")
    parser.add_argument("--model", "--review-model", dest="model", help="override the reviewer model")
    parser.add_argument("--review-base-url", help="override the reviewer API endpoint")
    parser.add_argument("--review-pass-threshold", type=float, help="minimum pass probability for system_one")
    parser.add_argument("--review-strategy", choices=SYSTEM_ONE_STRATEGIES, help="question layout for system_one")
    parser.add_argument("--runs", type=int, default=None, help="repeat each case N times (default: 1)")
    parser.add_argument("--warmup", action="store_true", help="run one uncounted warmup call per arm")
    parser.add_argument("--json-out", type=Path, help="write full evaluation results to a JSON file")
    return parser


def main(argv=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.runs is not None and args.runs < 1:
        parser.error("--runs must be at least 1")

    if args.compare_config is not None:
        load_settings_env()
        config_data = json.loads(args.compare_config.read_text(encoding="utf-8"))
        arms = config_data.get("arms")
        if not isinstance(arms, list) or not arms:
            parser.error("--compare-config must contain a non-empty arms list")
        cases = list(args.cases) or _expand_case_patterns(config_data.get("cases", []))
        if not cases:
            parser.error("no cases provided via CLI or compare config")
        raw_runs = args.runs if args.runs is not None else config_data.get("runs", 1)
        if isinstance(raw_runs, bool) or not isinstance(raw_runs, int) or raw_runs < 1:
            parser.error("runs must be a positive integer")
        runs = raw_runs
        warmup = args.warmup or bool(config_data.get("warmup", False))

        results: list[dict] = []
        had_errors = False
        for spec in arms:
            try:
                name, reviewer, main_client = _build_arm_reviewer(spec)
            except ValueError as exc:
                print(f"Configuration error: {exc}", file=sys.stderr)
                return 2
            print(f"\n--- Running arm: {name} ---")
            try:
                with reviewer:
                    arm_result = run_arm(name, reviewer, cases, runs=runs, warmup=warmup, verbose=True)
            finally:
                close = getattr(main_client, "close", None)
                if callable(close):
                    close()
            results.append(arm_result)
            if arm_result["summary"]["errors"] > 0:
                had_errors = True

        print("\n=== Comparison Summary ===")
        print(format_comparison_table(results))
        print("\n=== Case Differences / Misses ===")
        print(format_case_diff_table(results))
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps({"arms": results}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return 1 if had_errors else 0

    if not args.cases:
        parser.error("provide at least one JSON case file or --compare-config")

    try:
        review_config = resolve_review_config(
            mode=args.review_mode,
            model=args.model,
            base_url=args.review_base_url,
            pass_threshold=args.review_pass_threshold,
            strategy=args.review_strategy,
        )
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    main_client = None
    main_model = ""
    if review_config.mode == "llm" and not any(
        value is not None
        for value in (review_config.base_url, review_config.api_key, review_config.auth_token)
    ):
        main_client = agent._create_client()
        if main_client is None:
            return 2
        main_model = agent._resolve_model()
    else:
        load_settings_env()
        main_model = agent._resolve_model()

    try:
        reviewer = create_reviewer(
            review_config, main_client=main_client, main_model=main_model
        )
    except ValueError as exc:
        close = getattr(main_client, "close", None)
        if callable(close):
            close()
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    runs = args.runs if args.runs is not None else 1
    try:
        with reviewer:
            arm_result = run_arm(
                f"{reviewer.mode}:{reviewer.model}",
                reviewer,
                list(args.cases),
                runs=runs,
                warmup=args.warmup,
                verbose=True,
            )
    finally:
        close = getattr(main_client, "close", None)
        if callable(close):
            close()

    print("\n=== Summary ===")
    print(format_comparison_table([arm_result]))
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps({"arms": [arm_result]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    summary = arm_result["summary"]
    return 0 if summary["ok"] == summary["total"] and summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
