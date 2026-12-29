"""战役世界的存档契约、确定性工具与 DM 私有上下文。"""

from __future__ import annotations

from typing import Annotated, Literal, TYPE_CHECKING
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

if TYPE_CHECKING:
    from models import GameState


WorldID = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class WorldModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fact(WorldModel):
    title: Title
    summary: Note
    links: list[WorldID] = Field(default_factory=list, max_length=16)


class NPC(Fact):
    kind: Literal["npc"]
    motive: Note
    attitude: Note
    actor_id: Title | None = None


class Faction(Fact):
    kind: Literal["faction"]
    goal: Note
    attitude: Note
    standing: int = Field(default=0, ge=-5, le=5)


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


WorldFact = Annotated[NPC | Faction | Location | Secret | Clue | Clock | Quest, Field(discriminator="kind")]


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


class PreparedEncounterEnemy(WorldModel):
    monster_id: WorldID
    name: Title
    challenge_rating: str = Field(default="1/4", max_length=16)
    count: int = Field(ge=1, le=12)


class PreparedEncounter(WorldModel):
    encounter_id: WorldID
    title: Title
    location_id: WorldID
    summary: Note
    target_difficulty: Literal["low", "moderate", "high"] = "moderate"
    computed_difficulty: str = Field(default="", max_length=32)
    difficulty_label: str = Field(default="", max_length=32)
    encounter_xp: int = Field(default=0, ge=0)
    enemies: list[PreparedEncounterEnemy] = Field(min_length=1, max_length=6)
    updated_turn: int = Field(default=0, ge=0)


class CampaignWorld(WorldModel):
    entries: dict[WorldID, WorldEntry] = Field(default_factory=dict)
    prepared_encounters: dict[WorldID, PreparedEncounter] = Field(default_factory=dict)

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

    def _neighbors(self, keys: set[str]) -> set[str]:
        found: set[str] = set()
        for key in keys:
            entry = self.entries.get(key)
            if entry:
                found.update(entry.fact.links)
        for other_id, other in self.entries.items():
            if other_id not in keys and any(link in keys for link in other.fact.links):
                found.add(other_id)
        return found - keys

    @staticmethod
    def _format_entry_line(entry_id: str, entry: WorldEntry) -> str:
        fact = entry.fact
        parts = [f"- [{entry_id}] {fact.title}"]
        if isinstance(fact, NPC):
            parts.append(f"（NPC｜态度：{fact.attitude}｜动机：{fact.motive}）")
        elif isinstance(fact, Faction):
            parts.append(f"（势力｜声望：{fact.standing:+d}｜态度：{fact.attitude}｜目标：{fact.goal}）")
        elif isinstance(fact, Quest):
            status_zh = {"open": "进行中", "completed": "已完成", "failed": "已失败"}.get(fact.status, fact.status)
            parts.append(f"（任务｜{status_zh}）")
        elif isinstance(fact, Clock):
            parts.append(f"（时钟 {entry.progress}/{fact.segments}｜触发：{fact.trigger}）")
        elif isinstance(fact, Location):
            parts.append("（地点）")
        elif isinstance(fact, Secret):
            parts.append("（秘密）")
        elif isinstance(fact, Clue):
            parts.append("（线索）")
        parts.append(f"：{fact.summary}")
        if fact.links:
            parts.append(f" [关联: {', '.join(fact.links)}]")
        if entry.discovery:
            parts.append(f" [玩家已知: {entry.discovery.title}]")
        return "".join(parts)

    def focus_ids(self, user_input: str, limit: int = 8) -> list[str]:
        """提取本轮玩家输入直接提及及 1-hop 关联的世界档案条目 ID，供提示词尾部做近因注意力引导。"""
        if not self.entries:
            return []
        query = (user_input or "").casefold()
        if not query:
            return []
        mentioned = {
            key for key, entry in self.entries.items()
            if (
                key in query
                or entry.fact.title.casefold() in query
                or (entry.discovery and entry.discovery.title.casefold() in query)
            )
        }
        if not mentioned:
            return []
        hop1 = self._neighbors(mentioned)
        ordered = [*sorted(mentioned), *sorted(hop1 - mentioned)]
        return ordered[: max(1, int(limit or 8))]

    def context(self, user_input: str, max_chars: int, *, separate_active_clocks: bool = False) -> str:
        # 2-hop 联想检索：按相关性挑选预算内的条目，再在各分组内按稳定 entry_id 排序输出，避免每轮发言打乱顺序导致 KV Cache 失效。
        if not self.entries or max_chars <= 0:
            return ""
        query = (user_input or "").casefold()
        mentioned = {
            key for key, entry in self.entries.items()
            if (query and (
                key in query
                or entry.fact.title.casefold() in query
                or (entry.discovery and entry.discovery.title.casefold() in query)
            ))
        }
        hop1 = self._neighbors(mentioned)
        hop2 = self._neighbors(mentioned | hop1)

        def rank(pair: tuple[str, WorldEntry]) -> tuple[int, int, int, int, int]:
            key, entry = pair
            is_open_quest = int(isinstance(entry.fact, Quest) and entry.fact.status == "open")
            return (
                int(key in mentioned),
                int(key in hop1),
                int(key in hop2),
                is_open_quest,
                entry.updated_turn,
            )

        ordered = sorted(self.entries.items(), key=rank, reverse=True)
        groups: dict[str, list[tuple[str, str]]] = {
            "【开放任务】": [],
            "【势力与人物】": [],
            "【地点、秘密与线索】": [],
            "【私有时钟】": [],
        }

        remaining = max_chars
        for entry_id, entry in ordered:
            fact = entry.fact
            if separate_active_clocks and isinstance(fact, Clock) and (entry.progress or 0) < fact.segments:
                continue
            line = self._format_entry_line(entry_id, entry)
            if isinstance(fact, Quest):
                bucket = "【开放任务】"
            elif isinstance(fact, (Faction, NPC)):
                bucket = "【势力与人物】"
            elif isinstance(fact, Clock):
                bucket = "【私有时钟】"
            else:
                bucket = "【地点、秘密与线索】"
            # Reserve header cost the first time a bucket is used
            header_cost = (len(bucket) + 1) if not groups[bucket] else 0
            line_cost = len(line) + 1 + header_cost
            if line_cost <= remaining:
                groups[bucket].append((entry_id, line))
                remaining -= line_cost

        sections: list[str] = []
        for title in ("【开放任务】", "【势力与人物】", "【地点、秘密与线索】", "【私有时钟】"):
            if groups[title]:
                sorted_lines = [line for _eid, line in sorted(groups[title], key=lambda item: item[0])]
                sections.append(title + "\n" + "\n".join(sorted_lines))
        return "\n".join(sections)

    def entry_lines_snapshot(self, *, separate_active_clocks: bool = True) -> dict[str, str]:
        """返回按稳定 entry_id 排序的单条世界档案快照，供跨回合热会话仅同步新增/变更条目增量。"""
        out: dict[str, str] = {}
        for entry_id, entry in sorted(self.entries.items()):
            fact = entry.fact
            if separate_active_clocks and isinstance(fact, Clock) and (entry.progress or 0) < fact.segments:
                continue
            out[entry_id] = self._format_entry_line(entry_id, entry)
        return out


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
        if isinstance(self.fact, Clock) and old and old.progress is not None and self.fact.segments < old.progress:
            raise ValueError("Clock segments cannot be smaller than current progress.")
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


