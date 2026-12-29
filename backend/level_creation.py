"""单职业等级建卡的确定性配置；与运行中升级及特性执行分开。"""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re

from models import Character, InventoryItem, ResourcePool, SpellSlot, Stats
from starter_shop import get_shop_catalog

ABILITIES = ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")
LEVEL_XP = [0, 300, 900, 2700, 6500, 14000, 23000, 34000, 48000, 64000, 85000, 100000, 120000, 140000, 165000, 195000, 225000, 265000, 305000, 355000]
FEATURE_LABELS = {
    "Ability Score Improvement": "属性值提升", "Epic Boon": "史诗恩惠", "Expertise": "专精",
    "Jack of All Trades": "万事通", "Bardic Inspiration": "吟游激励", "Spellcasting": "施法",
    "Font of Inspiration": "激励之源", "Countercharm": "反迷惑", "Magical Secrets": "魔法奥秘",
    "Superior Inspiration": "卓越激励", "Words of Creation": "造物真言", "Extra Attack": "额外攻击",
    "Two Extra Attacks": "额外攻击（二）", "Three Extra Attacks": "额外攻击（三）",
    "Second Wind": "回气", "Action Surge": "动作如潮", "Indomitable": "不屈",
    "Tactical Mind": "战术思维", "Tactical Shift": "战术转进", "Tactical Master": "战术主宰",
    "Studied Attacks": "究明攻击", "Weapon Mastery": "武器精通", "Fighting Style": "战斗风格",
    "Channel Divinity": "引导神力", "Divine Order": "圣职教令", "Sear Undead": "灼灭亡灵",
    "Blessed Strikes": "受祝打击", "Divine Intervention": "神圣干预", "Greater Divine Intervention": "高阶神圣干预",
    "Wild Shape": "荒野形态", "Druidic": "德鲁伊语", "Primal Order": "原初教令",
    "Wild Companion": "荒野伴侣", "Wild Resurgence": "荒野复苏", "Elemental Fury": "元素狂怒",
    "Archdruid": "大德鲁伊", "Pact Magic": "契约魔法", "Eldritch Invocations": "魔能祈唤",
    "Magical Cunning": "秘法巧思", "Contact Patron": "联络宗主", "Mystic Arcanum": "玄奥秘法",
    "Eldritch Master": "魔能大师", "Sneak Attack": "偷袭", "Thieves' Cant": "盗贼黑话",
    "Cunning Action": "诡诈动作", "Steady Aim": "稳固瞄准", "Uncanny Dodge": "直觉闪避",
    "Cunning Strike": "诡诈打击", "Evasion": "闪避", "Reliable Talent": "可靠才能",
    "Slippery Mind": "滑溜心智", "Elusive": "神出鬼没", "Stroke of Luck": "幸运一击",
    "Martial Arts": "武艺", "Unarmored Defense": "无甲防御", "Unarmored Movement": "无甲移动",
    "Monk's Focus": "武僧专注", "Uncanny Metabolism": "非凡代谢", "Deflect Attacks": "偏转攻击",
    "Slow Fall": "缓落", "Stunning Strike": "震慑拳", "Empowered Strikes": "强力打击",
    "Heightened Focus": "高阶专注", "Self-Restoration": "自我复原", "Deflect Energy": "偏转能量",
    "Disciplined Survivor": "百炼生还者", "Perfect Focus": "完美专注", "Superior Defense": "至高防御",
    "Body and Mind": "身心合一", "Rage": "狂暴", "Danger Sense": "危险感知",
    "Primal Knowledge": "原初学识", "Reckless Attack": "鲁莽攻击", "Fast Movement": "快速移动",
    "Feral Instinct": "野性直觉", "Instinctive Pounce": "本能猛扑", "Brutal Strike": "凶蛮打击",
    "Improved Brutal Strike": "强化凶蛮打击",
    "Relentless Rage": "不灭狂暴", "Persistent Rage": "持久狂暴", "Indomitable Might": "不屈伟力",
    "Primal Champion": "原初斗士", "Lay on Hands": "圣疗之手", "Paladin's Smite": "圣武士斩击",
    "Divine Smite": "神圣斩", "Faithful Steed": "忠实坐骑", "Aura of Protection": "守护灵光",
    "Aura of Courage": "勇气灵光",
    "Abjure Foes": "斥退强敌", "Radiant Strikes": "光耀打击", "Restoring Touch": "复原之触",
    "Aura Expansion": "灵光扩展", "Favored Enemy": "宿敌", "Deft Explorer": "娴熟探险家",
    "Roving": "漫游", "Tireless": "不知疲倦", "Nature's Veil": "自然面纱",
    "Precise Hunter": "精准猎手",
    "Feral Senses": "野性感官", "Foe Slayer": "屠敌者", "Innate Sorcery": "先天术法",
    "Metamagic": "超魔法", "Metamagic Options": "超魔法选项",
    "Font of Magic": "魔力泉涌", "Sorcerous Restoration": "术法复苏",
    "Sorcery Incarnate": "术法化身", "Arcane Apotheosis": "奥术神化", "Scholar": "学者",
    "Arcane Recovery": "奥术回想", "Memorize Spell": "铭记法术", "Spell Mastery": "法术精通",
    "Signature Spells": "招牌法术",
    "Eldritch Invocation Options": "魔能祈唤选项",
    "Improved Blessed Strikes": "强化受祝打击",
    "Improved Elemental Fury": "强化元素狂怒",
    "Improved Cunning Strike": "强化诡诈打击",
    "Devious Strikes": "诡谲打击",
    "Inspiring Movement": "鼓舞舞步",
    "Subclass Feature": "子职业特性",
    "Barbarian Subclass": "野蛮人子职", "Bard Subclass": "吟游诗人子职", "Cleric Subclass": "牧师子职",
    "Druid Subclass": "德鲁伊子职", "Fighter Subclass": "战士子职", "Monk Subclass": "武僧子职",
    "Paladin Subclass": "圣武士子职", "Ranger Subclass": "游侠子职", "Rogue Subclass": "游荡者子职",
    "Sorcerer Subclass": "术士子职", "Warlock Subclass": "邪术师子职", "Wizard Subclass": "法师子职",
}

