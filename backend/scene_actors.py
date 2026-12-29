"""战斗外规则目标登记；NPC身份进入先攻后保持不变。"""
import re
from models import Combatant, Stats, random_id

TYPE_ALIASES = {
    "类人": "humanoid",
    "类人生物": "humanoid",
    "妖精": "fey",
    "野兽": "beast",
    "不死生物": "undead",
    "亡灵": "undead",
    "构装体": "construct",
    "构装": "construct",
    "构装生物": "construct",
    "龙": "dragon",
    "龙类": "dragon",
    "巨人": "giant",
    "异怪": "aberration",
    "天界": "celestial",
    "天族": "celestial",
    "邪魔": "fiend",
    "元素": "elemental",
    "元素生物": "elemental",
    "植物": "plant",
    "软泥": "ooze",
    "泥怪": "ooze",
    "怪兽": "monstrosity",
}

ABILITY_KEY_ALIASES = {
    "str": "strength",
    "dex": "dexterity",
    "con": "constitution",
    "int": "intelligence",
    "wis": "wisdom",
    "cha": "charisma",
    "力量": "strength",
    "敏捷": "dexterity",
    "体质": "constitution",
    "智力": "intelligence",
    "感知": "wisdom",
    "魅力": "charisma",
}


def _normalize_ability_map(mapping):
    if not isinstance(mapping, dict):
        return {}
    normalized = {}
    for raw_key, value in mapping.items():
        clean_key = str(raw_key or "").strip().casefold()
        canonical = ABILITY_KEY_ALIASES.get(clean_key, clean_key)
        normalized[canonical] = value
    return normalized


def creature_type(value):
    text = str(value or "").strip().casefold()
    if not text:
        return ""
    # 剥离中英文括号子标签（如“妖精（类地精）”“类人（法师）”“怪兽（兽化人）”）及集群/体型复合前后缀
    base = re.split(r"\s*[\(（]", text, maxsplit=1)[0].strip()
    base = re.sub(r"的(?:微型|小型|中型|大型|巨型|超巨型)?集群$", "", base).strip()
    base = re.sub(r"^或(?:微型|小型|中型|大型|巨型|超巨型)", "", base).strip()
    if "或" in base:
        first_part = base.split("或", 1)[0].strip()
        if first_part in TYPE_ALIASES:
            return TYPE_ALIASES[first_part]
    return TYPE_ALIASES.get(base, TYPE_ALIASES.get(text, base))


def register_actor(logic, name, creature, ability_scores, source, hp_max=10, ac=10,
                   saving_throws=None, condition_immunities=None, template=None, items=None,
                   remove_items=None, replace_template_items=False):
    from actor_gear import build_actor_inventory

    name, source = str(name or "").strip(), str(source or "").strip()
    if not name or not source:
        raise ValueError("登记场景人物需要名称与已确认的场景/规则来源")
    if logic.get_character(name):
        raise ValueError("该名称已是队伍角色，请使用现有角色ID")
    existing = logic.get_combatant(name)
    if existing:
        supplied_type = creature_type(template.creature_type if template else creature)
        if supplied_type and existing.creature_type and supplied_type != creature_type(existing.creature_type):
            raise ValueError("登记资料与目标已记录的生物类型冲突")
        if supplied_type and not existing.creature_type:
            existing.creature_type = supplied_type
        if items or remove_items or replace_template_items or (not existing.inventory and template):
            eff_tmpl = template
            if eff_tmpl is None and existing.monster_template_id:
                eff_tmpl = logic.state.monster_templates.get(existing.monster_template_id)
                if eff_tmpl is None:
                    from storage import MonsterStorage
                    eff_tmpl = MonsterStorage().load_monster(existing.monster_template_id)
            existing.inventory = build_actor_inventory(
                template=eff_tmpl,
                explicit_items=items,
                remove_items=remove_items,
                replace_template_items=bool(replace_template_items),
                existing_inventory=(existing.inventory or None) if not replace_template_items else None,
            )
        return existing, True
    normalized_saves = _normalize_ability_map(saving_throws)
    normalized_skills = {}
    init_bonus = 0
    if template:
        stats = template.stats.model_copy(deep=True)
        creature = template.creature_type
        hp_max, ac = template.hp_max, template.ac
        init_bonus = int(template.initiative_bonus or 0)
        normalized_skills = dict(template.skills or {})
        normalized_saves, condition_immunities = dict(template.saving_throws or {}), template.condition_immunities
    else:
        normalized_abilities = _normalize_ability_map(ability_scores)
        if set(Stats.model_fields) - set(normalized_abilities):
            raise ValueError("无模板NPC需要明确六项属性，不能以默认属性代替目标的豁免资料")
        stats = Stats(**{k: normalized_abilities[k] for k in Stats.model_fields})
        init_bonus = (stats.dexterity - 10) // 2
    if any(not 1 <= score <= 30 for score in stats.model_dump().values()) or hp_max <= 0 or ac <= 0:
        raise ValueError("场景人物的属性、生命或护甲数据无效")
    if not creature_type(creature):
        raise ValueError("场景人物需要明确生物类型")
    initial_inv = build_actor_inventory(
        template=template,
        explicit_items=items,
        remove_items=remove_items,
        replace_template_items=bool(replace_template_items),
    )
    actor = Combatant(combatant_id=random_id("npc"), name=name, side="neutral", stats=stats,
                      creature_type=creature_type(creature), hp_max=hp_max, hp_current=hp_max, ac=ac,
                      initiative_bonus=init_bonus, skills=normalized_skills,
                      saving_throws=normalized_saves, condition_immunities=list(condition_immunities or []),
                      inventory=initial_inv,
                      monster_template_id=template.monster_id if template else None, source=source)
    logic.state.scene_actors[actor.combatant_id] = actor
    return actor, False


