import {
  SKILL_LABELS,
  STAT_LABELS,
  formatSigned,
  localizeBackgroundName,
  localizeClassName,
  localizeOriginFeat,
  localizeSkill,
  localizeSpeciesName,
  localizeStat,
  normalizeLookupKey,
} from "./dndLabels.js";

export const ALL_SKILL_KEYS = [
  "athletics",
  "acrobatics",
  "sleight_of_hand",
  "stealth",
  "arcana",
  "history",
  "investigation",
  "nature",
  "religion",
  "animal_handling",
  "insight",
  "medicine",
  "perception",
  "survival",
  "deception",
  "intimidation",
  "performance",
  "persuasion",
];

export const SKILL_GLOSSARY = {
  acrobatics: {
    key: "acrobatics",
    label: "杂技",
    aliases: ["特技", "acrobatics"],
    ability: "dexterity",
    actionHint: "属性检定 / 挣脱束缚",
    description:
      "衡量你在复杂险境中维持平衡与灵巧身手的能力。\n\n- **常见检定**：在湿滑冰面、摇晃绳桥或狭窄横梁上稳住身形；翻滚越过障碍、从绳索或链条束缚中挣脱，以及配合抓钩攀援。\n- **熟练收益**：检定时将你的熟练加值加入敏捷调整值；拥有**专精**时熟练加值翻倍。",
  },
  animal_handling: {
    key: "animal_handling",
    label: "驯兽",
    aliases: ["animal handling", "animal_handling"],
    ability: "wisdom",
    actionHint: "影响动作",
    description:
      "衡量你安抚、引导或揣摩野兽与坐骑意图的能力。\n\n- **常见检定**：让受惊的坐骑镇定下来、劝诱野兽或怪兽放下戒心（影响动作）、在险恶战况下驾驭骑乘生物完成高难动作。",
  },
  arcana: {
    key: "arcana",
    label: "奥秘",
    aliases: ["arcana"],
    ability: "intelligence",
    actionHint: "研究动作",
    description:
      "衡量你对法术、魔法物品、魔能符文、奥术学派与多元宇宙位面的学识。\n\n- **常见检定**：辨认正在生效的法术或法阵、回忆异界位面法则，以及识别**异怪、构装体、元素生物、妖精与怪异生物**的特性与弱点（研究动作）。",
  },
  athletics: {
    key: "athletics",
    label: "运动",
    aliases: ["athletics"],
    ability: "strength",
    actionHint: "攀爬 / 游泳 / 跳跃 / 挣脱",
    description:
      "衡量你在攀爬、远跳、游泳与角力爆发上的体魄训练。\n\n- **常见检定**：攀登陡峭悬崖或湿滑城墙、在激流暗涌中奋力游动、越过超出常规跨度的深渊，或挣脱捕网、捕猎夹与锁链束缚。",
  },
  deception: {
    key: "deception",
    label: "欺瞒",
    aliases: ["deception"],
    ability: "charisma",
    actionHint: "影响动作",
    description:
      "衡量你借由言语、神态或乔装掩盖真相、编造可信假象的能力。\n\n- **常见检定**：面不改色地圆谎、假冒守卫或贵族混过盘查、误导敌人判断，或在谈判中隐瞒真实动机（影响动作）。",
  },
  history: {
    key: "history",
    label: "历史",
    aliases: ["history"],
    ability: "intelligence",
    actionHint: "研究动作",
    description:
      "衡量你对往昔历史事件、古老王朝、传奇人物、战争始末与文明传统的学识。\n\n- **常见检定**：考证遗迹纹章与古碑年代、回忆地方氏族礼俗，以及了解**巨人与人型生物**的部族背景（研究动作）。",
  },
  insight: {
    key: "insight",
    label: "洞悉",
    aliases: ["insight"],
    ability: "wisdom",
    actionHint: "搜索动作",
    description:
      "衡量你通过微表情、语气变化与举止破绽揣度他人真实情绪与意图的能力。\n\n- **常见检定**：察觉交谈对象是否在隐瞒或撒谎、判断陌生人怀有善意还是敌意、预判对方的心理动向（搜索动作）。",
  },
  intimidation: {
    key: "intimidation",
    label: "威吓",
    aliases: ["intimidation"],
    ability: "charisma",
    actionHint: "影响动作",
    description:
      "衡量你以凌厉气势、公开威胁或武力震慑迫使他人屈服退让的能力。\n\n- **常见检定**：逼问俘虏吐露情报、喝退动摇的喽啰或强盗、在交涉僵局中施压震慑对手（影响动作；展示蛮力时主持人也可允许改用力量检定）。",
  },
  investigation: {
    key: "investigation",
    label: "调查",
    aliases: ["investigation"],
    ability: "intelligence",
    actionHint: "研究动作",
    description:
      "衡量你抽丝剥茧搜寻隐秘线索、破译密文与推演机关运作原理的能力。\n\n- **常见检定**：从卷宗典籍中检索晦涩信息、看穿幻象破绽、推断暗门或陷阱结构、根据现场痕迹还原事发经过（研究动作）。",
  },
  medicine: {
    key: "medicine",
    label: "医药",
    aliases: ["医疗", "medicine"],
    ability: "wisdom",
    actionHint: "搜索动作 / 稳定伤势",
    description:
      "衡量你诊断伤病、辨明死因以及在危急时刻救治濒死同伴的能力。\n\n- **常见检定**：通过难度10的感知（医药）检定稳定生命值为0的濒死生物伤势、诊断毒素或疫病症状、检验尸体的致命伤与死亡时间（搜索动作）。",
  },
  nature: {
    key: "nature",
    label: "自然",
    aliases: ["nature"],
    ability: "intelligence",
    actionHint: "研究动作",
    description:
      "衡量你对自然地貌、草木毒株、气候征兆与荒野生态的学识。\n\n- **常见检定**：辨别可食用或有毒浆果草药、预判暴风雪等天气异变，以及回忆**野兽、龙类、软泥怪与植物生物**的习性（研究动作）。",
  },
  perception: {
    key: "perception",
    label: "察觉",
    aliases: ["perception"],
    ability: "wisdom",
    actionHint: "搜索动作 / 被动察觉",
    description:
      "衡量你综合视觉、听觉、嗅觉敏锐捕捉周围细微动静与潜藏危险的能力。\n\n- **常见检定**：隔门听见轻声密谈、发现躲藏在暗处的伏兵（对抗其隐匿检定总值）、留意墙砖缝隙与远处火光（搜索动作）。",
  },
  performance: {
    key: "performance",
    label: "表演",
    aliases: ["performance"],
    ability: "charisma",
    actionHint: "影响动作",
    description:
      "衡量你通过音乐、歌咏、戏剧、讲故事或舞蹈打动并取悦观众的能力。\n\n- **常见检定**：在酒馆或宴会厅献艺博取喝彩与赏金、吸引守卫注意力掩护队友，或以艺术感染力取悦目标（影响动作）。",
  },
  persuasion: {
    key: "persuasion",
    label: "游说",
    aliases: ["说服", "persuasion"],
    ability: "charisma",
    actionHint: "影响动作",
    description:
      "衡量你以诚恳态度、得体礼仪与令人信服的理由博取好感、促成合作的能力。\n\n- **常见检定**：说服城门卫兵放行、调解派系纷争、争取盟友支援或商议更优厚的报酬条款（影响动作）。",
  },
  religion: {
    key: "religion",
    label: "宗教",
    aliases: ["religion"],
    ability: "intelligence",
    actionHint: "研究动作",
    description:
      "衡量你对诸神谱系、教团仪轨、神圣符号、禁忌教义与死后世界的学识。\n\n- **常见检定**：辨识神殿祭坛与隐秘邪教徽记、知晓丧葬驱邪礼仪，以及识别**天界生物、邪魔与不死生物**的特征（研究动作）。",
  },
  sleight_of_hand: {
    key: "sleight_of_hand",
    label: "巧手",
    aliases: ["sleight of hand", "sleight_of_hand"],
    ability: "dexterity",
    actionHint: "精细手法 / 撬锁",
    description:
      "衡量你手指灵巧度、暗中藏物与精细机械操作的能力。\n\n- **常见检定**：神不知鬼不觉地顺走腰包钥匙、在袖中藏起小物件、给绳索打结，或配合盗贼工具撬锁与拆解精巧机关。",
  },
  stealth: {
    key: "stealth",
    label: "隐匿",
    aliases: ["潜行", "stealth"],
    ability: "dexterity",
    actionHint: "躲藏动作",
    description:
      "衡量你敛声屏息、借掩体与阴影避开敌人耳目的能力。\n\n- **常见检定**：悄无声息地潜过哨兵巡逻路线，或在重度遮蔽与掩护后执行**躲藏动作**（基础难度15；成功后检定总值即为敌人察觉你的难度）。部分重甲或中甲会使隐匿检定具有劣势。",
  },
  survival: {
    key: "survival",
    label: "求生",
    aliases: ["survival"],
    ability: "wisdom",
    actionHint: "搜索动作 / 荒野追踪",
    description:
      "衡量你在荒野追踪猎物、辨识方向、寻觅食水与规避自然灾害的能力。\n\n- **常见检定**：循足迹与折枝追踪猎物或逃敌、在迷雾森林与荒漠中辨明方位、寻找安全水源营地并避开流沙雪崩（搜索动作）。",
  },
};

const _SKILL_BY_LOOKUP = Object.fromEntries(
  Object.values(SKILL_GLOSSARY).flatMap((entry) => [
    [entry.key, entry],
    [entry.label, entry],
    ...entry.aliases.map((alias) => [normalizeLookupKey(alias), entry]),
    ...entry.aliases.map((alias) => [alias, entry]),
  ]),
);