SPELL_VARIANT_LABELS = {
    "Arid Land": "干旱之地",
    "Polar Land": "极寒之地",
    "Temperate Land": "温带之地",
    "Tropical Land": "热带之地",
    "Arid": "干旱之地",
    "Polar": "极寒之地",
    "Temperate": "温带之地",
    "Tropical": "热带之地",
}

BUILTIN_FEATURE_DESCRIPTIONS = {
    "Ability Score Improvement": "获得“属性值提升”专长（将一项属性提升2点，或将两项属性各提升1点，上限20），或选择另一项满足先决条件的通用专长。",
    "Epic Boon": "获得一项传奇恩惠专长（或自选其他满足条件的专长），使一项属性提升1点（最高可达30）并获得高阶传奇能力。",
    "Expertise": "选择你已熟练的指定数量技能获得专精；进行用到这些技能的属性检定时，你的熟练加值翻倍。",
    "Jack of All Trades": "进行任何未应用你熟练加值且不具备熟练的属性检定时，你可以加上熟练加值的一半（向下取整）。",
    "Bardic Inspiration": "以附赠动作激励60尺内一名能听见或看见你的其他生物，赋予一枚吟游激励骰（随等级由1d6成长至1d12）；1小时内其D20检定失败时可掷出该骰加到结果上。",
    "Spellcasting": "允许你按照本职业施法属性、法术位与准备/已知规则准备并施展本职业法术列表中的戏法与环阶法术。",
    "Font of Inspiration": "短休或长休均可恢复全部吟游激励次数；你还可以消耗一个法术位（无需动作）立即重获一次吟游激励。",
    "Countercharm": "你或30尺内盟友在对抗魅惑或恐慌效应的豁免失败时，你可用反应令其立即重投该豁免，且新投骰具有优势。",
    "Extra Attack": "你在自己回合内执行攻击动作时，可以发动两次攻击而非一次。",
    "Two Extra Attacks": "你在自己回合内执行攻击动作时，可以发动三次攻击。",
    "Three Extra Attacks": "你在自己回合内执行攻击动作时，可以发动四次攻击。",
    "Second Wind": "以附赠动作重整旗鼓，恢复1d10加战士等级的生命值。短休恢复1次已用次数，长休恢复全部次数。",
    "Action Surge": "在你的回合中额外执行一个动作（不能是魔法动作）。短休或长休后恢复。",
    "Tactical Mind": "当你属性检定失败时，可消耗一次回气掷1d10加入检定结果；若仍失败则不消耗该次回气。",
    "Tactical Shift": "每当你以附赠动作使用回气时，可同时移动至多等于速度一半的距离且不引发借机攻击。",
    "Indomitable": "豁免检定失败时可重骰，并在新骰值上获得等同战士等级的加值；长休后恢复。",
    "Weapon Mastery": "解锁指定数量武器的精通词条（如迅击、侵扰、失衡、推离、削弱、缓速、横扫、擦掠），每次长休后可更换所选武器种类。",
    "Fighting Style": "获得一项战斗风格专长（如防御、对决、巨武器战斗、箭术、双武器战斗等），强化特定战斗流派。",
    "Channel Divinity": "引导外层位面神圣能量产生魔法效应（如牧师的神圣火花与驱散亡灵，或子职专属圣力效应）；短休恢复1次，长休恢复全部。",
    "Divine Order": "选择牧师圣职发展方向：守护者（获得重甲受训与军用武器熟练）或奇术师（额外习得1道牧师戏法，智力奥秘与宗教检定加感知调整值）。",
    "Wild Shape": "以附赠动作化形为已知野兽形态，获得等同德鲁伊等级的临时生命并采用野兽体魄数据；短休恢复1次，长休恢复全部。",
    "Primal Order": "选择德鲁伊原初发展方向：博识者（额外戏法，自然与奥秘检定加感知调整值）或守卫者（中甲受训与军用武器熟练）。",
    "Pact Magic": "由异界宗主赐予契约法术位；所有契约法术位环阶相同，且每次短休或长休后全部恢复。",
    "Eldritch Invocations": "习得魔能祈唤秘术（如苦痛魔爆、魔甲术、契约之刃/链/书等），持续强化你的魔法与能力。",
    "Magical Cunning": "花费1分钟举行秘仪，恢复至多等于契约法术位上限一半（向上取整）的已消耗契约法术位；长休后恢复。",
    "Mystic Arcanum": "宗主赐予高环奥秘法术（6至9环）；每项玄奥秘法无需法术位即可每长休施展一次。",
    "Sneak Attack": "每回合一次，使用灵巧或远程武器攻击命中目标时，若该攻击具有优势，或目标5尺内有未失能的你的盟友且你无劣势，可额外造成偷袭d6伤害。",
    "Thieves' Cant": "掌握盗贼黑话暗语与额外一门语言，可在日常交谈中隐藏只有同行能懂的暗语讯息。",
    "Cunning Action": "每回合你都可以用附赠动作执行疾走、撤离或躲藏动作。",
    "Steady Aim": "若你本回合尚未移动，可用附赠动作将本回合速度归零，使你在本回合内的下一次攻击检定具有优势。",
    "Uncanny Dodge": "当你能看见的攻击者以攻击命中你时，可用反应令本次攻击对你造成的伤害减半。",
    "Cunning Strike": "造成偷袭伤害时可放弃部分偷袭d6骰，换取绊倒、撤步、下毒等战术控制效应。",
    "Evasion": "面对成功减半伤害的敏捷豁免时，若你未失能，豁免成功则不受伤害，豁免失败也仅受一半伤害。",
    "Martial Arts": "无甲且未持盾、仅使用武僧武器或徒手打击时：攻击与伤害可用敏捷代替力量，徒手伤害骰随武艺骰成长，且可随时用附赠动作发动一次徒手打击。",
    "Unarmored Defense": "未穿戴任何护甲时获得专属无甲护甲等级计算（野蛮人为10+敏捷调整值+体质调整值，可使用盾牌；武僧为10+敏捷调整值+感知调整值，不可持盾）。",
    "Unarmored Movement": "未穿戴护甲且未持盾时，移动速度随武僧等级获得额外提升。",
    "Monk's Focus": "凝聚内家专注点（旧称气），用于施展疾风连击（附赠动作两次徒手打击）、坚韧防御（附赠动作回避与撤离）与疾步如风（附赠动作疾走与撤离且跳跃翻倍）。短休或长休全部恢复。",
    "Deflect Attacks": "被含钝击、穿刺或挥砍伤害的攻击命中时，可用反应减少1d10+敏捷调整值+武僧等级的伤害；减至0时可消耗1点专注反射反击。",
    "Stunning Strike": "每回合一次，以武僧武器或徒手打击命中时可消耗1点专注迫使目标体质豁免，失败则震慑至你下回合开始。",
    "Rage": "以附赠动作进入狂暴：获得钝击、穿刺、挥砍抗性，力量近战伤害附加狂暴加值，力量检定与力量豁免具有优势（穿重甲时不可获益，亦不可施法或维持专注）。",
    "Reckless Attack": "你回合首次攻击前可宣布鲁莽攻击：本回合你的力量攻击检定均具优势，但直至你下回合开始前敌人对你的攻击也具优势。",
    "Danger Sense": "只要你未处于失能状态，你进行的敏捷豁免检定具有优势。",
    "Lay on Hands": "拥有总值等于圣武士等级5倍的治疗池。以附赠动作触碰生物恢复任意点数生命，或消耗5点解除其中毒状态。",
    "Paladin's Smite": "你始终准备着法术《至圣斩》。此外，你可以不消耗法术位施展一次该法术，完成一次长休后重获该免费施展次数。",
    "Faithful Steed": "你始终准备着法术《寻获坐骑》，且每次长休后可不消耗法术位施展一次该法术。",
    "Aura of Protection": "只要你未处于失能状态，你与你10尺灵光内的盟友进行任何豁免检定时均获得等同你魅力调整值（至少+1）的加值。",
    "Aura of Courage": "你与你守护灵光范围内的盟友免疫恐慌状态；陷入恐慌的盟友进入灵光期间该状态效应暂停。",
    "Abjure Foes": "以魔法动作消耗一次引导神力，迫使60尺内等同你魅力调整值数量（至少1名）的敌人进行感知豁免，失败者陷入恐慌且每回合只能移动或动作二选一。",
    "Radiant Strikes": "你的近战武器或徒手打击每次命中时额外造成1d8光耀伤害。",
    "Restoring Touch": "使用圣疗恢复生命时，你还可同时每项消耗5点治疗量，移除目标身上的目盲、魅惑、耳聋、恐慌、麻痹或震慑状态。",
    "Aura Expansion": "你的守护灵光半径扩展至30尺。",
    "Favored Enemy": "你始终准备猎人印记，且拥有无需消耗法术位施展猎人印记的专属次数（长休恢复）。",
    "Precise Hunter": "你对当前受你《猎人印记》标记的生物发动的攻击检定具有优势。",
    "Innate Sorcery": "以附赠动作释放体内奥术本源（持续1分钟）：你的术士法术豁免难度+1，且你的术士法术攻击检定具有优势。",
    "Font of Magic": "掌握术法点储备，可在术法点与法术位之间灵活转化，并驱动超魔法；长休恢复。",
    "Metamagic": "消耗术法点改造所施法术的形态，例如谨慎法术、远距法术、强效法术、瞬发法术、默发法术或孪生法术。",
    "Metamagic Options": "从超魔法列表中习得指定数量的超魔法选项，并在升级时可替换其中一项。",
    "Eldritch Invocation Options": "从魔能祈唤列表中习得指定数量的异界秘术能力，升级时可按规则增学或替换。",
    "Improved Blessed Strikes": "强化你的受祝打击：神圣打击的额外光耀或死灵伤害提升至2d8；或强力施法命中敌人时为你或10尺内盟友赋予等同感知调整值两倍的临时生命。",
    "Improved Elemental Fury": "强化你的元素狂怒：强力施法的10尺及以上德鲁伊戏法射程增加300尺；或原初打击额外元素伤害提升至2d8。",
    "Improved Cunning Strike": "你在单次偷袭中可同时应用最多两种不同的诡诈打击战术效应（分别支付各自所需的偷袭骰代价）。",
    "Devious Strikes": "为你的诡诈打击解锁更高阶控制选项：重创（失神）、击晕（昏迷）与致盲（目盲）。",
    "Inspiring Movement": "当敌人在你5尺外结束移动并进入你5尺内时，你可用反应消耗一枚吟游激励骰移动一半速度（不引发借机攻击），并令30尺内一名盟友同样可用反应移动一半速度。",
    "Subclass Feature": "在该等级获得你所选子职业道途对应的专属进阶特性。",
    "Arcane Recovery": "每天一次，完成短休时可冥想恢复总环阶不超过法师等级一半（向上取整）的已消耗法术位（单环最高5环）。",
    "Scholar": "潜心钻研学术，从奥秘、历史、调查、医药、自然或宗教中选择一项你已熟练的技能获得专精。",
}


