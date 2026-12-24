"""D&D 5e 2024 长流程生存、休整、力竭、死亡豁免、英雄激励、仪式施法与升级测试。"""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from agent_tools import AgentToolService
from d20_bonuses import apply_failed_test, decision_context
from game_logic import GameLogic
from models import Character, GameState, ResourcePool, SpellSlot, Stats
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_helpers import DummyRAGEngine


class DnD2024CampaignMechanicsTests(unittest.TestCase):
    def setUp(self):
        self.service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())

    def _make_party_state(self) -> tuple[GameState, Character, Character]:
        fighter = Character(
            name="罗兰",
            class_name="Fighter",
            species="Human",
            level=3,
            hp_current=10,
            hp_max=28,
            ac=16,
            hit_die_size=10,
            hit_dice_remaining=3,
            exhaustion_level=2,
            inspiration=False,
            stats=Stats(strength=16, dexterity=12, constitution=14, intelligence=10, wisdom=12, charisma=10),
            resources={
                "Second Wind": ResourcePool(
                    current_value=0,
                    max_value=2,
                    recovery="long_rest",
                    short_rest_recovery=1,
                    display_name="回气",
                ),
                "Action Surge": ResourcePool(
                    current_value=0,
                    max_value=1,
                    recovery="short_rest",
                    display_name="动作如潮",
                ),
            },
        )
        warlock = Character(
            name="薇拉",
            class_name="Warlock",
            species="Elf",
            level=3,
            hp_current=14,
            hp_max=21,
            ac=13,
            hit_die_size=8,
            hit_dice_remaining=1,
            stats=Stats(strength=8, dexterity=14, constitution=12, intelligence=12, wisdom=10, charisma=16),
        )
        warlock.spells.slots = {"2": SpellSlot(total=2, used=2)}
        warlock.spells.prepared = ["Comprehend Languages", "Bless", "Fireball"]
        state = GameState(
            game_id="dnd2024-mechanics",
            characters={fighter.character_id: fighter, warlock.character_id: warlock},
            active_character_id=fighter.character_id,
            primary_character_id=fighter.character_id,
            scene="exploration",
        )
        state.campaign.phase = "exploration"
        return state, fighter, warlock

    def test_short_rest_spends_hit_dice_recovers_partial_resources_and_warlock_pact_slots(self):
        state, fighter, warlock = self._make_party_state()
        with patch("game_logic.random.randint", side_effect=[6, 8]):
            res = self.service.take_short_rest(
                state,
                hit_dice_by_character={fighter.name: 2},
                reason="在废弃磨坊休整一小时",
            )
        self.assertTrue(res.ok, res.error)
        self.assertEqual(state.rules_time_seconds, 3600)
        # 2d10 (6+8) + 2*2(CON) = 18 healed: 10 + 18 = 28
        self.assertEqual(fighter.hp_current, 28)
        self.assertEqual(fighter.hit_dice_remaining, 1)
        self.assertEqual(fighter.resources["Action Surge"].current_value, 1)
        self.assertEqual(fighter.resources["Second Wind"].current_value, 1)
        # Warlock pact slots restored on short rest
        self.assertEqual(warlock.spells.slots["2"].used, 0)
        self.assertTrue(any(e["kind"] == "rest" for e in state.campaign.chronicle_entries))

    def test_long_rest_2024_restores_all_hit_dice_reduces_exhaustion_and_grants_human_inspiration(self):
        state, fighter, warlock = self._make_party_state()
        fighter.hit_dice_remaining = 0
        warlock.hit_dice_remaining = 0
        res = self.service.take_long_rest(state, reason="在旅店安睡一夜")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(state.rules_time_seconds, 28800)
        self.assertEqual(fighter.hp_current, fighter.hp_max)
        # 2024 PHB: Long Rest restores ALL spent Hit Dice
        self.assertEqual(fighter.hit_dice_remaining, fighter.level)
        self.assertEqual(warlock.hit_dice_remaining, warlock.level)
        # Exhaustion reduced by 1
        self.assertEqual(fighter.exhaustion_level, 1)
        # Human Resourceful grants Heroic Inspiration
        self.assertTrue(fighter.inspiration)
        self.assertFalse(warlock.inspiration)
        self.assertEqual(fighter.resources["Second Wind"].current_value, 2)
        self.assertEqual(warlock.spells.slots["2"].used, 0)

    def test_2024_exhaustion_applies_minus_2_per_level_and_level_6_kills(self):
        state, fighter, _ = self._make_party_state()
        logic = GameLogic(state)
        # Exhaustion level 2 -> -4 penalty to D20 tests
        with patch("game_logic.random.randint", return_value=14):
            check = logic.roll_skill_check(fighter.character_id, "Athletics", modifier=5, dc=16)
        # 14 + 5 - 4 = 15 < 16 -> fail
        self.assertEqual(check["total"], 15)
        self.assertFalse(check["success"])

        # Exhaustion level 6 -> instant death
        res = self.service.set_exhaustion(state, fighter.character_id, 6, reason="极寒暴风雪")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(fighter.exhaustion_level, 6)
        self.assertEqual(fighter.defeat_state, "dead")
        self.assertEqual(fighter.hp_current, 0)

    def test_2024_death_saves_and_zero_hp_damage_and_healing_reset(self):
        state, fighter, _ = self._make_party_state()
        fighter.exhaustion_level = 0
        fighter.hp_current = 0
        fighter.defeat_state = "unconscious"

        # Nat 1 -> 2 failures
        with patch("game_logic.random.randint", return_value=1):
            r1 = self.service.roll_death_save(state, fighter.character_id)
        self.assertTrue(r1.ok, r1.error)
        self.assertEqual(fighter.death_save_failures, 2)
        self.assertEqual(fighter.defeat_state, "unconscious")

        # Nat 20 -> regain 1 HP and reset death saves
        with patch("game_logic.random.randint", return_value=20):
            r2 = self.service.roll_death_save(state, fighter.character_id)
        self.assertTrue(r2.ok, r2.error)
        self.assertEqual(fighter.hp_current, 1)
        self.assertEqual(fighter.defeat_state, "active")
        self.assertEqual(fighter.death_save_failures, 0)

        # Drop to 0 HP again and take critical damage at 0 HP -> +2 failures
        logic = GameLogic(state)
        logic.update_target_hp(fighter.character_id, -1)
        self.assertEqual(fighter.hp_current, 0)
        logic.update_target_hp(fighter.character_id, -5, critical=True)
        self.assertEqual(fighter.death_save_failures, 2)

        # Heal > 0 HP resets death saves
        logic.update_target_hp(fighter.character_id, 4)
        self.assertEqual(fighter.hp_current, 4)
        self.assertEqual(fighter.death_save_failures, 0)
        self.assertEqual(fighter.defeat_state, "active")

    def test_heroic_inspiration_rerolls_failed_d20(self):
        state, fighter, _ = self._make_party_state()
        fighter.exhaustion_level = 0
        res = self.service.set_inspiration(state, fighter.character_id, True, reason="精彩扮演")
        self.assertTrue(res.ok)
        self.assertTrue(fighter.inspiration)
        logic = GameLogic(state)
        with decision_context(lambda info: info.get("kind") == "heroic_inspiration"), patch("game_logic.random.randint", return_value=17):
            new_total, detail, events = apply_failed_test(
                logic, fighter.character_id, total=10, dc=15, detail="1d20(7)+3=10", modifier=3
            )
        self.assertEqual(new_total, 20)
        self.assertIn("英雄激励重掷", detail)
        self.assertFalse(fighter.inspiration)
        self.assertEqual(events[0]["kind"], "heroic_inspiration_consumed")

    def test_ritual_casting_and_dm_adjudicated_spell_fallback(self):
        state, _, warlock = self._make_party_state()
        warlock.spells.slots = {"1": SpellSlot(total=1, used=0)}
        warlock.spells.prepared = ["Comprehend Languages", "Detect Magic"]
        # Ritual casting spends 0 slots and advances 600s
        res = self.service.cast_spell(
            state,
            caster_ref=warlock.character_id,
            spell_name="Comprehend Languages",
            as_ritual=True,
            reason="解读古代石碑",
        )
        self.assertTrue(res.ok, res.error)
        self.assertTrue(res.payload["as_ritual"])
        self.assertEqual(state.characters[warlock.character_id].spells.slots["1"].used, 0)
        self.assertEqual(state.rules_time_seconds, 600)

        # Non-hardcoded catalog spell falls back to dm_adjudicated instead of bricking with RulesUnavailable
        res2 = self.service.cast_spell(
            state,
            caster_ref=warlock.character_id,
            spell_name="Detect Magic",
            slot_level=1,
            reason="感知密室魔法灵光",
        )
        self.assertTrue(res2.ok, res2.error)
        self.assertEqual(res2.payload["effect_resolution"], "dm_adjudicated")
        self.assertIn("spell_save_dc", res2.payload)
        self.assertEqual(state.characters[warlock.character_id].spells.slots["1"].used, 1)

    def test_level_up_character_advances_level_hp_hit_dice_and_features(self):
        state, fighter, _ = self._make_party_state()
        fighter.level = 1
        fighter.hp_max = 12
        fighter.hp_current = 12
        fighter.hit_dice_remaining = 1
        res = self.service.level_up_character(state, fighter.character_id, hp_method="average", reason="完成第一章里程碑")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(fighter.level, 2)
        self.assertGreater(fighter.hp_max, 12)
        self.assertEqual(fighter.hit_dice_remaining, 2)
        self.assertTrue(any(e["kind"] == "milestone" for e in state.campaign.chronicle_entries))


if __name__ == "__main__":
    unittest.main()
