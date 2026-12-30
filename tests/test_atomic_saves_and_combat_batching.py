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
from models import Character, InventoryItem, MonsterTextEntry, SpellSlot, Stats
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
        golem.monster_template_id = None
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

    def test_deterministic_combat_cost_tags_avoid_all_corner_cases_and_backfill_spell_badges(self) -> None:
        state = build_test_state(True)
        hero = state.get_active_char()
        hero.name = "沐瑞安"
        hero.class_name = "Cleric"
        hero.level = 1
        hero.hp_current = 9
        hero.hp_max = 9
        hero.inventory = [
            InventoryItem(name="Rapier", type="weapon", is_equipped=True, quantity=1),
            InventoryItem(name="Potion of Healing", type="consumable", quantity=2),
        ]
        hero.bonus_spells = ["Fire Bolt"]
        hero.spells.cantrips = ["Fire Bolt"]
        hero.spells.prepared = ["Command", "Cure Wounds", "Guiding Bolt"]
        hero.spells.slots = {"1": SpellSlot(level=1, total=2, used=0)}

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())

        # A. 非战斗探索阶段：技能检定与施法均不打（动作）标签，但施法仍精确显示法术位余量
        with patch("game_logic.random.randint", return_value=14):
            out_skill = service.roll_skill_check(state, actor_ref="沐瑞安", skill_name="Perception", dc=12)
        self.assertTrue(out_skill.ok)
        self.assertNotIn("（动作）", out_skill.tool_result.summary)

        reg_npc = service.register_scene_actor(state, name="格鲁姆沙", source="哨站", template_ref="mon-mm25-goblin-warrior")
        self.assertTrue(reg_npc.ok, reg_npc.error)
        with patch("game_logic.random.randint", return_value=8):
            out_spell = service.cast_spell(state, caster_ref="沐瑞安", spell_name="Cure Wounds", target_ref="沐瑞安")
        self.assertTrue(out_spell.ok, out_spell.error)
        self.assertNotIn("动作", out_spell.tool_result.summary)
        self.assertIn("消耗 1 环法术位，余 1/2", out_spell.tool_result.summary)

        # B. 进入战斗：检验单次攻击、多段同动作追击、法术+cast_id 不双重计动作、豁免/被动察觉/死亡豁免绝不误标动作
        state.campaign.selected_adventure_id = "mod-waterdeep-vault"
        comp = service.recruit_companion(
            state,
            name="雷纳尔",
            template_ref="mod-npc-renaer-neverember",
            role="无冬家贵族剑客",
        )
        self.assertTrue(comp.ok, comp.error)
        renaer_id = comp.payload["actor_id"]

        logic = GameLogic(state)
        enc = logic.start_encounter(["格鲁姆沙"])
        boss = next(c for c in enc.combatants.values() if c.side == "enemy")
        boss.hp_current = 45
        boss.hp_max = 45
        logic.set_initiative(renaer_id, 25)
        logic.set_initiative(hero.character_id, 18)
        logic.set_initiative(boss.combatant_id, 10)

        # 1) 雷纳尔 3 段多重攻击：首击标“动作 · 多段攻击 1/3”，第 2、3 击标“同动作追击 2/3、3/3”
        with patch("game_logic.random.randint", return_value=15):
            r1 = service.attack_target(state, attacker_ref=renaer_id, target_ref=boss.combatant_id, attack_name="匕首", attack_bonus=5, damage_expression="1d4+3", damage_type="piercing")
            r2 = service.attack_target(state, attacker_ref=renaer_id, target_ref=boss.combatant_id, attack_name="刺剑", attack_bonus=5, damage_expression="1d8+3", damage_type="piercing")
            r3 = service.attack_target(state, attacker_ref=renaer_id, target_ref=boss.combatant_id, attack_name="刺剑", attack_bonus=5, damage_expression="1d8+3", damage_type="piercing")
        self.assertIn("（匕首 · 动作 · 多段攻击 1/3）", r1.tool_result.summary)
        self.assertIn("（刺剑 · 同动作追击 2/3）", r2.tool_result.summary)
        self.assertIn("（刺剑 · 同动作追击 3/3）", r3.tool_result.summary)

        service.advance_turn(state)

        # 2) 沐瑞安战斗回合：饮用治疗药水（附赠动作，余 1） + 火焰箭戏法（动作 · 戏法） + cast_id 法术攻击结算（不重复标动作，未命中不写伤害 0）
        use_pot = service.use_item(state, user_ref="沐瑞安", item_name="Potion of Healing")
        self.assertTrue(use_pot.ok, use_pot.error)
        self.assertIn("（附赠动作，余 1）", use_pot.tool_result.summary)

        fb_cast = service.cast_spell(state, caster_ref="沐瑞安", spell_name="Fire Bolt")
        self.assertTrue(fb_cast.ok, fb_cast.error)
        self.assertIn("施放 火焰箭（动作 · 戏法）", fb_cast.tool_result.summary)
        cast_id = fb_cast.payload["cast_id"]
        self.assertTrue(cast_id)

        with patch("game_logic.random.randint", return_value=2):
            fb_miss = service.attack_target(state, attacker_ref="沐瑞安", target_ref=boss.combatant_id, cast_id=cast_id)
        self.assertTrue(fb_miss.ok, fb_miss.error)
        self.assertIn("火焰箭（法术攻击结算）", fb_miss.tool_result.summary)
        self.assertNotIn("（动作）", fb_miss.tool_result.summary)
        self.assertNotIn("伤害 0", fb_miss.tool_result.summary)

        # 3) 被动豁免与死亡豁免绝不误标（动作）
        with patch("game_logic.random.randint", return_value=12):
            sv = service.roll_saving_throw(state, target_ref="沐瑞安", save_name="wisdom", dc=13)
        self.assertNotIn("动作", sv.tool_result.summary)

        logic.update_target_hp("沐瑞安", -state.get_active_char().hp_current)
        with patch("game_logic.random.randint", return_value=14):
            ds = service.roll_death_save(state, character_ref="沐瑞安")
        self.assertTrue(ds.ok, ds.error)
        self.assertNotIn("动作", ds.tool_result.summary)

        # 4) 验证 DMEngine._ensure_feature_annotations 自动补齐漏写的 **法术｜...**（不重复追加已有标记）
        raw_prose = "沐瑞安踏前一步，低沉吐出威严音节逼迫格鲁姆沙弃械跪地。"
        fake_results = [
            {
                "tool_name": "magic.cast_spell",
                "status": "success",
                "summary": "沐瑞安 施放 命令术（动作 · 消耗 1 环法术位，余 0/2） | 格鲁姆沙 感知豁免 9 vs DC 13 -> 失败",
                "payload": {
                    "caster_name": "沐瑞安",
                    "spell_name": "Command",
                    "spell_name_display": "命令术",
                    "effect_resolution": "completed",
                },
            }
        ]
        annotated = DMEngine._ensure_feature_annotations(raw_prose, fake_results)
        self.assertIn("**法术｜沐瑞安 施放 命令术（动作 · 消耗 1 环法术位，余 0/2）**", annotated)
        # 幂等校验：模型已写时不重复追加
        self.assertEqual(DMEngine._ensure_feature_annotations(annotated, fake_results), annotated)

    def test_downed_party_with_standing_companion_advances_one_round_with_auto_death_saves_and_nat20_revival(self) -> None:
        state = build_test_state(True)
        state.campaign.selected_adventure_id = "mod-waterdeep-vault"
        hero = state.get_active_char()
        hero.name = "沐瑞安"
        hero.hp_current = 9
        hero.hp_max = 9

        paladin = Character(name="沐诗雨", class_name="Paladin", level=1, hp_current=11, hp_max=11, ac=16)
        state.characters[paladin.character_id] = paladin

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        comp = service.recruit_companion(state, name="雷纳尔·无冬", template_ref="mod-npc-renaer-neverember", role="无冬家贵族剑客")
        self.assertTrue(comp.ok, comp.error)
        renaer_id = comp.payload["actor_id"]

        logic = GameLogic(state)
        enc = logic.start_encounter(["半兽人审讯官格鲁姆沙"], enemy_hp=35, enemy_ac=12)
        boss = next(c for c in enc.combatants.values() if c.side == "enemy")
        logic.set_initiative(renaer_id, 20)
        logic.set_initiative(hero.character_id, 18)
        logic.set_initiative(paladin.character_id, 15)
        logic.set_initiative(boss.combatant_id, 10)

        # 精确复现存档《看看呢》卡住现场：两名正式队员 0 HP 昏迷，雷纳尔 66/66 站立，当前停在已用完动作的格鲁姆沙身上
        logic.update_target_hp(hero.character_id, -9)
        logic.update_target_hp(paladin.character_id, -11)
        logic.add_status(paladin.character_id, "Stunned")
        enc.current_combatant_id = boss.combatant_id
        enc.turn_action_used = True
        enc.round_number = 3

        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        # 1) advance_turn 必须保留在可用工具内（因为友方同行盟友雷纳尔仍在作战）
        allowed_now = engine._allowed_tools_for_state(state)
        self.assertIn("advance_turn", allowed_now)

        # 2) 点击“继续战斗，结算到下一位玩家行动。” -> 推进至雷纳尔 -> 雷纳尔三连击 + advance_turn 自动结算两人死亡豁免 -> 格鲁姆沙反击 + advance_turn -> 单轮有界收束
        model = RecordingCombatModel([
            AIMessage(content="", tool_calls=[{"id": "a0", "name": "advance_turn", "args": {}}]),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "r1", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": boss.combatant_id, "attack_name": "匕首", "attack_bonus": 5, "damage_expression": "1d4+3", "damage_type": "piercing"}},
                    {"id": "r2", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": boss.combatant_id, "attack_name": "刺剑", "attack_bonus": 5, "damage_expression": "1d8+3", "damage_type": "piercing"}},
                    {"id": "r3", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": boss.combatant_id, "attack_name": "刺剑", "attack_bonus": 5, "damage_expression": "1d8+3", "damage_type": "piercing"}},
                    {"id": "r4", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "b1", "name": "attack_target", "args": {"attacker_ref": boss.combatant_id, "target_ref": renaer_id, "attack_name": "铁钉头锤", "attack_bonus": 4, "damage_expression": "1d8+2", "damage_type": "bludgeoning"}},
                    {"id": "b2", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(content="雷纳尔快剑连刺逼退格鲁姆沙，昏迷中的兄妹二人仍在生死边缘挣扎。"),
        ])
        engine._model = model
        with patch("game_logic.random.randint", side_effect=lambda a, b: min(b, 12)):
            res = engine.run_turn(state, "继续战斗，结算到下一位玩家行动。")
        self.assertEqual(res.turn_status, "completed", res.response)
        after_state = res.game_state
        # 雷纳尔确实打出伤害，格鲁姆沙确实反击，且沐瑞安与沐诗雨各自自动完成了第 4 轮死亡豁免（14 >= 10 -> 成功 1/3）
        after_boss = after_state.encounter.combatants[boss.combatant_id]
        self.assertLess(after_boss.hp_current, 35)
        self.assertEqual(after_state.characters[hero.character_id].death_save_successes, 1)
        self.assertEqual(after_state.characters[paladin.character_id].death_save_successes, 1)
        # 即使模型正文未手写死亡豁免徽标，_finalize_turn 也会自动补齐两条公开死亡豁免骰点
        self.assertIn("沐瑞安 死亡豁免", res.response)
        self.assertIn("沐诗雨 死亡豁免", res.response)

        # 3) 验证死亡豁免掷出自然 20 时：advance_turn 立即让角色恢复 1 HP 苏醒并把行动权交回该玩家角色！
        with patch("game_logic.random.randint", return_value=20):
            adv_nat20 = service.advance_turn(after_state)
        self.assertTrue(adv_nat20.ok, adv_nat20.error)
        revived_hero = after_state.characters[hero.character_id]
        self.assertEqual(revived_hero.hp_current, 1)
        self.assertEqual(revived_hero.defeat_state, "active")
        self.assertEqual(after_state.encounter.get_current_combatant().linked_character_id, hero.character_id)


if __name__ == "__main__":
    unittest.main()