def _normalize_feature_key(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").replace("’", "'")).strip().casefold()


CLASS_ZH_NAMES = {
    "Artificer": "奇械师",
    "Barbarian": "野蛮人",
    "Bard": "吟游诗人",
    "Cleric": "牧师",
    "Druid": "德鲁伊",
    "Fighter": "战士",
    "Monk": "武僧",
    "Paladin": "圣武士",
    "Ranger": "游侠",
    "Rogue": "游荡者",
    "Sorcerer": "术士",
    "Warlock": "邪术师",
    "Wizard": "法师",
}


@lru_cache(maxsize=1)
def _corpus_feature_catalog():
    """从本地规范化《玩家手册2024》职业语料提取按职业/子职作用域隔离的特性中文译名与纯净中文规则正文。"""
    from library import strip_bilingual_english

    corpus_dir = Path(__file__).parent / "Knowledge" / "grep_corpus" / "核心规则" / "玩家手册2024" / "角色职业"
    if not corpus_dir.is_dir():
        return {"by_owner": {}, "by_key": {}, "en_titles": {}}
    heading_pattern = re.compile(r"\*\*(\d+)级\s*[:：]\s*(.+?)\*\*", re.DOTALL)
    split_pattern = re.compile(r"^(.+?[\u4e00-\u9fff）)])\s*([A-Za-z][A-Za-z0-9'’ /(),:-]*)$")
    by_owner = {}
    by_key = {}
    en_titles = {}
    for md_path in sorted(corpus_dir.rglob("*.md")):
        try:
            text = md_path.read_text(encoding="utf-8")
        except OSError:
            continue
        parent_zh = md_path.parent.name.strip()
        stem_zh = md_path.stem.strip()
        matches = list(heading_pattern.finditer(text))
        for idx, match in enumerate(matches):
            raw_title = re.sub(r"\s+", " ", match.group(2)).strip()
            parts = split_pattern.match(raw_title)
            if not parts:
                continue
            zh_title = strip_bilingual_english(parts.group(1).strip()).strip()
            en_title = parts.group(2).strip()
            body_start = match.end()
            body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            body = text[body_start:body_end]
            next_section = re.search(r"\n#{1,6}\s+", body)
            if next_section:
                body = body[:next_section.start()]
            body = strip_bilingual_english(body).strip()
            if not body:
                continue
            key = _normalize_feature_key(en_title)
            entry = {
                "name_display": zh_title,
                "description": body,
                "source_label": f"《玩家手册2024》 · {stem_zh}",
                "parent_zh": parent_zh,
            }
            if stem_zh and (stem_zh, key) not in by_owner:
                by_owner[(stem_zh, key)] = entry
            if parent_zh and (parent_zh, key) not in by_owner:
                by_owner[(parent_zh, key)] = entry
            if key not in by_key:
                by_key[key] = entry
            if en_title and zh_title and en_title not in en_titles:
                en_titles[en_title] = zh_title
    return {"by_owner": by_owner, "by_key": by_key, "en_titles": en_titles}


_CORPUS_OWNER_ALIASES = {
    "邪术师": ("邪术师", "魔契师"),
    "奥法诡术师": ("奥法诡术师", "诡术师"),
    "魅惑学院": ("魅惑学院", "魅心学院"),
}


def _resolve_owner_zh(origin: str, class_name: str = "") -> list[str]:
    owners: list[str] = []
    for candidate in (origin, class_name):
        clean = str(candidate or "").strip()
        if not clean:
            continue
        zh = CLASS_ZH_NAMES.get(clean) or SUBCLASS_LABELS.get(clean) or clean
        for alias in _CORPUS_OWNER_ALIASES.get(zh, (zh,)):
            if alias not in owners:
                owners.append(alias)
    return owners


def enrich_feature_entries(features, library=None, class_name: str = ""):
    from library import strip_bilingual_english

    corpus = _corpus_feature_catalog()
    by_owner = corpus.get("by_owner") or {}
    by_key = corpus.get("by_key") or {}
    builtin_by_key = {_normalize_feature_key(k): v for k, v in BUILTIN_FEATURE_DESCRIPTIONS.items()}
    labels_by_key = {
        **{_normalize_feature_key(k): v for k, v in SUBCLASS_LABELS.items()},
        **{_normalize_feature_key(k): v for k, v in FEATURE_LABELS.items()},
    }
    enriched = []
    for raw_feature in features or []:
        if not isinstance(raw_feature, dict):
            enriched.append(raw_feature)
            continue
        feature = dict(raw_feature)
        raw_name = str(feature.get("name") or "").strip()
        key = _normalize_feature_key(raw_name)
        owner_candidates = _resolve_owner_zh(str(feature.get("origin") or ""), class_name)
        corpus_hit = {}
        for owner_zh in owner_candidates:
            if (owner_zh, key) in by_owner:
                corpus_hit = by_owner[(owner_zh, key)]
                break
        if not corpus_hit and not owner_candidates:
            corpus_hit = by_key.get(key) or {}

        localized = (
            FEATURE_LABELS.get(raw_name)
            or SUBCLASS_LABELS.get(raw_name)
            or labels_by_key.get(key)
            or corpus_hit.get("name_display")
            or (library.localize_game_terms(raw_name) if library else raw_name)
        )
        existing_display = str(feature.get("name_display") or "").strip()
        if not existing_display or existing_display == raw_name or re.search(r"[A-Za-z]", existing_display):
            feature["name_display"] = strip_bilingual_english(localized)
        else:
            feature["name_display"] = strip_bilingual_english(existing_display)

        raw_desc = str(feature.get("description") or "").strip()
        if not raw_desc:
            description = (
                corpus_hit.get("description")
                or BUILTIN_FEATURE_DESCRIPTIONS.get(raw_name)
                or builtin_by_key.get(key)
                or (
                    f"选择并开启该职业的专精道途（{feature['name_display']}），解锁后续等级对应的子职业特性。"
                    if raw_name.endswith(" Subclass")
                    else ""
                )
                or (
                    f"正式踏入「{feature['name_display']}」子职业道途，获得该道途在当前等级授予的专属能力。"
                    if raw_name in SUBCLASS_LABELS
                    else ""
                )
            )
            if description:
                feature["description"] = strip_bilingual_english(description)
        else:
            feature["description"] = strip_bilingual_english(raw_desc)
        if not feature.get("source_label") and corpus_hit.get("source_label"):
            feature["source_label"] = corpus_hit["source_label"]
        enriched.append(feature)
    return enriched
SUBCLASS_LABELS = {
    "Path of the Berserker": "狂战士道途", "Path of the Wild Heart": "兽心道途", "Path of the World Tree": "世界树道途", "Path of the Zealot": "狂热者道途",
    "College of Dance": "舞蹈学院", "College of Glamour": "魅心学院", "College of Lore": "逸闻学院", "College of Valor": "勇气学院",
    "Life Domain": "生命领域", "Light Domain": "光明领域", "Trickery Domain": "诡术领域", "War Domain": "战争领域",
    "Circle of the Land": "大地结社", "Circle of the Moon": "月亮结社", "Circle of the Sea": "海洋结社", "Circle of the Stars": "星辰结社",
    "Battle Master": "战斗大师", "Champion": "勇士", "Eldritch Knight": "奥法骑士", "Psi Warrior": "灵能武士",
    "Warrior of Mercy": "命流武者", "Warrior of Shadow": "暗影武者", "Warrior of the Elements": "四象武者", "Warrior of the Open Hand": "散打武者",
    "Oath of Devotion": "奉献之誓", "Oath of Glory": "荣耀之誓", "Oath of the Ancients": "古贤之誓", "Oath of Vengeance": "复仇之誓",
    "Beast Master": "驯兽师", "Fey Wanderer": "妖精漫游者", "Gloom Stalker": "幽域追猎者", "Hunter": "猎人",
    "Arcane Trickster": "诡术师", "Assassin": "刺客", "Soulknife": "魂刃", "Thief": "盗贼",
    "Aberrant Sorcery": "畸变术法", "Clockwork Sorcery": "时械术法", "Draconic Sorcery": "龙族术法", "Wild Magic Sorcery": "狂野术法",
    "Archfey Patron": "至高妖精宗主", "Celestial Patron": "天界宗主", "Fiend Patron": "邪魔宗主", "Great Old One Patron": "旧日支配者宗主",
    "Abjurer": "防护师", "Diviner": "预言师", "Evoker": "塑能师", "Illusionist": "幻术师",
}


@lru_cache(maxsize=1)
def progression():
    return json.loads((Path(__file__).parent / "data/level_progression_2024.json").read_text(encoding="utf-8"))["classes"]


def class_progression(name, level, subclass_id=""):
    if type(level) is not int or not 1 <= level <= 20:
        raise ValueError("角色等级必须为1到20的整数")
    if name not in progression():
        raise ValueError(f"未收录职业等级成长：{name}")
    data = progression()[name]
    subclass = next((s for s in data["subclasses"] if s["id"] == subclass_id), None)
    if subclass_id and (subclass is None or level < 3):
        raise ValueError("当前职业或等级不能选择该子职业")
    return data, subclass


def _fixed_spells(entry, level, library, variant=""):
    spells, cantrips = [], []
    for block in entry.get("additional_spells", []):
        if block.get("name") and block["name"] != variant:
            continue
        for mode in ("prepared", "known"):
            for unlock, values in block.get(mode, {}).items():
                if not unlock.isdigit() or int(unlock) > level or not isinstance(values, list):
                    continue
                for value in values:
                    if not isinstance(value, str):
                        continue
                    details = library.get_spell_details(value.split("|")[0])
                    if details:
                        (cantrips if int(details.get("level", 0)) == 0 else spells).append(details["name"])
    return list(dict.fromkeys(spells)), list(dict.fromkeys(cantrips))


def options(rules, character):
    """不修改输入，返回尚未填完的选择及服务器计算的完整预览。"""
    name, level = character.class_name, character.level
    data, subclass = class_progression(name, level, character.subclass_id)
    base = rules.get_class_def(name)
    scores = (character.base_stats or character.stats).model_dump()
    errors = []
    asi_levels = [f["level"] for f in data["features"] if f["name"] in {"Ability Score Improvement", "Epic Boon"} and f["level"] <= level]
    for key in character.ability_increases:
        if key not in {str(n) for n in asi_levels}:
            errors.append(f"{key}级没有本次属性提升选择")
    for unlock in asi_levels:
        feat_spec = (getattr(character, "feat_choices", None) or {}).get(str(unlock))
        if isinstance(feat_spec, dict) and feat_spec.get("feat_id"):
            feat_ability = str(feat_spec.get("ability") or "").strip().lower()
            cap = 30 if unlock >= 19 else 20
            if feat_ability in ABILITIES:
                if scores[feat_ability] + 1 > cap:
                    errors.append(f"专长属性提升不能将属性提高到{cap}以上")
                else:
                    scores[feat_ability] += 1
            continue
        choices = character.ability_increases.get(str(unlock), [])
        if len(choices) != 2 or any(choice not in ABILITIES for choice in choices):
            errors.append(f"请完成{unlock}级的两点属性提升")
        for choice in choices[:2]:
            if choice in ABILITIES:
                scores[choice] += 1
                if scores[choice] > 20:
                    errors.append("属性值提升专长不能将属性提高到20以上")
    if name == "Monk" and level == 20:
        scores["dexterity"] += 4
        scores["wisdom"] += 4
    if level >= 3 and not subclass:
        errors.append("请选择当前职业的子职业")
    from species_rules import apply_species_to_character, character_has_any_feat, compute_species_profile, is_species

    constitution = (scores["constitution"] - 10) // 2
    hit_die = int(data["hit_die"])
    # 最终体质调整值适用于每一级，包含升级提升后的追溯生命增长、矮人刚毅(+1/级)与健壮专长(+2/级)。
    hp = max(1, hit_die + constitution) + (level - 1) * max(1, hit_die // 2 + 1 + constitution)
    if subclass and subclass["name"] == "Draconic Sorcery":
        hp += level
    if is_species(character, "Dwarf"):
        hp += level
    if character_has_any_feat(character, "Tough"):
        hp += 2 * level
    spell_data = subclass if subclass and subclass.get("caster_progression") else data
    slots = {str(i + 1): int(n) for i, n in enumerate(spell_data["slots"][level - 1]) if int(n)} if spell_data["slots"] else {}
    metrics = {**data["metrics"][level - 1], **(subclass["metrics"][level - 1] if subclass else {})}
    if data["caster_progression"] == "pact":
        slots = {str(metrics["Slot Level"]): int(metrics["Spell Slots"])}
    max_spell_level = max(map(int, slots), default=0)
    cantrips = int(spell_data["cantrips"][level - 1] or 0)
    prepared = int(spell_data["prepared"][level - 1] or 0)
    # 1级兼容既有职业目录；高等级从成长表派生，不能继续沿用起始数量。
    if level == 1:
        cantrips = int(base.get("starting_cantrips") or 0)
        prepared = int(base.get("starting_prepared_spells") or 0)
        slots = dict(base.get("starting_spell_slots") or {})
        max_spell_level = max(map(int, slots), default=0)
    spell_classes = ["Wizard"] if spell_data.get("caster_progression") == "1/3" else [name]
    if name == "Bard" and level >= 10:
        spell_classes.extend(["Cleric", "Druid", "Wizard"])
    spell_lookup = {}
    for spell_class in spell_classes:
        for spell in rules.library.get_spells_by_class(rules.resolve_spell_library_key(spell_class)):
            spell_lookup[spell["name"]] = spell
    forced_spells, forced_cantrips = [], []
    spell_variants = [block["name"] for block in (subclass or {}).get("additional_spells", []) if block.get("name")]
    variant = character.subclass_spell_variant or (spell_variants[0] if spell_variants else "")
    if character.subclass_spell_variant and character.subclass_spell_variant not in spell_variants:
        errors.append("所选结社法术环境无效")
    bonus_spell_options = {}
    bonus_spell_count = 2 if subclass and subclass["name"] == "College of Lore" and level >= 6 else 0
    if bonus_spell_count:
        for spell_class in ["Cleric", "Druid", "Wizard"]:
            for spell in rules.library.get_spells_by_class(rules.resolve_spell_library_key(spell_class)):
                if int(spell.get("level", 0)) <= 3: bonus_spell_options[spell["name"]] = spell
        normalized_bonus = rules.library.normalize_spell_names(character.bonus_spells)
        if len(normalized_bonus) != 2 or len(set(character.bonus_spells)) != 2 or set(normalized_bonus) - bonus_spell_options.keys():
            errors.append("请选择两个不同且有效的逸闻学院额外法术")
        for selected in normalized_bonus:
            if selected in bonus_spell_options:
                (forced_cantrips if int(bonus_spell_options[selected].get("level", 0)) == 0 else forced_spells).append(selected)
    elif character.bonus_spells:
        errors.append("当前子职业没有这些额外法术选择")
    if level > 1:
        for entry in (data, subclass or {}):
            extra, extra_cantrips = _fixed_spells(entry, level, rules.library, variant)
            forced_spells.extend(extra)
            forced_cantrips.extend(extra_cantrips)
    arcanum_levels = [int(spell_level) for unlock, levels in data.get("arcanum", {}).items() if int(unlock) <= level for spell_level in levels]
    for spell_level in arcanum_levels:
        selected = character.mystic_arcanum.get(str(spell_level), "")
        details = rules.library.get_spell_details(selected) if selected else {}
        if not details or int(details.get("level", 0)) != spell_level or details.get("name") not in spell_lookup:
            errors.append(f"请选择一个{spell_level}环玄奥秘法")
        else:
            forced_spells.append(details["name"])
    if set(character.mystic_arcanum) - {str(x) for x in arcanum_levels}:
        errors.append("玄奥秘法环级超出当前职业等级")
    sp_preview_char = character.model_copy(update={"stats": Stats(**scores)})
    sp_profile = compute_species_profile(sp_preview_char, library=rules.library)
    for sp_c in sp_profile["granted_cantrips"]:
        if sp_c not in forced_cantrips:
            forced_cantrips.append(sp_c)
    for sp_s in sp_profile["granted_spells"]:
        if sp_s not in forced_spells:
            forced_spells.append(sp_s)

    from class_resources import resource_profile
    from resource_rule_text import project_resources
    raw_resources = resource_profile(name, level, scores, character.subclass_id, character.mystic_arcanum)
    projected_resources = project_resources(raw_resources, name, level, character.subclass_id)
    for sp_res_key, sp_res_spec in sp_profile["species_resources"].items():
        projected_resources.setdefault(sp_res_key, dict(sp_res_spec))
    expertise_count = 0
    if level > 1:
        if name == "Bard": expertise_count = 4 if level >= 9 else 2
        elif name == "Rogue": expertise_count = 4 if level >= 6 else 2
        elif name == "Ranger": expertise_count = 3 if level >= 9 else 1
        elif name == "Wizard": expertise_count = 1
    sub_feature_levels = {int(f.get("level") or 0) for f in (subclass["features"] if subclass else [])}
    features = [
        {**feature, "origin": name}
        for feature in data["features"]
        if feature["level"] <= level
        and not (
            subclass
            and int(feature.get("level") or 0) in sub_feature_levels
            and (feature.get("name") == "Subclass Feature" or str(feature.get("name") or "").endswith(" Subclass"))
        )
    ]
    if subclass:
        features += [{**feature, "origin": subclass["name"]} for feature in subclass["features"] if feature["level"] <= level]
    features = enrich_feature_entries(features, rules.library, class_name=name)
    weapon_previews = {}
    preview_actor = character.model_copy(update={"stats": Stats(**scores)})
    for item in get_shop_catalog():
        if item.get("type") == "weapon":
            attack = rules._character_weapon_attack_profile(preview_actor, InventoryItem(name=item["name"], type="weapon"))
            weapon_previews[item["name"]] = attack
            weapon_previews[rules.library.localize_game_terms(item["name"])] = attack
    def spell_summary(spell):
        summary = {
            key: spell[key]
            for key in (
                "name", "nameEN", "level", "school",
                "desc", "description", "higherLevels", "higher_levels",
                "castingTime", "casting_time", "range", "duration",
                "components", "concentration", "ritual",
            )
            if key in spell
        }
        if "description" not in summary and summary.get("desc"):
            summary["description"] = summary["desc"]
        if "higher_levels" not in summary and summary.get("higherLevels"):
            summary["higher_levels"] = summary["higherLevels"]
        if "casting_time" not in summary and summary.get("castingTime"):
            summary["casting_time"] = summary["castingTime"]
        return summary
    spell_ability = spell_data.get("spellcasting_ability") or base.get("spellcasting_ability", "")
    if not spell_ability and subclass:
        spell_ability = next((block["ability"].upper() for block in subclass.get("additional_spells", []) if block.get("ability")), "")
    return {
        "class_name": name, "level": level, "subclass_id": character.subclass_id, "experience_points": LEVEL_XP[level - 1],
        "subclasses": [{"id": s["id"], "name": s["name"], "name_display": SUBCLASS_LABELS.get(s["name"], s["name"])} for s in data["subclasses"]],
        "subclass_name": SUBCLASS_LABELS.get(subclass["name"], subclass["name"]) if subclass else "",
        "ability_increase_levels": asi_levels, "choice_errors": list(dict.fromkeys(errors)),
        "weapon_previews": weapon_previews,
        "stats": scores, "hp_max": hp, "hit_die": hit_die, "proficiency_bonus": 2 + (level - 1) // 4,
        "max_spell_level": max_spell_level, "expertise_count": expertise_count,
        "forced_spells": list(dict.fromkeys(forced_spells)), "forced_cantrips": list(dict.fromkeys(forced_cantrips)),
        "species_preview": sp_profile,
        "spell_variants": spell_variants, "bonus_spell_count": bonus_spell_count, "bonus_spell_options": [spell_summary(spell) for spell in bonus_spell_options.values()],
        "arcanum_levels": arcanum_levels, "features": features, "metrics": metrics,
        "spells": [spell_summary(spell) for spell in spell_lookup.values()],
        "class_config": {"starting_cantrips": cantrips, "starting_prepared_spells": prepared,
                         "starting_spell_slots": slots, "resources": projected_resources,
                         "spellcasting_ability": spell_ability,
                         "spellcasting_mode": base.get("spellcasting_mode", "prepared")},
    }


def apply(rules, character):
    if character.base_stats is None:
        character.base_stats = character.stats.model_copy(deep=True)
    profile = options(rules, character)
    character.stats = Stats(**profile["stats"])
    character.subclass_name = profile["subclass_name"]
    character.class_features = [
        {k: v for k, v in feature.items() if k in {"name", "level", "source", "origin", "name_display"}}
        for feature in profile["features"]
    ]
    character.experience_points = profile["experience_points"]
    character.hp_max = character.hp_current = profile["hp_max"]
    character.hit_die_size = int(profile.get("hit_die") or 8)
    character.hit_dice_remaining = character.level
    character.spells.ability = profile["class_config"]["spellcasting_ability"] or character.spells.ability
    character.spells.cantrips = list(dict.fromkeys([*character.spells.cantrips, *profile["forced_cantrips"]]))
    character.spells.prepared = list(dict.fromkeys([*character.spells.prepared, *profile["forced_spells"]]))
    character.spells.slots = {str(level): SpellSlot(total=int(total), used=0) for level, total in profile["class_config"]["starting_spell_slots"].items()}
    resource_fields = set(ResourcePool.model_fields.keys())
    character.resources = {
        res_name: ResourcePool(**{k: v for k, v in value.items() if k in resource_fields})
        for res_name, value in profile["class_config"]["resources"].items()
    }
    character.class_resource_version = 1
    for skill in character.expertise_skills:
        if character.skill_proficiencies.get(skill, 0): character.skill_proficiencies[skill] = 2
    from species_rules import apply_species_to_character
    apply_species_to_character(
        character,
        library=rules.library,
        preserve_spent_resources=False,
        previous_extra_origin_feat="__builder_init__",
    )
    return profile


def validate(rules, character):
    profile = options(rules, character)
    errors = list(profile["choice_errors"])
    if character.level == 1:
        return errors
    allowed = {spell["name"] for spell in profile["spells"] if int(spell.get("level", 0)) <= profile["max_spell_level"]}
    cantrips = rules.library.normalize_spell_names(character.spells.cantrips)
    prepared = rules.library.normalize_spell_names(character.spells.prepared)
    chosen_cantrips = set(cantrips) - set(profile["forced_cantrips"])
    chosen_prepared = set(prepared) - set(profile["forced_spells"])
    if len(chosen_cantrips) != profile["class_config"]["starting_cantrips"]:
        errors.append("戏法数量不符合所选等级")
    if len(chosen_prepared) != profile["class_config"]["starting_prepared_spells"]:
        errors.append("预备/已知法术数量不符合所选等级")
    if (chosen_cantrips | chosen_prepared) - allowed:
        errors.append("所选法术不属于当前职业法术列表或超出可用环级")
    if len(set(character.expertise_skills)) != profile["expertise_count"] or len(set(character.expertise_skills)) != len(character.expertise_skills):
        errors.append(f"当前等级需要选择{profile['expertise_count']}项不同技能专精")
    sp_granted_skills = set((profile.get("species_preview") or {}).get("granted_skills") or [])
    for skill in character.expertise_skills:
        if not character.skill_proficiencies.get(skill) and skill not in sp_granted_skills: errors.append("只能为已熟练的技能选择专精")
        if character.class_name == "Wizard" and skill not in {"Arcana", "History", "Investigation", "Medicine", "Nature", "Religion"}:
            errors.append("学者专精必须选择学者特性允许的知识技能")
    return errors
