"""以已提交状态差值生成物品叙事标记；模型只能决定位置，不能创造数量。"""
from collections import Counter
import re

MARKER = re.compile(r"\*\*物品｜[^\n*]+\*\*")


def _text(value):
    return re.sub(r"[\r\n*`<>\[\]\\]", " ", str(value)).strip()


def _items(character):
    result = {}
    if character:
        for item in character.inventory:
            key = (item.name, item.type)
            entry = result.setdefault(key, {"quantity": 0, "equipped": False})
            entry["quantity"] += item.quantity
            entry["equipped"] |= item.is_equipped
    return result


def _visible_companion_map(state):
    out = {}
    for aid, actor in (getattr(state, "scene_actors", None) or {}).items():
        if getattr(actor, "is_companion", False) and not getattr(actor, "conceal_companion_stats", False):
            out[aid] = actor
    enc = getattr(state, "encounter", None)
    if enc and getattr(enc, "combatants", None):
        for cid, cmb in enc.combatants.items():
            if getattr(cmb, "linked_character_id", None):
                continue
            scene_ref = (getattr(state, "scene_actors", None) or {}).get(cid)
            is_comp = getattr(cmb, "is_companion", False) or (scene_ref and getattr(scene_ref, "is_companion", False))
            concealed = getattr(cmb, "conceal_companion_stats", False) or (
                scene_ref and getattr(scene_ref, "conceal_companion_stats", False)
            )
            if is_comp and not concealed:
                out[cid] = cmb
    return out


def inventory_annotations(before, after, localize=lambda value: value):
    records = []

    def _collect_pair(old_actor, new_actor):
        actor_name = _text(localize((new_actor or old_actor).name))
        old_items, new_items = _items(old_actor), _items(new_actor)
        for key in sorted(set(old_items) | set(new_items)):
            previous = old_items.get(key, {"quantity": 0, "equipped": False})
            current = new_items.get(key, {"quantity": 0, "equipped": False})
            delta = current["quantity"] - previous["quantity"]
            item_name = _text(localize(key[0]))
            if delta:
                line = f"{actor_name}：{item_name} {delta:+d}（现有 {current['quantity']}）"
                records.append((item_name, f"**物品｜{line}**"))
            if previous['equipped'] != current['equipped'] and current['quantity'] > 0:
                action = '已装备' if current['equipped'] else '已卸下'
                records.append((item_name, f"**物品｜{actor_name}：{item_name} {action}**"))

    for actor_id in sorted(set(before.characters) | set(after.characters)):
        _collect_pair(before.characters.get(actor_id), after.characters.get(actor_id))

    # 仅对回合前后均在队且未隐瞒身份的同行盟友输出物品增减标记；新招募入队自带装备与敌对/中立单位背包一律不输出公开库存标记，严防剧透敌方暗藏道具
    before_comps = _visible_companion_map(before)
    after_comps = _visible_companion_map(after)
    for comp_id in sorted(set(before_comps) & set(after_comps)):
        _collect_pair(before_comps[comp_id], after_comps[comp_id])

    return records


def ensure_inventory_annotations(text, records):
    # 仅接受本次状态差值对应的完整标记，去除伪造值与重复项；后处理扩写后也须再核对。
    remaining = Counter(marker for _, marker in records)
    def keep(match):
        marker = match.group(0)
        if remaining[marker] <= 0:
            return ''
        remaining[marker] -= 1
        return marker
    response = MARKER.sub(keep, text).strip()
    paragraphs = [part.strip() for part in re.split(r'\n\s*\n', response) if part.strip()] or ['']
    for item_name, marker in records:
        if remaining[marker] <= 0:
            continue
        remaining[marker] -= 1
        # 优先紧随提到物品的段落；没有明确对应段落时放在正文末尾，不能编造取得过程。
        index = next((i for i, paragraph in enumerate(paragraphs) if item_name in paragraph), len(paragraphs)-1)
        paragraphs[index] += '\n\n' + marker
    return '\n\n'.join(paragraphs).strip()
