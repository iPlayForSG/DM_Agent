"""D&D 5e 2024 局内角色升级确定性引擎（LevelUpEngine）。

统一承载：
1. 升级前只读差异预览（level_up_options）：供前端可视化升级向导展示生命骰、子职业、ASI/专长、
   新增/可替换戏法与准备法术、技能专精、玄奥秘法、逸闻额外法术、新特性与法术位/资源变化。
2. 确定性升级落盘（apply_character_level_up）：供玩家升级向导 API 与 DM `level_up_character` 工具共用，
   完整处理追溯体质生命、坚韧/坚毅恩惠生命、护甲等级/先攻/移速增量、已消耗法术位与资源保留、编年史记录。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional

from chronicle import append_chronicle_entry
from game_logic import DiceRoller, GameLogic
from level_creation import ABILITIES, enrich_feature_entries, options as level_options
from models import Character, GameState, ResourcePool, SpellSlot, Stats
from rest_rules import class_hit_die
from roll_capture import dice_context


ALL_18_SKILLS = (
    "Acrobatics",
    "Animal Handling",
    "Arcana",
    "Athletics",
    "Deception",
    "History",
    "Insight",
    "Intimidation",
    "Investigation",
    "Medicine",
    "Nature",
    "Perception",
    "Performance",
    "Persuasion",
    "Religion",
    "Sleight of Hand",
    "Stealth",
    "Survival",
)

WIZARD_SCHOLAR_SKILLS = frozenset(
    {"Arcana", "History", "Investigation", "Medicine", "Nature", "Religion"}
)

LEVEL_UP_FEATS: List[Dict[str, Any]] = [
    # ==================== D&D 2024 通用专长（4级+） ====================
    {
        "id": "War Caster",
        "name": "War Caster",
        "name_display": "战地施法者",
        "category": "general",
        "min_level": 4,
        "requires_spellcasting": True,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "description": "施法属性 +1（上限20）。因受伤害进行维持专注的体质豁免时具有优势；双手持武器或盾牌时仍可执行法术姿势成分；敌人离开触及时可用反应对其施展单目标动作法术代替借机攻击。",
    },
    {
        "id": "Resilient",
        "name": "Resilient",
        "name_display": "强韧",
        "category": "general",
        "min_level": 4,
        "ability_options": list(ABILITIES),
        "grants_save_proficiency": True,
        "description": "选择一项你尚未拥有豁免熟练的属性，该属性 +1（上限20），并立即获得该属性的豁免检定熟练。",
    },
    {
        "id": "Great Weapon Master",
        "name": "Great Weapon Master",
        "name_display": "巨武器大师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength"],
        "description": "力量 +1（上限20）。攻击动作中使用重型武器命中时，额外造成等同你熟练加值的伤害；重击或将生物降至0生命时可用附赠动作额外发动一次近战武器攻击。",
    },
    {
        "id": "Sharpshooter",
        "name": "Sharpshooter",
        "name_display": "神射手",
        "category": "general",
        "min_level": 4,
        "ability_options": ["dexterity"],
        "description": "敏捷 +1（上限20）。你的远程武器攻击无视半掩护与四分之三掩护、攻击远射程目标不承受劣势，且紧邻未失能敌人5尺内射击也不承受劣势。",
    },
    {
        "id": "Dual Wielder",
        "name": "Dual Wielder",
        "name_display": "双持客",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。持轻型武器攻击后，可用附赠动作以另一手单手非双手近战武器发动额外攻击（不加正调整值），且每回合可同时拔出或收起两把武器。",
    },
    {
        "id": "Sentinel",
        "name": "Sentinel",
        "name_display": "哨兵",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。你的借机攻击命中生物时令其本回合余下时间速度变为0；5尺内生物执行撤离或攻击除你以外的目标时，你可用反应对其发动近战攻击。",
    },
    {
        "id": "Polearm Master",
        "name": "Polearm Master",
        "name_display": "长柄武器大师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。以长棍、长矛、长柄刃、斩马刀或长枪攻击后可用附赠动作以柄端造成1d4钝击；敌人进入你持握上述武器的触及范围时可用反应近战攻击它。",
    },
    {
        "id": "Defensive Duelist",
        "name": "Defensive Duelist",
        "name_display": "防御决斗者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["dexterity"],
        "description": "敏捷 +1（上限20）。持握灵巧近战武器被近战攻击命中时，可用反应令你对抗近战攻击的护甲等级加上熟练加值，持续至你的下回合开始。",
    },
    {
        "id": "Mage Slayer",
        "name": "Mage Slayer",
        "name_display": "巫师杀手",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。你对正在专注的生物造成伤害时，其维持专注的体质豁免具有劣势；每次短休或长休一次，当你在智力、感知或魅力豁免失败时可改为直接成功。",
    },
    {
        "id": "Fey Touched",
        "name": "Fey Touched",
        "name_display": "妖精触碰",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "bonus_spells_granted": ["Misty Step"],
        "description": "智力、感知或魅力 +1（上限20）。自动习得《迷踪步》（并可在冒险中由 DM 协定一道一环预言或惑控法术）；每次长休可不消耗法术位施展一次，也可用法术位施展。",
    },
    {
        "id": "Shadow Touched",
        "name": "Shadow Touched",
        "name_display": "暗影触碰",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "bonus_spells_granted": ["Invisibility"],
        "description": "智力、感知或魅力 +1（上限20）。自动习得《隐形术》（并可在冒险中由 DM 协定一道一环幻术或死灵法术）；每次长休可不消耗法术位施展一次，也可用法术位施展。",
    },
    {
        "id": "Telekinetic",
        "name": "Telekinetic",
        "name_display": "念动高手",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "bonus_cantrips_granted": ["Mage Hand"],
        "description": "智力、感知或魅力 +1（上限20）。自动习得《法师之手》（施法距离增加30尺且无需言语姿势成分）；可用附赠动作尝试将30尺内一名生物推开或拉近5尺。",
    },
    {
        "id": "Inspiring Leader",
        "name": "Inspiring Leader",
        "name_display": "鼓舞领袖",
        "category": "general",
        "min_level": 4,
        "ability_options": ["wisdom", "charisma"],
        "description": "感知或魅力 +1（上限20）。每次短休或长休结束时可鼓舞至多6名伙伴（含自己），每人获得等同“你的角色等级 + 所选属性调整值”点临时生命值。",
    },
    {
        "id": "Observant",
        "name": "Observant",
        "name_display": "明察秋毫",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence", "wisdom"],
        "upgrade_one_skill": ["Perception", "Insight"],
        "description": "智力或感知 +1（上限20）。自动强化你的察觉（或洞悉）：若未熟练则获得熟练，若已熟练则升级为专精；并且你可以用附赠动作执行搜索动作。",
    },
    {
        "id": "Keen Mind",
        "name": "Keen Mind",
        "name_display": "敏锐心灵",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence"],
        "upgrade_one_skill": ["Investigation", "Arcana", "History", "Nature", "Religion"],
        "description": "智力 +1（上限20）。自动强化一项学识调查技能（优先升级已熟练项为专精，否则获得熟练）；并且你可以用附赠动作执行研究动作。",
    },
    {
        "id": "Actor",
        "name": "Actor",
        "name_display": "演员",
        "category": "general",
        "min_level": 4,
        "ability_options": ["charisma"],
        "description": "魅力 +1（上限20）。假扮他人时进行的魅力（欺瞒与表演）检定具有优势，并能惟妙惟肖地模仿听过的他人嗓音或野兽鸣叫。",
    },
    {
        "id": "Speedy",
        "name": "Speedy",
        "name_display": "疾行客",
        "category": "general",
        "min_level": 4,
        "ability_options": ["dexterity", "constitution"],
        "speed_bonus": 10,
        "description": "敏捷或体质 +1（上限20）。你的移动速度永久提升 10 尺；疾走时穿过困难地形不消耗额外移动力，且针对你的借机攻击检定具有劣势。",
    },
    {
        "id": "Medium Armor Master",
        "name": "Medium Armor Master",
        "name_display": "中甲大师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。穿戴中型护甲且敏捷达到16或更高时，中甲计算护甲等级的敏捷调整值上限从 +2 提升为 +3。",
    },
    {
        "id": "Heavy Armor Master",
        "name": "Heavy Armor Master",
        "name_display": "重甲大师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "constitution"],
        "description": "力量或体质 +1（上限20）。穿戴重型护甲被攻击命中时，你受到的任何钝击、穿刺与挥砍伤害减免等同你熟练加值的数值。",
    },
    {
        "id": "Athlete",
        "name": "Athlete",
        "name_display": "运动精英",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。获得等同移动速度的攀爬速度；倒地时仅需消耗5尺移动力即可起身；助跑仅需移动5尺即可起跳。",
    },
    {
        "id": "Charger",
        "name": "Charger",
        "name_display": "冲锋手",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。执行疾走动作时额外获得10尺移动；直线向目标移动至少10尺后立即近战命中时，可选择额外造成1d8伤害或将目标推离10尺（每回合一次）。",
    },
    {
        "id": "Chef",
        "name": "Chef",
        "name_display": "大厨",
        "category": "general",
        "min_level": 4,
        "ability_options": ["constitution", "wisdom"],
        "description": "体质或感知 +1（上限20）。获得厨师工具熟练；短休烹调餐食令消耗生命骰回血的伙伴额外恢复1d8生命；长休或1小时可制作等同熟练加值份零嘴（附赠动作食用获得等同熟练加值点临时生命）。",
    },
    {
        "id": "Crossbow Expert",
        "name": "Crossbow Expert",
        "name_display": "强弩专家",
        "category": "general",
        "min_level": 4,
        "ability_options": ["dexterity"],
        "description": "敏捷 +1（上限20）。你持用弩时无视装填词条且无需空手也能装填弹药；在未失能敌人5尺内以弩射击不承受劣势；双持轻型弩发动副手额外攻击时可将正敏捷调整值加入伤害。",
    },
    {
        "id": "Crusher",
        "name": "Crusher",
        "name_display": "粉碎者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "constitution"],
        "description": "力量或体质 +1（上限20）。每回合一次造成钝击伤害时可将体型不超过自身大一级的目标推向5尺内未占据空间；你对生物打出钝击重击后，直至你下回合开始前针对该生物的攻击检定均具优势。",
    },
    {
        "id": "Durable",
        "name": "Durable",
        "name_display": "耐性",
        "category": "general",
        "min_level": 4,
        "ability_options": ["constitution"],
        "description": "体质 +1（上限20）。你进行的死亡豁免检定具有优势；且你可以用附赠动作消耗1枚生命骰立即掷骰恢复相应生命值。",
    },
    {
        "id": "Elemental Adept",
        "name": "Elemental Adept",
        "name_display": "元素掌控",
        "category": "general",
        "min_level": 4,
        "requires_spellcasting": True,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "description": "智力、感知或魅力 +1（上限20）。从强酸、寒冷、火焰、闪电或雷鸣中选择一种伤害类型：你施展的法术无视该类型的伤害抗性，且投掷该类型法术伤害骰掷出1时均视作2。",
    },
    {
        "id": "Grappler",
        "name": "Grappler",
        "name_display": "擒抱者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。每回合一次在攻击动作中以徒手打击命中体型不超过大一级的目标时，可同时造成徒手伤害并尝试擒抱；你对被你擒抱的目标攻击具有优势，且拖拽体型不大于你的受擒目标时不消耗额外移动力。",
    },
    {
        "id": "Heavily Armored",
        "name": "Heavily Armored",
        "name_display": "重甲运用",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "constitution"],
        "description": "力量或体质 +1（上限20）。你获得重型护甲受训（需先具备中型护甲受训）。",
    },
    {
        "id": "Lightly Armored",
        "name": "Lightly Armored",
        "name_display": "轻甲运用",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。你获得轻型护甲与盾牌受训。",
    },
    {
        "id": "Moderately Armored",
        "name": "Moderately Armored",
        "name_display": "中甲运用",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。你获得中型护甲受训（需先具备轻型护甲受训）。",
    },
    {
        "id": "Martial Weapon Training",
        "name": "Martial Weapon Training",
        "name_display": "军用武器训练",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。你获得全部军用武器的熟练。",
    },
    {
        "id": "Mounted Combatant",
        "name": "Mounted Combatant",
        "name_display": "骑乘战斗",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity", "wisdom"],
        "description": "力量、敏捷或感知 +1（上限20）。骑乘时对体型小于坐骑且未骑乘的目标近战攻击具有优势；坐骑面对减半敏捷豁免时成功无伤、失败减半；你可用反应代替坐骑承受针对坐骑的攻击。",
    },
    {
        "id": "Piercer",
        "name": "Piercer",
        "name_display": "穿刺者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。每回合一次以攻击造成穿刺伤害时可重掷其中一枚伤害骰；你对生物打出穿刺重击时可额外多掷一枚该伤害骰计入总伤害。",
    },
    {
        "id": "Poisoner",
        "name": "Poisoner",
        "name_display": "毒师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["dexterity", "intelligence"],
        "description": "敏捷或智力 +1（上限20）。获得毒药工具熟练，你造成的毒素伤害无视毒素抗性；耗时1小时与50金币材料可调配等同熟练加值剂强效毒药（附赠动作涂抹，命中迫使体质豁免否则受2d8毒素伤害并中毒）。",
    },
    {
        "id": "Ritual Caster",
        "name": "Ritual Caster",
        "name_display": "仪式施法者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "description": "智力、感知或魅力 +1（上限20）。自动准备数量等于你熟练加值的一环仪式法术（随熟练加值成长可增选）；每次长休一次，你可以法术原本施法时间而非额外10分钟快速施展其中一道仪式法术。",
    },
    {
        "id": "Shield Master",
        "name": "Shield Master",
        "name_display": "盾牌大师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength"],
        "description": "力量 +1（上限20）。持盾在攻击动作中近战命中5尺内生物后可立即顺势盾击（力量豁免失败则被推离5尺或倒地）；面对成功减半的敏捷豁免成功时可用反应举盾免受全部伤害。",
    },
    {
        "id": "Skill Expert",
        "name": "Skill Expert",
        "name_display": "技艺专家",
        "category": "general",
        "min_level": 4,
        "ability_options": list(ABILITIES),
        "upgrade_one_skill": list(ALL_18_SKILLS),
        "description": "任选一项属性 +1（上限20）。自动强化你的技能造诣（优先将一项已熟练技能升级为专精，或获得一项新技能熟练）。",
    },
    {
        "id": "Skulker",
        "name": "Skulker",
        "name_display": "隐伏者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["dexterity"],
        "description": "敏捷 +1（上限20）。获得10尺盲视；在战斗中执行躲藏动作时的隐匿检定具有优势；且你处于躲藏状态发动攻击检定若失手，不会暴露自身位置。",
    },
    {
        "id": "Slasher",
        "name": "Slasher",
        "name_display": "劈砍者",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。每回合一次以攻击对生物造成挥砍伤害时令其速度减少10尺至你下回合开始；你对生物打出挥砍重击后，直至你下回合开始前该生物的所有攻击检定承受劣势。",
    },
    {
        "id": "Spell Sniper",
        "name": "Spell Sniper",
        "name_display": "法术射手",
        "category": "general",
        "min_level": 4,
        "requires_spellcasting": True,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "description": "智力、感知或魅力 +1（上限20）。你的法术攻击无视半掩护与四分之三掩护；紧邻未失能敌人5尺内进行远程法术攻击不承受劣势；且距离至少10尺并需攻击检定的法术施法距离增加60尺。",
    },
    {
        "id": "Telepathic",
        "name": "Telepathic",
        "name_display": "心灵感应",
        "category": "general",
        "min_level": 4,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "bonus_spells_granted": ["Detect Thoughts"],
        "description": "智力、感知或魅力 +1（上限20）。可向60尺内可见且通晓至少一门语言的生物进行心灵传音；自动习得并始终准备《侦测思想》（无需法术成分，每长休可不耗法术位免费施展一次）。",
    },
    {
        "id": "Weapon Master",
        "name": "Weapon Master",
        "name_display": "武器大师",
        "category": "general",
        "min_level": 4,
        "ability_options": ["strength", "dexterity"],
        "description": "力量或敏捷 +1（上限20）。选择一种你已具备熟练的简易或军用武器解锁其武器精通词条；每次完成长休时可更换所选武器种类。",
    },
    {
        "id": "Tough",
        "name": "Tough",
        "name_display": "坚韧",
        "category": "origin",
        "min_level": 4,
        "ability_options": [],
        "description": "起源专长补选（无属性加值）。你的生命值上限立即提升“当前角色等级 × 2”点，且此后每升1级生命上限额外再 +2。",
    },
    {
        "id": "Alert",
        "name": "Alert",
        "name_display": "警觉",
        "category": "origin",
        "min_level": 4,
        "ability_options": [],
        "description": "起源专长补选（无属性加值）。你的先攻加值加上你的熟练加值，且投完先攻后可与同场未失能的自愿盟友互换先攻顺位。",
    },
    # ==================== D&D 2024 传奇恩惠专长（19级+） ====================
    {
        "id": "Boon of Combat Prowess",
        "name": "Boon of Combat Prowess",
        "name_display": "战技恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。当你攻击检定失手时，可直接改为命中（每回合自己的回合开始时刷新）。",
    },
    {
        "id": "Boon of Dimensional Travel",
        "name": "Boon of Dimensional Travel",
        "name_display": "次元行者恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。每当你执行攻击动作或魔法动作后，可立即传送至多30尺至可见未占据空间。",
    },
    {
        "id": "Boon of Fortitude",
        "name": "Boon of Fortitude",
        "name_display": "坚毅恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "flat_hp_bonus": 40,
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。你的生命值上限立即增加 40 点，且每回合首次恢复生命值时额外多恢复等同体质调整值的生命。",
    },
    {
        "id": "Boon of Irresistible Offense",
        "name": "Boon of Irresistible Offense",
        "name_display": "破军恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": ["strength", "dexterity"],
        "description": "传奇恩惠 · 力量或敏捷 +1（上限30）。你造成的钝击、穿刺与挥砍伤害无视抗性；攻击投出自然20时额外造成等同所选属性值的伤害。",
    },
    {
        "id": "Boon of Skill",
        "name": "Boon of Skill",
        "name_display": "百巧恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "grants_all_skills": True,
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。你立即获得全部 18 项技能的熟练，并自动将一项已熟练技能提升为专精。",
    },
    {
        "id": "Boon of Speed",
        "name": "Boon of Speed",
        "name_display": "神速恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "speed_bonus": 30,
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。你的移动速度永久提升 30 尺，且可用附赠动作执行撤离并同时解除自身受擒或束缚状态。",
    },
    {
        "id": "Boon of Spell Recall",
        "name": "Boon of Spell Recall",
        "name_display": "回法恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "requires_spellcasting": True,
        "ability_options": ["intelligence", "wisdom", "charisma"],
        "description": "传奇恩惠 · 智力、感知或魅力 +1（上限30）。你用1至4环法术位施法时投1d4，若骰值等于所耗法术位环阶，则该法术位不会被消耗。",
    },
    {
        "id": "Boon of Truesight",
        "name": "Boon of Truesight",
        "name_display": "真知恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。你获得 60 尺范围的真实视觉。",
    },
    {
        "id": "Boon of Energy Resistance",
        "name": "Boon of Energy Resistance",
        "name_display": "能量抗性恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。自选两种元素/能量伤害获得抗性（长休可更换）；受到所选类型伤害时可用反应将2d12+体质调整值的同类型伤害重导给60尺内另一可见生物（敏捷豁免）。",
    },
    {
        "id": "Boon of Fate",
        "name": "Boon of Fate",
        "name_display": "扭曲命运恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。当你或60尺内另一生物进行D20检定后，可投掷2d4将结果作为加值或减值附加于该检定（掷先攻、短休或长休后恢复）。",
    },
    {
        "id": "Boon of Recovery",
        "name": "Boon of Recovery",
        "name_display": "强力恢复恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。生命值将降至0时可改为锁1血并立即恢复生命上限一半（每长休一次）；此外获得10枚d10治疗池，可用附赠动作消耗任意枚恢复生命（长休全恢复）。",
    },
    {
        "id": "Boon of the Night Spirit",
        "name": "Boon of the Night Spirit",
        "name_display": "暗夜精魂恩惠",
        "category": "epic_boon",
        "min_level": 19,
        "ability_options": list(ABILITIES),
        "description": "传奇恩惠 · 任选一项属性 +1（上限30）。身处微光或黑暗中时，你具有除心灵与光耀外一切伤害的抗性，且可用附赠动作进入隐形状态（执行动作、附赠动作或反应后结束）。",
    },
]

_FEAT_BY_ID = {
    entry["id"].casefold(): entry
    for entry in LEVEL_UP_FEATS
}
_FEAT_BY_ID.update({entry["name_display"]: entry for entry in LEVEL_UP_FEATS})
if "fey touched" in _FEAT_BY_ID:
    _FEAT_BY_ID["fey-touched"] = _FEAT_BY_ID["fey touched"]
if "shadow touched" in _FEAT_BY_ID:
    _FEAT_BY_ID["shadow-touched"] = _FEAT_BY_ID["shadow touched"]


def lookup_level_up_feat(feat_id: str) -> Optional[Dict[str, Any]]:
    key = str(feat_id or "").strip()
    if not key:
        return None
    hit = _FEAT_BY_ID.get(key.casefold()) or _FEAT_BY_ID.get(key)
    return deepcopy(hit) if hit else None


def _character_has_feat(character: Character, feat_name: str) -> bool:
    from species_rules import character_has_any_feat

    return character_has_any_feat(character, feat_name)


def _canonical_skill_map(skill_proficiencies: Dict[str, int]) -> Dict[str, int]:
    by_lower = {s.casefold(): s for s in ALL_18_SKILLS}
    result: Dict[str, int] = {}
    for raw_key, rank in (skill_proficiencies or {}).items():
        clean = str(raw_key or "").strip()
        normalized = clean.casefold().replace("_", " ")
        canonical = by_lower.get(normalized, clean)
        if int(rank or 0) > 0:
            result[canonical] = max(int(result.get(canonical, 0)), int(rank))
    return result


def _compute_formula_ac(rules, character: Character) -> int:
    from starter_shop import get_shop_item_by_name
    ac = rules._calculate_starting_ac(character)
    wearing_body_armor = False
    wielding_shield = False
    shield_bonus = 0
    for item in character.inventory:
        if not (item.is_equipped and item.type == "armor"):
            continue
        cat = get_shop_item_by_name(item.name) or {}
        kind = cat.get("armor_kind", "")
        if kind == "shield" or item.name.strip().casefold() in {"shield", "盾牌"}:
            wielding_shield = True
            shield_bonus += int(item.armor_class_bonus or cat.get("armor_class_bonus", 2) or 2)
        else:
            wearing_body_armor = True
    dex_mod = rules.get_ability_modifier(character, "dexterity")
    if _character_has_feat(character, "Medium Armor Master") and dex_mod >= 3:
        for item in character.inventory:
            if item.type == "armor" and item.is_equipped:
                cat = get_shop_item_by_name(item.name) or {}
                if cat.get("armor_kind") == "medium":
                    ac += 1
                    break
    if not wearing_body_armor:
        if character.class_name == "Barbarian":
            ac = max(ac, 10 + dex_mod + rules.get_ability_modifier(character, "constitution") + shield_bonus)
        elif not wielding_shield:
            if character.class_name == "Monk":
                ac = max(ac, 10 + dex_mod + rules.get_ability_modifier(character, "wisdom"))
            if character.subclass_id in {"draconic-sorcery", "college-of-dance"}:
                ac = max(ac, 10 + dex_mod + rules.get_ability_modifier(character, "charisma"))
    return ac


def _eligible_feats_for_character(character: Character, new_level: int, has_spellcasting: bool) -> List[Dict[str, Any]]:
    taken = {str(character.origin_feat or "").strip().casefold()} | {
        str(f or "").strip().casefold() for f in (character.feats or [])
    }
    eligible: List[Dict[str, Any]] = []
    for entry in LEVEL_UP_FEATS:
        if new_level < int(entry.get("min_level", 4)):
            continue
        if entry["category"] == "epic_boon" and new_level < 19:
            continue
        if entry["id"].casefold() in taken:
            continue
        if entry.get("requires_spellcasting") and not has_spellcasting:
            continue
        feat_copy = deepcopy(entry)
        if feat_copy.get("grants_save_proficiency"):
            feat_copy["ability_options"] = [
                ab for ab in ABILITIES if not character.save_proficiencies.get(ab)
            ]
            if not feat_copy["ability_options"]:
                continue
        eligible.append(feat_copy)
    return eligible


def _ensure_base_stats_anchored(character: Character) -> None:
    """升级前确保 base_stats 已锚定，避免旧存档首次在 4 级升级后把升级后属性误当作 1 级基础属性。"""
    if character.base_stats is not None:
        return
    derived = character.stats.model_dump()
    for choices in (character.ability_increases or {}).values():
        for choice in choices or []:
            if choice in derived:
                derived[choice] -= 1
    for spec in (character.feat_choices or {}).values():
        if isinstance(spec, dict):
            ab = str(spec.get("ability") or "").strip().lower()
            if ab in derived:
                derived[ab] -= 1
    character.base_stats = Stats(**derived)


def build_level_up_preview(
    rules,
    character: Character,
    *,
    subclass_id: str = "",
    subclass_spell_variant: str = "",
    advancement_mode: str = "asi",
    ability_increases: Optional[List[str]] = None,
    feat_id: str = "",
    feat_ability: str = "",
    expertise_skills: Optional[List[str]] = None,
    bonus_spells: Optional[List[str]] = None,
    mystic_arcanum: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """只读计算从 character.level 升至 character.level + 1 的可选项、属性/生命预览与待填校验。"""
    if rules is None:
        from rules_catalog import RuleCatalog
        rules = RuleCatalog()
    if character.level >= 20:
        raise ValueError(f"{character.name} 已达到最高等级 20 级。")

    old_level = int(character.level)
    new_level = old_level + 1

    old_work = character.model_copy(deep=True)
    class_def = rules.get_class_def(old_work.class_name)
    if class_def and class_def.get("name"):
        old_work.class_name = str(class_def["name"])
    _ensure_base_stats_anchored(old_work)
    old_profile = None
    try:
        old_profile = level_options(rules, old_work)
    except ValueError:
        old_profile = None

    preview = old_work.model_copy(deep=True)
    preview.level = new_level
    effective_subclass_id = character.subclass_id or str(subclass_id or "").strip()
    if effective_subclass_id:
        preview.subclass_id = effective_subclass_id
    if subclass_spell_variant:
        preview.subclass_spell_variant = subclass_spell_variant.strip()

    # Probe ASI levels at new_level first
    probe = preview.model_copy(deep=True)
    probe_profile = level_options(rules, probe)
    asi_levels_at_new = list(probe_profile.get("ability_increase_levels") or [])
    has_asi_at_new_level = new_level in asi_levels_at_new

    mode = str(advancement_mode or "asi").strip().lower()
    selected_feat = lookup_level_up_feat(feat_id) if mode == "feat" and feat_id else None
    custom_errors: List[str] = []

    if has_asi_at_new_level:
        preview.ability_increases.pop(str(new_level), None)
        preview.feat_choices.pop(str(new_level), None)
        if mode == "feat":
            if not selected_feat:
                custom_errors.append(f"请选择 {new_level} 级要获得的专长，或切换为属性值提升。")
            else:
                if new_level < int(selected_feat.get("min_level", 4)):
                    custom_errors.append(f"{selected_feat['name_display']} 需要至少 {selected_feat['min_level']} 级。")
                if _character_has_feat(character, selected_feat["id"]):
                    custom_errors.append(f"角色已经拥有专长：{selected_feat['name_display']}。")
                ab_opts = list(selected_feat.get("ability_options") or [])
                if selected_feat.get("grants_save_proficiency"):
                    ab_opts = [ab for ab in ABILITIES if not character.save_proficiencies.get(ab)]
                clean_ab = str(feat_ability or "").strip().lower()
                if ab_opts:
                    if clean_ab not in ab_opts:
                        custom_errors.append(f"请为专长「{selected_feat['name_display']}」选择一项属性 +1。")
                    else:
                        preview.feat_choices[str(new_level)] = {
                            "feat_id": selected_feat["id"],
                            "ability": clean_ab,
                        }
                else:
                    preview.feat_choices[str(new_level)] = {"feat_id": selected_feat["id"], "ability": ""}
        else:
            inc = [str(x or "").strip().lower() for x in (ability_increases or []) if str(x or "").strip()]
            if inc:
                preview.ability_increases[str(new_level)] = inc

    if bonus_spells is not None and len(bonus_spells) > 0:
        preview.bonus_spells = [str(s).strip() for s in bonus_spells if str(s).strip()]
    if mystic_arcanum:
        merged_arcanum = dict(preview.mystic_arcanum)
        for k, v in mystic_arcanum.items():
            if str(v or "").strip():
                merged_arcanum[str(k)] = str(v).strip()
        preview.mystic_arcanum = merged_arcanum
    if expertise_skills is not None:
        preview.expertise_skills = list(dict.fromkeys(str(s).strip() for s in expertise_skills if str(s).strip()))

    profile = level_options(rules, preview)

    hit_die = int(profile.get("hit_die") or character.hit_die_size or class_hit_die(character.class_name))
    old_con_mod = (int(character.stats.constitution) - 10) // 2
    new_con_mod = (int(profile["stats"]["constitution"]) - 10) // 2
    retro_con_hp = max(0, (new_con_mod - old_con_mod) * old_level)

    feat_hp_bonus = 0
    if _character_has_feat(character, "Tough"):
        feat_hp_bonus += 2
    elif selected_feat and selected_feat["id"] == "Tough":
        feat_hp_bonus += 2 * new_level
    if selected_feat and selected_feat.get("flat_hp_bonus"):
        feat_hp_bonus += int(selected_feat["flat_hp_bonus"])
    draconic_bonus = 0
    if preview.subclass_id == "draconic-sorcery":
        draconic_bonus = 3 if (old_level < 3 and new_level == 3) else 1
    from species_rules import is_species
    species_hp_bonus = 1 if is_species(preview, "Dwarf") else 0

    average_base = max(1, (hit_die // 2 + 1) + new_con_mod)
    average_hp_gain = average_base + retro_con_hp + feat_hp_bonus + draconic_bonus + species_hp_bonus

    # Spell targets & current chosen spells
    forced_cantrips = list(profile.get("forced_cantrips") or [])
    forced_spells = list(profile.get("forced_spells") or [])
    old_forced_cantrips = list((old_profile or {}).get("forced_cantrips") or [])
    old_forced_spells = list((old_profile or {}).get("forced_spells") or [])

    for prior_fid in (character.feats or []):
        prior_feat = lookup_level_up_feat(prior_fid)
        if not prior_feat:
            continue
        for extra_c in prior_feat.get("bonus_cantrips_granted") or []:
            det = rules.library.get_spell_details(extra_c)
            if det:
                if det["name"] not in forced_cantrips:
                    forced_cantrips.append(det["name"])
                if det["name"] not in old_forced_cantrips:
                    old_forced_cantrips.append(det["name"])
        for extra_s in prior_feat.get("bonus_spells_granted") or []:
            det = rules.library.get_spell_details(extra_s)
            if det:
                if det["name"] not in forced_spells:
                    forced_spells.append(det["name"])
                if det["name"] not in old_forced_spells:
                    old_forced_spells.append(det["name"])

    if selected_feat:
        for extra_c in selected_feat.get("bonus_cantrips_granted") or []:
            det = rules.library.get_spell_details(extra_c)
            if det and det["name"] not in forced_cantrips:
                forced_cantrips.append(det["name"])
        for extra_s in selected_feat.get("bonus_spells_granted") or []:
            det = rules.library.get_spell_details(extra_s)
            if det and det["name"] not in forced_spells:
                forced_spells.append(det["name"])

    current_cantrips_norm = rules.library.normalize_spell_names(character.spells.cantrips)
    current_prepared_norm = rules.library.normalize_spell_names(character.spells.prepared)

    current_chosen_cantrips = [
        s for s in current_cantrips_norm if s not in set(forced_cantrips) | set(old_forced_cantrips)
    ]
    current_chosen_prepared = [
        s for s in current_prepared_norm if s not in set(forced_spells) | set(old_forced_spells)
    ]

    cantrip_target = int(profile["class_config"].get("starting_cantrips") or 0)
    prepared_target = int(profile["class_config"].get("starting_prepared_spells") or 0)
    has_spellcasting = bool(
        profile["class_config"].get("spellcasting_ability")
        or cantrip_target > 0
        or prepared_target > 0
        or profile["class_config"].get("starting_spell_slots")
    )

    # Skills & Expertise
    skill_map = _canonical_skill_map(character.skill_proficiencies)
    existing_exp = list(dict.fromkeys(str(s).strip() for s in (character.expertise_skills or []) if str(s).strip()))
    eligible_expertise_skills = list(
        dict.fromkeys(
            [
                *existing_exp,
                *[
                    skill
                    for skill, rank in skill_map.items()
                    if rank > 0 and (old_work.class_name != "Wizard" or skill in WIZARD_SCHOLAR_SKILLS)
                ],
            ]
        )
    )
    old_class_exp = int((old_profile or {}).get("expertise_count") or 0)
    new_class_exp = int(profile.get("expertise_count") or 0)
    class_exp_delta = max(0, new_class_exp - old_class_exp)
    expertise_target = max(len(existing_exp) + class_exp_delta, new_class_exp)
    # Clamp expertise target to actual eligible proficient skills so edge-case custom characters are never soft-locked
    effective_expertise_target = min(expertise_target, len(eligible_expertise_skills))

    baseline_features = (old_profile.get("features") if old_profile else None) or character.class_features or []
    old_feature_keys = {(f.get("name"), f.get("level")) for f in baseline_features}
    new_features = [
        f
        for f in (profile.get("features") or [])
        if int(f.get("level") or 0) == new_level or (f.get("name"), f.get("level")) not in old_feature_keys
    ]

    available_feats = _eligible_feats_for_character(character, new_level, has_spellcasting) if has_asi_at_new_level else []

    merged_errors = [
        err
        for err in [*custom_errors, *(profile.get("choice_errors") or [])]
        if not (mode == "feat" and f"请完成{new_level}级的两点属性提升" in err)
    ]

    old_arcanum_levels = set((old_profile or {}).get("arcanum_levels") or [])
    all_arcanum_levels = list(profile.get("arcanum_levels") or [])
    new_arcanum_levels = [lvl for lvl in all_arcanum_levels if lvl not in old_arcanum_levels or not character.mystic_arcanum.get(str(lvl))]

    return {
        "character_id": character.character_id,
        "character_name": character.name,
        "class_name": character.class_name,
        "old_level": old_level,
        "new_level": new_level,
        "pending_level_ups": int(character.pending_level_ups or 0),
        "pending_level_up_reasons": list(character.pending_level_up_reasons or []),
        "milestone_reason": (character.pending_level_up_reasons[0] if character.pending_level_up_reasons else ""),
        "hit_die": hit_die,
        "old_hp_max": character.hp_max,
        "old_con_mod": old_con_mod,
        "new_con_mod": new_con_mod,
        "retro_con_hp": retro_con_hp,
        "feat_hp_bonus": feat_hp_bonus + draconic_bonus + species_hp_bonus,
        "average_hp_gain": average_hp_gain,
        "projected_hp_max_average": character.hp_max + average_hp_gain,
        "old_proficiency_bonus": 2 + (old_level - 1) // 4,
        "new_proficiency_bonus": int(profile["proficiency_bonus"]),
        "old_stats": character.stats.model_dump(),
        "new_stats": profile["stats"],
        "requires_subclass": bool(new_level >= 3 and not character.subclass_id),
        "locked_subclass_id": character.subclass_id or "",
        "subclass_id": preview.subclass_id,
        "subclass_name": profile.get("subclass_name") or character.subclass_name,
        "subclasses": profile.get("subclasses") or [],
        "spell_variants": profile.get("spell_variants") or [],
        "subclass_spell_variant": preview.subclass_spell_variant or (profile.get("spell_variants") or [""])[0],
        "has_asi_or_feat": has_asi_at_new_level,
        "is_epic_boon_level": bool(has_asi_at_new_level and new_level >= 19),
        "available_feats": available_feats,
        "expertise_target_total": effective_expertise_target,
        "current_expertise_skills": list(character.expertise_skills or []),
        "eligible_expertise_skills": eligible_expertise_skills,
        "has_spellcasting": has_spellcasting,
        "spellcasting_ability": profile["class_config"].get("spellcasting_ability") or character.spells.ability,
        "spellcasting_mode": profile["class_config"].get("spellcasting_mode") or character.spells.casting_mode,
        "max_spell_level": int(profile.get("max_spell_level") or 0),
        "cantrip_target_total": cantrip_target,
        "current_chosen_cantrips": current_chosen_cantrips,
        "forced_cantrips": forced_cantrips,
        "prepared_target_total": prepared_target,
        "current_chosen_prepared": current_chosen_prepared,
        "forced_spells": forced_spells,
        "spells": profile.get("spells") or [],
        "bonus_spell_count": int(profile.get("bonus_spell_count") or 0),
        "current_bonus_spells": list(character.bonus_spells or []),
        "bonus_spell_options": profile.get("bonus_spell_options") or [],
        "arcanum_levels": all_arcanum_levels,
        "new_arcanum_levels": new_arcanum_levels,
        "current_mystic_arcanum": dict(character.mystic_arcanum or {}),
        "old_slots": {k: v.total for k, v in (character.spells.slots or {}).items()},
        "new_slots": profile["class_config"].get("starting_spell_slots") or {},
        "new_resources": profile["class_config"].get("resources") or {},
        "new_features": new_features,
        "all_features": profile.get("features") or [],
        "choice_errors": list(dict.fromkeys(merged_errors)),
    }


def apply_character_level_up(
    rules,
    state: GameState,
    character: Character,
    *,
    hp_method: str = "average",
    subclass_id: str = "",
    subclass_spell_variant: str = "",
    advancement_mode: str = "asi",
    ability_increases: Optional[List[str]] = None,
    feat_id: str = "",
    feat_ability: str = "",
    expertise_skills: Optional[List[str]] = None,
    cantrips: Optional[List[str]] = None,
    prepared_spells: Optional[List[str]] = None,
    bonus_spells: Optional[List[str]] = None,
    mystic_arcanum: Optional[Dict[str, str]] = None,
    strict_choices: bool = False,
    consume_pending_token: bool = True,
    reason: str = "",
) -> Dict[str, Any]:
    """执行确定性角色升 1 级并同步状态。strict_choices=True 时对前端向导提交做完整选卡强校验。"""
    if rules is None:
        from rules_catalog import RuleCatalog
        rules = RuleCatalog()
    if character.level >= 20:
        raise ValueError(f"{character.name} 已达到最高等级 20 级。")

    class_def = rules.get_class_def(character.class_name)
    if class_def and class_def.get("name"):
        character.class_name = str(class_def["name"])

    old_level = int(character.level)
    new_level = old_level + 1
    old_hp_max = int(character.hp_max)
    old_formula_ac = _compute_formula_ac(rules, character) if rules else character.ac

    _ensure_base_stats_anchored(character)

    mode = "feat" if (feat_id and str(advancement_mode or "").lower() != "asi_forced") else str(advancement_mode or "asi").lower()
    if feat_id:
        mode = "feat"

    preview_data = build_level_up_preview(
        rules,
        character,
        subclass_id=subclass_id,
        subclass_spell_variant=subclass_spell_variant,
        advancement_mode=mode,
        ability_increases=ability_increases,
        feat_id=feat_id,
        feat_ability=feat_ability,
        expertise_skills=expertise_skills,
        bonus_spells=bonus_spells,
        mystic_arcanum=mystic_arcanum,
    )

    if strict_choices:
        if preview_data["choice_errors"]:
            raise ValueError(preview_data["choice_errors"][0])

        if preview_data["expertise_target_total"] > 0:
            submitted_exp = (
                list(dict.fromkeys(expertise_skills))
                if expertise_skills is not None
                else list(character.expertise_skills or [])
            )
            if len(submitted_exp) != preview_data["expertise_target_total"]:
                raise ValueError(f"请选择 {preview_data['expertise_target_total']} 项技能专精。")
            allowed_exp = set(preview_data["eligible_expertise_skills"])
            if any(s not in allowed_exp for s in submitted_exp):
                raise ValueError("技能专精只能从当前已熟练的符合条件技能中选择。")

        allowed_spell_by_name = {s["name"]: s for s in (preview_data["spells"] or [])}
        if cantrips is not None or preview_data["cantrip_target_total"] > len(preview_data["current_chosen_cantrips"]):
            chosen_c = rules.library.normalize_spell_names(
                cantrips if cantrips is not None else preview_data["current_chosen_cantrips"]
            )
            chosen_c = [s for s in dict.fromkeys(chosen_c) if s not in set(preview_data["forced_cantrips"])]
            if preview_data["cantrip_target_total"] > 0 and len(chosen_c) != preview_data["cantrip_target_total"]:
                raise ValueError(f"请准确选择 {preview_data['cantrip_target_total']} 个戏法。")
            for s_name in chosen_c:
                sp = allowed_spell_by_name.get(s_name)
                if not sp or int(sp.get("level", 0)) != 0:
                    raise ValueError(f"戏法选择无效：{s_name}")

        if prepared_spells is not None or preview_data["prepared_target_total"] > len(preview_data["current_chosen_prepared"]):
            chosen_p = rules.library.normalize_spell_names(
                prepared_spells if prepared_spells is not None else preview_data["current_chosen_prepared"]
            )
            chosen_p = [s for s in dict.fromkeys(chosen_p) if s not in set(preview_data["forced_spells"])]
            if preview_data["prepared_target_total"] > 0 and len(chosen_p) != preview_data["prepared_target_total"]:
                raise ValueError(f"请准确选择 {preview_data['prepared_target_total']} 个已准备/已知法术。")
            for s_name in chosen_p:
                sp = allowed_spell_by_name.get(s_name)
                if not sp or not (1 <= int(sp.get("level", 0)) <= preview_data["max_spell_level"]):
                    raise ValueError(f"法术选择无效或超出当前可用环阶：{s_name}")

    # Resolve HP Gain
    hit_die = int(preview_data["hit_die"])
    new_con_mod = int(preview_data["new_con_mod"])
    retro_con_hp = int(preview_data["retro_con_hp"])
    feat_hp_bonus = int(preview_data["feat_hp_bonus"])

    if hp_method == "roll":
        with dice_context(kind="healing", actor=character.name, label="升级生命骰", reason=f"升至 {new_level} 级"):
            roll_val, roll_detail = DiceRoller.roll(f"1d{hit_die}")
        hp_gain = max(1, roll_val + new_con_mod) + retro_con_hp + feat_hp_bonus
        detail = f"掷骰 {roll_detail} + 体质修正 {new_con_mod:+d}"
    else:
        hp_gain = int(preview_data["average_hp_gain"])
        detail = f"固定均值 {hit_die // 2 + 1} + 体质修正 {new_con_mod:+d}"
    if retro_con_hp:
        detail += f" + 体质追溯 +{retro_con_hp}"
    if feat_hp_bonus:
        detail += f" + 专长/血脉 +{feat_hp_bonus}"

    # Commit core level & HP & Hit Dice
    character.level = new_level
    character.hit_die_size = hit_die
    character.hp_max = old_hp_max + hp_gain
    character.hp_current = min(character.hp_max, character.hp_current + hp_gain)
    prev_hd = old_level if character.hit_dice_remaining is None else int(character.hit_dice_remaining)
    character.hit_dice_remaining = min(new_level, prev_hd + 1)

    # Commit Subclass & Variant
    if preview_data["subclass_id"]:
        character.subclass_id = preview_data["subclass_id"]
    if preview_data["subclass_name"]:
        character.subclass_name = preview_data["subclass_name"]
    if subclass_spell_variant:
        character.subclass_spell_variant = subclass_spell_variant.strip()
    elif not character.subclass_spell_variant and preview_data["spell_variants"]:
        character.subclass_spell_variant = preview_data["spell_variants"][0]

    # Commit Expertise first so feat skill upgrades (Observant / Keen Mind / Boon of Skill) compose cleanly
    canonical_map = _canonical_skill_map(character.skill_proficiencies)
    character.skill_proficiencies = canonical_map
    if expertise_skills is not None:
        clean_exp = [s for s in dict.fromkeys(str(x).strip() for x in expertise_skills if str(x).strip()) if canonical_map.get(s, 0) > 0]
        character.expertise_skills = clean_exp
    for exp_sk in character.expertise_skills:
        if character.skill_proficiencies.get(exp_sk):
            character.skill_proficiencies[exp_sk] = 2

    # Commit ASI or Feat
    selected_feat = lookup_level_up_feat(feat_id) if (mode == "feat" and feat_id) else None
    gained_feat_display = ""
    if preview_data["has_asi_or_feat"]:
        if selected_feat:
            character.ability_increases.pop(str(new_level), None)
            clean_ab = str(feat_ability or "").strip().lower()
            character.feat_choices[str(new_level)] = {
                "feat_id": selected_feat["id"],
                "ability": clean_ab,
            }
            if selected_feat["id"] not in character.feats:
                character.feats.append(selected_feat["id"])
            gained_feat_display = selected_feat["name_display"]
            if selected_feat.get("grants_save_proficiency") and clean_ab in ABILITIES:
                character.save_proficiencies[clean_ab] = True
            if selected_feat.get("speed_bonus"):
                character.speed = int(character.speed or 30) + int(selected_feat["speed_bonus"])
            if selected_feat.get("grants_all_skills"):
                upgraded_one = False
                for sk in ALL_18_SKILLS:
                    existing_rank = int(character.skill_proficiencies.get(sk, 0) or 0)
                    if existing_rank == 1 and not upgraded_one:
                        character.skill_proficiencies[sk] = 2
                        if sk not in character.expertise_skills:
                            character.expertise_skills.append(sk)
                        upgraded_one = True
                    elif existing_rank == 0:
                        character.skill_proficiencies[sk] = 1
            if selected_feat.get("upgrade_one_skill"):
                candidates = list(selected_feat["upgrade_one_skill"])
                proficient_hit = next((sk for sk in candidates if int(character.skill_proficiencies.get(sk, 0)) == 1), None)
                if proficient_hit:
                    character.skill_proficiencies[proficient_hit] = 2
                    if proficient_hit not in character.expertise_skills:
                        character.expertise_skills.append(proficient_hit)
                else:
                    unprof_hit = next((sk for sk in candidates if int(character.skill_proficiencies.get(sk, 0)) == 0), None)
                    if unprof_hit:
                        character.skill_proficiencies[unprof_hit] = 1
        elif ability_increases:
            character.feat_choices.pop(str(new_level), None)
            character.ability_increases[str(new_level)] = [
                str(x).strip().lower() for x in ability_increases[:2] if str(x).strip()
            ]

    # Commit Stats & XP
    character.stats = Stats(**preview_data["new_stats"])
    from level_creation import LEVEL_XP
    character.experience_points = max(int(character.experience_points or 0), LEVEL_XP[new_level - 1])

    # Commit Bonus Spells & Mystic Arcanum
    if bonus_spells is not None and len(bonus_spells) > 0:
        character.bonus_spells = [str(s).strip() for s in bonus_spells if str(s).strip()]
    if mystic_arcanum:
        for k, v in mystic_arcanum.items():
            if str(v or "").strip():
                character.mystic_arcanum[str(k)] = str(v).strip()

    # Commit Spells & Spell Slots (preserving spent counts)
    if preview_data["spellcasting_ability"]:
        character.spells.ability = preview_data["spellcasting_ability"]
    if cantrips is not None:
        norm_c = rules.library.normalize_spell_names(cantrips)
        character.spells.cantrips = list(dict.fromkeys([*norm_c, *preview_data["forced_cantrips"]]))
    elif preview_data["forced_cantrips"]:
        character.spells.cantrips = list(
            dict.fromkeys([*rules.library.normalize_spell_names(character.spells.cantrips), *preview_data["forced_cantrips"]])
        )

    if prepared_spells is not None:
        norm_p = rules.library.normalize_spell_names(prepared_spells)
        character.spells.prepared = list(dict.fromkeys([*norm_p, *preview_data["forced_spells"]]))
    elif preview_data["forced_spells"]:
        character.spells.prepared = list(
            dict.fromkeys([*rules.library.normalize_spell_names(character.spells.prepared), *preview_data["forced_spells"]])
        )

    new_slots: Dict[str, SpellSlot] = {}
    for lvl_key, total_val in (preview_data["new_slots"] or {}).items():
        key = str(lvl_key)
        prev_slot = character.spells.slots.get(key)
        prev_used = int(prev_slot.used) if prev_slot else 0
        new_slots[key] = SpellSlot(total=int(total_val), used=min(int(total_val), prev_used))
    if new_slots or character.class_name == "Warlock":
        if new_slots:
            character.spells.slots = new_slots

    # Commit Class Resources (preserving spent amounts & filtering transient rule projection keys)
    resource_fields = set(ResourcePool.model_fields.keys())
    for res_name, spec in (preview_data["new_resources"] or {}).items():
        new_max = int(spec.get("max_value", 0))
        if res_name in character.resources:
            existing = character.resources[res_name]
            spent = max(0, int(existing.max_value) - int(existing.current_value))
            existing.max_value = new_max
            existing.current_value = max(0, new_max - spent)
            if "short_rest_recovery" in spec:
                existing.short_rest_recovery = int(spec["short_rest_recovery"])
        else:
            clean_spec = {k: v for k, v in spec.items() if k in resource_fields}
            character.resources[res_name] = ResourcePool(**clean_spec)

    # Commit Class Features (lean persistent keys)
    character.class_features = [
        {k: v for k, v in feat.items() if k in {"name", "level", "source", "origin", "name_display"}}
        for feat in enrich_feature_entries(preview_data["all_features"], rules.library)
    ]
    new_feature_names = [
        str(f.get("name_display") or f.get("name") or "")
        for f in preview_data["new_features"]
    ]
    if gained_feat_display:
        new_feature_names.append(f"专长：{gained_feat_display}")

    # Sync 2024 species traits, 3rd/5th-level lineage spells, PB-scaled species resources, darkvision & resistances
    from species_rules import apply_species_to_character
    apply_species_to_character(character, library=rules.library if rules else None, preserve_spent_resources=True)

    # Update AC, Speed & Initiative Bonus deltas cleanly
    if rules:
        new_formula_ac = _compute_formula_ac(rules, character)
        if new_formula_ac > old_formula_ac:
            character.ac = int(character.ac) + (new_formula_ac - old_formula_ac)
        dex_mod = rules.get_ability_modifier(character, "dexterity")
        prof_bonus = 2 + (new_level - 1) // 4
        init_base = dex_mod + (prof_bonus if _character_has_feat(character, "Alert") else 0)
        character.initiative_bonus = max(int(character.initiative_bonus or 0), init_base) if old_level > 1 else init_base
        # Class speed milestones
        wearing_heavy = any(
            i.is_equipped and i.type == "armor" and (
                __import__("starter_shop").get_shop_item_by_name(i.name) or {}
            ).get("armor_kind") == "heavy"
            for i in character.inventory
        )
        if character.class_name == "Barbarian" and old_level < 5 <= new_level and not wearing_heavy:
            character.speed = int(character.speed or 30) + 10
        if character.class_name == "Ranger" and old_level < 6 <= new_level and not wearing_heavy:
            character.speed = int(character.speed or 30) + 10
        if character.class_name == "Monk" and not any(i.is_equipped and i.type == "armor" for i in character.inventory):
            from level_creation import progression
            old_monk_spd = int(progression()["Monk"]["metrics"][old_level - 1].get("Unarmored Movement", 0) or 0)
            new_monk_spd = int(progression()["Monk"]["metrics"][new_level - 1].get("Unarmored Movement", 0) or 0)
            if new_monk_spd > old_monk_spd:
                character.speed = int(character.speed or 30) + (new_monk_spd - old_monk_spd)

    consumed_milestone = ""
    if consume_pending_token and int(character.pending_level_ups or 0) > 0:
        character.pending_level_ups = max(0, int(character.pending_level_ups) - 1)
        if character.pending_level_up_reasons:
            consumed_milestone = str(character.pending_level_up_reasons.pop(0) or "").strip()

    effective_reason = str(reason or "").strip()
    if effective_reason in {"", "领取里程碑升级", "角色面板升级"} and consumed_milestone:
        effective_reason = consumed_milestone

    logic = GameLogic(state)
    logic._sync_combatant_from_character(character)

    cls_zh = rules.library.localize_game_terms(character.class_name) if rules else character.class_name
    sub_suffix = f" · {character.subclass_name}" if character.subclass_name else ""
    summary = (
        f"{character.name} 升至 {new_level} 级（{cls_zh}{sub_suffix}）："
        f"HP +{hp_gain}（{old_hp_max} -> {character.hp_max}），生命骰 {character.hit_dice_remaining}/{new_level}d{hit_die}"
    )
    if new_feature_names:
        summary += f"，解锁：{', '.join(new_feature_names)}"
    if effective_reason:
        summary += f" | 里程碑：{rules.library.localize_game_terms(effective_reason) if rules else effective_reason}"
    append_chronicle_entry(state, "milestone", f"角色升级 · {character.name} 升至 {new_level} 级", summary)

    return {
        "character_id": character.character_id,
        "character_name": character.name,
        "old_level": old_level,
        "new_level": new_level,
        "hp_method": hp_method,
        "hp_gain": hp_gain,
        "hp_detail": detail,
        "hp_max": character.hp_max,
        "hp_current": character.hp_current,
        "hit_die_size": character.hit_die_size,
        "hit_dice_remaining": character.hit_dice_remaining,
        "subclass_name": character.subclass_name,
        "gained_feat": gained_feat_display,
        "new_features": new_feature_names,
        "pending_level_ups": character.pending_level_ups,
        "pending_level_up_reasons": list(character.pending_level_up_reasons),
        "summary": summary,
        "reason": effective_reason,
    }
