"""Agent 与本地 API 共用的施法记账和法术攻击结算。"""

from uuid import uuid4
import re

from game_logic import GameLogic
from models import GameState, SpellAttackCast
from rules_catalog import RuleCatalog


def spell_turn_key(state: GameState) -> str:
    encounter = state.encounter
    if encounter and encounter.active:
        return f"{encounter.encounter_id}:{encounter.round_number}:{encounter.current_combatant_id}"
    return f"exploration:{state.turn_number}"


def get_attack_cast(state: GameState, caster_ref: str, cast_id: str) -> SpellAttackCast:
    logic = GameLogic(state)
    caster = logic.get_character(caster_ref) or logic._concentration_character(caster_ref)
    cast = next((item for item in state.pending_spell_attacks if item.cast_id == cast_id), None)
    if not caster or not cast or cast.caster_id != caster.character_id:
        raise ValueError("Spell attack requires this caster's successful cast_id")
    if cast.turn_key != spell_turn_key(state) or cast.attacks_remaining <= 0:
        raise ValueError("Spell attack cast_id has expired or was already resolved")
    logic.require_actor_capable(caster_ref)
    return cast


def _cast_spell_bookkeeping(state: GameState, rules: RuleCatalog, caster_ref: str, spell_name: str, slot_level: int = 0, *, as_ritual: bool = False):
    logic = GameLogic(state)
    caster = logic.get_character(caster_ref) or logic._concentration_character(caster_ref)
    if not caster:
        raise ValueError(f"Spell caster not found: {caster_ref}")
    if as_ritual:
        details = rules.library.get_spell_details(spell_name)
        if not details:
            raise ValueError(f"Unknown spell: {spell_name}")
        canonical_name = str(details.get("name") or spell_name).strip()
        if not details.get("ritual"):
            raise ValueError(f"{canonical_name} 不是仪式法术，无法以仪式施放。")
        if state.encounter and state.encounter.active:
            raise ValueError("战斗中无法以仪式施放法术（需要额外 10 分钟）。")
        if canonical_name not in rules.library.normalize_spell_names(caster.spells.prepared):
            raise ValueError(f"Spell not prepared or known: {canonical_name}")
        resolved_slot = 0
    else:
        validation = rules.can_cast_spell(caster, spell_name, slot_level or None)
        if not validation["ok"]:
            raise ValueError(validation["error"])
        details = validation["spell"]
        canonical_name = str(validation["spell_name"])
        resolved_slot = int(validation["resolved_slot_level"])
        free_cast_resource = str(validation.get("free_cast_resource") or "")
        effective_cast_level = int(validation.get("effective_cast_level") or resolved_slot or int(details.get("level") or 0))
    if as_ritual:
        free_cast_resource = ""
        effective_cast_level = int(details.get("level") or 0)
    cost = "free" if as_ritual else rules.spell_action_cost(details)
    logic.require_actor_slot_available(caster.character_id, cost, "cast_spell")
    profile = rules.get_spell_attack_profile(caster, canonical_name, effective_cast_level)
    previous = caster.concentration_spell
    if not as_ritual:
        if free_cast_resource and free_cast_resource in caster.resources:
            caster.resources[free_cast_resource].current_value = max(
                0, int(caster.resources[free_cast_resource].current_value) - 1
            )
        else:
            rules.consume_spell_slot(caster, resolved_slot)
    from spell_effects import dispatch, advance_time as advance_spell_time
    if as_ritual:
        advance_spell_time(logic, 600)
    dispatch(logic, "cast_spell", source_ref=caster.character_id)
    if details.get("concentration"):
        from spell_effects import end_concentration
        end_concentration(logic, caster.character_id, "改为维持新的专注法术")
        caster.concentration_spell = canonical_name
        caster.concentration_spell_level = int(details.get("level") or 0)
    action_patch = logic.mark_actor_slot_used(caster.character_id, cost, "cast_spell")
    components = details.get("components", "")
    verbal = bool(components.get("v")) if isinstance(components, dict) else bool(re.search(r"\bV\b|\bverbal\b|言语", str(components), re.IGNORECASE))
    if verbal and caster.hiding:
        from stealth_rules import end_hiding
        action_patch = GameLogic._merge_patches(action_patch, end_hiding(logic, caster.character_id))
    state.pending_spell_attacks = [item for item in state.pending_spell_attacks if item.turn_key == spell_turn_key(state)]
    cast = None
    if profile:
        cast = SpellAttackCast(
            cast_id=uuid4().hex, caster_id=caster.character_id, spell_name=canonical_name,
            turn_key=spell_turn_key(state), action_cost=cost, attack_bonus=profile["attack_bonus"],
            damage_expression=profile["damage_expression"], damage_types=profile["damage_types"],
            attacks_remaining=profile["attack_count"],
        )
        state.pending_spell_attacks.append(cast)
    payload = {
        "caster_id": caster.character_id, "caster_name": caster.name, "spell_name": canonical_name,
        "requested_spell_name": spell_name, "spell_level": int(details.get("level") or 0),
        "resolved_slot_level": resolved_slot, "action_cost": cost,
        "free_cast_resource": free_cast_resource,
        "concentration": bool(details.get("concentration")),
        "desc": str(details.get("desc") or details.get("description") or ""),
        "previous_concentration_spell": previous, "current_concentration_spell": caster.concentration_spell,
        "remaining_slots": {level: {"total": slot.total, "used": slot.used} for level, slot in caster.spells.slots.items()},
        "cast_id": cast.cast_id if cast else "", "attack_count": cast.attacks_remaining if cast else 0,
        "damage_types": cast.damage_types if cast else [],
        "effect_events": list(logic.effect_events),
    }
    from spell_effects import effect_patch
    return payload, GameLogic._merge_patches(action_patch, effect_patch(logic), {
        "characters": {caster.character_id: {
            "spells": caster.spells.model_dump(mode="json"), "concentration_spell": caster.concentration_spell,
            "concentration_spell_level": caster.concentration_spell_level,
            "resources": {k: v.model_dump(mode="json") for k, v in caster.resources.items()},
        }},
        "pending_spell_attacks": [item.model_dump(mode="json") for item in state.pending_spell_attacks],
    })


