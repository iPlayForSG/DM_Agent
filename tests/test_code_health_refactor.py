"""Regression tests for full-repository code health fixes (state deltas, rollback, taxonomy, damage modifiers, rests, and caches)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from langchain_core.messages import AIMessage

from action_options_view import parse_monster_action
from action_service import GameActionService
from agent_tools import AgentToolExecution, AgentToolService, reconcile_state_delta
from dm_engine import DMEngine
from game_logic import GameLogic
from models import Character, Combatant, GameState, InventoryItem, MonsterTemplate
from rules_catalog import RuleCatalog
from spell_effects import apply_rule
import storage
from storage import MonsterStorage
from taxonomy import (
    canonical_class_name,
    canonical_condition_name,
    canonical_origin_feat_name,
    hit_die_for_class,
    normalize_damage_type,
)
from test_helpers import DummyRAGEngine


class CodeHealthRefactorRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())

    def _make_character(
        self,
        name: str = "艾琳",
        class_name: str = "Fighter",
        hp_current: int = 12,
        hp_max: int = 20,
    ) -> Character:
        return Character(
            name=name,
            class_name=class_name,
            species="Human",
            level=2,
            hp_current=hp_current,
            hp_max=hp_max,
            ac=16,
        )

    def test_taxonomy_unifies_bilingual_variants_and_monster_action_necrotic(self):
        self.assertEqual(normalize_damage_type("暗蚀"), "necrotic")
        self.assertEqual(normalize_damage_type("黯蚀"), "necrotic")
        self.assertEqual(normalize_damage_type("坏死"), "necrotic")
        self.assertEqual(canonical_condition_name("擒抱"), "Grappled")
        self.assertEqual(canonical_condition_name("受擒"), "Grappled")
        self.assertEqual(canonical_condition_name("耳聋"), "Deafened")
        self.assertEqual(canonical_condition_name("石化"), "Petrified")
        self.assertEqual(canonical_class_name("魔契师"), "Warlock")
        self.assertEqual(canonical_class_name("邪术师"), "Warlock")
        self.assertEqual(hit_die_for_class("魔契师"), 8)
        self.assertEqual(canonical_origin_feat_name("坚韧"), "Tough")
        self.assertEqual(canonical_origin_feat_name("健壮"), "Tough")
        self.assertEqual(canonical_origin_feat_name("凶蛮打手"), "Savage Attacker")

        parsed = parse_monster_action("近战攻击检定：+4，触及5尺。命中：7（1d8 + 3）点暗蚀伤害。")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["damage_type"], "necrotic")

    def test_damage_modifiers_preserve_immunities_when_monster_also_has_vulnerabilities(self):
        state = GameState(game_id="dmg-mod-test")
        skeleton = MonsterTemplate(
            monster_id="test_skeleton",
            name="测试骷髅",
            hp_max=20,
            ac=13,
            damage_vulnerabilities=["钝击"],
            damage_immunities=["毒素"],
        )
        state.monster_templates[skeleton.monster_id] = skeleton
        logic = GameLogic(state)
        logic.start_encounter(["测试骷髅"], enemy_hp=20, enemy_ac=13)
        cmb = next(c for c in state.encounter.combatants.values() if c.side == "enemy")
        cmb.monster_template_id = skeleton.monster_id

        # Poison immunity must NOT be wiped out just because bludgeoning vulnerability is non-empty!
        poison_dmg, poison_note = logic._apply_target_damage_modifiers(cmb.combatant_id, 9, "poison")
        self.assertEqual(poison_dmg, 0)
        self.assertIn("免疫", poison_note)

        bludgeon_dmg, bludgeon_note = logic._apply_target_damage_modifiers(cmb.combatant_id, 5, "bludgeoning")
        self.assertEqual(bludgeon_dmg, 10)
        self.assertIn("易伤", bludgeon_note)

        # Saving throw damage via AgentToolService must also respect target immunities/vulnerabilities
        with patch("game_logic.random.randint", return_value=2):
            res = self.service.roll_saving_throw(
                state,
                target_ref=cmb.combatant_id,
                save_name="constitution",
                dc=15,
                damage_expression="6",
                damage_type="poison",
            )
        self.assertTrue(res.ok, res.error)
        self.assertEqual(cmb.hp_current, 20)

        # Spell effect rule damage must also respect target immunities/vulnerabilities
        caster = self._make_character()
        state.characters[caster.character_id] = caster
        rule = {
            "id": "holy_crush",
            "save": "dexterity",
            "effects": [{"kind": "damage", "dice": "1d4", "damage_type": "bludgeoning"}],
        }
        with patch("game_logic.random.randint", side_effect=[2, 4]):
            apply_rule(logic, caster, "神圣粉碎", [cmb.combatant_id], 1, rule, 15, 3)
        self.assertEqual(cmb.hp_current, 12)

    def test_companion_post_combat_healing_and_loot_survive_next_encounter(self):
        state = GameState(game_id="companion-archive-test")
        hero = self._make_character("沐瑞安", "Bard", hp_current=15, hp_max=18)
        state.characters[hero.character_id] = hero
        state.active_character_id = hero.character_id
        companion = Combatant(
            combatant_id="comp-guard",
            name="护卫老兵",
            side="ally",
            is_companion=True,
            hp_current=6,
            hp_max=20,
            ac=15,
        )
        state.scene_actors[companion.combatant_id] = companion

        logic = GameLogic(state)
        logic.start_encounter(["地精"], enemy_hp=7, enemy_ac=12)
        logic.update_target_hp("comp-guard", -2)
        self.assertEqual(state.encounter.combatants["comp-guard"].hp_current, 4)

        logic.end_encounter()
        self.assertTrue(state.encounter.archived_to_scene)
        self.assertEqual(state.scene_actors["comp-guard"].hp_current, 4)

        rest_exec = self.service.take_long_rest(state)
        self.assertTrue(rest_exec.ok, rest_exec.error)
        self.assertEqual(state.scene_actors["comp-guard"].hp_current, 20)
        logic.add_inventory_item("comp-guard", "治疗药水", quantity=1, item_type="consumable")

        # Starting the next encounter MUST NOT overwrite companion HP back to 4 or wipe the potion!
        logic.start_encounter(["豺狼人"], enemy_hp=11, enemy_ac=13)
        next_comp = state.encounter.combatants["comp-guard"]
        self.assertEqual(next_comp.hp_current, 20)
        self.assertTrue(
            any("治疗药水" in it.name or "Potion of Healing" in (it.rules_name or "") for it in next_comp.inventory)
        )

    def test_use_item_healing_potion_heals_character(self):
        state = GameState(game_id="potion-heal-test")
        hero = self._make_character("莱昂", "Fighter", hp_current=5, hp_max=22)
        hero.inventory.append(
            InventoryItem(
                name="治疗药水",
                rules_name="Potion of Healing",
                quantity=2,
                type="consumable",
                healing_expression="2d4+2",
            )
        )
        state.characters[hero.character_id] = hero
        state.active_character_id = hero.character_id

        with patch("game_logic.random.randint", return_value=3):
            res = self.service.use_item(state, user_ref=hero.character_id, item_name="治疗药水", quantity=1)
        self.assertTrue(res.ok, res.error)
        # 2d4+2 with die=3 -> 3 + 3 + 2 = 8 healed -> 5 + 8 = 13 HP
        self.assertEqual(hero.hp_current, 13)
        self.assertEqual(res.payload["healing_total"], 8)

        action_svc = GameActionService()
        with patch("game_logic.random.randint", return_value=4):
            local_res = action_svc.use_item(state, user_ref=hero.character_id, item_name="治疗药水", quantity=1)
        self.assertEqual(hero.hp_current, 22)
        self.assertEqual(local_res["tool_result"].payload["healing_total"], 10)

    def test_reconcile_state_delta_prunes_deleted_entities_and_captures_in_place_mutations(self):
        base = GameState(game_id="delta-reconcile")
        c1 = self._make_character("主角", "Fighter")
        c2 = self._make_character("临时队友", "Rogue")
        base.characters[c1.character_id] = c1
        base.characters[c2.character_id] = c2
        base.primary_character_id = c1.character_id
        base.scene_actors["comp-1"] = Combatant(
            combatant_id="comp-1",
            name="向导",
            side="ally",
            is_companion=True,
            hp_current=10,
            hp_max=10,
            ac=12,
        )

        # Simulate an earlier tool step modifying c2 and comp-1, then a later step deleting them
        accumulated = {
            "characters": {c2.character_id: {"hp_current": 5}},
            "scene_actors": {"comp-1": {"hp_current": 7}},
        }
        working = base.model_copy(deep=True)
        before = working.model_copy(deep=True)
        working.characters[c1.character_id].inspiration = True
        working.characters.pop(c2.character_id)
        working.scene_actors.pop("comp-1")

        delta = reconcile_state_delta(accumulated, before, working, {})
        self.assertTrue(delta["characters"][c1.character_id]["inspiration"])
        self.assertNotIn(c2.character_id, delta["characters"])
        self.assertNotIn("comp-1", delta["scene_actors"])

    def test_dm_engine_rolls_back_partial_state_mutation_when_tool_fails(self):
        state = GameState(game_id="rollback-test")
        hero = self._make_character("艾琳", "Fighter", hp_current=20, hp_max=20)
        state.characters[hero.character_id] = hero
        state.active_character_id = hero.character_id
        state.campaign.phase = "exploration"

        def buggy_partial_mutation_tool(s: GameState, **_kwargs) -> AgentToolExecution:
            next(iter(s.characters.values())).hp_current = 1
            s.adventure_log.append("不应残留的脏写入")
            return AgentToolExecution(ok=False, error="模拟中途校验失败")

        class TwoStepFakeModel:
            def __init__(self):
                self.calls = 0

            def bind(self, **_kwargs):
                return self

            def bind_tools(self, _tools):
                return self

            def invoke(self, _messages):
                self.calls += 1
                if self.calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "call-1",
                                "name": "adjust_hp",
                                "args": {"target_ref": hero.character_id, "amount": -5, "reason": "测试"},
                            }
                        ],
                    )
                return AIMessage(content="未能生效，艾琳毫发无伤。")

        engine = DMEngine(
            rag_engine=DummyRAGEngine(),
            tool_service=self.service,
            enable_model=True,
            checkpoint_mode="memory",
        )
        self.addCleanup(engine.close)
        engine._model = TwoStepFakeModel()
        with patch.object(self.service, "adjust_hp", side_effect=buggy_partial_mutation_tool):
            turn_res = engine.run_turn(state, "测试工具失败回滚")

        self.assertEqual(turn_res.turn_status, "completed")
        self.assertEqual(turn_res.game_state.characters[hero.character_id].hp_current, 20)
        self.assertEqual(turn_res.game_state.adventure_log, [])

    def test_monster_storage_reuses_catalog_across_instances_and_respects_patched_dir(self):
        s1 = MonsterStorage()
        s2 = MonsterStorage()
        self.assertEqual(len(s1.list_monster_summaries()), len(s2.list_monster_summaries()))
        s1._ensure_catalog_index()
        s2._ensure_catalog_index()
        self.assertIs(s1._templates_by_id, s2._templates_by_id)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(storage, "MONSTER_DIR", tmpdir):
                isolated = MonsterStorage()
                self.assertEqual(isolated.list_monster_summaries(), [])
                tmpl = MonsterTemplate(name="临时测试怪", hp_max=9, ac=11)
                isolated.save_monster(tmpl)
                reloaded = MonsterStorage()
                self.assertEqual(len(reloaded.list_monster_summaries()), 1)
                self.assertEqual(reloaded.load_monster(tmpl.monster_id).name, "临时测试怪")


if __name__ == "__main__":
    unittest.main()
