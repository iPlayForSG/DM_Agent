"""Pre-built D&D 5e 2024 adventure modules, DM improv adventure generation, and world seeding."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from chronicle import append_chronicle_entry
from models import AdventureHook, Character, GameState, MonsterTemplate, stable_id
from world_state import Discovery, WorldEntry


AI_GENERATED_ADVENTURE_ID = "adv-ai-generated"
CUSTOM_OPENING_ADVENTURE_ID = "adv-custom-opening"

LEGACY_PURGED_ADVENTURE_IDS = frozenset(
    {
        "adv-ashes-under-blackbarrow",
        "adv-the-lantern-road-debt",
        "adv-the-broken-chapel-bell",
        "adv-knives-at-lowwater-market",
    }
)

_MODULES_PATH = Path(__file__).resolve().parent / "data" / "adventure_modules_2024.json"

_PUBLIC_HOOK_FIELDS = (
    "adventure_id",
    "title",
    "summary",
    "tone",
    "difficulty",
    "opening_scene",
    "alternate_openings",
    "scale",
    "scale_label",
    "recommended_levels",
    "estimated_chapters",
    "setting",
    "tags",
)

_VALID_WORLD_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


@lru_cache(maxsize=1)
def load_adventure_modules() -> Dict[str, Dict[str, Any]]:
    raw = json.loads(_MODULES_PATH.read_text(encoding="utf-8"))
    modules: Dict[str, Dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        adv_id = str(item.get("adventure_id") or "").strip()
        if adv_id:
            modules[adv_id] = item
    return modules


def _module_to_public_hook(module: Dict[str, Any]) -> AdventureHook:
    public = {field: module[field] for field in _PUBLIC_HOOK_FIELDS if field in module}
    return AdventureHook(**public)


def get_catalog_adventure_hooks() -> List[AdventureHook]:
    return [_module_to_public_hook(module) for module in load_adventure_modules().values()]


def get_catalog_adventure_hook(adventure_id: str) -> Optional[AdventureHook]:
    module = load_adventure_modules().get(str(adventure_id or "").strip())
    return _module_to_public_hook(module) if module else None


def _party_level_label(characters: Iterable[Character]) -> str:
    levels = [max(1, int(getattr(c, "level", 1) or 1)) for c in (characters or [])]
    if not levels:
        return "自适应队伍"
    low, high = min(levels), max(levels)
    return f"{low} 级" if low == high else f"{low}-{high} 级"


def ai_generated_adventure_option(characters: Optional[Iterable[Character]] = None) -> AdventureHook:
    return AdventureHook(
        adventure_id=AI_GENERATED_ADVENTURE_ID,
        title="让 DM 即兴开场",
        summary="根据当前队伍的职业、种族与背景，由主持人现场构思一段全新原创 D&D 2024 战役，并同步生成幕后势力、NPC、秘密与时钟。",
        tone="由主持人量身定制",
        difficulty="适配当前队伍",
        opening_scene="",
        scale="improv",
        scale_label="DM 即兴",
        recommended_levels=_party_level_label(characters or []),
        estimated_chapters="动态展开",
        setting="由 DM 现场构思",
        tags=["原创即兴", "幕后同步筹备"],
    )


def generate_initial_adventures(characters: List[Character]) -> List[AdventureHook]:
    hooks = get_catalog_adventure_hooks()
    hooks.append(ai_generated_adventure_option(characters))
    return hooks


def is_ai_generated_adventure_id(adventure_id: str) -> bool:
    return str(adventure_id or "").strip() == AI_GENERATED_ADVENTURE_ID


def is_custom_opening_adventure_id(adventure_id: str) -> bool:
    return str(adventure_id or "").strip() == CUSTOM_OPENING_ADVENTURE_ID


def is_model_generated_adventure_id(adventure_id: str) -> bool:
    normalized = str(adventure_id or "").strip()
    return normalized.startswith("adv-ai-") and normalized != AI_GENERATED_ADVENTURE_ID


def ensure_ai_generated_adventure_option(hooks: Iterable[AdventureHook]) -> List[AdventureHook]:
    normalized = [
        hook
        for hook in (hooks or [])
        if str(getattr(hook, "adventure_id", "") or "").strip() not in LEGACY_PURGED_ADVENTURE_IDS
    ]
    non_ai = [hook for hook in normalized if not is_ai_generated_adventure_id(hook.adventure_id)]
    if not non_ai:
        normalized = get_catalog_adventure_hooks()
    hydrated: List[AdventureHook] = []
    for hook in normalized:
        if not getattr(hook, "alternate_openings", None):
            catalog_hook = get_catalog_adventure_hook(hook.adventure_id)
            if catalog_hook and catalog_hook.alternate_openings:
                hook = hook.model_copy(update={"alternate_openings": list(catalog_hook.alternate_openings)})
        hydrated.append(hook)
    if any(is_ai_generated_adventure_id(hook.adventure_id) for hook in hydrated):
        return hydrated
    return [*hydrated, ai_generated_adventure_option()]


def seed_adventure_world(state: GameState, seed: Optional[Dict[str, Any]]) -> List[str]:
    """两阶段向 state.world 写入模组或即兴幕后设定：先写入节点，再挂载双向关联并校验图完整性。"""
    if not isinstance(seed, dict):
        return []
    raw_entries = seed.get("world_entries") or []
    if not isinstance(raw_entries, list) or not raw_entries:
        return []

    inserted_ids: List[str] = []
    pending_links: Dict[str, List[str]] = {}
    turn_num = max(0, int(getattr(state, "turn_number", 0) or 0))

    # Pass 1: insert all valid entries with empty links so mutual references never fail mid-insert.
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        entry_id = str(item.get("entry_id") or "").strip().lower()
        if not _VALID_WORLD_ID.match(entry_id) or entry_id in state.world.entries:
            continue
        raw_fact = item.get("fact")
        if not isinstance(raw_fact, dict):
            continue
        fact_copy = dict(raw_fact)
        raw_links = [
            str(link).strip().lower()
            for link in (fact_copy.get("links") or [])
            if isinstance(link, str) and _VALID_WORLD_ID.match(link.strip().lower())
        ]
        fact_copy["links"] = []

        kind = str(fact_copy.get("kind") or "").strip().lower()
        progress = item.get("progress")
        if kind == "clock":
            segments = int(fact_copy.get("segments") or 4)
            progress = max(0, min(int(progress or 0), segments))
        else:
            progress = None

        discovery = None
        raw_disc = item.get("public_discovery")
        if isinstance(raw_disc, dict):
            disc_title = str(raw_disc.get("title") or "").strip()[:100]
            disc_summary = str(raw_disc.get("summary") or "").strip()[:600]
            if disc_title and disc_summary:
                discovery = Discovery(title=disc_title, summary=disc_summary)

        basis = str(item.get("basis") or "模组开局设定").strip()[:600] or "模组开局设定"
        try:
            entry = WorldEntry.model_validate(
                {
                    "fact": fact_copy,
                    "basis": basis,
                    "updated_turn": turn_num,
                    "progress": progress,
                    "discovery": discovery,
                }
            )
        except Exception:
            continue

        state.world.entries[entry_id] = entry
        inserted_ids.append(entry_id)
        if raw_links:
            pending_links[entry_id] = raw_links

    # Pass 2: attach validated distinct links targeting existing world entries.
    for entry_id, raw_links in pending_links.items():
        entry = state.world.entries.get(entry_id)
        if not entry:
            continue
        valid_links: List[str] = []
        for target_id in raw_links:
            if target_id == entry_id or target_id not in state.world.entries or target_id in valid_links:
                continue
            valid_links.append(target_id)
            if len(valid_links) >= 16:
                break
        if valid_links:
            entry.fact.links = valid_links

    if inserted_ids:
        state.world.check_links()
    return inserted_ids


def seed_adventure_monster_templates(state: GameState, seed: Optional[Dict[str, Any]]) -> List[str]:
    """将预设模组附带的关键人物/专属头目数据板写入 state.monster_templates（不覆盖已存在的同名/同 ID 自定义模板）。"""
    if not isinstance(seed, dict):
        return []
    raw_templates = seed.get("monster_templates") or []
    if not isinstance(raw_templates, list) or not raw_templates:
        return []

    inserted: List[str] = []
    for item in raw_templates:
        if not isinstance(item, dict):
            continue
        try:
            template = MonsterTemplate.model_validate(item)
        except Exception:
            continue
        if not template.monster_id or template.monster_id in state.monster_templates:
            continue
        state.monster_templates[template.monster_id] = template
        inserted.append(template.monster_id)
    return inserted


def ensure_selected_module_templates(state: GameState) -> List[str]:
    """为已开局的内置模组存档按需补齐模组专属 NPC 模板，兼容旧存档无缝升级。"""
    adv_id = str(getattr(state.campaign, "selected_adventure_id", "") or "").strip()
    if not adv_id:
        return []
    module_seed = load_adventure_modules().get(adv_id)
    if not module_seed:
        return []
    return seed_adventure_monster_templates(state, module_seed)


def apply_selected_adventure(
    state: GameState,
    selected: AdventureHook,
    *,
    seed: Optional[Dict[str, Any]] = None,
    enable_preparation: bool = True,
    clean_fn: Optional[Callable[[str], str]] = None,
    opening_id: str = "",
    custom_opening_scene: str = "",
    custom_starting_location: str = "",
) -> Dict[str, Any]:
    """统一推进选定冒险后的战役状态、开局世界图谱与编年史记录。"""
    module_seed = seed if isinstance(seed, dict) and seed else (load_adventure_modules().get(selected.adventure_id) or {})

    chosen_alt = None
    clean_opening_id = str(opening_id or "").strip()
    if clean_opening_id:
        for option in selected.alternate_openings or []:
            if option.opening_id == clean_opening_id:
                chosen_alt = option
                break

    state.campaign.selected_adventure_id = selected.adventure_id
    if enable_preparation:
        state.campaign.preparation_enabled = True
    state.campaign.phase = "exploration"
    state.campaign.setup_complete = True
    state.campaign.current_chapter_number = 1

    chapter_subtitle = str(module_seed.get("chapter_one_title") or "").strip()
    if chapter_subtitle and selected.title not in chapter_subtitle:
        state.campaign.current_chapter_title = f"第一章：{selected.title} · {chapter_subtitle}"
    elif chapter_subtitle:
        state.campaign.current_chapter_title = chapter_subtitle
    else:
        state.campaign.current_chapter_title = f"第一章：{selected.title}"

    state.campaign.current_chapter_summary = selected.summary
    state.scene = "exploration"

    starting_location = (
        str(custom_starting_location or "").strip()
        or (str(chosen_alt.starting_location or "").strip() if chosen_alt else "")
        or str(module_seed.get("starting_location") or "").strip()
    )
    if starting_location:
        state.campaign.current_location = starting_location

    raw_objectives = module_seed.get("starting_objectives")
    if isinstance(raw_objectives, list):
        objectives = [str(item).strip() for item in raw_objectives if str(item).strip()]
        if objectives:
            state.campaign.active_objectives = objectives

    seeded_ids = seed_adventure_world(state, module_seed)
    seeded_template_ids = seed_adventure_monster_templates(state, module_seed)
    from rules_catalog import unpack_game_equipment_packs

    unpack_game_equipment_packs(state)
    state.adventure_log.append(f"选择冒险：{selected.title}")

    if not state.campaign.chronicle_entries:
        append_chronicle_entry(
            state,
            kind="adventure_start",
            title=f"开启战役：《{selected.title}》",
            summary=f"{state.campaign.current_location + ' · ' if state.campaign.current_location else ''}{selected.summary}",
        )

    opening_scene = (
        str(custom_opening_scene or "").strip()
        or (str(chosen_alt.opening_scene or "").strip() if chosen_alt else "")
        or (selected.opening_scene or selected.summary or "").strip()
    )
    opening_message = f"你们开始了《{selected.title}》。\n\n{opening_scene}"
    if callable(clean_fn):
        opening_message = clean_fn(opening_message)

    return {
        "opening_message": opening_message,
        "seeded_entry_ids": seeded_ids,
        "seeded_template_ids": seeded_template_ids,
    }


def build_ai_adventure_prompt(
    characters: Iterable[Character],
    existing_hooks: Iterable[AdventureHook],
    opening_prompt: str = "",
) -> str:
    party_lines = []
    for character in characters or []:
        gender_text = f"{character.gender}，" if character.gender else ""
        persona_parts = [
            part
            for part in (
                f"外貌：{character.appearance}" if getattr(character, "appearance", "") else "",
                f"性格：{character.personality}" if getattr(character, "personality", "") else "",
                f"过往/执念：{character.backstory}" if getattr(character, "backstory", "") else "",
            )
            if part
        ]
        persona_suffix = f"（{'；'.join(persona_parts)}）" if persona_parts else ""
        party_lines.append(
            "- "
            f"{character.name}，{gender_text}{character.level}级，"
            f"{character.species or character.race}，"
            f"{character.class_name}，背景：{character.background_name or character.background or '未指定'}{persona_suffix}。"
        )
    if not party_lines:
        party_lines.append("- 当前队伍信息不完整，请生成适合1级冒险者的开局。")

    existing_titles = [
        hook.title
        for hook in existing_hooks or []
        if hook.title and not is_ai_generated_adventure_id(hook.adventure_id)
    ]
    existing_line = "、".join(existing_titles) if existing_titles else "无"
    clean_opening_prompt = str(opening_prompt or "").strip()
    player_directive_block = (
        f"\n玩家指定的开局引子与期望开场画面（请以此为核心构思本次战役舞台、幕后暗线与 opening_scene）：\n{clean_opening_prompt}\n"
        if clean_opening_prompt
        else ""
    )

    return f"""你是中文 D&D 5e 2024 地城主持人。请为当前队伍现场构思一段全新、扎实可长线推进的原创 D&D 战役开局，必须不同于已有模组。

