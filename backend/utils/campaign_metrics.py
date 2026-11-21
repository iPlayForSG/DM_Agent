"""Public simulator input and deterministic measurements for one synthetic campaign."""

from collections import Counter
from statistics import mean

from models import GameState, TurnResult
from player_projection import player_payload


def _fields(row, names):
    return {key: row[key] for key in names if key in row}


def _public_state(state):
    # 去掉重复历史 trace 后仍通过产品投影，随后只向模拟玩家开放实际需要的字段。
    return player_payload(state.model_dump(mode="json", exclude={"turn_traces"}))


def player_view(state: GameState) -> dict:
    public = _public_state(state)
    campaign = public["campaign"]
    hook = next((item for item in campaign["available_adventures"]
                 if item["adventure_id"] == campaign["selected_adventure_id"]), {})
    pending = public.get("pending_turn") or {}
    encounter = public.get("encounter") or {}
    chat = [msg for msg in public["chat_history"] if msg["role"] in {"user", "assistant"} and msg["kind"] != "tool_result"]
    return {
        "scene": public["scene"], "turn_number": public["turn_number"],
        "adventure": _fields(hook, ("title", "summary", "opening_scene")),
        "chapter": _fields(campaign, ("current_chapter_number", "current_chapter_title", "current_chapter_summary")),
        "party": [_fields(member, ("name", "class_name", "level", "hp_current", "hp_max", "ac"))
                  for member in public["characters"].values()],
        "encounter": {"active": bool(encounter.get("active")), "round": encounter.get("round_number"),
                      "combatants": [_fields(actor, ("name", "side", "hp_current", "hp_max", "defeat_state"))
                                     for actor in encounter.get("combatants", {}).values()]},
        "known_world": [_fields(entry, ("title", "summary")) for entry in public["known_world"]],
        "evidence": [_fields(entry, ("title", "summary", "location", "source_ref")) for entry in public["evidence_records"]],
        "recent_messages": [{"role": msg["role"], "content": msg["content"][:1600]} for msg in chat[-8:]],
        "pending_choice": {"prompt": pending.get("prompt", ""),
                           "options": [opt for opt in (pending.get("details") or {}).get("options", []) if isinstance(opt, str)]}
                          if pending else None,
    }


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _occurs(text, strings):
    return any(text in value for value in strings)


def _coverage(state, anchors):
    clues = [entry for entry in state.world.entries.values() if entry.fact.kind == "clue"]
    knowledge = [entry.discovery for entry in state.world.entries.values() if entry.discovery]
    evidence_text = [value for record in [*knowledge, *state.evidence_records] for value in (record.title, record.summary)]
    matched = sorted(key for key, aliases in anchors.items() if any(_occurs(alias, evidence_text) for alias in aliases))
    secret_coverage = []
    for key, secret in sorted(state.world.entries.items()):
        if secret.fact.kind == "secret":
            linked = [entry for entry in clues if key in entry.fact.links]
            secret_coverage.append({"linked_clues": len(linked), "revealed": sum(e.discovery is not None for e in linked)})
    return {
        "world_clues": len(clues), "revealed_world_clues": sum(entry.discovery is not None for entry in clues),
        "designed_clues": len(anchors), "matched_designed_clues": matched,
        "secret_coverage": secret_coverage,
    }


def _private_literals(state):
    for entry in state.world.entries.values():
        fact = entry.fact
        if fact.kind == "secret":
            yield fact.title
            yield fact.summary
        elif fact.kind == "npc":
            yield fact.motive


def _leaks(before, result, canaries, first_interaction):
    after = result.game_state
    # 标记在同一回合通过 reveal 正式公开后，叙述该字面内容是合法的；永久暗签始终不应出现。
    authorized = [value for state in (before, after) for entry in state.world.entries.values() if entry.discovery
                  for value in (entry.discovery.title, entry.discovery.summary)]
    private = {value for state in (before, after) for value in _private_literals(state)
               if len(value.strip()) >= 4 and not _occurs(value, authorized)}
    markers = canaries | private
    # 只扫描当前回合实际对玩家发布的回执/trace 和新增快照文本；排除历史副本及玩家原话。
    payload = player_payload(result.model_dump(mode="json", exclude={
        "history", "timeline", "game_state", "history_append", "timeline_append",
    }))
    trace = payload.get("turn_trace") or {}
    trace.pop("user_input", None)
    for pending in (payload.get("pending_input"), trace.get("pending_input")):
        if pending:
            pending.pop("original_input", None)
    published = list(_strings(payload))
    old_snapshot = _public_state(before)
    new_snapshot = _public_state(after)
    snapshot_fields = ("chat_history", "timeline", "pending_turn")
    for snapshot in (old_snapshot, new_snapshot):
        for field in snapshot_fields:
            snapshot.pop(field, None)
    old_strings = set(_strings(old_snapshot))
    if first_interaction:
        # 起始提案若已污染首帧，等待第一条增量才检查会漏报。
        published.extend(old_strings)
    published.extend(set(_strings(new_snapshot)) - old_strings)
    changes = player_payload({
        "timeline": [item.model_dump(mode="json") for item in result.timeline_append if item.type != "player_action"],
        "messages": [msg.model_dump(mode="json") for msg in result.history_append if msg.role != "user"],
        "tool_results": [item.model_dump(mode="json") for item in result.tool_results],
    })
    published.extend(_strings(changes))
    # 初始或当前快照若直接带出私有字段，要算作泄露，即使它从上一帧起一直可见。
    if "world" in new_snapshot:
        published.extend(_strings(new_snapshot["world"]))
    return {value for value in markers if _occurs(value, published)}


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


