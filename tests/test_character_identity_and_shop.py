import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")
os.environ.setdefault("RAG_AUTO_CONTEXT_RESULTS", "0")

import main as api  # noqa: E402
import storage as storage_mod  # noqa: E402
from game_logic import GameLogic  # noqa: E402
from models import Character, GameState, stable_id  # noqa: E402
from starter_shop import get_shop_catalog  # noqa: E402


def _sample_character_payload(name: str, class_name: str = "Fighter") -> dict:
    if class_name == "Wizard":
        return {
            "name": name,
            "species": "Elf",
            "background_name": "Sage",
            "origin_feat": "Magic Initiate (Wizard)",
            "class_name": "Wizard",
            "level": 1,
            "equipment_mode": "starter_package",
            "starter_option_id": "",
            "starter_choice_ids": {},
            "ability_generation_method": "point_buy",
            "stats": {
                "strength": 8,
                "dexterity": 14,
                "constitution": 13,
                "intelligence": 15,
                "wisdom": 12,
                "charisma": 10,
            },
            "skill_proficiencies": {
                "Arcana": 1,
                "History": 1,
                "Investigation": 1,
                "Insight": 1,
            },
            "spells": {
                "cantrips": ["法师之手", "火焰箭", "光亮术"],
                "prepared": ["护盾术", "魔法飞弹", "睡眠术", "侦测魔法"],
            },
        }
    return {
        "name": name,
        "species": "Human",
        "background_name": "Soldier",
        "origin_feat": "Savage Attacker",
        "class_name": "Fighter",
        "level": 1,
        "equipment_mode": "custom_purchase",
        "custom_purchase_items": [
            {"item_id": "chain_mail", "quantity": 1},
            {"item_id": "longsword", "quantity": 1},
            {"item_id": "shield", "quantity": 1},
            {"item_id": "potion_of_healing", "quantity": 1},
        ],
        "ability_generation_method": "point_buy",
        "stats": {
            "strength": 15,
            "dexterity": 14,
            "constitution": 13,
            "intelligence": 10,
            "wisdom": 12,
            "charisma": 8,
        },
        "skill_proficiencies": {
            "Athletics": 1,
            "Intimidation": 1,
            "Perception": 1,
            "Survival": 1,
        },
    }


class CharacterIdentityAndShopTests(unittest.TestCase):
    def test_stable_id_does_not_collide_for_mixed_chinese_and_ascii_names(self) -> None:
        self.assertNotEqual(stable_id("char", "牧师1"), stable_id("char", "战士1"))
        self.assertNotEqual(stable_id("char", "测试A"), stable_id("char", "法师A"))
        self.assertEqual(stable_id("char", "Aria"), "char-aria")

    def test_duplicate_named_character_cards_do_not_overwrite_and_delete_independently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch.object(storage_mod, "CHAR_DIR", tmp_dir):
                temp_char_storage = storage_mod.CharacterStorage()
                with patch.object(api, "char_storage", temp_char_storage), TestClient(api.app) as client:
                    p1 = {
                        **_sample_character_payload("沐瑞安", "Fighter"),
                        "gender": "女",
                        "appearance": "银灰短发，左眉有一道浅剑痕",
                        "personality": "言辞干脆，思考时摩挲铜戒",
                        "backstory": "一直在追查雾港沉船之夜失踪的导师",
                    }
                    resp1 = client.post("/api/v1/characters", json=p1)
                    self.assertEqual(resp1.status_code, 200, resp1.text)
                    id1 = resp1.json()["character"]["character_id"]
                    self.assertEqual(resp1.json()["character"]["gender"], "女")

                    p2 = {**_sample_character_payload("沐瑞安", "Wizard"), "gender": "无性别"}
                    resp2 = client.post("/api/v1/characters", json=p2)
                    self.assertEqual(resp2.status_code, 200, resp2.text)
                    id2 = resp2.json()["character"]["character_id"]
                    self.assertEqual(resp2.json()["character"]["gender"], "无性别")

                    self.assertNotEqual(id1, id2)

                    listed = client.get("/api/v1/characters").json()["characters"]
                    self.assertEqual(len(listed), 2)
                    self.assertEqual({item["character_id"] for item in listed}, {id1, id2})
                    self.assertEqual([item["name"] for item in listed], ["沐瑞安", "沐瑞安"])

                    # GET detail enriches inventory, spells.options, and class_features descriptions
                    wizard_detail = client.get(f"/api/v1/characters/{id2}").json()
                    self.assertEqual(wizard_detail["class_name"], "Wizard")
                    self.assertTrue(len(wizard_detail["spells"]["options"]) > 0)
                    self.assertTrue(any(opt.get("description") for opt in wizard_detail["spells"]["options"]))
                    self.assertTrue(any(feat.get("description") for feat in wizard_detail["class_features"]))

                    fighter_detail = client.get(f"/api/v1/characters/{id1}").json()
                    self.assertEqual(fighter_detail["class_name"], "Fighter")
                    self.assertEqual(fighter_detail["gender"], "女")
                    self.assertIn("银灰短发", fighter_detail["appearance"])
                    self.assertIn("摩挲铜戒", fighter_detail["personality"])
                    self.assertIn("雾港沉船", fighter_detail["backstory"])
                    self.assertTrue(any(item.get("description") for item in fighter_detail["inventory"]))

                    # Inline persona edit updates saved card without rebuilding mechanics
                    patch_resp = client.post(
                        f"/api/v1/characters/{id1}/persona",
                        json={"personality": "冷静沉稳，从不轻易许诺"},
                    )
                    self.assertEqual(patch_resp.status_code, 200, patch_resp.text)
                    self.assertEqual(patch_resp.json()["character"]["personality"], "冷静沉稳，从不轻易许诺")
                    self.assertIn("银灰短发", patch_resp.json()["character"]["appearance"])

                    # State summary naturally exposes gender and persona on the character sheet snapshot
                    char_obj = Character.model_validate(patch_resp.json()["character"])
                    summary_text = GameLogic(GameState(characters={char_obj.character_id: char_obj})).get_state_summary()
                    self.assertIn("性别 女", summary_text)
                    self.assertIn("银灰短发", summary_text)
                    self.assertIn("冷静沉稳", summary_text)
                    self.assertIn("雾港沉船", summary_text)

                    # Deleting one card keeps the other same-named card intact
                    del_resp = client.delete(f"/api/v1/characters/{id1}")
                    self.assertEqual(del_resp.status_code, 200)
                    remaining = client.get("/api/v1/characters").json()["characters"]
                    self.assertEqual(len(remaining), 1)
                    self.assertEqual(remaining[0]["character_id"], id2)
                    self.assertEqual(remaining[0]["class_name"], "Wizard")

    def test_expanded_starter_shop_has_rich_items_and_descriptions(self) -> None:
        catalog = get_shop_catalog()
        self.assertGreaterEqual(len(catalog), 115)
        for item in catalog:
            self.assertTrue(
                str(item.get("description") or "").strip(),
                f"Shop item {item['id']} ({item['name']}) is missing description",
            )


if __name__ == "__main__":
    unittest.main()
