"""物品规则资料与只读效果说明；不执行使用、伤害或治疗结算。

消耗品数值依据本地 5e.tools items.json 的 XPHB pp.222/228 与
XDMG p.288；只保留本项目需要的数值和自行整理的简体中文说明。
"""
from copy import deepcopy
import re

from library import Library
from starter_shop import get_shop_item_by_name


ITEM_EFFECTS = [
    # 临时武器等效规则所用短棒资料；不加入目前只处理整数金币的创建商店。
    {"name": "Club", "aliases": ["短棒", "短棍"], "type": "weapon", "damage_die": "1d4",
     "damage_type": "bludgeoning", "properties": ["Light"]},
    {"name": "Potion of Healing", "aliases": ["治疗药水", "治疗药", "治疗药剂", "治愈药水"],
     "type": "potion", "healing_expression": "2d4+2",
     "effect_description": "附赠动作饮用，或喂给5尺内的另一名生物；饮用者恢复2d4+2生命。"},
    {"name": "Potion of Greater Healing", "aliases": ["高等治疗药水", "强效治疗药水"],
     "type": "potion", "healing_expression": "4d4+4", "effect_description": "饮用后恢复4d4+4生命。"},
    {"name": "Potion of Superior Healing", "aliases": ["超等治疗药水", "超效治疗药水"],
     "type": "potion", "healing_expression": "8d4+8", "effect_description": "饮用后恢复8d4+8生命。"},
    {"name": "Potion of Supreme Healing", "aliases": ["极效治疗药水", "至高治疗药水"],
     "type": "potion", "healing_expression": "10d4+20", "effect_description": "饮用后恢复10d4+20生命。"},
    {"name": "Acid", "aliases": ["强酸", "强酸瓶", "酸液", "酸液瓶"], "type": "consumable",
     "damage_expression": "2d6", "damage_type": "acid",
     "effect_description": "攻击动作中替代一次攻击，投向20尺内可见生物或物体；目标敏捷豁免失败受到2d6强酸伤害。DC为8+使用者敏捷调整值+熟练加值。"},
    {"name": "Alchemist's Fire", "aliases": ["炼金火", "炼金火焰", "炼金火瓶", "炽火胶"], "type": "consumable",
     "damage_expression": "1d4", "damage_type": "fire",
     "effect_description": "攻击动作中替代一次攻击，投向20尺内可见生物或物体；目标敏捷豁免失败受到1d4火焰伤害并开始燃烧（每回合结束受1d4火焰伤害，动作倒地扑灭）。DC为8+使用者敏捷调整值+熟练加值。"},
    {"name": "Oil Flask", "aliases": ["燃油", "燃油瓶", "火油", "灯油", "Oil"], "type": "consumable",
     "effect_description": "攻击动作中替代一次攻击投向20尺内生物或物体：目标敏捷豁免（DC为8+使用者敏捷调整值+熟练加值）失败则沾满燃油（1分钟后干涸；干涸前受火焰伤害时额外受5点火焰伤害，每回合至多一次）。也可利用动作泼洒5尺地面，点燃后燃烧2轮（进入或回合结束于其内受5点火焰伤害，每回合一次）；或供油灯/提灯照明6小时。"},
    {"name": "Tinderbox", "aliases": ["火绒盒", "打火匣"], "type": "gear",
     "effect_description": "附赠动作点燃蜡烛、火把、油灯、提灯或其他备有暴露燃料的物件；点燃无现成引火物的普通生火耗时1分钟。"},
    {"name": "Bullseye Lantern", "aliases": ["牛眼提灯"], "type": "gear",
     "effect_description": "使用燃油照明（每瓶燃6小时），向前投射60尺锥状明亮光照与额外60尺微光光照；以火绒盒点燃消耗附赠动作。"},
    {"name": "Hooded Lantern", "aliases": ["附盖提灯", "遮光提灯"], "type": "gear",
     "effect_description": "使用燃油照明（每瓶燃6小时），提供半径30尺明亮光照与额外30尺微光光照；可以附赠动作放下遮光罩将光照收束为5尺微光。"},
    {"name": "Lamp", "aliases": ["油灯"], "type": "gear",
     "effect_description": "使用燃油照明（每瓶燃6小时），提供半径15尺明亮光照与额外30尺微光光照；以火绒盒点燃消耗附赠动作。"},
    {"name": "Torch", "aliases": ["火把"], "type": "gear",
     "effect_description": "燃烧1小时提供半径20尺明亮光照与额外20尺微光光照（火绒盒附赠动作点燃）；作简易近战武器命中造成1点火焰伤害。"},
    {"name": "Holy Water", "aliases": ["圣水", "圣水瓶"], "type": "consumable",
     "damage_expression": "2d8", "damage_type": "radiant",
     "effect_description": "攻击动作中替代一次攻击投向20尺内可见生物：目标敏捷豁免（DC为8+使用者敏捷调整值+熟练加值），若为邪魔或亡灵，豁免失败受2d8光耀伤害。"},
    {"name": "Caltrops", "aliases": ["铁蒺藜"], "type": "consumable",
     "effect_description": "利用动作铺满5尺方格：生物进入该区域须通过DC 15敏捷豁免，失败受1点穿刺伤害且速度降为0直至其本回合结束。"},
    {"name": "Ball Bearings", "aliases": ["滚珠", "金属滚珠"], "type": "consumable",
     "effect_description": "利用动作铺满10尺方格：生物穿过该区域须通过DC 10敏捷豁免，失败陷入倒地（Prone）状态。"},
    {"name": "Healer's Kit", "aliases": ["医疗包", "治疗包"], "type": "gear",
     "effect_description": "含10次使用耗材；利用动作消耗1次可直接稳定5尺内生命值为0的濒死生物，无需进行医药检定。"},
    {"name": "Antitoxin", "aliases": ["抗毒剂"], "type": "consumable",
     "effect_description": "附赠动作饮用，1小时内对抗中毒（Poisoned）状态的豁免检定具有优势。"},
    {"name": "Basic Poison", "aliases": ["基础毒药"], "type": "consumable",
     "damage_expression": "1d4", "damage_type": "poison",
     "effect_description": "附赠动作涂抹1把穿刺/挥砍武器或至多3发弹药（持续1分钟），命中目标时额外造成1d4毒素伤害。"},
    {"name": "Net", "aliases": ["捕网"], "type": "consumable",
     "effect_description": "攻击动作中替代一次攻击投向15尺内体型不超过大型的生物：目标敏捷豁免（DC为8+使用者敏捷调整值+熟练加值）失败则陷入束缚（Restrained）；利用动作通过DC 10力量（运动）检定或对网（AC 10）造成5点挥砍伤害可挣脱毁网。"},
]


