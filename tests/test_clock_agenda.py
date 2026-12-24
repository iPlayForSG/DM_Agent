import sys
from pathlib import Path
import unittest
from types import SimpleNamespace
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from agent_tools import AgentToolService
from models import GameState, SessionEvent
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
        args = {"entry_id": "tide", "steps": 1, "basis": "仓区搜查已经完成"}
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
        for text in ("tide", "departure", "0/4", "0/2", "仓区搜查"):
            self.assertIn(text, agenda)
        self.assertNotIn(self.state.timeline[-1].summary, agenda)

    def test_filled_clock_keeps_pressure_on_the_agenda(self):
        self.assertTrue(self.advance(steps=4).ok)
        agenda = agenda_context(self.state)
        self.assertIn("后果到期：tide", agenda)
        self.assertIn("record_world_entry", agenda)
        self.assertNotIn("record_world_entry", agenda_context(self.state, can_record=False))
        self.assertEqual(agenda_context(GameState()), "")

    def test_read_only_agenda_and_non_clock_worlds(self):
        readonly = agenda_context(self.state, can_advance=False)
        self.assertIn("仅供了解局势", readonly)
        self.assertIn("tide", readonly)
        clue_only = GameState()
        self.assertTrue(self.service.record_world_entry(
            clue_only, entry_id="rope", fact={"kind": "clue", "title": "钟绳湿泥", "summary": "湿泥"}, basis="观察"
        ).ok)
        self.assertEqual(agenda_context(clue_only), "")

    def test_advance_clock_accepts_optional_expected_progress_and_validates_bounds(self):
        initial = self.state.model_dump()
        self.assertFalse(self.advance(expected_progress=2).ok)
        self.assertFalse(self.advance(steps=5).ok)
        self.assertEqual(self.state.model_dump(), initial)
        result = self.advance()
        self.assertTrue(result.ok)
        self.assertEqual(result.tool_result.payload["visibility"], "hidden")
        self.assertEqual(self.state.world.entries["tide"].progress, 1)
        self.assertFalse(self.advance(expected_progress=0).ok)
        self.assertEqual(self.state.world.entries["tide"].progress, 1)

    def test_dm_can_reveal_and_advance_world_clock_in_same_turn(self):
        from dm_engine import DMEngine as DMGraphRunner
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
                    name, args = "advance_world_clock", {"entry_id": "tide", "steps": 1, "basis": "仓区搜查完成"}
                else:
                    return AIMessage(content="你检查了仓号。")
                return AIMessage(content="", tool_calls=[{"id": name, "name": name, "args": args}])

        runner = DMGraphRunner(fixtures.DisabledRAG(), self.service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(runner.close)
        runner._model = Model([])
        result = runner.run_turn(state, "我向守卫打听旧塔。")
        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(result.game_state.world.entries["tide"].progress, 1)
