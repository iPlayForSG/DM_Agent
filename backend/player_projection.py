"""将内部权威记录投影为玩家响应；不改变用于存档和 DM 推理的原始状态。"""

from typing import Any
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


def _sanitize_public_game_state(public: dict, raw_state: dict) -> None:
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
    scene_actors = public.get("scene_actors")
    if isinstance(scene_actors, dict):
        for actor in scene_actors.values():
            if isinstance(actor, dict) and actor.get("conceal_companion_stats"):
                actor["hp_current"] = None
                actor["hp_max"] = None
                actor["temp_hp"] = 0
                actor["ac"] = None
                actor["initiative_bonus"] = None
                actor["monster_template_id"] = None
                actor["stats"] = None
                actor["skills"] = {}
                actor["saving_throws"] = {}

from fastapi.responses import JSONResponse
from models import RollRecord


def player_payload(value: Any) -> Any:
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
                    public["compaction"] = {
                        "window_number": int(child.get("window_number") or 0),
                        "chapter_start_visible_index": int(child.get("chapter_start_visible_index") or 0),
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
                    }
                    continue
                if key == "world" and field == "state_delta":
                    # 私有增量可能只覆盖一个 NPC；玩家以同一响应中的完整见闻刷新，避免误清其余见闻。
                    continue
                if key == "world" and (field == "game_state" or ("game_id" in item and "campaign" in item)):
                    public["known_world"] = [
                        {name: discovery[name] for name in ("id", "title", "summary")}
                        for entry in child["entries"].values() if (discovery := entry.get("discovery"))
                    ]
                elif (result := project(child, key)) is not omitted:
                    public[key] = result
            if field == "game_state" or ("game_id" in item and "campaign" in item):
                _sanitize_public_game_state(public, item)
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
