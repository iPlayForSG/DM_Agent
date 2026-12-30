"""将内部权威记录投影为玩家响应；不改变用于存档和 DM 推理的原始状态。"""

from typing import Any, Optional
import re

_INTERNAL_ID_RE = re.compile(r"^(?:npc|cmb|char|enc|evi|srch|sec|clk|mon)-[0-9a-f]{6,}$", re.IGNORECASE)


def _build_state_display_map(state_dict: dict) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for cid, char in (state_dict.get("characters") or {}).items():
        if isinstance(char, dict) and char.get("name"):
            mapping[str(cid)] = str(char["name"])
    for aid, actor in (state_dict.get("scene_actors") or {}).items():
        if isinstance(actor, dict) and actor.get("name"):
            mapping[str(aid)] = str(actor["name"])
    enc = state_dict.get("encounter")
    if isinstance(enc, dict):
        for cid, cmb in (enc.get("combatants") or {}).items():
            if isinstance(cmb, dict) and cmb.get("name"):
                mapping[str(cid)] = str(cmb["name"])
    world = state_dict.get("world")
    if isinstance(world, dict):
        for eid, entry in (world.get("entries") or {}).items():
            if not isinstance(entry, dict):
                continue
            disc = entry.get("discovery")
            fact = entry.get("fact") if isinstance(entry.get("fact"), dict) else {}
            if isinstance(disc, dict) and disc.get("title"):
                mapping[str(eid)] = str(disc["title"])
            elif fact.get("kind") in {"location", "npc", "faction", "quest", "clue"} and fact.get("title"):
                mapping[str(eid)] = str(fact["title"])
            elif fact.get("kind") in {"secret", "clock"}:
                mapping[str(eid)] = ""
    for ev in state_dict.get("evidence_records") or []:
        if isinstance(ev, dict) and ev.get("evidence_id") and ev.get("title"):
            mapping[str(ev["evidence_id"])] = str(ev["title"])
    return mapping


def _sanitize_ref_label(raw: Any, mapping: dict[str, str]) -> Any:
    if not isinstance(raw, str):
        return raw
    clean = raw.strip()
    if not clean:
        return clean
    if clean in mapping:
        return mapping[clean]
    if _INTERNAL_ID_RE.match(clean):
        return ""
    return raw


def _build_public_compaction_markers(raw_comp: dict, raw_chat_history: Any = None) -> list[dict]:
    """构建面向前端对话流的无剧透上下文压缩分隔标记（按可见 user/assistant 对话计数的 1-based 位置锚定在对应 DM 回复下方）。"""
    if not isinstance(raw_comp, dict):
        return []
    # 二次投影幂等保护：PlayerGameSnapshot 已不含 handoff_history，直接沿用首轮算好的公开 markers
    if "handoff_history" not in raw_comp and isinstance(raw_comp.get("markers"), list):
        return [
            dict(m)
            for m in raw_comp["markers"]
            if isinstance(m, dict) and int(m.get("after_visible_count") or 0) > 0
        ]

    vis_roles: list[str] = []
    turn_end_counts: dict[int, int] = {}
    if isinstance(raw_chat_history, list):
        turn_idx = 0
        for msg in raw_chat_history:
            if not isinstance(msg, dict) or msg.get("kind") == "tool_result":
                continue
            role = str(msg.get("role") or "").strip().lower()
            if role not in {"user", "assistant"}:
                continue
            vis_roles.append(role)
            if role == "user":
                turn_idx += 1
            elif role == "assistant" and turn_idx > 0:
                turn_end_counts[turn_idx] = len(vis_roles)

    total_vis = len(vis_roles)

    def _resolve_pos(triggered_cnt: int, fallback_cnt: int, turn_num: int) -> int:
        pos = 0
        if triggered_cnt > 0 and (total_vis == 0 or triggered_cnt <= total_vis):
            pos = triggered_cnt
        elif turn_num > 0 and turn_num in turn_end_counts:
            pos = turn_end_counts[turn_num]
        elif fallback_cnt > 0 and (total_vis == 0 or fallback_cnt <= total_vis):
            pos = fallback_cnt
        if pos <= 0:
            return 0
        if vis_roles and pos <= total_vis and pos > 1 and vis_roles[pos - 1] == "user":
            pos -= 1
        return pos if pos > 0 else 0

    by_pos: dict[int, dict] = {}

    for arc in raw_comp.get("chapter_archives") or []:
        if not isinstance(arc, dict):
            continue
        turn_num = int(arc.get("archived_at_turn") or 0)
        pos = _resolve_pos(
            int(arc.get("triggered_visible_count") or 0),
            int(arc.get("end_visible_index") or 0),
            turn_num,
        )
        if pos <= 0:
            continue
        by_pos[pos] = {
            "kind": "chapter",
            "window_number": 0,
            "chapter_number": int(arc.get("chapter_number") or 0),
            "chapter_title": str(arc.get("chapter_title") or ""),
            "after_visible_count": pos,
            "turn_number": turn_num,
        }

    rolling_items: list[dict] = [
        item for item in (raw_comp.get("handoff_history") or []) if isinstance(item, dict)
    ]
    active_hd = raw_comp.get("active_handoff")
    if isinstance(active_hd, dict):
        rolling_items.append(active_hd)

    for hd in rolling_items:
        turn_num = int(hd.get("covered_turn_number") or 0)
        win_num = int(hd.get("window_number") or 0)
        pos = _resolve_pos(
            int(hd.get("triggered_visible_count") or 0),
            int(hd.get("covered_visible_count") or 0),
            turn_num,
        )
        if pos <= 0:
            continue
        existing = by_pos.get(pos)
        if existing is not None:
            if existing.get("kind") == "chapter":
                continue
            if int(existing.get("window_number") or 0) >= win_num:
                continue
        by_pos[pos] = {
            "kind": "rolling",
            "window_number": win_num,
            "chapter_number": int(hd.get("chapter_number") or 0),
            "chapter_title": str(hd.get("chapter_title") or ""),
            "after_visible_count": pos,
            "turn_number": turn_num,
        }

    return [by_pos[k] for k in sorted(by_pos)]


