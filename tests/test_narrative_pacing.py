"""卡片战斗标识不等于整条回复篇幅豁免。"""
import os, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
os.environ.setdefault('DM_AGENT_SKIP_DOTENV', '1')
os.environ.setdefault('LANGGRAPH_CHECKPOINT_MODE', 'memory')
from combat_flow import initial_flow, after_tool, narrative_scope, guidance
from game_logic import GameLogic
from dm_engine import DMEngine as DMGraphRunner
from prompts import build_dm_instruction
import test_helpers as fixtures


class NarrativePacingTests(unittest.TestCase):
    def setUp(self):
        self.state = fixtures.DMGraphWorkflowTests()._build_state(True)
        self.state.campaign.reply_min_chars = 300
        self.state.campaign.reply_max_chars = 900
        self.runner = DMGraphRunner(fixtures.DummyRAGEngine(), checkpoint_mode='memory')
        self.addCleanup(self.runner.close)

    def start_combat(self, state):
        logic = GameLogic(state)
        enc = logic.start_encounter(['Test enemy'])
        for c in enc.combatants.values():
            logic.set_initiative(c.combatant_id, 20 if c.side == 'party' else 10)

    def finalize(self, before, after, text, flow):
        return self.runner._finalize_turn({
            'initial_game_state': before.model_dump(mode='json'),
            'game_state': after.model_dump(mode='json'),
            'combat_flow': flow,
            'final_response': text,
            'turn_status': 'completed',
        })

    def test_scope_tracks_scene_entry_instead_of_combat_message_color(self):
        before = self.state.model_copy(deep=True)
        flow = initial_flow(before)
        self.assertEqual(narrative_scope(before, flow), 'story')
        self.start_combat(self.state)
        flow = after_tool(before, self.state, flow, 'start_encounter')
        self.assertEqual(narrative_scope(self.state, flow), 'mixed')
        self.assertEqual(narrative_scope(self.state, initial_flow(self.state)), 'combat')
        GameLogic(self.state).end_encounter()
        self.assertEqual(narrative_scope(self.state, flow, before.model_dump(mode='json')), 'mixed')

    def test_mixed_reply_commits_without_mutating_length_preference(self):
        before = self.state.model_copy(deep=True)
        self.start_combat(self.state)
        result = self.finalize(before, self.state, '先交谈，再交锋。', {'combat': True})
        self.assertEqual(result['turn_status'], 'completed')
        self.assertEqual(result['game_state']['chat_history'][-1]['narrative_mode'], 'combat')
        self.assertEqual(result['game_state']['campaign']['reply_min_chars'], 300)

    def test_short_combat_is_optional_but_rich_combat_is_not_trimmed(self):
        self.start_combat(self.state)
        before = self.state.model_copy(deep=True)
        for text in ['刀锋相交，轮到你了。', '盾沿震颤，守住的门仍在身后，敌人收刀盯住缺口。' * 25]:
            with self.subTest(length=len(text)):
                result = self.finalize(before, self.state, text, initial_flow(before))
                self.assertEqual(result['final_response'], text)

    def test_pure_combat_ending_commits_cleanly(self):
        self.start_combat(self.state)
        before = self.state.model_copy(deep=True)
        GameLogic(self.state).end_encounter()
        result = self.finalize(before, self.state, '交锋已结束。', {'combat': True})
        self.assertEqual(result['turn_status'], 'completed')

    def test_prompt_allows_detail_and_keeps_precombat_story(self):
        story_prompt = build_dm_instruction(
            state_summary='synthetic',
            recent_history='',
            rag_enabled=False,
            pacing_scope='story',
            reply_min_chars=300,
            reply_max_chars=900,
        )
        self.assertIn('叙事篇幅与节奏：', story_prompt)
        self.assertIn('不少于 300 个可见中文字符', story_prompt)
        self.assertIn('不超过 900 个可见中文字符', story_prompt)

        mixed_prompt = build_dm_instruction(
            state_summary='synthetic',
            recent_history='',
            rag_enabled=False,
            pacing_scope='mixed',
            reply_min_chars=1500,
            reply_max_chars=0,
        )
        self.assertIn('进入战斗后不要在最终回复中丢掉这段铺垫', mixed_prompt)
        self.assertIn('60%–80%', mixed_prompt)
        self.assertIn('900–1500 个可见中文字符', mixed_prompt)
        self.assertNotIn('不少于 1500 个可见中文字符', mixed_prompt)

        combat_prompt = build_dm_instruction(
            state_summary='synthetic',
            recent_history='',
            rag_enabled=False,
            pacing_scope='combat',
            reply_min_chars=1500,
            reply_max_chars=0,
        )
        self.assertIn('60%–80%', combat_prompt)
        self.assertIn('900–1200 个可见中文字符', combat_prompt)
        self.assertNotIn('不少于 1500 个可见中文字符', combat_prompt)

        combat_range_prompt = build_dm_instruction(
            state_summary='synthetic',
            recent_history='',
            rag_enabled=False,
            pacing_scope='combat',
            reply_min_chars=300,
            reply_max_chars=900,
        )
        self.assertIn('180–240 个可见中文字符', combat_range_prompt)
        self.assertIn('不超过 720 个可见中文字符', combat_range_prompt)
        self.assertNotIn('combat recap', guidance(self.state, {'combat': True, 'started_in_combat': True, 'stop_at_player': True}))

    def test_no_limits_and_no_new_action_still_have_scene_pacing(self):
        prompt = build_dm_instruction(
            state_summary='Only established facts; no new player action.',
            recent_history='',
            rag_enabled=False,
            reply_min_chars=0,
            reply_max_chars=0,
        )
        self.assertIn('未设置强制字数限制', prompt)
        self.assertIn('不能为写得精彩而增添', prompt)
