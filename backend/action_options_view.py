"""Frontend action options, character/item/spell UI projection, and equipment toggling."""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Any, Callable, Dict, Optional

from combat_status import combat_status_entries
from game_logic import GameLogic
from library import Library, strip_bilingual_english
from models import Character, GameState, InFlightTurnSnapshot, InventoryItem, MonsterTemplate
from resource_rule_text import project_resources, tooltip_fields as resource_tooltip_fields
from rules_catalog import RuleCatalog
from spell_rules import rule_for
from starter_shop import get_shop_item_by_name
from storage import MonsterStorage, PENDING_TURN_ACTION_MESSAGE


_DEFAULT_LIBRARY = Library()
_DEFAULT_RULE_CATALOG = RuleCatalog()
_DEFAULT_MONSTER_STORAGE = MonsterStorage()

_INSTRUMENT_FOCUS_NAMES = {
    "bagpipes", "drum", "dulcimer", "flute", "horn", "lute", "lyre",
    "pan flute", "shawm", "viol",
    "风笛", "鼓", "扬琴", "长笛", "号角", "鲁特琴", "竖琴", "里拉琴", "排箫", "肖姆管", "提琴",
}

_CHINESE_DAMAGE_TYPES = {
    "钝击": "bludgeoning",
    "穿刺": "piercing",
    "挥砍": "slashing",
    "火焰": "fire",
    "寒冷": "cold",
    "闪电": "lightning",
    "雷鸣": "thunder",
    "强酸": "acid",
    "酸": "acid",
    "毒素": "poison",
    "毒性": "poison",
    "暗蚀": "necrotic",
    "黯蚀": "necrotic",
    "坏死": "necrotic",
    "光耀": "radiant",
    "力场": "force",
    "心灵": "psychic",
    "精神": "psychic",
}


def derive_character_attack_options(
    character: Character,
    *,
    library: Library = _DEFAULT_LIBRARY,
    rule_catalog: RuleCatalog = _DEFAULT_RULE_CATALOG,
):
    attacks = []
    for raw_item in character.inventory:
        item = rule_catalog.enrich_inventory_item(character, raw_item)
        if item.type != "weapon" or item.quantity <= 0:
            continue
        try:
            profile = rule_catalog._character_weapon_attack_profile(character, item)
        except ValueError:
            profile = {
                "attack_bonus": item.attack_bonus,
                "damage_expression": item.damage_expression,
                "damage_type": item.damage_type,
            }
        attacks.append(
            {
                "name": item.name,
                "name_display": library.localize_game_terms(item.name),
                **profile,
                "damage_type_display": library.localize_game_terms(profile["damage_type"]),
                "source": "inventory",
            }
        )
    return attacks


def parse_monster_action(text: str):
    normalized = re.sub(r"\s+", " ", text.strip())
    if not normalized:
        return None

    attack_bonus = None
    damage_expression = ""
    damage_type = ""

    match_bonus = re.search(r"([+-]\d+)\s*to hit", normalized, re.IGNORECASE)
    if not match_bonus:
        match_bonus = re.search(
            r"(?:攻击检定|武器攻击|法术攻击|近战或远程攻击|近战攻击|远程攻击)[^。；;]*?([+-]\d+)",
            normalized,
        )
    if not match_bonus:
        match_bonus = re.search(r"命中\s*([+-]\d+)", normalized)
    if match_bonus:
        attack_bonus = int(match_bonus.group(1))

    match_damage = re.search(r"(\d+d\d+(?:[+-]\d+)?)", normalized, re.IGNORECASE)
    if match_damage:
        damage_expression = match_damage.group(1)

    match_type = re.search(
        r"(slashing|piercing|bludgeoning|fire|cold|lightning|thunder|acid|poison|necrotic|radiant|force|psychic)",
        normalized,
        re.IGNORECASE,
    )
    if match_type:
        damage_type = match_type.group(1).lower()
    else:
        chinese_types = "|".join(re.escape(item) for item in sorted(_CHINESE_DAMAGE_TYPES, key=len, reverse=True))
        match_chinese_type = re.search(rf"({chinese_types})\s*伤害", normalized)
        if match_chinese_type:
            damage_type = _CHINESE_DAMAGE_TYPES[match_chinese_type.group(1)]

    if attack_bonus is None or not damage_expression:
        return None

    return {
        "attack_bonus": attack_bonus,
        "damage_expression": damage_expression,
        "damage_type": damage_type,
        "source": "monster_action",
    }