def upsert_companion_actor(logic, name, *, template=None, role="", source="剧情同行",
                           creature="", ability_scores=None, hp_max=10, ac=10,
                           initiative_bonus=None, saving_throws=None, condition_immunities=None,
                           conceal_stats=False, items=None, remove_items=None,
                           replace_template_items=False):
    from actor_gear import build_actor_inventory

    name = str(name or "").strip()
    source = str(source or "剧情同行").strip() or "剧情同行"
    role = str(role or "").strip()
    if not name:
        raise ValueError("招募同行盟友需要明确的人物名称。")
    if logic.get_character(name):
        raise ValueError(f"{name} 已是正式队伍角色，无需重复登记为临时同行盟友。")

    existing = logic.get_combatant(name)
    if existing and not existing.linked_character_id:
        actor = logic.state.scene_actors.get(existing.combatant_id) or existing
        template_changed = bool(template and actor.monster_template_id != template.monster_id)
        if template_changed:
            was_uninjured = actor.hp_current >= actor.hp_max
            old_ratio = (actor.hp_current / actor.hp_max) if actor.hp_max > 0 else 1.0
            actor.monster_template_id = template.monster_id
            actor.creature_type = creature_type(template.creature_type)
            actor.stats = template.stats.model_copy(deep=True)
            actor.hp_max = template.hp_max
            actor.hp_current = template.hp_max if was_uninjured else max(1, min(template.hp_max, round(template.hp_max * old_ratio)))
            actor.ac = template.ac
            actor.initiative_bonus = int(template.initiative_bonus or 0)
            actor.skills = dict(template.skills or {})
            actor.saving_throws = dict(template.saving_throws or {})
            actor.condition_immunities = list(template.condition_immunities or [])
        if items or remove_items or replace_template_items or not actor.inventory or template_changed:
            eff_tmpl = template
            if eff_tmpl is None and actor.monster_template_id:
                eff_tmpl = logic.state.monster_templates.get(actor.monster_template_id)
                if eff_tmpl is None:
                    from storage import MonsterStorage
                    eff_tmpl = MonsterStorage().load_monster(actor.monster_template_id)
            actor.inventory = build_actor_inventory(
                template=eff_tmpl,
                explicit_items=items,
                remove_items=remove_items,
                replace_template_items=bool(replace_template_items),
                existing_inventory=actor.inventory if (actor.inventory and not template_changed and not replace_template_items) else None,
            )
        actor.side = "ally"
        actor.is_companion = True
        actor.conceal_companion_stats = bool(conceal_stats)
        if role:
            actor.companion_role = role
        if source:
            actor.source = source
        logic.state.scene_actors[actor.combatant_id] = actor
        if logic.state.encounter and existing.combatant_id in logic.state.encounter.combatants:
            enc_actor = logic.state.encounter.combatants[existing.combatant_id]
            for fld in ("side", "is_companion", "companion_role", "conceal_companion_stats", "monster_template_id", "creature_type",
                        "stats", "hp_max", "hp_current", "ac", "initiative_bonus", "skills", "saving_throws", "condition_immunities", "inventory"):
                setattr(enc_actor, fld, getattr(actor, fld))
        return actor, True

    actor, reused = register_actor(
        logic,
        name,
        creature,
        ability_scores,
        source,
        hp_max=hp_max,
        ac=ac,
        saving_throws=saving_throws,
        condition_immunities=condition_immunities,
        template=template,
        items=items,
        remove_items=remove_items,
        replace_template_items=replace_template_items,
    )
    if initiative_bonus is not None and not template:
        actor.initiative_bonus = int(initiative_bonus)
    actor.side = "ally"
    actor.is_companion = True
    actor.companion_role = role
    actor.conceal_companion_stats = bool(conceal_stats)
    logic.state.scene_actors[actor.combatant_id] = actor
    return actor, reused


