"""Framework-neutral DM tool implementations for agent runtimes."""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional

from ability_scores import AbilityScoreService
from encounter_math import (
    defensive_challenge_rating,
    estimate_challenge_rating,
    estimate_encounter_difficulty,
    normalize_cr,
)
from spell_effects import effect_patch
from game_logic import DiceRoller, GameLogic
from library import Library
from models import Character, GameState, MonsterTemplate, MonsterTextEntry, ResourcePool, SessionEvent, SpellSlot, Stats, ToolResult
from rag import RAGEngine
from rules_catalog import ABILITY_ALIAS, SKILL_TO_ABILITY, RuleCatalog
from starter_shop import get_shop_catalog
from storage import MonsterStorage
from combat_feedback import attack_outcome_text, attack_damage_text, check_outcome_text
from roll_capture import dice_context
from pydantic import ValidationError
from world_state import WORLD_WRITES, LookupWorldEntry


def merge_patch(current: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(current)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_patch(merged[key], value)
        else:
            merged[key] = value
    return merged


_IGNORED_DELTA_FIELDS = frozenset({
    "chat_history",
    "timeline",
    "turn_traces",
    "latest_tool_results",
    "token_usage",
    "last_turn_token_usage",
    "state_version",
    "updated_at",
    "pending_turn",
})


def reconcile_state_delta(
    accumulated: Dict[str, Any],
    before_state: GameState,
    after_state: GameState,
    explicit_patch: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """合并显式 state_patch 与真实前后快照差异，自动补齐遗漏的原地修改并剔除已被删除的实体键。"""
    merged = merge_patch(accumulated, explicit_patch) if explicit_patch else dict(accumulated)
    before_raw = before_state.model_dump(mode="json")
    after_raw = after_state.model_dump(mode="json")

    for top_key, after_val in after_raw.items():
        if top_key in _IGNORED_DELTA_FIELDS:
            continue
        before_val = before_raw.get(top_key)
        if before_val == after_val:
            continue
        if top_key in ("characters", "scene_actors") and isinstance(after_val, dict) and isinstance(before_val, dict):
            sub_delta = dict(merged.get(top_key) or {}) if isinstance(merged.get(top_key), dict) else {}
            for eid, edata in after_val.items():
                if before_val.get(eid) != edata:
                    sub_delta[eid] = merge_patch(sub_delta[eid], edata) if isinstance(sub_delta.get(eid), dict) and isinstance(edata, dict) else edata
            for stale_id in list(sub_delta.keys()):
                if stale_id not in after_val:
                    sub_delta.pop(stale_id, None)
            if set(before_val.keys()) - set(after_val.keys()):
                merged[top_key] = dict(after_val)
            elif sub_delta:
                merged[top_key] = sub_delta
        elif top_key == "encounter" and isinstance(after_val, dict):
            enc_before = before_val if isinstance(before_val, dict) else {}
            enc_delta = dict(merged.get("encounter") or {}) if isinstance(merged.get("encounter"), dict) else {}
            for ek, ev in after_val.items():
                if ek == "combatants" and isinstance(ev, dict):
                    cb_before = enc_before.get("combatants") if isinstance(enc_before.get("combatants"), dict) else {}
                    cb_delta = dict(enc_delta.get("combatants") or {}) if isinstance(enc_delta.get("combatants"), dict) else {}
                    for cid, cdata in ev.items():
                        if cb_before.get(cid) != cdata:
                            cb_delta[cid] = merge_patch(cb_delta[cid], cdata) if isinstance(cb_delta.get(cid), dict) and isinstance(cdata, dict) else cdata
                    for stale_cid in list(cb_delta.keys()):
                        if stale_cid not in ev:
                            cb_delta.pop(stale_cid, None)
                    if set(cb_before.keys()) - set(ev.keys()):
                        enc_delta["combatants"] = dict(ev)
                    elif cb_delta:
                        enc_delta["combatants"] = cb_delta
                elif enc_before.get(ek) != ev:
                    enc_delta[ek] = ev
            if enc_delta:
                merged["encounter"] = enc_delta
        elif top_key == "world" and isinstance(after_val, dict) and isinstance(before_val, dict):
            w_delta = dict(merged.get("world") or {}) if isinstance(merged.get("world"), dict) else {}
            for wk in ("entries", "prepared_encounters"):
                w_after_map = after_val.get(wk) if isinstance(after_val.get(wk), dict) else {}
                w_before_map = before_val.get(wk) if isinstance(before_val.get(wk), dict) else {}
                if w_after_map != w_before_map:
                    if set(w_before_map.keys()) - set(w_after_map.keys()):
                        w_delta[wk] = dict(w_after_map)
                    else:
                        sub_w = dict(w_delta.get(wk) or {}) if isinstance(w_delta.get(wk), dict) else {}
                        for wid, wdata in w_after_map.items():
                            if w_before_map.get(wid) != wdata:
                                sub_w[wid] = wdata
                        for stale_wid in list(sub_w.keys()):
                            if stale_wid not in w_after_map:
                                sub_w.pop(stale_wid, None)
                        w_delta[wk] = sub_w
            if w_delta:
                merged["world"] = w_delta
        elif top_key not in merged:
            merged[top_key] = after_val

    # 最终一致性清理：若本回合较早步改过某实体、较晚步将其删除，确保删除态不被旧增量覆盖
    for map_key in ("characters", "scene_actors"):
        if isinstance(merged.get(map_key), dict) and isinstance(after_raw.get(map_key), dict):
            for k in list(merged[map_key].keys()):
                if k not in after_raw[map_key]:
                    merged[map_key].pop(k, None)
    if isinstance(merged.get("encounter"), dict) and isinstance(after_raw.get("encounter"), dict):
        if isinstance(merged["encounter"].get("combatants"), dict) and isinstance(after_raw["encounter"].get("combatants"), dict):
            for k in list(merged["encounter"]["combatants"].keys()):
                if k not in after_raw["encounter"]["combatants"]:
                    merged["encounter"]["combatants"].pop(k, None)
    return merged


@dataclass
class AgentToolExecution:
    ok: bool
    payload: Dict[str, Any] = field(default_factory=dict)
    tool_result: Optional[ToolResult] = None
    timeline_event: Optional[SessionEvent] = None
    state_patch: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    error_response: Dict[str, Any] = field(default_factory=dict)

    def response(self, include_ok: bool = True) -> Dict[str, Any]:
        if not self.ok:
            if self.error_response:
                return self.error_response
            return {"ok": False, "error": self.error}
        if not include_ok:
            return dict(self.payload)
        return {"ok": True, **self.payload}


_CANONICAL_SKILL_MAP: Dict[str, str] = {
    "acrobatics": "Acrobatics",
    "杂技": "Acrobatics",
    "animal_handling": "Animal Handling",
    "animal handling": "Animal Handling",
    "驯兽": "Animal Handling",
    "arcana": "Arcana",
    "奥秘": "Arcana",
    "athletics": "Athletics",
    "运动": "Athletics",
    "deception": "Deception",
    "欺瞒": "Deception",
    "history": "History",
    "历史": "History",
    "insight": "Insight",
    "洞悉": "Insight",
    "intimidation": "Intimidation",
    "威吓": "Intimidation",
    "investigation": "Investigation",
    "调查": "Investigation",
    "medicine": "Medicine",
    "医药": "Medicine",
    "nature": "Nature",
    "自然": "Nature",
    "perception": "Perception",
    "察觉": "Perception",
    "performance": "Performance",
    "表演": "Performance",
    "persuasion": "Persuasion",
    "游说": "Persuasion",
    "religion": "Religion",
    "宗教": "Religion",
    "sleight_of_hand": "Sleight of Hand",
    "sleight of hand": "Sleight of Hand",
    "巧手": "Sleight of Hand",
    "stealth": "Stealth",
    "隐匿": "Stealth",
    "survival": "Survival",
    "求生": "Survival",
}


def _canonical_skill_name(raw: str) -> str:
    clean = " ".join(str(raw or "").split()).strip()
    if not clean:
        return ""
    return _CANONICAL_SKILL_MAP.get(clean.casefold(), _CANONICAL_SKILL_MAP.get(clean, clean))


class AgentToolService:
    """Runs DM tools without depending on orchestration runtime objects."""

    def __init__(
        self,
        rag_engine: RAGEngine,
        monster_storage: MonsterStorage,
        rules_catalog: RuleCatalog,
    ):
        self.rag_engine = rag_engine
        self.monster_storage = monster_storage
        self.rules_catalog = rules_catalog
        self.library = Library()
        self.ability_scores = AbilityScoreService(rules_catalog)

    def _build_event(
        self,
        event_type: str,
        summary: str,
        content: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> SessionEvent:
        return SessionEvent(type=event_type, summary=summary, content=content, payload=payload or {})

    def _success(
        self,
        *,
        tool_name: str,
        summary: str,
        payload: Dict[str, Any],
        event_type: str,
        content: str = "",
        state_patch: Optional[Dict[str, Any]] = None,
        status: str = "success",
    ) -> AgentToolExecution:
        tool_result = ToolResult(tool_name=tool_name, summary=summary, payload=payload, status=status)
        event = self._build_event(event_type=event_type, summary=summary, content=content, payload=payload)
        return AgentToolExecution(
            ok=True,
            payload=payload,
            tool_result=tool_result,
            timeline_event=event,
            state_patch=state_patch or {},
        )

    @staticmethod
    def _error(message: str, response: Optional[Dict[str, Any]] = None) -> AgentToolExecution:
        return AgentToolExecution(ok=False, error=message, error_response=response or {})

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

    @staticmethod
    def _combatant_ability_modifier(combatant, ability_name: str) -> int:
        attr = ABILITY_ALIAS.get(ability_name, ability_name).lower()
        return (getattr(combatant.stats, attr, 10) - 10) // 2

    @staticmethod
    def _roll_mode_summary(roll_mode: str) -> str:
        if roll_mode == "advantage":
            return "（优势）"
        if roll_mode == "disadvantage":
            return "（劣势）"
        return ""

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
    def _normalize_text_entries(entries: Optional[List[Any]]) -> List[MonsterTextEntry]:
        normalized: List[MonsterTextEntry] = []
        for index, item in enumerate(entries or [], start=1):
            if isinstance(item, MonsterTextEntry):
                normalized.append(item)
                continue
            if isinstance(item, dict):
                name = str(item.get("name") or f"Entry {index}").strip() or f"Entry {index}"
                desc = str(item.get("description") or item.get("desc") or "").strip()
                if desc:
                    normalized.append(MonsterTextEntry(name=name, description=desc))
                continue
            text = str(item).strip()
            if text:
                normalized.append(MonsterTextEntry(name=f"Entry {index}", description=text))
        return normalized

    def _load_monster_template(self, state: GameState, monster_ref: str) -> Optional[MonsterTemplate]:
        from adventure_service import ensure_selected_module_templates

        ensure_selected_module_templates(state)
        clean_ref = str(monster_ref or "").strip()
        if not clean_ref:
            return None
        monster = state.monster_templates.get(clean_ref)
        if monster:
            return monster
        for template in state.monster_templates.values():
            if template.name.casefold() == clean_ref.casefold():
                return template
        for template in state.monster_templates.values():
            base = template.name.split("·")[0].split("（")[0].replace("“", "").replace("”", "").strip()
            if len(base) >= 2 and (base.casefold() == clean_ref.casefold() or clean_ref in template.name):
                return template
        loaded = self.monster_storage.load_monster(clean_ref) if self.monster_storage else None
        if loaded:
            return loaded
        return self.monster_storage.find_best_template(clean_ref) if (self.monster_storage and hasattr(self.monster_storage, "find_best_template")) else None

    def lookup_rules(self, state: GameState, query: str, n_results: int = 3) -> AgentToolExecution:
        normalized_query = (query or "").strip()
        if not normalized_query:
            return self._error("query is required")
        if not self.rag_engine.is_ready():
            return self._error(
                self.rag_engine.last_error or "RAG is not available",
                {
                    "ok": False,
                    "error": self.rag_engine.last_error or "RAG is not available",
                    "rag_status": self.rag_engine.status_payload(),
                },
            )

        snippets = self.library.localize_rag_snippets(
            self.rag_engine.search(normalized_query, n_results=n_results)
        )
        payload = {
            "query": normalized_query,
            "result_count": len(snippets),
            "snippets": snippets,
        }
        return self._success(
            tool_name="knowledge.lookup_rules",
            summary=f"规则检索“{self.library.localize_game_terms(normalized_query)}”返回 {len(snippets)} 条片段",
            payload=payload,
            event_type="rules_retrieved",
            content=normalized_query,
            status="success" if snippets else "empty",
        )

    def generate_ability_scores(
        self,
        state: GameState,
        method: str = "standard_array",
        scores: Optional[Dict[str, int]] = None,
    ) -> AgentToolExecution:
        result = self.ability_scores.generate(method, scores)
        normalized_method = str(result.get("method") or method).strip().lower()
        method_labels = {
            "point_buy": "point buy",
            "standard_array": "standard array",
            "rolled": "4d6 drop lowest",
        }
        return self._success(
            tool_name="character.generate_ability_scores",
            summary=f"Prepared ability scores using {method_labels.get(normalized_method, normalized_method)}.",
            payload=result,
            event_type="ability_scores_generated",
            content=normalized_method,
        )


    def roll_dice(
        self,
        state: GameState,
        expression: str,
        reason: str = "",
        visibility: str = "public",
    ) -> AgentToolExecution:
        normalized_visibility = str(visibility or "public").strip().casefold()
        if normalized_visibility not in {"public", "hidden"}:
            return self._error("visibility must be public or hidden")
        with dice_context(visibility=normalized_visibility, reason=reason):
            total, detail = DiceRoller.roll(expression)
        payload = {
            "expression": expression,
            "reason": reason,
            "total": total,
            "detail": detail,
            "visibility": normalized_visibility,
        }
        return self._success(
            tool_name="dice.roll",
            summary=f"掷骰 {expression}: {detail} = {total}" + (f" | {self.library.localize_game_terms(reason)}" if reason else ""),
            payload=payload,
            event_type="dice_result",
            content=reason,
        )

    def adjust_hp(self, state: GameState, target_ref: str, amount: int, reason: str = "") -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.update_target_hp(target_ref, amount)
        if not result:
            return self._error(f"Target not found: {target_ref}")

        target = result["target"]
        payload = {
            "target_type": result["target_type"],
            "target_id": getattr(target, "character_id", getattr(target, "combatant_id", "")),
            "target_name": target.name,
            "amount": amount,
            "reason": reason,
            "hp_current": target.hp_current,
            "hp_max": target.hp_max,
        }
        payload["effect_events"] = result.get("effect_events", [])
        concentration_check = result.get("concentration_check")
        if concentration_check:
            payload["concentration_check"] = concentration_check
        summary = (
            f"{target.name} HP {amount:+d} -> {target.hp_current}/{target.hp_max}"
            + self._concentration_summary(concentration_check)
            + (f" | {self.library.localize_game_terms(reason)}" if reason else "")
        )
        return self._success(
            tool_name="target.adjust_hp",
            summary=summary,
            payload=payload,
            event_type="hp_changed",
            content=reason,
            state_patch=result["patch"],
        )

    def add_status(self, state: GameState, target_ref: str, status: str) -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.add_status(target_ref, status)
        if not result:
            return self._error(f"Target not found: {target_ref}")

        target = result["target"]
        display_status = self.library.localize_game_terms(status)
        payload = {
            "target_type": result["target_type"],
            "target_name": target.name,
            "status": status,
            "status_display": display_status,
            "status_effects": list(target.status_effects),
            "status_effects_display": [
                self.library.localize_game_terms(item) for item in target.status_effects
            ],
        }
        return self._success(
            tool_name="target.add_status",
            summary=f"{target.name} 获得状态：{display_status}",
            payload=payload,
            event_type="status_added",
            state_patch=result["patch"],
        )

    def remove_status(self, state: GameState, target_ref: str, status: str) -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.remove_status(target_ref, status)
        if not result:
            return self._error(f"Target not found: {target_ref}")

        target = result["target"]
        display_status = self.library.localize_game_terms(status)
        payload = {
            "target_type": result["target_type"],
            "target_name": target.name,
            "status": status,
            "status_display": display_status,
            "status_effects": list(target.status_effects),
            "status_effects_display": [
                self.library.localize_game_terms(item) for item in target.status_effects
            ],
        }
        return self._success(
            tool_name="target.remove_status",
            summary=f"{target.name} 移除状态：{display_status}",
            payload=payload,
            event_type="status_removed",
            state_patch=result["patch"],
        )

    def append_adventure_log(self, state: GameState, entry: str) -> AgentToolExecution:
        logic = GameLogic(state)
        logic.append_adventure_log(entry)
        payload = {"entry": entry, "log_size": len(state.adventure_log)}
        return self._success(
            tool_name="log.append",
            summary=f"冒险日志已记录：{entry}",
            payload=payload,
            event_type="log_entry",
            content=entry,
        )

    def adjust_currency(self, state: GameState, character_ref: str, amount: int, denomination: str = "gp", reason: str = "") -> AgentToolExecution:
        logic = GameLogic(state)
        owner, owner_kind = logic._resolve_inventory_owner(character_ref)
        try:
            result = logic.adjust_currency(character_ref, amount, denomination, reason)
        except ValueError as exc:
            return self._error(str(exc))
        is_hidden_actor = bool(
            owner_kind == "combatant"
            and (not getattr(owner, "is_companion", False) or getattr(owner, "conceal_companion_stats", False))
        )
        summary = f"{result['character_name']}：{result['coin_name']} {amount:+d} | {reason}"
        if result['change_made']:
            summary += '（已按等值钱币找零）'
        payload = {k: v for k, v in result.items() if k != 'patch'}
        if is_hidden_actor:
            payload["visibility"] = "hidden"
        return self._success(tool_name='currency.adjust', summary=summary,
            payload=payload, state_patch=result['patch'], event_type='currency_adjusted')

    def add_inventory_item(
        self,
        state: GameState,
        character_ref: str,
        item_name: str,
        quantity: int = 1,
        item_type: str = "misc",
        notes: str = "",
        source: str = "",
        tags: Optional[List[str]] = None,
        is_equipped: bool = False,
        rules_name: str = "",
        damage_expression: str = "",
        damage_type: str = "",
        healing_expression: str = "",
        effect_description: str = "",
        properties: Optional[list[str]] = None,
        spell_name: str = "",
        spell_level: Optional[int] = None,
        transfer_from_ref: str = "",
        replaces_item: str = "",
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            result = logic.add_inventory_item(
                character_ref=character_ref,
                item_name=item_name,
                quantity=quantity,
                item_type=item_type,
                notes=notes,
                source=source,
                tags=tags,
                is_equipped=is_equipped,
                rules_name=rules_name, damage_expression=damage_expression, damage_type=damage_type,
                healing_expression=healing_expression, effect_description=effect_description,
                properties=properties, spell_name=spell_name, spell_level=spell_level,
                transfer_from_ref=transfer_from_ref,
                replaces_item=replaces_item,
            )
        except ValueError as exc:
            return self._error(str(exc))
        if not result:
            return self._error(f"Character or actor not found: {character_ref}")

        owner = result["character"]
        owner_id = str(result.get("owner_id") or getattr(owner, "character_id", "") or getattr(owner, "combatant_id", ""))
        owner_kind = str(result.get("owner_kind") or "character")
        is_hidden_actor = bool(
            owner_kind == "combatant"
            and (not getattr(owner, "is_companion", False) or getattr(owner, "conceal_companion_stats", False))
        )
        item = result["item"]
        if result.get("removed_quantity"):
            removed_qty = int(result["removed_quantity"])
            rem_qty = int(result.get("remaining_quantity") or 0)
            disp_name = self.library.localize_game_terms(item.name)
            payload = {
                "character_id": owner_id,
                "character_name": owner.name,
                "item_name": item.name,
                "item_name_display": disp_name,
                "quantity": -removed_qty,
                "removed_quantity": removed_qty,
                "remaining_quantity": rem_qty,
                "item_type": item.type,
                "item_type_display": self.library.localize_game_terms(item.type),
                **({"visibility": "hidden"} if is_hidden_actor else {}),
            }
            return self._success(
                tool_name="character.add_inventory_item",
                summary=f"{owner.name} 移除 {removed_qty} x {disp_name}（剩余 {rem_qty}）",
                payload=payload,
                event_type="inventory_item_removed",
                state_patch=result["patch"],
            )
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
            payload = {
                "character_id": owner_id,
                "character_name": owner.name,
                "item_name": pack_name,
                "item_name_display": pack_display,
                "quantity": quantity,
                "item_type": "pack",
                "item_type_display": self.library.localize_game_terms("pack"),
                "unpacked": True,
                "unpacked_items": [sub.model_dump(mode="json") for sub in unpacked_items],
                "notes": notes,
                "source": source,
                "tags": list(tags or []),
                "item": item.model_dump(mode="json"),
                **({"visibility": "hidden"} if is_hidden_actor else {}),
            }
            return self._success(
                tool_name="character.add_inventory_item",
                summary=f"{owner.name} 获得并拆开 {quantity} x {pack_display}（{unpacked_preview}）",
                payload=payload,
                event_type="inventory_item_added",
                state_patch=result["patch"],
            )
        transferred_from = str(result.get("transferred_from") or "")
        replaced_from = str(result.get("replaced_item") or "")
        transfer_note = f"（自 {transferred_from} 移交/搜获）" if transferred_from else ""
        replace_note = f"（替换原 {self.library.localize_game_terms(replaced_from)}）" if replaced_from else ""
        payload = {
            "character_id": owner_id,
            "character_name": owner.name,
            "item_name": item.name,
            "item_name_display": self.library.localize_game_terms(item.name),
            "quantity": quantity,
            "item_type": item.type,
            "item_type_display": self.library.localize_game_terms(item.type),
            "notes": item.notes,
            "source": item.source,
            "tags": list(item.tags),
            "item": item.model_dump(mode="json"),
            **({"transferred_from": transferred_from} if transferred_from else {}),
            **({"replaced_item": replaced_from} if replaced_from else {}),
            **({"visibility": "hidden"} if is_hidden_actor else {}),
        }
        return self._success(
            tool_name="character.add_inventory_item",
            summary=f"{owner.name} 获得 {quantity} x {self.library.localize_game_terms(item.name)}{transfer_note}{replace_note}",
            payload=payload,
            event_type="inventory_item_added",
            state_patch=result["patch"],
        )

    def _write_world(self, state: GameState, name: str, args: dict) -> AgentToolExecution:
        try:
            command = WORLD_WRITES[name].model_validate(args)
            entry = command.apply(state)
        except ValidationError as exc:
            fields = ", ".join(".".join(map(str, issue["loc"])) for issue in exc.errors()[:4])
            return self._error(f"Invalid world entry fields: {fields}")
        except ValueError as exc:
            return self._error(str(exc))
        serialized = entry.model_dump(mode="json")
        outcome = self._success(
            tool_name=name, summary="战役世界记录已更新", event_type="world_updated",
            payload={"visibility": "hidden"},
            state_patch={"world": {"entries": {command.entry_id: serialized}}},
        )
        if name == "advance_world_clock":
            evidence = {
                "clock_id": command.entry_id,
                "basis": command.basis,
                "trigger": entry.fact.trigger,
                "progress": entry.progress,
            }
            outcome.tool_result.payload.update(evidence)
            outcome.timeline_event.payload.update(evidence)
        if name == "reveal_world_entry":
            outcome.timeline_event.payload["discovery_published"] = True
            outcome.timeline_event.content = f"{entry.discovery.title}：{entry.discovery.summary}"
        # ToolMessage 可携带 DM 继续行动需要的信息，历史/时间线记录仅保留隐藏标记。
        outcome.payload = {"entry_id": command.entry_id, "entry": serialized}
        state.world.entries[command.entry_id] = entry
        return outcome

    def record_world_entry(self, state: GameState, **args) -> AgentToolExecution:
        return self._write_world(state, "record_world_entry", args)

    def advance_world_clock(self, state: GameState, **args) -> AgentToolExecution:
        return self._write_world(state, "advance_world_clock", args)

    def reveal_world_entry(self, state: GameState, **args) -> AgentToolExecution:
        return self._write_world(state, "reveal_world_entry", args)

    def lookup_world_entry(self, state: GameState, **args) -> AgentToolExecution:
        try:
            query = LookupWorldEntry.model_validate(args)
        except ValidationError:
            return self._error("Provide a world ID or title of at most 100 characters.")
        return AgentToolExecution(ok=True, payload=query.search(state.world))

    def record_evidence(
        self,
        state: GameState,
        title: str,
        summary: str,
        holder_ref: str = "",
        source_ref: str = "",
        location: str = "",
        tags: Optional[List[str]] = None,
        add_to_inventory: bool = True,
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            result = logic.record_evidence(
                title=title,
                summary=summary,
                holder_ref=holder_ref,
                source_ref=source_ref,
                location=location,
                tags=tags,
                add_to_inventory=add_to_inventory,
            )
        except ValueError as exc:
            return self._error(str(exc))

        evidence = result["evidence"]
        holder = result.get("character")
        payload = {
            "evidence_id": evidence.evidence_id,
            "title": evidence.title,
            "summary": evidence.summary,
            "holder_character_id": evidence.holder_character_id,
            "holder_character_name": holder.name if holder else "",
            "source_ref": evidence.source_ref,
            "location": evidence.location,
            "tags": list(evidence.tags),
        }
        return self._success(
            tool_name="story.record_evidence",
            summary=f"证据已记录：{self.library.localize_game_terms(evidence.title)}",
            payload=payload,
            event_type="evidence_recorded",
            state_patch=result["patch"],
        )

    def record_search_outcome(
        self,
        state: GameState,
        searcher_ref: str,
        target_ref: str,
        summary: str,
        location: str = "",
        recovered_items: Optional[List[str]] = None,
        recovered_evidence_ids: Optional[List[str]] = None,
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            result = logic.record_search_outcome(
                searcher_ref=searcher_ref,
                target_ref=target_ref,
                summary=summary,
                location=location,
                recovered_items=recovered_items,
                recovered_evidence_ids=recovered_evidence_ids,
            )
        except ValueError as exc:
            return self._error(str(exc))

        record = result["search_record"]
        payload = record.model_dump(mode="json")
        return self._success(
            tool_name="story.record_search_outcome",
            summary=f"搜索已记录：{result['character'].name} 搜索 {self.library.localize_game_terms(record.target_ref or '目标')}",
            payload=payload,
            event_type="search_recorded",
            state_patch=result["patch"],
        )

    def record_major_experience(self, state: GameState, character_ref: str, entry: str) -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.add_major_experience(character_ref, entry)
        if not result:
            return self._error(f"Character not found: {character_ref}")

        payload = {
            "character_id": result["character"].character_id,
            "character_name": result["character"].name,
            "entry": result["entry"],
        }
        return self._success(
            tool_name="character.record_major_experience",
            summary=f"重大经历已记录：{result['character'].name}",
            payload=payload,
            event_type="major_experience_recorded",
            state_patch=result["patch"],
        )

    def record_chapter_progress(
        self,
        state: GameState,
        chapter_title: str,
        summary: str,
        chapter_number: int = 0,
        completed: bool = False,
        next_chapter_title: str = "",
        next_chapter_summary: str = "",
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.record_chapter_progress(
            title=chapter_title,
            summary=summary,
            chapter_number=chapter_number,
            completed=completed,
            next_chapter_title=next_chapter_title,
            next_chapter_summary=next_chapter_summary,
        )
        chapter = result["chapter"]
        payload = {
            **chapter.model_dump(mode="json"),
            "current_chapter_number": state.campaign.current_chapter_number,
            "current_chapter_title": state.campaign.current_chapter_title,
        }
        msg = f"章节已记录：{chapter.chapter_number} - {chapter.title}"
        if completed:
            msg = (
                f"第 {chapter.chapter_number} 章《{chapter.title}》已完结，已切换至第 "
                f"{state.campaign.current_chapter_number} 章《{state.campaign.current_chapter_title}》"
            )
        return self._success(
            tool_name="campaign.record_chapter_progress",
            summary=msg,
            payload=payload,
            event_type="chapter_recorded",
            state_patch=result["patch"],
        )

    def set_defeat_state(self, state: GameState, target_ref: str, defeat_state: str) -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.set_defeat_state(target_ref, defeat_state)
        if not result:
            return self._error(f"Target not found: {target_ref}")

        target = result["target"]
        defeat_state_display = self.library.localize_game_terms(target.defeat_state.title())
        payload = {
            "target_name": target.name,
            "target_ref": target_ref,
            "defeat_state": target.defeat_state,
            "defeat_state_display": defeat_state_display,
            "status_effects": list(target.status_effects),
            "status_effects_display": [
                self.library.localize_game_terms(item) for item in target.status_effects
            ],
        }
        return self._success(
            tool_name="combat.set_defeat_state",
            summary=f"{target.name} 败北状态：{defeat_state_display}",
            payload=payload,
            event_type="defeat_state_set",
            state_patch=result["patch"],
        )

    def set_scene(
        self,
        state: GameState,
        scene: str,
        location: str = "",
        clear_previous_scene_actors: bool = False,
        keep_actor_refs: Optional[List[str]] = None,
    ) -> AgentToolExecution:
        if clear_previous_scene_actors and state.encounter and state.encounter.active:
            return self._error("当前战斗仍在进行中，不能通过 set_scene 清空在场单位；请先结束战斗或在新遭遇中使用 clear_previous_scene_actors。")
        logic = GameLogic(state)
        normalized = logic.set_scene(scene)
        patch: Dict[str, Any] = {"scene": normalized}
        payload: Dict[str, Any] = {"scene": normalized}
        clean_loc = str(location or "").strip()
        if clean_loc:
            resolved_loc = logic.resolve_display_label(clean_loc)
            state.campaign.current_location = resolved_loc
            payload["location"] = resolved_loc
            patch["campaign"] = {"current_location": resolved_loc, "phase": state.campaign.phase}
        if clear_previous_scene_actors:
            from scene_actors import clear_non_companion_scene_actors

            cleared = clear_non_companion_scene_actors(state, keep_refs=keep_actor_refs)
            payload["cleared_scene_actors"] = cleared
            patch["scene_actors"] = {k: v.model_dump(mode="json") for k, v in state.scene_actors.items()}
            patch["active_spell_effects"] = [e.model_dump(mode="json") for e in state.active_spell_effects]
            patch["granted_dice"] = [b.model_dump(mode="json") for b in state.granted_dice]
            if state.encounter is not None:
                patch["encounter"] = state.encounter.model_dump(mode="json")
        loc_suffix = f"（{payload['location']}）" if payload.get("location") else ""
        clear_suffix = (
            f"，已清理上一场景遗留人物：{', '.join(payload['cleared_scene_actors'])}"
            if payload.get("cleared_scene_actors")
            else ""
        )
        return self._success(
            tool_name="scene.set",
            summary=f"场景切换为：{self.library.localize_game_terms(normalized)}{loc_suffix}{clear_suffix}",
            payload=payload,
            event_type="scene_changed",
            state_patch=patch,
        )

    def set_active_character(self, state: GameState, character_ref: str) -> AgentToolExecution:
        logic = GameLogic(state)
        character = logic.set_active_character(character_ref)
        if not character:
            return self._error(f"Character not found: {character_ref}")

        payload = {
            "active_character_id": character.character_id,
            "active_character_name": character.name,
        }
        return self._success(
            tool_name="character.set_active",
            summary=f"当前角色：{character.name}",
            payload=payload,
            event_type="active_character_changed",
            state_patch={"active_character_id": character.character_id},
        )

    def _stealth_action(self, state, function, tool_name, **kwargs):
        work = state.model_copy(deep=True)
        try:
            payload, patch = function(work, self.rules_catalog, **kwargs)
        except ValueError as exc:
            return self._error(str(exc))
        # 合法检定失败仍保留动作消耗；参数/前提错误则完全不采用工作快照。
        state.characters, state.encounter, state.scene_actors = work.characters, work.encounter, work.scene_actors
        state.granted_dice = work.granted_dice
        patch['granted_dice'] = [b.model_dump(mode='json') for b in state.granted_dice]
        spent_combat_action = bool(
            payload.get("action_spent")
            or (tool_name == "search_hidden" and state.encounter and state.encounter.active and not payload.get("passive"))
        )
        cost_note = "（动作）" if spent_combat_action else ""
        summary = f"{payload.get('actor_name', '')} {payload.get('label', tool_name)}{cost_note}"
        if "success" in payload:
            summary += f"：{payload.get('total', payload.get('stealth_total'))} vs DC {payload.get('dc', 15)}，{check_outcome_text(payload)}"
        return self._success(tool_name=tool_name, summary=summary, payload=payload,
                             event_type="stealth_resolved", state_patch=patch)

    def hide_actor(self, state: GameState, actor_ref: str, cover: str = "three_quarters", observed: bool = False,
                   reason: str = "", roll_mode: str = "normal"):
        from stealth_rules import hide_actor
        return self._stealth_action(state, hide_actor, "hide_actor", actor_ref=actor_ref, cover=cover,
                                    observed=observed, reason=reason, roll_mode=roll_mode)

    def search_hidden(self, state: GameState, actor_ref: str, target_ref: str,
                      passive: bool = False, roll_mode: str = "normal"):
        from stealth_rules import search_hidden
        return self._stealth_action(state, search_hidden, "search_hidden", actor_ref=actor_ref,
                                    target_ref=target_ref, passive=passive, roll_mode=roll_mode)

    def end_hiding(self, state: GameState, actor_ref: str, reason: str = ""):
        from stealth_rules import end_hiding, actor_for
        if not reason.strip():
            return self._error("Explain the noise, exposure or voluntary end of hiding")
        work = state.model_copy(deep=True)
        logic = GameLogic(work)
        actor = actor_for(logic, actor_ref)
        try:
            patch = end_hiding(logic, actor_ref)
        except ValueError as exc:
            return self._error(str(exc))
        state.characters, state.encounter, state.scene_actors = work.characters, work.encounter, work.scene_actors
        return self._success(tool_name="end_hiding", summary=f"{actor.name} 结束躲藏：{reason}",
                             payload={"actor_name": actor.name, "reason": reason, "ended": bool(patch)},
                             event_type="stealth_resolved", state_patch=patch)

    def register_scene_actor(self, state: GameState, name: str, source: str = "scene", creature_type: str = "",
                             ability_scores: Optional[Dict[str, int]] = None, template_ref: str = "",
                             hp_max: int = 10, ac: int = 10, saving_throws: Optional[Dict[str, int]] = None,
                             condition_immunities: Optional[List[str]] = None,
                             items: Optional[List[Any]] = None,
                             remove_items: Optional[List[str]] = None,
                             replace_template_items: bool = False) -> AgentToolExecution:
        from adventure_service import ensure_selected_module_templates
        from scene_actors import register_actor

        ensure_selected_module_templates(state)
        template = None
        if template_ref:
            template = self._load_monster_template(state, template_ref)
            if not template:
                return self._error("未找到指定NPC模板，请使用模组专属模板 ID、MM25 中英文怪物名，或传入完整六维 ability_scores")
        elif not ability_scores:
            clean_name = str(name or "").strip()
            template = next(
                (
                    tmpl
                    for tmpl in state.monster_templates.values()
                    if tmpl.name.casefold() == clean_name.casefold()
                    or (clean_name and (clean_name in tmpl.name or tmpl.name in clean_name))
                ),
                None,
            )
            if template is None and self.monster_storage:
                template = self.monster_storage.find_best_template(f"{name} {source}")
        work = state.model_copy(deep=True)
        try:
            actor, reused = register_actor(
                GameLogic(work),
                name,
                creature_type,
                ability_scores,
                source,
                hp_max,
                ac,
                saving_throws,
                condition_immunities,
                template,
                items=items,
                remove_items=remove_items,
                replace_template_items=replace_template_items,
            )
        except ValueError as exc:
            return self._error(str(exc))
        state.scene_actors, state.encounter = work.scene_actors, work.encounter
        patch: Dict[str, Any] = {
            "scene_actors": {key: value.model_dump(mode="json") for key, value in state.scene_actors.items()},
            "encounter": state.encounter.model_dump(mode="json") if state.encounter else None,
        }
        if state.monster_templates:
            patch["monster_templates"] = {k: v.model_dump(mode="json") for k, v in state.monster_templates.items()}
        reg_payload: Dict[str, Any] = {"actor": actor.model_dump(mode="json"), "reused": reused}
        tmpl_summary = self._compact_monster_template_summary(template)
        if tmpl_summary:
            reg_payload["template_summary"] = tmpl_summary
        return self._success(tool_name="scene.register_actor", summary=f"已确认场景人物：{actor.name}",
            payload=reg_payload,
            state_patch=patch,
            event_type="scene_actor_registered")

    @staticmethod
    def _compact_monster_template_summary(template: Optional[MonsterTemplate]) -> Optional[Dict[str, Any]]:
        if template is None:
            return None
        from actor_gear import format_template_gear_brief

        summary: Dict[str, Any] = {
            "monster_id": template.monster_id,
            "name": template.name,
            "creature_type": template.creature_type,
            "challenge_rating": template.challenge_rating,
            "hp_max": template.hp_max,
            "ac": template.ac,
        }
        gear_brief = format_template_gear_brief(template)
        if gear_brief:
            summary["default_gear"] = gear_brief
        for field in ("traits", "actions", "bonus_actions", "reactions"):
            entries = getattr(template, field, None) or []
            if entries:
                summary[field] = [
                    f"{e.name}: {e.description}" if getattr(e, "description", "") else str(getattr(e, "name", e))
                    for e in entries[:4]
                ]
        return summary

    _LORE_TRANSLITERATION_PAIRS: tuple[tuple[str, str], ...] = (
        ("瑞纳尔", "雷纳尔"),
        ("无烬", "无冬"),
        ("无烬", "奈沃兰波"),
        ("瓦罗", "沃洛"),
        ("格达姆", "盖达姆"),
        ("那兹纳尔", "内兹纳"),
        ("桑巴莱特", "桑巴拉特"),
        ("胡克瑞乐", "胡克尔"),
    )

    @classmethod
    def _lore_names_match(cls, a: str, b: str) -> bool:
        ca = str(a or "").strip().casefold()
        cb = str(b or "").strip().casefold()
        if not ca or not cb:
            return False
        if ca == cb or ca in cb or cb in ca:
            return True
        na, nb = ca, cb
        for canonical, legacy in cls._LORE_TRANSLITERATION_PAIRS:
            na = na.replace(legacy, canonical)
            nb = nb.replace(legacy, canonical)
        na_first = re.split(r"[·\s（(]+", na)[0]
        nb_first = re.split(r"[·\s（(]+", nb)[0]
        return bool(
            na == nb
            or na in nb
            or nb in na
            or (len(na_first) >= 2 and na_first == nb_first)
        )

    def recruit_companion(
        self,
        state: GameState,
        name: str,
        template_ref: str = "",
        role: str = "",
        source: str = "剧情同行",
        creature_type: str = "humanoid",
        ability_scores: Optional[Dict[str, int]] = None,
        hp_max: int = 10,
        ac: int = 10,
        initiative_bonus: Optional[int] = None,
        saving_throws: Optional[Dict[str, int]] = None,
        condition_immunities: Optional[List[str]] = None,
        combat_controller: str = "dm",
        conceal_stats: bool = False,
        items: Optional[List[Any]] = None,
        remove_items: Optional[List[str]] = None,
        replace_template_items: bool = False,
    ) -> AgentToolExecution:
        from adventure_service import ensure_selected_module_templates
        from scene_actors import upsert_companion_actor

        ensure_selected_module_templates(state)
        clean_name = " ".join(str(name or "").split()).strip()
        if not clean_name:
            return self._error("招募同行盟友需要明确的人物名称。")

        template = None
        if str(template_ref or "").strip():
            template = self._load_monster_template(state, template_ref)
            if not template:
                return self._error(f"未找到指定的同行盟友模板：{template_ref}")
        else:
            template = next(
                (
                    tmpl
                    for tmpl in state.monster_templates.values()
                    if self._lore_names_match(clean_name, tmpl.name)
                ),
                None,
            )

        work = state.model_copy(deep=True)
        logic = GameLogic(work)
        try:
            actor, reused = upsert_companion_actor(
                logic,
                clean_name,
                template=template,
                role=role,
                source=logic.resolve_display_label(source) if source else "剧情同行",
                creature=creature_type,
                ability_scores=ability_scores,
                hp_max=hp_max,
                ac=ac,
                initiative_bonus=initiative_bonus,
                saving_throws=saving_throws,
                condition_immunities=condition_immunities,
                conceal_stats=conceal_stats,
                items=items,
                remove_items=remove_items,
                replace_template_items=replace_template_items,
            )
        except ValueError as exc:
            return self._error(str(exc))

        ctrl = "player" if str(combat_controller or "").strip().lower() == "player" else "dm"
        work.combat_controllers[actor.combatant_id] = ctrl

        if work.encounter and work.encounter.active and actor.combatant_id not in work.encounter.combatants:
            ally_cmb = actor.model_copy(deep=True)
            ally_cmb.side = "ally"
            ally_cmb.is_companion = True
            work.encounter.combatants[ally_cmb.combatant_id] = ally_cmb
            work.encounter.initiative_order.append(ally_cmb.combatant_id)
            logic.roll_initiative(ally_cmb.combatant_id)

        world_patched = False
        for entry in (work.world.entries or {}).values():
            if getattr(entry.fact, "kind", "") == "npc" and self._lore_names_match(clean_name, entry.fact.title):
                if getattr(entry.fact, "actor_id", None) != actor.combatant_id:
                    entry.fact.actor_id = actor.combatant_id
                    world_patched = True

        role_note = f"（{actor.companion_role}）" if actor.companion_role else ""
        logic.append_adventure_log(f"同行盟友加入：{actor.name}{role_note}")

        state.scene_actors = work.scene_actors
        state.encounter = work.encounter
        state.combat_controllers = work.combat_controllers
        state.adventure_log = work.adventure_log
        state.world = work.world

        patch: Dict[str, Any] = {
            "scene_actors": {k: v.model_dump(mode="json") for k, v in state.scene_actors.items()},
            "combat_controllers": dict(state.combat_controllers),
            "adventure_log": list(state.adventure_log),
        }
        if state.encounter is not None:
            patch["encounter"] = state.encounter.model_dump(mode="json")
        if state.monster_templates:
            patch["monster_templates"] = {k: v.model_dump(mode="json") for k, v in state.monster_templates.items()}
        if world_patched:
            patch["world"] = state.world.model_dump(mode="json")

        payload = {
            "actor_id": actor.combatant_id,
            "name": actor.name,
            "side": actor.side,
            "is_companion": True,
            "companion_role": actor.companion_role,
            "combat_controller": ctrl,
            "template_id": actor.monster_template_id,
            "hp_current": actor.hp_current,
            "hp_max": actor.hp_max,
            "ac": actor.ac,
            "reused": reused,
        }
        return self._success(
            tool_name="party.recruit_companion",
            summary=f"同行盟友已随队：{actor.name}（HP {actor.hp_current}/{actor.hp_max}, AC {actor.ac}）",
            payload=payload,
            state_patch=patch,
            event_type="companion_recruited",
            content=actor.companion_role,
        )

    def dismiss_companion(
        self,
        state: GameState,
        companion_ref: str,
        reason: str = "",
    ) -> AgentToolExecution:
        clean_ref = str(companion_ref or "").strip()
        if not clean_ref:
            return self._error("请指定要解除同行状态的盟友名称或 ID。")

        target = state.scene_actors.get(clean_ref)
        if target is None:
            target = next(
                (
                    actor
                    for actor in state.scene_actors.values()
                    if actor.name == clean_ref or (actor.is_companion and clean_ref in actor.name)
                ),
                None,
            )
        if target is None:
            return self._error(f"未找到同行盟友：{clean_ref}")

        target.is_companion = False
        target.side = "neutral"
        state.combat_controllers.pop(target.combatant_id, None)

        if state.encounter and target.combatant_id in state.encounter.combatants:
            logic_enc = GameLogic(state)
            logic_enc.remove_combatant(target.combatant_id)

        logic = GameLogic(state)
        clean_reason = self.library.localize_game_terms(reason.strip()) if str(reason or "").strip() else "阶段同行告一段落"
        logic.append_adventure_log(f"同行盟友暂别：{target.name}（{clean_reason}）")

        patch: Dict[str, Any] = {
            "scene_actors": {k: v.model_dump(mode="json") for k, v in state.scene_actors.items()},
            "combat_controllers": dict(state.combat_controllers),
            "adventure_log": list(state.adventure_log),
        }
        if state.encounter is not None:
            patch["encounter"] = state.encounter.model_dump(mode="json")

        return self._success(
            tool_name="party.dismiss_companion",
            summary=f"同行盟友已暂别：{target.name}",
            payload={
                "actor_id": target.combatant_id,
                "name": target.name,
                "is_companion": False,
                "reason": clean_reason,
            },
            state_patch=patch,
            event_type="companion_dismissed",
            content=clean_reason,
        )

    def check_spell_sequence(self, state: GameState, caster_ref: str, casts: List[Dict[str, Any]], preserve_effects: bool = True) -> AgentToolExecution:
        from action_preflight import check_spell_sequence
        from spell_rules import RuleConflict
        try:
            payload = check_spell_sequence(state, self.rules_catalog, caster_ref, casts, preserve_effects)
        except RuleConflict as exc:
            payload = {"valid": False, "conflicts": [str(exc)]}
        except ValueError as exc:
            return self._error(str(exc))
        return self._success(tool_name="rules.check_spell_sequence", summary="复合施法检查通过" if payload["valid"] else "；".join(payload["conflicts"]),
                             payload=payload, event_type="spell_sequence_checked")

    def report_rule_conflict(self, state: GameState, message: str) -> AgentToolExecution:
        message = str(message or "").strip()
        if not message or len(message) > 1200:
            return self._error("规则反馈需为1至1200字的具体问题说明")
        return self._success(tool_name="rules.feedback", summary=message,
                             payload={"message": message}, event_type="rules_feedback")

    def start_encounter(
        self,
        state: GameState,
        enemy_names: List[str],
        enemy_hp: int = 10,
        enemy_ac: int = 10,
        auto_roll_initiative: bool = True,
        surprised_refs: Optional[List[str]] = None,
        surprise_reason: str = "",
        approach_reason: str = "",
        surprise_basis: str = "hidden",
        clear_previous_scene_actors: bool = False,
        keep_actor_refs: Optional[List[str]] = None,
        enemy_items: Optional[Dict[str, List[Any]]] = None,
    ) -> AgentToolExecution:
        if surprise_basis not in {"hidden", "other"}:
            return self._error("Surprise basis must be hidden or other")
        if surprised_refs and surprise_basis == "other" and not approach_reason.strip():
            return self._error("Explain the established non-hiding cause of an unaware combat start")
        before_actor_names = {
            aid: actor.name
            for aid, actor in state.scene_actors.items()
            if not actor.is_companion
        }
        if state.encounter and not state.encounter.active:
            for cid, cmb in state.encounter.combatants.items():
                if not cmb.linked_character_id and not cmb.is_companion:
                    before_actor_names.setdefault(cid, cmb.name)

        work = state.model_copy(deep=True)
        logic = GameLogic(work)
        try:
            encounter = logic.start_encounter(
                enemy_names,
                enemy_hp=enemy_hp,
                enemy_ac=enemy_ac,
                surprised_refs=surprised_refs,
                surprise_reason=surprise_reason,
                clear_previous_scene_actors=clear_previous_scene_actors,
                keep_actor_refs=keep_actor_refs,
                enemy_items=enemy_items,
            )
        except ValueError as exc:
            return self._error(str(exc))
        if auto_roll_initiative:
            for combatant_id in encounter.initiative_order:
                combatant = encounter.combatants.get(combatant_id)
                if combatant and combatant.initiative is None:
                    logic.roll_initiative(combatant.combatant_id)

        state.characters, state.encounter, state.scene, state.campaign = work.characters, work.encounter, work.scene, work.campaign
        state.scene_actors = work.scene_actors
        state.active_spell_effects = work.active_spell_effects
        state.granted_dice = work.granted_dice
        state.active_character_id = work.active_character_id

        combatant_statblocks: Dict[str, Any] = {}
        for cmb in encounter.combatants.values():
            mid = str(cmb.monster_template_id or "").strip()
            if not mid or mid in combatant_statblocks:
                continue
            tmpl_obj = self._load_monster_template(state, mid)
            tmpl_summary = self._compact_monster_template_summary(tmpl_obj)
            if tmpl_summary:
                combatant_statblocks[mid] = tmpl_summary

        surviving_ids = set(state.scene_actors.keys()) | set(encounter.combatants.keys())
        cleared_actors = (
            [aname for aid, aname in before_actor_names.items() if aid not in surviving_ids]
            if clear_previous_scene_actors
            else []
        )

        payload = {
            "encounter_id": encounter.encounter_id,
            "enemy_names": enemy_names,
            "combatant_count": len(encounter.combatants),
            "balance_advice": self.rules_catalog.encounter_participant_advice(state, enemy_names),
            "round_number": encounter.round_number,
            "surprised_names": [c.name for c in encounter.combatants.values() if c.surprised_at_start],
            "surprise_reason": surprise_reason,
            "approach_reason": approach_reason,
            "surprise_basis": surprise_basis,
            "current_combatant_id": state.encounter.current_combatant_id if state.encounter else None,
            **({"cleared_scene_actors": cleared_actors} if cleared_actors else {}),
            **({"combatant_statblocks": combatant_statblocks} if combatant_statblocks else {}),
        }
        return self._success(
            tool_name="encounter.start",
            summary=f"遭遇开始：{len(enemy_names)} 组敌人",
            payload=payload,
            event_type="encounter_started",
            state_patch={
                "scene": "combat",
                "encounter": encounter.model_dump(mode="json"),
                "scene_actors": {k: v.model_dump(mode="json") for k, v in state.scene_actors.items()},
                "active_character_id": state.active_character_id,
            },
        )

    def add_enemy(
        self,
        state: GameState,
        name: str,
        hp_max: int = 10,
        ac: int = 10,
        initiative_bonus: int = 0,
        side: str = "enemy",
        auto_roll_initiative: bool = True,
        items: Optional[List[Any]] = None,
        remove_items: Optional[List[str]] = None,
        replace_template_items: bool = False,
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        combatant = logic.add_enemy(
            name=name,
            hp_max=hp_max,
            ac=ac,
            initiative_bonus=initiative_bonus,
            side=side,
            items=items,
            remove_items=remove_items,
            replace_template_items=replace_template_items,
        )
        if auto_roll_initiative and combatant.initiative is None:
            logic.roll_initiative(combatant.combatant_id)

        payload = {
            "combatant_id": combatant.combatant_id,
            "name": combatant.name,
            "hp_current": combatant.hp_current,
            "hp_max": combatant.hp_max,
            "ac": combatant.ac,
            "initiative_bonus": combatant.initiative_bonus,
            "side": combatant.side,
        }
        return self._success(
            tool_name="encounter.add_enemy",
            summary=f"敌人已加入：{combatant.name}",
            payload=payload,
            event_type="combatant_added",
            state_patch={"scene": "combat", "encounter": state.encounter.model_dump(mode="json")},
        )

    def save_monster_template(
        self,
        state: GameState,
        name: str,
        creature_type: str = "Beast",
        challenge_rating: str = "1",
        hp_max: int = 10,
        ac: int = 10,
        initiative_bonus: int = 0,
        size: str = "Medium",
        alignment: str = "Unaligned",
        speed: Any = 30,
        notes: str = "",
        traits: Optional[List[Any]] = None,
        actions: Optional[List[Any]] = None,
        reactions: Optional[List[Any]] = None,
        bonus_actions: Optional[List[Any]] = None,
        gear: Optional[List[Any]] = None,
    ) -> AgentToolExecution:
        if isinstance(speed, str):
            speed_match = re.search(r"\d+", speed)
            parsed_speed = int(speed_match.group(0)) if speed_match else 30
        else:
            parsed_speed = int(speed or 30)
        monster = MonsterTemplate(
            name=name,
            creature_type=creature_type,
            challenge_rating=challenge_rating,
            hp_max=hp_max,
            ac=ac,
            initiative_bonus=initiative_bonus,
            size=size,
            alignment=alignment,
            speed=parsed_speed,
            notes=notes,
            traits=self._normalize_text_entries(traits),
            actions=self._normalize_text_entries(actions),
            reactions=self._normalize_text_entries(reactions),
            bonus_actions=self._normalize_text_entries(bonus_actions),
            gear=list(gear or []),
            source="game-authored",
        )
        state.monster_templates[monster.monster_id] = monster

        payload = {
            "monster_id": monster.monster_id,
            "name": monster.name,
            "creature_type": monster.creature_type,
            "challenge_rating": monster.challenge_rating,
            "scope": "game",
        }
        return self._success(
            tool_name="monster.save_game_template",
            summary=f"本局怪物模板已保存：{monster.name}",
            payload=payload,
            event_type="monster_template_saved",
            state_patch={"monster_templates": {monster.monster_id: monster.model_dump(mode="json")}},
        )

    def spawn_monster_from_template(
        self,
        state: GameState,
        monster_ref: str,
        quantity: int = 1,
        custom_name: str = "",
        hp_override: int = 0,
        side: str = "enemy",
        auto_roll_initiative: bool = True,
        items: Optional[List[Any]] = None,
        remove_items: Optional[List[str]] = None,
        replace_template_items: bool = False,
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        monster = self._load_monster_template(state, monster_ref)
        if not monster:
            return self._error(f"Monster template not found: {monster_ref}")

        spawned = logic.add_monster_from_template(
            monster=monster,
            quantity=quantity,
            custom_name=custom_name,
            hp_override=hp_override or None,
            side=side,
            items=items,
            remove_items=remove_items,
            replace_template_items=replace_template_items,
        )
        if auto_roll_initiative:
            for combatant in spawned:
                if combatant.initiative is None:
                    logic.roll_initiative(combatant.combatant_id)
        payload = {
            "monster_id": monster.monster_id,
            "monster_name": monster.name,
            "quantity": len(spawned),
            "combatant_ids": [combatant.combatant_id for combatant in spawned],
        }
        return self._success(
            tool_name="monster.spawn_from_template",
            summary=f"Spawned {len(spawned)} combatant(s) from template {monster.name}",
            payload=payload,
            event_type="monster_spawned",
            state_patch={"scene": "combat", "encounter": state.encounter.model_dump(mode="json")},
        )

    def attack_target(
        self,
        state: GameState,
        attacker_ref: str,
        target_ref: str,
        attack_bonus: Optional[int] = None,
        damage_expression: str = "",
        damage_type: str = "",
        resolution_mode: str = "normal",
        reason: str = "",
        attack_name: str = "",
        attack_mode: str = "normal",
        distance_feet: Optional[float] = None,
        equivalent_weapon: str = "",
        roll_mode: str = "normal",
        action_cost: str = "auto",
        cast_id: str = "",
        attacker_sees_invisible: bool = False,
        target_sees_invisible: bool = False,
    ) -> AgentToolExecution:
        if (attacker_sees_invisible or target_sees_invisible) and not reason.strip():
            return self._error("Seeing invisible actors requires an established visibility reason")
        if attack_mode == "thrown" and resolution_mode != "normal":
            return self._error("远程投掷不能使用近战击昏规则。")
        if cast_id:
            from spell_resolution import resolve_spell_attack
            try:
                result = resolve_spell_attack(state, attacker_ref, target_ref, cast_id, damage_type, roll_mode,
                                               attacker_sees_invisible, target_sees_invisible)
            except ValueError as exc:
                return self._error(str(exc))
            in_combat = bool(state.encounter and state.encounter.active)
            spell_disp = self.library.localize_game_terms(result["spell_name"])
            cost_note = "（法术攻击结算）" if in_combat else ""
            damage_type_disp = self.library.localize_game_terms(result.get("damage_type", ""))
            summary = (
                f"{result['attacker_name']} {spell_disp}{cost_note}"
                f"{self._roll_mode_summary(result.get('roll_mode', 'normal'))}："
                f"{result['attack_total']} vs AC {result['target_ac']} -> {attack_outcome_text(result)}"
            )
            if result["hit"]:
                summary += f"，{attack_damage_text(result)}"
                if damage_type_disp:
                    summary += f" {damage_type_disp}"
                summary += self._concentration_summary(result.get("concentration_check"))
                if result.get("target_defeat_state", "active") != "active":
                    defeat_disp = self.library.localize_game_terms(str(result["target_defeat_state"]).title())
                    summary += f" | 目标{defeat_disp}"
            if reason:
                summary += f" | {self.library.localize_game_terms(reason)}"
            return self._success(
                tool_name="combat.attack_target", event_type="attack_resolved",
                summary=summary,
                payload={key: value for key, value in result.items() if key != "patch"}, state_patch=result["patch"],
            )
        logic = GameLogic(state)
        try:
            logic.require_current_actor(attacker_ref)
        except ValueError as exc:
            return self._error(str(exc))

        from stealth_rules import actor_for, is_invisible, combine_roll_mode
        combine_roll_mode(roll_mode,
            advantage=is_invisible(actor_for(logic, attacker_ref)) and not target_sees_invisible,
            disadvantage=is_invisible(actor_for(logic, target_ref)) and not attacker_sees_invisible)

        requested_attack_bonus = attack_bonus
        requested_damage_expression = damage_expression
        attacker = self._linked_character(state, logic, attacker_ref)
        effective_slot = "action"
        is_offhand_light = False
        is_light_weapon = False
        if attacker:
            try:
                base_profile = {} if attack_mode != "normal" else self.rules_catalog.resolve_character_attack_profile(
                    attacker,
                    attack_name=attack_name,
                    requested_attack_bonus=attack_bonus,
                    requested_damage_expression=damage_expression,
                    offhand_light=False,
                )
            except ValueError as exc:
                return self._error(str(exc))
            if attack_mode != "normal":
                from weapon_use import profile as use_profile
                try:
                    base_profile = use_profile(self.rules_catalog, attacker, attack_name, attack_mode, distance_feet,
                                               damage_type, equivalent_weapon, reason, roll_mode)
                except ValueError as exc:
                    return self._error(str(exc))
            w_props = {str(p).strip() for p in (base_profile.get("properties") or [])}
            is_light_weapon = bool(w_props & {"Light", "轻型"})
            is_two_handed = bool(w_props & {"Two-Handed", "双手"})
            is_ranged = bool(w_props & {"Ranged", "远程"})
            try:
                effective_slot, is_offhand_light = logic.resolve_attack_action_slot(
                    attacker,
                    action_cost,
                    is_light_weapon=is_light_weapon,
                    is_two_handed=is_two_handed,
                    is_ranged=is_ranged,
                )
            except ValueError as exc:
                return self._error(str(exc))
            if is_offhand_light and attack_mode == "normal":
                profile = self.rules_catalog.resolve_character_attack_profile(
                    attacker,
                    attack_name=attack_name,
                    requested_attack_bonus=attack_bonus,
                    requested_damage_expression=damage_expression,
                    offhand_light=True,
                )
            elif is_offhand_light and attack_mode == "thrown" and not self.rules_catalog.character_has_two_weapon_fighting(attacker):
                profile = dict(base_profile)
                m_die = re.match(r"^(\d+d\d+)([+-]\d+)?$", str(profile.get("damage_expression") or "").strip())
                if m_die and m_die.group(2) and int(m_die.group(2)) > 0:
                    profile["damage_expression"] = m_die.group(1)
            else:
                profile = base_profile
            attack_bonus = int(profile["attack_bonus"])
            damage_expression = str(profile["damage_expression"])
            damage_type = str(profile["damage_type"])
            resolved_attack_name = str(profile["attack_name"])
            modifier_source = "character_sheet"
        else:
            try:
                effective_slot, is_offhand_light = logic.resolve_attack_action_slot(None, action_cost)
            except ValueError as exc:
                return self._error(str(exc))
            from actor_gear import resolve_non_character_attack_profile

            cmb_attacker = logic.get_combatant(attacker_ref)
            try:
                nc_prof = resolve_non_character_attack_profile(
                    logic,
                    cmb_attacker,
                    attack_name=attack_name,
                    attack_bonus=attack_bonus,
                    damage_expression=damage_expression,
                    damage_type=damage_type,
                )
            except ValueError as exc:
                return self._error(str(exc))
            attack_bonus = int(nc_prof["attack_bonus"])
            damage_expression = str(nc_prof["damage_expression"])
            damage_type = str(nc_prof["damage_type"])
            resolved_attack_name = str(nc_prof["attack_name"])
            modifier_source = str(nc_prof["source"])

        result = logic.resolve_attack(
            attacker_ref=attacker_ref,
            target_ref=target_ref,
            attack_bonus=attack_bonus,
            damage_expression=damage_expression,
            damage_type=damage_type,
            resolution_mode=resolution_mode,
            roll_mode=roll_mode,
            attacker_sees_invisible=attacker_sees_invisible,
            target_sees_invisible=target_sees_invisible,
            range_disadvantage=bool(attacker and profile.get('range_disadvantage')),
            distance_feet=distance_feet,
        )
        if not result:
            return self._error(f"Attack target not found: {target_ref}")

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
            "reason": reason,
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
        try:
            action_patch = logic.mark_current_turn_slot_used(
                effective_slot,
                "attack_target",
                is_light_weapon=is_light_weapon,
            )
        except ValueError as exc:
            return self._error(str(exc))
        payload["action_cost"] = effective_slot
        payload["offhand_light"] = bool(is_offhand_light)
        in_combat = bool(state.encounter and state.encounter.active)
        atk_name_disp = self.library.localize_game_terms(resolved_attack_name) if resolved_attack_name else ""
        tag_parts: List[str] = []
        if atk_name_disp:
            tag_parts.append(atk_name_disp)
        if in_combat and state.encounter:
            if effective_slot == "bonus_action":
                tag_parts.append("附赠动作 · 双持副手" if is_offhand_light else "附赠动作")
            else:
                used_atks = int(state.encounter.turn_attacks_used or 1)
                max_atks = int(state.encounter.turn_attacks_max or 1)
                if max_atks > 1:
                    sub_label = (
                        f"动作 · 多段攻击 1/{max_atks}"
                        if used_atks == 1
                        else f"同动作追击 {used_atks}/{max_atks}"
                    )
                    if is_offhand_light:
                        sub_label += " · 迅击副手"
                    tag_parts.append(sub_label)
                else:
                    tag_parts.append("动作")
        tag_text = f"（{' · '.join(tag_parts)}）" if tag_parts else ""
        hit_display = attack_outcome_text(result)
        summary = (
            f"{result['attacker_name']} 攻击 {result['target_name']}{tag_text}{self._roll_mode_summary(result['roll_mode'])}："
            f"{result['attack_total']} vs AC {result['target_ac']} -> "
            f"{hit_display}"
        )
        if result["hit"]:
            summary += f"，{attack_damage_text(result)}"
            if damage_type:
                summary += f" {damage_type_display}"
            if result.get("damage_modifier_note"):
                summary += f"（{result['damage_modifier_note']}）"
            summary += self._concentration_summary(concentration_check)
            if result["target_defeat_state"] != "active":
                summary += f" | 目标{target_defeat_state_display}"
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        return self._success(
            tool_name="combat.attack_target",
            summary=summary,
            payload=payload,
            event_type="attack_resolved",
            content=reason,
            state_patch=GameLogic._merge_patches(result["patch"], action_patch),
        )

    def roll_skill_check(
        self,
        state: GameState,
        actor_ref: str,
        skill_name: str,
        modifier: Optional[int] = None,
        dc: int = 0,
        reason: str = "",
        roll_mode: str = "normal",
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            logic.require_current_actor(actor_ref)
            logic.require_turn_action_available("roll_skill_check")
        except ValueError as exc:
            return self._error(str(exc))

        requested_skill_name = skill_name
        canonical_skill_name = self.rules_catalog.normalize_skill_name(skill_name)
        actor = logic.get_character(actor_ref)
        resolved_modifier: Optional[int] = None
        if actor:
            resolved_modifier = self.rules_catalog.get_skill_modifier(actor, canonical_skill_name)
        else:
            combatant = logic.get_combatant(actor_ref)
            if combatant:
                resolved_modifier = int(
                    combatant.skills.get(
                        canonical_skill_name,
                        combatant.skills.get(
                            requested_skill_name,
                            self._combatant_ability_modifier(
                                combatant,
                                SKILL_TO_ABILITY.get(canonical_skill_name, "wisdom"),
                            ),
                        ),
                    )
                )
        result = logic.roll_skill_check(
            actor_ref=actor_ref,
            skill_name=canonical_skill_name,
            modifier=int(resolved_modifier or 0),
            dc=dc,
            roll_mode=roll_mode,
        )
        skill_display = self.library.localize_game_terms(canonical_skill_name)
        payload = {
            **result,
            "requested_skill_name": requested_skill_name,
            "skill_name_display": skill_display,
            "modifier_source": "character_sheet" if actor else "combatant_sheet",
            "reason": reason,
        }
        in_combat = bool(state.encounter and state.encounter.active)
        cost_note = "（动作）" if in_combat else ""
        summary = f"{result['actor_name']} {skill_display}检定{cost_note}{self._roll_mode_summary(roll_mode)} {result['total']}"
        if dc > 0:
            summary += f" vs DC {dc} -> {check_outcome_text(result)}"
        elif result.get("natural") in (1, 20):
            summary += f" -> {check_outcome_text(result)}"
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        try:
            action_patch = logic.mark_current_action_used("roll_skill_check")
        except ValueError as exc:
            return self._error(str(exc))
        return self._success(
            tool_name="check.skill",
            summary=summary,
            payload=payload,
            event_type="skill_check",
            content=reason,
            state_patch=GameLogic._merge_patches(result.get("patch") or {}, action_patch),
        )

    @staticmethod
    def _validate_damage_expression(expression: str) -> Optional[str]:
        clean = str(expression or "").strip().lower().replace(" ", "")
        if not clean:
            return None
        dice_match = re.fullmatch(r"(\d+)d(\d+)([\+\-]\d+)?", clean)
        if dice_match:
            count = int(dice_match.group(1))
            sides = int(dice_match.group(2))
            mod = int(dice_match.group(3)) if dice_match.group(3) else 0
            if not (1 <= count <= 100 and 1 <= sides <= 1000 and abs(mod) <= 100000):
                return f"豁免伤害骰式超出允许范围：{expression}"
            return None
        if re.fullmatch(r"\d+", clean) and int(clean) <= 100000:
            return None
        return f"无效的豁免伤害骰式：{expression}"

    def roll_saving_throw(
        self,
        state: GameState,
        target_ref: str,
        save_name: str,
        dc: int = 0,
        modifier: Optional[int] = None,
        reason: str = "",
        roll_mode: str = "normal",
        source_ref: str = "",
        spell_name: str = "",
        damage_expression: str = "",
        damage_type: str = "",
        half_on_success: bool = False,
        fail_conditions: Optional[List[str]] = None,
    ) -> AgentToolExecution:
        from spell_rules import automatic_save_rule, RuleConflict
        if automatic_save_rule(spell_name, self.library):
            return self._error("该法术的豁免由施法和来源事件自动结算，不可另行重掷。")
        dmg_err = self._validate_damage_expression(damage_expression)
        if dmg_err:
            return self._error(dmg_err)
        clean_damage_expr = str(damage_expression or "").strip().lower().replace(" ", "")
        raw_fail_conditions = [str(c).strip() for c in (fail_conditions or []) if str(c).strip()]

        logic = GameLogic(state)
        requested_save_name = save_name
        canonical_save_name = self.rules_catalog.normalize_save_name(save_name)
        target = self._linked_character(state, logic, target_ref)
        combatant = logic.get_combatant(target_ref)
        if not target and not combatant:
            return self._error(f"Saving throw target not found: {target_ref}")
        if target:
            resolved_modifier = self.rules_catalog.get_save_modifier(target, canonical_save_name)
            modifier_source = "character_sheet"
        elif modifier is not None:
            resolved_modifier = int(modifier)
            modifier_source = "explicit_non_character"
        elif combatant:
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
                return self._error(f"Saving throw source not found: {source_ref}")
            if source_character:
                if str(spell_name or "").strip():
                    try:
                        spell_profile = self.rules_catalog.get_spell_save_profile(source_character, spell_name)
                    except ValueError as exc:
                        return self._error(str(exc))
                    if canonical_save_name != spell_profile["save_name"]:
                        return self._error(
                            f"{spell_profile['spell_name']} requires a {spell_profile['save_name']} saving throw, "
                            f"not {canonical_save_name}"
                        )
                    resolved_dc = int(spell_profile["dc"])
                    dc_source = str(spell_profile["dc_source"])
                    resolved_spell_name = str(spell_profile["spell_name"])
                elif resolved_dc > 0:
                    # 允许角色通过道具（燃油瓶、强酸、炽火胶、铁蒺藜、捕网）或非施法特性触发显式 DC 豁免，避免无谓报错重调
                    dc_source = "explicit_character_effect"
                else:
                    return self._error("Character-caused saving throws require spell_name or positive dc")
            else:
                dc_source = "explicit_non_character_effect"
        elif str(spell_name or "").strip():
            return self._error("spell_name requires source_ref")
        if resolved_dc <= 0:
            return self._error("Saving throw DC must be a positive integer")

        from spell_effects import canonical_condition, dispatch, immunity_conditions, require_harm_allowed
        if source_ref and (clean_damage_expr or raw_fail_conditions):
            try:
                require_harm_allowed(logic, source_ref, target_ref)
            except RuleConflict as exc:
                return self._error(str(exc))
        if source_ref:
            dispatch(logic, "forces_save", source_ref=source_ref, target_ref=target_ref)
        result = logic.roll_saving_throw(
            target_ref=target_ref,
            save_name=canonical_save_name,
            modifier=int(resolved_modifier or 0),
            dc=resolved_dc,
            roll_mode=roll_mode,
            save_context=f"{resolved_spell_name} {reason} {' '.join(raw_fail_conditions or [])}",
        )
        state_patch: Dict[str, Any] = dict(result.get("patch") or {})
        if logic.effect_events:
            state_patch = GameLogic._merge_patches(state_patch, effect_patch(logic))

        save_display = self.library.localize_game_terms(canonical_save_name.title())
        eff_roll_mode = str(result.get("roll_mode") or roll_mode)
        payload: Dict[str, Any] = {
            **result,
            "requested_save_name": requested_save_name,
            "save_name_display": save_display,
            "modifier_source": modifier_source,
            "requested_dc": requested_dc,
            "dc_source": dc_source,
            "source_ref": source_ref,
            "spell_name": resolved_spell_name,
            "reason": reason,
        }
        summary = f"{result['target_name']} {save_display}豁免{self._roll_mode_summary(eff_roll_mode)} {result['total']} vs DC {resolved_dc} -> {check_outcome_text(result)}"

        save_succeeded = bool(result.get("success"))
        prev_conc_spell = str(getattr(target, "concentration_spell", "") or "") if target else ""
        will_auto_incapacitate = False
        if not save_succeeded and raw_fail_conditions:
            pre_actor = self._linked_character(state, logic, target_ref) or logic.get_combatant(target_ref)
            if pre_actor:
                pre_imm = immunity_conditions(logic, pre_actor)
                incap_set = {"Incapacitated", "Paralyzed", "Petrified", "Stunned", "Unconscious"}
                will_auto_incapacitate = any(
                    canonical_condition(rc) in incap_set and canonical_condition(rc) not in pre_imm
                    for rc in raw_fail_conditions
                )

        concentration_check = None
        if will_auto_incapacitate and target and prev_conc_spell:
            state_patch = GameLogic._merge_patches(
                state_patch,
                logic._clear_incapacitated_concentration(target)
                if logic.is_incapacitated(target)
                else {},
            )
            # 先解除专注，避免同一次豁免已判定震慑/麻痹却仍多余投掷“维持专注”豁免
            from spell_effects import end_concentration
            try:
                state_patch = GameLogic._merge_patches(
                    state_patch,
                    end_concentration(logic, target.character_id, "陷入失能状态"),
                )
            except ValueError:
                target.concentration_spell = ""
                target.concentration_spell_level = 0
                state_patch = GameLogic._merge_patches(
                    state_patch,
                    {"characters": {target.character_id: {"concentration_spell": "", "concentration_spell_level": 0}}},
                )
            concentration_check = {
                "broken": True,
                "previous_spell": self.library.localize_game_terms(prev_conc_spell),
            }

        defeat_suffix = ""
        if clean_damage_expr:
            damage_roll_total = 0
            damage_detail = ""
            damage_total = 0
            dmg_mod_note = ""
            clean_dmg_type = str(damage_type or "").strip()
            actor_label = logic.get_actor_name(source_ref) if source_ref else "豁免效果"
            if (not save_succeeded) or half_on_success:
                with dice_context(
                    kind="damage",
                    actor=actor_label,
                    target=result["target_name"],
                    label="豁免伤害",
                    dc=None,
                ):
                    raw_dmg, damage_detail = DiceRoller.roll(clean_damage_expr)
                damage_roll_total = max(0, int(raw_dmg))
                damage_total = (damage_roll_total // 2) if (save_succeeded and half_on_success) else damage_roll_total
                if damage_total > 0 and clean_dmg_type:
                    damage_total, dmg_mod_note = logic._apply_target_damage_modifiers(
                        target_ref,
                        damage_total,
                        clean_dmg_type,
                    )
            if damage_total > 0:
                hp_result = logic.update_target_hp(target_ref, -damage_total)
                if hp_result:
                    state_patch = GameLogic._merge_patches(state_patch, hp_result.get("patch") or {})
                    if hp_result.get("concentration_check"):
                        concentration_check = hp_result.get("concentration_check")
                    if source_ref and state.active_spell_effects:
                        dispatch(logic, "damage", source_ref=source_ref, target_ref=target_ref, amount=damage_total)
                        state_patch = GameLogic._merge_patches(state_patch, effect_patch(logic))
            final_actor = self._linked_character(state, logic, target_ref) or logic.get_combatant(target_ref)
            dmg_type_display = self.library.localize_game_terms(clean_dmg_type) if clean_dmg_type else ""
            payload.update(
                {
                    "damage_expression": clean_damage_expr,
                    "damage_roll_total": damage_roll_total,
                    "damage_detail": damage_detail,
                    "damage_total": damage_total,
                    "damage_type": clean_dmg_type,
                    "damage_type_display": dmg_type_display,
                    **({"damage_modifier_note": dmg_mod_note} if dmg_mod_note else {}),
                    "half_on_success": bool(half_on_success),
                    "target_hp_current": final_actor.hp_current if final_actor else None,
                    "target_defeat_state": getattr(final_actor, "defeat_state", "active") if final_actor else "active",
                }
            )
            if damage_total > 0:
                type_suffix = f" {dmg_type_display}" if dmg_type_display else ""
                mod_suffix = f"（{dmg_mod_note}）" if dmg_mod_note else ""
                expr_suffix = f"（{clean_damage_expr}）" if clean_damage_expr else ""
                show_hp = bool(
                    final_actor
                    and (
                        hasattr(final_actor, "character_id")
                        or str(getattr(final_actor, "linked_character_id", "") or "") in state.characters
                        or (
                            getattr(final_actor, "is_companion", False)
                            and not getattr(final_actor, "conceal_companion_stats", False)
                        )
                    )
                )
                hp_suffix = f"（HP {final_actor.hp_current}/{final_actor.hp_max}）" if show_hp else ""
                if save_succeeded and half_on_success:
                    summary += f"，减半伤害 {damage_total}{type_suffix}{mod_suffix}{expr_suffix}{hp_suffix}"
                else:
                    summary += f"，伤害 {damage_total}{type_suffix}{mod_suffix}{expr_suffix}{hp_suffix}"
                if final_actor and getattr(final_actor, "defeat_state", "active") != "active":
                    defeat_disp = self.library.localize_game_terms(final_actor.defeat_state.title())
                    defeat_suffix = f" | 目标{defeat_disp}"
            elif dmg_mod_note:
                summary += f"，免受伤害（{dmg_mod_note}）"
            else:
                summary += "，免受伤害"

        if raw_fail_conditions:
            applied_conditions: List[str] = []
            applied_conditions_display: List[str] = []
            immune_conditions_display: List[str] = []
            if not save_succeeded:
                final_actor = self._linked_character(state, logic, target_ref) or logic.get_combatant(target_ref)
                if final_actor and getattr(final_actor, "defeat_state", "active") != "dead":
                    immunities = immunity_conditions(logic, final_actor)
                    for raw_cond in raw_fail_conditions:
                        canon_cond = canonical_condition(raw_cond)
                        cond_disp = self.library.localize_game_terms(canon_cond)
                        if canon_cond in immunities:
                            if cond_disp not in immune_conditions_display:
                                immune_conditions_display.append(cond_disp)
                            continue
                        status_res = logic.add_status(target_ref, canon_cond)
                        if status_res:
                            state_patch = GameLogic._merge_patches(state_patch, status_res.get("patch") or {})
                            if canon_cond not in applied_conditions:
                                applied_conditions.append(canon_cond)
                            if cond_disp not in applied_conditions_display:
                                applied_conditions_display.append(cond_disp)
            payload["applied_conditions"] = applied_conditions
            payload["applied_conditions_display"] = applied_conditions_display
            if immune_conditions_display:
                payload["immune_conditions_display"] = immune_conditions_display
            if applied_conditions_display:
                summary += f"，附加状态：{'、'.join(applied_conditions_display)}"
            if immune_conditions_display:
                summary += f"（免疫：{'、'.join(immune_conditions_display)}）"

        if concentration_check:
            payload["concentration_check"] = concentration_check
            summary += self._concentration_summary(concentration_check)
        if defeat_suffix:
            summary += defeat_suffix

        if logic.effect_events:
            payload["effect_events"] = list(logic.effect_events)
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        return self._success(
            tool_name="check.saving_throw",
            summary=summary,
            payload=payload,
            event_type="saving_throw",
            content=reason,
            state_patch=state_patch,
        )

    def cast_spell(self, state: GameState, caster_ref: str, spell_name: str,
                   slot_level: int = 0, reason: str = "", target_ref: str = "", target_refs: Optional[List[str]] = None, as_ritual: bool = False) -> AgentToolExecution:
        from spell_resolution import cast_spell
        try:
            payload, patch = cast_spell(state, self.rules_catalog, caster_ref, spell_name, slot_level, target_ref, target_refs, as_ritual=as_ritual)
        except ValueError as exc:
            from spell_rules import RuleConflict, RulesUnavailable
            code = "rule_conflict" if isinstance(exc, RuleConflict) else "rules_unavailable" if isinstance(exc, RulesUnavailable) else "resolution_error"
            return self._error(str(exc), {"ok": False, "code": code, "error": str(exc)})
        payload["reason"] = reason
        spell_display = self.library.localize_game_terms(payload["spell_name"])
        payload["spell_name_display"] = spell_display
        in_combat = bool(state.encounter and state.encounter.active)
        slot_lvl = int(payload.get("resolved_slot_level") or 0)
        if payload.get("as_ritual"):
            cost_note = "（仪式施法 · +10 分钟 · 不耗法术位）"
        else:
            cost_parts: List[str] = []
            if in_combat:
                cost_parts.append(self._action_cost_display(str(payload.get("action_cost") or "action")))
            if slot_lvl > 0:
                rem_slots = payload.get("remaining_slots") or {}
                slot_entry = rem_slots.get(slot_lvl) or rem_slots.get(str(slot_lvl)) or {}
                tot = int(slot_entry.get("total") or 0) if isinstance(slot_entry, dict) else 0
                if tot > 0:
                    rem = max(0, tot - int(slot_entry.get("used") or 0))
                    cost_parts.append(f"消耗 {slot_lvl} 环法术位，余 {rem}/{tot}")
                else:
                    cost_parts.append(f"消耗 {slot_lvl} 环法术位")
            elif payload.get("free_cast_resource") or int(payload.get("spell_level") or 0) > 0:
                cost_parts.append("免费施法 · 不耗法术位")
            elif in_combat:
                cost_parts.append("戏法")
            cost_note = f"（{' · '.join(cost_parts)}）" if cost_parts else ""
        summary = f"{payload['caster_name']} 施放 {spell_display}{cost_note}"
        direct_summaries = [
            str(event.get("direct_summary")).strip()
            for event in payload.get("effect_events", [])
            if str(event.get("direct_summary") or "").strip()
        ]
        if direct_summaries:
            summary += f" -> {'；'.join(direct_summaries)}"
        summaries = [event.get("summary") or (f"{event.get('spell_name', '')}：{event.get('reason', '')}" if event.get("type") == "effect_ended" else "") for event in payload.get("effect_events", [])]
        if any(summaries):
            summary += " | " + " | ".join(text for text in summaries if text)
        return self._success(tool_name="magic.cast_spell", summary=summary, payload=payload,
                             event_type="spell_cast", content=reason, state_patch=patch)


    def end_concentration(self, state: GameState, caster_ref: str) -> AgentToolExecution:
        from spell_effects import end_concentration
        logic = GameLogic(state)
        try:
            patch = end_concentration(logic, caster_ref)
        except ValueError as exc:
            return self._error(str(exc))
        return self._success(tool_name="magic.end_concentration", summary=f"{logic.get_actor_name(caster_ref)} 结束专注",
                             payload={"effect_events": logic.effect_events}, state_patch=patch, event_type="concentration_ended")

    def advance_time(self, state: GameState, seconds: int, reason: str) -> AgentToolExecution:
        from spell_effects import advance_time
        if not reason.strip():
            return self._error("推进游戏内时间必须说明实际经过的场景过程。")
        work = state.model_copy(deep=True)
        logic = GameLogic(work)
        try:
            patch = advance_time(logic, seconds)
        except ValueError as exc:
            return self._error(str(exc))
        for field in ("characters", "encounter", "scene_actors", "spell_cast_history", "active_spell_effects", "rules_time_seconds", "granted_dice"):
            setattr(state, field, getattr(work, field))
        return self._success(tool_name="time.advance", summary=f"经过 {seconds} 秒：{reason}",
                             payload={"seconds":seconds,"effect_events":logic.effect_events}, state_patch=patch, event_type="time_advanced")

    def use_item(
        self,
        state: GameState,
        user_ref: str,
        item_name: str,
        quantity: int = 1,
        reason: str = "",
        target_ref: str = "",
    ) -> AgentToolExecution:
        from item_effects import enrich_effect_fields, item_action_cost
        logic = GameLogic(state)
        user_preview, _ = logic._resolve_inventory_owner(user_ref)
        item_preview = logic.find_inventory_item(user_preview, item_name, require_positive_quantity=True)
        action_cost = item_action_cost(item_preview, item_name)
        try:
            logic.require_turn_slot_available(action_cost, "use_item")
            result = logic.use_inventory_item(
                user_ref=user_ref,
                item_name=item_name,
                quantity=quantity,
            )
        except ValueError as exc:
            return self._error(str(exc))

        user = result["character"]
        user_id = str(result.get("user_id") or getattr(user, "character_id", "") or getattr(user, "combatant_id", ""))
        user_kind = str(result.get("user_kind") or "character")
        is_hidden_actor = bool(
            user_kind == "combatant"
            and (not getattr(user, "is_companion", False) or getattr(user, "conceal_companion_stats", False))
        )
        item = result["item"]
        enriched_item, _ = enrich_effect_fields(item, library=self.library)
        action_cost = item_action_cost(enriched_item, item.name)
        merged_patch = dict(result["patch"] or {})
        heal_total = 0
        heal_details: List[str] = []
        heal_target_name = ""
        heal_hp_suffix = ""
        if enriched_item.healing_expression:
            eff_target_ref = str(target_ref or user_id).strip()
            target_actor = logic.get_character(eff_target_ref) or logic.get_combatant(eff_target_ref)
            if target_actor is not None:
                heal_target_name = target_actor.name
                for _ in range(max(1, int(result["quantity"] or 1))):
                    with dice_context(
                        kind="healing",
                        actor=user.name,
                        target=heal_target_name,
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
            "reason": reason,
            **(
                {
                    "healing_expression": enriched_item.healing_expression,
                    "healing_total": heal_total,
                    "healing_detail": " + ".join(heal_details),
                    "target_name": heal_target_name,
                }
                if enriched_item.healing_expression and heal_target_name
                else {}
            ),
        }
        in_combat = bool(state.encounter and state.encounter.active)
        if in_combat:
            item_cost_note = (
                f"（{self._action_cost_display(action_cost)}）"
                if is_hidden_actor
                else f"（{self._action_cost_display(action_cost)}，余 {item.quantity}）"
            )
        else:
            item_cost_note = ""
        summary = f"{user.name} 使用 {result['quantity']} x {self.library.localize_game_terms(item.name)}{item_cost_note}{heal_hp_suffix}"
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        try:
            action_patch = logic.mark_current_turn_slot_used(action_cost, "use_item")
        except ValueError as exc:
            return self._error(str(exc))
        return self._success(
            tool_name="inventory.use_item",
            summary=summary,
            payload=payload,
            event_type="item_used",
            content=reason,
            state_patch=GameLogic._merge_patches(merged_patch, action_patch),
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
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            result = logic.resolve_feature_use(
                actor_ref=actor_ref,
                feature_name=feature_name,
                action_cost=action_cost,
                resource_name=resource_name,
                resource_cost=resource_cost, target_ref=target_ref, distance_feet=distance_feet, target_can_perceive=target_can_perceive,
            )
        except ValueError as exc:
            return self._error(str(exc))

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
        return self._success(
            tool_name="feature.use",
            summary=summary,
            payload=payload,
            event_type="feature_used",
            content=reason,
            state_patch=result["patch"],
        )

    def set_initiative(self, state: GameState, combatant_ref: str, initiative: int) -> AgentToolExecution:
        logic = GameLogic(state)
        combatant = logic.set_initiative(combatant_ref, initiative)
        if not combatant:
            return self._error(f"Combatant not found: {combatant_ref}")

        payload = {
            "combatant_id": combatant.combatant_id,
            "name": combatant.name,
            "initiative": combatant.initiative,
        }
        return self._success(
            tool_name="encounter.set_initiative",
            summary=f"{combatant.name} 先攻设为 {combatant.initiative}",
            payload=payload,
            event_type="initiative_set",
            state_patch=GameLogic._merge_patches({"encounter": state.encounter.model_dump(mode="json") if state.encounter else None, "active_character_id": state.active_character_id}, effect_patch(logic)),
        )

    def roll_initiative(self, state: GameState, combatant_ref: str) -> AgentToolExecution:
        logic = GameLogic(state)
        result = logic.roll_initiative(combatant_ref)
        if not result:
            return self._error(f"Combatant not found: {combatant_ref}")

        combatant = result["combatant"]
        payload = {
            "combatant_id": combatant.combatant_id,
            "name": combatant.name,
            "initiative": combatant.initiative,
            "expression": result["expression"],
            "detail": result["detail"],
        }
        return self._success(
            tool_name="encounter.roll_initiative",
            summary=f"{combatant.name} 先攻 {combatant.initiative}，掷骰 {result['expression']}",
            payload=payload,
            event_type="initiative_rolled",
            state_patch=GameLogic._merge_patches({"encounter": state.encounter.model_dump(mode="json") if state.encounter else None, "active_character_id": state.active_character_id}, effect_patch(logic)),
        )

    def advance_turn(self, state: GameState) -> AgentToolExecution:
        logic = GameLogic(state)
        combatant = logic.advance_turn()
        if not combatant and not logic.effect_events:
            return self._error("No active encounter or initiative order")

        payload = {
            "current_combatant_id": combatant.combatant_id if combatant else None,
            "current_combatant_name": combatant.name if combatant else "",
            "effect_events": list(logic.effect_events),
            "round_number": state.encounter.round_number if state.encounter else 0,
        }
        summary = f"回合推进至 {combatant.name}" if combatant else "所有战斗员暂时无法行动"
        event_summaries = [
            str(ev.get("summary") or "").strip()
            for ev in logic.effect_events
            if ev.get("type") in {"death_save", "spell_save", "heroic_warrior_inspiration"} and str(ev.get("summary") or "").strip()
        ]
        if event_summaries:
            summary += " | " + " | ".join(event_summaries)
        return self._success(
            tool_name="encounter.advance_turn",
            summary=summary,
            payload=payload,
            event_type="turn_advanced",
            state_patch=GameLogic._merge_patches({"encounter": state.encounter.model_dump(mode="json") if state.encounter else None, "active_character_id": state.active_character_id}, effect_patch(logic)),
        )

    # --- Setup catalog reads -------------------------------------------------
    # 这些只读工具让 Setup Agent 能拿到与前端建卡界面同一份权威目录，
    # 否则模型只能凭训练记忆臆造物种/背景/装备，导致后续 validate_character 必然失败。

    @staticmethod
    def _summarize_species(entry: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": entry.get("name", ""),
            "speed": entry.get("speed", 30),
            "traits": list(entry.get("traits", [])),
        }

    @staticmethod
    def _summarize_background(entry: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": entry.get("name", ""),
            "ability_bonuses": dict(entry.get("ability_bonuses", {})),
            "origin_feat": entry.get("origin_feat", ""),
            "skill_proficiencies": list(entry.get("skill_proficiencies", [])),
        }

    @staticmethod
    def _summarize_class(entry: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": entry.get("name", ""),
            "hit_die": entry.get("hit_die", 8),
            "spellcasting_ability": entry.get("spellcasting_ability", ""),
            "spellcasting_mode": entry.get("spellcasting_mode", ""),
            "save_proficiencies": list(entry.get("save_proficiencies", [])),
            "skill_choices": list(entry.get("skill_choices", [])),
            "skills_to_choose": entry.get("skills_to_choose", 0),
            "starting_cantrips": entry.get("starting_cantrips", 0),
            "starting_prepared_spells": entry.get("starting_prepared_spells", 0),
            "starter_equipment_option_ids": [
                option.get("id", "")
                for option in (entry.get("starter_equipment_options") or [])
            ],
        }

    def list_character_options(self, state: GameState, category: str = "all", name: str = "", level: int = 1, subclass_id: str = "") -> AgentToolExecution:
        normalized_category = str(category or "all").strip().lower()
        supported = {"all", "species", "backgrounds", "origin_feats", "classes", "ability_generation"}
        if normalized_category not in supported:
            return self._error(
                f"Unsupported category: {category}. Use one of {', '.join(sorted(supported))}."
            )

        catalog = self.rules_catalog.get_builder_catalog()
        lookup = str(name or "").strip()
        payload: Dict[str, Any] = {"category": normalized_category}

        if lookup:
            # 指定名称时返回单条完整定义，避免模型对着摘要继续猜细节。
            resolvers = {
                "species": self.rules_catalog.get_species,
                "backgrounds": self.rules_catalog.get_background,
                "classes": self.rules_catalog.get_class_def,
            }
            if normalized_category not in resolvers:
                return self._error("The name filter only applies to species, backgrounds, or classes.")
            entry = resolvers[normalized_category](lookup)
            if not entry:
                return self._error(f"Unknown {normalized_category[:-1] if normalized_category.endswith('s') else normalized_category}: {lookup}")
            payload["entry"] = entry
            if normalized_category == "classes":
                from level_creation import options as creation_options
                if type(level) is not int or not 1 <= level <= 20:
                    return self._error("角色等级必须为1到20的整数")
                try:
                    payload["level_options"] = creation_options(self.rules_catalog, Character(name="预览", class_name=entry["name"], level=level, subclass_id=subclass_id))
                except ValueError as exc:
                    return self._error(str(exc))
            summary = f"建卡目录：{lookup}"
        else:
            if normalized_category in {"all", "ability_generation"}:
                payload["ability_generation"] = catalog.get("ability_generation", {})
            if normalized_category in {"all", "species"}:
                payload["species"] = [self._summarize_species(item) for item in catalog.get("species", [])]
            if normalized_category in {"all", "backgrounds"}:
                payload["backgrounds"] = [self._summarize_background(item) for item in catalog.get("backgrounds", [])]
            if normalized_category in {"all", "origin_feats"}:
                payload["origin_feats"] = [item.get("name", "") for item in catalog.get("origin_feats", [])]
            if normalized_category in {"all", "classes"}:
                payload["classes"] = [self._summarize_class(item) for item in catalog.get("classes", [])]
            summary = f"建卡目录已读取：{normalized_category}"

        return self._success(
            tool_name="character.list_options",
            summary=summary,
            payload=payload,
            event_type="character_options_listed",
            content=normalized_category,
        )

    def list_class_spells(
        self,
        state: GameState,
        class_name: str = "",
        max_level: Optional[int] = None,
        spell_name: str = "",
    ) -> AgentToolExecution:
        requested_spell = str(spell_name or "").strip()
        if requested_spell:
            details = self.library.get_spell_details(requested_spell)
            if not details:
                return self._error(f"Unknown spell: {requested_spell}")
            return self._success(
                tool_name="library.spell_details",
                summary=f"法术资料：{details.get('name', requested_spell)}",
                payload={"spell": details},
                event_type="spell_details_read",
                content=str(details.get("name") or requested_spell),
            )

        requested_class = str(class_name or "").strip()
        if not requested_class:
            return self._success(
                tool_name="library.class_list",
                summary="可用施法职业法术库列表",
                payload={"classes": self.library.get_all_classes()},
                event_type="spell_library_listed",
            )

        library_key = self.rules_catalog.resolve_spell_library_key(requested_class)
        spells = self.library.get_spells_by_class(library_key)
        if not spells:
            return self._error(
                f"No spell library for class: {requested_class}. Available keys: {', '.join(self.library.get_all_classes())}"
            )

        if max_level is not None:
            try:
                level_cap = int(max_level)
            except (TypeError, ValueError):
                return self._error("max_level must be an integer spell level.")
            spells = [item for item in spells if int(item.get("level", 0)) <= level_cap]

        payload = {
            "class_name": requested_class,
            "spell_library_key": library_key,
            "spells": [
                {
                    "name": item.get("name", ""),
                    "level": item.get("level", 0),
                    "school": item.get("school", ""),
                    "casting_time": item.get("castingTime") or item.get("casting_time", ""),
                    "range": item.get("range", ""),
                    "duration": item.get("duration", ""),
                    "components": item.get("components", ""),
                    "concentration": bool(item.get("concentration", False)),
                    "ritual": bool(item.get("ritual", False)),
                }
                for item in spells
            ],
        }
        return self._success(
            tool_name="library.class_spells",
            summary=f"{requested_class} 法术列表（{len(payload['spells'])} 条）",
            payload=payload,
            event_type="class_spells_listed",
            content=library_key,
        )

    def list_starter_equipment(self, state: GameState, class_name: str, option_id: str = "") -> AgentToolExecution:
        class_def = self.rules_catalog.get_class_def(str(class_name or "").strip())
        if not class_def:
            return self._error(f"Unknown class: {class_name}")

        options = self.rules_catalog.get_starter_options(class_def)
        payload: Dict[str, Any] = {
            "class_name": class_def.get("name", class_name),
            "custom_purchase_budget_gp": self.rules_catalog.get_custom_purchase_budget_gp(class_def),
            "options": [
                {
                    "id": option.get("id", ""),
                    "label": option.get("label", ""),
                    "description": option.get("description", ""),
                    "gold_gp": int(option.get("gold_gp", 0)),
                    "items": [item.get("name", "") for item in option.get("items", [])],
                    "choices": [
                        {
                            "id": group.get("id", ""),
                            "label": group.get("label", ""),
                            "options": [
                                {
                                    "id": choice.get("id", ""),
                                    "label": choice.get("label", ""),
                                    "items": [item.get("name", "") for item in choice.get("items", [])],
                                }
                                for choice in group.get("options", [])
                            ],
                        }
                        for group in option.get("choices", [])
                    ],
                }
                for option in options
            ],
        }

        requested_option = str(option_id or "").strip()
        if requested_option:
            selected = self.rules_catalog.get_starter_option(class_def, requested_option)
            if not selected or selected.get("id") != requested_option:
                return self._error(f"Unknown starter equipment option for {class_name}: {requested_option}")
            payload["selected_option"] = selected

        payload["shop_catalog"] = [
            {
                "item_id": item.get("id", ""),
                "name": item.get("name", ""),
                "cost_gp": item.get("cost_gp", 0),
                "type": item.get("type", ""),
            }
            for item in get_shop_catalog()
        ]

        return self._success(
            tool_name="character.list_starter_equipment",
            summary=f"{payload['class_name']} 初始装备选项（{len(payload['options'])} 组）",
            payload=payload,
            event_type="starter_equipment_listed",
            content=str(payload["class_name"]),
        )

    def validate_character_sheet(self, state: GameState, character_ref: str) -> AgentToolExecution:
        logic = GameLogic(state)
        character = logic.get_character(character_ref)
        if not character:
            return self._error(f"Unknown character: {character_ref}")

        errors = self.rules_catalog.validate_character(character)
        payload = {
            "character_id": character.character_id,
            "name": character.name,
            "valid": not errors,
            "errors": errors,
        }
        summary = (
            f"角色卡校验通过：{character.name}"
            if not errors
            else f"角色卡校验发现 {len(errors)} 个问题：{character.name}"
        )
        return self._success(
            tool_name="character.validate_sheet",
            summary=summary,
            payload=payload,
            event_type="character_sheet_validated",
            content=character.name,
            status="success" if not errors else "warning",
        )

    def _build_validated_party_character_draft(
        self,
        *,
        clean_name: str,
        class_name: str,
        species: str,
        background_name: str,
        ability_scores: Optional[Dict[str, int]],
        ability_generation_method: str,
        skill_proficiencies: Optional[List[str]],
        cantrips: Optional[List[str]],
        prepared_spells: Optional[List[str]],
        starter_option_id: str,
        starter_choice_ids: Optional[Dict[str, str]],
        alignment: str,
        level: int,
        subclass_id: str,
        subclass_spell_variant: str,
        bonus_spells: Optional[List[str]],
        ability_increases: Optional[Dict[str, List[str]]],
        expertise_skills: Optional[List[str]],
        mystic_arcanum: Optional[Dict[str, str]],
        gender: str,
        appearance: str,
        personality: str,
        backstory: str,
        species_choices: Optional[Dict[str, Any]],
    ) -> tuple[Optional[Character], Optional[AgentToolExecution]]:
        draft = Character(
            name=clean_name,
            gender=" ".join(str(gender or "").split()).strip(),
            appearance=str(appearance or "").strip(),
            personality=str(personality or "").strip(),
            backstory=str(backstory or "").strip(),
            level=level,
            subclass_id=subclass_id,
            subclass_spell_variant=subclass_spell_variant,
            bonus_spells=bonus_spells or [],
            ability_increases=ability_increases or {},
            expertise_skills=[_canonical_skill_name(s) for s in (expertise_skills or []) if _canonical_skill_name(s)],
            mystic_arcanum=mystic_arcanum or {},
            species=str(species or "Human").strip() or "Human",
            race=str(species or "Human").strip() or "Human",
            species_choices=dict(species_choices or {}),
            background_name=str(background_name or "").strip(),
            class_name=str(class_name or "").strip(),
            ability_generation_method=str(ability_generation_method or "standard_array").strip().lower(),
            skill_proficiencies={
                _canonical_skill_name(skill): 1
                for skill in (skill_proficiencies or [])
                if _canonical_skill_name(skill)
            },
            starter_option_id=str(starter_option_id or "").strip(),
            starter_choice_ids={str(key): str(value) for key, value in (starter_choice_ids or {}).items()},
            alignment=str(alignment or "Neutral").strip() or "Neutral",
        )
        if ability_scores:
            draft.stats = Stats(
                **{
                    key: int(value)
                    for key, value in ability_scores.items()
                    if key in Stats.model_fields
                }
            )
        draft.spells.cantrips = [str(item) for item in (cantrips or []) if str(item).strip()]
        draft.spells.prepared = [str(item) for item in (prepared_spells or []) if str(item).strip()]

        try:
            draft = self.rules_catalog.apply_builder_defaults(draft)
        except ValueError as exc:
            return None, self._error(str(exc))
        errors = self.rules_catalog.validate_character(draft, for_creation=True)
        if errors:
            return None, self._error(
                "Character validation failed: " + "; ".join(errors),
                response={"ok": False, "error": "Character validation failed", "errors": errors},
            )

        self.rules_catalog.unpack_character_equipment_packs(draft)
        return draft, None

    def create_party_character(
        self,
        state: GameState,
        name: str,
        class_name: str,
        species: str = "Human",
        background_name: str = "",
        ability_scores: Optional[Dict[str, int]] = None,
        ability_generation_method: str = "standard_array",
        skill_proficiencies: Optional[List[str]] = None,
        cantrips: Optional[List[str]] = None,
        prepared_spells: Optional[List[str]] = None,
        starter_option_id: str = "",
        starter_choice_ids: Optional[Dict[str, str]] = None,
        alignment: str = "Neutral",
        set_active: bool = True,
        level: int = 1,
        subclass_id: str = "",
        subclass_spell_variant: str = "",
        bonus_spells: Optional[List[str]] = None,
        ability_increases: Optional[Dict[str, List[str]]] = None,
        expertise_skills: Optional[List[str]] = None,
        mystic_arcanum: Optional[Dict[str, str]] = None,
        gender: str = "",
        appearance: str = "",
        personality: str = "",
        backstory: str = "",
        species_choices: Optional[Dict[str, Any]] = None,
    ) -> AgentToolExecution:
        if state.campaign.setup_complete:
            return self._error("Party setup is already complete; use level_up or downtime tools instead.")

        limit = int(state.campaign.party_size_limit or 0)
        if limit and len(state.characters) >= limit:
            return self._error(f"Party size limit reached: {limit}")

        clean_name = " ".join(str(name or "").split()).strip()
        if not clean_name:
            return self._error("create_party_character requires a non-empty character name.")
        if any(existing.name == clean_name for existing in state.characters.values()):
            return self._error(f"A party member named {clean_name} already exists.")

        if type(level) is not int or not 1 <= level <= 20:
            return self._error("角色等级必须为1到20的整数")

        draft, validation_error = self._build_validated_party_character_draft(
            clean_name=clean_name,
            class_name=class_name,
            species=species,
            background_name=background_name,
            ability_scores=ability_scores,
            ability_generation_method=ability_generation_method,
            skill_proficiencies=skill_proficiencies,
            cantrips=cantrips,
            prepared_spells=prepared_spells,
            starter_option_id=starter_option_id,
            starter_choice_ids=starter_choice_ids,
            alignment=alignment,
            level=level,
            subclass_id=subclass_id,
            subclass_spell_variant=subclass_spell_variant,
            bonus_spells=bonus_spells,
            ability_increases=ability_increases,
            expertise_skills=expertise_skills,
            mystic_arcanum=mystic_arcanum,
            gender=gender,
            appearance=appearance,
            personality=personality,
            backstory=backstory,
            species_choices=species_choices,
        )
        if validation_error is not None or draft is None:
            return validation_error  # type: ignore[return-value]

        state.characters[draft.character_id] = draft
        if set_active or not state.active_character_id:
            state.active_character_id = draft.character_id

        if state.campaign.phase in {"character_creation", "party_creation"} and state.characters:
            state.campaign.phase = "adventure_selection"

        payload = {
            "character_id": draft.character_id,
            "name": draft.name,
            "gender": draft.gender,
            "species": draft.species,
            "class_name": draft.class_name,
            "level": draft.level,
            "hp_max": draft.hp_max,
            "ac": draft.ac,
            "stats": draft.stats.model_dump(mode="json"),
            "active_character_id": state.active_character_id,
            "party_size": len(state.characters),
            "campaign_phase": state.campaign.phase,
        }
        return self._success(
            tool_name="character.create_party_member",
            summary=f"队伍成员已创建：{draft.name}（{draft.class_name} {draft.level} 级）",
            payload=payload,
            event_type="party_character_created",
            content=draft.name,
            state_patch={
                "characters": {draft.character_id: draft.model_dump(mode="json")},
                "active_character_id": state.active_character_id,
                "campaign": {"phase": state.campaign.phase},
            },
        )

    def recruit_party_character(
        self,
        state: GameState,
        name: str,
        class_name: str,
        species: str = "Human",
        background_name: str = "",
        ability_scores: Optional[Dict[str, int]] = None,
        ability_generation_method: str = "standard_array",
        skill_proficiencies: Optional[List[str]] = None,
        cantrips: Optional[List[str]] = None,
        prepared_spells: Optional[List[str]] = None,
        starter_option_id: str = "",
        starter_choice_ids: Optional[Dict[str, str]] = None,
        alignment: str = "Neutral",
        set_active: bool = False,
        level: int = 1,
        subclass_id: str = "",
        subclass_spell_variant: str = "",
        bonus_spells: Optional[List[str]] = None,
        ability_increases: Optional[Dict[str, List[str]]] = None,
        expertise_skills: Optional[List[str]] = None,
        mystic_arcanum: Optional[Dict[str, str]] = None,
        gender: str = "",
        appearance: str = "",
        personality: str = "",
        backstory: str = "",
        combat_controller: str = "dm",
        reason: str = "",
        species_choices: Optional[Dict[str, Any]] = None,
    ) -> AgentToolExecution:
        from chronicle import append_chronicle_entry

        limit = int(state.campaign.party_size_limit or 0)
        if limit and len(state.characters) >= limit:
            return self._error(f"当前正式队伍人数已达上限（{limit} 人）；若是阶段性随行 NPC，请改用 recruit_companion。")

        clean_name = " ".join(str(name or "").split()).strip()
        if not clean_name:
            return self._error("招募正式队员需要非空的角色姓名。")
        if any(existing.name == clean_name for existing in state.characters.values()):
            return self._error(f"队伍中已存在名为 {clean_name} 的正式角色。")
        if type(level) is not int or not 1 <= level <= 20:
            return self._error("角色等级必须为 1 到 20 的整数。")

        draft, validation_error = self._build_validated_party_character_draft(
            clean_name=clean_name,
            class_name=class_name,
            species=species,
            background_name=background_name,
            ability_scores=ability_scores,
            ability_generation_method=ability_generation_method,
            skill_proficiencies=skill_proficiencies,
            cantrips=cantrips,
            prepared_spells=prepared_spells,
            starter_option_id=starter_option_id,
            starter_choice_ids=starter_choice_ids,
            alignment=alignment,
            level=level,
            subclass_id=subclass_id,
            subclass_spell_variant=subclass_spell_variant,
            bonus_spells=bonus_spells,
            ability_increases=ability_increases,
            expertise_skills=expertise_skills,
            mystic_arcanum=mystic_arcanum,
            gender=gender,
            appearance=appearance,
            personality=personality,
            backstory=backstory,
            species_choices=species_choices,
        )
        if validation_error is not None or draft is None:
            return validation_error  # type: ignore[return-value]

        primary_before = state.get_primary_character_id()
        state.characters[draft.character_id] = draft
        if primary_before and not state.primary_character_id:
            state.primary_character_id = primary_before
        ctrl = "player" if str(combat_controller or "").strip().lower() == "player" else "dm"
        state.combat_controllers[draft.character_id] = ctrl
        if set_active or not state.active_character_id:
            state.active_character_id = draft.character_id

        for actor in state.scene_actors.values():
            if actor.name == draft.name and actor.is_companion:
                actor.is_companion = False
                actor.side = "neutral"

        clean_reason = self.library.localize_game_terms(reason.strip()) if str(reason or "").strip() else "剧情中正式加入冒险小队"
        cls_cn = self.library.localize_game_terms(draft.class_name)
        append_chronicle_entry(
            state,
            "event",
            f"新队员正式入队 · {draft.name}",
            f"{draft.name}（{cls_cn} {draft.level} 级）正式加入队伍：{clean_reason}",
        )
        GameLogic(state).append_adventure_log(f"正式队员入队：{draft.name}（{cls_cn} {draft.level} 级）")

        patch: Dict[str, Any] = {
            "characters": {k: v.model_dump(mode="json") for k, v in state.characters.items()},
            "primary_character_id": state.primary_character_id,
            "active_character_id": state.active_character_id,
            "combat_controllers": dict(state.combat_controllers),
            "scene_actors": {k: v.model_dump(mode="json") for k, v in state.scene_actors.items()},
            "adventure_log": list(state.adventure_log),
            "campaign": {"chronicle_entries": list(state.campaign.chronicle_entries)},
        }
        return self._success(
            tool_name="character.recruit_party_member",
            summary=f"新队员正式入队：{draft.name}（{cls_cn} {draft.level} 级）",
            payload={
                "character_id": draft.character_id,
                "name": draft.name,
                "class_name": draft.class_name,
                "level": draft.level,
                "hp_max": draft.hp_max,
                "ac": draft.ac,
                "combat_controller": ctrl,
                "party_size": len(state.characters),
            },
            event_type="party_character_recruited",
            content=clean_reason,
            state_patch=patch,
        )

    def remove_party_character(
        self,
        state: GameState,
        character_ref: str,
        reason: str = "",
    ) -> AgentToolExecution:
        from chronicle import append_chronicle_entry

        logic = GameLogic(state)
        target = logic.get_character(character_ref)
        if not target:
            return self._error(f"未找到要离队的正式队员：{character_ref}")
        if len(state.characters) <= 1:
            return self._error("队伍至少需要保留一名正式角色，无法移除最后一名角色。")
        if target.character_id == state.get_primary_character_id():
            return self._error(f"{target.name} 是当前主控主角，不能由主持人工具移除出队。")

        removed_id = target.character_id
        removed_name = target.name
        state.characters.pop(removed_id, None)
        state.combat_controllers.pop(removed_id, None)
        if state.active_character_id == removed_id:
            state.active_character_id = state.get_primary_character_id()

        if state.encounter:
            linked_cmb = next(
                (c for c in state.encounter.combatants.values() if c.linked_character_id == removed_id),
                None,
            )
            if linked_cmb:
                logic.remove_combatant(linked_cmb.combatant_id)

        clean_reason = self.library.localize_game_terms(reason.strip()) if str(reason or "").strip() else "剧情中告别队伍"
        append_chronicle_entry(
            state,
            "event",
            f"队员离队 · {removed_name}",
            f"{removed_name} 离开了冒险小队：{clean_reason}",
        )
        logic.append_adventure_log(f"正式队员离队：{removed_name}（{clean_reason}）")

        patch: Dict[str, Any] = {
            "characters": {k: v.model_dump(mode="json") for k, v in state.characters.items()},
            "active_character_id": state.active_character_id,
            "combat_controllers": dict(state.combat_controllers),
            "adventure_log": list(state.adventure_log),
            "campaign": {"chronicle_entries": list(state.campaign.chronicle_entries)},
        }
        if state.encounter is not None:
            patch["encounter"] = state.encounter.model_dump(mode="json")

        return self._success(
            tool_name="character.remove_party_member",
            summary=f"队员已离队：{removed_name}",
            payload={
                "removed_character_id": removed_id,
                "name": removed_name,
                "reason": clean_reason,
                "party_size": len(state.characters),
            },
            event_type="party_character_removed",
            content=clean_reason,
            state_patch=patch,
        )

    def select_adventure_hook(self, state: GameState, adventure_id: str) -> AgentToolExecution:
        if not state.characters:
            return self._error("Select an adventure only after at least one party member exists.")
        if state.campaign.selected_adventure_id:
            return self._error(
                f"An adventure is already locked in: {state.campaign.selected_adventure_id}"
            )

        requested = str(adventure_id or "").strip()
        selected = None
        for hook in state.campaign.available_adventures:
            if hook.adventure_id == requested or hook.title == requested:
                selected = hook
                break
        if not selected:
            available = ", ".join(
                f"{hook.adventure_id}({hook.title})" for hook in state.campaign.available_adventures
            )
            return self._error(f"Unknown adventure option: {adventure_id}. Available: {available or 'none'}")

        # 与 REST 的 select-adventure 保持同一套阶段推进与世界图谱播种，但不在这里写存档或聊天记录；
        # 主回合的 finalize_turn 才是唯一提交点。
        from adventure_service import apply_selected_adventure

        applied = apply_selected_adventure(state, selected, enable_preparation=True)

        payload = {
            "adventure_id": selected.adventure_id,
            "title": selected.title,
            "summary": selected.summary,
            "opening_scene": selected.opening_scene or selected.summary,
            "chapter_number": state.campaign.current_chapter_number,
            "chapter_title": state.campaign.current_chapter_title,
            "current_location": state.campaign.current_location,
            "active_objectives": state.campaign.active_objectives,
            "seeded_world_count": len(applied.get("seeded_entry_ids") or []),
        }
        return self._success(
            tool_name="campaign.select_adventure",
            summary=f"冒险已选定：{selected.title}",
            payload=payload,
            event_type="adventure_selected",
            content=selected.title,
            state_patch={
                "scene": state.scene,
                "adventure_log": state.adventure_log,
                "characters": {k: v.model_dump(mode="json") for k, v in state.characters.items()},
                "world": state.world.model_dump(mode="json"),
                "monster_templates": {k: v.model_dump(mode="json") for k, v in state.monster_templates.items()},
                "campaign": {
                    "phase": state.campaign.phase,
                    "selected_adventure_id": state.campaign.selected_adventure_id,
                    "preparation_enabled": True,
                    "setup_complete": state.campaign.setup_complete,
                    "current_chapter_number": state.campaign.current_chapter_number,
                    "current_chapter_title": state.campaign.current_chapter_title,
                    "current_chapter_summary": state.campaign.current_chapter_summary,
                    "current_location": state.campaign.current_location,
                    "active_objectives": state.campaign.active_objectives,
                    "chronicle_entries": state.campaign.chronicle_entries,
                },
            },
        )

    # --- Encounter math ------------------------------------------------------
    # 表格与算法移植自 5e.tools（见 encounter_math 模块头部注释）。这两个工具只做
    # 计算和建议，不改动任何权威状态：难度是 DM 的判断依据，不是结算结果。

    def _party_levels(self, state: GameState) -> List[int]:
        return [max(1, int(character.level)) for character in state.characters.values()]

    def _encounter_enemy_groups(self, state: GameState) -> List[Dict[str, Any]]:
        """Collapse the active encounter's non-party combatants into CR groups."""

        if not (state.encounter and state.encounter.active):
            return []

        grouped: Dict[tuple, Dict[str, Any]] = {}
        for combatant in state.encounter.combatants.values():
            if combatant.linked_character_id:
                continue
            if combatant.defeat_state and combatant.defeat_state != "active":
                continue
            template = None
            if combatant.monster_template_id:
                template = state.monster_templates.get(combatant.monster_template_id)
                if template is None:
                    template = self.monster_storage.load_monster(combatant.monster_template_id)
            challenge_rating = template.challenge_rating if template else ""
            cr_source = "template"
            if not normalize_cr(challenge_rating):
                # start_encounter/add_enemy 允许即兴敌人，它们没有模板也没有伤害输出信息，
                # 只能按防御面估一个近似 CR，并如实标注来源，避免读者当成权威数据。
                estimated = defensive_challenge_rating(combatant.hp_max, combatant.ac)
                challenge_rating = estimated or ""
                cr_source = "estimated_from_defense" if estimated else "unknown"
            key = (combatant.name, str(challenge_rating), cr_source)
            if key in grouped:
                grouped[key]["count"] += 1
            else:
                grouped[key] = {
                    "name": combatant.name,
                    "challenge_rating": challenge_rating,
                    "count": 1,
                    "cr_source": cr_source,
                }
        return list(grouped.values())

    def estimate_encounter_difficulty(
        self,
        state: GameState,
        enemies: Optional[List[Dict[str, Any]]] = None,
        party_levels: Optional[List[int]] = None,
    ) -> AgentToolExecution:
        levels = [int(level) for level in (party_levels or []) if int(level) > 0]
        if not levels:
            levels = self._party_levels(state)
        if not levels:
            return self._error("No party members are available to budget an encounter against.")

        groups = list(enemies or [])
        source = "arguments"
        if not groups:
            groups = self._encounter_enemy_groups(state)
            source = "active_encounter"
        if not groups:
            return self._error(
                "Provide enemies with challenge ratings, or run this while an encounter with living enemies is active."
            )

        try:
            result = estimate_encounter_difficulty(levels, groups)
        except ValueError as exc:
            return self._error(str(exc))

        if not result["breakdown"]:
            return self._error(
                "No enemy had a usable challenge rating: " + ", ".join(result["unknown_challenge_ratings"])
            )

        result["enemy_source"] = source
        summary = (
            f"遭遇难度：{result['difficulty_label']}（{result['encounter_xp']} XP / "
            f"中等预算 {result['budget']['moderate']} XP）"
        )
        return self._success(
            tool_name="encounter.estimate_difficulty",
            summary=summary,
            payload=result,
            event_type="encounter_difficulty_estimated",
            content=str(result["difficulty"]),
        )

    def estimate_monster_cr(
        self,
        state: GameState,
        hp: int,
        ac: int,
        damage_per_round: int,
        attack_bonus: int = 0,
        save_dc: int = 0,
        monster_ref: str = "",
    ) -> AgentToolExecution:
        try:
            result = estimate_challenge_rating(
                hp=int(hp),
                ac=int(ac),
                damage_per_round=int(damage_per_round),
                attack_bonus=int(attack_bonus),
                save_dc=int(save_dc),
            )
        except (TypeError, ValueError) as exc:
            return self._error(str(exc))

        reference = str(monster_ref or "").strip()
        if reference:
            template = self._load_monster_template(state, reference)
            if not template:
                return self._error(f"Unknown monster template: {reference}")
            declared = normalize_cr(template.challenge_rating)
            result["monster_ref"] = reference
            result["declared_challenge_rating"] = declared or str(template.challenge_rating)
            result["matches_declared"] = bool(declared) and declared == result["challenge_rating"]

        summary = (
            f"CR 估算：{result['challenge_rating']}"
            f"（防御 {result['defensive_cr']} / 攻击 {result['offensive_cr']}，{result['experience_points']} XP）"
        )
        return self._success(
            tool_name="monster.estimate_cr",
            summary=summary,
            payload=result,
            event_type="monster_cr_estimated",
            content=str(result["challenge_rating"]),
        )

    def remove_combatant(self, state: GameState, combatant_ref: str) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            combatant = logic.remove_combatant(combatant_ref)
        except ValueError as exc:
            return self._error(str(exc))
        if not combatant:
            return self._error(f"Combatant not found in the active encounter: {combatant_ref}")

        payload = {
            "combatant_id": combatant.combatant_id,
            "name": combatant.name,
            "encounter_active": bool(state.encounter and state.encounter.active),
        }
        return self._success(
            tool_name="encounter.remove_combatant",
            summary=f"{combatant.name} 已离开战斗",
            payload=payload,
            event_type="combatant_removed",
            state_patch={
                "scene": state.scene,
                "campaign": {"phase": state.campaign.phase},
                "encounter": state.encounter.model_dump(mode="json") if state.encounter else None,
            },
        )

    def end_encounter(self, state: GameState) -> AgentToolExecution:
        logic = GameLogic(state)
        outcome = logic.finalize_encounter()
        if not outcome:
            return self._error("No encounter to end")

        encounter = outcome["encounter"]
        payload = {
            **outcome["summary_payload"],
            "adventure_log_entry": outcome["adventure_log_entry"],
        }
        return self._success(
            tool_name="encounter.end",
            summary=outcome["summary"],
            payload=payload,
            event_type="encounter_ended",
            state_patch={
                "scene": state.scene,
                "campaign": {"phase": state.campaign.phase},
                "encounter": encounter.model_dump(mode="json"),
                "adventure_log": state.adventure_log,
            },
        )

    def take_short_rest(
        self,
        state: GameState,
        hit_dice_by_character: Optional[Dict[str, int]] = None,
        character_refs: Optional[List[str]] = None,
        reason: str = "",
    ) -> AgentToolExecution:
        from rest_rules import take_short_rest as resolve_short_rest
        from chronicle import append_chronicle_entry

        try:
            outcome = resolve_short_rest(
                state,
                hit_dice_to_spend=hit_dice_by_character,
                character_refs=character_refs,
            )
        except ValueError as exc:
            return self._error(str(exc))

        append_chronicle_entry(state, "rest", "短休", outcome["summary"])
        payload = {k: v for k, v in outcome.items() if k != "patch"}
        payload["reason"] = reason
        patch = GameLogic._merge_patches(
            outcome["patch"],
            {"campaign": {"chronicle_entries": list(state.campaign.chronicle_entries)}},
        )
        return self._success(
            tool_name="rest.short_rest",
            summary=outcome["summary"],
            payload=payload,
            event_type="short_rest_completed",
            content=reason,
            state_patch=patch,
        )

    def take_long_rest(
        self,
        state: GameState,
        character_refs: Optional[List[str]] = None,
        reason: str = "",
    ) -> AgentToolExecution:
        from rest_rules import take_long_rest as resolve_long_rest
        from chronicle import append_chronicle_entry

        try:
            outcome = resolve_long_rest(
                state,
                character_refs=character_refs,
            )
        except ValueError as exc:
            return self._error(str(exc))

        append_chronicle_entry(state, "rest", "长休", outcome["summary"])
        payload = {k: v for k, v in outcome.items() if k != "patch"}
        payload["reason"] = reason
        patch = GameLogic._merge_patches(
            outcome["patch"],
            {"campaign": {"chronicle_entries": list(state.campaign.chronicle_entries)}},
        )
        return self._success(
            tool_name="rest.long_rest",
            summary=outcome["summary"],
            payload=payload,
            event_type="long_rest_completed",
            content=reason,
            state_patch=patch,
        )

    def roll_death_save(
        self,
        state: GameState,
        character_ref: str,
        roll_mode: str = "normal",
        reason: str = "",
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        char_obj = logic.get_character(character_ref)
        if (
            char_obj
            and state.encounter
            and state.encounter.active
            and state.encounter.auto_death_save_rounds.get(char_obj.character_id) == state.encounter.round_number
        ):
            return self._error(
                f"{char_obj.name} 在第 {state.encounter.round_number} 轮先攻推进时已自动结算过死亡豁免，本轮无需重复投掷。"
            )
        try:
            result = logic.roll_death_save(character_ref, roll_mode=roll_mode)
        except ValueError as exc:
            return self._error(str(exc))
        if char_obj and state.encounter and state.encounter.active:
            state.encounter.auto_death_save_rounds[char_obj.character_id] = state.encounter.round_number

        summary = logic.format_death_save_summary(result)
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        payload = {k: v for k, v in result.items() if k != "patch"}
        payload["reason"] = reason
        return self._success(
            tool_name="combat.death_save",
            summary=summary,
            payload=payload,
            event_type="death_save_rolled",
            content=reason,
            state_patch=result["patch"],
        )

    def set_exhaustion(
        self,
        state: GameState,
        target_ref: str,
        level: int,
        reason: str = "",
    ) -> AgentToolExecution:
        logic = GameLogic(state)
        try:
            result = logic.set_exhaustion(target_ref, int(level), reason=reason)
        except ValueError as exc:
            return self._error(str(exc))

        if not result:
            return self._error(f"Target not found: {target_ref}")
        ex_lv = int(result["exhaustion_level"])
        d20_pen = -2 * ex_lv
        speed_pen = 5 * ex_lv
        summary = (
            f"{result['target_name']} 力竭等级调整为 {ex_lv} 级"
            f"（D20 减值 {d20_pen}，速度减值 -{speed_pen} 尺）"
        )
        if result.get("defeat_state") == "dead":
            summary += " -> 力竭致死"
        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        payload = {k: v for k, v in result.items() if k != "patch"}
        return self._success(
            tool_name="character.set_exhaustion",
            summary=summary,
            payload=payload,
            event_type="exhaustion_updated",
            content=reason,
            state_patch=result["patch"],
        )

    def set_inspiration(
        self,
        state: GameState,
        character_ref: str,
        granted: bool = True,
        reason: str = "",
        transfer_to_ref: str = "",
    ) -> AgentToolExecution:
        from rest_rules import grant_heroic_inspiration_with_overflow

        logic = GameLogic(state)
        character = logic.get_character(character_ref)
        if not character:
            return self._error(f"Character not found: {character_ref}")

        if not granted:
            character.inspiration = False
            summary = f"{character.name} 消耗/移除英雄激励"
            if reason:
                summary += f" | {self.library.localize_game_terms(reason)}"
            payload = {
                "character_id": character.character_id,
                "character_name": character.name,
                "inspiration": False,
                "reason": reason,
            }
            return self._success(
                tool_name="character.set_inspiration",
                summary=summary,
                payload=payload,
                event_type="inspiration_updated",
                content=reason,
                state_patch={"characters": {character.character_id: {"inspiration": False}}},
            )

        outcome = grant_heroic_inspiration_with_overflow(
            state,
            character,
            preferred_transfer_ref=transfer_to_ref,
        )
        recipient = outcome.get("recipient")
        overflow_from = outcome.get("overflow_from")
        if recipient is None:
            summary = f"{character.name} 与全队成员当前均已持有英雄激励（每人上限 1 个）"
            patch_chars: Dict[str, Any] = {}
            target_char = character
        elif overflow_from is not None:
            summary = f"{character.name} 已有英雄激励，按 2024 溢出规则将新获得的英雄激励转交给 {recipient.name}"
            patch_chars = {recipient.character_id: {"inspiration": True}}
            target_char = recipient
        else:
            summary = f"{recipient.name} 获得英雄激励"
            patch_chars = {recipient.character_id: {"inspiration": True}}
            target_char = recipient

        if reason:
            summary += f" | {self.library.localize_game_terms(reason)}"
        payload = {
            "character_id": target_char.character_id,
            "character_name": target_char.name,
            "requested_character_id": character.character_id,
            "requested_character_name": character.name,
            "overflow_transferred": bool(recipient is not None and overflow_from is not None),
            "inspiration": bool(target_char.inspiration),
            "reason": reason,
        }
        return self._success(
            tool_name="character.set_inspiration",
            summary=summary,
            payload=payload,
            event_type="inspiration_updated",
            content=reason,
            state_patch={"characters": patch_chars} if patch_chars else {},
        )

    def level_up_character(
        self,
        state: GameState,
        character_ref: str,
        hp_method: str = "average",
        subclass_id: str = "",
        ability_increases: Optional[List[str]] = None,
        reason: str = "",
        defer_to_player: bool = False,
        subclass_spell_variant: str = "",
        feat_id: str = "",
        feat_ability: str = "",
        expertise_skills: Optional[List[str]] = None,
        cantrips: Optional[List[str]] = None,
        prepared_spells: Optional[List[str]] = None,
        bonus_spells: Optional[List[str]] = None,
        mystic_arcanum: Optional[Dict[str, str]] = None,
    ) -> AgentToolExecution:
        from chronicle import append_chronicle_entry
        from level_up_engine import apply_character_level_up

        logic = GameLogic(state)
        character = logic.get_character(character_ref)
        if not character:
            return self._error(f"Character not found: {character_ref}")
        if character.level >= 20:
            return self._error(f"{character.name} 已达到最高等级 20 级。")

        if defer_to_player:
            current_pending = int(character.pending_level_ups or 0)
            if character.level + current_pending >= 20:
                return self._error(f"{character.name} 已拥有足够的待领取升级资格（最高 20 级）。")
            character.pending_level_ups = current_pending + 1
            target_level = character.level + character.pending_level_ups
            clean_reason = (
                self.library.localize_game_terms(reason.strip())
                if str(reason or "").strip()
                else (
                    f"完成《{state.campaign.current_chapter_title}》阶段里程碑"
                    if state.campaign.current_chapter_title
                    else "达成战役关键剧情里程碑"
                )
            )
            character.pending_level_up_reasons = [
                *(character.pending_level_up_reasons or []),
                clean_reason,
            ][:19]
            summary = f"{character.name} 达成里程碑并获得升级资格（可升至 {target_level} 级）：{clean_reason}"
            append_chronicle_entry(
                state,
                "milestone",
                f"里程碑达成 · {character.name} 可升至 {target_level} 级",
                clean_reason,
            )
            payload = {
                "character_id": character.character_id,
                "character_name": character.name,
                "current_level": character.level,
                "target_level": target_level,
                "pending_level_ups": character.pending_level_ups,
                "pending_level_up_reasons": list(character.pending_level_up_reasons),
                "milestone_reason": clean_reason,
                "deferred_to_player": True,
                "reason": clean_reason,
            }
            return self._success(
                tool_name="character.level_up",
                summary=summary,
                payload=payload,
                event_type="level_up_granted",
                content=clean_reason,
                state_patch={
                    "characters": {
                        character.character_id: {
                            "pending_level_ups": character.pending_level_ups,
                            "pending_level_up_reasons": list(character.pending_level_up_reasons),
                        }
                    },
                    "campaign": {"chronicle_entries": list(state.campaign.chronicle_entries)},
                },
            )

        try:
            result = apply_character_level_up(
                self.rules_catalog,
                state,
                character,
                hp_method=hp_method,
                subclass_id=subclass_id,
                subclass_spell_variant=subclass_spell_variant,
                advancement_mode="feat" if feat_id else "asi",
                ability_increases=ability_increases,
                feat_id=feat_id,
                feat_ability=feat_ability,
                expertise_skills=expertise_skills,
                cantrips=cantrips,
                prepared_spells=prepared_spells,
                bonus_spells=bonus_spells,
                mystic_arcanum=mystic_arcanum,
                strict_choices=False,
                consume_pending_token=True,
                reason=reason,
            )
        except ValueError as exc:
            return self._error(str(exc))

        return self._success(
            tool_name="character.level_up",
            summary=result["summary"],
            payload=result,
            event_type="character_leveled_up",
            content=reason,
            state_patch={
                "characters": {character.character_id: character.model_dump(mode="json")},
                "campaign": {"chronicle_entries": list(state.campaign.chronicle_entries)},
            },
        )
