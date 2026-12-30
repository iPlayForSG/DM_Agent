"""Read-only prompt snapshot and tactical delta formatters mixed into GameLogic."""

from __future__ import annotations

from typing import Any, List

from models import Character


class PromptViewMixin:
    """Renders compact authoritative state summaries and tactical deltas for DM prompts."""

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
            conds = (
                ", ".join(self._library.localize_game_terms(s) for s in char.status_effects)
                if char.status_effects
                else "正常"
            )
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
            comp_conds = (
                ", ".join(self._library.localize_game_terms(s) for s in comp.status_effects)
                if comp.status_effects
                else "正常"
            )
            parts.append(
                f"- 同行盟友 {comp.name}[{comp.combatant_id}]: HP {comp.hp_current}/{comp.hp_max}, AC {comp.ac}, 状态[{comp_conds}]"
            )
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
            act_pool_str = (
                f" | 主动作额度已用={enc.turn_actions_used}/{enc.turn_actions_max}"
                if int(enc.turn_actions_max or 1) > 1
                else ""
            )
            ba_hint = (
                " | 轻型双持/附赠攻击仍可用=True"
                if (enc.turn_action_used and self.current_combatant_can_bonus_attack())
                else ""
            )
            parts.append(
                f"- 战斗第 {enc.round_number} 轮 | 当前行动者={cur_label} | 本回合主动作已用={enc.turn_action_used}{act_pool_str}{atk_progress}{ba_hint}"
            )
            for cid in enc.initiative_order:
                c = enc.combatants.get(cid)
                if c and not c.linked_character_id:
                    if c.defeat_state == "dead" and int(c.hp_current or 0) <= 0:
                        parts.append(f"  · {c.name}[{c.combatant_id}]({c.side}): 已死亡")
                        continue
                    c_cond = ",".join(c.status_effects) if c.status_effects else "正常"
                    passive_bits: List[str] = []
                    mid = str(getattr(c, "monster_template_id", "") or "").strip()
                    if mid:
                        tmpl = self.state.monster_templates.get(mid)
                        if tmpl is None:
                            from storage import MonsterStorage

                            tmpl = MonsterStorage().load_monster(mid)
                        if tmpl is not None:
                            if tmpl.damage_vulnerabilities:
                                passive_bits.append("易伤:" + ",".join(tmpl.damage_vulnerabilities))
                            if tmpl.damage_resistances:
                                passive_bits.append("抗性:" + ",".join(tmpl.damage_resistances))
                            if tmpl.damage_immunities:
                                passive_bits.append("免疫:" + ",".join(tmpl.damage_immunities))
                            if tmpl.condition_immunities:
                                passive_bits.append("状态免疫:" + ",".join(tmpl.condition_immunities))
                            if tmpl.senses:
                                s_str = ",".join(tmpl.senses) if isinstance(tmpl.senses, list) else str(tmpl.senses)
                                if s_str:
                                    passive_bits.append("感官:" + s_str)
                    passive_tail = (" | " + " | ".join(passive_bits)) if passive_bits else ""
                    parts.append(
                        f"  · {c.name}[{c.combatant_id}]({c.side}): HP {c.hp_current}/{c.hp_max}, AC {c.ac}, 先攻 {c.initiative}, {c.defeat_state}, {c_cond}{passive_tail}"
                    )
        return "\n".join(parts)

    def _format_character_inventory_summary(self, character: Character | Any) -> str:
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
                lines.append(
                    f"Granted die: {self.get_actor_name(bonus.target_id)} holds {bonus.expression} Bardic Inspiration from {self.get_actor_name(bonus.source_id)}; expires in {bonus.expires_at_seconds - self.state.rules_time_seconds}s. Failed D20 tests handle consumption automatically or pause for the player's decision."
                )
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
                        extra_bits.append(
                            f"Death Saves: {character.death_save_successes}/3 succ, {character.death_save_failures}/3 fail"
                        )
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
                lines.append(
                    f"{character.name} subclass: {character.subclass_name or 'none'}; class features: "
                    + "; ".join(f"Lv.{feature['level']} {feature['name']}" for feature in character.class_features)
                )

        active_companions = [v for v in self.state.scene_actors.values() if v.is_companion]
        non_companion_actors = [v for v in self.state.scene_actors.values() if not v.is_companion]
        if active_companions:
            lines.append(
                "Active Companions (temporary allies travelling with party; automatically join combat as side='ally'):"
            )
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
                    if tmpl.damage_vulnerabilities:
                        sec_parts.append(f"易伤:{','.join(tmpl.damage_vulnerabilities)}")
                    if tmpl.damage_resistances:
                        sec_parts.append(f"抗性:{','.join(tmpl.damage_resistances)}")
                    if tmpl.damage_immunities:
                        sec_parts.append(f"免疫:{','.join(tmpl.damage_immunities)}")
                    if tmpl.condition_immunities:
                        sec_parts.append(f"状态免疫:{','.join(tmpl.condition_immunities)}")
                    if tmpl.senses:
                        s_str = ",".join(tmpl.senses) if isinstance(tmpl.senses, list) else str(tmpl.senses)
                        if s_str:
                            sec_parts.append(f"感官:{s_str}")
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
                repeat = ", ".join(f"{event}={mode}" for event, mode in effect.repeat_saves.items()) or "none"
                initial_save = (
                    f"initial {effect.save_name} save already resolved (DC {effect.save_dc})"
                    if effect.save_name
                    else "no initial saving throw required"
                )
                lines.append(
                    f"- {effect.spell_name} [{effect.effect_id}]: {self.get_actor_name(effect.caster_id)} [{effect.caster_id}] -> {self.get_actor_name(effect.target_id)} [{effect.target_id}]; {', '.join(effect.conditions)}; concentration={'required' if effect.requires_concentration else 'not required'}; remaining {max(0, effect.expires_at_seconds - self.state.rules_time_seconds)}s; {initial_save}; repeat saves: {repeat}; end events: {effect.end_events}; game-time {self.state.rules_time_seconds}s."
                )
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
