"""Lightweight spell library loader shared by rules and HTTP endpoints."""

import json
import os
import re
from typing import Dict, List, Any

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

TERM_TRANSLATIONS = {
    # Classes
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
    # Combat/status/action vocabulary
    "Blinded": "目盲",
    "Charmed": "魅惑",
    "Deafened": "耳聋",
    "Exhaustion": "力竭",
    "Frightened": "恐慌",
    "Grappled": "擒抱",
    "Incapacitated": "失能",
    "Invisible": "隐形",
    "Paralyzed": "麻痹",
    "Petrified": "石化",
    "Poisoned": "中毒",
    "Prone": "倒地",
    "Restrained": "束缚",
    "Stunned": "震慑",
    "Unconscious": "昏迷",
    "Captured": "被俘",
    "Dead": "死亡",
    "Normal": "正常",
    "active": "正常",
    "unconscious": "昏迷",
    "captured": "被俘",
    "dead": "死亡",
    "defeat_state": "败北状态",
    "Action": "动作",
    "Bonus Action": "附赠动作",
    "Reaction": "反应",
    "Concentration": "专注",
    "Advantage": "优势",
    "Disadvantage": "劣势",
    # Species
    "Human": "人类",
    "Elf": "精灵",
    "Dwarf": "矮人",
    "Halfling": "半身人",
    "Aasimar": "阿斯莫",
    "Dragonborn": "龙裔",
    "Gnome": "侏儒",
    "Goliath": "歌利亚",
    "Orc": "兽人",
    "Tiefling": "提夫林",
    # Species traits
    "Resourceful": "机敏",
    "Skilled Adaptation": "多才多艺",
    "Skillful": "技艺天赋",
    "Versatile": "博才多艺",
    "Darkvision": "黑暗视觉",
    "Elven Lineage": "精灵血脉",
    "Fey Ancestry": "妖精血脉",
    "Keen Senses": "感官敏锐",
    "Trance": "出神",
    "Dwarven Resilience": "矮人坚韧",
    "Dwarven Toughness": "矮人强韧",
    "Stonecunning": "石工直觉",
    "Brave": "勇敢",
    "Halfling Nimbleness": "半身人轻巧",
    "Luck": "好运",
    "Naturally Stealthy": "天生善隐",
    "Celestial Resistance": "天界抗性",
    "Healing Hands": "治疗之手",
    "Light Bearer": "光明使者",
    "Celestial Revelation": "天界启示",
    "Draconic Ancestry": "龙族血脉",
    "Breath Weapon": "吐息武器",
    "Damage Resistance": "伤害抗性",
    "Draconic Flight": "龙翼飞行",
    "Gnomish Cunning": "侏儒狡黠",
    "Gnomish Lineage": "侏儒血脉",
    "Giant Ancestry": "巨人血脉",
    "Large Form": "巨化形态",
    "Powerful Build": "强壮体格",
    "Adrenaline Rush": "肾上腺素爆发",
    "Relentless Endurance": "坚韧不屈",
    "Fiendish Legacy": "邪魔遗赠",
    "Otherworldly Presence": "异界风姿",
    # Backgrounds
    "Acolyte": "侍祭",
    "Criminal": "罪犯",
    "Entertainer": "艺人",
    "Farmer": "农夫",
    "Sage": "贤者",
    "Soldier": "士兵",
    "Wayfarer": "浪人",
    "Artisan": "工匠",
    "Charlatan": "骗子",
    "Guard": "守卫",
    "Guide": "向导",
    "Hermit": "隐士",
    "Merchant": "商人",
    "Noble": "贵族",
    "Sailor": "水手",
    "Scribe": "抄写员",
    # Origin feats
    "Magic Initiate (Cleric)": "魔法学徒（牧师）",
    "Magic Initiate (Druid)": "魔法学徒（德鲁伊）",
    "Magic Initiate (Wizard)": "魔法学徒（法师）",
    "Alert": "警觉",
    "Crafter": "工匠",
    "Lucky": "幸运",
    "Musician": "音乐家",
    "Savage Attacker": "狂野攻击手",
    "Skilled": "技艺娴熟",
    "Tough": "坚韧",
    "Healer": "医者",
    "Magic Initiate": "魔法学徒",
    "Tavern Brawler": "酒馆斗殴者",
    # General & Epic Boon feats (D&D 2024)
    "War Caster": "战地施法者",
    "Resilient": "强韧",
    "Great Weapon Master": "巨武器大师",
    "Sharpshooter": "神射手",
    "Dual Wielder": "双持客",
    "Sentinel": "哨兵",
    "Polearm Master": "长柄武器大师",
    "Defensive Duelist": "防御决斗者",
    "Mage Slayer": "巫师杀手",
    "Fey Touched": "妖精触碰",
    "Shadow Touched": "暗影触碰",
    "Telekinetic": "念动高手",
    "Inspiring Leader": "鼓舞领袖",
    "Observant": "明察秋毫",
    "Keen Mind": "敏锐心灵",
    "Actor": "演员",
    "Speedy": "疾行客",
    "Medium Armor Master": "中甲大师",
    "Heavy Armor Master": "重甲大师",
    "Athlete": "运动精英",
    "Charger": "冲锋手",
    "Chef": "大厨",
    "Crossbow Expert": "强弩专家",
    "Crusher": "粉碎者",
    "Durable": "耐性",
    "Elemental Adept": "元素掌控",
    "Fey-Touched": "妖精触碰",
    "Grappler": "擒抱者",
    "Heavily Armored": "重甲运用",
    "Lightly Armored": "轻甲运用",
    "Martial Weapon Training": "军用武器训练",
    "Moderately Armored": "中甲运用",
    "Mounted Combatant": "骑乘战斗",
    "Piercer": "穿刺者",
    "Poisoner": "毒师",
    "Ritual Caster": "仪式施法者",
    "Shadow-Touched": "暗影触碰",
    "Shield Master": "盾牌大师",
    "Skill Expert": "技艺专家",
    "Skulker": "隐伏者",
    "Slasher": "劈砍者",
    "Spell Sniper": "法术射手",
    "Telepathic": "心灵感应",
    "Weapon Master": "武器大师",
    "Boon of Combat Prowess": "战技恩惠",
    "Boon of Dimensional Travel": "次元行者恩惠",
    "Boon of Energy Resistance": "能量抗性恩惠",
    "Boon of Fate": "扭曲命运恩惠",
    "Boon of Fortitude": "坚毅恩惠",
    "Boon of Irresistible Offense": "破军恩惠",
    "Boon of Recovery": "强力恢复恩惠",
    "Boon of Skill": "百巧恩惠",
    "Boon of Speed": "神速恩惠",
    "Boon of Spell Recall": "回法恩惠",
    "Boon of the Night Spirit": "暗夜精魂恩惠",
    "Boon of Truesight": "真知恩惠",
    # Barbarian subclasses
    "Path of the Berserker": "狂战士道途",
    "Path of the Wild Heart": "兽心道途",
    "Path of the World Tree": "世界树道途",
    "Path of the Zealot": "狂热者道途",
    # Class resources
    "Wild Shape": "野性变身",
    "Wild Shape uses": "野性变身次数",
    "Second Wind": "二次呼吸",
    "Second Wind uses": "二次呼吸次数",
    "Lay on Hands": "圣疗之手",
    "Healing pool": "治疗储备",
    "short_rest": "短休",
    "long_rest": "长休",
    # Starter package labels and shared copy
    "Package A": "套装一",
    "Package B": "套装二",
    "Package C": "套装三",
    "Default starter equipment": "默认起始装备",
    # Weapons
    "Battleaxe": "战斧",
    "Blowgun": "吹箭筒",
    "Club": "棍棒",
    "Dagger": "匕首",
    "Dart": "飞镖",
    "Dart Bundle": "飞镖束",
    "Flail": "链枷",
    "Glaive": "长柄刃",
    "Greataxe": "巨斧",
    "Greatsword": "巨剑",
    "Greatclub": "巨棍",
    "Halberd": "斩马刀",
    "Handaxe": "手斧",
    "Heavy Crossbow": "重型十字弓",
    "Hand Crossbow": "手持十字弓",
    "Javelin": "标枪",
    "Lance": "骑枪",
    "Light Crossbow": "轻型十字弓",
    "Light Hammer": "轻锤",
    "Longbow": "长弓",
    "Longsword": "长剑",
    "Mace": "硬头锤",
    "Maul": "大锤",
    "Morningstar": "晨星锤",
    "Net": "投网",
    "Pike": "长枪",
    "Quarterstaff": "长棍",
    "Rapier": "刺剑",
    "Scimitar": "弯刀",
    "Shortbow": "短弓",
    "Shortsword": "短剑",
    "Sickle": "镰刀",
    "Sling": "投石索",
    "Spear": "长矛",
    "Staff": "法杖",
    "Trident": "三叉戟",
    "Warhammer": "战锤",
    "War Pick": "战镐",
    "Whip": "鞭子",
    # Ammunition / travel gear
    "Arrow": "箭矢",
    "Arrows": "箭矢",
    "Bolt": "弩矢",
    "Bolts": "弩矢",
    "Blowgun Needle": "吹矢",
    "Sling Bullet": "投石索弹丸",
    "Quiver": "箭筒",
    "Crossbow Bolt Case": "弩矢匣",
    "Map or Scroll Case": "地图或卷轴匣",
    # Armor
    "Chain Mail": "锁子甲",
    "Chain Shirt": "链甲衫",
    "Breastplate": "胸甲",
    "Half Plate": "半身板甲",
    "Hide Armor": "兽皮甲",
    "Leather Armor": "皮甲",
    "Padded Armor": "软垫甲",
    "Plate Armor": "板甲",
    "Ring Mail": "环甲",
    "Scale Mail": "鳞甲",
    "Shield": "盾牌",
    "Splint Armor": "夹板甲",
    "Studded Leather Armor": "钉皮甲",
    # Packs
    "Burglar's Pack": "盗贼套组",
    "Diplomat's Pack": "外交官套组",
    "Dungeoneer's Pack": "地下城探索套组",
    "Entertainer's Pack": "艺人套组",
    "Explorer's Pack": "探险家套组",
    "Priest's Pack": "祭司套组",
    "Scholar's Pack": "学者套组",
    # Tools
    "Artisan's Tools": "工匠工具",
    "Alchemist's Supplies": "炼金工具",
    "Brewer's Supplies": "酿酒工具",
    "Calligrapher's Supplies": "书法家工具",
    "Carpenter's Tools": "木匠工具",
    "Cartographer's Tools": "制图工具",
    "Cobbler's Tools": "鞋匠工具",
    "Cook's Utensils": "厨师工具",
    "Disguise Kit": "易容工具",
    "Forgery Kit": "文书伪造工具",
    "Glassblower's Tools": "玻璃匠工具",
    "Herbalism Kit": "药草学工具",
    "Jeweler's Tools": "珠宝匠工具",
    "Leatherworker's Tools": "皮匠工具",
    "Mason's Tools": "石匠工具",
    "Navigator's Tools": "领航工具",
    "Painter's Supplies": "画家工具",
    "Poisoner's Kit": "毒药工具",
    "Potter's Tools": "陶工工具",
    "Smith's Tools": "铁匠工具",
    "Thieves' Tools": "盗贼工具",
    "Tinker's Tools": "修补工具",
    "Weaver's Tools": "织布工具",
    "Woodcarver's Tools": "木雕工具",
    "Dragonchess Set": "龙棋赌具",
    "Playing Card Set": "纸牌赌具",
    # Focuses / arcane & druidic items
    "Component Pouch": "施法材料包",
    "Arcane Focus": "奥术法器",
    "Arcane Focus (Crystal)": "奥术法器（水晶）",
    "Arcane Focus (Orb)": "奥术法器（宝珠）",
    "Arcane Focus (Quarterstaff)": "奥术法器（长棍）",
    "Arcane Focus (Rod)": "奥术法器（魔杖）",
    "Arcane Focus (Staff)": "奥术法器（法杖）",
    "Arcane Focus (Wand)": "奥术法器（权杖）",
    "Druidic Focus": "德鲁伊法器",
    "Druidic Focus (Sprig of Mistletoe)": "德鲁伊法器（槲寄生枝）",
    "Druidic Focus (Totem)": "德鲁伊法器（图腾）",
    "Druidic Focus (Wooden Staff)": "德鲁伊法器（木杖）",
    "Druidic Focus (Yew Wand)": "德鲁伊法器（紫杉魔杖）",
    "Holy Symbol": "圣徽",
    "Holy Symbol (Amulet)": "圣徽（护符）",
    "Holy Symbol (Emblem)": "圣徽（徽记）",
    "Holy Symbol (Reliquary)": "圣徽（圣匣）",
    "Amulet": "护符",
    "Emblem": "徽记",
    "Reliquary": "圣匣",
    "Sprig of Mistletoe": "槲寄生枝",
    "Totem": "图腾",
    "Wooden Staff": "木杖",
    "Yew Wand": "紫杉魔杖",
    "Crystal": "水晶",
    "Orb": "宝珠",
    # Instruments
    "Musical Instrument": "乐器",
    "Bagpipes": "风笛",
    "Drum": "鼓",
    "Dulcimer": "扬琴",
    "Flute": "横笛",
    "Horn": "号角",
    "Lute": "琉特琴",
    "Lyre": "竖琴",
    "Pan Flute": "排笛",
    "Shawm": "肖姆管",
    "Viol": "维奥尔琴",
    # Weapon properties
    "Finesse": "灵巧",
    "Heavy": "重型",
    "Light": "轻型",
    "Loading": "装填",
    "Ranged": "远程",
    "Reach": "长刃",
    "Special": "特殊",
    "Thrown": "投掷",
    "Two-Handed": "双手",
    "Versatile": "多用",
    "Ammunition": "弹药",
    # Choice group labels
    "Tool or Instrument": "工具或乐器",
    # Choice group descriptions
    "Choose one musical instrument for this starter package.": "从这个起始套装中选择一件乐器。",
    "Choose the form of your holy symbol.": "选择圣徽的形态。",
    "Choose a druidic focus for this starter package.": "为这个起始套装选择一件德鲁伊法器。",
    "Choose one artisan's tool set or musical instrument for this starter package.": "为这个起始套装选择一套工匠工具或一件乐器。",
    "20 arrows per purchase.": "每次购买包含20支箭矢。",
    "Can double as a focus when the class rules permit.": "若职业规则允许，也可兼作法器。",
    # Starter package description presets
    "Greataxe, 4 Handaxes, an Explorer's Pack, and 15 gp.": "巨斧、4把手斧、探险家套组和15金币。",
    "Chain Shirt, Shield, Mace, a Holy Symbol, a Priest's Pack, and 7 gp.": "链甲衫、盾牌、硬头锤、一枚圣徽、祭司套组和7金币。",
    "Leather Armor, 2 Daggers, a chosen Musical Instrument, an Entertainer's Pack, and 19 gp.": "皮甲、2把匕首、一件所选乐器、艺人套组和19金币。",
    "Leather Armor, Shield, Sickle, a Druidic Focus (Quarterstaff), an Explorer's Pack, Herbalism Kit, and 9 gp.": "皮甲、盾牌、镰刀、一件德鲁伊法器（长棍）、探险家套组、药草学工具和9金币。",
    "Chain Mail, Greatsword, Flail, 8 Javelins, a Dungeoneer's Pack, and 4 gp.": "锁子甲、巨剑、链枷、8支标枪、地下城探索套组和4金币。",
    "Studded Leather Armor, Scimitar, Shortsword, Longbow, 20 Arrows, a Quiver, a Dungeoneer's Pack, and 11 gp.": "钉皮甲、弯刀、短剑、长弓、20支箭矢、箭筒、地下城探索套组和11金币。",
    "Spear, 5 Daggers, a chosen Artisan's Tools or Musical Instrument, an Explorer's Pack, and 11 gp.": "长矛、5把匕首、一套所选工匠工具或乐器、探险家套组和11金币。",
    "Chain Mail, Shield, Longsword, 6 Javelins, a Holy Symbol, a Priest's Pack, and 9 gp.": "锁子甲、盾牌、长剑、6支标枪、一枚圣徽、祭司套组和9金币。",
    "Studded Leather Armor, Scimitar, Shortsword, Longbow, 20 Arrows, a Quiver, a Druidic Focus, an Explorer's Pack, and 7 gp.": "钉皮甲、弯刀、短剑、长弓、20支箭矢、箭筒、一件德鲁伊法器、探险家套组和7金币。",
    "Leather Armor, 2 Daggers, Shortsword, Shortbow, 20 Arrows, a Quiver, Thieves' Tools, a Burglar's Pack, and 8 gp.": "皮甲、2把匕首、短剑、短弓、20支箭矢、箭筒、盗贼工具、盗贼套组和8金币。",
    "Spear, 2 Daggers, an Arcane Focus (Crystal), a Dungeoneer's Pack, and 28 gp.": "长矛、2把匕首、一件奥术法器（水晶）、地下城探索套组和28金币。",
    "Leather Armor, Sickle, 2 Daggers, an Arcane Focus (Orb), a Book of occult lore, a Scholar's Pack, and 15 gp.": "皮甲、镰刀、2把匕首、一件奥术法器（宝珠）、一本奥术典籍、学者套组和15金币。",
    "2 Daggers, an Arcane Focus (Quarterstaff), Robes, a Spellbook, a Scholar's Pack, and 5 gp.": "2把匕首、一件奥术法器（长棍）、法袍、一本法术书、学者套组和5金币。",
    "Start with 50 gp instead of the default package.": "不选择默认套装，改为带着50金币开始。",
    "Start with 55 gp instead of the default package.": "不选择默认套装，改为带着55金币开始。",
    "Start with 75 gp instead of the default package.": "不选择默认套装，改为带着75金币开始。",
    "Start with 90 gp instead of the default package.": "不选择默认套装，改为带着90金币开始。",
    "Start with 100 gp instead of the default package.": "不选择默认套装，改为带着100金币开始。",
    "Start with 110 gp instead of the default package.": "不选择默认套装，改为带着110金币开始。",
    "Start with 150 gp instead of the default package.": "不选择默认套装，改为带着150金币开始。",
    "Start with 155 gp instead of a starter loadout.": "不选择起始装备，改为带着155金币开始。",
    # Weapon mastery properties
    "Cleave": "横扫",
    "Graze": "擦掠",
    "Nick": "迅击",
    "Push": "推离",
    "Sap": "削弱",
    "Slow": "缓速",
    "Topple": "失衡",
    "Vex": "侵扰",
    # Miscellaneous gear & consumables
    "Book (Occult Lore)": "典籍（奥术卷宗）",
    "Book": "参考书籍",
    "Robes": "法袍",
    "Spellbook": "法术书",
    "Traveler's Clothes": "旅行服装",
    "Fine Clothes": "高档服装",
    "Costume": "戏服",
    "Backpack": "背包",
    "Bedroll": "铺盖",
    "Blanket": "毯子",
    "Tent": "双人帐篷",
    "Rope": "麻绳（50尺）",
    "Chain": "铁链（10尺）",
    "Crowbar": "撬棍",
    "Grappling Hook": "抓钩",
    "Climber's Kit": "攀爬工具包",
    "Iron Spikes": "铁钉（10枚）",
    "Caltrops": "铁蒺藜（20枚）",
    "Ball Bearings": "滚珠（1000颗）",
    "Hunting Trap": "捕猎夹",
    "Manacles": "镣铐",
    "Lock": "铁锁",
    "Lamp": "油灯",
    "Hooded Lantern": "附盖提灯",
    "Bullseye Lantern": "牛眼提灯",
    "Torch": "火把",
    "Oil Flask": "燃油瓶",
    "Candle": "蜡烛",
    "Tinderbox": "火绒盒",
    "Rations": "旅行口粮",
    "Waterskin": "水袋",
    "Healer's Kit": "医疗包",
    "Steel Mirror": "钢镜",
    "Bell": "铃铛",
    "Block and Tackle": "滑轮组",
    "Portable Ram": "便携式攻城锤",
    "Shovel": "铲子",
    "Chest": "木箱",
    "Map": "区域地图",
    "Ink": "墨水",
    "Ink Pen": "墨水笔",
    "Ink and Pen": "墨水与墨水笔",
    "Paper": "纸张",
    "Parchment": "羊皮纸",
    "Perfume": "香水",
    "Magnifying Glass": "放大镜",
    "Potion of Healing": "治疗药水",
    "Antitoxin": "抗毒剂",
    "Acid": "强酸瓶",
    "Alchemist's Fire": "炽火胶",
    "Holy Water": "圣水",
    "Basic Poison": "基础毒药",
    # Item type labels
    "armor": "护甲",
    "shield": "盾牌",
    "ammo": "弹药",
    "ammunition": "弹药",
    "book": "典籍",
    "clothing": "服饰",
    "consumable": "消耗品",
    "evidence": "证物",
    "clue": "线索",
    "quest": "任务物品",
    "quest_item": "任务物品",
    "key": "钥匙",
    "document": "文书",
    "note": "字条",
    "letter": "信件",
    "treasure": "财宝",
    "trinket": "饰品",
    "wondrous": "奇物",
    "wondrous_item": "奇物",
    "magic": "魔法物品",
    "magic_item": "魔法物品",
    "kit": "工具包",
    "container": "容器",
    "rations": "口粮",
    "focus": "法器",
    "gear": "装备",
    "currency": "货币",
    "misc": "杂项",
    "pack": "套组",
    "potion": "药水",
    "scroll": "卷轴",
    "tool": "工具",
    "weapon": "武器",
    # Damage types
    "bludgeoning": "钝击",
    "piercing": "穿刺",
    "slashing": "挥砍",
    "fire": "火焰",
    "cold": "寒冷",
    "lightning": "闪电",
    "thunder": "雷鸣",
    "acid": "强酸",
    "poison": "毒素",
    "necrotic": "黯蚀",
    "radiant": "光耀",
    "force": "力场",
    "psychic": "心灵",
    # Spell schools
    "Abjuration": "防护",
    "Conjuration": "咒法",
    "Divination": "预言",
    "Enchantment": "惑控",
    "Evocation": "塑能",
    "Illusion": "幻术",
    "Necromancy": "死灵",
    "Transmutation": "变化",
    # Abilities
    "strength": "力量",
    "dexterity": "敏捷",
    "constitution": "体质",
    "intelligence": "智力",
    "wisdom": "感知",
    "charisma": "魅力",
    "Strength": "力量",
    "Dexterity": "敏捷",
    "Constitution": "体质",
    "Intelligence": "智力",
    "Wisdom": "感知",
    "Charisma": "魅力",
    # Skills
    "Acrobatics": "杂技",
    "Animal Handling": "驯兽",
    "Arcana": "奥秘",
    "Athletics": "运动",
    "Deception": "欺瞒",
    "History": "历史",
    "Insight": "洞悉",
    "Intimidation": "威吓",
    "Investigation": "调查",
    "Medicine": "医药",
    "Nature": "自然",
    "Perception": "察觉",
    "Performance": "表演",
    "Persuasion": "游说",
    "Religion": "宗教",
    "Sleight of Hand": "巧手",
    "Stealth": "隐匿",
    "Survival": "求生",
}

