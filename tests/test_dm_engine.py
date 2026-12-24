"""单环 5 节点 DMEngine 核心行为测试。"""

import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from langchain_core.messages import AIMessage

from agent_tools import AgentToolService
from dm_engine import DMEngine
from game_logic import GameLogic
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_helpers import DummyRAGEngine, build_test_state


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.bound_tool_sets = []

    def bind_tools(self, tools):
        self.bound_tool_sets.append([t.name for t in tools])
        return self

    def bind(self, **_kwargs):
        return self

    def invoke(self, _messages):
        self.calls += 1
        if not self.responses:
            raise AssertionError("ScriptedModel ran out of responses")
        return self.responses.pop(0)


class DMEngineTests(unittest.TestCase):
    def setUp(self):
        self.service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        self.engine = DMEngine(
            rag_engine=DummyRAGEngine(),
            tool_service=self.service,
            enable_model=True,
            checkpoint_mode="memory",
        )
        self.addCleanup(self.engine.close)

    def test_single_call_narration_has_no_secondary_rewrite_pass(self):
        state = build_test_state(True)
        state.campaign.reply_min_chars = 300
        model = ScriptedModel([AIMessage(content="雨点打在石阶上，守夜人压低声音指出旧塔昨晚亮起过幽绿的火光。")])
        self.engine._model = model
        result = self.engine.run_turn(state, "我向守夜人打听旧塔的异动。")
        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(model.calls, 1)
        self.assertIn("旧塔", result.response)
        self.assertEqual(result.game_state.turn_number, 1)

    def test_tool_batch_is_serialized_one_per_step(self):
        state = build_test_state(True)
        hero_id = state.active_character_id
        model = ScriptedModel([
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c1", "name": "adjust_hp", "args": {"target_ref": hero_id, "amount": -2, "reason": "擦伤"}},
                    {"id": "c2", "name": "adjust_hp", "args": {"target_ref": hero_id, "amount": -5, "reason": "不应同批执行"}},
                ],
            ),
            AIMessage(content="尖刺划过你的护臂，留下浅浅血痕。"),
        ])
        self.engine._model = model
        result = self.engine.run_turn(state, "我伸手探查铁棘丛。")
        self.assertEqual(result.turn_status, "completed")
        # Only the first tool call (-2 HP) ran; second was dropped by 1-tool-per-step serialization
        self.assertEqual(result.game_state.characters[hero_id].hp_current, 10)
        node_names = [t.node_name for t in result.turn_trace.node_traces]
        self.assertIn("agent.dm.tool_batch_serialized", node_names)

    def test_mid_turn_phase_refresh_unlocks_combat_tools(self):
        state = build_test_state(True)
        hero_id = state.active_character_id
        model = ScriptedModel([
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c-start",
                        "name": "start_encounter",
                        "args": {"enemy_names": ["地精斥候"], "enemy_hp": 7, "enemy_ac": 12},
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c-end",
                        "name": "end_encounter",
                        "args": {},
                    }
                ],
            ),
            AIMessage(content="地精斥候见势不妙，转身钻进了灌木丛。"),
        ])
        self.engine._model = model
        result = self.engine.run_turn(state, "我拔剑喝退林中的地精斥候。")
        self.assertEqual(result.turn_status, "completed")
        self.assertNotIn("attack_target", model.bound_tool_sets[0])
        self.assertIn("attack_target", model.bound_tool_sets[1])
        self.assertEqual(result.game_state.characters[hero_id].hp_current, 12)

    def test_report_rule_conflict_rolls_back_staged_writes(self):
        state = build_test_state(True)
        hero_id = state.active_character_id
        initial_hp = state.characters[hero_id].hp_current
        model = ScriptedModel([
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c-hp", "name": "adjust_hp", "args": {"target_ref": hero_id, "amount": -3, "reason": "暂存扣除"}}
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c-conflict", "name": "report_rule_conflict", "args": {"message": "你当前不在战斗中且没有该法术位，请调整行动。"}}
                ],
            ),
        ])
        self.engine._model = model
        result = self.engine.run_turn(state, "我强行施放九环祈愿术。")
        self.assertEqual(result.turn_status, "rules_feedback")
        self.assertEqual(result.game_state.characters[hero_id].hp_current, initial_hp)
        self.assertEqual(result.game_state.chat_history[-1].narrative_mode, "rules_feedback")
        self.assertIn("请调整行动", result.response)

    def test_tool_schema_coerces_valid_types_ignores_extra_noise_and_rejects_out_of_range(self):
        state = build_test_state(True)
        hero_id = state.active_character_id
        model = ScriptedModel([
            # Out-of-bounds seconds (> 86400) -> rejected by schema before service runs
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c-bad", "name": "advance_time", "args": {"seconds": 999999, "reason": "过久等待"}}
                ],
            ),
            # String quantity ("2") coerced to int 2 + extra noise field ("dm_note") safely ignored
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c-ok",
                        "name": "add_inventory_item",
                        "args": {
                            "character_ref": hero_id,
                            "item_name": "火把",
                            "quantity": "2",
                            "dm_note": "模型顺手附带的冗余解释字段",
                        },
                    }
                ],
            ),
            AIMessage(content="你整理好两支干燥的火把，准备进入地窖。"),
        ])
        self.engine._model = model
        result = self.engine.run_turn(state, "我准备火把并稍作等待。")
        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(result.game_state.rules_time_seconds, 0)
        torches = [it for it in result.game_state.characters[hero_id].inventory if it.name == "火把"]
        self.assertEqual(len(torches), 1)
        self.assertEqual(torches[0].quantity, 2)
        exec_traces = [t for t in result.turn_trace.node_traces if t.node_name == "execute_tool"]
        self.assertEqual([t.status for t in exec_traces], ["error", "completed"])
        self.assertIn("参数校验失败", exec_traces[0].summary)

    def test_batch_safe_ledger_tools_run_in_one_step_but_stop_before_dice_tool(self):
        state = build_test_state(True)
        model = ScriptedModel([
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "b1",
                        "name": "record_world_entry",
                        "args": {
                            "entry_id": "cellar-door",
                            "fact": {"kind": "location", "title": "地窖铁门", "summary": "刻有海蛇纹章的旧铁门。"},
                            "basis": "现场勘查",
                        },
                    },
                    {
                        "id": "b2",
                        "name": "record_evidence",
                        "args": {"title": "海蛇纹章拓片", "summary": "铁门锁孔旁留有海蛇纹章。", "add_to_inventory": False},
                    },
                    {
                        "id": "b3",
                        "name": "append_adventure_log",
                        "args": {"entry": "队伍在旧塔下发现了海蛇纹章铁门。"},
                    },
                    # Non-batch-safe dice tool -> truncated so DM sees ledger/query outcomes first
                    {
                        "id": "b4",
                        "name": "roll_dice",
                        "args": {"expression": "1d20", "reason": "尝试撬锁"},
                    },
                ],
            ),
            AIMessage(content="铁门上的海蛇纹章已被你拓印记录下来。"),
        ])
        self.engine._model = model
        result = self.engine.run_turn(state, "我记录铁门上的纹章线索。")
        self.assertEqual(result.turn_status, "completed")
        # Only 2 LLM invocations instead of 4!
        self.assertEqual(model.calls, 2)
        self.assertIn("cellar-door", result.game_state.world.entries)
        self.assertTrue(any(ev.title == "海蛇纹章拓片" for ev in result.game_state.evidence_records))
        self.assertTrue(any("海蛇纹章铁门" in log for log in result.game_state.adventure_log))
        self.assertEqual(result.roll_records, [])

    def test_step_cap_forces_final_tool_free_narration_instead_of_swallowing_story(self):
        from dm_engine import MAX_TOOL_STEPS

        state = build_test_state(True)
        # Emit MAX_TOOL_STEPS + 1 non-batchable roll_dice calls, followed by final narration when tools are unbound
        responses = [
            AIMessage(
                content="",
                tool_calls=[{"id": f"r-{i}", "name": "roll_dice", "args": {"expression": "1d4", "reason": f"检定{i}"}}],
            )
            for i in range(MAX_TOOL_STEPS + 1)
        ]
        responses.append(AIMessage(content="经过一连串紧张的摸索，你终于稳住吊桥并看清了对岸的石门。"))
        model = ScriptedModel(responses)
        self.engine._model = model
        result = self.engine.run_turn(state, "我一步步试探腐朽的吊桥木板。")
        self.assertEqual(result.turn_status, "completed")
        self.assertIn("稳住吊桥并看清了对岸的石门", result.response)
        self.assertNotIn("局势已按规则结算完毕", result.response)
        # Only MAX_TOOL_STEPS tool calls actually executed; the (MAX_TOOL_STEPS + 1)th triggered tool-free final narration
        self.assertEqual(len(result.tool_results), MAX_TOOL_STEPS)


if __name__ == "__main__":
    unittest.main()