def derive_monster_attack_options(
    monster,
    actor=None,
    *,
    library: Library = _DEFAULT_LIBRARY,
):
    from actor_gear import _MANUFACTURED_WEAPON_KEYWORDS, _NATURAL_OR_SPELL_ATTACK_MARKERS, _base_name_stem
    from item_effects import lookup_item_rules

    attacks = []
    inv_items = list(getattr(actor, "inventory", None) or []) if actor is not None else []
    has_tracked_inventory = actor is not None and bool(inv_items or getattr(actor, "is_companion", False))
    covered_rules = set()
    covered_names = set()
    for itm in inv_items:
        if int(itm.quantity or 0) <= 0 or itm.type != "weapon":
            continue
        if itm.attack_bonus is None or not str(itm.damage_expression or "").strip():
            continue
        attacks.append(
            {
                "name": itm.name,
                "name_display": library.localize_game_terms(itm.name),
                "attack_bonus": int(itm.attack_bonus),
                "damage_expression": str(itm.damage_expression),
                "damage_type": str(itm.damage_type or ""),
                "damage_type_display": library.localize_game_terms(str(itm.damage_type or "")),
                "source": "inventory",
            }
        )
        covered_names.add(itm.name.strip().casefold())
        covered_names.add(_base_name_stem(itm.name).casefold())
        if itm.rules_name:
            covered_rules.add(itm.rules_name.strip().casefold())

    if monster is None:
        return attacks

    for action in monster.actions:
        parsed = parse_monster_action(action.description)
        if not parsed:
            continue
        aname = str(action.name or "").strip()
        stem = _base_name_stem(aname)
        if stem.casefold() in covered_names or aname.casefold() in covered_names:
            continue
        is_natural_or_spell = any(m in aname for m in _NATURAL_OR_SPELL_ATTACK_MARKERS)
        act_defn = None if is_natural_or_spell else lookup_item_rules(stem)
        act_rules = str((act_defn or {}).get("name") or "").strip().casefold()
        is_manufactured_weapon = (not is_natural_or_spell) and (
            bool(act_defn and act_defn.get("type") == "weapon")
            or any(kw in stem for kw in _MANUFACTURED_WEAPON_KEYWORDS)
        )
        if act_rules and act_rules in covered_rules:
            continue
        if has_tracked_inventory and is_manufactured_weapon:
            continue
        attacks.append(
            {
                "name": action.name,
                "name_display": library.localize_game_terms(action.name),
                **parsed,
                "damage_type_display": library.localize_game_terms(parsed.get("damage_type", "")),
            }
        )
    return attacks


def monster_feature_name(entry) -> str:
    name = str(entry.name or "").strip()
    if name and not re.fullmatch(r"Entry\s+\d+", name, re.IGNORECASE):
        return name
    description = str(entry.description or "").strip()
    if not description:
        return name or "Feature"
    return description.split(".", 1)[0].strip()[:80] or name or "Feature"


def action_cost_display(action_cost: str, *, library: Library = _DEFAULT_LIBRARY) -> str:
    if action_cost == "bonus_action":
        return library.localize_game_terms("Bonus Action")
    if action_cost == "reaction":
        return library.localize_game_terms("Reaction")
    if action_cost == "free":
        return "自由动作"
    return library.localize_game_terms("Action")


def derive_character_feature_options(
    character: Character,
    *,
    library: Library = _DEFAULT_LIBRARY,
):
    features = []
    for resource_name, pool in character.resources.items():
        definition = GameLogic.feature_definition_for(resource_name)
        action_cost = definition.get("action_cost", "action")
        resource_cost = int(definition.get("resource_cost") or 0)
        features.append(
            {
                "name": str(definition.get("name") or resource_name),
                "name_display": pool.display_name or library.localize_game_terms(str(definition.get("name") or resource_name)),
                "action_cost": action_cost,
                "action_cost_display": action_cost_display(action_cost, library=library),
                "resource_name": resource_name,
                "resource_cost": resource_cost,
                "resource_current": pool.current_value,
                "resource_max": pool.max_value,
                "resource_recovery": pool.recovery,
                "source": "character_resource",
            }
        )
    return sorted(features, key=lambda item: (item["action_cost"], item["name"]))


def derive_monster_feature_options(
    monster: MonsterTemplate,
    *,
    library: Library = _DEFAULT_LIBRARY,
):
    features = []
    groups = [
        ("traits", "free"),
        ("actions", "action"),
        ("bonus_actions", "bonus_action"),
        ("reactions", "reaction"),
    ]
    for source, action_cost in groups:
        for entry in getattr(monster, source):
            name = monster_feature_name(entry)
            features.append(
                {
                    "name": name,
                    "name_display": library.localize_game_terms(name),
                    "action_cost": action_cost,
                    "action_cost_display": action_cost_display(action_cost, library=library),
                    "resource_name": "",
                    "resource_cost": 0,
                    "source": f"monster_{source}",
                }
            )
    return features


@lru_cache(maxsize=1)
def _canonical_spell_lookup_for_default():
    return _build_canonical_spell_lookup(_DEFAULT_LIBRARY)