def cast_spell(state: GameState, rules: RuleCatalog, caster_ref: str, spell_name: str,
               slot_level: int = 0, target_ref: str = "", target_refs=None, as_ritual: bool = False):
    from spell_rules import rule_for, RuleConflict
    from spell_effects import validate_targets, apply_rule, effect_patch
    from rules_catalog import proficiency_bonus_for_level
    work = state.model_copy(deep=True)
    logic = GameLogic(work)
    caster = logic.get_character(caster_ref) or logic._concentration_character(caster_ref)
    if not caster:
        raise ValueError(f"Spell caster not found: {caster_ref}")
    if as_ritual:
        details = rules.library.get_spell_details(spell_name)
        if not details:
            raise RuleConflict(f"Unknown spell: {spell_name}")
        canonical = str(details.get("name") or spell_name).strip()
        if not details.get("ritual"):
            raise RuleConflict(f"{canonical} 不是仪式法术，无法以仪式施放。")
        if work.encounter and work.encounter.active:
            raise RuleConflict("战斗中无法以仪式施放法术（需要额外 10 分钟）。")
        if canonical not in rules.library.normalize_spell_names(caster.spells.prepared):
            raise RuleConflict(f"Spell not prepared or known: {canonical}")
        resolved_slot = 0
        effective_level = int(details.get("level") or 0)
    else:
        validation = rules.can_cast_spell(caster, spell_name, slot_level or None)
        if not validation["ok"]:
            raise RuleConflict(validation["error"])
        resolved_slot = int(validation["resolved_slot_level"])
        effective_level = int(validation.get("effective_cast_level") or resolved_slot or int(details.get("level") if "details" in locals() and details else validation["spell"].get("level") or 0))
        details = validation["spell"]
        cost = rules.spell_action_cost(details)
        logic.require_actor_slot_available(caster.character_id, cost, "cast_spell")
        if work.encounter and work.encounter.active and resolved_slot > 0:
            if any(record.get("caster_id") == caster.character_id and record.get("turn_key") == spell_turn_key(work)
                   and record.get("slot_level", 0) > 0 for record in work.spell_cast_history):
                raise RuleConflict("同一战斗回合已经消耗过法术位，请调整行动。")
        canonical = validation["spell_name"]
    rule = rule_for(details)
    attack_profile = rules.get_spell_attack_profile(caster, canonical, effective_level)
    refs = list(target_refs or [])
    if target_ref:
        refs.insert(0, target_ref)
    target_ids = validate_targets(logic, caster, refs, effective_level, rule) if rule else []
    payload, result_patch = _cast_spell_bookkeeping(work, rules, caster_ref, canonical, slot_level, as_ritual=as_ritual)
    from species_rules import resolve_innate_spellcasting_ability

    class_def = rules.get_class_def(caster.class_name) or {}
    innate_ab = resolve_innate_spellcasting_ability(caster, canonical, rules.library)
    ability = innate_ab or class_def.get("spellcasting_ability") or caster.spells.ability
    modifier = rules.get_ability_modifier(caster, ability)
    prof = proficiency_bonus_for_level(caster.level)
    save_dc = 8 + prof + modifier
    spell_attack_bonus = prof + modifier
    payload["as_ritual"] = bool(as_ritual)
    payload["spell_save_dc"] = save_dc
    payload["spell_attack_bonus"] = spell_attack_bonus
    payload["higher_levels"] = str(details.get("higherLevels") or details.get("higher_levels") or "")
    if rule:
        result_patch = GameLogic._merge_patches(result_patch, apply_rule(logic, caster, canonical, target_ids,
            effective_level, rule, save_dc, modifier))
        payload.update({"target_ids": target_ids, "effect_resolution": "completed", "rule_id": rule["id"]})
    elif attack_profile:
        payload["effect_resolution"] = "pending_attack"
    else:
        payload["effect_resolution"] = "dm_adjudicated"
    payload["effect_events"] = [*payload.get("effect_events", []), *logic.effect_events]
    payload["current_concentration_spell"] = caster.concentration_spell
    payload["active_effects"] = [effect.model_dump(mode="json") for effect in work.active_spell_effects]
    work.spell_cast_history.append({"rule_id": rule["id"] if rule else ("attack" if attack_profile else "dm_adjudicated"),
        "caster_id": caster.character_id, "target_id": "", "at": work.rules_time_seconds,
        "slot_level": resolved_slot, "as_ritual": bool(as_ritual),
        "turn_key": spell_turn_key(work), "spell_name": canonical})
    # 任一目标或后续效果失败时，整次施法（包含法术位、旧专注及NPC状态）均不发布。
    for field in type(state).model_fields:
        setattr(state, field, getattr(work, field))
    return payload, GameLogic._merge_patches(result_patch, effect_patch(logic))


