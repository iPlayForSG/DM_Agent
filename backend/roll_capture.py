"""请求局部的骰点观察；记录真实随机结果，不修改 GameState。"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

from models import RollRecord
from turn_stream import emit_turn_stream_event


@dataclass
class RollCapture:
    records: list[RollRecord] = field(default_factory=list)


_capture: ContextVar[RollCapture | None] = ContextVar("roll_capture", default=None)
_metadata: ContextVar[dict] = ContextVar("roll_metadata", default={})
_touched: ContextVar[list | None] = ContextVar("touched_rolls", default=None)
_last_test: ContextVar[RollRecord | None] = ContextVar("last_test", default=None)
_last_roll: ContextVar[RollRecord | None] = ContextVar("last_roll", default=None)


@contextmanager
def capture_rolls(initial=()):
    parent = _capture.get()
    capture = RollCapture([item.model_copy(deep=True) for item in initial])
    initial_ids = {item.record_id for item in capture.records}
    token = _capture.set(capture)
    last_token = _last_roll.set(None)
    test_token = _last_test.set(None)
    try:
        yield capture
    finally:
        _last_roll.reset(last_token)
        _last_test.reset(test_token)
        _capture.reset(token)
        if parent is not None:
            for rec in capture.records:
                if rec.record_id in initial_ids:
                    continue
                existing = next((i for i, e in enumerate(parent.records) if e.record_id == rec.record_id), None)
                if existing is None:
                    parent.records.append(rec)
                else:
                    parent.records[existing] = rec


@contextmanager
def dice_context(**metadata):
    token = _metadata.set({**_metadata.get(), **metadata})
    try:
        yield
    finally:
        _metadata.reset(token)


def record_roll(*, record_id=None, expression, dice, kept, modifier, total, detail, roll_mode="normal"):
    capture = _capture.get()
    if capture is None:
        return
    record = RollRecord(
        record_id=record_id or uuid4().hex, expression=expression, dice=list(dice), kept=list(kept),
        modifier=modifier, total=total, detail=detail, roll_mode=roll_mode, **_metadata.get(),
    )
    existing = next((i for i, entry in enumerate(capture.records) if entry.record_id == record.record_id), None)
    if existing is None:
        capture.records.append(record)
    else:
        capture.records[existing] = record
    if _touched.get() is not None:
        _touched.get().append(record)
    if record.kind in {'attack', 'skill', 'save'}:
        _last_test.set(record)
    _last_roll.set(record)
    emit_turn_stream_event("roll.recorded", {"roll_records": [record.model_dump(mode="json")]})


def annotate_test_roll(**values):
    token = _last_roll.set(_last_test.get())
    try:
        annotate_last_roll(**values)
    finally:
        _last_roll.reset(token)


def annotate_last_roll(**values):
    record = _last_roll.get()
    if record is None or _capture.get() is None:
        return
    for key, value in values.items():
        setattr(record, key, value)
    emit_turn_stream_event("roll.recorded", {"roll_records": [record.model_dump(mode="json")]})


@contextmanager
def tool_roll_context(**metadata):
    capture = _capture.get()
    touched = []
    token = _touched.set(touched)
    outcome = {"ok": False}
    with dice_context(**metadata):
        try:
            yield outcome
        except BaseException as exc:
            from langgraph.errors import GraphInterrupt
            outcome['interrupted'] = isinstance(exc, GraphInterrupt)
            raise
        finally:
            if capture:
                for record in touched:
                    record.tool_status = "pending" if outcome.get('interrupted') else "succeeded" if outcome["ok"] else "failed"
            _touched.reset(token)


def settle_rolls(records, turn_status):
    settlement = {"completed": "committed", "failed": "rolled_back", "rules_feedback": "rolled_back"}.get(turn_status, "pending")
    return [record.model_copy(update={"settlement": "not_applied" if record.tool_status == "failed" else settlement})
            for record in records]
