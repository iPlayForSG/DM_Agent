"""共享攻击结果文案；只展示已结算结果，不重新掷骰或修改伤害。"""


def attack_outcome_text(result):
    if result["critical"]:
        return "自然20 · 重击" if result.get("natural") == 20 else "重击"
    if not result["hit"] and result.get("natural") == 1:
        return "自然1 · 自动未命中"
    return "命中" if result["hit"] else "未命中"


def check_outcome_text(result):
    if result.get("automatic") or result.get("passive"):
        return "成功" if result.get("success") else "失败"
    natural = result.get("natural")
    if natural == 20:
        return "自然20 · 大成功"
    if natural == 1:
        return "自然1 · 大失败"
    return "成功" if result.get("success") else "失败"


def attack_damage_text(result):
    text = f"伤害 {result['damage_total']}"
    if result["critical"] and result.get("damage_roll"):
        text += f"（{result['damage_roll']}）"
    return text
