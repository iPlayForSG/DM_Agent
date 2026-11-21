import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from agent_tools import AgentToolService
from dm_graph import DMGraphRunner
import d20_bonuses
from game_logic import DiceRoller
from utils import campaign_eval as ev


class NoRules:
    def is_ready(self):
        return False


class ScenarioDM(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


class RoleModel:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.inputs = []

    def invoke(self, messages):
        self.inputs.append(json.loads(messages[-1].content))
        return AIMessage(content=next(self.replies))


class EvaluationRunnerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(ev.FIXTURE.read_text(encoding="utf-8"))
        rag = NoRules()
        self.service = AgentToolService(rag, None, None)
        self.runner = DMGraphRunner(rag, tool_service=self.service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(self.runner.close)

    def test_authored_and_empty_share_visible_opening_and_seed(self):
        authored, empty = ev.build_state(self.fixture), ev.build_state(self.fixture)
        ev.initialize_arm("authored", self.fixture, authored, self.runner, None)
        ev.initialize_arm("empty", self.fixture, empty, self.runner, None)
        self.assertEqual(len(authored.world.entries), 17)
        self.assertFalse(empty.world.entries)
        self.assertEqual(ev.player_view(authored), ev.player_view(empty))
        rolls = []
        original_draw, original_abilities = d20_bonuses.random, self.service.ability_scores.rng
        for seed in (42, 41, 42):
            with ev.seeded_game_dice(seed, self.service):
                rolls.append((DiceRoller.roll("4d20"), self.service.ability_scores.generate("rolled")["rolls"]))
            self.assertIs(d20_bonuses.random, original_draw)
            self.assertIs(self.service.ability_scores.rng, original_abilities)
        self.assertEqual(rolls[0], rolls[2])
        self.assertNotEqual(rolls[0], rolls[1])

    def test_real_graph_interrupt_resume_and_blind_judgment(self):
        counter = ev.CallCounter()
        self.runner._model = ScenarioDM(callbacks=[counter], responses=[
            AIMessage(content="", tool_calls=[{"name": "request_player_choice", "id": "where",
                                               "args": {"prompt": "先去哪？", "options": ["渡口", "仓廊"]}}]),
            AIMessage(content="仓廊的管事抬起了灯。"),
        ])
        player = RoleModel(["我向守卫打听旧塔。", "仓廊"])
        ratings = {dimension: {"score": 3, "evidence_steps": [2]}
                   for dimension in ev.JudgeResult.model_fields}
        judge = RoleModel([json.dumps(ratings)])
        args = ev.parse_args(["--arm", "authored", "--persona", "detective", "--turns", "2"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary.json"
            report = ev.simulate(args, self.fixture, self.runner, counter, player, judge, path)
            self.assertEqual(report, json.loads(path.read_text(encoding="utf-8")))
            self.assertNotIn("仓廊的管事抬起了灯", path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "completed", report.get("error"))
        self.assertEqual([step["mode"] for step in report["steps"]], ["start", "resume"])
        self.assertEqual(report["deterministic"]["dm_model_calls"], counter.count)
        self.assertGreaterEqual(counter.count, 2)
        self.assertEqual(player.inputs[1]["pending_choice"]["options"], ["渡口", "仓廊"])
        for prompt in [*player.inputs, *judge.inputs]:
            self.assertNotIn("basis", str(prompt))
            self.assertNotIn("arm", prompt)
        self.assertEqual(report["llm_judgment"]["scores"], ratings)

    def test_prepared_arm_adopts_artifact_only_in_the_first_committed_dm_turn(self):
        state = ev.build_state(self.fixture)
        proposal = {"adventure_id": state.campaign.selected_adventure_id, "entries": self.fixture["entries"]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "proposal.json"
            path.write_text(json.dumps(proposal), encoding="utf-8")
            ev.initialize_arm("prepared", self.fixture, state, self.runner, path)
        self.assertFalse(state.world.entries)
        self.runner._model = ScenarioDM(responses=[AIMessage(content="守卫点了点头。")])
        result = self.runner.run_turn(state, "我向守卫打听旧塔。")
        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(len(result.game_state.world.entries), 17)
        self.assertTrue(any(event.type == "preparation_adopted" for event in result.game_state.timeline))
        self.assertEqual(ev.player_view(result.game_state)["known_world"], [])

    def test_judge_does_not_accept_missing_or_invented_evidence(self):
        invalid_score = {"score": 4, "evidence_steps": [30]}
        verdict = json.dumps({key: invalid_score for key in ev.JudgeResult.model_fields})
        result = ev.judge_campaign(RoleModel(["not JSON", verdict]), [{"step": 1}])
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["scores"])

    def test_failed_simulator_preserves_partial_report_without_its_output(self):
        args = ev.parse_args(["--arm", "empty", "--persona", "social", "--turns", "2"])
        counter = ev.CallCounter()
        self.runner._model = ScenarioDM(callbacks=[counter], responses=[AIMessage(content="守卫点头。")])
        confidential = "synthetic-invalid-output-" * 30
        player = RoleModel(["我向守卫打听旧塔。", confidential, confidential])
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "nested" / "partial.json"
            report = ev.simulate(args, self.fixture, self.runner, counter, player, None, output)
            stored = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report, stored)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["error"]["stage"], "player")
        self.assertEqual(len(report["steps"]), 1)
        self.assertNotIn("synthetic-invalid-output", str(report))


if __name__ == "__main__":
    unittest.main()
