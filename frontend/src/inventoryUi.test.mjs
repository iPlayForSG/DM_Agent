import test from "node:test";
import assert from "node:assert/strict";
import {
  classifyBackpackGroup,
  formatBackpackItemMeta,
  getCleanItemNote,
  isBodyArmorLockedInCombat,
  isItemEquippable,
  normalizeActiveInventory,
  partitionBackpackItems,
} from "./inventoryUi.js";

test("normalizeActiveInventory filters depleted items before assigning _invIndex", () => {
  const active = normalizeActiveInventory([
    { name: "Dagger", quantity: 2, is_equipped: true },
    { name: "Empty Vial", quantity: 0, is_equipped: false },
    { name: "Javelin", quantity: 4, is_equipped: false },
  ]);
  assert.equal(active.length, 2);
  assert.equal(active[0]._invIndex, 0);
  assert.equal(active[1].name, "Javelin");
  assert.equal(active[1]._invIndex, 1);
});

test("partitionBackpackItems separates currency, equippable gear, consumables, story clues, and mundane supplies", () => {
  const items = [
    {
      name: "金币",
      quantity: 19,
      type: "currency",
      source: "currency",
      notes: "每枚金币价值100铜币。1金币＝10银币＝100铜币；1银金币＝50铜币；1铂金币＝10金币。",
    },
    {
      name: "Javelin",
      name_display: "标枪",
      quantity: 6,
      type: "weapon",
      equippable: true,
      attack_bonus: 4,
      damage_expression: "1d6+2",
      damage_type_display: "穿刺",
    },
    {
      name: "Potion of Healing",
      name_display: "治疗药水",
      quantity: 2,
      type: "potion",
      equippable: false,
      effect_summary: "动作饮用：恢复 2d4+2 生命值",
    },
    {
      name: "旧酒馆账簿与楼层铜匙",
      quantity: 1,
      type: "gear",
      equippable: false,
      source: "巨魔头骨巷旧酒馆吧台暗格",
      notes: "记载旧日供货商与老主顾的褪色账簿，夹袋内附备用铜匙。",
    },
    {
      name: "黑网残笺",
      quantity: 1,
      type: "evidence",
      equippable: false,
      tags: ["散塔林会"],
    },
    {
      name: "Rations",
      name_display: "干粮",
      rules_name: "Rations",
      quantity: 9,
      type: "gear",
      equippable: false,
      notes: "",
    },
    {
      name: "Backpack",
      name_display: "背包",
      rules_name: "Backpack",
      quantity: 1,
      type: "gear",
      equippable: false,
      notes: "",
    },
  ];

  const { currencyItems, groups } = partitionBackpackItems(items);
  assert.equal(currencyItems.length, 1);
  assert.equal(currencyItems[0].name, "金币");
  assert.equal(getCleanItemNote(currencyItems[0]), "");

  assert.deepEqual(
    groups.map((g) => [g.id, g.items.map((it) => it.name)]),
    [
      ["equippable", ["Javelin"]],
      ["consumable", ["Potion of Healing"]],
      ["story", ["旧酒馆账簿与楼层铜匙", "黑网残笺"]],
      ["supplies", ["Rations", "Backpack"]],
    ],
  );
});

test("formatBackpackItemMeta omits redundant quantity prefixes while preserving combat stats and provenance", () => {
  const javelinMeta = formatBackpackItemMeta({
    name: "Javelin",
    quantity: 6,
    type: "weapon",
    equippable: true,
    attack_bonus: 4,
    damage_expression: "1d6+2",
    damage_type_display: "穿刺",
  });
  assert.equal(javelinMeta, "命中 +4 · 1d6+2 穿刺");
  assert.equal(javelinMeta.includes("数量"), false);

  const clueMeta = formatBackpackItemMeta({
    name: "旧酒馆账簿与楼层铜匙",
    quantity: 1,
    type: "gear",
    equippable: false,
    source: "巨魔头骨巷旧酒馆吧台暗格",
  });
  assert.equal(clueMeta, "来源：巨魔头骨巷旧酒馆吧台暗格");

  const scrollMeta = formatBackpackItemMeta({
    name: "法术卷轴",
    quantity: 2,
    type: "scroll",
    equippable: false,
    spell_level: 1,
    spell_name: "护盾术",
  });
  assert.equal(scrollMeta, "1环 · 护盾术");
});

test("isItemEquippable and isBodyArmorLockedInCombat handle fallback raw inventory items accurately", () => {
  assert.equal(isItemEquippable({ name: "Longsword", type: "weapon" }), true);
  assert.equal(isItemEquippable({ name: "Lute", type: "tool" }), true);
  assert.equal(isItemEquippable({ name: "鲁特琴", type: "gear" }), true);
  assert.equal(isItemEquippable({ name: "Backpack", type: "gear" }), false);
  assert.equal(classifyBackpackGroup({ name: "Arrows", type: "ammunition", notes: "20 arrows per purchase." }), "consumable");
  assert.equal(getCleanItemNote({ name: "Arrows", type: "ammunition", notes: "20 arrows per purchase." }), "");

  assert.equal(isBodyArmorLockedInCombat({ name: "Chain Mail", type: "armor" }, true), true);
  assert.equal(isBodyArmorLockedInCombat({ name: "Shield", type: "armor", armor_kind: "shield" }, true), false);
  assert.equal(isBodyArmorLockedInCombat({ name: "盾牌", type: "armor" }, true), false);
});
