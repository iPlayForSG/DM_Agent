"""进行中回合的并发互斥锁、实时进度快照与过期版本防重放保护。"""

from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from fastapi.testclient import TestClient
import main as api
import storage as storage_module
from models import ChatMessage, SessionEvent, TurnResult
from storage import GameStorage
from turn_stream import emit_turn_stream_event
import test_helpers as fixtures


class InFlightTurnGuardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="dm-inflight-guard-")
        self.addCleanup(self.directory.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(storage_module, "GAME_DIR", str(Path(self.directory.name) / "games")))
        self.stack.enter_context(patch.object(storage_module, "REWIND_DIR", str(Path(self.directory.name) / "rewind")))
        self.storage = GameStorage()

        state = fixtures.DMGraphWorkflowTests()._build_state(with_selected_adventure=True)
        self.game_id = state.game_id
        base_snapshot = state.model_copy(deep=True)
        state.chat_history = [
            ChatMessage(role="user", content="推开酒馆侧门"),
            ChatMessage(role="assistant", content="门轴发出轻微吱呀声，二楼传来脚步。"),
        ]
        state.turn_number = 1
        self.storage.save_game(self.game_id, state)
        self.storage.save_rewind_snapshot(self.game_id, 0, base_snapshot)
        before_assistant = state.model_copy(deep=True)
        before_assistant.chat_history = before_assistant.chat_history[:1]
        self.storage.save_rewind_snapshot(self.game_id, 1, before_assistant)

        self.turn_entered = threading.Event()
        self.allow_turn_finish = threading.Event()
        self.run_turn_calls = 0
        self.calls_lock = threading.Lock()

        outer = self

        class BlockingAgent:
            checkpoint_backend = "memory"
            checkpoint_db_path = ""
            cli_timeout_s = 30

            def close(self):
                return None

            async def run_turn(self, turn_state, message):
                with outer.calls_lock:
                    outer.run_turn_calls += 1
                emit_turn_stream_event("agent.output.started", {"stage": "dm_model", "attempt": 1})
                emit_turn_stream_event("agent.output.delta", {"stage": "dm_model", "text": "你贴着楼梯阴影潜行而上"})
                outer.turn_entered.set()
                outer.allow_turn_finish.wait(timeout=5.0)
                emit_turn_stream_event("agent.output.delta", {"stage": "dm_model", "text": "，看见窗边蹲着一名灰衣人。"})
                emit_turn_stream_event("agent.output.completed", {"stage": "dm_model"})

                next_state = turn_state.model_copy(deep=True)
                reply_text = "你贴着楼梯阴影潜行而上，看见窗边蹲着一名灰衣人。"
                user_msg = ChatMessage(role="user", content=message)
                assistant_msg = ChatMessage(role="assistant", content=reply_text)
                next_state.chat_history.extend([user_msg, assistant_msg])
                next_state.turn_number += 1
                event = SessionEvent(type="assistant_response", summary="DM response", content=reply_text)
                next_state.timeline.append(event)
                return TurnResult(
                    response=reply_text,
                    turn_status="completed",
                    game_state=next_state,
                    history=list(next_state.chat_history),
                    history_append=[user_msg, assistant_msg],
                    timeline_append=[event],
                )

            async def resume_turn(self, turn_state, message):
                return await self.run_turn(turn_state, message)

        self.stack.enter_context(patch.object(api, "agent", BlockingAgent()))
        self.stack.enter_context(patch.object(api, "game_storage", self.storage))
        self.prefix = f"/api/v1/games/{self.game_id}"

    def test_concurrent_turns_are_rejected_and_inflight_progress_is_projected_readonly(self):
        initial_state = self.storage.load_game(self.game_id)
        save_path = Path(self.storage._get_path(self.game_id))
        initial_disk_bytes = save_path.read_bytes()
        first_action = "先尽可能迅速且安静地找到二楼藏起来的那个人"

        worker_result = {}

        def run_first_turn():
            with TestClient(api.app) as client1:
                worker_result["response"] = client1.post(
                    self.prefix + "/turns/stream",
                    json={"message": first_action, "expected_state_version": initial_state.state_version},
                )

        thread = threading.Thread(target=run_first_turn, daemon=True)
        thread.start()
        self.assertTrue(self.turn_entered.wait(timeout=3.0), "First turn did not enter model execution")

        try:
            with TestClient(api.app) as client2:
                # 1) 切回标签页/刷新页面时，GET 不得改动磁盘，但必须返回进行中回合的玩家输入与实时预览。
                snapshot_res = client2.get(self.prefix)
                self.assertEqual(snapshot_res.status_code, 200, snapshot_res.text)
                snapshot = snapshot_res.json()
                self.assertEqual(save_path.read_bytes(), initial_disk_bytes)
                in_flight = snapshot.get("in_flight_turn")
                self.assertIsNotNone(in_flight)
                self.assertEqual(in_flight["kind"], "turn")
                self.assertEqual(in_flight["player_message"], first_action)
                self.assertEqual(in_flight["base_state_version"], initial_state.state_version)
                self.assertIn("你贴着楼梯阴影潜行而上", in_flight["output_preview"])

                # 2) action-options 同步告知前端锁定本地写操作。
                options_res = client2.get(self.prefix + "/action-options")
                self.assertEqual(options_res.status_code, 200)
                self.assertFalse(options_res.json()["local_actions_allowed"])
                self.assertIn("后台生成中", options_res.json()["local_actions_block_reason"])

                # 3) 同一存档上的重复流式提交、普通回合、重写、重试、删消息、本地设置均立即返回 409，绝不并发跑第二次模型。
                dup_stream = client2.post(self.prefix + "/turns/stream", json={"message": "重复发送第二次"})
                self.assertEqual(dup_stream.status_code, 409, dup_stream.text)
                self.assertIn("后台生成中", dup_stream.json()["detail"])

                dup_turn = client2.post(self.prefix + "/turns", json={"message": "重复发送普通回合"})
                self.assertEqual(dup_turn.status_code, 409, dup_turn.text)

                dup_rewrite = client2.post(self.prefix + "/messages/0/rewrite", json={"message": "改写第一句"})
                self.assertEqual(dup_rewrite.status_code, 409, dup_rewrite.text)

                dup_retry = client2.post(self.prefix + "/messages/1/retry")
                self.assertEqual(dup_retry.status_code, 409, dup_retry.text)

                dup_delete = client2.post(self.prefix + "/messages/1/delete")
                self.assertEqual(dup_delete.status_code, 409, dup_delete.text)

                dup_local = client2.post(self.prefix + "/reply-length", json={"min_chars": 100, "max_chars": 300})
                self.assertEqual(dup_local.status_code, 409, dup_local.text)

                self.assertEqual(self.run_turn_calls, 1)
                self.assertEqual(save_path.read_bytes(), initial_disk_bytes)
        finally:
            self.allow_turn_finish.set()
            thread.join(timeout=5.0)

        first_res = worker_result.get("response")
        self.assertIsNotNone(first_res)
        self.assertEqual(first_res.status_code, 200, first_res.text)
        self.assertIn("event: turn.completed", first_res.text)
        self.assertEqual(self.run_turn_calls, 1)

        with TestClient(api.app) as client3:
            after = client3.get(self.prefix).json()
            self.assertIsNone(after.get("in_flight_turn"))
            self.assertNotEqual(after["state_version"], initial_state.state_version)
            self.assertEqual(after["turn_number"], 2)
            self.assertEqual(after["chat_history"][-2]["content"], first_action)
            self.assertIn("灰衣人", after["chat_history"][-1]["content"])

    def test_stale_expected_state_version_is_rejected_before_model_invocation(self):
        self.allow_turn_finish.set()
        with TestClient(api.app) as client:
            stale_res = client.post(
                self.prefix + "/turns/stream",
                json={"message": "旧标签页误重发", "expected_state_version": "stale-version-000"},
            )
            self.assertEqual(stale_res.status_code, 409, stale_res.text)
            self.assertIn("较新的剧情进度", stale_res.json()["detail"])
            self.assertEqual(self.run_turn_calls, 0)


if __name__ == "__main__":
    unittest.main()
