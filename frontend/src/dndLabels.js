export const STATS = ["strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"];

export function formatLlmHealthMessage(health) {
  if (!health || health.ready) return "";
  if (health.reason === "cli_not_found") return "模型连接失败：未找到所选 Coding Agent CLI，请检查命令或 PATH。";
  if (health.reason === "cli_probe_failed") return "模型连接失败：CLI 无法正常启动，请检查本机安装。";
  if (!health.configured) return "模型档案尚未完整配置，请补全 Base URL、模型名称和 API Key。";
  if (Number(health.status_code) === 401) return "模型连接失败：API Key 无效或已被服务拒绝。";
  if (health.status_code) return `模型连接失败（HTTP ${health.status_code}），请检查服务地址和模型档案。`;
  return "暂时无法验证模型连接，请检查模型服务是否可访问。";
}

export const MODEL_PROVIDER_LABELS = {
  "openai-compatible": "直连 API（OpenAI 兼容 · 低延迟流式）",
  "codex-cli": "Codex CLI（热驻留加速 · 复用订阅额度）",
  "antigravity-cli": "Antigravity CLI（热驻留 ACP · Google AI Plan）",
  "claude-code": "Claude Code CLI（复用订阅额度）",
  "gemini-cli": "Gemini CLI（复用 Google 登录额度）",
  "opencode-cli": "OpenCode CLI（本机多模型代理）",
};

export const DEFAULT_CLI_COMMANDS = {
  "codex-cli": "codex",
  "antigravity-cli": "agy",
  "claude-code": "claude",
  "gemini-cli": "gemini",
  "opencode-cli": "opencode",
};

export const DIRECT_API_PRESETS = [
  {
    id: "deepseek",
    label: "DeepSeek 官方",
    base_url: "https://api.deepseek.com/v1",
    model_name: "deepseek-chat",
    requires_key: true,
  },
  {
    id: "openai",
    label: "OpenAI 官方",
    base_url: "https://api.openai.com/v1",
    model_name: "gpt-5.4",
    requires_key: true,
  },
  {
    id: "gemini",
    label: "Google Gemini API",
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    model_name: "gemini-2.5-pro",
    requires_key: true,
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    base_url: "https://openrouter.ai/api/v1",
    model_name: "anthropic/claude-sonnet-4.5",
    requires_key: true,
  },
  {
    id: "siliconflow",
    label: "硅基流动",
    base_url: "https://api.siliconflow.cn/v1",
    model_name: "deepseek-ai/DeepSeek-V3",
    requires_key: true,
  },
  {
    id: "ollama",
    label: "本地 Ollama / vLLM",
    base_url: "http://127.0.0.1:11434/v1",
    model_name: "qwen2.5:32b",
    requires_key: false,
  },
];

export const ADVENTURE_SCALE_FILTERS = [
  { id: "all", label: "全部模组" },
  { id: "small", label: "短篇 (1-2章)" },
  { id: "medium", label: "中篇 (3-5章)" },
  { id: "large", label: "长篇战役 (6-10章)" },
  { id: "improv", label: "DM 即兴开场" },
];

export const CODEX_DEFAULT_MODEL = "gpt-5.6-terra";
export const CODEX_DEFAULT_REASONING_EFFORT = "high";
export const CODEX_REASONING_EFFORTS = ["low", "medium", "high", "xhigh", "max", "ultra"];

