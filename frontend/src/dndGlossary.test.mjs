import assert from "node:assert/strict";
import test from "node:test";
import { SKILL_LABELS, STATS, ORIGIN_FEAT_LABELS, SPECIES_NAME_LABELS, CLASS_NAME_LABELS } from "./dndLabels.js";
import {
  ALL_SKILL_KEYS,
  computeSkillModifier,
  getAbilityTooltip,
  getClassTooltip,
  getOriginFeatTooltip,
  getSkillTooltip,
  getSpeciesTooltip,
  getTermTooltip,
  getWeaponPropertyTooltip,
} from "./dndGlossary.js";

test("all 18 D&D 2024 skills have complete Chinese tooltips and accurate modifier calculation", () => {
  assert.equal(ALL_SKILL_KEYS.length, 18);
  assert.deepEqual(new Set(ALL_SKILL_KEYS), new Set(Object.keys(SKILL_LABELS)));

  for (const key of ALL_SKILL_KEYS) {
    const byKey = getSkillTooltip(key, { rank: 1, modifier: 4 });
    assert.ok(byKey.label, `${key} missing label`);
    assert.ok(byKey.description.length >= 20, `${key} description too short`);
    assert.ok(byKey.metadata.some((m) => m.startsWith("关联属性：")), `${key} missing ability metadata`);

    const byChinese = getSkillTooltip(SKILL_LABELS[key]);
    assert.equal(byChinese.description, byKey.description);
  }

  const stats = { strength: 10, dexterity: 16, constitution: 14, intelligence: 12, wisdom: 10, charisma: 8 };
  assert.equal(computeSkillModifier(stats, "Stealth", 0, 1, "Rogue"), 3);
  assert.equal(computeSkillModifier(stats, "Stealth", 1, 1, "Rogue"), 5);
  assert.equal(computeSkillModifier(stats, "Stealth", 2, 1, "Rogue"), 7);
  // Bard Jack of All Trades at level 2 adds half proficiency (+1) to unproficient skills
  assert.equal(computeSkillModifier(stats, "Athletics", 0, 2, "Bard"), 1);
});

test("abilities, origin feats, species, classes, weapon properties, and core terms provide descriptions", () => {
  for (const stat of STATS) {
    const tip = getAbilityTooltip(stat, { score: 14 });
    assert.ok(tip.description.length >= 20, `${stat} missing ability description`);
  }

  for (const feat of Object.keys(ORIGIN_FEAT_LABELS)) {
    const tip = getOriginFeatTooltip(feat);
    assert.ok(tip.description.length >= 20, `${feat} missing origin feat description`);
  }

  for (const species of Object.keys(SPECIES_NAME_LABELS)) {
    const tip = getSpeciesTooltip(species);
    assert.ok(tip.description.length >= 20, `${species} missing species description`);
  }

  for (const cls of Object.keys(CLASS_NAME_LABELS)) {
    const tip = getClassTooltip(cls);
    assert.ok(tip.description.length >= 15, `${cls} missing class description`);
  }

  for (const prop of ["Finesse", "Light", "Versatile", "Reach", "Nick", "Vex", "Topple", "灵巧", "迅击"]) {
    const tip = getWeaponPropertyTooltip(prop);
    assert.ok(tip.description.length >= 15, `${prop} missing weapon property description`);
  }

  for (const term of [
    "护甲等级",
    "先攻加值",
    "生命骰",
    "熟练加值",
    "英雄激励",
    "力竭等级",
    "专注",
    "优势",
    "附赠动作",
    "受擒",
    "擒抱",
    "耳聋",
    "石化",
  ]) {
    const tip = getTermTooltip(term);
    assert.ok(tip.description.length >= 15, `${term} missing core term description`);
  }
  assert.equal(getTermTooltip("擒抱").description, getTermTooltip("受擒").description);
});
