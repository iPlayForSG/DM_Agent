"""Regression tests for strict D&D 5e 2024 (XPHB) spell, class, feat, shop, and action-economy alignment."""

from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from action_service import GameActionService
from game_logic import GameLogic
from level_creation import options as level_options
from level_up_engine import LEVEL_UP_FEATS, apply_character_level_up, lookup_level_up_feat
from library import Library
from models import Character, Combatant, EncounterState, GameState, HidingState, InventoryItem, Stats
from rest_rules import take_short_rest
from rules_catalog import RuleCatalog
from spell_resolution import cast_spell
from starter_shop import get_shop_item
from utils.translate_spell_catalog import translate


class Dnd2024StrictRulesTests(unittest.TestCase):
    def setUp(self):
        self.rules = RuleCatalog()
        self.library = Library()

    def test_illusory_script_and_corrected_2024_spells_match_xphb(self):
        illusory = self.library.get_spell_details("迷幻手稿")
        self.assertEqual(illusory["nameEN"], "Illusory Script")
        vsm_prefix = re.findall(r"[VSM]", re.split(r"[（(]", illusory["components"])[0])
        self.assertEqual(vsm_prefix, ["S", "M"])
        self.assertEqual(set(illusory["classList"]), {"吟游诗人", "魔契师", "法师"})
        for cls_key in ("吟游诗人", "魔契师", "法师"):
            cls_names = {s["name"] for s in self.library.get_spells_by_class(cls_key)}
            self.assertIn("迷幻手稿", cls_names)

        # Casting Illusory Script (S, M — no Verbal component) must NOT break hiding!
        wizard = Character(
            character_id="char-wiz-hide",
            name="塞拉斯",
            class_name="Wizard",
            species="Human",
            background_name="Sage",
            origin_feat="Magic Initiate (Wizard)",
            level=1,
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=15, wisdom=12, charisma=10),
            skill_proficiencies={"Arcana": 1, "History": 1, "Investigation": 1, "Nature": 1},
        )
        self.rules.apply_builder_defaults(wizard)
        wizard.spells.cantrips = ["法师之手", "次级幻象", "火焰箭"]
        wizard.spells.prepared = ["迷幻手稿", "护盾术", "魔法飞弹", "侦测魔法"]
        wizard.hiding = HidingState(stealth_total=18, cover="three_quarters", reason="石柱遮蔽")
        state = GameState(
            game_id="game-strict-spell",
            active_character_id=wizard.character_id,
            characters={wizard.character_id: wizard},
        )
        payload, _ = cast_spell(state, self.rules, wizard.character_id, "迷幻手稿", slot_level=1)
        self.assertEqual(payload["spell_name"], "迷幻手稿")
        self.assertIsNotNone(state.characters[wizard.character_id].hiding)

        # Audit the remaining 12 XPHB-corrected spells
        darkness = self.library.get_spell_details("黑暗术")
        self.assertEqual(re.findall(r"[VSM]", re.split(r"[（(]", darkness["components"])[0]), ["V", "M"])

        pwh = self.library.get_spell_details("律令医疗")
        self.assertEqual(re.findall(r"[VSM]", re.split(r"[（(]", pwh["components"])[0]), ["V", "S"])

        self.assertEqual(self.library.get_spell_details("活力灵光")["school"], "防护")
        self.assertEqual(self.library.get_spell_details("石肤术")["school"], "变化")
        self.assertEqual(self.library.get_spell_details("托梦术")["range"], "自身")
        self.assertEqual(self.library.get_spell_details("神莓术")["range"], "触碰")
        self.assertIn("60", self.library.get_spell_details("龙类召唤术")["range"])
        self.assertEqual(self.library.get_spell_details("传讯术")["duration"], "1轮")
        self.assertEqual(self.library.get_spell_details("心灵之楔")["duration"], "立即")
        self.assertIn("1分钟", self.library.get_spell_details("问道自然")["duration"].replace(" ", ""))
        self.assertIn("10分钟", self.library.get_spell_details("木遁术")["duration"].replace(" ", ""))
        self.assertNotIn("", self.library.get_spell_details("吸血鬼之触")["classList"])

    def test_translate_rejects_vsm_or_school_mismatch_against_xphb_catalog(self):
        catalog = {
            "SPELL_DATABASE": {
                "法师": [
                    {
                        "name": "Illusory Script",
                        "nameEN": "Illusory Script",
                        "level": 1,
                        "school": "幻术",
                        "components": "S、M",
                        "concentration": False,
                        "ritual": True,
                    }
                ]
            }
        }
        bad_records = {
            "illusoryscript": {
                "name": "迷幻手稿",
                "nameEN": "Illusory Script",
                "level": 1,
                "school": "幻术",
                "castingTime": "1分钟或仪式",
                "range": "触碰",
                "duration": "10日",
                "components": "V、S、M（墨水）",
                "desc": "正文",
                "higherLevels": "",
                "concentration": False,
                "ritual": True,
                "classList": ["法师"],
                "translation_source": "test",
                "translation_source_sha256": "abc",
            }
        }
        with self.assertRaisesRegex(ValueError, "法术成分V/S/M与2024权威目录不一致"):
            translate(catalog, bad_records)

    def test_barbarian_2024_class_unarmored_defense_with_shield_and_short_rest_rage(self):
        barb = Character(
            character_id="char-barb-1",
            name="卡菈克",
            class_name="Barbarian",
            species="Goliath",
            background_name="Soldier",
            origin_feat="Savage Attacker",
            level=1,
            stats=Stats(strength=15, dexterity=14, constitution=14, intelligence=8, wisdom=10, charisma=10),
            skill_proficiencies={"Athletics": 1, "Intimidation": 1, "Perception": 1, "Survival": 1},
        )
        self.rules.apply_builder_defaults(barb)
        self.assertEqual(self.rules.validate_character(barb, for_creation=True), [])
        # Unarmored Defense without shield: 10 + 2 (DEX) + 2 (CON) = 14
        self.assertEqual(barb.ac, 14)
        self.assertIn("Rage", barb.resources)
        self.assertEqual(barb.resources["Rage"].max_value, 2)
        self.assertEqual(barb.resources["Rage"].short_rest_recovery, 1)

        # Equipping a Shield STILL preserves Barbarian 2024 Unarmored Defense (+2 -> AC 16)!
        barb.inventory.append(InventoryItem(name="Shield", type="armor", armor_class_bonus=2, is_equipped=True))
        barb.ac = self.rules._calculate_starting_ac(barb)
        from level_up_engine import _compute_formula_ac
        self.assertEqual(_compute_formula_ac(self.rules, barb), 16)

        # Short rest recovers 1 expended Rage in D&D 5e 2024 (not all 2)
        barb.resources["Rage"].current_value = 0
        state = GameState(
            game_id="game-barb-rest",
            active_character_id=barb.character_id,
            characters={barb.character_id: barb},
        )
        take_short_rest(state)
        self.assertEqual(state.characters[barb.character_id].resources["Rage"].current_value, 1)

        # Level 5 Barbarian has 4 XPHB subclasses and Fast Movement (+10 speed)
        barb_lv5 = Character(
            character_id="char-barb-5",
            name="卡菈克五级",
            class_name="Barbarian",
            species="Human",
            background_name="Soldier",
            origin_feat="Savage Attacker",
            level=5,
            subclass_id="path-of-the-world-tree",
            ability_increases={"4": ["strength", "constitution"]},
            stats=Stats(strength=15, dexterity=14, constitution=14, intelligence=8, wisdom=10, charisma=10),
            skill_proficiencies={"Athletics": 1, "Intimidation": 1, "Perception": 1, "Survival": 1},
        )
        self.rules.apply_builder_defaults(barb_lv5)
        self.assertEqual(barb_lv5.subclass_name, "世界树道途")
        self.assertEqual(barb_lv5.speed, 40)
        sub_ids = {s["id"] for s in level_options(self.rules, barb_lv5)["subclasses"]}
        self.assertEqual(
            sub_ids,
            {"path-of-the-berserker", "path-of-the-wild-heart", "path-of-the-world-tree", "path-of-the-zealot"},
        )

    def test_builder_2024_class_skills_backgrounds_species_feats_and_priest_pack(self):
        fighter = self.rules.get_class_def("Fighter")
        wizard = self.rules.get_class_def("Wizard")
        rogue = self.rules.get_class_def("Rogue")
        self.assertIn("Persuasion", fighter["skill_choices"])
        self.assertIn("Nature", wizard["skill_choices"])
        self.assertNotIn("Performance", rogue["skill_choices"])
        self.assertEqual(len(rogue["skill_choices"]), 10)

        # Every 2024 background must expose its 3 ability_options
        for bg in self.rules.data["backgrounds"]:
            self.assertEqual(len(bg.get("ability_options", [])), 3, f"{bg['name']} missing 3 ability_options")

        # Initial 4 species expose full 2024 traits
        self.assertEqual(self.rules.get_species("Human")["traits"], ["Resourceful", "Skillful", "Versatile"])
        self.assertIn("Dwarven Toughness", self.rules.get_species("Dwarf")["traits"])
        self.assertIn("Trance", self.rules.get_species("Elf")["traits"])
        self.assertIn("Naturally Stealthy", self.rules.get_species("Halfling")["traits"])

        # Priest's Pack is 33 GP in 2024 XPHB
        self.assertEqual(get_shop_item("priests_pack")["cost_gp"], 33)

        # Complete XPHB General + Epic Boon feat coverage + hyphenated aliases
        general_feats = [f for f in LEVEL_UP_FEATS if f["category"] == "general"]
        epic_boons = [f for f in LEVEL_UP_FEATS if f["category"] == "epic_boon"]
        self.assertGreaterEqual(len(general_feats), 42)
        self.assertEqual(len(epic_boons), 12)
        self.assertIsNotNone(lookup_level_up_feat("Fey-Touched"))
        self.assertIsNotNone(lookup_level_up_feat("Shadow-Touched"))
        self.assertEqual(lookup_level_up_feat("Charger")["name_display"], "冲锋手")
        self.assertEqual(lookup_level_up_feat("Boon of Fate")["name_display"], "扭曲命运恩惠")

    def test_potion_uses_bonus_action_in_combat_leaving_main_action_available(self):
        fighter = Character(
            character_id="char-f-pot",
            name="罗兰",
            class_name="Fighter",
            species="Human",
            background_name="Soldier",
            origin_feat="Savage Attacker",
            level=1,
            stats=Stats(strength=15, dexterity=14, constitution=13, intelligence=10, wisdom=12, charisma=8),
            skill_proficiencies={"Athletics": 1, "Intimidation": 1, "Perception": 1, "Persuasion": 1},
        )
        self.rules.apply_builder_defaults(fighter)
        fighter.inventory.append(InventoryItem(name="Potion of Healing", type="potion", quantity=1))
        fighter.inventory.append(InventoryItem(name="Healer's Kit", type="gear", quantity=1))

        state = GameState(
            game_id="game-potion-ba",
            active_character_id=fighter.character_id,
            characters={fighter.character_id: fighter},
        )
        logic = GameLogic(state)
        enc = logic.start_encounter(["地精斥候"], enemy_hp=10, enemy_ac=13)
        fighter_combatant = next(c for c in enc.combatants.values() if c.linked_character_id == fighter.character_id)
        enc.current_combatant_id = fighter_combatant.combatant_id
        service = GameActionService()
        pot_res = service.use_item(state, fighter.character_id, "Potion of Healing", quantity=1)
        self.assertEqual(pot_res["tool_result"].payload["action_cost"], "bonus_action")
        self.assertTrue(state.encounter.turn_bonus_action_used)
        self.assertFalse(state.encounter.turn_action_used)

        # Main action is STILL free on the same turn for a non-potion item (Utilize action) or attack!
        kit_res = service.use_item(state, fighter.character_id, "Healer's Kit", quantity=1)
        self.assertEqual(kit_res["tool_result"].payload["action_cost"], "action")
        self.assertTrue(state.encounter.turn_action_used)


if __name__ == "__main__":
    unittest.main()
