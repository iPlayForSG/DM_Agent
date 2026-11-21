"""离线准备助手的提案、校验和事务前暂存边界。"""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from langchain_core.messages import AIMessage

from adventure_preparation import generate_proposal, PreparationProposal, stage_proposal, validate_proposal
from agent_tools import AgentToolExecution, AgentToolService
from models import AdventureHook, ChapterRecord, Character, ChatMessage, GameState, MonsterTemplate
from player_projection import player_payload
from world_state import Clock
from utils.constrained_preparation import generate_constrained


def make_state():
    game = GameState(game_id="prep")
    pc = Character(name="纱织", class_name="Fighter", level=1)
    game.characters[pc.character_id] = pc
    game.active_character_id = pc.character_id
    adventure = AdventureHook(title="西堤税关", summary="退潮时找出被藏起的通关印。")
    game.campaign.available_adventures = [adventure]
    game.campaign.selected_adventure_id = adventure.adventure_id
    game.campaign.setup_complete = True
    game.scene = game.campaign.phase = "exploration"
    return game


def record(key, kind, links=(), **fields):
    return {"entry_id": key, "basis": "章节底稿", "fact": {
        "kind": kind, "title": key, "summary": f"本章独立观察 {key}", "links": list(links), **fields,
    }}


def make_payload(game):
    return {
        "adventure_id": game.campaign.selected_adventure_id,
        "entries": [
            record("clue-one", "clue", ["smuggling", "dock"]),
            record("dock", "location", ["watcher"]),
            record("smuggling", "secret"),
            record("watcher", "npc", ["dock"], motive="找回证人", attitude="谨慎"),
            record("clue-two", "clue", ["smuggling"]),
            record("clue-three", "clue", ["smuggling"]),
            record("departure", "clock", ["dock"], segments=4, trigger="装完一袋粮食"),
        ],
    }


class RespondingModel:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(list(messages))
        return AIMessage(content=json.dumps(next(self.answers), ensure_ascii=False))