export const ABILITY_GLOSSARY = {
  strength: {
    key: "strength",
    label: "力量",
    short: "STR",
    description:
      "代表体魄肌力、负重能力与近身肉搏爆发力。\n\n- **影响范围**：常规近战与投掷武器命中及伤害、**运动**技能检定、推拉抬举重物，以及穿戴重甲的力量门槛（如锁子甲需13、板甲需15）。\n- **力量豁免**：抵抗被击退、撞倒、擒抱压制或物理束缚。",
  },
  dexterity: {
    key: "dexterity",
    label: "敏捷",
    short: "DEX",
    description:
      "代表身手反应、手眼协调、平衡感与闪避速度。\n\n- **影响范围**：远程武器与**灵巧**武器命中及伤害、**先攻加值**、轻甲/中甲/无甲的**护甲等级 (AC)**，以及**杂技、巧手、隐匿**技能检定。\n- **敏捷豁免**：闪避火球爆轰、龙息吐息、落石与机关陷阱。",
  },
  constitution: {
    key: "constitution",
    label: "体质",
    short: "CON",
    description:
      "代表健康耐力、生命韧性与对抗伤病严寒的承受力。\n\n- **影响范围**：每级获得的**生命值上限**、短休投掷**生命骰**的额外恢复量，以及野蛮人无甲防御。\n- **体质豁免**：维持法术**专注**（受伤害时检定）、抵抗毒素、疫病、失衡击倒与极端环境。",
  },
  intelligence: {
    key: "intelligence",
    label: "智力",
    short: "INT",
    description:
      "代表逻辑推理、记忆博学与严谨的奥术钻研能力。\n\n- **影响范围**：**法师**与奥法骑士/奥法诡术师的施法属性，以及**奥秘、历史、调查、自然、宗教**五项学识调查技能。\n- **智力豁免**：识破高阶精神幻象、抵抗夺心魔式心灵冲击与记忆侵蚀。",
  },
  wisdom: {
    key: "wisdom",
    label: "感知",
    short: "WIS",
    description:
      "代表直觉敏锐度、环境洞察力、常识判断与内在定力。\n\n- **影响范围**：**牧师、德鲁伊、游侠**的施法属性、武僧无甲防御与专注豁免难度，以及**驯兽、洞悉、医药、察觉、求生**技能。\n- **感知豁免**：抵抗魅惑、恐慌、精神支配与惑控系法术。",
  },
  charisma: {
    key: "charisma",
    label: "魅力",
    short: "CHA",
    description:
      "代表人格感染力、自信气场、言辞交际与意志投射。\n\n- **影响范围**：**吟游诗人、圣武士、术士、邪术师**的施法属性、圣武士守护灵光，以及**欺瞒、威吓、表演、游说**四项社交影响技能。\n- **魅力豁免**：抵抗位面放逐、附身夺舍与压制自我的超自然威压。",
  },
};

export const ORIGIN_FEAT_GLOSSARY = {
  Alert: {
    label: "警觉",
    description:
      "**起源专长 · 警觉**\n\n- **先攻熟练**：投掷先攻时，你可以将你的**熟练加值**加入先攻结果。\n- **先攻互换**：掷完先攻后，只要你与目标盟友均未失能，你可立即与同一场战斗中的一名自愿盟友互换先攻顺位。",
  },
  Crafter: {
    label: "工匠",
    description:
      "**起源专长 · 工匠**\n\n- **工具熟练**：获得三项自选工匠工具熟练。\n- **购买折扣**：购买非魔法装备时享有八折优惠。\n- **快速制作**：每次完成长休时，可用已熟练的工匠工具快速制作一件实用冒险器材（如火把、梯子、绳索、捕网、抓钩、火绒盒等），持续至下次长休。",
  },
  Healer: {
    label: "医者",
    description:
      "**起源专长 · 医者**\n\n- **战地医师**：持有医疗包时，可以操作动作消耗1次使用次数救治5尺内生物，令其消耗1枚生命骰并恢复“掷骰结果 + 你的熟练加值”点生命值。\n- **治疗重掷**：当你掷骰决定法术或战地医师恢复的生命值时，掷出1的骰子可以重掷（须采用新结果）。",
  },
  Lucky: {
    label: "幸运",
    description:
      "**起源专长 · 幸运**\n\n- **幸运点**：拥有数量等于你**熟练加值**的幸运点（长休后全部恢复）。\n- **赋予优势**：进行D20检定投掷d20时，可消耗1点幸运点使本次检定获得**优势**。\n- **施加劣势**：敌人对你发动攻击投掷d20时，可消耗1点幸运点令该次攻击承受**劣势**。",
  },
  "Magic Initiate": {
    label: "魔法学徒",
    description:
      "**起源专长 · 魔法学徒**\n\n- **两道戏法**：从所选职业（牧师/德鲁伊/法师）法术列表中习得2道戏法，并自选智力、感知或魅力作为施法属性。\n- **一环法术**：从同一列表选择1道1环法术并始终准备；每次长休可**不消耗法术位**免费施展1次，也可消耗已有法术位施展。升级时可替换其中一道法术。",
  },
  "Magic Initiate (Cleric)": {
    label: "魔法学徒（牧师）",
    description:
      "**起源专长 · 魔法学徒（牧师）**\n\n- **神圣戏法**：从牧师法术列表习得2道戏法（如神导术、圣火术、奇术等）。\n- **一环神术**：从牧师列表选定1道1环法术（如疗伤术、祝福术、护盾信仰等）始终准备；每长休可无需法术位免费施展1次，也可使用已有法术位施展。",
  },
  "Magic Initiate (Druid)": {
    label: "魔法学徒（德鲁伊）",
    description:
      "**起源专长 · 魔法学徒（德鲁伊）**\n\n- **自然戏法**：从德鲁伊法术列表习得2道戏法（如橡棍术、荆棘之鞭、神导术等）。\n- **一环原初法术**：从德鲁伊列表选定1道1环法术（如神莓术、纠缠术、治愈真言等）始终准备；每长休可无需法术位免费施展1次，也可使用已有法术位施展。",
  },
  "Magic Initiate (Wizard)": {
    label: "魔法学徒（法师）",
    description:
      "**起源专长 · 魔法学徒（法师）**\n\n- **奥术戏法**：从法师法术列表习得2道戏法（如火焰箭、法师之手、次级幻影等）。\n- **一环奥术**：从法师列表选定1道1环法术（如护盾术、魔法飞弹、魔宠寻获等）始终准备；每长休可无需法术位免费施展1次，也可使用已有法术位施展。",
  },
  Musician: {
    label: "音乐家",
    description:
      "**起源专长 · 音乐家**\n\n- **乐器训练**：获得三种自选乐器的熟练。\n- **鼓舞之歌**：每次完成短休或长休时，可演奏乐曲鼓舞同伴，令听到乐曲的至多等同你**熟练加值**名盟友获得**英雄激励**。",
  },
  "Savage Attacker": {
    label: "狂野攻击手",
    description:
      "**起源专长 · 狂野攻击手**\n\n- **凶猛重创**：每回合一次，当你使用武器攻击命中目标时，你可以投掷两次武器伤害骰，并任选其中较高的一组伤害结果结算。",
  },
  Skilled: {
    label: "技艺娴熟",
    description:
      "**起源专长 · 技艺娴熟**\n\n- **广博训练**：你额外获得共计三项自选的技能熟练或工具熟练，大幅拓展探索、社交与调查覆盖面。",
  },
  "Tavern Brawler": {
    label: "酒馆斗殴者",
    description:
      "**起源专长 · 酒馆斗殴者**\n\n- **强化徒手**：徒手打击命中可造成 `1d4 + 力量调整值` 点钝击伤害，且伤害骰掷出1时可重掷。\n- **临时武器熟练**：熟练使用桌椅酒瓶等临时武器。\n- **猛击推离**：每回合一次，攻击动作中的徒手打击命中生物时，可顺势将其推离5尺。",
  },
  Tough: {
    label: "坚韧",
    description:
      "**起源专长 · 坚韧**\n\n- **强健体魄**：获得本专长时，你的**生命值上限**立即提升“当前角色等级 × 2”点；此后每升1级，生命值上限额外再增加2点。",
  },
};