def _compute_public_context_window_stats(raw_comp: dict, raw_state: Optional[dict] = None) -> dict:
    """计算面向前端展示的 Coding-Agent 风格上下文窗口实时占用（统一按 272k 窗口 / 218k 自动压缩水位线）。"""
    raw_win = int(raw_comp.get("context_window_tokens") or 0)
    raw_lim = int(raw_comp.get("auto_compact_token_limit") or 0)
    # 旧默认 200k/160k 自动升级对齐至统一的 272k/218k 策略
    if raw_win in {0, 200_000} and raw_lim in {0, 160_000}:
        win_tokens = 272_000
        limit_tokens = 218_000
    else:
        win_tokens = max(16_000, raw_win or 272_000)
        limit_tokens = max(8_000, raw_lim or 218_000)
    ctx_tokens = int(raw_comp.get("context_tokens") or raw_comp.get("last_context_tokens") or 0)
    if ctx_tokens <= 0 and isinstance(raw_state, dict):
        try:
            from context_compact import effective_context_tokens
            from models import GameState

            ctx_tokens = effective_context_tokens(GameState.model_validate(raw_state))
        except Exception:
            ctx_tokens = 0
    pct = round(min(100.0, max(0.0, ctx_tokens * 100.0 / win_tokens)), 1) if win_tokens > 0 else 0.0
    return {
        "context_tokens": max(0, ctx_tokens),
        "context_window_tokens": win_tokens,
        "auto_compact_token_limit": limit_tokens,
        "context_usage_percent": pct,
    }


def _is_publicly_visible_ally_dict(actor: dict, raw_scene_ref: Optional[dict] = None) -> bool:
    if not isinstance(actor, dict):
        return False
    if actor.get("linked_character_id"):
        return True
    ref = raw_scene_ref if isinstance(raw_scene_ref, dict) else {}
    is_comp = bool(actor.get("is_companion") or ref.get("is_companion"))
    concealed = bool(actor.get("conceal_companion_stats") or ref.get("conceal_companion_stats"))
    return bool(is_comp and not concealed)


