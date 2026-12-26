import json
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

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent_tools import AgentToolService
import antigravity_transport
from combat_flow import guidance, initial_flow
from dm_engine import DMEngine
from game_logic import GameLogic
from model_backends import ANTIGRAVITY_CLI_PROVIDER, CodingAgentCLIChatModel
from models import Character, InventoryItem, MonsterTextEntry, Stats
from roll_capture import capture_rolls
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_antigravity_transport import FakeAcpProcess
from test_combat_token_optimizations import RecordingCombatModel
from test_helpers import DummyRAGEngine, build_test_state


class AtomicSavesAndCombatBatchingTests(unittest.TestCase):
    def tearDown(self) -> None:
        antigravity_transport.close_antigravity_sessions()

    def test_atomic_roll_saving_throw_damage_conditions_immunities_and_half_damage(self) -> None:
        state = build_test_state(True)
        hero = state.get_active_char()
        hero.name = "沐诗雨"
        hero.hp_current = 20
        hero.hp_max = 20
        hero.stats = Stats(strength=16, dexterity=12, constitution=14, intelligence=8, wisdom=12, charisma=14)
        hero.concentration_spell = "Bless"
        hero.concentration_spell_level = 1

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())

        # 1) 豁免失败：单次调用内完成豁免 + 伤害掷骰 + HP 扣减 + Stunned 状态附加与失能自动断专注（不再多余投掷维持专注豁免）
        with capture_rolls() as cap, patch("game_logic.random.randint", side_effect=[4, 6, 5]):
            exec_fail = service.roll_saving_throw(
                state,
                target_ref="沐诗雨",
                save_name="intelligence",
                dc=12,
                reason="吞食智力",
                damage_expression="2d10",
                damage_type="psychic",
                half_on_success=False,
                fail_conditions=["Stunned"],
            )
        self.assertTrue(exec_fail.ok, exec_fail.error)
        self.assertFalse(exec_fail.payload["success"])
        self.assertEqual(exec_fail.payload["damage_total"], 11)
        self.assertEqual(hero.hp_current, 9)
        self.assertIn("Stunned", hero.status_effects)
        # Stunned 属于失能状态，自动终止专注法术
        self.assertEqual(hero.concentration_spell, "")
        self.assertIn("伤害 11 心灵", exec_fail.tool_result.summary)
        self.assertIn("附加状态：震慑", exec_fail.tool_result.summary)
        roll_kinds = [r.kind for r in cap.records]
        self.assertIn("save", roll_kinds)
        self.assertIn("damage", roll_kinds)

        # 2) 豁免成功且 half_on_success=False：0 伤害、不附加状态
        hero.status_effects.clear()
        with patch("game_logic.random.randint", return_value=18):
            exec_negate = service.roll_saving_throw(
                state,
                target_ref="沐诗雨",
                save_name="intelligence",
                dc=12,
                reason="吞食智力",
                damage_expression="2d10",
                damage_type="psychic",
                half_on_success=False,
                fail_conditions=["Stunned"],
            )
        self.assertTrue(exec_negate.ok, exec_negate.error)
        self.assertTrue(exec_negate.payload["success"])
        self.assertEqual(exec_negate.payload["damage_total"], 0)
        self.assertEqual(hero.hp_current, 9)
        self.assertEqual(hero.status_effects, [])
        self.assertIn("免受伤害", exec_negate.tool_result.summary)

        # 3) 豁免成功且 half_on_success=True：承受向下取整的减半伤害
        with patch("game_logic.random.randint", side_effect=[18, 5, 4]):
            exec_half = service.roll_saving_throw(
                state,
                target_ref="沐诗雨",
                save_name="dexterity",
                dc=13,
                reason="火焰吐息",
                damage_expression="2d6",
                damage_type="fire",
                half_on_success=True,
                fail_conditions=["Prone"],
            )
        self.assertTrue(exec_half.ok, exec_half.error)
        self.assertTrue(exec_half.payload["success"])
        self.assertEqual(exec_half.payload["damage_roll_total"], 9)
        self.assertEqual(exec_half.payload["damage_total"], 4)
        self.assertEqual(hero.hp_current, 5)
        self.assertNotIn("Prone", hero.status_effects)
        self.assertIn("减半伤害 4 火焰", exec_half.tool_result.summary)

        # 4) 目标对失败状态免疫：正常扣血，优雅跳过免疫状态而不报错回滚
        logic = GameLogic(state)
        enc = logic.start_encounter(["铁魔像守卫"], enemy_hp=30, enemy_ac=17)
        golem = next(c for c in enc.combatants.values() if c.side == "enemy")
        golem.condition_immunities = ["Poisoned"]
        with patch("game_logic.random.randint", side_effect=[3, 6]):
            exec_immune = service.roll_saving_throw(
                state,
                target_ref=golem.combatant_id,
                save_name="constitution",
                dc=14,
                reason="毒气陷阱",
                damage_expression="1d8",
                damage_type="poison",
                fail_conditions=["Poisoned"],
            )
        self.assertTrue(exec_immune.ok, exec_immune.error)
        self.assertEqual(golem.hp_current, 24)
        self.assertNotIn("Poisoned", golem.status_effects)
        self.assertIn("免疫：中毒", exec_immune.tool_result.summary)

    def test_intellect_devourer_turn_collapses_into_one_llm_step_with_downed_target_guard(self) -> None:
        state = build_test_state(True)
        hero = state.get_active_char()
        hero.name = "沐瑞安"
        hero.hp_current = 18
        hero.hp_max = 18
        hero.ac = 14
        hero.inventory = [InventoryItem(name="Rapier", type="weapon", is_equipped=True, quantity=1)]

        paladin = Character(
            name="沐诗雨",
            class_name="Paladin",
            level=1,
            hp_current=22,
            hp_max=22,
            ac=16,
            stats=Stats(strength=16, dexterity=10, constitution=14, intelligence=8, wisdom=12, charisma=14),
            inventory=[InventoryItem(name="Longsword", type="weapon", is_equipped=True, quantity=1)],
        )
        state.characters[paladin.character_id] = paladin

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        tmpl_res = service.save_monster_template(
            state,
            name="噬脑怪",
            creature_type="aberration",
            challenge_rating="2",
            hp_max=21,
            ac=12,
            actions=[
                MonsterTextEntry(name="多重攻击", description="噬脑怪发动一次爪击并使用吞食智力。"),
                MonsterTextEntry(name="爪击", description="近战攻击 +4，伤害 2d4+2 挥砍。"),
                MonsterTextEntry(name="吞食智力", description="DC 12 智力豁免，失败受 2d10 心灵伤害并陷入震慑。"),
            ],
        )
        self.assertTrue(tmpl_res.ok, tmpl_res.error)
        reg = service.register_scene_actor(state, name="噬脑怪", source="下水道", template_ref="噬脑怪")
        self.assertTrue(reg.ok, reg.error)

        logic = GameLogic(state)
        enc = logic.start_encounter(["噬脑怪"])
        devourer = next(c for c in enc.combatants.values() if c.side == "enemy")
        logic.set_initiative(devourer.combatant_id, 20)
        logic.set_initiative(hero.character_id, 15)
        logic.set_initiative(paladin.character_id, 10)

        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        # 噬脑怪完整回合（爪击 + 吞食智力原子豁免 + advance_turn）在 1 次模型请求内一次性执行完毕！
        batch_calls = [
            {
                "id": "d1",
                "name": "attack_target",
                "args": {
                    "attacker_ref": devourer.combatant_id,
                    "target_ref": "沐诗雨",
                    "attack_name": "爪击",
                    "attack_bonus": 4,
                    "damage_expression": "2d4+2",
                    "damage_type": "slashing",
                },
            },
            {
                "id": "d2",
                "name": "roll_saving_throw",
                "args": {
                    "target_ref": "沐诗雨",
                    "save_name": "intelligence",
                    "dc": 12,
                    "damage_expression": "2d10",
                    "damage_type": "psychic",
                    "fail_conditions": ["Stunned"],
                    "reason": "吞食智力",
                },
            },
            {"id": "d3", "name": "advance_turn", "args": {}},
        ]
        selected = engine._select_executable_tool_batch(batch_calls, state=state)
        self.assertEqual([c["id"] for c in selected], ["d1", "d2", "d3"])

        model = RecordingCombatModel([
            AIMessage(content="", tool_calls=batch_calls),
            AIMessage(content="噬脑怪利爪划破护甲并以心灵冲击震慑沐诗雨，轮到沐瑞安行动。"),
        ])
        engine._model = model
        # d20=15(命中19>=16), 2d4=[2,2]+2=6 -> HP 16; save d20=5(总4<12失败), 2d10=[4,5]=9 -> HP 7 + Stunned
        with patch("game_logic.random.randint", side_effect=[15, 2, 2, 5, 4, 5]):
            turn_res = engine.run_turn(state, "结算敌方先攻回合。")
        self.assertEqual(turn_res.turn_status, "completed")
        self.assertEqual(len(model.captured_messages), 2)
        updated_paladin = turn_res.game_state.characters[paladin.character_id]
        self.assertEqual(updated_paladin.hp_current, 7)
        self.assertIn("Stunned", updated_paladin.status_effects)
        self.assertEqual(turn_res.game_state.encounter.get_current_combatant().linked_character_id, hero.character_id)

        # 验证护栏：若第一下爪击已把残血目标打倒至 0 HP，同批紧随的吞食智力豁免会自动暂停而不鞭尸补刀
        state2 = build_test_state(True)
        h2 = state2.get_active_char()
        h2.name = "沐瑞安"
        p2 = Character(name="沐诗雨", class_name="Paladin", level=1, hp_current=4, hp_max=11, ac=14)
        state2.characters[p2.character_id] = p2
        logic2 = GameLogic(state2)
        enc2 = logic2.start_encounter(["噬脑怪"], enemy_hp=21, enemy_ac=12)
        dev2 = next(c for c in enc2.combatants.values() if c.side == "enemy")
        logic2.set_initiative(dev2.combatant_id, 20)
        logic2.set_initiative(h2.character_id, 15)
        logic2.set_initiative(p2.character_id, 10)

        engine2 = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine2.close)
        model2 = RecordingCombatModel([
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "k1",
                        "name": "attack_target",
                        "args": {
                            "attacker_ref": dev2.combatant_id,
                            "target_ref": "沐诗雨",
                            "attack_bonus": 4,
                            "damage_expression": "2d4+2",
                            "damage_type": "slashing",
                        },
                    },
                    {
                        "id": "k2",
                        "name": "roll_saving_throw",
                        "args": {
                            "target_ref": "沐诗雨",
                            "save_name": "intelligence",
                            "dc": 12,
                            "damage_expression": "2d10",
                            "damage_type": "psychic",
                            "fail_conditions": ["Stunned"],
                        },
                    },
                    {"id": "k3", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(content="", tool_calls=[{"id": "k4", "name": "advance_turn", "args": {}}]),
            AIMessage(content="噬脑怪一爪将沐诗雨击倒在地，轮到沐瑞安出手救援。"),
        ])
        engine2._model = model2
        with patch("game_logic.random.randint", side_effect=[15, 3, 3]):
            res2 = engine2.run_turn(state2, "结算敌方先攻回合。")
        self.assertEqual(res2.turn_status, "completed")
        downed_p2 = res2.game_state.characters[p2.character_id]
        self.assertEqual(downed_p2.hp_current, 0)
        # 未触发额外伤害导致的死亡豁免失败累加
        self.assertEqual(downed_p2.death_save_failures, 0)

    def test_cli_prompt_and_combat_guidance_enable_batching_and_rotate_warm_session_at_14_steps(self) -> None:
        state = build_test_state(True)
        logic = GameLogic(state)
        logic.start_encounter(["地精"], enemy_hp=10, enemy_ac=12)

        built = CodingAgentCLIChatModel._build_prompt(
            [SystemMessage(content="sys"), HumanMessage(content="act")],
            [],
            "auto",
        )
        self.assertIn("current single combatant's complete turn sequence ending at advance_turn", built)

        guide_text = guidance(state, initial_flow(state), compact=True)
        self.assertIn("Batch THIS current combatant's complete turn sequence", guide_text)

        fake_proc = FakeAcpProcess()
        with patch("antigravity_transport.subprocess.Popen", return_value=fake_proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"), patch(
            "model_backends.resolve_cli_command", return_value="/fake/agy"
        ):
            cli_model = CodingAgentCLIChatModel(
                provider=ANTIGRAVITY_CLI_PROVIDER,
                command="agy",
                model_name="gemini-4-hydrogen",
                reasoning_effort="medium",
                timeout_s=30,
            )
            ctx1 = {
                "game_id": "g1",
                "curr_history_sig": "sig1",
                "has_prev_pair": False,
                "prev_history_sig": "",
                "prev_user_input": "",
                "prev_assistant_reply": "",
                "curr_user_input": "第一轮",
                "chronicle": "c1",
                "world_context": "w1",
                "turn_tail": "t1",
            }
            _ = cli_model.bind(session_context=ctx1).invoke([SystemMessage(content="sys"), HumanMessage(content="第一轮")])
            warm_sess = next(iter(antigravity_transport._WARM_SESSIONS.values()))[0]
            # 模拟上一场长战斗已累积 14 步请求：在新玩家回合边界应干净轮换会话，防止长上下文滚雪球
            warm_sess._active_prompt_steps = 14
            ctx2 = {
                "game_id": "g1",
                "curr_history_sig": "sig2",
                "has_prev_pair": True,
                "prev_history_sig": "sig1",
                "prev_user_input": "第一轮",
                "prev_assistant_reply": "第一轮回复",
                "curr_user_input": "第二轮",
                "chronicle": "c1",
                "world_context": "w1",
                "turn_tail": "t2",
            }
            _ = cli_model.bind(session_context=ctx2).invoke([SystemMessage(content="sys"), HumanMessage(content="第二轮")])
            methods = [r.get("method") for r in fake_proc.requests if "method" in r]
            self.assertEqual(methods.count("session/new"), 2)
            self.assertEqual(methods.count("session/close"), 1)


if __name__ == "__main__":
    unittest.main()