export const SPECIES_TRAIT_GLOSSARY = {
  Resourceful: {
    label: "机敏",
    description: "每次完成**长休**时，你自动获得**英雄激励**（可用于重投任一检定骰或伤害骰）。",
  },
  Skillful: {
    label: "技艺天赋",
    description: "人类天生的求知与适应能力使你额外获得一项自选**技能熟练**。",
  },
  Versatile: {
    label: "博才多艺",
    description: "你在创角时额外获得一项自选**起源专长**（建议与出身背景所赠专长互补）。",
  },
  "Skilled Adaptation": {
    label: "多才多艺",
    description: "人类天生的适应力使你额外获得一项自选技能熟练（建卡构筑与职业背景技能互补）。",
  },
  Darkvision: {
    label: "黑暗视觉",
    description: "在60尺（矮人与部分精灵血脉可达120尺）范围内，将微光光照视作明亮光照，将黑暗视作微光光照；黑暗中只能分辨灰阶明暗。",
  },
  "Elven Lineage": {
    label: "精灵血脉",
    description: "承袭卓尔、高等精灵或木精灵血脉，获得专属戏法（及120尺黑暗视觉或35尺移速），并在3级与5级自动解锁血脉法术。",
  },
  "Fey Ancestry": {
    label: "妖精血脉",
    description: "你为避免或结束**魅惑**状态所进行的豁免检定具有优势。",
  },
  "Keen Senses": {
    label: "感官敏锐",
    description: "你天生拥有敏锐感官，获得洞悉、察觉或求生之一的技能熟练。",
  },
  Trance: {
    label: "出神",
    description: "魔法效应无法令你陷入睡眠；你无需常规睡眠，只需维持4小时保留意识的深度冥想即可完成一次**长休**。",
  },
  "Dwarven Resilience": {
    label: "矮人坚韧",
    description: "你具有**毒素伤害抗性**，且为避免或结束**中毒**状态所进行的豁免检定具有优势。",
  },
  "Dwarven Toughness": {
    label: "矮人强韧",
    description: "你的**生命值上限**额外增加1点，且每当你提升1级时生命值上限再额外增加1点。",
  },
  Stonecunning: {
    label: "石工直觉",
    description: "以附赠动作获得持续10分钟的60尺**震颤感知**（需接触石质表面）；可使用次数等于熟练加值，长休恢复。",
  },
  Brave: {
    label: "勇敢",
    description: "你为避免或结束**恐慌**状态所进行的豁免检定具有优势。",
  },
  "Halfling Nimbleness": {
    label: "半身人轻巧",
    description: "你可以穿过任何体型比你大至少一级的生物所占据的空间。",
  },
  Luck: {
    label: "好运",
    description: "当你为D20检定投掷d20并掷出自然 **1** 时，你可以重掷该骰子（须采用重掷结果）。",
  },
  "Naturally Stealthy": {
    label: "天生善隐",
    description: "即使仅被一名体型至少比你大一级的生物遮挡视线，你也可以借机执行**躲藏**动作。",
  },
  "Celestial Resistance": {
    label: "天界抗性",
    description: "你同时具有**黯蚀伤害**与**光耀伤害**抗性。",
  },
  "Healing Hands": {
    label: "治疗之手",
    description: "以魔法动作触碰生物，投掷数量等于你熟练加值的d4，为其恢复等量生命值；长休后恢复。",
  },
  "Light Bearer": {
    label: "光明使者",
    description: "你习得**光亮术**戏法，以魅力作为施法属性。",
  },
  "Celestial Revelation": {
    label: "天界启示",
    description: "3级起可以附赠动作展现持续1分钟的天界形态（天界之翼飞行、内蕴光辉或死灵威仪），每回合一次额外附加熟练加值点光耀或黯蚀伤害；长休恢复。",
  },
  "Draconic Ancestry": {
    label: "龙族血脉",
    description: "源自特定巨龙祖系的血脉传承，决定你的**吐息武器**与**伤害抗性**对应的元素伤害类型（火焰、寒冷、闪电、强酸或毒素）。",
  },
  "Breath Weapon": {
    label: "吐息武器",
    description: "执行攻击动作时可替代一次攻击，喷吐15尺锥状或30尺线状龙息（敏捷豁免，基础1d10元素伤害，随等级提升）；可使用熟练加值次，长休恢复。",
  },
  "Damage Resistance": {
    label: "伤害抗性",
    description: "对你龙族血脉所对应的元素伤害类型具有抗性（受到的该类伤害减半）。",
  },
  "Draconic Flight": {
    label: "龙翼飞行",
    description: "5级起可以附赠动作展露魔力龙翼，获得等同移动速度的飞行速度，持续10分钟；长休后恢复。",
  },
  "Gnomish Cunning": {
    label: "侏儒狡黠",
    description: "你进行的**智力、感知与魅力豁免检定**均具有**优势**。",
  },
  "Gnomish Lineage": {
    label: "侏儒血脉",
    description: "森林侏儒或岩侏儒传承，赋予额外的幻术/交谈或修补戏法能力。",
  },
  "Giant Ancestry": {
    label: "巨人血脉",
    description: "承袭远古巨人恩赐（云、火、霜、丘、石或风暴巨人），赋予可按熟练加值次数调用的超自然战技（长休恢复）。",
  },
  "Large Form": {
    label: "巨化形态",
    description: "5级起可以附赠动作在10分钟内体型增大为**大型**（空间足够时），期间力量检定具有优势且移动速度增加10尺；长休恢复。",
  },
  "Powerful Build": {
    label: "强壮体格",
    description: "你为结束受擒状态进行的任何检定具有优势；计算负重与推拉抬举上限时视作体型大一级。",
  },
  "Adrenaline Rush": {
    label: "肾上腺素爆发",
    description: "可以附赠动作执行**疾走**动作，并同时获得等同你熟练加值的**临时生命值**；可使用熟练加值次，短休或长休恢复。",
  },
  "Relentless Endurance": {
    label: "坚韧不屈",
    description: "当你生命值降至0但未直接死亡时，可改为将生命值保持在 **1** 点；长休后恢复。",
  },
  "Fiendish Legacy": {
    label: "邪魔遗赠",
    description: "承袭深渊、九狱或冥河血脉，获得对应伤害抗性（毒素、火焰或黯蚀）以及随1/3/5级逐步解锁的先天戏法与法术。",
  },
  "Otherworldly Presence": {
    label: "异界风姿",
    description: "你天生习得**奇术**戏法，举手投足自带异界威仪。",
  },
};

export const SPECIES_GLOSSARY = {
  Human: {
    label: "人类",
    speed: 30,
    traits: ["Resourceful", "Skillful", "Versatile"],
    description: "适应力极强、遍布诸界的冒险族群。每次长休自动获得**英雄激励**（机敏），并拥有**技艺天赋**与**博才多艺**。",
  },
  Elf: {
    label: "精灵",
    speed: 30,
    traits: ["Darkvision", "Elven Lineage", "Fey Ancestry", "Keen Senses", "Trance"],
    description: "源自妖精荒野的优雅长寿种族。天生具备**黑暗视觉**、**精灵血脉**法术传承、抵御魅惑的**妖精血脉**、**感官敏锐**及4小时完成长休的**出神**。",
  },
  Dwarf: {
    label: "矮人",
    speed: 30,
    traits: ["Darkvision", "Dwarven Resilience", "Dwarven Toughness", "Stonecunning"],
    description: "如山岩般坚毅的锻造与探窟行家。具备120尺**黑暗视觉**、抗毒的**矮人坚韧**、每级+1生命的**矮人强韧**以及60尺震颤感知的**石工直觉**。",
  },
  Halfling: {
    label: "半身人",
    speed: 30,
    traits: ["Brave", "Halfling Nimbleness", "Luck", "Naturally Stealthy"],
    description: "乐观灵巧的旅者。拥有掷出自然1即可重投的**好运**、对抗恐慌优势的**勇敢**、穿梭大体型生物空间的**半身人轻巧**及借队友遮挡隐蔽的**天生善隐**。",
  },
  Aasimar: {
    label: "阿斯莫",
    aliases: ["神裔"],
    speed: 30,
    traits: ["Celestial Resistance", "Darkvision", "Healing Hands", "Light Bearer", "Celestial Revelation"],
    description: "身负上层位面神圣火花的凡人。兼具光耀与黯蚀**天界抗性**、**黑暗视觉**、**治疗之手**、光亮术以及3级觉醒的**天界启示**形态。",
  },
  Dragonborn: {
    label: "龙裔",
    speed: 30,
    traits: ["Draconic Ancestry", "Breath Weapon", "Damage Resistance", "Darkvision", "Draconic Flight"],
    description: "流淌巨龙血脉的骄傲战士。拥有元素**吐息武器**、对应元素**伤害抗性**、**黑暗视觉**以及5级展开魔力双翼的**龙翼飞行**。",
  },
  Gnome: {
    label: "侏儒",
    speed: 30,
    traits: ["Darkvision", "Gnomish Cunning", "Gnomish Lineage"],
    description: "充满奇思妙想的巧匠与秘术家。拥有令智力、感知、魅力三项精神豁免全部获得优势的**侏儒狡黠**以及**黑暗视觉**。",
  },
  Goliath: {
    label: "歌利亚",
    speed: 35,
    traits: ["Giant Ancestry", "Large Form", "Powerful Build"],
    description: "高耸矫健的巨人后裔，基础移动速度达 **35 尺**。具备**巨人血脉**超自然战技、**强壮体格**以及5级化作大型生物的**巨化形态**。",
  },
  Orc: {
    label: "兽人",
    speed: 30,
    traits: ["Adrenaline Rush", "Darkvision", "Relentless Endurance"],
    description: "百折不挠的勇猛先锋。可以附赠动作冲刺并获临时生命的**肾上腺素爆发**、归零锁1血的**坚韧不屈**以及**黑暗视觉**。",
  },
  Tiefling: {
    label: "提夫林",
    speed: 30,
    traits: ["Darkvision", "Fiendish Legacy", "Otherworldly Presence"],
    description: "带有下层位面印记的神秘裔民。拥有**黑暗视觉**、**异界风姿**（奇术）以及赋予元素抗性与先天法术的**邪魔遗赠**。",
  },
};

