"""D&D 5e 2024 局内角色升级引擎、DM 升级工具与玩家升级向导 API 集成测试。"""

from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from fastapi.testclient import TestClient
import main as api
import storage as storage_module
from agent_tools import AgentToolService
from level_creation import apply as apply_level_creation
from models import Character, EncounterState, GameState, Stats
from rules_catalog import RuleCatalog
from storage import GameStorage, MonsterStorage
from test_helpers import DummyRAGEngine


class LevelUpEngineAndApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="dm-level-up-")
        self.addCleanup(self.directory.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(storage_module, "GAME_DIR", str(Path(self.directory.name) / "games")))
        self.stack.enter_context(patch.object(storage_module, "REWIND_DIR", str(Path(self.directory.name) / "rewind")))
        self.storage = GameStorage()
        self.stack.enter_context(patch.object(api, "game_storage", self.storage))
        self.catalog = RuleCatalog()
        self.service = AgentToolService(DummyRAGEngine(), MonsterStorage(), self.catalog)
        self.client = TestClient(api.app)
        self.addCleanup(self.client.close)

    def _make_bard_lv1(self) -> Character:
        bard = Character(
            character_id="char-bard-1",
            name="莱拉",
            class_name="Bard",
            species="Human",
            background_name="Entertainer",
            origin_feat="Musician",
            level=1,
            stats=Stats(strength=8, dexterity=14, constitution=14, intelligence=10, wisdom=12, charisma=15),
            skill_proficiencies={"Performance": 1, "Acrobatics": 1, "Persuasion": 1, "Deception": 1, "Perception": 1},
            save_proficiencies={"dexterity": True, "charisma": True},
        )
        bard = self.catalog.apply_builder_defaults(bard)
        # Ensure exact Lv.1 Bard cantrips (2) & prepared spells (4)
        bard_spells = self.catalog.library.get_spells_by_class("吟游诗人")
        c0 = [s["name"] for s in bard_spells if int(s.get("level", 0)) == 0][:2]
        p1 = [s["name"] for s in bard_spells if int(s.get("level", 0)) == 1][:4]
        bard.spells.cantrips = c0
        bard.spells.prepared = p1
        return bard

    def _save_state(self, *characters: Character, game_id: str = "game-lvup") -> GameState:
        chars = {c.character_id: c for c in characters}
        first_id = characters[0].character_id
        state = GameState(
            game_id=game_id,
            title="升级测试战役",
            active_character_id=first_id,
            primary_character_id=first_id,
            characters=chars,
        )
        state.campaign.setup_complete = True
        state.campaign.phase = "exploration"
        self.storage.save_game(state.game_id, state)
        return state

    def test_dm_defer_to_player_grants_token_and_ui_commit_consumes_it_with_expertise_and_spell_swap(self):
        bard = self._make_bard_lv1()
        state = self._save_state(bard)

        # 0. Before DM grants a milestone, UI commit is strictly rejected (400)
        premature = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{bard.character_id}/level-up",
            json={"hp_method": "average"},
        )
        self.assertEqual(premature.status_code, 400)
        self.assertIn("里程碑", premature.json()["detail"])

        # 1. DM calls level_up_character(..., defer_to_player=True, reason=...) -> records milestone into chronicle
        grant = self.service.level_up_character(
            state,
            bard.character_id,
            defer_to_player=True,
            reason="破解迷雾剧场第一章",
        )
        self.assertEqual(grant.tool_result.status, "success")
        self.assertEqual(state.characters[bard.character_id].level, 1)
        self.assertEqual(state.characters[bard.character_id].pending_level_ups, 1)
        self.assertEqual(state.characters[bard.character_id].pending_level_up_reasons, ["破解迷雾剧场第一章"])
        self.assertTrue(
            any(
                entry.get("kind") == "milestone" and "破解迷雾剧场第一章" in entry.get("summary", "")
                for entry in state.campaign.chronicle_entries
            )
        )
        self.storage.save_game(state.game_id, state)

        # 2. Read-only preview endpoint inspects Lv.1 -> Lv.2 Bard requirements without mutating disk
        game_path = Path(self.storage._get_path(state.game_id))
        bytes_before = game_path.read_bytes()
        preview_resp = self.client.post(f"/api/v1/games/{state.game_id}/characters/{bard.character_id}/level-up-options", json={})
        self.assertEqual(preview_resp.status_code, 200, preview_resp.text)
        preview = preview_resp.json()
        self.assertEqual(game_path.read_bytes(), bytes_before)
        self.assertEqual(preview["old_level"], 1)
        self.assertEqual(preview["new_level"], 2)
        self.assertEqual(preview["expertise_target_total"], 2)
        self.assertEqual(preview["prepared_target_total"], 5)

        # Missing expertise is strictly rejected by UI commit
        bad_commit = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{bard.character_id}/level-up",
            json={
                "hp_method": "average",
                "cantrips": preview["current_chosen_cantrips"],
                "prepared_spells": preview["current_chosen_prepared"],
            },
        )
        self.assertEqual(bad_commit.status_code, 400)

        # Swap 1 old Lv.1 spell + add 1 new Lv.1 spell (total 5) & choose 2 expertise skills
        lvl1_pool = [s["name"] for s in preview["spells"] if int(s.get("level", 0)) == 1]
        existing = list(preview["current_chosen_prepared"])
        extras = [s for s in lvl1_pool if s not in existing]
        next_prepared = [*existing[1:], extras[0], extras[1]]
        self.assertEqual(len(next_prepared), 5)

        ok_commit = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{bard.character_id}/level-up",
            json={
                "hp_method": "roll",
                "expertise_skills": ["Persuasion", "Deception"],
                "cantrips": preview["current_chosen_cantrips"],
                "prepared_spells": next_prepared,
                "state_version": self.storage.load_game(state.game_id).state_version,
            },
        )
        self.assertEqual(ok_commit.status_code, 200, ok_commit.text)
        body = ok_commit.json()
        self.assertEqual(body["status"], "leveled_up")
        self.assertEqual(len(body["roll_records"]), 1)

        reloaded = self.storage.load_game(state.game_id)
        updated_bard = reloaded.characters[bard.character_id]
        self.assertEqual(updated_bard.level, 2)
        self.assertEqual(updated_bard.pending_level_ups, 0)
        self.assertEqual(updated_bard.expertise_skills, ["Persuasion", "Deception"])
        self.assertEqual(updated_bard.skill_proficiencies["Persuasion"], 2)
        self.assertNotIn(existing[0], updated_bard.spells.prepared)
        self.assertIn(extras[0], updated_bard.spells.prepared)
        self.assertIn(extras[1], updated_bard.spells.prepared)

    def test_level_3_subclass_and_level_4_feats_and_retroactive_con_hp(self):
        # Build a Lv.2 Rogue -> Lv.3 Arcane Trickster -> Lv.4 Resilient (CON) / Fey Touched -> Lv.5
        rogue = Character(
            character_id="char-rogue",
            name="影歌",
            class_name="Rogue",
            species="Elf",
            background_name="Criminal",
            origin_feat="Alert",
            level=2,
            pending_level_ups=2,
            pending_level_up_reasons=["夺回失窃秘钥", "击退地下宝库伏兵"],
            base_stats=Stats(strength=8, dexterity=15, constitution=13, intelligence=14, wisdom=12, charisma=10),
            stats=Stats(strength=8, dexterity=15, constitution=13, intelligence=14, wisdom=12, charisma=10),
            skill_proficiencies={"Stealth": 2, "Sleight of Hand": 2, "Investigation": 1, "Perception": 1},
            expertise_skills=["Stealth", "Sleight of Hand"],
            save_proficiencies={"dexterity": True, "intelligence": True},
        )
        apply_level_creation(self.catalog, rogue)
        state = self._save_state(rogue)

        # Preview Lv.2 -> Lv.3 with Arcane Trickster
        p3 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{rogue.character_id}/level-up-options",
            json={"subclass_id": "arcane-trickster"},
        ).json()
        self.assertTrue(p3["requires_subclass"])
        self.assertEqual(p3["cantrip_target_total"], 2)
        self.assertEqual(p3["prepared_target_total"], 3)

        forced_c = set(p3["forced_cantrips"])
        c_choices = [s["name"] for s in p3["spells"] if int(s["level"]) == 0 and s["name"] not in forced_c][:2]
        p_choices = [s["name"] for s in p3["spells"] if int(s["level"]) == 1][:3]

        r3 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{rogue.character_id}/level-up",
            json={
                "hp_method": "average",
                "subclass_id": "arcane-trickster",
                "expertise_skills": ["Stealth", "Sleight of Hand"],
                "cantrips": c_choices,
                "prepared_spells": p_choices,
            },
        )
        self.assertEqual(r3.status_code, 200, r3.text)
        rogue_lv3 = self.storage.load_game(state.game_id).characters[rogue.character_id]
        self.assertEqual(rogue_lv3.level, 3)
        self.assertEqual(rogue_lv3.subclass_name, "诡术师")
        self.assertEqual(rogue_lv3.spells.slots["1"].total, 2)
        hp_at_lv3 = rogue_lv3.hp_max  # CON 13 (+1): 9 + 6 + 6 = 21

        # Lv.3 -> Lv.4: Take Resilient (constitution: 13 -> 14 => mod +1 -> +2, retroactive +3 HP + Lv.4 avg 7 = +10 HP, plus CON save proficiency!)
        p4 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{rogue.character_id}/level-up-options",
            json={"advancement_mode": "feat", "feat_id": "Resilient", "feat_ability": "constitution"},
        ).json()
        self.assertTrue(p4["has_asi_or_feat"])
        self.assertEqual(p4["retro_con_hp"], 3)
        self.assertEqual(p4["average_hp_gain"], 10)  # (8//2+1 + 2) + 3 retro = 10

        p4_spells = [s["name"] for s in p4["spells"] if int(s["level"]) == 1][:4]
        r4 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{rogue.character_id}/level-up",
            json={
                "hp_method": "average",
                "advancement_mode": "feat",
                "feat_id": "Resilient",
                "feat_ability": "constitution",
                "expertise_skills": ["Stealth", "Sleight of Hand"],
                "cantrips": c_choices,
                "prepared_spells": p4_spells,
            },
        )
        self.assertEqual(r4.status_code, 200, r4.text)
        rogue_lv4 = self.storage.load_game(state.game_id).characters[rogue.character_id]
        self.assertEqual(rogue_lv4.level, 4)
        self.assertEqual(rogue_lv4.stats.constitution, 14)
        self.assertEqual(rogue_lv4.hp_max, hp_at_lv3 + 10)
        self.assertTrue(rogue_lv4.save_proficiencies.get("constitution"))
        self.assertIn("Resilient", rogue_lv4.feats)
        # Validate character sheet still passes RuleCatalog validation after feat level-up!
        self.assertEqual(self.catalog.validate_character(rogue_lv4), [])

    def test_fey_touched_spell_persists_on_next_level_and_warlock_mystic_arcanum(self):
        # 1. Fighter Lv.3 -> Lv.4 takes Fey Touched (auto-learns Misty Step), then Lv.4 -> Lv.5 retains it
        fighter = Character(
            character_id="char-fighter-3",
            name="凯尔",
            class_name="Fighter",
            species="Human",
            background_name="Guard",
            origin_feat="Alert",
            level=3,
            pending_level_ups=2,
            subclass_id="battle-master",
            base_stats=Stats(strength=15, dexterity=13, constitution=14, intelligence=10, wisdom=12, charisma=8),
            stats=Stats(strength=15, dexterity=13, constitution=14, intelligence=10, wisdom=12, charisma=8),
            skill_proficiencies={"Athletics": 1, "Perception": 1, "Alert": 0, "Insight": 1, "Intimidation": 1},
            save_proficiencies={"strength": True, "constitution": True},
        )
        # Clean skill keys
        fighter.skill_proficiencies = {"Athletics": 1, "Perception": 1, "Insight": 1, "Intimidation": 1}
        apply_level_creation(self.catalog, fighter)
        state = self._save_state(fighter)

        r4 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{fighter.character_id}/level-up",
            json={
                "hp_method": "average",
                "advancement_mode": "feat",
                "feat_id": "Fey Touched",
                "feat_ability": "wisdom",
            },
        )
        self.assertEqual(r4.status_code, 200, r4.text)
        f4 = self.storage.load_game(state.game_id).characters[fighter.character_id]
        self.assertEqual(f4.stats.wisdom, 13)
        misty_name = self.catalog.library.get_spell_details("Misty Step")["name"]
        self.assertIn(misty_name, f4.spells.prepared)

        # Level 4 -> Level 5 keeps Misty Step without complaining about non-caster spell count
        r5 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{fighter.character_id}/level-up",
            json={"hp_method": "average"},
        )
        self.assertEqual(r5.status_code, 200, r5.text)
        f5 = self.storage.load_game(state.game_id).characters[fighter.character_id]
        self.assertEqual(f5.level, 5)
        self.assertIn(misty_name, f5.spells.prepared)

        # 2. Warlock Lv.10 -> Lv.11 requires 6th-level Mystic Arcanum
        warlock = Character(
            character_id="char-warlock-10",
            name="莫甘",
            class_name="Warlock",
            species="Tiefling",
            background_name="Sage",
            origin_feat="Magic Initiate (Wizard)",
            level=10,
            pending_level_ups=1,
            subclass_id="fiend-patron",
            base_stats=Stats(strength=8, dexterity=13, constitution=14, intelligence=12, wisdom=10, charisma=15),
            stats=Stats(strength=8, dexterity=13, constitution=14, intelligence=12, wisdom=10, charisma=19),
            ability_increases={"4": ["charisma", "charisma"], "8": ["charisma", "charisma"]},
            skill_proficiencies={"Arcana": 1, "History": 1, "Deception": 1, "Intimidation": 1},
            save_proficiencies={"wisdom": True, "charisma": True},
        )
        apply_level_creation(self.catalog, warlock)
        w_state = self._save_state(warlock, game_id="game-warlock")
        pw11 = self.client.post(
            f"/api/v1/games/{w_state.game_id}/characters/{warlock.character_id}/level-up-options",
            json={},
        ).json()
        self.assertIn(6, pw11["arcanum_levels"])
        arc6_choice = next(s["name"] for s in pw11["spells"] if int(s["level"]) == 6)
        forced_c = set(pw11["forced_cantrips"])
        forced_s = set(pw11["forced_spells"]) | {arc6_choice}
        w_cantrips = [s["name"] for s in pw11["spells"] if int(s["level"]) == 0 and s["name"] not in forced_c][
            : pw11["cantrip_target_total"]
        ]
        w_prepared = [
            s["name"]
            for s in pw11["spells"]
            if 1 <= int(s["level"]) <= pw11["max_spell_level"] and s["name"] not in forced_s
        ][: pw11["prepared_target_total"]]

        rw11 = self.client.post(
            f"/api/v1/games/{w_state.game_id}/characters/{warlock.character_id}/level-up",
            json={
                "hp_method": "average",
                "mystic_arcanum": {"6": arc6_choice},
                "cantrips": w_cantrips,
                "prepared_spells": w_prepared,
            },
        )
        self.assertEqual(rw11.status_code, 200, rw11.text)
        w11 = self.storage.load_game(w_state.game_id).characters[warlock.character_id]
        self.assertEqual(w11.level, 11)
        self.assertEqual(w11.mystic_arcanum.get("6"), arc6_choice)

    def test_epic_boon_level_19_and_active_combat_block(self):
        fighter = Character(
            character_id="char-fighter-18",
            name="雷恩",
            class_name="Fighter",
            species="Dwarf",
            background_name="Soldier",
            origin_feat="Savage Attacker",
            level=18,
            pending_level_ups=1,
            subclass_id="champion",
            base_stats=Stats(strength=15, dexterity=13, constitution=14, intelligence=10, wisdom=12, charisma=8),
            stats=Stats(strength=20, dexterity=14, constitution=20, intelligence=10, wisdom=12, charisma=8),
            ability_increases={
                "4": ["strength", "strength"],
                "6": ["strength", "strength"],
                "8": ["strength", "dexterity"],
                "12": ["constitution", "constitution"],
                "14": ["constitution", "constitution"],
                "16": ["constitution", "constitution"],
            },
            skill_proficiencies={"Athletics": 1, "Intimidation": 1, "Perception": 1, "Survival": 1},
            save_proficiencies={"strength": True, "constitution": True},
        )
        apply_level_creation(self.catalog, fighter)
        state = self._save_state(fighter)

        # Active combat blocks level-up commit with 400
        state.encounter = EncounterState(encounter_id="enc-1", active=True)
        self.storage.save_game(state.game_id, state)
        blocked = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{fighter.character_id}/level-up",
            json={
                "hp_method": "average",
                "advancement_mode": "feat",
                "feat_id": "Boon of Fortitude",
                "feat_ability": "strength",
            },
        )
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("战斗", blocked.json()["detail"])

        # End combat -> commit Lv.19 Epic Boon (Strength 20 -> 21 cap 30, +40 flat HP bonus!)
        state.encounter.active = False
        self.storage.save_game(state.game_id, state)
        hp_18 = fighter.hp_max

        ok19 = self.client.post(
            f"/api/v1/games/{state.game_id}/characters/{fighter.character_id}/level-up",
            json={
                "hp_method": "average",
                "advancement_mode": "feat",
                "feat_id": "Boon of Fortitude",
                "feat_ability": "strength",
            },
        )
        self.assertEqual(ok19.status_code, 200, ok19.text)
        f19 = self.storage.load_game(state.game_id).characters[fighter.character_id]
        self.assertEqual(f19.level, 19)
        self.assertEqual(f19.stats.strength, 21)
        # Fighter d10 avg 6 + CON(+5) = 11, plus Dwarven Toughness +1, plus Boon of Fortitude +40 = +52 HP
        self.assertEqual(f19.hp_max, hp_18 + 52)
        self.assertIn("Boon of Fortitude", f19.feats)
        self.assertEqual(self.catalog.validate_character(f19), [])


if __name__ == "__main__":
    unittest.main()
