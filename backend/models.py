"""Shared Pydantic models for character sheets, encounters, and turn results."""

import hashlib
import re
import uuid
from typing import Literal, Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from world_state import CampaignWorld, Discovery


def stable_id(prefix: str, raw_value: str) -> str:
    value = (raw_value or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    has_non_ascii = any(ord(ch) > 127 for ch in value)
    if slug and not has_non_ascii:
        return f"{prefix}-{slug[:40]}"
    digest = hashlib.md5((raw_value or prefix).encode("utf-8")).hexdigest()[:10]
    if slug:
        return f"{prefix}-{slug[:28]}-{digest}"
    return f"{prefix}-{digest}"


def random_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class SpellSlot(BaseModel):
    total: int = 0
    used: int = 0


# Core character-sheet primitives.
class ResourcePool(BaseModel):
    current_value: int = 0
    max_value: int = 0
    recovery: str = "long_rest"
    description: str = ""
    display_name: str = ""
    short_rest_recovery: int = 0


class Spellbook(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cantrips: List[str] = Field(default_factory=list)
    prepared: List[str] = Field(default_factory=list)
    slots: Dict[str, SpellSlot] = Field(default_factory=dict)
    ability: str = "INT"
    casting_mode: str = "prepared"

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if value is None:
            return {}

        if isinstance(value, list):
            return {"prepared": value}

        if not isinstance(value, dict):
            return value

        data = dict(value)
        cantrips = data.get("cantrips")
        prepared = data.get("prepared")

        if prepared is None and isinstance(data.get("known"), list):
            prepared = data["known"]
        elif prepared is None and isinstance(data.get("known"), dict):
            if cantrips is None:
                raw_cantrips = data["known"].get("0") or data["known"].get(0) or data["known"].get("cantrips")
                if isinstance(raw_cantrips, list):
                    cantrips = [str(name) for name in raw_cantrips]
            flattened: List[str] = []
            for key, names in data["known"].items():
                if str(key) in {"0", "cantrips"}:
                    continue
                if isinstance(names, list):
                    flattened.extend(str(name) for name in names)
            prepared = flattened
        elif prepared is None and isinstance(data.get("spells"), list):
            prepared = data["spells"]

        data["cantrips"] = list(dict.fromkeys(cantrips or []))
        data["prepared"] = list(dict.fromkeys(prepared or []))
        data.setdefault("slots", {})
        data.setdefault("ability", "INT")
        return data


class InventoryItem(BaseModel):
    name: str
    quantity: int = 1
    is_equipped: bool = False
    type: str = "misc"
    notes: str = ""
    source: str = ""
    tags: List[str] = Field(default_factory=list)
    attack_bonus: Optional[int] = None
    damage_expression: str = ""
    damage_type: str = ""
    # 规则名用于别名/带外观名称的战利品；效果资料与实际使用结算分开。
    rules_name: str = ""
    healing_expression: str = ""
    effect_description: str = ""
    spell_name: str = ""
    spell_level: Optional[int] = Field(default=None, ge=0, le=9)
    armor_class_bonus: int = 0
    properties: List[str] = Field(default_factory=list)


class StarterPurchaseSelection(BaseModel):
    item_id: str
    quantity: int = 1


class PendingCustomEquipment(BaseModel):
    name: str = ""
    quantity: int = 1
    reserved_cost_gp: int = 0
    notes: str = ""


class Stats(BaseModel):
    strength: int = 10
    dexterity: int = 10
    constitution: int = 10
    intelligence: int = 10
    wisdom: int = 10
    charisma: int = 10


class AbilityScoreRoll(BaseModel):
    slot_id: str = ""
    dice: List[int] = Field(default_factory=list)
    dropped_index: int = 0
    total: int = 0


class CharacterSummary(BaseModel):
    character_id: str
    name: str
    gender: str = ""
    class_name: str
    level: int
    species: str = ""
    subclass_name: str = ""


# Persistent player-facing character state.
class HidingState(BaseModel):
    """躲藏动作的来源状态，与魔法隐形分离，避免攻击后误删其他效果。"""
    stealth_total: int
    cover: str
    reason: str = ""


class Character(BaseModel):
    model_config = ConfigDict(extra="ignore")

    character_id: str = ""
    name: str
    gender: str = ""
    species: str = "Human"
    race: str = "Human"
    subspecies_display: str = ""
    species_choices: Dict[str, Any] = Field(default_factory=dict)
    species_traits: List[Dict[str, Any]] = Field(default_factory=list)
    darkvision_feet: int = 0
    damage_resistances: List[str] = Field(default_factory=list)
    damage_resistances_display: List[str] = Field(default_factory=list)
    background_name: str = ""
    origin_feat: str = ""
    class_name: str = "Commoner"
    level: int = Field(default=1, ge=1, le=20, strict=True)
    subclass_id: str = ""
    subclass_name: str = ""
    subclass_spell_variant: str = ""
    bonus_spells: List[str] = Field(default_factory=list)
    base_stats: Optional[Stats] = None
    ability_increases: Dict[str, List[str]] = Field(default_factory=dict)
    expertise_skills: List[str] = Field(default_factory=list)
    feats: List[str] = Field(default_factory=list)
    feat_choices: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    pending_level_ups: int = Field(default=0, ge=0, le=19)
    pending_level_up_reasons: List[str] = Field(default_factory=list)
    mystic_arcanum: Dict[str, str] = Field(default_factory=dict)
    class_features: List[Dict[str, Any]] = Field(default_factory=list)
    experience_points: int = 0
    inspiration: bool = False
    starter_option_id: str = ""
    starter_choice_ids: Dict[str, str] = Field(default_factory=dict)
    equipment_mode: str = "starter_package"
    custom_purchase_items: List[StarterPurchaseSelection] = Field(default_factory=list)
    custom_pending_item: PendingCustomEquipment = Field(default_factory=PendingCustomEquipment)
    currency_inventory_version: int = 1

    hp_current: int = 10
    hp_max: int = 10
    temp_hp: int = 0
    temp_hp_source: str = ""
    hit_die_size: int = 8
    hit_dice_remaining: Optional[int] = None
    exhaustion_level: int = Field(default=0, ge=0, le=6)
    death_save_successes: int = Field(default=0, ge=0, le=3)
    death_save_failures: int = Field(default=0, ge=0, le=3)
    is_stable: bool = False
    ac: int = 10
    speed: int = 30
    initiative_bonus: int = 0

    stats: Stats = Field(default_factory=Stats)
    ability_generation_method: str = "point_buy"
    ability_rolls: List[AbilityScoreRoll] = Field(default_factory=list)
    spells: Spellbook = Field(default_factory=Spellbook)
    concentration_spell: str = ""
    concentration_spell_level: int = 0
    resources: Dict[str, ResourcePool] = Field(default_factory=dict)
    class_resource_version: int = 1
    inventory: List[InventoryItem] = Field(default_factory=list)
    status_effects: List[str] = Field(default_factory=list)
    hiding: Optional[HidingState] = None
    defeat_state: str = "active"
    skill_proficiencies: Dict[str, int] = Field(default_factory=dict)
    save_proficiencies: Dict[str, bool] = Field(default_factory=dict)
    major_experiences: List[str] = Field(default_factory=list)

    background: str = ""
    alignment: str = "Neutral"
    appearance: str = ""
    personality: str = ""
    backstory: str = ""

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        if "display_name" in data and "name" not in data:
            data["name"] = data["display_name"]
        if "gender" in data:
            data["gender"] = " ".join(str(data.get("gender") or "").split()).strip()
        for persona_field in ("appearance", "personality", "backstory"):
            if persona_field in data:
                data[persona_field] = str(data.get(persona_field) or "").strip()
        if "species" not in data and "race" in data:
            data["species"] = data["race"]
        if "hp" in data and "hp_current" not in data:
            data["hp_current"] = data["hp"]
        if "hpm" in data and "hp_max" not in data:
            data["hp_max"] = data["hpm"]
        if "gold" in data and "gold_gp" not in data:
            data["gold_gp"] = data["gold"]
        if "gp" in data and "gold_gp" not in data:
            data["gold_gp"] = data["gp"]
        if "starter_choices" in data and "starter_choice_ids" not in data and isinstance(data["starter_choices"], dict):
            data["starter_choice_ids"] = data["starter_choices"]
        if isinstance(data.get("custom_purchase_items"), dict):
            data["custom_purchase_items"] = [
                {"item_id": item_id, "quantity": quantity}
                for item_id, quantity in data["custom_purchase_items"].items()
            ]
        data["character_id"] = data.get("character_id") or stable_id("char", data.get("name", "character"))
        if "hit_die_size" not in data or not data.get("hit_die_size"):
            from taxonomy import hit_die_for_class

            class_key = str(data.get("class_name") or "").strip()
            data["hit_die_size"] = hit_die_for_class(class_key, default=8)
        if data.get("hit_dice_remaining") is None:
            level_val = data.get("level", 1)
            data["hit_dice_remaining"] = int(level_val) if isinstance(level_val, int) and level_val >= 1 else 1
        from money import migrate_character_money
        return migrate_character_money(data)

    def to_summary(self) -> CharacterSummary:
        return CharacterSummary(
            character_id=self.character_id,
            name=self.name,
            gender=self.gender or "",
            class_name=self.class_name,
            level=self.level,
            species=self.species or self.race or "",
            subclass_name=self.subclass_name or "",
        )


class RollRecord(BaseModel):
    """本轮实际掷骰的显示记录；不参与规则计算或事务判定。"""
    record_id: str
    kind: str = "dice"
    actor: str = ""
    target: str = ""
    label: str = ""
    reason: str = ""
    expression: str
    dice: List[int] = Field(default_factory=list)
    kept: List[int] = Field(default_factory=list)
    modifier: int = 0
    total: int = 0
    detail: str = ""
    roll_mode: str = "normal"
    visibility: str = "public"
    dc: Optional[int] = None
    success: Optional[bool] = None
    # None表示旧记录没有提供该信息；全D20检定（攻击/技能/豁免）天然20为重击/大成功，天然1为自动未命中/大失败。
    natural: Optional[int] = None
    critical: Optional[bool] = None
    settlement: str = "pending"
    tool_status: str = "succeeded"


class TokenUsageSummary(BaseModel):
    """单次调用、单回合或整局累计的模型 Token 消耗与输入缓存命中统计。"""

    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0
    exact_calls: int = 0
    estimated_calls: int = 0
    cache_reported_calls: int = 0
    cache_eligible_input_tokens: int = 0
    cache_hit_rate: Optional[float] = None


class ChatMessage(BaseModel):
    roll_records: List[RollRecord] = Field(default_factory=list)
    roll_records_recorded: bool = False
    token_usage: Optional[TokenUsageSummary] = None
    role: str
    content: str
    kind: str = "message"
    narrative_mode: Literal["story", "combat", "rules_feedback"] = "story"


class ToolResult(BaseModel):
    tool_name: str
    summary: str
    payload: Dict[str, Any] = Field(default_factory=dict)
    status: str = "success"


class MonsterTextEntry(BaseModel):
    name: str
    description: str


class MonsterSummary(BaseModel):
    monster_id: str
    name: str
    creature_type: str
    challenge_rating: str
    source: str


class MonsterTemplate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    monster_id: str = ""
    name: str
    size: str = "Medium"
    creature_type: str = "Beast"
    alignment: str = "Unaligned"
    challenge_rating: str = "1"
    proficiency_bonus: int = 2
    ac: int = 10
    hp_max: int = 10
    initiative_bonus: int = 0
    speed: int = 30
    stats: Stats = Field(default_factory=Stats)
    saving_throws: Dict[str, int] = Field(default_factory=dict)
    skills: Dict[str, int] = Field(default_factory=dict)
    senses: List[str] = Field(default_factory=list)
    languages: List[str] = Field(default_factory=list)
    damage_resistances: List[str] = Field(default_factory=list)
    damage_immunities: List[str] = Field(default_factory=list)
    damage_vulnerabilities: List[str] = Field(default_factory=list)
    condition_immunities: List[str] = Field(default_factory=list)
    traits: List[MonsterTextEntry] = Field(default_factory=list)
    actions: List[MonsterTextEntry] = Field(default_factory=list)
    reactions: List[MonsterTextEntry] = Field(default_factory=list)
    bonus_actions: List[MonsterTextEntry] = Field(default_factory=list)
    gear: List[InventoryItem] = Field(default_factory=list)
    notes: str = ""
    source: str = "ai-authored"

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        if "type" in data and "creature_type" not in data:
            data["creature_type"] = data["type"]
        if "hp" in data and "hp_max" not in data:
            data["hp_max"] = data["hp"]
        if "gear" in data and isinstance(data["gear"], list):
            raw_gear = data["gear"]
            if any(not isinstance(g, InventoryItem) for g in raw_gear):
                from actor_gear import normalize_inventory_list

                data["gear"] = normalize_inventory_list(raw_gear, actions=data.get("actions"))
        data["monster_id"] = data.get("monster_id") or stable_id("mon", data.get("name", "monster"))
        return data

    def to_summary(self) -> MonsterSummary:
        return MonsterSummary(
            monster_id=self.monster_id,
            name=self.name,
            creature_type=self.creature_type,
            challenge_rating=self.challenge_rating,
            source=self.source,
        )


class AdventureOpeningOption(BaseModel):
    opening_id: str = ""
    label: str
    starting_location: str = ""
    opening_scene: str

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        data["opening_id"] = data.get("opening_id") or stable_id("open", data.get("label", "opening"))
        return data


class AdventureHook(BaseModel):
    model_config = ConfigDict(extra="ignore")

    adventure_id: str = ""
    title: str
    summary: str
    tone: str = "剑湾奇幻"
    difficulty: str = "中等"
    opening_scene: str = ""
    alternate_openings: List[AdventureOpeningOption] = Field(default_factory=list)
    scale: Literal["small", "medium", "large", "improv"] = "small"
    scale_label: str = "短篇模组"
    recommended_levels: str = "1-2 级"
    estimated_chapters: str = "1-2 章"
    setting: str = "剑湾北地"
    tags: List[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        data["adventure_id"] = data.get("adventure_id") or stable_id("adv", data.get("title", "adventure"))
        return data


# Chapter summaries let the campaign remember what has already been resolved.
class ChapterRecord(BaseModel):
    chapter_number: int = 0
    title: str = ""
    summary: str = ""
    status: str = "completed"


class EvidenceRecord(BaseModel):
    evidence_id: str = ""
    title: str
    summary: str = ""
    holder_character_id: Optional[str] = None
    source_ref: str = ""
    location: str = ""
    tags: List[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        data["evidence_id"] = data.get("evidence_id") or stable_id("evi", data.get("title", "evidence"))
        return data


class SearchRecord(BaseModel):
    search_id: str = ""
    searcher_character_id: Optional[str] = None
    target_ref: str = ""
    location: str = ""
    summary: str = ""
    recovered_items: List[str] = Field(default_factory=list)
    recovered_evidence_ids: List[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        seed = f"{data.get('searcher_character_id', '')}-{data.get('target_ref', '')}-{data.get('summary', '')}"
        data["search_id"] = data.get("search_id") or stable_id("srch", seed or "search")
        return data


class RollingHandoffCheckpoint(BaseModel):
    """Codex 风格的章内滚动上下文交接检查点（Shift-Handoff Checkpoint）。"""

    model_config = ConfigDict(extra="ignore")

    checkpoint_id: str = ""
    window_number: int = 0
    chapter_number: int = 0
    chapter_title: str = ""
    start_visible_index: int = 0
    covered_visible_count: int = 0
    covered_turn_number: int = 0
    triggered_visible_count: int = 0
    triggered_prefix_sig: str = ""
    history_prefix_sig: str = ""
    handoff_markdown: str = ""
    public_recap: str = ""
    overused_imagery_blacklist: List[str] = Field(default_factory=list)


class ArchivedChapterMemory(BaseModel):
    """完结大章或超长阶段封存的不可变章节记忆卷宗（支持常驻精要索引 + 按需实体动态召回）。"""

    model_config = ConfigDict(extra="ignore")

    archive_id: str = ""
    chapter_number: int = 1
    chapter_title: str = ""
    start_visible_index: int = 0
    end_visible_index: int = 0
    archived_at_turn: int = 0
    archived_at_time: str = ""
    triggered_visible_count: int = 0
    triggered_prefix_sig: str = ""
    history_prefix_sig: str = ""
    executive_digest: str = ""
    detailed_handoff: str = ""
    public_summary: str = ""
    entity_keywords: List[str] = Field(default_factory=list)


class CampaignCompactionState(BaseModel):
    """双层长流程上下文压缩状态（随 GameState 快照持久化，天然支持重写与回档）。"""

    model_config = ConfigDict(extra="ignore")

    window_number: int = 0
    chapter_start_visible_index: int = 0
    last_context_tokens: int = 0
    last_context_turn: int = 0
    context_window_tokens: int = 272000
    auto_compact_token_limit: int = 218000
    active_handoff: Optional[RollingHandoffCheckpoint] = None
    handoff_history: List[RollingHandoffCheckpoint] = Field(default_factory=list)
    chapter_archives: List[ArchivedChapterMemory] = Field(default_factory=list)


class CampaignFlowState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    phase: str = "character_creation"
    milestone_mode: bool = True
    party_size_limit: int = 4
    reply_min_chars: int = 0
    reply_max_chars: int = 0
    available_adventures: List[AdventureHook] = Field(default_factory=list)
    selected_adventure_id: Optional[str] = None
    # 仅在新选择冒险时启用。旧档缺省关闭，后续普通回合或章末不会补写陌生设定。
    preparation_enabled: bool = False
    setup_complete: bool = False
    current_chapter_number: int = 0
    current_chapter_title: str = ""
    current_chapter_summary: str = ""
    current_location: str = ""
    active_objectives: List[str] = Field(default_factory=list)
    chronicle_entries: List[Dict[str, Any]] = Field(default_factory=list)
    completed_chapters: List[ChapterRecord] = Field(default_factory=list)
    compaction: CampaignCompactionState = Field(default_factory=CampaignCompactionState)

    def selected_adventure(self) -> Optional[AdventureHook]:
        if not self.selected_adventure_id:
            return None
        for hook in self.available_adventures:
            if hook.adventure_id == self.selected_adventure_id:
                return hook
        return None


# Timeline and combat state power both the UI and the LangGraph runtime state.
class SessionEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: str = ""
    type: str
    summary: str
    content: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        data["event_id"] = data.get("event_id") or random_id("evt")
        return data


class Combatant(BaseModel):
    model_config = ConfigDict(extra="ignore")

    combatant_id: str = ""
    name: str
    side: str = "enemy"
    creature_type: str = ""
    condition_immunities: List[str] = Field(default_factory=list)
    source: str = ""
    linked_character_id: Optional[str] = None
    monster_template_id: Optional[str] = None
    is_companion: bool = False
    companion_role: str = ""
    conceal_companion_stats: bool = False
    hp_current: int = 10
    hp_max: int = 10
    temp_hp: int = 0
    temp_hp_source: str = ""
    hit_die_size: int = 8
    hit_dice_remaining: Optional[int] = None
    exhaustion_level: int = Field(default=0, ge=0, le=6)
    death_save_successes: int = Field(default=0, ge=0, le=3)
    death_save_failures: int = Field(default=0, ge=0, le=3)
    is_stable: bool = False
    ac: int = 10
    initiative_bonus: int = 0
    initiative: Optional[int] = None
    status_effects: List[str] = Field(default_factory=list)
    hiding: Optional[HidingState] = None
    surprised_at_start: bool = False
    surprise_reason: str = ""
    initiative_roll_mode: str = "normal"
    defeat_state: str = "active"
    stats: Stats = Field(default_factory=Stats)
    skills: Dict[str, int] = Field(default_factory=dict)
    saving_throws: Dict[str, int] = Field(default_factory=dict)
    inventory: List[InventoryItem] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        if "inventory" in data and isinstance(data["inventory"], list):
            raw_inv = data["inventory"]
            if any(not isinstance(i, InventoryItem) for i in raw_inv):
                from actor_gear import normalize_inventory_list

                data["inventory"] = normalize_inventory_list(raw_inv)
        identifier_seed = (
            data.get("linked_character_id")
            or data.get("monster_template_id")
            or data.get("name")
            or "combatant"
        )
        data["combatant_id"] = data.get("combatant_id") or stable_id("cmb", identifier_seed)
        return data


class EncounterState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    encounter_id: str = ""
    active: bool = True
    archived_to_scene: bool = False
    round_number: int = 1
    current_combatant_id: Optional[str] = None
    turn_order_started: bool = False
    turn_action_key: str = ""
    turn_action_used: bool = False
    turn_action_tool: str = ""
    turn_actions_max: int = 1
    turn_actions_used: int = 0
    turn_base_action_used: bool = False
    turn_action_surge_actions: int = 0
    turn_action_surge_used: bool = False
    turn_haste_actions: int = 0
    turn_active_action_kind: str = ""
    turn_attacks_used: int = 0
    turn_attacks_max: int = 0
    turn_light_attack_used: bool = False
    turn_bonus_action_key: str = ""
    turn_bonus_action_used: bool = False
    turn_bonus_action_tool: str = ""
    turn_reaction_key: str = ""
    turn_reaction_used: bool = False
    turn_reaction_tool: str = ""
    reactions_used: Dict[str, bool] = Field(default_factory=dict)
    auto_death_save_rounds: Dict[str, int] = Field(default_factory=dict)
    initiative_order: List[str] = Field(default_factory=list)
    combatants: Dict[str, Combatant] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if value is None:
            return None

        if not isinstance(value, dict):
            return value

        data = dict(value)
        normalized_combatants: Dict[str, Combatant] = {}
        raw_combatants = data.get("combatants") or {}

        if isinstance(raw_combatants, dict):
            for key, raw_combatant in raw_combatants.items():
                combatant = raw_combatant if isinstance(raw_combatant, Combatant) else Combatant.model_validate(raw_combatant)
                normalized_combatants[combatant.combatant_id] = combatant
        elif isinstance(raw_combatants, list):
            for raw_combatant in raw_combatants:
                combatant = Combatant.model_validate(raw_combatant)
                normalized_combatants[combatant.combatant_id] = combatant

        data["combatants"] = normalized_combatants
        data["encounter_id"] = data.get("encounter_id") or random_id("enc")
        data.setdefault("initiative_order", list(normalized_combatants.keys()))
        data.setdefault("turn_order_started", False)
        if "reactions_used" not in data and data.get("turn_reaction_used") and data.get("current_combatant_id"):
            data["reactions_used"] = {data["current_combatant_id"]: True}
        return data

    def get_current_combatant(self) -> Optional[Combatant]:
        if self.current_combatant_id and self.current_combatant_id in self.combatants:
            return self.combatants[self.current_combatant_id]
        return None


class GameSummary(BaseModel):
    game_id: str
    title: str
    scene: str
    character_count: int
    encounter_active: bool = False
    phase: str = "character_creation"
    updated_at: Optional[str] = None


class PendingTurnState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    thread_id: str
    kind: str = "clarification"
    phase: str = ""
    prompt: str = ""
    original_input: str = ""
    details: Dict[str, Any] = Field(default_factory=dict)
    roll_records: List[RollRecord] = Field(default_factory=list)
    token_usage: Optional[TokenUsageSummary] = None

    def to_client_payload(self) -> Dict[str, Any]:
        payload = {
            "kind": self.kind,
            "phase": self.phase,
            "prompt": self.prompt,
            "original_input": self.original_input,
            "details": dict(self.details),
        }
        if self.token_usage is not None:
            payload["token_usage"] = self.token_usage.model_dump(mode="json")
        return payload


class NodeTrace(BaseModel):
    model_config = ConfigDict(extra="ignore")

    node_name: str = ""
    status: str = "completed"
    summary: str = ""
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TurnTrace(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trace_id: str = ""
    turn_number: int = 0
    turn_status: str = "completed"
    mode: str = "start"
    thread_id: str = ""
    phase: str = ""
    scene: str = ""
    tool_round_limit: int = 0
    user_input: str = ""
    response: str = ""
    pending_input: Dict[str, Any] = Field(default_factory=dict)
    allowed_tools: List[str] = Field(default_factory=list)
    tool_results: List[ToolResult] = Field(default_factory=list)
    rag_metadata: Dict[str, Any] = Field(default_factory=dict)
    state_delta: Dict[str, Any] = Field(default_factory=dict)
    node_traces: List[NodeTrace] = Field(default_factory=list)
    token_usage: Optional[TokenUsageSummary] = None

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        data["trace_id"] = data.get("trace_id") or random_id("trace")
        return data


class ActiveSpellEffect(BaseModel):
    effect_id: str
    cast_id: str
    spell_name: str
    caster_id: str
    target_id: str
    save_name: str = "wisdom"
    save_dc: int
    expires_at_seconds: int
    next_save_at_seconds: int = 0
    conditions: List[str] = Field(default_factory=list)
    rule_id: str = ""
    requires_concentration: bool = True
    repeat_saves: Dict[str, str] = Field(default_factory=lambda: {"target_turn_end": "normal", "target_damaged": "advantage"})
    end_events: List[str] = Field(default_factory=list)
    immunities: List[str] = Field(default_factory=list)
    ongoing: List[Dict[str, Any]] = Field(default_factory=list)
    spell_modifier: int = 0
    modifiers: Dict[str, Any] = Field(default_factory=dict)
    kind: str = "debuff"
    description: str = ""
    # 只清理由本效果引入的状态；重叠效果结束时移交状态所有权。
    added_conditions: List[str] = Field(default_factory=list)


class SpellAttackCast(BaseModel):
    cast_id: str
    caster_id: str
    spell_name: str
    turn_key: str
    action_cost: str
    attack_bonus: int
    damage_expression: str
    damage_types: List[str]
    attacks_remaining: int


class GrantedDie(BaseModel):
    bonus_id: str
    kind: Literal["bardic_inspiration"] = "bardic_inspiration"
    source_id: str
    target_id: str
    expression: Literal["1d6", "1d8", "1d10", "1d12"]
    expires_at_seconds: int


class GameSnapshotFields(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = 5
    state_version: str = ""
    granted_dice: List[GrantedDie] = Field(default_factory=list)
    pending_spell_attacks: List[SpellAttackCast] = Field(default_factory=list)
    active_spell_effects: List[ActiveSpellEffect] = Field(default_factory=list)
    scene_actors: Dict[str, Combatant] = Field(default_factory=dict)
    spell_cast_history: List[Dict[str, Any]] = Field(default_factory=list)
    rules_time_seconds: int = 0
    game_id: str = ""
    title: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    characters: Dict[str, Character] = Field(default_factory=dict)
    monster_templates: Dict[str, MonsterTemplate] = Field(default_factory=dict)
    active_character_id: Optional[str] = None
    # 当前行动者会随先攻变化，不能同时作为主控身份。旧存档按队伍首位恢复主控。
    primary_character_id: Optional[str] = None
    combat_controllers: Dict[str, Literal["player", "dm"]] = Field(default_factory=dict)

    scene: str = "setup"
    turn_number: int = 0
    adventure_log: List[str] = Field(default_factory=list)
    evidence_records: List[EvidenceRecord] = Field(default_factory=list)
    search_records: List[SearchRecord] = Field(default_factory=list)
    chat_history: List[ChatMessage] = Field(default_factory=list)
    timeline: List[SessionEvent] = Field(default_factory=list)
    latest_tool_results: List[ToolResult] = Field(default_factory=list)
    turn_traces: List[TurnTrace] = Field(default_factory=list)
    token_usage: TokenUsageSummary = Field(default_factory=TokenUsageSummary)
    last_turn_token_usage: Optional[TokenUsageSummary] = None
    encounter: Optional[EncounterState] = None
    campaign: CampaignFlowState = Field(default_factory=CampaignFlowState)
    pending_turn: Optional[PendingTurnState] = None


class InFlightTurnSnapshot(BaseModel):
    turn_id: str
    kind: Literal["turn", "resume", "rewrite", "retry", "select_adventure"] = "turn"
    player_message: str = ""
    target_message_index: Optional[int] = None
    base_state_version: str = ""
    started_at_ms: int = 0
    updated_at_ms: int = 0
    waiting_for_model: bool = False
    segment_count: int = 0
    output_preview: str = ""
    retry_message: str = ""
    roll_records: List[RollRecord] = Field(default_factory=list)


class PublicRecapSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    window_number: int = 0
    chapter_number: int = 0
    chapter_title: str = ""
    covered_visible_count: int = 0
    covered_turn_number: int = 0
    public_recap: str = ""


class PublicChapterArchiveSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    chapter_number: int = 1
    chapter_title: str = ""
    archived_at_turn: int = 0
    archived_at_time: str = ""
    public_summary: str = ""


class PublicCompactionMarker(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: Literal["rolling", "chapter"] = "rolling"
    window_number: int = 0
    chapter_number: int = 0
    chapter_title: str = ""
    after_visible_count: int = 0
    turn_number: int = 0


class PlayerCompactionSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    window_number: int = 0
    chapter_start_visible_index: int = 0
    context_tokens: int = 0
    context_window_tokens: int = 272000
    auto_compact_token_limit: int = 218000
    context_usage_percent: float = 0.0
    active_recap: Optional[PublicRecapSnapshot] = None
    chapter_archives: List[PublicChapterArchiveSnapshot] = Field(default_factory=list)
    markers: List[PublicCompactionMarker] = Field(default_factory=list)


class PlayerCombatantSnapshot(BaseModel):
    """面向玩家的场景人物与参战单位投影模型：同行盟友保留完整数值与物品栏，敌对/中立单位隐去具体数值与背包并仅提供定性伤势。"""

    model_config = ConfigDict(extra="ignore")

    combatant_id: str = ""
    name: str
    side: str = "enemy"
    creature_type: str = ""
    condition_immunities: List[str] = Field(default_factory=list)
    source: str = ""
    linked_character_id: Optional[str] = None
    monster_template_id: Optional[str] = None
    is_companion: bool = False
    companion_role: str = ""
    conceal_companion_stats: bool = False
    hp_current: Optional[int] = None
    hp_max: Optional[int] = None
    temp_hp: int = 0
    temp_hp_source: str = ""
    hit_die_size: Optional[int] = 8
    hit_dice_remaining: Optional[int] = None
    exhaustion_level: int = Field(default=0, ge=0, le=6)
    death_save_successes: int = Field(default=0, ge=0, le=3)
    death_save_failures: int = Field(default=0, ge=0, le=3)
    is_stable: bool = False
    ac: Optional[int] = None
    initiative_bonus: Optional[int] = None
    initiative: Optional[int] = None
    status_effects: List[str] = Field(default_factory=list)
    hiding: Optional[HidingState] = None
    surprised_at_start: bool = False
    surprise_reason: str = ""
    initiative_roll_mode: str = "normal"
    defeat_state: str = "active"
    health_band: str = ""
    health_status: str = ""
    stats: Optional[Stats] = None
    skills: Dict[str, int] = Field(default_factory=dict)
    saving_throws: Dict[str, int] = Field(default_factory=dict)
    inventory: List[InventoryItem] = Field(default_factory=list)


class PlayerEncounterSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    encounter_id: str = ""
    active: bool = True
    archived_to_scene: bool = False
    round_number: int = 1
    current_combatant_id: Optional[str] = None
    turn_order_started: bool = False
    turn_action_key: str = ""
    turn_action_used: bool = False
    turn_action_tool: str = ""
    turn_actions_max: int = 1
    turn_actions_used: int = 0
    turn_base_action_used: bool = False
    turn_action_surge_actions: int = 0
    turn_action_surge_used: bool = False
    turn_haste_actions: int = 0
    turn_active_action_kind: str = ""
    turn_attacks_used: int = 0
    turn_attacks_max: int = 0
    turn_light_attack_used: bool = False
    turn_bonus_action_key: str = ""
    turn_bonus_action_used: bool = False
    turn_bonus_action_tool: str = ""
    turn_reaction_key: str = ""
    turn_reaction_used: bool = False
    turn_reaction_tool: str = ""
    reactions_used: Dict[str, bool] = Field(default_factory=dict)
    auto_death_save_rounds: Dict[str, int] = Field(default_factory=dict)
    initiative_order: List[str] = Field(default_factory=list)
    combatants: Dict[str, PlayerCombatantSnapshot] = Field(default_factory=dict)


class PlayerCampaignFlowSnapshot(CampaignFlowState):
    compaction: PlayerCompactionSnapshot = Field(default_factory=PlayerCompactionSnapshot)


class PlayerGameSnapshot(GameSnapshotFields):
    scene_actors: Dict[str, PlayerCombatantSnapshot] = Field(default_factory=dict)
    encounter: Optional[PlayerEncounterSnapshot] = None
    campaign: PlayerCampaignFlowSnapshot = Field(default_factory=PlayerCampaignFlowSnapshot)
    known_world: list[Discovery] = Field(default_factory=list)
    in_flight_turn: Optional[InFlightTurnSnapshot] = None


class GameState(GameSnapshotFields):
    world: CampaignWorld = Field(default_factory=CampaignWorld)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        normalized_characters: Dict[str, Character] = {}
        raw_characters = data.get("characters") or {}

        # Accept both map-style and list-style payloads from older saves and runtime patches.
        if isinstance(raw_characters, dict):
            for key, raw_char in raw_characters.items():
                if isinstance(raw_char, Character):
                    char = raw_char
                else:
                    payload = dict(raw_char)
                    payload["character_id"] = payload.get("character_id") or stable_id(
                        "char", payload.get("name", str(key))
                    )
                    char = Character.model_validate(payload)
                normalized_characters[char.character_id] = char
        elif isinstance(raw_characters, list):
            for raw_char in raw_characters:
                char = Character.model_validate(raw_char)
                normalized_characters[char.character_id] = char

        data["characters"] = normalized_characters
        normalized_monster_templates: Dict[str, MonsterTemplate] = {}
        raw_monster_templates = data.get("monster_templates") or {}
        if isinstance(raw_monster_templates, dict):
            for key, raw_monster in raw_monster_templates.items():
                payload = raw_monster if isinstance(raw_monster, MonsterTemplate) else MonsterTemplate.model_validate(raw_monster)
                normalized_monster_templates[payload.monster_id or str(key)] = payload
        elif isinstance(raw_monster_templates, list):
            for raw_monster in raw_monster_templates:
                payload = MonsterTemplate.model_validate(raw_monster)
                normalized_monster_templates[payload.monster_id] = payload
        data["monster_templates"] = normalized_monster_templates
        data["game_id"] = data.get("game_id", "")
        if not data.get("title"):
            data["title"] = data["game_id"]

        active_character_id = data.get("active_character_id")
        if active_character_id and active_character_id not in normalized_characters:
            for char_id, char in normalized_characters.items():
                if char.name == active_character_id:
                    data["active_character_id"] = char_id
                    break
        elif not active_character_id and normalized_characters:
            data["active_character_id"] = next(iter(normalized_characters.keys()))

        if data.get("primary_character_id") not in normalized_characters:
            data["primary_character_id"] = next(iter(normalized_characters), None)

        data["scene"] = str(data.get("scene", "setup")).lower()
        data.setdefault("adventure_log", [])
        data.setdefault("evidence_records", [])
        data.setdefault("search_records", [])
        data.setdefault("chat_history", [])
        data.setdefault("timeline", [])
        data.setdefault("latest_tool_results", [])
        data.setdefault("turn_traces", [])
        data["pending_turn"] = (
            PendingTurnState.model_validate(data["pending_turn"]) if data.get("pending_turn") else None
        )
        data["turn_traces"] = [
            item if isinstance(item, TurnTrace) else TurnTrace.model_validate(item)
            for item in data.get("turn_traces", [])
        ]
        data["evidence_records"] = [
            item if isinstance(item, EvidenceRecord) else EvidenceRecord.model_validate(item)
            for item in data.get("evidence_records", [])
        ]
        data["search_records"] = [
            item if isinstance(item, SearchRecord) else SearchRecord.model_validate(item)
            for item in data.get("search_records", [])
        ]
        raw_encounter = data.get("encounter")
        if isinstance(raw_encounter, dict):
            raw_encounter = dict(raw_encounter)
            raw_combatants = raw_encounter.get("combatants") or {}
            def migrate_temp_hp(raw):
                # 旧存档的战斗镜像没有临时 HP；只补缺字段，不掩盖新工具产生的显式不一致。
                if isinstance(raw, dict) and "temp_hp" not in raw:
                    character = normalized_characters.get(raw.get("linked_character_id"))
                    if character:
                        return {**raw, "temp_hp": character.temp_hp}
                return raw
            if isinstance(raw_combatants, dict):
                raw_encounter["combatants"] = {key: migrate_temp_hp(raw) for key, raw in raw_combatants.items()}
            elif isinstance(raw_combatants, list):
                raw_encounter["combatants"] = [migrate_temp_hp(raw) for raw in raw_combatants]
        data["encounter"] = EncounterState.model_validate(raw_encounter) if raw_encounter else None
        data["campaign"] = CampaignFlowState.model_validate(data["campaign"]) if data.get("campaign") else CampaignFlowState()
        # 旧档与 rewind 都经过同一入口，缺省为空世界；仅在下一次正常保存时写回。
        version = data.get("schema_version", 4)
        if isinstance(version, (int, str)) and str(version).isdigit() and int(version) <= 4:
            data["schema_version"] = 5
        return data

    def get_primary_character_id(self) -> Optional[str]:
        return self.primary_character_id if self.primary_character_id in self.characters else next(iter(self.characters), None)

    def is_player_controlled(self, character_id: str) -> bool:
        if not character_id:
            return False
        if character_id in self.characters:
            return (
                character_id == self.get_primary_character_id()
                or self.combat_controllers.get(character_id, "dm") == "player"
            )
        companion = self.scene_actors.get(character_id)
        if companion and companion.is_companion:
            return self.combat_controllers.get(character_id, "dm") == "player"
        if self.encounter:
            combatant = self.encounter.combatants.get(character_id)
            if combatant and combatant.is_companion:
                return self.combat_controllers.get(character_id, "dm") == "player"
        return False

    def get_active_char(self) -> Optional[Character]:
        if self.active_character_id and self.active_character_id in self.characters:
            return self.characters[self.active_character_id]
        return None

    def to_summary(self) -> GameSummary:
        return GameSummary(
            game_id=self.game_id,
            title=self.title or self.game_id,
            scene=self.scene,
            character_count=len(self.characters),
            encounter_active=bool(self.encounter and self.encounter.active),
            phase=self.campaign.phase,
            updated_at=self.updated_at,
        )


class TurnResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # This mirrors the full post-turn payload returned to the frontend.
    response: str
    roll_records: List[RollRecord] = Field(default_factory=list)
    token_usage: Optional[TokenUsageSummary] = None
    turn_status: str = "completed"
    pending_input: Dict[str, Any] = Field(default_factory=dict)
    turn_trace: Optional[TurnTrace] = None
    history: List[ChatMessage] = Field(default_factory=list)
    history_append: List[ChatMessage] = Field(default_factory=list)
    timeline: List[SessionEvent] = Field(default_factory=list)
    timeline_append: List[SessionEvent] = Field(default_factory=list)
    tool_results: List[ToolResult] = Field(default_factory=list)
    rag_metadata: Dict[str, Any] = Field(default_factory=dict)
    state_delta: Dict[str, Any] = Field(default_factory=dict)
    game_state: GameState
