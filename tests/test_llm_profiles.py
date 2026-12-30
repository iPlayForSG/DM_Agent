import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
os.environ["DM_AGENT_SKIP_DOTENV"] = "1"

from agent import DMAgent
from model_backends import DEFAULT_CODEX_MODEL, DEFAULT_CODEX_REASONING_EFFORT


class _Runner:
    def close(self):
        return None


def profile_agent() -> DMAgent:
    agent = DMAgent.__new__(DMAgent)
    agent.model_provider = "openai-compatible"
    agent.api_key = "api-secret"
    agent.raw_base_url = "https://example.test"
    agent.base_url = "https://example.test/v1"
    agent.model_name = "test-model"
    agent.reasoning_effort = ""
    agent.cli_command = ""
    agent.cli_timeout_s = 300
    agent.active_profile_id = "api-profile"
    agent.llm_profiles = [{
        "profile_id": "api-profile",
        "label": "API",
        "provider": "openai-compatible",
        "model_name": "test-model",
        "reasoning_effort": "",
        "raw_base_url": "https://example.test",
        "api_key": "api-secret",
        "cli_command": "",
        "cli_timeout_s": 300,
    }]
    agent.dm_graph_runner = _Runner()
    return agent


class LLMProfileTests(unittest.TestCase):
    def test_cli_profile_does_not_require_api_fields_or_expose_api_key(self) -> None:
        agent = profile_agent()
        payload = agent.upsert_llm_profile(
            profile_label="Codex local",
            provider="codex-cli",
            model_name="",
            base_url="",
            cli_command="codex",
            activate=False,
            persist=False,
        )

        cli_profile = next(profile for profile in payload["profiles"] if profile["label"] == "Codex local")
        self.assertEqual(cli_profile["provider"], "codex-cli")
        self.assertEqual(cli_profile["model_name"], DEFAULT_CODEX_MODEL)
        self.assertEqual(cli_profile["reasoning_effort"], DEFAULT_CODEX_REASONING_EFFORT)
        self.assertEqual(cli_profile["cli_command"], "codex")
        self.assertNotIn("api_key", cli_profile)
        self.assertFalse(cli_profile["api_key_configured"])

    def test_switching_to_cli_clears_api_credentials_from_child_environment(self) -> None:
        agent = profile_agent()
        cli_profile = {
            "profile_id": "codex-local",
            "label": "Codex local",
            "provider": "codex-cli",
            "model_name": DEFAULT_CODEX_MODEL,
            "reasoning_effort": DEFAULT_CODEX_REASONING_EFFORT,
            "raw_base_url": "",
            "api_key": "",
            "cli_command": "codex",
            "cli_timeout_s": 120,
        }
        agent.llm_profiles.append(cli_profile)
        agent._create_dm_engine = lambda: _Runner()
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "must-not-leak",
            "OPENAI_API_BASE": "https://old.test/v1",
        }, clear=False):
            payload = agent.select_llm_profile("codex-local", persist=False)
            self.assertNotIn("OPENAI_API_KEY", os.environ)
            self.assertNotIn("OPENAI_API_BASE", os.environ)

        self.assertEqual(payload["provider"], "codex-cli")
        self.assertEqual(payload["model_name"], DEFAULT_CODEX_MODEL)
        self.assertEqual(payload["reasoning_effort"], DEFAULT_CODEX_REASONING_EFFORT)
        self.assertTrue(payload["configured"])

    def test_unconfigured_runtime_defaults_to_codex_terra_high(self) -> None:
        empty_model_env = {
            "LLM_PROVIDER": "",
            "LLM_MODEL": "",
            "LLM_REASONING_EFFORT": "",
            "LLM_CLI_COMMAND": "",
            "LLM_ACTIVE_PROFILE_ID": "",
            "LLM_PROFILES_B64": "",
            "OPENAI_API_KEY": "",
            "OPENAI_API_BASE": "",
            "OPENAI_BASE_URL": "",
        }
        with patch.dict(os.environ, empty_model_env, clear=False), patch("agent.MonsterStorage"), patch(
            "agent.RuleCatalog"
        ), patch("agent.RAGEngine"), patch("agent.AgentToolService"), patch.object(
            DMAgent,
            "_create_dm_engine",
            return_value=_Runner(),
        ):
            agent = DMAgent()

        self.assertEqual(agent.model_provider, "codex-cli")
        self.assertEqual(agent.model_name, DEFAULT_CODEX_MODEL)
        self.assertEqual(agent.reasoning_effort, DEFAULT_CODEX_REASONING_EFFORT)
        self.assertEqual(agent.cli_command, "codex")

    def test_invalid_codex_reasoning_effort_is_rejected(self) -> None:
        agent = profile_agent()
        with self.assertRaisesRegex(ValueError, "Unsupported Codex reasoning effort"):
            agent.upsert_llm_profile(
                profile_label="Invalid Codex",
                provider="codex-cli",
                model_name=DEFAULT_CODEX_MODEL,
                reasoning_effort="extreme",
                base_url="",
                persist=False,
            )

    def test_unknown_provider_is_rejected(self) -> None:
        agent = profile_agent()
        with self.assertRaisesRegex(ValueError, "Unsupported model provider"):
            agent.upsert_llm_profile(
                profile_label="Unknown",
                provider="shell",
                model_name="",
                base_url="",
                activate=False,
                persist=False,
            )

    def test_deleting_inactive_profile_keeps_active_engine_untouched(self) -> None:
        agent = profile_agent()
        sentinel_engine = object()
        agent.dm_engine = sentinel_engine
        agent.llm_profiles.append({
            "profile_id": "outdated-api",
            "label": "gpt-5.5 @ 1.14.180.235:8088",
            "provider": "openai-compatible",
            "model_name": "gpt-5.5",
            "reasoning_effort": "",
            "raw_base_url": "http://1.14.180.235:8088/v1",
            "api_key": "stale",
            "cli_command": "",
            "cli_timeout_s": 300,
        })

        payload = agent.delete_llm_profile("outdated-api", persist=False)

        self.assertEqual(payload["active_profile_id"], "api-profile")
        self.assertEqual([item["profile_id"] for item in payload["profiles"]], ["api-profile"])
        self.assertIs(agent.dm_engine, sentinel_engine)

    def test_deleting_active_profile_switches_to_remaining_profile_and_persists(self) -> None:
        import tempfile

        agent = profile_agent()
        agent._create_dm_engine = lambda: _Runner()
        agent.llm_profiles.append({
            "profile_id": "agy-hydrogen",
            "label": "Antigravity · Gemini 4 Hydrogen",
            "provider": "antigravity-cli",
            "model_name": "gemini-4-hydrogen",
            "reasoning_effort": "high",
            "raw_base_url": "",
            "api_key": "",
            "cli_command": "agy",
            "cli_timeout_s": 300,
        })

        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8") as tmp:
            temp_env_path = tmp.name
        try:
            with patch("agent.env_path", temp_env_path):
                payload = agent.delete_llm_profile("api-profile", persist=True)
            self.assertEqual(payload["active_profile_id"], "agy-hydrogen")
            self.assertEqual(payload["provider"], "antigravity-cli")
            self.assertEqual(payload["model_name"], "gemini-4-hydrogen")
            self.assertEqual([item["profile_id"] for item in payload["profiles"]], ["agy-hydrogen"])
            with open(temp_env_path, "r", encoding="utf-8") as handle:
                persisted_text = handle.read()
            self.assertIn("LLM_ACTIVE_PROFILE_ID=agy-hydrogen", persisted_text)
        finally:
            if os.path.exists(temp_env_path):
                os.remove(temp_env_path)

    def test_deleting_sole_remaining_profile_is_rejected(self) -> None:
        agent = profile_agent()
        with self.assertRaisesRegex(ValueError, "至少需要保留一个模型档案"):
            agent.delete_llm_profile("api-profile", persist=False)

    def test_deleting_missing_profile_is_rejected(self) -> None:
        agent = profile_agent()
        with self.assertRaisesRegex(ValueError, "未找到要删除的模型档案"):
            agent.delete_llm_profile("non-existent", persist=False)

    def test_delete_profile_http_handlers_support_post_and_delete_routes(self) -> None:
        import asyncio
        from fastapi import HTTPException
        import main

        stub_agent = profile_agent()
        stub_agent.llm_profiles.append({
            "profile_id": "stale-1",
            "label": "Old Stale Profile",
            "provider": "openai-compatible",
            "model_name": "gpt-4",
            "reasoning_effort": "",
            "raw_base_url": "https://old.example.test/v1",
            "api_key": "secret",
            "cli_command": "",
            "cli_timeout_s": 300,
        })
        stub_agent.llm_profiles.append({
            "profile_id": "stale-2",
            "label": "Old Stale Profile 2",
            "provider": "codex-cli",
            "model_name": DEFAULT_CODEX_MODEL,
            "reasoning_effort": DEFAULT_CODEX_REASONING_EFFORT,
            "raw_base_url": "",
            "api_key": "",
            "cli_command": "codex",
            "cli_timeout_s": 300,
        })

        orig_delete = stub_agent.delete_llm_profile
        stub_agent.delete_llm_profile = lambda pid, persist=False: orig_delete(pid, persist=False)

        with patch.object(main, "agent", stub_agent):
            res1 = asyncio.run(main.delete_llm_profile_post("stale-1"))
            self.assertEqual(res1["status"], "deleted")
            self.assertEqual(res1["deleted_profile_id"], "stale-1")
            self.assertEqual(len(res1["llm"]["profiles"]), 2)

            res2 = asyncio.run(main.delete_llm_profile_by_id("stale-2"))
            self.assertEqual(res2["status"], "deleted")
            self.assertEqual([p["profile_id"] for p in res2["llm"]["profiles"]], ["api-profile"])

            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(main.delete_llm_config(main.LLMProfileSelectRequest(profile_id="api-profile")))
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertIn("至少需要保留一个模型档案", ctx.exception.detail)

    def test_switching_or_deleting_active_profile_updates_dm_graph_runner_and_keeps_sqlite_open(self) -> None:
        import asyncio
        import tempfile
        from langchain_core.messages import AIMessage
        from dm_engine import DMEngine
        from test_helpers import DummyRAGEngine, build_test_state

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "checkpoints.sqlite")
            agent = profile_agent()
            agent.rag_engine = DummyRAGEngine()
            agent.tool_service = None
            agent._create_dm_engine = lambda: DMEngine(
                agent.rag_engine,
                model_provider=agent.model_provider,
                model_name=agent.model_name,
                enable_model=True,
                checkpoint_mode="sqlite",
                checkpoint_db_path=db_path,
            )
            agent.dm_engine = agent._create_dm_engine()
            try:
                old_engine = agent.dm_graph_runner
                self.assertEqual(old_engine.checkpoint_backend, "sqlite")

                # Upsert & activate a new profile (just like editing/switching in ModelSettingsPanel)
                agent.upsert_llm_profile(
                    profile_label="Google AI Plan · Neon",
                    provider="antigravity-cli",
                    model_name="gemini-4-neon",
                    reasoning_effort="high",
                    base_url="",
                    cli_command="agy",
                    activate=True,
                    persist=False,
                )
                self.assertIs(agent.dm_graph_runner, agent.dm_engine)
                self.assertIsNot(agent.dm_graph_runner, old_engine)
                self.assertIsNotNone(agent.dm_graph_runner._sqlite_conn)

                # Delete the active profile so it falls back to api-profile and recreates DMEngine again
                agent.delete_llm_profile(agent.active_profile_id, persist=False)
                self.assertIs(agent.dm_graph_runner, agent.dm_engine)
                self.assertIsNotNone(agent.dm_graph_runner._sqlite_conn)

                # Run an actual turn through DMAgent.run_turn on the SQLite checkpointer -> must NOT hit "Cannot operate on a closed database."
                class _StaticModel:
                    def bind_tools(self, _tools):
                        return self

                    def bind(self, **_kwargs):
                        return self

                    def invoke(self, _messages):
                        return AIMessage(content="火光映亮了石廊。")

                agent.dm_engine._model = _StaticModel()
                state = build_test_state(True)
                # DMAgent.run_turn delegates synchronously to DMEngine.run_turn inside an async wrapper or returns TurnResult
                maybe_coro = agent.run_turn(state, "向前查看石廊")
                result = asyncio.run(maybe_coro) if asyncio.iscoroutine(maybe_coro) else maybe_coro
                self.assertEqual(result.turn_status, "completed", result.response)
                self.assertNotIn("closed database", result.response)
                self.assertIn("火光映亮了石廊", result.response)
            finally:
                agent.close()


if __name__ == "__main__":
    unittest.main()