def _build_canonical_spell_lookup(library: Library):
    spell_map: Dict[str, Dict[str, Any]] = {}
    for cls_zh in ("吟游诗人", "牧师", "德鲁伊", "圣武士", "游侠", "术士", "魔契师", "法师"):
        for raw in library.get_spells_by_class(cls_zh) or []:
            name = str(raw.get("name") or "").strip()
            if not name or name in spell_map:
                continue
            details = library.get_spell_details(name) or raw
            school_raw = str(details.get("school") or "")
            spell_map[name] = {
                "name": name,
                "nameEN": str(details.get("nameEN") or ""),
                "level": int(details.get("level", 0) or 0),
                "school": school_raw,
                "school_display": library.localize_game_terms(school_raw) if school_raw else "",
                "casting_time": str(details.get("castingTime") or details.get("casting_time") or ""),
                "range": str(details.get("range") or ""),
                "duration": str(details.get("duration") or ""),
                "components": str(details.get("components") or ""),
                "concentration": bool(details.get("concentration")),
                "ritual": bool(details.get("ritual")),
                "description": str(details.get("desc") or details.get("description") or ""),
                "higher_levels": str(details.get("higherLevels") or details.get("higher_levels") or ""),
            }
    ordered = sorted(spell_map.keys(), key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(k) for k in ordered)) if ordered else None
    return spell_map, pattern


def collect_referenced_spells(payload: Any, *, library: Library = _DEFAULT_LIBRARY) -> Dict[str, Dict[str, Any]]:
    spell_map, pattern = (
        _canonical_spell_lookup_for_default()
        if library is _DEFAULT_LIBRARY
        else _build_canonical_spell_lookup(library)
    )
    if not pattern:
        return {}
    found: Dict[str, Dict[str, Any]] = {}

    def _walk(node: Any) -> None:
        if isinstance(node, str):
            if node in spell_map:
                found.setdefault(node, spell_map[node])
            for m in pattern.finditer(node):
                hit = m.group(0)
                if hit in spell_map:
                    found.setdefault(hit, spell_map[hit])
        elif isinstance(node, dict):
            for k, v in node.items():
                if k == "referenced_spells":
                    continue
                if isinstance(k, str) and len(k) >= 2:
                    _walk(k)
                _walk(v)
        elif isinstance(node, (list, tuple, set)):
            for item in node:
                _walk(item)

    _walk(payload)
    return found


def add_display_fields(value: Any, *, library: Library = _DEFAULT_LIBRARY):
    if isinstance(value, list):
        return [add_display_fields(item, library=library) for item in value]
    if not isinstance(value, dict):
        return value

    if (
        isinstance(value.get("character_id"), str)
        and isinstance(value.get("class_name"), str)
        and isinstance(value.get("stats"), dict)
    ):
        try:
            from species_rules import compute_species_profile

            char_preview = Character.model_validate(value)
            sp_prof = compute_species_profile(char_preview, library=library)
            merged_res = dict(value.get("resources") or {})
            for rk, rspec in sp_prof["species_resources"].items():
                merged_res.setdefault(rk, dict(rspec))
            value = {
                **value,
                "species": sp_prof["canonical_species"],
                "species_display": sp_prof["species_display"],
                "subspecies_display": sp_prof["subspecies_display"],
                "species_traits": sp_prof["species_traits"],
                "darkvision_feet": sp_prof["darkvision_feet"],
                "damage_resistances": sp_prof["damage_resistances"],
                "damage_resistances_display": sp_prof["damage_resistances_display"],
                "resources": merged_res,
            }
        except Exception:
            pass

    if isinstance(value.get("resources"), dict):
        owner = value.get("class_name") or value.get("name") or ""
        value = {
            **value,
            "resources": project_resources(
                value["resources"],
                owner,
                value.get("level", 1),
                value.get("subclass_id", ""),
            ),
        }

    owner_class = str(value.get("class_name") or "")
    for feat_list_key in ("class_features", "new_features", "all_features", "features"):
        raw_feat_list = value.get(feat_list_key)
        if (
            isinstance(raw_feat_list, list)
            and raw_feat_list
            and all(isinstance(item, dict) and "level" in item and "name" in item for item in raw_feat_list)
        ):
            from level_creation import enrich_feature_entries

            value = {**value, feat_list_key: enrich_feature_entries(raw_feat_list, library, class_name=owner_class)}

    localized = {key: add_display_fields(item, library=library) for key, item in value.items()}
    display_keys = {
        "name",
        "label",
        "description",
        "rules_text",
        "notes",
        "title",
        "summary",
        "tone",
        "difficulty",
        "opening_scene",
        "type",
        "damage_type",
        "creature_type",
        "alignment",
        "source",
        "recovery",
        "origin_feat",
        "class_name",
        "subclass_spell_variant",
        "background_name",
        "species",
        "school",
    }

    for key in display_keys:
        raw = value.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        existing_display = localized.get(f"{key}_display")
        if isinstance(existing_display, str) and existing_display.strip() and existing_display != raw:
            localized[f"{key}_display"] = strip_bilingual_english(existing_display)
            continue
        spell = library.get_spell_details(raw) if key == "name" and ("school" in value or "nameEN" in value) else {}
        display = spell.get("name", raw) if spell else library.localize_game_terms(raw)
        if display != raw:
            localized[f"{key}_display"] = display
    for key in (
        "properties",
        "tags",
        "traits",
        "status_effects",
        "cantrips",
        "prepared",
        "feats",
        "expertise_skills",
        "spell_variants",
    ):
        raw_values = value.get(key)
        if not isinstance(raw_values, list):
            continue
        display_values = [library.localize_game_terms(str(item)) for item in raw_values]
        if display_values != raw_values:
            localized[f"{key}_display"] = display_values
    is_character_payload = (
        isinstance(value.get("character_id"), str)
        and isinstance(value.get("class_name"), str)
        and isinstance(value.get("stats"), dict)
    )
    is_level_preview_payload = any(k in value for k in ("forced_spells", "new_features", "all_features", "species_preview"))
    if is_character_payload or is_level_preview_payload:
        localized["referenced_spells"] = collect_referenced_spells(localized, library=library)
    return localized


