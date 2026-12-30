"""对话只消费一个玩家回合，交接状态属于本次图调用而非规则存档。"""
import json
import re

from game_logic import GameLogic
from prompts import narrative_pacing_context


def actor_ref(actor):
    if not actor:
        return None
    return actor.linked_character_id or actor.combatant_id


def player_actor(state, actor):
    if not actor:
        return False
    if actor.side == "party" and actor.linked_character_id:
        return state.is_player_controlled(actor.linked_character_id)
    if actor.is_companion and actor.side in {"party", "ally"}:
        return state.is_player_controlled(actor.combatant_id)
    return False


def _capable_players(state) -> bool:
    encounter = state.encounter
    if not encounter or not encounter.active:
        return False
    return any(
        player_actor(state, actor) and GameLogic._combatant_can_take_turn(actor)
        for actor in encounter.combatants.values()
    )


def _capable_companions(state) -> bool:
    encounter = state.encounter
    if not encounter or not encounter.active:
        return False
    return any(
        ((actor.side == "party" and actor.linked_character_id in state.characters) or (actor.is_companion and actor.side in {"party", "ally"}))
        and not player_actor(state, actor)
        and GameLogic._combatant_can_take_turn(actor)
        for actor in encounter.combatants.values()
    )


def initial_flow(state):
    encounter = state.encounter
    current = encounter.get_current_combatant() if encounter and encounter.active else None
    has_capable_player = _capable_players(state)
    capable_total = (
        sum(1 for actor in encounter.combatants.values() if GameLogic._combatant_can_take_turn(actor))
        if (encounter and encounter.active)
        else 0
    )
    spent_offset = (
        1
        if (encounter and encounter.active and current and (encounter.turn_action_used or not GameLogic._combatant_can_take_turn(current)))
        else 0
    )
    return {
        "input_actor_id": actor_ref(current) if player_actor(state, current) else (state.active_character_id if state.is_player_controlled(state.active_character_id) else state.get_primary_character_id()),
        "action_done": bool(current and player_actor(state, current) and encounter.turn_action_used),
        "stop_at_player": bool(encounter and encounter.active and (not current or not player_actor(state, current) or not GameLogic._combatant_can_take_turn(current))),
        "combat": bool(encounter and encounter.active),
        "started_in_combat": bool(encounter and encounter.active),
        "started_with_capable_player": has_capable_player,
        "auto_advances": 0,
        "auto_max_advances": max(1, capable_total + spent_offset),
    }


def handoff_ready(state, flow):
    encounter = state.encounter
    if not encounter or not encounter.active or not encounter.turn_order_started:
        return False
    current = encounter.get_current_combatant()
    different_player = bool(current and flow.get("input_actor_id") and actor_ref(current) != flow["input_actor_id"])
    if (
        (flow.get("stop_at_player") or different_player or not flow.get("started_with_capable_player", True))
        and player_actor(state, current)
        and GameLogic._combatant_can_take_turn(current)
    ):
        return True
    capable_players = _capable_players(state)
    if capable_players:
        return False
    capable_companions = _capable_companions(state)
    if not capable_companions:
        return False
    # 若本回合开局时主控角色尚能行动、中途刚被击倒昏迷，则在当前敌方回合推进完毕后立即暂停交还玩家查看危局
    if flow.get("started_with_capable_player", True):
        if current and current.side == "enemy" and encounter.turn_action_used:
            return False
        return True
    # 若本回合开局时所有玩家主控均已倒地/失能（玩家点击“继续战斗/推进本轮战况”），则有界推进 1 整轮盟友+敌方交锋与死亡豁免后暂停汇报，绝不无止境循环
    has_active_enemy = any(
        actor.side == "enemy" and GameLogic._combatant_can_take_turn(actor)
        for actor in encounter.combatants.values()
    )
    if not has_active_enemy:
        return False
    return int(flow.get("auto_advances") or 0) >= max(1, int(flow.get("auto_max_advances") or 1))