def resolve_spell_attack(state: GameState, caster_ref: str, target_ref: str, cast_id: str,
                         damage_type: str = "", roll_mode: str = "normal",
                         attacker_sees_invisible: bool = False, target_sees_invisible: bool = False):
    cast = get_attack_cast(state, caster_ref, cast_id)
    logic = GameLogic(state)
    logic.require_actor_action(caster_ref, cast.action_cost)
    kind = damage_type or (cast.damage_types[0] if len(cast.damage_types) == 1 else "")
    if kind not in cast.damage_types:
        raise ValueError(f"Choose a spell damage type from: {', '.join(cast.damage_types)}")
    result = logic.resolve_attack(caster_ref, target_ref, cast.attack_bonus, cast.damage_expression, kind, roll_mode=roll_mode,
                                   attacker_sees_invisible=attacker_sees_invisible, target_sees_invisible=target_sees_invisible)
    if result is None:
        raise ValueError(f"Spell attack target not found: {target_ref}")
    # 凭据在成功结算后消费，失败和重复请求不能免费得到第二次攻击。
    cast.attacks_remaining -= 1
    state.pending_spell_attacks = [item for item in state.pending_spell_attacks if item.attacks_remaining > 0]
    result.update({"cast_id": cast_id, "spell_name": cast.spell_name, "attack_name": cast.spell_name,
                   "attack_bonus": cast.attack_bonus, "modifier_source": "character_spellcasting",
                   "attacks_remaining": cast.attacks_remaining})
    result["patch"] = GameLogic._merge_patches(result["patch"], {
        "pending_spell_attacks": [item.model_dump(mode="json") for item in state.pending_spell_attacks],
    })
    return result
