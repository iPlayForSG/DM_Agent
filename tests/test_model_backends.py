import json
import os
import sys
import unittest
from functools import reduce
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from langchain_core.messages import HumanMessage, message_chunk_to_message

from model_backends import (
    DEFAULT_CODEX_MODEL,
    DEFAULT_CODEX_REASONING_EFFORT,
    CodingAgentCLIChatModel,
    probe_cli,
)






class CodingAgentCLIChatModelTests(unittest.TestCase):
    def test_codex_cli_returns_langchain_tool_call_in_read_only_temp_directory(self) -> None:
        captured = {}
        payload = {
            "content": "",
            "tool_calls": [
                {"id": "call-1", "name": "lookup_rules", "args_json": "{\"query\":\"grapple\"}"}
            ],
        }
        events = [
            {"type": "thread.started", "thread_id": "thread-1"},
            {"type": "turn.started"},
            {
                "type": "item.completed",
                "item": {"id": "item-1", "type": "agent_message", "text": json.dumps(payload)},
            },
            {"type": "turn.completed", "usage": {}},
        ]

        def fake_stream(executable, prompt, **kwargs):
            captured.update(executable=executable, prompt=prompt, **kwargs)
            yield from events

        model = CodingAgentCLIChatModel(
            provider="codex-cli",
            command="codex",
            model_name=DEFAULT_CODEX_MODEL,
            reasoning_effort=DEFAULT_CODEX_REASONING_EFFORT,
            timeout_s=30,
        )
        tools = [{
            "type": "function",
            "function": {
                "name": "lookup_rules",
                "description": "Search rules",
                "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
            },
        }]
        with patch("model_backends.resolve_cli_command", return_value="/fake/codex"), patch(
            "codex_transport.stream_codex_events", side_effect=fake_stream
        ):
            response = model.bind_tools(tools).invoke([HumanMessage(content="How does grapple work?")])

        prompt = captured["prompt"]
        self.assertEqual(response.tool_calls[0]["name"], "lookup_rules")
        self.assertEqual(response.tool_calls[0]["args"], {"query": "grapple"})
        self.assertEqual(captured["executable"], "/fake/codex")
        self.assertEqual(captured["model"], "gpt-5.6-terra")
        self.assertEqual(captured["effort"], "high")
        self.assertFalse(captured["schema"]["additionalProperties"])
        self.assertIn("Do not inspect files", prompt)
        self.assertIn("lookup_rules", prompt)

    def test_codex_cli_streams_content_prefix_and_rebuilds_final_tool_calls(self) -> None:
        captured = {}
        final_payload = {
            "content": "先观察，再行动。",
            "tool_calls": [
                {"id": "call-2", "name": "lookup_rules", "args_json": "{\"query\":\"伏击\"}"}
            ],
        }
        events = [
            {"type": "thread.started", "thread_id": "thread-2"},
            {"type": "turn.started"},
            {
                "type": "agent_message_delta",
                "delta": '{"content":"先观察',
            },
            {
                "type": "agent_message_delta",
                "delta": '，再行动。","tool_calls":[',
            },
            {
                "type": "item.completed",
                "item": {
                    "id": "item-2",
                    "type": "agent_message",
                    "text": json.dumps(final_payload, ensure_ascii=False),
                },
            },
            {"type": "turn.completed", "usage": {}},
        ]

        def fake_stream(executable, prompt, **kwargs):
            captured.update(executable=executable, **kwargs)
            yield from events

        model = CodingAgentCLIChatModel(provider="codex-cli", command="codex", timeout_s=30)
        with patch("model_backends.resolve_cli_command", return_value="/fake/codex"), patch(
            "codex_transport.stream_codex_events", side_effect=fake_stream
        ):
            chunks = list(model.stream([HumanMessage(content="观察并查规则")]))

        text_chunks = [chunk.content for chunk in chunks if chunk.content]
        self.assertEqual(text_chunks, ["先观察", "，再行动。"])
        aggregate = reduce(lambda left, right: left + right, chunks)
        response = message_chunk_to_message(aggregate)
        self.assertEqual(response.content, "先观察，再行动。")
        self.assertEqual(response.tool_calls[0]["name"], "lookup_rules")
        self.assertEqual(response.tool_calls[0]["args"], {"query": "伏击"})
        self.assertEqual(captured["executable"], "/fake/codex")

    def test_partial_content_decoder_waits_for_incomplete_escape(self) -> None:
        self.assertEqual(
            CodingAgentCLIChatModel._extract_partial_content('{"content":"第一行\\n第二行\\'),
            "第一行\n第二行",
        )
        self.assertEqual(
            CodingAgentCLIChatModel._extract_partial_content('{"content":"完成 \\ud83d\\ude00'),
            "完成 😀",
        )

    def test_claude_cli_unwraps_structured_output_and_disables_cli_tools(self) -> None:
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({
                    "type": "result",
                    "structured_output": {"content": "规则回答", "tool_calls": []},
                }),
                stderr="",
            )

        model = CodingAgentCLIChatModel(provider="claude-code", command="claude", timeout_s=30)
        with patch("model_backends.resolve_cli_command", return_value="/fake/claude"), patch(
            "model_backends.subprocess.run", side_effect=fake_run
        ):
            response = model.invoke([HumanMessage(content="回答规则")])

        self.assertEqual(response.content, "规则回答")
        tools_index = captured["command"].index("--tools")
        self.assertEqual(captured["command"][tools_index + 1], "")
        self.assertIn("--no-session-persistence", captured["command"])

    def test_probe_cli_checks_version_without_model_invocation(self) -> None:
        completed = SimpleNamespace(returncode=0, stdout="codex-cli 0.146.0\n", stderr="")
        with patch("model_backends.resolve_cli_command", return_value="/fake/codex"), patch(
            "model_backends.subprocess.run", return_value=completed
        ) as run:
            payload = probe_cli("codex-cli", "codex")

        self.assertTrue(payload["ready"])
        self.assertEqual(run.call_args.args[0], ["/fake/codex", "--version"])

    def test_gemini_cli_uses_plan_mode_sanitizes_env_and_unwraps_response_envelope(self) -> None:
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            captured["env"] = kwargs["env"]
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(
                    {
                        "response": "```json\n{\"content\":\"规则说明\",\"tool_calls\":[{\"id\":\"g1\",\"name\":\"lookup_rules\",\"args_json\":\"{\\\"query\\\":\\\"exhaustion\\\"}\"}]}\n```",
                        "stats": {"tokens": 42},
                    }
                ),
                stderr="",
            )

        model = CodingAgentCLIChatModel(
            provider="gemini-cli", command="gemini", model_name="gemini-2.5-pro", timeout_s=30
        )
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret-key", "LLM_PROFILES_B64": "secret-b64"}), patch(
            "model_backends.resolve_cli_command", return_value="/fake/gemini"
        ), patch("model_backends.subprocess.run", side_effect=fake_run):
            response = model.invoke([HumanMessage(content="解释2024力竭规则")])

        self.assertEqual(response.content, "规则说明")
        self.assertEqual(response.tool_calls[0]["name"], "lookup_rules")
        self.assertEqual(response.tool_calls[0]["args"], {"query": "exhaustion"})
        self.assertIn("--approval-mode", captured["command"])
        self.assertIn("plan", captured["command"])
        self.assertIn("--output-format", captured["command"])
        self.assertIn("json", captured["command"])
        self.assertNotIn("OPENAI_API_KEY", captured["env"])
        self.assertNotIn("LLM_PROFILES_B64", captured["env"])

    def test_opencode_cli_parses_jsonl_text_events(self) -> None:
        captured = {}
        jsonl_stdout = "\n".join(
            [
                json.dumps({"type": "step_start"}),
                json.dumps({"type": "text", "part": {"text": '{"content":"'}}),
                json.dumps({"type": "text", "part": {"text": '继续探索。","tool_calls":[]}'}}),
                json.dumps({"type": "step_finish"}),
            ]
        )

        def fake_run(command, **kwargs):
            captured["command"] = command
            return SimpleNamespace(returncode=0, stdout=jsonl_stdout, stderr="")

        model = CodingAgentCLIChatModel(provider="opencode-cli", command="opencode", model_name="openai/gpt-5", timeout_s=30)
        with patch("model_backends.resolve_cli_command", return_value="/fake/opencode"), patch(
            "model_backends.subprocess.run", side_effect=fake_run
        ):
            response = model.invoke([HumanMessage(content="观察房间")])

        self.assertEqual(response.content, "继续探索。")
        self.assertEqual(response.tool_calls, [])
        self.assertEqual(captured["command"][:4], ["/fake/opencode", "run", "--pure", "--format"])

    def test_local_openai_compatible_profile_allows_empty_api_key(self) -> None:
        from agent import DMAgent

        with patch.dict(os.environ, {"DM_AGENT_SKIP_DOTENV": "1", "RAG_RETRIEVAL_MODE": "lexical"}, clear=False):
            agent = DMAgent()
            try:
                payload = agent.upsert_llm_profile(
                    profile_label="本地 Ollama",
                    provider="openai-compatible",
                    model_name="qwen2.5:32b",
                    base_url="http://127.0.0.1:11434/v1",
                    api_key="",
                    activate=True,
                    persist=False,
                )
                self.assertEqual(payload["provider"], "openai-compatible")
                self.assertTrue(payload["configured"])
                self.assertEqual(agent.api_key, "local-no-key")
            finally:
                agent.close()

    def test_malformed_cli_args_json_surfaces_parse_error_for_self_healing(self) -> None:
        from agent_tools import AgentToolService
        from dm_engine import DMEngine
        from model_backends import INVALID_TOOL_ARGS_KEY
        from rules_catalog import RuleCatalog
        from storage import MonsterStorage
        from test_helpers import DummyRAGEngine, build_test_state

        bad_payload = {
            "content": "",
            "tool_calls": [
                {
                    "id": "call-bad-rest",
                    "name": "take_short_rest",
                    "args_json": '{"hit_dice_by_character": {"莱拉": 2}',  # missing closing brace
                }
            ],
        }
        parsed_calls = CodingAgentCLIChatModel._tool_calls(bad_payload)
        self.assertEqual(len(parsed_calls), 1)
        self.assertIn(INVALID_TOOL_ARGS_KEY, parsed_calls[0]["args"])

        # Ensure DMEngine rejects the malformed call with an explicit JSON error instead of silently running take_short_rest() with {}
        state = build_test_state(True)
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)
        exec_res = engine._execute_single_tool(
            state,
            "take_short_rest",
            parsed_calls[0]["args"],
            ["take_short_rest"],
        )
        self.assertFalse(exec_res.ok)
        self.assertIn("JSON 解析失败", exec_res.error)
        self.assertEqual(state.rules_time_seconds, 0)

    def test_double_emitted_json_with_thought_slip_picks_clean_final_object_without_leaking_self_talk(self) -> None:
        first_json = (
            '{"content":"","tool_calls":['
            '{"id":"tc_1","name":"lookup_world_entry","args_json":"{\\"query\\":\\"欧布兰丝\\"}"},'
            '{"id":"tc_2","name":"set_scene","args_json":"{\\"scene\\":\\"exploration\\",\\"location\\":\\"灯光剧院外\\"}"}'
            "]}"
        )
        thought_slip = (
            'Schema valid. Wait—did I accidentally append "Schema valid."? '
            "Let me NOT output anything outside JSON! Let's double-check: no trailing text."
        )
        second_json = (
            '{"content":"","tool_calls":['
            '{"id":"tc_1","name":"lookup_world_entry","args_json":"{\\"query\\":\\"欧布兰丝\\"}"},'
            '{"id":"tc_2","name":"set_scene","args_json":"{\\"scene\\":\\"exploration\\",\\"location\\":\\"灯光剧院外\\"}"}'
            "]}"
        )
        slipped_output = f"{first_json}{thought_slip}{second_json}"

        extracted = CodingAgentCLIChatModel._extract_json_dict_from_text(slipped_output)
        self.assertEqual(extracted["content"], "")
        self.assertNotIn("Schema valid", extracted["content"])
        self.assertNotIn("欧布兰丝", extracted["content"])
        self.assertEqual(len(extracted["tool_calls"]), 2)
        self.assertEqual(extracted["tool_calls"][0]["name"], "lookup_world_entry")

        # Also verify narrative double-emit picks the second corrected narrative cleanly
        slipped_narrative = (
            '{"content":"","tool_calls":[]}'
            "Wait, I should write the Chinese narration in content!"
            '{"content":"夜风吹过海港区安静的石板长街。","tool_calls":[]}'
        )
        self.assertEqual(
            CodingAgentCLIChatModel._extract_partial_content(slipped_narrative),
            "夜风吹过海港区安静的石板长街。",
        )
        extracted_nar = CodingAgentCLIChatModel._extract_json_dict_from_text(slipped_narrative)
        self.assertEqual(extracted_nar["content"], "夜风吹过海港区安静的石板长街。")
        self.assertEqual(extracted_nar["tool_calls"], [])

    @unittest.skipUnless(
        os.getenv("DM_AGENT_RUN_CODEX_CLI_STREAM_TEST") == "1",
        "set DM_AGENT_RUN_CODEX_CLI_STREAM_TEST=1 to call the installed Codex CLI",
    )
    def test_real_codex_cli_jsonl_stream_contract(self) -> None:
        model = CodingAgentCLIChatModel(
            provider="codex-cli",
            command="codex",
            model_name=os.getenv("DM_AGENT_CODEX_STREAM_TEST_MODEL", DEFAULT_CODEX_MODEL),
            reasoning_effort=os.getenv("DM_AGENT_CODEX_STREAM_TEST_REASONING", "low"),
            timeout_s=180,
        )

        chunks = list(model.stream([HumanMessage(content="Return exactly CLI_STREAM_OK")]))
        aggregate = reduce(lambda left, right: left + right, chunks)
        response = message_chunk_to_message(aggregate)

        self.assertEqual(response.content.strip(), "CLI_STREAM_OK")
        self.assertEqual(response.tool_calls, [])


if __name__ == "__main__":
    unittest.main()
