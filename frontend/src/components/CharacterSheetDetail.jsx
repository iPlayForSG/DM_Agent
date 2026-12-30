import React, { useState } from "react";
import DescriptionTooltip, { TooltipSpellProvider } from "../DescriptionTooltip";
import { IconAdventurer, IconTome } from "./Icons";
import {
  ABILITY_METHOD_LABELS,
  SKILL_LABELS,
  STATS,
  formatAbilityModifier,
  formatMagicInitiateChoiceSummary,
  formatSigned,
  formatSpellSlotStatus,
  localizeAlignment,
  localizeBackgroundName,
  localizeClassName,
  localizeClassResource,
  localizeDefeatState,
  localizeEquipmentMode,
  localizeEquipmentType,
  localizeName,
  localizeOriginFeat,
  localizeSpeciesName,
  localizeSpellcastingMode,
  localizeStat,
  localizeSubclassName,
} from "../dndLabels";
import {
  equipSlotLabel,
  equipSlotOrder,
  formatBackpackItemMeta,
  formatEquipStatLine,
  getCleanItemNote,
  isBodyArmorLockedInCombat,
  isItemEquippable,
  isShieldItem,
  normalizeActiveInventory,
  partitionBackpackItems,
} from "../inventoryUi";
import {
  ALL_SKILL_KEYS,
  SKILL_GLOSSARY,
  computeSkillModifier,
  getAbilityTooltip,
  getClassTooltip,
  getFeatTooltip,
  getOriginFeatTooltip,
  getSkillTooltip,
  getSpeciesTooltip,
  getSpeciesTraitTooltip,
  getTermTooltip,
  getWeaponPropertyTooltip,
  resolveSkillKey,
} from "../dndGlossary";

