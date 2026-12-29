"""Codex 风格双层长流程跑团上下文压缩（章内滚动交接 + 大章封存卷宗 + 倒序整句预算窗口 + 隐私投影）测试。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from langchain_core.messages import AIMessage

from agent_tools import AgentToolService
from chronicle import compile_campaign_chronicle
from context_compact import (
    DM_SUMMARY_PREFIX,
    apply_compaction_candidate,
    compute_budgeted_history_cutoff,
    effective_context_tokens,
    generate_compaction_candidate,
    reconcile_compaction_for_state,
    render_anchored_recent_history,
    render_uncompacted_bridge,
    resolve_context_window_policy,
    should_schedule_compaction,
    visible_dialogue_messages,
)
from dm_engine import DMEngine
from models import (
    ChapterRecord,
    ChatMessage,
    EvidenceRecord,
    PlayerGameSnapshot,
)
from player_projection import player_payload
from rules_catalog import RuleCatalog
import storage
from test_helpers import DummyRAGEngine, build_test_state


def _common_prefix_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    return idx


class FakeCompactorModel:
    """模拟低推理成本的后台压缩模型，返回结构化 JSON 与 Token 计量。"""

    def __init__(self, payloads: list[dict]):
        self.payloads = list(payloads)
        self.prompts: list[str] = []

    def invoke(self, messages):
        prompt = str(messages[0].content)
        self.prompts.append(prompt)
        payload = self.payloads.pop(0) if self.payloads else {}
        return AIMessage(
            content=json.dumps(payload, ensure_ascii=False),
            response_metadata={
                "token_usage": {
                    "prompt_tokens": 900,
                    "completion_tokens": 220,
                    "total_tokens": 1120,
                }
            },
        )


class SingleTurnDMModel:
    def __init__(self, reply: str = "火把映亮了潮湿的石阶，远处传来铁链拖曳的回响。"):
        self.reply = reply
        self.captured_messages = []

    def bind_tools(self, _tools):
        return self

    def bind(self, **_kwargs):
        return self

    def invoke(self, messages):
        self.captured_messages.append(list(messages))
        return AIMessage(
            content=self.reply,
            response_metadata={
                "token_usage": {
                    "prompt_tokens": 1500,
                    "completion_tokens": 300,
                    "total_tokens": 1800,
                }
            },
        )


class CodexContextCompactionTests(unittest.TestCase):
    def test_budgeted_history_cutoff_eliminates_clip_tail_memory_vacuum_and_stays_even_aligned(self) -> None:
        state = build_test_state(True)
        # 构造 10 轮（20 条消息），每条 DM 回复约 1550 字（真实跑团字数区间）
        for turn_idx in range(1, 11):
            state.chat_history.append(
                ChatMessage(role="user", content=f"第{turn_idx}轮玩家行动：潜行推开第{turn_idx}扇橡木门。")
            )
            long_dm = (
                f"【第{turn_idx}轮开场】油灯在穿堂风里摇晃。"
                + ("潮湿的青苔沿着石砖缝隙蔓延，暗处似乎藏着撬锁留下的新鲜刮痕。" * 42)
                + f"【第{turn_idx}轮收束】门后露出一道通往地下酒窖的螺旋暗梯。"
            )
            state.chat_history.append(ChatMessage(role="assistant", content=long_dm))

        # 常规实时主持（max_chars=None）采用 Coding-Agent 全窗口追加策略：10 轮（~1.5 万字）完整保留、零滑窗截断
        full_recent_text, full_cutoff = render_anchored_recent_history(state)
        self.assertEqual(full_cutoff, 0)
        self.assertTrue(full_recent_text.startswith("USER: 第1轮玩家行动："))
        self.assertIn("【第10轮收束】", full_recent_text)

        # 显式传入预算上限（如 max_chars=7200）时，严格按整轮偶数边界切分且由过渡桥接无损覆盖
        recent_text, cutoff = render_anchored_recent_history(state, max_chars=7200)
        visible = visible_dialogue_messages(state)

        self.assertGreater(cutoff, 0)
        self.assertEqual(cutoff % 2, 0, "窗口切分点必须对齐完整问答回合（偶数索引）")
        # 近期窗口首条消息必须是完整的 USER: 开头，绝不能像旧版 _clip_tail 那样从 DM 半句话腰斩
        self.assertTrue(recent_text.startswith(f"USER: 第{cutoff // 2 + 1}轮玩家行动："))
        self.assertIn("【第10轮收束】", recent_text)

        # 滑出近期窗口的前序轮次（0..cutoff）全部由无损过渡桥接覆盖，不存在任何记忆真空带
        bridge = render_uncompacted_bridge(state, cutoff_idx=cutoff, max_chars=1800)
        self.assertIn("第1轮玩家行动", bridge)
        last_evicted_turn = cutoff // 2
        self.assertIn(f"第{last_evicted_turn}轮收束", bridge)

        # 验证不同模型家族的 Coding-Agent 上下文窗口水位线（~80%）
        agy_policy = resolve_context_window_policy("antigravity-cli", "gemini-4-hydrogen")
        self.assertEqual(agy_policy.context_window_tokens, 200_000)
        self.assertEqual(agy_policy.auto_compact_token_limit, 160_000)
        codex_policy = resolve_context_window_policy("codex-cli", "gpt-5.6-terra")
        self.assertEqual(codex_policy.context_window_tokens, 272_000)
        self.assertEqual(codex_policy.auto_compact_token_limit, 200_000)
        ds_policy = resolve_context_window_policy("openai-compatible", "deepseek-chat")
        self.assertEqual(ds_policy.context_window_tokens, 128_000)
        self.assertEqual(ds_policy.auto_compact_token_limit, 102_400)

        # 短对话（8 -> 10 -> 12 条）保持块锚定起点 0，保护跨回合 KV Cache
        short_visible = [("user" if i % 2 == 0 else "assistant", f"短消息{i}") for i in range(8)]
        self.assertEqual(compute_budgeted_history_cutoff(short_visible), 0)
        short_visible.extend([("user" if i % 2 == 0 else "assistant", f"短消息{i}") for i in range(8, 12)])
        self.assertEqual(compute_budgeted_history_cutoff(short_visible), 0)
        short_visible.extend([("user", "短消息12"), ("assistant", "短消息13")])
        self.assertEqual(compute_budgeted_history_cutoff(short_visible), 6)

        # 真实跑团以 DM 开场引言（leading assistant）起始时，锚点仍严格落在 USER 回合起点并维持 3 轮块稳定
        opening_visible = [("assistant", "【模组开场】哈欠门酒馆灯火通明。")]
        for t in range(1, 10):
            opening_visible.append(("user", f"第{t}轮行动"))
            opening_visible.append(("assistant", "甲" * 2400))
        cut_t7 = compute_budgeted_history_cutoff(opening_visible[:15])
        cut_t8 = compute_budgeted_history_cutoff(opening_visible[:17])
        cut_t9 = compute_budgeted_history_cutoff(opening_visible[:19])
        self.assertEqual(opening_visible[cut_t7][0], "user")
        self.assertEqual(cut_t7, cut_t8)
        self.assertEqual(cut_t8, cut_t9)

    def test_intra_chapter_rolling_compaction_runs_via_async_queue_and_merges_usage(self) -> None:
        state = build_test_state(True)
        state.campaign.phase = "exploration"
        state.campaign.current_chapter_number = 1
        state.campaign.current_chapter_title = "寻友记"

        # 填入 12 轮长对话（约 3~4 万字 / ~3.5 万 Tokens）：远低于 160k 上下文窗口压缩水位线，绝不提前在 2 万字处乱压缩
        for turn_idx in range(1, 13):
            state.chat_history.append(ChatMessage(role="user", content=f"第{turn_idx}轮：追查烛巷里的黑羽鸦人。"))
            state.chat_history.append(
                ChatMessage(
                    role="assistant",
                    content=f"第{turn_idx}轮主持：鸦人哨兵退向阁楼，留下带眼魔纹章的铜扣。" + ("雨声淅沥，瓦檐滴水。" * 240),
                )
            )
        state.turn_number = 12
        self.assertLess(effective_context_tokens(state), 160_000)
        self.assertIsNone(
            should_schedule_compaction(state, provider="antigravity-cli", model_name="gemini-4-hydrogen")
        )

        # 当实测单步上下文窗口占用达到 160k 自动压缩水位线（例如 164,500 Tokens）时，才按 Coding Agent 规范触发滚动压缩，并保留尾部约 20k Tokens 近期原文
        state.campaign.compaction.last_context_tokens = 164_500
        state.campaign.compaction.last_context_turn = 12
        self.assertEqual(
            should_schedule_compaction(state, provider="antigravity-cli", model_name="gemini-4-hydrogen"),
            "rolling",
        )

        service = AgentToolService(DummyRAGEngine(), storage.MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        compactor = FakeCompactorModel(
            [
                {
                    "handoff_markdown": (
                        "- [剧情因果] 队伍一路追击黑羽鸦人进入烛巷阁楼。\n"
                        "- [态度与约定] 雷纳尔承诺事后引见酒馆线人 [玩家已知]。\n"
                        "- [暗线边界] [DM幕后未揭露] 阁楼夹层后藏着姗娜萨眼魔信使的密道。"
                    ),
                    "public_recap": "队伍在雨夜烛巷击退黑羽鸦人哨兵，循着眼魔铜扣摸入阁楼搜寻失踪友人。",
                    "overused_imagery_blacklist": ["油灯摇曳", "呼吸声清晰可闻", "湿冷雨夜"],
                }
            ]
        )
        scheduled = engine.compaction_queue.schedule(state, model=compactor)
        self.assertTrue(scheduled)
        # 等待后台压缩线程完成候选生成
        pending_task = engine.compaction_queue._pending[state.game_id]
        candidate = pending_task.future.result(timeout=5)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.kind, "rolling")

        # 下一回合启动时自动原子安装检查点、注入 DM_SUMMARY_PREFIX，并将后台压缩 Token 计入总账
        dm_model = SingleTurnDMModel()
        engine._model = dm_model
        result = engine.run_turn(state, "我检查阁楼夹层木板。")

        self.assertEqual(result.turn_status, "completed")
        comp_state = result.game_state.campaign.compaction
        self.assertEqual(comp_state.window_number, 1)
        self.assertIsNotNone(comp_state.active_handoff)
        self.assertIn("雷纳尔承诺", comp_state.active_handoff.handoff_markdown)
        self.assertEqual(
            comp_state.active_handoff.overused_imagery_blacklist,
            ["油灯摇曳", "呼吸声清晰可闻", "湿冷雨夜"],
        )

        # 验证 DM 首轮收到的提示词已注入交接棒前缀与高频意象避重提醒
        sent_text = "\n".join(str(m.content) for m in dm_model.captured_messages[0])
        self.assertIn(DM_SUMMARY_PREFIX, sent_text)
        self.assertIn("油灯摇曳", sent_text)
        # 累计 Token = 后台压缩 1120 + 前台主持 1800 = 2920
        self.assertEqual(result.game_state.token_usage.total_tokens, 2920)
        # 队列在回合成功提交后已确认清空
        self.assertIsNone(engine.compaction_queue.peek_if_ready(state.game_id))

    def test_major_chapter_archive_seals_completed_chapter_and_recalls_in_tier3_without_breaking_tier1_cache(self) -> None:
        state = build_test_state(True)
        state.campaign.phase = "exploration"
        state.campaign.current_chapter_number = 2
        state.campaign.current_chapter_title = "巨魔头骨巷的旧宅"
        state.campaign.current_location = "巨魔头骨巷"
        state.campaign.completed_chapters.append(
            ChapterRecord(
                chapter_number=1,
                title="烛巷暗影",
                summary="在臭水沟据点击败格鲁姆沙并救出弗隆。",
                status="completed",
            )
        )
        for turn_idx in range(1, 7):
            state.chat_history.append(ChatMessage(role="user", content=f"第1章行动{turn_idx}：与弗隆和雷纳尔突围。"))
            state.chat_history.append(ChatMessage(role="assistant", content=f"第1章剧情{turn_idx}：格鲁姆沙倒在石桥旁。"))
        state.turn_number = 6

        self.assertEqual(should_schedule_compaction(state), "chapter")

        compactor = FakeCompactorModel(
            [
                {
                    "executive_digest": "第1章完结：小队突袭姗娜萨下水道据点，斩杀半兽人头目格鲁姆沙并救回弗隆，获赠巨魔头骨巷房产契据。",
                    "detailed_handoff": (
                        "- [人物恩怨] 弗隆·布拉格玛对小队感恩戴德，答应在政商界作保 [玩家已知]。\n"
                        "- [暗线伏笔] [DM幕后未揭露] 逃脱的噬脑怪已将小队相貌汇报给尼希尔奥。"
                    ),
                    "public_summary": "你们深入下水道击败格鲁姆沙、救出弗隆，作为酬谢接手了巨魔头骨巷的破旧酒馆。",
                    "entity_keywords": ["弗隆", "格鲁姆沙", "尼希尔奥", "臭水沟据点"],
                }
            ]
        )
        candidate = generate_compaction_candidate(state, model=compactor)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.kind, "chapter")
        applied = apply_compaction_candidate(state, candidate)
        self.assertIsNotNone(applied)

        # 第 1 章已封存，新章节 active_handoff 已清空重置
        self.assertEqual(len(state.campaign.compaction.chapter_archives), 1)
        self.assertIsNone(state.campaign.compaction.active_handoff)
        arc = state.campaign.compaction.chapter_archives[0]
        self.assertEqual(arc.chapter_number, 1)
        self.assertIn("弗隆", arc.entity_keywords)

        # 在第 2 章测试跨章召回与 Tier 1 KV Cache 前缀隔离
        engine = DMEngine(DummyRAGEngine(), enable_model=False, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        _, instr_unrelated, _ = engine._build_instruction_for_state(state, "我检查酒馆屋顶漏雨的瓦片。")
        _, instr_recalled, _ = engine._build_instruction_for_state(state, "我写信询问弗隆关于那只逃跑怪物的下落。")

        # Tier 1 编年史包含常驻精要索引，且完全不受当轮 user_input 影响，保证跨回合前缀逐字节共享
        self.assertIn("- [已归档大章 1] 《烛巷暗影》：", instr_unrelated)
        self.assertIn("斩杀半兽人头目格鲁姆沙", instr_unrelated)
        shared_prefix = _common_prefix_len(instr_unrelated, instr_recalled)
        self.assertGreater(
            shared_prefix,
            instr_recalled.index("近期可见对话：") + 20,
            "跨章动态召回必须位于 Tier 3 尾部，不得污染 Tier 1 编年史与近期对话前缀",
        )
        # 当玩家提及第 1 章关键词“弗隆”时，Tier 3 自动召回第 1 章的 detailed_handoff 深度卷宗
        self.assertNotIn("按需召回的过往大章深度卷宗", instr_unrelated)
        self.assertIn("按需召回的过往大章深度卷宗", instr_recalled)
        self.assertIn("尼希尔奥", instr_recalled)
        self.assertGreater(
            instr_recalled.index("按需召回的过往大章深度卷宗"),
            instr_recalled.index("近期可见对话："),
        )

    def test_chronicle_reserved_evidence_quota_never_starves_evidence_under_long_campaign_load(self) -> None:
        state = build_test_state(True)
        state.campaign.phase = "exploration"
        state.campaign.current_chapter_number = 9
        state.campaign.current_chapter_title = "深水城终幕"
        for ch_idx in range(1, 9):
            state.campaign.completed_chapters.append(
                ChapterRecord(
                    chapter_number=ch_idx,
                    title=f"漫长篇章{ch_idx}",
                    summary="一段非常详尽的章节纪要，记载了多方势力博弈与城防变迁。" * 4,
                    status="completed",
                )
            )
        for ev_idx in range(1, 25):
            state.campaign.chronicle_entries.append(
                {
                    "kind": "milestone",
                    "title": f"里程碑事件 #{ev_idx}",
                    "summary": "队伍突破了层层封锁并揭穿了城卫军内部的伪造文书。" * 2,
                    "turn": ev_idx * 3,
                    "time": f"第 {ev_idx} 天 12:00",
                }
            )
        for log_idx in range(1, 20):
            state.adventure_log.append(f"冒险日志条目 #{log_idx}：潜入地下金库外围走廊并标记了巡逻路线。")

        state.evidence_records.append(
            EvidenceRecord(
                title="大公爵亲笔密令原件",
                detail="盖有裂纹火漆印的羊皮卷，证实金库钥匙藏在青铜龙雕像底座。",
            )
        )

        chronicle = compile_campaign_chronicle(state, max_chars=5600, anchored_cutoff=0)
        self.assertLessEqual(len(chronicle), 5600)
        self.assertIn("【队伍掌握的证据与重大经历】", chronicle)
        self.assertIn("大公爵亲笔密令原件", chronicle)

    def test_rewind_branch_rolls_back_handoff_and_player_projection_strips_dm_secrets_idempotently(self) -> None:
        state = build_test_state(True)
        state.campaign.phase = "exploration"
        state.campaign.current_chapter_number = 1
        state.campaign.current_chapter_title = "寻友记"

        # 先累积 6 轮（12 条消息）生成检查点 #1
        for i in range(1, 7):
            state.chat_history.append(ChatMessage(role="user", content=f"行动{i}"))
            state.chat_history.append(ChatMessage(role="assistant", content=f"剧情{i}" + ("甲" * 650)))
        state.turn_number = 6
        c1 = generate_compaction_candidate(
            state,
            model=FakeCompactorModel(
                [
                    {
                        "handoff_markdown": "检查点1交接：[DM幕后未揭露] 酒保其实是眼魔暗桩。",
                        "public_recap": "检查点1公开提要：小队抵达酒馆展开调查。",
                        "overused_imagery_blacklist": ["冷汗"],
                    }
                ]
            ),
            force_rolling=True,
        )
        apply_compaction_candidate(state, c1)
        first_covered = state.campaign.compaction.active_handoff.covered_visible_count
        self.assertGreater(first_covered, 0)

        # 再追加 4 轮（共 20 条消息）生成检查点 #2，并额外构造一个过期的后台候选包
        for i in range(7, 11):
            state.chat_history.append(ChatMessage(role="user", content=f"行动{i}"))
            state.chat_history.append(ChatMessage(role="assistant", content=f"剧情{i}" + ("乙" * 650)))
        state.turn_number = 10
        c2 = generate_compaction_candidate(
            state,
            model=FakeCompactorModel(
                [
                    {
                        "handoff_markdown": "检查点2交接：[DM幕后未揭露] 密室陷阱已上膛。",
                        "public_recap": "检查点2公开提要：小队深入走廊。",
                        "overused_imagery_blacklist": ["火光"],
                    }
                ]
            ),
            force_rolling=True,
        )
        apply_compaction_candidate(state, c2)
        second_covered = state.campaign.compaction.active_handoff.covered_visible_count
        self.assertGreater(second_covered, first_covered)

        # 顺带加入一条大章归档用于验证隐私过滤
        state.campaign.completed_chapters.append(
            ChapterRecord(chapter_number=1, title="序幕", summary="序幕完成", status="completed")
        )
        # 先在未回档状态验证双通玩家投影（模拟 GET /api/v1/games/{id}: player_payload -> PlayerGameSnapshot -> player_payload）
        state.campaign.compaction.chapter_archives.append(
            generate_compaction_candidate(
                state,
                model=FakeCompactorModel(
                    [
                        {
                            "executive_digest": "内部主线索引：幕后真凶是红袍法师。",
                            "detailed_handoff": "[DM幕后未揭露] 红袍法师潜伏在钟楼。",
                            "public_summary": "公开章节纪事：你们解开了序幕谜团。",
                            "entity_keywords": ["红袍法师"],
                        }
                    ]
                ),
            ).new_chapter_archive
        )

        pass1 = player_payload(state.model_dump(mode="json"))
        snapshot = PlayerGameSnapshot.model_validate(pass1)
        pass2 = player_payload(snapshot.model_dump(mode="json"))
        serialized = json.dumps(pass2, ensure_ascii=False)

        self.assertIn("检查点2公开提要：小队深入走廊。", serialized)
        self.assertIn("公开章节纪事：你们解开了序幕谜团。", serialized)
        self.assertNotIn("酒保其实是眼魔暗桩", serialized)
        self.assertNotIn("密室陷阱已上膛", serialized)
        self.assertNotIn("红袍法师", serialized)
        self.assertNotIn("handoff_markdown", serialized)
        self.assertNotIn("detailed_handoff", serialized)

        # 验证对话流内联“剧情上下文已压缩”分隔标记经双通投影幂等保留，且全部精确落在对应回合的 DM 回复（偶数可见计数）下方
        markers1 = pass1["campaign"]["compaction"]["markers"]
        markers2 = pass2["campaign"]["compaction"]["markers"]
        self.assertEqual(markers1, markers2)
        self.assertEqual([m["after_visible_count"] for m in markers2], [12, 20])
        self.assertEqual(markers2[0]["kind"], "rolling")
        self.assertEqual(markers2[1]["kind"], "chapter")

        # 模拟玩家回档改写第 first_covered 条之后的历史（截断回 first_covered + 2 并修改台词）
        state.campaign.compaction.chapter_archives.clear()
        state.chat_history = state.chat_history[: first_covered + 2]
        state.chat_history[-2].content = "改写后的全新分支行动！"

        # 旧时间分支的候选 c2 因前缀签名不匹配必须被拒绝安装
        self.assertIsNone(apply_compaction_candidate(state, c2))
        # 对齐检查会自动抛弃失效的检查点 #2，无缝回退到前缀仍然匹配的祖先检查点 #1
        reconcile_compaction_for_state(state)
        self.assertIsNotNone(state.campaign.compaction.active_handoff)
        self.assertEqual(state.campaign.compaction.active_handoff.covered_visible_count, first_covered)
        self.assertIn("检查点1交接", state.campaign.compaction.active_handoff.handoff_markdown)
        rewound_markers = player_payload(state.model_dump(mode="json"))["campaign"]["compaction"]["markers"]
        self.assertTrue(all(m["after_visible_count"] <= len(state.chat_history) for m in rewound_markers))


if __name__ == "__main__":
    unittest.main()
