import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from langchain_core.messages import AIMessage

from adventure_service import ensure_selected_module_templates
from agent_tools import AgentToolService
import antigravity_transport
from combat_flow import guidance, initial_flow
from dm_engine import DMEngine
from game_logic import GameLogic
from model_backends import ANTIGRAVITY_CLI_PROVIDER
from models import Character, InventoryItem, Stats
from prompts import DND_2024_ADJUDICATION_RULES, NARRATIVE_PACING
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_antigravity_transport import AVAILABLE_AGY_MODELS, FakeAcpProcess
from test_helpers import DummyRAGEngine, build_test_state


class ScriptedCombatModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.bound_tools = []

    def bind_tools(self, tools):
        self.bound_tools.append([t.name for t in tools])
        return self

    def bind(self, **_kwargs):
        return self

    def invoke(self, _messages):
        return self.responses.pop(0)


class MultiattackAndAntiRepeatTests(unittest.TestCase):
    def tearDown(self) -> None:
        antigravity_transport.close_antigravity_sessions()

    def test_renaer_executes_full_three_attack_multiattack_and_blocks_fourth_or_mid_attack_hide(self) -> None:
        state = build_test_state(True)
        state.campaign.selected_adventure_id = "mod-waterdeep-vault"
        ensure_selected_module_templates(state)

        hero = state.get_active_char()
        hero.name = "沐瑞安"
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())

        comp = service.recruit_companion(
            state,
            name="雷纳尔·无冬",
            template_ref="mod-npc-renaer-neverember",
            role="无冬家年轻贵族剑客",
        )
        self.assertTrue(comp.ok, comp.error)
        renaer_id = comp.payload["actor_id"]

        reg_brain = service.register_scene_actor(
            state,
            name="噬脑怪",
            source="loc-sewer-hideout",
            template_ref="mon-mm25-intellect-devourer",
        )
        self.assertTrue(reg_brain.ok, reg_brain.error)

        with patch("game_logic.random.randint", return_value=12):
            enc_res = service.start_encounter(state, enemy_names=["噬脑怪"])
        self.assertTrue(enc_res.ok, enc_res.error)

        logic = GameLogic(state)
        brain_cmb = logic.get_combatant("噬脑怪")
        brain_cmb.hp_max = 60
        brain_cmb.hp_current = 60
        logic.set_initiative(renaer_id, 22)
        logic.set_initiative(hero.character_id, 15)
        logic.set_initiative(brain_cmb.combatant_id, 10)
        state.encounter.current_combatant_id = renaer_id
        state.encounter.turn_order_started = True

        # 雷纳尔多重攻击=3（1匕首+2刺剑），噬脑怪多重攻击仅含 1 次攻击检定（另一次为吞食智力豁免）
        self.assertEqual(logic.max_attacks_per_action(logic.get_combatant(renaer_id)), 3)
        self.assertEqual(logic.max_attacks_per_action(brain_cmb), 1)
        guide_text = guidance(state, initial_flow(state))
        self.assertIn('"attacks_max": 3', guide_text)

        # 第 1 剑后主动作已承诺给攻击（不可转去 hide_actor），但仍可继续打第 2、第 3 剑
        with patch("game_logic.random.randint", return_value=14):
            a1 = service.attack_target(state, renaer_id, brain_cmb.combatant_id, attack_bonus=6, damage_expression="1d8+4", damage_type="piercing")
            self.assertTrue(a1.ok, a1.error)
            self.assertFalse(state.encounter.turn_action_used)
            self.assertEqual(state.encounter.turn_attacks_used, 1)

            hide_mid = service.hide_actor(state, renaer_id, reason="试图半途躲藏")
            self.assertFalse(hide_mid.ok)

            a2 = service.attack_target(state, renaer_id, brain_cmb.combatant_id, attack_bonus=6, damage_expression="1d8+4", damage_type="piercing")
            self.assertTrue(a2.ok, a2.error)
            self.assertFalse(state.encounter.turn_action_used)
            self.assertEqual(state.encounter.turn_attacks_used, 2)

            a3 = service.attack_target(state, renaer_id, brain_cmb.combatant_id, attack_bonus=6, damage_expression="1d4+4", damage_type="piercing")
            self.assertTrue(a3.ok, a3.error)
            self.assertTrue(state.encounter.turn_action_used)
            self.assertEqual(state.encounter.turn_attacks_used, 3)

            # 第 4 剑超限被严格拦截
            a4 = service.attack_target(state, renaer_id, brain_cmb.combatant_id, attack_bonus=6, damage_expression="1d4+4", damage_type="piercing")
            self.assertFalse(a4.ok)

    def test_single_step_micro_batch_runs_all_three_renaer_attacks_plus_advance_turn(self) -> None:
        state = build_test_state(True)
        state.campaign.selected_adventure_id = "mod-waterdeep-vault"
        ensure_selected_module_templates(state)
        hero = state.get_active_char()
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        comp = service.recruit_companion(state, name="雷纳尔·无冬", template_ref="mod-npc-renaer-neverember")
        renaer_id = comp.payload["actor_id"]

        with patch("game_logic.random.randint", return_value=12):
            service.start_encounter(state, enemy_names=["巨魔看守"], enemy_hp=80, enemy_ac=12)
        logic = GameLogic(state)
        troll = logic.get_combatant("巨魔看守")
        logic.set_initiative(renaer_id, 22)
        logic.set_initiative(hero.character_id, 15)
        logic.set_initiative(troll.combatant_id, 8)
        state.encounter.current_combatant_id = renaer_id
        state.encounter.turn_order_started = True

        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)
        engine._model = ScriptedCombatModel([
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "r1", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": troll.combatant_id, "attack_bonus": 6, "damage_expression": "1d8+4", "damage_type": "piercing"}},
                    {"id": "r2", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": troll.combatant_id, "attack_bonus": 6, "damage_expression": "1d8+4", "damage_type": "piercing"}},
                    {"id": "r3", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": troll.combatant_id, "attack_bonus": 6, "damage_expression": "1d4+4", "damage_type": "piercing"}},
                    {"id": "r4", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(content="雷纳尔刺剑与短匕连环疾刺三记重创巨魔，随后轮到主角出手。"),
        ])
        with patch("game_logic.random.randint", return_value=14):
            res = engine.run_turn(state, "看雷纳尔全力进攻！")
        self.assertEqual(res.turn_status, "completed")
        self.assertLess(res.game_state.encounter.combatants[troll.combatant_id].hp_current, 60)
        self.assertEqual(res.game_state.encounter.get_current_combatant().linked_character_id, hero.character_id)

    def test_character_extra_attack_and_nick_light_weapon_mastery_counts(self) -> None:
        state = build_test_state(True)
        fighter = Character(
            name="凯尔",
            class_name="Fighter",
            level=5,
            stats=Stats(strength=16, dexterity=16, constitution=14, intelligence=10, wisdom=12, charisma=10),
            class_features=[
                {"name": "Weapon Mastery", "level": 1},
                {"name": "Extra Attack", "level": 5},
            ],
            inventory=[InventoryItem(name="Longsword", type="weapon", quantity=1, is_equipped=True)],
        )
        state.characters[fighter.character_id] = fighter
        logic = GameLogic(state)
        enc = logic.start_encounter(["木桩"], enemy_hp=50, enemy_ac=10)
        f_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == fighter.character_id)

        # 5 级战士单持长剑 -> 2 次攻击
        self.assertEqual(logic.max_attacks_per_action(f_cmb), 2)
        # 换为双持两把匕首（轻型 + 迅击精通） -> 2 + 1 = 3 次攻击并入攻击动作
        fighter.inventory = [InventoryItem(name="Dagger", type="weapon", quantity=2, is_equipped=True)]
        self.assertEqual(logic.max_attacks_per_action(f_cmb), 3)

    def test_cross_turn_acp_suppresses_duplicate_previous_turn_text_even_when_badges_differ(self) -> None:
        class BadgeDiffAcpProcess(FakeAcpProcess):
            def __init__(self):
                self._sid = "sess-dedup-1"
                super().__init__()

            def _handle(self, req: dict) -> None:
                method = req.get("method")
                req_id = req.get("id")
                if method == "session/new":
                    self._emit({
                        "id": req_id,
                        "result": {
                            "sessionId": self._sid,
                            "modes": {"currentModeId": "default", "availableModes": [{"id": "default"}]},
                            "models": {
                                "currentModelId": "gemini-4-hydrogen-high",
                                "availableModels": [{"modelId": m, "name": m} for m in AVAILABLE_AGY_MODELS],
                            },
                        },
                    })
                    return
                if method == "session/prompt":
                    self._emit({
                        "method": "session/update",
                        "params": {
                            "sessionId": self._sid,
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": '{"content":"雷纳尔在拱门前挺剑拦住异怪。","tool_calls":[]}'},
                            },
                        },
                    })
                    self._emit({"id": req_id, "result": {"stopReason": "end_turn"}})
                    return
                super()._handle(req)

        proc = BadgeDiffAcpProcess()
        state = build_test_state(True)
        state.game_id = "game-no-double-echo"
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(
            DummyRAGEngine(),
            tool_service=service,
            model_provider=ANTIGRAVITY_CLI_PROVIDER,
            model_name="gemini-4-hydrogen",
            reasoning_effort="high",
            cli_command="agy",
            enable_model=True,
            checkpoint_mode="memory",
        )
        self.addCleanup(engine.close)

        with patch("antigravity_transport.subprocess.Popen", return_value=proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"), patch(
            "model_backends.resolve_cli_command", return_value="/fake/agy"
        ):
            r1 = engine.run_turn(state, "冲向拱门。")
            self.assertEqual(r1.turn_status, "completed")
            # 模拟后处理在落盘消息上补入行内特性/物品标记
            r1.game_state.chat_history[-1].content += "\n\n**特性｜沐诗雨 使用特性：圣疗（附赠动作）**"
            r2 = engine.run_turn(r1.game_state, "继续施放命令术。")
            self.assertEqual(r2.turn_status, "completed")

        prompts = [req["params"]["prompt"][0]["text"] for req in proc.requests if req.get("method") == "session/prompt"]
        self.assertEqual(len(prompts), 2)
        self.assertIn("NEW_PLAYER_ACTION_JSON:", prompts[1])
        self.assertNotIn("COMMITTED_PREVIOUS_TURN_FINAL_TEXT:", prompts[1])

        # 同时核对提示词中包含跨轮次禁复读与多重攻击/动态变招规范
        self.assertIn("跨轮次绝对禁复读", NARRATIVE_PACING)
        self.assertIn("拒绝木桩复读战术", DND_2024_ADJUDICATION_RULES)


if __name__ == "__main__":
    unittest.main()
