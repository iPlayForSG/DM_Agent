import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from utils import campaign_matrix as matrix


class MatrixContractTests(unittest.TestCase):
    def test_every_cell_is_required_and_one_weak_run_fails_clock_target(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cells = list(matrix.spec(root))
            self.assertEqual(len({c[-1] for c in cells}), 72)
            low = ("fog_ferry", matrix.SEEDS[0], "free", "brash")
            for scenario, seed, arm, style, artifact, path in cells:
                if artifact:
                    artifact.write_bytes(b"fixture")
                n = 1 if (scenario, seed, arm, style) == low else 3
                metrics = {key: 0 for key in ("tool_attempts", "tool_failures", "rollbacks", "dm_model_calls",
                           "clock_advances", "clock_ticks", "private_literal_hits", "permanent_marker_hits",
                           "world_clues", "revealed_world_clues", "designed_clues")}
                metrics.update(terminal_turns=30, matched_designed_clues=[], secret_coverage=[])
                fixture = matrix.HERE / "fixtures" / f"{scenario}.json"
                report = {"arm": arm, "persona": style, "rules_seed": seed, "target_interactions": 30,
                          "fixture_sha256": sha256(fixture.read_bytes()).hexdigest(), "steps": [{"dm_elapsed_s": 1}] * 30,
                          "status": "completed", "experiment_sha256": "same", "provider": "test", "dm_model": "dm",
                          "player_model": "player", "judge_model": "judge", "reasoning_effort": "low", "turn_timeout_seconds": 180,
                          "deterministic": metrics, "llm_judgment": {"scores": {"pacing": {"score": 4}}},
                          "followthrough_judgment": {"status": "scored", "verified_event_references": 3,
                                                    "eligible_public_clues": 0, "paid_public_clues": 0, "supported_clock_advances": n}}
                if artifact:
                    report["proposal_sha256"] = sha256(artifact.read_bytes()).hexdigest()
                path.write_text(json.dumps(report), encoding="utf-8")
            summary = matrix.summarize(root)
            self.assertEqual(summary["interactions"], 2160)
            self.assertFalse(summary["acceptance"]["fog_ferry"]["free_two_supported_clocks_every_run"])
            self.assertTrue(summary["acceptance"]["frost_station"]["free_two_supported_clocks_every_run"])
            self.assertIsNone(summary["acceptance"]["fog_ferry"]["free_public_clue_payoff_at_least_authored"])
            unavailable = cells[0][-1]
            lost = json.loads(unavailable.read_bytes())
            lost["status"] = "judge_unavailable"
            lost["followthrough_judgment"].update(status="unavailable", named_clue_candidates=2,
                                                 eligible_public_clues=3, paid_public_clues=None, supported_clock_advances=None)
            unavailable.write_text(json.dumps(lost), encoding="utf-8")
            partial = matrix.summarize(root)["by_scenario_and_arm"]["fog_ferry/authored"]
            self.assertEqual(partial["missing_followthrough_judgments"], 1)
            self.assertEqual(partial["runs_meeting_two_clocks_bounds"], [8, 9])
            self.assertEqual(partial["paid_public_clues_bounds"], [0, 2])
            self.assertIsNone(partial["public_clue_payoff_rate"])
            archived = unavailable.with_suffix(".attempt-1.json")
            archived.write_text(json.dumps({"status": "failed", "steps": [{}], "error": {"type": "TimeoutExpired"}}), encoding="utf-8")
            archived.with_suffix(".local-retries.json").write_text("{}", encoding="utf-8")
            attempts = matrix.summarize(root)["interrupted_attempts"]
            self.assertEqual([a["report"] for a in attempts], [archived.name])
            self.assertEqual(attempts[0]["finished_interactions"], 1)
            cells[0][-1].unlink()
            with self.assertRaises(FileNotFoundError):
                matrix.summarize(root)

    def test_role_recovery_only_retries_local_inspection_with_the_same_input(self):
        import subprocess
        from unittest.mock import Mock, patch
        from utils.campaign_recovery_cell import BeforeRequestRetry
        err = subprocess.TimeoutExpired(["codex", "mcp", "list", "--json"], 10)
        model = Mock()
        model.invoke.side_effect = [err, "answer"]
        wrapped = BeforeRequestRetry(model)
        messages = ["synthetic"]
        with patch("utils.campaign_recovery_cell.time.sleep"):
            self.assertEqual(wrapped.invoke(messages), "answer")
            self.assertTrue(all(call.args[0] is messages for call in model.invoke.call_args_list))
            self.assertEqual(wrapped.preflight_timeouts, 1)
            model.invoke.side_effect = subprocess.TimeoutExpired(["codex", "app-server"], 10)
            with self.assertRaises(subprocess.TimeoutExpired):
                wrapped.invoke(messages)
            self.assertEqual(wrapped.preflight_timeouts, 1)
