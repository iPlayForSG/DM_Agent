"""D&D 5e 2024（PHB 2024）十种族、血脉子选项、起源专长联动与战斗/豁免/休整规则引擎。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from models import Character, ResourcePool

ALL_18_SKILLS: Tuple[str, ...] = (
    "Acrobatics",
    "Animal Handling",
    "Arcana",
    "Athletics",
    "Deception",
    "History",
    "Insight",
    "Intimidation",
    "Investigation",
    "Medicine",
    "Nature",
    "Perception",
    "Performance",
    "Persuasion",
    "Religion",
    "Sleight of Hand",
    "Stealth",
    "Survival",
)

SKILL_ZH: Dict[str, str] = {
    "Acrobatics": "杂技",
    "Animal Handling": "驯兽",
    "Arcana": "奥秘",
    "Athletics": "运动",
    "Deception": "欺瞒",
    "History": "历史",
    "Insight": "洞悉",
    "Intimidation": "威吓",
    "Investigation": "调查",
    "Medicine": "医药",
    "Nature": "自然",
    "Perception": "察觉",
    "Performance": "表演",
    "Persuasion": "游说",
    "Religion": "宗教",
    "Sleight of Hand": "巧手",
    "Stealth": "隐匿",
    "Survival": "求生",
}

DAMAGE_TYPE_ZH: Dict[str, str] = {
    "acid": "强酸",
    "cold": "寒冷",
    "fire": "火焰",
    "force": "力场",
    "lightning": "闪电",
    "necrotic": "暗蚀",
    "poison": "毒素",
    "psychic": "心灵",
    "radiant": "光耀",
    "thunder": "雷鸣",
}

SPELL_ABILITY_ZH: Dict[str, str] = {
    "INT": "智力",
    "WIS": "感知",
    "CHA": "魅力",
}

SPECIES_ALIASES: Dict[str, str] = {
    "human": "Human",
    "人类": "Human",
    "elf": "Elf",
    "精灵": "Elf",
    "dwarf": "Dwarf",
    "矮人": "Dwarf",
    "halfling": "Halfling",
    "半身人": "Halfling",
    "aasimar": "Aasimar",
    "阿斯莫": "Aasimar",
    "神裔": "Aasimar",
    "dragonborn": "Dragonborn",
    "龙裔": "Dragonborn",
    "gnome": "Gnome",
    "侏儒": "Gnome",
    "goliath": "Goliath",
    "歌利亚": "Goliath",
    "orc": "Orc",
    "兽人": "Orc",
    "tiefling": "Tiefling",
    "提夫林": "Tiefling",
}

SPECIES_ZH: Dict[str, str] = {
    "Human": "人类",
    "Elf": "精灵",
    "Dwarf": "矮人",
    "Halfling": "半身人",
    "Aasimar": "阿斯莫",
    "Dragonborn": "龙裔",
    "Gnome": "侏儒",
    "Goliath": "歌利亚",
    "Orc": "兽人",
    "Tiefling": "提夫林",
}

from taxonomy import ORIGIN_FEAT_ZH as _CANONICAL_ORIGIN_FEAT_ZH

ORIGIN_FEAT_ZH: Dict[str, str] = {
    k: v for k, v in _CANONICAL_ORIGIN_FEAT_ZH.items() if k != "Magic Initiate"
}

REPEATABLE_ORIGIN_FEATS: Set[str] = {"skilled"}

MAGIC_INITIATE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "Magic Initiate (Cleric)": {
        "class_name": "Cleric",
        "default_ability": "WIS",
        "default_cantrips": ["神导术", "奇术"],
        "default_spell": "治愈真言",
    },
    "Magic Initiate (Druid)": {
        "class_name": "Druid",
        "default_ability": "WIS",
        "default_cantrips": ["神导术", "德鲁伊伎俩"],
        "default_spell": "治愈真言",
    },
    "Magic Initiate (Wizard)": {
        "class_name": "Wizard",
        "default_ability": "INT",
        "default_cantrips": ["法师之手", "火焰箭"],
        "default_spell": "护盾术",
    },
}

ELVEN_LINEAGES: Dict[str, Dict[str, Any]] = {
    "high_elf": {
        "id": "high_elf",
        "name_display": "高等精灵",
        "speed": 30,
        "darkvision": 60,
        "default_ability": "INT",
        "cantrip": "魔法伎俩",
        "level3_spell": "侦测魔法",
        "level5_spell": "迷踪步",
        "description": "知晓戏法《魔法伎俩》（每次完成长休可替换为另一道法师戏法）；3级习得并常驻准备《侦测魔法》，5级习得并常驻准备《迷踪步》（各可每长休免费施展1次，亦可用法术位施展）。",
    },
    "wood_elf": {
        "id": "wood_elf",
        "name_display": "木精灵",
        "speed": 35,
        "darkvision": 60,
        "default_ability": "WIS",
        "cantrip": "德鲁伊伎俩",
        "level3_spell": "大步奔行",
        "level5_spell": "行动无踪",
        "description": "基础移动速度提升至 35 尺，知晓戏法《德鲁伊伎俩》；3级习得并常驻准备《大步奔行》，5级习得并常驻准备《行动无踪》（各可每长休免费施展1次，亦可用法术位施展）。",
    },
    "drow": {
        "id": "drow",
        "name_display": "卓尔",
        "speed": 30,
        "darkvision": 120,
        "default_ability": "CHA",
        "cantrip": "舞光术",
        "level3_spell": "妖火",
        "level5_spell": "黑暗术",
        "description": "黑暗视觉范围提升至 120 尺，知晓戏法《舞光术》；3级习得并常驻准备《妖火》，5级习得并常驻准备《黑暗术》（各可每长休免费施展1次，亦可用法术位施展）。",
    },
}

GNOMISH_LINEAGES: Dict[str, Dict[str, Any]] = {
    "forest_gnome": {
        "id": "forest_gnome",
        "name_display": "森林侏儒",
        "default_ability": "INT",
        "cantrips": ["次级幻象"],
        "level1_spell": "动物交谈",
        "free_uses_prof_bonus": True,
        "description": "知晓戏法《次级幻象》，并始终准备一环法术《动物交谈》（可不消耗法术位免费施展熟练加值次，长休恢复；亦可用法术位施展）。",
    },
    "rock_gnome": {
        "id": "rock_gnome",
        "name_display": "岩石侏儒",
        "default_ability": "INT",
        "cantrips": ["修复术", "魔法伎俩"],
        "level1_spell": "",
        "free_uses_prof_bonus": False,
        "description": "知晓《修复术》与《魔法伎俩》两道戏法；可花费10分钟制造至多3台持续8小时的微型发条装置（AC 5，HP 1），触碰即可触发选定的魔法伎俩小效应（如点火、照明、奏乐）。",
    },
}

FIENDISH_LEGACIES: Dict[str, Dict[str, Any]] = {
    "infernal": {
        "id": "infernal",
        "name_display": "炼狱遗赠",
        "resistance": "fire",
        "default_ability": "CHA",
        "cantrip": "火焰箭",
        "level3_spell": "炼狱叱喝",
        "level5_spell": "黑暗术",
        "description": "获得火焰伤害抗性，习得戏法《火焰箭》；3级习得并常驻准备《炼狱叱喝》，5级习得并常驻准备《黑暗术》（各可每长休免费施展1次，亦可用法术位施展）。",
    },
    "abyssal": {
        "id": "abyssal",
        "name_display": "深渊遗赠",
        "resistance": "poison",
        "default_ability": "CHA",
        "cantrip": "毒气喷涌",
        "level3_spell": "致病射线",
        "level5_spell": "定身类人",
        "description": "获得毒素伤害抗性，习得戏法《毒气喷涌》；3级习得并常驻准备《致病射线》，5级习得并常驻准备《定身类人》（各可每长休免费施展1次，亦可用法术位施展）。",
    },
    "chthonic": {
        "id": "chthonic",
        "name_display": "幽冥遗赠",
        "resistance": "necrotic",
        "default_ability": "CHA",
        "cantrip": "颤栗之触",
        "level3_spell": "虚假生命",
        "level5_spell": "衰弱射线",
        "description": "获得暗蚀伤害抗性，习得戏法《颤栗之触》；3级习得并常驻准备《虚假生命》，5级习得并常驻准备《衰弱射线》（各可每长休免费施展1次，亦可用法术位施展）。",
    },
}

DRACONIC_ANCESTRIES: Dict[str, Dict[str, Any]] = {
    "gold": {"id": "gold", "name_display": "金龙血统", "damage_type": "fire", "description": "金龙先祖传承：获得火焰伤害抗性，吐息武器造成火焰伤害。"},
    "red": {"id": "red", "name_display": "红龙血统", "damage_type": "fire", "description": "红龙先祖传承：获得火焰伤害抗性，吐息武器造成火焰伤害。"},
    "brass": {"id": "brass", "name_display": "黄铜龙血统", "damage_type": "fire", "description": "黄铜龙先祖传承：获得火焰伤害抗性，吐息武器造成火焰伤害。"},
    "silver": {"id": "silver", "name_display": "银龙血统", "damage_type": "cold", "description": "银龙先祖传承：获得寒冷伤害抗性，吐息武器造成寒冷伤害。"},
    "white": {"id": "white", "name_display": "白龙血统", "damage_type": "cold", "description": "白龙先祖传承：获得寒冷伤害抗性，吐息武器造成寒冷伤害。"},
    "blue": {"id": "blue", "name_display": "蓝龙血统", "damage_type": "lightning", "description": "蓝龙先祖传承：获得闪电伤害抗性，吐息武器造成闪电伤害。"},
    "bronze": {"id": "bronze", "name_display": "青铜龙血统", "damage_type": "lightning", "description": "青铜龙先祖传承：获得闪电伤害抗性，吐息武器造成闪电伤害。"},
    "black": {"id": "black", "name_display": "黑龙血统", "damage_type": "acid", "description": "黑龙先祖传承：获得强酸伤害抗性，吐息武器造成强酸伤害。"},
    "copper": {"id": "copper", "name_display": "赤铜龙血统", "damage_type": "acid", "description": "赤铜龙先祖传承：获得强酸伤害抗性，吐息武器造成强酸伤害。"},
    "green": {"id": "green", "name_display": "绿龙血统", "damage_type": "poison", "description": "绿龙先祖传承：获得毒素伤害抗性，吐息武器造成毒素伤害。"},
}

GIANT_ANCESTRIES: Dict[str, Dict[str, Any]] = {
    "cloud": {
        "id": "cloud",
        "name_display": "云巨人 · 云之远迹",
        "description": "以附赠动作魔法性地传送至 30 尺内一处你可见的未占据空间（每长休可使用熟练加值次）。",
    },
    "fire": {
        "id": "fire",
        "name_display": "火巨人 · 火之燃烧",
        "description": "当你以攻击检定命中目标并造成伤害时，可对该目标额外造成 1d10 火焰伤害（每长休可使用熟练加值次）。",
    },
    "frost": {
        "id": "frost",
        "name_display": "霜巨人 · 霜之刺骨",
        "description": "当你以攻击检定命中目标并造成伤害时，可额外造成 1d6 寒冷伤害并令其速度降低 10 尺至你下回合开始（每长休可使用熟练加值次）。",
    },
    "hill": {
        "id": "hill",
        "name_display": "山丘巨人 · 山之翻撞",
        "description": "当你以攻击检定命中体型不超过大型的生物并造成伤害时，可令其直接陷入倒地状态（每长休可使用熟练加值次）。",
    },
    "stone": {
        "id": "stone",
        "name_display": "石巨人 · 石之坚韧",
        "description": "当你受到伤害时，可用反应投掷 1d12 + 体质调整值，将本次所受伤害减少该数值（每长休可使用熟练加值次）。",
    },
    "storm": {
        "id": "storm",
        "name_display": "风暴巨人 · 岚之暴鸣",
        "description": "当你被 60 尺内的生物造成伤害时，可用反应对该生物造成 1d8 雷鸣伤害（每长休可使用熟练加值次）。",
    },
}

ELF_KEEN_SENSES_SKILLS: Tuple[str, ...] = ("Insight", "Perception", "Survival")


def canonical_species_name(raw_species: str) -> str:
    clean = " ".join(str(raw_species or "").split()).strip()
    if not clean:
        return "Human"
    return SPECIES_ALIASES.get(clean.casefold(), SPECIES_ALIASES.get(clean, clean))


def is_species(character_or_species: Any, target: str) -> bool:
    raw = (
        getattr(character_or_species, "species", "") or getattr(character_or_species, "race", "")
        if hasattr(character_or_species, "species")
        else str(character_or_species or "")
    )
    return canonical_species_name(raw).casefold() == canonical_species_name(target).casefold()


def normalize_skill_key(raw_skill: str) -> str:
    clean = " ".join(str(raw_skill or "").split()).strip()
    if not clean:
        return ""
    low = clean.casefold().replace("_", " ")
    for sk in ALL_18_SKILLS:
        if sk.casefold() == low or SKILL_ZH[sk] == clean:
            return sk
    return clean


def normalize_spell_ability(raw_ability: str, fallback: str = "CHA") -> str:
    clean = str(raw_ability or "").strip().upper()
    alias = {
        "INT": "INT",
        "INTELLIGENCE": "INT",
        "智力": "INT",
        "WIS": "WIS",
        "WISDOM": "WIS",
        "感知": "WIS",
        "CHA": "CHA",
        "CHARISMA": "CHA",
        "魅力": "CHA",
    }
    return alias.get(clean, fallback)


def character_all_feat_names(character: Character) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    choices = getattr(character, "species_choices", None) or {}
    extra_origin = str(choices.get("origin_feat") or "").strip() if is_species(character, "Human") else ""
    for raw in [character.origin_feat, extra_origin, *(character.feats or [])]:
        name = str(raw or "").strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append(name)
    return out


def character_has_any_feat(character: Character, feat_name: str) -> bool:
    target = str(feat_name or "").strip().casefold()
    if not target:
        return False
    return any(f.casefold() == target for f in character_all_feat_names(character))


def species_builder_option_schemas() -> Dict[str, Dict[str, Any]]:
    """导出给建卡目录与局内种族补选弹窗的结构化选项定义。"""
    return {
        "Human": {
            "requires_choices": True,
            "fields": [
                {
                    "key": "origin_feat",
                    "label": "博才多艺 · 额外起源专长",
                    "kind": "origin_feat",
                    "required": True,
                    "description": "人类在背景赠送的起源专长之外，额外自选 1 项起源专长。",
                },
                {
                    "key": "skill",
                    "label": "技艺天赋 · 额外技能熟练",
                    "kind": "skill",
                    "required": True,
                    "allowed_skills": list(ALL_18_SKILLS),
                    "description": "人类额外获得 1 项自选技能熟练。",
                },
            ],
        },
        "Elf": {
            "requires_choices": True,
            "fields": [
                {
                    "key": "lineage",
                    "label": "精灵血系",
                    "kind": "select",
                    "required": True,
                    "options": list(ELVEN_LINEAGES.values()),
                },
                {
                    "key": "keen_senses_skill",
                    "label": "敏锐感官 · 技能熟练",
                    "kind": "skill",
                    "required": True,
                    "allowed_skills": list(ELF_KEEN_SENSES_SKILLS),
                    "description": "从洞悉、察觉或求生中选择 1 项获得技能熟练。",
                },
                {
                    "key": "spellcasting_ability",
                    "label": "血系施法属性",
                    "kind": "spell_ability",
                    "required": True,
                    "options": [
                        {"id": "INT", "name_display": "智力"},
                        {"id": "WIS", "name_display": "感知"},
                        {"id": "CHA", "name_display": "魅力"},
                    ],
                },
            ],
        },
        "Dragonborn": {
            "requires_choices": True,
            "fields": [
                {
                    "key": "ancestry",
                    "label": "龙族血统",
                    "kind": "select",
                    "required": True,
                    "options": [
                        {
                            **entry,
                            "damage_type_display": DAMAGE_TYPE_ZH.get(entry["damage_type"], entry["damage_type"]),
                        }
                        for entry in DRACONIC_ANCESTRIES.values()
                    ],
                }
            ],
        },
        "Gnome": {
            "requires_choices": True,
            "fields": [
                {
                    "key": "lineage",
                    "label": "侏儒血系",
                    "kind": "select",
                    "required": True,
                    "options": list(GNOMISH_LINEAGES.values()),
                },
                {
                    "key": "spellcasting_ability",
                    "label": "血系施法属性",
                    "kind": "spell_ability",
                    "required": True,
                    "options": [
                        {"id": "INT", "name_display": "智力"},
                        {"id": "WIS", "name_display": "感知"},
                        {"id": "CHA", "name_display": "魅力"},
                    ],
                },
            ],
        },
        "Goliath": {
            "requires_choices": True,
            "fields": [
                {
                    "key": "giant_ancestry",
                    "label": "巨人先祖恩惠",
                    "kind": "select",
                    "required": True,
                    "options": list(GIANT_ANCESTRIES.values()),
                }
            ],
        },
        "Tiefling": {
            "requires_choices": True,
            "fields": [
                {
                    "key": "legacy",
                    "label": "邪魔遗赠",
                    "kind": "select",
                    "required": True,
                    "options": [
                        {
                            **entry,
                            "resistance_display": DAMAGE_TYPE_ZH.get(entry["resistance"], entry["resistance"]),
                        }
                        for entry in FIENDISH_LEGACIES.values()
                    ],
                },
                {
                    "key": "spellcasting_ability",
                    "label": "遗赠施法属性",
                    "kind": "spell_ability",
                    "required": True,
                    "options": [
                        {"id": "CHA", "name_display": "魅力"},
                        {"id": "INT", "name_display": "智力"},
                        {"id": "WIS", "name_display": "感知"},
                    ],
                },
            ],
        },
        "Dwarf": {"requires_choices": False, "fields": []},
        "Halfling": {"requires_choices": False, "fields": []},
        "Aasimar": {"requires_choices": False, "fields": []},
        "Orc": {"requires_choices": False, "fields": []},
    }


def _resolve_spell_zh(spell_name: str, library: Any = None) -> str:
    clean = str(spell_name or "").strip()
    if not clean or library is None:
        return clean
    det = library.get_spell_details(clean)
    return str(det.get("name") or clean).strip() if det else clean


def compute_species_profile(character: Character, library: Any = None) -> Dict[str, Any]:
    """根据角色当前种族、等级与 species_choices 计算完整 D&D 2024 种族特性、法术、资源、抗性、黑暗视觉与待选状态。"""
    sp = canonical_species_name(character.species or character.race)
    sp_zh = SPECIES_ZH.get(sp, sp)
    src_label = f"《玩家手册2024》 · {sp_zh}"
    lvl = max(1, int(character.level or 1))
    pb = 2 + (lvl - 1) // 4
    con_mod = (int(character.stats.constitution) - 10) // 2
    choices: Dict[str, Any] = dict(getattr(character, "species_choices", None) or {})

    base_speed = 30
    darkvision = 0
    resistances: List[str] = []
    hp_per_level = 0
    subspecies_display = ""
    extra_origin_feat = ""
    granted_skills: List[str] = []
    granted_cantrips: List[str] = []
    granted_spells: List[str] = []
    innate_spell_abilities: Dict[str, str] = {}
    free_spell_resources: Dict[str, Dict[str, Any]] = {}
    species_resources: Dict[str, Dict[str, Any]] = {}
    traits: List[Dict[str, Any]] = []

    default_class_cast_ab = normalize_spell_ability(character.spells.ability, "")

    def _apply_magic_initiate_selection(
        feat_key: str,
        raw_ability: str,
        raw_cantrips: Iterable[str],
        raw_spell: str,
    ) -> None:
        mi_cfg = MAGIC_INITIATE_DEFAULTS[feat_key]
        mi_ab = normalize_spell_ability(
            str(raw_ability or ""),
            default_class_cast_ab or mi_cfg["default_ability"],
        )
        mi_cantrips = [
            _resolve_spell_zh(c, library)
            for c in list(raw_cantrips or [])[:2]
            if str(c or "").strip()
        ]
        mi_spell = _resolve_spell_zh(str(raw_spell or ""), library)
        for c_name in mi_cantrips:
            if c_name not in granted_cantrips:
                granted_cantrips.append(c_name)
            innate_spell_abilities[c_name] = mi_ab
        if mi_spell:
            if mi_spell not in granted_spells:
                granted_spells.append(mi_spell)
            innate_spell_abilities[mi_spell] = mi_ab
            res_key = f"Species Spell: {mi_spell}"
            free_spell_resources[res_key] = {
                "spell_name": mi_spell,
                "max_value": 1,
                "display_name": f"{mi_spell}（魔法学徒免费）",
                "description": f"通过起源专长【{ORIGIN_FEAT_ZH.get(feat_key, feat_key)}】习得常驻法术《{mi_spell}》（施法属性：{SPELL_ABILITY_ZH[mi_ab]}）；每次长休可不消耗法术位免费施展 1 次《{mi_spell}》，亦可用法术位施展。",
            }

    bg_origin_feat = str(character.origin_feat or "").strip()
    origin_feat_spec = (getattr(character, "feat_choices", None) or {}).get("origin")
    if isinstance(origin_feat_spec, dict):
        if bg_origin_feat in MAGIC_INITIATE_DEFAULTS and (
            origin_feat_spec.get("cantrips") or origin_feat_spec.get("spell")
        ):
            _apply_magic_initiate_selection(
                bg_origin_feat,
                str(origin_feat_spec.get("spellcasting_ability") or ""),
                origin_feat_spec.get("cantrips") or [],
                str(origin_feat_spec.get("spell") or ""),
            )
        elif bg_origin_feat == "Skilled" and origin_feat_spec.get("skilled_skills"):
            for raw_sk in list(origin_feat_spec.get("skilled_skills") or [])[:3]:
                nsk = normalize_skill_key(str(raw_sk or ""))
                if nsk in ALL_18_SKILLS and nsk not in granted_skills:
                    granted_skills.append(nsk)

    if sp == "Human":
        chosen_feat = str(choices.get("origin_feat") or "").strip()
        chosen_skill = normalize_skill_key(str(choices.get("skill") or ""))
        if chosen_feat:
            extra_origin_feat = chosen_feat
        if chosen_skill in ALL_18_SKILLS:
            granted_skills.append(chosen_skill)

        if chosen_feat == "Skilled":
            for raw_sk in (choices.get("skilled_skills") or [])[:3]:
                nsk = normalize_skill_key(str(raw_sk or ""))
                if nsk in ALL_18_SKILLS and nsk not in granted_skills:
                    granted_skills.append(nsk)
        elif chosen_feat in MAGIC_INITIATE_DEFAULTS:
            mi_cfg = MAGIC_INITIATE_DEFAULTS[chosen_feat]
            _apply_magic_initiate_selection(
                chosen_feat,
                str(choices.get("magic_initiate_ability") or ""),
                choices.get("magic_initiate_cantrips") or mi_cfg["default_cantrips"],
                str(choices.get("magic_initiate_spell") or mi_cfg["default_spell"]),
            )

        traits.append(
            {
                "id": "Resourceful",
                "name": "Resourceful",
                "name_display": "适应力（机敏）",
                "source_label": src_label,
                "description": "每当你完成一次长休时，你自动获得英雄激励（若本人已有英雄激励，按 2024 规则可转交给尚无激励的同伴）。",
            }
        )
        skill_zh = SKILL_ZH.get(chosen_skill, "")
        traits.append(
            {
                "id": "Skillful",
                "name": "Skillful",
                "name_display": f"技艺天赋（{skill_zh}）" if skill_zh else "技艺天赋",
                "source_label": src_label,
                "description": (
                    f"人类天生具备广泛的学习能力，已通过该特质获得【{skill_zh}】技能熟练。"
                    if skill_zh
                    else "人类天生具备广泛的学习能力，额外获得一项自选技能的熟练。"
                ),
            }
        )
        feat_zh = ORIGIN_FEAT_ZH.get(chosen_feat, chosen_feat) if chosen_feat else ""
        traits.append(
            {
                "id": "Versatile",
                "name": "Versatile",
                "name_display": f"博才多艺（{feat_zh}）" if feat_zh else "博才多艺",
                "source_label": src_label,
                "description": (
                    f"人类额外获得一项自选起源专长：【{feat_zh}】。"
                    if feat_zh
                    else "除出身背景赠送的起源专长外，人类额外获得一项自选起源专长。"
                ),
            }
        )

    elif sp == "Elf":
        darkvision = 60
        lin_key = str(choices.get("lineage") or "").strip().lower()
        lin = ELVEN_LINEAGES.get(lin_key)
        keen_sk = normalize_skill_key(str(choices.get("keen_senses_skill") or ""))
        cast_ab = normalize_spell_ability(
            str(choices.get("spellcasting_ability") or ""),
            default_class_cast_ab or (lin["default_ability"] if lin else "INT"),
        )
        if lin:
            subspecies_display = lin["name_display"]
            base_speed = int(lin["speed"])
            darkvision = int(lin["darkvision"])
            c_raw = str(choices.get("lineage_cantrip") or lin["cantrip"]).strip()
            c_zh = _resolve_spell_zh(c_raw, library)
            if c_zh:
                granted_cantrips.append(c_zh)
                innate_spell_abilities[c_zh] = cast_ab
            if lvl >= 3 and lin.get("level3_spell"):
                s3 = _resolve_spell_zh(lin["level3_spell"], library)
                granted_spells.append(s3)
                innate_spell_abilities[s3] = cast_ab
                rk3 = f"Species Spell: {s3}"
                free_spell_resources[rk3] = {
                    "spell_name": s3,
                    "max_value": 1,
                    "display_name": f"{s3}（{lin['name_display']}血系）",
                    "description": f"精灵血系【{lin['name_display']}】常驻准备法术《{s3}》（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）；每次长休可不消耗法术位免费施展 1 次，亦可用法术位施展。",
                }
            if lvl >= 5 and lin.get("level5_spell"):
                s5 = _resolve_spell_zh(lin["level5_spell"], library)
                granted_spells.append(s5)
                innate_spell_abilities[s5] = cast_ab
                rk5 = f"Species Spell: {s5}"
                free_spell_resources[rk5] = {
                    "spell_name": s5,
                    "max_value": 1,
                    "display_name": f"{s5}（{lin['name_display']}血系）",
                    "description": f"精灵血系【{lin['name_display']}】常驻准备法术《{s5}》（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）；每次长休可不消耗法术位免费施展 1 次，亦可用法术位施展。",
                }

        if keen_sk in ELF_KEEN_SENSES_SKILLS:
            granted_skills.append(keen_sk)

        traits.extend(
            [
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": f"黑暗视觉（{darkvision}尺）",
                    "source_label": src_label,
                    "description": f"在 {darkvision} 尺范围内将微光视作明亮光照，将黑暗视作微光光照（黑暗中分辨灰阶明暗）。",
                },
                {
                    "id": "Elven Lineage",
                    "name": "Elven Lineage",
                    "name_display": f"精灵血系（{lin['name_display']}）" if lin else "精灵血系",
                    "source_label": src_label,
                    "description": (
                        f"{lin['description']}（血系施法属性：{SPELL_ABILITY_ZH[cast_ab]}）"
                        if lin
                        else "承袭高等精灵、木精灵或卓尔血系，获得专属戏法、移速/120尺黑暗视觉及 3/5 级血系法术。"
                    ),
                },
                {
                    "id": "Fey Ancestry",
                    "name": "Fey Ancestry",
                    "name_display": "妖精血统",
                    "source_label": src_label,
                    "description": "你为避免或结束魅惑状态所进行的豁免检定自动具有优势。",
                },
                {
                    "id": "Keen Senses",
                    "name": "Keen Senses",
                    "name_display": f"敏锐感官（{SKILL_ZH[keen_sk]}）" if keen_sk in ELF_KEEN_SENSES_SKILLS else "敏锐感官",
                    "source_label": src_label,
                    "description": (
                        f"天生拥有敏锐感官，已获得【{SKILL_ZH[keen_sk]}】技能熟练。"
                        if keen_sk in ELF_KEEN_SENSES_SKILLS
                        else "天生拥有敏锐感官，获得洞悉、察觉或求生之一的技能熟练。"
                    ),
                },
                {
                    "id": "Trance",
                    "name": "Trance",
                    "name_display": "出神",
                    "source_label": src_label,
                    "description": "你无需睡眠，魔法也无法使你陷入睡眠；通过保持意识清醒的出神冥想，仅需 4 小时即可完成一次长休。",
                },
            ]
        )

    elif sp == "Dwarf":
        darkvision = 120
        resistances = ["poison"]
        hp_per_level = 1
        species_resources["Stonecunning"] = {
            "current_value": pb,
            "max_value": pb,
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": "石中精妙",
            "description": "附赠动作开启 60 尺震颤感知（持续10分钟，需位于或触碰天然/加工岩石表面）；长休恢复全部次数。",
        }
        traits.extend(
            [
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": "黑暗视觉（120尺）",
                    "source_label": src_label,
                    "description": "拥有 120 尺黑暗视觉，在微光中视作明亮光照，黑暗中视作微光光照。",
                    "pending_choice": False,
                },
                {
                    "id": "Dwarven Resilience",
                    "name": "Dwarven Resilience",
                    "name_display": "矮人体魄",
                    "source_label": src_label,
                    "description": "具有毒素伤害抗性，且为避免或结束中毒状态所进行的豁免检定自动具有优势。",
                    "pending_choice": False,
                },
                {
                    "id": "Dwarven Toughness",
                    "name": "Dwarven Toughness",
                    "name_display": "矮人刚毅",
                    "source_label": src_label,
                    "description": "你的生命值上限额外 +1，且此后每升 1 级生命值上限再额外 +1（已计入角色生命上限）。",
                    "pending_choice": False,
                },
                {
                    "id": "Stonecunning",
                    "name": "Stonecunning",
                    "name_display": "石中精妙",
                    "source_label": src_label,
                    "description": "以附赠动作获得持续 10 分钟的 60 尺震颤感知（需接触岩石表面）；每长休可使用熟练加值次。",
                    "pending_choice": False,
                },
            ]
        )

    elif sp == "Halfling":
        traits.extend(
            [
                {
                    "id": "Brave",
                    "name": "Brave",
                    "name_display": "勇敢",
                    "source_label": src_label,
                    "description": "你为避免或结束恐慌状态进行的豁免检定自动具有优势。",
                    "pending_choice": False,
                },
                {
                    "id": "Halfling Nimbleness",
                    "name": "Halfling Nimbleness",
                    "name_display": "半身人灵巧",
                    "source_label": src_label,
                    "description": "你可以穿过任何体型至少比你大一级的生物所在空间（不可在其内停下）。",
                    "pending_choice": False,
                },
                {
                    "id": "Luck",
                    "name": "Luck",
                    "name_display": "好运",
                    "source_label": src_label,
                    "description": "当你在任何 D20 检定中的 d20 掷出自然 1 时，系统自动替你免费重掷该骰子并采用新结果。",
                    "pending_choice": False,
                },
                {
                    "id": "Naturally Stealthy",
                    "name": "Naturally Stealthy",
                    "name_display": "天生善匿",
                    "source_label": src_label,
                    "description": "即使仅被一名体型至少比你大一级的生物遮蔽视线，你也可以执行躲藏动作。",
                    "pending_choice": False,
                },
            ]
        )

    elif sp == "Aasimar":
        darkvision = 60
        resistances = ["necrotic", "radiant"]
        light_zh = _resolve_spell_zh("光亮术", library)
        granted_cantrips.append(light_zh)
        innate_spell_abilities[light_zh] = "CHA"
        species_resources["Healing Hands"] = {
            "current_value": 1,
            "max_value": 1,
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": "治愈之手",
            "description": f"以魔法动作触碰生物，投掷 {pb}d4（熟练加值枚 d4）为其恢复等量生命值；长休后恢复。",
        }
        if lvl >= 3:
            species_resources["Celestial Revelation"] = {
                "current_value": 1,
                "max_value": 1,
                "recovery": "long_rest",
                "short_rest_recovery": 0,
                "display_name": "天界启示",
                "description": f"以附赠动作变身 1 分钟（三选一：天堂飞翼获飞行速度 / 内耀辉光10尺灼照 / 死灵环绕10尺恐慌），期间每回合一次造成伤害可额外附加 +{pb} 光耀或暗蚀伤害；长休恢复。",
            }
        traits.extend(
            [
                {
                    "id": "Celestial Resistance",
                    "name": "Celestial Resistance",
                    "name_display": "天界抗性",
                    "source_label": src_label,
                    "description": "你同时具有光耀伤害与暗蚀伤害的抗性。",
                    "pending_choice": False,
                },
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": "黑暗视觉（60尺）",
                    "source_label": src_label,
                    "description": "拥有 60 尺黑暗视觉。",
                    "pending_choice": False,
                },
                {
                    "id": "Healing Hands",
                    "name": "Healing Hands",
                    "name_display": "治愈之手",
                    "source_label": src_label,
                    "description": f"以魔法动作触碰生物，投掷 {pb}d4 恢复其生命值；每长休 1 次。",
                    "pending_choice": False,
                },
                {
                    "id": "Light Bearer",
                    "name": "Light Bearer",
                    "name_display": "光辉掌者",
                    "source_label": src_label,
                    "description": "天生习得《光亮术》戏法（施法属性为魅力）。",
                    "pending_choice": False,
                },
                *(
                    [
                        {
                            "id": "Celestial Revelation",
                            "name": "Celestial Revelation",
                            "name_display": "天界启示",
                            "source_label": src_label,
                            "description": "以附赠动作展现天堂飞翼、内耀辉光或死灵环绕形态（持续1分钟），每回合一次伤害额外附加熟练加值点光耀或暗蚀伤害；每长休 1 次。",
                            "pending_choice": False,
                        }
                    ]
                    if lvl >= 3
                    else []
                ),
            ]
        )

    elif sp == "Dragonborn":
        darkvision = 60
        anc_key = str(choices.get("ancestry") or "").strip().lower()
        anc = DRACONIC_ANCESTRIES.get(anc_key)
        breath_dice = "4d10" if lvl >= 17 else "3d10" if lvl >= 11 else "2d10" if lvl >= 5 else "1d10"
        breath_dc = 8 + con_mod + pb
        dmg_zh = DAMAGE_TYPE_ZH.get(anc["damage_type"], anc["damage_type"]) if anc else "对应元素"
        if anc:
            subspecies_display = anc["name_display"]
            resistances = [anc["damage_type"]]
        species_resources["Breath Weapon"] = {
            "current_value": pb,
            "max_value": pb,
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": f"吐息武器（{dmg_zh}）" if anc else "吐息武器",
            "description": f"执行攻击动作时可替代其中一次攻击，喷吐 15 尺锥状或 30×5 尺线状龙息（敏捷豁免 DC {breath_dc}，失败受 {breath_dice} {dmg_zh}伤害，成功减半）；长休恢复全部次数。",
        }
        if lvl >= 5:
            species_resources["Draconic Flight"] = {
                "current_value": 1,
                "max_value": 1,
                "recovery": "long_rest",
                "short_rest_recovery": 0,
                "display_name": "龙族飞翼",
                "description": "以附赠动作展露元素灵体双翼（持续10分钟），获得等同移动速度的飞行速度；每长休 1 次。",
            }
        traits.extend(
            [
                {
                    "id": "Draconic Ancestry",
                    "name": "Draconic Ancestry",
                    "name_display": f"龙族血统（{anc['name_display']}）" if anc else "龙族血统",
                    "source_label": src_label,
                    "description": anc["description"] if anc else "源自特定巨龙先祖的血脉传承，决定吐息武器与伤害抗性的元素类型。",
                },
                {
                    "id": "Breath Weapon",
                    "name": "Breath Weapon",
                    "name_display": f"吐息武器（{breath_dice} {dmg_zh}）",
                    "source_label": src_label,
                    "description": f"攻击动作中可替换一次攻击释放 15 尺锥状或 30 尺线状吐息（敏捷豁免 DC {breath_dc}，{breath_dice} {dmg_zh}伤害，成功减半）；每长休 {pb} 次。",
                    "pending_choice": False,
                },
                {
                    "id": "Damage Resistance",
                    "name": "Damage Resistance",
                    "name_display": f"伤害抗性（{dmg_zh}）" if anc else "伤害抗性",
                    "source_label": src_label,
                    "description": f"具有{dmg_zh}伤害抗性。" if anc else "获得所选龙族血统对应伤害类型的抗性。",
                    "pending_choice": False,
                },
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": "黑暗视觉（60尺）",
                    "source_label": src_label,
                    "description": "拥有 60 尺黑暗视觉。",
                    "pending_choice": False,
                },
                *(
                    [
                        {
                            "id": "Draconic Flight",
                            "name": "Draconic Flight",
                            "name_display": "龙族飞翼",
                            "source_label": src_label,
                            "description": "以附赠动作凝聚元素双翼获得等同移动速度的飞行速度（持续10分钟）；每长休 1 次。",
                            "pending_choice": False,
                        }
                    ]
                    if lvl >= 5
                    else []
                ),
            ]
        )

    elif sp == "Gnome":
        darkvision = 60
        lin_key = str(choices.get("lineage") or "").strip().lower()
        lin = GNOMISH_LINEAGES.get(lin_key)
        cast_ab = normalize_spell_ability(
            str(choices.get("spellcasting_ability") or ""),
            default_class_cast_ab or "INT",
        )
        if lin:
            subspecies_display = lin["name_display"]
            for c_raw in lin["cantrips"]:
                c_zh = _resolve_spell_zh(c_raw, library)
                if c_zh not in granted_cantrips:
                    granted_cantrips.append(c_zh)
                innate_spell_abilities[c_zh] = cast_ab
            if lin.get("level1_spell"):
                s1 = _resolve_spell_zh(lin["level1_spell"], library)
                granted_spells.append(s1)
                innate_spell_abilities[s1] = cast_ab
                uses = pb if lin.get("free_uses_prof_bonus") else 1
                rk = f"Species Spell: {s1}"
                free_spell_resources[rk] = {
                    "spell_name": s1,
                    "max_value": uses,
                    "display_name": f"{s1}（森林侏儒）",
                    "description": f"森林侏儒常驻准备法术《{s1}》（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）；每长休可不消耗法术位免费施展 {uses} 次，亦可用法术位施展。",
                }
        traits.extend(
            [
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": "黑暗视觉（60尺）",
                    "source_label": src_label,
                    "description": "拥有 60 尺黑暗视觉。",
                },
                {
                    "id": "Gnomish Cunning",
                    "name": "Gnomish Cunning",
                    "name_display": "侏儒狡黠",
                    "source_label": src_label,
                    "description": "你进行的所有智力、感知与魅力豁免检定自动具有优势。",
                },
                {
                    "id": "Gnomish Lineage",
                    "name": "Gnomish Lineage",
                    "name_display": f"侏儒血系（{lin['name_display']}）" if lin else "侏儒血系",
                    "source_label": src_label,
                    "description": (
                        f"{lin['description']}（血系施法属性：{SPELL_ABILITY_ZH[cast_ab]}）"
                        if lin
                        else "森林侏儒或岩石侏儒血系，赋予专属戏法、动物交谈或发条装置能力。"
                    ),
                },
            ]
        )

    elif sp == "Goliath":
        base_speed = 35
        ga_key = str(choices.get("giant_ancestry") or "").strip().lower()
        ga = GIANT_ANCESTRIES.get(ga_key)
        if ga:
            subspecies_display = ga["name_display"].split("·")[0].strip()
        species_resources["Giant Ancestry"] = {
            "current_value": pb,
            "max_value": pb,
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": ga["name_display"] if ga else "巨人先祖",
            "description": ga["description"] if ga else f"调用巨人先祖超自然恩惠（每长休 {pb} 次）。",
        }
        if lvl >= 5:
            species_resources["Large Form"] = {
                "current_value": 1,
                "max_value": 1,
                "recovery": "long_rest",
                "short_rest_recovery": 0,
                "display_name": "大型形态",
                "description": "以附赠动作在 10 分钟内将体型变为大型（空间足够时），期间力量检定具有优势且移动速度 +10 尺；每长休 1 次。",
            }
        traits.extend(
            [
                {
                    "id": "Giant Ancestry",
                    "name": "Giant Ancestry",
                    "name_display": f"巨人先祖（{ga['name_display']}）" if ga else "巨人先祖",
                    "source_label": src_label,
                    "description": ga["description"] if ga else "承袭远古巨人恩赐，赋予每长休可使用熟练加值次的超自然战技。",
                },
                {
                    "id": "Powerful Build",
                    "name": "Powerful Build",
                    "name_display": "身强力壮",
                    "source_label": src_label,
                    "description": "为结束自身受擒状态所进行的属性检定具有优势；计算负重上限时视作体型大一级。",
                    "pending_choice": False,
                },
                *(
                    [
                        {
                            "id": "Large Form",
                            "name": "Large Form",
                            "name_display": "大型形态",
                            "source_label": src_label,
                            "description": "以附赠动作化为大型体型（持续10分钟），力量检定优势且移动速度 +10 尺；每长休 1 次。",
                            "pending_choice": False,
                        }
                    ]
                    if lvl >= 5
                    else []
                ),
            ]
        )

    elif sp == "Orc":
        darkvision = 120
        species_resources["Adrenaline Rush"] = {
            "current_value": pb,
            "max_value": pb,
            "recovery": "short_rest",
            "short_rest_recovery": pb,
            "display_name": "激昂冲锋",
            "description": f"以附赠动作执行疾走动作，并同时获得 +{pb} 点临时生命值；短休或长休恢复全部次数。",
        }
        species_resources["Relentless Endurance"] = {
            "current_value": 1,
            "max_value": 1,
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": "坚韧不屈",
            "description": "当你生命值降至 0 但未直接死亡时，自动改为保留 1 点生命值不倒地；每长休 1 次。",
        }
        traits.extend(
            [
                {
                    "id": "Adrenaline Rush",
                    "name": "Adrenaline Rush",
                    "name_display": "激昂冲锋",
                    "source_label": src_label,
                    "description": f"可用附赠动作执行疾走并获得 {pb} 点临时生命；每短休或长休可使用 {pb} 次。",
                    "pending_choice": False,
                },
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": "黑暗视觉（120尺）",
                    "source_label": src_label,
                    "description": "拥有 120 尺黑暗视觉。",
                    "pending_choice": False,
                },
                {
                    "id": "Relentless Endurance",
                    "name": "Relentless Endurance",
                    "name_display": "坚韧不屈",
                    "source_label": src_label,
                    "description": "生命值降至 0 且未直接死亡时自动锁 1 点生命值；每长休 1 次。",
                    "pending_choice": False,
                },
            ]
        )

    elif sp == "Tiefling":
        darkvision = 60
        leg_key = str(choices.get("legacy") or "").strip().lower()
        leg = FIENDISH_LEGACIES.get(leg_key)
        cast_ab = normalize_spell_ability(
            str(choices.get("spellcasting_ability") or ""),
            default_class_cast_ab or "CHA",
        )
        thaum_zh = _resolve_spell_zh("奇术", library)
        granted_cantrips.append(thaum_zh)
        innate_spell_abilities[thaum_zh] = cast_ab
        if leg:
            subspecies_display = leg["name_display"]
            resistances = [leg["resistance"]]
            c_zh = _resolve_spell_zh(leg["cantrip"], library)
            if c_zh not in granted_cantrips:
                granted_cantrips.append(c_zh)
            innate_spell_abilities[c_zh] = cast_ab
            if lvl >= 3 and leg.get("level3_spell"):
                s3 = _resolve_spell_zh(leg["level3_spell"], library)
                granted_spells.append(s3)
                innate_spell_abilities[s3] = cast_ab
                rk3 = f"Species Spell: {s3}"
                free_spell_resources[rk3] = {
                    "spell_name": s3,
                    "max_value": 1,
                    "display_name": f"{s3}（{leg['name_display']}）",
                    "description": f"提夫林【{leg['name_display']}】常驻准备法术《{s3}》（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）；每次长休可不消耗法术位免费施展 1 次，亦可用法术位施展。",
                }
            if lvl >= 5 and leg.get("level5_spell"):
                s5 = _resolve_spell_zh(leg["level5_spell"], library)
                granted_spells.append(s5)
                innate_spell_abilities[s5] = cast_ab
                rk5 = f"Species Spell: {s5}"
                free_spell_resources[rk5] = {
                    "spell_name": s5,
                    "max_value": 1,
                    "display_name": f"{s5}（{leg['name_display']}）",
                    "description": f"提夫林【{leg['name_display']}】常驻准备法术《{s5}》（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）；每次长休可不消耗法术位免费施展 1 次，亦可用法术位施展。",
                }
        traits.extend(
            [
                {
                    "id": "Darkvision",
                    "name": "Darkvision",
                    "name_display": "黑暗视觉（60尺）",
                    "source_label": src_label,
                    "description": "拥有 60 尺黑暗视觉。",
                },
                {
                    "id": "Fiendish Legacy",
                    "name": "Fiendish Legacy",
                    "name_display": f"邪魔遗赠（{leg['name_display']}）" if leg else "邪魔遗赠",
                    "source_label": src_label,
                    "description": (
                        f"{leg['description']}（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）"
                        if leg
                        else "承袭炼狱、深渊或幽冥遗赠，获得元素/能量抗性及 1/3/5 级邪魔血脉法术。"
                    ),
                },
                {
                    "id": "Otherworldly Presence",
                    "name": "Otherworldly Presence",
                    "name_display": "异界风姿",
                    "source_label": src_label,
                    "description": f"天生习得《奇术》戏法（施法属性：{SPELL_ABILITY_ZH[cast_ab]}）。",
                },
            ]
        )

    # 合并免费种族/专长法术使用次数进 species_resources
    for rk, spec in free_spell_resources.items():
        species_resources[rk] = {
            "current_value": int(spec["max_value"]),
            "max_value": int(spec["max_value"]),
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": spec["display_name"],
            "description": spec["description"],
        }

    # 若拥有起源专长【幸运 Lucky】（来自背景、人类博才多艺或升级），补充幸运点资源池
    all_feats_now = {
        *(str(f).strip().casefold() for f in [character.origin_feat, extra_origin_feat, *(character.feats or [])] if str(f or "").strip())
    }
    if "lucky" in all_feats_now:
        species_resources["Lucky Points"] = {
            "current_value": pb,
            "max_value": pb,
            "recovery": "long_rest",
            "short_rest_recovery": 0,
            "display_name": "幸运点",
            "description": "进行 D20 检定时可花费 1 点获得优势，或当生物对你发动攻击检定时花费 1 点令其承受劣势；长休恢复全部。",
        }

    return {
        "canonical_species": sp,
        "species_display": sp_zh,
        "subspecies_display": subspecies_display,
        "base_speed": base_speed,
        "darkvision_feet": darkvision,
        "damage_resistances": resistances,
        "damage_resistances_display": [DAMAGE_TYPE_ZH.get(r, r) for r in resistances],
        "hp_bonus_per_level": hp_per_level,
        "extra_origin_feat": extra_origin_feat,
        "granted_skills": granted_skills,
        "granted_cantrips": granted_cantrips,
        "granted_spells": granted_spells,
        "innate_spell_abilities": innate_spell_abilities,
        "free_spell_resources": free_spell_resources,
        "species_resources": species_resources,
        "species_traits": traits,
    }


def validate_species_choices(
    character: Character,
    choices: Dict[str, Any],
    *,
    require_complete: bool = False,
    valid_origin_feats: Optional[Iterable[str]] = None,
) -> List[str]:
    """校验角色提交的 species_choices 合法性。"""
    errors: List[str] = []
    sp = canonical_species_name(character.species or character.race)
    data = dict(choices or {})
    if not data and not require_complete:
        return []

    origin_feat_set = {str(f).strip() for f in (valid_origin_feats or ORIGIN_FEAT_ZH.keys()) if str(f).strip()}

    if sp == "Human":
        feat = str(data.get("origin_feat") or "").strip()
        skill = normalize_skill_key(str(data.get("skill") or ""))
        if require_complete and not feat:
            errors.append("请选择人类【博才多艺】额外起源专长。")
        if feat:
            if origin_feat_set and feat not in origin_feat_set:
                errors.append(f"未知的起源专长：{feat}")
            elif (
                character.origin_feat
                and feat.casefold() == character.origin_feat.strip().casefold()
                and feat.casefold() not in REPEATABLE_ORIGIN_FEATS
            ):
                errors.append(f"出身背景已赋予专长「{ORIGIN_FEAT_ZH.get(feat, feat)}」，请选择另一项不重复的起源专长。")
        if require_complete and not skill:
            errors.append("请选择人类【技艺天赋】额外技能熟练。")
        if skill and skill not in ALL_18_SKILLS:
            errors.append(f"未知的技能名称：{skill}")
    elif sp == "Elf":
        lin = str(data.get("lineage") or "").strip().lower()
        keen = normalize_skill_key(str(data.get("keen_senses_skill") or ""))
        if (require_complete or "lineage" in data) and lin not in ELVEN_LINEAGES:
            errors.append("请选择有效的精灵血系（高等精灵 / 木精灵 / 卓尔）。")
        if (require_complete or "keen_senses_skill" in data) and keen not in ELF_KEEN_SENSES_SKILLS:
            errors.append("精灵【敏锐感官】只能从洞悉、察觉或求生中选择。")
    elif sp == "Dragonborn":
        anc = str(data.get("ancestry") or "").strip().lower()
        if (require_complete or "ancestry" in data) and anc not in DRACONIC_ANCESTRIES:
            errors.append("请选择有效的龙裔【龙族血统】。")
    elif sp == "Gnome":
        lin = str(data.get("lineage") or "").strip().lower()
        if (require_complete or "lineage" in data) and lin not in GNOMISH_LINEAGES:
            errors.append("请选择有效的侏儒血系（森林侏儒 / 岩石侏儒）。")
    elif sp == "Goliath":
        ga = str(data.get("giant_ancestry") or "").strip().lower()
        if (require_complete or "giant_ancestry" in data) and ga not in GIANT_ANCESTRIES:
            errors.append("请选择有效的歌利亚【巨人先祖恩惠】。")
    elif sp == "Tiefling":
        leg = str(data.get("legacy") or "").strip().lower()
        if (require_complete or "legacy" in data) and leg not in FIENDISH_LEGACIES:
            errors.append("请选择有效的提夫林【邪魔遗赠】（炼狱 / 深渊 / 幽冥）。")
    return errors


_CLASS_ZH_SPELL_KEY: Dict[str, str] = {
    "Cleric": "牧师",
    "Druid": "德鲁伊",
    "Wizard": "法师",
}


def validate_magic_initiate_selection(
    feat_name: str,
    *,
    cantrips: Iterable[str],
    spell: str,
    spellcasting_ability: str = "",
    library: Any = None,
    label_prefix: str = "",
) -> List[str]:
    """校验魔法学徒自选的 2 道戏法、1 道一环法术与施法属性是否符合所选职业法表。"""
    errors: List[str] = []
    if feat_name not in MAGIC_INITIATE_DEFAULTS:
        return errors
    cfg = MAGIC_INITIATE_DEFAULTS[feat_name]
    feat_zh = ORIGIN_FEAT_ZH.get(feat_name, feat_name)
    prefix = f"{label_prefix}【{feat_zh}】" if label_prefix else f"【{feat_zh}】"

    raw_ab = str(spellcasting_ability or "").strip()
    if raw_ab and normalize_spell_ability(raw_ab, "") not in {"INT", "WIS", "CHA"}:
        errors.append(f"{prefix}施法属性必须为智力、感知或魅力。")

    clean_cantrips = [_resolve_spell_zh(c, library) for c in (cantrips or []) if str(c or "").strip()]
    clean_spell = _resolve_spell_zh(str(spell or ""), library)
    if len(clean_cantrips) != 2 or len(set(clean_cantrips)) != 2:
        errors.append(f"{prefix}需要选择 2 道不同的戏法。")
    if not clean_spell:
        errors.append(f"{prefix}需要选择 1 道一环法术。")

    if library is not None:
        cls_key = _CLASS_ZH_SPELL_KEY.get(cfg["class_name"], cfg["class_name"])
        cls_spells = library.get_spells_by_class(cls_key) or library.get_spells_by_class(cfg["class_name"]) or []
        valid_c0 = {s["name"] for s in cls_spells if int(s.get("level", 0)) == 0}
        valid_c1 = {s["name"] for s in cls_spells if int(s.get("level", 0)) == 1}
        for c_name in clean_cantrips:
            if valid_c0 and c_name not in valid_c0:
                errors.append(f"{prefix}所选戏法「{c_name}」不在{cls_key}戏法列表中。")
        if clean_spell and valid_c1 and clean_spell not in valid_c1:
            errors.append(f"{prefix}所选一环法术「{clean_spell}」不在{cls_key}一环法术列表中。")
    return errors


def validate_origin_feat_choices(character: Character, library: Any = None) -> List[str]:
    """当角色填写了背景起源专长或人类额外魔法学徒法术配置时，校验其合法性。"""
    errors: List[str] = []
    bg_feat = str(character.origin_feat or "").strip()
    origin_spec = (getattr(character, "feat_choices", None) or {}).get("origin")
    if isinstance(origin_spec, dict) and bg_feat in MAGIC_INITIATE_DEFAULTS:
        if "cantrips" in origin_spec or "spell" in origin_spec:
            errors.extend(
                validate_magic_initiate_selection(
                    bg_feat,
                    cantrips=origin_spec.get("cantrips") or [],
                    spell=str(origin_spec.get("spell") or ""),
                    spellcasting_ability=str(origin_spec.get("spellcasting_ability") or ""),
                    library=library,
                    label_prefix="出身背景",
                )
            )
    sp_choices = getattr(character, "species_choices", None) or {}
    if is_species(character, "Human"):
        extra_feat = str(sp_choices.get("origin_feat") or "").strip()
        if extra_feat in MAGIC_INITIATE_DEFAULTS and (
            "magic_initiate_cantrips" in sp_choices or "magic_initiate_spell" in sp_choices
        ):
            cfg = MAGIC_INITIATE_DEFAULTS[extra_feat]
            errors.extend(
                validate_magic_initiate_selection(
                    extra_feat,
                    cantrips=sp_choices.get("magic_initiate_cantrips") or cfg["default_cantrips"],
                    spell=str(sp_choices.get("magic_initiate_spell") or cfg["default_spell"]),
                    spellcasting_ability=str(sp_choices.get("magic_initiate_ability") or ""),
                    library=library,
                    label_prefix="人类博才多艺",
                )
            )
    return errors


def apply_species_to_character(
    character: Character,
    library: Any = None,
    *,
    preserve_spent_resources: bool = True,
    previous_extra_origin_feat: str = "",
) -> Dict[str, Any]:
    """将种族与起源专长的确定性数值、技能、先天法术、抗性、黑暗视觉与资源池幂等同步至 Character。"""
    had_tough_before = any(
        str(f or "").strip().casefold() == "tough"
        for f in [character.origin_feat, previous_extra_origin_feat, *(character.feats or [])]
        if str(f or "").strip()
    )

    profile = compute_species_profile(character, library=library)
    character.species = profile["canonical_species"]
    character.race = profile["canonical_species"]
    character.subspecies_display = str(profile["subspecies_display"] or "")
    character.darkvision_feet = int(profile["darkvision_feet"])
    character.damage_resistances = list(profile["damage_resistances"])
    character.damage_resistances_display = list(profile["damage_resistances_display"])
    character.species_traits = deepcopy(profile["species_traits"])

    # 同步人类额外起源专长至 character.feats（替换旧补选专长且不与背景 origin_feat 重复）
    if previous_extra_origin_feat and previous_extra_origin_feat != profile["extra_origin_feat"]:
        character.feats = [
            f for f in (character.feats or []) if str(f or "").strip().casefold() != previous_extra_origin_feat.casefold()
        ]
    extra_feat = profile["extra_origin_feat"]
    if extra_feat:
        bg_feat_low = str(character.origin_feat or "").strip().casefold()
        existing_low = {str(f or "").strip().casefold() for f in (character.feats or [])}
        if extra_feat.casefold() not in existing_low and (
            extra_feat.casefold() != bg_feat_low or extra_feat.casefold() in REPEATABLE_ORIGIN_FEATS
        ):
            character.feats.append(extra_feat)

    has_tough_after = character_has_any_feat(character, "Tough")
    if not had_tough_before and has_tough_after and previous_extra_origin_feat != "__builder_init__":
        # 局内补选【健壮 Tough】时追溯增加 2 × 当前等级 生命上限与当前生命
        tough_delta = 2 * max(1, int(character.level or 1))
        character.hp_max = int(character.hp_max) + tough_delta
        character.hp_current = min(character.hp_max, int(character.hp_current) + tough_delta)
    elif had_tough_before and not has_tough_after and previous_extra_origin_feat != "__builder_init__":
        tough_delta = 2 * max(1, int(character.level or 1))
        character.hp_max = max(1, int(character.hp_max) - tough_delta)
        character.hp_current = min(character.hp_max, int(character.hp_current))

    # 移动速度：确保不低于种族基础速度（木精灵 35 / 歌利亚 35），同时保留职业/专长更高移速加成
    species_spd = int(profile["base_speed"])
    if int(character.speed or 30) < species_spd or (
        int(character.speed or 30) == 35 and species_spd == 30 and character.class_name not in {"Barbarian", "Monk", "Ranger"}
    ):
        character.speed = species_spd

    # 技能熟练（保留已有的专精等级 2）
    merged_skills = dict(character.skill_proficiencies or {})
    for sk in profile["granted_skills"]:
        merged_skills[sk] = max(1, int(merged_skills.get(sk, 0) or 0))
    character.skill_proficiencies = merged_skills

    # 先攻加值：若拥有【警觉 Alert】起源专长，自动加上熟练加值
    dex_mod = (int(character.stats.dexterity) - 10) // 2
    pb = 2 + (max(1, int(character.level or 1)) - 1) // 4
    expected_init = dex_mod + (pb if character_has_any_feat(character, "Alert") else 0)
    character.initiative_bonus = expected_init

    # 先天戏法与法术
    for c_name in profile["granted_cantrips"]:
        if c_name and c_name not in character.spells.cantrips:
            character.spells.cantrips.append(c_name)
    for s_name in profile["granted_spells"]:
        if s_name and s_name not in character.spells.prepared:
            character.spells.prepared.append(s_name)
    if not character.spells.ability and profile["innate_spell_abilities"]:
        first_ab = next(iter(profile["innate_spell_abilities"].values()), "")
        if first_ab:
            character.spells.ability = first_ab

    # 种族与起源专长资源池同步
    res_fields = set(ResourcePool.model_fields.keys())
    for res_key, spec in profile["species_resources"].items():
        new_max = int(spec["max_value"])
        if preserve_spent_resources and res_key in character.resources:
            existing = character.resources[res_key]
            spent = max(0, int(existing.max_value) - int(existing.current_value))
            existing.max_value = new_max
            existing.current_value = max(0, new_max - spent)
            existing.display_name = spec["display_name"]
            existing.description = spec["description"]
            existing.recovery = spec["recovery"]
            existing.short_rest_recovery = int(spec.get("short_rest_recovery", 0))
        else:
            character.resources[res_key] = ResourcePool(**{k: v for k, v in spec.items() if k in res_fields})

    return profile


_CLASS_FREE_SPELL_POOLS: Dict[str, str] = {
    "至圣斩": "Divine Smite",
    "猎人印记": "Favored Enemy",
    "寻获坐骑": "Find Steed",
}


def find_free_species_spell_resource(character: Character, canonical_spell_name: str, library: Any = None) -> Optional[str]:
    """查找指定法术是否有剩余可用的种族/起源专长/职业特性免费施展次数。"""
    target = _resolve_spell_zh(canonical_spell_name, library)
    direct_key = f"Species Spell: {target}"
    pool = (character.resources or {}).get(direct_key)
    if pool and int(pool.current_value or 0) > 0:
        return direct_key
    profile = compute_species_profile(character, library=library)
    for rk, spec in profile["free_spell_resources"].items():
        if _resolve_spell_zh(spec["spell_name"], library) == target:
            p = (character.resources or {}).get(rk)
            if p and int(p.current_value or 0) > 0:
                return rk
    class_pool_key = _CLASS_FREE_SPELL_POOLS.get(target)
    if class_pool_key:
        cp = (character.resources or {}).get(class_pool_key)
        if cp and int(cp.current_value or 0) > 0:
            return class_pool_key
    return None


def resolve_innate_spellcasting_ability(character: Character, canonical_spell_name: str, library: Any = None) -> str:
    """获取跨职业/无施法职业角色施展种族或魔法学徒法术时的权威施法属性。"""
    profile = compute_species_profile(character, library=library)
    target = _resolve_spell_zh(canonical_spell_name, library)
    return profile["innate_spell_abilities"].get(target) or ""


def species_saving_throw_advantage(
    character: Optional[Character],
    ability_key: str,
    *,
    save_context: str = "",
    active_conditions: Optional[Set[str]] = None,
) -> Tuple[bool, str]:
    """判定 D&D 2024 种族豁免优势（侏儒狡黠、精灵妖精血统抗魅惑、矮人体魄抗中毒、半身人勇敢抗恐慌）。"""
    if character is None:
        return False, ""
    sp = canonical_species_name(character.species or character.race)
    ctx_low = str(save_context or "").casefold()
    conds = active_conditions or set()

    if sp == "Gnome" and ability_key in {"intelligence", "wisdom", "charisma"}:
        return True, "侏儒【侏儒狡黠】"
    if sp == "Elf" and (
        "charmed" in conds
        or any(k in ctx_low for k in ("charm", "魅惑", "交友术", "暗示术", "魅惑类人", "催眠"))
    ):
        return True, "精灵【妖精血统】"
    if sp == "Dwarf" and (
        "poisoned" in conds
        or any(k in ctx_low for k in ("poison", "中毒", "毒素", "毒气", "毒液", "致病射线"))
    ):
        return True, "矮人【矮人体魄】"
    if sp == "Halfling" and (
        "frightened" in conds
        or any(k in ctx_low for k in ("frighten", "fear", "恐慌", "恐惧"))
    ):
        return True, "半身人【勇敢】"
    return False, ""


def maybe_halfling_luck_reroll(
    character: Optional[Character],
    natural: int,
    total: int,
    detail: str,
    modifier: int,
    roll_mode: str,
    *,
    actor_name: str = "",
    label: str = "检定",
    dc: Optional[int] = None,
) -> Tuple[int, int, str, List[Dict[str, Any]]]:
    """半身人【好运 Luck】：任何 D20 检定掷出天然 1 时免费重掷一次并采用新结果。"""
    if character is None or natural != 1 or not is_species(character, "Halfling"):
        return natural, total, detail, []
    from game_logic import DiceRoller
    from roll_capture import dice_context

    with dice_context(kind="effect", actor=actor_name or character.name, label=f"{label}（半身人好运重掷）", dc=dc):
        new_nat, new_total, new_detail = DiceRoller.roll_d20(modifier, roll_mode="normal")
    merged_detail = f"{detail} -> 半身人【好运】重掷 {new_detail}"
    event = {
        "kind": "halfling_luck_reroll",
        "actor": actor_name or character.name,
        "previous_natural": 1,
        "natural": new_nat,
        "result": new_total,
    }
    return new_nat, new_total, merged_detail, [event]