def _mask_non_ally_actor_dict(
    actor: dict,
    *,
    raw_actor: Optional[dict] = None,
    mapping: Optional[dict[str, str]] = None,
    raw_scene_ref: Optional[dict] = None,
) -> None:
    if not isinstance(actor, dict):
        return
    if _is_publicly_visible_ally_dict(actor, raw_scene_ref):
        if mapping is not None:
            for inv in actor.get("inventory") or []:
                if isinstance(inv, dict) and "source" in inv:
                    inv["source"] = _sanitize_ref_label(inv.get("source"), mapping)
        return

    src = raw_actor if isinstance(raw_actor, dict) else actor
    if src.get("hp_current") is None and actor.get("health_status"):
        band = str(actor.get("health_band") or "unknown")
        label = str(actor.get("health_status") or "实力未明")
    else:
        from actor_gear import qualitative_health_status

        band, label = qualitative_health_status(
            src.get("hp_current"),
            src.get("hp_max"),
            str(actor.get("defeat_state") or src.get("defeat_state") or "active"),
        )

    actor["health_band"] = band
    actor["health_status"] = label
    actor["hp_current"] = None
    actor["hp_max"] = None
    actor["temp_hp"] = 0
    actor["ac"] = None
    actor["initiative_bonus"] = None
    actor["monster_template_id"] = None
    actor["stats"] = None
    actor["skills"] = {}
    actor["saving_throws"] = {}
    actor["inventory"] = []


def _sanitize_actor_containers(public: dict, raw_state: dict, mapping: Optional[dict[str, str]] = None) -> None:
    raw_scene_actors = raw_state.get("scene_actors") if isinstance(raw_state.get("scene_actors"), dict) else {}
    scene_actors = public.get("scene_actors")
    if isinstance(scene_actors, dict):
        for aid, actor in scene_actors.items():
            if isinstance(actor, dict):
                _mask_non_ally_actor_dict(
                    actor,
                    raw_actor=raw_scene_actors.get(aid) if isinstance(raw_scene_actors.get(aid), dict) else actor,
                    mapping=mapping,
                )

    pub_enc = public.get("encounter")
    raw_enc = raw_state.get("encounter") if isinstance(raw_state.get("encounter"), dict) else {}
    raw_combatants = raw_enc.get("combatants") if isinstance(raw_enc.get("combatants"), dict) else {}
    if isinstance(pub_enc, dict) and isinstance(pub_enc.get("combatants"), dict):
        for cid, cmb in pub_enc["combatants"].items():
            if isinstance(cmb, dict):
                _mask_non_ally_actor_dict(
                    cmb,
                    raw_actor=raw_combatants.get(cid) if isinstance(raw_combatants.get(cid), dict) else cmb,
                    mapping=mapping,
                    raw_scene_ref=raw_scene_actors.get(cid) if isinstance(raw_scene_actors.get(cid), dict) else None,
                )


def _sanitize_public_game_state(public: dict, raw_state: dict) -> None:
    raw_campaign = raw_state.get("campaign")
    pub_campaign = public.get("campaign")
    if isinstance(raw_campaign, dict) and isinstance(pub_campaign, dict):
        raw_comp = raw_campaign.get("compaction")
        pub_comp = pub_campaign.get("compaction")
        if isinstance(raw_comp, dict) and isinstance(pub_comp, dict):
            pub_comp["markers"] = _build_public_compaction_markers(
                raw_comp, raw_state.get("chat_history")
            )
            pub_comp.update(_compute_public_context_window_stats(raw_comp, raw_state))

    mapping = _build_state_display_map(raw_state)
    for ev in public.get("evidence_records") or []:
        if isinstance(ev, dict):
            ev["source_ref"] = _sanitize_ref_label(ev.get("source_ref"), mapping)
            ev["location"] = _sanitize_ref_label(ev.get("location"), mapping)
    for sr in public.get("search_records") or []:
        if isinstance(sr, dict):
            sr["target_ref"] = _sanitize_ref_label(sr.get("target_ref"), mapping)
            sr["location"] = _sanitize_ref_label(sr.get("location"), mapping)
    chars = public.get("characters")
    if isinstance(chars, dict):
        for char in chars.values():
            if isinstance(char, dict):
                for inv in char.get("inventory") or []:
                    if isinstance(inv, dict) and "source" in inv:
                        inv["source"] = _sanitize_ref_label(inv.get("source"), mapping)
    _sanitize_actor_containers(public, raw_state, mapping=mapping)

from fastapi.responses import JSONResponse
from models import RollRecord


