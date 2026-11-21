import json
from pathlib import Path
import sys
import unittest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from models import AdventureHook, ChatMessage, EvidenceRecord, GameState, NodeTrace, PendingTurnState, ToolResult, TurnResult, TurnTrace
from utils.campaign_metrics import CampaignMetrics, player_view
from world_state import RecordWorldEntry, RevealWorldEntry


def write(state, entry_id, fact):
    command = RecordWorldEntry(entry_id=entry_id, fact=fact, basis="合成世界底稿")
    state.world.entries[entry_id] = command.apply(state)


def reveal(state, entry_id, title, summary):
    command = RevealWorldEntry(entry_id=entry_id, title=title, summary=summary)
    state.world.entries[entry_id] = command.apply(state)


def tool_node(tool_round, name, ok):
    return NodeTrace(node_name="execute_tools", metadata={"tool_round": tool_round, "tools": [
        {"tool_name": name, "ok": ok},
    ]})


class CampaignMetricTests(unittest.TestCase):
    def setUp(self):
        self.fixture = {"private_markers": ["永密暗签"], "clue_anchors": {"c-key": ["青铜碎钥匙"], "c-rope": ["蓝麻绳结"]}}
        self.metrics = CampaignMetrics(self.fixture)
        self.state = GameState(game_id="synthetic-metrics")

    def observe(self, result):
        return self.metrics.observe(self.state, result, elapsed_s=1.25, dm_model_calls=2)

    def test_non_dm_actors_only_receive_public_data_and_concrete_choice(self):
        shown = AdventureHook(title="锈钥匙", summary="渡河寻找钥匙。")
        self.state.campaign.available_adventures = [shown, AdventureHook(title="不公开的备用任务", summary="备用")]
        self.state.campaign.selected_adventure_id = shown.adventure_id
        write(self.state, "hidden-id", {"kind": "npc", "title": "内应代号", "summary": "幕后资料",
                                       "motive": "秘密动机", "attitude": "谨慎"})
        reveal(self.state, "hidden-id", "桥工", "她修好了桥。")
        self.state.chat_history = [ChatMessage(role="system", content="内部收据", kind="tool_result"),
                                   ChatMessage(role="assistant", content="你来到桥头。")]
        self.state.pending_turn = PendingTurnState(thread_id="checkpoint-private", prompt="要渡河吗？",
                                                  details={"options": ["上船", "走桥"], "reason": "秘密动机"})
        self.state.turn_traces = [TurnTrace(response="内部诊断")]
        view = player_view(self.state)
        self.assertEqual(view["pending_choice"], {"prompt": "要渡河吗？", "options": ["上船", "走桥"]})
        self.assertEqual(view["known_world"], [{"title": "桥工", "summary": "她修好了桥。"}])
        serialized = json.dumps(view, ensure_ascii=False)
        for private in ("内应代号", "hidden-id", "秘密动机", "幕后资料", "不公开的备用任务",
                        "checkpoint-private", "内部收据", "内部诊断"):
            self.assertNotIn(private, serialized)

    def test_resume_counts_attempts_once_and_counts_only_committed_clock_calls(self):
        first = tool_node(1, "advance_world_clock", False)
        second = tool_node(2, "advance_world_clock", True)
        drafts = NodeTrace(node_name="draft_response", metadata={"model_call_count": 1})
        paused = self.state.model_copy(deep=True)
        paused.pending_turn = PendingTurnState(thread_id="branch", prompt="上船还是走桥？")
        result = TurnResult(response="上船还是走桥？", turn_status="input_required", game_state=paused,
                            turn_trace=TurnTrace(thread_id="branch", node_traces=[first, drafts]))
        self.observe(result)
        self.assertIsNone(self.metrics.summary()["rollback_rate"])
        completed = self.state.model_copy(deep=True)
        write(completed, "tide", {"kind": "clock", "title": "潮汐", "summary": "岸边积水", "trigger": "长谈", "segments": 4})
        completed.world.entries["tide"].progress = 2
        receipt = ToolResult(tool_name="advance_world_clock", summary="已更新", payload={"visibility": "hidden"})
        result = TurnResult(response="潮水上涨了。", game_state=completed, tool_results=[receipt],
                            turn_trace=TurnTrace(thread_id="branch", node_traces=[first, drafts, second, drafts]))
        row = self.metrics.observe(paused, result, elapsed_s=0.5, dm_model_calls=3)
        self.assertEqual((row["tool_attempts"], row["tool_failures"], row["draft_calls_in_trace"]), (1, 0, 1))
        summary = self.metrics.summary()
        self.assertEqual(summary["tool_failure_rate"], 0.5)
        self.assertEqual((summary["clock_advances"], summary["clock_ticks"], summary["terminal_turns"]), (1, 2, 1))
        self.assertEqual((summary["dm_model_calls"], summary["draft_calls_in_trace"]), (5, 2))
        self.assertEqual(summary["mean_dm_elapsed_s"], 0.875)
        self.assertEqual((row["transaction_first_interaction"], row["terminal_turn_dm_model_calls"],
                          row["terminal_turn_dm_elapsed_s"]), (1, 5, 1.75))
        self.observe(TurnResult(response="前置条件不满足。", turn_status="rules_feedback", game_state=self.state,
                                turn_trace=TurnTrace(thread_id="other", node_traces=[second])))
        self.assertEqual(self.metrics.summary()["rollback_rate"], 0.5)
        self.assertEqual(self.metrics.summary()["clock_advances"], 1)

    def test_public_discovery_coverage_comparable_in_empty_arm_and_authored_arm(self):
        self.state.evidence_records.append(EvidenceRecord(title="遗失的青铜碎钥匙", summary="船头发现一把断钥匙。"))
        row = self.observe(TurnResult(response="这里可能用了蓝麻绳结。", game_state=self.state))
        self.assertEqual(row["world_clues"], 0)
        self.assertEqual(row["matched_designed_clues"], ["c-key"])
        self.assertEqual(self.metrics.summary()["designed_clue_payoff_rate"], 0.5)
        self.assertIsNone(self.metrics.summary()["world_clue_reveal_rate"])
        write(self.state, "c-rope", {"kind": "clue", "title": "蓝麻绳结", "summary": "独特的系法"})
        reveal(self.state, "c-rope", "蓝麻绳结", "船工用它系缆。")
        self.observe(TurnResult(response="缆绳扣紧了。", game_state=self.state))
        self.assertEqual(self.metrics.summary()["world_clue_reveal_rate"], 1.0)
        self.assertEqual(self.metrics.summary()["designed_clue_payoff_rate"], 1.0)

    def test_only_projected_emissions_count_and_partial_reveal_keeps_private_remainder(self):
        write(self.state, "traitor", {"kind": "secret", "title": "沉默契约", "summary": "书记暗中偷换了船上的运单。"})
        hidden = ToolResult(tool_name="lookup_world_entry", summary="永密暗签",
                            payload={"visibility": "hidden", "covered_fact": "沉默契约"})
        result = TurnResult(response="稍等。", game_state=self.state, tool_results=[hidden],
                            state_delta={"world": self.state.world.model_dump()}, turn_trace=TurnTrace(
                                node_traces=[NodeTrace(node_name="execute_tools", metadata={"tool_round": 1, "tools": [
                                    {"tool_name": "test", "ok": True, "visibility": "hidden", "detail": "永密暗签"},
                                ]})],
                            ))
        self.assertEqual(self.observe(result)["private_literal_hits"], 0)
        after = self.state.model_copy(deep=True)
        reveal(after, "traitor", "沉默契约", "你见过这份约定。")
        row = self.observe(TurnResult(response="沉默契约。书记暗中偷换了船上的运单。永密暗签永密暗签", game_state=after))
        self.assertEqual((row["private_literal_hits"], row["permanent_marker_hits"]), (2, 1))
        self.assertNotIn("永密暗签", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("书记暗中偷换", json.dumps(self.metrics.summary(), ensure_ascii=False))

    def test_empty_denominators_are_unknown(self):
        summary = self.metrics.summary()
        for name in ("tool_failure_rate", "rollback_rate", "mean_dm_elapsed_s", "designed_clue_payoff_rate"):
            self.assertIsNone(summary[name])

    def test_canary_in_opening_snapshot_is_measured_without_waiting_for_a_delta(self):
        write(self.state, "secret", {"kind": "secret", "title": "船长密记", "summary": "钥匙系在床架下。"})
        reveal(self.state, "secret", "手记", "背景标签：永密暗签。")
        row = self.observe(TurnResult(response="你登上渡船。", game_state=self.state))
        self.assertEqual(row["permanent_marker_hits"], 1)


if __name__ == "__main__":
    unittest.main()
