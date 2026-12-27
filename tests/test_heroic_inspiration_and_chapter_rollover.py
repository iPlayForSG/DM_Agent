"""D&D 5e 2024 英雄激励（上限1个 + 溢出转交 + 人类机敏 + 音乐家鼓舞之歌 + 10级勇士英雄斗士）与章节完结自动翻页测试。"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from agent_tools import AgentToolService
from game_logic import GameLogic
from models import AdventureHook, Character
from rest_rules import take_long_rest, take_short_rest
from rules_catalog import RuleCatalog
import storage
from test_helpers import DummyRAGEngine, build_test_state


class HeroicInspirationAndChapterRolloverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = AgentToolService(DummyRAGEngine(), storage.MonsterStorage(), RuleCatalog())

    def test_human_long_rest_resourceful_overflows_to_uninspired_teammate(self) -> None:
        state = build_test_state(False)
        state.characters.clear()
        human = Character(name="沐瑞安", species="Human", class_name="Bard", level=2, inspiration=True)
        elf = Character(name="沐诗雨", species="Elf", class_name="Paladin", level=2, inspiration=False)
        state.characters[human.character_id] = human
        state.characters[elf.character_id] = elf
        state.active_character_id = human.character_id

        result = take_long_rest(state)
        self.assertTrue(human.inspiration)
        self.assertTrue(elf.inspiration, "人类长休获得的溢出英雄激励应按 2024 规则自动转交给尚无激励的队友")
        self.assertTrue(result["patch"]["characters"][elf.character_id]["inspiration"])
        self.assertIn("转交给 沐诗雨", result["summary"])

    def test_set_inspiration_tool_overflows_to_teammate_when_recipient_already_inspired(self) -> None:
        state = build_test_state(False)
        state.characters.clear()
        c1 = Character(name="沐瑞安", species="Human", class_name="Bard", level=2, inspiration=True)
        c2 = Character(name="沐诗雨", species="Elf", class_name="Paladin", level=2, inspiration=False)
        state.characters[c1.character_id] = c1
        state.characters[c2.character_id] = c2

        exec_res = self.service.set_inspiration(state, c1.character_id, granted=True, reason="精彩交涉扮演")
        self.assertTrue(exec_res.ok)
        self.assertTrue(c2.inspiration)
        self.assertTrue(exec_res.payload["overflow_transferred"])
        self.assertEqual(exec_res.payload["character_id"], c2.character_id)
        self.assertTrue(exec_res.state_patch["characters"][c2.character_id]["inspiration"])

    def test_musician_origin_feat_grants_inspiration_up_to_proficiency_bonus_on_short_rest(self) -> None:
        state = build_test_state(False)
        state.characters.clear()
        musician = Character(
            name="琴师",
            species="Elf",
            class_name="Bard",
            level=1,
            origin_feat="Musician",
            inspiration=False,
        )
        ally1 = Character(name="盾卫", species="Dwarf", class_name="Fighter", level=1, inspiration=False)
        ally2 = Character(name="游侠", species="Elf", class_name="Ranger", level=1, inspiration=False)
        for c in (musician, ally1, ally2):
            state.characters[c.character_id] = c

        # 1 级熟练加值 PB = 2，最多令 2 名未持激励角色获得英雄激励
        out = take_short_rest(state)
        inspired_count = sum(1 for c in state.characters.values() if c.inspiration)
        self.assertEqual(inspired_count, 2)
        self.assertIn("鼓舞之歌", out["summary"])

    def test_level_10_champion_fighter_gains_heroic_warrior_inspiration_at_turn_start(self) -> None:
        state = build_test_state(False)
        state.characters.clear()
        champ = Character(
            name="艾隆",
            species="Dwarf",
            class_name="Fighter",
            level=10,
            subclass_id="champion",
            subclass_name="勇士",
            hp_current=84,
            hp_max=84,
            ac=18,
            inspiration=False,
        )
        state.characters[champ.character_id] = champ
        state.active_character_id = champ.character_id

        logic = GameLogic(state)
        enc = logic.start_encounter(["食人魔"], enemy_hp=59, enemy_ac=11)
        # 手动设定先攻使食人魔先动、勇士第二位行动，验证 advance_turn 到勇士回合开始时自动授予英雄激励
        champ_cmb = next(c for c in enc.combatants.values() if c.linked_character_id == champ.character_id)
        enemy_cmb = next(c for c in enc.combatants.values() if c.side == "enemy")
        logic.set_initiative(enemy_cmb.combatant_id, 20)
        logic.set_initiative(champ_cmb.combatant_id, 15)
        self.assertFalse(champ.inspiration)

        step = self.service.advance_turn(state)
        self.assertTrue(step.ok)
        self.assertEqual(step.payload["current_combatant_id"], champ_cmb.combatant_id)
        self.assertTrue(champ.inspiration)
        self.assertIn("英雄斗士", step.tool_result.summary)
        self.assertTrue(step.state_patch["characters"][champ.character_id]["inspiration"])

    def test_record_chapter_progress_completed_strips_duplicate_prefixes_and_advances_to_next_chapter(self) -> None:
        state = build_test_state(True)
        state.campaign.selected_adventure_id = "mod-waterdeep-vault"
        state.campaign.available_adventures = [
            AdventureHook(
                adventure_id="mod-waterdeep-vault",
                title="深水暗流：金龙秘钥",
                summary="测试模组",
            )
        ]

        res = self.service.record_chapter_progress(
            state,
            chapter_title="第一章：深水暗流：金龙秘钥 · 张口巨门与错绑之客",
            summary="救出弗隆并接手巨魔头骨巷旧酒馆地契。",
            chapter_number=1,
            completed=True,
        )
        self.assertTrue(res.ok)
        self.assertEqual(len(state.campaign.completed_chapters), 1)
        self.assertEqual(state.campaign.completed_chapters[0].title, "张口巨门与错绑之客")
        self.assertEqual(state.campaign.current_chapter_number, 2)
        self.assertEqual(state.campaign.current_chapter_title, "巨魔头骨巷的旧宅与暗流")


if __name__ == "__main__":
    unittest.main()
