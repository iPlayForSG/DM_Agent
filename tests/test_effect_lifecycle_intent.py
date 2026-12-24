"""已存在法术的等待/维持不触发重施；状态及反馈来自实际效果。"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from game_logic import GameLogic
from combat_status import combat_status_entries
from dm_engine import DMEngine as DMGraphRunner
from roll_capture import capture_rolls
from langchain_core.messages import AIMessage
from test_combat_control import Script,call
import test_generic_spell_resolution as spell_fixtures



class EffectLifecycleIntentTests(unittest.TestCase):
    def setUp(self):
        fixture=spell_fixtures.GenericSpellTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        self.state,self.service,self.ids,self.hero=fixture.state,fixture.service,fixture.ids,fixture.hero
        fixture.cast('魅惑人类',self.ids[1]);fixture.cast('交友术',self.ids[0])
        for slot in self.state.get_active_char().spells.slots.values():slot.used=slot.total
        self.library=self.service.library

    def test_authoritative_summary_has_real_triggers_and_concentration(self):
        summary=GameLogic(self.state).get_state_summary()
        self.assertIn('Concentration: 交友术',summary)
        self.assertIn('concentration=not required',summary)
        self.assertIn('remaining 60s',summary)
        self.assertIn('repeat saves: none',summary)
        self.assertNotIn('Turn-end save; damage save has advantage',summary)
        self.state.active_spell_effects[0].save_name=''
        self.assertIn('no initial saving throw required',GameLogic(self.state).get_state_summary())

    def test_wait_expires_only_friends_without_new_saves_or_slot_spending(self):
        slots=deepcopy(self.state.get_active_char().spells.slots)
        entries=combat_status_entries(self.state,self.hero)
        concentration=next(e for e in entries if e['kind']=='concentration')
        self.assertIn('持刀地精',concentration['source']);self.assertIn('60',concentration['source'])
        with capture_rolls() as rolls:
            result=self.service.advance_time(self.state,60,'按玩家声明等待一分钟')
        self.assertTrue(result.ok,result.error)
        self.assertEqual(rolls.records,[])
        self.assertEqual(self.state.get_active_char().spells.slots,slots)
        self.assertEqual(self.state.get_active_char().concentration_spell,'')
        self.assertEqual([e.rule_id for e in self.state.active_spell_effects],['charm_person'])
        self.assertEqual(self.state.active_spell_effects[0].expires_at_seconds-self.state.rules_time_seconds,3540)
        self.assertFalse(any(e['kind']=='concentration' for e in combat_status_entries(self.state,self.hero)))

    def test_full_graph_resolves_wait_without_forced_cast(self):
        runner=DMGraphRunner(self.service.rag_engine,tool_service=self.service,enable_model=True,checkpoint_mode='memory')
        self.addCleanup(runner.close)
        runner._model=Script([call('advance_time',seconds=60,reason='玩家明确等待交友术结束'),
            AIMessage(content='一分钟过去，持刀地精身上的交友术结束；持弓地精的魅惑类人仍在持续。你后退一步。')])
        with capture_rolls() as rolls:
            result=runner.run_turn(self.state,'默默等待交友术的60秒结束，然后后退一步。')
        self.assertEqual(result.turn_status,'completed',result.response)
        self.assertEqual(result.game_state.rules_time_seconds,60)
        self.assertEqual(rolls.records,[])
        self.assertEqual([e.rule_id for e in result.game_state.active_spell_effects],['charm_person'])
        self.assertNotIn('magic.cast_spell',[r.tool_name for r in result.tool_results])


if __name__=='__main__':unittest.main()
