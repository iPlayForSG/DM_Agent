"""D&D 5e 2024 短休与长休规则：生命骰恢复、职业资源、法术位、力竭减免与人类机敏激励。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Union

from game_logic import DiceRoller, GameLogic
from models import Character, GameState
from roll_capture import dice_context

CLASS_HIT_DICE: Dict[str, int] = {
    "Barbarian": 12,
    "野蛮人": 12,
    "Fighter": 10,
    "战士": 10,
    "Paladin": 10,
    "圣武士": 10,
    "Ranger": 10,
    "游侠": 10,
    "Bard": 8,
    "吟游诗人": 8,
    "Cleric": 8,
    "牧师": 8,
    "Druid": 8,
    "德鲁伊": 8,
    "Monk": 8,
    "武僧": 8,
    "Rogue": 8,
    "游荡者": 8,
    "Warlock": 8,
    "魔契师": 8,
    "邪术师": 8,
    "Sorcerer": 6,
    "术士": 6,
    "Wizard": 6,
    "法师": 6,
}

WARLOCK_NAMES = {"warlock", "魔契师", "邪术师"}
HUMAN_SPECIES = {"human", "人类"}
MUSICIAN_FEATS = {"musician", "音乐家"}


def grant_heroic_inspiration_with_overflow(
    state: GameState,
    recipient: Character,
    *,
    preferred_transfer_ref: str = "",
) -> Dict[str, Any]:
    """按 D&D 5e 2024『一次只有一个（Only One at a Time）』与溢出转交规则授予英雄激励：
    - 若目标尚无英雄激励，直接授予目标；
    - 若目标已有英雄激励，自动转交给 preferred_transfer_ref（若有效且尚无激励）或小队中第一位尚无英雄激励的存活同伴。
    """
    if not recipient.inspiration:
        recipient.inspiration = True
        return {
            "granted": True,
            "recipient": recipient,
            "overflow_from": None,
            "wasted": False,
        }

    logic = GameLogic(state)
    candidate: Optional[Character] = None
    if preferred_transfer_ref:
        explicit = logic.get_character(preferred_transfer_ref)
        if explicit and explicit.character_id != recipient.character_id and explicit.defeat_state != "dead" and not explicit.inspiration:
            candidate = explicit
    if candidate is None:
        candidate = next(
            (
                c
                for c in state.characters.values()
                if c.character_id != recipient.character_id and c.defeat_state != "dead" and not c.inspiration
            ),
            None,
        )
    if candidate is not None:
        candidate.inspiration = True
        return {
            "granted": True,
            "recipient": candidate,
            "overflow_from": recipient,
            "wasted": False,
        }
    return {
        "granted": False,
        "recipient": None,
        "overflow_from": recipient,
        "wasted": True,
    }


def _apply_musician_encouraging_song(
    state: GameState,
    resting_targets: List[Character],
    char_patches: Dict[str, Any],
) -> List[str]:
    """D&D 5e 2024 起源专长『音乐家（鼓舞之歌）』：短休或长休完成时，令至多等于熟练加值数量的盟友获得英雄激励。"""
    notes: List[str] = []
    for musician in resting_targets:
        all_feats = {
            str(f or "").strip().casefold()
            for f in ([musician.origin_feat] if musician.origin_feat else []) + list(musician.feats or [])
            if str(f or "").strip()
        }
        if not (all_feats & MUSICIAN_FEATS):
            continue
        pb = 2 + (max(1, int(musician.level or 1)) - 1) // 4
        recipients: List[str] = []
        # 优先赋予尚无英雄激励的盟友，若仍有剩余名额再惠及自身
        ordered_candidates = [
            *(c for c in state.characters.values() if c.character_id != musician.character_id and c.defeat_state != "dead"),
            musician,
        ]
        for ally in ordered_candidates:
            if len(recipients) >= pb:
                break
            if not ally.inspiration:
                ally.inspiration = True
                char_patches.setdefault(ally.character_id, {})["inspiration"] = True
                recipients.append(ally.name)
        if recipients:
            notes.append(f"{musician.name}奏响【鼓舞之歌】，令 {'、'.join(recipients)} 获得英雄激励")
    return notes


def class_hit_die(class_name: str) -> int:
    return CLASS_HIT_DICE.get(str(class_name or "").strip(), 8)


def _resolve_resting_characters(
    state: GameState,
    character_refs: Optional[List[str]] = None,
) -> List[Character]:
    logic = GameLogic(state)
    if not character_refs:
        targets = [c for c in state.characters.values() if c.defeat_state != "dead"]
    else:
        targets = []
        seen = set()
        for ref in character_refs:
            char = logic.get_character(ref)
            if not char:
                raise ValueError(f"Character not found for rest: {ref}")
            if char.defeat_state == "dead":
                raise ValueError(f"{char.name} 已死亡，无法进行休整。")
            if char.character_id not in seen:
                seen.add(char.character_id)
                targets.append(char)
    if not targets:
        raise ValueError("当前队伍中没有可休整的存活角色。")
    return targets


def _normalize_hit_dice_spend(
    targets: List[Character],
    hit_dice_to_spend: Optional[Union[int, Dict[str, int]]],
) -> Dict[str, int]:
    if hit_dice_to_spend is None:
        return {}
    if isinstance(hit_dice_to_spend, int):
        if hit_dice_to_spend < 0:
            raise ValueError("消耗的生命骰数量不能为负数。")
        return {char.character_id: hit_dice_to_spend for char in targets}
    if not isinstance(hit_dice_to_spend, dict):
        raise ValueError("hit_dice_to_spend 必须为整数或按角色映射的字典。")
    by_id: Dict[str, int] = {}
    for key, raw_count in hit_dice_to_spend.items():
        count = int(raw_count or 0)
        if count < 0:
            raise ValueError("消耗的生命骰数量不能为负数。")
        matched = next(
            (c for c in targets if c.character_id == key or c.name == key),
            None,
        )
        if not matched:
            raise ValueError(f"未知的休整角色引用：{key}")
        by_id[matched.character_id] = count
    return by_id


def take_short_rest(
    state: GameState,
    *,
    hit_dice_to_spend: Optional[Union[int, Dict[str, int]]] = None,
    character_refs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """执行 D&D 5e 2024 短休（1 小时）：推进时间、消耗生命骰回血、恢复短休资源与契约法术位。"""
    if state.encounter and state.encounter.active:
        raise ValueError("战斗进行中无法执行短休。")

    targets = _resolve_resting_characters(state, character_refs)
    spend_map = _normalize_hit_dice_spend(targets, hit_dice_to_spend)
    logic = GameLogic(state)

    from spell_effects import advance_time as advance_spell_time

    time_patch = advance_spell_time(logic, 3600)
    char_patches: Dict[str, Any] = {}
    reports: List[Dict[str, Any]] = []

    for char in targets:
        die_size = char.hit_die_size or class_hit_die(char.class_name)
        char.hit_die_size = die_size
        remaining = char.level if char.hit_dice_remaining is None else int(char.hit_dice_remaining)
        requested = spend_map.get(char.character_id, 0)
        if requested > remaining:
            raise ValueError(f"{char.name} 当前仅剩 {remaining} 枚生命骰，无法消耗 {requested} 枚。")

        con_mod = (char.stats.constitution - 10) // 2
        healed_total = 0
        rolls_detail: List[Dict[str, Any]] = []
        hp_before = char.hp_current
        for _ in range(requested):
            expr = f"1d{die_size}{con_mod:+d}" if con_mod else f"1d{die_size}"
            with dice_context(kind="dice", actor=char.name, label="短休生命骰", reason="短休恢复生命值"):
                roll_total, detail = DiceRoller.roll(expr)
            gain = max(0, roll_total)
            healed_total += gain
            rolls_detail.append({"expression": expr, "detail": detail, "healed": gain})

        if requested > 0:
            char.hit_dice_remaining = remaining - requested
            if healed_total > 0:
                char.hp_current = min(char.hp_max, char.hp_current + healed_total)
                if char.hp_current > 0 and char.defeat_state == "unconscious":
                    char.death_save_successes = 0
                    char.death_save_failures = 0
                    char.is_stable = False
                    logic._apply_defeat_state(char, "active")
        else:
            char.hit_dice_remaining = remaining

        recovered_resources: List[str] = []
        for res_name, pool in char.resources.items():
            if pool.recovery == "short_rest" and pool.current_value < pool.max_value:
                pool.current_value = pool.max_value
                recovered_resources.append(f"{pool.display_name or res_name} ({pool.current_value}/{pool.max_value})")
            elif pool.short_rest_recovery > 0 and pool.current_value < pool.max_value:
                pool.current_value = min(pool.max_value, pool.current_value + pool.short_rest_recovery)
                recovered_resources.append(f"{pool.display_name or res_name} (+{pool.short_rest_recovery} -> {pool.current_value}/{pool.max_value})")

        pact_slots_restored = False
        if char.class_name.strip().casefold() in WARLOCK_NAMES:
            for slot in char.spells.slots.values():
                if slot.used > 0:
                    slot.used = 0
                    pact_slots_restored = True

        char_patches[char.character_id] = {
            "hp_current": char.hp_current,
            "hit_die_size": char.hit_die_size,
            "hit_dice_remaining": char.hit_dice_remaining,
            "death_save_successes": char.death_save_successes,
            "death_save_failures": char.death_save_failures,
            "is_stable": char.is_stable,
            "defeat_state": char.defeat_state,
            "status_effects": list(char.status_effects),
            "resources": {k: v.model_dump(mode="json") for k, v in char.resources.items()},
            "spells": char.spells.model_dump(mode="json"),
        }
        reports.append({
            "character_id": char.character_id,
            "name": char.name,
            "hp_before": hp_before,
            "hp_after": char.hp_current,
            "hp_max": char.hp_max,
            "hit_dice_spent": requested,
            "hit_dice_remaining": char.hit_dice_remaining,
            "rolls": rolls_detail,
            "recovered_resources": recovered_resources,
            "pact_slots_restored": pact_slots_restored,
        })

    companion_patches: Dict[str, Any] = {}
    for comp in state.scene_actors.values():
        if not comp.is_companion or comp.defeat_state == "dead" or comp.hp_current >= comp.hp_max:
            continue
        hp_before = comp.hp_current
        con_mod = (comp.stats.constitution - 10) // 2
        die_size = comp.hit_die_size or 8
        expr = f"1d{die_size}{con_mod:+d}" if con_mod else f"1d{die_size}"
        with dice_context(kind="dice", actor=comp.name, label="盟友短休生命骰", reason="同行盟友短休恢复生命值"):
            roll_total, _ = DiceRoller.roll(expr)
        comp.hp_current = min(comp.hp_max, comp.hp_current + max(1, roll_total))
        if comp.hp_current > 0 and comp.defeat_state == "unconscious":
            comp.defeat_state = "active"
        companion_patches[comp.combatant_id] = {
            "hp_current": comp.hp_current,
            "defeat_state": comp.defeat_state,
        }
        reports.append({
            "character_id": comp.combatant_id,
            "name": f"{comp.name}（同行盟友）",
            "hp_before": hp_before,
            "hp_after": comp.hp_current,
            "hp_max": comp.hp_max,
            "hit_dice_spent": 1,
            "hit_dice_remaining": None,
            "rolls": [],
            "recovered_resources": [],
            "pact_slots_restored": False,
        })

    musician_notes = _apply_musician_encouraging_song(state, targets, char_patches)
    summary_parts = [f"{r['name']} HP {r['hp_before']}→{r['hp_after']}/{r['hp_max']}" for r in reports]
    summary = f"短休完成（1 小时）：{'；'.join(summary_parts)}"
    if musician_notes:
        summary += f"（{'；'.join(musician_notes)}）"
    logic.append_adventure_log(summary)
    rest_patch: Dict[str, Any] = {
        "characters": char_patches,
        "adventure_log": list(state.adventure_log),
        "rules_time_seconds": state.rules_time_seconds,
    }
    if companion_patches:
        rest_patch["scene_actors"] = companion_patches
    patch = GameLogic._merge_patches(time_patch, rest_patch)
    return {
        "rest_type": "short_rest",
        "elapsed_seconds": 3600,
        "rules_time_seconds": state.rules_time_seconds,
        "reports": reports,
        "effect_events": list(logic.effect_events),
        "summary": summary,
        "patch": patch,
    }


def take_long_rest(
    state: GameState,
    *,
    character_refs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """执行 D&D 5e 2024 长休（8 小时）：回满生命与全部生命骰、恢复全部法术位与资源、力竭-1、人类获得英雄激励。"""
    if state.encounter and state.encounter.active:
        raise ValueError("战斗进行中无法执行长休。")

    targets = _resolve_resting_characters(state, character_refs)
    logic = GameLogic(state)

    from spell_effects import advance_time as advance_spell_time, end_concentration

    for char in targets:
        if char.concentration_spell:
            end_concentration(logic, char.character_id, "长休结束专注")

    time_patch = advance_spell_time(logic, 28800)
    char_patches: Dict[str, Any] = {}
    reports: List[Dict[str, Any]] = []

    inspiration_notes: List[str] = []
    for char in targets:
        hp_before = char.hp_current
        exhaustion_before = int(char.exhaustion_level or 0)
        char.hit_die_size = char.hit_die_size or class_hit_die(char.class_name)
        char.hp_current = char.hp_max
        char.temp_hp = 0
        char.temp_hp_source = ""
        # D&D 5e 2024 PHB：长休恢复全部已消耗生命骰。
        char.hit_dice_remaining = char.level
        char.death_save_successes = 0
        char.death_save_failures = 0
        char.is_stable = False
        if char.defeat_state == "unconscious":
            logic._apply_defeat_state(char, "active")

        for slot in char.spells.slots.values():
            slot.used = 0
        for pool in char.resources.values():
            pool.current_value = pool.max_value

        if char.exhaustion_level > 0:
            char.exhaustion_level = max(0, char.exhaustion_level - 1)

        char_patches[char.character_id] = {
            "hp_current": char.hp_current,
            "temp_hp": char.temp_hp,
            "temp_hp_source": char.temp_hp_source,
            "hit_die_size": char.hit_die_size,
            "hit_dice_remaining": char.hit_dice_remaining,
            "exhaustion_level": char.exhaustion_level,
            "death_save_successes": char.death_save_successes,
            "death_save_failures": char.death_save_failures,
            "is_stable": char.is_stable,
            "defeat_state": char.defeat_state,
            "status_effects": list(char.status_effects),
            "inspiration": char.inspiration,
            "concentration_spell": char.concentration_spell,
            "concentration_spell_level": char.concentration_spell_level,
            "resources": {k: v.model_dump(mode="json") for k, v in char.resources.items()},
            "spells": char.spells.model_dump(mode="json"),
        }
        reports.append({
            "character_id": char.character_id,
            "name": char.name,
            "hp_before": hp_before,
            "hp_after": char.hp_current,
            "hp_max": char.hp_max,
            "hit_dice_remaining": char.hit_dice_remaining,
            "exhaustion_before": exhaustion_before,
            "exhaustion_after": char.exhaustion_level,
            "gained_human_inspiration": False,
            "overflow_inspiration_to": "",
        })

    # 在所有休整角色基础状态结清后统一结算人类『机敏』与『音乐家』英雄激励（支持 2024 溢出转交未持激励同伴）
    report_by_id = {r["character_id"]: r for r in reports}
    for char in targets:
        if str(char.species or "").strip().casefold() not in HUMAN_SPECIES:
            continue
        outcome = grant_heroic_inspiration_with_overflow(state, char)
        rec = outcome.get("recipient")
        if rec is not None:
            char_patches.setdefault(rec.character_id, {})["inspiration"] = True
            if rec.character_id == char.character_id:
                report_by_id[char.character_id]["gained_human_inspiration"] = True
                inspiration_notes.append(f"{char.name}触发人类【机敏】获得英雄激励")
            else:
                report_by_id[char.character_id]["overflow_inspiration_to"] = rec.name
                inspiration_notes.append(f"{char.name}触发人类【机敏】，已有英雄激励按规则转交给 {rec.name}")

    inspiration_notes.extend(_apply_musician_encouraging_song(state, targets, char_patches))

    companion_patches: Dict[str, Any] = {}
    for comp in state.scene_actors.values():
        if not comp.is_companion or comp.defeat_state == "dead":
            continue
        hp_before = comp.hp_current
        comp.hp_current = comp.hp_max
        comp.temp_hp = 0
        comp.temp_hp_source = ""
        if comp.exhaustion_level > 0:
            comp.exhaustion_level = max(0, comp.exhaustion_level - 1)
        if comp.defeat_state == "unconscious":
            comp.defeat_state = "active"
        companion_patches[comp.combatant_id] = {
            "hp_current": comp.hp_current,
            "temp_hp": 0,
            "temp_hp_source": "",
            "exhaustion_level": comp.exhaustion_level,
            "defeat_state": comp.defeat_state,
        }
        reports.append({
            "character_id": comp.combatant_id,
            "name": f"{comp.name}（同行盟友）",
            "hp_before": hp_before,
            "hp_after": comp.hp_current,
            "hp_max": comp.hp_max,
            "hit_dice_remaining": None,
            "exhaustion_before": 0,
            "exhaustion_after": comp.exhaustion_level,
            "gained_human_inspiration": False,
        })

    summary = f"长休完成（8 小时）：{', '.join(r['name'] for r in reports)} 生命值、全部生命骰、法术位与职业资源已恢复。"
    if inspiration_notes:
        summary += f"（{'；'.join(inspiration_notes)}）"
    logic.append_adventure_log(summary)
    rest_patch: Dict[str, Any] = {
        "characters": char_patches,
        "adventure_log": list(state.adventure_log),
        "rules_time_seconds": state.rules_time_seconds,
    }
    if companion_patches:
        rest_patch["scene_actors"] = companion_patches
    patch = GameLogic._merge_patches(time_patch, rest_patch)
    return {
        "rest_type": "long_rest",
        "elapsed_seconds": 28800,
        "rules_time_seconds": state.rules_time_seconds,
        "reports": reports,
        "effect_events": list(logic.effect_events),
        "summary": summary,
        "patch": patch,
    }