export const CLASS_GLOSSARY = {
  Barbarian: {
    label: "野蛮人",
    meta: "生命骰 d12 · 主属性：力量 · 豁免：力量、体质",
    description: "以原始怒火冲锋陷阵的前排狂战士。开启**狂暴**后拥有极高的物理减伤抗性与力量近战加成，擅长承受伤害与正面压制。",
  },
  Bard: {
    label: "吟游诗人",
    meta: "生命骰 d8 · 主属性：魅力 · 豁免：敏捷、魅力",
    description: "集全环施法、**吟游激励**与**技能专精**于一身的全能辅助与社交大师，能以音乐与言灵扭转检定成败、控场并支援全队。",
  },
  Cleric: {
    label: "牧师",
    meta: "生命骰 d8 · 主属性：感知 · 豁免：感知、魅力",
    description: "侍奉神圣权柄的预备施法者。兼具治疗、增益、光耀打击与**引导神力**，披甲持盾同样能稳固战线。",
  },
  Druid: {
    label: "德鲁伊",
    meta: "生命骰 d8 · 主属性：感知 · 豁免：智力、感知",
    description: "驾驭自然元素与生命循环的原初施法者。既能施展地形控制与治疗法术，又能通过**荒野形态**化身为各类野兽侦察或搏杀。",
  },
  Fighter: {
    label: "战士",
    meta: "生命骰 d10 · 主属性：力量或敏捷 · 豁免：力量、体质",
    description: "精通百兵万甲的战术核心。拥有全护甲武器受训、**回气**自愈、**动作如潮**爆发与最多的**武器精通**及额外攻击次数。",
  },
  Monk: {
    label: "武僧",
    meta: "生命骰 d8 · 主属性：敏捷与感知 · 豁免：力量、敏捷",
    description: "身法迅捷的内家武者。依靠**无甲防御**、**武艺**与短休恢复的专注点施展疾风连击、偏转攻击与震慑控制。",
  },
  Paladin: {
    label: "圣武士",
    meta: "生命骰 d10 · 主属性：力量与魅力 · 豁免：感知、魅力",
    description: "立下神圣誓言的重甲骑士。集**圣疗之手**、重创强敌的**神圣斩**、神圣法术与庇护队友豁免的**守护灵光**于一体。",
  },
  Ranger: {
    label: "游侠",
    meta: "生命骰 d10 · 主属性：敏捷与感知 · 豁免：力量、敏捷",
    description: "荒野猎手与游击专家。结合**武器精通**、**宿敌（猎人印记）**、技能专精与原初自然法术，擅长侦察追踪与持续单点输出。",
  },
  Rogue: {
    label: "游荡者",
    meta: "生命骰 d8 · 主属性：敏捷 · 豁免：敏捷、智力",
    description: "潜行、开锁拆阱与致命一击的大师。凭**技能专精**、**诡诈动作**灵活机动与高额**偷袭**伤害在战斗内外精准破局。",
  },
  Sorcerer: {
    label: "术士",
    meta: "生命骰 d6 · 主属性：魅力 · 豁免：体质、魅力",
    description: "血脉中涌动天生魔力的奥术炮台。可激活**先天术法**提升法术命中与难度，并以**魔力泉涌**和**超魔法**自由改写法术规则。",
  },
  Warlock: {
    label: "邪术师",
    meta: "生命骰 d8 · 主属性：魅力 · 豁免：感知、魅力",
    description: "与异界宗主缔结契约的秘术师。拥有**短休即可全满恢复的契约法术位**、强力魔能爆戏法以及高度自由定制的**魔能祈唤**。",
  },
  Wizard: {
    label: "法师",
    meta: "生命骰 d6 · 主属性：智力 · 豁免：智力、感知",
    description: "研习法术书的博学奥术宗师。拥有最庞大丰富的奥术法术列表、短休回位的**奥术回想**与学识技能**学者**专精。",
  },
  Artificer: {
    label: "奇械师",
    meta: "生命骰 d8 · 主属性：智力 · 豁免：体质、智力",
    description: "将奥术符文注入器物与发明的奥法工匠，擅长工具检定、魔导注法装备支援与战场巧思。",
  },
};

export const WEAPON_PROPERTY_GLOSSARY = {
  Finesse: {
    label: "灵巧",
    description: "使用灵巧武器攻击时，你可以自由选择以**力量调整值**或**敏捷调整值**同时用于攻击检定和伤害掷骰。",
  },
  Light: {
    label: "轻型",
    description: "在你的回合以一把轻型武器执行攻击后，可在同回合用**附赠动作**（配合**迅击**精通则不耗附赠动作）以另一手轻型武器发动一次额外攻击（伤害不加正数属性调整值）。",
  },
  Heavy: {
    label: "重型",
    description: "重型近战武器在力量低于13时攻击具有劣势；重型远程武器在敏捷低于13时攻击具有劣势。",
  },
  "Two-Handed": {
    label: "双手",
    description: "使用该武器发动攻击时必须双手持握（仅持握移动时可腾出一只手）。",
  },
  Versatile: {
    label: "多用",
    description: "既可单手持握（配盾或腾手施法），也可双手并用获得更高一档的近战伤害骰（如1d8提升至1d10）。",
  },
  Thrown: {
    label: "投掷",
    description: "可将武器直接投掷出去发动远程攻击（拔出武器视作攻击一部分）；近战投掷武器沿用其近战攻击所用的属性调整值。",
  },
  Ammunition: {
    label: "弹药",
    description: "每次远程射击消耗1枚对应弹药（需空手装填）；战斗结束后花1分钟可回收已消耗弹药的一半（向下取整）。",
  },
  Loading: {
    label: "装填",
    description: "受上弦装填限制，使用一个动作、附赠动作或反应射击时，不论拥有多少次额外攻击都只能射出1发弹药。",
  },
  Reach: {
    label: "长刃",
    aliases: ["触及"],
    description: "持用攻击以及发动借机攻击时，你的近战触及范围额外增加 **5 尺**（通常达到10尺）。",
  },
  Ranged: {
    label: "远程",
    description: "用于攻击远处目标；超出常规射程至最大射程内攻击具有劣势，紧邻未失能敌方5尺内发动远程攻击同样具有劣势。",
  },
  Special: {
    label: "特殊",
    description: "该武器具备独立于通用词条之外的专属使用规则，详见物品说明。",
  },
  Cleave: {
    label: "横扫",
    description: "**精通词条 · 横扫**：近战命中生物时，可对目标5尺内且在你触及内的另一生物额外近战攻击一次（命中伤害不加正属性调整值，每回合限一次）。",
  },
  Graze: {
    label: "擦掠",
    description: "**精通词条 · 擦掠**：攻击失手时，仍对目标造成等同本次攻击所用属性调整值的同类型武器伤害。",
  },
  Nick: {
    label: "迅击",
    description: "**精通词条 · 迅击**：轻型武器触发的副手额外攻击可直接作为**攻击动作的一部分**打出，无需消耗你的附赠动作（每回合仍限一次）。",
  },
  Push: {
    label: "推离",
    description: "**精通词条 · 推离**：命中体型不超过大型的生物时，可将其沿直线从你身边推离至多10尺。",
  },
  Sap: {
    label: "削弱",
    description: "**精通词条 · 削弱**：命中生物后，直至你下一回合开始前，该生物的下一次攻击检定具有**劣势**。",
  },
  Slow: {
    label: "缓速",
    description: "**精通词条 · 缓速**：命中并造成伤害时，令目标移动速度减少10尺，直至你下一回合开始（多次命中不叠加）。",
  },
  Topple: {
    label: "失衡",
    description: "**精通词条 · 失衡**：命中生物时，可迫使其进行体质豁免（难度 = 8 + 攻击属性调整值 + 熟练加值），失败则陷入**倒地**状态。",
  },
  Vex: {
    label: "侵扰",
    description: "**精通词条 · 侵扰**：命中生物并造成伤害后，直至你下一回合结束前，你对该生物的下一次攻击检定具有**优势**。",
  },
};

