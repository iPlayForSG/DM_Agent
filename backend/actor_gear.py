"""怪物模板、同行盟友与场景 NPC 的权威物品栏构建、MM25 装备解析与定性伤势分级。"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from item_effects import lookup_item_rules
from money import COINS, coin_row, denomination, join_inventory, split_inventory
from models import InventoryItem, MonsterTemplate, MonsterTextEntry

_NATURAL_OR_SPELL_ATTACK_MARKERS: Tuple[str, ...] = (
    "多重攻击",
    "徒手打击",
    "啃咬",
    "啮咬",
    "爪击",
    "尾击",
    "触须",
    "伪足",
    "猛击",
    "冲撞",
    "抵撞",
    "蹄击",
    "角击",
    "喙啄",
    "拍击",
    "吞咽",
    "绞缠",
    "龙息",
    "吐息",
    "射线",
    "幻矢",
    "冰矢",
    "毒矢",
    "火焰箭",
    "飞刺",
    "奥术",
    "死灵",
    "心灵",
)

_MANUFACTURED_WEAPON_KEYWORDS: Tuple[str, ...] = (
    "刺剑",
    "细剑",
    "短剑",
    "长剑",
    "巨剑",
    "阔剑",
    "弯刀",
    "匕首",
    "短弓",
    "长弓",
    "轻弩",
    "重弩",
    "手弩",
    "钉头锤",
    "战锤",
    "轻锤",
    "重锤",
    "巨斧",
    "战斧",
    "手斧",
    "长矛",
    "短矛",
    "标枪",
    "长戟",
    "长柄刀",
    "巨镰",
    "短棒",
    "巨棒",
    "长棍",
    "法杖",
    "魔杖",
    "链枷",
    "晨星锤",
    "三叉戟",
    "投石索",
    "吹箭筒",
    "手铳",
    "火枪",
    "铁镐",
    "战镐",
    "鞭",
)

_ARMOR_OR_SHIELD_KEYWORDS: Tuple[str, ...] = (
    "皮甲",
    "镶钉皮甲",
    "兽皮甲",
    "链甲衫",
    "鳞甲",
    "胸甲",
    "半身板甲",
    "环甲",
    "链甲",
    "条板甲",
    "板甲",
    "盾牌",
    "圆盾",
)

_EQUIPPABLE_GEAR_KEYWORDS: Tuple[str, ...] = (
    "圣徽",
    "德鲁伊法器",
    "奥术法器",
    "法杖",
    "魔杖",
    "权杖",
    "宝珠",
)

_CN_DAMAGE_TYPE_MAP: Dict[str, str] = {
    "钝击": "bludgeoning",
    "穿刺": "piercing",
    "挥砍": "slashing",
    "火焰": "fire",
    "寒冷": "cold",
    "闪电": "lightning",
    "雷鸣": "thunder",
    "强酸": "acid",
    "毒素": "poison",
    "黯蚀": "necrotic",
    "光耀": "radiant",
    "力场": "force",
    "心灵": "psychic",
}


def parse_action_attack_profile(text: str) -> Dict[str, Any]:
    """从怪物/NPC 动作描述中提取命中加值、伤害骰式与伤害类型。"""
    clean = re.sub(r"\s+", " ", str(text or "").strip())
    if not clean:
        return {}
    out: Dict[str, Any] = {}
    m_bonus = re.search(
        r"(?:攻击检定|武器攻击|近战或远程攻击|近战攻击|远程攻击)[^。；;]*?([+-]\d+)",
        clean,
    ) or re.search(r"([+-]\d+)\s*to hit", clean, re.IGNORECASE)
    if m_bonus:
        out["attack_bonus"] = int(m_bonus.group(1))
    m_dmg = re.search(r"(\d+d\d+(?:\s*[+-]\s*\d+)?)", clean, re.IGNORECASE)
    if m_dmg:
        out["damage_expression"] = m_dmg.group(1).replace(" ", "")
    cn_keys = "|".join(re.escape(k) for k in sorted(_CN_DAMAGE_TYPE_MAP, key=len, reverse=True))
    m_type = re.search(rf"({cn_keys})\s*伤害", clean)
    if m_type:
        out["damage_type"] = _CN_DAMAGE_TYPE_MAP[m_type.group(1)]
    else:
        m_en = re.search(
            r"(slashing|piercing|bludgeoning|fire|cold|lightning|thunder|acid|poison|necrotic|radiant|force|psychic)",
            clean,
            re.IGNORECASE,
        )
        if m_en:
            out["damage_type"] = m_en.group(1).lower()
    return out


def _index_actions(actions: Optional[Sequence[Any]]) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    for entry in actions or []:
        if isinstance(entry, MonsterTextEntry):
            aname, adesc = entry.name, entry.description
        elif isinstance(entry, dict):
            aname = str(entry.get("name") or "")
            adesc = str(entry.get("description") or "")
        else:
            continue
        clean_name = re.split(r"\s*[\(（]", aname.strip(), maxsplit=1)[0].strip()
        if not clean_name:
            continue
        prof = parse_action_attack_profile(adesc)
        if prof:
            mapping[clean_name.casefold()] = prof
    return mapping


def _infer_item_category(name: str, definition: Optional[Dict[str, Any]]) -> Tuple[str, bool]:
    if definition:
        dtype = str(definition.get("type") or "gear")
        is_eq = dtype in {"weapon", "armor", "shield"} or bool(definition.get("auto_equip"))
        return dtype, is_eq
    if any(k in name for k in _ARMOR_OR_SHIELD_KEYWORDS):
        return "armor", True
    if any(k in name for k in _MANUFACTURED_WEAPON_KEYWORDS):
        return "weapon", True
    if any(k in name for k in ("药水", "药剂")):
        return "potion", False
    if "卷轴" in name:
        return "scroll", False
    if any(k in name for k in _EQUIPPABLE_GEAR_KEYWORDS):
        return "gear", True
    return "gear", False


def parse_gear_spec_to_items(
    spec: Any,
    *,
    actions: Optional[Sequence[Any]] = None,
) -> List[InventoryItem]:
    """将单条装备描述（字符串如 `'匕首（6）'`/`'15 金币'`、字典或 `InventoryItem`）标准化为 `InventoryItem` 列表。"""
    action_map = _index_actions(actions)
    if isinstance(spec, InventoryItem):
        return [_enrich_single_actor_item(spec.model_copy(deep=True), action_map)]
    if isinstance(spec, dict):
        name = str(spec.get("name") or "").strip()
        if not name:
            return []
        coin_key = denomination(name)
        qty = max(1, int(spec.get("quantity") or 1))
        if coin_key:
            return [InventoryItem.model_validate(coin_row(coin_key, qty))]
        item = InventoryItem.model_validate(spec)
        return [_enrich_single_actor_item(item, action_map)]

    raw_str = str(spec or "").strip()
    if not raw_str:
        return []

    # 支持逗号/顿号拼写的一行多件装备（如 "皮甲，长弓，短剑"）
    segments = [seg.strip() for seg in re.split(r"[，,、；;]+", raw_str) if seg.strip()]
    if len(segments) > 1:
        merged: List[InventoryItem] = []
        for seg in segments:
            merged.extend(parse_gear_spec_to_items(seg, actions=actions))
        return merged

    token = segments[0]
    # 匹配 "15 金币" / "12 gp" / "金币×15"
    m_coin_lead = re.fullmatch(r"(\d+)\s*(?:枚\s*)?([A-Za-z\u4e00-\u9fff]+)", token)
    if m_coin_lead and denomination(m_coin_lead.group(2)):
        ck = denomination(m_coin_lead.group(2))
        amt = int(m_coin_lead.group(1))
        return [InventoryItem.model_validate(coin_row(ck, amt))] if amt > 0 else []

    qty = 1
    clean_name = token
    # 匹配 "匕首（6）" / "手铳(2)" / "治疗药水×2" / "标枪 x5"
    m_qty = re.fullmatch(r"(.+?)\s*(?:[（(](\d+)[）)]|[×xX\*]\s*(\d+))", token)
    if m_qty:
        clean_name = m_qty.group(1).strip()
        qty = max(1, int(m_qty.group(2) or m_qty.group(3) or 1))

    coin_key = denomination(clean_name)
    if coin_key:
        return [InventoryItem.model_validate(coin_row(coin_key, qty))]

    item = InventoryItem(name=clean_name, quantity=qty)
    return [_enrich_single_actor_item(item, action_map)]


def _enrich_single_actor_item(
    item: InventoryItem,
    action_map: Dict[str, Dict[str, Any]],
) -> InventoryItem:
    defn = lookup_item_rules(item.rules_name or item.name)
    inferred_type, auto_equip = _infer_item_category(item.name, defn)
    if item.type in {"", "misc", "gear"} and inferred_type != "gear":
        item.type = inferred_type
    elif not item.type or item.type == "misc":
        item.type = inferred_type

    if defn:
        if not item.rules_name:
            item.rules_name = str(defn.get("name") or "")
        if not item.armor_class_bonus and defn.get("armor_class_bonus"):
            item.armor_class_bonus = int(defn["armor_class_bonus"])
        if not item.healing_expression and defn.get("healing_expression"):
            item.healing_expression = str(defn["healing_expression"])
        if not item.effect_description and defn.get("effect_description"):
            item.effect_description = str(defn["effect_description"])
        if not item.damage_type and defn.get("damage_type"):
            item.damage_type = str(defn["damage_type"])
        if defn.get("properties"):
            item.properties = list(dict.fromkeys([*(defn.get("properties") or []), *(item.properties or [])]))
        if not item.notes and defn.get("notes"):
            item.notes = str(defn["notes"])

    # 将怪物模板动作中的精确攻击加值与伤害表达式回填至对应武器条目
    name_key = item.name.strip().casefold()
    matched_prof = action_map.get(name_key)
    if matched_prof is None:
        for act_key, prof in action_map.items():
            if len(act_key) >= 2 and (act_key in name_key or name_key in act_key):
                matched_prof = prof
                break
    if matched_prof:
        if item.type in {"misc", "gear"}:
            item.type = "weapon"
        auto_equip = True
        if item.attack_bonus is None and "attack_bonus" in matched_prof:
            item.attack_bonus = int(matched_prof["attack_bonus"])
        if not item.damage_expression and matched_prof.get("damage_expression"):
            item.damage_expression = str(matched_prof["damage_expression"])
        if not item.damage_type and matched_prof.get("damage_type"):
            item.damage_type = str(matched_prof["damage_type"])

    if auto_equip and "is_equipped" not in item.model_fields_set:
        item.is_equipped = True
    return item


def normalize_inventory_list(
    raw_items: Optional[Iterable[Any]],
    *,
    actions: Optional[Sequence[Any]] = None,
) -> List[InventoryItem]:
    """合并同类物品并规范化钱币面额排序，返回干净的 `List[InventoryItem]`。"""
    if not raw_items:
        return []
    expanded: List[InventoryItem] = []
    for entry in raw_items:
        expanded.extend(parse_gear_spec_to_items(entry, actions=actions))
    if not expanded:
        return []

    non_coins_raw, coins = split_inventory(expanded)
    merged_non_coins: List[InventoryItem] = []
    for row in non_coins_raw:
        itm = InventoryItem.model_validate(row)
        if int(itm.quantity or 0) <= 0:
            continue
        existing = next(
            (
                prev
                for prev in merged_non_coins
                if prev.name == itm.name
                and prev.type == itm.type
                and prev.damage_expression == itm.damage_expression
                and prev.healing_expression == itm.healing_expression
                and prev.spell_name == itm.spell_name
            ),
            None,
        )
        if existing is not None:
            existing.quantity += itm.quantity
            existing.is_equipped = existing.is_equipped or itm.is_equipped
        else:
            merged_non_coins.append(itm)

    final_rows = join_inventory([i.model_dump(mode="json") for i in merged_non_coins], coins)
    return [InventoryItem.model_validate(r) for r in final_rows]


def derive_default_inventory_for_template(template: Optional[MonsterTemplate]) -> List[InventoryItem]:
    """从 `MonsterTemplate.gear` 生成实例初始背包；若模板未显式声明 `gear`，则自动识别动作栏中的人造武器（绝不把爪击/啃咬当作物品）。"""
    if template is None:
        return []
    if template.gear:
        return normalize_inventory_list(
            [g.model_copy(deep=True) for g in template.gear],
            actions=template.actions,
        )

    inferred: List[InventoryItem] = []
    for act in template.actions or []:
        aname = str(act.name or "").strip()
        if not aname or any(marker in aname for marker in _NATURAL_OR_SPELL_ATTACK_MARKERS):
            continue
        base_name = re.split(r"\s*[\(（]", aname, maxsplit=1)[0].strip()
        defn = lookup_item_rules(base_name)
        is_known_weapon = bool(defn and defn.get("type") == "weapon") or any(
            kw in base_name for kw in _MANUFACTURED_WEAPON_KEYWORDS
        )
        if not is_known_weapon:
            continue
        prof = parse_action_attack_profile(act.description)
        inferred.append(
            InventoryItem(
                name=base_name,
                quantity=1,
                is_equipped=True,
                type="weapon",
                attack_bonus=prof.get("attack_bonus"),
                damage_expression=str(prof.get("damage_expression") or ""),
                damage_type=str(prof.get("damage_type") or (defn or {}).get("damage_type") or ""),
                rules_name=str((defn or {}).get("name") or ""),
                properties=list((defn or {}).get("properties") or []),
            )
        )
    return normalize_inventory_list(inferred, actions=template.actions)


def build_actor_inventory(
    *,
    template: Optional[MonsterTemplate] = None,
    explicit_items: Optional[Iterable[Any]] = None,
    existing_inventory: Optional[Sequence[InventoryItem]] = None,
) -> List[InventoryItem]:
    """为新生成或升级的同行盟友、NPC 或怪物组装初始物品栏。"""
    base: List[Any] = (
        [i.model_copy(deep=True) for i in existing_inventory]
        if existing_inventory
        else derive_default_inventory_for_template(template)
    )
    if explicit_items:
        base.extend(explicit_items)
    return normalize_inventory_list(base, actions=template.actions if template else None)


def qualitative_health_status(
    hp_current: Optional[int],
    hp_max: Optional[int],
    defeat_state: str = "active",
) -> Tuple[str, str]:
    """面向玩家的非友方单位迷雾伤势描述（遵循 D&D 2024 Bloodied 浴血规则，不泄露具体 HP/AC 数值）。"""
    state_norm = str(defeat_state or "active").strip().lower()
    cur = int(hp_current) if hp_current is not None else None
    mx = int(hp_max) if hp_max is not None else None

    if state_norm == "dead":
        return "dead", "死亡"
    if state_norm == "captured":
        return "captured", "被擒"
    if state_norm == "unconscious" or (cur is not None and cur <= 0):
        return "unconscious", "昏迷"
    if state_norm != "active":
        return "defeated", "倒地"
    if cur is None or mx is None or mx <= 0:
        return "unknown", "实力未明"
    if cur >= mx:
        return "uninjured", "完好"
    if cur > mx / 2:
        return "wounded", "轻伤"
    if cur > max(1, mx * 0.2):
        return "bloodied", "浴血"
    return "critical", "垂危"