def player_payload(value: Any) -> Any:
    from models import PlayerGameSnapshot

    if isinstance(value, PlayerGameSnapshot):
        return value.model_dump(mode="json")
    if (
        isinstance(value, dict)
        and "public_world_entries" in value
        and "world" not in value
        and "monster_templates" not in value
        and "game_id" in value
    ):
        return value
    hidden_summaries: set[str] = set()

    def hidden(item: dict) -> bool:
        payload = item.get("payload")
        return str(item.get("visibility") or "").strip().casefold() == "hidden" or (
            isinstance(payload, dict) and str(payload.get("visibility") or "").strip().casefold() == "hidden"
        )

    def collect(item: Any) -> None:
        if isinstance(item, dict):
            if hidden(item) and isinstance(item.get("summary"), str):
                hidden_summaries.add(item["summary"])
            for child in item.values():
                collect(child)
        elif isinstance(item, list):
            for child in item:
                collect(child)

    collect(value)
    omitted = object()

    def project(item: Any, field: str = "") -> Any:
        if field == '_dice_replay':
            return omitted
        if field == "roll_records" and isinstance(item, list):
            # 用户明确要求在折叠的骰点记录中查看明暗骰；只开放这一经过类型白名单的出口。
            return [RollRecord.model_validate(record).model_dump(mode="json") for record in item]
        if isinstance(item, dict):
            if hidden(item) or (item.get("kind") == "tool_result" and item.get("content") in hidden_summaries):
                return omitted
            public = {}
            for key, child in item.items():
                # 只转换快照和补丁的保留字段。其它映射中的 "world" 也可能是角色或物品 ID。
                if key == "compaction" and isinstance(child, dict):
                    raw_hd = child.get("active_handoff")
                    raw_recap = child.get("active_recap")
                    active_hd = (
                        raw_hd
                        if isinstance(raw_hd, dict)
                        else (raw_recap if isinstance(raw_recap, dict) else None)
                    )
                    pub_archives = [
                        {
                            "chapter_number": int(arc.get("chapter_number") or 0),
                            "chapter_title": str(arc.get("chapter_title") or ""),
                            "archived_at_turn": int(arc.get("archived_at_turn") or 0),
                            "archived_at_time": str(arc.get("archived_at_time") or ""),
                            "public_summary": str(arc.get("public_summary") or ""),
                        }
                        for arc in (child.get("chapter_archives") or [])
                        if isinstance(arc, dict) and str(arc.get("public_summary") or arc.get("chapter_title") or "").strip()
                    ]
                    ctx_stats = _compute_public_context_window_stats(child)
                    public["compaction"] = {
                        "window_number": int(child.get("window_number") or 0),
                        "chapter_start_visible_index": int(child.get("chapter_start_visible_index") or 0),
                        **ctx_stats,
                        "active_recap": (
                            {
                                "window_number": int(active_hd.get("window_number") or 0),
                                "chapter_number": int(active_hd.get("chapter_number") or 0),
                                "chapter_title": str(active_hd.get("chapter_title") or ""),
                                "covered_visible_count": int(active_hd.get("covered_visible_count") or 0),
                                "covered_turn_number": int(active_hd.get("covered_turn_number") or 0),
                                "public_recap": str(active_hd.get("public_recap") or ""),
                            }
                            if active_hd and str(active_hd.get("public_recap") or "").strip()
                            else None
                        ),
                        "chapter_archives": pub_archives,
                        "markers": _build_public_compaction_markers(child),
                    }
                    continue
                if key in {"combatant_statblocks", "template_summary"}:
                    continue
                if key == "world" and field == "state_delta":
                    # 私有增量可能只覆盖一个 NPC；玩家以同一响应中的完整见闻刷新，避免误清其余见闻。
                    continue
                if key == "world" and (field == "game_state" or ("game_id" in item and "campaign" in item)):
                    public["known_world"] = [
                        {name: discovery[name] for name in ("id", "title", "summary")}
                        for entry in child["entries"].values() if (discovery := entry.get("discovery"))
                    ]
                elif key == "actor" and isinstance(child, dict) and "combatant_id" in child:
                    projected_actor = project(child, key)
                    if isinstance(projected_actor, dict):
                        actor_copy = dict(projected_actor)
                        _mask_non_ally_actor_dict(actor_copy, raw_actor=child)
                        public[key] = actor_copy
                elif (result := project(child, key)) is not omitted:
                    public[key] = result
            if field == "game_state" or ("game_id" in item and "campaign" in item):
                _sanitize_public_game_state(public, item)
            elif field == "state_delta":
                _sanitize_actor_containers(public, item)
            return public
        if isinstance(item, list):
            return [result for child in item if (result := project(child)) is not omitted]
        return item

    result = project(value)
    return {} if result is omitted else result


class PlayerJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        # REST 使用统一出口，避免加载游戏、traces、局部动作各自遗漏暗骰过滤。
        return super().render(player_payload(content))
