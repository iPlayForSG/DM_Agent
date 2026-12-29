"""Core state mutation layer for encounters, damage, rewards, and campaign progress."""

import random
import re
from typing import Any, Dict, List, Optional, Tuple

from models import (
    ChapterRecord,
    Character,
    Combatant,
    EvidenceRecord,
    EncounterState,
    GameState,
    InventoryItem,
    MonsterTemplate,
    SearchRecord,
    random_id,
    stable_id,
)
from library import Library
from rules_catalog import ABILITY_ALIAS, SKILL_TO_ABILITY, proficiency_bonus_for_level
from roll_capture import dice_context, record_roll, annotate_last_roll


class DiceRoller:
    VALID_ROLL_MODES = {"normal", "advantage", "disadvantage"}

    @staticmethod
    def roll(expression: str) -> Tuple[int, str]:
        expression = expression.lower().replace(" ", "")
        match = re.fullmatch(r"(\d+)d(\d+)([\+\-]\d+)?", expression)
        if not match:
            try:
                value = int(expression)
                if abs(value) > 100000:
                    raise ValueError("Fixed dice result is outside the supported range")
                return value, str(value)
            except ValueError:
                return 0, "Invalid Dice"

        count = int(match.group(1))
        sides = int(match.group(2))
        modifier = int(match.group(3)) if match.group(3) else 0

        if count < 1 or count > 100:
            raise ValueError("Dice count must be between 1 and 100")
        if sides < 1 or sides > 1000:
            raise ValueError("Dice sides must be between 1 and 1000")
        if abs(modifier) > 100000:
            raise ValueError("Dice modifier is outside the supported range")

        from d20_bonuses import draw
        rolls, record_id = draw(count, sides)
        total = sum(rolls) + modifier

        detail = f"[{'+'.join(map(str, rolls))}]"
        if modifier:
            detail += f"{modifier:+d}"
        record_roll(record_id=record_id, expression=expression, dice=rolls, kept=rolls, modifier=modifier, total=total, detail=detail)
        return total, detail

    @staticmethod
    def roll_d20(modifier: int = 0, roll_mode: str = "normal") -> Tuple[int, int, str]:
        normalized_mode = str(roll_mode or "normal").strip().casefold()
        if normalized_mode not in DiceRoller.VALID_ROLL_MODES:
            raise ValueError(f"Unsupported d20 roll mode: {roll_mode}")
        from d20_bonuses import draw
        rolls, record_id = draw(2 if normalized_mode != "normal" else 1, 20)
        natural = (
            max(rolls)
            if normalized_mode == "advantage"
            else min(rolls)
            if normalized_mode == "disadvantage"
            else rolls[0]
        )
        total = natural + modifier
        detail = f"[{','.join(map(str, rolls))}]"
        if normalized_mode != "normal":
            detail += f" -> [{natural}]"
        if modifier:
            detail += f"{modifier:+d}"
        record_roll(record_id=record_id, expression=f"{len(rolls)}d20" + (f"{modifier:+d}" if modifier else ""),
                    dice=rolls, kept=[natural], modifier=modifier, total=total, detail=detail, roll_mode=normalized_mode)
        return natural, total, detail


