"""Rule catalog and validation helpers for level-aware character creation and play."""

import json
import os
import re
from copy import deepcopy
from typing import Any, Dict, List, Optional

from library import Library, TERM_TRANSLATIONS
from models import Character, GameState, InventoryItem, PendingCustomEquipment, ResourcePool, SpellSlot, Stats
from item_effects import enrich_effect_fields, lookup_item_rules
from starter_shop import expand_equipment_pack, get_shop_catalog, get_shop_item, get_shop_item_by_name

DATA_PATH = os.path.join(os.path.dirname(__file__), "data", "character_builder_2024.json")

# Skill/save lookup tables are shared by builder validation and live action resolution.
SKILL_TO_ABILITY = {
    "Acrobatics": "dexterity",
    "Animal Handling": "wisdom",
    "Arcana": "intelligence",
    "Athletics": "strength",
    "Deception": "charisma",
    "History": "intelligence",
    "Insight": "wisdom",
    "Intimidation": "charisma",
    "Investigation": "intelligence",
    "Medicine": "wisdom",
    "Nature": "intelligence",
    "Perception": "wisdom",
    "Performance": "charisma",
    "Persuasion": "charisma",
    "Religion": "intelligence",
    "Sleight of Hand": "dexterity",
    "Stealth": "dexterity",
    "Survival": "wisdom",
}

ABILITY_ALIAS = {
    "STR": "strength",
    "DEX": "dexterity",
    "CON": "constitution",
    "INT": "intelligence",
    "WIS": "wisdom",
    "CHA": "charisma",
    "Strength": "strength",
    "Dexterity": "dexterity",
    "Constitution": "constitution",
    "Intelligence": "intelligence",
    "Wisdom": "wisdom",
    "Charisma": "charisma",
    "str": "strength",
    "dex": "dexterity",
    "con": "constitution",
    "int": "intelligence",
    "wis": "wisdom",
    "cha": "charisma",
    "strength": "strength",
    "dexterity": "dexterity",
    "constitution": "constitution",
    "intelligence": "intelligence",
    "wisdom": "wisdom",
    "charisma": "charisma",
    "力量": "strength",
    "敏捷": "dexterity",
    "体质": "constitution",
    "智力": "intelligence",
    "感知": "wisdom",
    "魅力": "charisma",
}

SPELL_LIBRARY_KEY_ALIASES = {
    "bard": "吟游诗人",
    "吟游诗人": "吟游诗人",
    "cleric": "牧师",
    "牧师": "牧师",
    "druid": "德鲁伊",
    "德鲁伊": "德鲁伊",
    "paladin": "圣武士",
    "圣武士": "圣武士",
    "ranger": "游侠",
    "游侠": "游侠",
    "sorcerer": "术士",
    "术士": "术士",
    "warlock": "魔契师",
    "魔契师": "魔契师",
    "邪术师": "魔契师",
    "wizard": "法师",
    "法师": "法师",
}

SKILL_ALIASES = {name.casefold(): name for name in SKILL_TO_ABILITY}
SKILL_ALIASES.update(
    {
        str(TERM_TRANSLATIONS.get(name) or "").strip().casefold(): name
        for name in SKILL_TO_ABILITY
        if str(TERM_TRANSLATIONS.get(name) or "").strip()
    }
)

POINT_BUY_COSTS = {
    8: 0,
    9: 1,
    10: 2,
    11: 3,
    12: 4,
    13: 5,
    14: 7,
    15: 9,
}