def archive_inactive_encounter(state):
    if state.encounter and not state.encounter.active:
        for key, actor in state.encounter.combatants.items():
            if not actor.linked_character_id:
                existing = state.scene_actors.get(key)
                copied = actor.model_copy(deep=True)
                if existing and existing.is_companion:
                    copied.is_companion = True
                    copied.side = "ally"
                    copied.conceal_companion_stats = existing.conceal_companion_stats
                    if not copied.companion_role:
                        copied.companion_role = existing.companion_role
                state.scene_actors[key] = copied


def clear_non_companion_scene_actors(state, *, keep_refs=None):
    """换场景时清理上一场景遗留的非随行 NPC 与上场已结束战斗的残余单位；保留正式队员、is_companion 同行盟友及 keep_refs 指定在场人物。"""
    keep_keys = {str(ref).strip().casefold() for ref in (keep_refs or []) if str(ref).strip()}

    if state.encounter and not state.encounter.active:
        kept_combatants = {}
        for key, actor in state.encounter.combatants.items():
            if actor.linked_character_id:
                kept_combatants[key] = actor
                continue
            existing = state.scene_actors.get(key)
            is_comp = bool(actor.is_companion or (existing and existing.is_companion))
            is_kept = key.casefold() in keep_keys or actor.name.strip().casefold() in keep_keys
            if is_comp or is_kept:
                copied = actor.model_copy(deep=True)
                if is_comp:
                    copied.is_companion = True
                    copied.side = "ally"
                    if existing:
                        copied.conceal_companion_stats = existing.conceal_companion_stats
                        if not copied.companion_role:
                            copied.companion_role = existing.companion_role
                state.scene_actors[key] = copied
        state.encounter.combatants = kept_combatants
        state.encounter.initiative_order = [
            cid for cid in state.encounter.initiative_order if cid in kept_combatants
        ]

    removed_ids = set()
    cleared_names = []
    for aid, actor in list(state.scene_actors.items()):
        if actor.is_companion:
            continue
        if aid.casefold() in keep_keys or actor.name.strip().casefold() in keep_keys:
            continue
        removed_ids.add(aid)
        cleared_names.append(actor.name)
        del state.scene_actors[aid]

    if removed_ids:
        if state.active_spell_effects:
            from game_logic import GameLogic
            from spell_effects import end_effect

            logic = GameLogic(state)
            for eff in list(state.active_spell_effects):
                if eff.target_id in removed_ids or eff.caster_id in removed_ids:
                    affected_caster_id = eff.caster_id
                    affected_spell = eff.spell_name
                    end_effect(logic, eff, "离开旧场景")
                    caster_char = state.characters.get(affected_caster_id)
                    if (
                        caster_char
                        and caster_char.concentration_spell == affected_spell
                        and not any(
                            rem.caster_id == affected_caster_id and rem.spell_name == affected_spell
                            for rem in state.active_spell_effects
                        )
                    ):
                        caster_char.concentration_spell = ""
                        caster_char.concentration_spell_level = 0
        if state.granted_dice:
            state.granted_dice = [
                b for b in state.granted_dice if b.target_id not in removed_ids and b.source_id not in removed_ids
            ]

    return cleared_names
