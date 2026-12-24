"""Shared test helpers and synthetic fixtures for DM_Agent tests."""

from __future__ import annotations

from typing import Any, Dict, List

from langchain_core.messages import AIMessage

from models import AdventureHook, Character, GameState, ResourcePool, SpellSlot, Stats


class DummyRAGEngine:
    def is_ready(self) -> bool:
        return False

    def query(self, _query: str, n_results: int = 3) -> List[Dict[str, Any]]:
        return []

    def status_payload(self) -> Dict[str, Any]:
        return {"ready": False}


def build_test_state(with_selected_adventure: bool = True) -> GameState:
    hero = Character(
        name="凯德",
        class_name="Fighter",
        species="Human",
        level=1,
        hp_current=12,
        hp_max=12,
        ac=13,
        hit_die_size=10,
        hit_dice_remaining=1,
        stats=Stats(strength=16, dexterity=14, constitution=14, intelligence=10, wisdom=12, charisma=10),
        skill_proficiencies={"Perception": 1, "Athletics": 1},
        save_proficiencies={"strength": 1, "constitution": 1},
        resources={
            "Second Wind": ResourcePool(
                current_value=2,
                max_value=2,
                recovery="long_rest",
                short_rest_recovery=1,
                display_name="回气",
            )
        },
    )
    state = GameState(
        game_id="test-campaign",
        title="Test Campaign",
        characters={hero.character_id: hero},
        active_character_id=hero.character_id,
        primary_character_id=hero.character_id,
        scene="exploration" if with_selected_adventure else "setup",
    )
    adventure = AdventureHook(
        title="旧塔回声",
        summary="调查旧塔中持续传出的低鸣。",
    )
    state.campaign.available_adventures = [adventure]
    if with_selected_adventure:
        state.campaign.selected_adventure_id = adventure.adventure_id
        state.campaign.setup_complete = True
        state.campaign.phase = "exploration"
    else:
        state.campaign.phase = "adventure_selection"
    return state


class DMGraphWorkflowTests:
    """Compatibility fixture holder providing `_build_state` for existing test suites."""

    @staticmethod
    def _build_state(with_selected_adventure: bool = True) -> GameState:
        return build_test_state(with_selected_adventure=with_selected_adventure)


class StagedWriteThenChoiceModel:
    """Synthetic model that stages an adjust_hp write, then pauses via request_player_choice, then completes."""

    def __init__(self, target_ref: str):
        self.target_ref = target_ref
        self.calls = 0

    def bind_tools(self, _tools):
        return self

    def bind(self, **_kwargs):
        return self

    def invoke(self, _messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-adjust-hp",
                        "name": "adjust_hp",
                        "args": {"target_ref": self.target_ref, "amount": -1, "reason": "检查伤口"},
                    }
                ],
            )
        if self.calls == 2:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-choice",
                        "name": "request_player_choice",
                        "args": {
                            "prompt": "你打算继续追赶还是先包扎？",
                            "options": ["继续追赶", "先包扎"],
                        },
                    }
                ],
            )
        return AIMessage(content="你咬牙迈开脚步，决定继续向前追赶。")
