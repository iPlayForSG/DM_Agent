import sys
from pathlib import Path
import unittest
from types import SimpleNamespace
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from agent_tools import AgentToolService
from models import GameState, SessionEvent
from utils.campaign_followthrough import Followthrough
from world_state import agenda_context


class ClockAgendaTests(unittest.TestCase):
    def setUp(self):
        self.service = AgentToolService(None, None, None)
        self.state = GameState()
        self.event = SessionEvent(type="assistant_response", summary="DM response", content="你完成了第三处仓区的搜查。")
        self.state.timeline.extend([self.event, SessionEvent(type="player_action", summary="我还想再查一遍")])
        self.record("tide", {"kind": "clock", "title": "潮位", "summary": "旧港水线", "segments": 4,
                             "trigger": "每完成一次仓区搜查，推进一格。"})

    def record(self, key, fact):
        self.assertTrue(self.service.record_world_entry(self.state, entry_id=key, fact=fact, basis="剧本设定").ok)

    def advance(self, **overrides):
        args = {"entry_id": "tide", "expected_progress": 0, "steps": 1, "basis": "仓区搜查已经完成",
                "source_event_id": self.event.event_id, "source_quote": "第三处仓区的搜查"}
        return self.service.advance_world_clock(self.state, **{**args, **overrides})

    def test_clocks_always_visible_even_when_world_is_full(self):
        self.record("departure", {"kind": "clock", "title": "离港", "summary": "浮桥", "segments": 2,
                                  "trigger": "每发现一个船货标签，搬出一箱货。"})
        for i in range(14):
            self.record(f"clue-{i}", {"kind": "clue", "title": f"标签{i}", "summary": "木板痕迹" * 145})
        world = self.state.world.context("标签", 4800, separate_active_clocks=True)
        self.assertLessEqual(len(world), 4800)
        self.assertNotIn('"kind": "clock"', world)
        agenda = agenda_context(self.state)
        for text in ("tide", "departure", "0/4", "0/2", "仓区搜查", self.event.event_id):
            self.assertIn(text, agenda)
        self.assertNotIn(self.state.timeline[-1].summary, agenda)

    def test_citations_reject_intent_fabrication_and_duplicates(self):
        initial = self.state.model_dump()
        for overrides in ({"source_event_id": self.state.timeline[-1].event_id},
                          {"source_quote": "从未说过的事情"}, {"source_event_id": None}):
            self.assertFalse(self.advance(**overrides).ok)
            self.assertEqual(self.state.model_dump(), initial)
        result = self.advance(source_quote=None)
        self.assertTrue(result.ok)
        self.assertEqual(result.tool_result.payload["source_quote"], self.event.content)
        self.assertEqual(result.tool_result.payload["visibility"], "hidden")
        self.state.timeline.append(result.timeline_event)
        self.assertFalse(self.advance(expected_progress=1).ok)
        self.assertEqual(self.state.world.entries["tide"].progress, 1)

    def test_audit_separates_real_reference_from_semantic_support(self):
        before = self.state.model_copy(deep=True)
        write = self.advance()
        auditor = Followthrough()
        auditor.observe(1, before, SimpleNamespace(turn_status="completed", tool_results=[write.tool_result], response="潮水上涨。"), "我等待")
        class Judge:
            def invoke(self, _):
                return SimpleNamespace(content='{"supported_clocks":[],"paid_clues":[]}')
        result = auditor.assess(Judge())
        self.assertEqual(result["verified_event_references"], 1)
        self.assertEqual(result["supported_clock_advances"], 0)

    def test_payoff_needs_a_previous_public_observation_and_a_later_consequence(self):
        auditor = Followthrough()
        self.record("novel", {"kind": "clue", "title": "陌生的标记", "summary": "模型自行设计的证据"})
        hidden = self.state.model_copy(deep=True)
        self.service.reveal_world_entry(self.state, entry_id="novel", title="三角钉", summary="外门用了三角钉。")
        turn = SimpleNamespace(turn_status="completed", tool_results=[], response="三角钉钉住了外门。")
        auditor.observe(1, hidden, turn, "我查看门扇")
        self.assertFalse(auditor.eligible)
        turn.response = "你把三角钉与仓号相配，找出了存货地点。"
        auditor.observe(2, self.state, turn, "我核对三角钉。")
        class Judge:
            def invoke(self, messages):
                material = json.loads(messages[-1].content)
                assert material["clues"][0]["later"][0]["step"] == 2
                return SimpleNamespace(content='{"supported_clocks":[],"paid_clues":[1]}')
        verdict = auditor.assess(Judge())
        self.assertEqual((verdict["eligible_public_clues"], verdict["paid_public_clues"]), (1, 1))

    def test_dm_can_cite_an_event_created_during_this_turn(self):
        from dm_graph import DMGraphRunner
        from langchain_core.messages import AIMessage, ToolMessage
        import test_dm_loop_acceptance as fixtures

        state = fixtures.DMLoopAcceptanceTests.build_state()
        state.world = self.state.world.model_copy(deep=True)
        self.service.record_world_entry(state, entry_id="wood", fact={
            "kind": "clue", "title": "木牌", "summary": "木牌刻着仓号。"}, basis="设定")

        class Model(fixtures.RecordingModel):
            def invoke(self, messages):
                replies = [json.loads(m.content) for m in messages if isinstance(m, ToolMessage)]
                if not replies:
                    name, args = "reveal_world_entry", {"entry_id": "wood", "title": "木牌", "summary": "你查完仓区，找到了木牌。"}
                elif len(replies) == 1:
                    source = replies[-1]["clock_evidence"]
                    name, args = "advance_world_clock", {"entry_id": "tide", "expected_progress": 0, "steps": 1,
                                                         "basis": "仓区搜查完成", "source_event_id": source["source_event_id"]}
                else:
                    return AIMessage(content="你检查了仓号。")
                return AIMessage(content="", tool_calls=[{"id": name, "name": name, "args": args}])

        runner = DMGraphRunner(fixtures.DisabledRAG(), self.service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(runner.close)
        runner._model = Model([])
        result = runner.run_turn(state, "我向守卫打听旧塔。")
        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(result.game_state.world.entries["tide"].progress, 1)
        receipt = next(t for t in result.tool_results if t.tool_name == "advance_world_clock")
        self.assertIn("查完仓区", receipt.payload["source_quote"])