def build_spell_options(
    character: Character,
    *,
    library: Library = _DEFAULT_LIBRARY,
    rule_catalog: RuleCatalog = _DEFAULT_RULE_CATALOG,
):
    options = []

    for spell_name in character.spells.cantrips:
        details = library.get_spell_details(spell_name) or {}
        display_name = details.get("name") or spell_name
        options.append(
            {
                "name": display_name,
                "nameEN": details.get("nameEN", ""),
                "level": int(details.get("level", 0)),
                "school": details.get("school", ""),
                "requires_slot": False,
                "available": True,
                "available_slot_levels": [],
            }
        )

    from species_rules import find_free_species_spell_resource

    for spell_name in character.spells.prepared:
        details = library.get_spell_details(spell_name) or {}
        display_name = details.get("name") or spell_name
        spell_level = int(details.get("level", 0))
        free_res_key = find_free_species_spell_resource(character, display_name, library) if spell_level > 0 else None
        available_slot_levels = [
            int(level)
            for level, slot in character.spells.slots.items()
            if int(level) >= spell_level and slot.total - slot.used > 0
        ]
        options.append(
            {
                "name": display_name,
                "nameEN": details.get("nameEN", ""),
                "level": spell_level,
                "school": details.get("school", ""),
                "requires_slot": spell_level > 0 and not bool(free_res_key),
                "free_cast_available": bool(free_res_key),
                "available": spell_level == 0 or bool(free_res_key) or bool(available_slot_levels),
                "available_slot_levels": ([0, *available_slot_levels] if free_res_key else available_slot_levels),
            }
        )

    for option in options:
        details = library.get_spell_details(option["name"]) or {}
        option.update(
            {
                "description": details.get("desc") or details.get("description") or "",
                "higher_levels": details.get("higherLevels") or details.get("higher_levels") or "",
                "casting_time": details.get("castingTime") or details.get("casting_time") or "",
                "range": details.get("range") or "",
                "duration": details.get("duration") or "",
                "components": details.get("components") or "",
                "concentration": bool(details.get("concentration")),
                "ritual": bool(details.get("ritual")),
            }
        )
        option["action_cost"] = rule_catalog.spell_action_cost(details)
        try:
            profile = rule_catalog.get_spell_attack_profile(character, option["name"], option["level"])
            option["requires_attack_target"] = bool(profile)
            option["requires_effect_target"] = bool((rule_for(details) or {}).get("target_base", 0))
            option["damage_types"] = profile["damage_types"] if profile else []
            option["damage_type_labels"] = {kind: library.localize_game_terms(kind) for kind in option["damage_types"]}
        except ValueError as exc:
            option["available"] = False
            option["resolution_error"] = str(exc)
    return add_display_fields(sorted(options, key=lambda item: (item["level"], item["name"])), library=library)


def is_shield_item(
    item: InventoryItem,
    catalog_item: Optional[Dict[str, Any]] = None,
    *,
    shop_item_lookup: Callable[[str], Optional[Dict[str, Any]]] = get_shop_item_by_name,
) -> bool:
    cat = catalog_item if catalog_item is not None else (shop_item_lookup(item.rules_name or item.name) or {})
    return bool(
        item.type == "armor"
        and (
            cat.get("armor_kind") == "shield"
            or str(item.name or "").strip().casefold() in {"shield", "盾牌"}
        )
    )


def is_equippable_item(
    item: InventoryItem,
    catalog_item: Optional[Dict[str, Any]] = None,
    *,
    library: Library = _DEFAULT_LIBRARY,
    shop_item_lookup: Callable[[str], Optional[Dict[str, Any]]] = get_shop_item_by_name,
) -> bool:
    if item.is_equipped:
        return True
    if item.type in {"weapon", "armor", "focus"}:
        return True
    if int(item.armor_class_bonus or 0) > 0:
        return True
    cat = catalog_item if catalog_item is not None else (shop_item_lookup(item.rules_name or item.name) or {})
    if str(cat.get("category") or "") == "musical_instrument":
        return True
    raw_low = str(item.rules_name or item.name or "").strip().casefold()
    loc_low = str(library.localize_game_terms(item.name) or "").strip().casefold()
    return raw_low in _INSTRUMENT_FOCUS_NAMES or loc_low in _INSTRUMENT_FOCUS_NAMES


