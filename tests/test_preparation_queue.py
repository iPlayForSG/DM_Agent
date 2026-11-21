import asyncio
import os
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")

from langchain_core.messages import AIMessage

from adventure_preparation import PreparationProposal
from agent_tools import AgentToolService
from dm_graph import DMGraphRunner
from models import SessionEvent
from player_projection import player_payload
from preparation_queue import PreparationQueue, preparation_key
import test_dm_loop_acceptance as fixtures


def proposal_for(state):
    return PreparationProposal.model_validate({
        "adventure_id": state.campaign.selected_adventure_id,
        "entries": [{
            "entry_id": "lantern-keeper", "basis": "码头登记簿",
            "fact": {"kind": "npc", "title": "守灯人", "summary": "值夜的船工",
                     "motive": "赎回黑曜石戒指", "attitude": "谨慎"},
        }],
    })


class PreparationLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.state = fixtures.DMLoopAcceptanceTests.build_state()
        self.queue = PreparationQueue()
        self.runner = DMGraphRunner(fixtures.DisabledRAG(), AgentToolService(None, None, None),
                                    enable_model=True, checkpoint_mode="memory")
        self.runner.preparation = self.queue
        self.addCleanup(self.runner.close)

    def test_committed_once_and_hidden_in_public_snapshot(self):
        self.queue.offer(self.state, proposal_for(self.state))
        self.runner._model = fixtures.RecordingModel([AIMessage(content="渡口的灯亮了。")])
        done = self.runner.run_turn(self.state, "我向守卫打听旧塔。")
        self.assertEqual(done.turn_status, "completed")
        self.assertIn("lantern-keeper", done.game_state.world.entries)
        self.assertNotIn("lantern-keeper", str(player_payload(done.model_dump(mode="json"))))
        self.assertNotIn("赎回黑曜石戒指", str(player_payload(done.model_dump(mode="json"))))
        self.assertIsNone(self.queue.stage(done.game_state, lambda *_: self.fail("repeated adoption")))
        self.assertEqual(self.state.world.entries, {})

    def test_failed_turn_retries_original_proposal(self):
        self.queue.offer(self.state, proposal_for(self.state))
        self.runner._model = fixtures.RecordingModel([])
        failed = self.runner.run_turn(self.state, "我向守卫打听旧塔。")
        self.assertEqual(failed.turn_status, "failed")
        self.assertEqual(failed.game_state.world.entries, {})
        self.runner._model = fixtures.RecordingModel([AIMessage(content="守卫向你点头。")])
        retried = self.runner.run_turn(failed.game_state, "我向守卫打听旧塔。")
        self.assertIn("lantern-keeper", retried.game_state.world.entries)

    def test_interrupt_holds_entire_adoption_until_resume(self):
        self.queue.offer(self.state, proposal_for(self.state))
        ask = AIMessage(content="", tool_calls=[{
            "id": "choice", "name": "request_player_choice",
            "args": {"prompt": "你想先去哪？", "options": ["门廊", "岸边"]},
        }])
        self.runner._model = fixtures.RecordingModel([ask, AIMessage(content="你沿岸巡视。")])
        paused = self.runner.run_turn(self.state, "我向守卫打听旧塔。")
        self.assertEqual(paused.turn_status, "input_required")
        self.assertFalse(paused.game_state.world.entries)
        self.assertFalse(paused.state_delta)
        resumed = self.runner.resume_turn(paused.game_state, "岸边")
        self.assertEqual(resumed.turn_status, "completed")
        self.assertIn("lantern-keeper", resumed.game_state.world.entries)

    def test_revision_and_rewrite_change_lineage(self):
        self.state.timeline.append(SessionEvent(type="assistant_response", summary="合成历史"))
        self.queue.offer(self.state, proposal_for(self.state))
        branch = self.state.model_copy(deep=True)
        branch.timeline[-1] = SessionEvent(type="assistant_response", summary="改写")
        self.assertIsNone(self.queue.stage(branch, lambda *_: self.fail("old branch")))
        key = preparation_key(branch)
        branch.timeline.append(SessionEvent(type="chapter_recorded", summary="章末",
                                           payload={"status": "completed"}))
        self.assertNotEqual(key, preparation_key(branch))

    def test_intervening_dm_write_takes_precedence_over_same_milestone_proposal(self):
        proposal = proposal_for(self.state)
        self.queue.offer(self.state, proposal)
        updated = proposal.entries[0].model_dump()
        updated["fact"]["attitude"] = "已建立信任"
        self.assertTrue(self.runner.tool_service.record_world_entry(self.state, **updated).ok)
        self.assertIsNone(self.queue.stage(self.state, lambda *_: self.fail("stale world write")))
        self.assertEqual(self.state.world.entries["lantern-keeper"].fact.attitude, "已建立信任")

    def test_selection_and_chapter_publish_launch_after_storage_commit(self):
        import main as api
        from fastapi.testclient import TestClient
        from test_main_streaming import FakeStorage

        store = FakeStorage(self.state.model_copy(deep=True))
        hook_id = self.state.campaign.selected_adventure_id
        store.state.campaign.selected_adventure_id = None
        store.state.campaign.setup_complete = False
        observed = []

        def schedule(saved):
            self.assertIs(store.saved_state, saved)
            observed.append(preparation_key(saved))

        chapter = AIMessage(content="", tool_calls=[{
            "id": "end-chapter", "name": "record_chapter_progress",
            "args": {"chapter_title": "第一章", "chapter_number": 1, "summary": "守卫已归队", "completed": True},
        }])
        self.runner._model = fixtures.RecordingModel([chapter, AIMessage(content="守卫回到了渡口。")])
        with patch.object(api, "game_storage", store), patch.object(api.agent, "dm_graph_runner", self.runner), \
                patch.object(api.agent, "schedule_adventure_preparation", side_effect=schedule), TestClient(api.app) as client:
            url = "/api/v1/games/" + self.state.game_id
            self.assertEqual(client.post(url + "/select-adventure", json={"adventure_id": hook_id}).status_code, 200)
            result = client.post(url + "/turns", json={"message": "请记录章节进度，本章已完成。"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["turn_status"], "completed")
            self.assertEqual(len(store.state.campaign.completed_chapters), 1)
        self.assertEqual(len(set(observed)), 2)

    def test_generation_runs_off_turn_and_deduplicates(self):
        self.state.campaign.preparation_enabled = True
        async def scenario():
            started, release = Event(), Event()

            def generate(state, _model):
                started.set()
                release.wait(5)
                return proposal_for(state)

            with patch("preparation_queue.generate_proposal", side_effect=generate) as model:
                self.queue.schedule(self.state, object)
                self.queue.schedule(self.state, object)
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                self.assertEqual(self.state.world.entries, {})
                release.set()
                await asyncio.gather(*self.queue._tasks.values())
                self.queue.schedule(self.state, object)
                self.assertEqual(model.call_count, 1)

        asyncio.run(scenario())

    def test_old_save_reads_and_later_chapter_never_enroll_it(self):
        import main as api
        from fastapi.testclient import TestClient
        from test_main_streaming import FakeStorage
        self.state.turn_number = 40
        raw = self.state.model_dump(mode="json")
        raw["schema_version"] = 4
        raw.pop("world")
        del raw["campaign"]["preparation_enabled"]
        store = FakeStorage(type(self.state).model_validate(raw))
        chapter = AIMessage(content="", tool_calls=[{
            "id": "chapter", "name": "record_chapter_progress",
            "args": {"chapter_title": "旧章", "chapter_number": 1, "summary": "渡口已解围", "completed": True},
        }])
        self.runner._model = fixtures.RecordingModel([chapter, AIMessage(content="渡口恢复了平静。")])
        with patch.object(api, "game_storage", store), patch.object(api.agent, "dm_graph_runner", self.runner), \
                patch.object(api.agent, "schedule_adventure_preparation") as schedule, TestClient(api.app) as client:
            url = "/api/v1/games/" + self.state.game_id
            self.assertEqual(client.get(url).status_code, 200)
            result = client.post(url + "/turns", json={"message": "请记录章节进度，本章已完成。"})
            self.assertEqual(result.json()["turn_status"], "completed")
            self.assertTrue(store.state.campaign.completed_chapters)
            self.assertEqual(client.get(url).status_code, 200)
            schedule.assert_not_called()

    def test_get_on_enrolled_save_does_not_start_a_job(self):
        import main as api
        from fastapi.testclient import TestClient
        from test_main_streaming import FakeStorage
        self.state.campaign.preparation_enabled = True
        with patch.object(api, "game_storage", FakeStorage(self.state)), \
                patch.object(api.agent, "schedule_adventure_preparation") as schedule, TestClient(api.app) as client:
            self.assertEqual(client.get("/api/v1/games/" + self.state.game_id).status_code, 200)
            schedule.assert_not_called()

    def test_legacy_selection_option_is_projected_without_saving(self):
        import main as api
        from adventure_service import AI_GENERATED_ADVENTURE_ID
        from fastapi.testclient import TestClient
        from test_main_streaming import FakeStorage
        self.state.campaign.selected_adventure_id = None
        self.state.campaign.phase = "adventure_selection"
        before = self.state.model_dump(mode="json")
        store = FakeStorage(self.state)
        with patch.object(api, "game_storage", store), patch.object(store, "save_game") as save, TestClient(api.app) as client:
            body = client.get("/api/v1/games/" + self.state.game_id).json()
            self.assertIn(AI_GENERATED_ADVENTURE_ID, [h["adventure_id"] for h in body["campaign"]["available_adventures"]])
            self.assertEqual(self.state.model_dump(mode="json"), before)
            save.assert_not_called()

    def test_retry_limit_is_per_milestone(self):
        self.state.campaign.preparation_enabled = True
        async def check(exc, expected):
            queue = PreparationQueue()
            with patch("preparation_queue.generate_proposal", side_effect=exc) as generate, \
                    patch("preparation_queue.asyncio.sleep"):
                for _ in range(3):
                    queue.schedule(self.state, object)
                    await asyncio.gather(*queue._tasks.values())
                self.assertEqual(generate.call_count, expected)
        asyncio.run(check(ValueError("invalid proposal"), 1))
        asyncio.run(check(TimeoutError("provider timeout"), 2))
