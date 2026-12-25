"""后台战役世界预筹划（WorldPrep）：根据当前章节与近期剧情，在后台安全预生成可采纳的世界设定与遭遇草稿。"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import logging
import re
from threading import Lock
from typing import Any, Callable, Dict, List, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

from encounter_math import TIER_ABSURD, estimate_encounter_difficulty
from models import GameState, SessionEvent, TokenUsageSummary
from storage import MonsterStorage
from token_usage import merge_token_usage, record_model_usage
from world_state import PreparedEncounter, PreparedEncounterEnemy, RecordWorldEntry, WorldID

logger = logging.getLogger(__name__)


class PlannedEnemyGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monster_id: WorldID
    count: int = Field(ge=1, le=12)


class PlannedEncounter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encounter_id: WorldID
    title: str = Field(min_length=1, max_length=100)
    location_id: WorldID
    summary: str = Field(min_length=1, max_length=300)
    target_difficulty: Literal["low", "moderate", "high"] = "moderate"
    enemies: List[PlannedEnemyGroup] = Field(min_length=1, max_length=6)


class WorldPrepPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: List[RecordWorldEntry] = Field(default_factory=list, max_length=8)
    encounters: List[PlannedEncounter] = Field(default_factory=list, max_length=4)
    _token_usage: Optional[TokenUsageSummary] = PrivateAttr(default=None)


class WorldPrepError(ValueError):
    """后台预筹划内容未通过结构或规则校验。"""


def world_prep_key(state: GameState) -> tuple[str, int, str, str, int]:
    """用于判断预筹划是否仍适用于当前存档版本。"""
    return (
        state.game_id,
        int(state.turn_number),
        state.campaign.current_chapter_title or state.campaign.phase,
        str(state.state_version or ""),
        len(state.world.entries),
    )


def _extract_json_block(text: str) -> str:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
        if match:
            return match.group(1)
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        return raw[start : end + 1]
    return raw


def _available_monster_hint(state: GameState, monster_storage: Optional[MonsterStorage] = None) -> str:
    items: List[str] = []
    seen: set[str] = set()
    for mid, tmpl in state.monster_templates.items():
        if re.fullmatch(r"^[a-z][a-z0-9_-]{0,63}$", mid) and mid not in seen:
            seen.add(mid)
            items.append(f"{mid}({tmpl.name}, CR {tmpl.challenge_rating})")
    store = monster_storage or MonsterStorage()
    try:
        for summary in store.list_monster_summaries():
            mid = summary.monster_id
            if re.fullmatch(r"^[a-z][a-z0-9_-]{0,63}$", mid) and mid not in seen:
                seen.add(mid)
                items.append(f"{mid}({summary.name}, CR {summary.challenge_rating})")
            if len(items) >= 14:
                break
    except Exception:
        pass
    return "、".join(items[:14])


def generate_world_prep(state: GameState, model: Any, monster_storage: Optional[MonsterStorage] = None) -> WorldPrepPlan:
    """调用模型生成结构化的后台世界预筹划草稿。"""
    existing_ids = sorted(state.world.entries.keys())
    existing_enc_ids = sorted(state.world.prepared_encounters.keys())
    adventure = state.campaign.selected_adventure()
    adventure_title = adventure.title if adventure else "未命名战役"
    chapter_title = state.campaign.current_chapter_title or "序幕"
    monster_hint = _available_monster_hint(state, monster_storage=monster_storage)
    enc_instruction = (
        f"4. 可选准备 0-2 个潜在战斗遭遇草稿放入 encounters（禁止覆盖已有 encounter_id：{', '.join(existing_enc_ids) or '暂无'}），"
        f"location_id 必须引用已有或本次新增的地点 entry_id，monster_id 只能从以下可用模板中选取：{monster_hint}。\n"
        if monster_hint
        else "4. 当前无可用怪物模板列表，encounters 请返回空数组 []。\n"
    )
    prompt = (
        "你是 D&D 5e 2024 战役幕后筹划助手。请基于当前局势，为接下来的探索准备 2-4 条新的世界设定条目"
        "（NPC、势力、地点、秘密、线索、时钟或任务），仅返回合法 JSON，不要附带说明文字。\n"
        "要求：\n"
        "1. 禁止覆盖已有 entry_id：" + (", ".join(existing_ids) if existing_ids else "（暂无）") + "\n"
        "2. 每个条目遵循 {\"entry_id\": \"小写英文短横线ID\", \"fact\": {...}, \"basis\": \"设定依据\"}。\n"
        "3. 返回顶层 JSON 对象：{\"entries\": [...], \"encounters\": [...]}。\n"
        + enc_instruction
        + f"当前战役：{adventure_title} | 章节：{chapter_title} | 场景：{state.scene}\n"
        + f"已有世界概览：\n{state.world.context('', 1600) or '暂无'}"
    )
    response = model.invoke(prompt)
    call_usage = record_model_usage(response, prompt_text=prompt, stage="world_prep")
    content = getattr(response, "content", response)
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    try:
        payload = json.loads(_extract_json_block(str(content)))
        plan = WorldPrepPlan.model_validate(payload)
        plan._token_usage = call_usage
        return plan
    except (json.JSONDecodeError, ValidationError) as exc:
        raise WorldPrepError(f"后台预筹划 JSON 解析或校验失败：{exc}") from exc


def validate_world_prep(
    state: GameState,
    plan: WorldPrepPlan,
    monster_storage: Optional[MonsterStorage] = None,
) -> Dict[str, Any]:
    """校验预筹划方案，筛出可安全并入且不与现有世界冲突的新条目与合法遭遇。"""
    work = state.model_copy(deep=True)
    accepted_entries: List[RecordWorldEntry] = []
    skipped_ids: List[str] = []

    for command in plan.entries:
        if command.entry_id in work.world.entries:
            skipped_ids.append(command.entry_id)
            continue
        try:
            entry = command.apply(work)
        except ValueError:
            skipped_ids.append(command.entry_id)
            continue
        work.world.entries[command.entry_id] = entry
        accepted_entries.append(command)

    accepted_encounters: List[PreparedEncounter] = []
    skipped_encounter_ids: List[str] = []
    storage_inst = monster_storage or MonsterStorage()
    party_levels = [max(1, int(c.level)) for c in work.characters.values()] or [1]

    for encounter in plan.encounters:
        if encounter.encounter_id in work.world.prepared_encounters or any(
            e.encounter_id == encounter.encounter_id for e in accepted_encounters
        ):
            skipped_encounter_ids.append(encounter.encounter_id)
            continue
        if encounter.location_id not in work.world.entries:
            skipped_encounter_ids.append(encounter.encounter_id)
            continue
        enemy_specs: List[Dict[str, Any]] = []
        enemy_entries: List[PreparedEncounterEnemy] = []
        valid_monsters = True
        for group in encounter.enemies:
            template = work.monster_templates.get(group.monster_id) or storage_inst.load_monster(group.monster_id)
            if not template:
                valid_monsters = False
                break
            cr_str = str(template.challenge_rating)
            enemy_specs.append({
                "name": template.name,
                "challenge_rating": cr_str,
                "count": group.count,
            })
            enemy_entries.append(
                PreparedEncounterEnemy(
                    monster_id=group.monster_id,
                    name=template.name[:100],
                    challenge_rating=cr_str[:16],
                    count=group.count,
                )
            )
        if not valid_monsters or not enemy_specs:
            skipped_encounter_ids.append(encounter.encounter_id)
            continue
        try:
            math_result = estimate_encounter_difficulty(party_levels, enemy_specs)
        except ValueError:
            skipped_encounter_ids.append(encounter.encounter_id)
            continue
        if math_result.get("unknown_challenge_ratings") or math_result.get("difficulty") == TIER_ABSURD:
            skipped_encounter_ids.append(encounter.encounter_id)
            continue
        accepted_encounters.append(
            PreparedEncounter(
                encounter_id=encounter.encounter_id,
                title=encounter.title,
                location_id=encounter.location_id,
                summary=encounter.summary,
                target_difficulty=encounter.target_difficulty,
                computed_difficulty=str(math_result.get("difficulty") or ""),
                difficulty_label=str(math_result.get("difficulty_label") or ""),
                encounter_xp=int(math_result.get("encounter_xp") or 0),
                enemies=enemy_entries,
                updated_turn=int(state.turn_number),
            )
        )

    return {
        "entries": accepted_entries,
        "encounters": accepted_encounters,
        "skipped_ids": skipped_ids,
        "skipped_encounter_ids": skipped_encounter_ids,
    }


def apply_world_prep(
    state: GameState,
    plan: WorldPrepPlan,
    monster_storage: Optional[MonsterStorage] = None,
) -> Dict[str, Any]:
    """将通过校验的非冲突条目与预备遭遇写入 state.world，并记录隐藏时间线事件。"""
    validated = validate_world_prep(state, plan, monster_storage=monster_storage)
    applied_ids: List[str] = []
    applied_encounter_ids: List[str] = []
    entries_patch: Dict[str, Any] = {}
    encounters_patch: Dict[str, Any] = {}

    for command in validated["entries"]:
        entry = command.apply(state)
        state.world.entries[command.entry_id] = entry
        entries_patch[command.entry_id] = entry.model_dump(mode="json")
        applied_ids.append(command.entry_id)

    for prepared_enc in validated["encounters"]:
        state.world.prepared_encounters[prepared_enc.encounter_id] = prepared_enc
        encounters_patch[prepared_enc.encounter_id] = prepared_enc.model_dump(mode="json")
        applied_encounter_ids.append(prepared_enc.encounter_id)

    if applied_ids or applied_encounter_ids:
        state.timeline.append(
            SessionEvent(
                event_id=uuid4().hex,
                type="world_prepared",
                summary=f"后台已预筹划 {len(applied_ids)} 条世界设定与 {len(applied_encounter_ids)} 个预备遭遇",
                payload={
                    "visibility": "hidden",
                    "entry_ids": applied_ids,
                    "encounter_ids": applied_encounter_ids,
                    "encounter_count": len(applied_encounter_ids),
                },
            )
        )

    world_patch: Dict[str, Any] = {}
    if entries_patch:
        world_patch["entries"] = entries_patch
    if encounters_patch:
        world_patch["prepared_encounters"] = encounters_patch

    prep_usage_dict: Optional[Dict[str, Any]] = None
    if plan._token_usage is not None and plan._token_usage.llm_calls > 0:
        state.token_usage = merge_token_usage(state.token_usage, plan._token_usage)
        prep_usage_dict = plan._token_usage.model_dump(mode="json")

    return {
        "applied_ids": applied_ids,
        "applied_encounter_ids": applied_encounter_ids,
        "skipped_ids": validated["skipped_ids"],
        "skipped_encounter_ids": validated.get("skipped_encounter_ids", []),
        "encounters": validated["encounters"],
        "patch": {"world": world_patch} if world_patch else {},
        "token_usage": prep_usage_dict,
    }


@dataclass
class PendingWorldPrep:
    game_id: str
    key: tuple
    future: Future
    plan_id: str = field(default_factory=lambda: uuid4().hex)


class WorldPrepQueue:
    """线程安全的后台预筹划任务队列：在玩家思考期间异步准备后续世界线索，下一回合提交成功后确认消费。"""

    def __init__(
        self,
        generator: Optional[Callable[[GameState], WorldPrepPlan]] = None,
        max_workers: int = 2,
    ):
        self._generator = generator
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="world-prep")
        self._pending: Dict[str, PendingWorldPrep] = {}
        self._lock = Lock()
        self.last_error: str = ""

    def schedule(self, state: GameState, model: Any = None, monster_storage: Optional[MonsterStorage] = None) -> bool:
        if state.campaign.phase not in ("exploration", "dialogue", "social", "rest", "downtime"):
            return False
        key = world_prep_key(state)
        with self._lock:
            existing = self._pending.get(state.game_id)
            if existing and existing.key == key and not existing.future.done():
                return False
            snapshot = state.model_copy(deep=True)

            def _run() -> Optional[WorldPrepPlan]:
                if self._generator is not None:
                    return self._generator(snapshot)
                if model is not None:
                    return generate_world_prep(snapshot, model, monster_storage=monster_storage)
                return None

            future = self._executor.submit(_run)
            self._pending[state.game_id] = PendingWorldPrep(
                game_id=state.game_id,
                key=key,
                future=future,
            )
            return True

    def peek_if_ready(self, game_id: str) -> Optional[tuple[str, WorldPrepPlan]]:
        """非破坏性读取已就绪的预筹划方案；仅在失败或产出非法时直接清理并记录日志。"""
        with self._lock:
            pending = self._pending.get(game_id)
            if not pending or not pending.future.done():
                return None
            plan_id = pending.plan_id
            future = pending.future

        try:
            plan = future.result()
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("WorldPrep background task failed for game %s: %s", game_id, exc)
            self.acknowledge(game_id, plan_id)
            return None

        if not isinstance(plan, WorldPrepPlan):
            self.acknowledge(game_id, plan_id)
            return None
        return plan_id, plan

    def acknowledge(self, game_id: str, plan_id: str) -> None:
        """在回合成功提交后确认移除已消费的预筹划方案；若回合回滚则保留供下一回合使用。"""
        if not plan_id:
            return
        with self._lock:
            pending = self._pending.get(game_id)
            if pending is not None and pending.plan_id == plan_id:
                self._pending.pop(game_id, None)

    def consume_if_ready(
        self,
        state: GameState,
        monster_storage: Optional[MonsterStorage] = None,
    ) -> Optional[Dict[str, Any]]:
        peeked = self.peek_if_ready(state.game_id)
        if peeked is None:
            return None
        plan_id, plan = peeked
        try:
            outcome = apply_world_prep(state, plan, monster_storage=monster_storage)
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("WorldPrep apply failed for game %s: %s", state.game_id, exc)
            self.acknowledge(state.game_id, plan_id)
            return None
        self.acknowledge(state.game_id, plan_id)
        return outcome

    def clear(self, game_id: str) -> None:
        with self._lock:
            pending = self._pending.pop(game_id, None)
        if pending:
            pending.future.cancel()

    def close(self) -> None:
        with self._lock:
            items = list(self._pending.values())
            self._pending.clear()
        for item in items:
            item.future.cancel()
        self._executor.shutdown(wait=False)