export const ANTIGRAVITY_DEFAULT_MODEL = "gemini-4-neon";
export const ANTIGRAVITY_DEFAULT_REASONING_EFFORT = "high";
export const ANTIGRAVITY_REASONING_EFFORTS = ["low", "medium", "high", "xhigh"];
export const ANTIGRAVITY_MODEL_PRESETS = [
  { id: "gemini-4-neon", label: "Gemini 4 Neon（旗舰推理）", effort: "high" },
  { id: "gemini-4-carbon", label: "Gemini 4 Carbon（前沿主力）", effort: "high" },
  { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen（高速响应）", effort: "medium" },
  { id: "gemini-helium", label: "Gemini Helium（轻量极速）", effort: "low" },
  { id: "gemini-pro-orchestrator-neon", label: "Orchestrator (Neon)", effort: "high" },
  { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5", effort: "medium" },
  { id: "claude-opus-5-5", label: "Claude Opus 5.5", effort: "medium" },
];

export const EMPTY_LLM_DRAFT = {
  profile_id: "",
  profile_label: "",
  provider: "codex-cli",
  model_name: CODEX_DEFAULT_MODEL,
  reasoning_effort: CODEX_DEFAULT_REASONING_EFFORT,
  base_url: "",
  api_key: "",
  cli_command: "codex",
  cli_timeout_s: 300,
};

export const STAT_LABELS = {
  strength: "力量",
  dexterity: "敏捷",
  constitution: "体质",
  intelligence: "智力",
  wisdom: "感知",
  charisma: "魅力",
};

export const STAT_SHORT_LABELS = {
  strength: "STR",
  dexterity: "DEX",
  constitution: "CON",
  intelligence: "INT",
  wisdom: "WIS",
  charisma: "CHA",
};

export const SKILL_LABELS = {
  acrobatics: "杂技",
  animal_handling: "驯兽",
  arcana: "奥秘",
  athletics: "运动",
  deception: "欺瞒",
  history: "历史",
  insight: "洞悉",
  intimidation: "威吓",
  investigation: "调查",
  medicine: "医药",
  nature: "自然",
  perception: "察觉",
  performance: "表演",
  persuasion: "游说",
  religion: "宗教",
  sleight_of_hand: "巧手",
  stealth: "隐匿",
  survival: "求生",
};

export const SIDE_LABELS = { party: "队伍", enemy: "敌方", ally: "友方" };
export const AI_GENERATED_ADVENTURE_ID = "adv-ai-generated";
export const CUSTOM_OPENING_ADVENTURE_ID = "adv-custom-opening";

export const CLASS_RESOURCE_NAME_LABELS = {
  "Wild Shape": "荒野形态",
  "Second Wind": "回气",
  "Action Surge": "动作如潮",
  "Indomitable": "不屈",
  "Lay on Hands": "圣疗之手",
  "Channel Divinity": "引导神力",
  "Rage": "狂暴",
  "Sorcery Points": "术法点",
  "Focus Points": "专注点",
  "Ki Points": "专注点",
  "Bardic Inspiration": "吟游激励",
  "Favored Enemy": "宿敌（猎人印记）",
  "Innate Sorcery": "先天术法",
  "Arcane Recovery": "奥术回想",
  "Uncanny Metabolism": "非凡代谢",
  "Sorcerous Restoration": "术法复苏",
  "Magical Cunning": "秘法回流",
  "Contact Patron": "联络宗主",
  "Divine Intervention": "神圣干预",
  "Divine Smite": "至圣斩（免费施法）",
  "Find Steed": "寻获坐骑（免费施法）",
  "Tireless": "不倦",
  "Nature's Veil": "自然面纱",
  "Stroke of Luck": "幸运一击",
  "Superiority Dice": "卓越骰",
  "Psionic Energy Dice": "灵能骰",
};

export const SUBCLASS_NAME_LABELS = {
  "Path of the Berserker": "狂战士道途",
  "path-of-the-berserker": "狂战士道途",
  "Path of the Wild Heart": "兽心道途",
  "path-of-the-wild-heart": "兽心道途",
  "Path of the World Tree": "世界树道途",
  "path-of-the-world-tree": "世界树道途",
  "Path of the Zealot": "狂热者道途",
  "path-of-the-zealot": "狂热者道途",
  "College of Dance": "舞蹈学院",
  "college-of-dance": "舞蹈学院",
  "College of Glamour": "魅心学院",
  "college-of-glamour": "魅心学院",
  "College of Lore": "逸闻学院",
  "college-of-lore": "逸闻学院",
  "College of Valor": "勇气学院",
  "college-of-valor": "勇气学院",
  "Life Domain": "生命领域",
  "life-domain": "生命领域",
  "Light Domain": "光明领域",
  "light-domain": "光明领域",
  "Trickery Domain": "诡术领域",
  "trickery-domain": "诡术领域",
  "War Domain": "战争领域",
  "war-domain": "战争领域",
  "Circle of the Land": "大地结社",
  "circle-of-the-land": "大地结社",
  "Circle of the Moon": "月亮结社",
  "circle-of-the-moon": "月亮结社",
  "Circle of the Sea": "海洋结社",
  "circle-of-the-sea": "海洋结社",
  "Circle of the Stars": "星辰结社",
  "circle-of-the-stars": "星辰结社",
  "Battle Master": "战斗大师",
  "battle-master": "战斗大师",
  "Champion": "勇士",
  "champion": "勇士",
  "Eldritch Knight": "奥法骑士",
  "eldritch-knight": "奥法骑士",
  "Psi Warrior": "灵能武士",
  "psi-warrior": "灵能武士",
  "Warrior of Mercy": "命流武者",
  "warrior-of-mercy": "命流武者",
  "Warrior of Shadow": "暗影武者",
  "warrior-of-shadow": "暗影武者",
  "Warrior of the Elements": "四象武者",
  "warrior-of-the-elements": "四象武者",
  "Warrior of the Open Hand": "散打武者",
  "warrior-of-the-open-hand": "散打武者",
  "Oath of Devotion": "奉献之誓",
  "oath-of-devotion": "奉献之誓",
  "Oath of Glory": "荣耀之誓",
  "oath-of-glory": "荣耀之誓",
  "Oath of the Ancients": "古贤之誓",
  "oath-of-the-ancients": "古贤之誓",
  "Oath of Vengeance": "复仇之誓",
  "oath-of-vengeance": "复仇之誓",
  "Beast Master": "驯兽师",
  "beast-master": "驯兽师",
  "Fey Wanderer": "妖精漫游者",
  "fey-wanderer": "妖精漫游者",
  "Gloom Stalker": "幽域追猎者",
  "gloom-stalker": "幽域追猎者",
  "Hunter": "猎人",
  "hunter": "猎人",
  "Arcane Trickster": "诡术师",
  "arcane-trickster": "诡术师",
  "Assassin": "刺客",
  "assassin": "刺客",
  "Soulknife": "魂刃",
  "soulknife": "魂刃",
  "Thief": "盗贼",
  "thief": "盗贼",
  "Aberrant Sorcery": "畸变术法",
  "aberrant-sorcery": "畸变术法",
  "Clockwork Sorcery": "时械术法",
  "clockwork-sorcery": "时械术法",
  "Draconic Sorcery": "龙族术法",
  "draconic-sorcery": "龙族术法",
  "Wild Magic Sorcery": "狂野术法",
  "wild-magic-sorcery": "狂野术法",
  "Archfey Patron": "至高妖精宗主",
  "archfey-patron": "至高妖精宗主",
  "Celestial Patron": "天界宗主",
  "celestial-patron": "天界宗主",
  "Fiend Patron": "邪魔宗主",
  "fiend-patron": "邪魔宗主",
  "Great Old One Patron": "旧日支配者宗主",
  "great-old-one-patron": "旧日支配者宗主",
  "Abjurer": "防护师",
  "abjurer": "防护师",
  "Diviner": "预言师",
  "diviner": "预言师",
  "Evoker": "塑能师",
  "evoker": "塑能师",
  "Illusionist": "幻术师",
  "illusionist": "幻术师",
};

export const SPELL_VARIANT_LABELS = {
  "Arid Land": "干旱之地",
  "Polar Land": "极寒之地",
  "Temperate Land": "温带之地",
  "Tropical Land": "热带之地",
  "Arid": "干旱之地",
  "Polar": "极寒之地",
  "Temperate": "温带之地",
  "Tropical": "热带之地",
};

export const CLASS_NAME_LABELS = {
  Artificer: "奇械师",
  Barbarian: "野蛮人",
  Bard: "吟游诗人",
  Cleric: "牧师",
  Druid: "德鲁伊",
  Fighter: "战士",
  Monk: "武僧",
  Paladin: "圣武士",
  Ranger: "游侠",
  Rogue: "游荡者",
  Sorcerer: "术士",
  Warlock: "邪术师",
  Wizard: "法师",
};

export const SPECIES_NAME_LABELS = {
  Human: "人类",
  Elf: "精灵",
  Dwarf: "矮人",
  Halfling: "半身人",
  Aasimar: "阿斯莫",
  Dragonborn: "龙裔",
  Gnome: "侏儒",
  Goliath: "歌利亚",
  Orc: "兽人",
  Tiefling: "提夫林",
};

export const BACKGROUND_NAME_LABELS = {
  Acolyte: "侍祭",
  Criminal: "罪犯",
  Entertainer: "艺人",
  Farmer: "农夫",
  Sage: "贤者",
  Soldier: "士兵",
  Wayfarer: "浪人",
  Artisan: "工匠",
  Charlatan: "骗子",
  Guard: "守卫",
  Guide: "向导",
  Hermit: "隐士",
  Merchant: "商人",
  Noble: "贵族",
  Sailor: "水手",
  Scribe: "抄写员",
};

export const ORIGIN_FEAT_LABELS = {
  Alert: "警觉",
  Crafter: "工匠",
  Lucky: "幸运",
  Musician: "音乐家",
  "Magic Initiate (Cleric)": "魔法学徒（牧师）",
  "Magic Initiate (Druid)": "魔法学徒（德鲁伊）",
  "Magic Initiate (Wizard)": "魔法学徒（法师）",
  "Savage Attacker": "狂野攻击手",
  Skilled: "技艺娴熟",
  Tough: "坚韧",
  Healer: "医者",
  "Magic Initiate": "魔法学徒",
  "Tavern Brawler": "酒馆斗殴者",
};

export const LEVEL_UP_FEAT_LABELS = {
  "War Caster": "战地施法者",
  Resilient: "强韧",
  "Great Weapon Master": "巨武器大师",
  Sharpshooter: "神射手",
  "Dual Wielder": "双持客",
  Sentinel: "哨兵",
  "Polearm Master": "长柄武器大师",
  "Defensive Duelist": "防御决斗者",
  "Mage Slayer": "巫师杀手",
  "Fey Touched": "妖精触碰",
  "Shadow Touched": "暗影触碰",
  Telekinetic: "念动高手",
  "Inspiring Leader": "鼓舞领袖",
  Observant: "明察秋毫",
  "Keen Mind": "敏锐心灵",
  Actor: "演员",
  Speedy: "疾行客",
  "Medium Armor Master": "中甲大师",
  "Heavy Armor Master": "重甲大师",
  Athlete: "运动精英",
  Charger: "冲锋手",
  Chef: "大厨",
  "Crossbow Expert": "强弩专家",
  Crusher: "粉碎者",
  Durable: "耐性",
  "Elemental Adept": "元素掌控",
  "Fey-Touched": "妖精触碰",
  Grappler: "擒抱者",
  "Heavily Armored": "重甲运用",
  "Lightly Armored": "轻甲运用",
  "Martial Weapon Training": "军用武器训练",
  "Moderately Armored": "中甲运用",
  "Mounted Combatant": "骑乘战斗",
  Piercer: "穿刺者",
  Poisoner: "毒师",
  "Ritual Caster": "仪式施法者",
  "Shadow-Touched": "暗影触碰",
  "Shield Master": "盾牌大师",
  "Skill Expert": "技艺专家",
  Skulker: "隐伏者",
  Slasher: "劈砍者",
  "Spell Sniper": "法术射手",
  Telepathic: "心灵感应",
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
};

export const STAT_ABBREVIATION_TO_KEY = {
  str: "strength",
  dex: "dexterity",
  con: "constitution",
  int: "intelligence",
  wis: "wisdom",
  cha: "charisma",
};

export const SCENE_LABELS = {
  adventure_selection: "冒险选择",
  setup: "准备",
  preparation: "准备",
  exploration: "探索",
  social: "社交",
  combat: "战斗",
  encounter: "遭遇",
};

export const SIZE_LABELS = {
  tiny: "微型",
  small: "小型",
  medium: "中型",
  large: "大型",
  huge: "超大型",
  gargantuan: "巨型",
};

export const CREATURE_TYPE_LABELS = {
  aberration: "异怪",
  beast: "野兽",
  celestial: "天界生物",
  construct: "构装体",
  dragon: "龙类",
  elemental: "元素生物",
  fey: "妖精",
  fiend: "邪魔",
  giant: "巨人",
  humanoid: "人型生物",
  monstrosity: "怪异生物",
  ooze: "软泥怪",
  plant: "植物",
  undead: "不死生物",
};

export const ALIGNMENT_LABELS = {
  unaligned: "无阵营",
  lawful_good: "守序善良",
  lawful_neutral: "守序中立",
  lawful_evil: "守序邪恶",
  neutral_good: "中立善良",
  neutral: "绝对中立",
  neutral_evil: "中立邪恶",
  chaotic_good: "混乱善良",
  chaotic_neutral: "混乱中立",
  chaotic_evil: "混乱邪恶",
};

export const ATTACK_RESOLUTION_OPTIONS = [
  { value: "normal", label: "普通伤害" },
  { value: "nonlethal", label: "非致命" },
  { value: "capture", label: "俘获" },
];

export const POINT_BUY_COSTS = { 8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9 };
export const DEFAULT_STATS = { strength: 15, dexterity: 14, constitution: 13, intelligence: 12, wisdom: 10, charisma: 8 };

export const ABILITY_METHOD_LABELS = {
  point_buy: "27 点购点",
  standard_array: "标准数组",
  rolled: "4d6 去最低",
};

export const DEFEAT_STATE_LABELS = {
  active: "正常",
  unconscious: "昏迷",
  captured: "被俘",
  dead: "死亡",
};

export const CLASS_RECOMMENDED_STAT_ORDER = {
  Artificer: ["intelligence", "constitution", "dexterity", "wisdom", "charisma", "strength"],
  Barbarian: ["strength", "constitution", "dexterity", "wisdom", "charisma", "intelligence"],
  Bard: ["charisma", "dexterity", "constitution", "wisdom", "intelligence", "strength"],
  Cleric: ["wisdom", "constitution", "strength", "dexterity", "charisma", "intelligence"],
  Druid: ["wisdom", "constitution", "dexterity", "intelligence", "charisma", "strength"],
  Fighter: ["strength", "constitution", "dexterity", "wisdom", "charisma", "intelligence"],
  Monk: ["dexterity", "wisdom", "constitution", "strength", "charisma", "intelligence"],
  Paladin: ["strength", "charisma", "constitution", "wisdom", "dexterity", "intelligence"],
  Ranger: ["dexterity", "wisdom", "constitution", "strength", "charisma", "intelligence"],
  Rogue: ["dexterity", "constitution", "wisdom", "charisma", "intelligence", "strength"],
  Sorcerer: ["charisma", "constitution", "dexterity", "wisdom", "intelligence", "strength"],
  Warlock: ["charisma", "constitution", "dexterity", "wisdom", "intelligence", "strength"],
  Wizard: ["intelligence", "constitution", "dexterity", "wisdom", "charisma", "strength"],
};

export const recommendedStatsForClass = (className) => {
  const order = CLASS_RECOMMENDED_STAT_ORDER[className];
  if (!order) return { ...DEFAULT_STATS };
  return Object.fromEntries(order.map((stat, index) => [stat, [15, 14, 13, 12, 10, 8][index]]));
};

export const CREATOR_STEPS = [
  { id: "identity", label: "基础", subtitle: "等级、姓名、种族与出身背景" },
  { id: "build", label: "构筑", subtitle: "职业、六维属性、子职与技能" },
  { id: "equipment", label: "装备", subtitle: "起始套装或金币自购行囊" },
  { id: "spells", label: "法术", subtitle: "职业资源、法术位与法术准备" },
  { id: "review", label: "总览", subtitle: "核对完整角色卡并保存入册" },
];

export const EQUIPMENT_TYPE_LABELS = {
  currency: "货币",
  armor: "防具",
  shield: "盾牌",
  ammo: "弹药",
  ammunition: "弹药",
  book: "书籍",
  clothing: "服饰",
  evidence: "证物",
  clue: "线索",
  quest: "任务物品",
  quest_item: "任务物品",
  key: "钥匙",
  document: "文书",
  note: "字条",
  letter: "信件",
  treasure: "财宝",
  trinket: "饰品",
  wondrous: "奇物",
  wondrous_item: "奇物",
  magic: "魔法物品",
  magic_item: "魔法物品",
  kit: "工具包",
  container: "容器",
  rations: "口粮",
  focus: "法器",
  gear: "装备",
  misc: "杂项",
  pack: "套组",
  tool: "工具",
  weapon: "武器",
  potion: "药水",
  consumable: "消耗品",
  scroll: "卷轴",
};

export const EMPTY_PENDING_ITEM = { name: "", quantity: 1, reserved_cost_gp: 0, notes: "" };

export const EMPTY_CHAR = {
  level: 1,
  subclass_id: "",
  subclass_spell_variant: "",
  bonus_spells: [],
  ability_increases: {},
  expertise_skills: [],
  mystic_arcanum: {},
  name: "",
  gender_mode: "",
  gender_custom: "",
  appearance: "",
  personality: "",
  backstory: "",
  species: "Human",
  species_choices: {},
  feat_choices: {},
  background_name: "",
  origin_feat: "",
  class_name: "",
  starter_option_id: "",
  starter_choice_ids: {},
  equipment_mode: "starter_package",
  custom_purchase_items: {},
  custom_pending_item: { ...EMPTY_PENDING_ITEM },
  hp_max: 10,
  stats: { ...DEFAULT_STATS },
  ability_generation_method: "point_buy",
  ability_rolls: [],
  ability_pool: [],
  ability_assignments: {},
  skill_proficiencies: {},
  selectedCantrips: [],
  selectedSpells: [],
};

export const EMPTY_MON = {
  monster_id: "",
  name: "",
  size: "中型",
  creature_type: "野兽",
  alignment: "无阵营",
  challenge_rating: "1",
  ac: 10,
  hp_max: 10,
  initiative_bonus: 0,
  speed: 30,
  notes: "",
  traitsText: "",
  actionsText: "",
  reactionsText: "",
  bonusActionsText: "",
};

export const EMPTY_ACTIONS = {
  attack: {
    attacker_ref: "",
    attack_name: "",
    target_ref: "",
    attack_bonus: 0,
    damage_expression: "1d6",
    damage_type: "",
    resolution_mode: "normal",
  },
  spell: { caster_ref: "", spell_name: "", slot_level: 1 },
  skill: { actor_ref: "", skill_name: "", dc: 10, modifier: "" },
  save: { target_ref: "", save_name: "", dc: 10, modifier: "" },
  item: { user_ref: "", item_name: "", quantity: 1 },
};

export const EMPTY_ENCOUNTER_DRAFT = {
  enemy_names: "",
  enemy_hp: 10,
  enemy_ac: 10,
  monster_id: "",
  quantity: 1,
  custom_name: "",
  template_side: "enemy",
  hp_override: "",
  quick_enemy_name: "",
  quick_enemy_hp: 10,
  quick_enemy_ac: 10,
  quick_enemy_initiative_bonus: 0,
  quick_enemy_side: "enemy",
};

export const parseEntries = (text, prefix) =>
  text
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean)
    .map((description, i) => ({ name: `${prefix} ${i + 1}`, description }));

export const entriesToText = (entries = []) => entries.map((x) => x.description).join("\n");

export const localizeSceneText = (text = "") =>
  text.replace(
    /\b(adventure_selection|preparation|setup|exploration|social|combat|encounter)\b/g,
    (value) => SCENE_LABELS[value] || value,
  );

export const mapMessages = (history = [], timeline = []) => {
  const assistantEvents = timeline.filter((event) => event?.type === "assistant_response");
  let assistantEventIndex = 0;
  let visibleDialogueCount = 0;
  return history.reduce((items, m, chatIndex) => {
    if (m.kind === "tool_result") return items;
    const isDialogue = m.role === "user" || m.role === "assistant";
    if (isDialogue) {
      visibleDialogueCount += 1;
    }
    const assistantEvent = m.role === "assistant" ? assistantEvents[assistantEventIndex++] : null;
    items.push({
      index: items.length,
      chatIndex,
      visibleDialogueCount: isDialogue ? visibleDialogueCount : null,
      role: m.role,
      sender: m.role === "assistant" ? "dm" : m.role === "user" ? "player" : "system",
      text: m.role === "system" ? localizeSceneText(m.content) : m.content,
      turnStatus: String(assistantEvent?.payload?.turn_status || ""),
      narrativeMode: m.narrative_mode || "story",
      rollRecords: m.roll_records || [],
      rollRecordsRecorded: Boolean(m.roll_records_recorded),
    });
    return items;
  }, []);
};

export const EVENT_LABELS = {
  player_action: "玩家",
  assistant_response: "主持",
  scene_changed: "场景",
  chapter_recorded: "章节",
  dice_result: "骰点",
  hp_changed: "生命",
  attack_resolved: "攻击",
  skill_check: "技能",
  saving_throw: "豁免",
  spell_cast: "施法",
  item_used: "物品",
  turn_advanced: "回合",
  encounter_started: "遭遇",
  monster_template_saved: "模板记录",
  monster_spawned: "遭遇生成",
  short_rest_completed: "短休",
  long_rest_completed: "长休",
  death_save_rolled: "死亡豁免",
  exhaustion_updated: "力竭",
  inspiration_updated: "激励",
  character_leveled_up: "升级",
  level_up_granted: "升级资格",
};

export const SHOW_DM_ENCOUNTER_TEMPLATE_TOOLS = false;
export const SHOW_DM_CONTROLS_IN_PLAYER_SESSION = false;
export const SHOW_WORKFLOW_TRACE_IN_PLAYER_SESSION = false;

export const EVENT_SUMMARY_LABELS = {
  "Player action": "玩家行动",
  "DM response": "主持人叙事",
  SCENE_CHANGED: "场景切换",
  CHAPTER_RECORDED: "章节记录",
};

export const eventLabel = (t) => EVENT_LABELS[t] || "记录";

export const eventSummary = (event) => {
  const summary = EVENT_SUMMARY_LABELS[event?.summary] || event?.summary || eventLabel(event?.type);
  return event?.type === "scene_changed" ? localizeSceneText(summary) : summary;
};

export const eventContent = (event) => {
  const content = event?.content || "";
  return event?.type === "scene_changed" ? localizeSceneText(content) : content;
};

export const WORKFLOW_NODE_LABELS = {
  turn_started: "启动",
  prepare_turn: "准备",
  dm_step: "主持推演",
  execute_tool: "规则结算",
  check_mechanics: "机制核对",
  commit_turn: "回合提交",
  input_gate: "输入检查",
  plan_turn: "回合规划",
  route_phase: "路由",
  retrieve_rules: "规则检索",
  prepare_context: "上下文",
  draft_response: "草稿",
  execute_tools: "工具",
  validate_state: "校验",
  enforce_reply_length: "篇幅校正",
  finalize_turn: "收尾",
  rag_completed: "规则检索",
  tool_completed: "工具结果",
  validation_note: "校验备注",
  "agent.dm.entered": "主持接手",
  "agent.dm.tool_batch_serialized": "行动排队",
};

export const WORKFLOW_STATUS_LABELS = {
  started: "开始",
  completed: "完成",
  skipped: "跳过",
  blocked: "暂停",
  success: "成功",
  noted: "已记录",
  warning: "提醒",
  failed: "失败",
  error: "错误",
};

export const workflowNodeLabel = (nodeName) => WORKFLOW_NODE_LABELS[nodeName] || nodeName || "节点";
export const workflowStatusLabel = (status) => WORKFLOW_STATUS_LABELS[status] || status || "完成";

export const compactWorkflowMetadata = (metadata = {}) => {
  const fields = [];
  if (metadata.mode) fields.push(`模式: ${metadata.mode}`);
  if (metadata.turn_type) fields.push(`意图: ${metadata.turn_type}`);
  if (metadata.rag_intent) fields.push(`RAG: ${metadata.rag_intent}`);
  if (metadata.intent) fields.push(`意图: ${metadata.intent}`);
  if (metadata.rag_used !== undefined) fields.push(`RAG: ${metadata.rag_used ? "使用" : "未用"}`);
  if (metadata.query_count !== undefined) fields.push(`查询: ${metadata.query_count}`);
  if (metadata.snippet_count !== undefined) fields.push(`片段: ${metadata.snippet_count}`);
  if (metadata.source_count !== undefined) fields.push(`来源: ${metadata.source_count}`);
  if (metadata.tool_name) fields.push(`工具: ${metadata.tool_name}`);
  if (metadata.validator) fields.push(`校验: ${metadata.validator}`);
  if (metadata.severity) fields.push(`级别: ${metadata.severity}`);
  if (metadata.action) fields.push(`动作: ${metadata.action}`);
  if (metadata.allowed_tools_count !== undefined) fields.push(`工具: ${metadata.allowed_tools_count}`);
  if (metadata.tool_results_count !== undefined) fields.push(`结果: ${metadata.tool_results_count}`);
  if (metadata.note_index !== undefined) fields.push(`备注: ${Number(metadata.note_index) + 1}`);
  return fields.join(" · ");
};

export const getSpellLevel = (spell) => Number(spell?.level ?? 0);

export const localizeStat = (stat) => {
  if (!stat) return stat;
  const lower = String(stat).trim().toLowerCase();
  const key = STAT_ABBREVIATION_TO_KEY[lower] || lower;
  return STAT_LABELS[key] || stat;
};

export const localizeSkill = (skill) => {
  if (!skill) return skill;
  const key = String(skill).trim().toLowerCase().replace(/[\s-]+/g, "_").replace(/'/g, "");
  return SKILL_LABELS[key] || skill;
};

export const localizeClassResource = (name) => {
  if (!name) return name;
  const trimmed = String(name).trim();
  if (CLASS_RESOURCE_NAME_LABELS[trimmed]) return CLASS_RESOURCE_NAME_LABELS[trimmed];
  const arcanumMatch = trimmed.match(/^Mystic Arcanum\s*\((\d+)\)$/i);
  if (arcanumMatch) return `${arcanumMatch[1]}环玄奥秘法`;
  const sigMatch = trimmed.match(/^Signature Spell\s*(\d+)$/i);
  if (sigMatch) return `招牌法术${sigMatch[1]}（免费施法）`;
  return name;
};

export const localizeSubclassName = (value) => {
  if (!value) return value;
  const trimmed = String(value).trim();
  return SUBCLASS_NAME_LABELS[trimmed] || SUBCLASS_NAME_LABELS[trimmed.toLowerCase()] || value;
};

export const localizeSpellVariant = (value) => {
  if (!value) return value;
  const trimmed = String(value).trim();
  return SPELL_VARIANT_LABELS[trimmed] || value;
};

export const localizeClassName = (value) => {
  if (!value) return value;
  const trimmed = String(value).trim();
  return CLASS_NAME_LABELS[trimmed] || value;
};

export const localizeSpeciesName = (value) => {
  if (!value) return value;
  const trimmed = String(value).trim();
  return SPECIES_NAME_LABELS[trimmed] || value;
};

export const localizeBackgroundName = (value) => {
  if (!value) return value;
  const trimmed = String(value).trim();
  return BACKGROUND_NAME_LABELS[trimmed] || value;
};

export const localizeOriginFeat = (value) => {
  if (!value) return value;
  const trimmed = String(value).trim();
  return ORIGIN_FEAT_LABELS[trimmed] || LEVEL_UP_FEAT_LABELS[trimmed] || value;
};

export const localizeFeat = localizeOriginFeat;

export const localizeSide = (side) => SIDE_LABELS[side] || side || "未知";
export const localizeScene = (scene) => SCENE_LABELS[scene] || scene || "准备";
export const normalizeLookupKey = (value) => String(value || "").trim().toLowerCase().replace(/[\s-]+/g, "_");
export const localizeSize = (size) => SIZE_LABELS[normalizeLookupKey(size)] || size || "未知体型";
export const localizeCreatureType = (type) => CREATURE_TYPE_LABELS[normalizeLookupKey(type)] || type || "未知类型";
export const localizeAlignment = (alignment) => ALIGNMENT_LABELS[normalizeLookupKey(alignment)] || alignment || "未知阵营";
export const localizeName = (entry) => (typeof entry === "string" ? entry : entry?.name_display || entry?.name || "");
export const localizeSpellcastingMode = (mode) =>
  mode === "prepared" ? "预备施法" : mode === "known" ? "已知施法" : mode || "未说明";
export const formatActorLabel = (actor) => (actor.side ? `${actor.name}（${localizeSide(actor.side)}）` : actor.name);
export const localizeEquipmentType = (type) =>
  EQUIPMENT_TYPE_LABELS[type] || EQUIPMENT_TYPE_LABELS[normalizeLookupKey(type)] || type || "物品";
export const localizeDefeatState = (state) => DEFEAT_STATE_LABELS[state] || state || "正常";

export const formatEquipmentLine = (item) => {
  const details = [];
  if (item.type === "currency" || item.quantity > 1) details.push(`数量 ${item.quantity ?? 0}`);
  if (item.type_display || item.type) details.push(item.type_display || localizeEquipmentType(item.type));
  if (item.damage_expression) details.push(`伤害 ${item.damage_expression}`);
  if (item.healing_expression) details.push(`治疗 ${item.healing_expression}`);
  if (item.spell_name) details.push(`${item.spell_level ?? "?"}环 · ${item.spell_name}`);
  if (item.damage_type_display || item.damage_type) details.push(item.damage_type_display || item.damage_type);
  if (item.armor_class_bonus) details.push(`护甲 +${item.armor_class_bonus}`);
  if (item.is_equipped) details.push("已装备");
  return details.join(" · ");
};

export const formatShopItemMeta = (item) => {
  const details = [formatGoldLine(item.cost_gp)];
  if (Number(item.bundle_size || 1) > 1) details.push(`每份 ${item.bundle_size}`);
  if (item.damage_die) details.push(item.damage_die);
  if (item.armor_class_bonus) details.push(`护甲 +${item.armor_class_bonus}`);
  details.push(item.type_display || localizeEquipmentType(item.type));
  return details.join(" · ");
};

export const formatResourceRecovery = (resource) =>
  resource.recovery_display || (resource.recovery === "short_rest" ? "短休" : resource.recovery === "long_rest" ? "长休" : resource.recovery);

export const formatSpellSlotLine = ([level, total]) => `${level}环法术位 · ${total}`;
export const formatGoldLine = (goldGp) => `${Number(goldGp || 0)} 金币`;
export const localizeEquipmentMode = (mode) =>
  mode === "starter_package" ? "标准套装" : mode === "custom_purchase" ? "自定义购买" : "未记录";
export const formatAttackSource = (source) =>
  source === "monster_action" ? "怪物动作" : source === "inventory" ? "装备" : source || "攻击";
export const formatMonsterSummary = (monster) =>
  `${localizeCreatureType(monster.creature_type)} · 挑战等级 ${monster.challenge_rating}`;
export const formatMonsterPreviewLine = (monster) =>
  `${localizeCreatureType(monster.creature_type)} · 挑战等级 ${monster.challenge_rating} · 护甲 ${monster.ac} · 生命 ${monster.hp_max}`;
export const formatCombatantStateLine = (combatant) => {
  if (combatant?.hp_max == null || combatant?.hp_current == null) {
    const statusText =
      combatant?.health_status ||
      (combatant?.defeat_state && combatant.defeat_state !== "active"
        ? localizeDefeatState(combatant.defeat_state)
        : "状态未明");
    return `态势 ${statusText} · 先攻 ${combatant?.initiative ?? "?"}`;
  }
  return `生命 ${combatant.hp_current}/${combatant.hp_max} · 护甲 ${combatant.ac ?? "?"} · 先攻 ${combatant.initiative ?? "?"}`;
};
export const formatHpBarLabel = (current, max) => `${current}/${max} 生命`;
export const formatSigned = (value) => `${Number(value || 0) >= 0 ? "+" : ""}${Number(value || 0)}`;
export const formatAbilityModifier = (score) => formatSigned(Math.floor((Number(score || 10) - 10) / 2));

export const formatSpellSlotStatus = ([level, slot]) => {
  const total = Number(slot?.total ?? slot ?? 0);
  const used = Number(slot?.used || 0);
  return `${level}环 ${Math.max(0, total - used)}/${total}`;
};

export const formatAttackSummary = (attack) => {
  const details = [];
  if (attack?.attack_bonus !== undefined && attack?.attack_bonus !== null && attack?.attack_bonus !== "") {
    details.push(`命中 ${formatSigned(attack.attack_bonus)}`);
  }
  details.push(attack?.damage_expression || "伤害资料未完整记录");
  if (attack?.damage_type_display || attack?.damage_type) {
    details.push(attack.damage_type_display || attack.damage_type);
  }
  return [localizeName(attack), details.join(" · ")].filter(Boolean).join(" · ");
};

export const choiceClassName = (base, selected, disabled, extra = "") =>
  [base, selected ? "selected" : "", disabled ? "is-disabled" : "", extra].filter(Boolean).join(" ");

export const resolveStarterPreviewItems = (starterOption, starterChoiceIds = {}) => {
  if (!starterOption) return [];
  const resolved = [...(starterOption.items || [])];
  for (const choiceGroup of starterOption.choices || []) {
    const selectedId = starterChoiceIds[choiceGroup.id];
    const selectedOption = (choiceGroup.options || []).find((option) => option.id === selectedId);
    if (selectedOption) resolved.push(...(selectedOption.items || []));
  }
  return resolved;
};

export const asMarkdownQuote = (text) =>
  String(text || "")
    .split("\n")
    .map((line) => `> ${line}`)
    .join("\n");

const SPELL_ABILITY_SHORT_ZH = {
  INT: "智力",
  WIS: "感知",
  CHA: "魅力",
  intelligence: "智力",
  wisdom: "感知",
  charisma: "魅力",
};

export const formatMagicInitiateChoiceSummary = (character, featName) => {
  const cleanFeat = String(featName || "").trim();
  if (!cleanFeat.startsWith("Magic Initiate") && !cleanFeat.startsWith("魔法学徒")) return "";
  const originSpec = character?.feat_choices?.origin;
  if (
    originSpec &&
    String(character?.origin_feat || "").trim() === cleanFeat &&
    ((originSpec.cantrips || []).length > 0 || originSpec.spell)
  ) {
    const ab = SPELL_ABILITY_SHORT_ZH[originSpec.spellcasting_ability] || originSpec.spellcasting_ability || "";
    const parts = [];
    if (ab) parts.push(`施法属性：${ab}`);
    if ((originSpec.cantrips || []).length > 0) parts.push(`习得戏法：${originSpec.cantrips.join("、")}`);
    if (originSpec.spell) parts.push(`常驻一环法术：${originSpec.spell}（每长休免费 1 次）`);
    return parts.join(" · ");
  }
  const spChoices = character?.species_choices || {};
  if (
    String(spChoices.origin_feat || "").trim() === cleanFeat &&
    ((spChoices.magic_initiate_cantrips || []).length > 0 || spChoices.magic_initiate_spell)
  ) {
    const ab = SPELL_ABILITY_SHORT_ZH[spChoices.magic_initiate_ability] || spChoices.magic_initiate_ability || "";
    const parts = [];
    if (ab) parts.push(`施法属性：${ab}`);
    if ((spChoices.magic_initiate_cantrips || []).length > 0) {
      parts.push(`习得戏法：${spChoices.magic_initiate_cantrips.join("、")}`);
    }
    if (spChoices.magic_initiate_spell) {
      parts.push(`常驻一环法术：${spChoices.magic_initiate_spell}（每长休免费 1 次）`);
    }
    return parts.join(" · ");
  }
  return "";
};