export const TERM_GLOSSARY = {
  生命值: {
    label: "生命值",
    aliases: ["生命上限", "HP"],
    description:
      "代表角色承受打击、疲惫与伤势的体能储备。受到伤害时扣减当前生命值；降至 **0** 时角色陷入昏迷并需要在自己回合进行**死亡豁免**，完成**长休**可恢复全部生命值。",
  },
  临时生命: {
    label: "临时生命",
    aliases: ["临时生命值"],
    description:
      "独立于常规生命值之外的缓冲护盾。受到伤害时优先扣除临时生命；不同来源的临时生命**不能叠加**（自行决定保留旧值或采用新值），完成长休后消失。",
  },
  护甲等级: {
    label: "护甲等级 (AC)",
    aliases: ["护甲等级 (AC)", "AC", "护甲"],
    description:
      "衡量角色避开或弹开攻击的防御难度。敌人的攻击检定总值必须**大于或等于**你的护甲等级才能命中。\n\n- **无甲基础**：`10 + 敏捷调整值`（野蛮人/武僧/龙族术士等有专属无甲计算）。\n- **着甲与持盾**：按所穿轻/中/重甲公式计算，持盾额外 `+2`。",
  },
  移动速度: {
    label: "移动速度",
    aliases: ["速度"],
    description:
      "你在自己每个战斗回合中可移动的最大距离（以尺为单位，可在动作前后或多次攻击之间分段移动）。执行**疾走**动作可在本回合额外获得等同速度的移动力；穿过困难地形每移动1尺消耗2尺移动力。",
  },
  先攻加值: {
    label: "先攻加值",
    aliases: ["先攻"],
    description:
      "战斗开始时投掷 `1d20 + 先攻加值` 决定行动先后顺序。默认等于你的**敏捷调整值**；拥有**警觉**起源专长等特性时可额外加上熟练加值。",
  },
  生命骰: {
    label: "生命骰",
    description:
      "代表角色每级积累的恢复潜能（骰面由职业决定，如法师d6、牧师d8、战士d10、野蛮人d12，总颗数等于角色等级）。\n\n- **短休恢复**：完成短休时可消耗任意颗剩余生命骰，每颗恢复 `掷骰结果 + 体质调整值` 点生命。\n- **长休恢复**：完成长休时恢复全部已消耗的生命骰（D&D 2024 规则）。",
  },
  力竭等级: {
    label: "力竭等级",
    aliases: ["力竭"],
    description:
      "D&D 2024 累积疲劳状态（1至6级）：\n\n- **检定减值**：所有 D20 检定（攻击、属性检定、豁免）受到 **`-2 × 力竭等级`** 减值。\n- **速度削减**：移动速度减少 **`5 × 力竭等级`** 尺。\n- **致死上限**：达到 **6级** 时角色死亡。每次完成**长休**可降低1级力竭。",
  },
  熟练加值: {
    label: "熟练加值",
    description:
      "反映角色受训程度的通用核心加值（1–4级 `+2`，5–8级 `+3`，9–12级 `+4`，13–16级 `+5`，17–20级 `+6`）。\n\n应用于你已熟练的武器攻击、技能检定、工具检定、豁免检定，以及你的法术攻击加值和法术豁免难度（`8 + 施法属性调整值 + 熟练加值`）。",
  },
  专精: {
    label: "技能专精",
    aliases: ["技能专精"],
    description:
      "对某项已熟练技能的精深造诣（常见于游荡者、吟游诗人、游侠与法师学者特性）。进行应用该技能的属性检定时，你的**熟练加值翻倍**。",
  },
  英雄激励: {
    label: "英雄激励",
    aliases: ["激励"],
    description:
      "D&D 2024 命运眷顾标记（最多同时持有1点）。你在任何投骰后若对某颗骰子（无论是 d20 检定骰还是伤害/治疗骰）结果不满，可立即消耗英雄激励**重投该骰子**，且必须采用新结果。",
  },
  死亡豁免: {
    label: "死亡豁免",
    description:
      "当你以 **0 生命值**开始自己回合时，投掷 `1d20`（不加常规属性或熟练）：\n\n- **10 及以上**记1次成功，**9 及以下**记1次失败。\n- **自然 1** 记2次失败；**自然 20** 直接恢复1点生命值苏醒。\n- 累计 **3次成功**伤势稳定；累计 **3次失败**角色死亡。受到任何治疗会立即清零计数。",
  },
  豁免检定: {
    label: "豁免检定",
    aliases: ["豁免"],
    description:
      "被动抵抗法术、陷阱、毒素或物理冲击的 D20 检定（`1d20 + 对应属性调整值 + [若熟练则加熟练加值]`），结果达到或超过效应难度（DC）即豁免成功。",
  },
  专注: {
    label: "专注",
    description:
      "部分持续性法术需要施法者保持精神集中。同一时间你**只能专注维持一道法术**（开始施展另一道专注法术会立即结束前一道）；专注期间每当受到伤害，必须通过体质豁免（难度为 `10` 或 `所受伤害一半` 取高，上限30），失败或陷入失能时专注立刻中断。",
  },
  仪式: {
    label: "仪式施法",
    description:
      "带有**仪式**标记的法术若已准备（法师只需记录在法术书中），可额外多花 **10 分钟**施法时间举行仪式施展，从而**不消耗法术位**。",
  },
  预备施法: {
    label: "预备施法",
    description:
      "可从职业法术列表中挑选指定数量的法术置入“已准备”名单；施法时消耗对应或更高环阶的法术位施展任意已准备法术，完成长休后可调整准备名单。",
  },
  已知施法: {
    label: "已知施法",
    description:
      "固定掌握一定数量的职业法术，无需每日重新准备即可随时消耗法术位施展，升级时可习得新法术或替换旧法术。",
  },
  短休: {
    label: "短休",
    description:
      "至少持续 **1 小时**的轻度休整（包扎、进食、调息）。短休结束时可消耗**生命骰**恢复生命，并恢复回气、动作如潮、邪术师契约法术位、武僧专注点等短休资源。",
  },
  长休: {
    label: "长休",
    description:
      "至少持续 **8 小时**的充分睡眠与休整（24小时内最多获益1次）。完成长休可**回满生命值**、**恢复全部生命骰与法术位**、重置长休职业资源并降低1级力竭。",
  },
  动作: {
    label: "动作",
    description:
      "你在自己每回合拥有的核心行动额度（每回合1次），可用于执行**攻击、魔法（施法）、疾走、撤离、回避、躲藏、协助、搜索、研究、影响、操作或预备**。",
  },
  附赠动作: {
    label: "附赠动作",
    description:
      "每回合最多可执行 **1 次**的迅捷副行动，仅在法术（如治愈真言、猎人印记）、特性（如狂暴、回气、诡诈动作、吟游激励）或物品（如饮用治疗药水、轻型双持攻击）明确标明“附赠动作”时可用。",
  },
  反应: {
    label: "反应",
    description:
      "在自己或他人回合由特定时机触发的瞬时响应（每轮最多 **1 次**，到你下个回合开始时刷新），例如**借机攻击**、施展**护盾术/法术反制**或游荡者**直觉闪避**。",
  },
  优势: {
    label: "优势",
    description: "进行 D20 检定时投掷 **两颗 d20** 并采用**较高**的结果；任意数量的优势与劣势同时存在时会互相抵消为普通投骰。",
  },
  劣势: {
    label: "劣势",
    description: "进行 D20 检定时投掷 **两颗 d20** 并采用**较低**的结果；与任何优势同时存在时互相抵消。",
  },
  躲藏中: {
    label: "躲藏状态",
    description:
      "通过躲藏动作成功隐蔽时具有隐形状态增益（你攻击不知情目标有优势，敌人攻击你有劣势）；敌人须以搜索动作通过难度等于你隐匿总值的感知（察觉）检定才能发现你。发出高于低语的声响、发动攻击或施展含言语成分的法术会立即结束躲藏。",
  },
  中毒: {
    label: "中毒状态",
    description: "处于中毒状态期间，你进行的所有**攻击检定**和**属性检定**均具有**劣势**。",
  },
  倒地: {
    label: "倒地状态",
    description: "只能匍匐移动（或消耗等于速度一半的移动力起身）；你的攻击检定具有劣势；5尺内攻击者对你攻击具有优势，超过5尺对你的攻击则具有劣势。",
  },
  束缚: {
    label: "束缚状态",
    description: "速度变为0；你的攻击检定具有劣势，别人对你的攻击检定具有优势，且你的敏捷豁免检定具有劣势。",
  },
  受擒: {
    label: "受擒状态",
    aliases: ["擒抱"],
    description: "速度变为0；对你除擒抱者以外的任何目标发动的攻击检定具有劣势；擒抱者移动时可拖拽你。",
  },
  耳聋: {
    label: "耳聋状态",
    description: "听不见任何声音，需要听觉的属性检定自动失败。",
  },
  石化: {
    label: "石化状态",
    description:
      "连同穿戴携带的非魔法物品一并化为无生命的坚固石像（重量增至10倍且停止衰老）；陷入失能且无法移动或说话，对周遭毫无察觉；针对你的攻击检定具有优势，力量与敏捷豁免自动失败；对所有伤害具有抗性，且免疫毒素与中毒状态。",
  },
  恐慌: {
    label: "恐慌状态",
    description: "只要恐惧源在视线内，你的属性检定与攻击检定均具有劣势，且你不能自愿向恐惧源靠近。",
  },
  魅惑: {
    label: "魅惑状态",
    description: "你不能攻击魅惑者或以有害能力/魔法指定其为目标；魅惑者对你进行的任何社交属性检定具有优势。",
  },
  震慑: {
    label: "震慑状态",
    description: "陷入失能且无法移动，说话含糊；针对你的攻击检定具有优势，且你自动失败于力量和敏捷豁免。",
  },
  昏迷: {
    label: "昏迷状态",
    description: "陷入失能并倒地，松手掉落持物且对周遭毫无察觉；力量与敏捷豁免自动失败，针对你的攻击具有优势，且5尺内命中你的攻击自动记作**重击**。",
  },
  失能: {
    label: "失能状态",
    description: "无法执行任何动作、附赠动作或反应，你的**专注**会立即中断，且不能说话。",
  },
  隐形: {
    label: "隐形状态",
    description: "先攻检定具有优势；无法被常规视觉看见；你的攻击检定具有优势，敌人对你的攻击检定具有劣势（除非对方拥有真实视觉、盲视等能看见你的感官）。",
  },
  目盲: {
    label: "目盲状态",
    aliases: ["盲目"],
    description: "看不见任何事物，需要视觉的属性检定自动失败；你的攻击检定具有劣势，别人对你的攻击检定具有优势。",
  },
  麻痹: {
    label: "麻痹状态",
    description: "陷入失能且无法移动或说话；力量与敏捷豁免自动失败；针对你的攻击具有优势，且5尺内命中你的攻击自动造成**重击**。",
  },
};

const _WEAPON_PROP_BY_LOOKUP = Object.fromEntries(
  Object.entries(WEAPON_PROPERTY_GLOSSARY).flatMap(([enKey, entry]) => [
    [normalizeLookupKey(enKey), entry],
    [enKey, entry],
    [entry.label, entry],
    ...(entry.aliases || []).map((alias) => [alias, entry]),
  ]),
);

const _SPECIES_TRAIT_BY_LOOKUP = Object.fromEntries(
  Object.entries(SPECIES_TRAIT_GLOSSARY).flatMap(([enKey, entry]) => [
    [normalizeLookupKey(enKey), entry],
    [enKey, entry],
    [entry.label, entry],
  ]),
);

const _ORIGIN_FEAT_BY_LOOKUP = Object.fromEntries(
  Object.entries(ORIGIN_FEAT_GLOSSARY).flatMap(([enKey, entry]) => [
    [normalizeLookupKey(enKey), entry],
    [enKey, entry],
    [entry.label, entry],
  ]),
);

const _TERM_BY_LOOKUP = Object.fromEntries(
  Object.entries(TERM_GLOSSARY).flatMap(([zhKey, entry]) => [
    [zhKey, entry],
    [normalizeLookupKey(zhKey), entry],
    [entry.label, entry],
    ...(entry.aliases || []).flatMap((alias) => [
      [alias, entry],
      [normalizeLookupKey(alias), entry],
    ]),
  ]),
);

