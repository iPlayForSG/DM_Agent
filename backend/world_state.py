"""战役世界的存档契约、确定性工具和 DM 私有上下文。"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal, TYPE_CHECKING
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

if TYPE_CHECKING:
    from models import GameState


WorldID = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class WorldModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Fact(WorldModel):
    title: Title
    summary: Note
    links: list[WorldID] = Field(default_factory=list, max_length=16)


class NPC(Fact):
    kind: Literal["npc"]
    motive: Note
    attitude: Note
    actor_id: Title | None = None


class Location(Fact):
    kind: Literal["location"]


class Secret(Fact):
    kind: Literal["secret"]


class Clue(Fact):
    kind: Literal["clue"]
    evidence_id: Title | None = None


class Clock(Fact):
    kind: Literal["clock"]
    segments: int = Field(ge=1, le=24)
    trigger: Note


class Quest(Fact):
    kind: Literal["quest"]
    status: Literal["open", "completed", "failed"]


WorldFact = Annotated[NPC | Location | Secret | Clue | Clock | Quest, Field(discriminator="kind")]


class Discovery(WorldModel):
    # 公开标识独立生成；DM 可能把真凶身份写在私有 ID 或标题里。
    id: str = Field(default_factory=lambda: uuid4().hex)
    title: Title
    summary: Note


class WorldEntry(WorldModel):
    fact: WorldFact
    basis: Note
    updated_turn: int = Field(ge=0)
    progress: int | None = None
    discovery: Discovery | None = None

    @model_validator(mode="after")
    def validate_progress(self):
        if isinstance(self.fact, Clock):
            if self.progress is None or not 0 <= self.progress <= self.fact.segments:
                raise ValueError("Clock progress must be within its segments.")
        elif self.progress is not None:
            raise ValueError("Only clocks have progress.")
        return self


class CampaignWorld(WorldModel):
    entries: dict[WorldID, WorldEntry] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_links(self):
        for entry_id, entry in self.entries.items():
            self.validate_links(entry_id, entry.fact.links)
        return self

    def validate_links(self, entry_id: str, links: list[str]) -> None:
        if entry_id in links or len(set(links)) != len(links) or any(key not in self.entries for key in links):
            raise ValueError("Links must name distinct, existing, other world entries.")

    def require(self, entry_id: str) -> WorldEntry:
        if entry_id not in self.entries:
            raise ValueError("World entry does not exist.")
        return self.entries[entry_id]

    def context(self, user_input: str, max_chars: int, *, separate_active_clocks: bool = False) -> str:
        # 优先取本回合点名的人物/地点，然后补近期事实。预算不足时跳过整条，避免半截秘密被误读。
        query = user_input.casefold()
        mentioned = {
            key for key, entry in self.entries.items()
            if key in query or entry.fact.title.casefold() in query
            or (entry.discovery and entry.discovery.title.casefold() in query)
        }
        related = {link for key in mentioned for link in self.entries[key].fact.links}
        ordered = sorted(self.entries.items(), key=lambda pair: (
            pair[0] in mentioned, pair[0] in related, pair[1].updated_turn,
        ), reverse=True)
        lines = []
        remaining = max_chars
        for entry_id, entry in ordered:
            if separate_active_clocks and isinstance(entry.fact, Clock) and entry.progress < entry.fact.segments:
                continue
            line = json.dumps({entry_id: entry.model_dump(exclude_none=True)}, ensure_ascii=False)
            if len(line) + 1 <= remaining:
                lines.append(line)
                remaining -= len(line) + 1
        return "\n".join(lines)


class RecordWorldEntry(WorldModel):
    """Create or replace a complete private fact using a stable ID and an established fictional basis. Preserve existing links when updating. Publish observations separately with reveal_world_entry."""

    entry_id: WorldID
    fact: WorldFact
    basis: Note

    def apply(self, state: GameState) -> WorldEntry:
        world = state.world
        old = world.entries.get(self.entry_id)
        if old and old.fact.kind != self.fact.kind:
            raise ValueError("An established entry cannot change kind.")
        if isinstance(self.fact, Clock) and old and old.fact.segments != self.fact.segments:
            raise ValueError("An established clock cannot change size.")
        # 重述人物或线索时常只改性格/描述；只有显式传空才能解除已确认的关联。
        retained = {}
        if old:
            for field in ("links", "actor_id", "evidence_id"):
                if hasattr(old.fact, field) and field not in self.fact.model_fields_set:
                    retained[field] = getattr(old.fact, field)
        fact = self.fact.model_copy(update=retained, deep=True)
        world.validate_links(self.entry_id, fact.links)
        if isinstance(fact, NPC) and fact.actor_id:
            actors = state.encounter.combatants if state.encounter else {}
            if fact.actor_id not in state.scene_actors and fact.actor_id not in actors:
                if not old or old.fact.actor_id != fact.actor_id:
                    raise ValueError("actor_id must identify an established rules actor.")
        if isinstance(fact, Clue) and fact.evidence_id:
            if not any(item.evidence_id == fact.evidence_id for item in state.evidence_records):
                raise ValueError("evidence_id must identify established party evidence.")
        progress = old.progress if old else None
        if isinstance(fact, Clock) and progress is None:
            progress = 0
        return WorldEntry(
            fact=fact, basis=self.basis, updated_turn=state.turn_number + 1,
            discovery=old.discovery if old else None, progress=progress,
        )


def clock_event_excerpt(event) -> str:
    if event.type == "world_updated" and event.payload.get("discovery_published"):
        return event.content
    if (event.payload.get("visibility") == "hidden" or event.payload.get("turn_status") in {"failed", "rules_feedback"}
            or event.payload.get("adventure_id")):
        return ""
    if event.type in {"assistant_response", "skill_check", "search_recorded", "evidence_recorded", "time_advanced",
                      "scene_changed", "attack_resolved", "spell_cast", "item_used", "encounter_ended", "encounter_started",
                      "inventory_item_added", "log_entry", "chapter_recorded", "major_experience_recorded"}:
        return event.content.strip() or event.summary.strip()
    return ""


def clock_sources(state: GameState):
    """最近一个已结束回合与当前回合可核对的事件，排除玩家意图、隐藏和失败收据。"""
    actions = 0
    sources = []
    for event in reversed(state.timeline):
        if event.type == "player_action":
            actions += 1
            if actions >= 2:
                break
            continue
        if clock_event_excerpt(event):
            sources.append(event)
    return sources


def agenda_context(state: GameState, *, can_advance: bool = True) -> str:
    clocks = [(key, entry) for key, entry in state.world.entries.items()
              if isinstance(entry.fact, Clock) and entry.progress < entry.fact.segments]
    if not clocks:
        return ""
    # 所有活跃时钟都参与核查，与其他世界条目的相关性排序、篇幅预算独立。
    lines = ["DM 私有议程：在最终叙述前逐项核查时钟。"]
    if can_advance:
        lines.append("只在触发事件已经发生时串行调用 advance_world_clock。传实际旧刻度、具体 basis 与清单或成功工具"
                     "返回的 source_event_id（逐字 source_quote 可选）。没有来源就暂缓；不得把工具调用 ID 或玩家意图当成事件。"
                     "一次事件每个时钟仅计一次。")
    else:
        lines.append("本次阶段/意图没有时钟写权限，仅供 DM 了解局势。")
    events = clock_sources(state)[:6]
    for key, entry in clocks:
        # 字词重合只帮助寻找证据，是否真的符合触发条件仍由 DM 判断。
        terms = set(re.findall(r"(?=([\u4e00-\u9fff]{2}))|([a-z]{3,})", entry.fact.trigger.lower()))
        words = {a or b for a, b in terms} - {"每次", "完成", "一次", "一格", "推进", "之后", "队伍"}
        used = {e.payload.get("source_event_id") for e in state.timeline if e.payload.get("clock_id") == key}
        matches = [e.event_id for e in events if e.event_id not in used
                   and any(word in clock_event_excerpt(e).lower() for word in words)]
        lines.append(f"- {key} | {entry.fact.title} | {entry.progress}/{entry.fact.segments} | {entry.fact.trigger}"
                     f" | 待核对：{', '.join(matches) or '无词面匹配，可核对新的工具收据'}")
    lines.append("近期可核对事件（ID 与原文）：")
    for event in events:
        lines.append(f"- {event.event_id} | {clock_event_excerpt(event)[:650]}")
    return "\n".join(lines)


class AdvanceWorldClock(WorldModel):
    """Advance a clock after its fictional trigger occurs. Use the observed starting progress. Cite the source_event_id from the agenda or a successful tool's clock_evidence; source_quote optionally selects an exact passage."""

    entry_id: WorldID
    expected_progress: int = Field(ge=0, le=23)
    steps: int = Field(ge=1, le=24)
    basis: Note
    source_event_id: Title | None = None
    source_quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=240)] | None = None

    def apply(self, state: GameState) -> WorldEntry:
        entry = state.world.require(self.entry_id)
        if not isinstance(entry.fact, Clock) or entry.progress != self.expected_progress:
            raise ValueError("Clock kind or expected progress does not match.")
        if self.source_event_id or self.source_quote:
            source = next((event for event in clock_sources(state) if event.event_id == self.source_event_id), None)
            if not source or (self.source_quote and self.source_quote not in clock_event_excerpt(source)):
                raise ValueError("Cite an exact quote from an eligible recent event.")
            if any(event.type == "world_updated" and event.payload.get("clock_id") == self.entry_id
                   and event.payload.get("source_event_id") == self.source_event_id for event in state.timeline):
                raise ValueError("This event has already advanced this clock.")
        progress = self.expected_progress + self.steps
        if progress > entry.fact.segments:
            raise ValueError("Advance exceeds the clock size.")
        return entry.model_copy(update={"progress": progress, "basis": self.basis, "updated_turn": state.turn_number + 1})


