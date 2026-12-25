"""多模型 Token 计数器、Prompt Cache 缓存命中率归一化与跨回合累计集成测试。"""

from contextlib import ExitStack
from functools import reduce
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, message_chunk_to_message

import main as api
import storage as storage_module
from agent_tools import AgentToolService
from dm_engine import DMEngine
from model_backends import CodingAgentCLIChatModel
from rules_catalog import RuleCatalog
from storage import GameStorage, MonsterStorage
from token_usage import (
    extract_or_estimate_message_usage,
    merge_token_usage,
    normalize_single_call_usage,
)
import test_helpers as fixtures


class MultiStepUsageFakeModel:
    """模拟单回合包含 2 次模型请求（第 1 步调用工具，第 2 步命中前缀缓存输出叙事）的模型。"""

    def __init__(self):
        self.calls = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def bind(self, **kwargs):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="检定周围动静。",
                tool_calls=[{"id": "tc-1", "name": "roll_dice", "args": {"expression": "1d20", "reason": "侦察"}}],
                usage_metadata={
                    "input_tokens": 4000,
                    "output_tokens": 120,
                    "total_tokens": 4120,
                    "input_token_details": {"cache_read": 2000},
                    "output_token_details": {"reasoning": 40},
                },
            )
        return AIMessage(
            content="火把映照出潮湿石阶上的泥脚印，走廊尽头隐约传来铁链轻响。",
            tool_calls=[],
            usage_metadata={
                "input_tokens": 4200,
                "output_tokens": 180,
                "total_tokens": 4380,
                "input_token_details": {"cache_read": 3990},
                "output_token_details": {"reasoning": 60},
            },
        )


class PauseThenResumeUsageFakeModel:
    """模拟先调用 request_player_choice 暂停、恢复后再输出最终正文的模型。"""

    def __init__(self):
        self.calls = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def bind(self, **kwargs):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "choice-1",
                        "name": "request_player_choice",
                        "args": {
                            "prompt": "你要推开左侧铁门还是潜入右侧暗道？",
                            "options": ["推开铁门", "潜入暗道"],
                        },
                    }
                ],
                usage_metadata={
                    "input_tokens": 3000,
                    "output_tokens": 100,
                    "total_tokens": 3100,
                    "input_token_details": {"cache_read": 1500},
                },
            )
        return AIMessage(
            content="你压低脚步潜入右侧暗道，潮冷气流迎面扑来。",
            tool_calls=[],
            usage_metadata={
                "input_tokens": 3200,
                "output_tokens": 150,
                "total_tokens": 3350,
                "input_token_details": {"cache_read": 2900},
            },
        )


