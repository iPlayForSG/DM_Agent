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
        self.assertIn("[模组专属人物/怪物模板] 雷纳尔·无冬", text)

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


if __name__ == "__main__":
    unittest.main()
