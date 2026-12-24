"""长流程编年史、势力与 2-hop 活世界检索、以及后台 WorldPrep 队列测试。"""

import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")

from chronicle import append_chronicle_entry, compile_campaign_chronicle, format_campaign_time
from models import ChatMessage, MonsterTemplate
from player_projection import player_payload
from test_helpers import DummyRAGEngine, build_test_state
from world_prep import PlannedEncounter, PlannedEnemyGroup, WorldPrepPlan, WorldPrepQueue, apply_world_prep
from world_state import RecordWorldEntry, agenda_context


class ChronicleAndLivingWorldTests(unittest.TestCase):
    def test_format_campaign_time_and_chronicle_rolling_digest(self):
        self.assertEqual(format_campaign_time(0), "第 1 天 00:00")
        self.assertEqual(format_campaign_time(90060), "第 2 天 01:01")

        state = build_test_state(True)
        state.campaign.current_location = "雾港码头"
        state.campaign.active_objectives = ["查明黑钟会下落", "营救失踪水手"]
        append_chronicle_entry(state, "milestone", "初抵雾港", "队伍在雨夜接下码头失踪案。")
        for idx in range(16):
            state.chat_history.append(ChatMessage(role="user" if idx % 2 == 0 else "assistant", content=f"历史第{idx}轮剧情内容"))

        text = compile_campaign_chronicle(state, max_chars=4200, recent_chat_window=12)
        self.assertIn("雾港码头", text)
        self.assertIn("查明黑钟会下落", text)
        self.assertIn("初抵雾港", text)
        self.assertIn("【更早剧情摘要】", text)
        self.assertIn("历史第0轮剧情内容", text)

    def test_faction_and_two_hop_grouped_chinese_world_context(self):
        state = build_test_state(True)
        entries = [
            RecordWorldEntry(
                entry_id="black-bell",
                fact={
                    "kind": "faction",
                    "title": "黑钟会",
                    "summary": "暗中掌控旧港走私网络的秘社。",
                    "goal": "唤醒河底沉钟。",
                    "attitude": "敌对",
                    "standing": -3,
                },
                basis="开场设定",
            ),
            RecordWorldEntry(
                entry_id="dock-warehouse",
                fact={
                    "kind": "location",
                    "title": "三号货仓",
                    "summary": "堆满潮湿盐袋的秘密接头点。",
                    "links": ["black-bell"],
                },
                basis="开场设定",
            ),
            RecordWorldEntry(
                entry_id="ferryman",
                fact={
                    "kind": "npc",
                    "title": "渡船人老陈",
                    "summary": "沉默寡言的老船夫。",
                    "motive": "偿还欠黑钟会的债务。",
                    "attitude": "谨慎",
                    "links": ["dock-warehouse"],
                },
                basis="开场设定",
            ),
            RecordWorldEntry(
                entry_id="quest-sailors",
                fact={
                    "kind": "quest",
                    "title": "失踪的水手",
                    "summary": "找到三名失踪船员的下落。",
                    "status": "open",
                },
                basis="开场设定",
            ),
        ]
        for cmd in entries:
            state.world.entries[cmd.entry_id] = cmd.apply(state)

        # Query mentions ferryman -> 1-hop dock-warehouse -> 2-hop black-bell
        ctx = state.world.context("我去找渡船人老陈打听消息", max_chars=2400)
        self.assertIn("【开放任务】", ctx)
        self.assertIn("【势力与人物】", ctx)
        self.assertIn("【地点、秘密与线索】", ctx)
        self.assertIn("黑钟会", ctx)
        self.assertIn("声望：-3", ctx)
        self.assertIn("三号货仓", ctx)

    def test_world_prep_partial_adoption_skips_conflicts_and_queue_consumes(self):
        state = build_test_state(True)
        existing = RecordWorldEntry(
            entry_id="old-tower",
            fact={"kind": "location", "title": "旧塔", "summary": "已被雷劈裂的石塔。"},
            basis="已有设定",
        )
        state.world.entries["old-tower"] = existing.apply(state)

        plan = WorldPrepPlan(
            entries=[
                # Conflicting ID -> must be skipped without overwriting existing
                RecordWorldEntry(
                    entry_id="old-tower",
                    fact={"kind": "location", "title": "被覆盖的旧塔", "summary": "不应写入。"},
                    basis="冲突草稿",
                ),
                # Fresh ID -> must be adopted
                RecordWorldEntry(
                    entry_id="watch-captain",
                    fact={
                        "kind": "npc",
                        "title": "守备队长",
                        "summary": "驻守雾港南门的严厉军官。",
                        "motive": "维持港口秩序。",
                        "attitude": "中立",
                        "links": ["old-tower"],
                    },
                    basis="后台预筹划",
                ),
            ]
        )
        result = apply_world_prep(state, plan)
        self.assertEqual(result["applied_ids"], ["watch-captain"])
        self.assertEqual(result["skipped_ids"], ["old-tower"])
        self.assertEqual(state.world.entries["old-tower"].fact.title, "旧塔")
        self.assertIn("watch-captain", state.world.entries)
        self.assertTrue(any(ev.type == "world_prepared" and ev.payload.get("visibility") == "hidden" for ev in state.timeline))

        # Test queue scheduling and consumption
        queue = WorldPrepQueue(
            generator=lambda _s: WorldPrepPlan(
                entries=[
                    RecordWorldEntry(
                        entry_id="hidden-cellar",
                        fact={"kind": "location", "title": "密室地窖", "summary": "旧塔下的潮湿通道。"},
                        basis="异步预筹划",
                    )
                ]
            )
        )
        try:
            self.assertTrue(queue.schedule(state))
            queue._pending[state.game_id].future.result(timeout=5)
            consumed = queue.consume_if_ready(state)
            self.assertIsNotNone(consumed)
            self.assertEqual(consumed["applied_ids"], ["hidden-cellar"])
        finally:
            queue.close()

    def test_world_prep_persists_validated_encounters_to_private_agenda_and_Rejects_absurd(self):
        state = build_test_state(True)
        state.monster_templates["dock-thug"] = MonsterTemplate(
            monster_id="dock-thug",
            name="码头打手",
            challenge_rating="1/4",
            hp_max=11,
            ac=12,
        )
        state.monster_templates["ancient-wyrm"] = MonsterTemplate(
            monster_id="ancient-wyrm",
            name="远古红龙",
            challenge_rating="24",
            hp_max=500,
            ac=22,
        )
        plan = WorldPrepPlan(
            entries=[
                RecordWorldEntry(
                    entry_id="salt-shed",
                    fact={"kind": "location", "title": "旧盐棚", "summary": "雾港北侧废弃盐棚。"},
                    basis="后台筹划",
                )
            ],
            encounters=[
                PlannedEncounter(
                    encounter_id="ambush-salt-shed",
                    title="盐棚暗哨伏击",
                    location_id="salt-shed",
                    summary="玩家闯入盐棚内间撬锁时触发。",
                    target_difficulty="moderate",
                    enemies=[PlannedEnemyGroup(monster_id="dock-thug", count=1)],
                ),
                # Absurd CR 24 encounter for level 1 party -> must be rejected
                PlannedEncounter(
                    encounter_id="wyrm-doom",
                    title="灭世龙袭",
                    location_id="salt-shed",
                    summary="不应通过预算校验。",
                    target_difficulty="high",
                    enemies=[PlannedEnemyGroup(monster_id="ancient-wyrm", count=1)],
                ),
            ],
        )
        outcome = apply_world_prep(state, plan)
        self.assertEqual(outcome["applied_ids"], ["salt-shed"])
        self.assertEqual(outcome["applied_encounter_ids"], ["ambush-salt-shed"])
        self.assertIn("wyrm-doom", outcome["skipped_encounter_ids"])
        self.assertIn("ambush-salt-shed", state.world.prepared_encounters)

        # DM private agenda receives the prepared encounter draft
        agenda = agenda_context(state)
        self.assertIn("DM 幕后预备遭遇", agenda)
        self.assertIn("盐棚暗哨伏击", agenda)
        self.assertIn("码头打手", agenda)

        # Player projection never leaks prepared encounters
        projected = player_payload(state.model_dump(mode="json"))
        self.assertNotIn("ambush-salt-shed", str(projected))
        self.assertNotIn("盐棚暗哨伏击", str(projected))

    def test_world_prep_survives_rolled_back_turn_and_commits_on_next_turn(self):
        from agent_tools import AgentToolService
        from dm_engine import DMEngine
        from langchain_core.messages import AIMessage
        from rules_catalog import RuleCatalog
        from storage import MonsterStorage

        state = build_test_state(True)
        state.campaign.preparation_enabled = True
        queue = WorldPrepQueue(
            generator=lambda _s: WorldPrepPlan(
                entries=[
                    RecordWorldEntry(
                        entry_id="smuggler-ledger",
                        fact={"kind": "secret", "title": "走私暗账", "summary": "记录着子夜交接的船名。"},
                        basis="后台预筹划",
                    )
                ]
            )
        )
        service = AgentToolService(DummyRAGEngine(), MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory", world_prep=queue)
        self.addCleanup(engine.close)

        self.assertTrue(queue.schedule(state))
        queue._pending[state.game_id].future.result(timeout=5)

        class TwoTurnModel:
            def __init__(self):
                self.calls = 0

            def bind_tools(self, _tools):
                return self

            def bind(self, **_kw):
                return self

            def invoke(self, _msgs):
                self.calls += 1
                if self.calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[{"id": "c-conf", "name": "report_rule_conflict", "args": {"message": "该行动不符合规则，请调整。"}}],
                    )
                return AIMessage(content="雾气在栈桥边缓缓流动。")

        engine._model = TwoTurnModel()
        # Turn 1 rolls back on report_rule_conflict -> must NOT lose the queued WorldPrepPlan!
        r1 = engine.run_turn(state, "我尝试违规动作。")
        self.assertEqual(r1.turn_status, "rules_feedback")
        self.assertNotIn("smuggler-ledger", r1.game_state.world.entries)
        self.assertIsNotNone(queue.peek_if_ready(state.game_id))

        # Turn 2 succeeds -> adopts and acknowledges the queued WorldPrepPlan
        r2 = engine.run_turn(r1.game_state, "我观察栈桥四周。")
        self.assertEqual(r2.turn_status, "completed")
        self.assertIn("smuggler-ledger", r2.game_state.world.entries)
        self.assertIsNone(queue.peek_if_ready(state.game_id))


if __name__ == "__main__":
    unittest.main()