class GameLogic:
    _library = Library()
    FEATURE_DEFINITIONS: Dict[str, Dict[str, Any]] = {
        "second wind": {
            "name": "Second Wind",
            "action_cost": "bonus_action",
            "resource_name": "Second Wind",
            "resource_cost": 1,
        },
        "二次呼吸": {
            "name": "Second Wind",
            "action_cost": "bonus_action",
            "resource_name": "Second Wind",
            "resource_cost": 1,
        },
        "wild shape": {
            "name": "Wild Shape",
            "action_cost": "bonus_action",
            "resource_name": "Wild Shape",
            "resource_cost": 1,
        },
        "野性变身": {
            "name": "Wild Shape",
            "action_cost": "bonus_action",
            "resource_name": "Wild Shape",
            "resource_cost": 1,
        },
        "action surge": {
            "name": "Action Surge",
            "action_cost": "free",
            "resource_name": "Action Surge",
            "resource_cost": 1,
        },
        "动作激涌": {
            "name": "Action Surge",
            "action_cost": "free",
            "resource_name": "Action Surge",
            "resource_cost": 1,
        },
    }

    def __init__(self, state: GameState):
        self.state = state
        self.effect_events: List[Dict[str, Any]] = []

    # Patch helpers keep HTTP/API deltas shallow while the in-memory state stays authoritative.
    @staticmethod
    def _merge_patches(*patches: Dict[str, Any]) -> Dict[str, Any]:
        merged: Dict[str, Any] = {}
        for patch in patches:
            for key, value in (patch or {}).items():
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = GameLogic._merge_patches(merged[key], value)
                else:
                    merged[key] = value
        return merged

    @staticmethod
    def _normalize_defeat_state(defeat_state: str) -> str:
        normalized = (defeat_state or "active").strip().lower()
        allowed = {"active", "unconscious", "captured", "dead"}
        if normalized not in allowed:
            raise ValueError(f"Unsupported defeat state: {defeat_state}")
        return normalized

    @staticmethod
    def _defeat_statuses() -> List[str]:
        return ["Unconscious", "Captured", "Dead"]

    @classmethod
    def _status_for_defeat_state(cls, defeat_state: str) -> str:
        mapping = {
            "unconscious": "Unconscious",
            "captured": "Captured",
            "dead": "Dead",
        }
        return mapping.get(cls._normalize_defeat_state(defeat_state), "")

    def _apply_defeat_state(self, target: Any, defeat_state: str) -> None:
        normalized = self._normalize_defeat_state(defeat_state)
        target.defeat_state = normalized
        active_statuses = [status for status in target.status_effects if status not in self._defeat_statuses()]
        marker = self._status_for_defeat_state(normalized)
        if marker:
            active_statuses.append(marker)
        target.status_effects = active_statuses

    def _default_zero_hp_state(self, identifier: str) -> str:
        character = self.get_character(identifier)
        if character:
            return "unconscious"
        combatant = self.get_combatant(identifier)
        if combatant and combatant.linked_character_id:
            return "unconscious"
        return "dead"

    def _concentration_character(self, identifier: str) -> Optional[Character]:
        character = self.get_character(identifier)
        if character:
            return character
        combatant = self.get_combatant(identifier)
        if combatant and combatant.linked_character_id:
            return self.state.characters.get(combatant.linked_character_id)
        return None

    @staticmethod
    def _concentration_dc(damage_amount: int) -> int:
        return min(30, max(10, int(damage_amount) // 2))

    @staticmethod
    def _ability_modifier_from_stats(stats: Any, ability_name: str) -> int:
        attr = ABILITY_ALIAS.get(ability_name, ability_name).lower()
        return (getattr(stats, attr, 10) - 10) // 2

    @classmethod
    def _character_skill_modifiers(cls, character: Character) -> Dict[str, int]:
        proficiency = proficiency_bonus_for_level(character.level)
        modifiers: Dict[str, int] = {}
        for skill_name, rank in character.skill_proficiencies.items():
            rank_value = int(rank)
            if rank_value <= 0:
                continue
            ability = SKILL_TO_ABILITY.get(skill_name, "wisdom")
            modifiers[skill_name] = cls._ability_modifier_from_stats(character.stats, ability) + proficiency * rank_value
        return modifiers

    @classmethod
    def _character_save_modifiers(cls, character: Character) -> Dict[str, int]:
        proficiency = proficiency_bonus_for_level(character.level)
        modifiers: Dict[str, int] = {}
        for save_name, is_proficient in character.save_proficiencies.items():
            if not is_proficient:
                continue
            ability = ABILITY_ALIAS.get(save_name, save_name).lower()
            modifiers[ability] = cls._ability_modifier_from_stats(character.stats, ability) + proficiency
        return modifiers

    @classmethod
    def _character_save_modifier(cls, character: Character, save_name: str) -> int:
        ability = ABILITY_ALIAS.get(save_name, save_name).lower()
        modifier = cls._ability_modifier_from_stats(character.stats, ability)
        proficient = any(
            bool(value) and ABILITY_ALIAS.get(str(key), str(key)).lower() == ability
            for key, value in character.save_proficiencies.items()
        )
        if proficient:
            modifier += proficiency_bonus_for_level(character.level)
        return modifier

    def resolve_concentration_after_damage(self, identifier: str, damage_amount: int) -> Optional[Dict[str, Any]]:
        if damage_amount <= 0:
            return None

        character = self._concentration_character(identifier)
        if not character or not character.concentration_spell:
            return None

        previous_spell = character.concentration_spell
        previous_level = character.concentration_spell_level
        dc = self._concentration_dc(damage_amount)
        save_result: Optional[Dict[str, Any]] = None
        reason = "damage"
        broken = character.defeat_state != "active" or character.hp_current <= 0 or self.is_incapacitated(character)

        if broken:
            reason = "incapacitated_or_defeated"
        else:
            modifier = self._character_save_modifier(character, "constitution")
            with dice_context(reason=f"维持 {previous_spell} 专注，受到 {damage_amount} 点伤害"):
                save_result = self.roll_saving_throw(
                    target_ref=character.character_id, save_name="constitution", modifier=modifier, dc=dc,
                )
            broken = not bool(save_result["success"])
            reason = "failed_save" if broken else "successful_save"

        patch: Dict[str, Any] = {}
        if broken:
            character.concentration_spell = ""
            character.concentration_spell_level = 0
            patch = {
                "characters": {
                    character.character_id: {
                        "concentration_spell": character.concentration_spell,
                        "concentration_spell_level": character.concentration_spell_level,
                    }
                }
            }

        return {
            "character_id": character.character_id,
            "character_name": character.name,
            "damage_amount": int(damage_amount),
            "dc": dc,
            "previous_spell": previous_spell,
            "previous_spell_level": previous_level,
            "current_spell": character.concentration_spell,
            "broken": broken,
            "reason": reason,
            "save": save_result,
            "patch": self._route_actor_patch(patch),
        }

    def _resolve_evidence_ref(
        self,
        evidence_ref: str,
        holder_character_id: str = "",
        location: str = "",
    ) -> str:
        normalized = (evidence_ref or "").strip()
        if not normalized:
            return ""

        normalized_lower = normalized.lower()
        expected_id = stable_id("evi", normalized)
        for record in self.state.evidence_records:
            if record.evidence_id == normalized:
                return record.evidence_id
            if record.evidence_id == expected_id:
                return record.evidence_id
            if record.title == normalized:
                return record.evidence_id
            if record.title.lower() == normalized_lower:
                return record.evidence_id

        matching_records = self.state.evidence_records
        if holder_character_id:
            matching_records = [
                record for record in matching_records if record.holder_character_id == holder_character_id
            ] or matching_records
        if location:
            location_lower = location.lower()
            matching_records = [
                record
                for record in matching_records
                if record.location.lower() == location_lower or record.source_ref.lower() == location_lower
            ] or matching_records
        if len(matching_records) == 1:
            return matching_records[0].evidence_id
        return normalized

    def _start_turn_order_if_ready(self) -> bool:
        encounter = self.state.encounter
        if not encounter or encounter.turn_order_started:
            return False
        if not encounter.initiative_order:
            return False
        for combatant_id in encounter.initiative_order:
            combatant = encounter.combatants.get(combatant_id)
            if not combatant or combatant.initiative is None:
                return False
        eligible = [
            combatant_id
            for combatant_id in encounter.initiative_order
            if self._combatant_can_take_turn(encounter.combatants.get(combatant_id))
        ]
        encounter.current_combatant_id = eligible[0] if eligible else None
        encounter.turn_order_started = True
        self._reset_turn_action_state(encounter)
        if encounter.current_combatant_id:
            self._maybe_grant_champion_heroic_warrior(encounter.combatants.get(encounter.current_combatant_id))
        return True

    @staticmethod
    def _condition_set(actor: Any) -> set[str]:
        if not actor:
            return set()
        aliases = {
            "中毒": "poisoned", "恐慌": "frightened", "目盲": "blinded",
            "倒地": "prone", "束缚": "restrained", "麻痹": "paralyzed",
            "震慑": "stunned", "昏迷": "unconscious", "昏迷不醒": "unconscious",
            "石化": "petrified", "失能": "incapacitated", "隐形": "invisible",
        }
        result: set[str] = set()
        for raw in getattr(actor, "status_effects", []) or []:
            key = str(raw or "").strip().casefold()
            if key:
                result.add(aliases.get(key, key))
        return result

    @staticmethod
    def exhaustion_penalty(actor: Any) -> int:
        level = int(getattr(actor, "exhaustion_level", 0) or 0)
        return -2 * max(0, min(level, 6))

    def set_exhaustion(self, identifier: str, level: int, reason: str = "") -> Optional[Dict[str, Any]]:
        clamped = max(0, min(6, int(level)))
        character = self.get_character(identifier)
        if character:
            previous = int(character.exhaustion_level or 0)
            character.exhaustion_level = clamped
            if clamped >= 6:
                character.hp_current = 0
                self._apply_defeat_state(character, "dead")
                character.concentration_spell = ""
                character.concentration_spell_level = 0
            combatant = self._sync_combatant_from_character(character)
            patch: Dict[str, Any] = {
                "characters": {
                    character.character_id: {
                        "exhaustion_level": character.exhaustion_level,
                        "defeat_state": character.defeat_state,
                        "status_effects": list(character.status_effects),
                        "concentration_spell": character.concentration_spell,
                    }
                }
            }
            if combatant:
                patch["encounter"] = {
                    "combatants": {
                        combatant.combatant_id: {
                            "exhaustion_level": combatant.exhaustion_level,
                            "defeat_state": combatant.defeat_state,
                            "status_effects": list(combatant.status_effects),
                        }
                    }
                }
            return {
                "target_name": character.name,
                "target_id": character.character_id,
                "previous_level": previous,
                "exhaustion_level": clamped,
                "defeat_state": character.defeat_state,
                "reason": reason,
                "patch": self._route_actor_patch(patch),
            }

        combatant = self.get_combatant(identifier)
        if not combatant:
            return None
        previous = int(combatant.exhaustion_level or 0)
        combatant.exhaustion_level = clamped
        if clamped >= 6:
            combatant.hp_current = 0
            self._apply_defeat_state(combatant, "dead")
        linked = self._sync_character_from_combatant(combatant)
        patch = {
            "encounter": {
                "combatants": {
                    combatant.combatant_id: {
                        "exhaustion_level": combatant.exhaustion_level,
                        "defeat_state": combatant.defeat_state,
                        "status_effects": list(combatant.status_effects),
                    }
                }
            }
        }
        if linked:
            patch["characters"] = {
                linked.character_id: {
                    "exhaustion_level": linked.exhaustion_level,
                    "defeat_state": linked.defeat_state,
                    "status_effects": list(linked.status_effects),
                }
            }
        return {
            "target_name": combatant.name,
            "target_id": combatant.combatant_id,
            "previous_level": previous,
            "exhaustion_level": clamped,
            "defeat_state": combatant.defeat_state,
            "reason": reason,
            "patch": self._route_actor_patch(patch),
        }

    def roll_death_save(self, character_ref: str, roll_mode: str = "normal") -> Dict[str, Any]:
        character = self.get_character(character_ref)
        if not character:
            raise ValueError(f"Character not found for death save: {character_ref}")
        if character.defeat_state == "dead":
            raise ValueError(f"{character.name} 已死亡，无法进行死亡豁免。")
        if character.hp_current > 0 or character.defeat_state != "unconscious":
            raise ValueError(f"{character.name} 当前未处于 0 HP 昏迷濒死状态，无需死亡豁免。")
        if character.is_stable:
            raise ValueError(f"{character.name} 伤势已经稳定，无需继续掷死亡豁免。")

        penalty = self.exhaustion_penalty(character)
        with dice_context(kind="save", actor=character.name, label="死亡豁免", dc=10):
            natural, total, detail = DiceRoller.roll_d20(penalty, roll_mode=roll_mode)
        from species_rules import maybe_halfling_luck_reroll
        natural, total, detail, _ = maybe_halfling_luck_reroll(
            character,
            natural,
            total,
            detail,
            penalty,
            roll_mode,
            actor_name=character.name,
            label="死亡豁免",
            dc=10,
        )

        outcome = "failure"
        if natural == 20:
            character.hp_current = 1
            character.death_save_successes = 0
            character.death_save_failures = 0
            character.is_stable = False
            self._apply_defeat_state(character, "active")
            outcome = "critical_recovery"
        elif natural == 1:
            character.death_save_failures = min(3, character.death_save_failures + 2)
            outcome = "critical_failure"
        elif total >= 10:
            character.death_save_successes = min(3, character.death_save_successes + 1)
            outcome = "success"
        else:
            character.death_save_failures = min(3, character.death_save_failures + 1)
            outcome = "failure"

        if character.death_save_failures >= 3:
            self._apply_defeat_state(character, "dead")
            character.concentration_spell = ""
            character.concentration_spell_level = 0
            outcome = "dead"
        elif character.death_save_successes >= 3:
            character.is_stable = True
            character.death_save_successes = 0
            character.death_save_failures = 0
            outcome = "stabilized"

        from roll_capture import annotate_test_roll
        annotate_test_roll(
            success=(natural == 20 or (natural != 1 and total >= 10)),
            natural=natural,
            critical=(natural == 20),
            total=total,
            detail=detail,
        )
        combatant = self._sync_combatant_from_character(character)
        patch: Dict[str, Any] = {
            "characters": {
                character.character_id: {
                    "hp_current": character.hp_current,
                    "death_save_successes": character.death_save_successes,
                    "death_save_failures": character.death_save_failures,
                    "is_stable": character.is_stable,
                    "defeat_state": character.defeat_state,
                    "status_effects": list(character.status_effects),
                }
            }
        }
        if combatant:
            patch["encounter"] = {
                "combatants": {
                    combatant.combatant_id: {
                        "hp_current": combatant.hp_current,
                        "defeat_state": combatant.defeat_state,
                        "status_effects": list(combatant.status_effects),
                    }
                }
            }
        return {
            "character_id": character.character_id,
            "character_name": character.name,
            "natural": natural,
            "total": total,
            "detail": detail,
            "outcome": outcome,
            "hp_current": character.hp_current,
            "death_save_successes": character.death_save_successes,
            "death_save_failures": character.death_save_failures,
            "is_stable": character.is_stable,
            "defeat_state": character.defeat_state,
            "patch": self._route_actor_patch(patch),
        }

    @staticmethod
    def is_incapacitated(actor: Any) -> bool:
        conditions = {str(value).strip().casefold() for value in actor.status_effects}
        return bool(conditions & {
            "incapacitated", "unconscious", "paralyzed", "stunned", "petrified",
            "失能", "昏迷", "昏迷不醒", "麻痹", "震慑", "石化",
        })

    @staticmethod
    def _combatant_can_take_turn(combatant: Optional[Combatant]) -> bool:
        if not combatant:
            return False
        if combatant.hp_current <= 0:
            return False
        return combatant.defeat_state == "active" and not GameLogic.is_incapacitated(combatant)

    # Entity lookup helpers accept either ids or display names.
    def get_character(self, identifier: str) -> Optional[Character]:
        if identifier in self.state.characters:
            return self.state.characters[identifier]

        for character in self.state.characters.values():
            if character.name == identifier:
                return character
        return None

    def get_combatant(self, identifier: str) -> Optional[Combatant]:
        active = self.state.encounter.combatants if self.state.encounter else {}
        if identifier in active:
            return active[identifier]
        if identifier in self.state.scene_actors:
            return self.state.scene_actors[identifier]
        matches = {c.combatant_id: c for c in [*self.state.scene_actors.values(), *active.values()]
                   if c.name == identifier or c.linked_character_id == identifier}
        if len(matches) > 1:
            raise ValueError("人物名称不唯一，请使用明确的目标ID")
        return next(iter(matches.values()), None)

    def _route_actor_patch(self, patch):
        # 复用战斗员规则计算，但战斗外NPC的patch不能伪造一个活跃遭遇；同行盟友参战时双写 scene_actors 与 encounter。
        actors = dict((patch.get("encounter") or {}).get("combatants") or {})
        outside = {key: value for key, value in actors.items() if key in self.state.scene_actors}
        if not outside:
            return patch
        active_combatants = self.state.encounter.combatants if (self.state.encounter and self.state.encounter.active) else {}
        result = dict(patch)
        result["scene_actors"] = {**result.get("scene_actors", {}), **outside}
        encounter_patch = dict(result.get("encounter") or {})
        inside = {key: value for key, value in actors.items() if key in active_combatants or key not in outside}
        if inside and self.state.encounter and self.state.encounter.active:
            encounter_patch["combatants"] = inside
        else:
            encounter_patch.pop("combatants", None)
        if encounter_patch and self.state.encounter and self.state.encounter.active:
            result["encounter"] = encounter_patch
        else:
            result.pop("encounter", None)
        return result

    def get_actor_name(self, identifier: str) -> str:
        character = self.get_character(identifier)
        if character:
            return character.name
        try:
            combatant = self.get_combatant(identifier)
        except ValueError:
            combatant = None
        if combatant:
            return combatant.name
        return identifier

    def resolve_display_label(self, ref: str) -> str:
        """将传入的角色/场景单位/地点/证物内部 ID（如 npc-xxx、loc-xxx）反解为面向玩家的中文显示名，杜绝裸 UUID 写入账本或背包。"""
        clean = str(ref or "").strip()
        if not clean:
            return ""
        character = self.get_character(clean)
        if character:
            return character.name
        try:
            combatant = self.get_combatant(clean)
        except ValueError:
            combatant = None
        if combatant:
            return combatant.name
        world_entry = (self.state.world.entries or {}).get(clean)
        if world_entry is not None:
            if world_entry.discovery and world_entry.discovery.title:
                return world_entry.discovery.title
            fact_kind = getattr(world_entry.fact, "kind", "")
            if fact_kind in {"location", "npc", "faction", "quest", "clue"} and world_entry.fact.title:
                return world_entry.fact.title
            return ""
        for ev in self.state.evidence_records or []:
            if ev.evidence_id == clean:
                return ev.title
        tmpl = (self.state.monster_templates or {}).get(clean)
        if tmpl is not None:
            return tmpl.name
        if re.fullmatch(r"(?:npc|cmb|char|enc|evi|srch|sec|clk|mon)-[0-9a-f]{6,}", clean, re.IGNORECASE):
            return ""
        return clean

    def get_current_combatant(self) -> Optional[Combatant]:
        if not self.state.encounter or not self.state.encounter.active:
            return None
        return self.state.encounter.get_current_combatant()

    def is_current_actor(self, identifier: str) -> bool:
        current = self.get_current_combatant()
        if not current:
            return True

        allowed_refs = {
            current.combatant_id,
            current.name,
        }
        if current.linked_character_id:
            allowed_refs.add(current.linked_character_id)
            linked_character = self.state.characters.get(current.linked_character_id)
            if linked_character:
                allowed_refs.add(linked_character.name)

        return identifier in allowed_refs

    # Local action endpoints should only execute actor-driven actions for the current turn holder.
    def require_current_actor(self, identifier: str) -> Optional[Combatant]:
        self.require_actor_capable(identifier)
        current = self.get_current_combatant()
        if not current and self.state.encounter and self.state.encounter.active and not self.state.encounter.turn_order_started:
            self._start_turn_order_if_ready()
            current = self.get_current_combatant()
        if not current:
            if self.state.encounter and self.state.encounter.active:
                raise ValueError("An active encounter requires a current actor; finish initiative first")
            return None
        if self.is_current_actor(identifier):
            return current
        raise ValueError(f"It is currently {current.name}'s turn, not {self.get_actor_name(identifier)}'s turn")

    def require_actor_capable(self, identifier: str) -> None:
        actor = self.get_character(identifier) or self.get_combatant(identifier)
        if actor and (actor.hp_current <= 0 or actor.defeat_state != "active" or self.is_incapacitated(actor)):
            raise ValueError(f"{actor.name} is incapacitated or defeated and cannot act")

    def require_actor_action(self, identifier: str, action_cost: str) -> None:
        if action_cost == "reaction":
            self.require_actor_capable(identifier)
            if self.state.encounter and self.state.encounter.active and not self.state.encounter.turn_order_started:
                raise ValueError("Reaction requires initiative to be started")
        else:
            self.require_current_actor(identifier)

    def require_actor_slot_available(self, identifier: str, action_cost: str, action_name: str) -> None:
        self.require_actor_action(identifier, action_cost)
        encounter = self.state.encounter
        if action_cost == "reaction" and encounter and encounter.active:
            actor = self.get_combatant(identifier)
            if not actor:
                raise ValueError("Reaction actor is not in the encounter")
            if encounter.reactions_used.get(actor.combatant_id, False):
                raise ValueError(f"{actor.name} reaction already used until their next turn")
            return
        self.require_turn_slot_available(action_cost, action_name)

    def mark_actor_slot_used(self, identifier: str, action_cost: str, action_name: str) -> Dict[str, Any]:
        if action_cost != "reaction":
            return self.mark_current_turn_slot_used(action_cost, action_name)
        self.require_actor_slot_available(identifier, action_cost, action_name)
        encounter = self.state.encounter
        if not encounter or not encounter.active:
            return {}
        actor = self.get_combatant(identifier)
        encounter.reactions_used[actor.combatant_id] = True
        if actor.combatant_id == encounter.current_combatant_id:
            encounter.turn_reaction_used = True
            encounter.turn_reaction_tool = action_name
        return {"encounter": {
            "reactions_used": dict(encounter.reactions_used),
            "turn_reaction_used": encounter.turn_reaction_used,
            "turn_reaction_tool": encounter.turn_reaction_tool,
        }}

    @staticmethod
    def _turn_action_key(encounter: EncounterState) -> str:
        if not encounter.current_combatant_id:
            return ""
        return f"{encounter.round_number}:{encounter.current_combatant_id}"

    def _reset_turn_action_state(self, encounter: Optional[EncounterState] = None) -> Dict[str, Any]:
        encounter = encounter or self.state.encounter
        if not encounter:
            return {}
        # 先攻进入队员回合时同步活动角色，避免交还玩家后仍由旧角色承接“我”的指令。
        # 主控身份单独持久化，不随这里的当前行动者变化。
        current = encounter.get_current_combatant()
        if current and current.linked_character_id in self.state.characters:
            self.state.active_character_id = current.linked_character_id
        turn_key = self._turn_action_key(encounter)
        encounter.turn_action_key = turn_key
        encounter.turn_action_used = False
        encounter.turn_action_tool = ""
        encounter.turn_attacks_used = 0
        encounter.turn_attacks_max = 0
        encounter.turn_bonus_action_key = turn_key
        encounter.turn_bonus_action_used = False
        encounter.turn_bonus_action_tool = ""
        encounter.turn_reaction_key = turn_key
        encounter.turn_reaction_used = False
        encounter.turn_reaction_tool = ""
        # 只有该生物自己的回合开始才恢复反应；其他行动者的回合不改变它的使用记录。
        if encounter.current_combatant_id:
            encounter.reactions_used.pop(encounter.current_combatant_id, None)
        return {
            "active_character_id": self.state.active_character_id,
            "encounter": {
                "turn_action_key": encounter.turn_action_key,
                "turn_action_used": encounter.turn_action_used,
                "turn_action_tool": encounter.turn_action_tool,
                "turn_attacks_used": encounter.turn_attacks_used,
                "turn_attacks_max": encounter.turn_attacks_max,
                "turn_bonus_action_key": encounter.turn_bonus_action_key,
                "turn_bonus_action_used": encounter.turn_bonus_action_used,
                "turn_bonus_action_tool": encounter.turn_bonus_action_tool,
                "turn_reaction_key": encounter.turn_reaction_key,
                "turn_reaction_used": encounter.turn_reaction_used,
                "turn_reaction_tool": encounter.turn_reaction_tool,
                "reactions_used": dict(encounter.reactions_used),
            }
        }

    @staticmethod
    def _normalize_turn_action_cost(action_cost: str) -> str:
        normalized = str(action_cost or "action").strip().lower()
        if normalized in {"bonus", "bonus-action", "bonus_action"}:
            return "bonus_action"
        if normalized == "reaction":
            return "reaction"
        return "action"

    @staticmethod
    def _turn_slot_fields(action_cost: str) -> Tuple[str, str, str]:
        normalized = GameLogic._normalize_turn_action_cost(action_cost)
        if normalized == "bonus_action":
            return "turn_bonus_action_key", "turn_bonus_action_used", "turn_bonus_action_tool"
        if normalized == "reaction":
            return "turn_reaction_key", "turn_reaction_used", "turn_reaction_tool"
        return "turn_action_key", "turn_action_used", "turn_action_tool"

    @staticmethod
    def _turn_slot_label(action_cost: str) -> str:
        normalized = GameLogic._normalize_turn_action_cost(action_cost)
        if normalized == "bonus_action":
            return "bonus action"
        if normalized == "reaction":
            return "reaction"
        return "action"

    @staticmethod
    def _max_attacks_from_template(tmpl: Optional[MonsterTemplate]) -> int:
        if tmpl is None:
            return 1
        multi = next(
            (
                a
                for a in (tmpl.actions or [])
                if "多重攻击" in str(a.name or "") or "multiattack" in str(a.name or "").casefold()
            ),
            None,
        )
        if multi is None:
            return 1
        raw = str(multi.description or "").strip()
        if not raw:
            return 2
        cn_num = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6}

        def _parse_num(tok: str) -> int:
            return int(tok) if tok.isdigit() else cn_num.get(tok, 1)

        first_sent = re.split(r"[。.\n]", raw, maxsplit=1)[0]
        first_sent = re.sub(r"[，,；;]?[^，,；;]*(?:替换|改为|代替)[^，,；;]*", "", first_sent)
        atk_names = [
            re.split(r"[\s（(]", str(a.name or "").strip())[0]
            for a in (tmpl.actions or [])
            if a is not multi
            and re.search(r"攻击检定|武器攻击|法术攻击|to hit|命中\s*[+-]\d+", str(a.description or ""), re.IGNORECASE)
        ]
        before_colon = re.split(r"[：:]", first_sent, maxsplit=1)[0]
        tokens = list(re.finditer(r"([一二两三四五六1-6])\s*次\s*([^，,；;：:和与以及并]+)", before_colon))
        if tokens:
            total = 0
            for match in tokens:
                n = _parse_num(match.group(1))
                noun = match.group(2).strip()
                if (
                    "攻击" in noun
                    or "打击" in noun
                    or any(an and an in noun for an in atk_names)
                    or any(
                        kw in noun
                        for kw in ("啃咬", "啮咬", "爪击", "尾击", "猛击", "触手", "挥击", "突刺", "射击", "射线", "鞭击")
                    )
                ):
                    total += n
            if total > 0:
                return max(1, min(6, total))
        en_lead = re.search(r"makes?\s+(one|two|three|four|five|six|\d+)\s+[^\.;:]*?attacks?", first_sent, re.IGNORECASE)
        if en_lead:
            en_map = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
            tok = en_lead.group(1).lower()
            return max(1, min(6, en_map.get(tok, int(tok) if tok.isdigit() else 1)))
        return 2

    def max_attacks_per_action(self, combatant: Optional[Combatant] = None) -> int:
        """解析当前行动者单次【攻击 / 多重攻击】主动作可执行的权威攻击检定上限（支持怪物多重攻击、角色额外攻击与 2024 迅击双持）。"""
        target_cmb = combatant
        if target_cmb is None and self.state.encounter:
            target_cmb = self.state.encounter.get_current_combatant()
        if target_cmb is None:
            return 1

        if target_cmb.linked_character_id:
            character = self.state.characters.get(target_cmb.linked_character_id)
            if not character:
                return 1
            base = 1
            cls_low = str(character.class_name or "").strip().casefold()
            lvl = int(character.level or 1)
            if cls_low in {"fighter", "战士"}:
                if lvl >= 20:
                    base = 4
                elif lvl >= 11:
                    base = 3
                elif lvl >= 5:
                    base = 2
            has_weapon_mastery = False
            for feat in getattr(character, "class_features", None) or []:
                fname = str((feat.get("name") if isinstance(feat, dict) else getattr(feat, "name", "")) or "").strip().casefold()
                if "three extra attacks" in fname:
                    base = max(base, 4)
                elif "two extra attacks" in fname:
                    base = max(base, 3)
                elif any(k in fname for k in ("extra attack", "额外攻击", "thirsting blade", "渴血魔刃")):
                    base = max(base, 2)
                if "weapon mastery" in fname or "武器精通" in fname:
                    has_weapon_mastery = True
            for feat_name in getattr(character, "feats", None) or []:
                fl = str(feat_name or "").strip().casefold()
                if "weapon master" in fl or "武器大师" in fl:
                    has_weapon_mastery = True
            if has_weapon_mastery:
                from starter_shop import get_shop_item_by_name

                light_weapon_count = 0
                has_nick_weapon = False
                for item in character.inventory:
                    qty = int(item.quantity or 0)
                    if qty <= 0 or item.type != "weapon":
                        continue
                    shop_def = get_shop_item_by_name(item.rules_name or item.name) or {}
                    props = set(shop_def.get("properties") or item.properties or [])
                    if "Light" in props or "轻型" in props:
                        light_weapon_count += qty
                        if "精通词条：迅击" in str(shop_def.get("description") or ""):
                            has_nick_weapon = True
                if light_weapon_count >= 2 and has_nick_weapon:
                    base += 1
            return max(1, min(6, base))

        mid = str(target_cmb.monster_template_id or "").strip()
        if mid:
            tmpl = self.state.monster_templates.get(mid)
            if tmpl is None:
                from storage import MonsterStorage
                tmpl = MonsterStorage().load_monster(mid)
            return self._max_attacks_from_template(tmpl)
        return 1

    def require_turn_slot_available(self, action_cost: str, action_name: str) -> None:
        encounter = self.state.encounter
        if not encounter or not encounter.active:
            return
        current = encounter.get_current_combatant()
        if not current:
            return
        turn_key = self._turn_action_key(encounter)
        normalized_cost = self._normalize_turn_action_cost(action_cost)
        key_field, used_field, tool_field = self._turn_slot_fields(normalized_cost)
        slot_key = getattr(encounter, key_field)
        if slot_key and slot_key != turn_key:
            self._reset_turn_action_state(encounter)
        if getattr(encounter, used_field) and getattr(encounter, key_field) == turn_key:
            used_tool = getattr(encounter, tool_field) or f"a {self._turn_slot_label(normalized_cost)}"
            raise ValueError(
                f"{current.name} has already used their {self._turn_slot_label(normalized_cost)} this turn: {used_tool}"
            )
        if (
            normalized_cost == "action"
            and encounter.turn_action_key == turn_key
            and int(encounter.turn_attacks_used or 0) > 0
            and action_name != "attack_target"
        ):
            raise ValueError(
                f"{current.name} has already committed their action to Attack this turn "
                f"({encounter.turn_attacks_used}/{max(1, int(encounter.turn_attacks_max or 1))})"
            )

    def require_turn_action_available(self, action_name: str) -> None:
        self.require_turn_slot_available("action", action_name)

    def mark_current_turn_slot_used(self, action_cost: str, action_name: str) -> Dict[str, Any]:
        encounter = self.state.encounter
        if not encounter or not encounter.active:
            return {}
        current = encounter.get_current_combatant()
        if not current:
            return {}
        normalized_cost = self._normalize_turn_action_cost(action_cost)
        self.require_turn_slot_available(normalized_cost, action_name)
        turn_key = self._turn_action_key(encounter)
        if normalized_cost == "action" and action_name == "attack_target":
            max_atks = (
                int(encounter.turn_attacks_max)
                if encounter.turn_action_key == turn_key and int(encounter.turn_attacks_max or 0) > 0
                else self.max_attacks_per_action(current)
            )
            max_atks = max(1, max_atks)
            used_atks = (int(encounter.turn_attacks_used or 0) if encounter.turn_action_key == turn_key else 0) + 1
            encounter.turn_action_key = turn_key
            encounter.turn_action_tool = "attack_target"
            encounter.turn_attacks_max = max_atks
            encounter.turn_attacks_used = used_atks
            encounter.turn_action_used = bool(used_atks >= max_atks)
            return {
                "encounter": {
                    "turn_action_key": encounter.turn_action_key,
                    "turn_action_used": encounter.turn_action_used,
                    "turn_action_tool": encounter.turn_action_tool,
                    "turn_attacks_used": encounter.turn_attacks_used,
                    "turn_attacks_max": encounter.turn_attacks_max,
                }
            }

        key_field, used_field, tool_field = self._turn_slot_fields(normalized_cost)
        setattr(encounter, key_field, turn_key)
        setattr(encounter, used_field, True)
        setattr(encounter, tool_field, action_name)
        return {
            "encounter": {
                key_field: getattr(encounter, key_field),
                used_field: getattr(encounter, used_field),
                tool_field: getattr(encounter, tool_field),
            }
        }

    def mark_current_action_used(self, action_name: str) -> Dict[str, Any]:
        return self.mark_current_turn_slot_used("action", action_name)

    def _ensure_encounter(self) -> EncounterState:
        # Reuse the current active encounter, otherwise build a fresh one around the party.
        if self.state.encounter and self.state.encounter.active:
            return self.state.encounter

        from scene_actors import archive_inactive_encounter
        archive_inactive_encounter(self.state)
        encounter = EncounterState(encounter_id=random_id("enc"), active=True, round_number=1)
        for character in self.state.characters.values():
            combatant = Combatant(
                combatant_id=stable_id("cmb", f"{character.character_id}-party"),
                name=character.name,
                side="party",
                linked_character_id=character.character_id,
                hp_current=character.hp_current,
                hp_max=character.hp_max,
                temp_hp=character.temp_hp,
                temp_hp_source=character.temp_hp_source,
                ac=character.ac,
                initiative_bonus=character.initiative_bonus,
                status_effects=list(character.status_effects),
                hiding=character.hiding.model_copy(deep=True) if character.hiding else None,
                exhaustion_level=character.exhaustion_level,
                defeat_state=character.defeat_state,
                stats=character.stats.model_copy(deep=True),
                skills=self._character_skill_modifiers(character),
                saving_throws=self._character_save_modifiers(character),
            )
            encounter.combatants[combatant.combatant_id] = combatant

        # 自动将当前随行的临时同行盟友（is_companion=True）以友方身份拉入战斗先攻序列。
        for companion in self.state.scene_actors.values():
            if not companion.is_companion or companion.defeat_state == "dead":
                continue
            ally_combatant = companion.model_copy(deep=True)
            ally_combatant.side = "ally"
            ally_combatant.is_companion = True
            ally_combatant.initiative = None
            ally_combatant.surprised_at_start = False
            ally_combatant.surprise_reason = ""
            ally_combatant.initiative_roll_mode = "normal"
            encounter.combatants[ally_combatant.combatant_id] = ally_combatant

        encounter.initiative_order = list(encounter.combatants.keys())
        encounter.current_combatant_id = None
        encounter.turn_order_started = False
        self.state.encounter = encounter
        self.state.scene = "combat"
        self.state.campaign.phase = "combat"
        return encounter

    def _sync_combatant_from_character(self, character: Character) -> Optional[Combatant]:
        # Party combatants mirror character truth. Monster combatants are encounter-only.
        combatant = self.get_combatant(character.character_id)
        if not combatant:
            return None

        combatant.hp_current = character.hp_current
        combatant.hp_max = character.hp_max
        combatant.temp_hp = character.temp_hp
        combatant.temp_hp_source = character.temp_hp_source
        combatant.ac = character.ac
        combatant.initiative_bonus = character.initiative_bonus
        combatant.status_effects = list(character.status_effects)
        combatant.hiding = character.hiding.model_copy(deep=True) if character.hiding else None
        combatant.exhaustion_level = character.exhaustion_level
        combatant.defeat_state = character.defeat_state
        combatant.stats = character.stats.model_copy(deep=True)
        combatant.skills = self._character_skill_modifiers(character)
        combatant.saving_throws = self._character_save_modifiers(character)
        return combatant

    def _sync_character_from_combatant(self, combatant: Combatant) -> Optional[Character]:
        if combatant.combatant_id in self.state.scene_actors:
            scene_mirror = self.state.scene_actors[combatant.combatant_id]
            if scene_mirror is not combatant:
                scene_mirror.hp_current = combatant.hp_current
                scene_mirror.temp_hp = combatant.temp_hp
                scene_mirror.temp_hp_source = combatant.temp_hp_source
                scene_mirror.status_effects = list(combatant.status_effects)
                scene_mirror.hiding = combatant.hiding.model_copy(deep=True) if combatant.hiding else None
                scene_mirror.exhaustion_level = combatant.exhaustion_level
                scene_mirror.defeat_state = combatant.defeat_state
                scene_mirror.inventory = [i.model_copy(deep=True) for i in combatant.inventory]

        if not combatant.linked_character_id:
            return None

        character = self.state.characters.get(combatant.linked_character_id)
        if not character:
            return None

        character.hp_current = combatant.hp_current
        character.hp_max = combatant.hp_max
        character.temp_hp = combatant.temp_hp
        character.temp_hp_source = combatant.temp_hp_source
        character.ac = combatant.ac
        character.initiative_bonus = combatant.initiative_bonus
        character.status_effects = list(combatant.status_effects)
        character.hiding = combatant.hiding.model_copy(deep=True) if combatant.hiding else None
        character.exhaustion_level = combatant.exhaustion_level
        character.defeat_state = combatant.defeat_state
        return character

    def _refresh_initiative_order(self, reset_current: bool = False) -> None:
        # Sort descending initiative while preserving previous relative order on ties.
        encounter = self.state.encounter
        if not encounter:
            return

        previous_order = list(encounter.initiative_order)
        order_index = {combatant_id: index for index, combatant_id in enumerate(previous_order)}

        ordered = sorted(
            encounter.combatants.values(),
            key=lambda item: (
                item.initiative is None,
                -(item.initiative if item.initiative is not None else -999),
                order_index.get(item.combatant_id, 9999),
                item.name,
            ),
        )
        encounter.initiative_order = [combatant.combatant_id for combatant in ordered]

        if reset_current:
            encounter.current_combatant_id = encounter.initiative_order[0] if encounter.initiative_order else None
            encounter.turn_order_started = bool(encounter.current_combatant_id)
        elif not encounter.turn_order_started:
            encounter.current_combatant_id = None
        elif encounter.current_combatant_id not in encounter.initiative_order:
            encounter.current_combatant_id = encounter.initiative_order[0] if encounter.initiative_order else None

    def _build_monster_combatant(
        self,
        monster: MonsterTemplate,
        encounter_id: str,
        index: int,
        custom_name: str = "",
        hp_override: Optional[int] = None,
        side: str = "enemy",
        items: Optional[List[Any]] = None,
        remove_items: Optional[List[str]] = None,
        replace_template_items: bool = False,
    ) -> Combatant:
        from actor_gear import build_actor_inventory

        label = custom_name.strip() or monster.name
        if index > 1 and not custom_name.strip():
            label = f"{monster.name} {index}"

        return Combatant(
            combatant_id=random_id("cmb"),
            monster_template_id=monster.monster_id,
            creature_type=monster.creature_type,
            condition_immunities=list(monster.condition_immunities),
            name=label,
            side=side,
            hp_current=hp_override if hp_override is not None else monster.hp_max,
            hp_max=hp_override if hp_override is not None else monster.hp_max,
            ac=monster.ac,
            initiative_bonus=monster.initiative_bonus,
            stats=monster.stats.model_copy(deep=True),
            skills=dict(monster.skills),
            saving_throws=dict(monster.saving_throws),
            inventory=build_actor_inventory(
                template=monster,
                explicit_items=items,
                remove_items=remove_items,
                replace_template_items=replace_template_items,
            ),
        )

    # HP and status mutations keep character and encounter mirrors in sync.
    def _effect_transaction(self, operation, *args, **kwargs):
        if not (self.state.active_spell_effects or self.state.granted_dice):
            return operation(*args, **kwargs)
        before = self.state.model_copy(deep=True)
        event_count = len(self.effect_events)
        try:
            return operation(*args, **kwargs)
        except Exception:
            # 自动重复豁免可能嵌在攻击/推进内；中途故障不能留下前半段伤害或解除状态。
            for field in type(self.state).model_fields:
                setattr(self.state, field, getattr(before, field))
            del self.effect_events[event_count:]
            raise

    def _settle_spell_effects(self, result, target_ref="", damage_amount=0):
        if result is None or not (self.state.active_spell_effects or self.effect_events):
            return result
        from spell_effects import cleanup, repeat_saves, effect_patch
        cleanup(self)
        if damage_amount > 0 and self.state.active_spell_effects:
            from spell_effects import dispatch
            dispatch(self, "damage", target_ref=target_ref, amount=damage_amount)
            repeat_saves(self, target_ref, "受到伤害")
        result["patch"] = self._merge_patches(result.get("patch", {}), effect_patch(self))
        result["effect_events"] = list(self.effect_events)
        return result

    def update_target_hp(self, identifier: str, amount: int, *, critical: bool = False) -> Optional[Dict[str, Any]]:
        return self._effect_transaction(lambda: self._settle_spell_effects(self._update_target_hp_base(identifier, amount, critical=critical), identifier, max(0, -amount)))

    def _update_target_hp_base(self, identifier: str, amount: int, *, critical: bool = False) -> Optional[Dict[str, Any]]:
        concentration_check: Optional[Dict[str, Any]] = None
        damage_amount = max(0, -int(amount))
        character = self.get_character(identifier)
        if character:
            was_at_zero = character.hp_current <= 0 and character.defeat_state == "unconscious"
            old_hp = character.hp_current
            absorbed = min(max(0, character.temp_hp), damage_amount)
            character.temp_hp -= absorbed
            effective_damage = max(0, damage_amount - absorbed)
            character.hp_current = max(0, min(character.hp_current + amount + absorbed, character.hp_max))
            if character.hp_current > 0 and character.defeat_state != "captured":
                character.death_save_successes = 0
                character.death_save_failures = 0
                character.is_stable = False
                if self.state.encounter:
                    self.state.encounter.auto_death_save_rounds.pop(character.character_id, None)
                self._apply_defeat_state(character, "active")
            elif was_at_zero and effective_damage > 0:
                if effective_damage >= character.hp_max:
                    self._apply_defeat_state(character, "dead")
                else:
                    character.is_stable = False
                    character.death_save_failures = min(3, character.death_save_failures + (2 if critical else 1))
                    if character.death_save_failures >= 3:
                        self._apply_defeat_state(character, "dead")
            elif character.hp_current <= 0 and amount < 0 and character.defeat_state == "active":
                overflow = effective_damage - old_hp
                if overflow >= character.hp_max:
                    self._apply_defeat_state(character, "dead")
                else:
                    from species_rules import is_species

                    rel_pool = (character.resources or {}).get("Relentless Endurance") if is_species(character, "Orc") else None
                    if rel_pool and int(rel_pool.current_value or 0) > 0:
                        rel_pool.current_value = max(0, int(rel_pool.current_value) - 1)
                        character.hp_current = 1
                    else:
                        self._apply_defeat_state(character, "unconscious")
            combatant = self._sync_combatant_from_character(character)
            patch: Dict[str, Any] = {
                "characters": {
                    character.character_id: {
                        "hp_current": character.hp_current,
                        "temp_hp": character.temp_hp,
                        "status_effects": character.status_effects,
                        "defeat_state": character.defeat_state,
                        "death_save_successes": character.death_save_successes,
                        "death_save_failures": character.death_save_failures,
                        "is_stable": character.is_stable,
                        "resources": {k: v.model_dump(mode="json") for k, v in character.resources.items()},
                    }
                }
            }
            concentration_check = self.resolve_concentration_after_damage(character.character_id, damage_amount)
            if concentration_check and concentration_check.get("patch"):
                patch = self._merge_patches(patch, concentration_check["patch"])
            if combatant:
                patch["encounter"] = {
                    "combatants": {
                        combatant.combatant_id: {
                            "hp_current": combatant.hp_current,
                            "temp_hp": combatant.temp_hp,
                            "status_effects": combatant.status_effects,
                            "defeat_state": combatant.defeat_state,
                        }
                    }
                }
            return {
                "target_type": "character",
                "target": character,
                "patch": self._route_actor_patch(patch),
                "concentration_check": concentration_check,
            }

        combatant = self.get_combatant(identifier)
        if not combatant:
            return None

        absorbed = min(max(0, combatant.temp_hp), damage_amount)
        combatant.temp_hp -= absorbed
        combatant.hp_current = max(0, min(combatant.hp_current + amount + absorbed, combatant.hp_max))
        if combatant.hp_current > 0 and combatant.defeat_state != "captured":
            self._apply_defeat_state(combatant, "active")
        elif combatant.hp_current <= 0 and amount < 0 and combatant.defeat_state == "active":
            self._apply_defeat_state(combatant, self._default_zero_hp_state(identifier))
        character = self._sync_character_from_combatant(combatant)
        patch = {
            "encounter": {
                "combatants": {
                    combatant.combatant_id: {
                        "hp_current": combatant.hp_current,
                        "temp_hp": combatant.temp_hp,
                        "status_effects": combatant.status_effects,
                        "defeat_state": combatant.defeat_state,
                    }
                }
            }
        }
        if character:
            patch["characters"] = {
                character.character_id: {
                    "hp_current": character.hp_current,
                    "temp_hp": character.temp_hp,
                    "status_effects": character.status_effects,
                    "defeat_state": character.defeat_state,
                }
            }
        concentration_ref = character.character_id if character else combatant.combatant_id
        concentration_check = self.resolve_concentration_after_damage(concentration_ref, damage_amount)
        if concentration_check and concentration_check.get("patch"):
            patch = self._merge_patches(patch, concentration_check["patch"])
        return {
            "target_type": "combatant",
            "target": combatant,
            "patch": self._route_actor_patch(patch),
            "concentration_check": concentration_check,
        }

    def set_defeat_state(self, identifier: str, defeat_state: str) -> Optional[Dict[str, Any]]:
        return self._settle_spell_effects(self._set_defeat_state_base(identifier, defeat_state))

    def _set_defeat_state_base(self, identifier: str, defeat_state: str) -> Optional[Dict[str, Any]]:
        normalized = self._normalize_defeat_state(defeat_state)
        character = self.get_character(identifier)
        if character:
            self._apply_defeat_state(character, normalized)
            concentration_patch = self._clear_incapacitated_concentration(character)
            combatant = self._sync_combatant_from_character(character)
            patch: Dict[str, Any] = {
                "characters": {
                    character.character_id: {
                        "status_effects": character.status_effects,
                        "defeat_state": character.defeat_state,
                    }
                }
            }
            if combatant:
                patch["encounter"] = {
                    "combatants": {
                        combatant.combatant_id: {
                            "status_effects": combatant.status_effects,
                            "defeat_state": combatant.defeat_state,
                        }
                    }
                }
            return {"target_type": "character", "target": character, "patch": self._merge_patches(patch, concentration_patch)}

        combatant = self.get_combatant(identifier)
        if not combatant:
            return None

        self._apply_defeat_state(combatant, normalized)
        character = self._sync_character_from_combatant(combatant)
        patch = {
            "encounter": {
                "combatants": {
                    combatant.combatant_id: {
                        "status_effects": combatant.status_effects,
                        "defeat_state": combatant.defeat_state,
                    }
                }
            }
        }
        if character:
            patch["characters"] = {
                character.character_id: {
                    "status_effects": character.status_effects,
                    "defeat_state": character.defeat_state,
                }
            }
        if character:
            patch = self._merge_patches(patch, self._clear_incapacitated_concentration(character))
        return {"target_type": "combatant", "target": combatant, "patch": self._route_actor_patch(patch)}

    def add_status(self, identifier: str, status: str) -> Optional[Dict[str, Any]]:
        from spell_effects import actor, immunity_conditions, canonical_condition
        target = actor(self, identifier)
        if target and canonical_condition(status) in immunity_conditions(self, target):
            raise ValueError('目标对该状态免疫，不能添加该状态。')
        if self.state.active_spell_effects and (self.get_character(identifier) or self.get_combatant(identifier)):
            from spell_effects import preserve_manual_condition
            preserve_manual_condition(self, identifier, status)
        return self._settle_spell_effects(self._add_status_base(identifier, status))

    def _add_status_base(self, identifier: str, status: str) -> Optional[Dict[str, Any]]:
        character = self.get_character(identifier)
        if character:
            if status not in character.status_effects:
                character.status_effects.append(status)
            concentration_patch = self._clear_incapacitated_concentration(character)
            combatant = self._sync_combatant_from_character(character)
            patch: Dict[str, Any] = {"characters": {character.character_id: {"status_effects": character.status_effects}}}
            if combatant:
                patch["encounter"] = {
                    "combatants": {combatant.combatant_id: {"status_effects": combatant.status_effects}}
                }
            return {"target_type": "character", "target": character, "patch": self._merge_patches(patch, concentration_patch)}

        combatant = self.get_combatant(identifier)
        if not combatant:
            return None

        if status not in combatant.status_effects:
            combatant.status_effects.append(status)
        character = self._sync_character_from_combatant(combatant)
        patch = {"encounter": {"combatants": {combatant.combatant_id: {"status_effects": combatant.status_effects}}}}
        if character:
            patch["characters"] = {character.character_id: {"status_effects": character.status_effects}}
            patch = self._merge_patches(patch, self._clear_incapacitated_concentration(character))
        return {"target_type": "combatant", "target": combatant, "patch": self._route_actor_patch(patch)}

    def _clear_incapacitated_concentration(self, character: Character) -> Dict[str, Any]:
        if (not self.is_incapacitated(character) and character.defeat_state != "dead") or not character.concentration_spell:
            return {}
        character.concentration_spell = ""
        character.concentration_spell_level = 0
        if self.state.active_spell_effects:
            from spell_effects import cleanup, effect_patch
            cleanup(self)
            return effect_patch(self)
        return {"characters": {character.character_id: {"concentration_spell": "", "concentration_spell_level": 0}}}

    def remove_status(self, identifier: str, status: str) -> Optional[Dict[str, Any]]:
        if self.state.active_spell_effects and (self.get_character(identifier) or self.get_combatant(identifier)):
            from spell_effects import require_condition_removable
            require_condition_removable(self, identifier, status)
        character = self.get_character(identifier)
        if character:
            character.status_effects = [effect for effect in character.status_effects if effect != status]
            combatant = self._sync_combatant_from_character(character)
            patch: Dict[str, Any] = {"characters": {character.character_id: {"status_effects": character.status_effects}}}
            if combatant:
                patch["encounter"] = {
                    "combatants": {combatant.combatant_id: {"status_effects": combatant.status_effects}}
                }
            return {"target_type": "character", "target": character, "patch": self._route_actor_patch(patch)}

        combatant = self.get_combatant(identifier)
        if not combatant:
            return None

        combatant.status_effects = [effect for effect in combatant.status_effects if effect != status]
        character = self._sync_character_from_combatant(combatant)
        patch = {"encounter": {"combatants": {combatant.combatant_id: {"status_effects": combatant.status_effects}}}}
        if character:
            patch["characters"] = {character.character_id: {"status_effects": character.status_effects}}
        return {"target_type": "combatant", "target": combatant, "patch": self._route_actor_patch(patch)}

    def set_active_character(self, identifier: str) -> Optional[Character]:
        character = self.get_character(identifier)
        if not character:
            return None

        self.state.active_character_id = character.character_id
        return character

    def set_scene(self, scene: str) -> str:
        normalized = scene.strip().lower() or self.state.scene
        self.state.scene = normalized
        if normalized in {"setup", "exploration", "combat", "downtime", "level_up"}:
            self.state.campaign.phase = normalized
        return normalized

    def append_adventure_log(self, entry: str) -> None:
        text = entry.strip()
        if not text:
            return
        self.state.adventure_log.append(text)
        self.state.adventure_log = self.state.adventure_log[-50:]

    def _resolve_inventory_owner(self, actor_ref: str) -> tuple[Optional[Any], str]:
        """统一解析背包持有者：优先匹配正式队伍角色，其次匹配场景人物/同行盟友/参战怪物。"""
        character = self.get_character(actor_ref)
        if character is not None:
            return character, "character"
        combatant = self.get_combatant(actor_ref)
        if combatant is not None:
            if combatant.linked_character_id and combatant.linked_character_id in self.state.characters:
                return self.state.characters[combatant.linked_character_id], "character"
            return combatant, "combatant"
        return None, ""

    def _sync_and_patch_actor_inventory(self, owner: Any, owner_kind: str) -> Dict[str, Any]:
        serialized = [entry.model_dump(mode="json") for entry in owner.inventory]
        if owner_kind == "character":
            return {"characters": {owner.character_id: {"inventory": serialized}}}
        # 同步 scene_actors 与 encounter.combatants 双侧镜像
        if owner.combatant_id in self.state.scene_actors:
            scene_obj = self.state.scene_actors[owner.combatant_id]
            if scene_obj is not owner:
                scene_obj.inventory = [entry.model_copy(deep=True) for entry in owner.inventory]
        if self.state.encounter and owner.combatant_id in self.state.encounter.combatants:
            enc_obj = self.state.encounter.combatants[owner.combatant_id]
            if enc_obj is not owner:
                enc_obj.inventory = [entry.model_copy(deep=True) for entry in owner.inventory]
        return self._route_actor_patch(
            {"encounter": {"combatants": {owner.combatant_id: {"inventory": serialized}}}}
        )

    def adjust_currency(self, character_ref: str, amount: int, denomination: str, reason: str):
        from money import adjust
        owner, owner_kind = self._resolve_inventory_owner(character_ref)
        if not owner:
            raise ValueError(f"Character or actor not found: {character_ref}")
        if not reason.strip():
            raise ValueError("钱币收支必须说明奖励、付款或兑换的依据。")
        result = adjust(owner, amount, denomination)
        owner_id = owner.character_id if owner_kind == "character" else owner.combatant_id
        patch = self._sync_and_patch_actor_inventory(owner, owner_kind)
        return {**result, 'patch': patch, 'character_id': owner_id, 'character_name': owner.name, 'reason': reason}

    def add_inventory_item(
        self,
        character_ref: str,
        item_name: str,
        quantity: int = 1,
        item_type: str = "misc",
        notes: str = "",
        source: str = "",
        tags: Optional[List[str]] = None,
        is_equipped: bool = False,
        attack_bonus: Optional[int] = None,
        damage_expression: str = "",
        damage_type: str = "",
        armor_class_bonus: int = 0,
        properties: Optional[List[str]] = None,
        rules_name: str = "",
        healing_expression: str = "",
        effect_description: str = "",
        spell_name: str = "",
        spell_level: Optional[int] = None,
        transfer_from_ref: str = "",
        replaces_item: str = "",
    ) -> Optional[Dict[str, Any]]:
        owner, owner_kind = self._resolve_inventory_owner(character_ref)
        if not owner:
            return None
        owner_id = owner.character_id if owner_kind == "character" else owner.combatant_id

        normalized_name = item_name.strip()
        if not normalized_name:
            return None
        if type(quantity) is bool or int(quantity) == 0:
            raise ValueError("物品增减数量必须为非零整数（正数为添加，负数为移除）。")

        from money import denomination, adjust, COINS
        coin = denomination(normalized_name)
        if coin or item_type == 'currency':
            if not coin:
                raise ValueError("普通钱币需明确铜币、银币、银金币、金币或铂金币；收藏品请按普通物品记录。")
            if type(quantity) is not int or quantity <= 0:
                raise ValueError("获得钱币的数量须为正整数；支出请使用adjust_currency。")

        clean_transfer = str(transfer_from_ref or "").strip()
        if int(quantity) < 0:
            if clean_transfer:
                raise ValueError("移除物品（负数 quantity）不能与 transfer_from_ref 同时使用。")
            remove_count = abs(int(quantity))
            found_item = self.find_inventory_item(owner, normalized_name, require_positive_quantity=True)
            if not found_item or int(found_item.quantity or 0) < remove_count:
                avail = int(found_item.quantity or 0) if found_item else 0
                raise ValueError(f"{owner.name} 身上没有足够的「{normalized_name}」可移除（需 {remove_count}，现有 {avail}）")
            removed_snapshot = found_item.model_copy(deep=True)
            found_item.quantity -= remove_count
            remaining_qty = max(0, int(found_item.quantity or 0))
            if found_item.quantity <= 0:
                owner.inventory = [e for e in owner.inventory if int(e.quantity or 0) > 0]
            patch = self._sync_and_patch_actor_inventory(owner, owner_kind)
            return {
                "character": owner,
                "owner_id": owner_id,
                "owner_kind": owner_kind,
                "item": removed_snapshot,
                "removed_quantity": remove_count,
                "remaining_quantity": remaining_qty,
                "patch": patch,
            }

        transfer_patch: Dict[str, Any] = {}
        donor_obj: Optional[Any] = None
        donor_kind = ""
        if clean_transfer:
            donor_obj, donor_kind = self._resolve_inventory_owner(clean_transfer)
            if not donor_obj:
                raise ValueError(f"物品转出方不存在：{clean_transfer}")
            from money import denomination as _coin_denom, adjust as _coin_adjust
            donor_coin = _coin_denom(normalized_name)
            if donor_coin or item_type == "currency":
                if not donor_coin:
                    raise ValueError("普通钱币转移需明确铜币、银币、银金币、金币或铂金币。")
                _coin_adjust(donor_obj, -max(1, int(quantity)), donor_coin)
                transfer_patch = self._sync_and_patch_actor_inventory(donor_obj, donor_kind)
                if not source:
                    source = donor_obj.name
            else:
                donor_item = self.find_inventory_item(donor_obj, normalized_name, require_positive_quantity=True)
                if not donor_item or donor_item.quantity < max(1, int(quantity)):
                    avail = donor_item.quantity if donor_item else 0
                    raise ValueError(f"{donor_obj.name} 身上没有足够的「{normalized_name}」（需 {quantity}，现有 {avail}）")
                # 继承被拾取/移交原物品的完整规则字段
                if item_type in {"", "misc", "gear"} and donor_item.type:
                    item_type = donor_item.type
                if not rules_name and donor_item.rules_name:
                    rules_name = donor_item.rules_name
                if attack_bonus is None and donor_item.attack_bonus is not None and owner_kind != "character":
                    attack_bonus = donor_item.attack_bonus
                if not damage_expression and donor_item.damage_expression and owner_kind != "character":
                    damage_expression = donor_item.damage_expression
                if not damage_type and donor_item.damage_type:
                    damage_type = donor_item.damage_type
                if not armor_class_bonus and donor_item.armor_class_bonus:
                    armor_class_bonus = donor_item.armor_class_bonus
                if not properties and donor_item.properties:
                    properties = list(donor_item.properties)
                if not healing_expression and donor_item.healing_expression:
                    healing_expression = donor_item.healing_expression
                if not effect_description and donor_item.effect_description:
                    effect_description = donor_item.effect_description
                if not spell_name and donor_item.spell_name:
                    spell_name = donor_item.spell_name
                if spell_level is None and donor_item.spell_level is not None:
                    spell_level = donor_item.spell_level
                if not notes and donor_item.notes:
                    notes = donor_item.notes
                donor_item.quantity -= max(1, int(quantity))
                if donor_item.quantity <= 0:
                    donor_obj.inventory = [e for e in donor_obj.inventory if int(e.quantity or 0) > 0]
                transfer_patch = self._sync_and_patch_actor_inventory(donor_obj, donor_kind)
                if not source:
                    source = donor_obj.name

        if coin or item_type == 'currency':
            adjust(owner, quantity, coin)
            item = next(i for i in owner.inventory if i.name == COINS[coin][0])
            patch = self._merge_patches(transfer_patch, self._sync_and_patch_actor_inventory(owner, owner_kind))
            return {'character': owner, 'owner_id': owner_id, 'owner_kind': owner_kind, 'item': item, 'patch': patch}

        replaced_old_item: Optional[InventoryItem] = None
        clean_replaces = str(replaces_item or "").strip()
        if clean_replaces:
            replaced_old_item = self.find_inventory_item(owner, clean_replaces, require_positive_quantity=True)
            if replaced_old_item is not None:
                if item_type in {"", "misc", "gear"} and replaced_old_item.type:
                    item_type = replaced_old_item.type
                if not rules_name and replaced_old_item.rules_name:
                    rules_name = replaced_old_item.rules_name
                if attack_bonus is None and replaced_old_item.attack_bonus is not None and owner_kind != "character":
                    attack_bonus = replaced_old_item.attack_bonus
                if not damage_expression and replaced_old_item.damage_expression and owner_kind != "character":
                    damage_expression = replaced_old_item.damage_expression
                if not damage_type and replaced_old_item.damage_type:
                    damage_type = replaced_old_item.damage_type
                if not armor_class_bonus and replaced_old_item.armor_class_bonus:
                    armor_class_bonus = replaced_old_item.armor_class_bonus
                if not properties and replaced_old_item.properties:
                    properties = list(replaced_old_item.properties)
                if not is_equipped and replaced_old_item.is_equipped and owner_kind != "character":
                    is_equipped = True

        normalized_source = self.resolve_display_label(source) if source else ""
        from item_effects import lookup_item_rules
        from rules_catalog import RuleCatalog
        from starter_shop import get_shop_item_by_name

        pack_lookup_name = rules_name.strip() if rules_name else normalized_name
        unpacked_items = RuleCatalog().unpack_equipment_pack_into_character(
            owner,
            pack_lookup_name,
            quantity=max(1, quantity),
            source=normalized_source,
        )
        if unpacked_items:
            pack_meta = get_shop_item_by_name(pack_lookup_name) or {"name": normalized_name}
            patch = self._merge_patches(transfer_patch, self._sync_and_patch_actor_inventory(owner, owner_kind))
            return {
                "character": owner,
                "owner_id": owner_id,
                "owner_kind": owner_kind,
                "item": unpacked_items[0],
                "pack_name": pack_meta["name"],
                "unpacked_items": unpacked_items,
                "patch": patch,
            }

        existing = next((entry for entry in owner.inventory if entry.name == normalized_name), None)
        previous = existing
        if existing:
            existing = existing.model_copy(deep=True)
            existing.quantity += max(1, quantity)
            if is_equipped:
                existing.is_equipped = True
            if item_type and existing.type == "misc":
                existing.type = item_type
            if notes:
                existing.notes = notes
            if normalized_source:
                existing.source = normalized_source
            if tags:
                existing.tags = list(dict.fromkeys([*existing.tags, *tags]))
            if attack_bonus is not None:
                existing.attack_bonus = attack_bonus
            if damage_expression:
                existing.damage_expression = damage_expression
            if damage_type:
                existing.damage_type = damage_type
            if armor_class_bonus:
                existing.armor_class_bonus = armor_class_bonus
            if properties:
                existing.properties = list(dict.fromkeys([*existing.properties, *properties]))
            item = existing
        else:
            item = InventoryItem(
                name=normalized_name,
                quantity=max(1, quantity),
                is_equipped=is_equipped,
                type=item_type or "misc",
                notes=notes,
                source=normalized_source,
                tags=list(tags or []),
                attack_bonus=attack_bonus,
                damage_expression=damage_expression,
                damage_type=damage_type,
                armor_class_bonus=armor_class_bonus,
                properties=list(properties or []),
            )

        # 先在副本上验证与补全，再发布库存；资料错误不能留下半次拾取。
        for field, value in {"rules_name": rules_name, "healing_expression": healing_expression,
                             "effect_description": effect_description, "spell_name": spell_name}.items():
            if value:
                setattr(item, field, value.strip())
        if spell_level is not None:
            if not 0 <= spell_level <= 9:
                raise ValueError("卷轴环级必须在0到9之间")
            item.spell_level = spell_level
        if rules_name and not lookup_item_rules(rules_name):
            raise ValueError(f"未收录的物品规则名称：{rules_name}")
        for expression in (item.damage_expression, item.healing_expression):
            if expression and not re.fullmatch(r"(?:[1-9]\d*d[1-9]\d*(?:[+-]\d+)?|\d+)", expression):
                raise ValueError("物品骰式需为ndy、ndy+z或固定数值")
        item = RuleCatalog().enrich_inventory_item(owner, item, strict=True)
        if owner_kind == "combatant" and getattr(owner, "monster_template_id", None):
            from actor_gear import _enrich_single_actor_item, _index_actions
            from storage import MonsterStorage

            mid = str(owner.monster_template_id or "").strip()
            tmpl = self.state.monster_templates.get(mid) or (MonsterStorage().load_monster(mid) if mid else None)
            if tmpl is not None:
                item = _enrich_single_actor_item(item, _index_actions(tmpl.actions))

        if replaced_old_item is not None and replaced_old_item is not previous:
            owner.inventory = [entry for entry in owner.inventory if entry is not replaced_old_item]
        if previous is not None:
            if replaced_old_item is previous:
                owner.inventory[owner.inventory.index(previous)] = item
            else:
                old_rules = RuleCatalog().enrich_inventory_item(owner, previous)
                # 同名不同环级/效果不能升级整叠库存；用不同名称区分后再拾取。
                for field in ("rules_name", "damage_expression", "damage_type", "healing_expression",
                              "effect_description", "spell_name", "spell_level"):
                    old_value, new_value = getattr(old_rules, field), getattr(item, field)
                    if old_value not in (None, "") and new_value != old_value:
                        raise ValueError("同名物品的规则效果不同，请用不同名称区分后再添加")
                owner.inventory[owner.inventory.index(previous)] = item
        else:
            owner.inventory.append(item)

        patch = self._merge_patches(transfer_patch, self._sync_and_patch_actor_inventory(owner, owner_kind))
        return {
            "character": owner,
            "owner_id": owner_id,
            "owner_kind": owner_kind,
            "transferred_from": donor_obj.name if donor_obj is not None else "",
            "replaced_item": replaced_old_item.name if replaced_old_item is not None else "",
            "item": item,
            "patch": patch,
        }

    def find_inventory_item(
        self,
        character: Optional[Any],
        item_name: str,
        *,
        require_positive_quantity: bool = False,
    ) -> Optional[InventoryItem]:
        if not character or not hasattr(character, "inventory"):
            return None
        normalized = str(item_name or "").strip()
        if not normalized:
            return None

        from item_effects import lookup_item_rules

        target_key = normalized.casefold().replace("’", "'")
        target_def = lookup_item_rules(normalized) or {}
        canonical_target = str(target_def.get("name") or "").strip().casefold().replace("’", "'")

        def _matches(entry: InventoryItem) -> bool:
            raw_name = str(entry.name or "").strip()
            raw_rules = str(entry.rules_name or "").strip()
            candidates = {
                raw_name.casefold().replace("’", "'"),
                raw_rules.casefold().replace("’", "'"),
                str(self._library.localize_game_terms(raw_name) or "").strip().casefold().replace("’", "'"),
                str(self._library.localize_game_terms(raw_rules) or "").strip().casefold().replace("’", "'") if raw_rules else "",
            }
            if canonical_target:
                entry_def = lookup_item_rules(raw_rules or raw_name) or {}
                entry_canonical = str(entry_def.get("name") or "").strip().casefold().replace("’", "'")
                if entry_canonical:
                    candidates.add(entry_canonical)
            candidates.discard("")
            return target_key in candidates or (bool(canonical_target) and canonical_target in candidates)

        exact_positive = next(
            (entry for entry in character.inventory if int(entry.quantity or 0) > 0 and entry.name == normalized),
            None,
        )
        if exact_positive is not None:
            return exact_positive
        alias_positive = next(
            (entry for entry in character.inventory if int(entry.quantity or 0) > 0 and _matches(entry)),
            None,
        )
        if alias_positive is not None or require_positive_quantity:
            return alias_positive
        return next(
            (entry for entry in character.inventory if entry.name == normalized or _matches(entry)),
            None,
        )

    def use_inventory_item(
        self,
        user_ref: str,
        item_name: str,
        quantity: int = 1,
    ) -> Dict[str, Any]:
        if quantity <= 0:
            raise ValueError("Item quantity must be greater than zero")

        self.require_current_actor(user_ref)
        user, user_kind = self._resolve_inventory_owner(user_ref)
        if not user:
            raise ValueError(f"Item user not found: {user_ref}")

        normalized_name = item_name.strip()
        if not normalized_name:
            raise ValueError("Item name is required")

        item = self.find_inventory_item(user, normalized_name)
        if not item:
            raise ValueError(f"Item not found: {normalized_name}")
        if item.quantity < quantity:
            raise ValueError(
                f"Not enough item quantity for {normalized_name}: "
                f"requested {quantity}, available {item.quantity}"
            )

        item.quantity -= quantity
        if item.quantity <= 0:
            user.inventory = [entry for entry in user.inventory if int(entry.quantity or 0) > 0]
        patch = self._sync_and_patch_actor_inventory(user, user_kind)
        user_id = user.character_id if user_kind == "character" else user.combatant_id
        return {
            "character": user,
            "user_id": user_id,
            "user_kind": user_kind,
            "item": item,
            "quantity": quantity,
            "patch": patch,
        }

    @staticmethod
    def _normalize_feature_action_cost(action_cost: str) -> str:
        normalized = str(action_cost or "action").strip().lower()
        if normalized in {"bonus", "bonus-action", "bonus_action"}:
            return "bonus_action"
        if normalized == "reaction":
            return "reaction"
        if normalized in {"free", "none", "no_action", "no-action", "passive"}:
            return "free"
        return "action"

    @staticmethod
    def _find_character_resource(character: Character, resource_name: str):
        normalized = str(resource_name or "").strip().casefold()
        if not normalized:
            return "", None
        for key, pool in character.resources.items():
            if key.casefold() == normalized:
                return key, pool
        return "", None

    @classmethod
    def feature_definition_for(cls, feature_name: str) -> Dict[str, Any]:
        normalized = str(feature_name or "").strip().casefold()
        if not normalized:
            return {}
        definition = cls.FEATURE_DEFINITIONS.get(normalized)
        if definition:
            return dict(definition)
        from class_resources import FIXED_ACTIONS, LABELS
        for name, cost in FIXED_ACTIONS.items():
            if normalized in {name.casefold(), LABELS.get(name, '').casefold(), '诗人激励' if name == 'Bardic Inspiration' else ''}:
                return {'name':name,'action_cost':cost,'resource_name':name,'resource_cost':1}
        return {}

    def resolve_feature_use(
        self,
        actor_ref: str,
        feature_name: str,
        action_cost: str = "action",
        resource_name: str = "",
        resource_cost: int = 0,
        target_ref: str = "",
        distance_feet: Optional[float] = None,
        target_can_perceive: Optional[bool] = None,
    ) -> Dict[str, Any]:
        normalized_feature = str(feature_name or "").strip()
        if not normalized_feature:
            raise ValueError("Feature name is required")

        character = self.get_character(actor_ref)
        combatant = self.get_combatant(actor_ref)
        if not character and combatant and combatant.linked_character_id:
            character = self.state.characters.get(combatant.linked_character_id)
        if not character and not combatant:
            raise ValueError(f"Feature actor not found: {actor_ref}")

        actor_type = "character" if character else "combatant"
        actor_id = character.character_id if character else combatant.combatant_id
        actor_name = character.name if character else combatant.name
        feature_definition = self.feature_definition_for(normalized_feature)
        granted = None
        if feature_definition.get("name") == "Bardic Inspiration":
            from d20_bonuses import prepare_inspiration
            if resource_name and resource_name != "Bardic Inspiration" or resource_cost not in (0, 1):
                raise ValueError("诗人激励固定消耗一次诗人激励资源。")
            if not character:
                raise ValueError("诗人激励需要职业角色卡。")
            granted = prepare_inspiration(self, character, target_ref, distance_feet, target_can_perceive)
        normalized_action_cost = self._normalize_feature_action_cost(
            feature_definition.get("action_cost") or action_cost
        )
        patch: Dict[str, Any] = {}
        resource_payload: Dict[str, Any] = {}

        if normalized_action_cost != "free":
            self.require_actor_slot_available(actor_ref, normalized_action_cost, "use_feature")

        parsed_resource_cost = int(resource_cost or 0)
        if parsed_resource_cost < 0:
            raise ValueError("Feature resource cost cannot be negative")
        normalized_resource_name = str(resource_name or feature_definition.get("resource_name") or "").strip()
        if parsed_resource_cost <= 0 and feature_definition.get("resource_cost") and character:
            parsed_resource_cost = int(feature_definition.get("resource_cost") or 0)
        if parsed_resource_cost > 0:
            if not normalized_resource_name:
                raise ValueError("Feature resource name is required when resource_cost is greater than zero")
            if not character:
                raise ValueError(f"Feature resource requires a character sheet: {actor_name}")
            resource_key, resource_pool = self._find_character_resource(character, normalized_resource_name)
            if not resource_pool:
                raise ValueError(f"Feature resource not found for {character.name}: {normalized_resource_name}")
            if resource_pool.current_value < parsed_resource_cost:
                raise ValueError(
                    f"Not enough feature resource for {resource_key}: "
                    f"requested {parsed_resource_cost}, available {resource_pool.current_value}"
                )
            before_value = resource_pool.current_value
            resource_pool.current_value -= parsed_resource_cost
            resource_payload = {
                "resource_name": resource_key,
                "resource_cost": parsed_resource_cost,
                "resource_before": before_value,
                "resource_after": resource_pool.current_value,
            }
            patch = self._merge_patches(
                patch,
                {
                    "characters": {
                        character.character_id: {
                            "resources": {
                                key: pool.model_dump(mode="json")
                                for key, pool in character.resources.items()
                            }
                        }
                    }
                },
            )

        if normalized_action_cost != "free":
            patch = self._merge_patches(
                patch,
                self.mark_actor_slot_used(actor_ref, normalized_action_cost, "use_feature"),
            )

        if granted:
            from d20_bonuses import expire
            expire(self.state)
            self.state.granted_dice.append(granted)
            patch['granted_dice'] = [b.model_dump(mode='json') for b in self.state.granted_dice]
        return {
            "granted_die": granted.model_dump(mode='json') if granted else None,
            "target_name": self.get_actor_name(target_ref) if granted else "",
            "actor_type": actor_type,
            "actor_id": actor_id,
            "actor_name": actor_name,
            "feature_name": normalized_feature,
            "action_cost": normalized_action_cost,
            "resource_name": resource_payload.get("resource_name", normalized_resource_name),
            "resource_cost": resource_payload.get("resource_cost", parsed_resource_cost),
            "resource_before": resource_payload.get("resource_before"),
            "resource_after": resource_payload.get("resource_after"),
            "feature_definition": feature_definition,
            "patch": self._route_actor_patch(patch),
        }

    def record_evidence(
        self,
        title: str,
        summary: str,
        holder_ref: str = "",
        source_ref: str = "",
        location: str = "",
        tags: Optional[List[str]] = None,
        add_to_inventory: bool = True,
    ) -> Dict[str, Any]:
        normalized_title = title.strip()
        normalized_summary = summary.strip()
        resolved_source = self.resolve_display_label(source_ref)
        resolved_location = self.resolve_display_label(location)
        record = EvidenceRecord(
            title=normalized_title,
            summary=normalized_summary,
            source_ref=resolved_source,
            location=resolved_location,
            tags=list(tags or []),
        )

        patch: Dict[str, Any] = {}
        character = None
        if holder_ref:
            character = self.get_character(holder_ref)
            if not character:
                raise ValueError(f"Character not found for evidence holder: {holder_ref}")
            record.holder_character_id = character.character_id
            if add_to_inventory:
                inventory_result = self.add_inventory_item(
                    character_ref=character.character_id,
                    item_name=record.title,
                    quantity=1,
                    item_type="evidence",
                    notes=record.summary,
                    source=record.source_ref or record.location,
                    tags=record.tags,
                )
                if inventory_result:
                    patch = self._merge_patches(patch, inventory_result["patch"])

        self.state.evidence_records = [
            existing for existing in self.state.evidence_records if existing.evidence_id != record.evidence_id
        ]
        self.state.evidence_records.append(record)
        self.state.evidence_records.sort(key=lambda item: item.evidence_id)
        patch = self._merge_patches(
            patch,
            {"evidence_records": [item.model_dump(mode="json") for item in self.state.evidence_records]},
        )
        return {"evidence": record, "character": character, "patch": self._route_actor_patch(patch)}

    def record_search_outcome(
        self,
        searcher_ref: str,
        target_ref: str,
        summary: str,
        location: str = "",
        recovered_items: Optional[List[str]] = None,
        recovered_evidence_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        searcher = self.get_character(searcher_ref)
        if not searcher:
            raise ValueError(f"Character not found for search: {searcher_ref}")

        resolved_target = self.resolve_display_label(target_ref)
        resolved_location = self.resolve_display_label(location)
        record = SearchRecord(
            searcher_character_id=searcher.character_id,
            target_ref=resolved_target,
            location=resolved_location,
            summary=summary.strip(),
            recovered_items=list(recovered_items or []),
            recovered_evidence_ids=[
                self._resolve_evidence_ref(
                    evidence_ref,
                    holder_character_id=searcher.character_id,
                    location=resolved_location,
                )
                for evidence_ref in (recovered_evidence_ids or [])
            ],
        )
        self.state.search_records.append(record)
        self.state.search_records = self.state.search_records[-50:]
        self.append_adventure_log(
            f"{searcher.name} 搜查了 {record.target_ref or record.location or '现场'}：{record.summary}"
        )
        patch = {
            "search_records": [item.model_dump(mode="json") for item in self.state.search_records],
            "adventure_log": list(self.state.adventure_log),
        }
        return {"search_record": record, "character": searcher, "patch": self._route_actor_patch(patch)}

    def add_major_experience(self, character_ref: str, entry: str) -> Optional[Dict[str, Any]]:
        character = self.get_character(character_ref)
        if not character:
            return None

        text = entry.strip()
        if not text:
            return None

        is_new = text not in character.major_experiences
        if is_new:
            character.major_experiences.append(text)
            character.major_experiences = character.major_experiences[-20:]
            from chronicle import append_chronicle_entry
            append_chronicle_entry(self.state, "milestone", f"人物里程碑 · {character.name}", text)

        patch = {
            "characters": {
                character.character_id: {
                    "major_experiences": list(character.major_experiences)
                }
            },
            "campaign": {
                "chronicle_entries": list(self.state.campaign.chronicle_entries),
            },
        }
        return {"character": character, "entry": text, "patch": self._route_actor_patch(patch)}

    @staticmethod
    def _clean_chapter_title(raw_title: str, adventure_title: str = "") -> str:
        text = " ".join(str(raw_title or "").split()).strip()
        if not text:
            return text
        text = re.sub(
            r"^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节幕篇]|Chapter\s*\d+)\s*[:：·\-—]?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        adv_clean = " ".join(str(adventure_title or "").split()).strip()
        if adv_clean and text.startswith(adv_clean):
            rest = re.sub(r"^[\s:：·\-—]+", "", text[len(adv_clean) :]).strip()
            if rest:
                text = rest
        text = re.sub(
            r"^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节幕篇]|Chapter\s*\d+)\s*[:：·\-—]?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        return text or " ".join(str(raw_title or "").split()).strip()

    def _lookup_module_chapter_title(self, chapter_number: int) -> str:
        adv_id = str(self.state.campaign.selected_adventure_id or "").strip()
        if not adv_id or chapter_number <= 0:
            return ""
        try:
            from adventure_service import load_adventure_modules
            mod = load_adventure_modules().get(adv_id) or {}
            titles = mod.get("chapter_titles")
            if isinstance(titles, dict):
                return str(titles.get(str(chapter_number)) or titles.get(chapter_number) or "").strip()
        except Exception:
            return ""
        return ""

    def record_chapter_progress(
        self,
        title: str,
        summary: str,
        chapter_number: int = 0,
        completed: bool = True,
        next_chapter_title: str = "",
        next_chapter_summary: str = "",
    ) -> Dict[str, Any]:
        resolved_number = int(chapter_number) if int(chapter_number or 0) > 0 else len(self.state.campaign.completed_chapters) + 1
        selected_adv = self.state.campaign.selected_adventure()
        adv_title = selected_adv.title if selected_adv else ""
        cleaned_title = self._clean_chapter_title(title, adv_title)
        cleaned_summary = str(summary or "").strip()
        record = ChapterRecord(
            chapter_number=resolved_number,
            title=cleaned_title,
            summary=cleaned_summary,
            status="completed" if completed else "in_progress",
        )

        if completed:
            remaining = [
                existing
                for existing in self.state.campaign.completed_chapters
                if existing.chapter_number != record.chapter_number
            ]
            remaining.append(record)
            remaining.sort(key=lambda item: item.chapter_number)
            self.state.campaign.completed_chapters = remaining
            log_entry = f"完成第 {record.chapter_number} 章《{record.title}》：{record.summary}"
            self.append_adventure_log(log_entry)
            from chronicle import append_chronicle_entry
            append_chronicle_entry(self.state, "chapter", f"完结第 {record.chapter_number} 章：{record.title}", record.summary)
            for character in self.state.characters.values():
                experience_entry = f"完成第 {record.chapter_number} 章《{record.title}》：{record.summary}"
                if experience_entry not in character.major_experiences:
                    character.major_experiences.append(experience_entry)
                    character.major_experiences = character.major_experiences[-20:]

            # 完结本章后自动推进当前章节槽位至下一章，避免编年史顶部继续停留在已完结旧章
            next_num = record.chapter_number + 1
            resolved_next_title = (
                self._clean_chapter_title(next_chapter_title, adv_title)
                if str(next_chapter_title or "").strip()
                else self._lookup_module_chapter_title(next_num)
            )
            resolved_next_summary = str(next_chapter_summary or "").strip()
            self.state.campaign.current_chapter_number = next_num
            self.state.campaign.current_chapter_title = resolved_next_title or "新篇章待揭幕"
            self.state.campaign.current_chapter_summary = (
                resolved_next_summary
                or f"已完成第 {record.chapter_number} 章《{record.title}》，冒险正式迈入第 {next_num} 章。"
            )
            if resolved_next_title:
                append_chronicle_entry(
                    self.state,
                    "chapter",
                    f"推进第 {next_num} 章：{resolved_next_title}",
                    self.state.campaign.current_chapter_summary,
                )
        else:
            self.state.campaign.current_chapter_number = record.chapter_number
            self.state.campaign.current_chapter_title = record.title
            self.state.campaign.current_chapter_summary = record.summary
            from chronicle import append_chronicle_entry
            in_prog_title = f"推进第 {record.chapter_number} 章：{record.title}"
            last_entry = self.state.campaign.chronicle_entries[-1] if self.state.campaign.chronicle_entries else None
            if last_entry and last_entry.get("kind") == "chapter" and last_entry.get("title") == in_prog_title:
                last_entry["summary"] = record.summary[:320]
            else:
                append_chronicle_entry(self.state, "chapter", in_prog_title, record.summary)

        patch = {
            "campaign": {
                "current_chapter_number": self.state.campaign.current_chapter_number,
                "current_chapter_title": self.state.campaign.current_chapter_title,
                "current_chapter_summary": self.state.campaign.current_chapter_summary,
                "completed_chapters": [
                    chapter.model_dump(mode="json") for chapter in self.state.campaign.completed_chapters
                ],
                "chronicle_entries": list(self.state.campaign.chronicle_entries),
            },
            "adventure_log": list(self.state.adventure_log),
        }
        if completed:
            patch["characters"] = {
                character.character_id: {
                    "major_experiences": list(character.major_experiences)
                }
                for character in self.state.characters.values()
            }
        return {"chapter": record, "patch": self._route_actor_patch(patch)}

    @staticmethod
    def _lookup_enemy_custom_gear(
        enemy_items: Optional[Dict[str, List[Any]]],
        clean_name: str,
    ) -> tuple[bool, Optional[List[Any]]]:
        if not isinstance(enemy_items, dict) or not enemy_items:
            return False, None
        if clean_name in enemy_items:
            return True, list(enemy_items[clean_name] or [])
        low_target = clean_name.casefold()
        for raw_key, val in enemy_items.items():
            if str(raw_key or "").strip().casefold() == low_target:
                return True, list(val or [])
        stripped_base = re.sub(r"\s*(?:[#第]?\d+|[A-Za-z]|[甲乙丙丁])$", "", clean_name).strip().casefold()
        if stripped_base and stripped_base != low_target:
            for raw_key, val in enemy_items.items():
                if str(raw_key or "").strip().casefold() == stripped_base:
                    return True, list(val or [])
        return False, None

    # Encounter lifecycle.
    def start_encounter(
        self,
        enemy_names: List[str],
        enemy_hp: int = 10,
        enemy_ac: int = 10,
        surprised_refs: Optional[List[str]] = None,
        surprise_reason: str = "",
        clear_previous_scene_actors: bool = False,
        keep_actor_refs: Optional[List[str]] = None,
        enemy_items: Optional[Dict[str, List[Any]]] = None,
    ) -> EncounterState:
        # Starting combat again while an encounter is already active corrupts turn order and enemy HP.
        if self.state.encounter and self.state.encounter.active:
            if self.state.encounter.turn_order_started:
                raise ValueError("Combat already started; surprise cannot restart initiative")
            has_existing_enemies = any(
                not combatant.linked_character_id for combatant in self.state.encounter.combatants.values()
            )
            if has_existing_enemies:
                raise ValueError("An encounter is already active. Use add_enemy for reinforcements instead.")

        if clear_previous_scene_actors:
            from scene_actors import clear_non_companion_scene_actors

            enemy_key_set = {str(n).strip().casefold() for n in (enemy_names or []) if str(n).strip()}
            new_scene_sources = {
                str(actor.source or "").strip()
                for actor in self.state.scene_actors.values()
                if (actor.combatant_id.casefold() in enemy_key_set or actor.name.strip().casefold() in enemy_key_set)
                and str(actor.source or "").strip() not in {"", "scene"}
            }
            same_source_bystanders = [
                actor.combatant_id
                for actor in self.state.scene_actors.values()
                if not actor.is_companion
                and actor.defeat_state == "active"
                and actor.hp_current > 0
                and str(actor.source or "").strip() in new_scene_sources
            ]
            effective_keep = [*(enemy_names or []), *(keep_actor_refs or []), *same_source_bystanders]
            clear_non_companion_scene_actors(self.state, keep_refs=effective_keep)

        surprised_refs = surprised_refs or []
        companion_refs = {
            ref
            for actor in self.state.scene_actors.values()
            if actor.is_companion and actor.defeat_state != "dead"
            for ref in (actor.combatant_id, actor.name)
        }
        valid_refs = set(enemy_names) | set(self.state.characters) | {c.name for c in self.state.characters.values()} | companion_refs
        valid_refs.update(value.combatant_id for value in self.state.scene_actors.values() if value.name in enemy_names or value.combatant_id in enemy_names)
        if any(ref not in valid_refs for ref in surprised_refs) or (surprised_refs and not surprise_reason.strip()):
            raise ValueError("Surprise requires existing participants and an explicit unawareness reason")
        encounter = self._ensure_encounter()

        existing_ally_names = {
            c.name.casefold()
            for c in encounter.combatants.values()
            if c.side in {"party", "ally"}
        }
        for name in enemy_names:
            clean_name = name.strip()
            if not clean_name or clean_name.casefold() in existing_ally_names:
                continue
            has_custom_gear, custom_gear_list = self._lookup_enemy_custom_gear(enemy_items, clean_name)
            replace_all_gear = bool(has_custom_gear and custom_gear_list == [])
            existing = next((value for key, value in self.state.scene_actors.items()
                             if key == clean_name or value.name == clean_name), None)
            if existing:
                from actor_gear import build_actor_inventory
                from storage import MonsterStorage

                combatant = self.state.scene_actors.pop(existing.combatant_id)
                combatant.side = "enemy"
                combatant.initiative = None
                tmpl = None
                if combatant.monster_template_id:
                    tmpl = self.state.monster_templates.get(combatant.monster_template_id) or MonsterStorage().load_monster(
                        combatant.monster_template_id
                    )
                if has_custom_gear or (not combatant.inventory and tmpl):
                    combatant.inventory = build_actor_inventory(
                        template=tmpl,
                        explicit_items=custom_gear_list if has_custom_gear else None,
                        replace_template_items=replace_all_gear,
                        existing_inventory=(combatant.inventory or None) if not replace_all_gear else None,
                    )
            else:
                from actor_gear import build_actor_inventory
                from storage import MonsterStorage

                matched_tmpl = next(
                    (t for t in self.state.monster_templates.values() if t.name == clean_name or t.monster_id == clean_name),
                    None,
                ) or MonsterStorage().find_best_template(clean_name)
                combatant = Combatant(
                    # 参战实例不能用名称slug作ID：中文被清除、长名称被截断时会互相覆盖。
                    combatant_id=random_id("cmb"),
                    name=clean_name,
                    side="enemy",
                    hp_current=enemy_hp,
                    hp_max=enemy_hp,
                    ac=enemy_ac,
                    initiative_bonus=0,
                    monster_template_id=matched_tmpl.monster_id if matched_tmpl else None,
                    inventory=(
                        build_actor_inventory(
                            template=matched_tmpl,
                            explicit_items=custom_gear_list if has_custom_gear else None,
                            replace_template_items=replace_all_gear,
                        )
                        if (matched_tmpl or has_custom_gear)
                        else []
                    ),
                )
            encounter.combatants[combatant.combatant_id] = combatant

        for combatant in encounter.combatants.values():
            combatant.surprised_at_start = combatant.combatant_id in surprised_refs or combatant.name in surprised_refs or combatant.linked_character_id in surprised_refs
            combatant.surprise_reason = surprise_reason if combatant.surprised_at_start else ""
        encounter.active = True
        encounter.round_number = max(1, encounter.round_number)
        self._refresh_initiative_order()
        encounter.current_combatant_id = None
        encounter.turn_order_started = False
        self.state.scene = "combat"
        self.state.campaign.phase = "combat"
        return encounter

    def add_enemy(
        self,
        name: str,
        hp_max: int = 10,
        ac: int = 10,
        initiative_bonus: int = 0,
        side: str = "enemy",
        items: Optional[List[Any]] = None,
        remove_items: Optional[List[str]] = None,
        replace_template_items: bool = False,
    ) -> Combatant:
        from actor_gear import build_actor_inventory
        from storage import MonsterStorage

        encounter = self._ensure_encounter()
        matched_tmpl = next(
            (t for t in self.state.monster_templates.values() if t.name == name or t.monster_id == name),
            None,
        ) or MonsterStorage().find_best_template(name)
        combatant = Combatant(
            combatant_id=random_id("cmb"),
            name=name,
            side=side,
            hp_current=hp_max,
            hp_max=hp_max,
            ac=ac,
            initiative_bonus=initiative_bonus,
            monster_template_id=matched_tmpl.monster_id if matched_tmpl else None,
            inventory=build_actor_inventory(
                template=matched_tmpl,
                explicit_items=items,
                remove_items=remove_items,
                replace_template_items=replace_template_items,
            ),
        )
        encounter.combatants[combatant.combatant_id] = combatant
        encounter.initiative_order.append(combatant.combatant_id)
        self._refresh_initiative_order()
        return combatant

    def add_monster_from_template(
        self,
        monster: MonsterTemplate,
        quantity: int = 1,
        custom_name: str = "",
        hp_override: Optional[int] = None,
        side: str = "enemy",
        items: Optional[List[Any]] = None,
        remove_items: Optional[List[str]] = None,
        replace_template_items: bool = False,
    ) -> List[Combatant]:
        encounter = self._ensure_encounter()
        spawned: List[Combatant] = []
        existing_count = sum(c.monster_template_id == monster.monster_id for c in encounter.combatants.values())

        for index in range(1, max(1, quantity) + 1):
            combatant = self._build_monster_combatant(
                monster=monster,
                encounter_id=encounter.encounter_id,
                index=existing_count + index,
                custom_name=custom_name,
                hp_override=hp_override,
                side=side,
                items=items,
                remove_items=remove_items,
                replace_template_items=replace_template_items,
            )
            encounter.combatants[combatant.combatant_id] = combatant
            encounter.initiative_order.append(combatant.combatant_id)
            spawned.append(combatant)

        self._refresh_initiative_order()
        return spawned

    def remove_combatant(self, identifier: str) -> Optional[Combatant]:
        encounter = self.state.encounter
        if not encounter:
            return None

        combatant = self.get_combatant(identifier)
        if not combatant or combatant.combatant_id not in encounter.combatants:
            return None
        if combatant.linked_character_id:
            raise ValueError("Party members cannot be removed from the encounter with this endpoint")

        previous_order = list(encounter.initiative_order)
        removed_index = previous_order.index(combatant.combatant_id) if combatant.combatant_id in previous_order else -1
        del encounter.combatants[combatant.combatant_id]
        encounter.initiative_order = [combatant_id for combatant_id in previous_order if combatant_id != combatant.combatant_id]

        if encounter.current_combatant_id == combatant.combatant_id:
            if encounter.initiative_order:
                next_index = min(max(removed_index, 0), len(encounter.initiative_order) - 1)
                encounter.current_combatant_id = encounter.initiative_order[next_index]
            else:
                encounter.current_combatant_id = None

        self._refresh_initiative_order()

        if not any(not entry.linked_character_id for entry in encounter.combatants.values()):
            encounter.active = False
            encounter.current_combatant_id = None
            encounter.turn_order_started = False
            self.state.scene = "exploration"
            self.state.campaign.phase = "exploration"

        return combatant

    # Combat resolution helpers.
    def _expand_critical_damage(self, expression: str) -> str:
        match = re.fullmatch(r"(\d+)d(\d+)([\+\-]\d+)?", expression.lower().replace(" ", ""))
        if not match:
            return expression
        dice_count = int(match.group(1)) * 2
        sides = match.group(2)
        modifier = match.group(3) or ""
        return f"{dice_count}d{sides}{modifier}"

    def resolve_attack(self, attacker_ref: str, target_ref: str, attack_bonus: int,
                       damage_expression: str, damage_type: str = "", resolution_mode: str = "normal",
                       roll_mode: str = "normal", attacker_sees_invisible: bool = False,
                       target_sees_invisible: bool = False, range_disadvantage: bool = False,
                       distance_feet: Optional[float] = None) -> Optional[Dict[str, Any]]:
        return self._effect_transaction(self._resolve_attack_base, attacker_ref, target_ref, attack_bonus,
                                        damage_expression, damage_type, resolution_mode, roll_mode,
                                        attacker_sees_invisible, target_sees_invisible, range_disadvantage,
                                        distance_feet)

    def _resolve_attack_base(
        self,
        attacker_ref: str,
        target_ref: str,
        attack_bonus: int,
        damage_expression: str,
        damage_type: str = "",
        resolution_mode: str = "normal",
        roll_mode: str = "normal",
        attacker_sees_invisible: bool = False,
        target_sees_invisible: bool = False,
        range_disadvantage: bool = False,
        distance_feet: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        target_character = self.get_character(target_ref)
        target_combatant = None if target_character else self.get_combatant(target_ref)
        if not target_character and not target_combatant:
            return None

        target = target_character or target_combatant
        from spell_effects import modifiers_for, require_harm_allowed
        require_harm_allowed(self, attacker_ref, target_ref)
        target_ac = target.ac + sum(modifiers_for(self, target_ref, 'ac_bonus'))
        from stealth_rules import actor_for, is_invisible, combine_roll_mode, end_hiding
        attacker = actor_for(self, attacker_ref)
        attacker_conds = self._condition_set(attacker)
        target_conds = self._condition_set(target)
        within_5ft = distance_feet is None or float(distance_feet) <= 5.0
        cond_adv = bool(target_conds & {"blinded", "paralyzed", "petrified", "restrained", "stunned", "unconscious"}) or (
            "prone" in target_conds and within_5ft
        )
        cond_disadv = bool(attacker_conds & {"poisoned", "frightened", "blinded", "prone", "restrained"}) or (
            "prone" in target_conds and not within_5ft
        )
        effective_mode = combine_roll_mode(
            roll_mode,
            advantage=(is_invisible(attacker) and not target_sees_invisible) or cond_adv,
            disadvantage=(is_invisible(target) and not attacker_sees_invisible) or range_disadvantage or cond_disadv,
        )
        penalty = 0
        for expression in modifiers_for(self, target_ref, 'incoming_attack_penalty'):
            with dice_context(kind="effect", actor=target.name, target=self.get_actor_name(attacker_ref), label="防护效果", dc=None):
                amount, _ = DiceRoller.roll(expression)
                penalty += amount
        exhaustion_mod = self.exhaustion_penalty(attacker)
        with dice_context(kind="attack", actor=self.get_actor_name(attacker_ref), target=target.name, label="攻击检定", dc=target_ac):
            natural, attack_total, attack_detail = DiceRoller.roll_d20(attack_bonus - penalty + exhaustion_mod, roll_mode=effective_mode)
        from species_rules import maybe_halfling_luck_reroll
        attacker_char = self.get_character(attacker_ref) or self._concentration_character(attacker_ref)
        natural, attack_total, attack_detail, luck_events = maybe_halfling_luck_reroll(
            attacker_char,
            natural,
            attack_total,
            attack_detail,
            attack_bonus - penalty + exhaustion_mod,
            effective_mode,
            actor_name=self.get_actor_name(attacker_ref),
            label="攻击检定",
            dc=target_ac,
        )
        from d20_bonuses import apply_failed_test
        attack_total, attack_detail, bonus_events = apply_failed_test(
            self,
            attacker_ref,
            attack_total,
            target_ac,
            attack_detail,
            eligible=(natural != 20),
            modifier=attack_bonus - penalty + exhaustion_mod,
            roll_mode=effective_mode,
            natural=natural,
        )
        bonus_events = [*luck_events, *bonus_events]
        natural = next((ev["natural"] for ev in reversed(bonus_events) if "natural" in ev), natural)
        hiding_patch = end_hiding(self, attacker_ref) if attacker and attacker.hiding else {}
        hit = natural == 20 or (natural != 1 and attack_total >= target_ac)
        auto_crit = hit and within_5ft and bool(target_conds & {"paralyzed", "unconscious"})
        critical = natural == 20 or auto_crit
        from roll_capture import annotate_test_roll
        annotate_test_roll(success=hit, natural=natural, critical=critical, total=attack_total, detail=attack_detail)
        from spell_effects import dispatch
        dispatch(self, "attack_roll", source_ref=attacker_ref, target_ref=target_ref)

        damage_total = 0
        damage_detail = ""
        damage_roll = damage_expression
        patch: Dict[str, Any] = hiding_patch
        concentration_check: Optional[Dict[str, Any]] = None
        if hit and damage_expression:
            if critical:
                damage_roll = self._expand_critical_damage(damage_expression)
            with dice_context(kind="damage", actor=self.get_actor_name(attacker_ref), target=target.name, label="攻击伤害", dc=None, critical=critical):
                damage_total, damage_detail = DiceRoller.roll(damage_roll)
            damage_total = max(0, damage_total)
            # 先确定致死/非致死的最终败北状态，再触发持续法术的受伤事件。
            hp_result = self._update_target_hp_base(target_ref, -damage_total, critical=critical)
            if hp_result:
                patch = self._merge_patches(patch, hp_result["patch"])
                target = hp_result["target"]
                concentration_check = hp_result.get("concentration_check")
                if target.hp_current <= 0:
                    defeat_result = None
                    if resolution_mode == "nonlethal":
                        defeat_result = self.set_defeat_state(target_ref, "unconscious")
                    elif resolution_mode == "capture":
                        defeat_result = self.set_defeat_state(target_ref, "captured")
                    elif getattr(target, "defeat_state", "active") != "dead":
                        defeat_result = self.set_defeat_state(target_ref, self._default_zero_hp_state(target_ref))
                    if defeat_result:
                        patch = self._merge_patches(patch, defeat_result["patch"])

        if hit and damage_total > 0:
            dispatch(self, "damage", source_ref=attacker_ref, target_ref=target_ref, amount=damage_total)
            settled = self._settle_spell_effects({"patch": self._route_actor_patch(patch)}, target_ref, damage_total)
            patch = settled["patch"]
        if self.effect_events:
            from spell_effects import effect_patch
            patch = self._merge_patches(patch, effect_patch(self))
        return {
            "attacker_name": self.get_actor_name(attacker_ref),
            "target_name": target.name,
            "target_ac": target_ac,
            "natural": natural,
            "attack_total": attack_total,
            "attack_detail": attack_detail,
            "hit": hit,
            "critical": critical,
            "damage_expression": damage_expression,
            "damage_roll": damage_roll,
            "damage_total": damage_total,
            "damage_detail": damage_detail,
            "damage_type": damage_type,
            "resolution_mode": resolution_mode,
            "roll_mode": effective_mode,
            "target_hp_current": target.hp_current,
            "target_defeat_state": getattr(target, "defeat_state", "active"),
            "concentration_check": concentration_check,
            "effect_events": [*self.effect_events, *bonus_events],
            "patch": self._merge_patches(self._route_actor_patch(patch), {"granted_dice": [b.model_dump(mode="json") for b in self.state.granted_dice]}),
        }

    def roll_skill_check(
        self,
        actor_ref: str,
        skill_name: str,
        modifier: int,
        dc: int = 0,
        roll_mode: str = "normal",
    ) -> Dict[str, Any]:
        from stealth_rules import actor_for, combine_roll_mode
        actor = actor_for(self, actor_ref)
        conds = self._condition_set(actor)
        effective_mode = combine_roll_mode(roll_mode, disadvantage=bool(conds & {"poisoned", "frightened"}))
        effective_mod = modifier + self.exhaustion_penalty(actor)
        with dice_context(kind="skill", actor=self.get_actor_name(actor_ref), label=skill_name, dc=dc if dc > 0 else None):
            natural, total, detail = DiceRoller.roll_d20(effective_mod, roll_mode=effective_mode)
        from species_rules import maybe_halfling_luck_reroll
        actor_char = self.get_character(actor_ref) or self._concentration_character(actor_ref)
        natural, total, detail, luck_events = maybe_halfling_luck_reroll(
            actor_char,
            natural,
            total,
            detail,
            effective_mod,
            effective_mode,
            actor_name=self.get_actor_name(actor_ref),
            label=skill_name,
            dc=dc if dc > 0 else None,
        )
        from d20_bonuses import apply_failed_test
        total, detail, bonus_events = apply_failed_test(
            self,
            actor_ref,
            total,
            dc,
            detail,
            modifier=effective_mod,
            roll_mode=effective_mode,
            natural=natural,
        )
        bonus_events = [*luck_events, *bonus_events]
        natural = next((ev["natural"] for ev in reversed(bonus_events) if "natural" in ev), natural)
        critical_success = natural == 20
        critical_failure = natural == 1
        if critical_success:
            success: Optional[bool] = True
        elif critical_failure:
            success = False
        else:
            success = None if dc <= 0 else (total >= dc)
        degree = (
            "critical_success"
            if critical_success
            else "critical_failure"
            if critical_failure
            else ("success" if success else "failure" if success is False else "unopposed")
        )
        from roll_capture import annotate_test_roll
        annotate_test_roll(
            success=success,
            natural=natural,
            critical=critical_success,
            total=total,
            detail=detail,
        )
        return {
            "bonus_events": bonus_events,
            "patch": {"granted_dice": [b.model_dump(mode="json") for b in self.state.granted_dice]},
            "actor_name": self.get_actor_name(actor_ref),
            "skill_name": skill_name,
            "modifier": effective_mod,
            "dc": dc,
            "natural": natural,
            "total": total,
            "detail": detail,
            "success": success,
            "critical": critical_success,
            "critical_success": critical_success,
            "critical_failure": critical_failure,
            "degree": degree,
            "roll_mode": effective_mode,
        }

    def roll_saving_throw(
        self,
        target_ref: str,
        save_name: str,
        modifier: int,
        dc: int,
        roll_mode: str = "normal",
        *,
        save_context: str = "",
    ) -> Dict[str, Any]:
        from species_rules import maybe_halfling_luck_reroll, species_saving_throw_advantage
        from stealth_rules import actor_for, combine_roll_mode
        target = actor_for(self, target_ref)
        target_char = self.get_character(target_ref) or self._concentration_character(target_ref)
        conds = self._condition_set(target)
        ability_key = ABILITY_ALIAS.get(save_name, save_name).lower()
        if ability_key in {"strength", "dexterity"} and bool(conds & {"paralyzed", "stunned", "unconscious", "petrified"}):
            return {
                "bonus_events": [],
                "patch": {"granted_dice": [b.model_dump(mode="json") for b in self.state.granted_dice]},
                "target_name": self.get_actor_name(target_ref),
                "save_name": save_name,
                "modifier": modifier,
                "dc": dc,
                "natural": 0,
                "total": 0,
                "detail": "因失能/麻痹/昏迷自动失败",
                "success": False,
                "roll_mode": roll_mode,
            }
        sp_adv, sp_adv_reason = species_saving_throw_advantage(
            target_char,
            ability_key,
            save_context=save_context,
            active_conditions=conds,
        )
        effective_mode = combine_roll_mode(
            roll_mode,
            advantage=sp_adv,
            disadvantage=(ability_key == "dexterity" and "restrained" in conds),
        )
        effective_mod = modifier + self.exhaustion_penalty(target)
        with dice_context(kind="save", actor=self.get_actor_name(target_ref), label=save_name, dc=dc):
            natural, total, detail = DiceRoller.roll_d20(effective_mod, roll_mode=effective_mode)
        natural, total, detail, luck_events = maybe_halfling_luck_reroll(
            target_char,
            natural,
            total,
            detail,
            effective_mod,
            effective_mode,
            actor_name=self.get_actor_name(target_ref),
            label=save_name,
            dc=dc,
        )
        from d20_bonuses import apply_failed_test
        total, detail, bonus_events = apply_failed_test(
            self,
            target_ref,
            total,
            dc,
            detail,
            modifier=effective_mod,
            roll_mode=effective_mode,
            natural=natural,
        )
        bonus_events = [*luck_events, *bonus_events]
        if sp_adv_reason:
            bonus_events.append({"kind": "species_save_advantage", "reason": sp_adv_reason})
        natural = next((ev["natural"] for ev in reversed(bonus_events) if "natural" in ev), natural)
        critical_success = natural == 20
        critical_failure = natural == 1
        success = True if critical_success else False if critical_failure else (total >= dc)
        degree = (
            "critical_success"
            if critical_success
            else "critical_failure"
            if critical_failure
            else ("success" if success else "failure")
        )
        from roll_capture import annotate_test_roll
        annotate_test_roll(
            success=success,
            natural=natural,
            critical=critical_success,
            total=total,
            detail=detail,
        )
        return {
            "bonus_events": bonus_events,
            "patch": {"granted_dice": [b.model_dump(mode="json") for b in self.state.granted_dice]},
            "target_name": self.get_actor_name(target_ref),
            "save_name": save_name,
            "modifier": effective_mod,
            "dc": dc,
            "natural": natural,
            "total": total,
            "detail": detail,
            "success": success,
            "critical": critical_success,
            "critical_success": critical_success,
            "critical_failure": critical_failure,
            "degree": degree,
            "roll_mode": effective_mode,
        }

    def set_initiative(self, identifier: str, initiative: int) -> Optional[Combatant]:
        combatant = self.get_combatant(identifier)
        if not combatant:
            character = self.get_character(identifier)
            if not character:
                return None
            encounter = self._ensure_encounter()
            combatant = encounter.combatants.get(stable_id("cmb", f"{character.character_id}-party"))
        if not combatant:
            return None

        combatant.initiative = initiative
        self._refresh_initiative_order()
        self._start_turn_order_if_ready()
        # 初始化由 _start_turn_order_if_ready 处理；编辑/重掷先攻不能重开当前动作槽。
        return combatant

    def roll_initiative(self, identifier: str) -> Optional[Dict[str, Any]]:
        combatant = self.get_combatant(identifier)
        if not combatant:
            character = self.get_character(identifier)
            if character:
                encounter = self._ensure_encounter()
                combatant = encounter.combatants.get(stable_id("cmb", f"{character.character_id}-party"))
        if not combatant:
            return None

        from stealth_rules import is_invisible, combine_roll_mode
        surprised = combatant.surprised_at_start and not self.state.encounter.turn_order_started
        roll_mode = combine_roll_mode(advantage=is_invisible(combatant), disadvantage=surprised or self.is_incapacitated(combatant))
        reasons = [reason for reason, active in (("躲藏或隐形", is_invisible(combatant)), ("开战被突袭", surprised), ("失能", self.is_incapacitated(combatant))) if active]
        init_mod = combatant.initiative_bonus + self.exhaustion_penalty(combatant)
        expression = f"1d20{init_mod:+d}" if init_mod else "1d20"
        with dice_context(kind="initiative", actor=combatant.name, label="先攻", dc=None, reason="、".join(reasons)):
            _, total, detail = DiceRoller.roll_d20(init_mod, roll_mode)
        combatant.initiative_roll_mode = roll_mode
        combatant.initiative = total
        self._refresh_initiative_order()
        self._start_turn_order_if_ready()
        # 初始化由 _start_turn_order_if_ready 处理；编辑/重掷先攻不能重开当前动作槽。
        return {"combatant": combatant, "total": total, "detail": detail, "expression": expression, "roll_mode": roll_mode}

    @staticmethod
    def format_death_save_summary(result: Dict[str, Any]) -> str:
        outcome_text = {
            "critical_recovery": "自然 20！恢复 1 点生命值并恢复意识",
            "critical_failure": "自然 1！记录 2 次失败",
            "success": "成功",
            "failure": "失败",
            "dead": "三次失败 -> 角色阵亡",
            "stabilized": "三次成功 -> 伤势稳定",
        }.get(result["outcome"], result["outcome"])
        return (
            f"{result['character_name']} 死亡豁免 {result['total']} -> {outcome_text} "
            f"(成功 {result['death_save_successes']}/3，失败 {result['death_save_failures']}/3)"
        )

    def _combatant_needs_death_save(self, combatant: Optional[Combatant]) -> bool:
        if not combatant or not combatant.linked_character_id:
            return False
        character = self.state.characters.get(combatant.linked_character_id)
        if not character:
            return False
        if character.hp_current > 0 or character.defeat_state != "unconscious" or character.is_stable:
            return False
        encounter = self.state.encounter
        if encounter and encounter.active:
            if encounter.auto_death_save_rounds.get(character.character_id) == encounter.round_number:
                return False
        return True

    def _maybe_grant_champion_heroic_warrior(self, combatant: Optional[Combatant]) -> bool:
        """D&D 5e 2024 战士『勇士（Champion）』10 级特性【英雄斗士】：战斗中自己回合开始时若没有英雄激励，自动获得之。"""
        if not combatant or not combatant.linked_character_id or not self._combatant_can_take_turn(combatant):
            return False
        character = self.state.characters.get(str(combatant.linked_character_id))
        if not character or character.inspiration:
            return False
        is_fighter = str(character.class_name or "").strip().casefold() in {"fighter", "战士"}
        is_champion = (
            str(character.subclass_id or "").strip().casefold() == "champion"
            or str(character.subclass_name or "").strip().casefold() in {"champion", "勇士"}
        )
        if not (is_fighter and int(character.level or 1) >= 10 and is_champion):
            return False
        character.inspiration = True
        self.effect_events.append(
            {
                "type": "heroic_warrior_inspiration",
                "character_id": character.character_id,
                "character_name": character.name,
                "summary": f"{character.name} 触发【英雄斗士】获得英雄激励",
            }
        )
        return True

    def _maybe_settle_turn_death_save(self, combatant: Optional[Combatant]) -> Optional[Dict[str, Any]]:
        if not combatant or not self._combatant_needs_death_save(combatant):
            return None
        encounter = self.state.encounter
        char_id = str(combatant.linked_character_id)
        ds = self.roll_death_save(char_id)
        if encounter and encounter.active:
            encounter.auto_death_save_rounds[char_id] = encounter.round_number
        summary = self.format_death_save_summary(ds)
        self.effect_events.append(
            {
                "type": "death_save",
                "summary": summary,
                **{k: v for k, v in ds.items() if k != "patch"},
            }
        )
        return ds

    def advance_turn(self) -> Optional[Combatant]:
        if (self.state.active_spell_effects or self.state.granted_dice) and self.state.encounter and self.state.encounter.active:
            from spell_effects import advance_with_effects
            return self._effect_transaction(advance_with_effects, self)
        encounter = self.state.encounter
        if not encounter or not encounter.initiative_order:
            return None

        if not encounter.turn_order_started:
            if self._start_turn_order_if_ready():
                return encounter.get_current_combatant()
            return None

        order = list(encounter.initiative_order)
        current_id = encounter.current_combatant_id
        cursor = order.index(current_id) if current_id in order else -1
        for offset in range(1, len(order) + 1):
            index = (cursor + offset) % len(order)
            if index == 0 and cursor >= 0:
                encounter.round_number += 1
                self.state.rules_time_seconds += 6
            next_actor = encounter.combatants.get(order[index])
            if not next_actor:
                continue
            encounter.current_combatant_id = next_actor.combatant_id
            if next_actor.defeat_state != "dead":
                self._reset_turn_action_state(encounter)
            self._maybe_settle_turn_death_save(next_actor)
            if self._combatant_can_take_turn(next_actor):
                self._maybe_grant_champion_heroic_warrior(next_actor)
                return next_actor

        encounter.current_combatant_id = None
        return None

    # Encounter summaries feed logs, HTTP responses, and DM context.
    def summarize_encounter(self) -> Dict[str, Any]:
        encounter = self.state.encounter
        if not encounter:
            return {
                "encounter_id": "",
                "round_number": 0,
                "party_count": len(self.state.characters),
                "party_hp_total": sum(character.hp_current for character in self.state.characters.values()),
                "enemy_total": 0,
                "enemy_defeated": 0,
                "enemy_remaining": 0,
                "enemy_dead": 0,
                "enemy_unconscious": 0,
                "enemy_captured": 0,
                "ally_total": 0,
                "ally_remaining": 0,
            }

        party_hp_total = sum(character.hp_current for character in self.state.characters.values())
        enemies = [combatant for combatant in encounter.combatants.values() if combatant.side == "enemy"]
        allies = [combatant for combatant in encounter.combatants.values() if combatant.side == "ally"]
        enemy_dead = sum(1 for combatant in enemies if combatant.defeat_state == "dead")
        enemy_unconscious = sum(1 for combatant in enemies if combatant.defeat_state == "unconscious")
        enemy_captured = sum(1 for combatant in enemies if combatant.defeat_state == "captured")
        enemy_defeated = sum(
            1 for combatant in enemies if combatant.defeat_state != "active" or combatant.hp_current <= 0
        )

        return {
            "encounter_id": encounter.encounter_id,
            "round_number": encounter.round_number,
            "party_count": len(self.state.characters),
            "party_hp_total": party_hp_total,
            "enemy_total": len(enemies),
            "enemy_defeated": enemy_defeated,
            "enemy_remaining": sum(
                1 for combatant in enemies if combatant.hp_current > 0 and combatant.defeat_state == "active"
            ),
            "enemy_dead": enemy_dead,
            "enemy_unconscious": enemy_unconscious,
            "enemy_captured": enemy_captured,
            "ally_total": len(allies),
            "ally_remaining": sum(1 for combatant in allies if combatant.hp_current > 0),
        }

    def build_encounter_end_summary(self, summary: Dict[str, Any]) -> str:
        parts = [
            f"遭遇在第 {summary['round_number']} 轮结束",
            f"队伍 HP 合计 {summary['party_hp_total']}",
        ]
        if summary["enemy_total"] > 0:
            parts.append(
                f"敌人被击败 {summary['enemy_defeated']}/{summary['enemy_total']}"
            )
            nonlethal_parts = []
            if summary.get("enemy_dead", 0) > 0:
                nonlethal_parts.append(f"死亡 {summary['enemy_dead']}")
            if summary.get("enemy_unconscious", 0) > 0:
                nonlethal_parts.append(f"昏迷 {summary['enemy_unconscious']}")
            if summary.get("enemy_captured", 0) > 0:
                nonlethal_parts.append(f"被俘 {summary['enemy_captured']}")
            if nonlethal_parts:
                parts.append(", ".join(nonlethal_parts))
        if summary["ally_total"] > 0:
            parts.append(f"盟友剩余 {summary['ally_remaining']}/{summary['ally_total']}")
        return " | ".join(parts)

    def finalize_encounter(self) -> Optional[Dict[str, Any]]:
        encounter = self.state.encounter
        if not encounter:
            return None

        summary_payload = self.summarize_encounter()
        ended_encounter = self.end_encounter()
        if not ended_encounter:
            return None

        summary = self.build_encounter_end_summary(summary_payload)
        self.append_adventure_log(summary)
        from chronicle import append_chronicle_entry
        append_chronicle_entry(self.state, "combat", "战斗结束", summary)
        return {
            "encounter": ended_encounter,
            "summary": summary,
            "summary_payload": summary_payload,
            "adventure_log_entry": summary,
        }

    def end_encounter(self) -> Optional[EncounterState]:
        encounter = self.state.encounter
        if not encounter:
            return None

        encounter.active = False
        encounter.current_combatant_id = None
        encounter.turn_order_started = False
        self.state.scene = "exploration"
        self.state.campaign.phase = "exploration"
        return encounter

    def get_recent_history(self, limit: int = 12, *, anchored: bool = False) -> str:
        if anchored:
            from context_compact import render_anchored_recent_history

            rendered, _ = render_anchored_recent_history(self.state)
            return rendered

        raw_visible = [msg for msg in self.state.chat_history if msg.kind != "tool_result"]
        visible_history = raw_visible[-limit:]
        if not visible_history:
            return "No previous visible conversation."

        lines = []
        for message in visible_history:
            role = message.role.upper()
            lines.append(f"{role}: {message.content}")
        return "\n".join(lines)

    def get_live_tactical_delta(self) -> str:
        """为回合内工具步生成紧凑的尾部实时战术快照，避免重写首部 SystemMessage 破坏 KV Cache。"""
        from chronicle import format_campaign_time

        parts = [f"场景={self.state.scene} | 时间={format_campaign_time(self.state.rules_time_seconds)}"]
        for char in self.state.characters.values():
            conds = ", ".join(self._library.localize_game_terms(s) for s in char.status_effects) if char.status_effects else "正常"
            if char.hiding:
                conds += f", 躲藏(DC {char.hiding.stealth_total})"
            if char.concentration_spell:
                conds += f", 专注:{char.concentration_spell}"
            slots = ",".join(
                f"{lvl}环:{max(0, s.total - s.used)}/{s.total}"
                for lvl, s in sorted(char.spells.slots.items(), key=lambda x: int(x[0]))
                if s.total > 0
            )
            slot_str = f" | 法术位[{slots}]" if slots else ""
            parts.append(f"- {char.name}: HP {char.hp_current}/{char.hp_max}, AC {char.ac}, 状态[{conds}]{slot_str}")
        for comp in self.state.scene_actors.values():
            if not comp.is_companion:
                continue
            comp_conds = ", ".join(self._library.localize_game_terms(s) for s in comp.status_effects) if comp.status_effects else "正常"
            parts.append(f"- 同行盟友 {comp.name}[{comp.combatant_id}]: HP {comp.hp_current}/{comp.hp_max}, AC {comp.ac}, 状态[{comp_conds}]")
        if self.state.encounter and self.state.encounter.active:
            enc = self.state.encounter
            cur = enc.get_current_combatant()
            cur_label = f"{cur.name}({cur.side})" if cur else "未定"
            max_atks = self.max_attacks_per_action(cur) if cur else 1
            atk_progress = (
                f" | 本回合攻击次数={enc.turn_attacks_used}/{max(max_atks, int(enc.turn_attacks_max or 1))}"
                if (max_atks > 1 or int(enc.turn_attacks_used or 0) > 0)
                else ""
            )
            parts.append(
                f"- 战斗第 {enc.round_number} 轮 | 当前行动者={cur_label} | 本回合主动作已用={enc.turn_action_used}{atk_progress}"
            )
            for cid in enc.initiative_order:
                c = enc.combatants.get(cid)
                if c and not c.linked_character_id:
                    c_cond = ",".join(c.status_effects) if c.status_effects else "正常"
                    parts.append(
                        f"  · {c.name}[{c.combatant_id}]({c.side}): HP {c.hp_current}/{c.hp_max}, AC {c.ac}, 先攻 {c.initiative}, {c.defeat_state}, {c_cond}"
                    )
        return "\n".join(parts)

    def _format_character_inventory_summary(self, character: Character) -> str:
        from rules_catalog import RuleCatalog

        catalog = RuleCatalog()
        parts: List[str] = []
        for raw_item in character.inventory:
            qty = int(raw_item.quantity or 0)
            if qty <= 0:
                continue
            item = catalog.enrich_inventory_item(character, raw_item)
            label = self._library.localize_game_terms(item.name)
            qty_suffix = f"×{qty}" if (qty > 1 or item.type == "currency") else ""
            meta: List[str] = []
            if item.is_equipped:
                meta.append("已装备")
            if item.damage_expression:
                dmg_type = self._library.localize_game_terms(item.damage_type) if item.damage_type else ""
                meta.append(f"{item.damage_expression}{dmg_type}")
            elif item.healing_expression:
                meta.append(f"治疗{item.healing_expression}")
            elif item.type == "scroll" and item.spell_name:
                lvl = f"{item.spell_level}环:" if item.spell_level is not None else ""
                meta.append(f"{lvl}{item.spell_name}")
            meta_suffix = f"({'/'.join(meta)})" if meta else ""
            parts.append(f"{label}{qty_suffix}{meta_suffix}")
        return ", ".join(parts) if parts else "无"

    def get_state_summary(self) -> str:
        # The DM prompt gets a compact but stateful snapshot instead of raw JSON.
        from chronicle import format_campaign_time
        active = self.state.get_active_char()
        controller_entries = [
            f"{c.name}: {'player' if self.state.is_player_controlled(c.character_id) else 'DM'}"
            for c in self.state.characters.values()
        ]
        for comp in self.state.scene_actors.values():
            if comp.is_companion:
                controller_entries.append(
                    f"{comp.name}(同行盟友): {'player' if self.state.is_player_controlled(comp.combatant_id) else 'DM'}"
                )
        lines = [
            f"Scene: {self.state.scene}",
            f"Campaign Time: {format_campaign_time(self.state.rules_time_seconds)}",
            f"Turn: {self.state.turn_number}",
            f"Title: {self.state.title or self.state.game_id or 'Untitled Adventure'}",
            "Party combat controllers: " + ", ".join(controller_entries),
        ]

        for bonus in self.state.granted_dice:
            if bonus.expires_at_seconds > self.state.rules_time_seconds:
                lines.append(f"Granted die: {self.get_actor_name(bonus.target_id)} holds {bonus.expression} Bardic Inspiration from {self.get_actor_name(bonus.source_id)}; expires in {bonus.expires_at_seconds-self.state.rules_time_seconds}s. Failed D20 tests handle consumption automatically or pause for the player's decision.")
        selected_adventure = self.state.campaign.selected_adventure()
        if selected_adventure:
            lines.append(f"Selected Adventure: {selected_adventure.title}")
            if selected_adventure.summary and self.state.turn_number == 0:
                lines.append(f"Adventure Summary: {selected_adventure.summary}")
            if selected_adventure.opening_scene and self.state.turn_number == 0:
                lines.append(f"Opening Scene Cue: {selected_adventure.opening_scene}")
        if self.state.campaign.current_chapter_title:
            lines.append(
                f"Current Chapter: {self.state.campaign.current_chapter_number or '?'} - "
                f"{self.state.campaign.current_chapter_title}"
            )
            if self.state.campaign.current_chapter_summary:
                lines.append(f"Chapter Summary: {self.state.campaign.current_chapter_summary}")
        if self.state.campaign.completed_chapters:
            lines.append(f"Completed Chapters: {len(self.state.campaign.completed_chapters)}")

        if active:
            from species_rules import compute_species_profile

            active_sp = compute_species_profile(active, library=self._library)
            active_sp_label = (
                f"{active_sp['species_display']}（{active_sp['subspecies_display']}）"
                if active_sp["subspecies_display"]
                else active_sp["species_display"]
            )
            active_class = self._library.localize_game_terms(active.class_name)
            active_gender = f"{active.gender} · " if active.gender else ""
            lines.append(f"Active Character: {active.name} ({active_gender}{active_sp_label} · {active_class} Lv.{active.level})")

        if self.state.monster_templates:
            from actor_gear import format_template_gear_brief

            lines.append("Game-scoped monster templates:")
            for monster in list(self.state.monster_templates.values())[:8]:
                gear_brief = format_template_gear_brief(monster)
                gear_part = f" | 默认装备(可微调): {gear_brief}" if gear_brief else ""
                lines.append(
                    (
                        f"- {monster.name} [{monster.monster_id}] | "
                        f"{monster.creature_type} | CR {monster.challenge_rating} | "
                        f"HP {monster.hp_max} | AC {monster.ac}{gear_part}"
                    )
                )

        if not self.state.characters:
            lines.append("Party: none")
        else:
            lines.append("Party:")
            for character in self.state.characters.values():
                statuses = (
                    ", ".join(self._library.localize_game_terms(status) for status in character.status_effects)
                    if character.status_effects
                    else "正常"
                )
                class_name = self._library.localize_game_terms(character.class_name)
                if character.hiding:
                    statuses += f", 躲藏（发现DC {character.hiding.stealth_total}，{character.hiding.cover}）"
                prepared_spell_names = self._library.normalize_spell_names(character.spells.prepared[:8])
                prepared_spells = ", ".join(prepared_spell_names) if prepared_spell_names else "无"
                hit_dice_rem = character.level if character.hit_dice_remaining is None else character.hit_dice_remaining
                extra_bits = [f"Hit Dice {hit_dice_rem}/{character.level}d{character.hit_die_size}"]
                if character.exhaustion_level > 0:
                    extra_bits.append(f"Exhaustion Lv.{character.exhaustion_level} (-{2 * character.exhaustion_level} D20)")
                if character.inspiration:
                    extra_bits.append("Heroic Inspiration: Available")
                if int(character.pending_level_ups or 0) > 0:
                    extra_bits.append(f"Pending Level-Ups: {character.pending_level_ups}")
                from species_rules import character_all_feat_names, compute_species_profile

                sp_prof = compute_species_profile(character, library=self._library)
                sp_label = (
                    f"{sp_prof['species_display']}（{sp_prof['subspecies_display']}）"
                    if sp_prof["subspecies_display"]
                    else sp_prof["species_display"]
                )
                if sp_prof["darkvision_feet"] > 0:
                    extra_bits.append(f"黑暗视觉 {sp_prof['darkvision_feet']}尺")
                if sp_prof["damage_resistances_display"]:
                    extra_bits.append(f"抗性: {'、'.join(sp_prof['damage_resistances_display'])}")
                all_feats = character_all_feat_names(character)
                if all_feats:
                    extra_bits.append(
                        "Feats: " + ", ".join(self._library.localize_game_terms(f) for f in all_feats)
                    )
                if character.defeat_state == "unconscious" and character.hp_current <= 0:
                    if character.is_stable:
                        extra_bits.append("Death Saves: Stable")
                    else:
                        extra_bits.append(f"Death Saves: {character.death_save_successes}/3 succ, {character.death_save_failures}/3 fail")
                gender_part = f"性别 {character.gender} | " if character.gender else ""
                lines.append(
                    (
                        f"- {character.name} [{character.character_id}] | "
                        f"{gender_part}种族 {sp_label} | {class_name} Lv.{character.level} | "
                        f"HP {character.hp_current}/{character.hp_max} | AC {character.ac} | Speed {character.speed}ft | "
                        f"Init Bonus {character.initiative_bonus:+d} | "
                        f"{' | '.join(extra_bits)} | "
                        f"Defeat State: {character.defeat_state} | "
                        f"Status: {statuses} | Concentration: {self._library.normalize_spell_name(character.concentration_spell) if character.concentration_spell else 'none'} | Prepared Spells: {prepared_spells}"
                    )
                )
                trait_labels = [
                    str(t.get("name_display") or t.get("name") or "")
                    for t in sp_prof["species_traits"]
                    if not t.get("pending_choice")
                ]
                if trait_labels:
                    lines.append(f"  Species Traits ({character.name}): {' | '.join(trait_labels)}")
                persona_bits = [
                    label_val
                    for label_val in (
                        f"外貌: {character.appearance}" if character.appearance else "",
                        f"性格/口癖: {character.personality}" if character.personality else "",
                        f"背景/执念: {character.backstory}" if character.backstory else "",
                    )
                    if label_val
                ]
                if persona_bits:
                    lines.append(f"  Persona ({character.name}): {' | '.join(persona_bits)}")
                lines.append(f"  Inventory ({character.name}): {self._format_character_inventory_summary(character)}")

        for character in self.state.characters.values():
            if character.class_features:
                lines.append(f"{character.name} subclass: {character.subclass_name or 'none'}; class features: "
                             + "; ".join(f"Lv.{feature['level']} {feature['name']}" for feature in character.class_features))

        active_companions = [v for v in self.state.scene_actors.values() if v.is_companion]
        non_companion_actors = [v for v in self.state.scene_actors.values() if not v.is_companion]
        if active_companions:
            lines.append("Active Companions (temporary allies travelling with party; automatically join combat as side='ally'):")
            for comp in active_companions:
                ctrl = "player" if self.state.is_player_controlled(comp.combatant_id) else "DM"
                role_part = f" | role: {comp.companion_role}" if comp.companion_role else ""
                tmpl_part = f" | template: {comp.monster_template_id}" if comp.monster_template_id else ""
                inv_summary = self._format_character_inventory_summary(comp)
                lines.append(
                    f"- {comp.name} [{comp.combatant_id}] | controller={ctrl} | {comp.creature_type}{tmpl_part}{role_part} | "
                    f"HP {comp.hp_current}/{comp.hp_max} | AC {comp.ac} | Init {comp.initiative_bonus:+d} | "
                    f"saves {comp.saving_throws} | conditions {comp.status_effects} | Inventory: {inv_summary}"
                )
        if non_companion_actors:
            lines.append("Established scene actors (not automatically in combat; inventory hidden from player UI):")
            for value in non_companion_actors:
                inv_summary = self._format_character_inventory_summary(value)
                lines.append(
                    f"- {value.name} [{value.combatant_id}] | {value.creature_type} | HP {value.hp_current}/{value.hp_max} | "
                    f"AC {value.ac} | saves {value.saving_throws} | conditions {value.status_effects} | Inventory: {inv_summary}"
                )

        if self.state.encounter and self.state.encounter.combatants:
            encounter = self.state.encounter
            lines.append(
                f"Encounter: active={encounter.active} round={encounter.round_number} "
                f"id={encounter.encounter_id} started={encounter.turn_order_started}"
            )
            current = encounter.get_current_combatant()
            if current and encounter.active:
                lines.append(f"Current Combatant: {current.name} ({current.side})")
            elif encounter.active:
                lines.append("Current Combatant: none yet (initiative not finalized)")
            else:
                lines.append("Previous encounter ended; retained references below are not an active turn order.")
            for combatant_id in encounter.initiative_order or list(encounter.combatants.keys()):
                combatant = encounter.combatants.get(combatant_id)
                if not combatant:
                    continue
                statuses = ", ".join(combatant.status_effects) if combatant.status_effects else "Normal"
                if combatant.hiding:
                    statuses += f", Hide (detection DC {combatant.hiding.stealth_total})"
                if combatant.surprised_at_start:
                    statuses += ", surprised at combat start (initiative only; no skipped turn)"
                initiative = combatant.initiative if combatant.initiative is not None else "?"
                inv_part = (
                    f" | Inventory: {self._format_character_inventory_summary(combatant)}"
                    if not combatant.linked_character_id and combatant.inventory
                    else ""
                )
                lines.append(
                    (
                        f"- Combatant {combatant.name} [{combatant.combatant_id}] | "
                        f"{combatant.side} | HP {combatant.hp_current}/{combatant.hp_max} | "
                        f"AC {combatant.ac} | Initiative {initiative} | "
                        f"Defeat State: {combatant.defeat_state} | Status: {statuses}{inv_part}"
                    )
                )
            if encounter.active:
                seen_template_ids: set[str] = set()
                monster_store = None
                for combatant in encounter.combatants.values():
                    if combatant.linked_character_id or combatant.defeat_state != "active" or combatant.hp_current <= 0:
                        continue
                    mid = str(combatant.monster_template_id or "").strip()
                    if not mid or mid in seen_template_ids:
                        continue
                    seen_template_ids.add(mid)
                    tmpl = self.state.monster_templates.get(mid)
                    if tmpl is None:
                        if monster_store is None:
                            from storage import MonsterStorage
                            monster_store = MonsterStorage()
                        tmpl = monster_store.load_monster(mid)
                    if tmpl is None:
                        continue
                    sec_parts: List[str] = []
                    for label_cn, field_name in (("动作", "actions"), ("附赠", "bonus_actions"), ("特性", "traits")):
                        entries = getattr(tmpl, field_name, None) or []
                        if entries:
                            brief = "; ".join(
                                f"{e.name}({str(e.description).strip()[:90]})" if getattr(e, "description", "") else e.name
                                for e in entries[:3]
                            )
                            sec_parts.append(f"{label_cn}[{brief}]")
                    if sec_parts:
                        lines.append(f"  Statblock [{tmpl.monster_id}] ({tmpl.name}): {' | '.join(sec_parts)}")

        if self.state.active_spell_effects:
            lines.append("Authoritative ongoing spell effects (repeat saves are automatic):")
            for effect in self.state.active_spell_effects:
                repeat = ', '.join(f'{event}={mode}' for event, mode in effect.repeat_saves.items()) or 'none'
                initial_save = f'initial {effect.save_name} save already resolved (DC {effect.save_dc})' if effect.save_name else 'no initial saving throw required'
                lines.append(f"- {effect.spell_name} [{effect.effect_id}]: {self.get_actor_name(effect.caster_id)} [{effect.caster_id}] -> {self.get_actor_name(effect.target_id)} [{effect.target_id}]; {', '.join(effect.conditions)}; concentration={'required' if effect.requires_concentration else 'not required'}; remaining {max(0, effect.expires_at_seconds-self.state.rules_time_seconds)}s; {initial_save}; repeat saves: {repeat}; end events: {effect.end_events}; game-time {self.state.rules_time_seconds}s.")
        if self.state.adventure_log:
            lines.append("Recent adventure log:")
            for entry in self.state.adventure_log[-5:]:
                lines.append(f"- {entry}")

        if self.state.evidence_records:
            lines.append("Recent evidence:")
            for record in self.state.evidence_records[-5:]:
                lines.append(
                    f"- {record.title} [{record.evidence_id}] | holder={record.holder_character_id or 'none'} | "
                    f"source={record.source_ref or record.location or 'unknown'}"
                )

        if self.state.search_records:
            lines.append("Recent searches:")
            for record in self.state.search_records[-5:]:
                lines.append(
                    f"- search {record.search_id} | searcher={record.searcher_character_id or 'none'} | "
                    f"target={record.target_ref or 'unknown'} | items={', '.join(record.recovered_items) or 'none'}"
                )

        return "\n".join(lines)