class Library:
    _instance = None

    def __new__(cls):
        # Keep the spell database in memory once per process.
        if cls._instance is None:
            instance = super(Library, cls).__new__(cls)
            instance.spells = {}
            instance._localized_aliases = None
            instance._localized_alias_lookup = None
            instance._load_data()
            cls._instance = instance
        return cls._instance

    def _load_data(self):
        # 单一资料源避免本地旧表静默覆盖中文、别名或规则说明；迁移只在离线工具执行。
        catalog_path = os.path.join(DATA_DIR, "spell_catalog_2024.json")
        with open(catalog_path, "r", encoding="utf-8") as handle:
            database = json.load(handle)["SPELL_DATABASE"]
        if not isinstance(database, dict) or not all(isinstance(rows, list) for rows in database.values()):
            raise ValueError("Invalid spell catalog: SPELL_DATABASE must contain class lists")
        self.spells = database
        self._localized_aliases = None
        self._localized_alias_lookup = None
        self._unique_spell_index = None

    def _ensure_unique_spell_index(self) -> List[tuple[str, Dict[str, Any]]]:
        if self._unique_spell_index is not None:
            return self._unique_spell_index
        by_name: Dict[str, Dict[str, Any]] = {}
        terms: List[tuple[str, Dict[str, Any]]] = []
        for class_spells in self.spells.values():
            for spell in class_spells:
                zh_name = str(spell.get("name") or "").strip()
                if not zh_name or zh_name in by_name:
                    continue
                by_name[zh_name] = spell
                if len(zh_name) >= 2:
                    terms.append((zh_name, spell))
                en_name = str(spell.get("nameEN") or "").strip()
                if len(en_name) >= 4:
                    terms.append((en_name, spell))
        terms.sort(key=lambda item: (-len(item[0]), item[0]))
        self._unique_spell_index = terms
        return terms

    def match_spells_in_text(self, text: str, *, limit: int = 3) -> List[Dict[str, Any]]:
        raw = str(text or "").strip()
        if not raw or limit <= 0:
            return []
        raw_fold = raw.casefold()
        matched: List[Dict[str, Any]] = []
        seen_names: set[str] = set()
        for term, spell in self._ensure_unique_spell_index():
            zh_name = str(spell.get("name") or "")
            if zh_name in seen_names:
                continue
            if any("\u4e00" <= ch <= "\u9fff" for ch in term):
                hit = term in raw
            else:
                hit = bool(re.search(rf"\b{re.escape(term.casefold())}\b", raw_fold))
            if hit:
                seen_names.add(zh_name)
                matched.append(spell)
                if len(matched) >= limit:
                    break
        return matched

    @staticmethod
    def format_spell_brief(spell: Dict[str, Any]) -> str:
        name = str(spell.get("name") or "").strip()
        name_en = str(spell.get("nameEN") or "").strip()
        level = int(spell.get("level") or 0)
        lvl_label = "0环戏法" if level == 0 else f"{level}环"
        school = str(spell.get("school") or "").strip()
        cast_time = str(spell.get("castingTime") or spell.get("casting_time") or "动作").strip()
        spell_range = str(spell.get("range") or "").strip()
        comps = spell.get("components")
        if isinstance(comps, dict):
            comp_parts = [k.upper() for k in ("v", "s", "m") if comps.get(k)]
            if comps.get("material"):
                comp_parts.append(f"材料({comps['material']})")
            comp_str = "、".join(comp_parts)
        else:
            comp_str = str(comps or "").strip()
        conc = "专注" if spell.get("concentration") else "非专注"
        ritual = "、可仪式" if spell.get("ritual") else ""
        desc = " ".join(str(spell.get("desc") or spell.get("description") or "").split())[:360]
        en_part = f" ({name_en})" if name_en else ""
        return (
            f"[PHB24 权威法术] {name}{en_part} | {lvl_label} {school} | "
            f"施法时间: {cast_time} | 距离: {spell_range} | 成分: {comp_str} | {conc}{ritual} | 条文: {desc}"
        )

    def get_spells_by_class(self, class_name: str) -> List[Dict[str, Any]]:
        return self.spells.get(class_name, [])

    def get_all_classes(self) -> List[str]:
        return list(self.spells.keys())

    def get_spell_details(self, spell_name: str) -> Dict[str, Any]:
        # Search across all class buckets because the same spell can appear in several lists.
        normalized = str(spell_name or "").strip()
        normalized_fold = normalized.casefold()
        for class_spells in self.spells.values():
            for spell in class_spells:
                name = str(spell.get("name") or "").strip()
                name_en = str(spell.get("nameEN") or "").strip()
                aliases = {str(value).strip().casefold() for value in spell.get("aliases", [])}
                if name == normalized or name_en.casefold() == normalized_fold or normalized_fold in aliases:
                    return spell
        return {}

    def normalize_spell_name(self, spell_name: str) -> str:
        details = self.get_spell_details(spell_name)
        return str(details.get("name") or spell_name).strip()

    def normalize_spell_names(self, spell_names: List[str]) -> List[str]:
        normalized: List[str] = []
        seen = set()
        for spell_name in spell_names or []:
            canonical = self.normalize_spell_name(str(spell_name or "").strip())
            if not canonical or canonical in seen:
                continue
            seen.add(canonical)
            normalized.append(canonical)
        return normalized

    @staticmethod
    def _replace_alias(text: str, english: str, chinese: str) -> str:
        if not english or not chinese or english == chinese:
            return text

        escaped_en = re.escape(english)
        escaped_zh = re.escape(chinese)
        text = re.sub(
            rf"{escaped_zh}\s*[（(]\s*{escaped_en}\s*[）)]",
            chinese,
            text,
        )
        text = re.sub(
            rf"{escaped_zh}\s*[|｜/]\s*{escaped_en}",
            chinese,
            text,
        )
        return re.sub(
            rf"(?<![A-Za-z0-9]){escaped_en}(?![A-Za-z0-9])",
            chinese,
            text,
        )

    @staticmethod
    def _strip_duplicate_chinese_aliases(text: str) -> str:
        return re.sub(
            r"([\u4e00-\u9fff][\u4e00-\u9fff·]{1,30})\s*[（(]\s*\1\s*[）)]",
            r"\1",
            text,
        )

    def _get_localized_aliases(self):
        if self._localized_aliases is not None:
            return self._localized_aliases

        aliases: Dict[str, str] = {}
        for class_spells in self.spells.values():
            for spell in class_spells:
                english = str(spell.get("nameEN") or "").strip()
                chinese = str(spell.get("name") or "").strip()
                if english and chinese and english != chinese:
                    aliases[english] = chinese
                for old_name in spell.get("aliases", []):
                    if old_name != chinese:
                        aliases[str(old_name)] = chinese
        aliases.update(TERM_TRANSLATIONS)
        from class_resources import LABELS
        for name, label in LABELS.items():
            aliases.setdefault(name, label)
        try:
            from level_creation import (
                FEATURE_LABELS,
                SPELL_VARIANT_LABELS,
                SUBCLASS_LABELS,
                _corpus_feature_catalog,
            )
            corpus = _corpus_feature_catalog()
            for en_title, entry in (corpus.get("en_titles") or {}).items():
                if en_title and entry:
                    aliases.setdefault(en_title, entry)
            aliases.update(SUBCLASS_LABELS)
            aliases.update(SPELL_VARIANT_LABELS)
            aliases.update(FEATURE_LABELS)
        except Exception:
            pass
        self._localized_alias_lookup = aliases
        self._localized_alias_fold_lookup = {
            re.sub(r"\s+", " ", str(k).replace("’", "'")).strip().casefold(): v
            for k, v in aliases.items()
            if k and v
        }
        self._localized_aliases = sorted(aliases.items(), key=lambda item: len(item[0]), reverse=True)
        return self._localized_aliases

    def localize_game_terms(self, text: str) -> str:
        """Convert player-facing English D&D aliases to canonical Simplified Chinese."""
        localized = str(text or "")
        if not localized:
            return localized

        aliases = self._get_localized_aliases()
        exact_display = self._localized_alias_lookup.get(localized) if self._localized_alias_lookup else None
        if exact_display:
            return exact_display
        fold_key = re.sub(r"\s+", " ", localized.replace("’", "'")).strip().casefold()
        fold_display = getattr(self, "_localized_alias_fold_lookup", {}).get(fold_key)
        if fold_display:
            return fold_display

        if re.search(r"[\u4e00-\u9fff]", localized):
            localized = strip_bilingual_english(localized)

        for english, chinese in aliases:
            if english not in localized and chinese not in localized:
                continue
            localized = self._replace_alias(localized, english, chinese)
        if re.search(r"[\u4e00-\u9fff]", localized):
            localized = strip_bilingual_english(localized)
        return self._strip_duplicate_chinese_aliases(localized)

    def localize_rag_snippet(self, snippet: Dict[str, Any]) -> Dict[str, Any]:
        """Localize snippet display fields while preserving metadata used for citations."""
        localized = dict(snippet or {})
        for field in ("heading", "content"):
            if field in localized:
                localized[field] = self.localize_game_terms(str(localized.get(field) or ""))
        return localized

    def localize_rag_snippets(self, snippets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [self.localize_rag_snippet(snippet) for snippet in snippets or []]


_PRESERVED_TABLETOP_TOKENS = frozenset(
    {
        "AC", "DC", "HP", "GP", "SP", "CP", "EP", "PP", "XP", "CR", "PB",
        "LV", "DM", "NPC", "STR", "DEX", "CON", "INT", "WIS", "CHA",
        "AI", "API", "CLI", "UI", "ID", "URL", "HTTP", "JSON",
    }
)
_DICE_TOKEN_RE = re.compile(r"^\d*[dD]\d+$")
_BILINGUAL_SUFFIX_RE = re.compile(
    r"([\u4e00-\u9fff])"
    r"(\*{2,4})?"
    r"([ \t]*(?:\r?\n[ \t]*)?)"
    r"([A-Za-z][A-Za-z0-9'’/\-]*(?:\+)?(?:(?:[ \t]+|\r?\n[ \t]*)(?:[A-Za-z][A-Za-z0-9'’/\-]*|\d+\+?))*)"
)
_PARENTHETICAL_BILINGUAL_RE = re.compile(
    r"([\u4e00-\u9fff])[ \t]*[（(][ \t]*"
    r"([A-Za-z][A-Za-z0-9'’/\-]*(?:[ \t]+[A-Za-z0-9'’/\-+]+)*)"
    r"[ \t]*[）)]"
)


def _is_preserved_tabletop_span(span: str) -> bool:
    clean = re.sub(r"\s+", " ", str(span or "")).strip()
    if not clean:
        return True
    if " " not in clean:
        if len(clean) <= 1:
            return True
        if _DICE_TOKEN_RE.match(clean):
            return True
        if clean.upper() in _PRESERVED_TABLETOP_TOKENS:
            return True
    return False


def strip_bilingual_english(text: str) -> str:
    """清理中文规则语料中紧随中文词条附带的英文原名批注（如 `至圣斩Divine Smite`、`**1级:圣疗 Lay on Hands**`），保留骰式与规则缩写。"""
    raw = str(text or "")
    if not raw or not re.search(r"[\u4e00-\u9fff]", raw):
        return raw

    def _replace_paren(match: re.Match) -> str:
        cjk_char, eng = match.group(1), match.group(2)
        if _is_preserved_tabletop_span(eng):
            return match.group(0)
        return cjk_char

    cleaned = _PARENTHETICAL_BILINGUAL_RE.sub(_replace_paren, raw)

    def _replace_inline(match: re.Match) -> str:
        cjk_char, stars, _sep, eng = match.group(1), (match.group(2) or ""), match.group(3), match.group(4)
        if _is_preserved_tabletop_span(eng):
            return match.group(0)
        # 若原本是 `**施法法器****Spellcasting Focus。**`，去掉中间桥接的 `****` 保持外层粗体闭合
        if stars == "****":
            return cjk_char
        return cjk_char + stars

    cleaned = _BILINGUAL_SUFFIX_RE.sub(_replace_inline, cleaned)
    # 清理因跨行英文批注被剥离后遗留在星号或中文标点前的多余断行
    cleaned = re.sub(r"[ \t]*\r?\n[ \t]*(\*+(?=[。，、；：！？）》」』\s]|$)|[。，、；：！？）》」』])", r"\1", cleaned)
    return cleaned