队伍：
{chr(10).join(party_lines)}

已有模组标题（请勿重复）：{existing_line}
{player_directive_block}
D&D 风格要求：
- 采用经典 D&D 西式奇幻跑团语境（如被遗忘国度、剑湾、深水城、博德之门或同类西幻设定），避免套话与空洞宣传词。
- 开场场景必须包含具体可交互的环境细节、立刻可见的眼前矛盾与可接触的 NPC 或线索，严禁在正文中列出编号行动选项。
- 同步生成 4-5 条幕后世界设定（1 个地点、1 个关键 NPC、1 个幕后秘密、1 个推进时钟、1 个主线任务），让跑团从第一回合起就具备真实的幕后暗线。
- 不要提及“工具”“系统”“模型”“生成”或开发者视角。

输出要求：
- 只输出一个合法 JSON 对象，不要 Markdown，不要额外解释。
- 所有展示文本使用中文，`entry_id` 使用小写英文短横线格式（如 `loc-harbor`）。

JSON 格式：
{{
  "title": "4到12个汉字的冒险标题",
  "summary": "1到2句话概括战役背景与核心冲突",
  "tone": "冒险基调，如 剑湾调查·阴谋暗流",
  "difficulty": "简单、标准、中等或困难",
  "setting": "具体地区与舞台，如 剑湾南岸·晨雾港",
  "tags": ["标签1", "标签2", "标签3"],
  "starting_location": "开场具体地点名称",
  "starting_objectives": ["当前眼前目标1", "当前眼前目标2"],
  "opening_scene": "第二人称开场场景描写，160到240字，落地具体感官细节与尚未解决的现场压力，不列出行动选项",
  "world_entries": [
    {{
      "entry_id": "loc-start",
      "fact": {{"kind": "location", "title": "起始地点", "summary": "地点结构与局势"}},
      "basis": "DM即兴开局",
      "public_discovery": {{"title": "抵达见闻", "summary": "玩家开场已知的公开背景"}}
    }},
    {{
      "entry_id": "npc-patron",
      "fact": {{"kind": "npc", "title": "关键人物", "summary": "外貌与身份", "motive": "真实动机", "attitude": "态度", "links": ["loc-start"]}},
      "basis": "DM即兴开局"
    }},
    {{
      "entry_id": "sec-truth",
      "fact": {{"kind": "secret", "title": "幕后真相", "summary": "不向玩家公开的真实阴谋", "links": ["npc-patron"]}},
      "basis": "DM即兴开局"
    }},
    {{
      "entry_id": "clk-threat",
      "fact": {{"kind": "clock", "title": "幕后倒计时", "summary": "反派或危机推进进度", "segments": 4, "trigger": "时钟走满后的后果", "links": ["sec-truth"]}},
      "basis": "DM即兴开局",
      "progress": 0
    }},
    {{
      "entry_id": "qst-main",
      "fact": {{"kind": "quest", "title": "主线委托", "summary": "核心任务目标", "status": "open", "links": ["loc-start", "npc-patron"]}},
      "basis": "DM即兴开局",
      "public_discovery": {{"title": "眼前委托", "summary": "玩家已获知的任务线索"}}
    }}
  ]
}}"""


def parse_generated_adventure_bundle(
    raw_text: str,
    characters: Optional[Iterable[Character]] = None,
) -> Tuple[AdventureHook, Dict[str, Any]]:
    payload = _extract_json_object(raw_text)
    required_fields = ("title", "summary", "tone", "difficulty", "opening_scene")
    missing = [field for field in required_fields if not str(payload.get(field) or "").strip()]
    if missing:
        raise ValueError(f"missing required fields: {', '.join(missing)}")

    cleaned: Dict[str, Any] = {field: str(payload[field]).strip() for field in required_fields}
    cleaned["adventure_id"] = stable_id("adv-ai", cleaned["title"])
    if is_ai_generated_adventure_id(cleaned["adventure_id"]):
        raise ValueError("generated adventure id conflicts with the AI option id")

    cleaned["scale"] = "improv"
    cleaned["scale_label"] = "DM 即兴"
    cleaned["recommended_levels"] = str(payload.get("recommended_levels") or _party_level_label(characters or [])).strip()
    cleaned["estimated_chapters"] = str(payload.get("estimated_chapters") or "动态展开").strip()
    cleaned["setting"] = str(payload.get("setting") or "剑湾边境").strip()
    raw_tags = payload.get("tags")
    if isinstance(raw_tags, list):
        cleaned["tags"] = [str(tag).strip() for tag in raw_tags if str(tag).strip()][:5]
    else:
        cleaned["tags"] = ["DM 即兴"]

    hook = AdventureHook(**cleaned)

    seed: Dict[str, Any] = {}
    if str(payload.get("starting_location") or "").strip():
        seed["starting_location"] = str(payload["starting_location"]).strip()
    if isinstance(payload.get("starting_objectives"), list):
        objs = [str(item).strip() for item in payload["starting_objectives"] if str(item).strip()]
        if objs:
            seed["starting_objectives"] = objs[:5]
    if isinstance(payload.get("world_entries"), list):
        seed["world_entries"] = [item for item in payload["world_entries"] if isinstance(item, dict)][:12]

    return hook, seed


def parse_generated_adventure(raw_text: str) -> AdventureHook:
    hook, _ = parse_generated_adventure_bundle(raw_text)
    return hook


def _extract_json_object(raw_text: str) -> dict:
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("empty model response")

    fenced_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.IGNORECASE | re.DOTALL)
    if fenced_match:
        text = fenced_match.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("model response did not contain a JSON object")
        text = text[start : end + 1]

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError("generated adventure payload must be a JSON object")
    return payload
