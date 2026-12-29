"""FastAPI entrypoint exposing builder, campaign, encounter, and local action routes."""

import asyncio
from dataclasses import dataclass, field as dataclass_field
import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Literal, Optional
import weakref

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agent import DMAgent
from action_service import GameActionService
from ability_scores import AbilityScoreService
from adventure_service import (
    apply_selected_adventure,
    ensure_ai_generated_adventure_option,
    generate_initial_adventures,
    is_ai_generated_adventure_id,
    is_custom_opening_adventure_id,
    is_model_generated_adventure_id,
)
from combat_status import combat_status_entries
from spell_rules import rule_for
from resource_rule_text import tooltip_fields as resource_tooltip_fields
from game_logic import GameLogic
from library import Library
from model_backends import DEFAULT_MODEL_PROVIDER
from models import (
    AdventureHook,
    Character,
    ChatMessage,
    GameState,
    InFlightTurnSnapshot,
    MonsterTemplate,
    PlayerGameSnapshot,
    RollRecord,
    SessionEvent,
    TokenUsageSummary,
    ToolResult,
    TurnResult,
    random_id,
    stable_id,
)
from rules_catalog import RuleCatalog, proficiency_bonus_for_level
from starter_shop import get_shop_item_by_name
from storage import CharacterStorage, GameStorage, MonsterStorage, StateConflictError, PENDING_TURN_ACTION_MESSAGE
from token_usage import capture_token_usage, merge_token_usage
from turn_stream import turn_stream_context, turn_time_budget, remaining_turn_seconds
from player_projection import PlayerJSONResponse, player_payload
from roll_capture import capture_rolls, settle_rolls

app = FastAPI(title="D&D 2024 DM Agent", default_response_class=PlayerJSONResponse)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

library = Library()
game_storage = GameStorage()
char_storage = CharacterStorage()
monster_storage = MonsterStorage()
agent = DMAgent()
rule_catalog = RuleCatalog()
action_service = GameActionService()
ability_score_service = AbilityScoreService(rule_catalog)


