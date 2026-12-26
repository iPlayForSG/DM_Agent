"""KV Cache 前缀单调性、注意力首尾布局、工具 Schema 压缩与多步批处理提速回归测试。"""

import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_tools import AgentToolService
import antigravity_transport
from dm_engine import DMEngine
from dm_tools import ToolCatalog
from model_backends import ANTIGRAVITY_CLI_PROVIDER, CodingAgentCLIChatModel, compact_openai_tool_schema
from models import Character, ChatMessage
from rules_catalog import RuleCatalog
from storage import MonsterStorage
from test_helpers import DummyRAGEngine, build_test_state
from token_usage import normalize_single_call_usage
from world_state import RecordWorldEntry


def _common_prefix_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    return idx


class RecordingMessagesModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.captured_messages = []
        self.bound_tools = []

    def bind_tools(self, tools):
        self.bound_tools.append([t.name for t in tools])
        return self

    def bind(self, **_kwargs):
        return self

    def invoke(self, messages):
        self.captured_messages.append(list(messages))
        return self.responses.pop(0)


class KvCacheAndSpeedupTests(unittest.TestCase):
    def tearDown(self) -> None:
        antigravity_transport.close_antigravity_sessions()

    def test_tool_schema_compaction_cuts_bloat_while_preserving_title_property(self) -> None:
        state = build_test_state(True)
        raw_tools = [convert_to_openai_tool(t) for t in ToolCatalog.build_tools(state, lambda _n, _a: "")]
        compact_tools = [compact_openai_tool_schema(t) for t in raw_tools]

        raw_json = json.dumps(raw_tools, ensure_ascii=False)
        flat_compact = [t["function"] for t in compact_tools]
        compact_json = json.dumps(flat_compact, ensure_ascii=False, separators=(",", ":"))
        # CLI 实际发送的扁平化紧凑 Schema 应显著削减冗余字节（减少 30% 以上）
        self.assertLess(len(compact_json), len(raw_json) * 0.70)

        # 确保业务属性名 "title"（如 record_evidence.title 与 record_world_entry.fact.anyOf.*.properties.title）完好保留
        ev_tool = next(t for t in compact_tools if t["function"]["name"] == "record_evidence")
        self.assertIn("title", ev_tool["function"]["parameters"]["properties"])
        world_tool = next(t for t in compact_tools if t["function"]["name"] == "record_world_entry")
        fact_branches = world_tool["function"]["parameters"]["properties"]["fact"].get("anyOf") or []
        self.assertTrue(fact_branches and all("title" in (d.get("properties") or {}) for d in fact_branches))

    def test_cli_prompt_places_static_tools_before_append_only_messages(self) -> None:
        state = build_test_state(True)
        tools = [compact_openai_tool_schema(convert_to_openai_tool(t)) for t in ToolCatalog.build_tools(state, lambda _n, _a: "")]
        sys_msg = SystemMessage(content="固定系统指令前缀" * 100)
        user_msg = HumanMessage(content="我潜行靠近二楼木门。")

        step1_prompt = CodingAgentCLIChatModel._build_prompt([sys_msg, user_msg], tools, None)
        ai_step1 = AIMessage(
            content="",
            tool_calls=[{"id": "c1", "name": "roll_skill_check", "args": {"actor_ref": "hero", "skill_name": "Stealth"}}],
        )
        tool_step1 = ToolMessage(content='{"ok":true,"total":18}', tool_call_id="c1", name="roll_skill_check")
        step2_prompt = CodingAgentCLIChatModel._build_prompt([sys_msg, user_msg, ai_step1, tool_step1], tools, None)

        self.assertLess(step1_prompt.index("AVAILABLE_TOOLS_JSON:"), step1_prompt.index("CONVERSATION_MESSAGES_JSON:"))
        # 步与步之间除末尾闭合 ']' 后追加的新消息外，前面全部字节（工具 Schema + System + Human）100% 共享前缀
        shared = _common_prefix_len(step1_prompt, step2_prompt)
        self.assertGreaterEqual(shared, len(step1_prompt) - 2)

    def test_cross_turn_instruction_preserves_prefix_across_turns_and_puts_dynamic_state_at_tail(self) -> None:
        state = build_test_state(True)
        for cmd in (
            RecordWorldEntry(
                entry_id="warehouse-attic",
                fact={"kind": "location", "title": "货仓阁楼", "summary": "堆着旧帆布的昏暗阁楼。"},
                basis="初始设定",
            ),
            RecordWorldEntry(
                entry_id="gray-informant",
                fact={
                    "kind": "npc",
                    "title": "灰衣线人",
                    "summary": "躲在阁楼梁柱后的接头人。",
                    "motive": "交付账本后脱身。",
                    "attitude": "紧张",
                    "links": ["warehouse-attic"],
                },
                basis="初始设定",
            ),
        ):
            state.world.entries[cmd.entry_id] = cmd.apply(state)

        for idx in range(8):
            state.chat_history.append(
                ChatMessage(role="user" if idx % 2 == 0 else "assistant", content=f"第{idx}条对话记录。")
            )
        state.turn_number = 4
        state.rules_time_seconds = 600

        engine = DMEngine(DummyRAGEngine(), enable_model=False, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        _, instr_t4, _ = engine._build_instruction_for_state(
            state,
            "我去货仓阁楼找人",
            rag_context="[1] 躲藏规则片段A",
        )

        # 推进到下一回合：时间变化、回合号+1、新增 2 条对话（仍在同一块锚定窗口内）、玩家提到不同实体、RAG 片段变化
        state_next = state.model_copy(deep=True)
        state_next.turn_number = 5
        state_next.rules_time_seconds = 1200
        state_next.chat_history.extend([
            ChatMessage(role="user", content="我去货仓阁楼找人"),
            ChatMessage(role="assistant", content="你摸上了吱呀作响的木梯。"),
        ])
        _, instr_t5, _ = engine._build_instruction_for_state(
            state_next,
            "向灰衣线人出示暗号",
            rag_context="[1] 社交态度规则片段B",
        )

        # 核心静态信条 + 编年史 + 稳定 ID 排序的世界档案 + 既有近期对话前缀全部保持逐字节一致
        history_marker = "USER: 第0条对话记录。"
        self.assertIn(history_marker, instr_t4)
        shared = _common_prefix_len(instr_t4, instr_t5)
        self.assertGreater(shared, instr_t4.index("近期可见对话：") + 40)
        # 实时游戏状态与按需 RAG 位于尾部近因注意力区（在近期可见对话之后）
        self.assertGreater(instr_t5.index("当前权威游戏状态："), instr_t5.index("近期可见对话："))
        self.assertGreater(instr_t5.index("本回合已检索到的规则参考："), instr_t5.index("当前权威游戏状态："))

    def test_simultaneous_checks_batch_in_one_step_and_freeze_intra_turn_system_message(self) -> None:
        state = build_test_state(True)
        hero1 = state.active_character_id
        ally = Character(name="沐诗雨", species="Human", class_name="Fighter", level=1, hp_current=12, hp_max=12, ac=16)
        state.characters[ally.character_id] = ally

        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        model = RecordingMessagesModel([
            # Step 1: 尝试同时提交 2 名队友的非战斗检定 + 1 个依赖检定结果的记账工具
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c1", "name": "hide_actor", "args": {"actor_ref": hero1, "reason": "贴墙潜伏"}},
                    {"id": "c2", "name": "roll_skill_check", "args": {"actor_ref": ally.character_id, "skill_name": "Perception", "dc": 12}},
                    {"id": "c3", "name": "append_adventure_log", "args": {"entry": "需等看清点数再决定是否记账"}},
                ],
            ),
            # Step 2: 看到两个真实骰点后直接生成最终叙事（共仅需 2 次模型调用而非 4 次）
            AIMessage(content="两人一前一后隐入梁柱阴影，借着雨声摸清了阁楼内的呼吸声。"),
        ])
        engine._model = model
        result = engine.run_turn(state, "我潜伏掩护，让沐诗雨观察二楼动静。")

        self.assertEqual(result.turn_status, "completed")
        self.assertEqual(len(model.captured_messages), 2)
        self.assertEqual(len(result.tool_results), 2)
        # 回合内 Step 1 与 Step 2 的首条 SystemMessage 保持 100% 字节恒定，实时状态通过尾部 ToolMessage.live_state 传递
        self.assertEqual(model.captured_messages[0][0].content, model.captured_messages[1][0].content)
        last_tool_msg = model.captured_messages[1][-1]
        self.assertIsInstance(last_tool_msg, ToolMessage)
        self.assertIn("live_state", json.loads(last_tool_msg.content))

    def test_antigravity_acp_usage_extracts_cached_read_write_and_thought_tokens(self) -> None:
        summary = normalize_single_call_usage(
            raw_usage={
                "inputTokens": 20000,
                "outputTokens": 1200,
                "cachedReadTokens": 15000,
                "cachedWriteTokens": 5000,
                "thoughtTokens": 900,
                "totalTokens": 21200,
            }
        )
        self.assertIsNotNone(summary)
        self.assertEqual(summary.input_tokens, 20000)
        self.assertEqual(summary.cached_input_tokens, 15000)
        self.assertEqual(summary.cache_write_tokens, 5000)
        self.assertEqual(summary.reasoning_tokens, 900)
        self.assertEqual(summary.cache_hit_rate, 75.0)

        # 实测 agy acp 同会话增量调用回传的累加型账单：inputTokens(未命中)=2468, cachedReadTokens=29865, outputTokens=704, totalTokens=33037
        additive = normalize_single_call_usage(
            raw_usage={
                "inputTokens": 2468,
                "outputTokens": 704,
                "cachedReadTokens": 29865,
                "cachedWriteTokens": 0,
                "thoughtTokens": 524,
                "totalTokens": 33037,
            }
        )
        self.assertIsNotNone(additive)
        self.assertEqual(additive.input_tokens, 32333)
        self.assertEqual(additive.cached_input_tokens, 29865)
        self.assertEqual(additive.reasoning_tokens, 524)
        self.assertEqual(additive.cache_hit_rate, 92.4)

    def test_antigravity_reuses_same_acp_session_across_intra_turn_steps_then_rotates_on_new_turn(self) -> None:
        from test_antigravity_transport import FakeAcpProcess

        fake_proc = FakeAcpProcess()
        with patch("antigravity_transport.subprocess.Popen", return_value=fake_proc), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"), patch(
            "model_backends.resolve_cli_command", return_value="/fake/agy"
        ):
            cli_model = CodingAgentCLIChatModel(
                provider=ANTIGRAVITY_CLI_PROVIDER,
                command="agy",
                model_name="gemini-4-hydrogen",
                reasoning_effort="medium",
                timeout_s=30,
            )
            sys_m = SystemMessage(content="DM 静态与当前回合指令")
            usr_m = HumanMessage(content="解除隐匿并施展交友术")
            # Step 1: 新建 ACP session 发送完整提示词
            _ = cli_model.invoke([sys_m, usr_m])
            # Step 2: 同一回合追加 AI tool_call + ToolMessage -> 复用同一 sessionId 仅发送增量
            ai_m = AIMessage(content="", tool_calls=[{"id": "c1", "name": "end_hiding", "args": {"actor_ref": "a", "reason": "现身"}}])
            tool_m = ToolMessage(content='{"ok":true}', tool_call_id="c1", name="end_hiding")
            _ = cli_model.invoke([sys_m, usr_m, ai_m, tool_m])

            methods_so_far = [r.get("method") for r in fake_proc.requests if "method" in r]
            self.assertEqual(methods_so_far.count("session/new"), 1)
            self.assertEqual(methods_so_far.count("session/prompt"), 2)
            prompt_reqs = [r for r in fake_proc.requests if r.get("method") == "session/prompt"]
            self.assertIn("INCREMENTAL_CONVERSATION_APPEND_JSON:", prompt_reqs[1]["params"]["prompt"][0]["text"])

            # 下一轮新玩家发言：自动关闭旧 sessionId 并开启新 session
            _ = cli_model.invoke([sys_m, HumanMessage(content="下一回合全新的玩家行动")])
            methods_after = [r.get("method") for r in fake_proc.requests if "method" in r]
            self.assertEqual(methods_after.count("session/close"), 1)
            self.assertEqual(methods_after.count("session/new"), 2)

    def test_register_scene_actor_accepts_3letter_stats_and_save_monster_accepts_numeric_action_fields(self) -> None:
        state = build_test_state(True)
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=False, checkpoint_mode="memory")
        self.addCleanup(engine.close)
        allowed = engine._allowed_tools_for_state(state)

        reg = engine._execute_single_tool(
            state,
            "register_scene_actor",
            {
                "name": "黑羽剑客",
                "source": "scene",
                "creature_type": "Monstrosity",
                "hp_max": 13,
                "ac": 13,
                "ability_scores": {"str": 10, "dex": 16, "con": 10, "int": 11, "wis": 10, "cha": 10},
                "saving_throws": {"dex": 3, "wis": 0},
            },
            allowed,
        )
        self.assertTrue(reg.ok, reg.error)

        tmpl = engine._execute_single_tool(
            state,
            "save_monster_template",
            {
                "name": "黑羽剑客",
                "creature_type": "Monstrosity",
                "challenge_rating": "1/4",
                "hp_max": 13,
                "ac": 13,
                "actions": [
                    {
                        "name": "影之刃",
                        "attack_bonus": 5,
                        "reach": 5,
                        "range": 60,
                        "damage": "1d6+3",
                        "description": "近战或远程攻击检定：+5，命中 1d6+3 暗蚀伤害。",
                    }
                ],
            },
            allowed,
        )
        self.assertTrue(tmpl.ok, tmpl.error)

    def test_antigravity_warm_pool_supports_two_concurrent_sessions_without_cold_oneshot(self) -> None:
        from test_antigravity_transport import FakeAcpProcess

        entered_first = threading.Event()
        release_first = threading.Event()

        class BlockingFirstAcpProcess(FakeAcpProcess):
            def __init__(self, idx: int):
                self.idx = idx
                super().__init__()

            def _handle(self, req: dict) -> None:
                if req.get("method") == "session/prompt" and self.idx == 0:
                    entered_first.set()
                    release_first.wait(timeout=3.0)
                super()._handle(req)

        created = []

        def spawn_fake(*_args, **_kwargs):
            proc = BlockingFirstAcpProcess(len(created))
            created.append(proc)
            return proc

        with patch("antigravity_transport.subprocess.Popen", side_effect=spawn_fake), patch(
            "antigravity_transport._stop_process"
        ), patch("antigravity_transport._cleanup_conversations_async"), patch(
            "antigravity_transport._stream_antigravity_oneshot",
            side_effect=AssertionError("Should warm second pool slot instead of cold oneshot"),
        ):
            t1 = threading.Thread(
                target=lambda: list(
                    antigravity_transport.stream_antigravity_events(
                        "/fake/agy", "bg-prep", model="gemini-4-hydrogen", effort="low", timeout_s=10
                    )
                ),
                daemon=True,
            )
            t1.start()
            self.assertTrue(entered_first.wait(timeout=2.0))
            fg_events = list(
                antigravity_transport.stream_antigravity_events(
                    "/fake/agy", "fg-turn", model="gemini-4-hydrogen", effort="medium", timeout_s=10
                )
            )
            release_first.set()
            t1.join(timeout=3.0)

        self.assertEqual(len(created), 2)
        self.assertTrue(any(ev.get("type") == "turn.completed" for ev in fg_events))


if __name__ == "__main__":
    unittest.main()
