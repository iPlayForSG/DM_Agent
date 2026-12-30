"""Deterministic local actions that bypass the language model."""

from typing import Any, Dict, List, Optional

from spell_effects import effect_patch
from combat_feedback import attack_outcome_text, attack_damage_text, check_outcome_text
from game_logic import DiceRoller, GameLogic
from library import Library
from models import ChatMessage, GameState, SessionEvent, ToolResult
from rules_catalog import ABILITY_ALIAS, RuleCatalog, SKILL_TO_ABILITY


class GameActionService:
    def __init__(self):
        self.rules = RuleCatalog()
        self.library = Library()

    def _combatant_ability_modifier(self, combatant, ability_name: str) -> int:
        attr = ABILITY_ALIAS.get(ability_name, ability_name).lower()
        return (getattr(combatant.stats, attr, 10) - 10) // 2

    @staticmethod
    def _linked_character(state: GameState, logic: GameLogic, identifier: str):
        character = logic.get_character(identifier)
        if character:
            return character
        combatant = logic.get_combatant(identifier)
        if combatant and combatant.linked_character_id:
            return state.characters.get(combatant.linked_character_id)
        return None

    @staticmethod
    def _concentration_summary(check: Optional[Dict[str, Any]]) -> str:
        if not check:
            return ""
        spell_name = str(check.get("previous_spell") or "专注法术")
        if check.get("save"):
            save = dict(check.get("save") or {})
            outcome = check_outcome_text(save)
            suffix = "，维持专注" if save.get("success") else f"，{spell_name}专注结束"
            return f" | 专注豁免 {save.get('total')} vs DC {check.get('dc')} -> {outcome}{suffix}"
        if check.get("broken"):
            return f" | {spell_name}专注因失能或败北而结束"
        return ""

    @staticmethod
    def _action_cost_display(action_cost: str) -> str:
        if action_cost == "bonus_action":
            return "附赠动作"
        if action_cost == "reaction":
            return "反应"
        if action_cost == "free":
            return "自由动作"
        return "动作"

    # Every local action returns the same response shape the frontend already expects.
    def _append_result(
        self,
        state: GameState,
        summary: str,
        event_type: str,
        payload: Dict[str, Any],
        patch: Optional[Dict[str, Any]] = None,
        content: str = "",
    ) -> Dict[str, Any]:
        from d20_bonuses import expire
        expire(state)
        patch = {**(patch or {}), 'granted_dice': [b.model_dump(mode='json') for b in state.granted_dice]}
        event = SessionEvent(type=event_type, summary=summary, content=content, payload=payload)
        tool_result = ToolResult(tool_name=event_type, summary=summary, payload=payload)
        state.timeline.append(event)
        state.latest_tool_results.append(tool_result)
        state.chat_history.append(ChatMessage(role="system", content=summary, kind="tool_result"))
        return {
            "summary": summary,
            "tool_result": tool_result,
            "event": event,
            "state_delta": patch or {},
            "game_state": state,
        }

    def adjust_currency(self, state: GameState, character_ref: str, amount: int, denomination: str, reason: str):
        result = GameLogic(state).adjust_currency(character_ref, amount, denomination, reason)
        return self._append_result(state,
            summary=f"{result['character_name']}：{result['coin_name']} {amount:+d} | {reason}",
            event_type='currency_adjusted', payload={k:v for k,v in result.items() if k != 'patch'}, patch=result['patch'])

    def advance_turn(self, state: GameState) -> Dict[str, Any]:
        logic = GameLogic(state)
        combatant = logic.advance_turn()
        if not combatant and not logic.effect_events:
            raise ValueError("No active encounter or initiative order")
        payload = {
            "current_combatant_id": combatant.combatant_id if combatant else None,
            "current_combatant_name": combatant.name if combatant else "",
            "effect_events": list(logic.effect_events),
            "round_number": state.encounter.round_number if state.encounter else 0,
        }
        return self._append_result(
            state,
            summary=f"回合推进至 {combatant.name}" if combatant else "所有战斗员暂时无法行动",
            event_type="turn_advanced",
            payload=payload,
            patch=GameLogic._merge_patches({"encounter": state.encounter.model_dump(mode="json") if state.encounter else None, "active_character_id": state.active_character_id}, effect_patch(logic)),
        )

    # Combat actions mutate authoritative state first, then emit a timeline/tool record.
    def attack_target(
        self,
        state: GameState,
        attacker_ref: str,
        target_ref: str,
        attack_bonus: Optional[int] = None,
        damage_expression: str = "",
        damage_type: str = "",
        resolution_mode: str = "normal",
        attack_name: str = "",
        attack_mode: str = "normal",
        distance_feet: Optional[float] = None,
        equivalent_weapon: str = "",
        roll_mode: str = "normal",
        cast_id: str = "",
        attacker_sees_invisible: bool = False,
        target_sees_invisible: bool = False,
        reason: str = "",
    ) -> Dict[str, Any]:
        if (attacker_sees_invisible or target_sees_invisible) and not reason.strip():
            raise ValueError("Seeing invisible actors requires an established visibility reason")
        if attack_mode == "thrown" and resolution_mode != "normal":
            raise ValueError("远程投掷不能使用近战击昏规则。")
        if cast_id:
            from spell_resolution import resolve_spell_attack
            result = resolve_spell_attack(state, attacker_ref, target_ref, cast_id, damage_type, roll_mode,
                                          attacker_sees_invisible, target_sees_invisible)
            return self._append_result(
                state, summary=f"{result['attacker_name']} {result['spell_name']}：{result['attack_total']} vs AC {result['target_ac']} -> {attack_outcome_text(result)}，{attack_damage_text(result)}",
                event_type="attack_resolved", payload={key: value for key, value in result.items() if key != "patch"},
                patch=result["patch"],
            )
        logic = GameLogic(state)
        logic.require_current_actor(attacker_ref)
        logic.require_turn_action_available("attack_target")
        requested_attack_bonus = attack_bonus
        requested_damage_expression = damage_expression
        attacker = self._linked_character(state, logic, attacker_ref)
        if attacker:
            profile = {} if attack_mode != "normal" else self.rules.resolve_character_attack_profile(
                attacker,
                attack_name=attack_name,
                requested_attack_bonus=attack_bonus,
                requested_damage_expression=damage_expression,
            )
            if attack_mode != "normal":
                from weapon_use import profile as use_profile
                profile = use_profile(self.rules, attacker, attack_name, attack_mode, distance_feet,
                                      damage_type, equivalent_weapon, reason, roll_mode)
                # 不提前抵消射程劣势，否则后续隐形优势会错误地再次获益。
            attack_bonus = int(profile["attack_bonus"])
            damage_expression = str(profile["damage_expression"])
            damage_type = str(profile["damage_type"])
            resolved_attack_name = str(profile["attack_name"])
            modifier_source = "character_sheet"
        else:
            from actor_gear import resolve_non_character_attack_profile

            cmb_attacker = logic.get_combatant(attacker_ref)
            nc_prof = resolve_non_character_attack_profile(
                logic,
                cmb_attacker,
                attack_name=attack_name,
                attack_bonus=attack_bonus,
                damage_expression=damage_expression,
                damage_type=damage_type,
            )
            attack_bonus = int(nc_prof["attack_bonus"])
            damage_expression = str(nc_prof["damage_expression"])
            damage_type = str(nc_prof["damage_type"])
            resolved_attack_name = str(nc_prof["attack_name"])
            modifier_source = str(nc_prof["source"])

        result = logic.resolve_attack(
            attacker_ref,
            target_ref,
            attack_bonus,
            damage_expression,
            damage_type,
            resolution_mode=resolution_mode,
            roll_mode=roll_mode,
            attacker_sees_invisible=attacker_sees_invisible,
            target_sees_invisible=target_sees_invisible,
            range_disadvantage=bool(attacker and profile.get('range_disadvantage')),
            distance_feet=distance_feet,
        )
        if not result:
            raise ValueError(f"Attack target not found: {target_ref}")

        damage_type_display = self.library.localize_game_terms(result["damage_type"])
        target_defeat_state_display = self.library.localize_game_terms(result["target_defeat_state"].title())
        payload = {
            "attacker_name": result["attacker_name"],
            "target_name": result["target_name"],
            "target_ac": result["target_ac"],
            "natural": result["natural"],
            "attack_total": result["attack_total"],
            "attack_detail": result["attack_detail"],
            "hit": result["hit"],
            "critical": result["critical"],
            "damage_total": result["damage_total"],
            "damage_detail": result["damage_detail"],
            "damage_expression": result["damage_expression"],
            "damage_roll": result["damage_roll"],
            "damage_type": result["damage_type"],
            "damage_type_display": damage_type_display,
            "resolution_mode": result["resolution_mode"],
            "roll_mode": result["roll_mode"],
            "attack_name": resolved_attack_name,
            "requested_attack_bonus": requested_attack_bonus,
            "requested_damage_expression": requested_damage_expression,
            "modifier_source": modifier_source,
            "target_hp_current": result["target_hp_current"],
            "target_defeat_state": result["target_defeat_state"],
            "target_defeat_state_display": target_defeat_state_display,
        }
        if attacker and attack_mode == 'thrown':
            from weapon_use import release_thrown
            result['patch'] = logic._merge_patches(result['patch'], release_thrown(attacker, resolved_attack_name))
        if attacker and attack_mode != 'normal':
            payload['weapon_use'] = profile
        payload["effect_events"] = result.get("effect_events", [])
        concentration_check = result.get("concentration_check")
        if concentration_check:
            payload["concentration_check"] = concentration_check
        hit_display = attack_outcome_text(result)
        summary = (
            f"{result['attacker_name']} 攻击 {result['target_name']}："
            f"{result['attack_total']} vs AC {result['target_ac']} -> {hit_display}"
        )
        if result["hit"]:
            summary += f"，{attack_damage_text(result)}"
            if damage_type:
                summary += f" {damage_type_display}"
            summary += self._concentration_summary(concentration_check)
            if result["target_defeat_state"] != "active":
                summary += f" | 目标{target_defeat_state_display}"
        action_patch = logic.mark_current_action_used("attack_target")
        return self._append_result(
            state,
            summary=summary,
            event_type="attack_resolved",
            payload=payload,
            patch=GameLogic._merge_patches(result["patch"], action_patch),
        )

    def skill_check(
        self,
        state: GameState,
        actor_ref: str,
        skill_name: str,
        dc: int = 0,
        modifier: Optional[int] = None,
        roll_mode: str = "normal",
    ) -> Dict[str, Any]:
        logic = GameLogic(state)
        logic.require_current_actor(actor_ref)
        logic.require_turn_action_available("roll_skill_check")
        actor = logic.get_character(actor_ref)
        canonical_skill_name = self.rules.normalize_skill_name(skill_name)
        if actor:
            resolved_modifier = self.rules.get_skill_modifier(actor, canonical_skill_name)
        elif modifier is not None:
            resolved_modifier = modifier
        else:
            combatant = logic.get_combatant(actor_ref)
            resolved_modifier = int(
                combatant.skills.get(
                    canonical_skill_name,
                    combatant.skills.get(
                        skill_name,
                        self._combatant_ability_modifier(combatant, SKILL_TO_ABILITY.get(canonical_skill_name, "wisdom")),
                    ),
                )
            ) if combatant else 0
        result = logic.roll_skill_check(
            actor_ref,
            canonical_skill_name,
            int(resolved_modifier),
            dc,
            roll_mode=roll_mode,
        )
        skill_display = self.library.localize_game_terms(canonical_skill_name)
        summary = f"{result['actor_name']} {skill_display}检定 {result['total']}"
        if dc > 0:
            summary += f" vs DC {dc} -> {check_outcome_text(result)}"
        elif result.get("natural") in (1, 20):
            summary += f" -> {check_outcome_text(result)}"
        action_patch = logic.mark_current_action_used("roll_skill_check")
        return self._append_result(
            state,
            summary=summary,
            event_type="skill_check",
            payload=result,
            patch=action_patch,
        )

    def saving_throw(
        self,
        state: GameState,
        target_ref: str,
        save_name: str,
        dc: int = 0,
        modifier: Optional[int] = None,
        roll_mode: str = "normal",
        source_ref: str = "",
        spell_name: str = "",
    ) -> Dict[str, Any]:
        from spell_rules import automatic_save_rule
        if automatic_save_rule(spell_name, self.library):
            raise ValueError("该法术的豁免由施法和来源事件自动结算，不可另行重掷。")
        logic = GameLogic(state)
        requested_save_name = save_name
        canonical_save_name = self.rules.normalize_save_name(save_name)
        target = self._linked_character(state, logic, target_ref)
        combatant = logic.get_combatant(target_ref)
        if not target and not combatant:
            raise ValueError(f"Saving throw target not found: {target_ref}")
        if target:
            resolved_modifier = self.rules.get_save_modifier(target, canonical_save_name)
            modifier_source = "character_sheet"
        elif modifier is not None:
            resolved_modifier = int(modifier)
            modifier_source = "explicit_non_character"
        else:
            resolved_modifier = int(
                combatant.saving_throws.get(
                    canonical_save_name,
                    combatant.saving_throws.get(
                        requested_save_name,
                        self._combatant_ability_modifier(combatant, canonical_save_name),
                    ),
                )
            )
            modifier_source = "combatant_sheet"

        requested_dc = int(dc or 0)
        resolved_dc = requested_dc
        dc_source = "explicit_effect"
        resolved_spell_name = ""
        if source_ref:
            source_character = self._linked_character(state, logic, source_ref)
            source_combatant = logic.get_combatant(source_ref)
            if not source_character and not source_combatant:
                raise ValueError(f"Saving throw source not found: {source_ref}")
            if source_character:
                if str(spell_name or "").strip():
                    spell_profile = self.rules.get_spell_save_profile(source_character, spell_name)
                    if canonical_save_name != spell_profile["save_name"]:
                        raise ValueError(
                            f"{spell_profile['spell_name']} requires a {spell_profile['save_name']} saving throw, "
                            f"not {canonical_save_name}"
                        )
                    resolved_dc = int(spell_profile["dc"])
                    dc_source = str(spell_profile["dc_source"])
                    resolved_spell_name = str(spell_profile["spell_name"])
                elif resolved_dc > 0:
                    dc_source = "explicit_character_effect"
                else:
                    raise ValueError("Character-caused saving throws require spell_name or positive dc")
            else:
                dc_source = "explicit_non_character_effect"
        elif str(spell_name or "").strip():
            raise ValueError("spell_name requires source_ref")
        if resolved_dc <= 0:
            raise ValueError("Saving throw DC must be a positive integer")

        result = logic.roll_saving_throw(
            target_ref,
            canonical_save_name,
            int(resolved_modifier),
            resolved_dc,
            roll_mode=roll_mode,
        )
        result["requested_save_name"] = requested_save_name
        result["modifier_source"] = modifier_source
        result["requested_dc"] = requested_dc
        result["dc_source"] = dc_source
        result["source_ref"] = source_ref
        result["spell_name"] = resolved_spell_name
        save_display = self.library.localize_game_terms(canonical_save_name.title())
        summary = f"{result['target_name']} {save_display}豁免 {result['total']} vs DC {resolved_dc} -> {check_outcome_text(result)}"
        return self._append_result(
            state,
            summary=summary,
            event_type="saving_throw",
            payload=result,
            patch=result.get("patch") or {},
        )

    def cast_spell(self, state: GameState, caster_ref: str, spell_name: str,
                   slot_level: int = 0, target_ref: str = "", damage_type: str = "", target_refs=None, as_ritual: bool = False) -> Dict[str, Any]:
        from spell_resolution import cast_spell, resolve_spell_attack
        logic = GameLogic(state)
        caster = self._linked_character(state, logic, caster_ref)
        if not caster:
            raise ValueError(f"Spell caster not found: {caster_ref}")
        profile = self.rules.get_spell_attack_profile(caster, spell_name, slot_level)
        if profile:
            if not target_ref or not (logic.get_character(target_ref) or logic.get_combatant(target_ref)):
                raise ValueError("Choose an existing target for the spell attack")
            if damage_type and damage_type not in profile["damage_types"]:
                raise ValueError("Unsupported spell damage type")
            if not damage_type and len(profile["damage_types"]) > 1:
                raise ValueError("Choose a damage type for this spell")
        payload, patch = cast_spell(state, self.rules, caster_ref, spell_name, slot_level, target_ref, target_refs, as_ritual=as_ritual)
        summary = f"{payload['caster_name']} 施放 {payload['spell_name']}"
        if payload["resolved_slot_level"]:
            summary += f"，消耗 {payload['resolved_slot_level']} 环法术位"
        elif payload.get("free_cast_resource"):
            summary += "（免费施法 · 不耗法术位）"
        direct_summaries = [
            str(event.get("direct_summary")).strip()
            for event in payload.get("effect_events", [])
            if str(event.get("direct_summary") or "").strip()
        ]
        if direct_summaries:
            summary += f" -> {'；'.join(direct_summaries)}"
        if payload["cast_id"]:
            attacks = [resolve_spell_attack(state, caster_ref, target_ref, payload["cast_id"], damage_type)
                       for _ in range(payload["attack_count"])]
            for attack in attacks:
                patch = GameLogic._merge_patches(patch, attack["patch"])
            payload["attacks"] = [{key: value for key, value in attack.items() if key != "patch"} for attack in attacks]
            summary += f"，命中 {sum(attack['hit'] for attack in attacks)} 次，共造成 {sum(attack['damage_total'] for attack in attacks)} 伤害"
        return self._append_result(state, summary=summary, event_type="spell_cast", payload=payload, patch=patch)


    def use_item(self, state: GameState, user_ref: str, item_name: str, quantity: int = 1, target_ref: str = "") -> Dict[str, Any]:
        from item_effects import enrich_effect_fields, item_action_cost
        from roll_capture import dice_context
        logic = GameLogic(state)
        user_preview, _ = logic._resolve_inventory_owner(user_ref)
        item_preview = logic.find_inventory_item(user_preview, item_name, require_positive_quantity=True)
        action_cost = item_action_cost(item_preview, item_name)
        logic.require_turn_slot_available(action_cost, "use_item")
        result = logic.use_inventory_item(
            user_ref=user_ref,
            item_name=item_name,
            quantity=quantity,
        )
        user = result["character"]
        user_id = str(result.get("user_id") or getattr(user, "character_id", "") or getattr(user, "combatant_id", ""))
        item = result["item"]
        enriched_item, _ = enrich_effect_fields(item, library=self.library)
        action_cost = item_action_cost(enriched_item, item.name)
        merged_patch = dict(result["patch"] or {})
        heal_total = 0
        heal_details: List[str] = []
        heal_hp_suffix = ""
        if enriched_item.healing_expression:
            eff_target_ref = str(target_ref or user_id).strip()
            target_actor = logic.get_character(eff_target_ref) or logic.get_combatant(eff_target_ref)
            if target_actor is not None:
                for _ in range(max(1, int(result["quantity"] or 1))):
                    with dice_context(
                        kind="healing",
                        actor=user.name,
                        target=target_actor.name,
                        label=self.library.localize_game_terms(item.name),
                        dc=None,
                    ):
                        rolled_amt, rolled_det = DiceRoller.roll(enriched_item.healing_expression)
                    heal_total += max(0, int(rolled_amt))
                    heal_details.append(rolled_det)
                if heal_total > 0:
                    hp_res = logic.update_target_hp(eff_target_ref, heal_total)
                    if hp_res and hp_res.get("patch"):
                        merged_patch = GameLogic._merge_patches(merged_patch, hp_res["patch"])
                    refreshed_target = logic.get_character(eff_target_ref) or logic.get_combatant(eff_target_ref) or target_actor
                    heal_hp_suffix = f" -> {refreshed_target.name} HP +{heal_total} -> {refreshed_target.hp_current}/{refreshed_target.hp_max}"
        payload = {
            "user_id": user_id,
            "user_name": user.name,
            "item_name": item.name,
            "item_name_display": self.library.localize_game_terms(item.name),
            "quantity_used": result["quantity"],
            "quantity_remaining": item.quantity,
            "action_cost": action_cost,
            **(
                {
                    "healing_expression": enriched_item.healing_expression,
                    "healing_total": heal_total,
                    "healing_detail": " + ".join(heal_details),
                }
                if enriched_item.healing_expression
                else {}
            ),
        }
        summary = f"{user.name} 使用 {result['quantity']} x {self.library.localize_game_terms(item.name)}{heal_hp_suffix}"
        action_patch = logic.mark_current_turn_slot_used(action_cost, "use_item")
        return self._append_result(
            state,
            summary=summary,
            event_type="item_used",
            payload=payload,
            patch=GameLogic._merge_patches(merged_patch, action_patch),
        )

    def use_feature(
        self,
        state: GameState,
        actor_ref: str,
        feature_name: str,
        action_cost: str = "action",
        resource_name: str = "",
        resource_cost: int = 0,
        reason: str = "",
        target_ref: str = "",
        distance_feet: Optional[float] = None,
        target_can_perceive: Optional[bool] = None,
    ) -> Dict[str, Any]:
        result = GameLogic(state).resolve_feature_use(
            actor_ref=actor_ref,
            feature_name=feature_name,
            action_cost=action_cost,
            resource_name=resource_name,
            resource_cost=resource_cost, target_ref=target_ref, distance_feet=distance_feet, target_can_perceive=target_can_perceive,
        )
        feature_display = self.library.localize_game_terms(result["feature_name"])
        payload = {
            "granted_die": result.get("granted_die"),
            "target_name": result.get("target_name"),
            "actor_type": result["actor_type"],
            "actor_id": result["actor_id"],
            "actor_name": result["actor_name"],
            "feature_name": result["feature_name"],
            "feature_name_display": feature_display,
            "action_cost": result["action_cost"],
            "action_cost_display": self._action_cost_display(result["action_cost"]),
            "resource_name": result["resource_name"],
            "resource_cost": result["resource_cost"],
            "resource_before": result["resource_before"],
            "resource_after": result["resource_after"],
            "reason": reason,
        }
        summary = (
            f"{result['actor_name']} 使用特性：{feature_display}"
            f"（{payload['action_cost_display']}）"
        )
        if result.get('granted_die'):
            summary += f" → {result['target_name']} 获得诗人激励 {result['granted_die']['expression']}（1小时）"
        if result["resource_cost"] > 0:
            summary += (
                f"，消耗 {result['resource_cost']} 点 {self.library.localize_game_terms(result['resource_name'])}"
                f"（{result['resource_after']} 剩余）"
            )
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        return self._append_result(
            state,
            summary=summary,
            event_type="feature_used",
            payload=payload,
            patch=result["patch"],
            content=reason,
        )

    # Story-state helpers persist rewards and chapter outcomes without requiring ad hoc JSON edits.
    def add_inventory_item(
        self,
        state: GameState,
        character_ref: str,
        item_name: str,
        quantity: int = 1,
        item_type: str = "misc",
        notes: str = "",
        source: str = "",
        tags: Optional[list[str]] = None,
        rules_name: str = "",
        damage_expression: str = "",
        damage_type: str = "",
        healing_expression: str = "",
        effect_description: str = "",
        properties: Optional[list[str]] = None,
        spell_name: str = "",
        spell_level: Optional[int] = None,
    ) -> Dict[str, Any]:
        logic = GameLogic(state)
        result = logic.add_inventory_item(
            character_ref=character_ref,
            item_name=item_name,
            quantity=quantity,
            item_type=item_type,
            notes=notes,
            source=source,
            tags=tags,
            rules_name=rules_name, damage_expression=damage_expression, damage_type=damage_type,
            healing_expression=healing_expression, effect_description=effect_description,
            properties=properties, spell_name=spell_name, spell_level=spell_level,
        )
        if not result:
            raise ValueError(f"Character not found for inventory update: {character_ref}")

        item = result["item"]
        unpacked_items = result.get("unpacked_items")
        if unpacked_items:
            pack_name = str(result.get("pack_name") or item_name)
            pack_display = self.library.localize_game_terms(pack_name)
            unpacked_preview = "、".join(
                f"{self.library.localize_game_terms(sub.name)}×{sub.quantity}"
                if sub.quantity > 1
                else self.library.localize_game_terms(sub.name)
                for sub in unpacked_items
            )
            return self._append_result(
                state,
                summary=f"{result['character'].name} 获得并拆开 {max(1, quantity)} x {pack_display}（{unpacked_preview}）",
                event_type="inventory_item_added",
                payload={
                    "character_id": result["character"].character_id,
                    "character_name": result["character"].name,
                    "item_name": pack_name,
                    "item_name_display": pack_display,
                    "quantity": max(1, quantity),
                    "item_type": "pack",
                    "item_type_display": self.library.localize_game_terms("pack"),
                    "unpacked": True,
                    "unpacked_items": [sub.model_dump(mode="json") for sub in unpacked_items],
                    "notes": notes,
                    "source": source,
                    "tags": list(tags or []),
                    "item": item.model_dump(mode="json"),
                },
                patch=result["patch"],
            )
        return self._append_result(
            state,
            summary=f"{result['character'].name} 获得 {item.quantity if quantity <= 0 else quantity} x {self.library.localize_game_terms(item.name)}",
            event_type="inventory_item_added",
            payload={
                "character_id": result["character"].character_id,
                "character_name": result["character"].name,
                "item_name": item.name,
                "item_name_display": self.library.localize_game_terms(item.name),
                "quantity": quantity,
                "item_type": item.type,
                "item_type_display": self.library.localize_game_terms(item.type),
                "notes": item.notes,
                "source": item.source,
                "tags": list(item.tags),
                "item": item.model_dump(mode="json"),
            },
            patch=result["patch"],
        )

    def record_evidence(
        self,
        state: GameState,
        title: str,
        summary: str,
        holder_ref: str = "",
        source_ref: str = "",
        location: str = "",
        tags: Optional[list[str]] = None,
        add_to_inventory: bool = True,
    ) -> Dict[str, Any]:
        logic = GameLogic(state)
        result = logic.record_evidence(
            title=title,
            summary=summary,
            holder_ref=holder_ref,
            source_ref=source_ref,
            location=location,
            tags=tags,
            add_to_inventory=add_to_inventory,
        )
        evidence = result["evidence"]
        holder = result.get("character")
        holder_name = holder.name if holder else ""
        return self._append_result(
            state,
            summary=f"证据已记录：{self.library.localize_game_terms(evidence.title)}",
            event_type="evidence_recorded",
            payload={
                "evidence_id": evidence.evidence_id,
                "title": evidence.title,
                "summary": evidence.summary,
                "holder_character_id": evidence.holder_character_id,
                "holder_character_name": holder_name,
                "source_ref": evidence.source_ref,
                "location": evidence.location,
                "tags": list(evidence.tags),
            },
            patch=result["patch"],
        )

    def record_search_outcome(
        self,
        state: GameState,
        searcher_ref: str,
        target_ref: str,
        summary: str,
        location: str = "",
        recovered_items: Optional[list[str]] = None,
        recovered_evidence_ids: Optional[list[str]] = None,
    ) -> Dict[str, Any]:
        logic = GameLogic(state)
        result = logic.record_search_outcome(
            searcher_ref=searcher_ref,
            target_ref=target_ref,
            summary=summary,
            location=location,
            recovered_items=recovered_items,
            recovered_evidence_ids=recovered_evidence_ids,
        )
        record = result["search_record"]
        return self._append_result(
            state,
            summary=f"搜索已记录：{result['character'].name} 搜索 {self.library.localize_game_terms(record.target_ref or '目标')}",
            event_type="search_recorded",
            payload=record.model_dump(mode="json"),
            patch=result["patch"],
        )

    def add_major_experience(self, state: GameState, character_ref: str, entry: str) -> Dict[str, Any]:
        logic = GameLogic(state)
        result = logic.add_major_experience(character_ref, entry)
        if not result:
            raise ValueError(f"Character not found for major experience: {character_ref}")

        return self._append_result(
            state,
            summary=f"重大经历已记录：{result['character'].name}",
            event_type="major_experience_recorded",
            payload={
                "character_id": result["character"].character_id,
                "character_name": result["character"].name,
                "entry": result["entry"],
            },
            patch=result["patch"],
        )

    def record_chapter_progress(
        self,
        state: GameState,
        title: str,
        summary: str,
        chapter_number: int = 0,
        completed: bool = False,
        next_chapter_title: str = "",
        next_chapter_summary: str = "",
    ) -> Dict[str, Any]:
        logic = GameLogic(state)
        result = logic.record_chapter_progress(
            title=title,
            summary=summary,
            chapter_number=chapter_number,
            completed=completed,
            next_chapter_title=next_chapter_title,
            next_chapter_summary=next_chapter_summary,
        )
        chapter = result["chapter"]
        return self._append_result(
            state,
            summary=f"章节已记录：{chapter.chapter_number} - {chapter.title}",
            event_type="chapter_recorded",
            payload=chapter.model_dump(mode="json"),
            patch=result["patch"],
        )

    def end_encounter(self, state: GameState) -> Dict[str, Any]:
        logic = GameLogic(state)
        outcome = logic.finalize_encounter()
        if not outcome:
            raise ValueError("No active encounter to end")

        encounter = outcome["encounter"]
        payload = {
            **outcome["summary_payload"],
            "adventure_log_entry": outcome["adventure_log_entry"],
        }
        return self._append_result(
            state,
            summary=outcome["summary"],
            event_type="encounter_ended",
            payload=payload,
            patch={
                "scene": state.scene,
                "campaign": {"phase": state.campaign.phase},
                "encounter": encounter.model_dump(mode="json"),
                "adventure_log": state.adventure_log,
            },
        )