def needs_advance(state, flow):
    encounter = state.encounter
    current = encounter.get_current_combatant() if encounter and encounter.active else None
    return bool(current and player_actor(state, current)
                and actor_ref(current) == flow.get("input_actor_id")
                and (flow.get("action_done") or encounter.turn_action_used)
                and not state.pending_spell_attacks and not handoff_ready(state, flow))


def finishing_tools(state):
    # 主动作后仍可结算玩家在同一条输入中声明的合法附赠动作（含 2024 轻型双持副手攻击）；规则层继续审核槽位和资源。
    extra = []
    if not state.encounter.turn_bonus_action_used:
        extra.extend(["use_feature", "cast_spell", "use_item"])
        if GameLogic(state).current_combatant_can_bonus_attack():
            extra.append("attack_target")
    return ["advance_turn", "end_concentration"] + extra


def after_tool(before, after, flow, tool_name):
    result = dict(flow)
    result["combat"] = bool(flow.get("combat") or (after.encounter and after.encounter.active))
    if not result.get("started_in_combat") and after.encounter and after.encounter.active and "started_with_capable_player" not in flow:
        result["started_with_capable_player"] = _capable_players(after)
    current = before.encounter.get_current_combatant() if before.encounter and before.encounter.active else None
    if current and player_actor(before, current) and actor_ref(current) == flow.get("input_actor_id"):
        if tool_name == "advance_turn" and before.encounter.turn_order_started:
            result["stop_at_player"] = True
        elif after.encounter:
            result["action_done"] = bool(after.encounter.turn_action_used)
    if (
        tool_name == "advance_turn"
        and not result.get("started_with_capable_player", True)
        and after.encounter
        and after.encounter.active
        and not _capable_players(after)
    ):
        result["auto_advances"] = int(result.get("auto_advances") or 0) + 1
    return result


def narrative_scope(state, flow, initial_payload=None):
    # 卡片颜色表示曾发生战斗；长度例外则取决于这条回复开始时是否就在战斗中。
    started = bool((initial_payload.get("encounter") or {}).get("active")) if initial_payload is not None else bool(flow.get("started_in_combat", flow.get("combat", False)))
    seen_combat = started or bool(flow.get("combat") or (state.encounter and state.encounter.active))
    return "combat" if started else "mixed" if seen_combat else "story"


def _extract_weapon_mastery_hint(item_name: str) -> str:
    from starter_shop import get_shop_item_by_name

    shop_entry = get_shop_item_by_name(item_name) or {}
    desc = str(shop_entry.get("description") or "")
    marker = "精通词条："
    idx = desc.find(marker)
    if idx < 0:
        return ""
    tail = desc[idx + len(marker) :].strip()
    end_dot = tail.find("。")
    return (tail[:end_dot] if end_dot >= 0 else tail).strip()


def _character_has_weapon_mastery(character) -> bool:
    for feat in getattr(character, "class_features", None) or []:
        fname = str((feat.get("name") if isinstance(feat, dict) else getattr(feat, "name", "")) or "").strip().casefold()
        if "weapon mastery" in fname or "武器精通" in fname:
            return True
    for feat_name in getattr(character, "feats", None) or []:
        f_low = str(feat_name or "").strip().casefold()
        if "weapon master" in f_low or "武器大师" in f_low:
            return True
    return False


_NON_TACTICAL_FLUFF_ITEMS = {
    "backpack",
    "bedroll",
    "bell",
    "blanket",
    "clothes, fine",
    "clothes, traveler's",
    "costume",
    "flute",
    "ink",
    "ink pen",
    "lute",
    "lyre",
    "mess kit",
    "mirror, steel",
    "paper",
    "parchment",
    "perfume",
    "pouch",
    "rations",
    "robes",
    "sack",
    "soap",
    "steel mirror",
    "waterskin",
    "背包",
    "铺盖",
    "铃铛",
    "毯子",
    "高档服装",
    "旅行服装",
    "戏服",
    "长笛",
    "墨水",
    "墨水笔",
    "鲁特琴",
    "竖琴",
    "餐具盒",
    "钢镜",
    "纸张",
    "羊皮纸",
    "香水",
    "腰包",
    "口粮",
    "法袍",
    "麻袋",
    "肥皂",
    "水袋",
}

