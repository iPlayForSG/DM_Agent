import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
os.environ["DM_AGENT_SKIP_DOTENV"] = "1"

from adventure_service import apply_selected_adventure, get_catalog_adventure_hook, load_adventure_modules
from agent_tools import AgentToolService
from dm_engine import DMEngine
from dm_tools import ToolCatalog
from game_logic import GameLogic
from models import Character, GameState, Stats
from rest_rules import take_long_rest, take_short_rest
from rules_catalog import RuleCatalog
from storage import MonsterStorage


class CompanionAndModuleTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.monster_storage = MonsterStorage()
        cls.rules_catalog = RuleCatalog()
        cls.service = AgentToolService(None, cls.monster_storage, cls.rules_catalog)

    def _build_waterdeep_state(self) -> GameState:
        bard = Character(
            character_id="char-hero",
            name="沐瑞安",
            class_name="Bard",
            species="Human",
            level=1,
            hp_current=10,
            hp_max=10,
            ac=14,
            stats=Stats(strength=8, dexterity=14, constitution=14, intelligence=12, wisdom=10, charisma=16),
        )
        paladin = Character(
            character_id="char-sister",
            name="沐诗雨",
            class_name="Paladin",
            species="Human",
            level=1,
            hp_current=12,
            hp_max=12,
            ac=18,
            stats=Stats(strength=16, dexterity=10, constitution=14, intelligence=10, wisdom=12, charisma=14),
        )
        state = GameState(
            game_id="test-waterdeep",
            title="深水暗流测试",
            characters={bard.character_id: bard, paladin.character_id: paladin},
            primary_character_id=bard.character_id,
            active_character_id=bard.character_id,
        )
        hook = get_catalog_adventure_hook("mod-waterdeep-vault")
        self.assertIsNotNone(hook)
        state.campaign.available_adventures = [hook]
        apply_selected_adventure(state, hook)
        return state

    def test_all_builtin_modules_seed_valid_signature_npc_templates(self) -> None:
        modules = load_adventure_modules()
        self.assertGreaterEqual(len(modules), 6)
        for adv_id, mod in modules.items():
            templates = mod.get("monster_templates") or []
            self.assertGreater(len(templates), 0, f"{adv_id} should define signature monster_templates")

        state = self._build_waterdeep_state()
        self.assertIn("mod-npc-renaer-neverember", state.monster_templates)
        self.assertIn("mod-npc-grumshar", state.monster_templates)
        renaer_tmpl = state.monster_templates["mod-npc-renaer-neverember"]
        self.assertEqual(renaer_tmpl.challenge_rating, "3")
        self.assertEqual(renaer_tmpl.hp_max, 66)
        self.assertEqual(renaer_tmpl.ac, 17)

    def test_dm_engine_pre_injects_module_exclusive_npc_templates_at_zero_latency(self) -> None:
        state = self._build_waterdeep_state()
        engine = DMEngine(
            rag_engine=None,
            tool_service=self.service,
            enable_model=False,
        )
        text, meta = engine._retrieve_rules("我和雷纳尔推开下水道铁栅潜入眼魔哨站", state=state)
        self.assertTrue(meta["used"])
        self.assertIn("mod-npc-renaer-neverember", meta["monster_templates"])
        self.assertIn("mod-npc-grumshar", meta["monster_templates"])
        self.assertIn("[模组专属人物/怪物模板] 瑞纳尔·无烬", text)

    def test_temporary_companion_upgrades_placeholder_auto_joins_combat_syncs_hp_rests_and_dismisses(self) -> None:
        state = self._build_waterdeep_state()
        # Simulate an earlier mistaken Noble registration (9 HP)
        first = self.service.register_scene_actor(
            state,
            name="雷纳尔·无冬",
            template_ref="mon-mm25-noble",
            source="烛巷仓库",
        )
        self.assertTrue(first.ok)
        old_id = first.payload["actor"]["combatant_id"]
        self.assertEqual(state.scene_actors[old_id].hp_max, 9)

        # Recruiting as companion upgrades to canonical CR 3 Swashbuckler (66 HP, AC 17) while keeping actor ID!
        recruited = self.service.recruit_companion(
            state,
            name="雷纳尔·无冬",
            role="竖琴手风流剑客 · 随队潜入下水道",
        )
        self.assertTrue(recruited.ok, recruited.error)
        self.assertEqual(recruited.payload["actor_id"], old_id)
        comp = state.scene_actors[old_id]
        self.assertTrue(comp.is_companion)
        self.assertEqual(comp.side, "ally")
        self.assertEqual(comp.monster_template_id, "mod-npc-renaer-neverember")
        self.assertEqual(comp.hp_max, 66)
        self.assertEqual(comp.hp_current, 66)
        self.assertEqual(comp.ac, 17)
        self.assertEqual(state.world.entries["npc-renaer-neverember"].fact.actor_id, old_id)

        # Starting an encounter automatically pulls the companion into initiative as side='ally'
        started = self.service.start_encounter(state, ["地精哨兵"], enemy_hp=10, enemy_ac=15)
        self.assertTrue(started.ok, started.error)
        self.assertIn(old_id, state.encounter.combatants)
        enc_ally = state.encounter.combatants[old_id]
        self.assertEqual(enc_ally.side, "ally")
        self.assertIsNotNone(enc_ally.initiative)

        # Damage in combat syncs back to state.scene_actors
        damaged = self.service.adjust_hp(state, old_id, -20, reason="地精冷箭")
        self.assertTrue(damaged.ok)
        self.assertEqual(state.encounter.combatants[old_id].hp_current, 46)
        self.assertEqual(state.scene_actors[old_id].hp_current, 46)

        self.assertTrue(self.service.end_encounter(state).ok)
        self.assertEqual(state.scene_actors[old_id].hp_current, 46)
        self.assertTrue(state.scene_actors[old_id].is_companion)

        # Short rest and long rest recover companion HP
        take_short_rest(state)
        self.assertGreater(state.scene_actors[old_id].hp_current, 46)
        take_long_rest(state)
        self.assertEqual(state.scene_actors[old_id].hp_current, 66)

        # Dismissing companion parts ways cleanly and prevents auto-joining next combat
        dismissed = self.service.dismiss_companion(state, "雷纳尔·无冬", reason="救回弗隆后返回无冬家宅")
        self.assertTrue(dismissed.ok, dismissed.error)
        self.assertFalse(state.scene_actors[old_id].is_companion)
        self.assertEqual(state.scene_actors[old_id].side, "neutral")

        next_combat = self.service.start_encounter(state, ["街头恶棍"], enemy_hp=11, enemy_ac=12)
        self.assertTrue(next_combat.ok)
        self.assertNotIn(old_id, state.encounter.combatants)

    def test_mid_campaign_formal_party_recruitment_and_departure_guard_protagonist(self) -> None:
        state = self._build_waterdeep_state()
        allowed = ToolCatalog.allowed_tool_names(state)
        self.assertIn("recruit_companion", allowed)
        self.assertIn("dismiss_companion", allowed)
        self.assertIn("recruit_party_character", allowed)
        self.assertIn("remove_party_character", allowed)

        recruited = self.service.recruit_party_character(
            state,
            name="艾拉·银羽",
            class_name="Rogue",
            species="Elf",
            background_name="Criminal",
            ability_generation_method="standard_array",
            ability_scores={
                "strength": 8,
                "dexterity": 15,
                "constitution": 14,
                "intelligence": 13,
                "wisdom": 12,
                "charisma": 10,
            },
            skill_proficiencies=["perception", "investigation", "insight", "acrobatics"],
            starter_option_id="package_a",
            reason="在酒馆结盟共同追查宝库",
        )
        self.assertTrue(recruited.ok, recruited.error)
        self.assertEqual(len(state.characters), 3)
        self.assertEqual(state.get_primary_character_id(), "char-hero")

        # Cannot remove the player's primary protagonist
        blocked = self.service.remove_party_character(state, "沐瑞安", reason="测试保护主控")
        self.assertFalse(blocked.ok)
        self.assertIn("主控主角", blocked.error)

        # Secondary formal member can depart cleanly
        departed = self.service.remove_party_character(state, "艾拉·银羽", reason="前往博德之门传递密信")
        self.assertTrue(departed.ok, departed.error)
        self.assertEqual(len(state.characters), 2)

    def test_concealed_companion_hides_true_statblock_from_player_projection(self) -> None:
        from player_projection import player_payload

        state = self._build_waterdeep_state()
        res = self.service.recruit_companion(
            state,
            name="内德",
            template_ref="mon-mm25-spy",
            role="衣衫褴褛的受困旅人",
            conceal_stats=True,
        )
        self.assertTrue(res.ok, res.error)
        comp_id = res.payload["actor_id"]
        # Authoritative backend state still holds real spy HP/AC for DM combat checks
        self.assertEqual(state.scene_actors[comp_id].hp_max, 27)
        # Player projection strips hidden HP, AC, template ID, and stats
        projected = player_payload({"game_state": state.model_dump(mode="json")})["game_state"]
        pub_comp = projected["scene_actors"][comp_id]
        self.assertIsNone(pub_comp["hp_max"])
        self.assertIsNone(pub_comp["ac"])
        self.assertIsNone(pub_comp["monster_template_id"])
        self.assertIsNone(pub_comp["stats"])
        self.assertEqual(pub_comp["inventory"], [])

    def test_actor_and_monster_inventories_support_tools_and_fog_of_war_projection(self) -> None:
        from inventory_narration import inventory_annotations
        from main import action_options_payload
        from models import PlayerGameSnapshot
        from player_projection import player_payload

        state = self._build_waterdeep_state()

        # 1. 同行盟友自动继承模板权威装备（如斥候：皮甲、长弓、短剑）并支持追加随身物品
        ally_res = self.service.recruit_companion(
            state,
            name="梅拉·苔风",
            template_ref="mon-mm25-scout",
            role="熟悉东郊地势的猎人向导",
            items=["治疗药水", "8 金币"],
        )
        self.assertTrue(ally_res.ok, ally_res.error)
        ally_id = ally_res.payload["actor_id"]
        ally_inv_names = [it.name for it in state.scene_actors[ally_id].inventory]
        self.assertIn("皮甲", ally_inv_names)
        self.assertIn("长弓", ally_inv_names)
        self.assertIn("短剑", ally_inv_names)
        self.assertIn("治疗药水", ally_inv_names)
        self.assertIn("金币", ally_inv_names)

        # 2. 中立 NPC 与参战敌方怪物同样具备完整后台物品栏（含密匙、药水、默认武器护甲）
        npc_res = self.service.register_scene_actor(
            state,
            name="酒窖守门人",
            source="酒窖前厅",
            template_ref="mon-mm25-bandit",
            items=["酒窖黄铜钥匙", "15 银币"],
        )
        self.assertTrue(npc_res.ok, npc_res.error)
        npc_id = npc_res.payload["actor"]["combatant_id"]
        self.assertIn("酒窖黄铜钥匙", [it.name for it in state.scene_actors[npc_id].inventory])

        spawn_res = self.service.spawn_monster_from_template(
            state,
            monster_ref="mon-mm25-goblin-warrior",
            quantity=1,
            custom_name="地精头领",
            items=["暗门铁钥匙", "治疗药水"],
        )
        self.assertTrue(spawn_res.ok, spawn_res.error)
        gob_id = spawn_res.payload["combatant_ids"][0]
        gob = state.encounter.combatants[gob_id]
        self.assertIn("弯刀", [it.name for it in gob.inventory])
        self.assertIn("暗门铁钥匙", [it.name for it in gob.inventory])
        # 打到半血以验证 D&D 2024 Bloodied（浴血）定性伤势
        gob.hp_current = 4

        # 3. 迷雾隐藏校验：玩家双通投影与 action-options 仅暴露同行盟友具体数值与物品，彻底隐去敌对/中立单位具体数值与物品
        pass1 = player_payload(state.model_dump(mode="json"))
        snapshot = PlayerGameSnapshot.model_validate(pass1)
        pass2 = player_payload(snapshot.model_dump(mode="json"))

        pub_ally = pass2["scene_actors"][ally_id]
        self.assertEqual(pub_ally["hp_max"], 16)
        self.assertEqual(pub_ally["ac"], 13)
        self.assertIn("长弓", [it["name"] for it in pub_ally["inventory"]])

        pub_npc = pass2["scene_actors"][npc_id]
        self.assertIsNone(pub_npc["hp_max"])
        self.assertIsNone(pub_npc["ac"])
        self.assertIsNone(pub_npc["stats"])
        self.assertEqual(pub_npc["inventory"], [])
        self.assertEqual(pub_npc["health_status"], "完好")

        pub_gob = pass2["encounter"]["combatants"][gob_id]
        self.assertIsNone(pub_gob["hp_current"])
        self.assertIsNone(pub_gob["hp_max"])
        self.assertIsNone(pub_gob["ac"])
        self.assertEqual(pub_gob["inventory"], [])
        self.assertEqual(pub_gob["health_band"], "bloodied")
        self.assertEqual(pub_gob["health_status"], "浴血")

        opts = action_options_payload(state)
        actor_by_ref = {a["ref"]: a for a in opts["actors"]}
        self.assertGreater(len(actor_by_ref[ally_id]["items"]), 0)
        self.assertEqual(actor_by_ref[npc_id]["items"], [])
        self.assertIsNone(actor_by_ref[npc_id]["hp_max"])
        self.assertEqual(actor_by_ref[gob_id]["items"], [])
        self.assertIsNone(actor_by_ref[gob_id]["ac"])

        # 4. 战后搜刮/交接（transfer_from_ref）与叙事物品标记防泄漏校验
        state.encounter.active = False
        before_loot = state.model_copy(deep=True)
        # 给隐藏 NPC 塞入秘密道具绝不能在玩家正文产生 **物品｜...** 剧透标记
        secret_add = self.service.add_inventory_item(state, character_ref=npc_id, item_name="密信", quantity=1)
        self.assertTrue(secret_add.ok, secret_add.error)
        self.assertEqual(inventory_annotations(before_loot, state), [])

        # 主角从地精头领身上搜出暗门铁钥匙：原子扣减地精库存并计入主角背包，生成主角公开拾取标记
        before_transfer = state.model_copy(deep=True)
        loot_res = self.service.add_inventory_item(
            state,
            character_ref="char-hero",
            item_name="暗门铁钥匙",
            quantity=1,
            transfer_from_ref=gob_id,
        )
        self.assertTrue(loot_res.ok, loot_res.error)
        self.assertNotIn("暗门铁钥匙", [it.name for it in state.encounter.combatants[gob_id].inventory])
        self.assertIn("暗门铁钥匙", [it.name for it in state.characters["char-hero"].inventory])
        annots = [marker for _, marker in inventory_annotations(before_transfer, state)]
        self.assertTrue(any("沐瑞安：暗门铁钥匙 +1" in m for m in annots))
        self.assertFalse(any("地精头领" in m for m in annots))

    def test_dm_template_gear_customization_variants_removals_and_combat_resolution(self):
        from main import action_options_payload
        from storage import MonsterStorage

        state = self._build_waterdeep_state()
        store = MonsterStorage()
        scout_tmpl = store.load_monster("mon-mm25-scout")
        self.assertIsNotNone(scout_tmpl)
        brief = store.format_template_brief(scout_tmpl)
        self.assertIn("默认装备(可按剧情增删替换): 皮甲、长弓、短剑", brief)

        # 1. 同行盟友风味升级：『紫杉长弓』自动替换模板通用『长弓』并继承 +4 / 1d8+2 穿刺，不产生两把弓
        comp_res = self.service.recruit_companion(
            state,
            name="梅拉·苔风",
            template_ref="mon-mm25-scout",
            role="丛林猎人向导",
            items=["紫杉长弓", "箭矢×20", "猎人行囊（干粮与火绒）", "8 银币"],
        )
        self.assertTrue(comp_res.ok, comp_res.error)
        meira_id = comp_res.payload["actor_id"]
        meira = state.scene_actors[meira_id]
        meira_names = [it.name for it in meira.inventory]
        self.assertIn("紫杉长弓", meira_names)
        self.assertNotIn("长弓", meira_names)
        self.assertIn("皮甲", meira_names)
        self.assertIn("短剑", meira_names)
        self.assertIn("箭矢", meira_names)
        self.assertIn("银币", meira_names)
        yew_bow = next(it for it in meira.inventory if it.name == "紫杉长弓")
        self.assertEqual(yew_bow.rules_name, "Longbow")
        self.assertEqual(yew_bow.attack_bonus, 4)
        self.assertEqual(yew_bow.damage_expression, "1d8+2")
        self.assertEqual(yew_bow.damage_type, "piercing")
        self.assertTrue(yew_bow.is_equipped)

        # 2. 按处境剔除或整套覆写：被缴械俘虏 replace_template_items=True 清空武器，轻装哨兵 remove_items 卸除盾与弓
        captive_res = self.service.register_scene_actor(
            state,
            name="被俘地精",
            template_ref="mon-mm25-goblin-warrior",
            source="审讯室",
            replace_template_items=True,
            items=["破麻绳脚镣"],
        )
        self.assertTrue(captive_res.ok, captive_res.error)
        captive = state.scene_actors[captive_res.payload["actor"]["combatant_id"]]
        self.assertEqual([it.name for it in captive.inventory], ["破麻绳脚镣"])

        # 3. start_encounter 支持 enemy_items 单步按敌人名称微调装备/减配/缴械
        enc_res = self.service.start_encounter(
            state,
            enemy_names=["地精头目", "地精暗哨", "赤手混混"],
            enemy_hp=12,
            enemy_ac=13,
            enemy_items={
                "地精头目": ["锯齿弯刀", "牢房铜钥匙", "12 银币"],
                "地精暗哨": ["-盾牌", "-短弓", "吹箭筒"],
                "赤手混混": [],
            },
        )
        self.assertTrue(enc_res.ok, enc_res.error)
        by_name = {c.name: c for c in state.encounter.combatants.values()}

        chief_items = {it.name: it for it in by_name["地精头目"].inventory}
        self.assertIn("锯齿弯刀", chief_items)
        self.assertNotIn("弯刀", chief_items)
        self.assertEqual(chief_items["锯齿弯刀"].attack_bonus, 4)
        self.assertEqual(chief_items["锯齿弯刀"].damage_expression, "1d6+2")
        self.assertIn("牢房铜钥匙", chief_items)

        sentry_names = [it.name for it in by_name["地精暗哨"].inventory]
        self.assertNotIn("盾牌", sentry_names)
        self.assertNotIn("短弓", sentry_names)
        self.assertIn("弯刀", sentry_names)
        self.assertIn("吹箭筒", sentry_names)
        self.assertEqual(by_name["赤手混混"].inventory, [])

        # 4. action-options 攻击菜单同步展示『紫杉长弓』，且非角色攻击可自动从定制武器读取命中与伤害
        opts = action_options_payload(state)
        meira_opt = next(a for a in opts["actors"] if a["ref"] == meira_id)
        atk_names = [a["name"] for a in meira_opt["attacks"]]
        self.assertIn("紫杉长弓", atk_names)
        self.assertNotIn("长弓", atk_names)

        state.encounter.current_combatant_id = meira_id
        state.encounter.turn_order_started = True
        atk_res = self.service.attack_target(
            state,
            attacker_ref=meira_id,
            target_ref=by_name["地精头目"].combatant_id,
            attack_name="紫杉长弓",
        )
        self.assertTrue(atk_res.ok, atk_res.error)
        self.assertEqual(atk_res.payload["attack_name"], "紫杉长弓")
        self.assertEqual(atk_res.payload["damage_expression"], "1d8+2")

        # 5. 跑团途中动态风味替换（replaces_item）与负数 quantity 移除/缴械
        rep_res = self.service.add_inventory_item(
            state,
            character_ref=meira_id,
            item_name="猎鹿短剑",
            replaces_item="短剑",
        )
        self.assertTrue(rep_res.ok, rep_res.error)
        after_rep_names = [it.name for it in state.encounter.combatants[meira_id].inventory]
        self.assertIn("猎鹿短剑", after_rep_names)
        self.assertNotIn("短剑", after_rep_names)

        disarm_res = self.service.add_inventory_item(
            state,
            character_ref=by_name["地精暗哨"].combatant_id,
            item_name="吹箭筒",
            quantity=-1,
        )
        self.assertTrue(disarm_res.ok, disarm_res.error)
        self.assertNotIn("吹箭筒", [it.name for it in by_name["地精暗哨"].inventory])


if __name__ == "__main__":
    unittest.main()
