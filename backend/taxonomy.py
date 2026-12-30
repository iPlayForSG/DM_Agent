"""D&D 5e 2024 统一双语规则术语词典（职业、生命骰、伤害类型、状态、起源专长单一事实源）。"""

from __future__ import annotations

from typing import Dict

# ---------------------------------------------------------------------------
# 1. 伤害类型（接受全部常见中英译名，统一归一化为英文小写规则键）
# ---------------------------------------------------------------------------

DAMAGE_TYPE_ZH: Dict[str, str] = {
    "acid": "强酸",
    "bludgeoning": "钝击",
    "cold": "寒冷",
    "fire": "火焰",
    "force": "力场",
    "lightning": "闪电",
    "necrotic": "暗蚀",
    "piercing": "穿刺",
    "poison": "毒素",
    "psychic": "心灵",
    "radiant": "光耀",
    "slashing": "挥砍",
    "thunder": "雷鸣",
}

_DAMAGE_TYPE_ALIASES: Dict[str, str] = {
    **{k: k for k in DAMAGE_TYPE_ZH},
    **{v: k for k, v in DAMAGE_TYPE_ZH.items()},
    "黯蚀": "necrotic",
    "坏死": "necrotic",
    "死灵": "necrotic",
    "雷电": "lightning",
    "心灵伤害": "psychic",
    "光耀伤害": "radiant",
    "火焰伤害": "fire",
    "寒冷伤害": "cold",
    "强酸伤害": "acid",
    "毒素伤害": "poison",
    "暗蚀伤害": "necrotic",
    "黯蚀伤害": "necrotic",
    "力场伤害": "force",
    "闪电伤害": "lightning",
    "雷鸣伤害": "thunder",
    "钝击伤害": "bludgeoning",
    "穿刺伤害": "piercing",
    "挥砍伤害": "slashing",
}


def normalize_damage_type(raw: str) -> str:
    clean = str(raw or "").strip().casefold()
    if not clean:
        return ""
    if clean in _DAMAGE_TYPE_ALIASES:
        return _DAMAGE_TYPE_ALIASES[clean]
    if clean.endswith("伤害") and clean[:-2] in _DAMAGE_TYPE_ALIASES:
        return _DAMAGE_TYPE_ALIASES[clean[:-2]]
    for alias, canon in _DAMAGE_TYPE_ALIASES.items():
        if len(alias) >= 2 and alias in clean:
            return canon
    return clean


# ---------------------------------------------------------------------------
# 2. 状态（覆盖全部 D&D 2024 标准状态 + 常用同义译名）
# ---------------------------------------------------------------------------

CONDITION_ZH: Dict[str, str] = {
    "Blinded": "目盲",
    "Charmed": "魅惑",
    "Deafened": "耳聋",
    "Exhaustion": "力竭",
    "Frightened": "恐慌",
    "Grappled": "擒抱",
    "Incapacitated": "失能",
    "Invisible": "隐形",
    "Paralyzed": "麻痹",
    "Petrified": "石化",
    "Poisoned": "中毒",
    "Prone": "倒地",
    "Restrained": "束缚",
    "Stunned": "震慑",
    "Unconscious": "昏迷",
}

_CONDITION_ALIASES: Dict[str, str] = {
    **{k.casefold(): k for k in CONDITION_ZH},
    **{v.casefold(): k for k, v in CONDITION_ZH.items()},
    "受擒": "Grappled",
    "被擒抱": "Grappled",
    "恐惧": "Frightened",
    "眩晕": "Stunned",
    "倒伏": "Prone",
    "heroism": "Heroism",
}


def canonical_condition_name(raw: str) -> str:
    clean = str(raw or "").strip()
    if not clean:
        return ""
    return _CONDITION_ALIASES.get(clean.casefold(), clean)


# ---------------------------------------------------------------------------
# 3. 职业与生命骰（兼容 魔契师 / 邪术师 等双译名）
# ---------------------------------------------------------------------------

CLASS_ZH: Dict[str, str] = {
    "Barbarian": "野蛮人",
    "Bard": "吟游诗人",
    "Cleric": "牧师",
    "Druid": "德鲁伊",
    "Fighter": "战士",
    "Monk": "武僧",
    "Paladin": "圣武士",
    "Ranger": "游侠",
    "Rogue": "游荡者",
    "Sorcerer": "术士",
    "Warlock": "魔契师",
    "Wizard": "法师",
}

_CLASS_ALIASES: Dict[str, str] = {
    **{k.casefold(): k for k in CLASS_ZH},
    **{v.casefold(): k for k, v in CLASS_ZH.items()},
    "邪术师": "Warlock",
    "盗贼": "Rogue",
    "潜行者": "Rogue",
}

CLASS_HIT_DIE: Dict[str, int] = {
    "Barbarian": 12,
    "Fighter": 10,
    "Paladin": 10,
    "Ranger": 10,
    "Bard": 8,
    "Cleric": 8,
    "Druid": 8,
    "Monk": 8,
    "Rogue": 8,
    "Warlock": 8,
    "Sorcerer": 6,
    "Wizard": 6,
}


def canonical_class_name(raw: str) -> str:
    clean = str(raw or "").strip()
    if not clean:
        return ""
    return _CLASS_ALIASES.get(clean.casefold(), clean)


def hit_die_for_class(raw_class: str, default: int = 8) -> int:
    canon = canonical_class_name(raw_class)
    return CLASS_HIT_DIE.get(canon, default)


# ---------------------------------------------------------------------------
# 4. 2024 起源专长（前后端与升级面板统一译名，同时兼容旧译名输入）
# ---------------------------------------------------------------------------

ORIGIN_FEAT_ZH: Dict[str, str] = {
    "Alert": "警戒",
    "Crafter": "工匠",
    "Healer": "医者",
    "Lucky": "幸运",
    "Magic Initiate": "魔法学徒",
    "Magic Initiate (Cleric)": "魔法学徒（牧师）",
    "Magic Initiate (Druid)": "魔法学徒（德鲁伊）",
    "Magic Initiate (Wizard)": "魔法学徒（法师）",
    "Musician": "音乐家",
    "Savage Attacker": "狂野攻击手",
    "Skilled": "技艺娴熟",
    "Tavern Brawler": "酒馆斗殴者",
    "Tough": "坚韧",
}

_ORIGIN_FEAT_ALIASES: Dict[str, str] = {
    **{k.casefold(): k for k in ORIGIN_FEAT_ZH},
    **{v.casefold(): k for k, v in ORIGIN_FEAT_ZH.items()},
    "警觉": "Alert",
    "巧匠": "Crafter",
    "医疗师": "Healer",
    "凶蛮打手": "Savage Attacker",
    "博学": "Skilled",
    "健壮": "Tough",
}


def canonical_origin_feat_name(raw: str) -> str:
    clean = str(raw or "").strip()
    if not clean:
        return ""
    return _ORIGIN_FEAT_ALIASES.get(clean.casefold(), clean)
