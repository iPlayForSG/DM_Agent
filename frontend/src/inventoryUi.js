import { formatSigned, localizeEquipmentType, normalizeLookupKey } from "./dndLabels.js";

const STORY_ITEM_TYPES = new Set([
  "evidence",
  "clue",
  "quest",
  "quest_item",
  "key",
  "document",
  "note",
  "letter",
  "treasure",
  "book",
]);

const CONSUMABLE_ITEM_TYPES = new Set([
  "consumable",
  "potion",
  "scroll",
  "ammo",
  "ammunition",
  "rations",
  "wondrous",
  "wondrous_item",
  "magic",
  "magic_item",
  "trinket",
]);

const CATALOG_BOILERPLATE_NOTES = new Set([
  "Can double as a focus when the class rules permit.",
  "20 arrows per purchase.",
]);

const INSTRUMENT_FOCUS_NAMES = new Set([
  "bagpipes",
  "drum",
  "dulcimer",
  "flute",
  "horn",
  "lute",
  "lyre",
  "pan flute",
  "shawm",
  "viol",
  "风笛",
  "鼓",
  "扬琴",
  "长笛",
  "号角",
  "鲁特琴",
  "竖琴",
  "里拉琴",
  "排箫",
  "肖姆管",
  "提琴",
]);

export function normalizeActiveInventory(rawItems) {
  return (rawItems || [])
    .filter((item) => item && Number(item.quantity ?? 1) > 0)
    .map((item, idx) => ({
      ...item,
      _invIndex: typeof item._invIndex === "number" ? item._invIndex : idx,
    }));
}

export function isShieldItem(item) {
  if (!item) return false;
  if (item.armor_kind === "shield" || normalizeLookupKey(item.type) === "shield") return true;
  const rawName = String(item.name || "").trim().toLowerCase();
  const rulesName = String(item.rules_name || "").trim().toLowerCase();
  return ["shield", "盾牌"].includes(rawName) || ["shield", "盾牌"].includes(rulesName);
}

export function isBodyArmorLockedInCombat(item, inCombat) {
  return Boolean(inCombat && normalizeLookupKey(item?.type) === "armor" && !isShieldItem(item));
}

export function isItemEquippable(item) {
  if (!item) return false;
  if (typeof item.equippable === "boolean") return item.equippable;
  if (item.is_equipped) return true;
  const typeKey = normalizeLookupKey(item.type);
  if (["weapon", "armor", "shield", "focus"].includes(typeKey)) return true;
  if (Number(item.armor_class_bonus || 0) > 0) return true;
  if (item.category === "musical_instrument") return true;
  const rawName = String(item.rules_name || item.name || "").trim().toLowerCase();
  const displayName = String(item.name_display || item.name || "").trim().toLowerCase();
  return INSTRUMENT_FOCUS_NAMES.has(rawName) || INSTRUMENT_FOCUS_NAMES.has(displayName);
}

export function equipSlotLabel(item) {
  if (!item) return "装备";
  const typeKey = normalizeLookupKey(item.type);
  if (typeKey === "weapon") return "武器";
  if (typeKey === "armor" || typeKey === "shield") {
    return isShieldItem(item) ? "盾牌" : "护甲";
  }
  if (typeKey === "focus") return "法器";
  if (typeKey === "tool") return "乐器/工具";
  return item.type_display || localizeEquipmentType(item.type) || "装备";
}

export function equipSlotOrder(item) {
  if (!item) return 99;
  const typeKey = normalizeLookupKey(item.type);
  if (typeKey === "weapon") return 1;
  if (typeKey === "armor" || typeKey === "shield") {
    return isShieldItem(item) ? 2 : 3;
  }
  if (typeKey === "focus") return 4;
  return 5;
}

export function formatEquipStatLine(item, { dualWieldReady = false } = {}) {
  if (!item) return "";
  const typeKey = normalizeLookupKey(item.type);
  if (typeKey === "weapon") {
    const parts = [];
    if (item.attack_bonus !== undefined && item.attack_bonus !== null && item.attack_bonus !== "") {
      parts.push(`命中 ${formatSigned(item.attack_bonus)}`);
    }
    if (item.damage_expression) {
      const dmgType = item.damage_type_display || item.damage_type || "";
      parts.push(`${item.damage_expression}${dmgType ? ` ${dmgType}` : ""}`);
    }
    if (dualWieldReady && item.offhand_damage_expression) {
      const dmgType = item.damage_type_display || item.damage_type || "";
      if (item.dual_wield_mode === "nick") {
        parts.push(`迅击副手 ${item.offhand_damage_expression}${dmgType ? ` ${dmgType}` : ""}`);
      } else if (item.dual_wield_mode === "bonus_action") {
        parts.push(`双持附赠 ${item.offhand_damage_expression}${dmgType ? ` ${dmgType}` : ""}`);
      }
    }
    return parts.join(" · ");
  }
  if (typeKey === "armor" || typeKey === "shield") {
    if (item.armor_summary) return item.armor_summary;
    if (Number(item.armor_class_bonus || 0) > 0) return `护甲 +${item.armor_class_bonus}`;
    return isShieldItem(item) ? "盾牌" : "护甲";
  }
  if (typeKey === "focus") {
    return "施法法器";
  }
  return item.type_display || localizeEquipmentType(item.type) || "";
}

