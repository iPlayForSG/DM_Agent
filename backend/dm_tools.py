"""DM 统一工具目录与阶段工具集定义（D&D 5e 2024）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Literal, Optional, Sequence, Tuple, Type, Union

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from models import GameState
from world_state import WORLD_TOOLS


# ---------------------------------------------------------------------------
# Tool argument schemas
# ---------------------------------------------------------------------------

class LookupRulesArgs(BaseModel):
    query: str = Field(description="要查询的 D&D 2024 规则、法术、状态、职业特性或怪物关键词。")
    n_results: int = Field(default=3, ge=1, le=8)


class GenerateAbilityScoresArgs(BaseModel):
    method: str = Field(default="standard_array", description="point_buy | standard_array | rolled")
    scores: Optional[Dict[str, int]] = None


class RollDiceArgs(BaseModel):
    expression: str = Field(description="骰子表达式，例如 1d20+5 或 2d6。")
    reason: str = Field(default="", description="掷骰原因。")
    visibility: Literal["public", "hidden"] = Field(default="public", description="public 为公开骰，hidden 为 DM 暗骰。")


class AdjustHpArgs(BaseModel):
    target_ref: str = Field(description="角色或战斗单位的 ID 或名称。")
    amount: int = Field(description="生命值变化量，正数为治疗，负数为伤害。")
    reason: str = Field(default="")


class StatusArgs(BaseModel):
    target_ref: str = Field(description="目标角色或战斗单位的 ID 或名称。")
    status: str = Field(description="D&D 状态名称，例如 Prone、Poisoned、Blinded。")


class AppendAdventureLogArgs(BaseModel):
    entry: str = Field(description="写入冒险日志的简明记录。")


class AdjustCurrencyArgs(BaseModel):
    character_ref: str = Field(description="目标角色、同行盟友或场景 NPC/怪物的名称或 ID。")
    amount: int
    denomination: str = Field(default="gp", description="cp | sp | ep | gp | pp")
    reason: str = Field(default="")


class AddInventoryItemArgs(BaseModel):
    character_ref: str = Field(description="目标正式队员、同行盟友或场景 NPC/怪物的名称或 ID。")
    item_name: str
    quantity: int = Field(
        default=1,
        description="物品增减数量：正数为添加/获得，负数为移除/丢弃/缴械（不可为 0；钱币支出请用 adjust_currency）。",
    )
    item_type: str = Field(default="gear")
    is_equipped: bool = Field(default=False, description="是否处于装备状态。")
    transfer_from_ref: str = Field(
        default="",
        description="可选：当在角色、同行盟友、NPC 或战败敌人之间交接/搜刮该物品时，填写转出方名称或 ID，系统将原子扣减转出方对应库存。",
    )
    replaces_item: str = Field(
        default="",
        description="可选：将目标身上原有的某件模板默认装备替换为更具人设/剧情风味的变体（如 replaces_item='长弓', item_name='紫杉长弓'），自动移除旧条目并继承原攻击加值与伤害骰。",
    )
    notes: str = Field(default="")
    source: str = Field(default="")
    tags: Optional[List[str]] = None
    rules_name: str = Field(default="")
    damage_expression: str = Field(default="")
    damage_type: str = Field(default="")
    healing_expression: str = Field(default="")
    effect_description: str = Field(default="")
    properties: Optional[List[str]] = None
    spell_name: str = Field(default="")
    spell_level: Optional[int] = None


class RecordEvidenceArgs(BaseModel):
    title: str
    summary: str
    holder_ref: str = Field(default="")
    source_ref: str = Field(default="")
    location: str = Field(default="")
    tags: Optional[List[str]] = None
    add_to_inventory: bool = Field(default=True)


class RecordSearchOutcomeArgs(BaseModel):
    searcher_ref: str
    target_ref: str
    summary: str
    location: str = Field(default="")
    recovered_items: Optional[List[str]] = None
    recovered_evidence_ids: Optional[List[str]] = None


class RecordMajorExperienceArgs(BaseModel):
    character_ref: str
    entry: str


class RecordChapterProgressArgs(BaseModel):
    chapter_title: str = Field(description="本章纯标题（无需附带“第一章：”或模组总名，系统会自动排版章号）。")
    summary: str = Field(description="本章当前推进概况或完结总结。")
    chapter_number: int = Field(default=0, description="章节序号（从 1 开始；传 0 时默认取当前未完结章号）。")
    completed: bool = Field(default=False, description="本章是否已正式完结。设为 True 时将封存本章并自动翻页至下一章。")
    next_chapter_title: str = Field(
        default="",
        description="当 completed=True 完结本章时，推荐一并填入紧接开启的下一章纯标题（如 '巨魔头骨巷的旧宅与暗流'）。",
    )
    next_chapter_summary: str = Field(
        default="",
        description="当 completed=True 完结本章时，可选填入下一章的初始引子或阶段目标摘要。",
    )


class SetDefeatStateArgs(BaseModel):
    target_ref: str
    defeat_state: Literal["active", "unconscious", "captured", "dead"]


class SetSceneArgs(BaseModel):
    scene: str = Field(description="setup | exploration | social | combat | downtime")
    location: str = Field(
        default="",
        description="可选：当队伍转移到新的地点/房间时填入新位置名称，同步更新当前所在位置。",
    )
    clear_previous_scene_actors: bool = Field(
        default=False,
        description="队伍是否已离开上一地点进入新场景。换场景时设为 True 以清理旧场景遗留的非随行 NPC 与上场战斗尸体/残余状态（正式队员与 is_companion 同行盟友自动保留）；仍在同一地点原地切换时保持 False。",
    )
    keep_actor_refs: Optional[List[str]] = Field(
        default=None,
        description="当 clear_previous_scene_actors=True 时，新场景中仍需保留在场的特定非随行 NPC 名称或 ID 列表。",
    )


class SetActiveCharacterArgs(BaseModel):
    character_ref: str


class HideActorArgs(BaseModel):
    actor_ref: str
    cover: str = Field(default="three_quarters", description="掩蔽或遮蔽情况。")
    observed: bool = Field(default=False, description="尝试躲藏时是否正被敌人直接看见。")
    reason: str = Field(default="")
    roll_mode: Literal["normal", "advantage", "disadvantage"] = Field(default="normal")


class SearchHiddenArgs(BaseModel):
    actor_ref: str
    target_ref: str
    passive: bool = Field(default=False)
    roll_mode: Literal["normal", "advantage", "disadvantage"] = Field(default="normal")


class EndHidingArgs(BaseModel):
    actor_ref: str
    reason: str = Field(default="")


class RegisterSceneActorArgs(BaseModel):
    name: str
    source: str = Field(default="scene", description="场景人物的出处说明。")
    creature_type: str = Field(default="Humanoid", description="生物类型（如 Humanoid、Monstrosity、Beast、Undead、Fiend）。")
    ability_scores: Optional[Dict[str, int]] = Field(
        default=None,
        description="未指定 template_ref 时必填完整六维属性，如 {'str':10,'dex':16,'con':10,'int':11,'wis':10,'cha':10}。",
    )
    template_ref: str = Field(
        default="",
        description="推荐优先传入 MM2025 权威怪物模板 ID、中文名或英文名（如 'mon-mm25-kenku'、'天狗'、'Kenku'），自动套用准确的 2024/MM25 生物类型、六维与豁免。",
    )
    hp_max: int = Field(default=10, ge=1)
    ac: int = Field(default=10, ge=1)
    saving_throws: Optional[Dict[str, int]] = None
    condition_immunities: Optional[List[str]] = None
    items: Optional[List[Union[Dict[str, Any], str]]] = Field(
        default=None,
        description=(
            "可选：以模板默认装备为基线进行个性化微调或追加携带物（如 ['紫杉长弓', '地窖铁钥匙', '治疗药水', '12 银币']；"
            "传入同类风味武器/护甲如 '紫杉长弓' 会自动替换模板通用 '长弓' 并继承命中/伤害，也可写 '-短弓' 直接剔除某件默认装备；敌对/中立单位背包仅 DM 可见）。"
        ),
    )
    remove_items: Optional[List[str]] = Field(
        default=None,
        description="可选：从模板默认装备中移除当前情境下不该携带的条目（如室内便装巡逻时传 ['长弓', '盾牌']）。",
    )
    replace_template_items: bool = Field(
        default=False,
        description="设为 True 时清空模板默认装备，完全按 items 列表自定义（适合被缴械俘虏、沐浴/便装人物或特殊变体；items 为空时即赤手空拳）。",
    )


class CheckSpellSequenceArgs(BaseModel):
    caster_ref: str
    casts: List[Dict[str, Any]] = Field(
        description="连续施法列表（每项含 spell_name、可选 slot_level、target_ref 或 target_refs）；施放单个法术请勿调用此工具，直接调用 cast_spell。"
    )
    preserve_effects: bool = Field(default=True)


class ReportRuleConflictArgs(BaseModel):
    message: str = Field(description="向玩家清晰说明规则冲突原因及可行替代方案。")


class RequestPlayerChoiceArgs(BaseModel):
    prompt: str = Field(description="向玩家提出的具体剧情或抉择问题。")
    options: List[str] = Field(default_factory=list, description="2-4 个具体、故事化的选项。")
    allow_free_text: bool = Field(default=True)
    reason: str = Field(default="")


class StartEncounterArgs(BaseModel):
    enemy_names: List[str]
    enemy_hp: int = Field(default=10, ge=1)
    enemy_ac: int = Field(default=12, ge=1)
    auto_roll_initiative: bool = Field(default=True)
    surprised_refs: Optional[List[str]] = None
    surprise_reason: str = Field(default="")
    approach_reason: str = Field(default="")
    surprise_basis: Literal["hidden", "other"] = Field(default="hidden")
    clear_previous_scene_actors: bool = Field(
        default=False,
        description="是否清理上一次战斗及旧场景遗留的非随行场景人物状态（如旧战斗的死亡尸体、昏迷俘虏或旧房间 NPC）。换了新地点/新房间开启下一轮战斗时必须设为 True；仅在同一场景原地连续爆发下一波战斗、需保留现场人物状态时设为 False（队伍成员、is_companion 同行盟友、本次参战敌人及 keep_actor_refs 会自动保留）。",
    )
    keep_actor_refs: Optional[List[str]] = Field(
        default=None,
        description="当 clear_previous_scene_actors=True 时，当前新场景中在场但不作为敌方参战的旁观/人质 NPC 名称或 ID 列表（如房内被绑的人质）。",
    )
    enemy_items: Optional[Dict[str, List[Union[Dict[str, Any], str]]]] = Field(
        default=None,
        description=(
            "可选：按参战敌人名称对模板默认装备作个性化微调（键为 enemy_names 中的名称，值为物品/钱币列表；"
            "如 {'地精头目': ['锯齿弯刀', '牢房铜钥匙', '15 银币'], '地精暗哨': ['-盾牌', '火把'], '被俘恶棍': []}；"
            "风味武器自动替换对应制式武器并继承命中/伤害，'-物品名' 剔除默认项，空列表 [] 表示赤手空拳/已缴械）。"
        ),
    )


class AddEnemyArgs(BaseModel):
    name: str
    hp_max: int = Field(default=10, ge=1)
    ac: int = Field(default=12, ge=1)
    initiative_bonus: int = Field(default=0)
    side: str = Field(default="enemy")
    auto_roll_initiative: bool = Field(default=True)
    items: Optional[List[Union[Dict[str, Any], str]]] = Field(
        default=None,
        description="可选：在模板默认装备基础上调整或追加的物品、风味武器、钥匙或钱币（风味武器自动替换对应模板制式武器；敌对/中立背包对玩家隐藏）。",
    )
    remove_items: Optional[List[str]] = Field(
        default=None,
        description="可选：从匹配的模板默认装备中剔除的装备名称列表。",
    )
    replace_template_items: bool = Field(
        default=False,
        description="设为 True 时不套用模板默认装备，完全由 items 指定（items 为空则无随身物品）。",
    )


class SaveMonsterTemplateArgs(BaseModel):
    name: str
    creature_type: str = Field(default="Beast")
    challenge_rating: str = Field(default="1/4")
    hp_max: int = Field(default=10, ge=1)
    ac: int = Field(default=12, ge=1)
    initiative_bonus: int = Field(default=0)
    size: str = Field(default="Medium")
    alignment: str = Field(default="Unaligned")
    speed: Union[int, str] = Field(default=30)
    notes: str = Field(default="")
    traits: Optional[List[Union[Dict[str, Any], str]]] = None
    actions: Optional[List[Union[Dict[str, Any], str]]] = None
    reactions: Optional[List[Union[Dict[str, Any], str]]] = None
    bonus_actions: Optional[List[Union[Dict[str, Any], str]]] = None
    gear: Optional[List[Union[Dict[str, Any], str]]] = Field(
        default=None,
        description="可选：该怪物模板默认携带的武器、护甲、消耗品或战利品（如 ['弯刀', '皮甲', '治疗药水']）。",
    )


class SpawnMonsterFromTemplateArgs(BaseModel):
    monster_ref: str
    quantity: int = Field(default=1, ge=1, le=12)
    custom_name: str = Field(default="")
    hp_override: Optional[int] = None
    side: str = Field(default="enemy")
    auto_roll_initiative: bool = Field(default=True)
    items: Optional[List[Union[Dict[str, Any], str]]] = Field(
        default=None,
        description="可选：在模板默认装备基础上个性化微调或追加的风味武器、战利品、钥匙或钱币（同类风味武器如 '淬毒弯刀' 自动替换模板通用 '弯刀' 并继承命中/伤害）。",
    )
    remove_items: Optional[List[str]] = Field(
        default=None,
        description="可选：从模板默认装备中移除的条目列表（如 ['短弓', '盾牌']）。",
    )
    replace_template_items: bool = Field(
        default=False,
        description="设为 True 时清空模板默认装备，完全按 items 自定义该实例装备。",
    )


class AttackTargetArgs(BaseModel):
    attacker_ref: str
    target_ref: str
    attack_bonus: Optional[int] = None
    damage_expression: str = Field(default="")
    damage_type: str = Field(default="")
    resolution_mode: Literal["normal", "nonlethal", "capture"] = Field(default="normal")
    reason: str = Field(default="")
    attack_name: str = Field(default="")
    attack_mode: Literal["normal", "thrown", "improvised"] = Field(default="normal")
    distance_feet: Optional[float] = Field(default=None, ge=0)
    equivalent_weapon: str = Field(default="")
    roll_mode: Literal["normal", "advantage", "disadvantage"] = Field(default="normal")
    action_cost: Literal["auto", "action", "bonus_action"] = Field(
        default="auto",
        description="动作消耗槽位：默认 'auto' 优先用主动作攻击（含多段攻击/迅击），若主动作已满且满足 2024 轻型双持条件则自动改耗附赠动作并按规则扣除副手正属性伤害加值；也可显式传 'bonus_action' 结算双持副手、武僧徒手或专长附赠攻击。",
    )
    cast_id: str = Field(default="")
    attacker_sees_invisible: bool = Field(default=False)
    target_sees_invisible: bool = Field(default=False)


class RollSkillCheckArgs(BaseModel):
    actor_ref: str
    skill_name: str
    modifier: Optional[int] = None
    dc: int = Field(default=0, ge=0)
    reason: str = Field(default="")
    roll_mode: Literal["normal", "advantage", "disadvantage"] = Field(default="normal")


class RollSavingThrowArgs(BaseModel):
    target_ref: str
    save_name: str
    dc: int = Field(default=0, ge=0)
    modifier: Optional[int] = None
    reason: str = Field(default="")
    roll_mode: Literal["normal", "advantage", "disadvantage"] = Field(default="normal")
    source_ref: str = Field(default="")
    spell_name: str = Field(default="")
    damage_expression: str = Field(
        default="",
        description="可选：该豁免关联的伤害骰式或固定值（如 '2d10'、'8d6'）；传入后系统在同一次调用内根据豁免结果自动掷伤害骰并扣减目标生命值（含自动专注豁免），无需再分步调用 roll_dice 与 adjust_hp。",
    )
    damage_type: str = Field(
        default="",
        description="可选：关联伤害类型（如 psychic、fire、poison、necrotic、acid、cold、lightning）。",
    )
    half_on_success: bool = Field(
        default=False,
        description="豁免成功时是否仍承受半数伤害（向下取整，如龙息/火球术设为 True；豁免成功即免伤如吞食智力设为 False）。",
    )
    fail_conditions: Optional[List[str]] = Field(
        default=None,
        description="可选：豁免失败时自动附加给目标的状态列表（如 ['Stunned']、['Prone']、['Poisoned']），自动校验目标的状态免疫。",
    )


class CastSpellArgs(BaseModel):
    caster_ref: str
    spell_name: str
    slot_level: int = Field(default=0, ge=0, le=9)
    reason: str = Field(default="")
    target_ref: str = Field(default="")
    target_refs: Optional[List[str]] = None
    as_ritual: bool = Field(default=False, description="是否以仪式方式施法（非战斗、耗时+10分钟、不消耗法术位）。")


class EndConcentrationArgs(BaseModel):
    caster_ref: str


class AdvanceTimeArgs(BaseModel):
    seconds: int = Field(ge=1, le=86400)
    reason: str


class UseItemArgs(BaseModel):
    user_ref: str
    item_name: str
    quantity: int = Field(default=1, ge=1)
    target_ref: str = Field(
        default="",
        description="可选：承受物品效果的目标（默认使用者本人；喂服治疗药水给5尺内盟友时填入盟友名称或ID，带 healing_expression 的药水会自动掷骰回血，无需再额外调用 adjust_hp）。",
    )
    reason: str = Field(default="")


class UseFeatureArgs(BaseModel):
    actor_ref: str
    feature_name: str
    action_cost: Literal["action", "bonus_action", "reaction", "free"] = Field(default="action")
    resource_name: str = Field(default="")
    resource_cost: int = Field(default=0, ge=0)
    reason: str = Field(default="")
    target_ref: str = Field(default="", description="受作用目标（吟游激励必填目标名称或ID）")
    distance_feet: Optional[float] = Field(default=None, ge=0, description="与 target_ref 的实际距离（尺）；吟游激励必填且需<=60")
    target_can_perceive: Optional[bool] = Field(default=None, description="target_ref 当前能否听见或看见施予者；吟游激励必填 True")


class SetInitiativeArgs(BaseModel):
    combatant_ref: str
    initiative: int


class CombatantRefArgs(BaseModel):
    combatant_ref: str


class EmptyArgs(BaseModel):
    pass


class ListCharacterOptionsArgs(BaseModel):
    category: str = Field(default="classes")
    name: str = Field(default="")
    level: int = Field(default=1, ge=1, le=20)
    subclass_id: str = Field(default="")


class ListClassSpellsArgs(BaseModel):
    class_name: str = Field(default="")
    max_level: Optional[int] = Field(default=None, ge=0, le=9)
    spell_name: str = Field(default="")


class ListStarterEquipmentArgs(BaseModel):
    class_name: str
    option_id: str = Field(default="")


class CharacterRefArgs(BaseModel):
    character_ref: str


class CreatePartyCharacterArgs(BaseModel):
    name: str
    class_name: str
    gender: str = Field(default="")
    species: str = Field(default="Human")
    species_choices: Optional[Dict[str, Any]] = Field(
        default=None,
        description="可选：D&D 2024 种族子选项字典（如人类 {'origin_feat':'Alert','skill':'Perception'}，精灵 {'lineage':'high_elf','keen_senses_skill':'Perception','spellcasting_ability':'INT'}，龙裔 {'ancestry':'gold'}，提夫林 {'legacy':'infernal'}，侏儒 {'lineage':'forest_gnome'}，歌利亚 {'giant_ancestry':'stone'}）。",
    )
    background_name: str = Field(default="")
    ability_scores: Optional[Dict[str, int]] = None
    ability_generation_method: str = Field(default="standard_array")
    skill_proficiencies: Optional[List[str]] = None
    cantrips: Optional[List[str]] = None
    prepared_spells: Optional[List[str]] = None
    starter_option_id: str = Field(default="")
    starter_choice_ids: Optional[Dict[str, str]] = None
    alignment: str = Field(default="Neutral")
    set_active: bool = Field(default=True)
    level: int = Field(default=1, ge=1, le=20)
    subclass_id: str = Field(default="")
    subclass_spell_variant: str = Field(default="")
    bonus_spells: Optional[List[str]] = None
    ability_increases: Optional[Dict[str, List[str]]] = None
    expertise_skills: Optional[List[str]] = None
    mystic_arcanum: Optional[Dict[str, str]] = None
    appearance: str = Field(default="")
    personality: str = Field(default="")
    backstory: str = Field(default="")


class SelectAdventureHookArgs(BaseModel):
    adventure_id: str


class RecruitCompanionArgs(BaseModel):
    name: str = Field(description="同行盟友 NPC 的中文全名（如 '雷纳尔·无冬'）。")
    template_ref: str = Field(
        default="",
        description="强烈推荐：优先填入模组专属模板 ID（如 'mod-npc-renaer-neverember'）或 MM2025 怪物模板 ID/名称；若已存在旧登记，传入新 template_ref 会自动升级套用权威数据板。",
    )
    role: str = Field(
        default="",
        description="面向玩家展示的同行定位（仅限玩家当前已知的表面身份与同行目的，如 '无冬家贵族剑客 · 随队潜入下水道营救弗隆'；严禁写入尚未揭露的秘密组织、隐藏真身或背叛企图！）。",
    )
    conceal_stats: bool = Field(
        default=False,
        description="若该同行 NPC 正在伪装弱小、隐瞒真实武力或怀有未揭露的背叛企图，设为 True，向玩家隐藏其真实特性、战斗动作与实力细节。",
    )
    source: str = Field(default="剧情同行", description="来源说明或关联世界条目 ID。")
    creature_type: str = Field(default="humanoid", description="无模板自定义盟友时的生物类型。")
    ability_scores: Optional[Dict[str, int]] = Field(default=None, description="无模板自定义盟友时的六维属性字典。")
    hp_max: int = Field(default=10, ge=1)
    ac: int = Field(default=10, ge=1)
    initiative_bonus: Optional[int] = None
    saving_throws: Optional[Dict[str, int]] = None
    condition_immunities: Optional[List[str]] = None
    combat_controller: Literal["dm", "player"] = Field(default="dm", description="战斗控制权，默认 'dm' 由主持人代管，玩家可在面板随时切换。")
    items: Optional[List[Union[Dict[str, Any], str]]] = Field(
        default=None,
        description=(
            "可选：以模板默认装备为基线为该同行盟友定制随身装备、风味武器、行囊、药水或盘缠（如 ['紫杉长弓', '箭矢×20', '猎人行囊', '8 银币']；"
            "风味武器自动替换对应模板制式武器并继承命中/伤害；公开同行盟友的物品栏会直接展示在玩家侧边栏）。"
        ),
    )
    remove_items: Optional[List[str]] = Field(
        default=None,
        description="可选：从模板默认装备中移除不符合该同行盟友人设或当前处境的条目。",
    )
    replace_template_items: bool = Field(
        default=False,
        description="设为 True 时清空模板默认装备，完全按 items 为该同行盟友配置随身物品（如刚从牢房获救尚无武器的盟友）。",
    )


class DismissCompanionArgs(BaseModel):
    companion_ref: str = Field(description="要解除临时同行状态的盟友名称或 ID。")
    reason: str = Field(default="", description="暂别或离队的剧情事由。")


class RecruitPartyCharacterArgs(CreatePartyCharacterArgs):
    set_active: bool = Field(default=False)
    combat_controller: Literal["dm", "player"] = Field(default="dm", description="新入队正式成员的默认战斗控制权。")
    reason: str = Field(default="", description="正式招募入队的剧情事由。")


class RemovePartyCharacterArgs(BaseModel):
    character_ref: str = Field(description="正式离队的非主控队员名称或 ID。")
    reason: str = Field(default="", description="离队事由。")


class EstimateEncounterDifficultyArgs(BaseModel):
    enemies: Optional[List[Dict[str, Any]]] = None
    party_levels: Optional[List[int]] = None


class EstimateMonsterCrArgs(BaseModel):
    hp: int = Field(ge=1)
    ac: int = Field(ge=1)
    damage_per_round: int = Field(ge=0)
    attack_bonus: int = Field(default=0)
    save_dc: int = Field(default=0)
    monster_ref: str = Field(default="")


class TakeShortRestArgs(BaseModel):
    hit_dice_by_character: Optional[Dict[str, int]] = Field(
        default=None, description="按角色名或 ID 指定本次短休消耗的生命骰数量。"
    )
    character_refs: Optional[List[str]] = None
    reason: str = Field(default="")


class TakeLongRestArgs(BaseModel):
    character_refs: Optional[List[str]] = None
    reason: str = Field(default="")


class RollDeathSaveArgs(BaseModel):
    character_ref: str
    roll_mode: Literal["normal", "advantage", "disadvantage"] = Field(default="normal")
    reason: str = Field(default="")


class SetExhaustionArgs(BaseModel):
    target_ref: str
    level: int = Field(ge=0, le=6, description="D&D 2024 力竭等级 0-6。")
    reason: str = Field(default="")


class SetInspirationArgs(BaseModel):
    character_ref: str
    granted: bool = Field(default=True, description="True 授予英雄激励（若本人已有英雄激励，将按 2024 规则自动转交给尚无激励的同伴），False 消耗或移除。")
    reason: str = Field(default="")
    transfer_to_ref: str = Field(
        default="",
        description="可选：当目标角色已有英雄激励时，指定优先接收溢出英雄激励的同伴名称或 ID。",
    )


class LevelUpCharacterArgs(BaseModel):
    character_ref: str
    defer_to_player: bool = Field(
        default=False,
        description="True 时授予角色 1 次待领取升级资格（pending_level_ups+1），让玩家在升级向导弹窗中自选生命骰、子职、法术与专长；False 时由 DM 直接按参数结算升级。",
    )
    hp_method: Literal["average", "roll"] = Field(default="average", description="average 取均值，roll 掷生命骰。")
    subclass_id: str = Field(default="")
    subclass_spell_variant: str = Field(default="")
    ability_increases: Optional[List[str]] = None
    feat_id: str = Field(default="", description="ASI 等级可选通用专长或 19 级传奇恩惠 ID（与 ability_increases 二选一）。")
    feat_ability: str = Field(default="", description="所选专长附带 +1 的属性英文名。")
    expertise_skills: Optional[List[str]] = None
    cantrips: Optional[List[str]] = None
    prepared_spells: Optional[List[str]] = None
    bonus_spells: Optional[List[str]] = None
    mystic_arcanum: Optional[Dict[str, str]] = None
    reason: str = Field(
        default="",
        description="达成的具体剧情或章节里程碑事由（将记入战役编年史并展示在玩家升级卷宗上）。",
    )


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_schema: Type[BaseModel]
    allow_in_active_combat: bool = True
    allow_after_initiative_started: bool = True
    combat_batch_role: Literal["none", "prep", "action", "stop_check", "hp_followup", "turn_end"] = "none"
    combat_actor_arg: str = ""


TOOL_SPECS: Dict[str, ToolSpec] = {
    "lookup_rules": ToolSpec("lookup_rules", "检索 D&D 2024 规则、法术、职业特性或怪物资料。", LookupRulesArgs, combat_batch_role="prep"),
    "generate_ability_scores": ToolSpec("generate_ability_scores", "生成或校验角色六维属性。", GenerateAbilityScoresArgs, allow_in_active_combat=False),
    "roll_dice": ToolSpec("roll_dice", "掷骰（公开骰或 DM 暗骰）。", RollDiceArgs),
    "adjust_hp": ToolSpec("adjust_hp", "调整目标生命值（负数为伤害，正数为治疗）。", AdjustHpArgs, combat_batch_role="hp_followup"),
    "add_status": ToolSpec("add_status", "为目标添加状态条件。", StatusArgs, combat_batch_role="action"),
    "remove_status": ToolSpec("remove_status", "移除目标身上的状态条件。", StatusArgs, combat_batch_role="action"),
    "append_adventure_log": ToolSpec("append_adventure_log", "追加一条战役冒险日志。", AppendAdventureLogArgs),
    "adjust_currency": ToolSpec("adjust_currency", "增减角色金币或其他货币。", AdjustCurrencyArgs),
    "add_inventory_item": ToolSpec(
        "add_inventory_item",
        "增减、交接或风味替换角色/同行盟友/NPC/怪物的背包物品（正数添加，负数移除/缴械，transfer_from_ref 原子搜刮/移交，replaces_item 替换原制式装备并继承数值）。",
        AddInventoryItemArgs,
        combat_batch_role="action",
    ),
    "record_world_entry": ToolSpec("record_world_entry", "记录或更新 DM 私有世界档案（NPC、势力、地点、秘密、线索、时钟、任务）。", WORLD_TOOLS["record_world_entry"], allow_in_active_combat=False),
    "advance_world_clock": ToolSpec("advance_world_clock", "在对应剧情触发条件成立后推进私有时钟。", WORLD_TOOLS["advance_world_clock"]),
    "reveal_world_entry": ToolSpec("reveal_world_entry", "向玩家公开已查明的世界观察摘要。", WORLD_TOOLS["reveal_world_entry"]),
    "lookup_world_entry": ToolSpec("lookup_world_entry", "按 ID 或标题检索 DM 私有世界档案。", WORLD_TOOLS["lookup_world_entry"], combat_batch_role="prep"),
    "record_evidence": ToolSpec("record_evidence", "登记队伍掌握的重要证据与线索。", RecordEvidenceArgs),
    "record_search_outcome": ToolSpec("record_search_outcome", "记录一次有意义的搜查或搜身结果。", RecordSearchOutcomeArgs, allow_in_active_combat=False),
    "record_major_experience": ToolSpec("record_major_experience", "记录角色的重大经历与里程碑。", RecordMajorExperienceArgs),
    "record_chapter_progress": ToolSpec("record_chapter_progress", "更新当前章节进度或标记章节完结。", RecordChapterProgressArgs, allow_in_active_combat=False),
    "set_defeat_state": ToolSpec("set_defeat_state", "设置目标的昏迷、被俘、死亡或正常状态。", SetDefeatStateArgs, combat_batch_role="action"),
    "set_scene": ToolSpec(
        "set_scene",
        "切换当前场景模式（exploration/social/combat/downtime），支持同步更新所在地点并在换场景时清理上一场景遗留的尸体与非随行人物状态（clear_previous_scene_actors=True）。",
        SetSceneArgs,
    ),
    "set_active_character": ToolSpec("set_active_character", "切换当前行动的主控角色。", SetActiveCharacterArgs, allow_in_active_combat=False),
    "hide_actor": ToolSpec("hide_actor", "按 2024 规则结算角色的躲藏（Hide）动作。", HideActorArgs, combat_batch_role="stop_check", combat_actor_arg="actor_ref"),
    "search_hidden": ToolSpec("search_hidden", "按 2024 规则搜索或被动察觉躲藏中的目标。", SearchHiddenArgs, combat_batch_role="stop_check", combat_actor_arg="actor_ref"),
    "end_hiding": ToolSpec("end_hiding", "结束角色的躲藏状态。", EndHidingArgs, combat_batch_role="prep", combat_actor_arg="actor_ref"),
    "register_scene_actor": ToolSpec("register_scene_actor", "将已出场的非队伍 NPC 登记为可被法术/检定选中的场景单位。", RegisterSceneActorArgs, allow_in_active_combat=False),
    "recruit_companion": ToolSpec(
        "recruit_companion",
        "将阶段性临时随队的 NPC 盟友（如随行救人的向导、护送对象或模组助战盟友）登记为『同行盟友』：右侧队伍栏会显示其同行卡，进入战斗自动作为友方参战；请优先传入模组专属或 MM2025 的 template_ref。",
        RecruitCompanionArgs,
        allow_in_active_combat=False,
    ),
    "dismiss_companion": ToolSpec(
        "dismiss_companion",
        "当阶段性同行盟友在剧情中道别、留守或分头行动时，解除其同行随队状态（保留人物记录供后续重逢）。",
        DismissCompanionArgs,
        allow_in_active_combat=False,
    ),
    "recruit_party_character": ToolSpec(
        "recruit_party_character",
        "在跑团剧情中将长期正式入队的冒险者建立为完整 D&D 2024 职业角色卡并加入队伍（阶段性模组 NPC 切勿用此工具，请用 recruit_companion）。",
        RecruitPartyCharacterArgs,
        allow_in_active_combat=False,
    ),
    "remove_party_character": ToolSpec(
        "remove_party_character",
        "在跑团剧情中让非主控的正式队员长期离队（不可移除玩家主控主角）。",
        RemovePartyCharacterArgs,
        allow_in_active_combat=False,
    ),
    "check_spell_sequence": ToolSpec(
        "check_spell_sequence",
        "仅用于同一回合连续施放 2 个及以上法术时的动作经济与专注兼容性预检；施放单个法术请勿调用此工具，直接调用 cast_spell（对尚未登记的场景 NPC 施法前请先 register_scene_actor）。",
        CheckSpellSequenceArgs,
    ),
    "report_rule_conflict": ToolSpec("report_rule_conflict", "当玩家意图与 D&D 规则冲突时中止本回合写入并向玩家清晰说明。", ReportRuleConflictArgs),
    "request_player_choice": ToolSpec("request_player_choice", "在真正未决的关键分岔处暂停回合并请求玩家选择。", RequestPlayerChoiceArgs),
    "start_encounter": ToolSpec(
        "start_encounter",
        "开始战斗遭遇、生成敌人并按 2024 规则掷先攻（换新场景开战时传 clear_previous_scene_actors=True 清理上场战斗遗留状态；同一场景连续战斗保持 False）。",
        StartEncounterArgs,
    ),
    "add_enemy": ToolSpec("add_enemy", "向进行中的战斗追加新的敌方或友方单位。", AddEnemyArgs),
    "save_monster_template": ToolSpec("save_monster_template", "在当前存档内保存自定义怪物模板。", SaveMonsterTemplateArgs, allow_in_active_combat=False),
    "spawn_monster_from_template": ToolSpec("spawn_monster_from_template", "从怪物模板生成单位加入战斗。", SpawnMonsterFromTemplateArgs),
    "attack_target": ToolSpec("attack_target", "按 D&D 2024 规则结算攻击检定与伤害。", AttackTargetArgs, combat_batch_role="action", combat_actor_arg="attacker_ref"),
    "roll_skill_check": ToolSpec("roll_skill_check", "进行技能或属性检定。", RollSkillCheckArgs, combat_batch_role="stop_check", combat_actor_arg="actor_ref"),
    "roll_saving_throw": ToolSpec(
        "roll_saving_throw",
        "进行怪物特殊能力、环境或非自动管理效果的豁免检定（可选传入 damage_expression、damage_type、half_on_success、fail_conditions 在单次调用内原子完成豁免、伤害扣血与失败状态附加）。",
        RollSavingThrowArgs,
        combat_batch_role="action",
    ),
    "cast_spell": ToolSpec("cast_spell", "施放法术（支持升环与仪式施法 as_ritual=True）。", CastSpellArgs, combat_batch_role="action", combat_actor_arg="caster_ref"),
    "end_concentration": ToolSpec("end_concentration", "主动结束施法者的专注。", EndConcentrationArgs, combat_batch_role="prep", combat_actor_arg="caster_ref"),
    "advance_time": ToolSpec("advance_time", "在非战斗阶段推进游戏内时间并结算持续法术到期与重复豁免。", AdvanceTimeArgs, allow_in_active_combat=False),
    "use_item": ToolSpec(
        "use_item",
        "使用并扣减角色背包中的消耗品或单次耗材（支持中英文名，如药水、圣水、燃油瓶、火把、铁蒺藜、滚珠、口粮；不消耗本体的永久器具如提灯、火绒盒、撬棍、盗贼工具无需调用此工具扣减数量）。",
        UseItemArgs,
        combat_batch_role="action",
        combat_actor_arg="user_ref",
    ),
    "use_feature": ToolSpec("use_feature", "使用职业特性、怪物特性、附赠动作或反应。", UseFeatureArgs, combat_batch_role="action", combat_actor_arg="actor_ref"),
    "set_initiative": ToolSpec("set_initiative", "手动设定战斗单位的先攻值。", SetInitiativeArgs, allow_after_initiative_started=False),
    "roll_initiative": ToolSpec("roll_initiative", "为战斗单位掷先攻。", CombatantRefArgs, allow_after_initiative_started=False),
    "advance_turn": ToolSpec("advance_turn", "推进战斗先攻到下一位行动者并结算回合末豁免。", EmptyArgs, combat_batch_role="turn_end"),
    "list_character_options": ToolSpec("list_character_options", "列出建卡职业、种族、背景或子职业选项。", ListCharacterOptionsArgs, allow_in_active_combat=False),
    "list_class_spells": ToolSpec("list_class_spells", "列出指定职业的可选法术。", ListClassSpellsArgs, allow_in_active_combat=False),
    "list_starter_equipment": ToolSpec("list_starter_equipment", "列出职业起始装备方案。", ListStarterEquipmentArgs, allow_in_active_combat=False),
    "validate_character_sheet": ToolSpec("validate_character_sheet", "校验角色卡合法性。", CharacterRefArgs, allow_in_active_combat=False),
    "create_party_character": ToolSpec("create_party_character", "创建并登记队伍角色。", CreatePartyCharacterArgs, allow_in_active_combat=False),
    "select_adventure_hook": ToolSpec("select_adventure_hook", "选定冒险模组并进入正式跑团。", SelectAdventureHookArgs, allow_in_active_combat=False),
    "estimate_encounter_difficulty": ToolSpec("estimate_encounter_difficulty", "按 2024 XP 预算估算遭遇难度。", EstimateEncounterDifficultyArgs, allow_in_active_combat=False),
    "estimate_monster_cr": ToolSpec("estimate_monster_cr", "估算怪物的挑战等级（CR）。", EstimateMonsterCrArgs, allow_in_active_combat=False),
    "remove_combatant": ToolSpec("remove_combatant", "将撤离或离场的单位移出当前战斗。", CombatantRefArgs),
    "end_encounter": ToolSpec("end_encounter", "结束当前战斗并记录战果摘要。", EmptyArgs, combat_batch_role="turn_end"),
    "take_short_rest": ToolSpec("take_short_rest", "执行 D&D 2024 短休（1 小时）：消耗生命骰回血、恢复短休资源与契约法术位。", TakeShortRestArgs, allow_in_active_combat=False),
    "take_long_rest": ToolSpec("take_long_rest", "执行 D&D 2024 长休（8 小时）：回满生命与全部生命骰、恢复法术位与资源、力竭-1、人类获英雄激励。", TakeLongRestArgs, allow_in_active_combat=False),
    "roll_death_save": ToolSpec("roll_death_save", "为 0 HP 角色结算 2024 死亡豁免。", RollDeathSaveArgs, combat_batch_role="stop_check", combat_actor_arg="character_ref"),
    "set_exhaustion": ToolSpec("set_exhaustion", "设置或调整目标的 2024 力竭等级（0-6）。", SetExhaustionArgs),
    "set_inspiration": ToolSpec("set_inspiration", "授予或移除角色的 2024 英雄激励。", SetInspirationArgs),
    "level_up_character": ToolSpec(
        "level_up_character",
        "在里程碑节点授予角色待领取升级资格（defer_to_player=True，推荐）或直接为角色提升 1 级并更新生命、子职、专长、法术位、资源与特性。",
        LevelUpCharacterArgs,
        allow_in_active_combat=False,
    ),
}


# 无随机掷骰、无交互中断、无阶段跳变且不改变战斗生命/状态的只读查询、场景切换与纯记账工具，允许同批安全串行。
BATCH_SAFE_TOOLS: FrozenSet[str] = frozenset({
    # 只读查询与预检
    "lookup_rules",
    "lookup_world_entry",
    "list_character_options",
    "list_class_spells",
    "list_starter_equipment",
    "validate_character_sheet",
    "check_spell_sequence",
    "estimate_encounter_difficulty",
    "estimate_monster_cr",
    # 确定性场景/焦点切换与无掷骰状态收尾
    "set_scene",
    "set_active_character",
    "end_hiding",
    "end_concentration",
    # 确定性编年史、世界账本与战利品记账
    "record_world_entry",
    "advance_world_clock",
    "reveal_world_entry",
    "record_evidence",
    "record_search_outcome",
    "record_major_experience",
    "record_chapter_progress",
    "append_adventure_log",
    "add_inventory_item",
    "adjust_currency",
    "save_monster_template",
    "register_scene_actor",
    "recruit_companion",
    "dismiss_companion",
    "set_inspiration",
})

# 非战斗探索下的并行技能/潜行/搜索检定，允许同批一次性掷骰结算（随后立即停下供 DM 依据点数裁定后果）。
SIMULTANEOUS_CHECK_TOOLS: FrozenSet[str] = frozenset({
    "roll_skill_check",
    "hide_actor",
    "search_hidden",
})

# 允许先执行场景/时钟前置准备、紧接着在同一批结算非战斗检定的轻量前置工具。
PRE_CHECK_PREP_TOOLS: FrozenSet[str] = frozenset({
    "set_scene",
    "set_active_character",
    "advance_time",
    "end_hiding",
    "end_concentration",
    "register_scene_actor",
    "recruit_companion",
    "dismiss_companion",
    "lookup_rules",
    "lookup_world_entry",
})


_EXPLORATION_TOOLS: Tuple[str, ...] = (
    "lookup_rules",
    "roll_dice",
    "roll_skill_check",
    "roll_saving_throw",
    "adjust_hp",
    "add_status",
    "remove_status",
    "set_defeat_state",
    "set_exhaustion",
    "set_inspiration",
    "cast_spell",
    "end_concentration",
    "check_spell_sequence",
    "use_item",
    "use_feature",
    "hide_actor",
    "search_hidden",
    "end_hiding",
    "register_scene_actor",
    "recruit_companion",
    "dismiss_companion",
    "recruit_party_character",
    "remove_party_character",
    "list_character_options",
    "list_class_spells",
    "list_starter_equipment",
    "advance_time",
    "take_short_rest",
    "take_long_rest",
    "level_up_character",
    "start_encounter",
    "save_monster_template",
    "estimate_encounter_difficulty",
    "estimate_monster_cr",
    "add_inventory_item",
    "adjust_currency",
    "record_evidence",
    "record_search_outcome",
    "record_major_experience",
    "record_chapter_progress",
    "append_adventure_log",
    "record_world_entry",
    "advance_world_clock",
    "reveal_world_entry",
    "lookup_world_entry",
    "set_scene",
    "set_active_character",
    "report_rule_conflict",
    "request_player_choice",
)

_COMBAT_TOOLS: Tuple[str, ...] = (
    "lookup_rules",
    "attack_target",
    "roll_death_save",
    "advance_turn",
    "roll_initiative",
    "set_initiative",
    "add_enemy",
    "spawn_monster_from_template",
    "remove_combatant",
    "end_encounter",
    "cast_spell",
    "end_concentration",
    "check_spell_sequence",
    "use_item",
    "use_feature",
    "hide_actor",
    "search_hidden",
    "end_hiding",
    "register_scene_actor",
    "recruit_companion",
    "dismiss_companion",
    "roll_skill_check",
    "roll_saving_throw",
    "roll_dice",
    "adjust_hp",
    "add_status",
    "remove_status",
    "set_defeat_state",
    "set_exhaustion",
    "set_inspiration",
    "save_monster_template",
    "estimate_encounter_difficulty",
    "estimate_monster_cr",
    "add_inventory_item",
    "adjust_currency",
    "record_evidence",
    "record_search_outcome",
    "record_major_experience",
    "append_adventure_log",
    "record_world_entry",
    "advance_world_clock",
    "reveal_world_entry",
    "lookup_world_entry",
    "set_scene",
    "set_active_character",
    "report_rule_conflict",
    "request_player_choice",
)

PHASE_TOOLS: Dict[str, Tuple[str, ...]] = {
    "character_creation": (
        "lookup_rules",
        "generate_ability_scores",
        "list_character_options",
        "list_class_spells",
        "list_starter_equipment",
        "create_party_character",
        "validate_character_sheet",
        "set_active_character",
        "report_rule_conflict",
        "request_player_choice",
    ),
    "party_creation": (
        "lookup_rules",
        "generate_ability_scores",
        "list_character_options",
        "list_class_spells",
        "list_starter_equipment",
        "create_party_character",
        "validate_character_sheet",
        "set_active_character",
        "report_rule_conflict",
        "request_player_choice",
    ),
    "adventure_selection": (
        "lookup_rules",
        "select_adventure_hook",
        "validate_character_sheet",
        "set_active_character",
        "report_rule_conflict",
        "request_player_choice",
    ),
    "level_up": (
        "lookup_rules",
        "list_character_options",
        "list_class_spells",
        "level_up_character",
        "validate_character_sheet",
        "record_major_experience",
        "report_rule_conflict",
        "request_player_choice",
    ),
    "exploration": _EXPLORATION_TOOLS,
    "dialogue": _EXPLORATION_TOOLS,
    "social": _EXPLORATION_TOOLS,
    "rest": _EXPLORATION_TOOLS,
    "downtime": _EXPLORATION_TOOLS,
    "combat": _COMBAT_TOOLS,
}


PHASE_OBJECTIVES: Dict[str, str] = {
    "character_creation": "引导玩家完成 D&D 2024 角色创建与建卡核验。",
    "adventure_selection": "介绍可选冒险并协助玩家选定战役开端。",
    "level_up": "引导角色升级，确认生命值、子职与新特性。",
    "exploration": "推进探索、调查、社交与休整，公正裁定检定并维护活世界与编年史。",
    "combat": "严格按 2024 先攻与动作经济主持战斗，清晰呈现战术局势与战斗后果。",
}


class ToolCatalog:
    """按当前阶段向模型暴露干净、无冗余的工具集合。"""

    @staticmethod
    def effective_phase(state: GameState) -> str:
        if state.encounter and state.encounter.active:
            return "combat"
        raw = str(state.campaign.phase or "").strip().lower()
        if raw in PHASE_TOOLS:
            return raw
        if not state.characters:
            return "character_creation"
        if not state.campaign.setup_complete and not state.campaign.selected_adventure_id:
            return "adventure_selection"
        return "exploration"

    @classmethod
    def phase_objective(cls, phase: str) -> str:
        return PHASE_OBJECTIVES.get(phase, PHASE_OBJECTIVES["exploration"])

    @classmethod
    def allowed_tool_names(cls, state: GameState) -> List[str]:
        phase = cls.effective_phase(state)
        return list(PHASE_TOOLS.get(phase, _EXPLORATION_TOOLS))

    @classmethod
    def build_tools(
        cls,
        state: GameState,
        execute_fn: Callable[[str, Dict[str, Any]], str],
    ) -> List[StructuredTool]:
        tools: List[StructuredTool] = []
        for name in cls.allowed_tool_names(state):
            spec = TOOL_SPECS.get(name)
            if not spec:
                continue

            def _make_handler(tool_name: str) -> Callable[..., str]:
                def _call(**kwargs: Any) -> str:
                    return execute_fn(tool_name, kwargs)
                return _call

            tools.append(
                StructuredTool.from_function(
                    func=_make_handler(spec.name),
                    name=spec.name,
                    description=spec.description,
                    args_schema=spec.args_schema,
                )
            )
        return tools

    @staticmethod
    def topology() -> Dict[str, List[str]]:
        return {
            phase: list(names)
            for phase, names in PHASE_TOOLS.items()
            if phase in ("character_creation", "adventure_selection", "exploration", "combat", "level_up")
        }
