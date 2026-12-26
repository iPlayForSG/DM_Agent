import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

import main as api
from agent_tools import AgentToolService
from game_logic import GameLogic
from models import ActiveSpellEffect
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_helpers import DummyRAGEngine, build_test_state


class SceneActorCleanupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = build_test_state(True)
        self.hero = self.state.get_active_char()
        self.service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())

    def test_same_scene_continuous_combat_retains_previous_encounter_states(self) -> None:
        # 第一波战斗：1 死 1 昏迷俘虏
        with patch("game_logic.random.randint", return_value=12):
            s1 = self.service.start_encounter(
                self.state,
                enemy_names=["地精哨兵", "地精俘虏"],
                enemy_hp=10,
                enemy_ac=12,
                clear_previous_scene_actors=False,
            )
        self.assertTrue(s1.ok, s1.error)
        logic = GameLogic(self.state)
        sentinel = logic.get_combatant("地精哨兵")
        captive = logic.get_combatant("地精俘虏")
        logic.update_target_hp(sentinel.combatant_id, -20)
        logic.set_defeat_state(sentinel.combatant_id, "dead")
        logic.update_target_hp(captive.combatant_id, -10)
        logic.set_defeat_state(captive.combatant_id, "captured")
        self.assertTrue(self.service.end_encounter(self.state).ok)

        # 同一场景原地爆发第二波增援（clear_previous_scene_actors=False）：保留前一波现场人物状态
        with patch("game_logic.random.randint", return_value=12):
            s2 = self.service.start_encounter(
                self.state,
                enemy_names=["地精增援"],
                enemy_hp=10,
                enemy_ac=12,
                clear_previous_scene_actors=False,
            )
        self.assertTrue(s2.ok, s2.error)
        scene_names = {a.name: a.defeat_state for a in self.state.scene_actors.values()}
        self.assertEqual(scene_names.get("地精哨兵"), "dead")
        self.assertEqual(scene_names.get("地精俘虏"), "captured")

    def test_changed_scene_new_combat_clears_old_corpses_and_preserves_companions_and_new_room_hostages(self) -> None:
        # 旧仓库遗留 NPC + 同行盟友雷纳尔
        r_old = self.service.register_scene_actor(
            self.state,
            name="黑羽剑客",
            source="烛巷旧仓库",
            template_ref="mon-mm25-kenku",
        )
        self.assertTrue(r_old.ok, r_old.error)
        r_comp = self.service.recruit_companion(
            self.state,
            name="雷纳尔·无冬",
            hp_max=66,
            ac=17,
            ability_scores={"strength": 12, "dexterity": 18, "constitution": 12, "intelligence": 14, "wisdom": 11, "charisma": 15},
        )
        self.assertTrue(r_comp.ok, r_comp.error)

        # 外围哨站第一场战斗：击杀两名地精后结束战斗
        with patch("game_logic.random.randint", return_value=12):
            self.assertTrue(
                self.service.start_encounter(self.state, enemy_names=["地精哨兵", "地精暗哨"], enemy_hp=10, enemy_ac=13).ok
            )
        logic = GameLogic(self.state)
        for gname in ("地精哨兵", "地精暗哨"):
            g = logic.get_combatant(gname)
            logic.update_target_hp(g.combatant_id, -20)
            logic.set_defeat_state(g.combatant_id, "dead")
        self.assertTrue(self.service.end_encounter(self.state).ok)

        # 推进到新场景（下水道深处审讯室 loc-sewer-hideout）：登记新房间敌人与同房人质弗隆
        stats = {"strength": 12, "dexterity": 12, "constitution": 12, "intelligence": 10, "wisdom": 10, "charisma": 10}
        self.assertTrue(
            self.service.register_scene_actor(self.state, name="半兽人审讯官格鲁姆沙", source="loc-sewer-hideout", creature_type="Humanoid", hp_max=27, ac=13, ability_scores=stats).ok
        )
        self.assertTrue(
            self.service.register_scene_actor(self.state, name="噬脑怪", source="loc-sewer-hideout", creature_type="Aberration", hp_max=23, ac=12, ability_scores=stats).ok
        )
        self.assertTrue(
            self.service.register_scene_actor(self.state, name="弗隆·布拉格马", source="loc-sewer-hideout", creature_type="Humanoid", hp_max=9, ac=11, ability_scores=stats).ok
        )

        # 换场景开战（clear_previous_scene_actors=True）
        with patch("game_logic.random.randint", return_value=14):
            start_boss = self.service.start_encounter(
                self.state,
                enemy_names=["半兽人审讯官格鲁姆沙", "噬脑怪"],
                clear_previous_scene_actors=True,
            )
        self.assertTrue(start_boss.ok, start_boss.error)

        # 1) 旧场景的黑羽剑客与外围已死的地精哨兵/地精暗哨全部清除
        remaining_scene_names = {a.name for a in self.state.scene_actors.values()}
        self.assertNotIn("黑羽剑客", remaining_scene_names)
        self.assertNotIn("地精哨兵", remaining_scene_names)
        self.assertNotIn("地精暗哨", remaining_scene_names)
        # 2) 已进入先攻的本场敌人不再重复残留在 scene_actors 中
        self.assertNotIn("半兽人审讯官格鲁姆沙", remaining_scene_names)
        self.assertNotIn("噬脑怪", remaining_scene_names)
        # 3) 同行盟友雷纳尔与同房间人质弗隆完好保留
        self.assertIn("雷纳尔·无冬", remaining_scene_names)
        self.assertIn("弗隆·布拉格马", remaining_scene_names)

        # 4) 前端右侧 SceneActorPanel 对应的数据源不再出现已死亡的旧地精
        opts = api.action_options_payload(self.state)
        dead_scene_npcs = [
            a["name"]
            for a in opts["actors"]
            if a.get("scene_actor") and not a.get("is_companion") and a.get("defeat_state") == "dead"
        ]
        self.assertEqual(dead_scene_npcs, [])

    def test_set_scene_clears_old_actors_updates_location_and_ends_orphaned_spell_effects(self) -> None:
        reg = self.service.register_scene_actor(
            self.state,
            name="旧巷守卫",
            source="外巷",
            template_ref="mon-mm25-kenku",
        )
        self.assertTrue(reg.ok, reg.error)
        guard_id = reg.payload["actor"]["combatant_id"]
        self.hero.concentration_spell = "魅惑人类"
        self.hero.concentration_spell_level = 1
        self.state.active_spell_effects.append(
            ActiveSpellEffect(
                effect_id="eff-old-charm",
                cast_id="cast-old-charm",
                rule_id="charm_person",
                spell_name="魅惑人类",
                caster_id=self.hero.character_id,
                target_id=guard_id,
                save_dc=13,
                conditions=["Charmed"],
                added_conditions=["Charmed"],
                requires_concentration=True,
                expires_at_seconds=3600,
            )
        )

        res = self.service.set_scene(
            self.state,
            scene="exploration",
            location="深水城南区旅店",
            clear_previous_scene_actors=True,
        )
        self.assertTrue(res.ok, res.error)
        self.assertEqual(self.state.campaign.current_location, "深水城南区旅店")
        self.assertNotIn(guard_id, self.state.scene_actors)
        self.assertEqual(self.state.active_spell_effects, [])
        self.assertEqual(self.hero.concentration_spell, "")


if __name__ == "__main__":
    unittest.main()
