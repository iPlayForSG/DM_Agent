"""Combine matched campaign_eval JSON reports into an authored baseline and paired comparison."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean


ARMS = ("authored", "empty", "prepared")
STYLES = ("brash", "detective", "social")
MATCH_FIELDS = ("fixture_sha256", "rules_seed", "target_interactions", "provider", "dm_model",
                "player_model", "judge_model", "reasoning_effort", "turn_timeout_seconds")


def rate(n, d):
    return n / d if d else None


def totals(cells):
    rows = [step for cell in cells for step in cell["steps"]]
    parts = [cell["deterministic"] for cell in cells]
    counts = {key: sum(p[key] for p in parts) for key in (
        "tool_attempts", "tool_failures", "rollbacks", "terminal_turns", "dm_model_calls",
        "clock_advances", "clock_ticks", "private_literal_hits", "permanent_marker_hits",
        "world_clues", "revealed_world_clues", "designed_clues",
    )}
    matches = sum(len(p["matched_designed_clues"]) for p in parts)
    return {
        **counts,
        "interactions": len(rows), "matched_designed_clues": matches,
        "tool_failure_rate": rate(counts["tool_failures"], counts["tool_attempts"]),
        "rollback_rate": rate(counts["rollbacks"], counts["terminal_turns"]),
        "designed_clue_payoff_rate": rate(matches, counts["designed_clues"]),
        "world_clue_reveal_rate": rate(counts["revealed_world_clues"], counts["world_clues"]),
        "mean_dm_model_calls": rate(counts["dm_model_calls"], len(rows)),
        "mean_dm_seconds": mean(row["dm_elapsed_s"] for row in rows),
    }


def differences(empty, prepared):
    keys = ("tool_failure_rate", "rollback_rate", "designed_clue_payoff_rate", "mean_dm_seconds",
            "mean_dm_model_calls", "clock_advances", "private_literal_hits")
    return {key: prepared[key] - empty[key] if None not in (empty[key], prepared[key]) else None for key in keys}


def compare(paths):
    cells, sources, config = {}, {}, None
    for path in paths:
        content = path.read_bytes()
        report = json.loads(content)
        key = (report["arm"], report["persona"])
        current = {field: report[field] for field in MATCH_FIELDS}
        if config is None:
            config = current
        if key in cells or config != current:
            raise ValueError("Duplicate cell or incompatible conditions: " + path.name)
        if report["status"] not in {"completed", "judge_unavailable"} or len(report["steps"]) != current["target_interactions"]:
            raise ValueError("Incomplete evaluation: " + path.name)
        cells[key] = report
        sources["/".join(key)] = {"report": path.name, "sha256": sha256(content).hexdigest()}
    if set(cells) != {(arm, style) for arm in ARMS for style in STYLES}:
        raise ValueError("Expected one result for each of three arms and three player styles.")
    proposals = {cells["prepared", style]["proposal_sha256"] for style in STYLES}
    if len(proposals) != 1:
        raise ValueError("Prepared runs used different proposals.")
    by_arm = {arm: totals([cells[arm, style] for style in STYLES]) for arm in ARMS}
    paired = {}
    for style in STYLES:
        before, after = (totals([cells[arm, style]]) for arm in ("empty", "prepared"))
        paired[style] = {"empty": before, "prepared": after, "difference": differences(before, after)}
    return {
        "format_version": 1, "conditions": config, "proposal_sha256": proposals.pop(), "sources": sources,
        "deterministic": {
            "by_arm": by_arm, "paired_by_style": paired,
            "prepared_minus_empty": differences(by_arm["empty"], by_arm["prepared"]),
        },
        "llm_judgments": {
            arm: {style: cells[arm, style]["llm_judgment"] for style in STYLES} for arm in ARMS
        },
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("reports", nargs="+", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    if args.output.resolve() in {path.resolve() for path in args.reports}:
        cli.error("Output must differ from the input reports.")
    report = compare(args.reports)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
