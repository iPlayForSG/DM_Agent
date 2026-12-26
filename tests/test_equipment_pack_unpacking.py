import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from action_service import GameActionService
from agent import DMAgent
from agent_tools import AgentToolService
from combat_flow import guidance, initial_flow
from game_logic import GameLogic
from library import Library, TERM_TRANSLATIONS
from models import Character, GameState, InventoryItem, Stats
from rules_catalog import RuleCatalog
from starter_shop import EQUIPMENT_PACK_CONTENTS, expand_equipment_pack, get_shop_item
from storage import GameStorage


class EquipmentPackUnpackingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = RuleCatalog()
        self.library = Library()
        self.tool_service = AgentToolService(
            rag_engine=None,
            monster_storage=None,
            rules_catalog=self.catalog,
        )
        self.action_service = GameActionService()

    def _build_bard(self) -> Character:
        bard = Character(
            name="沐瑞安",
            class_name="Bard",
            species="Human",
            background_name="Noble",
            origin_feat="Skilled",
            level=1,
            starter_option_id="package_a",
            starter_choice_ids={"musical_instrument": "lyre"},
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=10, wisdom=12, charisma=15),
            skill_proficiencies={"History": 1, "Persuasion": 1, "Performance": 1, "Sleight of Hand": 1, "Deception": 1},
            spells={"cantrips": ["交友术", "恶言相加"], "prepared": ["命令术", "不谐低语", "塔莎狂笑术", "迷幻手稿"]},
        )
        return self.catalog.apply_builder_defaults(bard)

    def _build_paladin(self) -> Character:
        paladin = Character(
            name="沐诗雨",
            class_name="Paladin",
            species="Elf",
            background_name="Acolyte",
            origin_feat="Magic Initiate (Cleric)",
            level=1,
            starter_option_id="package_a",
            starter_choice_ids={"holy_symbol": "amulet"},
            stats=Stats(strength=15, dexterity=10, constitution=13, intelligence=8, wisdom=12, charisma=14),
            skill_proficiencies={"Insight": 1, "Religion": 1, "Athletics": 1, "Persuasion": 1},
            spells={"cantrips": [], "prepared": ["炽焰斩", "至圣斩"]},
        )
        return self.catalog.apply_builder_defaults(paladin)

    def test_all_seven_phb2024_packs_expand_with_complete_chinese_metadata(self) -> None:
        self.assertEqual(len(EQUIPMENT_PACK_CONTENTS), 7)
        for pack_id in EQUIPMENT_PACK_CONTENTS:
            pack_def = get_shop_item(pack_id)
            self.assertIsNotNone(pack_def)
            for query in (pack_def["name"], TERM_TRANSLATIONS[pack_def["name"]]):
                expanded = expand_equipment_pack(query)
                self.assertIsNotNone(expanded, f"Failed to expand pack for query={query}")
                self.assertGreater(len(expanded), 5)
                for sub_entry, qty in expanded:
                    self.assertGreater(qty, 0)
                    self.assertIn(sub_entry["name"], TERM_TRANSLATIONS)
                    localized = self.library.localize_game_terms(sub_entry["name"])
                    self.assertNotEqual(localized, sub_entry["name"])
                    self.assertTrue(str(sub_entry.get("description") or "").strip())

    def test_create_new_game_unpacks_starter_packs_without_mutating_lobby_template(self) -> None:
        bard_template = self._build_bard()
        paladin_template = self._build_paladin()
        self.assertTrue(any(item.name == "Entertainer's Pack" for item in bard_template.inventory))
        self.assertTrue(any(item.name == "Priest's Pack" for item in paladin_template.inventory))

        agent = DMAgent.__new__(DMAgent)
        state = agent.create_new_game([bard_template, paladin_template], game_id="pack-test", title="拆包测试")

        # 大厅角色卡模板保持整洁套组展示，不被入局拆包污染
        self.assertTrue(any(item.name == "Entertainer's Pack" for item in bard_template.inventory))
        self.assertTrue(any(item.name == "Priest's Pack" for item in paladin_template.inventory))

        game_bard = state.characters[bard_template.character_id]
        game_paladin = state.characters[paladin_template.character_id]

        bard_items = {item.name: item for item in game_bard.inventory}
        self.assertNotIn("Entertainer's Pack", bard_items)
        self.assertEqual(bard_items["Bullseye Lantern"].quantity, 1)
        self.assertEqual(bard_items["Oil Flask"].quantity, 8)
        self.assertEqual(bard_items["Costume"].quantity, 3)
        self.assertEqual(bard_items["Rations"].quantity, 9)
        self.assertEqual(bard_items["Steel Mirror"].quantity, 1)
        self.assertEqual(bard_items["Tinderbox"].quantity, 1)
        # 钱币依然排列在背包末尾
        self.assertEqual(game_bard.inventory[-1].type, "currency")

        paladin_items = {item.name: item for item in game_paladin.inventory}
        self.assertNotIn("Priest's Pack", paladin_items)
        self.assertIn("Holy Water", paladin_items)
        self.assertEqual(paladin_items["Holy Water"].damage_expression, "2d8")
        self.assertEqual(paladin_items["Holy Water"].damage_type, "radiant")
        self.assertEqual(paladin_items["Lamp"].quantity, 1)
        self.assertEqual(paladin_items["Blanket"].quantity, 1)
        self.assertEqual(paladin_items["Rations"].quantity, 7)

    def test_midgame_add_pack_stacks_cleanly_and_preserves_custom_noted_items(self) -> None:
        bard = self._build_bard()
        self.catalog.unpack_character_equipment_packs(bard)
        bard.inventory.insert(
            4,
            InventoryItem(
                name="治疗药水",
                quantity=1,
                type="potion",
                notes="仓库暗箱搜出",
                rules_name="Potion of Healing",
                healing_expression="2d4+2",
            ),
        )
        state = GameState(
            game_id="loot-pack-test",
            active_character_id=bard.character_id,
            characters={bard.character_id: bard},
        )

        res = self.tool_service.add_inventory_item(state, bard.character_id, "盗贼套组", quantity=1)
        self.assertTrue(res.ok)
        self.assertTrue(res.payload.get("unpacked"))
        self.assertIn("盗贼套组", res.tool_result.summary)

        by_name = {item.name: item for item in bard.inventory}
        self.assertNotIn("Burglar's Pack", by_name)
        self.assertNotIn("盗贼套组", by_name)
        # 艺人套组 8 瓶燃油 + 盗贼套组 7 瓶燃油 = 15 瓶
        self.assertEqual(by_name["Oil Flask"].quantity, 15)
        # 艺人套组 9 天口粮 + 盗贼套组 5 天口粮 = 14 天
        self.assertEqual(by_name["Rations"].quantity, 14)
        self.assertEqual(by_name["Ball Bearings"].quantity, 1)
        self.assertEqual(by_name["Candle"].quantity, 10)
        self.assertEqual(by_name["Hooded Lantern"].quantity, 1)
        self.assertEqual(by_name["治疗药水"].notes, "仓库暗箱搜出")
        self.assertEqual(bard.inventory[-1].type, "currency")

    def test_state_summary_exposes_inventory_and_use_item_supports_chinese_and_aliases(self) -> None:
        bard = self._build_bard()
        paladin = self._build_paladin()
        self.catalog.unpack_character_equipment_packs(bard)
        self.catalog.unpack_character_equipment_packs(paladin)
        bard.inventory.insert(2, InventoryItem(name="Potion of Healing", type="potion", quantity=1))

        state = GameState(
            game_id="bilingual-use-test",
            active_character_id=bard.character_id,
            characters={
                bard.character_id: bard,
                paladin.character_id: paladin,
            },
        )
        logic = GameLogic(state)
        summary = logic.get_state_summary()
        self.assertIn("Inventory (沐瑞安):", summary)
        self.assertIn("牛眼提灯", summary)
        self.assertIn("燃油瓶×8", summary)
        self.assertIn("Inventory (沐诗雨):", summary)
        self.assertIn("圣水(2d8光耀)", summary)

        enc = logic.start_encounter(["下水道地精"], enemy_hp=10, enemy_ac=13)
        bard_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == bard.character_id)
        paladin_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == paladin.character_id)
        enc.current_combatant_id = bard_cmb.combatant_id

        combat_guide = guidance(state, initial_flow(state))
        self.assertIn("usable_items", combat_guide)
        self.assertIn("牛眼提灯", combat_guide)

        # 英文存储的 Potion of Healing 用中文别名“治愈药水”调用，依然精准识别为附赠动作并在归零后移除空条目
        pot_exec = self.tool_service.use_item(state, bard.character_id, "治愈药水", quantity=1, reason="战斗中饮用回血")
        self.assertTrue(pot_exec.ok, pot_exec.error)
        self.assertEqual(pot_exec.payload["action_cost"], "bonus_action")
        self.assertEqual(pot_exec.payload["quantity_remaining"], 0)
        self.assertTrue(state.encounter.turn_bonus_action_used)
        self.assertFalse(state.encounter.turn_action_used)
        self.assertFalse(any(item.name == "Potion of Healing" for item in bard.inventory))

        # 同一回合主动作仍可用中文简称“燃油”消耗英文存储的 Oil Flask
        oil_exec = self.tool_service.use_item(state, bard.character_id, "燃油", quantity=1, reason="泼洒燃油照明")
        self.assertTrue(oil_exec.ok, oil_exec.error)
        self.assertEqual(oil_exec.payload["action_cost"], "action")
        self.assertEqual(oil_exec.payload["quantity_remaining"], 7)
        self.assertTrue(state.encounter.turn_action_used)

        # 切到沐诗雨回合，使用中文“圣水”结算 Priest's Pack 拆出的 Holy Water
        enc.current_combatant_id = paladin_cmb.combatant_id
        enc.turn_action_used = False
        enc.turn_bonus_action_used = False
        hw_res = self.action_service.use_item(state, paladin.character_id, "圣水", quantity=1)
        self.assertEqual(hw_res["tool_result"].payload["action_cost"], "action")
        self.assertEqual(hw_res["tool_result"].payload["quantity_remaining"], 0)
        self.assertFalse(any(item.name == "Holy Water" for item in paladin.inventory))

    def test_storage_load_game_auto_unpacks_legacy_saved_packs(self) -> None:
        paladin = self._build_paladin()
        self.assertTrue(any(item.name == "Priest's Pack" for item in paladin.inventory))
        legacy_state = GameState(
            game_id="legacy-pack-save",
            active_character_id=paladin.character_id,
            characters={paladin.character_id: paladin},
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = GameStorage()
            original_path_fn = storage._get_path
            storage._get_path = lambda gid: os.path.join(tmpdir, f"{gid}.json")
            try:
                storage.save_game("legacy-pack-save", legacy_state)
                loaded = storage.load_game("legacy-pack-save")
            finally:
                storage._get_path = original_path_fn

        self.assertIsNotNone(loaded)
        loaded_paladin = loaded.characters[paladin.character_id]
        self.assertFalse(any(item.type == "pack" for item in loaded_paladin.inventory))
        self.assertTrue(any(item.name == "Holy Water" for item in loaded_paladin.inventory))


if __name__ == "__main__":
    unittest.main()