def proficiency_bonus_for_level(level: int) -> int:
    return 2 + max(0, (max(1, level) - 1) // 4)


class RuleCatalog:
    _instance = None

    def __new__(cls):
        # The rule catalog is static data, so one in-memory instance is enough.
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._load()
        return cls._instance

    def _load(self) -> None:
        with open(DATA_PATH, "r", encoding="utf-8") as handle:
            self.data = json.load(handle)
        self.library = Library()

    def get_builder_catalog(self) -> Dict[str, Any]:
        classes: List[Dict[str, Any]] = []
        for class_def in self.data.get("classes", []):
            class_copy = deepcopy(class_def)
            from class_resources import resource_profile
            class_copy["resources"] = resource_profile(class_def["name"], 1, Stats().model_dump())
            custom_purchase_option = self.get_custom_purchase_option(class_def)
            class_copy["custom_purchase_budget_gp"] = (
                int(custom_purchase_option.get("gold_gp", 0))
                if custom_purchase_option
                else int(class_def.get("starting_gold_gp", 0))
            )
            class_copy["custom_purchase_option_id"] = custom_purchase_option.get("id", "") if custom_purchase_option else ""
            classes.append(class_copy)
        from species_rules import MAGIC_INITIATE_DEFAULTS, ORIGIN_FEAT_ZH, species_builder_option_schemas
        sp_schemas = species_builder_option_schemas()
        species_entries: List[Dict[str, Any]] = []
        for sp_def in self.data.get("species", []):
            sp_copy = deepcopy(sp_def)
            sp_copy["choice_schema"] = sp_schemas.get(sp_def.get("name"), {"requires_choices": False, "fields": []})
            species_entries.append(sp_copy)
        magic_initiate_options: Dict[str, Dict[str, Any]] = {}
        for feat_name, mi_cfg in MAGIC_INITIATE_DEFAULTS.items():
            cls_key = self.resolve_spell_library_key(mi_cfg["class_name"])
            raw_spells = self.library.get_spells_by_class(cls_key) or []
            c0 = sorted([s for s in raw_spells if int(s.get("level", 0)) == 0], key=lambda x: x.get("name", ""))
            c1 = sorted([s for s in raw_spells if int(s.get("level", 0)) == 1], key=lambda x: x.get("name", ""))
            magic_initiate_options[feat_name] = {
                "feat_name": feat_name,
                "feat_display": ORIGIN_FEAT_ZH.get(feat_name, feat_name),
                "class_name": mi_cfg["class_name"],
                "default_ability": mi_cfg["default_ability"],
                "default_cantrips": list(mi_cfg["default_cantrips"]),
                "default_spell": mi_cfg["default_spell"],
                "cantrips": [
                    {
                        "name": s.get("name", ""),
                        "level": 0,
                        "school": s.get("school", ""),
                        "casting_time": s.get("castingTime") or s.get("casting_time") or "",
                        "range": s.get("range", ""),
                        "duration": s.get("duration", ""),
                        "concentration": bool(s.get("concentration")),
                        "ritual": bool(s.get("ritual")),
                        "description": s.get("desc") or s.get("description") or "",
                    }
                    for s in c0
                ],
                "level1_spells": [
                    {
                        "name": s.get("name", ""),
                        "level": 1,
                        "school": s.get("school", ""),
                        "casting_time": s.get("castingTime") or s.get("casting_time") or "",
                        "range": s.get("range", ""),
                        "duration": s.get("duration", ""),
                        "concentration": bool(s.get("concentration")),
                        "ritual": bool(s.get("ritual")),
                        "description": s.get("desc") or s.get("description") or "",
                    }
                    for s in c1
                ],
            }
        return {
            "ability_generation": self.data.get("ability_generation", {}),
            "species": species_entries,
            "backgrounds": self.data.get("backgrounds", []),
            "origin_feats": self.data.get("origin_feats", []),
            "magic_initiate_options": magic_initiate_options,
            "classes": classes,
            "equipment_shop_items": get_shop_catalog(),
        }

    # Catalog lookup helpers.
    def get_background(self, name: str) -> Optional[Dict[str, Any]]:
        for background in self.data.get("backgrounds", []):
            if background["name"] == name:
                return background
        return None

    def get_species(self, name: str) -> Optional[Dict[str, Any]]:
        from species_rules import canonical_species_name

        canon = canonical_species_name(name)
        for species in self.data.get("species", []):
            if species["name"] == name or species["name"] == canon:
                return species
        return None

    def get_class_def(self, class_name: str) -> Optional[Dict[str, Any]]:
        for class_def in self.data.get("classes", []):
            if class_def["name"] == class_name or class_def.get("spell_library_key") == class_name:
                return class_def
        return None

    def get_custom_purchase_option(self, class_def: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        options = self.get_starter_options(class_def)
        if not options:
            return None

        gold_only = [
            option
            for option in options
            if not option.get("items") and not option.get("choices")
        ]
        if gold_only:
            return max(gold_only, key=lambda option: int(option.get("gold_gp", 0)))

        return max(options, key=lambda option: int(option.get("gold_gp", 0)))

    def get_custom_purchase_budget_gp(self, class_def: Optional[Dict[str, Any]]) -> int:
        option = self.get_custom_purchase_option(class_def)
        if option:
            return int(option.get("gold_gp", 0))
        if class_def:
            return int(class_def.get("starting_gold_gp", 0))
        return 0

    def get_starter_options(self, class_def: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not class_def:
            return []

        options = class_def.get("starter_equipment_options") or []
        if options:
            return options

        legacy_items = class_def.get("starter_equipment") or []
        if not legacy_items:
            return []

        return [
            {
                "id": "package_a",
                "label": "Package A",
                "description": "Default starter equipment",
                "items": legacy_items,
                "gold_gp": 0,
            }
        ]

    def get_starter_option(self, class_def: Optional[Dict[str, Any]], option_id: str = "") -> Optional[Dict[str, Any]]:
        options = self.get_starter_options(class_def)
        if not options:
            return None

        if option_id:
            for option in options:
                if option.get("id") == option_id:
                    return option

        return options[0]

    def resolve_starter_option_items(
        self,
        option: Optional[Dict[str, Any]],
        starter_choice_ids: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        if not option:
            return []

        resolved_items = list(option.get("items", []))
        selected_ids = starter_choice_ids or {}

        for choice_group in option.get("choices", []):
            selected_option_id = selected_ids.get(choice_group.get("id", ""))
            if not selected_option_id:
                continue
            selected_option = next(
                (choice for choice in choice_group.get("options", []) if choice.get("id") == selected_option_id),
                None,
            )
            if selected_option:
                resolved_items.extend(selected_option.get("items", []))

        return resolved_items

    def resolve_spell_library_key(self, class_name: str) -> str:
        # Normalize localized class keys before trying the requested name.
        class_def = self.get_class_def(class_name)
        library_keys = set(self.library.get_all_classes())
        lookup_keys = [
            class_name,
            class_def.get("spell_library_key") if class_def else "",
            class_def.get("name") if class_def else "",
            class_def.get("id") if class_def else "",
        ]
        for key in lookup_keys:
            if not key:
                continue
            normalized = str(key).strip()
            alias = SPELL_LIBRARY_KEY_ALIASES.get(normalized) or SPELL_LIBRARY_KEY_ALIASES.get(normalized.lower())
            if alias:
                return alias
            if normalized in library_keys:
                return normalized
        return class_name

    def get_ability_modifier(self, character: Character, ability_name: str) -> int:
        attr = ABILITY_ALIAS.get(ability_name, ability_name).lower()
        value = getattr(character.stats, attr, 10)
        return (value - 10) // 2

    @staticmethod
    def normalize_skill_name(skill_name: str) -> str:
        normalized = " ".join(str(skill_name or "").split()).strip()
        return SKILL_ALIASES.get(normalized.casefold(), normalized)

    @staticmethod
    def normalize_save_name(save_name: str) -> str:
        normalized = " ".join(str(save_name or "").split()).strip()
        return ABILITY_ALIAS.get(normalized, ABILITY_ALIAS.get(normalized.casefold(), normalized.casefold()))

    def get_skill_modifier(self, character: Character, skill_name: str) -> int:
        canonical_skill = self.normalize_skill_name(skill_name)
        ability = SKILL_TO_ABILITY.get(canonical_skill, "wisdom")
        modifier = self.get_ability_modifier(character, ability)
        rank = int(character.skill_proficiencies.get(canonical_skill, character.skill_proficiencies.get(skill_name, 0)))
        if rank > 0:
            modifier += proficiency_bonus_for_level(character.level) * rank
        return modifier

    def get_save_modifier(self, character: Character, save_name: str) -> int:
        ability = self.normalize_save_name(save_name)
        modifier = self.get_ability_modifier(character, ability)
        if any(
            bool(is_proficient) and self.normalize_save_name(proficiency_name) == ability
            for proficiency_name, is_proficient in character.save_proficiencies.items()
        ):
            modifier += proficiency_bonus_for_level(character.level)
        return modifier

    def get_spell_save_profile(self, character: Character, spell_name: str) -> Dict[str, Any]:
        from species_rules import resolve_innate_spellcasting_ability

        details = self.library.get_spell_details(spell_name)
        if not details:
            raise ValueError(f"Unknown spell: {spell_name}")
        canonical_name = str(details.get("name") or spell_name).strip()

        class_def = self.get_class_def(character.class_name)
        innate_ab = resolve_innate_spellcasting_ability(character, canonical_name, self.library)
        casting_ability = (
            innate_ab
            or str((class_def or {}).get("spellcasting_ability") or "").strip()
            or str(character.spells.ability or "").strip()
        )
        if not casting_ability:
            raise ValueError(f"{character.name} has no authoritative spellcasting ability")

        known_spells = set(
            self.library.normalize_spell_names(
                list(character.spells.cantrips) + list(character.spells.prepared)
            )
        )
        if canonical_name not in known_spells:
            raise ValueError(f"Spell not known or prepared: {canonical_name}")

        description = " ".join(
            str(details.get(field_name) or "")
            for field_name in ("desc", "description", "higherLevels", "higher_levels")
        )
        save_match = re.search(
            r"(力量|敏捷|体质|智力|感知|魅力)\s*豁免"
            r"|(?:\b)(Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma)\s+saving throw",
            description,
            flags=re.IGNORECASE,
        )
        if not save_match:
            raise ValueError(f"Spell does not define a saving throw: {canonical_name}")

        save_name = self.normalize_save_name(save_match.group(1) or save_match.group(2))
        dc = (
            8
            + proficiency_bonus_for_level(character.level)
            + self.get_ability_modifier(character, casting_ability)
        )
        return {
            "spell_name": canonical_name,
            "save_name": save_name,
            "dc": dc,
            "dc_source": "character_spellcasting",
            "casting_ability": self.normalize_save_name(casting_ability),
        }

    def get_spell_attack_profile(self, character: Character, spell_name: str, slot_level: int = 0) -> Optional[Dict[str, Any]]:
        from species_rules import resolve_innate_spellcasting_ability

        details = self.library.get_spell_details(spell_name) or {}
        description = str(details.get("desc") or details.get("description") or "")
        if not re.search(r"法术攻击|spell attack", description, re.IGNORECASE):
            return None
        canonical_name = str(details.get("name") or spell_name).strip()
        class_def = self.get_class_def(character.class_name) or {}
        innate_ab = resolve_innate_spellcasting_ability(character, canonical_name, self.library)
        ability = str(innate_ab or class_def.get("spellcasting_ability") or character.spells.ability or "")
        if not ability:
            raise ValueError("Character has no authoritative spellcasting ability")
        damage = re.search(r"(\d+)d(\d+)", description, re.IGNORECASE)
        if not damage:
            raise ValueError("Spell attack has no supported damage dice in the rules catalog")
        count, sides = int(damage[1]), int(damage[2])
        spell_level = int(details.get("level") or 0)
        scale = 1 + sum(character.level >= level for level in (5, 11, 17))
        beams = str(details.get("nameEN") or "").casefold() == "eldritch blast"
        attacks = scale if beams else 1
        if spell_level == 0 and not beams:
            count *= scale
        elif spell_level > 0 and slot_level > spell_level:
            higher = str(details.get("higherLevels") or details.get("higher_levels") or "")
            increase = re.search(r"(?:增加|increases? by)\s*(\d+)d(\d+)", higher, re.IGNORECASE)
            if not increase or int(increase[2]) != sides:
                raise ValueError("Upcast attack damage is not supported by the rules catalog")
            count += (slot_level - spell_level) * int(increase[1])
        damage_names = {
            "fire": ("火焰", "fire"), "cold": ("寒冷", "cold"), "force": ("力场", "force"),
            "lightning": ("闪电", "lightning"), "thunder": ("雷鸣", "thunder"),
            "acid": ("强酸", "acid"), "poison": ("毒素", "poison"),
            "necrotic": ("黯蚀", "暗蚀", "坏死", "necrotic"), "radiant": ("光耀", "radiant"),
            "psychic": ("心灵", "psychic"),
        }
        # 先读取伤害骰后紧邻的类型；选择型法术再从目录限定的候选类型中选择。
        damage_tail = description[damage.end():damage.end() + 35].casefold()
        types = [kind for kind, names in damage_names.items() if any(name in damage_tail for name in names)]
        if not types:
            types = [kind for kind, names in damage_names.items() if any(name in description.casefold() for name in names)]
        if not types:
            raise ValueError("Spell attack damage type is missing from the rules catalog")
        return {
            "spell_name": str(details.get("name") or spell_name),
            "attack_bonus": proficiency_bonus_for_level(character.level) + self.get_ability_modifier(character, ability),
            "damage_expression": f"{count}d{sides}", "damage_types": types, "attack_count": attacks,
        }

    def get_point_buy_config(self) -> Dict[str, int]:
        point_buy = self.data.get("ability_generation", {}).get("point_buy", {})
        return {
            "budget": int(point_buy.get("budget", 27)),
            "minimum": int(point_buy.get("minimum", 8)),
            "maximum": int(point_buy.get("maximum", 15)),
        }

    def get_stat_values(self, character: Character) -> Dict[str, int]:
        return {
            "strength": int(character.stats.strength),
            "dexterity": int(character.stats.dexterity),
            "constitution": int(character.stats.constitution),
            "intelligence": int(character.stats.intelligence),
            "wisdom": int(character.stats.wisdom),
            "charisma": int(character.stats.charisma),
        }

    def get_point_buy_spend(self, character: Character) -> Optional[int]:
        total_cost = 0
        for value in self.get_stat_values(character).values():
            if value not in POINT_BUY_COSTS:
                return None
            total_cost += POINT_BUY_COSTS[value]
        return total_cost

    def get_expected_level_one_hp(self, character: Character, class_def: Optional[Dict[str, Any]]) -> int:
        from species_rules import character_has_any_feat, is_species

        if not class_def:
            return max(1, int(character.hp_max or 1))
        hit_die = int(class_def.get("hit_die", 8))
        hp = max(1, hit_die + self.get_ability_modifier(character, "constitution"))
        if is_species(character, "Dwarf"):
            hp += 1
        if character_has_any_feat(character, "Tough"):
            hp += 2
        return hp

    def _resolve_pending_custom_item(self, pending_item: PendingCustomEquipment) -> Optional[InventoryItem]:
        name = str(pending_item.name or "").strip()
        if not name:
            return None

        reserved_cost = int(pending_item.reserved_cost_gp or 0)
        notes: List[str] = ["待 DM 在创建后决定具体属性"]
        if reserved_cost > 0:
            notes.append(f"预留预算 {reserved_cost} gp")
        if str(pending_item.notes or "").strip():
            notes.append(str(pending_item.notes).strip())

        return InventoryItem(
            name=name,
            quantity=max(1, int(pending_item.quantity or 1)),
            type="gear",
            notes="; ".join(notes),
            source="dm_pending",
            tags=["custom_pending"],
        )

    def _build_inventory_item_from_shop_entry(self, item_def: Dict[str, Any], quantity: int) -> InventoryItem:
        bundle_size = max(1, int(item_def.get("bundle_size", 1) or 1))
        inventory_quantity = max(1, int(quantity or 1)) * bundle_size
        return InventoryItem(
            name=item_def["name"],
            quantity=inventory_quantity,
            is_equipped=bool(item_def.get("auto_equip", False)),
            type=item_def.get("type", "misc"),
            notes=item_def.get("notes", ""),
            source="custom_purchase",
            tags=list(item_def.get("tags", [])),
            damage_type=item_def.get("damage_type", ""),
            armor_class_bonus=int(item_def.get("armor_class_bonus", 0) or 0),
            properties=list(item_def.get("properties", [])),
        )

    def _weapon_ability_modifier(self, character: Character, item_data: Dict[str, Any]) -> int:
        properties = set(item_data.get("properties", []) or [])
        strength_mod = self.get_ability_modifier(character, "strength")
        dexterity_mod = self.get_ability_modifier(character, "dexterity")
        if "Finesse" in properties:
            return max(strength_mod, dexterity_mod)
        if "Ranged" in properties:
            return dexterity_mod
        return strength_mod

    def enrich_inventory_item(self, character: Any, item: InventoryItem, *, strict: bool = False) -> InventoryItem:
        enriched, definition = enrich_effect_fields(item, library=self.library, strict=strict)
        if enriched.type == "weapon" and definition.get("damage_die"):
            if isinstance(character, Character) or not item.damage_expression:
                enriched.damage_expression = self._format_damage_expression(
                    definition["damage_die"], self._weapon_ability_modifier(character, definition),
                )
        # 拾取和读取不自动装备护甲，不改变金币、数量、属性或当前动作。
        return enriched

    def character_has_two_weapon_fighting(self, character: Any) -> bool:
        feats = getattr(character, "feats", None) or []
        class_features = getattr(character, "class_features", None) or []
        for raw in [*feats, *class_features]:
            raw_name = raw.get("name") if isinstance(raw, dict) else getattr(raw, "name", raw)
            raw_disp = raw.get("name_display") if isinstance(raw, dict) else getattr(raw, "name_display", "")
            name = str(raw_name or "").strip().casefold()
            disp = str(raw_disp or "").strip()
            if "two-weapon fighting" in name or "two weapon fighting" in name or "双武器战斗" in name or "双武器战斗" in disp:
                return True
        return False

    def character_has_dual_wielder(self, character: Any) -> bool:
        for raw in getattr(character, "feats", None) or []:
            name = str(raw or "").strip().casefold()
            if "dual wielder" in name or "dual-wielder" in name or "双持客" in name:
                return True
        return False

    def character_light_weapon_info(self, character: Character) -> Dict[str, Any]:
        has_weapon_mastery = False
        for feat in getattr(character, "class_features", None) or []:
            fname = str((feat.get("name") if isinstance(feat, dict) else getattr(feat, "name", "")) or "").strip().casefold()
            if "weapon mastery" in fname or "武器精通" in fname:
                has_weapon_mastery = True
        for feat_name in getattr(character, "feats", None) or []:
            fl = str(feat_name or "").strip().casefold()
            if "weapon master" in fl or "武器大师" in fl:
                has_weapon_mastery = True
        light_count = 0
        has_nick = False
        for item in character.inventory:
            qty = int(item.quantity or 0)
            if qty <= 0 or item.type != "weapon":
                continue
            shop_def = get_shop_item_by_name(item.rules_name or item.name) or {}
            props = set(shop_def.get("properties") or item.properties or [])
            if "Light" in props or "轻型" in props:
                light_count += qty
                if "精通词条：迅击" in str(shop_def.get("description") or ""):
                    has_nick = True
        return {
            "light_count": light_count,
            "has_weapon_mastery": has_weapon_mastery,
            "has_nick_dual_wield": bool(has_weapon_mastery and light_count >= 2 and has_nick),
        }

    def recompute_character_ac(self, character: Character) -> int:
        ac = self._calculate_starting_ac(character)
        wearing_body_armor = False
        wielding_shield = False
        shield_bonus = 0
        for item in character.inventory:
            if not (item.is_equipped and item.type == "armor" and int(item.quantity or 0) > 0):
                continue
            cat = get_shop_item_by_name(item.rules_name or item.name) or {}
            kind = cat.get("armor_kind", "")
            if kind == "shield" or item.name.strip().casefold() in {"shield", "盾牌"}:
                wielding_shield = True
                shield_bonus += int(item.armor_class_bonus or cat.get("armor_class_bonus", 2) or 2)
            else:
                wearing_body_armor = True
        dex_mod = self.get_ability_modifier(character, "dexterity")
        has_mam = any(
            str(f or "").strip().casefold() in {"medium armor master", "medium-armor-master", "中甲大师"}
            for f in (character.feats or [])
        )
        if has_mam and dex_mod >= 3:
            for item in character.inventory:
                if item.type == "armor" and item.is_equipped and int(item.quantity or 0) > 0:
                    cat = get_shop_item_by_name(item.rules_name or item.name) or {}
                    if cat.get("armor_kind") == "medium":
                        ac += 1
                        break
        has_defense_style = any(
            str((raw.get("name") if isinstance(raw, dict) else raw) or "").strip().casefold()
            in {"defense", "fighting style: defense", "防御"}
            for raw in [*(character.feats or []), *(character.class_features or [])]
        )
        if wearing_body_armor and has_defense_style:
            ac += 1
        from taxonomy import canonical_class_name

        canon_cls = canonical_class_name(character.class_name)
        if not wearing_body_armor:
            if canon_cls == "Barbarian":
                ac = max(ac, 10 + dex_mod + self.get_ability_modifier(character, "constitution") + shield_bonus)
            elif not wielding_shield:
                if canon_cls == "Monk":
                    ac = max(ac, 10 + dex_mod + self.get_ability_modifier(character, "wisdom"))
                if character.subclass_id in {"draconic-sorcery", "college-of-dance"}:
                    ac = max(ac, 10 + dex_mod + self.get_ability_modifier(character, "charisma"))
        return ac

    def _character_weapon_attack_profile(
        self,
        character: Character,
        item: InventoryItem,
        *,
        offhand_light: bool = False,
    ) -> Dict[str, Any]:
        item = self.enrich_inventory_item(character, item)
        catalog_item = lookup_item_rules(item.rules_name or item.name) or {}
        item_data = {**item.model_dump(mode="python"), **catalog_item}
        ability_modifier = self._weapon_ability_modifier(character, item_data)
        damage_mod = (
            min(0, ability_modifier)
            if (offhand_light and not self.character_has_two_weapon_fighting(character))
            else ability_modifier
        )
        attack_bonus = (
            int(item.attack_bonus)
            if item.attack_bonus is not None
            else ability_modifier + proficiency_bonus_for_level(int(getattr(character, "level", 1) or 1))
        )
        damage_die = str(catalog_item.get("damage_die") or "").strip()
        if not damage_die and item.damage_expression:
            m_die = re.match(r"^(\d+d\d+)", str(item.damage_expression).strip())
            if m_die:
                damage_die = m_die.group(1)
        damage_expression = (
            self._format_damage_expression(damage_die, damage_mod)
            if damage_die
            else str(item.damage_expression or "").strip()
        )
        if not damage_expression:
            raise ValueError(f"Weapon has no authoritative damage expression: {item.name}")
        return {
            "attack_name": item.name,
            "attack_bonus": attack_bonus,
            "damage_die": damage_die,
            "damage_expression": damage_expression,
            "damage_type": str(catalog_item.get("damage_type") or item.damage_type or ""),
            "properties": list(item_data.get("properties") or []),
            "offhand_light": bool(offhand_light),
            "source": "character_sheet",
        }

    def _weapon_profile_signature(self, profile: Dict[str, Any]) -> tuple:
        norm_props = tuple(
            sorted(
                {
                    re.sub(
                        r"\s*[（(].*?[）)]",
                        "",
                        str(self.library.localize_game_terms(prop) or prop),
                    )
                    .strip()
                    .casefold()
                    for prop in (profile.get("properties") or [])
                    if str(prop or "").strip()
                }
            )
        )
        raw_dtype = str(profile.get("damage_type") or "").strip()
        norm_dtype = str(self.library.localize_game_terms(raw_dtype) or raw_dtype).strip().casefold()
        return (
            int(profile.get("attack_bonus") or 0),
            str(profile.get("damage_expression") or "").strip().casefold(),
            norm_dtype,
            norm_props,
        )

    def _match_requested_weapon_profile(
        self,
        profiles: List[Dict[str, Any]],
        requested_attack_bonus: Optional[int],
        requested_damage_expression: str,
    ) -> Optional[Dict[str, Any]]:
        requested_expression = str(requested_damage_expression or "").strip().casefold()
        if requested_attack_bonus is None or not requested_expression:
            return None
        matching_profiles = [
            profile
            for profile in profiles
            if int(profile["attack_bonus"]) == int(requested_attack_bonus)
            and str(profile["damage_expression"]).casefold() == requested_expression
        ]
        if len(matching_profiles) == 1:
            return matching_profiles[0]
        if matching_profiles and len({self._weapon_profile_signature(p) for p in matching_profiles}) == 1:
            return matching_profiles[0]
        return None

    def resolve_character_attack_profile(
        self,
        character: Character,
        attack_name: str = "",
        requested_attack_bonus: Optional[int] = None,
        requested_damage_expression: str = "",
        *,
        offhand_light: bool = False,
    ) -> Dict[str, Any]:
        weapons = [
            enriched
            for item in character.inventory
            if int(item.quantity or 0) > 0
            for enriched in [self.enrich_inventory_item(character, item)]
            if enriched.type == "weapon"
        ]
        if not weapons:
            raise ValueError(f"Character has no weapon attack on the character sheet: {character.name}")

        normalized_name = " ".join(str(attack_name or "").split()).strip().casefold()
        selected: Optional[InventoryItem] = None
        if normalized_name:
            matching = [
                item
                for item in weapons
                if normalized_name
                in {
                    str(item.name or "").strip().casefold(),
                    str(item.rules_name or "").strip().casefold(),
                    str(self.library.localize_game_terms(item.name) or "").strip().casefold(),
                    str(self.library.localize_game_terms(item.rules_name) or "").strip().casefold()
                    if item.rules_name
                    else "",
                }
            ]
            if not matching:
                raise ValueError(f"Weapon attack is not present on the character sheet: {attack_name}")
            if len(matching) == 1:
                selected = matching[0]
            else:
                equipped_matching = [item for item in matching if item.is_equipped]
                pool = equipped_matching if equipped_matching else matching
                if len(pool) == 1:
                    selected = pool[0]
                else:
                    pool_profiles = [
                        self._character_weapon_attack_profile(character, item, offhand_light=offhand_light)
                        for item in pool
                    ]
                    matched_req = self._match_requested_weapon_profile(
                        pool_profiles, requested_attack_bonus, requested_damage_expression
                    )
                    if matched_req is not None:
                        return matched_req
                    if len({self._weapon_profile_signature(prof) for prof in pool_profiles}) == 1:
                        return pool_profiles[0]
                    raise ValueError(f"Weapon attack name is ambiguous on the character sheet: {attack_name}")
        elif len(weapons) == 1:
            selected = weapons[0]
        else:
            profiles = [
                self._character_weapon_attack_profile(character, item, offhand_light=offhand_light)
                for item in weapons
            ]
            matched_req = self._match_requested_weapon_profile(
                profiles, requested_attack_bonus, requested_damage_expression
            )
            if matched_req is not None:
                return matched_req
            equipped = [item for item in weapons if item.is_equipped]
            pool = equipped if equipped else weapons
            if len(pool) == 1:
                selected = pool[0]
            else:
                pool_profiles = [
                    self._character_weapon_attack_profile(character, item, offhand_light=offhand_light)
                    for item in pool
                ]
                if len({self._weapon_profile_signature(prof) for prof in pool_profiles}) == 1:
                    return pool_profiles[0]
                raise ValueError("attack_name is required when a character has multiple available weapon attacks")

        return self._character_weapon_attack_profile(character, selected, offhand_light=offhand_light)

    @staticmethod
    def _solo_level_one_party(state: GameState) -> List[Character]:
        party = [character for character in state.characters.values() if character.hp_max > 0]
        if len(party) == 1 and int(party[0].level or 1) <= 1:
            return party
        return []

    def encounter_participant_advice(self, state: GameState, enemy_names: List[str]) -> List[str]:
        count = len([name for name in enemy_names if str(name or "").strip()])
        if self._solo_level_one_party(state) and count > 1:
            # 难度提醒不能改变已经成立的现场事实，更不能把旁边的敌人从先攻中删去。
            return [f"单名1级角色面对{count}名敌人，行动次数处于劣势。按场景保留全部参战者；可用estimate_encounter_difficulty评估难度，不因人数删除敌人。"]
        return []

    def _format_damage_expression(self, damage_die: str, ability_modifier: int) -> str:
        if ability_modifier > 0:
            return f"{damage_die}+{ability_modifier}"
        if ability_modifier < 0:
            return f"{damage_die}{ability_modifier}"
        return damage_die

    def _canonicalize_inventory(self, character: Character) -> None:
        normalized_inventory: List[InventoryItem] = []
        for item in character.inventory:
            catalog_item = get_shop_item_by_name(item.name)
            if catalog_item:
                if not item.type or item.type == "misc":
                    item.type = catalog_item.get("type", item.type)
                if not item.notes and catalog_item.get("notes"):
                    item.notes = catalog_item["notes"]
                if not item.tags:
                    item.tags = list(catalog_item.get("tags", []))
                if not item.properties:
                    item.properties = list(catalog_item.get("properties", []))

                if item.type == "weapon":
                    item.damage_type = catalog_item.get("damage_type", item.damage_type)
                    damage_die = catalog_item.get("damage_die")
                    if damage_die:
                        item.damage_expression = self._format_damage_expression(
                            damage_die,
                            self._weapon_ability_modifier(character, catalog_item),
                        )
                if item.type == "armor" and int(item.armor_class_bonus or 0) <= 0:
                    item.armor_class_bonus = int(catalog_item.get("armor_class_bonus", 0) or 0)
                if not item.is_equipped and catalog_item.get("auto_equip"):
                    item.is_equipped = True

            normalized_inventory.append(item)

        character.inventory = normalized_inventory

    def _build_unpacked_sub_items(
        self,
        character: Character,
        components: List[tuple[Dict[str, Any], int]],
        *,
        source: str = "",
    ) -> List[InventoryItem]:
        sub_items: List[InventoryItem] = []
        for shop_entry, total_qty in components:
            raw = InventoryItem(
                name=shop_entry["name"],
                quantity=int(total_qty),
                is_equipped=bool(shop_entry.get("auto_equip", False)),
                type=shop_entry.get("type", "gear"),
                notes=shop_entry.get("notes", ""),
                source=source,
                tags=list(shop_entry.get("tags", [])),
                damage_type=shop_entry.get("damage_type", ""),
                armor_class_bonus=int(shop_entry.get("armor_class_bonus", 0) or 0),
                properties=list(shop_entry.get("properties", [])),
            )
            sub_items.append(self.enrich_inventory_item(character, raw))
        return sub_items

    def _can_stack_unpacked_item(
        self,
        character: Character,
        existing: InventoryItem,
        candidate: InventoryItem,
    ) -> bool:
        if int(existing.quantity or 0) <= 0 or existing.type == "currency" or candidate.type == "currency":
            return False
        if bool(existing.is_equipped) != bool(candidate.is_equipped):
            return False
        if str(existing.notes or "").strip() != str(candidate.notes or "").strip():
            return False
        existing_enriched = self.enrich_inventory_item(character, existing)
        candidate_enriched = self.enrich_inventory_item(character, candidate)
        cand_keys = {
            str(candidate_enriched.name or "").strip().casefold(),
            str(candidate_enriched.rules_name or "").strip().casefold(),
            str(self.library.localize_game_terms(candidate_enriched.name) or "").strip().casefold(),
        }
        exist_keys = {
            str(existing_enriched.name or "").strip().casefold(),
            str(existing_enriched.rules_name or "").strip().casefold(),
            str(self.library.localize_game_terms(existing_enriched.name) or "").strip().casefold(),
        }
        cand_keys.discard("")
        exist_keys.discard("")
        if not (cand_keys & exist_keys):
            return False
        for field in (
            "damage_expression",
            "damage_type",
            "healing_expression",
            "effect_description",
            "spell_name",
            "spell_level",
        ):
            if getattr(existing_enriched, field) != getattr(candidate_enriched, field):
                return False
        return True

    def unpack_character_equipment_packs(self, character: Character) -> bool:
        """将角色背包中的冒险套组（type == 'pack' 或套组名称）原地拆散为独立标准物品并合并同类项。"""
        has_pack = any(
            int(item.quantity or 0) > 0
            and expand_equipment_pack(item.rules_name or item.name, item.quantity) is not None
            for item in character.inventory
        )
        if not has_pack:
            return False

        next_inventory: List[InventoryItem] = []
        for entry in character.inventory:
            qty = int(entry.quantity or 0)
            components = (
                expand_equipment_pack(entry.rules_name or entry.name, qty)
                if qty > 0
                else None
            )
            if components:
                for sub_item in self._build_unpacked_sub_items(character, components, source=entry.source or ""):
                    match = next(
                        (prev for prev in next_inventory if self._can_stack_unpacked_item(character, prev, sub_item)),
                        None,
                    )
                    if match is not None:
                        match.quantity += sub_item.quantity
                    else:
                        next_inventory.append(sub_item)
                continue

            if qty > 0:
                match = next(
                    (prev for prev in next_inventory if self._can_stack_unpacked_item(character, prev, entry)),
                    None,
                )
                if match is not None:
                    match.quantity += qty
                    continue
            next_inventory.append(entry)

        character.inventory = next_inventory
        return True

    def unpack_equipment_pack_into_character(
        self,
        character: Character,
        pack_name: str,
        *,
        quantity: int = 1,
        source: str = "",
    ) -> Optional[List[InventoryItem]]:
        """向角色背包添加套组时直接拆散为独立物品并排在钱币之前。"""
        from money import denomination

        components = expand_equipment_pack(pack_name, quantity)
        if not components:
            return None
        sub_items = self._build_unpacked_sub_items(character, components, source=source)
        non_coins: List[InventoryItem] = []
        coin_items: List[InventoryItem] = []
        for existing in character.inventory:
            if existing.type == "currency" or denomination(existing.name):
                coin_items.append(existing)
            else:
                non_coins.append(existing)

        for sub_item in sub_items:
            match = next(
                (prev for prev in non_coins if self._can_stack_unpacked_item(character, prev, sub_item)),
                None,
            )
            if match is not None:
                match.quantity += sub_item.quantity
            else:
                non_coins.append(sub_item.model_copy(deep=True))

        character.inventory = [*non_coins, *coin_items]
        return sub_items

    def _calculate_starting_ac(self, character: Character) -> int:
        dexterity_modifier = self.get_ability_modifier(character, "dexterity")
        shield_bonus = 0
        best_armor_ac: Optional[int] = None

        for item in character.inventory:
            if item.type != "armor" or not item.is_equipped:
                continue

            catalog_item = get_shop_item_by_name(item.name) or {}
            armor_kind = catalog_item.get("armor_kind", "")
            armor_bonus = int(item.armor_class_bonus or catalog_item.get("armor_class_bonus", 0) or 0)

            if armor_kind == "shield":
                shield_bonus += armor_bonus
                continue

            if armor_kind == "heavy":
                armor_ac = 10 + armor_bonus
            elif armor_kind == "medium":
                armor_ac = 10 + armor_bonus + min(2, dexterity_modifier)
            else:
                armor_ac = 10 + armor_bonus + dexterity_modifier

            best_armor_ac = armor_ac if best_armor_ac is None else max(best_armor_ac, armor_ac)

        base_ac = best_armor_ac if best_armor_ac is not None else 10 + dexterity_modifier
        return base_ac + shield_bonus

    def _materialize_builder_equipment(self, character: Character, class_def: Optional[Dict[str, Any]]) -> Dict[str, int]:
        equipment_mode = character.equipment_mode or "starter_package"
        inventory: List[InventoryItem] = []
        spent_gp = 0
        budget_gp = 0

        if equipment_mode == "custom_purchase":
            budget_gp = self.get_custom_purchase_budget_gp(class_def)
            for selection in character.custom_purchase_items:
                shop_item = get_shop_item(selection.item_id)
                if not shop_item:
                    continue
                quantity = max(1, int(selection.quantity or 1))
                spent_gp += int(shop_item.get("cost_gp", 0)) * quantity
                inventory.append(self._build_inventory_item_from_shop_entry(shop_item, quantity))
        else:
            starter_option = self.get_starter_option(class_def, character.starter_option_id)
            if starter_option:
                inventory = [
                    InventoryItem(**item_def)
                    for item_def in self.resolve_starter_option_items(starter_option, character.starter_choice_ids)
                ]
                budget_gp = int(starter_option.get("gold_gp", 0))

        pending_item = self._resolve_pending_custom_item(character.custom_pending_item)
        if pending_item:
            spent_gp += int(character.custom_pending_item.reserved_cost_gp or 0)
            inventory.append(pending_item)

        character.inventory = inventory
        from money import adjust
        remaining_gp = max(0, budget_gp - spent_gp)
        if remaining_gp:
            adjust(character, remaining_gp, 'gp')
        self._canonicalize_inventory(character)
        return {"budget_gp": budget_gp, "spent_gp": spent_gp}

    # Builder validation keeps save data coherent before it is persisted.
    def validate_character(self, character: Character, *, for_creation: bool = False) -> List[str]:
        errors: List[str] = []
        if not str(character.name or "").strip():
            errors.append("Character name is required")

        if character.species and not self.get_species(character.species):
            errors.append(f"Unknown species: {character.species}")

        from species_rules import compute_species_profile, validate_origin_feat_choices, validate_species_choices

        if getattr(character, "species_choices", None):
            errors.extend(
                validate_species_choices(
                    character,
                    character.species_choices,
                    require_complete=False,
                    valid_origin_feats=[f["name"] for f in self.data.get("origin_feats", [])],
                )
            )
        errors.extend(validate_origin_feat_choices(character, library=self.library))
        sp_profile = compute_species_profile(character, library=self.library)
        species_granted_skills = set(sp_profile["granted_skills"])
        species_granted_cantrips = set(sp_profile["granted_cantrips"])
        species_granted_spells = set(sp_profile["granted_spells"])

        background = self.get_background(character.background_name) if character.background_name else None
        if character.background_name and not background:
            errors.append(f"Unknown background: {character.background_name}")

        if background and character.origin_feat and background.get("origin_feat") != character.origin_feat:
            errors.append(
                f"Background {character.background_name} expects origin feat {background['origin_feat']}, got {character.origin_feat}"
            )

        class_def = self.get_class_def(character.class_name)
        if not class_def:
            errors.append(f"Unknown class: {character.class_name}")

        # 基础属性用于购点/掷骰验收；升级后的属性不能再按1级预算计算。
        ability_character = character.model_copy(update={"stats": character.base_stats}) if character.base_stats else character
        stat_values = self.get_stat_values(ability_character)
        generation_method = str(character.ability_generation_method or "point_buy").strip().lower()
        if generation_method == "point_buy":
            point_buy = self.get_point_buy_config()
            for stat_name, stat_value in stat_values.items():
                if stat_value < point_buy["minimum"] or stat_value > point_buy["maximum"]:
                    errors.append(
                        f"Ability score {stat_name}={stat_value} is outside the supported range "
                        f"{point_buy['minimum']}-{point_buy['maximum']}"
                    )
            point_buy_spend = self.get_point_buy_spend(ability_character)
            if point_buy_spend is None:
                errors.append("Ability scores do not match the configured point-buy table")
            elif point_buy_spend > point_buy["budget"]:
                errors.append(f"Ability score spend {point_buy_spend} exceeds the point-buy budget {point_buy['budget']}")
        elif generation_method == "standard_array":
            standard_array = sorted(
                int(value)
                for value in self.data.get("ability_generation", {}).get("standard_array", [])
            )
            if sorted(stat_values.values()) != standard_array:
                errors.append("Ability scores do not match the configured standard array")
            if character.ability_rolls:
                errors.append("Standard-array characters must not include rolled ability records")
        elif generation_method == "rolled":
            roll_errors: List[str] = []
            if len(character.ability_rolls) != 6:
                roll_errors.append("Rolled ability generation requires exactly six recorded rolls")
            else:
                roll_totals: List[int] = []
                for index, roll in enumerate(character.ability_rolls, start=1):
                    dice = [int(value) for value in roll.dice]
                    if len(dice) != 4 or any(value < 1 or value > 6 for value in dice):
                        roll_errors.append(f"Ability roll {index} must contain four d6 results")
                        continue
                    dropped_index = int(roll.dropped_index)
                    if dropped_index < 0 or dropped_index >= len(dice) or dice[dropped_index] != min(dice):
                        roll_errors.append(f"Ability roll {index} must drop one of its lowest dice")
                        continue
                    expected_total = sum(dice) - min(dice)
                    if int(roll.total) != expected_total:
                        roll_errors.append(f"Ability roll {index} total does not match its dice")
                        continue
                    roll_totals.append(expected_total)
                if not roll_errors and sorted(roll_totals) != sorted(stat_values.values()):
                    roll_errors.append("Assigned ability scores do not match the recorded rolled pool")
            errors.extend(roll_errors)
        else:
            errors.append(f"Unsupported ability generation method: {character.ability_generation_method}")

        allowed_skills = set(background.get("skill_proficiencies", [])) if background else set()
        allowed_skills.update(species_granted_skills)
        if class_def:
            allowed_skills.update(class_def.get("skill_choices", []))
        for skill in character.skill_proficiencies:
            if skill not in SKILL_TO_ABILITY:
                errors.append(f"Unknown skill: {skill}")
            elif allowed_skills and skill not in allowed_skills:
                errors.append(f"Skill {skill} is not available for class/background selection")

        if class_def:
            background_skills = set(background.get("skill_proficiencies", [])) if background else set()
            class_selected_skills = [
                skill
                for skill, rank in character.skill_proficiencies.items()
                if int(rank) > 0
                and skill in class_def.get("skill_choices", [])
                and skill not in background_skills
                and skill not in species_granted_skills
            ]
            skill_target = int(class_def.get("skills_to_choose", 0))
            if len(class_selected_skills) > skill_target:
                errors.append(
                    f"Selected {len(class_selected_skills)} class skills but only {class_def.get('skills_to_choose', 0)} are allowed"
                )
            elif (character.level == 1 or for_creation) and len(class_selected_skills) != skill_target:
                errors.append(
                    f"Selected {len(class_selected_skills)} class skills but level 1 requires exactly {skill_target}"
                )

            if character.level == 1:
                expected_hp = self.get_expected_level_one_hp(character, class_def)
                if int(character.hp_max) != expected_hp or int(character.hp_current) != expected_hp:
                    errors.append(
                        f"Level 1 HP must equal {expected_hp} for {character.class_name} with the chosen Constitution"
                    )

            equipment_mode = character.equipment_mode or "starter_package"
            if equipment_mode not in {"starter_package", "custom_purchase"}:
                errors.append(f"Unknown equipment mode: {equipment_mode}")

            starter_options = self.get_starter_options(class_def)
            if equipment_mode == "starter_package":
                if starter_options and character.starter_option_id:
                    if not any(option.get("id") == character.starter_option_id for option in starter_options):
                        errors.append(f"Unknown starter equipment option: {character.starter_option_id}")
                starter_option = self.get_starter_option(class_def, character.starter_option_id)
                if starter_option:
                    for choice_group in starter_option.get("choices", []):
                        group_id = choice_group.get("id", "")
                        selected_choice_id = character.starter_choice_ids.get(group_id, "")
                        if not selected_choice_id:
                            errors.append(f"Missing starter equipment choice: {group_id}")
                            continue
                        if not any(option.get("id") == selected_choice_id for option in choice_group.get("options", [])):
                            errors.append(f"Unknown starter equipment choice for {group_id}: {selected_choice_id}")
                if character.custom_purchase_items:
                    errors.append("Custom purchase items require custom_purchase equipment mode")
                pending_name = str(character.custom_pending_item.name or "").strip()
                pending_cost = int(character.custom_pending_item.reserved_cost_gp or 0)
                starter_gold = int(starter_option.get("gold_gp", 0)) if starter_option else 0
                if pending_name and pending_cost > starter_gold:
                    errors.append(
                        f"Custom pending equipment reserved cost {pending_cost} exceeds remaining starter gold {starter_gold}"
                    )
            elif equipment_mode == "custom_purchase":
                custom_budget = self.get_custom_purchase_budget_gp(class_def)
                if custom_budget <= 0:
                    errors.append(f"No custom purchase budget is configured for class {character.class_name}")

                total_spent = 0
                for selection in character.custom_purchase_items:
                    if int(selection.quantity or 0) <= 0:
                        errors.append(f"Custom purchase item {selection.item_id} must have a positive quantity")
                        continue
                    shop_item = get_shop_item(selection.item_id)
                    if not shop_item:
                        errors.append(f"Unknown custom purchase item: {selection.item_id}")
                        continue
                    total_spent += int(shop_item.get("cost_gp", 0)) * int(selection.quantity)

                pending_name = str(character.custom_pending_item.name or "").strip()
                pending_cost = int(character.custom_pending_item.reserved_cost_gp or 0)
                if pending_name:
                    total_spent += pending_cost
                if total_spent > custom_budget:
                    errors.append(f"Custom purchase spend {total_spent} exceeds budget {custom_budget}")

            pending_name = str(character.custom_pending_item.name or "").strip()
            pending_quantity = int(character.custom_pending_item.quantity or 0)
            pending_cost = int(character.custom_pending_item.reserved_cost_gp or 0)
            pending_notes = str(character.custom_pending_item.notes or "").strip()
            if pending_name:
                if pending_quantity <= 0:
                    errors.append("Custom pending equipment must have a positive quantity")
                if pending_cost < 0:
                    errors.append("Custom pending equipment reserved cost cannot be negative")
            elif pending_quantity not in (0, 1) or pending_cost != 0 or pending_notes:
                errors.append("Custom pending equipment must include a name before it can be saved")

        for prepared_spell in character.spells.prepared:
            details = self.library.get_spell_details(prepared_spell)
            if not details:
                errors.append(f"Unknown prepared spell: {prepared_spell}")
            elif int(details.get("level", 0)) == 0:
                errors.append(f"Cantrip cannot be submitted as a prepared spell: {prepared_spell}")

        for cantrip_name in character.spells.cantrips:
            details = self.library.get_spell_details(cantrip_name)
            if not details:
                errors.append(f"Unknown cantrip: {cantrip_name}")
            elif int(details.get("level", 0)) != 0:
                errors.append(f"Cantrip list contains a non-cantrip spell: {cantrip_name}")

        if class_def and class_def.get("spellcasting_ability") and character.level == 1:
            norm_cantrips = self.library.normalize_spell_names(character.spells.cantrips)
            norm_prepared = self.library.normalize_spell_names(character.spells.prepared)
            class_only_cantrips = [c for c in norm_cantrips if c not in species_granted_cantrips]
            class_only_prepared = [s for s in norm_prepared if s not in species_granted_spells]
            starting_cantrip_count = int(class_def.get("starting_cantrips", 0)) if character.level == 1 else 0
            if character.level == 1 and starting_cantrip_count >= 0 and (
                (starting_cantrip_count > 0 and len(class_only_cantrips) != starting_cantrip_count)
                or (starting_cantrip_count == 0 and len(class_only_cantrips) > 0)
            ):
                errors.append(
                    f"Cantrip count {len(class_only_cantrips)} must equal level 1 requirement {starting_cantrip_count}"
                )
            if class_def.get("spellcasting_mode") == "prepared":
                prepared_limit = int(class_def.get("starting_prepared_spells", 0)) if character.level == 1 else 0
                if character.level == 1 and prepared_limit > 0 and len(class_only_prepared) != prepared_limit:
                    errors.append(
                        f"Prepared spell count {len(class_only_prepared)} must equal level 1 requirement {prepared_limit}"
                    )
                if prepared_limit <= 0:
                    prepared_limit = max(1, self.get_ability_modifier(character, character.spells.ability) + character.level)
                if len(class_only_prepared) > prepared_limit:
                    errors.append(
                        f"Prepared spell count {len(class_only_prepared)} exceeds limit {prepared_limit}"
                    )

        for skill, rank in character.skill_proficiencies.items():
            if int(rank) not in (0, 1, 2):
                errors.append(f"Invalid proficiency rank for skill {skill}: {rank}")

        if for_creation and class_def:
            from level_creation import validate as validate_level
            try:
                errors.extend(validate_level(self, character))
            except ValueError as exc:
                errors.append(str(exc))
        return errors

    def apply_builder_defaults(self, character: Character) -> Character:
        # 此入口只用于创建/构筑；不能用于重置运行中的受伤角色。
        from level_creation import apply as apply_level
        from species_rules import apply_species_to_character, character_has_any_feat

        background = self.get_background(character.background_name) if character.background_name else None
        class_def = self.get_class_def(character.class_name) if character.class_name else None

        if background and not character.origin_feat:
            character.origin_feat = background["origin_feat"]

        level_profile = apply_level(self, character) if class_def else None

        if background:
            merged_skills = dict(character.skill_proficiencies)
            for skill_name in background.get("skill_proficiencies", []):
                merged_skills.setdefault(skill_name, 1)
            character.skill_proficiencies = merged_skills

        if class_def and not character.save_proficiencies:
            character.save_proficiencies = {save_name: True for save_name in class_def.get("save_proficiencies", [])}

        if class_def and class_def.get("spellcasting_ability"):
            character.spells.ability = class_def["spellcasting_ability"]
            character.spells.casting_mode = class_def.get("spellcasting_mode", "prepared")

        # 可用性检查不能修改角色；失败工具和只读规则校验都会调用这里。

        starter_option = self.get_starter_option(class_def, character.starter_option_id)
        if starter_option and not character.starter_option_id:
            character.starter_option_id = starter_option.get("id", "")

        if class_def:
            self._materialize_builder_equipment(character, class_def)
        elif starter_option and not character.inventory:
            resolved_items = self.resolve_starter_option_items(starter_option, character.starter_choice_ids)
            character.inventory = [InventoryItem(**item_def) for item_def in resolved_items]
            self._canonicalize_inventory(character)

        from money import adjust, balance_cp
        if not class_def and starter_option and balance_cp(character) <= 0:
            starting_gp = int(starter_option.get("gold_gp", 0))
            if starting_gp:
                adjust(character, starting_gp, 'gp')

        if class_def and not character.spells.slots and class_def.get("starting_spell_slots"):
            character.spells.slots = {
                level: SpellSlot(total=slot_total, used=0)
                for level, slot_total in class_def["starting_spell_slots"].items()
            }


        if class_def:
            from taxonomy import canonical_class_name

            canon_cls = canonical_class_name(character.class_name)
            wearing_body_armor = False
            wearing_heavy_armor = False
            wielding_shield = False
            for item in character.inventory:
                if not (item.is_equipped and item.type == "armor" and int(item.quantity or 0) > 0):
                    continue
                catalog_item = get_shop_item_by_name(item.rules_name or item.name) or {}
                armor_kind = catalog_item.get("armor_kind", "")
                if armor_kind == "shield" or item.name.strip().casefold() in {"shield", "盾牌"}:
                    wielding_shield = True
                else:
                    wearing_body_armor = True
                    if armor_kind == "heavy":
                        wearing_heavy_armor = True
            if canon_cls == "Barbarian" and character.level >= 5 and not wearing_heavy_armor:
                base_speed = int((self.get_species(character.species) or {}).get("speed") or character.speed or 30)
                character.speed = max(character.speed, base_speed + 10)
            elif level_profile and canon_cls == "Monk" and not wearing_body_armor and not wielding_shield:
                character.speed = 30 + int(level_profile["metrics"].get("Unarmored Movement", 0) or 0)

        if character.level > 1:
            for skill in character.expertise_skills:
                if character.skill_proficiencies.get(skill):
                    character.skill_proficiencies[skill] = 2
        if class_def or character.level > 1:
            character.ac = self.recompute_character_ac(character)
        apply_species_to_character(
            character,
            library=self.library,
            preserve_spent_resources=False,
            previous_extra_origin_feat="__builder_init__",
        )
        pb = proficiency_bonus_for_level(character.level)
        character.initiative_bonus = self.get_ability_modifier(character, "dexterity") + (
            pb if character_has_any_feat(character, "Alert") else 0
        )
        return character

    def can_cast_spell(
        self,
        character: Character,
        spell_name: str,
        slot_level: Optional[int] = None,
    ) -> Dict[str, Any]:
        # Spell legality is resolved locally so the DM never fabricates slot usage.
        character.spells.cantrips = self.library.normalize_spell_names(character.spells.cantrips)
        character.spells.prepared = self.library.normalize_spell_names(character.spells.prepared)

        details = self.library.get_spell_details(spell_name)
        if not details:
            return {"ok": False, "error": f"Unknown spell: {spell_name}"}

        canonical_name = str(details.get("name") or spell_name).strip()
        spell_level = int(details.get("level", 0))
        if spell_level == 0:
            if canonical_name not in self.library.normalize_spell_names(character.spells.cantrips):
                return {"ok": False, "error": f"Cantrip not known: {canonical_name}"}
            return {"ok": True, "spell": details, "spell_name": canonical_name, "resolved_slot_level": 0}

        if canonical_name not in self.library.normalize_spell_names(character.spells.prepared):
            return {"ok": False, "error": f"Spell not prepared or known: {canonical_name}"}

        from species_rules import find_free_species_spell_resource

        free_res_key = find_free_species_spell_resource(character, canonical_name, self.library)
        if free_res_key and (slot_level is None or int(slot_level) in (0, spell_level)):
            return {
                "ok": True,
                "spell": details,
                "spell_name": canonical_name,
                "resolved_slot_level": 0,
                "effective_cast_level": spell_level,
                "free_cast_resource": free_res_key,
            }

        resolved_slot = spell_level if slot_level is None else int(slot_level)
        if resolved_slot < spell_level:
            return {"ok": False, "error": f"Slot level {resolved_slot} is too low for {canonical_name}"}

        slot_state = character.spells.slots.get(str(resolved_slot))
        if not slot_state or slot_state.total - slot_state.used <= 0:
            if free_res_key and resolved_slot == spell_level:
                return {
                    "ok": True,
                    "spell": details,
                    "spell_name": canonical_name,
                    "resolved_slot_level": 0,
                    "effective_cast_level": spell_level,
                    "free_cast_resource": free_res_key,
                }
            return {"ok": False, "error": f"No available spell slot at level {resolved_slot}"}

        return {"ok": True, "spell": details, "spell_name": canonical_name, "resolved_slot_level": resolved_slot}

    @staticmethod
    def spell_action_cost(spell_details: Dict[str, Any]) -> str:
        casting_time = str(spell_details.get("castingTime") or spell_details.get("casting_time") or "").casefold()
        if "附赠" in casting_time or "bonus" in casting_time:
            return "bonus_action"
        if "反应" in casting_time or "reaction" in casting_time:
            return "reaction"
        return "action"

    def consume_spell_slot(self, character: Character, slot_level: int) -> None:
        if slot_level <= 0:
            return
        slot = character.spells.slots.get(str(slot_level))
        if slot:
            slot.used += 1


def unpack_game_equipment_packs(state: GameState) -> bool:
    """确保游戏存档中所有正式队员的冒险套组均已拆散为独立可结算物品。"""
    catalog = RuleCatalog()
    changed = False
    for character in state.characters.values():
        if catalog.unpack_character_equipment_packs(character):
            changed = True
    return changed
