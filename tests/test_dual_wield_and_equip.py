import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["DM_AGENT_SKIP_DOTENV"] = "1"

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from agent_tools import AgentToolService
from dm_engine import DMEngine
from game_logic import DiceRoller, GameLogic
import main
from models import Character, GameState, InventoryItem, ResourcePool, Stats
from rules_catalog import RuleCatalog
from storage import GameStorage, MonsterStorage
import storage as storage_module
import test_helpers as fixtures


class DualWieldAndEquipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = RuleCatalog()
        cls.monsters = MonsterStorage()
        cls.service = AgentToolService(fixtures.DummyRAGEngine(), cls.monsters, cls.rules)

    def test_bard_light_dual_wield_uses_bonus_action_strips_positive_mod_and_batches_in_one_step(self):
        bard = Character(
            character_id="char-bard-dw",
            name="沐瑞安",
            species="Human",
            class_name="Bard",
            level=2,
            hp_current=15,
            hp_max=15,
            ac=13,
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=12, wisdom=10, charisma=16),
            inventory=[
                InventoryItem(name="Leather Armor", type="armor", quantity=1, is_equipped=True, armor_class_bonus=1),
                InventoryItem(
                    name="Dagger",
                    type="weapon",
                    quantity=3,
                    is_equipped=True,
                    properties=["Finesse", "Light", "Thrown"],
                ),
            ],
        )
        state = GameState(
            game_id="test-dw-bard",
            active_character_id=bard.character_id,
            characters={bard.character_id: bard},
        )
        logic = GameLogic(state)
        enc = logic.start_encounter(["骷髅"], enemy_hp=20, enemy_ac=12)
        bard_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == bard.character_id)
        skel_cmb = next(c for c in enc.combatants.values() if c.side == "enemy")
        enc.initiative_order = [bard_cmb.combatant_id, skel_cmb.combatant_id]
        enc.current_combatant_id = bard_cmb.combatant_id
        enc.turn_order_started = True
        logic._reset_turn_action_state(enc)

        # Confirm _select_executable_tool_batch batches [main attack, bonus offhand attack, advance_turn] together!
        batch_calls = [
            {"id": "1", "name": "attack_target", "args": {"attacker_ref": "沐瑞安", "target_ref": skel_cmb.combatant_id, "attack_name": "Dagger"}},
            {"id": "2", "name": "attack_target", "args": {"attacker_ref": "沐瑞安", "target_ref": skel_cmb.combatant_id, "attack_name": "Dagger", "action_cost": "bonus_action"}},
            {"id": "3", "name": "advance_turn", "args": {}},
        ]
        selected = DMEngine._select_executable_tool_batch(batch_calls, state)
        self.assertEqual(len(selected), 3)

        # Main-hand attack: Action, 1d4+2 piercing
        with patch.object(DiceRoller, "roll_d20", return_value=(15, 19, "[15]+4")), patch.object(
            DiceRoller, "roll", return_value=(5, "[3]+2")
        ) as mock_dmg1:
            r1 = self.service.attack_target(state, "沐瑞安", skel_cmb.combatant_id, attack_name="Dagger")
        self.assertTrue(r1.ok, r1.error)
        mock_dmg1.assert_called_once_with("1d4+2")
        self.assertEqual(r1.payload["action_cost"], "action")
        self.assertFalse(r1.payload["offhand_light"])
        self.assertIn("（匕首 · 动作）", r1.tool_result.summary)
        self.assertTrue(state.encounter.turn_action_used)
        self.assertFalse(state.encounter.turn_bonus_action_used)

        # Off-hand attack (even with default action_cost="auto"!): Bonus Action, 1d4 piercing (no +2 DEX mod!)
        with patch.object(DiceRoller, "roll_d20", return_value=(14, 18, "[14]+4")), patch.object(
            DiceRoller, "roll", return_value=(3, "[3]")
        ) as mock_dmg2:
            r2 = self.service.attack_target(state, "沐瑞安", skel_cmb.combatant_id, attack_name="Dagger")
        self.assertTrue(r2.ok, r2.error)
        mock_dmg2.assert_called_once_with("1d4")
        self.assertEqual(r2.payload["action_cost"], "bonus_action")
        self.assertTrue(r2.payload["offhand_light"])
        self.assertIn("（匕首 · 附赠动作 · 双持副手）", r2.tool_result.summary)
        self.assertTrue(state.encounter.turn_bonus_action_used)

        # Third attack in same turn is rejected
        r3 = self.service.attack_target(state, "沐瑞安", skel_cmb.combatant_id, attack_name="Dagger")
        self.assertFalse(r3.ok)

        # With Two-Weapon Fighting style, off-hand keeps +2 DEX modifier (1d4+2)
        logic._reset_turn_action_state(state.encounter)
        bard.feats.append("Two-Weapon Fighting")
        with patch.object(DiceRoller, "roll_d20", return_value=(15, 19, "[15]+4")), patch.object(
            DiceRoller, "roll", return_value=(5, "[3]+2")
        ):
            self.service.attack_target(state, "沐瑞安", skel_cmb.combatant_id, attack_name="Dagger")
        with patch.object(DiceRoller, "roll_d20", return_value=(15, 19, "[15]+4")), patch.object(
            DiceRoller, "roll", return_value=(5, "[3]+2")
        ) as mock_twf_dmg:
            r_twf = self.service.attack_target(state, "沐瑞安", skel_cmb.combatant_id, attack_name="Dagger")
        self.assertTrue(r_twf.ok, r_twf.error)
        mock_twf_dmg.assert_called_once_with("1d4+2")

    def test_skeleton_bludgeoning_vulnerability_doubles_mace_damage_and_shows_in_dm_summary(self):
        paladin = Character(
            character_id="char-pal-mace",
            name="沐诗雨",
            species="Elf",
            class_name="Paladin",
            level=2,
            hp_current=18,
            hp_max=18,
            ac=18,
            stats=Stats(strength=15, dexterity=10, constitution=13, intelligence=8, wisdom=12, charisma=14),
            inventory=[
                InventoryItem(name="Mace", type="weapon", quantity=1, is_equipped=True),
            ],
        )
        state = GameState(
            game_id="test-skel-vuln",
            active_character_id=paladin.character_id,
            characters={paladin.character_id: paladin},
        )
        spawn_res = self.service.spawn_monster_from_template(state, "mon-mm25-skeleton")
        self.assertTrue(spawn_res.ok, spawn_res.error)
        enc = state.encounter
        pal_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == paladin.character_id)
        skel_cmb = next(c for c in enc.combatants.values() if c.side == "enemy")
        enc.initiative_order = [pal_cmb.combatant_id, skel_cmb.combatant_id]
        enc.current_combatant_id = pal_cmb.combatant_id
        enc.turn_order_started = True
        GameLogic(state)._reset_turn_action_state(enc)

        dm_summary = GameLogic(state).get_state_summary()
        self.assertIn("易伤:钝击", dm_summary)
        self.assertIn("感官:黑暗视觉60尺", dm_summary)

        start_hp = skel_cmb.hp_current
        with patch.object(DiceRoller, "roll_d20", return_value=(16, 20, "[16]+4")), patch.object(
            DiceRoller, "roll", return_value=(5, "[3]+2")
        ):
            atk = self.service.attack_target(state, "沐诗雨", skel_cmb.combatant_id, attack_name="Mace")
        self.assertTrue(atk.ok, atk.error)
        self.assertEqual(atk.payload["damage_total"], 10)
        self.assertEqual(skel_cmb.hp_current, max(0, start_hp - 10))
        self.assertIn("易伤翻倍", atk.tool_result.summary)

    def test_equip_endpoint_recalculates_ac_and_blocks_body_armor_swap_in_combat(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_game_dir = storage_module.GAME_DIR
            old_rewind_dir = storage_module.REWIND_DIR
            try:
                storage_module.GAME_DIR = tmp
                storage_module.REWIND_DIR = os.path.join(tmp, "_rewinds")
                main.game_storage = GameStorage()

                paladin = Character(
                    character_id="char-pal-eq",
                    name="沐诗雨",
                    species="Elf",
                    class_name="Paladin",
                    level=2,
                    hp_current=18,
                    hp_max=18,
                    ac=18,
                    stats=Stats(strength=15, dexterity=10, constitution=13, intelligence=8, wisdom=12, charisma=14),
                    inventory=[
                        InventoryItem(name="Chain Mail", type="armor", quantity=1, is_equipped=True, armor_class_bonus=6),
                        InventoryItem(name="Leather Armor", type="armor", quantity=1, is_equipped=False, armor_class_bonus=1),
                        InventoryItem(name="Shield", type="armor", quantity=1, is_equipped=True, armor_class_bonus=2),
                        InventoryItem(name="Longsword", type="weapon", quantity=1, is_equipped=False, properties=["Versatile"]),
                        InventoryItem(name="Mace", type="weapon", quantity=1, is_equipped=True),
                    ],
                )
                state = GameState(
                    game_id="equip-test",
                    active_character_id=paladin.character_id,
                    characters={paladin.character_id: paladin},
                )
                main.game_storage.save_game("equip-test", state)
                client = TestClient(main.app)

                # 1) Unequip Shield -> AC drops from 18 to 16
                r1 = client.post(
                    f"/api/v1/games/equip-test/characters/{paladin.character_id}/equip",
                    json={"item_name": "Shield", "is_equipped": False},
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                self.assertEqual(r1.json()["game_state"]["characters"][paladin.character_id]["ac"], 16)

                # 2) Equipping Leather Armor outside combat auto-unequips Chain Mail -> AC 11 + DEX(0) = 11
                r2 = client.post(
                    f"/api/v1/games/equip-test/characters/{paladin.character_id}/equip",
                    json={"item_name": "Leather Armor", "is_equipped": True},
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                self.assertEqual(r2.json()["game_state"]["characters"][paladin.character_id]["ac"], 11)
                actor_items = r2.json()["action_options"]["actors"][0]["items"]
                eq_names = [i["name"] for i in actor_items if i["is_equipped"]]
                self.assertIn("Leather Armor", eq_names)
                self.assertNotIn("Chain Mail", eq_names)

                # 3) Start combat -> weapon/shield toggle still works, body armor swap is blocked!
                live_state = main.game_storage.load_game("equip-test")
                GameLogic(live_state).start_encounter(["地精"], enemy_hp=7, enemy_ac=13)
                main.game_storage.save_game("equip-test", live_state)

                r_shield = client.post(
                    f"/api/v1/games/equip-test/characters/{paladin.character_id}/equip",
                    json={"item_name": "Shield", "is_equipped": True},
                )
                self.assertEqual(r_shield.status_code, 200, r_shield.text)
                self.assertEqual(r_shield.json()["game_state"]["characters"][paladin.character_id]["ac"], 13)

                r_armor_blocked = client.post(
                    f"/api/v1/games/equip-test/characters/{paladin.character_id}/equip",
                    json={"item_name": "Chain Mail", "is_equipped": True},
                )
                self.assertEqual(r_armor_blocked.status_code, 400)
                self.assertIn("无法穿脱护甲", r_armor_blocked.json()["detail"])
            finally:
                storage_module.GAME_DIR = old_game_dir
                storage_module.REWIND_DIR = old_rewind_dir
                main.game_storage = GameStorage()

    def test_split_bilingual_dagger_stacks_do_not_deadlock_attack_resolution_and_future_purchases_merge(self):
        bard = Character(
            character_id="char-bard-split",
            name="沐瑞安",
            species="Human",
            class_name="Bard",
            level=2,
            hp_current=11,
            hp_max=15,
            ac=13,
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=10, wisdom=12, charisma=15),
            inventory=[
                InventoryItem(
                    name="Dagger",
                    type="weapon",
                    quantity=2,
                    is_equipped=False,
                    damage_expression="1d4+2",
                    damage_type="piercing",
                    properties=["Finesse", "Light", "Thrown"],
                ),
                InventoryItem(
                    name="匕首",
                    rules_name="Dagger",
                    type="weapon",
                    quantity=1,
                    is_equipped=False,
                    source="贸易区·兵甲行",
                    damage_expression="1d4+2",
                    damage_type="piercing",
                    properties=["Finesse", "Light", "Thrown", "灵巧", "轻型", "投掷(20/60)"],
                ),
            ],
        )
        # All three invocation variants ("匕首", "Dagger", and omitted attack_name="") must resolve cleanly!
        for query_name in ("匕首", "Dagger", ""):
            main_prof = self.rules.resolve_character_attack_profile(bard, attack_name=query_name, offhand_light=False)
            self.assertEqual(main_prof["attack_bonus"], 4)
            self.assertEqual(main_prof["damage_expression"], "1d4+2")
            off_prof = self.rules.resolve_character_attack_profile(bard, attack_name=query_name, offhand_light=True)
            self.assertEqual(off_prof["damage_expression"], "1d4")

        # Buying another standard "匕首" merges into an existing standard "Dagger" stack instead of creating a duplicate stack
        fresh_bard = Character(
            character_id="char-bard-merge",
            name="沐瑞安",
            species="Human",
            class_name="Bard",
            level=2,
            hp_current=15,
            hp_max=15,
            ac=13,
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=10, wisdom=12, charisma=15),
            inventory=[
                InventoryItem(name="Dagger", type="weapon", quantity=2, is_equipped=True),
            ],
        )
        state = GameState(
            game_id="test-merge-dagger",
            active_character_id=fresh_bard.character_id,
            characters={fresh_bard.character_id: fresh_bard},
        )
        GameLogic(state).add_inventory_item(fresh_bard.character_id, "匕首", quantity=1, item_type="weapon", source="兵甲行")
        weapon_entries = [it for it in fresh_bard.inventory if it.type == "weapon"]
        self.assertEqual(len(weapon_entries), 1)
        self.assertEqual(weapon_entries[0].quantity, 3)

    def test_dm_engine_executes_batched_dual_wield_attacks_without_blocking_second_attack_target(self):
        class FakeDualWieldModel:
            def __init__(self, responses):
                self.responses = list(responses)

            def bind_tools(self, _tools):
                return self

            def bind(self, **_kwargs):
                return self

            def invoke(self, _messages):
                return self.responses.pop(0)

        bard = Character(
            character_id="char-208ad0edf08d",
            name="沐瑞安",
            species="Human",
            class_name="Bard",
            level=2,
            hp_current=11,
            hp_max=15,
            ac=13,
            stats=Stats(strength=8, dexterity=14, constitution=13, intelligence=10, wisdom=12, charisma=15),
            inventory=[
                InventoryItem(name="Dagger", type="weapon", quantity=2, is_equipped=False, properties=["Finesse", "Light", "Thrown"]),
                InventoryItem(name="匕首", rules_name="Dagger", type="weapon", quantity=1, is_equipped=False, properties=["Finesse", "Light", "Thrown"]),
            ],
        )
        paladin = Character(
            character_id="char-8c4c4355e61e",
            name="沐诗雨",
            species="Elf",
            class_name="Paladin",
            level=2,
            hp_current=18,
            hp_max=18,
            ac=18,
            stats=Stats(strength=15, dexterity=10, constitution=13, intelligence=8, wisdom=12, charisma=14),
            inventory=[InventoryItem(name="Mace", type="weapon", quantity=1, is_equipped=True)],
        )
        state = GameState(
            game_id="test-e2e-dw-engine",
            active_character_id=bard.character_id,
            characters={bard.character_id: bard, paladin.character_id: paladin},
            combat_controllers={bard.character_id: "player", paladin.character_id: "player"},
        )
        logic = GameLogic(state)
        enc = logic.start_encounter(["骷髅"], enemy_hp=20, enemy_ac=14)
        bard_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == bard.character_id)
        pal_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == paladin.character_id)
        skel_cmb = next(c for c in enc.combatants.values() if c.side == "enemy")
        enc.initiative_order = [bard_cmb.combatant_id, pal_cmb.combatant_id, skel_cmb.combatant_id]
        enc.current_combatant_id = bard_cmb.combatant_id
        enc.turn_order_started = True
        logic._reset_turn_action_state(enc)

        engine = DMEngine(fixtures.DummyRAGEngine(), tool_service=self.service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)
        engine._model = FakeDualWieldModel([
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "attack_target",
                        "args": {
                            "attacker_ref": bard.character_id,
                            "target_ref": skel_cmb.combatant_id,
                            "attack_name": "匕首",
                            "action_cost": "action",
                        },
                    },
                    {
                        "id": "call_2",
                        "name": "attack_target",
                        "args": {
                            "attacker_ref": bard.character_id,
                            "target_ref": skel_cmb.combatant_id,
                            "attack_name": "匕首",
                            "action_cost": "bonus_action",
                        },
                    },
                    {"id": "call_3", "name": "advance_turn", "args": {}},
                ],
            ),
            AIMessage(content="沐瑞安左右双刀接连刺入骷髅肋骨，随后轮到沐诗雨行动。"),
        ])

        with patch.object(DiceRoller, "roll_d20", side_effect=[(15, 19, "[15]+4"), (14, 18, "[14]+4")]), patch.object(
            DiceRoller, "roll", side_effect=[(5, "[3]+2"), (3, "[3]")]
        ):
            res = engine.run_turn(state, "双持匕首，动作+附赠 动作全刺向面前的骷髅")

        self.assertEqual(res.turn_status, "completed", res.response)
        atk_events = [ev for ev in res.game_state.timeline if ev.type == "attack_resolved"]
        self.assertEqual(len(atk_events), 2)
        self.assertIn("动作", atk_events[0].summary)
        self.assertIn("附赠动作 · 双持副手", atk_events[1].summary)
        self.assertEqual(res.game_state.encounter.combatants[skel_cmb.combatant_id].hp_current, 12)

    def test_action_surge_and_haste_grant_multi_action_pools_with_2024_non_magic_and_attack_cap_rules(self):
        fighter = Character(
            character_id="char-fighter-surge",
            name="雷恩",
            species="Human",
            class_name="Fighter",
            level=5,
            hp_current=44,
            hp_max=44,
            ac=18,
            stats=Stats(strength=18, dexterity=12, constitution=14, intelligence=10, wisdom=12, charisma=10),
            resources={
                "Action Surge": ResourcePool(
                    current_value=2,
                    max_value=2,
                    recovery="short_rest",
                    display_name="动作如潮",
                )
            },
            inventory=[
                InventoryItem(name="Longsword", type="weapon", quantity=1, is_equipped=True),
            ],
        )
        state = GameState(
            game_id="test-multi-actions",
            active_character_id=fighter.character_id,
            characters={fighter.character_id: fighter},
        )
        logic = GameLogic(state)
        enc = logic.start_encounter(["食人魔"], enemy_hp=80, enemy_ac=11)
        f_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == fighter.character_id)
        ogre_cmb = next(c for c in enc.combatants.values() if c.side == "enemy")
        enc.initiative_order = [f_cmb.combatant_id, ogre_cmb.combatant_id]
        enc.current_combatant_id = f_cmb.combatant_id
        enc.turn_order_started = True
        logic._reset_turn_action_state(enc)

        self.assertEqual(enc.turn_actions_max, 1)
        self.assertEqual(enc.turn_actions_used, 0)

        # 1) Base Action: Lv.5 Fighter gets 2 attacks via Extra Attack
        with patch.object(DiceRoller, "roll_d20", return_value=(12, 19, "[12]+7")), patch.object(
            DiceRoller, "roll", return_value=(8, "[4]+4")
        ):
            a1 = self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword")
            self.assertTrue(a1.ok, a1.error)
            self.assertFalse(enc.turn_action_used)
            a2 = self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword")
            self.assertTrue(a2.ok, a2.error)
            self.assertTrue(enc.turn_action_used)
            self.assertEqual(enc.turn_actions_used, 1)

        # 2) Activate 动作如潮 (Action Surge): grants +1 full non-Magic Action (total 1/2 used), re-opens attack_target!
        surge = self.service.use_feature(state, "雷恩", "动作如潮")
        self.assertTrue(surge.ok, surge.error)
        self.assertEqual(fighter.resources["Action Surge"].current_value, 1)
        self.assertEqual(enc.turn_actions_max, 2)
        self.assertEqual(enc.turn_actions_used, 1)
        self.assertFalse(enc.turn_action_used)

        # Cannot use Action Surge a second time on the same turn even with 1 charge remaining
        surge_dup = self.service.use_feature(state, "雷恩", "动作如潮")
        self.assertFalse(surge_dup.ok)
        self.assertIn("每回合至多", surge_dup.error)

        # Cannot spend Action Surge's extra action on a Magic action (cast_spell)
        with self.assertRaisesRegex(ValueError, "不能用于施法"):
            logic.require_turn_slot_available("action", "cast_spell")

        # Gets 2 MORE attacks with the Action Surge Attack action (total 4 attacks in the turn!)
        with patch.object(DiceRoller, "roll_d20", return_value=(12, 19, "[12]+7")), patch.object(
            DiceRoller, "roll", return_value=(8, "[4]+4")
        ):
            a3 = self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword")
            self.assertTrue(a3.ok, a3.error)
            self.assertFalse(enc.turn_action_used)
            a4 = self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword")
            self.assertTrue(a4.ok, a4.error)
            self.assertTrue(enc.turn_action_used)
            self.assertEqual(enc.turn_actions_used, 2)

        # 3) Next turn under Haste (加速): starts with 2 actions, Base Action gives 2 attacks, Haste Action caps at 1 attack!
        fighter.status_effects.append("Hasted")
        logic._reset_turn_action_state(enc)
        self.assertEqual(enc.turn_actions_max, 2)
        self.assertEqual(enc.turn_haste_actions, 1)
        with patch.object(DiceRoller, "roll_d20", return_value=(12, 19, "[12]+7")), patch.object(
            DiceRoller, "roll", return_value=(8, "[4]+4")
        ):
            self.assertTrue(self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword").ok)
            self.assertTrue(self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword").ok)
            # Base action finished (1/2), Haste action still open
            self.assertEqual(enc.turn_actions_used, 1)
            self.assertFalse(enc.turn_action_used)
            # Haste Attack action allows ONLY 1 attack, then marks all actions exhausted (2/2)!
            self.assertTrue(self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword").ok)
            self.assertEqual(enc.turn_actions_used, 2)
            self.assertTrue(enc.turn_action_used)
            self.assertFalse(self.service.attack_target(state, "雷恩", ogre_cmb.combatant_id, attack_name="Longsword").ok)


if __name__ == "__main__":
    unittest.main()