export function resolveSkillKey(rawSkill) {
  if (!rawSkill) return "";
  const trimmed = String(rawSkill).trim();
  const normalized = normalizeLookupKey(trimmed).replace(/'/g, "");
  return _SKILL_BY_LOOKUP[normalized]?.key || _SKILL_BY_LOOKUP[trimmed]?.key || normalized;
}

export function getSkillTooltip(
  rawSkill,
  { rank = 0, modifier = null, providedByBackground = false } = {},
) {
  const key = resolveSkillKey(rawSkill);
  const entry = SKILL_GLOSSARY[key];
  const label = entry?.label || localizeSkill(rawSkill);
  if (!entry) {
    return { label, description: "", metadata: [] };
  }
  const rankNum = Number(rank || 0);
  const metadata = [
    `关联属性：${STAT_LABELS[entry.ability] || entry.ability}`,
    entry.actionHint && `常用场景：${entry.actionHint}`,
    rankNum >= 2 ? "专精（双倍熟练加值）" : rankNum === 1 ? "已熟练" : "",
    providedByBackground ? "背景提供" : "",
    modifier !== null && modifier !== undefined && modifier !== ""
      ? `检定加值 ${typeof modifier === "number" ? formatSigned(modifier) : modifier}`
      : "",
  ].filter(Boolean);
  return {
    label,
    metadata,
    description: entry.description,
  };
}

export function computeSkillModifier(stats = {}, skillKey, rank = 0, level = 1, className = "") {
  const normalizedKey = resolveSkillKey(skillKey);
  const entry = SKILL_GLOSSARY[normalizedKey];
  const ability = entry?.ability || "intelligence";
  const score = Number(stats?.[ability] ?? 10);
  const abilityMod = Math.floor((score - 10) / 2);
  const profBonus = 2 + Math.floor((Math.max(1, Number(level || 1)) - 1) / 4);
  const rankNum = Number(rank || 0);
  if (rankNum >= 2) return abilityMod + profBonus * 2;
  if (rankNum === 1) return abilityMod + profBonus;
  if (className === "Bard" && Number(level || 1) >= 2) {
    return abilityMod + Math.floor(profBonus / 2);
  }
  return abilityMod;
}

export function getAbilityTooltip(rawStat, { score = null, proficientSave = false } = {}) {
  const lower = String(rawStat || "").trim().toLowerCase();
  const key =
    { str: "strength", dex: "dexterity", con: "constitution", int: "intelligence", wis: "wisdom", cha: "charisma" }[
      lower
    ] ||
    Object.entries(STAT_LABELS).find(([, zh]) => zh === rawStat)?.[0] ||
    lower;
  const entry = ABILITY_GLOSSARY[key];
  const label = entry?.label || localizeStat(rawStat);
  if (!entry) return { label, description: "", metadata: [] };
  const mod = score !== null && score !== undefined ? formatSigned(Math.floor((Number(score) - 10) / 2)) : "";
  const metadata = [
    `${entry.short} · 六维核心属性`,
    score !== null && score !== undefined ? `当前 ${score}（调整值 ${mod}）` : "",
    proficientSave ? "具备豁免熟练" : "",
  ].filter(Boolean);
  return {
    label,
    metadata,
    description: entry.description,
  };
}

export function getOriginFeatTooltip(rawFeat) {
  if (!rawFeat) return { label: "", description: "", metadata: [] };
  const trimmed = String(rawFeat).trim();
  const entry =
    _ORIGIN_FEAT_BY_LOOKUP[trimmed] ||
    _ORIGIN_FEAT_BY_LOOKUP[normalizeLookupKey(trimmed)] ||
    _LEVEL_UP_FEAT_BY_LOOKUP[trimmed] ||
    _LEVEL_UP_FEAT_BY_LOOKUP[normalizeLookupKey(trimmed)];
  return {
    label: entry?.label || localizeOriginFeat(trimmed),
    metadata: entry ? [entry.categoryLabel || "D&D 2024 起源专长"] : [],
    description: entry?.description || "",
  };
}

export const getFeatTooltip = getOriginFeatTooltip;

export function getSpeciesTooltip(rawSpecies, catalogSpecies = null) {
  if (!rawSpecies) return { label: "", description: "", metadata: [] };
  const trimmed = String(rawSpecies).trim();
  const enKey =
    Object.keys(SPECIES_GLOSSARY).find(
      (k) => k.toLowerCase() === trimmed.toLowerCase() || SPECIES_GLOSSARY[k].label === trimmed,
    ) || trimmed;
  const entry = SPECIES_GLOSSARY[enKey];
  const traits = catalogSpecies?.traits || entry?.traits || [];
  const traitLines = traits
    .map((trait) => {
      const hit = _SPECIES_TRAIT_BY_LOOKUP[trait] || _SPECIES_TRAIT_BY_LOOKUP[normalizeLookupKey(trait)];
      return hit ? `- **${hit.label}**：${hit.description}` : `- **${trait}**`;
    })
    .join("\n");
  const speed = catalogSpecies?.speed || entry?.speed || 30;
  return {
    label: catalogSpecies?.name_display || entry?.label || localizeSpeciesName(trimmed),
    metadata: [`移动速度 ${speed} 尺`, traits.length ? `${traits.length} 项种族特性` : ""].filter(Boolean),
    description: [entry?.description, traitLines].filter(Boolean).join("\n\n"),
  };
}

export function getSpeciesTraitTooltip(rawTrait) {
  if (!rawTrait) return { label: "", description: "", metadata: [] };
  const trimmed = String(rawTrait).trim();
  const entry = _SPECIES_TRAIT_BY_LOOKUP[trimmed] || _SPECIES_TRAIT_BY_LOOKUP[normalizeLookupKey(trimmed)];
  return {
    label: entry?.label || trimmed,
    metadata: entry ? ["种族特性"] : [],
    description: entry?.description || "",
  };
}

export function getBackgroundTooltip(bg) {
  if (!bg) return { label: "", description: "", metadata: [] };
  if (typeof bg === "string") {
    return { label: localizeBackgroundName(bg), description: "", metadata: [] };
  }
  const label = bg.name_display || localizeBackgroundName(bg.name);
  const featLabel = bg.origin_feat_display || localizeOriginFeat(bg.origin_feat);
  const featInfo = getOriginFeatTooltip(bg.origin_feat || featLabel);
  const skillNames = (bg.skill_proficiencies || []).map(localizeSkill);
  const bonusParts = Object.entries(bg.ability_bonuses || {}).map(
    ([stat, val]) => `${localizeStat(stat)} ${formatSigned(val)}`,
  );
  const lines = [
    skillNames.length ? `- **赠送技能熟练**：${skillNames.join("、")}` : "",
    featLabel ? `- **绑定起源专长**：${featLabel}` : "",
    bonusParts.length ? `- **推荐属性侧重**：${bonusParts.join("、")}` : "",
    featInfo.description ? `\n${featInfo.description}` : "",
  ].filter(Boolean);
  return {
    label,
    metadata: ["D&D 2024 出身背景", skillNames.join(" · ")].filter(Boolean),
    description: lines.join("\n"),
  };
}

export function getClassTooltip(rawClass, classDef = null) {
  if (!rawClass) return { label: "", description: "", metadata: [] };
  const trimmed = String(rawClass).trim();
  const enKey =
    Object.keys(CLASS_GLOSSARY).find(
      (k) => k.toLowerCase() === trimmed.toLowerCase() || CLASS_GLOSSARY[k].label === trimmed,
    ) || trimmed;
  const entry = CLASS_GLOSSARY[enKey];
  const label = classDef?.name_display || entry?.label || localizeClassName(trimmed);
  const saves = (classDef?.save_proficiencies || []).map(localizeStat);
  const skillChoices = (classDef?.skill_choices || []).map(localizeSkill);
  const extraLines = [
    entry?.description || "",
    saves.length ? `- **豁免熟练**：${saves.join("、")}` : "",
    skillChoices.length
      ? `- **可选职业技能（选 ${classDef?.skills_to_choose || 2} 项）**：${skillChoices.join("、")}`
      : "",
    classDef?.custom_purchase_budget_gp
      ? `- **起始自购预算**：${classDef.custom_purchase_budget_gp} 金币`
      : "",
  ].filter(Boolean);
  return {
    label,
    metadata: [entry?.meta].filter(Boolean),
    description: extraLines.join("\n"),
  };
}

export function getWeaponPropertyTooltip(rawProp) {
  if (!rawProp) return { label: "", description: "", metadata: [] };
  const trimmed = String(rawProp).trim();
  const entry = _WEAPON_PROP_BY_LOOKUP[trimmed] || _WEAPON_PROP_BY_LOOKUP[normalizeLookupKey(trimmed)];
  return {
    label: entry?.label || trimmed,
    metadata: entry ? ["武器词条规则"] : [],
    description: entry?.description || "",
  };
}

export function getSpellTooltipProps(spell = {}) {
  const label = spell.name_display || spell.name || "";
  const description = spell.description_display || spell.description || spell.desc || "";
  const extra = spell.higher_levels || spell.higherLevels || "";
  const castingTime = spell.casting_time || spell.castingTime || "";
  const metadata = [
    Number(spell.level) === 0 ? "戏法" : spell.level != null ? `${spell.level} 环` : "",
    spell.school_display || spell.school,
    castingTime && `施法时间：${castingTime}`,
    spell.range && `距离：${spell.range}`,
    spell.duration && `持续：${spell.duration}`,
    spell.components && `成分：${spell.components}`,
    spell.concentration && "需要专注",
    spell.ritual && "仪式",
  ].filter(Boolean);
  return { label, description, metadata, extra };
}

export function getTermTooltip(term, customLabel = "") {
  const trimmed = String(term || "").trim();
  const entry =
    _TERM_BY_LOOKUP[trimmed] ||
    _TERM_BY_LOOKUP[normalizeLookupKey(trimmed)] ||
    _WEAPON_PROP_BY_LOOKUP[trimmed] ||
    _SPECIES_TRAIT_BY_LOOKUP[trimmed] ||
    _ORIGIN_FEAT_BY_LOOKUP[trimmed] ||
    _LEVEL_UP_FEAT_BY_LOOKUP[trimmed] ||
    _LEVEL_UP_FEAT_BY_LOOKUP[normalizeLookupKey(trimmed)];
  if (entry) {
    return {
      label: customLabel || entry.label || trimmed,
      metadata: [entry.categoryLabel || "D&D 2024 规则术语"],
      description: entry.description || "",
    };
  }
  const skillKey = resolveSkillKey(trimmed);
  if (SKILL_GLOSSARY[skillKey]) {
    const s = getSkillTooltip(skillKey);
    return { ...s, label: customLabel || s.label };
  }
  return { label: customLabel || trimmed, metadata: [], description: "" };
}

export const LEVEL_UP_FEAT_GLOSSARY = {
  "War Caster": {
    label: "战地施法者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 战地施法者（4级+，需施法能力）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **专注大师**：因受伤害而进行维持法术**专注**的体质豁免时具有**优势**。\n- **持盾施法**：双手持握武器或盾牌时仍可执行法术的姿势成分。\n- **反应施法**：敌人离开你的触及触发借机攻击时，你可用**反应**改为对其施展一道施法时间为1动作且仅以该生物为目标的法术。",
  },
  Resilient: {
    label: "强韧",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 强韧（4级+）**\n\n- **属性提升**：选择一项你尚未具备豁免熟练的属性，该属性 +1（上限20）。\n- **豁免熟练**：你立即获得该属性的**豁免检定**熟练。",
  },
  "Great Weapon Master": {
    label: "巨武器大师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 巨武器大师（4级+）**\n\n- **属性提升**：力量 +1（上限20）。\n- **重武精通**：在自己回合执行攻击动作并以具有**重型**词条的武器命中时，额外造成等同你**熟练加值**的伤害。\n- **顺势斩**：当你用近战武器打出**重击**或将生物降至0生命值时，可立即用**附赠动作**再发动一次近战武器攻击。",
  },
  Sharpshooter: {
    label: "神射手",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 神射手（4级+）**\n\n- **属性提升**：敏捷 +1（上限20）。\n- **无视掩护**：你的远程武器攻击无视**半掩护**与**四分之三掩护**。\n- **近身与超距射击**：在未失能敌人5尺内进行远程攻击不承受劣势，且攻击常规射程以外、最大射程以内的目标也不承受劣势。",
  },
  "Dual Wielder": {
    label: "双持客",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 双持客（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **强化双持**：当你持**轻型**武器发动攻击后，可用**附赠动作**以另一手任意不具双手词条的近战武器发动一次额外攻击（不加正属性调整值至伤害，除非为负）。\n- **疾速拔剑**：每次原本只能拔出或收起一把武器时，你可同时拔出或收起两把非双手武器。",
  },
  Sentinel: {
    label: "哨兵",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 哨兵（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **寸步难行**：你的借机攻击命中生物时，该生物在本回合余下时间内移动速度变为 0。\n- **护卫反击**：5尺内生物执行**撤离**动作，或攻击除你以外的目标时，你可用**反应**对其发动一次近战攻击。",
  },
  "Polearm Master": {
    label: "长柄武器大师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 长柄武器大师（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **柄端追击**：使用长棍、长矛、长柄刃、斩马刀或长枪执行攻击动作后，可用**附赠动作**以武器柄端发动近战攻击（1d4 钝击伤害）。\n- **迎击刺杀**：当敌人进入你所持上述长柄武器的触及范围时，你可用**反应**对其发动一次近战攻击。",
  },
  "Defensive Duelist": {
    label: "防御决斗者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 防御决斗者（4级+）**\n\n- **属性提升**：敏捷 +1（上限20）。\n- **招架卸力**：当你持握**灵巧**近战武器并被近战攻击命中时，可用**反应**将你的**熟练加值**加入对抗近战攻击的护甲等级（AC），持续至你的下回合开始（有可能令本次攻击改为失手）。",
  },
  "Mage Slayer": {
    label: "巫师杀手",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 巫师杀手（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **破法者**：当你对正在维持法术**专注**的生物造成伤害时，该生物因此进行的体质豁免承受**劣势**。\n- **心智壁垒**：当你在智力、感知或魅力豁免中失败时，可选择改为直接成功（每次短休或长休后恢复1次使用机会）。",
  },
  "Fey Touched": {
    label: "妖精触碰",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 妖精触碰（4级+）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **妖精秘法**：立即习得并始终准备二环法术《**迷踪步**》（并可在冒险中与 DM 协定一道一环预言或惑控法术）；每次长休可不消耗法术位免费施展一次，也可用法术位正常施展。",
  },
  "Shadow Touched": {
    label: "暗影触碰",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 暗影触碰（4级+）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **暗影秘法**：立即习得并始终准备二环法术《**隐形术**》（并可在冒险中与 DM 协定一道一环幻术或死灵法术）；每次长休可不消耗法术位免费施展一次，也可用法术位正常施展。",
  },
  Telekinetic: {
    label: "念动高手",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 念动高手（4级+）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **无形之手**：自动习得戏法《**法师之手**》（无需言语与姿势成分且手掌隐形，若原本已会则距离增加30尺）。\n- **念力推拉**：可用**附赠动作**迫使30尺内一名可见生物进行力量豁免，失败则被你沿直线推开或拉近5尺。",
  },
  "Inspiring Leader": {
    label: "鼓舞领袖",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 鼓舞领袖（4级+）**\n\n- **属性提升**：感知或魅力 +1（上限20）。\n- **战前激励**：每次完成**短休**或**长休**时，你可发表演说或奏乐鼓舞至多6名盟友（含你自己），每人获得等同“你的角色等级 + 所选属性调整值”点**临时生命值**。",
  },
  Observant: {
    label: "明察秋毫",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 明察秋毫（4级+）**\n\n- **属性提升**：智力或感知 +1（上限20）。\n- **敏锐洞察**：自动强化你的**察觉**（或**洞悉**）——若未熟练则获得熟练，若已熟练则升级为**专精**。\n- **快速搜索**：你可以用**附赠动作**执行**搜索**动作。",
  },
  "Keen Mind": {
    label: "敏锐心灵",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 敏锐心灵（4级+）**\n\n- **属性提升**：智力 +1（上限20）。\n- **渊博学识**：自动强化一项学识调查技能（调查、奥秘、历史、自然或宗教）——若已熟练则升级为**专精**，否则获得熟练。\n- **快速研究**：你可以用**附赠动作**执行**研究**动作。",
  },
  Actor: {
    label: "演员",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 演员（4级+）**\n\n- **属性提升**：魅力 +1（上限20）。\n- **千面伪装**：假扮他人身份时进行的魅力（**欺瞒**与**表演**）检定具有**优势**。\n- **拟声**：能够惟妙惟肖地模仿听过的他人嗓音或野兽声响。",
  },
  Speedy: {
    label: "疾行客",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 疾行客（4级+）**\n\n- **属性提升**：敏捷或体质 +1（上限20）。\n- **健步如飞**：你的移动速度永久提升 **10 尺**。\n- **灵巧穿行**：执行疾走动作时穿过困难地形不消耗额外移动力，且针对你的借机攻击检定具有**劣势**。",
  },
  "Medium Armor Master": {
    label: "中甲大师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 中甲大师（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **灵巧披甲**：穿戴中型护甲且敏捷达到16或更高时，中甲计算护甲等级（AC）的敏捷调整值上限从 +2 提升为 **+3**。",
  },
  "Heavy Armor Master": {
    label: "重甲大师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 重甲大师（4级+）**\n\n- **属性提升**：力量或体质 +1（上限20）。\n- **钢铁壁垒**：穿戴重型护甲被攻击命中时，你受到的任何钝击、穿刺与挥砍伤害减免等同你**熟练加值**的数值。",
  },
  Athlete: {
    label: "运动精英",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 运动精英（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **飞檐走壁**：获得等同你移动速度的**攀爬速度**；从**倒地**状态起身仅需消耗 5 尺移动力；助跑起跳前仅需移动 5 尺。",
  },
  Charger: {
    label: "冲锋手",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 冲锋手（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **进阶疾走**：执行**疾走**动作时，本回合额外多获得 10 尺移动力。\n- **破阵冲锋**：向目标直线移动至少 10 尺后立即近战命中时，可选择额外造成 `1d8` 伤害或将目标沿直线推离 10 尺（每回合一次）。",
  },
  Chef: {
    label: "大厨",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 大厨（4级+）**\n\n- **属性提升**：体质或感知 +1（上限20），并获得**厨师工具**熟练。\n- **大补食膳**：短休时烹调餐点，令消耗生命骰回血的伙伴额外多恢复 `1d8` 生命。\n- **应急零嘴**：长休后或花1小时可制作等同**熟练加值**份零嘴，以**附赠动作**食用可获得等同熟练加值点**临时生命值**。",
  },
  "Crossbow Expert": {
    label: "强弩专家",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 强弩专家（4级+）**\n\n- **属性提升**：敏捷 +1（上限20）。\n- **无视装填**：持弩攻击时无视**装填**词条，且即使没有空手也能装填弹药。\n- **抵近与双持射击**：在未失能敌人5尺内以弩射击不承受劣势；以轻型弩发动副手额外攻击时可将正敏捷调整值加入伤害。",
  },
  Crusher: {
    label: "粉碎者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 粉碎者（4级+）**\n\n- **属性提升**：力量或体质 +1（上限20）。\n- **重锤震退**：每回合一次造成钝击伤害时，可将体型不超过自身大一级的目标推向5尺内一处未占据空间。\n- **强化重击**：对生物打出钝击**重击**后，直至你下回合开始前，所有针对该生物的攻击检定均具**优势**。",
  },
  Durable: {
    label: "耐性",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 耐性（4级+）**\n\n- **属性提升**：体质 +1（上限20）。\n- **悍不畏死**：你进行的**死亡豁免**检定具有**优势**。\n- **高速恢复**：你可以用**附赠动作**消耗 1 枚剩余**生命骰**，立即掷骰恢复等量生命值。",
  },
  "Elemental Adept": {
    label: "元素掌控",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 元素掌控（4级+，需施法能力）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **能量穿透**：从强酸、寒冷、火焰、闪电或雷鸣中选定一种元素——你施展的法术无视该类型的伤害抗性，且该类型法术伤害骰掷出 1 时均视作 2。",
  },
  Grappler: {
    label: "擒抱者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 擒抱者（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **连擒带打**：每回合一次在攻击动作中以徒手打击命中生物时，可同时造成徒手伤害并尝试擒抱。\n- **锁拿压制**：你对被你擒抱的目标发动攻击具有**优势**，且拖拽受擒目标移动时不消耗额外移动力。",
  },
  "Heavily Armored": {
    label: "重甲运用",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 重甲运用（4级+）**\n\n- **属性提升**：力量或体质 +1（上限20）。\n- **护甲受训**：你获得**重型护甲**受训。",
  },
  "Lightly Armored": {
    label: "轻甲运用",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 轻甲运用（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **护甲受训**：你获得**轻型护甲**与**盾牌**受训。",
  },
  "Moderately Armored": {
    label: "中甲运用",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 中甲运用（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **护甲受训**：你获得**中型护甲**受训。",
  },
  "Martial Weapon Training": {
    label: "军用武器训练",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 军用武器训练（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **百兵纯熟**：你获得全部**军用武器**的熟练。",
  },
  "Mounted Combatant": {
    label: "骑乘战斗",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 骑乘战斗（4级+）**\n\n- **属性提升**：力量、敏捷或感知 +1（上限20）。\n- **铁骑突击**：骑乘时对体型小于坐骑且未骑乘的目标发动近战攻击具有**优势**；坐骑面对减半敏捷豁免时成功无伤、失败减半；你可用反应代替坐骑承受攻击。",
  },
  Piercer: {
    label: "穿刺者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 穿刺者（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **精准贯刺**：每回合一次以攻击造成穿刺伤害时可重掷其中一枚伤害骰（须采用新结果）；打出穿刺**重击**时额外多掷一枚该武器伤害骰计入伤害。",
  },
  Poisoner: {
    label: "毒师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 毒师（4级+）**\n\n- **属性提升**：敏捷或智力 +1（上限20），获得**毒药工具**熟练。\n- **剧毒调配**：你造成的毒素伤害无视毒素抗性；耗时1小时与50金币材料可酿制等同熟练加值剂强效毒素（附赠动作涂抹，命中迫使体质豁免否则受 `2d8` 毒素伤害并**中毒**）。",
  },
  "Ritual Caster": {
    label: "仪式施法者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 仪式施法者（4级+）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **秘仪卷宗**：始终准备数量等于你**熟练加值**的一环**仪式**法术；每次长休一次，你可以法术原本施法时间（无需额外加10分钟）快速施展其中一道仪式法术。",
  },
  "Shield Master": {
    label: "盾牌大师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 盾牌大师（4级+）**\n\n- **属性提升**：力量 +1（上限20）。\n- **猛力盾击**：持盾在攻击动作中近战命中5尺内生物后可立即用盾猛击，迫使其力量豁免，失败则被推离5尺或陷入**倒地**。\n- **举盾格挡**：面对成功减半的敏捷豁免成功时，可用**反应**免受全部伤害。",
  },
  "Skill Expert": {
    label: "技艺专家",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 技艺专家（4级+）**\n\n- **属性提升**：任选一项属性 +1（上限20）。\n- **精益求精**：获得一项新的技能熟练，并将你已熟练的一项技能提升为**专精**（双倍熟练加值）。",
  },
  Skulker: {
    label: "隐伏者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 隐伏者（4级+）**\n\n- **属性提升**：敏捷 +1（上限20）。\n- **暗影潜伏**：获得 10 尺**盲视**；战斗中执行**躲藏**动作时的隐匿检定具有**优势**；且处于躲藏状态发动攻击若失手不会暴露位置。",
  },
  Slasher: {
    label: "劈砍者",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 劈砍者（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **断筋重创**：每回合一次以攻击对生物造成挥砍伤害时，令其速度减少 10 尺至你下回合开始；打出挥砍**重击**后，直至你下回合开始前该目标所有攻击检定承受**劣势**。",
  },
  "Spell Sniper": {
    label: "法术射手",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 法术射手（4级+，需施法能力）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **精准远射**：你的法术攻击无视半掩护与四分之三掩护；紧邻敌人5尺内远程法术攻击不承受劣势；且距离至少10尺并需攻击检定的法术施法距离增加 **60 尺**。",
  },
  Telepathic: {
    label: "心灵感应",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 心灵感应（4级+）**\n\n- **属性提升**：智力、感知或魅力 +1（上限20）。\n- **传心与探知**：可向60尺内可见且通晓至少一门语言的生物心灵传音；自动习得并始终准备《**侦测思想**》（无需法术成分，每长休可不消耗法术位免费施展一次）。",
  },
  "Weapon Master": {
    label: "武器大师",
    categoryLabel: "D&D 2024 通用专长",
    description:
      "**通用专长 · 武器大师（4级+）**\n\n- **属性提升**：力量或敏捷 +1（上限20）。\n- **精通解锁**：选择一种你已具备熟练的简易或军用武器，解锁其**武器精通**词条（每次完成长休可更换所选武器种类）。",
  },
  "Boon of Combat Prowess": {
    label: "战技恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 战技恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **必中之击**：当你发动攻击检定失手时，可选择将其直接改为命中（一旦使用，在你的下个回合开始时自动恢复）。",
  },
  "Boon of Dimensional Travel": {
    label: "次元行者恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 次元行者恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **瞬步闪现**：每当你执行**攻击**动作或**魔法**动作后，可立即传送至多 30 尺至你可见的一处未占据空间。",
  },
  "Boon of Fortitude": {
    label: "坚毅恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 坚毅恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **不朽体魄**：你的生命值上限立即额外增加 **40 点**；且每回合你首次恢复生命值时，额外多恢复等同你体质调整值的生命值。",
  },
  "Boon of Irresistible Offense": {
    label: "破军恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 破军恩惠（19级+）**\n\n- **属性突破**：力量或敏捷 +1（上限突破至 **30**）。\n- **无视抗性**：你造成的钝击、穿刺与挥砍伤害无视目标的伤害抗性；且攻击检定投出自然20时，额外造成等同所选属性分值的伤害。",
  },
  "Boon of Skill": {
    label: "百巧恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 百巧恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **全知全能**：你立即获得全部 **18 项技能**的熟练，并将其中一项技能升级为**专精**。",
  },
  "Boon of Speed": {
    label: "神速恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 神速恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **疾风步**：你的移动速度永久提升 **30 尺**，且可用**附赠动作**执行撤离并同时解除自身的受擒或束缚状态。",
  },
  "Boon of Spell Recall": {
    label: "回法恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 回法恩惠（19级+，需施法能力）**\n\n- **属性突破**：智力、感知或魅力 +1（上限突破至 **30**）。\n- **法术回响**：当你用 1 至 4 环法术位施展法术时投 1d4，若掷出数值等于所耗法术位的环阶，该法术位不会被消耗。",
  },
  "Boon of Truesight": {
    label: "真知恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 真知恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **真实视觉**：你获得 60 尺范围的**真实视觉**，可看穿魔法黑暗、隐形生物、视觉幻象与变形生物的原形。",
  },
  "Boon of Energy Resistance": {
    label: "能量抗性恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 能量抗性恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **双元抗性与重导**：自选两种元素/能量伤害获得抗性（长休可更换）；受到所选类型伤害时可用**反应**将 `2d12 + 体质调整值` 的同类型伤害重导给60尺内另一可见生物（敏捷豁免）。",
  },
  "Boon of Fate": {
    label: "扭曲命运恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 扭曲命运恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **时来运转**：当你或60尺内另一生物进行D20检定后，可投掷 `2d4` 将结果作为加值或减值附加于该检定（掷先攻、短休或长休后恢复）。",
  },
  "Boon of Recovery": {
    label: "强力恢复恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 强力恢复恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **背水一战与生机池**：生命值将降至0时可改为降至1并立即恢复生命上限一半（每长休一次）；且拥有10枚d10治疗池，可用**附赠动作**消耗任意枚恢复生命（长休全恢复）。",
  },
  "Boon of the Night Spirit": {
    label: "暗夜精魂恩惠",
    categoryLabel: "D&D 2024 传奇恩惠专长",
    description:
      "**传奇恩惠专长 · 暗夜精魂恩惠（19级+）**\n\n- **属性突破**：任选一项属性 +1（上限突破至 **30**）。\n- **幽影化身**：身处微光或黑暗中时，你具有除心灵与光耀外一切伤害的抗性，且可用**附赠动作**进入**隐形**状态（执行动作、附赠动作或反应后结束）。",
  },
};

const _LEVEL_UP_FEAT_BY_LOOKUP = Object.fromEntries(
  Object.entries(LEVEL_UP_FEAT_GLOSSARY).flatMap(([en, entry]) => [
    [en, entry],
    [en.replace(" ", "-"), entry],
    [normalizeLookupKey(en), entry],
    [normalizeLookupKey(en.replace(" ", "-")), entry],
    [entry.label, entry],
  ]),
);

export { SKILL_LABELS };