export function BackpackLedger({
  items = [],
  compact = false,
  inCombat = false,
  dualWieldReady = false,
  equipDisabled = false,
  onToggleEquip,
  emptyText = "行囊中暂无未穿戴物品。",
}) {
  const { currencyItems, groups } = partitionBackpackItems(items);
  if (currencyItems.length === 0 && groups.length === 0) {
    return <p className="empty-text inventory-empty-text">{emptyText}</p>;
  }

  return (
    <div className={`inventory-ledger ${compact ? "is-compact" : ""}`}>
      {currencyItems.length > 0 && (
        <div className="inventory-purse-bar" aria-label="随身钱袋">
          <span className="inventory-purse-label">随身钱袋</span>
          <div className="inventory-purse-coins">
            {currencyItems.map((coin, idx) => {
              const coinName = coin.name_display || coin.name;
              const qty = Number(coin.quantity ?? 0);
              return (
                <span key={`coin-${coin._invIndex ?? idx}-${coin.name}`} className="inventory-coin-pill">
                  <DescriptionTooltip
                    label={coinName}
                    metadata={[coin.type_display || localizeEquipmentType(coin.type), `数量 ${qty}`]}
                    description={coin.description_display || coin.description || coin.notes_display || coin.notes}
                  />
                  <strong className="inventory-coin-qty">{qty}</strong>
                </span>
              );
            })}
          </div>
        </div>
      )}

      {groups.map((group) => (
        <div key={group.id} className={`inventory-group is-${group.id}`}>
          <div className="inventory-group-head">
            <span className="inventory-group-title">{group.label}</span>
            <span className="inventory-group-count">{group.items.length}</span>
          </div>

          {group.layout === "grid" ? (
            <div className={`inventory-supply-grid ${group.items.length === 1 ? "is-single" : ""}`}>
              {group.items.map((item, idx) => {
                const qty = Number(item.quantity || 1);
                const typeLabel = item.type_display || localizeEquipmentType(item.type);
                return (
                  <div
                    key={`sup-${item._invIndex ?? idx}-${item.name}`}
                    className="inventory-supply-cell"
                  >
                    <span className="inventory-supply-dot" aria-hidden="true" />
                    <span className="inventory-supply-name">
                      <DescriptionTooltip
                        label={item.name_display || item.name}
                        metadata={[typeLabel, qty > 1 ? `数量 ×${qty}` : ""].filter(Boolean)}
                        description={item.description_display || item.description || item.notes_display || item.notes}
                      />
                    </span>
                    {qty > 1 && <em className="inventory-qty">×{qty}</em>}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="inventory-entry-list">
              {group.items.map((item, idx) => {
                const qty = Number(item.quantity || 1);
                const equippable = isItemEquippable(item);
                const canShowEquipBtn = Boolean(onToggleEquip && equippable);
                const bodyArmorLocked = isBodyArmorLockedInCombat(item, inCombat);
                const badgeLabel = equippable
                  ? equipSlotLabel(item)
                  : item.type_display || localizeEquipmentType(item.type);
                const metaLine = formatBackpackItemMeta(item, { dualWieldReady });
                const cleanNote = getCleanItemNote(item);
                const tags = (item.tags_display || item.tags || []).filter(Boolean);
                const rawProps = item.properties || [];
                const displayProps = item.properties_display || rawProps;

                return (
                  <div
                    key={`ent-${item._invIndex ?? idx}-${item.name}`}
                    className={`inventory-entry is-${group.id} ${compact ? "is-compact" : ""} ${
                      canShowEquipBtn ? "has-action" : ""
                    }`}
                  >
                    <div className="inventory-entry-main">
                      <div className="inventory-entry-title-row">
                        <span className={`inventory-type-tag is-${group.id}`}>{badgeLabel}</span>
                        <strong className="inventory-entry-name">
                          <DescriptionTooltip
                            label={item.name_display || item.name}
                            metadata={[badgeLabel, metaLine, qty > 1 ? `数量 ×${qty}` : ""].filter(Boolean)}
                            description={
                              item.description_display || item.description || item.notes_display || item.notes
                            }
                          />
                        </strong>
                        {qty > 1 && <em className="inventory-qty">×{qty}</em>}
                      </div>

                      {metaLine && <span className="inventory-entry-meta">{metaLine}</span>}

                      {!compact && equippable && (displayProps.length > 0 || item.weapon_mastery) && (
                        <small className="equip-prop-line">
                          {displayProps.map((prop, propIndex) => {
                            const propTip = getWeaponPropertyTooltip(prop || rawProps[propIndex]);
                            return (
                              <React.Fragment key={`${item.name}-${prop}`}>
                                {propIndex > 0 && " · "}
                                <DescriptionTooltip
                                  label={propTip.label}
                                  metadata={propTip.metadata}
                                  description={propTip.description}
                                />
                              </React.Fragment>
                            );
                          })}
                          {item.weapon_mastery && (
                            <>
                              {displayProps.length > 0 && " · "}
                              <span className="equip-mastery-pill">精通：{item.weapon_mastery}</span>
                            </>
                          )}
                        </small>
                      )}

                      {item.effect_summary && (
                        <span className="item-effect-summary">{item.effect_summary}</span>
                      )}

                      {cleanNote && (
                        <p className={`inventory-entry-note ${compact ? "is-clamped" : ""}`}>{cleanNote}</p>
                      )}

                      {tags.length > 0 && (
                        <div className="inventory-tag-row">
                          {tags.map((tag) => (
                            <span key={`${item.name}-tag-${tag}`} className="inventory-tag-pill">
                              {tag}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>

                    {canShowEquipBtn && (
                      <button
                        type="button"
                        className="equip-toggle-btn"
                        disabled={equipDisabled || bodyArmorLocked}
                        title={bodyArmorLocked ? "战斗进行中无法穿脱护甲" : "穿戴至装备栏"}
                        onClick={() => onToggleEquip(item)}
                      >
                        装备
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

export function SpellNames({ names, options = [] }) {
  return names.map((name, index) => {
    const spell = options.find((option) => [option.name, option.nameEN, option.name_display].includes(name)) || {};
    const metadata = [
      spell.level === 0 ? "戏法" : spell.level != null ? `${spell.level} 环` : "",
      spell.school_display || spell.school,
      (spell.casting_time || spell.castingTime) && `施法时间：${spell.casting_time || spell.castingTime}`,
      spell.range && `距离：${spell.range}`,
      spell.duration && `持续：${spell.duration}`,
      spell.components && `成分：${spell.components}`,
      spell.concentration && "需要专注",
      spell.ritual && "仪式",
    ];
    return (
      <React.Fragment key={name}>
        {index > 0 && "、"}
        <DescriptionTooltip
          label={localizeName(spell.name_display || spell.name || name)}
          description={spell.description_display || spell.description || spell.desc}
          metadata={metadata}
          extra={spell.higher_levels || spell.higherLevels}
        />
      </React.Fragment>
    );
  });
}

export default function CharacterSheetDetail({
  character,
  onSavePersona,
  isPersonaSaving = false,
  onToggleEquip,
  equipDisabled = false,
}) {
  const [editingCharacterId, setEditingCharacterId] = useState(null);
  const [personaDraft, setPersonaDraft] = useState({
    gender: "",
    appearance: "",
    personality: "",
    backstory: "",
  });

  if (!character) {
    return (
      <div className="character-sheet-empty">
        <div className="empty-emblem">
          <IconTome size={28} />
        </div>
        <h2>选择一张角色卡</h2>
        <p className="info-text">从左侧名册中选择冒险者，展开完整的 D&amp;D 2024 角色卷宗。</p>
      </div>
    );
  }

  const stats = character.stats || {};
  const level = Number(character.level || 1);
  const profBonus = 2 + Math.floor((Math.max(1, level) - 1) / 4);
  const resources = Object.entries(character.resources || {});
  const inventory = normalizeActiveInventory(character.inventory);
  const equippedItems = inventory
    .filter((item) => Boolean(item.is_equipped))
    .sort((a, b) => equipSlotOrder(a) - equipSlotOrder(b));
  const backpackItems = inventory.filter((item) => !item.is_equipped);
  const hasEquippedShield = equippedItems.some((it) => isShieldItem(it));
  const equippedLightTotal = equippedItems
    .filter((it) => it.type === "weapon" && (it.properties || []).some((p) => p === "Light" || p === "轻型"))
    .reduce((sum, it) => sum + Number(it.quantity || 1), 0);
  const dualWieldReady = !hasEquippedShield && equippedLightTotal >= 2;
  const spells = character.spells || {};
  const cantrips = spells.cantrips_display || spells.cantrips || [];
  const prepared = spells.prepared_display || spells.prepared || [];
  const slots = Object.entries(spells.slots || {}).filter(([, slot]) => Number(slot?.total ?? slot ?? 0) > 0);
  const saves = Object.entries(character.save_proficiencies || {}).filter(([, proficient]) => Boolean(proficient));
  const statuses = character.status_effects_display || character.status_effects || [];
  const experiences = character.major_experiences || [];
  const starterChoices = Object.entries(character.starter_choice_ids || {});

  const rankBySkillKey = {};
  for (const [rawKey, rank] of Object.entries(character.skill_proficiencies || {})) {
    const resolved = resolveSkillKey(rawKey);
    if (resolved) rankBySkillKey[resolved] = Math.max(Number(rankBySkillKey[resolved] || 0), Number(rank || 0));
  }
  for (const expSkill of character.expertise_skills || []) {
    const resolved = resolveSkillKey(expSkill);
    if (resolved && rankBySkillKey[resolved] > 0) rankBySkillKey[resolved] = 2;
  }

  const speciesInfo = getSpeciesTooltip(character.species || character.race);
  const speciesLabel =
    character.species_display || localizeSpeciesName(character.species || character.race);
  const subspeciesLabel = character.subspecies_display || "";
  const speciesFullLabel = subspeciesLabel ? `${speciesLabel}（${subspeciesLabel}）` : speciesLabel;
  const speciesTraits = character.species_traits || [];
  const darkvisionFeet = Number(character.darkvision_feet || 0);
  const damageResistancesDisplay = character.damage_resistances_display || [];
  const classInfo = getClassTooltip(character.class_name);
  const rawOriginFeatInfo = getOriginFeatTooltip(character.origin_feat);
  const originMiSummary = formatMagicInitiateChoiceSummary(character, character.origin_feat);
  const originFeatInfo = originMiSummary
    ? {
        ...rawOriginFeatInfo,
        description: [originMiSummary, rawOriginFeatInfo.description].filter(Boolean).join("\n\n"),
      }
    : rawOriginFeatInfo;

  return (
    <TooltipSpellProvider spells={[spells.options, character.referenced_spells]}>
    <article className="character-sheet">
      <header className="character-sheet-hero">
        <div className="sheet-sigil" aria-hidden="true">
          <IconAdventurer size={34} />
        </div>
        <div className="character-sheet-headline">
          <p className="eyebrow">D&amp;D 2024 角色卡典藏卷宗</p>
          <h1>{character.name}</h1>
          <p>
            {character.gender ? `${character.gender} · ` : ""}
            <DescriptionTooltip
              label={speciesFullLabel}
              metadata={speciesInfo.metadata}
              description={speciesInfo.description}
            />{" "}
            · {localizeBackgroundName(character.background_name || character.background)} ·{" "}
            <DescriptionTooltip
              label={character.class_name_display || localizeClassName(character.class_name)}
              metadata={classInfo.metadata}
              description={classInfo.description}
            />{" "}
            {level}级{character.subclass_name ? `（${localizeSubclassName(character.subclass_name)}）` : ""} ·{" "}
            <DescriptionTooltip {...getTermTooltip("熟练加值", `熟练加值 +${profBonus}`)} />
          </p>
        </div>
      </header>

      <section className="sheet-vital-strip" aria-label="核心战斗指标">
        <div className="vital-cell vital-hp">
          <span>
            <DescriptionTooltip {...getTermTooltip("生命值", "生命值")} />
          </span>
          <strong>
            {character.hp_current}/{character.hp_max}
          </strong>
        </div>
        <div className="vital-cell">
          <span>
            <DescriptionTooltip {...getTermTooltip("临时生命", "临时生命")} />
          </span>
          <strong>{character.temp_hp || 0}</strong>
        </div>
        <div className="vital-cell">
          <span>
            <DescriptionTooltip {...getTermTooltip("护甲等级", "护甲等级 (AC)")} />
          </span>
          <strong>{character.ac}</strong>
        </div>
        <div className="vital-cell">
          <span>
            <DescriptionTooltip {...getTermTooltip("移动速度", "移动速度")} />
          </span>
          <strong>{character.speed} 尺</strong>
        </div>
        <div className="vital-cell">
          <span>
            <DescriptionTooltip {...getTermTooltip("先攻加值", "先攻加值")} />
          </span>
          <strong>{formatSigned(character.initiative_bonus)}</strong>
        </div>
        <div className="vital-cell">
          <span>
            <DescriptionTooltip {...getTermTooltip("生命骰", "生命骰")} />
          </span>
          <strong>
            {character.hit_dice_remaining ?? level}/{level}d{character.hit_die_size || 8}
          </strong>
        </div>
        <div className={`vital-cell ${Number(character.exhaustion_level || 0) > 0 ? "vital-warning" : ""}`}>
          <span>
            <DescriptionTooltip {...getTermTooltip("力竭等级", "力竭等级")} />
          </span>
          <strong>Lv.{character.exhaustion_level || 0}</strong>
        </div>
      </section>

      <div className="character-sheet-grid">
        <section className="sheet-panel ability-panel">
          <h3>六维属性</h3>
          <div className="ability-score-grid">
            {STATS.map((stat) => {
              const score = stats[stat] ?? 10;
              const abilityInfo = getAbilityTooltip(stat, {
                score,
                proficientSave: Boolean(character.save_proficiencies?.[stat]),
              });
              return (
                <div key={stat} className="ability-score">
                  <span>
                    <DescriptionTooltip
                      label={localizeStat(stat)}
                      metadata={abilityInfo.metadata}
                      description={abilityInfo.description}
                    />
                  </span>
                  <strong>{score}</strong>
                  <em>{formatAbilityModifier(score)}</em>
                </div>
              );
            })}
          </div>
          <p className="sheet-panel-note">
            生成方式：
            {ABILITY_METHOD_LABELS[character.ability_generation_method || "point_buy"] ||
              character.ability_generation_method}
          </p>
        </section>

        <section className="sheet-panel identity-panel">
          <h3>身份与状态</h3>
          <div className="sheet-data-grid">
            <div>
              <span>性别</span>
              <strong>{character.gender || "未记录"}</strong>
            </div>
            <div>
              <span>种族与血脉</span>
              <strong>
                <DescriptionTooltip
                  label={speciesFullLabel}
                  metadata={speciesInfo.metadata}
                  description={speciesInfo.description}
                />
              </strong>
            </div>
            {darkvisionFeet > 0 && (
              <div>
                <span>黑暗视觉</span>
                <strong>{darkvisionFeet} 尺</strong>
              </div>
            )}
            {damageResistancesDisplay.length > 0 && (
              <div>
                <span>天生抗性</span>
                <strong>{damageResistancesDisplay.join("、")}</strong>
              </div>
            )}
            <div>
              <span>等级</span>
              <strong>{level}级</strong>
            </div>
            {character.subclass_name && (
              <div>
                <span>子职业</span>
                <strong>{localizeSubclassName(character.subclass_name)}</strong>
              </div>
            )}
            <div>
              <span>阵营</span>
              <strong>{character.alignment_display || localizeAlignment(character.alignment) || "未说明"}</strong>
            </div>
            <div>
              <span>起源专长</span>
              <strong>
                {character.origin_feat ? (
                  <DescriptionTooltip
                    label={localizeOriginFeat(character.origin_feat)}
                    metadata={originFeatInfo.metadata}
                    description={originFeatInfo.description}
                  />
                ) : (
                  "未记录"
                )}
              </strong>
            </div>
            {(character.feats || []).length > 0 && (
              <div>
                <span>额外与进阶专长</span>
                <strong>
                  {(character.feats || []).map((featName, idx) => {
                    const info = getFeatTooltip(featName);
                    const featMiSummary = formatMagicInitiateChoiceSummary(character, featName);
                    const mergedDesc = featMiSummary
                      ? [featMiSummary, info.description].filter(Boolean).join("\n\n")
                      : info.description;
                    const displayLabel = character.feats_display?.[idx] || info.label || localizeOriginFeat(featName);
                    return (
                      <React.Fragment key={featName}>
                        {idx > 0 && "、"}
                        <DescriptionTooltip
                          label={displayLabel}
                          metadata={info.metadata}
                          description={mergedDesc}
                        />
                      </React.Fragment>
                    );
                  })}
                </strong>
              </div>
            )}
            <div>
              <span>经验值</span>
              <strong>{character.experience_points || 0}</strong>
            </div>
            <div>
              <span>
                <DescriptionTooltip {...getTermTooltip("英雄激励", "英雄激励")} />
              </span>
              <strong>{character.inspiration ? "已就绪（失败检定可重投）" : "无"}</strong>
            </div>
            {(Number(character.hp_current || 0) <= 0 ||
              Number(character.death_save_successes || 0) > 0 ||
              Number(character.death_save_failures || 0) > 0) && (
              <div>
                <span>
                  <DescriptionTooltip {...getTermTooltip("死亡豁免", "死亡豁免")} />
                </span>
                <strong>
                  成功 {character.death_save_successes || 0}/3 · 失败 {character.death_save_failures || 0}/3
                  {character.is_stable ? "（伤势稳定）" : ""}
                </strong>
              </div>
            )}
            <div>
              <span>当前状态</span>
              <strong>{localizeDefeatState(character.defeat_state)}</strong>
            </div>
          </div>
          {statuses.length > 0 && (
            <div className="tags sheet-tags">
              {statuses.map((status) => {
                const statusTip = getTermTooltip(status, status);
                return (
                  <span key={status} className="tag">
                    <DescriptionTooltip
                      label={status}
                      metadata={statusTip.metadata}
                      description={statusTip.description}
                    />
                  </span>
                );
              })}
            </div>
          )}
        </section>

        <section className="sheet-panel">
          <h3>全部技能与豁免（悬停虚线查看规则）</h3>
          {saves.length > 0 && (
            <p className="timeline-content" style={{ marginBottom: 8 }}>
              <strong>
                <DescriptionTooltip {...getTermTooltip("豁免检定", "豁免熟练")} />：
              </strong>
              {saves.map(([save], idx) => {
                const saveScore = Number(stats[save] ?? 10);
                const saveMod = Math.floor((saveScore - 10) / 2) + profBonus;
                const saveInfo = getAbilityTooltip(save, { score: saveScore, proficientSave: true });
                return (
                  <React.Fragment key={save}>
                    {idx > 0 && "、"}
                    <DescriptionTooltip
                      label={`${localizeStat(save)} ${formatSigned(saveMod)}`}
                      metadata={saveInfo.metadata}
                      description={saveInfo.description}
                    />
                  </React.Fragment>
                );
              })}
            </p>
          )}
          <div className="sheet-skill-matrix">
            {ALL_SKILL_KEYS.map((skillKey) => {
              const rank = Number(rankBySkillKey[skillKey] || 0);
              const mod = computeSkillModifier(stats, skillKey, rank, level, character.class_name);
              const skillInfo = getSkillTooltip(skillKey, { rank, modifier: mod });
              const abilityShort = localizeStat(SKILL_GLOSSARY[skillKey]?.ability || "");
              return (
                <div
                  key={skillKey}
                  className={`sheet-skill-row ${
                    rank >= 2 ? "is-expertise" : rank === 1 ? "is-proficient" : ""
                  }`}
                >
                  <span className="sheet-skill-name">
                    <span
                      className="sheet-skill-dot"
                      title={rank >= 2 ? "专精" : rank === 1 ? "熟练" : "未熟练"}
                      aria-hidden="true"
                    />
                    <DescriptionTooltip
                      label={`${SKILL_LABELS[skillKey] || skillInfo.label}${rank >= 2 ? "（专精）" : ""}`}
                      metadata={skillInfo.metadata}
                      description={skillInfo.description}
                    />
                    <small className="sheet-skill-ability">{abilityShort}</small>
                  </span>
                  <span className="sheet-skill-mod">{formatSigned(mod)}</span>
                </div>
              );
            })}
          </div>
        </section>

        {speciesTraits.length > 0 && (
          <section className="sheet-panel">
            <h3>种族与血脉特性 · {speciesFullLabel}</h3>
            <div className="feature-pill-list">
              {speciesTraits.map((trait, index) => {
                const fallbackTip = getSpeciesTraitTooltip(trait.name || trait.id);
                return (
                  <div className="timeline-content feature-line" key={`${trait.id || trait.name}-${index}`}>
                    <span className="feature-level-tag">起源</span>
                    <span>
                      <DescriptionTooltip
                        label={trait.name_display || fallbackTip.label || trait.name}
                        metadata={[trait.source_label || "D&D 2024 种族特性"].filter(Boolean)}
                        description={trait.description || fallbackTip.description}
                      />
                    </span>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {character.class_features?.length > 0 && (
          <section className="sheet-panel">
            <h3>职业特性</h3>
            <div className="feature-pill-list">
              {character.class_features.map((feature, index) => (
                <div className="timeline-content feature-line" key={`${feature.name}-${index}`}>
                  <span className="feature-level-tag">{feature.level}级</span>
                  <span>
                    <DescriptionTooltip
                      label={feature.name_display || feature.name}
                      metadata={[`${feature.level}级职业特性`, feature.source_label].filter(Boolean)}
                      description={feature.description_display || feature.description}
                    />
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}

        <section className="sheet-panel">
          <h3>职业资源</h3>
          {resources.length === 0 ? (
            <p className="empty-text">没有可追踪资源。</p>
          ) : (
            resources.map(([name, resource]) => (
              <div key={name} className="sheet-row">
                <DescriptionTooltip
                  label={resource.display_name || localizeClassResource(name)}
                  description={
                    resource.rules_text_display ||
                    resource.rules_text ||
                    resource.description_display ||
                    resource.description
                  }
                  metadata={[resource.rules_source].filter(Boolean)}
                />
                <strong>
                  {resource.current_value}/{resource.max_value}
                </strong>
              </div>
            ))
          )}
        </section>

        <section className="sheet-panel">
          <div className="sheet-panel-heading-row">
            <h3>装备栏</h3>
            <span className="equip-count-badge">已装备 {equippedItems.length} 项</span>
          </div>
          {equippedItems.length === 0 ? (
            <p className="empty-text">尚未穿戴武器或护甲（可在下方行囊中点击「装备」）。</p>
          ) : (
            <div className="equipment-slot-list">
              {equippedItems.map((item) => {
                const rawProps = item.properties || [];
                const displayProps = item.properties_display || rawProps;
                const qty = Number(item.quantity || 1);
                const statLine = formatEquipStatLine(item, { dualWieldReady });
                return (
                  <div key={`eq-${item._invIndex}-${item.name}`} className="equip-slot-card">
                    <div className="equip-slot-main">
                      <div className="equip-slot-title-row">
                        <span className="equip-slot-tag">{equipSlotLabel(item)}</span>
                        <strong>
                          <DescriptionTooltip
                            label={item.name_display || item.name}
                            metadata={[equipSlotLabel(item), statLine].filter(Boolean)}
                            description={
                              item.description_display || item.description || item.notes_display || item.notes
                            }
                          />
                        </strong>
                        {qty > 1 && <em className="equip-qty">×{qty}</em>}
                      </div>
                      {statLine && <span className="equip-stat-line">{statLine}</span>}
                      {(displayProps.length > 0 || item.weapon_mastery) && (
                        <small className="equip-prop-line">
                          {displayProps.map((prop, propIndex) => {
                            const propTip = getWeaponPropertyTooltip(prop || rawProps[propIndex]);
                            return (
                              <React.Fragment key={`${item.name}-${prop}`}>
                                {propIndex > 0 && " · "}
                                <DescriptionTooltip
                                  label={propTip.label}
                                  metadata={propTip.metadata}
                                  description={propTip.description}
                                />
                              </React.Fragment>
                            );
                          })}
                          {item.weapon_mastery && (
                            <>
                              {displayProps.length > 0 && " · "}
                              <span className="equip-mastery-pill">精通：{item.weapon_mastery}</span>
                            </>
                          )}
                        </small>
                      )}
                    </div>
                    {onToggleEquip && (
                      <button
                        type="button"
                        className="equip-toggle-btn is-unequip"
                        disabled={equipDisabled}
                        onClick={() =>
                          onToggleEquip(character.character_id, {
                            item_name: item.name,
                            item_index: item._invIndex,
                            is_equipped: false,
                          })
                        }
                      >
                        卸下
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className="sheet-panel">
          <h3>法术能力</h3>
          {cantrips.length === 0 && prepared.length === 0 && slots.length === 0 ? (
            <p className="empty-text">该角色没有记录法术。</p>
          ) : (
            <>
              <div className="sheet-data-grid compact">
                <div>
                  <span>施法属性</span>
                  <strong>
                    <DescriptionTooltip {...getAbilityTooltip(spells.ability)} />
                  </strong>
                </div>
                <div>
                  <span>施法方式</span>
                  <strong>
                    <DescriptionTooltip {...getTermTooltip(localizeSpellcastingMode(spells.casting_mode))} />
                  </strong>
                </div>
              </div>
              {slots.length > 0 && (
                <div className="tags sheet-tags">
                  {slots.map((slot) => (
                    <span key={slot[0]} className="tag">
                      {formatSpellSlotStatus(slot)}
                    </span>
                  ))}
                </div>
              )}
              {cantrips.length > 0 && (
                <p className="timeline-content">
                  <strong>戏法：</strong>
                  <SpellNames names={cantrips.map(localizeName)} options={spells.options} />
                </p>
              )}
              {prepared.length > 0 && (
                <p className="timeline-content">
                  <strong>准备：</strong>
                  <SpellNames names={prepared.map(localizeName)} options={spells.options} />
                </p>
              )}
            </>
          )}
        </section>

        <section className="sheet-panel inventory-panel">
          <div className="sheet-panel-heading-row">
            <h3>行囊与物品栏</h3>
            <span className="equip-count-badge">行囊 {backpackItems.length} 项</span>
          </div>
          <BackpackLedger
            items={backpackItems}
            dualWieldReady={dualWieldReady}
            equipDisabled={equipDisabled}
            onToggleEquip={
              onToggleEquip
                ? (item) =>
                    onToggleEquip(character.character_id, {
                      item_name: item.name,
                      item_index: item._invIndex,
                      is_equipped: true,
                    })
                : undefined
            }
          />
        </section>

        <section className="sheet-panel">
          <h3>起始行装方案</h3>
          <div className="sheet-data-grid">
            <div>
              <span>职业套装</span>
              <strong>{character.starter_option_id ? "已选择" : "未记录"}</strong>
            </div>
            <div>
              <span>装备方式</span>
              <strong>{localizeEquipmentMode(character.equipment_mode)}</strong>
            </div>
          </div>
          {starterChoices.length > 0 && <p className="timeline-content">套装选择：已记录 {starterChoices.length} 项</p>}
          {character.custom_purchase_items?.length > 0 && (
            <p className="timeline-content">自定义购买：已记录 {character.custom_purchase_items.length} 项</p>
          )}
          {character.custom_pending_item?.name && (
            <p className="timeline-content">待定装备：{character.custom_pending_item.name}</p>
          )}
        </section>

        <section className="sheet-panel persona-panel">
          <div className="sheet-panel-heading-row">
            <h3>人设扮演卷宗</h3>
            {onSavePersona && editingCharacterId !== character.character_id && (
              <button
                type="button"
                className="mini-action"
                onClick={() => {
                  setPersonaDraft({
                    gender: character.gender || "",
                    appearance: character.appearance || "",
                    personality: character.personality || "",
                    backstory: character.backstory || "",
                  });
                  setEditingCharacterId(character.character_id);
                }}
              >
                {character.appearance || character.personality || character.backstory ? "编辑人设" : "补充人设"}
              </button>
            )}
          </div>
          {editingCharacterId === character.character_id ? (
            <form
              className="persona-edit-form"
              onSubmit={async (event) => {
                event.preventDefault();
                if (!onSavePersona) return;
                const ok = await onSavePersona(character.character_id, personaDraft);
                if (ok !== false) setEditingCharacterId(null);
              }}
            >
              <div className="form-group">
                <label>性别</label>
                <input
                  maxLength={24}
                  placeholder="例如：男 / 女 / 无性别"
                  value={personaDraft.gender}
                  onChange={(e) => setPersonaDraft((prev) => ({ ...prev, gender: e.target.value }))}
                />
              </div>
              <div className="form-group">
                <label>外貌与衣着特征</label>
                <textarea
                  className="text-block persona-textarea-compact"
                  placeholder="例如：银灰短发，左眉有一道浅疤，披着打过补丁的深青旅人斗篷…"
                  value={personaDraft.appearance}
                  onChange={(e) => setPersonaDraft((prev) => ({ ...prev, appearance: e.target.value }))}
                />
              </div>
              <div className="form-group">
                <label>性格、举止与说话口癖</label>
                <textarea
                  className="text-block persona-textarea-compact"
                  placeholder="例如：说话干脆简短，紧张时会摩挲铜戒；讨厌盛气凌人的贵族腔…"
                  value={personaDraft.personality}
                  onChange={(e) => setPersonaDraft((prev) => ({ ...prev, personality: e.target.value }))}
                />
              </div>
              <div className="form-group">
                <label>过往背景、秘密或执念</label>
                <textarea
                  className="text-block"
                  placeholder="例如：曾是雾港巡夜学徒，随身带着失踪导师留下的半枚断钥…"
                  value={personaDraft.backstory}
                  onChange={(e) => setPersonaDraft((prev) => ({ ...prev, backstory: e.target.value }))}
                />
              </div>
              <div className="btn-row">
                <button
                  type="button"
                  className="btn-text"
                  disabled={isPersonaSaving}
                  onClick={() => {
                    setEditingCharacterId(null);
                  }}
                >
                  取消
                </button>
                <button type="submit" className="btn-primary" disabled={isPersonaSaving}>
                  {isPersonaSaving ? "保存中…" : "保存人设"}
                </button>
              </div>
            </form>
          ) : !character.appearance && !character.personality && !character.backstory ? (
            <p className="empty-text">
              尚未记录人设细节。补充外貌、性格口癖或过往执念后，DM 会在 NPC 初见反应与剧情推进中自然呼应。
            </p>
          ) : (
            <div className="persona-readout">
              {character.appearance && (
                <div className="persona-field">
                  <span>外貌特征</span>
                  <p>{character.appearance}</p>
                </div>
              )}
              {character.personality && (
                <div className="persona-field">
                  <span>性格与口癖</span>
                  <p>{character.personality}</p>
                </div>
              )}
              {character.backstory && (
                <div className="persona-field">
                  <span>过往与执念</span>
                  <p>{character.backstory}</p>
                </div>
              )}
            </div>
          )}
        </section>

        <section className="sheet-panel experiences-panel">
          <h3>重要经历</h3>
          {experiences.length === 0 ? (
            <p className="empty-text">还没有记录重要经历。</p>
          ) : (
            experiences.map((entry, index) => (
              <p key={`${entry}-${index}`} className="timeline-content">
                {entry}
              </p>
            ))
          )}
        </section>
      </div>
    </article>
    </TooltipSpellProvider>
  );
}
