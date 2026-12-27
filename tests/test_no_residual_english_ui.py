"""全量玩家可见规则文本纯中文化审计测试：防止出现 `圣武士's Smite`、`至圣斩Divine Smite` 或跨职业串台描述。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

import main as api_main
from level_creation import progression
from level_up_engine import build_level_up_preview
from models import Character, GameState

LATIN_SPAN_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*(?:\s+[A-Za-z][A-Za-z'’\-]*)*")
ALLOWED_TABLETOP_TOKENS = frozenset(
    {
        "d4", "d6", "d8", "d10", "d12", "d20", "d100",
        "DC", "AC", "HP", "GP", "SP", "CP", "EP", "PP", "XP", "CR", "Lv", "PB",
        "STR", "DEX", "CON", "INT", "WIS", "CHA",
        "V", "S", "M", "DM", "NPC", "AI", "API", "CLI", "URL", "ID",
    }
)


def find_residual_english(text: str) -> list[str]:
    if not isinstance(text, str) or not text:
        return []
    hits = []
    for match in LATIN_SPAN_RE.finditer(text):
        token = match.group(0).strip()
        if len(token) <= 1 or token in ALLOWED_TABLETOP_TOKENS or re.match(r"^\d*d\d+$", token, re.IGNORECASE):
            continue
        hits.append(token)
    return hits


def display_of(obj: dict, field: str) -> str:
    return str(obj.get(f"{field}_display") or obj.get(field) or "")


class NoResidualEnglishUITests(unittest.TestCase):
    def test_paladin_level_2_smite_and_class_scoped_feature_descriptions_are_pure_chinese(self) -> None:
        paladin = Character(name="沐诗雨", species="Human", class_name="Paladin", level=1)
        paladin.pending_level_ups = 1
        preview = api_main._add_display_fields(build_level_up_preview(api_main.rule_catalog, paladin))
        by_name = {f["name"]: f for f in preview["new_features"]}

        self.assertIn("Paladin's Smite", by_name)
        smite = by_name["Paladin's Smite"]
        self.assertEqual(smite["name_display"], "圣武士斩击")
        desc = display_of(smite, "description")
        self.assertIn("至圣斩", desc)
        self.assertEqual(find_residual_english(desc), [], f"至圣斩特性描述残留英文: {desc!r}")

        # 验证同名特性（Spellcasting / Channel Divinity）按职业隔离，不再串台到其他职业
        bard = Character(name="沐瑞安", species="Human", class_name="Bard", level=1)
        bard_shown = api_main._add_display_fields(
            {
                "class_name": "Bard",
                "class_features": [{"name": "Spellcasting", "level": 1, "origin": "Bard"}],
            }
        )
        bard_spell_desc = display_of(bard_shown["class_features"][0], "description")
        self.assertNotIn("圣武士法术", bard_spell_desc)
        self.assertEqual(find_residual_english(bard_spell_desc), [])

        cleric = Character(name="牧者", species="Human", class_name="Cleric", level=1)
        cleric.pending_level_ups = 1
        cleric_prev = api_main._add_display_fields(build_level_up_preview(api_main.rule_catalog, cleric))
        cd_feat = next(f for f in cleric_prev["new_features"] if f["name"] == "Channel Divinity")
        cd_desc = display_of(cd_feat, "description")
        self.assertIn("神圣火花", cd_desc)
        self.assertNotIn("其他圣武士特性", cd_desc)
        self.assertEqual(find_residual_english(cd_desc), [])

    def test_all_12_classes_and_48_subclasses_have_zero_residual_english_in_display_fields(self) -> None:
        prog = progression()
        leaks: list[str] = []

        for cls_name, cls_data in prog.items():
            subclasses = cls_data.get("subclasses", [])
            first_sub = subclasses[0]["id"] if subclasses else ""
            for lvl in range(1, 20):
                ch = Character(
                    name="测试",
                    species="Human",
                    class_name=cls_name,
                    level=lvl,
                    subclass_id=(first_sub if lvl >= 3 else ""),
                )
                ch.pending_level_ups = 1
                prev = api_main._add_display_fields(
                    build_level_up_preview(
                        api_main.rule_catalog,
                        ch,
                        subclass_id=(first_sub if lvl + 1 >= 3 else ""),
                    )
                )
                for feat in prev.get("new_features", []):
                    for field in ("name", "description", "source_label"):
                        bad = find_residual_english(display_of(feat, field))
                        if bad:
                            leaks.append(f"{cls_name} L{lvl+1} feat[{feat.get('name')}].{field}: {bad}")
                for rname, rpool in (prev.get("new_resources") or {}).items():
                    for field in ("display_name", "rules_text", "description"):
                        bad = find_residual_english(display_of(rpool, field))
                        if bad:
                            leaks.append(f"{cls_name} L{lvl+1} res[{rname}].{field}: {bad}")
                if lvl == 2:
                    for sub in prev.get("subclasses", []):
                        bad = find_residual_english(display_of(sub, "name"))
                        if bad:
                            leaks.append(f"{cls_name} sub[{sub.get('id')}]: {bad}")
                    for variant in prev.get("spell_variants_display") or prev.get("spell_variants") or []:
                        bad = find_residual_english(variant)
                        if bad:
                            leaks.append(f"{cls_name} variant[{variant}]: {bad}")

            for sub in subclasses[1:]:
                sub_id = sub["id"]
                unlock_prev_levels = sorted(
                    {max(2, int(f["level"]) - 1) for f in sub.get("features", []) if 3 <= int(f["level"]) <= 20}
                )
                for lvl in unlock_prev_levels:
                    ch = Character(
                        name="测试",
                        species="Human",
                        class_name=cls_name,
                        level=lvl,
                        subclass_id=(sub_id if lvl >= 3 else ""),
                    )
                    ch.pending_level_ups = 1
                    prev = api_main._add_display_fields(
                        build_level_up_preview(api_main.rule_catalog, ch, subclass_id=sub_id)
                    )
                    for feat in prev.get("new_features", []):
                        for field in ("name", "description"):
                            bad = find_residual_english(display_of(feat, field))
                            if bad:
                                leaks.append(f"{cls_name}/{sub_id} L{lvl+1} feat[{feat.get('name')}].{field}: {bad}")

        self.assertEqual(leaks, [], "发现未清理的英文短语:\n" + "\n".join(leaks[:30]))

    def test_action_options_projects_pure_chinese_features_and_resource_rules_text_display(self) -> None:
        hero = api_main.rule_catalog.apply_builder_defaults(
            Character(name="沐诗雨", species="Human", class_name="Paladin", level=2)
        )
        state = GameState(
            game_id="loc-check",
            characters={hero.character_id: hero},
            active_character_id=hero.character_id,
        )
        actor = api_main.action_options_payload(state)["actors"][0]
        for feat in actor["class_features"]:
            self.assertEqual(find_residual_english(display_of(feat, "name")), [])
            self.assertEqual(find_residual_english(display_of(feat, "description")), [])
        for rname, rpool in actor["resources"].items():
            self.assertEqual(find_residual_english(display_of(rpool, "display_name")), [], rname)
            self.assertEqual(find_residual_english(display_of(rpool, "rules_text")), [], rname)


if __name__ == "__main__":
    unittest.main()
