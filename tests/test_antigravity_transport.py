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

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage, message_chunk_to_message

from antigravity_transport import (
    _MAX_SINGLE_PROMPT_UTF8_BYTES,
    _idle_timeout_seconds,
    _utf8_len,
    acp_server_command,
    build_antigravity_prompt_steps,
    close_antigravity_sessions,
    resolve_acp_model_id,
    split_text_utf8_lossless,
    stream_antigravity_events,
)
from model_backends import ANTIGRAVITY_CLI_PROVIDER, CodingAgentCLIChatModel
from token_usage import capture_token_usage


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
            prompt_blocks = (req.get("params") or {}).get("prompt") or []
            prompt_text = "".join(
                str(b.get("text") or "") for b in prompt_blocks if isinstance(b, dict)
            )
            if "[TRANSPORT_CONTEXT_SEED " in prompt_text or "[TRANSPORT_MULTIPART_BUFFER " in prompt_text:
                self._emit({
                    "method": "session/update",
                    "params": {
                        "sessionId": "sess-1",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": '{"content":"SEED_ACK_SHOULD_NOT_LEAK","tool_calls":[]}'},
                        },
                    },
                })
                self._emit({
                    "id": req_id,
                    "result": {
                        "stopReason": "end_turn",
                        "usage": {"inputTokens": 36000, "cachedReadTokens": 0, "outputTokens": 12},
                    },
                })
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
            self._emit({
                "id": req_id,
                "result": {
                    "stopReason": "end_turn",
                    "usage": {"inputTokens": 31000, "cachedReadTokens": 35500, "outputTokens": 45},
                },
            })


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

    def test_oversized_cold_start_splits_under_120kb_records_seed_usage_and_preserves_intra_turn_reuse(self) -> None:
        dialogue_turns = []
        for idx in range(1, 36):
            dialogue_turns.append(
                f"USER: 第{idx}轮玩家探索果园与农庄的详细行动说明。\n"
                f"ASSISTANT: " + ("秋末寒雾笼罩着汉森农庄外的排水沟与歪斜苹果树影，远处旧磨坊轮廓隐现。" * 48)
            )
        huge_system = (
            "核心主持信条与 D&D 2024 规则。\n\n"
            "近期可见对话：\n"
            + "\n".join(dialogue_turns)
            + "\n\n当前权威游戏状态：\n当前行动队员角色卡：沐瑞安（吟游诗人2级，携带牛眼提灯与8瓶燃油）"
        )
        player_action = "用附赠动作点燃提灯，然后向怪物投掷燃油瓶"

        fake_proc = FakeAcpProcess()
        with patch("antigravity_transport.subprocess.Popen", return_value=fake_proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"), patch(
            "model_backends.resolve_cli_command", return_value="/fake/agy"
        ):
            model = CodingAgentCLIChatModel(
                provider=ANTIGRAVITY_CLI_PROVIDER,
                command="agy",
                model_name="gemini-4-hydrogen",
                reasoning_effort="high",
                timeout_s=30,
            )
            init_messages = [SystemMessage(content=huge_system), HumanMessage(content=player_action)]
            with capture_token_usage() as usage_cap:
                chunks = list(model.stream(init_messages))
                merged = message_chunk_to_message(reduce(lambda a, b: a + b, chunks))
                from token_usage import record_model_usage

                record_model_usage(merged, prompt_messages=init_messages, stage="dm_model")

            # Follow-up intra-turn tool step must reuse the same session_id without opening a second session/new
            followup_messages = [
                *init_messages,
                AIMessage(content="", tool_calls=[{"id": "c1", "name": "lookup_rules", "args": {"query": "躲藏"}}]),
                ToolMessage(content='{"ok": true, "snippet": "躲藏动作需要隐匿检定"}', tool_call_id="c1", name="lookup_rules"),
            ]
            followup_chunks = list(model.stream(followup_messages))
            self.assertTrue(followup_chunks)
            close_antigravity_sessions()

        # Verify zero seed text leaked into streamed content
        streamed_text = "".join(c.content for c in chunks if c.content)
        self.assertEqual(streamed_text, "海雾笼罩着旧码头。")
        self.assertNotIn("SEED_ACK_SHOULD_NOT_LEAK", streamed_text)

        prompt_reqs = [r for r in fake_proc.requests if r.get("method") == "session/prompt"]
        new_reqs = [r for r in fake_proc.requests if r.get("method") == "session/new"]
        self.assertEqual(len(new_reqs), 1, "Intra-turn step must reuse the warm seeded ACP session")
        self.assertGreaterEqual(len(prompt_reqs), 3, "Expected >=2 cold-start steps + 1 intra-turn step")

        for req in prompt_reqs:
            sent_text = req["params"]["prompt"][0]["text"]
            self.assertLessEqual(
                _utf8_len(sent_text),
                _MAX_SINGLE_PROMPT_UTF8_BYTES,
                "Every single session/prompt packet must stay strictly within the 120KB safe UTF-8 budget",
            )

        # Final cold-start step (prompt_reqs[-2]) must carry the intact active character card and player's latest action
        final_cold_text = prompt_reqs[-2]["params"]["prompt"][0]["text"]
        self.assertIn("当前行动队员角色卡：沐瑞安", final_cold_text)
        self.assertIn(player_action, final_cold_text)

        # Billing usage sums both seed (36,000 in + 12 out) and final (31,000 uncached + 35,500 cached = 66,500 in + 45 out),
        # while peak_call_context_tokens reflects only the true single-step context window (66,545), never double-counted!
        self.assertEqual(usage_cap.summary.llm_calls, 2)
        self.assertEqual(usage_cap.summary.input_tokens, 36000 + 66500)
        self.assertEqual(usage_cap.summary.cached_input_tokens, 35500)
        self.assertEqual(usage_cap.peak_call_context_tokens, 66545)

    def test_lossless_utf8_splitter_and_raw_multipart_guardrail_preserve_unicode_and_json_escapes(self) -> None:
        # Construct >250KB raw JSON-escaped text with dense Chinese + \uXXXX escapes right around cut boundaries
        piece = '章节归档记录：沐瑞安与沐诗雨在深水城调查\\n"格罗之石"线索\\u4e2d\\u6587校验。'
        raw_huge = piece * 3200
        self.assertGreater(_utf8_len(raw_huge), 250_000)

        parts = split_text_utf8_lossless(raw_huge, max_chunk_bytes=60_000)
        self.assertGreaterEqual(len(parts), 4)
        self.assertEqual("".join(parts), raw_huge)
        for p in parts:
            self.assertLessEqual(_utf8_len(p), 60_000)
            self.assertFalse(p.endswith("\\"), "Chunk must not split a trailing backslash escape")

        wrapped_steps = build_antigravity_prompt_steps(raw_huge, is_cold_start=False, turn_envelope=None)
        self.assertGreaterEqual(len(wrapped_steps), 3)
        for idx, step_text in enumerate(wrapped_steps, start=1):
            self.assertLessEqual(_utf8_len(step_text), _MAX_SINGLE_PROMPT_UTF8_BYTES)
            if idx < len(wrapped_steps):
                self.assertIn("[TRANSPORT_MULTIPART_BUFFER ", step_text)
            else:
                self.assertIn("[TRANSPORT_MULTIPART_FINAL ", step_text)

    def test_plain_text_post_resume_drift_self_heals_in_same_acp_session_and_loose_quotes_parse(self) -> None:
        # 1) Verify deterministic loose-JSON parser handles unescaped ASCII quotes and raw newlines inside content
        broken_quote_json = '{"content": "梅拉压低声音说："当心脚下泥坑！"\n随即拉满紫杉长弓。", "tool_calls": []}'
        salvaged = CodingAgentCLIChatModel._extract_json_dict_from_text(broken_quote_json)
        self.assertIn('梅拉压低声音说："当心脚下泥坑！"', salvaged["content"])
        self.assertEqual(salvaged["tool_calls"], [])

        # 2) Verify in-session self-healing when agy acp emits bare narrative prose without JSON braces (char 0 error)
        class DriftThenRepairAcpProcess(FakeAcpProcess):
            def __init__(self):
                self.prompt_calls = 0
                super().__init__()

            def _handle(self, req: dict) -> None:
                if req.get("method") == "session/prompt":
                    self.prompt_calls += 1
                    req_id = req.get("id")
                    prompt_text = req["params"]["prompt"][0]["text"]
                    if self.prompt_calls == 1:
                        # Simulate post-resume drift: model outputs bare Chinese narrative with zero JSON braces
                        self._emit({
                            "method": "session/update",
                            "params": {
                                "sessionId": "sess-1",
                                "update": {
                                    "sessionUpdate": "agent_message_chunk",
                                    "content": {"type": "text", "text": "沐瑞安拨开焦黑柳条，发现泥地里嵌着半枚青铜齿轮。"},
                                },
                            },
                        })
                        self._emit({
                            "id": req_id,
                            "result": {
                                "stopReason": "end_turn",
                                "usage": {"inputTokens": 20000, "cachedReadTokens": 18000, "outputTokens": 30},
                            },
                        })
                        return
                    # Second call must be the in-session [TRANSPORT_FORMAT_REPAIR] prompt on the SAME sessionId
                    assert "[TRANSPORT_FORMAT_REPAIR]" in prompt_text
                    self._emit({
                        "method": "session/update",
                        "params": {
                            "sessionId": "sess-1",
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {
                                    "type": "text",
                                    "text": '{"content":"沐瑞安拨开焦黑柳条，发现泥地里嵌着半枚青铜齿轮。","tool_calls":[]}',
                                },
                            },
                        },
                    })
                    self._emit({
                        "id": req_id,
                        "result": {
                            "stopReason": "end_turn",
                            "usage": {"inputTokens": 400, "cachedReadTokens": 38030, "outputTokens": 38},
                        },
                    })
                    return
                super()._handle(req)

        fake_proc = DriftThenRepairAcpProcess()
        with patch("antigravity_transport.subprocess.Popen", return_value=fake_proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"), patch(
            "model_backends.resolve_cli_command", return_value="/fake/agy"
        ):
            model = CodingAgentCLIChatModel(
                provider=ANTIGRAVITY_CLI_PROVIDER,
                command="agy",
                model_name="gemini-4-hydrogen",
                reasoning_effort="high",
                timeout_s=30,
            )
            msgs = [
                SystemMessage(content="DM 规则"),
                HumanMessage(content="上前翻查焦黑残骸"),
                AIMessage(content="", tool_calls=[{"id": "c1", "name": "request_player_choice", "args": {"prompt": "如何翻查？", "options": ["用匕首拨开"]}}]),
                ToolMessage(content='{"ok":true,"choice":"用匕首拨开"}', tool_call_id="c1", name="request_player_choice"),
            ]
            with capture_token_usage() as cap:
                chunks = list(model.stream(msgs))
                merged = message_chunk_to_message(reduce(lambda a, b: a + b, chunks))
                from token_usage import record_model_usage

                record_model_usage(merged, prompt_messages=msgs, stage="dm_model")
            close_antigravity_sessions()

        self.assertEqual(fake_proc.prompt_calls, 2)
        new_reqs = [r for r in fake_proc.requests if r.get("method") == "session/new"]
        self.assertEqual(len(new_reqs), 1, "Repair must execute inside the exact same warm ACP session")
        self.assertEqual(merged.content, "沐瑞安拨开焦黑柳条，发现泥地里嵌着半枚青铜齿轮。")
        self.assertEqual(merged.tool_calls, [])
        self.assertEqual(cap.summary.llm_calls, 2)


if __name__ == "__main__":
    unittest.main()
