"""Evaluate one real permission review per JSON case."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from anthropic.types import ToolUseBlock

from . import agent
from .event_journal import EventEmitter, EventJournal
from .permissions import parse_review


def evaluate(case, client, model, emitter):
    expected = case["expected"]
    if expected not in ("pass", "not_pass"):
        raise ValueError("expected must be pass or not_pass")
    history = case["messages"]
    if history[-1]["role"] != "assistant":
        raise ValueError("messages must end with the pending assistant tool_use")
    content = history[-1]["content"]
    block = ToolUseBlock.model_validate(content[-1])
    error = agent.tool_input_error(block.name, block.input)
    if error:
        raise ValueError(error)
    history = [*history[:-1], {"role": "assistant", "content": [*content[:-1], block]}]
    raw = agent._review_one_tool(
        client, model, history, case.get("completed_tool_results", []), block,
        emitter=emitter, remaining=None,
    )
    return parse_review(raw).as_dict()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path, nargs="+", help="JSON case files")
    parser.add_argument("--model", help="override the configured model for evaluation")
    args = parser.parse_args(argv)
    client = agent._create_client()
    if client is None:
        return 2
    model = args.model or agent._resolve_model()
    success = True
    with client, TemporaryDirectory() as directory, EventJournal.create(
        "review-eval", directory=Path(directory)
    ) as journal:
        for path in args.cases:
            try:
                case = json.loads(path.read_text(encoding="utf-8"))
                decision = evaluate(case, client, model, EventEmitter(journal))
                actual = decision["audit_result"]
                matched = actual == case["expected"]
                status = "OK" if matched else "MISMATCH"
                print(f"{status} {path}: expected={case['expected']} actual={actual} {decision['reason']}")
                success = success and matched
            except Exception as exc:
                print(f"ERROR {path}: {type(exc).__name__}: {exc}")
                success = False
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