_NON_TACTICAL_ITEM_TYPES = {
    "armor",
    "currency",
    "document",
    "evidence",
    "focus",
    "key",
    "quest",
    "tool",
    "treasure",
}


def _compact_spell_one_liner(lib, spell_name: str) -> str:
    sp = lib.get_spell_details(spell_name) if lib else None
    if not isinstance(sp, dict):
        return ""
    lvl = int(sp.get("level") or 0)
    lvl_str = "戏法" if lvl == 0 else f"{lvl}环"
    ct = str(sp.get("castingTime") or sp.get("casting_time") or "").strip()
    rng = str(sp.get("range") or "").strip()
    dur = str(sp.get("duration") or "").strip()
    conc = "专注·" if sp.get("concentration") and "专注" not in dur else ""
    desc = re.sub(r"\s+", " ", str(sp.get("desc") or sp.get("description") or "")).strip()
    short_desc = desc[:96] + ("…" if len(desc) > 96 else "")
    head = "/".join(p for p in (lvl_str, ct, rng, f"{conc}{dur}" if (conc or dur) else "") if p)
    return f"{head}: {short_desc}" if short_desc else head


def guidance(state, flow, initial_payload=None, *, compact: bool = False):
    pacing = narrative_pacing_context(narrative_scope(state, flow, initial_payload))
    if not flow.get("combat") and not (state.encounter and state.encounter.active):
        return pacing
    ctrl_list = [f"{c.name}: {'player' if state.is_player_controlled(c.character_id) else 'DM'}" for c in state.characters.values()]
    for comp in state.scene_actors.values():
        if comp.is_companion:
            ctrl_list.append(f"{comp.name}(同行盟友): {'player' if state.is_player_controlled(comp.combatant_id) else 'DM'}")
    controllers = ", ".join(ctrl_list)
    if compact:
        common = f"Controllers: {controllers}. "
    else:
        common = (
            pacing + "\n" + f"Combat controllers: {controllers}. Use real registered tools and dice for ALL DM actors. "
            "Resolve only the input player's declared action, advance that turn, then resolve DM turns in initiative order until the NEXT player decision. "
            "Never reuse the old instruction for that next player. Narrate resolved events with the scene-aware pacing policy. "
        )
    encounter = state.encounter
    current = encounter.get_current_combatant() if encounter and encounter.active else None
    character = state.characters.get(current.linked_character_id) if (current and current.linked_character_id) else None
    skip_spent_sheet = bool(
        compact
        and encounter
        and encounter.active
        and needs_advance(state, flow)
        and encounter.turn_bonus_action_used
        and not state.pending_spell_attacks
    )
    if character and not skip_spent_sheet:
        # 主持上下文最初只装配一次；轮到托管队友时必须提供它此刻的装备/法术，不能沿用主角或臆造攻击。
        from library import Library
        from rules_catalog import RuleCatalog

        lib = Library()
        catalog = RuleCatalog()
        has_mastery = _character_has_weapon_mastery(character)
        weapons = []
        usable_items = []
        for raw_item in character.inventory:
            if int(raw_item.quantity or 0) <= 0:
                continue
            if raw_item.type == "weapon":
                enriched_w = catalog.enrich_inventory_item(character, raw_item)
                w_info = {
                    "name": enriched_w.name,
                    "name_display": lib.localize_game_terms(enriched_w.name),
                    "quantity": enriched_w.quantity,
                    "is_equipped": enriched_w.is_equipped,
                    "damage_expression": enriched_w.damage_expression,
                    "damage_type": enriched_w.damage_type,
                }
                if enriched_w.properties:
                    w_info["properties"] = list(enriched_w.properties)
                if has_mastery:
                    mastery_hint = _extract_weapon_mastery_hint(enriched_w.rules_name or enriched_w.name)
                    if mastery_hint:
                        w_info["mastery"] = mastery_hint
                weapons.append(w_info)
                continue
            if raw_item.type in {"armor", "currency", "focus"}:
                continue
            enriched = catalog.enrich_inventory_item(character, raw_item)
            has_tactical_effect = bool(
                enriched.healing_expression
                or enriched.damage_expression
                or getattr(enriched, "spell_name", "")
                or enriched.effect_description
            )
            if raw_item.type in _NON_TACTICAL_ITEM_TYPES and not has_tactical_effect:
                continue
            disp_name = lib.localize_game_terms(enriched.name)
            if (
                str(enriched.rules_name or enriched.name or "").strip().casefold() in _NON_TACTICAL_FLUFF_ITEMS
                or disp_name.strip().casefold() in _NON_TACTICAL_FLUFF_ITEMS
            ):
                continue
            entry_info = {
                "name": enriched.name,
                "name_display": disp_name,
                "quantity": enriched.quantity,
                "type": enriched.type,
            }
            if enriched.healing_expression:
                entry_info["healing_expression"] = enriched.healing_expression
            if enriched.damage_expression:
                entry_info["damage_expression"] = enriched.damage_expression
                if enriched.damage_type:
                    entry_info["damage_type"] = enriched.damage_type
            if not compact and enriched.effect_description:
                entry_info["rule"] = re.sub(r"\s+", " ", str(enriched.effect_description)).strip()[:150]
            usable_items.append(entry_info)

        compact_slots = {
            lvl: f"{max(0, slot.total - slot.used)}/{slot.total}"
            for lvl, slot in character.spells.slots.items()
            if int(slot.total or 0) > 0
        }
        compact_spells = {}
        if character.spells.cantrips:
            compact_spells["cantrips"] = list(character.spells.cantrips)
        if character.spells.prepared:
            compact_spells["prepared"] = list(character.spells.prepared)
        if compact_slots:
            compact_spells["slots"] = compact_slots
        is_dm_controlled_char = not state.is_player_controlled(character.character_id)
        if (not compact or is_dm_controlled_char) and (character.spells.cantrips or character.spells.prepared):
            has_any_slot = any(
                max(0, int(slot.total or 0) - int(slot.used or 0)) > 0
                for slot in character.spells.slots.values()
            )
            cantrip_set = set(character.spells.cantrips or [])
            spell_briefs = {}
            for sp_name in dict.fromkeys([*(character.spells.cantrips or []), *(character.spells.prepared or [])]):
                if compact and not has_any_slot and sp_name not in cantrip_set:
                    has_free_cast = any(
                        int(pool.current_value or 0) > 0
                        and (
                            sp_name.casefold() in rname.casefold()
                            or sp_name.casefold() in str(pool.display_name or "").casefold()
                            or (sp_name in {"至圣斩", "Divine Smite"} and "divine smite" in rname.casefold())
                        )
                        for rname, pool in character.resources.items()
                    )
                    if not has_free_cast:
                        continue
                one_liner = _compact_spell_one_liner(lib, sp_name)
                if one_liner:
                    spell_briefs[sp_name] = one_liner
            if spell_briefs:
                compact_spells["briefs"] = spell_briefs

        compact_resources = {
            name: {
                "current": pool.current_value,
                "max": pool.max_value,
                **({"display_name": pool.display_name} if pool.display_name else {}),
            }
            for name, pool in character.resources.items()
        }
        ongoing_effects = [
            {"spell_name": e.spell_name, "caster_id": e.caster_id, "target_id": e.target_id, "conditions": e.conditions}
            for e in state.active_spell_effects
            if character.character_id in {e.caster_id, e.target_id}
        ]
        max_atks = GameLogic(state).max_attacks_per_action(current)
        lw_info = catalog.character_light_weapon_info(character)
        can_dual_wield_bonus = bool(
            (lw_info["light_count"] >= 2 and not lw_info["has_nick_dual_wield"])
            or (lw_info["light_count"] >= 1 and catalog.character_has_dual_wielder(character))
        )
        sheet = {
            "actor_ref": character.character_id,
            "name": character.name,
            "weapons": weapons,
            **({"can_dual_wield_bonus": True} if can_dual_wield_bonus else {}),
            **({"usable_items": usable_items} if usable_items else {}),
            **({"spells": compact_spells} if compact_spells else {}),
            **({"concentration_spell": character.concentration_spell} if character.concentration_spell else {}),
            **({"status_effects": character.status_effects} if character.status_effects else {}),
            **({"ongoing_spell_effects": ongoing_effects} if ongoing_effects else {}),
            **({"resources": compact_resources} if compact_resources else {}),
            **({"attacks_used": encounter.turn_attacks_used, "attacks_max": max_atks} if (max_atks > 1 or encounter.turn_attacks_used > 0) else {}),
            **({"actions_used": encounter.turn_actions_used, "actions_max": encounter.turn_actions_max} if int(encounter.turn_actions_max or 1) > 1 else {}),
            "action_used": encounter.turn_action_used,
            "bonus_action_used": encounter.turn_bonus_action_used,
        }
        common += "当前行动队员角色卡：" + json.dumps(sheet, ensure_ascii=False) + "。"
    elif current and current.monster_template_id:
        tmpl = state.monster_templates.get(current.monster_template_id)
        if tmpl is None:
            from storage import MonsterStorage
            tmpl = MonsterStorage().load_monster(current.monster_template_id)
        if tmpl is not None:
            max_atks = GameLogic(state).max_attacks_per_action(current)
            ally_sheet = {
                "actor_ref": current.combatant_id,
                "name": current.name,
                "side": current.side,
                "template_id": tmpl.monster_id,
                **({"traits": [t.model_dump(mode="json") for t in tmpl.traits]} if tmpl.traits else {}),
                **({"actions": [a.model_dump(mode="json") for a in tmpl.actions]} if tmpl.actions else {}),
                **({"bonus_actions": [b.model_dump(mode="json") for b in tmpl.bonus_actions]} if tmpl.bonus_actions else {}),
                **({"attacks_used": encounter.turn_attacks_used, "attacks_max": max_atks} if (max_atks > 1 or encounter.turn_attacks_used > 0) else {}),
                "action_used": encounter.turn_action_used,
                "bonus_action_used": encounter.turn_bonus_action_used,
            }
            common += "当前行动单位权威数据板：" + json.dumps(ally_sheet, ensure_ascii=False) + "。"
    if handoff_ready(state, flow):
        return common + "STOP: the next player decision is reached, or no player can act. Write the final in-world narration of the events already resolved, preserving any pre-combat story and giving significant combat moments room, then leave the next player's decision (or companion takeover if all players are unable to act). Do not execute more tools."
    if needs_advance(state, flow):
        return common + "The input player's action is already spent. Never repeat a primary action. Resolve ONLY an explicitly declared legal bonus action if still available; otherwise call advance_turn now. Do not invent optional player actions."
    if not _capable_players(state) and _capable_companions(state):
        return (
            common
            + "All player-controlled characters are currently downed or incapacitated while friendly allies remain active: "
            "resolve ONE full round of active ally and enemy turns now (advance_turn automatically settles start-of-turn Death Saves for 0-HP dying party members; if all enemies are defeated, call end_encounter). "
            "Batch THIS current combatant's complete turn sequence into ONE tool_calls array, stopping at advance_turn."
        )
    return common + "Batch THIS current combatant's complete turn sequence (e.g. bonus/feature, all attacks or save-ability/spell, and trailing advance_turn) into ONE tool_calls array, stopping at advance_turn."
