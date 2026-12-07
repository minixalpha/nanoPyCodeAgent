"""Project one Event Journal into an ATIF-v1.7 trajectory."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from .event_journal import (
    SUPPORTED_SCHEMA_VERSIONS,
    JsonObject,
    JsonValue,
    JournalEntry,
)

ATIF_SCHEMA_VERSION = "ATIF-v1.7"


class AtifProjectionError(ValueError):
    """The Event Journal cannot be represented as a complete ATIF document."""


def _timestamp(entry: JournalEntry) -> tuple[str, str]:
    source_timestamp = entry.payload.get("source_timestamp")
    if isinstance(source_timestamp, str):
        return source_timestamp, "source_timestamp"
    return entry.recorded_at, "recorded_at"


def _journal_truncation(
    entry: JournalEntry,
    *path_prefixes: str,
) -> JsonObject | None:
    """Return truncation facts relevant to fields projected from ``entry``."""
    if entry.truncation is None:
        return None
    fields = entry.truncation["fields"]
    assert isinstance(fields, list)
    if path_prefixes:
        fields = [
            field
            for field in fields
            if isinstance(field, dict)
            and isinstance(field.get("path"), str)
            and any(
                field["path"] == prefix
                or str(field["path"]).startswith(f"{prefix}/")
                for prefix in path_prefixes
            )
        ]
    if not fields:
        return None
    return {"fields": fields}


def _add_journal_truncation(
    extra: JsonObject,
    entry: JournalEntry,
    *path_prefixes: str,
) -> None:
    truncation = _journal_truncation(entry, *path_prefixes)
    if truncation is not None:
        extra["journal_truncation"] = truncation


def _message(content: JsonValue) -> str | list[JsonObject]:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise AtifProjectionError("ATIF message content must be text or content parts")

    text_parts = [
        {"type": "text", "text": block["text"]}
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]
    if not text_parts:
        return ""
    if len(text_parts) == 1:
        text = text_parts[0]["text"]
        assert isinstance(text, str)
        return text
    return text_parts


def _metrics(usage: JsonObject | None) -> JsonObject | None:
    if usage is None:
        return None
    input_tokens = usage["input_tokens"]
    output_tokens = usage["output_tokens"]
    cache_read = usage.get("cache_read_input_tokens", 0)
    cache_creation = usage.get("cache_creation_input_tokens", 0)
    assert isinstance(input_tokens, int)
    assert isinstance(output_tokens, int)
    assert isinstance(cache_read, int)
    assert isinstance(cache_creation, int)

    metrics: JsonObject = {
        "prompt_tokens": input_tokens + cache_read + cache_creation,
        "completion_tokens": output_tokens,
        "cached_tokens": cache_read,
    }
    metrics_extra: JsonObject = {}
    if "cache_creation_input_tokens" in usage:
        metrics_extra["cache_creation_input_tokens"] = cache_creation
    provider_usage = {
        key: value
        for key, value in usage.items()
        if key
        not in {
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        }
    }
    if provider_usage:
        metrics_extra["provider_usage"] = provider_usage
    if metrics_extra:
        metrics["extra"] = metrics_extra
    return metrics


def _step_extra(
    entry: JournalEntry,
    started: JournalEntry | None,
) -> JsonObject:
    payload = entry.payload
    _, timestamp_source = _timestamp(entry)
    extra: JsonObject = {
        "model_call_id": payload["model_call_id"],
        "message_id": payload["message_id"],
        "provider_response_id": payload["provider_response_id"],
        "generation_id": payload["generation_id"],
        "stop_reason": payload["stop_reason"],
        "duration_ms": payload["duration_ms"],
    }
    for field in ("purpose", "reviewed_tool_call_id", "reviewer_mode", "reviewer_strategy"):
        if field in payload:
            extra[field] = payload[field]
    content = payload["content"]
    assert isinstance(content, list)
    content_extensions = [
        block
        for block in content
        if isinstance(block, dict) and block.get("type") == "extension"
    ]
    if content_extensions:
        extra["content_extensions"] = content_extensions
    if started is not None:
        started_at, started_source = _timestamp(started)
        extra["started_at"] = started_at
        extra["started_at_source"] = started_source
    extra["timestamp_source"] = timestamp_source
    _add_journal_truncation(extra, entry, "/content")
    return extra


def _tool_calls_and_observation(
    entry: JournalEntry,
    tool_starts: dict[str, JournalEntry],
    tool_completions: dict[str, JournalEntry],
) -> tuple[list[JsonObject], JsonObject | None]:
    model_call_id = entry.payload["model_call_id"]
    native_tool_calls = entry.payload["tool_calls"]
    assert isinstance(model_call_id, str)
    assert isinstance(native_tool_calls, list)
    tool_calls: list[JsonObject] = []
    results: list[JsonObject] = []
    for tool_call_index, native_tool_call in enumerate(native_tool_calls):
        assert isinstance(native_tool_call, dict)
        tool_call_id = native_tool_call["tool_call_id"]
        assert isinstance(tool_call_id, str)
        tool_call: JsonObject = {
            "tool_call_id": tool_call_id,
            "function_name": native_tool_call["tool_name"],
            "arguments": native_tool_call["input"],
        }
        started = tool_starts.get(tool_call_id)
        if started is not None and started.payload.get("model_call_id") in {
            None,
            model_call_id,
        }:
            started_at, timestamp_source = _timestamp(started)
            tool_call["extra"] = {
                "started_at": started_at,
                "timestamp_source": timestamp_source,
            }
        tool_call_extra = tool_call.setdefault("extra", {})
        assert isinstance(tool_call_extra, dict)
        for field in ("input_error", "input_json", "raw_input"):
            if field in native_tool_call:
                tool_call_extra[field] = native_tool_call[field]
        _add_journal_truncation(
            tool_call_extra,
            entry,
            f"/tool_calls/{tool_call_index}",
        )
        if not tool_call_extra:
            tool_call.pop("extra")
        tool_calls.append(tool_call)

        completed = tool_completions.get(tool_call_id)
        if completed is None or completed.payload.get("model_call_id") not in {
            None,
            model_call_id,
        }:
            continue
        completed_at, timestamp_source = _timestamp(completed)
        completed_payload = completed.payload
        result_extra: JsonObject = {
            "is_error": completed_payload["is_error"],
            "duration_ms": completed_payload["duration_ms"],
            "timestamp": completed_at,
            "timestamp_source": timestamp_source,
        }
        if "error" in completed_payload:
            result_extra["error"] = completed_payload["error"]
        if "permission" in completed_payload:
            result_extra["permission"] = completed_payload["permission"]
        _add_journal_truncation(result_extra, completed)
        results.append(
            {
                "source_call_id": tool_call_id,
                "content": completed_payload["result"],
                "extra": result_extra,
            }
        )
    observation: JsonObject | None = {"results": results} if results else None
    return tool_calls, observation


def project_atif(entries: Sequence[JournalEntry]) -> JsonObject:
    """Fold a complete headless Event Journal into one ATIF-v1.7 document."""
    if not entries:
        raise AtifProjectionError("cannot project an empty Event Journal")
    if any(
        entry.schema_version not in SUPPORTED_SCHEMA_VERSIONS for entry in entries
    ):
        raise AtifProjectionError("unsupported Event Journal schema")
    run_ids = {entry.run_id for entry in entries}
    if len(run_ids) != 1:
        raise AtifProjectionError("Event Journal contains more than one run")
    if entries[0].type != "run.started":
        raise AtifProjectionError("Event Journal must start with run.started")

    started_run = entries[0]
    run_payload = started_run.payload
    if run_payload["mode"] != "headless":
        raise AtifProjectionError("ATIF projection supports headless runs only")
    producer = run_payload["producer"]
    assert isinstance(producer, dict)

    steps: list[JsonObject] = []
    model_starts: dict[str, JournalEntry] = {}
    model_deltas: dict[str, list[JournalEntry]] = {}
    completed_model_calls: set[str] = set()
    tool_starts = {
        str(entry.payload["tool_call_id"]): entry
        for entry in entries
        if entry.type == "tool.started"
    }
    tool_completions = {
        str(entry.payload["tool_call_id"]): entry
        for entry in entries
        if entry.type == "tool.completed"
    }
    resolved_costs_by_call = {
        str(entry.payload["model_call_id"]): entry.payload
        for entry in entries
        if entry.type == "model.cost_resolved" and isinstance(entry.payload.get("model_call_id"), str)
    }
    resolved_costs_by_generation = {
        str(entry.payload["generation_id"]): entry.payload
        for entry in entries
        if entry.type == "model.cost_resolved" and "model_call_id" not in entry.payload
    }
    cost_states: list[tuple[str | None, Decimal | None]] = []
    estimated_costs: list[Decimal] = []
    terminal: JournalEntry | None = None
    for entry in entries[1:]:
        payload = entry.payload
        if entry.type in {"user.message", "input.injected"}:
            timestamp, timestamp_source = _timestamp(entry)
            extra: JsonObject = {"timestamp_source": timestamp_source}
            if entry.type == "input.injected":
                extra.update({
                    "injected": True,
                    "model_call_id": payload["model_call_id"],
                    "reason": payload["reason"],
                })
            else:
                extra["message_id"] = payload["message_id"]
            _add_journal_truncation(extra, entry, "/content")
            steps.append(
                {
                    "step_id": len(steps) + 1,
                    "timestamp": timestamp,
                    "source": "user",
                    "message": _message(payload["content"]),
                    "extra": extra,
                }
            )
        elif entry.type == "model.started":
            model_call_id = payload["model_call_id"]
            assert isinstance(model_call_id, str)
            model_starts[model_call_id] = entry
        elif entry.type == "model.output_delta":
            model_call_id = payload["model_call_id"]
            assert isinstance(model_call_id, str)
            model_deltas.setdefault(model_call_id, []).append(entry)
        elif entry.type == "model.failed":
            model_call_id = str(payload["model_call_id"])
            started = model_starts[model_call_id]
            completed_model_calls.add(model_call_id)
            timestamp, timestamp_source = _timestamp(entry)
            started_at, started_at_source = _timestamp(started)
            deltas = model_deltas.get(model_call_id, [])
            extra: JsonObject = {
                **payload,
                "incomplete": True,
                "started_at": started_at,
                "started_at_source": started_at_source,
                "timestamp_source": timestamp_source,
            }
            _add_journal_truncation(extra, entry)
            truncated_deltas = [
                {"journal_seq": delta.seq, "truncation": delta.truncation}
                for delta in deltas if delta.truncation is not None
            ]
            if truncated_deltas:
                extra["journal_truncations"] = truncated_deltas
            step: JsonObject = {
                "step_id": len(steps) + 1,
                "timestamp": timestamp,
                "source": "agent",
                "model_name": started.payload["model"],
                "message": "".join(str(delta.payload["delta"]) for delta in deltas),
                "llm_call_count": 1,
                "extra": extra,
            }
            generation_id = payload["generation_id"]
            assert generation_id is None or isinstance(generation_id, str)
            resolved_cost = resolved_costs_by_call.get(model_call_id) or (
                resolved_costs_by_generation.get(generation_id)
                if generation_id is not None
                else None
            )
            amount = None
            if resolved_cost is not None:
                amount = Decimal(str(resolved_cost["amount"]))
                step["metrics"] = {
                    "cost_usd": float(amount),
                    "extra": {
                        "cost_source": resolved_cost["source"],
                        "generation_id": generation_id,
                    },
                }
            # An interrupted generation may still be billed. Its missing usage
            # and unresolved cost must survive a successful retry.
            cost_states.append((generation_id, amount))
            steps.append(step)
        elif entry.type == "model.completed":
            model_call_id = payload["model_call_id"]
            assert isinstance(model_call_id, str)
            completed_model_calls.add(model_call_id)
            timestamp, _ = _timestamp(entry)
            usage = payload["usage"]
            assert usage is None or isinstance(usage, dict)
            step: JsonObject = {
                "step_id": len(steps) + 1,
                "timestamp": timestamp,
                "source": "agent",
                "model_name": payload["model"],
                "message": _message(payload["content"]),
                "llm_call_count": 1,
                "extra": _step_extra(entry, model_starts.get(model_call_id)),
            }
            metrics = _metrics(usage)
            generation_id = payload["generation_id"]
            assert generation_id is None or isinstance(generation_id, str)
            cost = payload.get("cost")
            inline_provider_cost = (
                cost
                if isinstance(cost, dict)
                and cost.get("status") == "resolved"
                and cost.get("kind") != "estimated"
                else None
            )
            resolved_cost = (
                resolved_costs_by_call.get(model_call_id)
                or inline_provider_cost
                or (
                    resolved_costs_by_generation.get(generation_id)
                    if generation_id is not None
                    else None
                )
            )
            if (
                resolved_cost is None
                and isinstance(cost, dict)
                and cost.get("status") == "resolved"
            ):
                resolved_cost = cost
            amount: Decimal | None = None
            if isinstance(resolved_cost, dict):
                amount = Decimal(str(resolved_cost["amount"]))
                if metrics is None:
                    metrics = {}
                metrics["cost_usd"] = float(amount)
                metrics_extra = metrics.setdefault("extra", {})
                assert isinstance(metrics_extra, dict)
                metrics_extra["cost_source"] = resolved_cost["source"]
                if "kind" in resolved_cost:
                    metrics_extra["cost_kind"] = resolved_cost["kind"]
                if resolved_cost.get("kind") == "estimated":
                    estimated_costs.append(amount)
                if generation_id is not None:
                    metrics_extra["generation_id"] = generation_id
            if isinstance(cost, dict) or resolved_cost is not None:
                cost_states.append((generation_id, amount))
            if metrics is not None:
                step["metrics"] = metrics
            tool_calls, observation = _tool_calls_and_observation(
                entry,
                tool_starts,
                tool_completions,
            )
            if tool_calls:
                step["tool_calls"] = tool_calls
            if observation is not None:
                step["observation"] = observation
            steps.append(step)
        elif entry.type in {"run.completed", "run.failed"}:
            terminal = entry

    for model_call_id, started in model_starts.items():
        if model_call_id in completed_model_calls:
            continue
        deltas = model_deltas.get(model_call_id, [])
        timestamp_entry = deltas[-1] if deltas else started
        timestamp, timestamp_source = _timestamp(timestamp_entry)
        started_at, started_at_source = _timestamp(started)
        extra: JsonObject = {
            "model_call_id": model_call_id,
            "incomplete": True,
            "started_at": started_at,
            "started_at_source": started_at_source,
            "timestamp_source": timestamp_source,
        }
        truncated_deltas = [
            {
                "journal_seq": delta.seq,
                "truncation": delta.truncation,
            }
            for delta in deltas
            if delta.truncation is not None
        ]
        if truncated_deltas:
            extra["journal_truncations"] = truncated_deltas
        steps.append(
            {
                "step_id": len(steps) + 1,
                "timestamp": timestamp,
                "source": "agent",
                "model_name": started.payload["model"],
                "message": "".join(str(delta.payload["delta"]) for delta in deltas),
                "llm_call_count": 1,
                "extra": extra,
            }
        )

    if not steps:
        raise AtifProjectionError("ATIF trajectory requires at least one step")
    if terminal is None:
        raise AtifProjectionError("Event Journal has no terminal event")

    terminal_timestamp, terminal_timestamp_source = _timestamp(terminal)
    terminal_payload = terminal.payload
    terminal_data: JsonObject = {
        "status": "completed" if terminal.type == "run.completed" else "failed",
        "duration_ms": terminal_payload["duration_ms"],
        "timestamp": terminal_timestamp,
        "timestamp_source": terminal_timestamp_source,
    }
    if terminal.type == "run.completed":
        terminal_data["outcome"] = terminal_payload["outcome"]
    else:
        terminal_data["error_type"] = terminal_payload["error_type"]
        terminal_data["message"] = terminal_payload["message"]
    cost_reconciliation = terminal_payload.get("cost_reconciliation")
    if isinstance(cost_reconciliation, list):
        terminal_data["cost_reconciliation"] = cost_reconciliation
    _add_journal_truncation(terminal_data, terminal)

    trajectory: JsonObject = {
        "schema_version": ATIF_SCHEMA_VERSION,
        "session_id": entries[0].run_id,
        "trajectory_id": entries[0].run_id,
        "agent": {
            "name": producer["name"],
            "version": producer["version"],
            "model_name": run_payload["model"],
            "extra": {
                "mode": run_payload["mode"],
                "max_turns": run_payload["max_turns"],
                **(
                    {"max_tokens": run_payload["max_tokens"]}
                    if "max_tokens" in run_payload
                    else {}
                ),
                **(
                    {"time_budget_seconds": run_payload["time_budget_seconds"]}
                    if "time_budget_seconds" in run_payload
                    else {}
                ),
                **(
                    {"permission_mode": run_payload["permission_mode"]}
                    if "permission_mode" in run_payload
                    else {}
                ),
                **(
                    {"permission_review": run_payload["permission_review"]}
                    if "permission_review" in run_payload
                    else {}
                ),
            },
        },
        "steps": steps,
        "final_metrics": {"total_steps": len(steps)},
        "extra": {"terminal": terminal_data},
    }

    step_metrics = [
        step["metrics"]
        for step in steps
        if isinstance(step.get("metrics"), dict)
    ]
    llm_steps = [step for step in steps if step.get("llm_call_count") == 1]
    final_metrics = trajectory["final_metrics"]
    assert isinstance(final_metrics, dict)
    if llm_steps and len(step_metrics) == len(llm_steps) and all(
        all(field in metrics for field in ("prompt_tokens", "completion_tokens", "cached_tokens"))
        for metrics in step_metrics
    ):
        final_metrics["total_prompt_tokens"] = sum(
            int(metrics["prompt_tokens"]) for metrics in step_metrics
        )
        final_metrics["total_completion_tokens"] = sum(
            int(metrics["completion_tokens"]) for metrics in step_metrics
        )
        final_metrics["total_cached_tokens"] = sum(
            int(metrics["cached_tokens"]) for metrics in step_metrics
        )
    elif llm_steps:
        final_metrics["extra"] = {"usage_complete": False}
    if cost_states:
        known_cost = sum(
            (amount for _, amount in cost_states if amount is not None),
            Decimal(0),
        )
        if all(amount is not None for _, amount in cost_states):
            final_metrics["total_cost_usd"] = float(known_cost)
        else:
            final_extra = final_metrics.setdefault("extra", {})
            assert isinstance(final_extra, dict)
            final_extra["known_cost_usd"] = float(known_cost)
            final_extra["cost_is_partial"] = True
            missing = [
                generation_id
                for generation_id, amount in cost_states
                if amount is None and generation_id is not None
            ]
            if missing:
                final_extra["missing_generation_ids"] = missing
        if estimated_costs:
            # Either the complete total or the known partial subtotal includes
            # estimates. Keep their contribution separate from billed amounts.
            final_extra = final_metrics.setdefault("extra", {})
            assert isinstance(final_extra, dict)
            final_extra["cost_is_estimated"] = True
            final_extra["estimated_cost_usd"] = float(sum(estimated_costs, Decimal(0)))
    return trajectory


def write_atif(trajectory: JsonObject, path: Path) -> None:
    """Atomically publish one owner-only ATIF JSON file without overwriting."""
    encoded = (
        json.dumps(
            trajectory,
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")
    descriptor = -1
    temporary_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        temporary_path = Path(temporary_name)
        os.fchmod(descriptor, 0o600)
        remaining = memoryview(encoded)
        while remaining:
            written = os.write(descriptor, remaining)
            if written == 0:
                raise OSError("could not write ATIF trajectory")
            remaining = remaining[written:]
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        os.link(temporary_path, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