def agenda_context(state: GameState, *, can_advance: bool = True, can_record: bool = True) -> str:
    """DM 私有议程：列出活跃与刚满格的时钟，以及后台已按 XP 预算验算的预备遭遇草稿。"""
    all_clocks = [(key, entry) for key, entry in state.world.entries.items() if isinstance(entry.fact, Clock)]
    lines = []
    if all_clocks:
        clocks = [(key, entry) for key, entry in all_clocks if entry.progress < entry.fact.segments]
        filled = [(key, entry) for key, entry in all_clocks
                  if entry.progress >= entry.fact.segments and entry.updated_turn >= state.turn_number - 1]
        if clocks:
            if can_advance:
                lines.append("DM 私有时钟：当对应触发条件在剧情中成立时，调用 advance_world_clock 推进。")
            else:
                lines.append("当前阶段没有时钟写权限，以下时钟仅供了解局势：")
            for key, entry in clocks:
                lines.append(f"- {key} | {entry.fact.title} | {entry.progress}/{entry.fact.segments} | 触发：{entry.fact.trigger}")
        for key, entry in filled:
            lines.append(f"- 后果到期：{key} | {entry.fact.title} 已满 {entry.fact.segments}/{entry.fact.segments} | {entry.fact.summary[:200]}")
        if not clocks and can_record:
            lines.append("当前没有未满时钟。若威胁仍在延续，可用 record_world_entry 登记新的后续时钟。")

    in_combat = bool(state.encounter and state.encounter.active)
    if state.world.prepared_encounters and not in_combat:
        enc_items = sorted(
            state.world.prepared_encounters.values(),
            key=lambda item: item.updated_turn,
            reverse=True,
        )[:3]
        if lines:
            lines.append("")
        lines.append("DM 幕后预备遭遇（已按 2024 XP 预算校验，仅在玩家进入对应地点且冲突自然爆发时选用）：")
        for enc in enc_items:
            loc_entry = state.world.entries.get(enc.location_id)
            loc_label = f"{loc_entry.fact.title}({enc.location_id})" if loc_entry else enc.location_id
            roster = "、".join(
                f"{g.name}[{g.monster_id}, CR {g.challenge_rating}]x{g.count}" for g in enc.enemies
            )
            diff_text = enc.difficulty_label or enc.computed_difficulty or enc.target_difficulty
            lines.append(
                f"- {enc.encounter_id} | {enc.title} @ {loc_label} | 难度：{diff_text}（{enc.encounter_xp} XP） | 编制：{roster} | 契机：{enc.summary}"
            )
    return "\n".join(lines)


class AdvanceWorldClock(WorldModel):
    """Advance a clock after its fictional trigger occurs."""

    entry_id: WorldID
    steps: int = Field(default=1, ge=1, le=24)
    basis: Note
    expected_progress: int | None = Field(default=None, ge=0, le=23)

    def apply(self, state: GameState) -> WorldEntry:
        entry = state.world.require(self.entry_id)
        if not isinstance(entry.fact, Clock):
            raise ValueError("Target world entry is not a clock.")
        if self.expected_progress is not None and entry.progress != self.expected_progress:
            raise ValueError("Clock expected progress does not match.")
        progress = (entry.progress or 0) + self.steps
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