class TokenUsageAndCacheHitTests(unittest.TestCase):
    def test_provider_normalizers_cover_openai_deepseek_anthropic_gemini_opencode_and_codex(self):
        # 1. OpenAI / OpenRouter
        oai = normalize_single_call_usage(
            response_metadata={
                "token_usage": {
                    "prompt_tokens": 5000,
                    "completion_tokens": 400,
                    "total_tokens": 5400,
                    "prompt_tokens_details": {"cached_tokens": 4000},
                    "completion_tokens_details": {"reasoning_tokens": 150},
                }
            }
        )
        self.assertIsNotNone(oai)
        self.assertEqual(oai.input_tokens, 5000)
        self.assertEqual(oai.cached_input_tokens, 4000)
        self.assertEqual(oai.output_tokens, 400)
        self.assertEqual(oai.reasoning_tokens, 150)
        self.assertAlmostEqual(oai.cache_hit_rate, 80.0)

        # 2. DeepSeek Official API (`prompt_cache_hit_tokens` + `prompt_cache_miss_tokens`)
        ds = normalize_single_call_usage(
            response_metadata={
                "token_usage": {
                    "prompt_tokens": 10000,
                    "completion_tokens": 500,
                    "prompt_cache_hit_tokens": 7500,
                    "prompt_cache_miss_tokens": 2500,
                    "reasoning_tokens": 200,
                }
            }
        )
        self.assertIsNotNone(ds)
        self.assertEqual(ds.cached_input_tokens, 7500)
        self.assertEqual(ds.reasoning_tokens, 200)
        self.assertAlmostEqual(ds.cache_hit_rate, 75.0)

        # 3. Raw Anthropic / Claude Code (`input_tokens` is uncached -> additive with cache_read + cache_creation)
        claude = normalize_single_call_usage(
            raw_usage={
                "input_tokens": 500,
                "cache_creation_input_tokens": 1500,
                "cache_read_input_tokens": 8000,
                "output_tokens": 300,
            }
        )
        self.assertIsNotNone(claude)
        self.assertEqual(claude.input_tokens, 10000)
        self.assertEqual(claude.cached_input_tokens, 8000)
        self.assertEqual(claude.cache_write_tokens, 1500)
        self.assertEqual(claude.output_tokens, 300)
        self.assertAlmostEqual(claude.cache_hit_rate, 80.0)

        # 4. Gemini CLI (`stats.models.<name>.tokens`)
        gem = normalize_single_call_usage(
            raw_usage={
                "models": {
                    "gemini-2.5-pro": {
                        "tokens": {
                            "prompt": 6000,
                            "cached": 3000,
                            "candidates": 250,
                            "thoughts": 100,
                            "total": 6350,
                        }
                    }
                }
            }
        )
        self.assertIsNotNone(gem)
        self.assertEqual(gem.input_tokens, 6000)
        self.assertEqual(gem.cached_input_tokens, 3000)
        self.assertEqual(gem.output_tokens, 250)
        self.assertEqual(gem.reasoning_tokens, 100)
        self.assertAlmostEqual(gem.cache_hit_rate, 50.0)

        # 5. Codex CLI stream carries usage metadata onto final AIMessage
        codex_events = [
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"content":"测试","tool_calls":[]}'}},
            {
                "type": "turn.completed",
                "usage": {
                    "inputTokens": 8000,
                    "cachedInputTokens": 6400,
                    "outputTokens": 200,
                    "reasoningOutputTokens": 80,
                    "totalTokens": 8200,
                },
            },
        ]
        codex_model = CodingAgentCLIChatModel(provider="codex-cli", command="codex", timeout_s=30)
        with patch("model_backends.resolve_cli_command", return_value="/fake/codex"), patch(
            "codex_transport.stream_codex_events", return_value=iter(codex_events)
        ):
            chunks = list(codex_model.stream([HumanMessage(content="你好")]))
        merged_msg = message_chunk_to_message(reduce(lambda a, b: a + b, chunks))
        codex_summary = extract_or_estimate_message_usage(merged_msg)
        self.assertEqual(codex_summary.exact_calls, 1)
        self.assertEqual(codex_summary.input_tokens, 8000)
        self.assertEqual(codex_summary.cached_input_tokens, 6400)
        self.assertEqual(codex_summary.reasoning_tokens, 80)
        self.assertAlmostEqual(codex_summary.cache_hit_rate, 80.0)

        # 6. OpenCode CLI JSONL `step_finish` tokens
        oc_stdout = "\n".join(
            [
                json.dumps({"type": "text", "part": {"text": '{"content":"继续前进。","tool_calls":[]}'}}),
                json.dumps(
                    {
                        "type": "step_finish",
                        "part": {"tokens": {"input": 1000, "output": 150, "reasoning": 30, "cache": {"read": 3000, "write": 0}}},
                    }
                ),
            ]
        )
        oc_model = CodingAgentCLIChatModel(provider="opencode-cli", command="opencode", timeout_s=30)
        with patch("model_backends.resolve_cli_command", return_value="/fake/opencode"), patch(
            "model_backends.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=oc_stdout, stderr="")
        ):
            oc_msg = oc_model.invoke([HumanMessage(content="前进")])
        oc_summary = extract_or_estimate_message_usage(oc_msg)
        self.assertEqual(oc_summary.input_tokens, 4000)
        self.assertEqual(oc_summary.cached_input_tokens, 3000)
        self.assertAlmostEqual(oc_summary.cache_hit_rate, 75.0)

        # 7. Fallback estimator when no usage metadata is returned
        bare_msg = AIMessage(content="这是一段没有附带服务端账单的中文叙事回复。")
        est = extract_or_estimate_message_usage(bare_msg, prompt_text="玩家检查石门上的符文。")
        self.assertEqual(est.estimated_calls, 1)
        self.assertEqual(est.exact_calls, 0)
        self.assertGreater(est.total_tokens, 15)
        self.assertIsNone(est.cache_hit_rate)

    def test_dm_engine_accumulates_multistep_pause_resume_rewind_and_reset_api(self):
        with tempfile.TemporaryDirectory(prefix="dm-token-usage-") as tmpdir, ExitStack() as stack:
            stack.enter_context(patch.object(storage_module, "GAME_DIR", str(Path(tmpdir) / "games")))
            stack.enter_context(patch.object(storage_module, "REWIND_DIR", str(Path(tmpdir) / "rewind")))
            storage = GameStorage()
            stack.enter_context(patch.object(api, "game_storage", storage))

            state = fixtures.DMGraphWorkflowTests()._build_state(with_selected_adventure=True)
            storage.save_game(state.game_id, state)

            rag = fixtures.DummyRAGEngine()
            service = AgentToolService(rag, MonsterStorage(), RuleCatalog())
            runner = DMEngine(
                rag_engine=rag,
                tool_service=service,
                enable_model=True,
                api_key="synthetic-test",
                checkpoint_mode="memory",
            )
            stack.callback(runner.close)

            # Turn 1: 2-step tool + narration turn
            runner._model = MultiStepUsageFakeModel()
            res1 = runner.run_turn(state, "我举起火把查看走廊。")
            self.assertEqual(res1.turn_status, "completed")
            self.assertIsNotNone(res1.token_usage)
            self.assertEqual(res1.token_usage.llm_calls, 2)
            self.assertEqual(res1.token_usage.input_tokens, 8200)
            self.assertEqual(res1.token_usage.cached_input_tokens, 5990)
            self.assertEqual(res1.token_usage.output_tokens, 300)
            self.assertEqual(res1.token_usage.reasoning_tokens, 100)
            self.assertAlmostEqual(res1.token_usage.cache_hit_rate, round(5990 / 8200 * 100, 1))
            self.assertEqual(res1.game_state.token_usage.total_tokens, 8500)
            self.assertEqual(res1.game_state.chat_history[-1].token_usage.total_tokens, 8500)

            # Turn 2: Pause (`input_required`) then Resume — verify zero double-counting and full preservation!
            runner._model = PauseThenResumeUsageFakeModel()
            paused = runner.run_turn(res1.game_state, "我走到岔路口。")
            self.assertEqual(paused.turn_status, "input_required")
            # Cumulative already includes Turn 1 (8500) + Pause Half 1 (3100) = 11600
            self.assertEqual(paused.game_state.token_usage.total_tokens, 11600)

            resumed = runner.resume_turn(paused.game_state, "潜入暗道")
            self.assertEqual(resumed.turn_status, "completed")
            # Turn 2 combined usage = 3100 + 3350 = 6450 (2 calls)
            self.assertEqual(resumed.token_usage.llm_calls, 2)
            self.assertEqual(resumed.token_usage.total_tokens, 6450)
            # Cumulative = Turn 1 (8500) + Turn 2 (6450) = 14950 (no double counting of 3100!)
            self.assertEqual(resumed.game_state.token_usage.total_tokens, 14950)
            self.assertEqual(resumed.game_state.token_usage.llm_calls, 4)

            # Save with a rewind snapshot, rewind via API, and verify cumulative billed tokens are retained
            storage.save_turn(
                state.game_id,
                resumed.game_state,
                expected_version=state.state_version,
                snapshots={0: state},
                prune_from=0,
            )
            client = TestClient(api.app)
            stack.callback(client.close)

            del_resp = client.post(f"/api/v1/games/{state.game_id}/messages/0/delete")
            self.assertEqual(del_resp.status_code, 200, del_resp.text)
            after_rewind = storage.load_game(state.game_id)
            self.assertEqual(after_rewind.token_usage.total_tokens, 14950)

            # Reset cumulative token counter via API
            reset_resp = client.post(f"/api/v1/games/{state.game_id}/token-usage/reset")
            self.assertEqual(reset_resp.status_code, 200, reset_resp.text)
            after_reset = storage.load_game(state.game_id)
            self.assertEqual(after_reset.token_usage.total_tokens, 0)
            self.assertEqual(after_reset.token_usage.llm_calls, 0)


if __name__ == "__main__":
    unittest.main()
