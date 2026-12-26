"""Antigravity ACP (`agy acp`) 传输层与模型后端集成测试。"""

from functools import reduce
import io
import json
import os
from pathlib import Path
import queue as py_queue
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")

from langchain_core.messages import HumanMessage, message_chunk_to_message

from antigravity_transport import (
    _idle_timeout_seconds,
    acp_server_command,
    close_antigravity_sessions,
    resolve_acp_model_id,
    stream_antigravity_events,
)
from model_backends import ANTIGRAVITY_CLI_PROVIDER, CodingAgentCLIChatModel


AVAILABLE_AGY_MODELS = [
    "gemini-4-neon-high",
    "gemini-4-neon-xhigh",
    "gemini-4-neon-medium",
    "gemini-4-neon-low",
    "gemini-4-carbon-high",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-low",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-low",
    "gemini-pro-orchestrator-neon",
]


class FakeAcpProcess:
    """模拟 `agy acp` JSON-RPC 2.0 stdio 服务。"""

    def __init__(self, *, inject_host_tool_call: bool = False):
        self.stdout_queue: py_queue.Queue = py_queue.Queue()
        self.stderr = io.StringIO("")
        self.returncode = None
        self.requests: list[dict] = []
        self._inject_host_tool_call = inject_host_tool_call
        outer = self

        class Stdin:
            def write(self, data: str) -> None:
                for line in data.splitlines():
                    if not line.strip():
                        continue
                    req = json.loads(line)
                    outer.requests.append(req)
                    outer._handle(req)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                outer.stdout_queue.put("")

        class Stdout:
            def __iter__(self):
                return self

            def __next__(self) -> str:
                item = outer.stdout_queue.get()
                if item == "":
                    raise StopIteration
                return item

            def close(self) -> None:
                pass

        self.stdin = Stdin()
        self.stdout = Stdout()

    def poll(self):
        return self.returncode

    def _emit(self, payload: dict) -> None:
        self.stdout_queue.put(json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=False) + "\n")

    def _handle(self, req: dict) -> None:
        if "method" not in req:
            return
        req_id = req.get("id")
        method = req["method"]
        if method == "initialize":
            self._emit({"id": req_id, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake AGY ACP"}}})
        elif method == "session/new":
            self._emit({
                "id": req_id,
                "result": {
                    "sessionId": "sess-1",
                    "modes": {"currentModeId": "default", "availableModes": [{"id": "default"}, {"id": "plan"}]},
                    "models": {
                        "currentModelId": "gemini-4-neon-high",
                        "availableModels": [{"modelId": m, "name": m} for m in AVAILABLE_AGY_MODELS],
                    },
                },
            })
        elif method in ("session/set_mode", "session/set_model", "session/close"):
            self._emit({"id": req_id, "result": {}})
        elif method == "session/prompt":
            if self._inject_host_tool_call:
                self._emit({"id": 999, "method": "fs/write_text_file", "params": {"path": "x"}})
                return
            # 私有思考块绝不能被当作公开正文输出
            self._emit({
                "method": "session/update",
                "params": {
                    "sessionId": "sess-1",
                    "update": {
                        "sessionUpdate": "agent_thought_chunk",
                        "content": {"type": "text", "text": "PRIVATE_THINKING_SECRET"},
                    },
                },
            })
            self._emit({
                "method": "session/update",
                "params": {
                    "sessionId": "sess-1",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": '{"content":"海雾笼罩'},
                    },
                },
            })
            self._emit({
                "method": "session/update",
                "params": {
                    "sessionId": "sess-1",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {
                            "type": "text",
                            "text": '着旧码头。","tool_calls":[{"id":"c1","name":"lookup_rules","args_json":"{\\"query\\":\\"躲藏\\"}"}]}',
                        },
                    },
                },
            })
            self._emit({"id": req_id, "result": {"stopReason": "end_turn"}})