export function isCurrencyBoilerplateNote(item, noteText = "") {
  const typeKey = normalizeLookupKey(item?.type);
  if (typeKey === "currency" || item?.source === "currency") return true;
  return /1\s*金币\s*[＝=]\s*10\s*银币/.test(String(noteText || ""));
}

export function getCleanItemNote(item) {
  if (!item) return "";
  const rawNote = String(item.notes_display || item.notes || "").trim();
  if (!rawNote) return "";
  if (CATALOG_BOILERPLATE_NOTES.has(rawNote)) return "";
  if (isCurrencyBoilerplateNote(item, rawNote)) return "";
  return rawNote;
}

export function getCleanItemSource(item) {
  if (!item) return "";
  const rawSource = String(item.source_display || item.source || "").trim();
  if (!rawSource || rawSource.toLowerCase() === "currency") return "";
  return rawSource;
}

export function classifyBackpackGroup(item) {
  const typeKey = normalizeLookupKey(item?.type);
  if (typeKey === "currency") return "currency";
  if (isItemEquippable(item)) return "equippable";
  if (
    CONSUMABLE_ITEM_TYPES.has(typeKey) ||
    Boolean(item?.effect_summary || item?.healing_expression || item?.spell_name || item?.damage_expression)
  ) {
    return "consumable";
  }
  const cleanNote = getCleanItemNote(item);
  const cleanSource = getCleanItemSource(item);
  const tags = (item?.tags_display || item?.tags || []).filter(Boolean);
  if (
    STORY_ITEM_TYPES.has(typeKey) ||
    Boolean(cleanSource) ||
    tags.length > 0 ||
    Boolean(cleanNote && !item?.rules_name)
  ) {
    return "story";
  }
  return "supplies";
}

export function formatBackpackItemMeta(item, { dualWieldReady = false } = {}) {
  if (!item) return "";
  const cleanSource = getCleanItemSource(item);
  if (isItemEquippable(item)) {
    const typeKey = normalizeLookupKey(item.type);
    const statLine =
      typeKey === "weapon" || typeKey === "armor" || typeKey === "shield"
        ? formatEquipStatLine(item, { dualWieldReady })
        : "";
    return [statLine, cleanSource && `来源：${cleanSource}`].filter(Boolean).join(" · ");
  }

  const parts = [];
  if (item.spell_name) {
    parts.push(`${item.spell_level ?? "?"}环 · ${item.spell_name}`);
  }
  if (!item.effect_summary) {
    if (item.healing_expression) {
      parts.push(`治疗 ${item.healing_expression}`);
    }
    if (item.damage_expression) {
      const dmgType = item.damage_type_display || item.damage_type || "";
      parts.push(`伤害 ${item.damage_expression}${dmgType ? ` ${dmgType}` : ""}`);
    }
    if (Number(item.armor_class_bonus || 0) > 0) {
      parts.push(`护甲 +${item.armor_class_bonus}`);
    }
  }
  if (cleanSource) {
    parts.push(`来源：${cleanSource}`);
  }
  return parts.join(" · ");
}

const BACKPACK_GROUP_DEFS = [
  { id: "equippable", label: "备用装备", layout: "detailed" },
  { id: "consumable", label: "消耗与奇物", layout: "detailed" },
  { id: "story", label: "线索与要物", layout: "detailed" },
  { id: "supplies", label: "随身物资", layout: "grid" },
];

export function partitionBackpackItems(backpackItems = []) {
  const currencyItems = [];
  const buckets = {
    equippable: [],
    consumable: [],
    story: [],
    supplies: [],
  };

  for (const item of backpackItems || []) {
    if (!item || Number(item.quantity ?? 1) <= 0) continue;
    const groupKey = classifyBackpackGroup(item);
    if (groupKey === "currency") {
      currencyItems.push(item);
    } else if (buckets[groupKey]) {
      buckets[groupKey].push(item);
    } else {
      buckets.supplies.push(item);
    }
  }

  const groups = BACKPACK_GROUP_DEFS.filter((def) => buckets[def.id].length > 0).map((def) => ({
    ...def,
    items: buckets[def.id],
  }));

  return {
    currencyItems,
    groups,
  };
}
