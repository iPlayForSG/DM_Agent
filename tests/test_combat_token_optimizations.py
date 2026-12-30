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

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_tools import AgentToolService
import antigravity_transport
from combat_flow import guidance, initial_flow
from dm_engine import DMEngine
from dm_tools import ToolCatalog
from game_logic import GameLogic
from model_backends import ANTIGRAVITY_CLI_PROVIDER, CodingAgentCLIChatModel, compact_openai_tool_schema
from models import Character, InventoryItem, ResourcePool, Stats
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_antigravity_transport import FakeAcpProcess
from test_helpers import DummyRAGEngine, build_test_state


class RecordingCombatModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.captured_messages = []
        self.bound_tools = []

    def bind_tools(self, tools):
        self.bound_tools.append([t.name for t in tools])
        return self

    def bind(self, **_kwargs):
        return self

    def invoke(self, messages):
        self.captured_messages.append(list(messages))
        return self.responses.pop(0)


class CombatTokenOptimizationsTests(unittest.TestCase):
    def tearDown(self) -> None:
        antigravity_transport.close_antigravity_sessions()

    def test_acp_sends_tiny_tool_deltas_on_action_toggles_and_never_evicts_mid_turn_at_step_20(self) -> None:
        state = build_test_state(True)
        logic = GameLogic(state)
        logic.start_encounter(["地精"], enemy_hp=12, enemy_ac=13)

        engine = DMEngine(DummyRAGEngine(), enable_model=False, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        full_combat_names = set(engine._allowed_tools_for_state(state))
        state.encounter.turn_action_used = True
        spent_combat_names = set(engine._allowed_tools_for_state(state))
        # 附赠动作未用时，use_item 仍保持可用以支持攻击后饮用治疗药水
        self.assertIn("use_item", spent_combat_names)
        self.assertNotIn("attack_target", spent_combat_names)

        all_tools = ToolCatalog.build_tools(state, lambda _n, _a: "")
        tools_full = [compact_openai_tool_schema(convert_to_openai_tool(t)) for t in all_tools if t.name in full_combat_names]
        tools_spent = [compact_openai_tool_schema(convert_to_openai_tool(t)) for t in all_tools if t.name in spent_combat_names]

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
            msgs = [SystemMessage(content="DM 战斗规则"), HumanMessage(content="我挥剑攻击地精")]
            # Step 1: 完整工具表初始化
            _ = cli_model.bind(tools=tools_full).invoke(msgs)

            # 模拟前序已累积 19 步，验证第 20~22 步在同回合内绝不掐断热会话重开 session/new
            warm_bucket = next(iter(antigravity_transport._WARM_SESSIONS.values()))
            warm_sess = warm_bucket[0]
            warm_sess._active_prompt_steps = 19

            # Step 20: 主动作已消耗 -> 仅发送百余字符的 AVAILABLE_TOOLS_DELTA_JSON（disabled_tools），不重发 2 万字 Schema
            msgs.extend([
                AIMessage(content="", tool_calls=[{"id": "c1", "name": "attack_target", "args": {"attacker_ref": "a", "target_ref": "b"}}]),
                ToolMessage(content='{"ok":true}', tool_call_id="c1", name="attack_target"),
            ])
            _ = cli_model.bind(tools=tools_spent).invoke(msgs)

            # Step 21: advance_turn 后主动作恢复 -> 仅发送 re_enabled_tools 名称列表，0 字节重复 Schema
            msgs.extend([
                AIMessage(content="", tool_calls=[{"id": "c2", "name": "advance_turn", "args": {}}]),
                ToolMessage(content='{"ok":true}', tool_call_id="c2", name="advance_turn"),
            ])
            _ = cli_model.bind(tools=tools_full).invoke(msgs)

            methods = [r.get("method") for r in fake_proc.requests if "method" in r]
            self.assertEqual(methods.count("session/new"), 1)
            self.assertEqual(methods.count("session/close"), 0)

            prompts = [r["params"]["prompt"][0]["text"] for r in fake_proc.requests if r.get("method") == "session/prompt"]
            self.assertEqual(len(prompts), 3)
            self.assertNotIn("UPDATED_AVAILABLE_TOOLS_JSON:", prompts[1])
            self.assertIn("AVAILABLE_TOOLS_DELTA_JSON", prompts[1])
            self.assertIn('"disabled_tools"', prompts[1])
            self.assertNotIn('"added_tool_schemas"', prompts[1])
            self.assertLess(len(prompts[1]), 900)

            self.assertIn("AVAILABLE_TOOLS_DELTA_JSON", prompts[2])
            self.assertIn('"re_enabled_tools"', prompts[2])
            self.assertNotIn('"added_tool_schemas"', prompts[2])
            self.assertLess(len(prompts[2]), 900)

    def test_combat_entry_freezes_system_message_and_exposes_weapon_mastery_and_statblocks(self) -> None:
        state = build_test_state(True)
        hero = state.get_active_char()
        hero.name = "沐诗雨"
        hero.class_name = "Paladin"
        hero.stats = Stats(strength=16, dexterity=18, constitution=14, intelligence=8, wisdom=12, charisma=14)
        hero.initiative_bonus = 4
        hero.class_features = [{"name": "Weapon Mastery", "level": 1, "source": "XPHB", "origin": "Paladin"}]
        hero.inventory = [InventoryItem(name="Longsword", type="weapon", is_equipped=True, quantity=1)]

        ms = MonsterStorage()
        service = AgentToolService(DummyRAGEngine(), ms, RuleCatalog())
        reg = service.register_scene_actor(state, name="地精哨兵", source="下水道", template_ref="mon-mm25-goblin-warrior")
        self.assertTrue(reg.ok, reg.error)
        # register_scene_actor 直接返回匹配模板的动作速览，省去额外 lookup_rules
        self.assertIn("template_summary", reg.payload)
        self.assertTrue(reg.payload["template_summary"].get("actions"))

        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        model = RecordingCombatModel([
            AIMessage(
                content="",
                tool_calls=[{"id": "s1", "name": "start_encounter", "args": {"enemy_names": ["地精哨兵"]}}],
            ),
            AIMessage(content="长剑出鞘，双方在下水道石桥边骤然交锋。"),
        ])
        engine._model = model
        with patch("game_logic.random.randint", return_value=15):
            res = engine.run_turn(state, "我拔出长剑冲向地精哨兵开战！")
        self.assertEqual(res.turn_status, "completed")
        # 探索切入战斗时冻结首部 SystemMessage 以保住 100% KV Cache 前缀
        self.assertEqual(model.captured_messages[0][0].content, model.captured_messages[1][0].content)

        # start_encounter 返回结果及后续 get_state_summary 均直接包含在场怪物模板动作速览与长剑削弱精通
        tool_msg = next(m for m in model.captured_messages[1] if isinstance(m, ToolMessage))
        tool_data = json.loads(tool_msg.content)
        self.assertIn("combatant_statblocks", tool_data)
        self.assertIn("mon-mm25-goblin-warrior", tool_data["combatant_statblocks"])
        self.assertIn("削弱", tool_data["live_state"])
        # compact=True 不再在每步 ToolMessage 里重复注入冗长英文固定口令
        self.assertNotIn("Resolve only the input player's declared action", tool_data["live_state"])

        summary_after = GameLogic(res.game_state).get_state_summary()
        self.assertIn("Statblock [mon-mm25-goblin-warrior]", summary_after)

    def test_single_actor_micro_batch_collapses_actor_turn_and_stops_at_actor_boundary(self) -> None:
        state = build_test_state(True)
        hero = state.get_active_char()
        hero.name = "沐瑞安"
        hero.hp_current = 4
        hero.hp_max = 10
        hero.inventory = [InventoryItem(name="Dagger", type="weapon", is_equipped=True, quantity=1)]

        paladin = Character(
            name="沐诗雨",
            class_name="Paladin",
            level=1,
            hp_current=11,
            hp_max=11,
            ac=18,
            stats=Stats(strength=16, dexterity=10, constitution=13, intelligence=8, wisdom=12, charisma=14),
            resources={"Lay on Hands": ResourcePool(current_value=5, max_value=5, recovery="long_rest", display_name="圣疗")},
            inventory=[InventoryItem(name="Longsword", type="weapon", is_equipped=True, quantity=1)],
        )
        state.characters[paladin.character_id] = paladin

        logic = GameLogic(state)
        enc = logic.start_encounter(["地精A", "地精B"], enemy_hp=20, enemy_ac=12)
        goblins = [c for c in enc.combatants.values() if c.side == "enemy"]
        logic.set_initiative(paladin.character_id, 20)
        logic.set_initiative(goblins[0].combatant_id, 15)
        logic.set_initiative(hero.character_id, 10)
        logic.set_initiative(goblins[1].combatant_id, 5)

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        # 验证跨行动者尝试被截断在第一个 advance_turn：绝不让地精在沐诗雨掷骰前盲目出手
        cross_actor_calls = [
            {"id": "p1", "name": "use_feature", "args": {"actor_ref": "沐诗雨", "feature_name": "Lay on Hands", "action_cost": "bonus_action", "resource_name": "Lay on Hands", "resource_cost": 5}},
            {"id": "p2", "name": "adjust_hp", "args": {"target_ref": "沐瑞安", "amount": 5, "reason": "圣疗回血"}},
            {"id": "p3", "name": "attack_target", "args": {"attacker_ref": "沐诗雨", "target_ref": goblins[0].combatant_id, "attack_name": "Longsword"}},
            {"id": "p4", "name": "advance_turn", "args": {}},
            {"id": "g1", "name": "attack_target", "args": {"attacker_ref": goblins[0].combatant_id, "target_ref": "沐诗雨", "attack_bonus": 4, "damage_expression": "1d6+2"}},
        ]
        selected = engine._select_executable_tool_batch(cross_actor_calls, state=state)
        self.assertEqual([c["id"] for c in selected], ["p1", "p2", "p3", "p4"])

        # 实跑：沐诗雨 4 个工具 1 步完成 + 地精A 2 个工具 1 步完成 -> 交接给玩家沐瑞安，仅需 3 次模型请求（原需 7 次）！
        model = RecordingCombatModel([
            AIMessage(content="", tool_calls=cross_actor_calls),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "g1", "name": "attack_target", "args": {"attacker_ref": goblins[0].combatant_id, "target_ref": "沐诗雨", "attack_bonus": 4, "damage_expression": "1d6+2", "damage_type": "slashing"}},
                    {"id": "g2", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(content="沐诗雨圣疗稳住沐瑞安伤势并挥剑斩中地精，地精反扑未果，轮到沐瑞安行动。"),
        ])
        engine._model = model
        with patch("game_logic.random.randint", return_value=14):
            result = engine.run_turn(state, "继续推进先攻。")
        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(len(model.captured_messages), 3)
        self.assertEqual(result.game_state.characters[hero.character_id].hp_current, 9)
        self.assertEqual(result.game_state.characters[paladin.character_id].resources["Lay on Hands"].current_value, 0)
        self.assertEqual(result.game_state.encounter.get_current_combatant().linked_character_id, hero.character_id)

    def test_guardrails_pause_multiattack_on_dead_target_and_pause_advance_when_all_enemies_fall(self) -> None:
        state = build_test_state(True)
        hero = state.get_active_char()
        hero.name = "沐瑞安"
        hero.inventory = [InventoryItem(name="Dagger", type="weapon", is_equipped=True, quantity=1)]

        logic = GameLogic(state)
        enc = logic.start_encounter(["残血地精A", "残血地精B"], enemy_hp=3, enemy_ac=10)
        goblins = [c for c in enc.combatants.values() if c.side == "enemy"]
        # 加入一名具有多重攻击的 DM 同行盟友排在先攻第 1 位
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        comp_res = service.recruit_companion(
            state,
            name="雷纳尔",
            hp_max=66,
            ac=17,
            initiative_bonus=4,
            ability_scores={"strength": 12, "dexterity": 18, "constitution": 12, "intelligence": 14, "wisdom": 11, "charisma": 15},
        )
        self.assertTrue(comp_res.ok, comp_res.error)
        renaer_id = comp_res.payload["actor_id"]
        logic.set_initiative(renaer_id, 22)
        logic.set_initiative(goblins[1].combatant_id, 15)
        logic.set_initiative(hero.character_id, 10)
        logic.set_initiative(goblins[0].combatant_id, 8)
        enc.current_combatant_id = renaer_id
        enc.turn_order_started = True

        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        model = RecordingCombatModel([
            # Step 1: 雷纳尔尝试连刺残血地精A两剑并 advance_turn -> 第 1 剑击毙地精A后，护栏 2 自动暂停第 2 剑与 advance_turn
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "a1", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": goblins[0].combatant_id, "attack_bonus": 6, "damage_expression": "1d8+4", "damage_type": "piercing"}},
                    {"id": "a2", "name": "attack_target", "args": {"attacker_ref": renaer_id, "target_ref": goblins[0].combatant_id, "attack_bonus": 6, "damage_expression": "1d8+4", "damage_type": "piercing"}},
                    {"id": "a3", "name": "advance_turn", "args": {}},
                ],
            ),
            # Step 2: 雷纳尔动作已用完，推进回合到残血地精B
            AIMessage(content="", tool_calls=[{"id": "adv1", "name": "advance_turn", "args": {}}]),
            # Step 3: 残血地精B攻击未果并推进到沐瑞安，随后下一轮或由同批测试护栏 3：这里让残血地精B先被反杀测试护栏 3 —— 直接让雷纳尔推进到地精B，地精B推进到沐瑞安
            AIMessage(content="", tool_calls=[{"id": "adv2", "name": "advance_turn", "args": {}}]),
            AIMessage(content="雷纳尔一剑刺倒地精A，轮到沐瑞安面对最后一名残血地精B。"),
        ])
        engine._model = model
        with patch("game_logic.random.randint", return_value=12):
            result1 = engine.run_turn(state, "看雷纳尔出手。")
        self.assertEqual(result1.turn_status, "completed")

        # 核对 Step 2 收到的护栏 2 提示：a2 未执行且提示目标已倒下
        step2_tools = [json.loads(m.content) for m in model.captured_messages[1] if isinstance(m, ToolMessage)]
        self.assertEqual(len(step2_tools), 3)
        self.assertTrue(step2_tools[1].get("skipped"))
        self.assertIn("已被前一击击败倒下", step2_tools[1].get("notice", ""))

        # 紧接着沐瑞安回合：提交 [attack_target(残血地精B), advance_turn] -> 击毙最后一名敌人后，护栏 3 自动拦截 advance_turn 提示 end_encounter
        model2 = RecordingCombatModel([
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "b1", "name": "attack_target", "args": {"attacker_ref": hero.character_id, "target_ref": goblins[1].combatant_id, "attack_name": "Dagger"}},
                    {"id": "b2", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(content="", tool_calls=[{"id": "e1", "name": "end_encounter", "args": {}}]),
            AIMessage(content="沐瑞安甩出匕首解决最后一名地精，下水道重归寂静。"),
        ])
        engine._model = model2
        with patch("game_logic.random.randint", return_value=15):
            result2 = engine.run_turn(result1.game_state, "我挥匕首解决最后一名地精！")
        self.assertEqual(result2.turn_status, "completed")
        self.assertFalse(result2.game_state.encounter.active)

        m2_step2_tools = [json.loads(m.content) for m in model2.captured_messages[1] if isinstance(m, ToolMessage)]
        self.assertEqual(len(m2_step2_tools), 2)
        self.assertTrue(m2_step2_tools[1].get("skipped"))
        self.assertIn("end_encounter", m2_step2_tools[1].get("notice", ""))

    def test_oil_lantern_bardic_batch_pre_retrieval_spell_briefs_and_post_combat_session_gc(self) -> None:
        state = build_test_state(True)
        bard = state.get_active_char()
        bard.name = "沐瑞安"
        bard.class_name = "Bard"
        bard.level = 2
        bard.stats = Stats(strength=8, dexterity=14, constitution=12, intelligence=12, wisdom=10, charisma=16)
        bard.resources = {"Bardic Inspiration": ResourcePool(current_value=3, max_value=3, display_name="吟游激励")}
        bard.inventory = [
            InventoryItem(name="Dagger", type="weapon", is_equipped=True, quantity=2),
            InventoryItem(name="Oil Flask", type="gear", quantity=8),
            InventoryItem(name="Tinderbox", type="gear", quantity=1),
            InventoryItem(name="Bullseye Lantern", type="gear", quantity=1),
            InventoryItem(name="Costume", type="gear", quantity=3),
            InventoryItem(name="Bedroll", type="gear", quantity=1),
        ]

        paladin = Character(
            name="沐诗雨",
            class_name="Paladin",
            level=2,
            hp_current=18,
            hp_max=18,
            ac=18,
            stats=Stats(strength=16, dexterity=10, constitution=14, intelligence=10, wisdom=12, charisma=14),
            inventory=[InventoryItem(name="Longsword", type="weapon", is_equipped=True, quantity=1)],
        )
        paladin.spells.prepared = ["炽焰斩", "祝福术"]
        state.characters[paladin.character_id] = paladin
        state.combat_controllers[bard.character_id] = "player"
        state.combat_controllers[paladin.character_id] = "dm"

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        # 1) 零步战术道具预取：提及提灯与燃油瓶时直接返回 2024 权威条文
        pre_rag, pre_meta = engine._retrieve_rules("用附赠动作点燃提灯，然后向怪物投掷燃油瓶", state)
        self.assertTrue(pre_meta["used"])
        self.assertIn("Oil Flask", pre_rag)
        self.assertIn("Bullseye Lantern", pre_rag)
        self.assertIn("5点火焰伤害", pre_rag)

        logic = GameLogic(state)
        enc = logic.start_encounter(["稻草人"], enemy_hp=12, enemy_ac=11)
        scarecrow = next(c for c in enc.combatants.values() if c.side == "enemy")
        bard_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == bard.character_id)
        pal_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == paladin.character_id)
        logic.set_initiative(bard.character_id, 20)
        logic.set_initiative(paladin.character_id, 15)
        logic.set_initiative(scarecrow.combatant_id, 8)
        enc.current_combatant_id = bard_cmb.combatant_id
        enc.turn_order_started = True

        # 2) 战斗角色卡：剔除非战斗服装/铺盖噪声，附带战术道具规则；切到托管队友沐诗雨时附带法术单行摘要
        bard_guide = guidance(state, initial_flow(state))
        self.assertNotIn("Costume", bard_guide)
        self.assertNotIn("Bedroll", bard_guide)
        self.assertIn("沾满燃油", bard_guide)
        enc.current_combatant_id = pal_cmb.combatant_id
        pal_guide = guidance(state, initial_flow(state))
        self.assertIn("briefs", pal_guide)
        self.assertIn("炽焰斩", pal_guide)
        enc.current_combatant_id = bard_cmb.combatant_id

        # 3) 整轮两角色配合击杀稻草人：原本需 14~20 步，现仅需 3 次模型调用（沐瑞安5合一 -> 沐诗雨收尾4合一 -> 最终叙事）！
        bard_turn_batch = [
            {"id": "t1", "name": "use_item", "args": {"user_ref": "沐瑞安", "item_name": "Oil Flask", "reason": "投掷燃油瓶"}},
            {
                "id": "t2",
                "name": "roll_saving_throw",
                "args": {"target_ref": scarecrow.combatant_id, "save_name": "dexterity", "dc": 12, "source_ref": "沐瑞安", "reason": "泼洒燃油"},
            },
            {"id": "t3", "name": "add_status", "args": {"target_ref": scarecrow.combatant_id, "status": "沾满燃油"}},
            {
                "id": "t4",
                "name": "use_feature",
                "args": {
                    "actor_ref": "沐瑞安",
                    "feature_name": "吟游激励",
                    "action_cost": "bonus_action",
                    "target_ref": "沐诗雨",
                    "distance_feet": 20,
                    "target_can_perceive": True,
                    "reason": "在20尺内扬声鼓舞沐诗雨",
                },
            },
            {"id": "t5", "name": "advance_turn", "args": {}},
        ]
        self.assertEqual([c["id"] for c in engine._select_executable_tool_batch(bard_turn_batch, state=state)], ["t1", "t2", "t3", "t4", "t5"])

        bard.status_effects.append("恐慌")
        paladin_finish_batch = [
            {"id": "p1", "name": "adjust_hp", "args": {"target_ref": scarecrow.combatant_id, "amount": -12, "reason": "炽焰引燃燃油火焰易伤翻倍"}},
            {"id": "p2", "name": "remove_status", "args": {"target_ref": "沐瑞安", "status": "恐慌"}},
            {"id": "p3", "name": "end_encounter", "args": {}},
        ]

        model = RecordingCombatModel([
            AIMessage(content="", tool_calls=bard_turn_batch),
            AIMessage(content="", tool_calls=paladin_finish_batch),
            AIMessage(content="沐瑞安泼油助威，沐诗雨引火一剑焚毁稻草人。"),
        ])
        engine._model = model
        with patch("game_logic.random.randint", return_value=5):
            turn_res = engine.run_turn(state, "投掷燃油瓶并鼓舞诗雨！")
        self.assertEqual(turn_res.turn_status, "completed")
        self.assertEqual(len(model.captured_messages), 3)
        self.assertFalse(turn_res.game_state.encounter.active)
        self.assertEqual(len(turn_res.game_state.granted_dice), 1)
        self.assertNotIn("恐慌", turn_res.game_state.characters[bard.character_id].status_effects)

        # 4) 战后热会话残渣回收：活跃战斗期间（in_combat=True）累积 >=8 步工具仍保持复用，脱离战斗后（in_combat=False）自动轮换干净会话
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
                reasoning_effort="high",
                timeout_s=30,
            )
            ctx_t1 = {
                "game_id": "gc-test",
                "has_prev_pair": False,
                "curr_history_sig": "sig-1",
                "curr_user_input": "第一轮开战",
                "turn_tail": "状态1",
                "in_combat": True,
            }
            _ = cli_model.bind(session_context=ctx_t1).invoke([SystemMessage(content="规则"), HumanMessage(content="第一轮开战")])
            warm_sess = next(iter(antigravity_transport._WARM_SESSIONS.values()))[0]
            warm_sess._active_accumulated_tool_steps = 10

            # 仍在同一场活跃战斗中（in_combat=True）：继续复用热会话，不中途冷启动打断战斗节奏
            ctx_t2_combat = {
                "game_id": "gc-test",
                "has_prev_pair": True,
                "prev_history_sig": "sig-1",
                "prev_user_input": "第一轮开战",
                "prev_assistant_reply": "海雾笼罩着旧码头。",
                "curr_history_sig": "sig-2",
                "curr_user_input": "第二轮继续攻击",
                "turn_tail": "状态2",
                "in_combat": True,
            }
            _ = cli_model.bind(session_context=ctx_t2_combat).invoke([SystemMessage(content="规则"), HumanMessage(content="第二轮继续攻击")])
            self.assertEqual([r.get("method") for r in fake_proc.requests].count("session/new"), 1)

            # 战斗已结束进入探索回合（in_combat=False）且累计工具废料 >=8 步：自动关闭旧臃肿会话并建立干净新会话！
            ctx_t3_post_combat = {
                "game_id": "gc-test",
                "has_prev_pair": True,
                "prev_history_sig": "sig-2",
                "prev_user_input": "第二轮继续攻击",
                "prev_assistant_reply": "海雾笼罩着旧码头。",
                "curr_history_sig": "sig-3",
                "curr_user_input": "战后搜查房间",
                "turn_tail": "状态3",
                "in_combat": False,
            }
            _ = cli_model.bind(session_context=ctx_t3_post_combat).invoke([SystemMessage(content="规则"), HumanMessage(content="战后搜查房间")])
            self.assertEqual([r.get("method") for r in fake_proc.requests].count("session/new"), 2)
            self.assertEqual(warm_sess._active_accumulated_tool_steps, 0)

    def test_mid_combat_tool_pruning_undead_fortitude_disarm_batching_and_compact_combat_tail(self) -> None:
        from models import SpellSlot

        state = build_test_state(True)
        bard = state.get_active_char()
        bard.name = "沐瑞安"
        bard.inventory = [
            InventoryItem(name="Dagger", type="weapon", is_equipped=True, quantity=2),
            InventoryItem(name="Oil Flask", type="consumable", quantity=3),
            InventoryItem(name="Lyre", type="tool", quantity=1),
            InventoryItem(name="巨魔头骨巷旧酒馆正式地契", type="document", quantity=1),
            InventoryItem(name="黑网残笺", type="evidence", quantity=1),
            InventoryItem(name="旧宅铁钥匙", type="key", quantity=1),
        ]
        paladin = Character(
            name="沐诗雨",
            class_name="Paladin",
            level=2,
            hp_current=12,
            hp_max=18,
            ac=18,
            resources={"Divine Smite": ResourcePool(current_value=1, max_value=1, display_name="至圣斩（免费施法）")},
            inventory=[InventoryItem(name="Longsword", type="weapon", is_equipped=True, quantity=1)],
        )
        paladin.spells.slots = {"1": SpellSlot(total=2, used=2)}
        paladin.spells.prepared = ["炽焰斩", "雷鸣斩", "至圣斩"]
        state.characters[paladin.character_id] = paladin
        state.combat_controllers[bard.character_id] = "player"
        state.combat_controllers[paladin.character_id] = "dm"

        logic = GameLogic(state)
        enc = logic.start_encounter(["骷髅", "丧尸"], enemy_hp=10, enemy_ac=10)
        enemies = [c for c in enc.combatants.values() if c.side == "enemy"]
        skel, zomb = enemies[0], enemies[1]
        logic.set_initiative(bard.character_id, 20)
        logic.set_initiative(paladin.character_id, 15)
        logic.set_initiative(skel.combatant_id, 10)
        logic.set_initiative(zomb.combatant_id, 5)
        enc.turn_order_started = True
        zomb.hp_current = 0
        zomb.defeat_state = "dead"

        engine = DMEngine(DummyRAGEngine(), enable_model=False, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        # 1) 活跃先攻轮次内剥离非战术建档/招募/先攻工具，显著缩减冷启动工具表体积
        allowed = set(engine._allowed_tools_for_state(state))
        for non_tactical in ("record_world_entry", "save_monster_template", "recruit_companion", "register_scene_actor", "roll_initiative", "set_initiative"):
            self.assertNotIn(non_tactical, allowed)

        # 2) 已死亡尸体在每步实时快照中折叠为单行，且 compact guidance 剔除地契/钥匙/乐器与无槽位不可施放的法术摘要
        delta = logic.get_live_tactical_delta()
        self.assertIn(f"{zomb.name}[{zomb.combatant_id}](enemy): 已死亡", delta)
        bard_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == bard.character_id)
        pal_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == paladin.character_id)
        enc.current_combatant_id = bard_cmb.combatant_id
        bard_compact = guidance(state, initial_flow(state), compact=True)
        self.assertIn("Oil Flask", bard_compact)
        self.assertNotIn("正式地契", bard_compact)
        self.assertNotIn("黑网残笺", bard_compact)
        self.assertNotIn("旧宅铁钥匙", bard_compact)
        self.assertNotIn("Lyre", bard_compact)

        enc.current_combatant_id = pal_cmb.combatant_id
        pal_compact = guidance(state, initial_flow(state), compact=True)
        self.assertIn("至圣斩", pal_compact)  # 仍有免费施法次数，保留摘要
        self.assertNotIn("雷鸣斩: 1环", pal_compact)  # 1环法术位 0/2 且无免费次数，compact 步不再重复刷长描述

        # 3) 不死坚韧 [set_defeat_state, adjust_hp, advance_turn] 与 命令术：丢 [add_inventory_item, advance_turn] 单步合批不截断
        enc.current_combatant_id = skel.combatant_id
        disarm_batch = [
            {"id": "d1", "name": "add_inventory_item", "args": {"character_ref": skel.combatant_id, "item_name": "短弓", "quantity": -1}},
            {"id": "d2", "name": "advance_turn", "args": {}},
        ]
        self.assertEqual([c["id"] for c in engine._select_executable_tool_batch(disarm_batch, state=state)], ["d1", "d2"])
        undead_fort_batch = [
            {"id": "u1", "name": "set_defeat_state", "args": {"target_ref": zomb.combatant_id, "defeat_state": "active"}},
            {"id": "u2", "name": "adjust_hp", "args": {"target_ref": zomb.combatant_id, "amount": 1}},
            {"id": "u3", "name": "advance_turn", "args": {}},
        ]
        self.assertEqual([c["id"] for c in engine._select_executable_tool_batch(undead_fort_batch, state=state)], ["u1", "u2", "u3"])

        # 4) 连续战斗轮次复用热 ACP 会话时采用 compact_combat_turn_tail，避免每轮重灌整份探索 state_summary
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
                reasoning_effort="high",
                timeout_s=30,
            )
            c1 = {
                "game_id": "c-tail",
                "has_prev_pair": False,
                "curr_history_sig": "s1",
                "curr_user_input": "第一轮攻击",
                "turn_tail": "FULL_EXPLORATION_SUMMARY_" + ("X" * 5000),
                "compact_combat_turn_tail": "COMPACT_TACTICAL_DELTA_ONLY",
                "in_combat": True,
            }
            _ = cli_model.bind(session_context=c1).invoke([SystemMessage(content="规则"), HumanMessage(content="第一轮攻击")])
            c2 = {
                "game_id": "c-tail",
                "has_prev_pair": True,
                "prev_history_sig": "s1",
                "prev_user_input": "第一轮攻击",
                "prev_assistant_reply": "海雾笼罩着旧码头。",
                "curr_history_sig": "s2",
                "curr_user_input": "第二轮继续攻击",
                "turn_tail": "FULL_EXPLORATION_SUMMARY_" + ("X" * 5000),
                "compact_combat_turn_tail": "COMPACT_TACTICAL_DELTA_ONLY",
                "in_combat": True,
            }
            _ = cli_model.bind(session_context=c2).invoke([SystemMessage(content="规则"), HumanMessage(content="第二轮继续攻击")])
            prompt_2 = [r["params"]["prompt"][0]["text"] for r in fake_proc.requests if r.get("method") == "session/prompt"][-1]
            self.assertIn("COMPACT_TACTICAL_DELTA_ONLY", prompt_2)
            self.assertNotIn("FULL_EXPLORATION_SUMMARY_", prompt_2)


if __name__ == "__main__":
    unittest.main()
