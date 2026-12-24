import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from dm_engine import DMEngine as DMGraphRunner
from prompts import build_dm_instruction
from models import AdventureHook, Character, GameState


class ActionSuggestionTest(unittest.TestCase):
    def _exploration_state(self) -> GameState:
        state = GameState(game_id="suggestions-test", title="Suggestions Test")
        character = Character(name="艾拉", class_name="Wizard", species="Elf", level=1)
        state.characters[character.character_id] = character
        state.active_character_id = character.character_id
        state.scene = "exploration"
        state.campaign.phase = "exploration"
        state.campaign.setup_complete = True
        state.campaign.available_adventures = [
            AdventureHook(
                adventure_id="adv-mine",
                title="旧矿坑阴影",
                summary="商队护卫失踪，线索指向旧矿坑。",
                opening_scene="旧矿坑入口旁有血迹和断裂的短矛。",
            )
        ]
        state.campaign.selected_adventure_id = "adv-mine"
        return state

    def test_natural_ending_question_is_preserved(self) -> None:
        response = (
            "你们抵达旧矿坑时，雨水从木梁裂缝里滴落。入口处有血迹，"
            "一截断裂的短矛卡在泥里。你该先调查血迹，还是立刻进入矿坑？"
        )
        self.assertEqual(DMGraphRunner._strip_inline_action_options(response), response)

    def test_trailing_option_list_is_removed_from_player_response(self) -> None:
        response = """守卫把灯举高，门后的走廊传来潮湿的回声。

你可以：
1. 检查门框上的刻痕
2. 询问守卫昨夜看见了谁
3. 点燃火把进入走廊"""
        self.assertEqual(
            DMGraphRunner._strip_inline_action_options(response),
            "守卫把灯举高，门后的走廊传来潮湿的回声。",
        )

    def test_conversation_commits_without_reply_suggestions(self) -> None:
        state = self._exploration_state()
        runner = DMGraphRunner(rag_engine=None, tool_service=None, enable_model=False, checkpoint_mode="memory")
        self.addCleanup(runner.close)
        result = runner._finalize_turn(
            {
                "game_state": state.model_dump(mode="json"),
                "initial_game_state": state.model_dump(mode="json"),
                "user_input": "询问他报酬如何",
                "final_response": "奥德里克摊开手掌，报出镇议会能凑出的金币、补给和一封公会证明。",
                "allowed_tools": [],
                "tool_results": [],
                "timeline_events": [],
            }
        )
        self.assertEqual(result["turn_status"], "completed")
        self.assertNotIn("action_suggestions", result)
        self.assertIn("报出镇议会", result["final_response"])

    def test_inline_option_list_is_removed_without_rolling_back_turn(self) -> None:
        state = self._exploration_state()
        runner = DMGraphRunner(rag_engine=None, tool_service=None, enable_model=False, checkpoint_mode="memory")
        self.addCleanup(runner.close)
        result = runner._finalize_turn(
            {
                "game_state": state.model_dump(mode="json"),
                "initial_game_state": state.model_dump(mode="json"),
                "user_input": "我观察矿坑入口。",
                "final_response": "矿坑里传来嗡鸣。\n\n你可以选择：\n1. 调查血迹\n2. 进入矿坑",
                "allowed_tools": [],
                "tool_results": [],
                "timeline_events": [],
            }
        )
        self.assertEqual(result["turn_status"], "completed")
        self.assertEqual(result["final_response"], "矿坑里传来嗡鸣。")

    def test_reply_length_preferences_are_prompted_in_chinese(self) -> None:
        prompt = build_dm_instruction(
            state_summary="状态摘要",
            recent_history="",
            rag_enabled=False,
            reply_min_chars=80,
            reply_max_chars=220,
        )
        self.assertIn("不少于 80 个可见中文字符", prompt)
        self.assertIn("不超过 220 个可见中文字符", prompt)


if __name__ == "__main__":
    unittest.main()
