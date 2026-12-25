import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from adventure_service import (
    AI_GENERATED_ADVENTURE_ID,
    CUSTOM_OPENING_ADVENTURE_ID,
    apply_selected_adventure,
    build_ai_adventure_prompt,
    ensure_ai_generated_adventure_option,
    generate_initial_adventures,
    is_custom_opening_adventure_id,
    is_model_generated_adventure_id,
    parse_generated_adventure,
    parse_generated_adventure_bundle,
)
from dm_engine import DMEngine
from models import AdventureHook, Character, GameState
from player_projection import player_payload


class AdventureServiceTest(unittest.TestCase):
    def test_initial_adventures_include_small_medium_large_modules_and_ai_option(self) -> None:
        hooks = generate_initial_adventures(
            [Character(name="艾拉", class_name="Wizard", species="Elf", level=1)]
        )

        self.assertEqual(len(hooks), 7)
        self.assertEqual(hooks[-1].adventure_id, AI_GENERATED_ADVENTURE_ID)
        self.assertEqual(hooks[-1].scale, "improv")
        scales = [hook.scale for hook in hooks[:-1]]
        self.assertEqual(scales.count("small"), 2)
        self.assertEqual(scales.count("medium"), 2)
        self.assertEqual(scales.count("large"), 2)
        for hook in hooks[:-1]:
            dumped = hook.model_dump()
            self.assertTrue(hook.opening_scene)
            self.assertTrue(hook.recommended_levels)
            self.assertTrue(hook.estimated_chapters)
            self.assertTrue(hook.setting)
            self.assertNotIn("world_entries", dumped)
            self.assertNotIn("opening_suggestions", dumped)

    def test_all_catalog_modules_seed_valid_world_and_preserve_secret_isolation(self) -> None:
        hooks = generate_initial_adventures(
            [Character(name="托林", class_name="Fighter", species="Dwarf", level=1)]
        )
        for hook in hooks[:-1]:
            state = GameState(game_id=f"test-{hook.adventure_id}", title=hook.title)
            applied = apply_selected_adventure(state, hook)
            self.assertIn(hook.title, state.campaign.current_chapter_title)
            self.assertTrue(state.campaign.current_location, f"{hook.adventure_id} missing starting_location")
            self.assertGreaterEqual(len(state.campaign.active_objectives), 2)
            self.assertGreaterEqual(len(applied["seeded_entry_ids"]), 8)
            self.assertGreaterEqual(len(state.world.entries), 8)
            state.world.check_links()

            kinds = {entry.fact.kind for entry in state.world.entries.values()}
            for required_kind in ("faction", "npc", "location", "secret", "clock", "quest"):
                self.assertIn(required_kind, kinds, f"{hook.adventure_id} missing kind {required_kind}")

            projected = player_payload(state.model_dump(mode="json"))
            self.assertNotIn("world", projected)
            self.assertGreaterEqual(len(projected.get("known_world") or []), 2)
            projected_text = str(projected)
            for entry in state.world.entries.values():
                if entry.fact.kind == "secret":
                    self.assertNotIn(entry.fact.summary, projected_text)
                if entry.fact.kind == "clock":
                    self.assertNotIn(entry.fact.trigger, projected_text)

    def test_parse_generated_adventure_from_fenced_json(self) -> None:
        raw_response = """```json
{
  "title": "雾港血契",
  "summary": "港口夜雾中，一份被盗契约把码头行会和失踪水手的家属推向冲突。",
  "tone": "街头诡秘",
  "difficulty": "中等",
  "opening_scene": "你们抵达雾港时，潮水已经漫过旧码头的第二级石阶。一个浑身湿透的书记员把蜡封残片塞进你手里，身后传来行会打手的脚步声。远处钟楼只敲了半下，雾里却有人回答。",
  "opening_suggestions": [
    {"label": "护住书记员", "action": "我挡在书记员和行会打手之间，要求他们先说明来意。"}
  ]
}
```"""

        hook = parse_generated_adventure(raw_response)

        self.assertTrue(hook.adventure_id.startswith("adv-ai-"))
        self.assertNotEqual(hook.adventure_id, AI_GENERATED_ADVENTURE_ID)
        self.assertTrue(is_model_generated_adventure_id(hook.adventure_id))
        self.assertEqual(hook.title, "雾港血契")
        self.assertEqual(hook.scale, "improv")
        self.assertIn("码头行会", hook.summary)
        self.assertNotIn("opening_suggestions", hook.model_dump())

    def test_improv_adventure_bundle_and_offline_engine_seed_world(self) -> None:
        raw_bundle = """{
  "title": "晨雾港暗账",
  "summary": "晨雾港的税官在午夜失踪，货栈里留下一箱刻着陌生家族徽记的银锭。",
  "tone": "海港悬疑",
  "difficulty": "标准",
  "setting": "剑湾南岸·晨雾港",
  "starting_location": "晨雾港三号货栈",
  "starting_objectives": ["检查银锭徽记", "询问值夜税吏"],
  "opening_scene": "晨雾刚散，三号货栈的铁门虚掩着，门闩上有新鲜的撬痕。值夜税吏正攥着半张烧焦的提货单发抖。",
  "world_entries": [
    {"entry_id": "loc-pier", "fact": {"kind": "location", "title": "三号货栈", "summary": "港口北翼木构货栈。"}, "basis": "即兴", "public_discovery": {"title": "货栈异常", "summary": "门闩有撬痕。"}},
    {"entry_id": "sec-smuggler", "fact": {"kind": "secret", "title": "真正内鬼", "summary": "港务长私自倒卖军械。", "links": ["loc-pier"]}, "basis": "即兴"},
    {"entry_id": "clk-ship", "fact": {"kind": "clock", "title": "货船离港", "summary": "走私船即将起锚。", "segments": 4, "trigger": "证据彻底消失。", "links": ["sec-smuggler"]}, "basis": "即兴", "progress": 0}
  ]
}"""
        hook, seed = parse_generated_adventure_bundle(raw_bundle)
        state = GameState(game_id="improv-test", title="improv-test")
        applied = apply_selected_adventure(state, hook, seed=seed)
        self.assertEqual(state.campaign.current_location, "晨雾港三号货栈")
        self.assertEqual(len(applied["seeded_entry_ids"]), 3)
        projected = player_payload(state.model_dump(mode="json"))
        self.assertEqual(len(projected.get("known_world") or []), 1)
        self.assertNotIn("港务长私自倒卖军械", str(projected))

        engine = DMEngine(enable_model=False, checkpoint_mode="memory")
        try:
            offline_state = GameState(game_id="offline-improv", title="offline-improv")
            offline_hook, offline_seed = engine.generate_improv_adventure(offline_state)
            self.assertTrue(offline_hook.opening_scene)
            self.assertGreaterEqual(len(offline_seed.get("world_entries") or []), 4)
        finally:
            engine.close()

    def test_legacy_purged_adventures_refresh_automatically_for_unstarted_games(self) -> None:
        legacy_hooks = [
            AdventureHook(adventure_id="adv-ashes-under-blackbarrow", title="黑冢下的余烬", summary="旧"),
            AdventureHook(adventure_id="adv-the-lantern-road-debt", title="灯路旧债", summary="旧"),
        ]
        refreshed = ensure_ai_generated_adventure_option(legacy_hooks)
        ids = [hook.adventure_id for hook in refreshed]
        self.assertNotIn("adv-ashes-under-blackbarrow", ids)
        self.assertIn("mod-sunless-sanctum", ids)
        self.assertIn("mod-phandelver-forge", ids)
        self.assertIn("mod-ravenloft-mists", ids)
        self.assertEqual(ids[-1], AI_GENERATED_ADVENTURE_ID)

    def test_generated_adventure_accepts_diverse_themes_when_fields_valid(self) -> None:
        raw_response = """{
  "title": "荒村古井",
  "summary": "山村井畔的黑色陶坛裂开，井底传来不祥回响。",
  "tone": "志怪悬疑",
  "difficulty": "中等",
  "opening_scene": "山村井畔倒着一尊裂开的黑陶坛，香灰洒了一地。庙祝跪在石阶前，村老说井底昨晚有人应声。"
}"""
        hook = parse_generated_adventure(raw_response)
        self.assertEqual(hook.title, "荒村古井")

    def test_generated_adventure_rejects_missing_required_fields(self) -> None:
        with self.assertRaises(ValueError):
            parse_generated_adventure('{"title": "只有标题"}')

    def test_catalog_modules_provide_three_alternate_openings_and_support_custom_overrides(self) -> None:
        hero = Character(
            name="艾拉",
            gender="女",
            appearance="披深蓝星纹披风",
            personality="温和但刨根问底",
            backstory="寻找古龙教派遗失星图",
            class_name="Wizard",
            species="Elf",
            level=1,
        )
        hooks = generate_initial_adventures([hero])
        for hook in hooks[:-1]:
            self.assertEqual(len(hook.alternate_openings), 3, f"{hook.adventure_id} should have 3 openings")
            second = hook.alternate_openings[1]
            state = GameState(game_id=f"alt-{hook.adventure_id}", title=hook.title)
            applied = apply_selected_adventure(state, hook, opening_id=second.opening_id)
            self.assertIn(second.opening_scene, applied["opening_message"])
            self.assertEqual(state.campaign.current_location, second.starting_location)
            self.assertGreaterEqual(len(state.world.entries), 8)

        # Custom opening override on a pre-built module keeps world entries while replacing opening scene
        first_hook = hooks[0]
        custom_state = GameState(game_id="custom-mod-open", title="custom-mod-open")
        applied_custom = apply_selected_adventure(
            custom_state,
            first_hook,
            custom_starting_location="橡树镇铁匠铺门廊",
            custom_opening_scene="暴雨将你们困在橡树镇铁匠铺门廊下，一名浑身泥水的少年正抱着一枚残破印戒撞进雨幕。",
        )
        self.assertEqual(custom_state.campaign.current_location, "橡树镇铁匠铺门廊")
        self.assertIn("暴雨将你们困在橡树镇铁匠铺门廊下", applied_custom["opening_message"])
        self.assertGreaterEqual(len(custom_state.world.entries), 8)

        # Improv prompt weaves character persona and player opening directive
        prompt = build_ai_adventure_prompt([hero], hooks, opening_prompt="暴风雪封山的边陲修道院命案")
        self.assertIn("披深蓝星纹披风", prompt)
        self.assertIn("寻找古龙教派遗失星图", prompt)
        self.assertIn("暴风雪封山的边陲修道院命案", prompt)
        self.assertTrue(is_custom_opening_adventure_id(CUSTOM_OPENING_ADVENTURE_ID))


if __name__ == "__main__":
    unittest.main()
