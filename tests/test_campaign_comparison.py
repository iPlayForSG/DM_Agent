import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from utils.compare_campaign_eval import ARMS, STYLES, compare


class CampaignComparisonTests(unittest.TestCase):
    def test_weighted_rates_and_matching_conditions(self):
        with TemporaryDirectory() as tmp:
            paths = []
            for arm in ARMS:
                for style in STYLES:
                    measured = {
                        "tool_attempts": 10 if style == "brash" else 0,
                        "tool_failures": int(style == "brash"), "rollbacks": 0, "terminal_turns": 1,
                        "dm_model_calls": 2, "clock_advances": 0, "clock_ticks": 0, "private_literal_hits": 0,
                        "permanent_marker_hits": 0, "world_clues": 0, "revealed_world_clues": 0,
                        "designed_clues": 9, "matched_designed_clues": ["clue"] if arm == "prepared" else [],
                    }
                    report = {"arm": arm, "persona": style, "scenario": "合成渡口", "fixture_sha256": "fixture",
                              "rules_seed": 7, "target_interactions": 1, "provider": "fixture", "dm_model": "dm",
                              "player_model": "player", "judge_model": "judge", "reasoning_effort": "low",
                              "turn_timeout_seconds": 90, "status": "completed", "steps": [{"dm_elapsed_s": 3}],
                              "proposal_sha256": "one", "deterministic": measured, "llm_judgment": {"status": "scored"}}
                    path = Path(tmp) / f"{arm}-{style}.json"
                    path.write_text(json.dumps(report), encoding="utf-8")
                    paths.append(path)
            combined = compare(paths)
            totals = combined["deterministic"]["by_arm"]["prepared"]
            self.assertEqual(totals["tool_failure_rate"], 0.1)
            self.assertIsNone(totals["world_clue_reveal_rate"])
            self.assertAlmostEqual(combined["deterministic"]["prepared_minus_empty"]["designed_clue_payoff_rate"], 1 / 9)
            self.assertEqual(set(combined["llm_judgments"]), set(ARMS))
            with self.assertRaises(ValueError):
                compare(paths[:-1])
            report["rules_seed"] += 1
            paths[-1].write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaises(ValueError):
                compare(paths)
