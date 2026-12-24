"""受信规则资料与通用效果协议；规则差异在数据中，不在执行器中按名字分流。"""
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import json


class RuleConflict(ValueError):
    """可直接向玩家解释、要求调整的规则冲突。"""


class RulesUnavailable(ValueError):
    """规则数据不能支持可靠结算，区别于玩家选择错误。"""


def key(name):
    return str(name or "").replace("’", "'").strip().casefold()


@lru_cache(maxsize=1)
def definitions():
    return json.loads((Path(__file__).parent / "data/spell_effect_rules.json").read_text(encoding="utf-8"))["rules"]


def rule_for(details):
    # mechanics可来自受信的本地法术库；不会接收模型在工具参数中临时拼出的效果定义。
    if isinstance(details.get("mechanics"), dict):
        result = deepcopy(details["mechanics"])
    else:
        names = {key(details.get("name")), key(details.get("nameEN"))}
        result = next((deepcopy(rule) for rule in definitions() if names & {key(n) for n in rule["names"]}), None)
    if result is None:
        return None
    allowed = {"conditions", "damage", "healing", "narrative"}
    if any(effect.get("kind") not in allowed for effect in result.get("effects", [])):
        raise RulesUnavailable("该法术含尚未支持的效果类型，不能可靠地完成结算")
    return result


def automatic_save_rule(name, library):
    rule = rule_for(library.get_spell_details(name) or {"name": name})
    return bool(rule and rule.get("save"))
