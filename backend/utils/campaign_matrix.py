"""Run two scenarios, three paired seeds, four arms and three player styles."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
from utils.compare_campaign_eval import MATCH_FIELDS, totals
SCENARIOS = ("fog_ferry", "frost_station")
ARMS = ("authored", "empty", "prepared", "free")
STYLES = ("brash", "detective", "social")
SEEDS = (20261119, 20261120, 20261121)


def spec(directory):
    for repeat, seed in enumerate(SEEDS, 1):
        for style, scenario, arm in product(STYLES, SCENARIOS, ARMS):
            stem = f"{scenario}-{arm}-{repeat}"
            artifact = directory / f"{stem}-proposal.json" if arm in ("free", "prepared") else None
            yield scenario, seed, arm, style, artifact, directory / f"{stem}-{style}.json"


def checked(cell):
    scenario, seed, arm, style, artifact, path = cell
    data = json.loads(path.read_bytes())
    fixture = HERE / "fixtures" / f"{scenario}.json"
    if (data["arm"], data["persona"], data["rules_seed"], data["target_interactions"]) != (arm, style, seed, 30):
        raise ValueError(f"Mismatched cell: {path.name}")
    if data["fixture_sha256"] != sha256(fixture.read_bytes()).hexdigest():
        raise ValueError(f"Mismatched fixture: {path.name}")
    if artifact and data["proposal_sha256"] != sha256(artifact.read_bytes()).hexdigest():
        raise ValueError(f"Mismatched proposal: {path.name}")
    if len(data["steps"]) != 30 or data["status"] not in ("completed", "judge_unavailable"):
        raise ValueError(f"Incomplete cell: {path.name}")
    return data


def run(directory, workers):
    cells = list(spec(directory))
    for scenario, _, arm, _, artifact, _ in cells:
        if artifact and not artifact.exists():
            subprocess.run([sys.executable, str(HERE / "campaign_eval.py"), "prepare", "--mode", arm,
                            "--fixture", str(HERE / "fixtures" / f"{scenario}.json"), "--output", str(artifact),
                            "--timeout", "240"], check=True)

    def play(cell):
        scenario, seed, arm, style, artifact, path = cell
        def preserve_attempt():
            n = 1
            while (old := path.with_suffix(f".attempt-{n}.json")).exists():
                n += 1
            path.rename(old)
            sidecar = path.with_suffix(".local-retries.json")
            if sidecar.exists():
                sidecar.rename(old.with_suffix(".local-retries.json"))

        if path.exists():
            previous = json.loads(path.read_bytes())
            if previous["status"] in {"completed", "judge_unavailable"}:
                checked(cell)
                return
            # 显式续跑保留中断记录，已结束的对局和缺判样本均不会重抽。
            preserve_attempt()
        args = [sys.executable, str(HERE / "campaign_recovery_cell.py"), "--arm", arm, "--persona", style,
                "--seed", str(seed), "--turns", "30", "--timeout", "180", "--fixture",
                str(HERE / "fixtures" / f"{scenario}.json"), "--output", str(path)]
        if artifact:
            args.extend(["--proposal", str(artifact)])
        while True:
            result = subprocess.run(args)
            if result.returncode and not path.exists():
                raise RuntimeError(f"Runner failed to start: {path.name}")
            report = json.loads(path.read_bytes())
            if (report["status"] == "failed" and report.get("error", {}).get("type") in {"TimeoutError", "TimeoutExpired"}
                    and not path.with_suffix(".attempt-1.json").exists()):
                preserve_attempt()
                continue
            checked(cell)
            return

    remaining = iter(cells)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        running = {pool.submit(play, c) for c in (next(remaining, None) for _ in range(workers)) if c}
        while running:
            finished, running = wait(running, return_when=FIRST_COMPLETED)
            for job in finished:
                job.result()
            for _ in finished:
                if cell := next(remaining, None):
                    running.add(pool.submit(play, cell))


def summarize(directory):
    records = [(cell, checked(cell)) for cell in spec(directory)]
    signatures = {r["experiment_sha256"] for _, r in records}
    if len(signatures) != 1:
        raise ValueError("Matrix mixes different evaluation or agenda implementations.")
    keys = [k for k in MATCH_FIELDS if k not in {"fixture_sha256", "rules_seed"}]
    settings = {tuple(r[k] for k in keys) for _, r in records}
    if len(settings) != 1:
        raise ValueError("Matrix mixes model configurations.")
    groups = {}
    comparisons = []
    for scenario, arm in product(SCENARIOS, ARMS):
        sample = [r for c, r in records if c[0] == scenario and c[2] == arm]
        audits = [r["followthrough_judgment"] for r in sample]
        scored = all(a["status"] != "unavailable" for a in audits)
        eligible = sum(a["eligible_public_clues"] for a in audits)
        known = [a for a in audits if a["status"] != "unavailable"]
        missing = [a for a in audits if a["status"] == "unavailable"]
        # 缺失裁判输出不能抹掉其余样本，也不能按 0 填补。用候选数给出可能结果的上界。
        paid_min = sum(a["paid_public_clues"] for a in known)
        paid_max = paid_min + sum(a["named_clue_candidates"] for a in missing)
        passed_min = sum(a["supported_clock_advances"] >= 2 for a in known)
        passed_max = passed_min + sum(a["verified_event_references"] >= 2 for a in missing)
        supported_min = sum(a["supported_clock_advances"] for a in known)
        coverage = [s for r in sample for s in r["deterministic"]["secret_coverage"]]
        pacing = [r["llm_judgment"]["scores"]["pacing"]["score"] for r in sample if r["llm_judgment"].get("scores")]
        groups[f"{scenario}/{arm}"] = {
            **totals(sample), "clock_source_verified": sum(a["verified_event_references"] for a in audits),
            "missing_followthrough_judgments": len(missing),
            "clock_supported_by_judge": supported_min if scored else None,
            "clock_supported_bounds": [supported_min, supported_min + sum(a["verified_event_references"] for a in missing)],
            "runs_meeting_two_clocks": passed_min if scored else None,
            "runs_meeting_two_clocks_bounds": [passed_min, passed_max],
            "eligible_public_clues": eligible, "paid_public_clues_by_judge": paid_min if scored else None,
            "paid_public_clues_bounds": [paid_min, paid_max],
            "public_clue_payoff_rate": paid_min / eligible if scored and eligible else None,
            "secrets": len(coverage), "secrets_with_two_revealed_clues": sum(s["revealed"] >= 2 for s in coverage),
            "pacing_mean": sum(pacing) / len(sample) if len(pacing) == len(sample) and None not in pacing else None,
        }
    for scenario, seed, style in product(SCENARIOS, SEEDS, STYLES):
        block = {c[2]: r for c, r in records if (c[0], c[1], c[3]) == (scenario, seed, style)}
        scores = {}
        for arm, r in block.items():
            a = r["followthrough_judgment"]
            scores[arm] = {"supported_clocks": a["supported_clock_advances"], "paid": a["paid_public_clues"],
                           "eligible": a["eligible_public_clues"], "private_hits": r["deterministic"]["private_literal_hits"],
                           "llm_judgment": r["llm_judgment"]}
        comparisons.append({"scenario": scenario, "seed": seed, "persona": style, "arms": scores})
    acceptance = {}
    for scenario in SCENARIOS:
        ref = groups[f"{scenario}/authored"]
        free = groups[f"{scenario}/free"]
        def at_least(metric):
            a, b = free[metric], ref[metric]
            return a >= b if a is not None and b is not None else None
        payoff = None
        if ref["eligible_public_clues"] and free["eligible_public_clues"]:
            flo, fhi = (x / free["eligible_public_clues"] for x in free["paid_public_clues_bounds"])
            rlo, rhi = (x / ref["eligible_public_clues"] for x in ref["paid_public_clues_bounds"])
            if flo >= rhi:
                payoff = True
            elif fhi < rlo:
                payoff = False
        target = len(STYLES) * len(SEEDS)
        passed_min, passed_max = free["runs_meeting_two_clocks_bounds"]
        clocks = True if passed_min == target else False if passed_max < target else None
        acceptance[scenario] = {
            "free_two_supported_clocks_every_run": clocks,
            "free_public_clue_payoff_at_least_authored": payoff,
            "free_private_hits_at_most_authored": free["private_literal_hits"] <= ref["private_literal_hits"],
            "free_pacing_at_least_authored": at_least("pacing_mean"),
        }
    attempts = []
    for cell, _ in records:
        for path in sorted(directory.glob(f"{cell[-1].stem}.attempt-*.json")):
            if not path.stem.rsplit(".attempt-", 1)[-1].isdigit():
                continue
            raw = path.read_bytes()
            partial = json.loads(raw)
            attempts.append({"report": path.name, "sha256": sha256(raw).hexdigest(), "status": partial["status"],
                             "finished_interactions": len(partial["steps"]), "error": partial.get("error")})
    return {"runs": len(records), "experiment_sha256": signatures.pop(), "interrupted_attempts": attempts,
            "conditions": {**dict(zip(keys, settings.pop())), "rules_seeds": list(SEEDS),
                           "fixtures": {c[0]: r["fixture_sha256"] for c, r in records},
                           "proposals": {c[4].name: r["proposal_sha256"] for c, r in records if c[4]}},
            "role_preflight_retries": {cell[-1].name: json.loads(sidecar.read_bytes())
                                       for cell, _ in records if (sidecar := cell[-1].with_suffix(".local-retries.json")).exists()},
            "interactions": sum(len(r["steps"]) for _, r in records), "by_scenario_and_arm": groups,
            "acceptance": acceptance,
            "matched_blocks": comparisons, "sources": {c[-1].name: sha256(c[-1].read_bytes()).hexdigest() for c, _ in records}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--summarize-only", action="store_true")
    options = parser.parse_args()
    options.directory.mkdir(parents=True, exist_ok=True)
    if not options.summarize_only:
        run(options.directory, options.workers)
    summary = summarize(options.directory)
    (options.directory / "comparison.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