class RevealWorldEntry(WorldModel):
    """Publish only the title and cumulative observations actually learned by the party. Private names, motives and links stay in the DM record."""

    entry_id: WorldID
    title: Title
    summary: Note

    def apply(self, state: GameState) -> WorldEntry:
        entry = state.world.require(self.entry_id)
        discovery = (entry.discovery.model_copy(update={"title": self.title, "summary": self.summary})
                     if entry.discovery else Discovery(title=self.title, summary=self.summary))
        return entry.model_copy(update={"discovery": discovery, "updated_turn": state.turn_number + 1})


class LookupWorldEntry(WorldModel):
    """Read private campaign entries by stable ID or part of a title. An exact ID returns that one record."""

    query: Title

    def search(self, world: CampaignWorld) -> dict:
        term = self.query.casefold()
        matches = [key for key, entry in world.entries.items()
                   if term in key or term in entry.fact.title.casefold()
                   or (entry.discovery and term in entry.discovery.title.casefold())]
        if term in world.entries:
            matches = [term]
        return {"count": len(matches), "entries": {
            key: world.entries[key].model_dump(mode="json", exclude_none=True) for key in matches[:5]
        }}


WORLD_WRITES = {
    "record_world_entry": RecordWorldEntry,
    "advance_world_clock": AdvanceWorldClock,
    "reveal_world_entry": RevealWorldEntry,
}
WORLD_TOOLS = {**WORLD_WRITES, "lookup_world_entry": LookupWorldEntry}