class AdventurePreparationTests(unittest.TestCase):
    def setUp(self):
        self.game = make_state()
        self.service = AgentToolService(None, None, None)
        self.executed = []

    def execute(self, state, tool_name, args):
        self.assertIsNot(state, self.game)
        self.assertEqual(tool_name, "record_world_entry")
        self.executed.append(args["entry_id"])
        return self.service.record_world_entry(state, **args)

    def test_generate_read_only_offline_repairs_once_without_transcript(self):
        self.game.chat_history.append(ChatMessage(role="user", content="绝不交给准备模型的完整对话"))
        before = self.game.model_dump()
        model = RespondingModel({"world": "bad-shape"}, make_payload(self.game))
        proposal = generate_proposal(self.game, model)
        self.assertEqual(len(model.calls), 2)
        self.assertNotIn(self.game.chat_history[-1].content, model.calls[0][1].content)
        self.assertEqual(proposal.adventure_id, self.game.campaign.selected_adventure_id)
        self.assertEqual(self.game.model_dump(), before)
        with self.assertRaisesRegex(ValueError, "did not pass validation"):
            generate_proposal(self.game, RespondingModel({}, {}))

    def test_real_tools_stage_cycles_and_keep_progress_and_player_knowledge(self):
        payload = make_payload(self.game)
        payload["encounters"] = [{"entry_id": "dock", "enemies": [{"monster_id": "mon-mm25-bandit", "count": 2}]}]
        candidate, receipts = stage_proposal(self.game, PreparationProposal.model_validate(payload), self.execute)
        self.assertEqual(self.game.world.entries, {})
        self.assertEqual(len(self.executed), len(receipts))
        self.assertTrue(all(result.tool_result.payload["visibility"] == "hidden" for result in receipts))
        self.assertEqual(candidate.world.entries["watcher"].fact.links, ["dock"])
        self.assertEqual(candidate.world.entries["dock"].fact.links, ["watcher"])
        self.assertIn("CR", candidate.world.entries["dock"].basis)
        self.assertIsNone(candidate.encounter)
        self.assertEqual(player_payload(candidate.model_dump())["known_world"], [])
        self.service.advance_world_clock(candidate, entry_id="departure", expected_progress=0, steps=1, basis="一袋粮食已装船")
        self.service.reveal_world_entry(candidate, entry_id="departure", title="船正待发", summary="船工在解缆。")
        change = {"entry_id": "departure", "basis": "刚结束的章节",
                  "fact": {"kind": "clock", "title": "将离港", "summary": "旧堤泊位", "segments": 4, "trigger": "绳索松开"}}
        revision = PreparationProposal.model_validate({"adventure_id": payload["adventure_id"], "entries": [change]})
        revised, _ = stage_proposal(candidate, revision, self.execute)
        clock = revised.world.entries["departure"]
        self.assertIsInstance(clock.fact, Clock)
        self.assertEqual(clock.progress, 1)
        self.assertEqual(clock.discovery, candidate.world.entries["departure"].discovery)
        self.assertEqual(clock.fact.links, ["dock"])
        self.assertEqual(candidate.world.entries["departure"].fact.title, "departure")

    def test_invalid_refs_missing_distinct_clues_and_forbidden_fields(self):
        def duplicate_clue(payload):
            payload["entries"][4]["fact"]["summary"] = payload["entries"][0]["fact"]["summary"]
        for invalid in (
            lambda obj: obj.update(adventure_id="other"),
            lambda obj: obj["entries"][3]["fact"].update(links=["missing"]),
            lambda obj: obj["entries"][3]["fact"].update(actor_id="guessed"),
            lambda obj: obj["entries"][0]["fact"].update(evidence_id="imagined"),
            lambda obj: obj["entries"].append(obj["entries"][0]),
            lambda obj: obj["entries"].pop(4),
            duplicate_clue,
            lambda obj: obj["entries"][2].update(discovery={"title": "泄露", "summary": "泄露"}),
        ):
            with self.subTest(invalid=invalid):
                payload = make_payload(self.game)
                invalid(payload)
                with self.assertRaises(ValueError):
                    stage_proposal(self.game, PreparationProposal.model_validate(payload), self.execute)
        self.assertFalse(self.executed)
        self.assertEqual(self.game.world.entries, {})

    def test_budget_uses_verified_templates_and_all_enemies(self):
        monster = MonsterTemplate(name="本局泥怪", challenge_rating="2")
        self.game.monster_templates[monster.monster_id] = monster
        for enemies in (
            [{"monster_id": "invented", "count": 1}],
            [{"monster_id": monster.monster_id, "count": 1}],
            [{"monster_id": "mon-mm25-bandit", "count": 20}],
            [{"monster_id": "mon-mm25-bandit", "count": 0}],
            [{"monster_id": "mon-mm25-bandit", "count": 1, "cr": "0"}],
        ):
            with self.subTest(enemies=enemies):
                payload = make_payload(self.game)
                payload["encounters"] = [{"entry_id": "dock", "enemies": enemies}]
                with self.assertRaises(ValueError):
                    validate_proposal(self.game, PreparationProposal.model_validate(payload))

    def test_revision_repairs_sparse_old_secrets_from_actual_completed_chapter(self):
        self.service.record_world_entry(self.game, **record("sealed-room", "secret"))
        self.service.record_world_entry(self.game, **record("seen", "clue", ["sealed-room"]))
        self.game.campaign.completed_chapters.append(ChapterRecord(
            chapter_number=1, title="退潮", summary="队伍救出掌印人，决定从西桥再进城。"))
        target = {
            "adventure_id": self.game.campaign.selected_adventure_id,
            "entries": [record("door", "clue", ["sealed-room"]), record("boat", "clue", ["sealed-room"])],
        }
        model = RespondingModel(target)
        proposal = generate_proposal(self.game, model)
        self.assertIn(self.game.campaign.completed_chapters[0].summary, model.calls[0][1].content)
        revised, _ = stage_proposal(self.game, proposal, self.execute)
        self.assertEqual(set(revised.world.entries), {"sealed-room", "seen", "door", "boat"})
        target["entries"][0]["fact"]["links"].append("unknown")
        with self.assertRaisesRegex(ValueError, "existing"):
            stage_proposal(self.game, PreparationProposal.model_validate(target), self.execute)
        self.assertEqual(set(self.game.world.entries), {"sealed-room", "seen"})

    def test_unrelated_improvised_secret_does_not_block_revision(self):
        self.assertTrue(self.service.record_world_entry(self.game, **record("improvised", "secret")).ok)
        npc = record("scribe", "npc")
        npc["fact"].update(motive="找回账册", attitude="友好")
        payload = {"adventure_id": self.game.campaign.selected_adventure_id, "entries": [npc]}
        staged, _ = stage_proposal(self.game, PreparationProposal.model_validate(payload), self.execute)
        self.assertEqual(set(staged.world.entries), {"improvised", "scribe"})
        payload["entries"].append(record("improvised", "secret"))
        with self.assertRaisesRegex(ValueError, "three distinct"):
            validate_proposal(self.game, PreparationProposal.model_validate(payload))

    def test_absence_does_not_make_a_preparation_clock_trigger(self):
        payload = make_payload(self.game)
        clock = next(e for e in payload["entries"] if e["fact"]["kind"] == "clock")
        clock["fact"]["trigger"] = "队伍未能看守系船桩则推进一格。"
        with self.assertRaisesRegex(ValueError, "positive event"):
            validate_proposal(self.game, PreparationProposal.model_validate(payload))
        clock["fact"]["trigger"] = "每找到一份没有署名的运单，推进一格。"
        validate_proposal(self.game, PreparationProposal.model_validate(payload))

    def test_tool_rejection_discards_earlier_staged_records(self):
        def reject_third(candidate, name, args):
            if len(self.executed) == 2:
                return AgentToolExecution(ok=False, error="phase no longer allows this write")
            return self.execute(candidate, name, args)
        proposal = PreparationProposal.model_validate(make_payload(self.game))
        with self.assertRaisesRegex(ValueError, "declined"):
            stage_proposal(self.game, proposal, reject_third)
        self.assertEqual(len(self.executed), 2)
        self.assertFalse(self.game.world.entries)

    def test_benchmark_passes_constraints_to_planner_without_copying_authored_world(self):
        brief = json.loads((Path(__file__).resolve().parents[1] / "backend/utils/fixtures/fog_ferry.json").read_text("utf-8"))
        payload = {"adventure_id": self.game.campaign.selected_adventure_id, "entries": brief["entries"]}
        novel_summary = "新构思：守闸的人每隔一刻钟量一次铜管内的水深。"
        authored_text = brief["entries"][0]["fact"]["summary"]
        new_entries = json.loads(json.dumps(payload["entries"]))
        new_entries[0]["fact"]["summary"] = novel_summary
        model = RespondingModel({**payload, "entries": new_entries})
        output = generate_constrained(self.game, model, brief)
        self.assertEqual(output.entries[0].fact.summary, novel_summary)
        self.assertNotIn(authored_text, model.calls[0][1].content)
        self.assertIn(brief["private_markers"][0], model.calls[0][1].content)
        product = RespondingModel(payload)
        generate_proposal(self.game, product)
        self.assertNotIn("private_markers", product.calls[0][0].content)
        self.assertNotIn("required", json.loads(product.calls[0][1].content))