BONUS_ACTION_ITEMS = {"antitoxin", "抗毒剂", "basic poison", "基础毒药"}


def item_action_cost(item=None, item_name: str = "") -> str:
    """D&D 2024：饮用或喂服药水、饮用抗毒剂与涂抹基础毒药消耗附赠动作，其余常规物品使用消耗动作。"""
    raw_name = str(getattr(item, "rules_name", "") or getattr(item, "name", "") or item_name or "").strip()
    definition = lookup_item_rules(raw_name) or {}
    item_type = str(definition.get("type") or getattr(item, "type", "") or "").strip().casefold()
    canonical_name = str(definition.get("name") or "").strip().casefold()
    if item_type == "potion" or raw_name.casefold() in BONUS_ACTION_ITEMS or canonical_name in BONUS_ACTION_ITEMS:
        return "bonus_action"
    effect_text = str(definition.get("effect_description") or getattr(item, "effect_description", "") or "").strip()
    if effect_text.startswith("附赠动作"):
        return "bonus_action"
    return "action"


def lookup_item_rules(name):
    key = str(name or "").strip().casefold().replace("’", "'")
    effect_entry = None
    for entry in ITEM_EFFECTS:
        if key in {value.casefold() for value in [entry["name"], *entry["aliases"]]}:
            effect_entry = deepcopy(entry)
            break
    shop = get_shop_item_by_name(name)
    if shop and effect_entry:
        return {**shop, **effect_entry}
    if shop:
        return shop
    return effect_entry


def scroll_spell_name(name):
    """只接受明确卷轴语法，不能把含法术名的普通战利品认成卷轴。"""
    text = str(name or "").strip()
    for pattern in (r"(?:法术)?卷轴[（(：:]\s*(.+?)\s*[）)]?", r"(.+?)(?:法术)?卷轴", r"(?:Spell )?Scroll (?:of |[(:])(.+?)\)?"):
        match = re.fullmatch(pattern, text, flags=re.IGNORECASE)
        if match:
            return match[1].strip("（）():： ")
    return ""