def apply_character_equip_toggle(
    character: Character,
    item_name: str,
    is_equipped: bool,
    *,
    item_index: Optional[int] = None,
    in_combat: bool = False,
    library: Library = _DEFAULT_LIBRARY,
    rule_catalog: RuleCatalog = _DEFAULT_RULE_CATALOG,
    shop_item_lookup: Callable[[str], Optional[Dict[str, Any]]] = get_shop_item_by_name,
) -> InventoryItem:
    active_items = [it for it in character.inventory if int(it.quantity or 0) > 0]
    target: Optional[InventoryItem] = None
    clean_name = str(item_name or "").strip().casefold()

    if item_index is not None and 0 <= int(item_index) < len(active_items):
        candidate = active_items[int(item_index)]
        cand_names = {
            str(candidate.name or "").strip().casefold(),
            str(candidate.rules_name or "").strip().casefold(),
            str(library.localize_game_terms(candidate.name) or "").strip().casefold(),
        }
        if not clean_name or clean_name in cand_names:
            target = candidate

    if target is None and clean_name:
        for candidate in active_items:
            cand_names = {
                str(candidate.name or "").strip().casefold(),
                str(candidate.rules_name or "").strip().casefold(),
                str(library.localize_game_terms(candidate.name) or "").strip().casefold(),
            }
            if clean_name in cand_names:
                target = candidate
                break

    if target is None:
        raise ValueError(f"未在物品栏中找到物品：{item_name}")

    cat = shop_item_lookup(target.rules_name or target.name) or {}
    if is_equipped and not is_equippable_item(target, cat, library=library, shop_item_lookup=shop_item_lookup):
        raise ValueError(f"「{library.localize_game_terms(target.name)}」属于行囊杂物或消耗品，无需穿戴至装备栏。")

    is_shield = is_shield_item(target, cat, shop_item_lookup=shop_item_lookup)
    is_body_armor = bool(target.type == "armor" and not is_shield)
    if is_body_armor and in_combat:
        raise ValueError("战斗进行中无法穿脱护甲（D&D 2024 穿脱护甲需耗时 1 至 10 分钟）；武器、盾牌或法器可切换。")

    if is_equipped:
        target_props = set(cat.get("properties") or target.properties or [])
        is_two_handed = bool(target.type == "weapon" and (target_props & {"Two-Handed", "双手"}))
        for other in character.inventory:
            if other is target or not other.is_equipped or int(other.quantity or 0) <= 0:
                continue
            other_cat = shop_item_lookup(other.rules_name or other.name) or {}
            other_shield = is_shield_item(other, other_cat, shop_item_lookup=shop_item_lookup)
            other_body_armor = bool(other.type == "armor" and not other_shield)
            other_props = set(other_cat.get("properties") or other.properties or [])
            other_two_handed = bool(other.type == "weapon" and (other_props & {"Two-Handed", "双手"}))
            if is_body_armor and other_body_armor:
                other.is_equipped = False
            elif is_shield and (other_shield or other_two_handed):
                other.is_equipped = False
            elif is_two_handed and (other_shield or other.type == "weapon"):
                other.is_equipped = False
            elif target.type == "weapon" and other_two_handed:
                other.is_equipped = False

    target.is_equipped = bool(is_equipped)
    character.ac = rule_catalog.recompute_character_ac(character)
    return target


def build_item_options(
    character: Character | Any,
    *,
    library: Library = _DEFAULT_LIBRARY,
    rule_catalog: RuleCatalog = _DEFAULT_RULE_CATALOG,
    shop_item_lookup: Callable[[str], Optional[Dict[str, Any]]] = get_shop_item_by_name,
):
    from combat_flow import _extract_weapon_mastery_hint
    from item_effects import effect_display

    lw_info = rule_catalog.character_light_weapon_info(character)
    has_shield = any(
        is_shield_item(it, shop_item_lookup=shop_item_lookup) and it.is_equipped and int(it.quantity or 0) > 0
        for it in character.inventory
    )
    options = []
    for raw_item in character.inventory:
        if int(raw_item.quantity or 0) <= 0:
            continue
        item = rule_catalog.enrich_inventory_item(character, raw_item)
        catalog_item = shop_item_lookup(item.rules_name or item.name) or {}
        description = str(catalog_item.get("description") or catalog_item.get("desc") or "").strip()
        notes = str(item.notes or catalog_item.get("notes") or "").strip()
        effects = effect_display(item, library=library)
        extra_meta: Dict[str, Any] = {
            "equippable": is_equippable_item(
                item,
                catalog_item,
                library=library,
                shop_item_lookup=shop_item_lookup,
            ),
        }
        if item.type == "weapon":
            try:
                w_prof = rule_catalog._character_weapon_attack_profile(character, item, offhand_light=False)
                extra_meta["attack_bonus"] = w_prof["attack_bonus"]
                extra_meta["damage_expression"] = w_prof["damage_expression"]
                extra_meta["damage_type"] = w_prof["damage_type"]
                extra_meta["properties"] = list(w_prof.get("properties") or item.properties or [])
                props_set = set(extra_meta["properties"])
                if props_set & {"Light", "轻型"}:
                    off_prof = rule_catalog._character_weapon_attack_profile(character, item, offhand_light=True)
                    extra_meta["offhand_damage_expression"] = off_prof["damage_expression"]
                    if lw_info["has_nick_dual_wield"]:
                        extra_meta["dual_wield_mode"] = "nick"
                    elif lw_info["light_count"] >= 2 and not has_shield:
                        extra_meta["dual_wield_mode"] = "bonus_action"
                if lw_info["has_weapon_mastery"]:
                    m_hint = _extract_weapon_mastery_hint(item.rules_name or item.name)
                    if m_hint:
                        extra_meta["weapon_mastery"] = m_hint
            except ValueError:
                pass
        elif item.type == "armor":
            a_kind = (
                "shield"
                if is_shield_item(item, catalog_item, shop_item_lookup=shop_item_lookup)
                else str(catalog_item.get("armor_kind") or "")
            )
            ac_bon = int(item.armor_class_bonus or catalog_item.get("armor_class_bonus", 0) or 0)
            if a_kind == "shield":
                a_summary = f"盾牌 · 护甲 +{ac_bon or 2}"
            elif a_kind == "heavy":
                a_summary = f"重甲 · 基础护甲 {10 + (ac_bon or 6)}"
            elif a_kind == "medium":
                a_summary = f"中甲 · 护甲 {10 + (ac_bon or 4)} + 敏捷（上限+2）"
            elif a_kind == "light":
                a_summary = f"轻甲 · 护甲 {10 + (ac_bon or 1)} + 敏捷"
            else:
                a_summary = f"护甲 +{ac_bon}" if ac_bon > 0 else "护甲"
            extra_meta["armor_kind"] = a_kind
            extra_meta["armor_summary"] = a_summary
        options.append(
            {
                **item.model_dump(mode="json"),
                **effects,
                **extra_meta,
                "description": "\n\n".join(
                    dict.fromkeys(text for text in (description, effects["effect_description"], notes) if text)
                ),
            }
        )
    return add_display_fields(options, library=library)


