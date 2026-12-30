import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
os.environ["DM_AGENT_SKIP_DOTENV"] = "1"

from fastapi.testclient import TestClient
from game_logic import DiceRoller, GameLogic
from level_up_engine import apply_character_level_up
import main
from models import Character, GameState, Stats
from rest_rules import take_short_rest
from rules_catalog import RuleCatalog
from spell_resolution import cast_spell
import storage as storage_module
from storage import GameStorage


class Species2024TraitsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = RuleCatalog()

    def test_human_versatile_feat_and_skillful_and_elf_lineage_keen_senses_and_fey_ancestry(self):
        # 1. Human Bard with Noble (Skilled) + Versatile (Musician) + Skillful (Insight)
        bard = Character(
            character_id="char-human-bard",
            name="沐瑞安",
            gender="男",
            species="Human",
            species_choices={"origin_feat": "Musician", "skill": "Insight"},
            background_name="Noble",
            class_name="Bard",
            level=1,
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=12, wisdom=10, charisma=15),
            skill_proficiencies={"Deception": 1, "Performance": 1, "Sleight of Hand": 1, "Insight": 1},
            spells={"cantrips": ["恶言相加", "交友术"], "prepared": ["命令术", "不谐低语", "塔莎狂笑术", "易容术"]},
            starter_option_id="package_b",
        )
        self.rules.apply_builder_defaults(bard)
        self.assertEqual(self.rules.validate_character(bard, for_creation=True), [])
        self.assertIn("Musician", bard.feats)
        self.assertEqual(bard.skill_proficiencies.get("Insight"), 1)

        # 2. Elf Paladin with Acolyte + High Elf Lineage + Keen Senses (Perception)
        paladin = Character(
            character_id="char-elf-paladin",
            name="沐诗雨",
            gender="女",
            species="Elf",
            species_choices={"lineage": "high_elf", "keen_senses_skill": "Perception", "spellcasting_ability": "CHA"},
            background_name="Acolyte",
            class_name="Paladin",
            level=1,
            stats=Stats(strength=15, dexterity=10, constitution=14, intelligence=8, wisdom=12, charisma=13),
            skill_proficiencies={"Athletics": 1, "Medicine": 1, "Perception": 1},
            spells={"cantrips": [], "prepared": ["至圣斩", "神恩"]},
            starter_option_id="package_b",
        )
        self.rules.apply_builder_defaults(paladin)
        # Paladin has 0 class cantrips, yet High Elf cantrip 魔法伎俩 passes validation cleanly!
        self.assertEqual(self.rules.validate_character(paladin, for_creation=True), [])
        self.assertIn("魔法伎俩", paladin.spells.cantrips)
        self.assertEqual(paladin.skill_proficiencies.get("Perception"), 1)
        self.assertEqual(paladin.darkvision_feet, 60)

        # Short rest triggers Human's Versatile -> Musician 【鼓舞之歌】!
        state = GameState(
            game_id="test-species-party",
            active_character_id=bard.character_id,
            characters={bard.character_id: bard, paladin.character_id: paladin},
        )
        rest_out = take_short_rest(state)
        self.assertTrue(state.characters[paladin.character_id].inspiration)
        self.assertIn("鼓舞之歌", rest_out["summary"])

        # Fey Ancestry grants automatic advantage against Charmed saving throws
        logic = GameLogic(state)
        save_res = logic.roll_saving_throw(
            paladin.character_id,
            "wisdom",
            modifier=3,
            dc=13,
            save_context="魅惑类人 Charmed",
        )
        self.assertEqual(save_res["roll_mode"], "advantage")

        # Leveling Elf Paladin to Lv.3 unlocks High Elf Detect Magic (侦测魔法) + 1/long-rest free cast resource!
        paladin.pending_level_ups = 2
        apply_character_level_up(self.rules, state, paladin, hp_method="average")
        apply_character_level_up(self.rules, state, paladin, hp_method="average", subclass_id="oath-of-devotion")
        self.assertEqual(paladin.level, 3)
        self.assertIn("侦测魔法", paladin.spells.prepared)
        self.assertIn("Species Spell: 侦测魔法", paladin.resources)
        self.assertEqual(paladin.resources["Species Spell: 侦测魔法"].current_value, 1)

        # DM state summary exposes species, lineage, darkvision, and species traits
        summary_txt = GameLogic(state).get_state_summary()
        self.assertIn("种族 人类", summary_txt)
        self.assertIn("种族 精灵（高等精灵）", summary_txt)
        self.assertIn("黑暗视觉 60尺", summary_txt)
        self.assertIn("Species Traits (沐诗雨)", summary_txt)

    def test_dwarf_toughness_halfling_luck_gnome_cunning_orc_relentless_and_tiefling_free_cast(self):
        # 1. Dwarf Fighter: +1 HP at Lv1, 120ft darkvision, poison resistance, Stonecunning, advantage vs Poisoned
        dwarf = Character(
            character_id="char-dwarf",
            name="索林",
            species="Dwarf",
            background_name="Guard",
            class_name="Fighter",
            level=1,
            stats=Stats(strength=15, dexterity=12, constitution=14, intelligence=8, wisdom=13, charisma=10),
            skill_proficiencies={"Insight": 1, "Intimidation": 1},
            starter_option_id="package_a",
        )
        self.rules.apply_builder_defaults(dwarf)
        # d10 (10) + CON (+2) + Dwarven Toughness (+1) = 13 HP; Guard gives Alert (+2 PB + 1 DEX = +3 Init)
        self.assertEqual(dwarf.hp_max, 13)
        self.assertEqual(dwarf.initiative_bonus, 3)
        self.assertEqual(dwarf.darkvision_feet, 120)
        self.assertIn("poison", dwarf.damage_resistances)
        self.assertEqual(dwarf.resources["Stonecunning"].max_value, 2)
        self.assertEqual(self.rules.validate_character(dwarf, for_creation=True), [])

        # 2. Halfling Rogue: Luck auto-rerolls natural 1 on D20 tests
        halfling = Character(
            character_id="char-halfling",
            name="皮平",
            species="Halfling",
            class_name="Rogue",
            level=1,
            stats=Stats(strength=8, dexterity=16, constitution=14, intelligence=12, wisdom=12, charisma=10),
        )
        # 3. Gnome Wizard: Gnomish Cunning gives advantage on INT/WIS/CHA saves
        gnome = Character(
            character_id="char-gnome",
            name="菲兹",
            species="Gnome",
            species_choices={"lineage": "forest_gnome", "spellcasting_ability": "INT"},
            class_name="Rogue",
            level=1,
            stats=Stats(strength=8, dexterity=14, constitution=14, intelligence=14, wisdom=12, charisma=10),
        )
        self.rules.apply_builder_defaults(gnome)
        self.assertIn("次级幻象", gnome.spells.cantrips)
        self.assertIn("动物交谈", gnome.spells.prepared)
        self.assertEqual(gnome.resources["Species Spell: 动物交谈"].current_value, 2)

        # 4. Orc Barbarian: Relentless Endurance locks 0 HP -> 1 HP once per long rest, Adrenaline Rush recovers on short rest
        orc = Character(
            character_id="char-orc",
            name="格罗姆",
            species="Orc",
            class_name="Barbarian",
            level=1,
            stats=Stats(strength=16, dexterity=14, constitution=14, intelligence=8, wisdom=10, charisma=10),
        )
        self.rules.apply_builder_defaults(orc)
        self.assertEqual(orc.darkvision_feet, 120)
        self.assertEqual(orc.resources["Relentless Endurance"].current_value, 1)

        # 5. Tiefling Fighter Lv.3 (non-caster class!) can cast Infernal Legacy Fire Bolt & free 1/LR Hellish Rebuke
        tiefling = Character(
            character_id="char-tiefling",
            name="扎瑞",
            species="Tiefling",
            species_choices={"legacy": "infernal", "spellcasting_ability": "CHA"},
            class_name="Fighter",
            subclass_id="champion",
            level=3,
            stats=Stats(strength=16, dexterity=12, constitution=14, intelligence=10, wisdom=10, charisma=14),
        )
        self.rules.apply_builder_defaults(tiefling)
        self.assertIn("fire", tiefling.damage_resistances)
        self.assertIn("奇术", tiefling.spells.cantrips)
        self.assertIn("火焰箭", tiefling.spells.cantrips)
        self.assertIn("炼狱叱喝", tiefling.spells.prepared)

        state = GameState(
            game_id="test-species-mechanics",
            active_character_id=halfling.character_id,
            characters={
                dwarf.character_id: dwarf,
                halfling.character_id: halfling,
                gnome.character_id: gnome,
                orc.character_id: orc,
                tiefling.character_id: tiefling,
            },
        )
        logic = GameLogic(state)

        # Halfling Luck rerolls natural 1 -> 15
        with patch.object(DiceRoller, "roll_d20", side_effect=[(1, 4, "1d20(1)+3"), (15, 18, "1d20(15)+3")]):
            sk_res = logic.roll_skill_check(halfling.character_id, "Stealth", modifier=3, dc=15)
        self.assertEqual(sk_res["natural"], 15)
        self.assertEqual(sk_res["total"], 18)
        self.assertTrue(sk_res["success"])
        self.assertIn("半身人【好运】重掷", sk_res["detail"])

        # Gnome Cunning auto-advantage on Wisdom save
        gnome_save = logic.roll_saving_throw(gnome.character_id, "wisdom", modifier=1, dc=12)
        self.assertEqual(gnome_save["roll_mode"], "advantage")

        # Orc Relentless Endurance prevents 0 HP knockout on non-massive lethal hit, then second hit knocks unconscious
        orc.hp_current = 8
        logic.update_target_hp(orc.character_id, -10)
        self.assertEqual(orc.hp_current, 1)
        self.assertEqual(orc.defeat_state, "active")
        self.assertEqual(orc.resources["Relentless Endurance"].current_value, 0)
        logic.update_target_hp(orc.character_id, -5)
        self.assertEqual(orc.hp_current, 0)
        self.assertEqual(orc.defeat_state, "unconscious")

        # Non-caster Forest Gnome Rogue casts Speak with Animals via free racial pool without any spell slots!
        cast_payload, _ = cast_spell(state, self.rules, gnome.character_id, "动物交谈")
        self.assertEqual(cast_payload["resolved_slot_level"], 0)
        # Apply cast_spell state commit check via tiefling free cast
        can_res = self.rules.can_cast_spell(tiefling, "炼狱叱喝")
        self.assertTrue(can_res["ok"])
        self.assertEqual(can_res["free_cast_resource"], "Species Spell: 炼狱叱喝")

    def test_builder_creation_options_preview_includes_species_traits_hp_and_spells(self):
        client = TestClient(main.app)

        # Dwarf Cleric preview: Dwarven Toughness (+1 HP per level) + Tremorsense + Poison resistance
        dwarf_resp = client.post(
            "/api/v1/rules/character-creation-options",
            json={
                "class_name": "Cleric",
                "species": "Dwarf",
                "origin_feat": "Magic Initiate (Cleric)",
                "species_choices": {},
                "level": 2,
                "stats": {
                    "strength": 10,
                    "dexterity": 12,
                    "constitution": 14,
                    "intelligence": 10,
                    "wisdom": 15,
                    "charisma": 10,
                },
            },
        )
        self.assertEqual(dwarf_resp.status_code, 200, dwarf_resp.text)
        dwarf_profile = dwarf_resp.json()
        # Level 2 Cleric (d8, CON +2): L1 = 8+2=10, L2 = 5+2=7 => 17 + 2 (Dwarven Toughness) = 19
        self.assertEqual(dwarf_profile["hp_max"], 19)
        self.assertEqual(dwarf_profile["species_preview"]["species_display"], "矮人")
        self.assertIn("poison", dwarf_profile["species_preview"]["damage_resistances"])

        # Human Bard preview with Versatile -> Tough (+2 HP/level) and Skillful -> Intimidation
        human_resp = client.post(
            "/api/v1/rules/character-creation-options",
            json={
                "class_name": "Bard",
                "species": "Human",
                "origin_feat": "Alert",
                "species_choices": {"origin_feat": "Tough", "skill": "Intimidation"},
                "level": 2,
                "stats": {
                    "strength": 8,
                    "dexterity": 14,
                    "constitution": 12,
                    "intelligence": 10,
                    "wisdom": 12,
                    "charisma": 15,
                },
            },
        )
        self.assertEqual(human_resp.status_code, 200, human_resp.text)
        human_profile = human_resp.json()
        # Level 2 Bard (d8, CON +1): L1 = 8+1=9, L2 = 5+1=6 => 15 + 4 (Tough 2*2) = 19
        self.assertEqual(human_profile["hp_max"], 19)
        self.assertIn("Intimidation", human_profile["species_preview"]["granted_skills"])
        self.assertEqual(human_profile["species_preview"]["extra_origin_feat"], "Tough")

        # High Elf Paladin preview: forced cantrip Prestidigitation (魔法伎俩)
        elf_resp = client.post(
            "/api/v1/rules/character-creation-options",
            json={
                "class_name": "Paladin",
                "species": "Elf",
                "origin_feat": "Magic Initiate (Cleric)",
                "species_choices": {
                    "lineage": "high_elf",
                    "keen_senses_skill": "Perception",
                    "spellcasting_ability": "CHA",
                },
                "level": 1,
                "stats": {
                    "strength": 15,
                    "dexterity": 10,
                    "constitution": 14,
                    "intelligence": 10,
                    "wisdom": 12,
                    "charisma": 14,
                },
            },
        )
        self.assertEqual(elf_resp.status_code, 200, elf_resp.text)
        elf_profile = elf_resp.json()
        self.assertEqual(elf_profile["species_preview"]["subspecies_display"], "高等精灵")
        self.assertIn("魔法伎俩", elf_profile["forced_cantrips"])
        self.assertIn("Perception", elf_profile["species_preview"]["granted_skills"])

    def test_background_magic_initiate_cleric_syncs_cantrips_free_spell_and_survives_level_up(self):
        client = TestClient(main.app)
        builder_resp = client.get("/api/v1/rules/character-builder")
        self.assertEqual(builder_resp.status_code, 200)
        mi_opts = builder_resp.json().get("magic_initiate_options") or {}
        self.assertIn("Magic Initiate (Cleric)", mi_opts)
        cleric_c0 = {s["name"] for s in mi_opts["Magic Initiate (Cleric)"]["cantrips"]}
        cleric_c1 = {s["name"] for s in mi_opts["Magic Initiate (Cleric)"]["level1_spells"]}
        self.assertTrue({"神导术", "亡者丧钟"}.issubset(cleric_c0))
        self.assertIn("光导箭", cleric_c1)

        paladin = Character(
            character_id="char-shiyu-mi",
            name="沐诗雨",
            gender="女",
            species="Elf",
            species_choices={"lineage": "high_elf", "keen_senses_skill": "Perception", "spellcasting_ability": "CHA"},
            background_name="Acolyte",
            origin_feat="Magic Initiate (Cleric)",
            feat_choices={
                "origin": {
                    "feat_id": "Magic Initiate (Cleric)",
                    "spellcasting_ability": "CHA",
                    "cantrips": ["神导术", "亡者丧钟"],
                    "spell": "光导箭",
                }
            },
            class_name="Paladin",
            level=1,
            stats=Stats(strength=15, dexterity=10, constitution=13, intelligence=8, wisdom=12, charisma=14),
            skill_proficiencies={"Athletics": 1, "Medicine": 1, "Perception": 1},
            spells={"cantrips": [], "prepared": ["炽焰斩", "至圣斩"]},
            starter_option_id="package_a",
            starter_choice_ids={"holy_symbol": "amulet"},
        )
        self.rules.apply_builder_defaults(paladin)
        self.assertEqual(self.rules.validate_character(paladin, for_creation=True), [])
        self.assertEqual(set(paladin.spells.cantrips), {"魔法伎俩", "神导术", "亡者丧钟"})
        self.assertIn("光导箭", paladin.spells.prepared)
        self.assertIn("Species Spell: 光导箭", paladin.resources)
        self.assertEqual(paladin.resources["Species Spell: 光导箭"].current_value, 1)

        # Save DC & Spell Attack Bonus both use chosen CHA (+2) + PB (+2) -> DC 12, Attack +4
        toll_save = self.rules.get_spell_save_profile(paladin, "亡者丧钟")
        self.assertEqual(toll_save["casting_ability"], "charisma")
        self.assertEqual(toll_save["dc"], 12)
        bolt_atk = self.rules.get_spell_attack_profile(paladin, "光导箭", 1)
        self.assertEqual(bolt_atk["attack_bonus"], 4)

        # First Guiding Bolt cast (even with slot_level=1) consumes free 1/LR pool before Paladin slots!
        state = GameState(
            game_id="test-shiyu-mi-cast",
            active_character_id=paladin.character_id,
            characters={paladin.character_id: paladin},
        )
        payload1, _ = cast_spell(state, self.rules, paladin.character_id, "光导箭", slot_level=1)
        self.assertEqual(payload1["resolved_slot_level"], 0)
        self.assertEqual(payload1["free_cast_resource"], "Species Spell: 光导箭")
        self.assertEqual(state.characters[paladin.character_id].resources["Species Spell: 光导箭"].current_value, 0)
        self.assertEqual(state.characters[paladin.character_id].spells.slots["1"].used, 0)

        # Second Guiding Bolt cast consumes 1st-level Paladin spell slot
        payload2, _ = cast_spell(state, self.rules, paladin.character_id, "光导箭", slot_level=1)
        self.assertEqual(payload2["resolved_slot_level"], 1)
        self.assertEqual(state.characters[paladin.character_id].spells.slots["1"].used, 1)

        # Leveling up to Lv.2 preserves Magic Initiate cantrips, spell, and spent free-cast state
        state.characters[paladin.character_id].pending_level_ups = 1
        apply_character_level_up(self.rules, state, state.characters[paladin.character_id], hp_method="average")
        leveled = state.characters[paladin.character_id]
        self.assertEqual(leveled.level, 2)
        for c_name in ("魔法伎俩", "神导术", "亡者丧钟"):
            self.assertIn(c_name, leveled.spells.cantrips)
        self.assertIn("光导箭", leveled.spells.prepared)
        self.assertEqual(leveled.resources["Species Spell: 光导箭"].current_value, 0)
        self.assertEqual(leveled.resources["Species Spell: 光导箭"].max_value, 1)


if __name__ == "__main__":
    unittest.main()