def enrich_effect_fields(item, *, library=None, strict=False):
    """返回副本；已知目录纠正缺项，自定义备注和名字保持不变。"""
    result = item.model_copy(deep=True)
    definition = lookup_item_rules(item.rules_name or item.name)
    if strict and item.rules_name and not definition:
        raise ValueError(f"未收录的物品规则名称：{item.rules_name}")
    if definition:
        result.rules_name = definition["name"]
        result.type = definition.get("type", result.type)
        for key in ("damage_expression", "damage_type", "healing_expression", "effect_description"):
            if definition.get(key):
                setattr(result, key, definition[key])
        if definition.get("armor_class_bonus"):
            result.armor_class_bonus = int(definition["armor_class_bonus"])
        result.properties = list(dict.fromkeys([*definition.get("properties", []), *result.properties]))
        if not result.notes:
            result.notes = definition.get("notes", "")
    if item.name.strip().casefold() in {"卷轴", "法术卷轴", "spell scroll"}:
        result.type = "scroll"
    spell_name = item.spell_name or scroll_spell_name(item.name)
    if spell_name:
        result.type = "scroll"
        details = (library or Library()).get_spell_details(spell_name) or {}
        if details:
            result.spell_name = details.get("name") or spell_name
            if result.spell_level is None:
                result.spell_level = int(details.get("level") or 0)
            if strict and result.spell_level < int(details.get("level") or 0):
                raise ValueError("卷轴环级不能低于其法术基础环级")
    return result, definition or {}


def effect_display(item, *, library=None):
    """保留骰点的上下文（每发、每回合等），不把第一个骰式当总伤害。"""
    description = item.effect_description
    summary = description
    if item.type == "scroll":
        details = (library or Library()).get_spell_details(item.spell_name) or {}
        if not details:
            return {"effect_summary": description or "卷轴法术资料未完整记录", "effect_description": description}
        body = str(details.get("desc") or details.get("description") or "")
        higher = str(details.get("higherLevels") or details.get("higher_levels") or "")
        base_level = int(details.get("level") or 0)
        prefix = "基础法术效果" if item.spell_level != base_level else "法术效果"
        # 描述本身包含规则确定的次数、伤害类型、豁免与变量，不猜测卷轴未提供的调整值。
        dice_sentences = [sentence.strip() for sentence in re.split(r"(?<=[。！？\n])", body)
                          if re.search(r"\d+d\d+", sentence, re.IGNORECASE)]
        summary = f"{prefix}：" + ("".join(dice_sentences) if dice_sentences else body)
        if item.spell_level != base_level:
            summary += " 升环效果见说明。"
        description = "\n\n".join(part for part in (
            description, f"{base_level}环基础法术：{body}", f"升环施法：{higher}" if higher else "",
            "卷轴按法术的施法时间使用；可用职业、豁免DC、攻击加值及高环级施法检定依卷轴规则结算。",
        ) if part)
    elif not summary and item.type in {"weapon", "potion", "consumable", "scroll"} and not (item.damage_expression or item.healing_expression):
        summary = "使用效果未完整记录"
    return {"effect_summary": summary, "effect_description": description}


_TACTICAL_ITEM_EXTRA_TRIGGERS = {
    "Oil Flask": ("燃油", "油瓶", "火油", "灯油"),
    "Bullseye Lantern": ("提灯", "牛眼提灯"),
    "Tinderbox": ("火绒盒", "打火匣", "点燃提灯", "点燃火把"),
    "Potion of Healing": ("治疗药水", "回血药水", "药水"),
}


def match_tactical_items_in_text(text: str, *, limit: int = 4) -> list[dict]:
    """零延迟（<0.2ms）扫描玩家输入中提及的 PHB 2024 战术消耗品与冒险道具，避免进入多步 lookup_rules 翻书循环。"""
    probe = str(text or "").strip()
    if not probe:
        return []
    probe_low = probe.casefold()
    matched: list[dict] = []
    seen_names: set[str] = set()
    for entry in ITEM_EFFECTS:
        ename = str(entry.get("name") or "")
        if not ename or ename == "Club" or ename in seen_names:
            continue
        if not entry.get("effect_description"):
            continue
        candidates = [ename, *(entry.get("aliases") or []), *_TACTICAL_ITEM_EXTRA_TRIGGERS.get(ename, ())]
        if any(len(str(tok).strip()) >= 2 and str(tok).strip().casefold() in probe_low for tok in candidates):
            seen_names.add(ename)
            matched.append(deepcopy(entry))
            if len(matched) >= max(1, int(limit)):
                break
    return matched


def format_item_rule_brief(entry: dict) -> str:
    name_en = str(entry.get("name") or "").strip()
    aliases = entry.get("aliases") or []
    name_zh = str(aliases[0] if aliases else name_en).strip()
    cost = "附赠动作" if item_action_cost(item_name=name_en) == "bonus_action" else "动作"
    desc = str(entry.get("effect_description") or "").strip()
    return f"[PHB24 权威道具规则] {name_zh} ({name_en}) | 耗费={cost} | {desc}"
