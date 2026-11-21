"""已提交里程碑的后台准备工作；缓存可丢弃，采用收据随游戏一起回滚。"""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from threading import Lock

from adventure_preparation import PreparationProposal, generate_proposal, stage_proposal, validate_proposal
from models import GameState, SessionEvent


def preparation_key(state: GameState) -> str:
    hook = state.campaign.selected_adventure()
    if not hook or not state.campaign.setup_complete:
        return ""
    # 同一冒险的重选、章末重写可有相同标题和章节号，时间线事件 ID 标识真正的剧情分支。
    milestone = next((
        event.event_id for event in reversed(state.timeline)
        if (event.type == "chapter_recorded" and event.payload.get("status") == "completed")
        or (event.type in {"assistant_response", "adventure_selected"}
            and event.payload.get("adventure_id") == hook.adventure_id)
    ), "")
    identity = [state.game_id, state.created_at, hook.adventure_id, milestone,
                [chapter.model_dump() for chapter in state.campaign.completed_chapters]]
    return sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def already_adopted(state: GameState, key: str) -> bool:
    return any(event.type == "preparation_adopted" and event.payload.get("key") == key
               for event in reversed(state.timeline))


@dataclass
class PendingProposal:
    proposal: PreparationProposal
    history_length: int
    last_event_id: str
    # 包含本提案将修改及引用的条目。玩家在准备期间结算的新事实优先。
    original_entries: dict

    def matches(self, state: GameState) -> bool:
        # 同一章内重写旧消息时，里程碑可能相同。用生成时的事件前缀防止采用被撤销剧情的提案。
        if self.history_length and (
            len(state.timeline) < self.history_length
            or state.timeline[self.history_length - 1].event_id != self.last_event_id
        ):
            return False
        return all(state.world.entries.get(ref) == original for ref, original in self.original_entries.items())


class PreparationQueue:
    def __init__(self):
        self._ready: OrderedDict[str, PendingProposal] = OrderedDict()
        self._requested: OrderedDict[str, None] = OrderedDict()
        self._tasks: dict[str, asyncio.Task] = {}
        self._lock = Lock()
        self._slots = asyncio.Semaphore(2)

    def offer(self, state: GameState, proposal: PreparationProposal) -> None:
        key = preparation_key(state)
        if not key or state.pending_turn:
            raise ValueError("Preparation requires a committed adventure.")
        validate_proposal(state, proposal)
        ids = {ref for command in proposal.entries for ref in (command.entry_id, *command.fact.links)}
        original_entries = {
            ref: state.world.entries[ref].model_copy(deep=True) if ref in state.world.entries else None
            for ref in ids
        }
        with self._lock:
            self._ready[key] = PendingProposal(proposal.model_copy(deep=True), len(state.timeline),
                                               state.timeline[-1].event_id if state.timeline else "", original_entries)
            self._ready.move_to_end(key)
            if len(self._ready) > 64:
                self._ready.popitem(last=False)

    def schedule(self, state: GameState, model_factory) -> None:
        key = preparation_key(state)
        if not state.campaign.preparation_enabled or not key or state.pending_turn or already_adopted(state, key):
            return
        with self._lock:
            if key in self._ready and not self._ready[key].matches(state):
                del self._ready[key]
            if key in self._ready or key in self._tasks:
                return
            if key in self._requested:
                return
            self._requested[key] = None
            if len(self._requested) > 64:
                self._requested.popitem(last=False)
            snapshot = state.model_copy(deep=True)
            self._tasks[key] = asyncio.create_task(self._generate(key, snapshot, model_factory))

    async def _generate(self, key, snapshot, model_factory):
        try:
            def build():
                self.offer(snapshot, generate_proposal(snapshot, model_factory()))
            for attempt in range(2):
                try:
                    async with self._slots:
                        await asyncio.to_thread(build)
                    return
                except Exception as exc:
                    # 内容校验已经有一次模型纠错。其余故障也只能在本次里程碑内重试一次。
                    logging.getLogger(__name__).warning("Adventure preparation failed (%s)", type(exc).__name__)
                    if isinstance(exc, ValueError) or attempt:
                        return
                    await asyncio.sleep(5)
        finally:
            with self._lock:
                self._tasks.pop(key, None)

    def stage(self, state, execute):
        key = preparation_key(state)
        if not key or already_adopted(state, key):
            return None
        with self._lock:
            pending = self._ready.get(key)
        if pending is None:
            return None
        try:
            if not pending.matches(state):
                raise ValueError("Preparation was overtaken by committed world changes.")
            candidate, receipts = stage_proposal(state, pending.proposal, execute)
        except ValueError:
            with self._lock:
                if self._ready.get(key) is pending:
                    del self._ready[key]
            return None
        # 缓存不能在此消费：interrupt、回滚或 CAS 冲突后同一提案仍可安全重试。
        receipt = SessionEvent(type="preparation_adopted", summary="冒险准备已采用",
                               payload={"visibility": "hidden", "key": key, "entries": len(receipts)})
        candidate.timeline.append(receipt)
        return candidate, receipt, receipts