@app.exception_handler(StateConflictError)
async def state_conflict_handler(_request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.on_event("shutdown")
def shutdown_event():
    close_fn = getattr(agent, "close", None)
    if callable(close_fn):
        close_fn()


# Request payloads stay intentionally thin and map 1:1 to frontend form state.
class CombatControlRequest(BaseModel):
    controller: Literal["player", "dm"]
    state_version: str


class ChatRequest(BaseModel):
    message: str
    expected_state_version: Optional[str] = None


class RewriteMessageRequest(BaseModel):
    message: str
    expected_state_version: Optional[str] = None


class RetryMessageRequest(BaseModel):
    expected_state_version: Optional[str] = None


class CreateGameRequest(BaseModel):
    game_id: str
    title: str = ""
    character_ids: List[str] = Field(default_factory=list)
    character_names: List[str] = Field(default_factory=list)


class BatchDeleteRequest(BaseModel):
    ids: List[str] = Field(default_factory=list)


class SelectAdventureRequest(BaseModel):
    adventure_id: str
    opening_id: str = ""
    opening_prompt: str = ""
    custom_title: str = ""
    custom_summary: str = ""
    custom_starting_location: str = ""
    custom_opening_scene: str = ""


class CharacterPersonaUpdateRequest(BaseModel):
    gender: Optional[str] = None
    appearance: Optional[str] = None
    personality: Optional[str] = None
    backstory: Optional[str] = None


class CompactContextRequest(BaseModel):
    archive_chapter: bool = False
    expected_state_version: Optional[str] = None


class AttackActionRequest(BaseModel):
    attack_mode: str = "normal"
    distance_feet: float | None = None
    equivalent_weapon: str = ""
    attacker_ref: str
    target_ref: str
    attack_bonus: int | None = None
    damage_expression: str = ""
    attack_name: str = ""
    cast_id: str = ""
    damage_type: str = ""
    resolution_mode: str = "normal"
    attacker_sees_invisible: bool = False
    target_sees_invisible: bool = False
    reason: str = ""


class SkillCheckActionRequest(BaseModel):
    actor_ref: str
    skill_name: str
    dc: int = 0
    modifier: int | None = None


class SavingThrowActionRequest(BaseModel):
    target_ref: str
    save_name: str
    dc: int = 0
    modifier: int | None = None
    source_ref: str = ""
    spell_name: str = ""


class CastSpellActionRequest(BaseModel):
    caster_ref: str
    spell_name: str
    slot_level: int = 0
    target_ref: str = ""
    target_refs: List[str] = Field(default_factory=list)
    damage_type: str = ""


class UseItemActionRequest(BaseModel):
    user_ref: str
    item_name: str
    quantity: int = 1


class CurrencyActionRequest(BaseModel):
    character_ref: str
    amount: int = Field(strict=True)
    denomination: str
    reason: str


class UseFeatureActionRequest(BaseModel):
    target_ref: str = ""
    distance_feet: float | None = None
    target_can_perceive: bool | None = None
    actor_ref: str
    feature_name: str
    action_cost: str = "action"
    resource_name: str = ""
    resource_cost: int = 0
    reason: str = ""


class StartEncounterRequest(BaseModel):
    enemy_names: List[str] = Field(default_factory=list)
    enemy_hp: int = 10
    enemy_ac: int = 10
    auto_roll_initiative: bool = True
    surprised_refs: List[str] = Field(default_factory=list)
    surprise_reason: str = ""
    clear_previous_scene_actors: bool = False
    keep_actor_refs: List[str] = Field(default_factory=list)


class AddEnemyEncounterRequest(BaseModel):
    name: str
    hp_max: int = 10
    ac: int = 10
    initiative_bonus: int = 0
    side: str = "enemy"
    auto_roll_initiative: bool = True


class SpawnMonsterEncounterRequest(BaseModel):
    monster_id: str
    quantity: int = 1
    custom_name: str = ""
    hp_override: int | None = None
    side: str = "enemy"
    auto_roll_initiative: bool = True


class RemoveCombatantRequest(BaseModel):
    combatant_ref: str


class SetInitiativeRequest(BaseModel):
    combatant_ref: str
    initiative: int


class RollInitiativeRequest(BaseModel):
    combatant_ref: str


class RuleLookupRequest(BaseModel):
    query: str
    n_results: int = 3


class AbilityScoreRequest(BaseModel):
    method: str
    scores: Dict[str, int] = Field(default_factory=dict)


class LLMConfigUpdateRequest(BaseModel):
    profile_id: str = ""
    profile_label: str = ""
    provider: str = DEFAULT_MODEL_PROVIDER
    model_name: str = ""
    reasoning_effort: str = ""
    base_url: str = ""
    api_key: Optional[str] = None
    cli_command: str = ""
    cli_timeout_s: int = 300
    activate: bool = True


class LLMProfileSelectRequest(BaseModel):
    profile_id: str


class ReplyLengthSettingsRequest(BaseModel):
    min_chars: int = 0
    max_chars: int = 0


class LevelUpPreviewRequest(BaseModel):
    subclass_id: str = ""
    subclass_spell_variant: str = ""
    advancement_mode: Literal["asi", "feat"] = "asi"
    ability_increases: Optional[List[str]] = None
    feat_id: str = ""
    feat_ability: str = ""
    expertise_skills: Optional[List[str]] = None
    bonus_spells: Optional[List[str]] = None
    mystic_arcanum: Optional[Dict[str, str]] = None


class LevelUpCommitRequest(LevelUpPreviewRequest):
    hp_method: Literal["average", "roll"] = "average"
    cantrips: Optional[List[str]] = None
    prepared_spells: Optional[List[str]] = None
    reason: str = ""
    state_version: str = ""


# Small payload builders keep the route handlers mostly orchestration-only.
def health_payload():
    return {
        "status": "ok",
        "rag_enabled": agent.rag_engine.is_ready(),
        "rag_status": agent.rag_engine.status_payload(),
        "chat_backend": agent.backend_name,
        "checkpoint_backend": agent.checkpoint_backend,
        "checkpoint_db_path": agent.checkpoint_db_path,
        "checkpoint_warning": agent.checkpoint_warning,
        "agent_topology": agent.agent_topology,
        "llm": agent.llm_runtime_payload(),
        "api_features": {
            "delete_games": True,
            "delete_characters": True,
            "batch_delete": True,
            "ai_generated_adventures": True,
            "llm_profiles": True,
            "reply_length_settings": True,
            "ability_score_generation": True,
            "token_usage_tracking": True,
            "in_flight_turn_recovery": True,
        },
    }


IN_FLIGHT_TURN_CONFLICT_MESSAGE = "当前回合仍在后台生成中，请等待本轮主持完成后再操作。"
STALE_STATE_VERSION_MESSAGE = "存档已有较新的剧情进度，已阻止在旧页面上重复提交；请同步最新进度后再操作。"

_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT_TURNS: Dict[str, "_InFlightTurnHandle"] = {}


def _in_flight_game_key(game_id: str) -> str:
    get_path = getattr(game_storage, "_get_path", None)
    if callable(get_path):
        return os.path.normcase(os.path.abspath(get_path(game_id)))
    return f"mem:{id(game_storage)}:{str(game_id or '').strip()}"


@dataclass
class _InFlightTurnHandle:
    key: str
    turn_id: str
    kind: Literal["turn", "resume", "rewrite", "retry", "select_adventure"]
    player_message: str
    base_state_version: str
    target_message_index: Optional[int] = None
    started_at_ms: int = dataclass_field(default_factory=lambda: int(time.time() * 1000))
    updated_at_ms: int = dataclass_field(default_factory=lambda: int(time.time() * 1000))
    waiting_for_model: bool = True
    segment_count: int = 0
    segment_start: int = 0
    output_preview: str = ""
    retry_message: str = ""
    roll_records: List[RollRecord] = dataclass_field(default_factory=list)
    task_started: bool = False

    def to_snapshot(self) -> InFlightTurnSnapshot:
        with _IN_FLIGHT_LOCK:
            return InFlightTurnSnapshot(
                turn_id=self.turn_id,
                kind=self.kind,
                player_message=self.player_message,
                target_message_index=self.target_message_index,
                base_state_version=self.base_state_version,
                started_at_ms=self.started_at_ms,
                updated_at_ms=self.updated_at_ms,
                waiting_for_model=self.waiting_for_model,
                segment_count=self.segment_count,
                output_preview=self.output_preview,
                retry_message=self.retry_message,
                roll_records=[rec.model_copy(deep=True) for rec in self.roll_records],
            )

    def record_stream_event(self, event: str, data: Dict[str, Any]) -> None:
        payload = data or {}
        with _IN_FLIGHT_LOCK:
            self.updated_at_ms = int(time.time() * 1000)
            if event == "agent.output.started":
                if self.segment_count > 0 and self.output_preview and not self.output_preview.endswith("\n\n"):
                    self.output_preview += "\n\n"
                self.segment_start = len(self.output_preview)
                self.segment_count += 1
                self.waiting_for_model = True
            elif event == "agent.output.delta":
                text = str(payload.get("text") or "")
                if text:
                    self.output_preview += text
                    self.retry_message = ""
            elif event == "agent.output.completed":
                self.waiting_for_model = False
            elif event == "agent.output.retrying":
                if self.waiting_for_model:
                    self.output_preview = self.output_preview[:self.segment_start]
                self.retry_message = str(payload.get("message") or "")
                self.waiting_for_model = True
            elif event == "roll.recorded":
                for raw_rec in payload.get("roll_records") or []:
                    try:
                        rec = raw_rec if isinstance(raw_rec, RollRecord) else RollRecord.model_validate(raw_rec)
                    except Exception:
                        continue
                    existing_idx = next(
                        (i for i, item in enumerate(self.roll_records) if item.record_id == rec.record_id),
                        None,
                    )
                    if existing_idx is None:
                        self.roll_records.append(rec)
                    else:
                        self.roll_records[existing_idx] = rec

    def release(self) -> None:
        with _IN_FLIGHT_LOCK:
            if _IN_FLIGHT_TURNS.get(self.key) is self:
                _IN_FLIGHT_TURNS.pop(self.key, None)


def _get_in_flight_turn_snapshot(game_id: str) -> Optional[InFlightTurnSnapshot]:
    key = _in_flight_game_key(game_id)
    with _IN_FLIGHT_LOCK:
        handle = _IN_FLIGHT_TURNS.get(key)
    return handle.to_snapshot() if handle is not None else None


def _assert_no_in_flight_turn(game_id: str) -> None:
    if _get_in_flight_turn_snapshot(game_id) is not None:
        raise HTTPException(status_code=409, detail=IN_FLIGHT_TURN_CONFLICT_MESSAGE)


def _assert_expected_state_version(state: GameState, expected_state_version: Optional[str]) -> None:
    expected = str(expected_state_version or "").strip()
    if expected and state.state_version and state.state_version != expected:
        raise HTTPException(status_code=409, detail=STALE_STATE_VERSION_MESSAGE)


def _reserve_in_flight_turn(
    game_id: str,
    *,
    kind: Literal["turn", "resume", "rewrite", "retry", "select_adventure"],
    player_message: str,
    base_state_version: str,
    target_message_index: Optional[int] = None,
    initial_rolls: Optional[List[RollRecord]] = None,
) -> _InFlightTurnHandle:
    key = _in_flight_game_key(game_id)
    with _IN_FLIGHT_LOCK:
        if key in _IN_FLIGHT_TURNS:
            raise HTTPException(status_code=409, detail=IN_FLIGHT_TURN_CONFLICT_MESSAGE)
        handle = _InFlightTurnHandle(
            key=key,
            turn_id=random_id("turn"),
            kind=kind,
            player_message=player_message,
            base_state_version=base_state_version,
            target_message_index=target_message_index,
            roll_records=[rec.model_copy(deep=True) for rec in (initial_rolls or [])],
        )
        _IN_FLIGHT_TURNS[key] = handle
        return handle


def _turn_result_payload(result: TurnResult) -> Dict[str, Any]:
    return player_payload(result.model_dump(mode="json"))


def _sse_event(event: str, data: Dict[str, Any]) -> str:
    payload = json.dumps(player_payload(data), ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def _turn_node_event_payloads(result: TurnResult, game_id: str, mode: str) -> List[Dict[str, Any]]:
    trace = result.turn_trace
    if not trace or not trace.node_traces:
        return []
    payloads: List[Dict[str, Any]] = []
    for index, node_trace in enumerate(trace.node_traces):
        payloads.append(
            {
                "game_id": game_id,
                "mode": mode,
                "trace_id": trace.trace_id,
                "turn_number": trace.turn_number,
                "index": index,
                **node_trace.model_dump(mode="json"),
            }
        )
    return payloads


def _turn_detail_event_payloads(result: TurnResult, game_id: str, mode: str) -> List[tuple[str, Dict[str, Any]]]:
    trace = result.turn_trace
    if not trace:
        return []

    base_payload = {
        "game_id": game_id,
        "mode": mode,
        "trace_id": trace.trace_id,
        "turn_number": trace.turn_number,
    }
    events: List[tuple[str, Dict[str, Any]]] = []

    if trace.rag_metadata:
        metadata = dict(trace.rag_metadata or {})
        queries = metadata.get("queries") if isinstance(metadata.get("queries"), list) else []
        sources = metadata.get("sources") if isinstance(metadata.get("sources"), list) else []
        try:
            snippet_count = int(metadata.get("snippet_count") or 0)
        except (TypeError, ValueError):
            snippet_count = 0
        events.append(
            (
                "rag.completed",
                {
                    **base_payload,
                    "status": "completed",
                    "intent": metadata.get("intent", "none"),
                    "reason": metadata.get("reason", ""),
                    "query_count": len(queries),
                    "snippet_count": snippet_count,
                    "source_count": len(sources),
                    "queries": queries,
                    "sources": sources,
                    "metadata": metadata,
                },
            )
        )

    for index, tool_result in enumerate(trace.tool_results):
        result_payload = tool_result.model_dump(mode="json")["payload"]
        # 暗骰可以留在 DM 的权威 trace 中供后续裁定，但绝不能进入玩家可见的 SSE 思考面板。
        if str(result_payload.get("visibility") or "public").strip().casefold() == "hidden":
            continue
        events.append(
            (
                "tool.completed",
                {
                    **base_payload,
                    "index": index,
                    "tool_name": tool_result.tool_name,
                    "status": tool_result.status,
                    "summary": tool_result.summary,
                    "payload": result_payload,
                },
            )
        )


    return events


async def _execute_turn_request(
    state: GameState,
    message: str,
    stream_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> tuple[TurnResult, str]:
    mode = "resume" if state.pending_turn else "start"
    turn_method = agent.resume_turn if state.pending_turn else agent.run_turn
    initial_rolls = state.pending_turn.roll_records if state.pending_turn else []
    base_history_length = len(state.chat_history)

    def execute_in_worker() -> TurnResult:
        with turn_stream_context(stream_event), turn_time_budget(getattr(agent, "cli_timeout_s", 300)), capture_rolls(initial_rolls) as capture:
            result = asyncio.run(turn_method(state, message))
            if result.turn_status not in {"failed", "rules_feedback"}:
                remaining_turn_seconds()
            records = settle_rolls(capture.records, result.turn_status)
            result.roll_records = records
            if result.game_state.pending_turn:
                result.game_state.pending_turn.roll_records = records
                result.pending_input["roll_records"] = [record.model_dump(mode="json") for record in records]
            else:
                # 绑定新增的主持回复，不能把新回合的骰点挂到内容相同的旧回复上。
                for messages in (result.game_state.chat_history[base_history_length:], result.history[base_history_length:], result.history_append):
                    for reply in reversed(messages):
                        if reply.role == "assistant":
                            reply.roll_records = records
                            reply.roll_records_recorded = True
                            break
            return result

    result = await asyncio.to_thread(execute_in_worker)
    return result, mode


def _visible_chat_messages(state: GameState) -> List[ChatMessage]:
    return [message for message in state.chat_history if message.kind != "tool_result"]


def _visible_message_count(state: GameState) -> int:
    return len(_visible_chat_messages(state))


def _rewind_safe_state(state: GameState) -> GameState:
    snapshot = state.model_copy(deep=True)
    # LangGraph interrupt 是一次性执行位置，不是可恢复的剧情分支。rewind 只能回到已提交状态，
    # 否则已消费的 thread_id 会重新显示选择卡，却无法再次恢复同一个暂停回合。
    snapshot.pending_turn = None
    return snapshot


def _state_before_last_assistant_message(state: GameState) -> GameState:
    snapshot = state.model_copy(deep=True)
    for index in range(len(snapshot.chat_history) - 1, -1, -1):
        message = snapshot.chat_history[index]
        if message.kind != "tool_result" and message.role == "assistant":
            del snapshot.chat_history[index]
            break

    for index in range(len(snapshot.timeline) - 1, -1, -1):
        if snapshot.timeline[index].type == "assistant_response":
            del snapshot.timeline[index]
            break
    return snapshot


class TurnNotCommittedError(RuntimeError):
    """失败的重试/重写已有确定结算状态，且原分支没有被改写。"""
    def __init__(self, result: TurnResult):
        super().__init__(result.response or "回合失败，原剧情分支未改变。")
        self.roll_records = [record.model_dump(mode="json") for record in result.roll_records]


async def _execute_turn_and_save(
    game_id: str,
    state: GameState,
    message: str,
    stream_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    expected_version: Optional[str] = None,
    preserve_on_failure: bool = False,
    in_flight_handle: Optional[_InFlightTurnHandle] = None,
    kind: Literal["turn", "resume", "rewrite", "retry"] = "turn",
    target_message_index: Optional[int] = None,
) -> tuple[TurnResult, str]:
    base_message_index = _visible_message_count(state)
    expected_version = state.state_version if expected_version is None else expected_version
    if in_flight_handle is None:
        resolved_kind: Literal["turn", "resume", "rewrite", "retry"] = (
            "resume" if (kind == "turn" and state.pending_turn) else kind
        )
        initial_rolls = state.pending_turn.roll_records if state.pending_turn else []
        in_flight_handle = _reserve_in_flight_turn(
            game_id,
            kind=resolved_kind,
            player_message=message,
            base_state_version=expected_version,
            target_message_index=target_message_index,
            initial_rolls=initial_rolls,
        )

    def combined_stream_event(event: str, data: Dict[str, Any]) -> None:
        in_flight_handle.record_stream_event(event, data)
        if stream_event is not None:
            stream_event(event, data)

    try:
        base_snapshot = _rewind_safe_state(state)

        result, mode = await _execute_turn_request(state, message, stream_event=combined_stream_event)
        if preserve_on_failure and result.turn_status == "failed":
            # 重写/重试尚未产生有效新分支时，前端恢复旧消息，存储也必须保留同一旧分支。
            raise TurnNotCommittedError(result)

        assistant_message_index = base_message_index + 1
        game_storage.save_turn(
            game_id, result.game_state,
            expected_version=expected_version,
            snapshots={
                base_message_index: base_snapshot,
                assistant_message_index: _state_before_last_assistant_message(result.game_state),
            },
            prune_from=base_message_index,
        )
        if result.turn_status == "completed":
            is_milestone = any(
                event.type == "adventure_selected"
                or (event.type == "chapter_recorded" and event.payload.get("status") == "completed")
                for event in result.timeline_append
            )
            is_periodic = (
                result.game_state.turn_number > 0
                and result.game_state.turn_number % 6 == 0
                and result.game_state.campaign.phase in ("exploration", "dialogue", "social", "rest", "downtime")
            )
            if is_milestone or is_periodic:
                _schedule_preparation(result.game_state, milestone=is_milestone)
            has_compaction_milestone = any(
                event.type in {"chapter_recorded", "long_rest_taken", "character_leveled_up"}
                for event in result.timeline_append
            )
            _schedule_compaction(result.game_state, recent_milestone=has_compaction_milestone)
        return result, mode
    finally:
        in_flight_handle.release()


def _schedule_preparation(committed: GameState, *, milestone: bool = True) -> None:
    if not committed.campaign.preparation_enabled:
        return
    schedule = getattr(agent, "schedule_adventure_preparation", None)
    if schedule is not None:
        try:
            schedule(committed, milestone=milestone)
        except TypeError:
            schedule(committed)


def _schedule_compaction(committed: GameState, *, recent_milestone: bool = False) -> None:
    schedule = getattr(agent, "schedule_context_compaction", None)
    if callable(schedule):
        try:
            schedule(committed, recent_milestone=recent_milestone)
        except TypeError:
            schedule(committed)


def classes_payload():
    return {"classes": library.get_all_classes()}


def spells_payload(class_name: str):
    return _add_display_fields(
        {"spells": library.get_spells_by_class(rule_catalog.resolve_spell_library_key(class_name))}
    )


def builder_payload():
    return _add_display_fields(rule_catalog.get_builder_catalog())


def characters_payload():
    summaries = [summary.model_dump(mode="json") for summary in char_storage.list_character_summaries()]
    summaries = [_add_display_fields(summary) for summary in summaries]
    return {
        "characters": summaries,
        "names": [summary["name"] for summary in summaries],
    }


def monsters_payload():
    summaries = [summary.model_dump(mode="json") for summary in monster_storage.list_monster_summaries()]
    summaries = [_add_display_fields(summary) for summary in summaries]
    return {
        "monsters": summaries,
        "names": [summary["name"] for summary in summaries],
    }


def _load_monster_template_for_state(state: GameState, identifier: str) -> Optional[MonsterTemplate]:
    monster = state.monster_templates.get(identifier)
    if monster:
        return monster
    for template in state.monster_templates.values():
        if template.name == identifier:
            return template
    return monster_storage.load_monster(identifier)


def game_monsters_payload(state: GameState):
    standard = [summary.model_dump(mode="json") for summary in monster_storage.list_monster_summaries()]
    game_specific = [monster.to_summary().model_dump(mode="json") for monster in state.monster_templates.values()]
    for summary in standard:
        summary["scope"] = "standard"
    for summary in game_specific:
        summary["scope"] = "game"
    combined = [_add_display_fields(summary) for summary in [*standard, *game_specific]]
    combined.sort(key=lambda item: (item.get("scope") != "standard", item["name"]))
    return {
        "monsters": combined,
        "standard_count": len(standard),
        "game_count": len(game_specific),
        "names": [summary["name"] for summary in combined],
    }


def games_payload():
    summaries = [summary.model_dump(mode="json") for summary in game_storage.list_game_summaries()]
    return {
        "games": summaries,
        "ids": [summary["game_id"] for summary in summaries],
    }


def delete_characters_payload(identifiers: List[str]) -> Dict[str, Any]:
    deleted: List[str] = []
    missing: List[str] = []
    for identifier in dict.fromkeys(item for item in identifiers if item):
        char = char_storage.load_character(identifier)
        if not char:
            missing.append(identifier)
            continue
        if char_storage.delete_character(char.character_id):
            deleted.append(char.character_id)
        else:
            missing.append(identifier)
    return {"status": "deleted", "deleted": deleted, "missing": missing}


def delete_games_payload(game_ids: List[str]) -> Dict[str, Any]:
    normalized_ids = list(dict.fromkeys(item for item in game_ids if item))
    for game_id in normalized_ids:
        _assert_no_in_flight_turn(game_id)
    deleted: List[str] = []
    missing: List[str] = []
    for game_id in normalized_ids:
        state = game_storage.load_game(game_id)
        if not state:
            missing.append(game_id)
            continue
        game_storage.delete_game(game_id)
        deleted.append(state.game_id or game_id)
    return {"status": "deleted", "deleted": deleted, "missing": missing}


def _derive_character_attack_options(character: Character):
    attacks = []
    for raw_item in character.inventory:
        item = rule_catalog.enrich_inventory_item(character, raw_item)
        if item.type != "weapon" or item.quantity <= 0:
            continue
        try:
            profile = rule_catalog._character_weapon_attack_profile(character, item)
        except ValueError:
            profile = {"attack_bonus": item.attack_bonus, "damage_expression": item.damage_expression,
                       "damage_type": item.damage_type}
        attacks.append({"name": item.name, "name_display": library.localize_game_terms(item.name),
                        **profile, "damage_type_display": library.localize_game_terms(profile["damage_type"]),
                        "source": "inventory"})
    return attacks


def _derive_monster_attack_options(monster, actor=None):
    from actor_gear import _MANUFACTURED_WEAPON_KEYWORDS, _NATURAL_OR_SPELL_ATTACK_MARKERS, _base_name_stem
    from item_effects import lookup_item_rules

    attacks = []
    inv_items = list(getattr(actor, "inventory", None) or []) if actor is not None else []
    has_tracked_inventory = actor is not None and bool(inv_items or getattr(actor, "is_companion", False))
    covered_rules = set()
    covered_names = set()
    for itm in inv_items:
        if int(itm.quantity or 0) <= 0 or itm.type != "weapon":
            continue
        if itm.attack_bonus is None or not str(itm.damage_expression or "").strip():
            continue
        attacks.append(
            {
                "name": itm.name,
                "name_display": library.localize_game_terms(itm.name),
                "attack_bonus": int(itm.attack_bonus),
                "damage_expression": str(itm.damage_expression),
                "damage_type": str(itm.damage_type or ""),
                "damage_type_display": library.localize_game_terms(str(itm.damage_type or "")),
                "source": "inventory",
            }
        )
        covered_names.add(itm.name.strip().casefold())
        covered_names.add(_base_name_stem(itm.name).casefold())
        if itm.rules_name:
            covered_rules.add(itm.rules_name.strip().casefold())

    if monster is None:
        return attacks

    for action in monster.actions:
        parsed = _parse_monster_action(action.description)
        if not parsed:
            continue
        aname = str(action.name or "").strip()
        stem = _base_name_stem(aname)
        if stem.casefold() in covered_names or aname.casefold() in covered_names:
            continue
        is_natural_or_spell = any(m in aname for m in _NATURAL_OR_SPELL_ATTACK_MARKERS)
        act_defn = None if is_natural_or_spell else lookup_item_rules(stem)
        act_rules = str((act_defn or {}).get("name") or "").strip().casefold()
        is_manufactured_weapon = (not is_natural_or_spell) and (
            bool(act_defn and act_defn.get("type") == "weapon")
            or any(kw in stem for kw in _MANUFACTURED_WEAPON_KEYWORDS)
        )
        if act_rules and act_rules in covered_rules:
            continue
        # 若该单位已由权威物品栏追踪随身装备（如风味替换成『紫杉长弓』或已被缴械清空武器），不再展示已被替换/卸除的模板制式武器按钮；天生攻击/法术攻击始终保留
        if has_tracked_inventory and is_manufactured_weapon:
            continue
        attacks.append(
            {
                "name": action.name,
                "name_display": library.localize_game_terms(action.name),
                **parsed,
                "damage_type_display": library.localize_game_terms(parsed.get("damage_type", "")),
            }
        )
    return attacks


def _monster_feature_name(entry):
    name = str(entry.name or "").strip()
    if name and not re.fullmatch(r"Entry\s+\d+", name, re.IGNORECASE):
        return name
    description = str(entry.description or "").strip()
    if not description:
        return name or "Feature"
    return description.split(".", 1)[0].strip()[:80] or name or "Feature"


def _action_cost_display(action_cost: str) -> str:
    if action_cost == "bonus_action":
        return library.localize_game_terms("Bonus Action")
    if action_cost == "reaction":
        return library.localize_game_terms("Reaction")
    if action_cost == "free":
        return "自由动作"
    return library.localize_game_terms("Action")


def _derive_character_feature_options(character: Character):
    features = []
    for resource_name, pool in character.resources.items():
        definition = GameLogic.feature_definition_for(resource_name)
        action_cost = definition.get("action_cost", "action")
        resource_cost = int(definition.get("resource_cost") or 0)
        features.append(
            {
                "name": str(definition.get("name") or resource_name),
                "name_display": pool.display_name or library.localize_game_terms(str(definition.get("name") or resource_name)),
                "action_cost": action_cost,
                "action_cost_display": _action_cost_display(action_cost),
                "resource_name": resource_name,
                "resource_cost": resource_cost,
                "resource_current": pool.current_value,
                "resource_max": pool.max_value,
                "resource_recovery": pool.recovery,
                "source": "character_resource",
            }
        )
    return sorted(features, key=lambda item: (item["action_cost"], item["name"]))


def _derive_monster_feature_options(monster: MonsterTemplate):
    features = []
    groups = [
        ("traits", "free"),
        ("actions", "action"),
        ("bonus_actions", "bonus_action"),
        ("reactions", "reaction"),
    ]
    for source, action_cost in groups:
        for entry in getattr(monster, source):
            name = _monster_feature_name(entry)
            features.append(
                {
                    "name": name,
                    "name_display": library.localize_game_terms(name),
                    "action_cost": action_cost,
                    "action_cost_display": _action_cost_display(action_cost),
                    "resource_name": "",
                    "resource_cost": 0,
                    "source": f"monster_{source}",
                }
            )
    return features


def _add_display_fields(value):
    if isinstance(value, list):
        return [_add_display_fields(item) for item in value]
    if not isinstance(value, dict):
        return value

    if (
        isinstance(value.get("character_id"), str)
        and isinstance(value.get("class_name"), str)
        and isinstance(value.get("stats"), dict)
    ):
        try:
            from species_rules import compute_species_profile

            char_preview = Character.model_validate(value)
            sp_prof = compute_species_profile(char_preview, library=library)
            merged_res = dict(value.get("resources") or {})
            for rk, rspec in sp_prof["species_resources"].items():
                merged_res.setdefault(rk, dict(rspec))
            value = {
                **value,
                "species": sp_prof["canonical_species"],
                "species_display": sp_prof["species_display"],
                "subspecies_display": sp_prof["subspecies_display"],
                "species_traits": sp_prof["species_traits"],
                "darkvision_feet": sp_prof["darkvision_feet"],
                "damage_resistances": sp_prof["damage_resistances"],
                "damage_resistances_display": sp_prof["damage_resistances_display"],
                "pending_species_choices": sp_prof["pending_species_choices"],
                "missing_species_choice_prompts": sp_prof["missing_choice_prompts"],
                "resources": merged_res,
            }
        except Exception:
            pass

    if isinstance(value.get("resources"), dict):
        from resource_rule_text import project_resources
        owner = value.get("class_name") or value.get("name") or ""
        value = {**value, "resources": project_resources(value["resources"], owner, value.get("level", 1), value.get("subclass_id", ""))}

    owner_class = str(value.get("class_name") or "")
    for feat_list_key in ("class_features", "new_features", "all_features", "features"):
        raw_feat_list = value.get(feat_list_key)
        if (
            isinstance(raw_feat_list, list)
            and raw_feat_list
            and all(isinstance(item, dict) and "level" in item and "name" in item for item in raw_feat_list)
        ):
            from level_creation import enrich_feature_entries
            value = {**value, feat_list_key: enrich_feature_entries(raw_feat_list, library, class_name=owner_class)}

    localized = {key: _add_display_fields(item) for key, item in value.items()}
    display_keys = {
        "name",
        "label",
        "description",
        "rules_text",
        "notes",
        "title",
        "summary",
        "tone",
        "difficulty",
        "opening_scene",
        "type",
        "damage_type",
        "creature_type",
        "alignment",
        "source",
        "recovery",
        "origin_feat",
        "class_name",
        "subclass_spell_variant",
        "background_name",
        "species",
        "school",
    }
    from library import strip_bilingual_english

    for key in display_keys:
        raw = value.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        existing_display = localized.get(f"{key}_display")
        if isinstance(existing_display, str) and existing_display.strip() and existing_display != raw:
            cleaned_existing = strip_bilingual_english(existing_display)
            localized[f"{key}_display"] = cleaned_existing
            continue
        # 法术名称是整体标识，缺少中文译名时保留完整英文，避免“See 隐形术”式拼接。
        spell = library.get_spell_details(raw) if key == "name" and ("school" in value or "nameEN" in value) else {}
        display = spell.get("name", raw) if spell else library.localize_game_terms(raw)
        if display != raw:
            localized[f"{key}_display"] = display
    for key in ("properties", "tags", "traits", "status_effects", "cantrips", "prepared", "feats", "expertise_skills", "spell_variants"):
        raw_values = value.get(key)
        if not isinstance(raw_values, list):
            continue
        display_values = [library.localize_game_terms(str(item)) for item in raw_values]
        if display_values != raw_values:
            localized[f"{key}_display"] = display_values
    return localized


def _build_spell_options(character: Character):
    options = []

    for spell_name in character.spells.cantrips:
        details = library.get_spell_details(spell_name) or {}
        display_name = details.get("name") or spell_name
        options.append(
            {
                "name": display_name,
                "nameEN": details.get("nameEN", ""),
                "level": int(details.get("level", 0)),
                "school": details.get("school", ""),
                "requires_slot": False,
                "available": True,
                "available_slot_levels": [],
            }
        )

    for spell_name in character.spells.prepared:
        details = library.get_spell_details(spell_name) or {}
        display_name = details.get("name") or spell_name
        spell_level = int(details.get("level", 0))
        available_slot_levels = [
            int(level)
            for level, slot in character.spells.slots.items()
            if int(level) >= spell_level and slot.total - slot.used > 0
        ]
        options.append(
            {
                "name": display_name,
                "nameEN": details.get("nameEN", ""),
                "level": spell_level,
                "school": details.get("school", ""),
                "requires_slot": spell_level > 0,
                "available": spell_level == 0 or bool(available_slot_levels),
                "available_slot_levels": available_slot_levels,
            }
        )

    for option in options:
        details = library.get_spell_details(option["name"]) or {}
        # 说明属于只读展示投影，复用同一法术目录；不把描述写进角色的权威法术列表。
        option.update({
            "description": details.get("desc") or details.get("description") or "",
            "higher_levels": details.get("higherLevels") or details.get("higher_levels") or "",
            "casting_time": details.get("castingTime") or details.get("casting_time") or "",
            "range": details.get("range") or "",
            "duration": details.get("duration") or "",
            "components": details.get("components") or "",
            "concentration": bool(details.get("concentration")),
            "ritual": bool(details.get("ritual")),
        })
        option["action_cost"] = rule_catalog.spell_action_cost(details)
        try:
            profile = rule_catalog.get_spell_attack_profile(character, option["name"], option["level"])
            option["requires_attack_target"] = bool(profile)
            option["requires_effect_target"] = bool((rule_for(details) or {}).get("target_base", 0))
            option["damage_types"] = profile["damage_types"] if profile else []
            option["damage_type_labels"] = {kind: library.localize_game_terms(kind) for kind in option["damage_types"]}
        except ValueError as exc:
            option["available"] = False
            option["resolution_error"] = str(exc)
    return _add_display_fields(sorted(options, key=lambda item: (item["level"], item["name"])))


def _build_item_options(character: Character):
    from item_effects import effect_display
    options = []
    for raw_item in character.inventory:
        if int(raw_item.quantity or 0) <= 0:
            continue
        item = rule_catalog.enrich_inventory_item(character, raw_item)
        catalog_item = get_shop_item_by_name(item.rules_name or item.name) or {}
        description = str(catalog_item.get("description") or catalog_item.get("desc") or "").strip()
        notes = str(item.notes or catalog_item.get("notes") or "").strip()
        effects = effect_display(item, library=library)
        # 旧库存只读补全；保留拾取备注，不在GET中触发装备或使用效果。
        options.append({**item.model_dump(mode="json"), **effects,
            "description": "\n\n".join(dict.fromkeys(text for text in (description, effects["effect_description"], notes) if text)),
        })
    return _add_display_fields(options)


_CHINESE_DAMAGE_TYPES = {
    "钝击": "bludgeoning",
    "穿刺": "piercing",
    "挥砍": "slashing",
    "火焰": "fire",
    "寒冷": "cold",
    "闪电": "lightning",
    "雷鸣": "thunder",
    "强酸": "acid",
    "酸": "acid",
    "毒素": "poison",
    "毒性": "poison",
    "黯蚀": "necrotic",
    "坏死": "necrotic",
    "光耀": "radiant",
    "力场": "force",
    "心灵": "psychic",
    "精神": "psychic",
}


def _parse_monster_action(text: str):
    normalized = re.sub(r"\s+", " ", text.strip())
    if not normalized:
        return None

    attack_bonus = None
    damage_expression = ""
    damage_type = ""

    match_bonus = re.search(r"([+-]\d+)\s*to hit", normalized, re.IGNORECASE)
    if not match_bonus:
        match_bonus = re.search(
            r"(?:攻击检定|武器攻击|法术攻击|近战或远程攻击|近战攻击|远程攻击)[^。；;]*?([+-]\d+)",
            normalized,
        )
    if not match_bonus:
        match_bonus = re.search(r"命中\s*([+-]\d+)", normalized)
    if match_bonus:
        attack_bonus = int(match_bonus.group(1))

    match_damage = re.search(r"(\d+d\d+(?:[+-]\d+)?)", normalized, re.IGNORECASE)
    if match_damage:
        damage_expression = match_damage.group(1)

    match_type = re.search(r"(slashing|piercing|bludgeoning|fire|cold|lightning|thunder|acid|poison|necrotic|radiant|force|psychic)", normalized, re.IGNORECASE)
    if match_type:
        damage_type = match_type.group(1).lower()
    else:
        chinese_types = "|".join(re.escape(item) for item in sorted(_CHINESE_DAMAGE_TYPES, key=len, reverse=True))
        match_chinese_type = re.search(rf"({chinese_types})\s*伤害", normalized)
        if match_chinese_type:
            damage_type = _CHINESE_DAMAGE_TYPES[match_chinese_type.group(1)]

    if attack_bonus is None or not damage_expression:
        return None

    return {
        "attack_bonus": attack_bonus,
        "damage_expression": damage_expression,
        "damage_type": damage_type,
        "source": "monster_action",
    }


def action_options_payload(state: GameState):
    from adventure_service import ensure_selected_module_templates

    ensure_selected_module_templates(state)
    # The frontend consumes a normalized action menu instead of raw character JSON.
    actors = []
    current_combatant = state.encounter.get_current_combatant() if state.encounter and state.encounter.active else None
    current_actor_ref = (
        current_combatant.linked_character_id
        if current_combatant and current_combatant.linked_character_id
        else current_combatant.combatant_id
        if current_combatant
        else None
    )
    for character in state.characters.values():
        from species_rules import compute_species_profile

        sp_prof = compute_species_profile(character, library=library)
        is_current_actor = bool(current_combatant and current_combatant.linked_character_id == character.character_id)
        linked_combatant = GameLogic(state).get_combatant(character.character_id)
        reaction_used = bool(state.encounter and linked_combatant and state.encounter.reactions_used.get(linked_combatant.combatant_id))
        raw_res_map = {
            name: {
                "current_value": pool.current_value,
                "max_value": pool.max_value,
                "recovery": pool.recovery,
                "description": pool.description,
                "display_name": pool.display_name,
                "short_rest_recovery": pool.short_rest_recovery,
                **resource_tooltip_fields(character.class_name, name, character.level, character.subclass_id),
            }
            for name, pool in character.resources.items()
        }
        for sp_rk, sp_rspec in sp_prof["species_resources"].items():
            raw_res_map.setdefault(sp_rk, dict(sp_rspec))
        actors.append(
            {
                "ref": character.character_id,
                "name": character.name,
                "type": "character",
                "species": sp_prof["canonical_species"],
                "species_display": sp_prof["species_display"],
                "subspecies_display": sp_prof["subspecies_display"],
                "species_traits": sp_prof["species_traits"],
                "darkvision_feet": sp_prof["darkvision_feet"],
                "damage_resistances": sp_prof["damage_resistances"],
                "damage_resistances_display": sp_prof["damage_resistances_display"],
                "pending_species_choices": sp_prof["pending_species_choices"],
                "missing_species_choice_prompts": sp_prof["missing_choice_prompts"],
                "is_primary": character.character_id == state.get_primary_character_id(),
                "combat_controller": "player" if state.is_player_controlled(character.character_id) else "dm",
                "side": "party",
                "is_current_actor": is_current_actor,
                "can_act": character.hp_current > 0 and character.defeat_state == "active" and not GameLogic.is_incapacitated(character),
                "reaction_available": not reaction_used,
                "defeat_state": character.defeat_state,
                "defeat_state_display": library.localize_game_terms(character.defeat_state.title()),
                "starter_option_id": character.starter_option_id,
                "hit_die_size": character.hit_die_size,
                "hit_dice_remaining": character.hit_dice_remaining,
                "exhaustion_level": character.exhaustion_level,
                "inspiration": character.inspiration,
                "pending_level_ups": character.pending_level_ups,
                "pending_level_up_reasons": list(character.pending_level_up_reasons or []),
                "feats": list(character.feats or []),
                "feats_display": [library.localize_game_terms(f) for f in (character.feats or [])],
                "expertise_skills": list(character.expertise_skills or []),
                "death_save_successes": character.death_save_successes,
                "death_save_failures": character.death_save_failures,
                "is_stable": character.is_stable,
                "spells": {
                    "cantrips": library.normalize_spell_names(character.spells.cantrips),
                    "prepared": library.normalize_spell_names(character.spells.prepared),
                    "options": _build_spell_options(character),
                    "slots": {
                        level: {"total": slot.total, "used": slot.used}
                        for level, slot in character.spells.slots.items()
                    },
                },
                "items": _build_item_options(character),
                "skills": sorted(k for k, v in character.skill_proficiencies.items() if int(v or 0) > 0),
                "saves": sorted(k for k, v in character.save_proficiencies.items() if v),
                "class_features": _add_display_fields(
                    {
                        "class_name": character.class_name,
                        "class_features": character.class_features,
                    }
                ).get("class_features", []),
                "resources": _add_display_fields(raw_res_map),
                "attacks": _derive_character_attack_options(character),
                "features": _derive_character_feature_options(character),
            }
        )

    if state.encounter:
        from actor_gear import qualitative_health_status

        for combatant_id in state.encounter.initiative_order:
            combatant = state.encounter.combatants.get(combatant_id)
            if not combatant:
                continue
            if combatant.linked_character_id:
                continue
            scene_companion = state.scene_actors.get(combatant.combatant_id)
            is_comp = bool(combatant.is_companion or (scene_companion and scene_companion.is_companion))
            comp_role = combatant.companion_role or (scene_companion.companion_role if scene_companion else "")
            concealed = bool(combatant.conceal_companion_stats or (scene_companion and scene_companion.conceal_companion_stats))
            hide_details = (not is_comp) or concealed
            h_band, h_label = qualitative_health_status(combatant.hp_current, combatant.hp_max, combatant.defeat_state)
            reaction_used = bool(state.encounter and state.encounter.reactions_used.get(combatant.combatant_id))
            inv_source = combatant if combatant.inventory else (scene_companion if (scene_companion and scene_companion.inventory) else combatant)
            actors.append(
                {
                    "ref": combatant.combatant_id,
                    "name": combatant.name,
                    "type": "combatant",
                    "side": combatant.side,
                    "is_companion": is_comp,
                    "companion_role": comp_role,
                    "conceal_companion_stats": concealed,
                    "combat_controller": ("player" if state.is_player_controlled(combatant.combatant_id) else "dm") if is_comp else "dm",
                    "is_current_actor": bool(current_combatant and current_combatant.combatant_id == combatant.combatant_id),
                    "can_act": combatant.hp_current > 0 and combatant.defeat_state == "active" and not GameLogic.is_incapacitated(combatant),
                    "reaction_available": not reaction_used,
                    "hp_current": None if hide_details else combatant.hp_current,
                    "hp_max": None if hide_details else combatant.hp_max,
                    "temp_hp": 0 if hide_details else combatant.temp_hp,
                    "ac": None if hide_details else combatant.ac,
                    "initiative_bonus": None if hide_details else combatant.initiative_bonus,
                    "creature_type": ("humanoid" if is_comp else "") if hide_details else combatant.creature_type,
                    "stats": None if hide_details else combatant.stats.model_dump(mode="json"),
                    "status_effects": list(combatant.status_effects),
                    "defeat_state": combatant.defeat_state,
                    "defeat_state_display": library.localize_game_terms(combatant.defeat_state.title()),
                    "health_band": h_band,
                    "health_status": h_label,
                    "initiative": combatant.initiative,
                    "monster_template_id": None if hide_details else combatant.monster_template_id,
                    "challenge_rating": "",
                    "traits": [],
                    "action_entries": [],
                    "items": [] if hide_details else _build_item_options(inv_source),
                    "skills": [] if hide_details else sorted(combatant.skills.keys()),
                    "saves": [] if hide_details else sorted(combatant.saving_throws.keys()),
                    "attacks": [],
                    "features": [],
                }
            )

            if not hide_details:
                monster = _load_monster_template_for_state(state, combatant.monster_template_id) if combatant.monster_template_id else None
                if monster:
                    actors[-1]["challenge_rating"] = monster.challenge_rating
                    actors[-1]["traits"] = [t.model_dump(mode="json") for t in monster.traits]
                    actors[-1]["action_entries"] = [a.model_dump(mode="json") for a in monster.actions]
                    actors[-1]["features"] = _derive_monster_feature_options(monster)
                actors[-1]["attacks"] = _derive_monster_attack_options(monster, actor=inv_source)

    for actor in actors:
        actor["status_entries"] = combat_status_entries(state, actor["ref"])
    known_refs = {entry["ref"] for entry in actors}
    from actor_gear import qualitative_health_status as _scene_health_status

    for value in state.scene_actors.values():
        if value.combatant_id not in known_refs:
            is_comp = bool(value.is_companion)
            concealed = bool(value.conceal_companion_stats)
            hide_details = (not is_comp) or concealed
            h_band, h_label = _scene_health_status(value.hp_current, value.hp_max, value.defeat_state)
            entry = {
                "ref": value.combatant_id,
                "name": value.name,
                "type": "npc",
                "side": value.side,
                "scene_actor": True,
                "is_companion": is_comp,
                "companion_role": value.companion_role,
                "conceal_companion_stats": concealed,
                "combat_controller": ("player" if state.is_player_controlled(value.combatant_id) else "dm") if is_comp else "dm",
                "is_current_actor": False,
                "can_act": value.hp_current > 0 and value.defeat_state == "active" and not GameLogic.is_incapacitated(value),
                "hp_current": None if hide_details else value.hp_current,
                "hp_max": None if hide_details else value.hp_max,
                "temp_hp": 0 if hide_details else value.temp_hp,
                "ac": None if hide_details else value.ac,
                "initiative_bonus": None if hide_details else value.initiative_bonus,
                "creature_type": ("humanoid" if is_comp else "") if hide_details else value.creature_type,
                "stats": None if hide_details else value.stats.model_dump(mode="json"),
                "status_effects": list(value.status_effects),
                "defeat_state": value.defeat_state,
                "defeat_state_display": library.localize_game_terms(value.defeat_state.title()),
                "health_band": h_band,
                "health_status": h_label,
                "monster_template_id": None if hide_details else value.monster_template_id,
                "challenge_rating": "",
                "traits": [],
                "action_entries": [],
                "status_entries": combat_status_entries(state, value.combatant_id),
                "attacks": [],
                "items": [] if hide_details else _build_item_options(value),
                "features": [],
                "spells": {"cantrips": [], "prepared": [], "slots": {}, "options": []},
                "skills": [] if hide_details else list(value.skills),
                "saves": [] if hide_details else list(value.saving_throws),
            }
            if not hide_details:
                monster = _load_monster_template_for_state(state, value.monster_template_id) if value.monster_template_id else None
                if monster:
                    entry["challenge_rating"] = monster.challenge_rating
                    entry["traits"] = [t.model_dump(mode="json") for t in monster.traits]
                    entry["action_entries"] = [a.model_dump(mode="json") for a in monster.actions]
                    entry["features"] = _derive_monster_feature_options(monster)
                entry["attacks"] = _derive_monster_attack_options(monster, actor=value)
            actors.append(entry)
    in_flight = _get_in_flight_turn_snapshot(state.game_id) if state.game_id else None
    if in_flight is not None and state.state_version != in_flight.base_state_version:
        in_flight = None
    local_actions_blocked_reason = (
        IN_FLIGHT_TURN_CONFLICT_MESSAGE
        if in_flight is not None
        else (PENDING_TURN_ACTION_MESSAGE if state.pending_turn else "")
    )
    return {
        "phase": state.campaign.phase,
        "state_version": state.state_version,
        "local_actions_allowed": state.pending_turn is None and in_flight is None,
        "local_actions_block_reason": local_actions_blocked_reason,
        "encounter": {
            "active": bool(state.encounter and state.encounter.active),
            "round_number": state.encounter.round_number if state.encounter else 0,
            "current_combatant_id": current_combatant.combatant_id if current_combatant else None,
            "current_actor_ref": current_actor_ref,
            "current_actor_name": current_combatant.name if current_combatant else "",
            "current_actor_side": current_combatant.side if current_combatant else "",
        },
        "actors": actors,
    }


def ensure_adventure_generation_option(state: GameState | PlayerGameSnapshot) -> bool:
    if state.campaign.phase != "adventure_selection" or state.campaign.selected_adventure_id:
        return False

    current_ids = [hook.adventure_id for hook in state.campaign.available_adventures]
    state.campaign.available_adventures = ensure_ai_generated_adventure_option(
        state.campaign.available_adventures
    )
    next_ids = [hook.adventure_id for hook in state.campaign.available_adventures]
    return next_ids != current_ids


def _roll_missing_initiative(logic, encounter):
    for combatant_id in encounter.initiative_order:
        combatant = encounter.combatants.get(combatant_id)
        if combatant and combatant.initiative is None:
            logic.roll_initiative(combatant.combatant_id)


def _normalize_reply_length_settings(min_chars: int = 0, max_chars: int = 0) -> tuple[int, int]:
    min_value = max(0, min(int(min_chars or 0), 3000))
    max_value = max(0, min(int(max_chars or 0), 4000))
    if min_value and max_value and min_value > max_value:
        raise ValueError("最小字数不能大于最大字数")
    return min_value, max_value


@app.get("/api/v1/health")
async def health_check():
    return health_payload()


@app.get("/api/v1/health/llm")
async def llm_health_check():
    return agent.probe_llm()


@app.get("/api/v1/llm/config")
async def get_llm_config():
    return agent.llm_runtime_payload()


@app.post("/api/v1/llm/config")
async def update_llm_config(req: LLMConfigUpdateRequest):
    try:
        payload = agent.upsert_llm_profile(
            profile_id=req.profile_id,
            profile_label=req.profile_label,
            provider=req.provider,
            model_name=req.model_name,
            reasoning_effort=req.reasoning_effort,
            base_url=req.base_url,
            api_key=req.api_key,
            cli_command=req.cli_command,
            cli_timeout_s=req.cli_timeout_s,
            activate=req.activate,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"更新模型配置失败：{exc}") from exc
    return {"status": "updated", "llm": payload}


@app.post("/api/v1/llm/config/select")
async def select_llm_config(req: LLMProfileSelectRequest):
    try:
        payload = agent.select_llm_profile(req.profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"切换模型配置失败：{exc}") from exc
    return {"status": "selected", "llm": payload}


def _delete_llm_profile_payload(profile_id: str) -> Dict[str, Any]:
    try:
        payload = agent.delete_llm_profile(profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"删除模型档案失败：{exc}") from exc
    return {"status": "deleted", "deleted_profile_id": profile_id, "llm": payload}


@app.post("/api/v1/llm/config/delete")
async def delete_llm_config(req: LLMProfileSelectRequest):
    return _delete_llm_profile_payload(req.profile_id)


@app.delete("/api/v1/llm/profiles/{profile_id}")
async def delete_llm_profile_by_id(profile_id: str):
    return _delete_llm_profile_payload(profile_id)


@app.post("/api/v1/llm/profiles/{profile_id}/delete")
async def delete_llm_profile_post(profile_id: str):
    return _delete_llm_profile_payload(profile_id)


@app.get("/api/v1/config")
async def get_config():
    return {
        "rag_enabled": agent.rag_engine.is_ready(),
        "rag_status": agent.rag_engine.status_payload(),
        "chat_backend": agent.backend_name,
        "checkpoint_backend": agent.checkpoint_backend,
        "checkpoint_db_path": agent.checkpoint_db_path,
        "checkpoint_warning": agent.checkpoint_warning,
        "model_provider": agent.model_provider,
        "llm": agent.llm_runtime_payload(),
    }


@app.get("/api/v1/library/classes")
async def get_classes():
    return classes_payload()


@app.get("/api/v1/library/spells/{class_name}")
async def get_spells(class_name: str):
    return spells_payload(class_name)


class CharacterCreationOptionsRequest(BaseModel):
    class_name: str
    species: str = "Human"
    origin_feat: str = ""
    species_choices: Dict[str, Any] = Field(default_factory=dict)
    level: int = Field(default=1, ge=1, le=20, strict=True)
    subclass_id: str = ""
    subclass_spell_variant: str = ""
    bonus_spells: List[str] = Field(default_factory=list)
    stats: Dict[str, int] = Field(default_factory=dict)
    ability_increases: Dict[str, List[str]] = Field(default_factory=dict)
    mystic_arcanum: Dict[str, str] = Field(default_factory=dict)


@app.post("/api/v1/rules/character-creation-options")
async def get_character_creation_options(req: CharacterCreationOptionsRequest):
    from level_creation import options
    try:
        draft = Character(name="构筑预览", **req.model_dump())
        return _add_display_fields(options(rule_catalog, draft))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/rules/character-builder")
async def get_character_builder_rules():
    return builder_payload()


@app.post("/api/v1/rules/ability-scores")
async def generate_ability_scores(req: AbilityScoreRequest):
    try:
        return ability_score_service.generate(req.method, req.scores or None)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/rag/search")
async def search_rules(req: RuleLookupRequest):
    snippets = library.localize_rag_snippets(agent.rag_engine.search(req.query, n_results=req.n_results))
    return {
        "query": req.query,
        "rag_enabled": agent.rag_engine.is_ready(),
        "rag_status": agent.rag_engine.status_payload(),
        "result_count": len(snippets),
        "snippets": snippets,
    }


@app.get("/api/v1/rag/status")
async def get_rag_status():
    agent.rag_engine.refresh()
    return agent.rag_engine.status_payload()


@app.get("/api/v1/characters")
async def list_characters():
    return characters_payload()


@app.post("/api/v1/characters")
async def create_character(request: Request, char: Character):
    raw_payload: Any = None
    try:
        raw_payload = await request.json()
    except Exception:
        raw_payload = None
    explicit_id = (
        str(raw_payload.get("character_id") or "").strip()
        if isinstance(raw_payload, dict)
        else ""
    )
    has_existing = getattr(char_storage, "has_character", lambda _cid: False)
    allocate_id = getattr(char_storage, "allocate_character_id", None)
    if not explicit_id or has_existing(char.character_id):
        from models import random_id
        char.character_id = allocate_id() if callable(allocate_id) else random_id("char")
    try:
        char = rule_catalog.apply_builder_defaults(char)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    errors = rule_catalog.validate_character(char, for_creation=True)
    if errors:
        raise HTTPException(status_code=400, detail={"message": "Character validation failed", "errors": errors})
    char_storage.save_character(char)
    return {"status": "saved", "character": char.to_summary().model_dump(mode="json")}


@app.post("/api/v1/characters/batch-delete")
async def batch_delete_characters(req: BatchDeleteRequest):
    return delete_characters_payload(req.ids)


@app.get("/api/v1/characters/{identifier}")
async def get_character(identifier: str):
    char = char_storage.load_character(identifier)
    if not char:
        raise HTTPException(status_code=404, detail="Character not found")
    payload = _add_display_fields(char.model_dump(mode="json"))
    payload["spells"] = {**payload.get("spells", {}), "options": _build_spell_options(char)}
    payload["inventory"] = _build_item_options(char)
    return payload


@app.patch("/api/v1/characters/{identifier}/persona")
@app.post("/api/v1/characters/{identifier}/persona")
async def update_character_persona(identifier: str, req: CharacterPersonaUpdateRequest):
    char = char_storage.load_character(identifier)
    if not char:
        raise HTTPException(status_code=404, detail="Character not found")
    if req.gender is not None:
        char.gender = " ".join(str(req.gender).split()).strip()[:24]
    if req.appearance is not None:
        char.appearance = str(req.appearance).strip()[:1000]
    if req.personality is not None:
        char.personality = str(req.personality).strip()[:1000]
    if req.backstory is not None:
        char.backstory = str(req.backstory).strip()[:2000]
    char_storage.save_character(char)
    payload = _add_display_fields(char.model_dump(mode="json"))
    payload["spells"] = {**payload.get("spells", {}), "options": _build_spell_options(char)}
    payload["inventory"] = _build_item_options(char)
    return {"status": "updated", "character": payload, "summary": char.to_summary().model_dump(mode="json")}


@app.post("/api/v1/characters/{identifier}/delete")
async def post_delete_character(identifier: str):
    payload = delete_characters_payload([identifier])
    if not payload["deleted"]:
        raise HTTPException(status_code=404, detail="Character not found")
    return {"status": "deleted", "character_id": payload["deleted"][0]}


@app.delete("/api/v1/characters/{identifier}")
async def delete_character(identifier: str):
    payload = delete_characters_payload([identifier])
    if not payload["deleted"]:
        raise HTTPException(status_code=404, detail="Character not found")
    return {"status": "deleted", "character_id": payload["deleted"][0]}


@app.get("/api/v1/monsters")
async def list_monsters():
    return monsters_payload()


@app.post("/api/v1/monsters")
async def create_monster(monster: MonsterTemplate):
    raise HTTPException(
        status_code=405,
        detail="Standard monster templates are read-only. Save game-specific monsters in the game state.",
    )


@app.get("/api/v1/monsters/{identifier}")
async def get_monster(identifier: str):
    monster = monster_storage.load_monster(identifier)
    if not monster:
        raise HTTPException(status_code=404, detail="Monster not found")
    return monster


@app.get("/api/v1/games")
async def list_games():
    return games_payload()


@app.post("/api/v1/games")
async def create_game(req: CreateGameRequest):
    if game_storage.load_game(req.game_id):
        raise HTTPException(status_code=400, detail="Game ID already exists")

    requested_refs = list(dict.fromkeys(req.character_ids + req.character_names))
    characters = []
    missing = []

    for ref in requested_refs:
        character = char_storage.load_character(ref)
        if character:
            characters.append(character)
        else:
            missing.append(ref)

    if missing:
        raise HTTPException(
            status_code=404,
            detail={"message": "Some characters were not found", "missing": missing},
        )

    new_state = agent.create_new_game(characters, game_id=req.game_id, title=req.title or req.game_id)
    new_state.campaign.available_adventures = generate_initial_adventures(characters)
    new_state.campaign.phase = "adventure_selection" if characters else "party_creation"
    game_storage.save_game(req.game_id, new_state)
    return {
        "status": "created",
        "game": new_state.to_summary().model_dump(mode="json"),
        "game_state": new_state,
        "action_options": action_options_payload(new_state),
    }


@app.post("/api/v1/games/batch-delete")
async def batch_delete_games(req: BatchDeleteRequest):
    return delete_games_payload(req.ids)


@app.get("/api/v1/games/{game_id}")
async def get_game_state(game_id: str) -> PlayerGameSnapshot:
    # 先读取内存进行中回合，再读取磁盘存档；若存档版本已越过进行中基线，说明刚完成落盘，直接以新存档为准。
    in_flight = _get_in_flight_turn_snapshot(game_id)
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    if in_flight is not None and state.state_version != in_flight.base_state_version:
        in_flight = None
    snapshot = PlayerGameSnapshot.model_validate(player_payload(state.model_dump(mode="json")))
    snapshot.in_flight_turn = in_flight
    if not snapshot.pending_turn and in_flight is None:
        # 旧建局存档的 AI 候选项是界面入口。打开页面只补公开快照，避免 GET 改变存档版本。
        ensure_adventure_generation_option(snapshot)
    return snapshot


@app.post("/api/v1/games/{game_id}/delete")
async def post_delete_game(game_id: str):
    payload = delete_games_payload([game_id])
    if not payload["deleted"]:
        raise HTTPException(status_code=404, detail="Game not found")
    return {"status": "deleted", "game_id": payload["deleted"][0]}


@app.delete("/api/v1/games/{game_id}")
async def delete_game(game_id: str):
    payload = delete_games_payload([game_id])
    if not payload["deleted"]:
        raise HTTPException(status_code=404, detail="Game not found")
    return {"status": "deleted", "game_id": payload["deleted"][0]}


@app.get("/api/v1/games/{game_id}/monsters")
async def list_game_monsters(game_id: str):
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    return game_monsters_payload(state)


@app.get("/api/v1/games/{game_id}/monsters/{identifier}")
async def get_game_monster(game_id: str, identifier: str):
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    monster = _load_monster_template_for_state(state, identifier)
    if not monster:
        raise HTTPException(status_code=404, detail="Monster not found")
    return monster


@app.get("/api/v1/games/{game_id}/action-options")
async def get_game_action_options(game_id: str):
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    return action_options_payload(state)


@app.put("/api/v1/games/{game_id}/characters/{character_id}/combat-control")
async def update_combat_control(game_id: str, character_id: str, req: CombatControlRequest):
    state = _load_mutable_game_or_404(game_id)
    is_party_member = character_id in state.characters
    companion_actor = state.scene_actors.get(character_id)
    is_active_companion = bool(companion_actor and companion_actor.is_companion)
    if not is_party_member and not is_active_companion:
        raise HTTPException(status_code=404, detail="队员或同行盟友不存在。")
    if character_id == state.get_primary_character_id() and req.controller != "player":
        raise HTTPException(status_code=400, detail="主控角色由玩家控制。")
    if req.state_version != state.state_version:
        raise HTTPException(status_code=409, detail="游戏状态已变化，请刷新后重试。")
    # 控制偏好不重置行动资源，也不跳过当前回合；后续对话按新的控制权推进。
    state.combat_controllers[character_id] = req.controller
    game_storage.save_game(game_id, state)
    return {"game_state": state, "action_options": action_options_payload(state)}


@app.post("/api/v1/games/{game_id}/characters/{character_id}/level-up-options")
async def preview_character_level_up(
    game_id: str,
    character_id: str,
    req: Optional[LevelUpPreviewRequest] = None,
):
    from level_up_engine import build_level_up_preview

    state = _load_game_or_404(game_id)
    character = state.characters.get(character_id)
    if not character:
        raise HTTPException(status_code=404, detail="角色不存在。")
    payload_req = req or LevelUpPreviewRequest()
    try:
        preview = build_level_up_preview(
            rule_catalog,
            character,
            subclass_id=payload_req.subclass_id,
            subclass_spell_variant=payload_req.subclass_spell_variant,
            advancement_mode=payload_req.advancement_mode,
            ability_increases=payload_req.ability_increases,
            feat_id=payload_req.feat_id,
            feat_ability=payload_req.feat_ability,
            expertise_skills=payload_req.expertise_skills,
            bonus_spells=payload_req.bonus_spells,
            mystic_arcanum=payload_req.mystic_arcanum,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _add_display_fields(preview)


@app.post("/api/v1/games/{game_id}/characters/{character_id}/level-up")
async def commit_character_level_up(
    game_id: str,
    character_id: str,
    req: LevelUpCommitRequest,
):
    from level_up_engine import apply_character_level_up

    state = _load_mutable_game_or_404(game_id)
    character = state.characters.get(character_id)
    if not character:
        raise HTTPException(status_code=404, detail="角色不存在。")
    if state.encounter and state.encounter.active:
        raise HTTPException(status_code=400, detail="战斗进行中无法升级，请待脱离战斗后再完成角色升级。")
    if int(character.pending_level_ups or 0) <= 0:
        raise HTTPException(status_code=400, detail="当前尚未达成升级里程碑；需在完成章节或关键剧情目标后由主持人授予升级资格。")
    if req.state_version and req.state_version != state.state_version:
        raise HTTPException(status_code=409, detail="游戏状态已变化，请刷新后重试。")

    try:
        with capture_rolls() as capture:
            result = apply_character_level_up(
                rule_catalog,
                state,
                character,
                hp_method=req.hp_method,
                subclass_id=req.subclass_id,
                subclass_spell_variant=req.subclass_spell_variant,
                advancement_mode=req.advancement_mode,
                ability_increases=req.ability_increases,
                feat_id=req.feat_id,
                feat_ability=req.feat_ability,
                expertise_skills=req.expertise_skills,
                cantrips=req.cantrips,
                prepared_spells=req.prepared_spells,
                bonus_spells=req.bonus_spells,
                mystic_arcanum=req.mystic_arcanum,
                strict_choices=True,
                consume_pending_token=True,
                reason=req.reason,
            )
            settled_rolls = settle_rolls(capture.records, "completed")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = SessionEvent(
        type="character_leveled_up",
        summary=result["summary"],
        content=req.reason,
        payload=result,
    )
    tool_result = ToolResult(
        tool_name="character.level_up",
        summary=result["summary"],
        payload=result,
    )
    state.timeline.append(event)
    state.latest_tool_results.append(tool_result)
    state.chat_history.append(
        ChatMessage(
            role="system",
            content=result["summary"],
            kind="tool_result",
            roll_records=settled_rolls,
            roll_records_recorded=bool(settled_rolls),
        )
    )
    game_storage.save_game(game_id, state)
    return {
        "status": "leveled_up",
        "summary": result["summary"],
        "level_up": result,
        "roll_records": [record.model_dump(mode="json") for record in settled_rolls],
        "game_state": state,
        "action_options": action_options_payload(state),
    }


class SpeciesChoicesRequest(BaseModel):
    species_choices: Dict[str, Any] = Field(default_factory=dict)
    state_version: Optional[int] = None


def _build_species_options_payload(character: Character) -> Dict[str, Any]:
    from species_rules import (
        ALL_18_SKILLS,
        ORIGIN_FEAT_ZH,
        REPEATABLE_ORIGIN_FEATS,
        SKILL_ZH,
        canonical_species_name,
        compute_species_profile,
        species_builder_option_schemas,
    )

    sp = canonical_species_name(character.species or character.race)
    schema = species_builder_option_schemas().get(sp, {"requires_choices": False, "fields": []})
    bg_feat_low = str(character.origin_feat or "").strip().casefold()
    origin_feats = [
        {
            "id": f["name"],
            "name": f["name"],
            "name_display": ORIGIN_FEAT_ZH.get(f["name"], library.localize_game_terms(f["name"])),
            "already_from_background": f["name"].casefold() == bg_feat_low and f["name"].casefold() not in REPEATABLE_ORIGIN_FEATS,
        }
        for f in (rule_catalog.data.get("origin_feats") or [])
    ]
    existing_proficient = [
        sk for sk, rk in (character.skill_proficiencies or {}).items() if int(rk or 0) > 0
    ]
    all_skills = [
        {
            "id": sk,
            "name": sk,
            "name_display": SKILL_ZH.get(sk, library.localize_game_terms(sk)),
            "already_proficient": sk in existing_proficient,
        }
        for sk in ALL_18_SKILLS
    ]
    sp_prof = compute_species_profile(character, library=library)
    return {
        "character_id": character.character_id,
        "character_name": character.name,
        "species": sp,
        "species_display": sp_prof["species_display"],
        "subspecies_display": sp_prof["subspecies_display"],
        "background_origin_feat": character.origin_feat,
        "background_origin_feat_display": ORIGIN_FEAT_ZH.get(
            character.origin_feat, library.localize_game_terms(character.origin_feat)
        )
        if character.origin_feat
        else "",
        "current_choices": dict(character.species_choices or {}),
        "choice_schema": schema,
        "origin_feats": origin_feats,
        "skills": all_skills,
        "existing_proficient_skills": existing_proficient,
        "species_traits": sp_prof["species_traits"],
        "pending_species_choices": sp_prof["pending_species_choices"],
        "missing_choice_prompts": sp_prof["missing_choice_prompts"],
    }


@app.get("/api/v1/games/{game_id}/characters/{character_id}/species-options")
async def get_game_character_species_options(game_id: str, character_id: str):
    state = _load_game_or_404(game_id)
    character = state.characters.get(character_id)
    if not character:
        raise HTTPException(status_code=404, detail="角色不存在。")
    return _build_species_options_payload(character)


@app.post("/api/v1/games/{game_id}/characters/{character_id}/species-choices")
async def commit_game_character_species_choices(
    game_id: str,
    character_id: str,
    req: SpeciesChoicesRequest,
):
    from species_rules import apply_species_to_character, compute_species_profile, validate_species_choices

    state = _load_mutable_game_or_404(game_id)
    character = state.characters.get(character_id)
    if not character:
        raise HTTPException(status_code=404, detail="角色不存在。")
    if req.state_version and req.state_version != state.state_version:
        raise HTTPException(status_code=409, detail="游戏状态已变化，请刷新后重试。")

    valid_origin_feats = [f["name"] for f in (rule_catalog.data.get("origin_feats") or [])]
    errors = validate_species_choices(
        character,
        req.species_choices,
        require_complete=True,
        valid_origin_feats=valid_origin_feats,
    )
    if errors:
        raise HTTPException(status_code=400, detail=errors[0])

    prev_profile = compute_species_profile(character, library=library)
    prev_extra_feat = prev_profile["extra_origin_feat"]
    prev_skills = set(prev_profile["granted_skills"])
    for old_sk in prev_skills:
        if old_sk in character.skill_proficiencies and old_sk not in (character.expertise_skills or []):
            bg = rule_catalog.get_background(character.background_name) or {}
            if old_sk not in (bg.get("skill_proficiencies") or []):
                character.skill_proficiencies.pop(old_sk, None)

    character.species_choices = dict(req.species_choices or {})
    new_profile = apply_species_to_character(
        character,
        library=library,
        preserve_spent_resources=True,
        previous_extra_origin_feat=prev_extra_feat,
    )
    GameLogic(state)._sync_combatant_from_character(character)

    sub_note = f"（{new_profile['subspecies_display']}）" if new_profile["subspecies_display"] else ""
    summary = f"{character.name} 确认了 {new_profile['species_display']}{sub_note} 种族起源特性"
    GameLogic(state).append_adventure_log(summary)
    game_storage.save_game(game_id, state)

    # 若大厅独立角色卡存在同 ID 档案，一并同步种族选项
    try:
        roster_char = character_storage.load_character(character.character_id)
        if roster_char is not None:
            roster_prev = compute_species_profile(roster_char, library=library)
            roster_char.species_choices = dict(req.species_choices or {})
            apply_species_to_character(
                roster_char,
                library=library,
                preserve_spent_resources=True,
                previous_extra_origin_feat=roster_prev["extra_origin_feat"],
            )
            character_storage.save_character(roster_char)
    except Exception:
        pass

    return {
        "status": "species_choices_updated",
        "summary": summary,
        "game_state": _add_display_fields(state.model_dump(mode="json")),
        "action_options": action_options_payload(state),
    }


@app.post("/api/v1/games/{game_id}/reply-length")
async def update_game_reply_length(game_id: str, req: ReplyLengthSettingsRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        min_chars, max_chars = _normalize_reply_length_settings(req.min_chars, req.max_chars)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    state.campaign.reply_min_chars = min_chars
    state.campaign.reply_max_chars = max_chars
    game_storage.save_game(game_id, state)
    return {
        "status": "updated",
        "reply_length": {
            "min_chars": min_chars,
            "max_chars": max_chars,
        },
        "game_state": state,
    }


@app.post("/api/v1/games/{game_id}/token-usage/reset")
async def reset_game_token_usage(game_id: str):
    state = _load_mutable_game_or_404(game_id)
    state.token_usage = TokenUsageSummary()
    state.last_turn_token_usage = None
    game_storage.save_game(game_id, state)
    return {
        "status": "reset",
        "token_usage": state.token_usage,
        "game_state": state,
    }


@app.post("/api/v1/games/{game_id}/compact")
async def compact_game_context_endpoint(
    game_id: str,
    req: Optional[CompactContextRequest] = None,
):
    payload_req = req or CompactContextRequest()
    state = _load_mutable_game_or_404(game_id)
    _assert_expected_state_version(state, payload_req.expected_state_version)
    compact_fn = getattr(agent, "compact_game_context", None)
    if not callable(compact_fn):
        raise HTTPException(status_code=501, detail="当前引擎不支持手动上下文整编。")
    outcome = await asyncio.to_thread(
        compact_fn,
        state,
        archive_chapter=bool(payload_req.archive_chapter),
    )
    if outcome:
        game_storage.save_game(game_id, state)
    return {
        "status": "compacted" if outcome else "up_to_date",
        "compacted": bool(outcome),
        "kind": outcome.get("kind", "") if isinstance(outcome, dict) else "",
        "window_number": state.campaign.compaction.window_number,
        "game_state": state,
    }


@app.post("/api/v1/games/{game_id}/select-adventure")
async def select_adventure(game_id: str, req: SelectAdventureRequest):
    state = _load_mutable_game_or_404(game_id)
    in_flight_handle = _reserve_in_flight_turn(
        game_id,
        kind="select_adventure",
        player_message="",
        base_state_version=state.state_version,
    )
    try:
        base_snapshot = _rewind_safe_state(state)
        base_message_index = _visible_message_count(state)

        # 未开局旧档若仍保留已被淘汰的旧引子，先与 GET 视图一致地刷新为最新模组目录。
        ensure_adventure_generation_option(state)

        selected = None
        improv_seed: Dict[str, Any] = {}
        opening_usage: Optional[TokenUsageSummary] = None
        if is_custom_opening_adventure_id(req.adventure_id):
            scene_text = str(req.custom_opening_scene or "").strip()
            if not scene_text:
                raise HTTPException(status_code=400, detail="请先填写自定义第一幕开场镜头正文。")
            title_text = " ".join(str(req.custom_title or "").split()).strip() or "自拟开场战役"
            location_text = " ".join(str(req.custom_starting_location or "").split()).strip()
            summary_text = (
                str(req.custom_summary or "").strip()
                or (scene_text[:96] + ("…" if len(scene_text) > 96 else ""))
            )
            selected = AdventureHook(
                adventure_id=stable_id("adv-custom", title_text),
                title=title_text,
                summary=summary_text,
                tone="玩家自拟开局",
                difficulty="自适应队伍",
                opening_scene=scene_text,
                scale="improv",
                scale_label="自拟开场",
                recommended_levels="当前队伍",
                estimated_chapters="自由推进",
                setting=location_text or "自拟舞台",
                tags=["自拟第一幕", "自由推演"],
            )
            if location_text:
                improv_seed["starting_location"] = location_text
            state.campaign.available_adventures = [
                hook
                for hook in state.campaign.available_adventures
                if hook.adventure_id != selected.adventure_id
            ]
            state.campaign.available_adventures.append(selected)
        elif is_ai_generated_adventure_id(req.adventure_id):
            try:
                gen_improv = getattr(agent, "generate_improv_adventure", None)
                with capture_token_usage() as usage_capture:
                    if callable(gen_improv):
                        try:
                            selected, improv_seed = await asyncio.to_thread(
                                gen_improv, state, req.opening_prompt
                            )
                        except TypeError:
                            selected, improv_seed = await asyncio.to_thread(gen_improv, state)
                    else:
                        selected = await asyncio.to_thread(agent.generate_adventure_hook, state)
                if usage_capture.delta.llm_calls > 0:
                    opening_usage = usage_capture.summary
                    state.token_usage = merge_token_usage(state.token_usage, usage_capture.delta)
                    state.last_turn_token_usage = opening_usage
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=f"AI 冒险生成失败：{exc}") from exc

            state.campaign.available_adventures = [
                hook
                for hook in state.campaign.available_adventures
                if not is_ai_generated_adventure_id(hook.adventure_id)
                and hook.adventure_id != selected.adventure_id
            ]
            state.campaign.available_adventures.append(selected)
        else:
            for hook in state.campaign.available_adventures:
                if hook.adventure_id == req.adventure_id:
                    selected = hook
                    break

        if not selected:
            raise HTTPException(status_code=404, detail="Adventure option not found")

        applied = apply_selected_adventure(
            state,
            selected,
            seed=improv_seed,
            enable_preparation=not bool(base_snapshot.campaign.selected_adventure_id),
            clean_fn=agent.clean_player_response,
            opening_id=req.opening_id,
            custom_opening_scene="" if is_custom_opening_adventure_id(req.adventure_id) else req.custom_opening_scene,
            custom_starting_location="" if is_custom_opening_adventure_id(req.adventure_id) else req.custom_starting_location,
        )
        opening_message = applied["opening_message"]
        state.chat_history.append(
            ChatMessage(
                role="assistant",
                content=opening_message,
                token_usage=opening_usage,
            )
        )
        state.timeline.append(
            SessionEvent(
                type="assistant_response",
                summary="DM response",
                content=opening_message,
                payload={"message": opening_message, "adventure_id": selected.adventure_id},
            )
        )
        game_storage.save_turn(game_id, state, expected_version=base_snapshot.state_version,
                               snapshots={base_message_index: base_snapshot}, prune_from=base_message_index)
        _schedule_preparation(state)
        return {
            "status": "selected",
            "adventure": selected.model_dump(mode="json"),
            "game_state": state,
        }
    finally:
        in_flight_handle.release()


@app.post("/api/v1/games/{game_id}/encounters/start")
async def start_encounter(game_id: str, req: StartEncounterRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        logic = GameLogic(state)
        encounter = logic.start_encounter(
            req.enemy_names,
            enemy_hp=req.enemy_hp,
            enemy_ac=req.enemy_ac,
            surprised_refs=req.surprised_refs,
            surprise_reason=req.surprise_reason,
            clear_previous_scene_actors=req.clear_previous_scene_actors,
            keep_actor_refs=req.keep_actor_refs,
        )
        if req.auto_roll_initiative:
            _roll_missing_initiative(logic, encounter)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, state)
    return {"status": "started", "encounter": encounter.model_dump(mode="json"), "game_state": state}


@app.post("/api/v1/games/{game_id}/encounters/add-enemy")
async def add_enemy_to_encounter(game_id: str, req: AddEnemyEncounterRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        logic = GameLogic(state)
        combatant = logic.add_enemy(
            name=req.name,
            hp_max=req.hp_max,
            ac=req.ac,
            initiative_bonus=req.initiative_bonus,
            side=req.side,
        )
        if req.auto_roll_initiative:
            logic.roll_initiative(combatant.combatant_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, state)
    return {"status": "added", "combatant": combatant.model_dump(mode="json"), "game_state": state}


@app.post("/api/v1/games/{game_id}/encounters/spawn-template")
async def spawn_template_into_encounter(game_id: str, req: SpawnMonsterEncounterRequest):
    state = _load_mutable_game_or_404(game_id)
    monster = _load_monster_template_for_state(state, req.monster_id)
    if not monster:
        raise HTTPException(status_code=404, detail="Monster template not found")

    try:
        logic = GameLogic(state)
        spawned = logic.add_monster_from_template(
            monster=monster,
            quantity=req.quantity,
            custom_name=req.custom_name,
            hp_override=req.hp_override,
            side=req.side,
        )
        if req.auto_roll_initiative:
            for combatant in spawned:
                logic.roll_initiative(combatant.combatant_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, state)
    return {
        "status": "spawned",
        "combatants": [combatant.model_dump(mode="json") for combatant in spawned],
        "game_state": state,
    }


@app.post("/api/v1/games/{game_id}/encounters/end")
async def end_encounter(game_id: str):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.end_encounter(state)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return {
        "status": "ended",
        "summary": result["summary"],
        "encounter_summary": result["event"].payload,
        "encounter": result["game_state"].encounter.model_dump(mode="json") if result["game_state"].encounter else None,
        "event": result["event"],
        "tool_result": result["tool_result"],
        "state_delta": result["state_delta"],
        "game_state": result["game_state"],
    }


@app.post("/api/v1/games/{game_id}/encounters/remove-combatant")
async def remove_encounter_combatant(game_id: str, req: RemoveCombatantRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        logic = GameLogic(state)
        combatant = logic.remove_combatant(req.combatant_ref)
        if not combatant:
            raise ValueError("Combatant not found in the active encounter")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, state)
    return {"status": "removed", "combatant": combatant.model_dump(mode="json"), "game_state": state}


@app.post("/api/v1/games/{game_id}/encounters/set-initiative")
async def set_encounter_initiative(game_id: str, req: SetInitiativeRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        logic = GameLogic(state)
        combatant = logic.set_initiative(req.combatant_ref, req.initiative)
        if not combatant:
            raise ValueError("Combatant not found in the active encounter")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, state)
    return {"status": "set", "combatant": combatant.model_dump(mode="json"), "game_state": state}


@app.post("/api/v1/games/{game_id}/encounters/roll-initiative")
async def roll_encounter_initiative(game_id: str, req: RollInitiativeRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        logic = GameLogic(state)
        result = logic.roll_initiative(req.combatant_ref)
        if not result:
            raise ValueError("Combatant not found in the active encounter")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, state)
    return {
        "status": "rolled",
        "combatant": result["combatant"].model_dump(mode="json"),
        "expression": result["expression"],
        "detail": result["detail"],
        "game_state": state,
    }


@app.post("/api/v1/games/{game_id}/messages/{message_index}/delete")
async def delete_game_message(game_id: str, message_index: int):
    _assert_no_in_flight_turn(game_id)
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    visible_messages = _visible_chat_messages(state)
    if message_index < 0 or message_index >= len(visible_messages):
        raise HTTPException(status_code=404, detail="Message not found")

    snapshot = game_storage.load_rewind_snapshot(game_id, message_index)
    if not snapshot:
        raise HTTPException(
            status_code=409,
            detail="This message does not have a rewind snapshot. Continue playing once, then new messages can be rewound.",
        )

    # 兼容修复前已经落盘、仍携带一次性 pending_turn 的 rewind snapshot，并保留已产生的累计 Token 统计。
    clear_comp = getattr(agent, "clear_pending_compaction", None)
    if callable(clear_comp):
        clear_comp(game_id)
    snapshot = _rewind_safe_state(snapshot)
    snapshot.token_usage = state.token_usage.model_copy(deep=True)
    game_storage.save_turn(game_id, snapshot, expected_version=state.state_version,
                           snapshots={}, prune_from=message_index)
    return {
        "status": "rewound",
        "message_index": message_index,
        "game_state": snapshot,
    }


@app.post("/api/v1/games/{game_id}/messages/{message_index}/rewrite")
async def rewrite_game_message(game_id: str, message_index: int, req: RewriteMessageRequest, stream: bool = False):
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    _assert_no_in_flight_turn(game_id)
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    _assert_expected_state_version(state, req.expected_state_version)
    visible_messages = _visible_chat_messages(state)
    if message_index < 0 or message_index >= len(visible_messages):
        raise HTTPException(status_code=404, detail="Message not found")
    if visible_messages[message_index].role != "user":
        raise HTTPException(status_code=400, detail="Only player messages can be rewritten")

    snapshot = game_storage.load_rewind_snapshot(game_id, message_index)
    if not snapshot:
        raise HTTPException(
            status_code=409,
            detail="This message does not have a rewind snapshot. Continue playing once, then new player messages can be rewritten.",
        )

    clear_comp = getattr(agent, "clear_pending_compaction", None)
    if callable(clear_comp):
        clear_comp(game_id)
    snapshot = _rewind_safe_state(snapshot)
    snapshot.token_usage = state.token_usage.model_copy(deep=True)
    in_flight_handle = _reserve_in_flight_turn(
        game_id,
        kind="rewrite",
        player_message=message,
        base_state_version=state.state_version,
        target_message_index=message_index,
    )
    if stream:
        return _stream_turn_response(
            game_id,
            snapshot,
            message,
            expected_version=state.state_version,
            preserve_on_failure=True,
            in_flight_handle=in_flight_handle,
        )
    try:
        result, _ = await _execute_turn_and_save(
            game_id,
            snapshot,
            message,
            expected_version=state.state_version,
            preserve_on_failure=True,
            in_flight_handle=in_flight_handle,
        )
    except StateConflictError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DM agent request failed: {exc}") from exc
    return result


@app.post("/api/v1/games/{game_id}/messages/{message_index}/retry")
async def retry_game_message(
    game_id: str,
    message_index: int,
    stream: bool = False,
    req: Optional[RetryMessageRequest] = None,
):
    _assert_no_in_flight_turn(game_id)
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    _assert_expected_state_version(state, req.expected_state_version if req else None)

    visible_messages = _visible_chat_messages(state)
    if message_index < 0 or message_index >= len(visible_messages):
        raise HTTPException(status_code=404, detail="Message not found")
    if visible_messages[message_index].role != "assistant":
        raise HTTPException(status_code=400, detail="Only DM messages can be retried")

    player_message_index = message_index - 1
    if player_message_index < 0 or visible_messages[player_message_index].role != "user":
        raise HTTPException(status_code=409, detail="This DM message is not linked to a retryable player action")

    snapshot = game_storage.load_rewind_snapshot(game_id, player_message_index)
    if not snapshot:
        raise HTTPException(
            status_code=409,
            detail="This DM message does not have a rewind snapshot. Continue playing once, then new replies can be retried.",
        )

    # retry 是 rewrite 的无编辑快捷入口；服务端解析上一条玩家消息，避免浏览器猜测回滚索引。
    clear_comp = getattr(agent, "clear_pending_compaction", None)
    if callable(clear_comp):
        clear_comp(game_id)
    snapshot = _rewind_safe_state(snapshot)
    snapshot.token_usage = state.token_usage.model_copy(deep=True)
    player_message = visible_messages[player_message_index].content
    in_flight_handle = _reserve_in_flight_turn(
        game_id,
        kind="retry",
        player_message=player_message,
        base_state_version=state.state_version,
        target_message_index=message_index,
    )
    if stream:
        return _stream_turn_response(
            game_id,
            snapshot,
            player_message,
            expected_version=state.state_version,
            preserve_on_failure=True,
            in_flight_handle=in_flight_handle,
        )
    try:
        result, _ = await _execute_turn_and_save(
            game_id,
            snapshot,
            player_message,
            expected_version=state.state_version,
            preserve_on_failure=True,
            in_flight_handle=in_flight_handle,
        )
    except StateConflictError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DM agent request failed: {exc}") from exc
    return result


@app.post("/api/v1/games/{game_id}/turns")
async def run_turn(game_id: str, req: ChatRequest):
    _assert_no_in_flight_turn(game_id)
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    _assert_expected_state_version(state, req.expected_state_version)

    turn_kind: Literal["turn", "resume"] = "resume" if state.pending_turn else "turn"
    initial_rolls = state.pending_turn.roll_records if state.pending_turn else []
    in_flight_handle = _reserve_in_flight_turn(
        game_id,
        kind=turn_kind,
        player_message=req.message,
        base_state_version=state.state_version,
        initial_rolls=initial_rolls,
    )
    try:
        result, _ = await _execute_turn_and_save(
            game_id,
            state,
            req.message,
            in_flight_handle=in_flight_handle,
        )
    except StateConflictError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DM agent request failed: {exc}") from exc

    return result


@app.post("/api/v1/games/{game_id}/turns/stream")
async def run_turn_stream(game_id: str, req: ChatRequest):
    _assert_no_in_flight_turn(game_id)
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    _assert_expected_state_version(state, req.expected_state_version)

    turn_kind: Literal["turn", "resume"] = "resume" if state.pending_turn else "turn"
    initial_rolls = state.pending_turn.roll_records if state.pending_turn else []
    in_flight_handle = _reserve_in_flight_turn(
        game_id,
        kind=turn_kind,
        player_message=req.message,
        base_state_version=state.state_version,
        initial_rolls=initial_rolls,
    )
    return _stream_turn_response(game_id, state, req.message, in_flight_handle=in_flight_handle)


def _stream_turn_response(
    game_id: str,
    state: GameState,
    message: str,
    *,
    expected_version=None,
    preserve_on_failure=False,
    in_flight_handle: Optional[_InFlightTurnHandle] = None,
):
    if in_flight_handle is None:
        turn_kind: Literal["turn", "resume"] = "resume" if state.pending_turn else "turn"
        initial_rolls = state.pending_turn.roll_records if state.pending_turn else []
        in_flight_handle = _reserve_in_flight_turn(
            game_id,
            kind=turn_kind,
            player_message=message,
            base_state_version=state.state_version if expected_version is None else expected_version,
            initial_rolls=initial_rolls,
        )

    async def event_stream():
        initial_mode = "resume" if state.pending_turn else "start"
        event_queue: asyncio.Queue[tuple[str, Dict[str, Any]]] = asyncio.Queue()
        event_loop = asyncio.get_running_loop()

        def publish_live_event(event: str, data: Dict[str, Any]) -> None:
            event_loop.call_soon_threadsafe(event_queue.put_nowait, (event, data))

        in_flight_handle.task_started = True
        try:
            turn_task = asyncio.create_task(
                _execute_turn_and_save(
                    game_id,
                    state,
                    message,
                    stream_event=publish_live_event,
                    expected_version=expected_version,
                    preserve_on_failure=preserve_on_failure,
                    in_flight_handle=in_flight_handle,
                )
            )
            # 客户端切后台断连后，后台 turn_task 仍会跑完并落盘；消费未取走的异常引用以避免 asyncio 告警。
            turn_task.add_done_callback(lambda task: None if task.cancelled() else task.exception())
        except BaseException:
            in_flight_handle.release()
            raise

        yield _sse_event(
            "turn.started",
            {
                "game_id": game_id,
                "mode": initial_mode,
                "turn_id": in_flight_handle.turn_id,
                "checkpoint_backend": agent.checkpoint_backend,
                "checkpoint_db_path": agent.checkpoint_db_path,
                "has_pending_turn": bool(state.pending_turn),
                "roll_records": [record.model_dump(mode="json") for record in (state.pending_turn.roll_records if state.pending_turn else [])],
            },
        )
        started_at = event_loop.time()
        last_activity = started_at
        emitted_node_count = 0
        while not turn_task.done() or not event_queue.empty():
            try:
                live_event, live_data = await asyncio.wait_for(event_queue.get(), timeout=0.1)
            except asyncio.TimeoutError:
                if event_loop.time() - last_activity >= 10:
                    yield _sse_event("turn.heartbeat", {"elapsed_seconds": int(event_loop.time() - started_at)})
                    last_activity = event_loop.time()
                continue
            live_payload = {
                "game_id": game_id,
                "mode": initial_mode,
                **dict(live_data or {}),
            }
            if live_event == "turn.node":
                live_payload.setdefault("index", emitted_node_count)
                emitted_node_count += 1
            last_activity = event_loop.time()
            yield _sse_event(live_event, live_payload)

        try:
            result, mode = await turn_task
        except TurnNotCommittedError as exc:
            yield _sse_event("turn.error", {
                "game_id": game_id, "mode": initial_mode, "code": "turn_not_committed",
                "detail": str(exc), "turn_status": "failed", "branch_preserved": True,
                "roll_records": exc.roll_records,
            })
            yield _sse_event("turn.finished", {"status": "failed", "game_id": game_id})
            return
        except Exception as exc:
            yield _sse_event(
                "turn.error",
                {
                    "game_id": game_id,
                    "mode": initial_mode,
                    "detail": f"DM agent request failed: {exc}",
                },
            )
            yield _sse_event("turn.finished", {"status": "error", "game_id": game_id})
            return

        payload = _turn_result_payload(result)
        payload["game_id"] = game_id
        payload["mode"] = mode
        result_event = "turn.input_required" if result.turn_status == "input_required" else "turn.completed"
        if emitted_node_count == 0:
            for node_payload in _turn_node_event_payloads(result, game_id, mode):
                yield _sse_event("turn.node", node_payload)
        for detail_event, detail_payload in _turn_detail_event_payloads(result, game_id, mode):
            yield _sse_event(detail_event, detail_payload)
        yield _sse_event(result_event, payload)
        yield _sse_event(
            "turn.saved",
            {
                "game_id": game_id,
                "turn_status": result.turn_status,
                "updated_at": result.game_state.updated_at,
            },
        )
        yield _sse_event(
            "turn.finished",
            {
                "status": result.turn_status,
                "game_id": game_id,
            },
        )

    response = StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    weakref.finalize(
        response,
        lambda handle=in_flight_handle: None if handle.task_started else handle.release(),
    )
    return response


def _load_game_or_404(game_id: str) -> GameState:
    state = game_storage.load_game(game_id)
    if not state:
        raise HTTPException(status_code=404, detail="Game not found")
    return state


def _load_mutable_game_or_404(game_id: str) -> GameState:
    _assert_no_in_flight_turn(game_id)
    state = _load_game_or_404(game_id)
    if state.pending_turn:
        raise HTTPException(status_code=409, detail=PENDING_TURN_ACTION_MESSAGE)
    return state


@app.get("/api/v1/games/{game_id}/traces")
async def get_game_turn_traces(game_id: str, limit: int = 20):
    state = _load_game_or_404(game_id)
    normalized_limit = max(1, min(int(limit or 20), 100))
    traces = [trace.model_dump(mode="json") for trace in state.turn_traces[-normalized_limit:]]
    return {
        "game_id": game_id,
        "trace_count": len(state.turn_traces),
        "limit": normalized_limit,
        "traces": traces,
    }


# Deterministic local action routes complement the freer LangGraph text turns.
@app.post("/api/v1/games/{game_id}/actions/advance-turn")
async def advance_turn_action(game_id: str):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.advance_turn(state)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


@app.post("/api/v1/games/{game_id}/actions/attack")
async def attack_action(game_id: str, req: AttackActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.attack_target(
            state=state,
            attacker_ref=req.attacker_ref,
            target_ref=req.target_ref,
            attack_bonus=req.attack_bonus,
            damage_expression=req.damage_expression,
            damage_type=req.damage_type,
            resolution_mode=req.resolution_mode,
            attacker_sees_invisible=req.attacker_sees_invisible,
            target_sees_invisible=req.target_sees_invisible,
            reason=req.reason,
            attack_name=req.attack_name, attack_mode=req.attack_mode, distance_feet=req.distance_feet, equivalent_weapon=req.equivalent_weapon,
            cast_id=req.cast_id,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


@app.post("/api/v1/games/{game_id}/actions/skill-check")
async def skill_check_action(game_id: str, req: SkillCheckActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.skill_check(
            state=state,
            actor_ref=req.actor_ref,
            skill_name=req.skill_name,
            dc=req.dc,
            modifier=req.modifier,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


@app.post("/api/v1/games/{game_id}/actions/saving-throw")
async def saving_throw_action(game_id: str, req: SavingThrowActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.saving_throw(
            state=state,
            target_ref=req.target_ref,
            save_name=req.save_name,
            dc=req.dc,
            modifier=req.modifier,
            source_ref=req.source_ref,
            spell_name=req.spell_name,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


@app.post("/api/v1/games/{game_id}/actions/cast-spell")
async def cast_spell_action(game_id: str, req: CastSpellActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.cast_spell(
            state=state,
            caster_ref=req.caster_ref,
            spell_name=req.spell_name,
            slot_level=req.slot_level,
            target_ref=req.target_ref,
            damage_type=req.damage_type,
            target_refs=req.target_refs,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


@app.post("/api/v1/games/{game_id}/actions/use-item")
async def use_item_action(game_id: str, req: UseItemActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.use_item(
            state=state,
            user_ref=req.user_ref,
            item_name=req.item_name,
            quantity=req.quantity,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


@app.post("/api/v1/games/{game_id}/actions/currency")
async def currency_action(game_id: str, req: CurrencyActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.adjust_currency(state, **req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result['game_state'])
    return result


@app.post("/api/v1/games/{game_id}/actions/use-feature")
async def use_feature_action(game_id: str, req: UseFeatureActionRequest):
    state = _load_mutable_game_or_404(game_id)
    try:
        result = action_service.use_feature(
            state=state,
            actor_ref=req.actor_ref,
            feature_name=req.feature_name, target_ref=req.target_ref, distance_feet=req.distance_feet, target_can_perceive=req.target_can_perceive,
            action_cost=req.action_cost,
            resource_name=req.resource_name,
            resource_cost=req.resource_cost,
            reason=req.reason,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    game_storage.save_game(game_id, result["game_state"])
    return result


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=23333)