class AntigravityTransportTests(unittest.TestCase):
    def tearDown(self) -> None:
        close_antigravity_sessions()

    def test_resolve_acp_model_id_handles_base_effort_and_tier_clamping(self) -> None:
        self.assertEqual(resolve_acp_model_id("gemini-4-neon", "xhigh", AVAILABLE_AGY_MODELS), "gemini-4-neon-xhigh")
        # Carbon highest tier is high; xhigh clamps cleanly to high
        self.assertEqual(resolve_acp_model_id("gemini-4-carbon", "xhigh", AVAILABLE_AGY_MODELS), "gemini-4-carbon-high")
        # Orchestrator has no effort suffix
        self.assertEqual(
            resolve_acp_model_id("gemini-pro-orchestrator-neon", "high", AVAILABLE_AGY_MODELS),
            "gemini-pro-orchestrator-neon",
        )
        # Explicit full modelId overrides effort cleanly when changed
        self.assertEqual(resolve_acp_model_id("gemini-4-neon-low", "high", AVAILABLE_AGY_MODELS), "gemini-4-neon-high")

    def test_acp_command_and_warm_session_isolate_plan_mode_and_stream_chunks(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGY_SESSION_IDLE_TIMEOUT_S", None)
            self.assertEqual(_idle_timeout_seconds(), 1800.0)
        cmd = acp_server_command("/fake/agy")
        self.assertIn("acp", cmd)
        self.assertIn("--include-default-customizations=false", cmd)
        self.assertIn("--sandbox", cmd)

        fake_proc = FakeAcpProcess()
        with patch("antigravity_transport.subprocess.Popen", return_value=fake_proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async") as clean_mock, patch(
            "model_backends.resolve_cli_command", return_value="/fake/agy"
        ):
            model = CodingAgentCLIChatModel(
                provider=ANTIGRAVITY_CLI_PROVIDER,
                command="agy",
                model_name="gemini-4-carbon",
                reasoning_effort="high",
                timeout_s=30,
            )
            chunks = list(model.stream([HumanMessage(content="观察旧码头")]))
            close_antigravity_sessions()

        streamed_text = "".join(c.content for c in chunks if c.content)
        self.assertEqual(streamed_text, "海雾笼罩着旧码头。")
        self.assertNotIn("PRIVATE_THINKING_SECRET", streamed_text)

        merged = message_chunk_to_message(reduce(lambda a, b: a + b, chunks))
        self.assertEqual(merged.content, "海雾笼罩着旧码头。")
        self.assertEqual(merged.tool_calls[0]["name"], "lookup_rules")
        self.assertEqual(merged.tool_calls[0]["args"], {"query": "躲藏"})

        methods = [r.get("method") for r in fake_proc.requests if "method" in r]
        self.assertEqual(
            methods,
            ["initialize", "session/new", "session/set_model", "session/prompt", "session/close"],
        )
        new_req = next(r for r in fake_proc.requests if r.get("method") == "session/new")
        self.assertEqual(new_req["params"]["mcpServers"], [])
        self.assertFalse(any(r.get("method") == "session/set_mode" for r in fake_proc.requests))
        model_req = next(r for r in fake_proc.requests if r.get("method") == "session/set_model")
        self.assertEqual(model_req["params"]["modelId"], "gemini-4-carbon-high")
        clean_mock.assert_called_once()

    def test_unexpected_host_tool_request_fails_closed(self) -> None:
        fake_proc = FakeAcpProcess(inject_host_tool_call=True)
        with patch("antigravity_transport.subprocess.Popen", return_value=fake_proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"):
            with self.assertRaisesRegex(RuntimeError, "host tool"):
                list(
                    stream_antigravity_events(
                        "/fake/agy",
                        "test",
                        model="gemini-4-neon",
                        effort="high",
                        timeout_s=10,
                        reuse_session=False,
                    )
                )

    def test_dm_agent_supports_antigravity_profile_upsert(self) -> None:
        from agent import DMAgent

        with patch.dict(os.environ, {"DM_AGENT_SKIP_DOTENV": "1", "RAG_RETRIEVAL_MODE": "lexical"}, clear=False):
            dm = DMAgent()
            try:
                payload = dm.upsert_llm_profile(
                    profile_label="Google AI Plan · Neon",
                    provider=ANTIGRAVITY_CLI_PROVIDER,
                    model_name="gemini-4-neon",
                    reasoning_effort="high",
                    base_url="",
                    cli_command="agy",
                    activate=True,
                    persist=False,
                )
                self.assertEqual(payload["provider"], ANTIGRAVITY_CLI_PROVIDER)
                self.assertEqual(payload["model_name"], "gemini-4-neon")
                self.assertEqual(payload["reasoning_effort"], "high")
                self.assertTrue(payload["configured"])
            finally:
                dm.close()


if __name__ == "__main__":
    unittest.main()
