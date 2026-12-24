import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from codex_transport import (
    app_server_command,
    clear_mcp_transports_cache,
    close_codex_sessions,
    configured_mcp_transports,
    stream_codex_events,
)
from model_backends import CLI_RESPONSE_SCHEMA


class RecordingInput:
    def __init__(self):
        self.value = ""
        self.closed = False
    def write(self, value):
        self.value += value
    def flush(self):
        pass
    def close(self):
        self.closed = True


class FakeProcess:
    def __init__(self, events):
        self.stdin = RecordingInput()
        self.stdout = io.StringIO("".join(json.dumps(event) + "\n" for event in events))
        self.stderr = io.StringIO("")
        self.returncode = None


def protocol_events(*notifications):
    return [
        {"id": 1, "result": {}},
        {"id": 2, "result": {"thread": {"id": "thread", "ephemeral": True}}},
        # 增量可能先于 turn/start 响应送达，客户端不能在等待 RPC 响应时丢失它。
        *notifications[:1],
        {"id": 3, "result": {"turn": {"id": "turn"}}},
        *notifications[1:],
    ]


def notification(method, **params):
    return {"method": method, "params": {"threadId": "thread", "turnId": "turn", **params}}


class CodexTransportTests(unittest.TestCase):
    def run_transport(self, events):
        process = FakeProcess(events)
        def start(command, **kwargs):
            self.assertIn("app-server", command)
            self.assertIn("features.hooks=false", command)
            self.assertIn("features.shell_tool=false", command)
            self.assertIn('mcp_servers.personal-server={command="codex",enabled=false}', command)
            self.assertIn("features.code_mode_host=false", command)
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertNotIn("LLM_PROFILES_B64", kwargs["env"])
            self.assertTrue(Path(kwargs["cwd"]).is_dir())
            return process
        with patch("codex_transport.configured_mcp_transports", return_value={"personal-server":"stdio"}), patch("codex_transport.subprocess.Popen", side_effect=start), patch("codex_transport._stop_process") as stop, patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic", "LLM_PROFILES_B64": "synthetic"}):
            try:
                output = list(stream_codex_events("fake", "synthetic input", schema=CLI_RESPONSE_SCHEMA,
                                                 model="gpt-5.6-terra", effort="high", timeout_s=10))
            finally:
                stop.assert_called_with(process)
                self.assertTrue(process.stdin.closed)
        return process, output

    def test_ephemeral_protocol_forwards_only_public_deltas(self):
        events = protocol_events(
            notification("item/agentMessage/delta", itemId="message", delta='{"content":"hello'),
            notification("item/reasoning/textDelta", delta="PRIVATE_SYNTHETIC_REASONING"),
            notification("item/agentMessage/delta", itemId="message", delta='","tool_calls":[]}'),
            notification("item/completed", item={"type": "agentMessage", "id": "message", "text": '{"content":"hello","tool_calls":[]}'}),
            notification("turn/completed", turn={"id": "turn", "status": "completed"}),
        )
        process, output = self.run_transport(events)
        self.assertEqual([event["type"] for event in output], ["agent_message_delta", "agent_message_delta", "item.completed", "turn.completed"])
        self.assertNotIn("PRIVATE_SYNTHETIC_REASONING", str(output))
        sent = [json.loads(line) for line in process.stdin.value.splitlines()]
        thread = next(item["params"] for item in sent if item["method"] == "thread/start")
        turn = next(item["params"] for item in sent if item["method"] == "turn/start")
        self.assertTrue(thread["ephemeral"])
        self.assertEqual(thread["selectedCapabilityRoots"], [])
        self.assertEqual(thread["sandbox"], "read-only")
        self.assertEqual(turn["outputSchema"], CLI_RESPONSE_SCHEMA)
        self.assertEqual(turn["effort"], "high")

    def test_missing_completion_fails_and_cleans_up(self):
        with self.assertRaisesRegex(RuntimeError, "closed before completion"):
            self.run_transport(protocol_events())

    def test_unexpected_host_tool_request_is_rejected(self):
        request = {"id": 99, "method": "item/tool/call", "params": {}}
        with self.assertRaisesRegex(RuntimeError, "host tool"):
            self.run_transport(protocol_events(request))

    def test_non_ephemeral_session_is_rejected(self):
        events = protocol_events()
        events[1]["result"]["thread"]["ephemeral"] = False
        with self.assertRaisesRegex(RuntimeError, "ephemeral"):
            self.run_transport(events)

    def test_personal_mcp_entries_are_explicitly_disabled_and_names_are_cached(self):
        from types import SimpleNamespace
        clear_mcp_transports_cache()
        self.addCleanup(clear_mcp_transports_cache)
        stdout = '[{"name":"private-mcp","transport":{"type":"stdio","env":{"TOKEN":"synthetic-secret"}}},{"name":"http-mcp","transport":{"type":"streamable_http","url":"https://private.invalid"}}]'
        with patch("codex_transport.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=stdout)) as run_mock:
            names = configured_mcp_transports("codex", directory=".", env={}, timeout_s=10)
            cached = configured_mcp_transports("codex", directory=".", env={}, timeout_s=10)
        self.assertEqual(names, cached)
        run_mock.assert_called_once()
        command = app_server_command("codex", names)
        self.assertIn('mcp_servers.private-mcp={command="codex",enabled=false}', command)
        self.assertNotIn("synthetic-secret", str(command))
        self.assertNotIn("private.invalid", str(command))
        self.assertIn('mcp_servers.http-mcp={url="http://127.0.0.1:9",enabled=false}', command)
        filtered = app_server_command("codex", {"bad.name.enabled": "stdio", "other": "unknown_transport"})
        self.assertNotIn("bad.name.enabled", str(filtered))
        self.assertNotIn("other", str(filtered))

    def test_warm_codex_session_reuses_daemon_across_turns_and_closes_cleanly(self):
        import queue as py_queue

        close_codex_sessions()
        self.addCleanup(close_codex_sessions)

        class MultiTurnFakeProcess:
            def __init__(self):
                self.stdout_queue = py_queue.Queue()
                self.stderr = io.StringIO("")
                self.returncode = None
                self.requests = []
                self._turn_seq = 0
                outer = self

                class InteractiveStdin:
                    def __init__(self):
                        self.closed = False

                    def write(self, value):
                        msg = json.loads(value)
                        outer.requests.append(msg)
                        method = msg.get("method")
                        req_id = msg.get("id")
                        if method == "initialize":
                            outer.stdout_queue.put(json.dumps({"id": req_id, "result": {}}) + "\n")
                        elif method == "thread/start":
                            outer._turn_seq += 1
                            tid = f"thread-{outer._turn_seq}"
                            outer.stdout_queue.put(
                                json.dumps({"id": req_id, "result": {"thread": {"id": tid, "ephemeral": True}}}) + "\n"
                            )
                        elif method == "turn/start":
                            tid = msg["params"]["threadId"]
                            turn_id = f"turn-{outer._turn_seq}"
                            text = json.dumps({"content": f"reply-{outer._turn_seq}", "tool_calls": []})
                            outer.stdout_queue.put(json.dumps({"id": req_id, "result": {"turn": {"id": turn_id}}}) + "\n")
                            outer.stdout_queue.put(
                                json.dumps({
                                    "method": "item/completed",
                                    "params": {"threadId": tid, "turnId": turn_id, "item": {"type": "agentMessage", "id": "m1", "text": text}},
                                }) + "\n"
                            )
                            outer.stdout_queue.put(
                                json.dumps({
                                    "method": "turn/completed",
                                    "params": {"threadId": tid, "turnId": turn_id, "turn": {"id": turn_id, "status": "completed"}},
                                }) + "\n"
                            )

                    def flush(self):
                        pass

                    def close(self):
                        self.closed = True
                        outer.stdout_queue.put(None)

                class QueueStdout:
                    def __iter__(self):
                        return self

                    def __next__(self):
                        item = outer.stdout_queue.get()
                        if item is None:
                            raise StopIteration
                        return item

                    def close(self):
                        outer.stdout_queue.put(None)

                self.stdin = InteractiveStdin()
                self.stdout = QueueStdout()

            def poll(self):
                return self.returncode

        proc = MultiTurnFakeProcess()
        spawn_count = 0

        def fake_popen(command, **kwargs):
            nonlocal spawn_count
            spawn_count += 1
            return proc

        def fake_stop(process):
            process.returncode = 0
            process.stdout_queue.put(None)

        with patch("codex_transport.configured_mcp_transports", return_value={}), patch(
            "codex_transport.subprocess.Popen", side_effect=fake_popen
        ), patch("codex_transport._stop_process", side_effect=fake_stop):
            out1 = list(
                stream_codex_events(
                    "fake-warm", "turn 1", schema=CLI_RESPONSE_SCHEMA, model="gpt-5.6-terra", effort="high", timeout_s=10, reuse_session=True
                )
            )
            out2 = list(
                stream_codex_events(
                    "fake-warm", "turn 2", schema=CLI_RESPONSE_SCHEMA, model="gpt-5.6-terra", effort="high", timeout_s=10, reuse_session=True
                )
            )
            self.assertEqual(spawn_count, 1)
            methods = [req.get("method") for req in proc.requests]
            self.assertEqual(methods.count("initialize"), 1)
            self.assertEqual(methods.count("thread/start"), 2)
            self.assertEqual(methods.count("turn/start"), 2)
            self.assertIn("reply-1", json.dumps(out1))
            self.assertIn("reply-2", json.dumps(out2))
            close_codex_sessions()
            self.assertEqual(proc.returncode, 0)

    def test_warm_codex_session_recovers_when_idle_process_died(self):
        close_codex_sessions()
        self.addCleanup(close_codex_sessions)

        spawned = []

        def fake_popen(command, **kwargs):
            idx = len(spawned) + 1
            events = [
                {"id": 1, "result": {}},
                {"id": 2, "result": {"thread": {"id": f"thread-{idx}", "ephemeral": True}}},
                {"id": 3, "result": {"turn": {"id": f"turn-{idx}"}}},
                {
                    "method": "item/completed",
                    "params": {
                        "threadId": f"thread-{idx}",
                        "turnId": f"turn-{idx}",
                        "item": {"type": "agentMessage", "id": "m", "text": json.dumps({"content": f"ok-{idx}", "tool_calls": []})},
                    },
                },
                {"method": "turn/completed", "params": {"threadId": f"thread-{idx}", "turnId": f"turn-{idx}", "turn": {"id": f"turn-{idx}", "status": "completed"}}},
            ]
            proc = FakeProcess(events)
            proc.poll = lambda p=proc: p.returncode
            spawned.append(proc)
            return proc

        with patch("codex_transport.configured_mcp_transports", return_value={}), patch(
            "codex_transport.subprocess.Popen", side_effect=fake_popen
        ), patch("codex_transport._stop_process"):
            out1 = list(
                stream_codex_events(
                    "fake-dead", "first", schema=CLI_RESPONSE_SCHEMA, model="gpt-5.6-terra", effort="high", timeout_s=10, reuse_session=True
                )
            )
            self.assertIn("ok-1", json.dumps(out1))
            # Simulate idle daemon dying between turns.
            spawned[0].returncode = 1
            out2 = list(
                stream_codex_events(
                    "fake-dead", "second", schema=CLI_RESPONSE_SCHEMA, model="gpt-5.6-terra", effort="high", timeout_s=10, reuse_session=True
                )
            )
            self.assertIn("ok-2", json.dumps(out2))
            self.assertEqual(len(spawned), 2)
            close_codex_sessions()


if __name__ == "__main__":
    unittest.main()