def _default_load_monster_template(state: GameState, identifier: str) -> Optional[MonsterTemplate]:
    monster = state.monster_templates.get(identifier)
    if monster:
        return monster
    for template in state.monster_templates.values():
        if template.name == identifier:
            return template
    return _DEFAULT_MONSTER_STORAGE.load_monster(identifier)


def build_action_options_payload(
    state: GameState,
    *,
    library: Library = _DEFAULT_LIBRARY,
    rule_catalog: RuleCatalog = _DEFAULT_RULE_CATALOG,
    shop_item_lookup: Callable[[str], Optional[Dict[str, Any]]] = get_shop_item_by_name,
    load_monster_template: Callable[[GameState, str], Optional[MonsterTemplate]] = _default_load_monster_template,
    get_in_flight_snapshot: Optional[Callable[[str], Optional[InFlightTurnSnapshot]]] = None,
    in_flight_conflict_message: str = "当前回合仍在后台生成中，请等待本轮主持完成后再操作。",
):
    from adventure_service import ensure_selected_module_templates
    from species_rules import compute_species_profile

    ensure_selected_module_templates(state)
    actors = []
    logic = GameLogic(state)
    current_combatant = state.encounter.get_current_combatant() if state.encounter and state.encounter.active else None
    current_actor_ref = (
        current_combatant.linked_character_id
        if current_combatant and current_combatant.linked_character_id
        else current_combatant.combatant_id
        if current_combatant
        else None
    )
    for character in state.characters.values():
        sp_prof = compute_species_profile(character, library=library)
        is_current_actor = bool(current_combatant and current_combatant.linked_character_id == character.character_id)
        linked_combatant = logic.get_combatant(character.character_id)
        reaction_used = bool(
            state.encounter and linked_combatant and state.encounter.reactions_used.get(linked_combatant.combatant_id)
        )
        raw_res_map = {
            name: {
                "current_value": pool.current_value,
                "max_value": pool.max_value,
                "recovery": pool.recovery,
                "description": pool.description,
                "display_name": pool.display_name,
                "short_rest_recovery": pool.short_rest_recovery,
                **resource_tooltip_fields(character.class_name, name, character.level, character.subclass_id),
            }
            for name, pool in character.resources.items()
        }
        for sp_rk, sp_rspec in sp_prof["species_resources"].items():
            raw_res_map.setdefault(sp_rk, dict(sp_rspec))

        display_class_features = add_display_fields(
            {
                "class_name": character.class_name,
                "class_features": character.class_features,
            },
            library=library,
        ).get("class_features", [])
        display_resources = add_display_fields(raw_res_map, library=library)

        actors.append(
            {
                "ref": character.character_id,
                "name": character.name,
                "type": "character",
                "species": sp_prof["canonical_species"],
                "species_display": sp_prof["species_display"],
                "subspecies_display": sp_prof["subspecies_display"],
                "species_traits": sp_prof["species_traits"],
                "darkvision_feet": sp_prof["darkvision_feet"],
                "damage_resistances": sp_prof["damage_resistances"],
                "damage_resistances_display": sp_prof["damage_resistances_display"],
                "is_primary": character.character_id == state.get_primary_character_id(),
                "combat_controller": "player" if state.is_player_controlled(character.character_id) else "dm",
                "side": "party",
                "is_current_actor": is_current_actor,
                "can_act": (
                    character.hp_current > 0
                    and character.defeat_state == "active"
                    and not GameLogic.is_incapacitated(character)
                ),
                "reaction_available": not reaction_used,
                "defeat_state": character.defeat_state,
                "defeat_state_display": library.localize_game_terms(character.defeat_state.title()),
                "starter_option_id": character.starter_option_id,
                "hit_die_size": character.hit_die_size,
                "hit_dice_remaining": character.hit_dice_remaining,
                "exhaustion_level": character.exhaustion_level,
                "inspiration": character.inspiration,
                "pending_level_ups": character.pending_level_ups,
                "pending_level_up_reasons": list(character.pending_level_up_reasons or []),
                "feats": list(character.feats or []),
                "feats_display": [library.localize_game_terms(f) for f in (character.feats or [])],
                "expertise_skills": list(character.expertise_skills or []),
                "death_save_successes": character.death_save_successes,
                "death_save_failures": character.death_save_failures,
                "is_stable": character.is_stable,
                "spells": {
                    "cantrips": library.normalize_spell_names(character.spells.cantrips),
                    "prepared": library.normalize_spell_names(character.spells.prepared),
                    "options": build_spell_options(character, library=library, rule_catalog=rule_catalog),
                    "slots": {
                        level: {"total": slot.total, "used": slot.used}
                        for level, slot in character.spells.slots.items()
                    },
                },
                "items": build_item_options(
                    character,
                    library=library,
                    rule_catalog=rule_catalog,
                    shop_item_lookup=shop_item_lookup,
                ),
                "skills": sorted(k for k, v in character.skill_proficiencies.items() if int(v or 0) > 0),
                "saves": sorted(k for k, v in character.save_proficiencies.items() if v),
                "class_features": display_class_features,
                "resources": display_resources,
                "referenced_spells": collect_referenced_spells(
                    {
                        "spells": {
                            "cantrips": character.spells.cantrips,
                            "prepared": character.spells.prepared,
                        },
                        "species_traits": sp_prof["species_traits"],
                        "class_features": display_class_features,
                        "resources": display_resources,
                        "feat_choices": character.feat_choices,
                        "species_choices": character.species_choices,
                    },
                    library=library,
                ),
                "attacks": derive_character_attack_options(character, library=library, rule_catalog=rule_catalog),
                "features": derive_character_feature_options(character, library=library),
            }
        )

    if state.encounter:
        from actor_gear import qualitative_health_status

        for combatant_id in state.encounter.initiative_order:
            combatant = state.encounter.combatants.get(combatant_id)
            if not combatant or combatant.linked_character_id:
                continue
            scene_companion = state.scene_actors.get(combatant.combatant_id)
            is_comp = bool(combatant.is_companion or (scene_companion and scene_companion.is_companion))
            comp_role = combatant.companion_role or (scene_companion.companion_role if scene_companion else "")
            concealed = bool(
                combatant.conceal_companion_stats or (scene_companion and scene_companion.conceal_companion_stats)
            )
            hide_details = (not is_comp) or concealed
            h_band, h_label = qualitative_health_status(combatant.hp_current, combatant.hp_max, combatant.defeat_state)
            reaction_used = bool(state.encounter and state.encounter.reactions_used.get(combatant.combatant_id))
            inv_source = (
                combatant
                if combatant.inventory
                else (scene_companion if (scene_companion and scene_companion.inventory) else combatant)
            )
            actors.append(
                {
                    "ref": combatant.combatant_id,
                    "name": combatant.name,
                    "type": "combatant",
                    "side": combatant.side,
                    "is_companion": is_comp,
                    "companion_role": comp_role,
                    "conceal_companion_stats": concealed,
                    "combat_controller": (
                        ("player" if state.is_player_controlled(combatant.combatant_id) else "dm")
                        if is_comp
                        else "dm"
                    ),
                    "is_current_actor": bool(
                        current_combatant and current_combatant.combatant_id == combatant.combatant_id
                    ),
                    "can_act": (
                        combatant.hp_current > 0
                        and combatant.defeat_state == "active"
                        and not GameLogic.is_incapacitated(combatant)
                    ),
                    "reaction_available": not reaction_used,
                    "hp_current": None if hide_details else combatant.hp_current,
                    "hp_max": None if hide_details else combatant.hp_max,
                    "temp_hp": 0 if hide_details else combatant.temp_hp,
                    "ac": None if hide_details else combatant.ac,
                    "initiative_bonus": None if hide_details else combatant.initiative_bonus,
                    "creature_type": ("humanoid" if is_comp else "") if hide_details else combatant.creature_type,
                    "stats": None if hide_details else combatant.stats.model_dump(mode="json"),
                    "status_effects": list(combatant.status_effects),
                    "defeat_state": combatant.defeat_state,
                    "defeat_state_display": library.localize_game_terms(combatant.defeat_state.title()),
                    "health_band": h_band,
                    "health_status": h_label,
                    "initiative": combatant.initiative,
                    "monster_template_id": None if hide_details else combatant.monster_template_id,
                    "challenge_rating": "",
                    "traits": [],
                    "action_entries": [],
                    "items": (
                        []
                        if hide_details
                        else build_item_options(
                            inv_source,
                            library=library,
                            rule_catalog=rule_catalog,
                            shop_item_lookup=shop_item_lookup,
                        )
                    ),
                    "skills": [] if hide_details else sorted(combatant.skills.keys()),
                    "saves": [] if hide_details else sorted(combatant.saving_throws.keys()),
                    "attacks": [],
                    "features": [],
                }
            )

            if not hide_details:
                monster = (
                    load_monster_template(state, combatant.monster_template_id)
                    if combatant.monster_template_id
                    else None
                )
                if monster:
                    actors[-1]["challenge_rating"] = monster.challenge_rating
                    actors[-1]["traits"] = [t.model_dump(mode="json") for t in monster.traits]
                    actors[-1]["action_entries"] = [a.model_dump(mode="json") for a in monster.actions]
                    actors[-1]["features"] = derive_monster_feature_options(monster, library=library)
                actors[-1]["attacks"] = derive_monster_attack_options(monster, actor=inv_source, library=library)

    for actor in actors:
        actor["status_entries"] = combat_status_entries(state, actor["ref"])
    known_refs = {entry["ref"] for entry in actors}
    from actor_gear import qualitative_health_status as _scene_health_status

    for value in state.scene_actors.values():
        if value.combatant_id not in known_refs:
            is_comp = bool(value.is_companion)
            concealed = bool(value.conceal_companion_stats)
            hide_details = (not is_comp) or concealed
            h_band, h_label = _scene_health_status(value.hp_current, value.hp_max, value.defeat_state)
            entry = {
                "ref": value.combatant_id,
                "name": value.name,
                "type": "npc",
                "side": value.side,
                "scene_actor": True,
                "is_companion": is_comp,
                "companion_role": value.companion_role,
                "conceal_companion_stats": concealed,
                "combat_controller": (
                    ("player" if state.is_player_controlled(value.combatant_id) else "dm")
                    if is_comp
                    else "dm"
                ),
                "is_current_actor": False,
                "can_act": (
                    value.hp_current > 0
                    and value.defeat_state == "active"
                    and not GameLogic.is_incapacitated(value)
                ),
                "hp_current": None if hide_details else value.hp_current,
                "hp_max": None if hide_details else value.hp_max,
                "temp_hp": 0 if hide_details else value.temp_hp,
                "ac": None if hide_details else value.ac,
                "initiative_bonus": None if hide_details else value.initiative_bonus,
                "creature_type": ("humanoid" if is_comp else "") if hide_details else value.creature_type,
                "stats": None if hide_details else value.stats.model_dump(mode="json"),
                "status_effects": list(value.status_effects),
                "defeat_state": value.defeat_state,
                "defeat_state_display": library.localize_game_terms(value.defeat_state.title()),
                "health_band": h_band,
                "health_status": h_label,
                "monster_template_id": None if hide_details else value.monster_template_id,
                "challenge_rating": "",
                "traits": [],
                "action_entries": [],
                "status_entries": combat_status_entries(state, value.combatant_id),
                "attacks": [],
                "items": (
                    []
                    if hide_details
                    else build_item_options(
                        value,
                        library=library,
                        rule_catalog=rule_catalog,
                        shop_item_lookup=shop_item_lookup,
                    )
                ),
                "features": [],
                "spells": {"cantrips": [], "prepared": [], "slots": {}, "options": []},
                "skills": [] if hide_details else list(value.skills),
                "saves": [] if hide_details else list(value.saving_throws),
            }
            if not hide_details:
                monster = (
                    load_monster_template(state, value.monster_template_id)
                    if value.monster_template_id
                    else None
                )
                if monster:
                    entry["challenge_rating"] = monster.challenge_rating
                    entry["traits"] = [t.model_dump(mode="json") for t in monster.traits]
                    entry["action_entries"] = [a.model_dump(mode="json") for a in monster.actions]
                    entry["features"] = derive_monster_feature_options(monster, library=library)
                entry["attacks"] = derive_monster_attack_options(monster, actor=value, library=library)
            actors.append(entry)

    in_flight = (
        get_in_flight_snapshot(state.game_id)
        if (callable(get_in_flight_snapshot) and state.game_id)
        else None
    )
    if in_flight is not None and state.state_version != in_flight.base_state_version:
        in_flight = None
    local_actions_blocked_reason = (
        in_flight_conflict_message
        if in_flight is not None
        else (PENDING_TURN_ACTION_MESSAGE if state.pending_turn else "")
    )
    return {
        "phase": state.campaign.phase,
        "state_version": state.state_version,
        "local_actions_allowed": state.pending_turn is None and in_flight is None,
        "local_actions_block_reason": local_actions_blocked_reason,
        "encounter": {
            "active": bool(state.encounter and state.encounter.active),
            "round_number": state.encounter.round_number if state.encounter else 0,
            "current_combatant_id": current_combatant.combatant_id if current_combatant else None,
            "current_actor_ref": current_actor_ref,
            "current_actor_name": current_combatant.name if current_combatant else "",
            "current_actor_side": current_combatant.side if current_combatant else "",
        },
        "actors": actors,
    }