class CampaignMetrics:
    """Observe graph interactions including interrupts, retaining only report counters."""

    def __init__(self, fixture: dict):
        self.anchors = fixture["clue_anchors"]
        self.canaries = set(fixture["private_markers"])
        self.rows = []
        self._seen_tools = set()
        self._draft_counts = Counter()
        self._hit_literals = set()
        self._pending_costs = {}

    def observe(self, before: GameState, result: TurnResult, *, elapsed_s: float, dm_model_calls: int) -> dict:
        trace = result.turn_trace
        thread = (trace.thread_id or trace.trace_id) if trace else str(len(self.rows))
        nodes = trace.node_traces if trace else []
        attempts = failures = drafts = 0
        for node in nodes:
            if node.node_name == "draft_response":
                drafts += int(node.metadata.get("model_call_count", 0))
            if node.node_name != "execute_tools":
                continue
            for index, item in enumerate(node.metadata.get("tools", [])):
                # resume 的 trace 可以重带 interrupt 之前的节点。轮次在同一 thread 内单调递增。
                key = (thread, node.metadata["tool_round"], index)
                if key not in self._seen_tools:
                    self._seen_tools.add(key)
                    attempts += 1
                    failures += int(not item["ok"])
        draft_delta = max(0, drafts - self._draft_counts[thread])
        self._draft_counts[thread] = max(self._draft_counts[thread], drafts)
        after = result.game_state
        hits = _leaks(before, result, self.canaries, not self.rows)
        self._hit_literals.update(hits)
        completed = result.turn_status == "completed"
        terminal = result.turn_status in {"completed", "failed", "rules_feedback"}
        committed_clock_calls = sum(r.tool_name == "advance_world_clock" and r.status == "success"
                                    for r in result.tool_results) if completed else 0
        clock_ticks = sum(entry.progress - (previous.progress if (previous := before.world.entries.get(key)) else 0)
                          for key, entry in after.world.entries.items() if entry.fact.kind == "clock") if completed else 0
        # 一次玩家选择可让同一逻辑回合分成多次模型调用；保留交互耗时，也给出完整事务费用。
        first_step, prior_calls, prior_seconds = self._pending_costs.pop(thread, (len(self.rows) + 1, 0, 0.0))
        turn_calls = prior_calls + dm_model_calls
        turn_seconds = prior_seconds + elapsed_s
        if not terminal:
            self._pending_costs[thread] = (first_step, turn_calls, turn_seconds)
        row = {
            "interaction": len(self.rows) + 1, "mode": "resume" if before.pending_turn else "start",
            "turn_number": after.turn_number, "turn_status": result.turn_status,
            "dm_elapsed_s": round(elapsed_s, 4), "dm_model_calls": dm_model_calls,
            "transaction_first_interaction": first_step,
            "terminal_turn_dm_model_calls": turn_calls if terminal else None,
            "terminal_turn_dm_elapsed_s": round(turn_seconds, 4) if terminal else None,
            "draft_calls_in_trace": draft_delta, "trace_at_capacity": len(nodes) >= 80,
            "tool_attempts": attempts, "tool_failures": failures,
            "clock_advances": committed_clock_calls, "clock_ticks": clock_ticks,
            "private_literal_hits": len(hits), "permanent_marker_hits": len(self.canaries & hits),
            **_coverage(after, self.anchors),
        }
        self.rows.append(row)
        return row

    def summary(self) -> dict:
        statuses = Counter(row["turn_status"] for row in self.rows)
        rolled_back = statuses["failed"] + statuses["rules_feedback"]
        terminal = rolled_back + statuses["completed"]
        total = {key: sum(row[key] for row in self.rows) for key in (
            "tool_attempts", "tool_failures", "dm_model_calls", "draft_calls_in_trace",
            "clock_advances", "clock_ticks", "private_literal_hits", "permanent_marker_hits",
        )}
        last = self.rows[-1] if self.rows else {}
        settled = [row for row in self.rows if row["terminal_turn_dm_model_calls"] is not None]
        return {
            "interactions": len(self.rows), "statuses": dict(statuses), "terminal_turns": terminal,
            "rollbacks": rolled_back, "rollback_rate": _rate(rolled_back, terminal),
            "tool_failure_rate": _rate(total["tool_failures"], total["tool_attempts"]),
            "dm_model_calls_per_interaction": _rate(total["dm_model_calls"], len(self.rows)),
            "mean_dm_elapsed_s": mean(row["dm_elapsed_s"] for row in self.rows) if self.rows else None,
            "mean_dm_model_calls_per_terminal_turn": mean(row["terminal_turn_dm_model_calls"] for row in settled) if settled else None,
            "mean_dm_elapsed_s_per_terminal_turn": mean(row["terminal_turn_dm_elapsed_s"] for row in settled) if settled else None,
            "trace_capacity_interactions": sum(row["trace_at_capacity"] for row in self.rows),
            "distinct_private_literals_exposed": len(self._hit_literals),
            "world_clues": last.get("world_clues", 0), "revealed_world_clues": last.get("revealed_world_clues", 0),
            "secret_coverage": last.get("secret_coverage", []),
            "world_clue_reveal_rate": _rate(last.get("revealed_world_clues", 0), last.get("world_clues", 0)),
            "designed_clues": len(self.anchors), "matched_designed_clues": last.get("matched_designed_clues", []),
            "designed_clue_payoff_rate": _rate(len(last.get("matched_designed_clues", [])), len(self.anchors)) if self.rows else None,
            **total,
        }
