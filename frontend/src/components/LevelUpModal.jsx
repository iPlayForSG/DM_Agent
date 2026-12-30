import React, { useEffect, useRef, useState } from "react";
import { commitCharacterLevelUp, previewCharacterLevelUp } from "../api";
import DescriptionTooltip, { TooltipSpellProvider } from "../DescriptionTooltip";
import { SpellNames } from "./CharacterSheetDetail";
import { IconD20, IconSpark } from "./Icons";
import {
  STATS,
  formatAbilityModifier,
  formatSigned,
  getSpellLevel,
  localizeClassName,
  localizeSkill,
  localizeSpellVariant,
  localizeSpellcastingMode,
  localizeStat,
} from "../dndLabels";
import {
  computeSkillModifier,
  getAbilityTooltip,
  getFeatTooltip,
  getSkillTooltip,
  getSpellTooltipProps,
  getTermTooltip,
} from "../dndGlossary";

export default function LevelUpModal({
  gameId,
  character,
  stateVersion = "",
  onClose,
  onSuccess,
}) {
  const targetLevel = Number(character?.level || 1) + 1;

  // Structural choices trigger authoritative read-only backend diff preview
  const [structuralDraft, setStructuralDraft] = useState({
    subclass_id: character?.subclass_id || "",
    subclass_spell_variant: character?.subclass_spell_variant || "",
    advancement_mode: "asi",
    ability_increases: ["", ""],
    feat_id: "",
    feat_ability: "",
    bonus_spells: character?.bonus_spells || [],
    mystic_arcanum: character?.mystic_arcanum || {},
  });

  // Client-toggled selections against preview catalog
  const [hpMethod, setHpMethod] = useState("average");
  const [expertiseSkills, setExpertiseSkills] = useState(character?.expertise_skills || []);
  const [selectedCantrips, setSelectedCantrips] = useState([]);
  const [selectedPrepared, setSelectedPrepared] = useState([]);
  const [spellLevelTab, setSpellLevelTab] = useState("all");
  const [featCategoryTab, setFeatCategoryTab] = useState("all");

  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [previewError, setPreviewError] = useState("");
  const [submitError, setSubmitError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const initializedRef = useRef(false);

  const requestKey = JSON.stringify({
    subclass_id: structuralDraft.subclass_id,
    subclass_spell_variant: structuralDraft.subclass_spell_variant,
    advancement_mode: structuralDraft.advancement_mode,
    ability_increases: structuralDraft.ability_increases.filter(Boolean),
    feat_id: structuralDraft.advancement_mode === "feat" ? structuralDraft.feat_id : "",
    feat_ability: structuralDraft.advancement_mode === "feat" ? structuralDraft.feat_ability : "",
    bonus_spells: structuralDraft.bonus_spells,
    mystic_arcanum: structuralDraft.mystic_arcanum,
  });

  function updateStructural(updater) {
    setLoading(true);
    setPreviewError("");
    setSubmitError("");
    setStructuralDraft((prev) => (typeof updater === "function" ? updater(prev) : { ...prev, ...updater }));
  }

  useEffect(() => {
    let cancelled = false;
    const payload = JSON.parse(requestKey);
    previewCharacterLevelUp(gameId, character.character_id, payload)
      .then((data) => {
        if (cancelled) return;
        setPreview(data);
        const allowedNames = new Set((data.spells || []).map((sp) => sp.name));
        const forcedCantripSet = new Set(data.forced_cantrips || []);
        const forcedSpellSet = new Set(data.forced_spells || []);
        if (!initializedRef.current) {
          initializedRef.current = true;
          setSelectedCantrips(
            (data.current_chosen_cantrips || []).filter((s) => allowedNames.has(s) && !forcedCantripSet.has(s)),
          );
          setSelectedPrepared(
            (data.current_chosen_prepared || []).filter((s) => allowedNames.has(s) && !forcedSpellSet.has(s)),
          );
          setExpertiseSkills(data.current_expertise_skills || []);
          if (data.is_epic_boon_level) {
            setFeatCategoryTab("epic_boon");
          }
        } else {
          setSelectedCantrips((curr) => curr.filter((s) => allowedNames.has(s) && !forcedCantripSet.has(s)));
          setSelectedPrepared((curr) =>
            curr.filter(
              (s) =>
                allowedNames.has(s) &&
                !forcedSpellSet.has(s) &&
                Number((data.spells || []).find((sp) => sp.name === s)?.level || 1) <= Number(data.max_spell_level || 0),
            ),
          );
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setPreviewError(err.message || "加载升级规则预览失败。");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [gameId, character.character_id, requestKey]);

  useEffect(() => {
    function handleKeyDown(event) {
      if (event.key === "Escape" && !submitting) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose, submitting]);

  const cantripTarget = Number(preview?.cantrip_target_total || 0);
  const preparedTarget = Number(preview?.prepared_target_total || 0);
  const maxSpellLevel = Number(preview?.max_spell_level || 0);
  const expertiseTarget = Number(preview?.expertise_target_total || 0);
  const priorExpertiseCount = (preview?.current_expertise_skills || []).length;
  const needsExpertisePanel = expertiseTarget > priorExpertiseCount || (expertiseTarget > 0 && expertiseSkills.length !== expertiseTarget);

  const forcedCantripSet = new Set(preview?.forced_cantrips || []);
  const forcedSpellSet = new Set(preview?.forced_spells || []);
  const cantripOptions = (preview?.spells || []).filter(
    (sp) => getSpellLevel(sp) === 0 && !forcedCantripSet.has(sp.name),
  );
  const preparedOptionsAll = (preview?.spells || []).filter(
    (sp) => getSpellLevel(sp) >= 1 && getSpellLevel(sp) <= maxSpellLevel && !forcedSpellSet.has(sp.name),
  );
  const availableSpellLevels = Array.from(
    new Set(preparedOptionsAll.map((sp) => getSpellLevel(sp))),
  ).sort((a, b) => a - b);

  const visiblePreparedOptions = preparedOptionsAll.filter((sp) => {
    if (spellLevelTab === "all") return true;
    if (spellLevelTab === "selected") return selectedPrepared.includes(sp.name);
    return getSpellLevel(sp) === Number(spellLevelTab);
  });

  // Validation checklist
  const validationErrors = [...(preview?.choice_errors || [])];
  if (preview) {
    if (expertiseTarget > 0 && expertiseSkills.length !== expertiseTarget) {
      validationErrors.push(`请选择 ${expertiseTarget} 项技能专精（当前已选 ${expertiseSkills.length} 项）。`);
    }
    if (cantripTarget > 0 && selectedCantrips.length !== cantripTarget) {
      validationErrors.push(`请选择 ${cantripTarget} 道戏法（当前已选 ${selectedCantrips.length} 道）。`);
    }
    if (preparedTarget > 0 && maxSpellLevel > 0 && selectedPrepared.length !== preparedTarget) {
      validationErrors.push(
        `请选择 ${preparedTarget} 道已准备/已知法术（当前已选 ${selectedPrepared.length} 道）。`,
      );
    }
  }
  const primaryValidationHint = validationErrors[0] || "";

  const availableFeats = preview?.available_feats || [];
  const filteredFeats = availableFeats.filter((feat) => {
    if (featCategoryTab === "all") return true;
    if (featCategoryTab === "epic_boon") return feat.category === "epic_boon";
    return feat.category !== "epic_boon";
  });
  const activeFeat = availableFeats.find((f) => f.id === structuralDraft.feat_id) || null;
  const milestoneReason =
    preview?.milestone_reason || character?.pending_level_up_reasons?.[0] || "";

  const slotChanges = [];
  if (preview) {
    const allSlotLevels = Array.from(
      new Set([...Object.keys(preview.old_slots || {}), ...Object.keys(preview.new_slots || {})]),
    ).sort((a, b) => Number(a) - Number(b));
    for (const lvl of allSlotLevels) {
      const prevCount = Number(preview.old_slots?.[lvl] || 0);
      const nextCount = Number(preview.new_slots?.[lvl] || 0);
      if (nextCount !== prevCount) {
        slotChanges.push({ level: lvl, oldCount: prevCount, newCount: nextCount });
      }
    }
  }

  function toggleCantrip(spellName) {
    setSubmitError("");
    setSelectedCantrips((curr) => {
      if (curr.includes(spellName)) return curr.filter((s) => s !== spellName);
      if (curr.length >= cantripTarget) return curr;
      return [...curr, spellName];
    });
  }

  function togglePrepared(spellName) {
    setSubmitError("");
    setSelectedPrepared((curr) => {
      if (curr.includes(spellName)) return curr.filter((s) => s !== spellName);
      if (curr.length >= preparedTarget) return curr;
      return [...curr, spellName];
    });
  }

  function toggleExpertise(skill) {
    setSubmitError("");
    setExpertiseSkills((curr) => {
      if (curr.includes(skill)) return curr.filter((s) => s !== skill);
      if (curr.length >= expertiseTarget) return curr;
      return [...curr, skill];
    });
  }

  function toggleBonusSpell(spellName) {
    const maxCount = Number(preview?.bonus_spell_count || 0);
    updateStructural((prev) => {
      const curr = prev.bonus_spells || [];
      if (curr.includes(spellName)) {
        return { ...prev, bonus_spells: curr.filter((s) => s !== spellName) };
      }
      if (curr.length >= maxCount) return prev;
      return { ...prev, bonus_spells: [...curr, spellName] };
    });
  }

  async function handleCommit() {
    if (!preview || primaryValidationHint || submitting) return;
    setSubmitting(true);
    setSubmitError("");
    try {
      const payload = {
        hp_method: hpMethod,
        subclass_id: structuralDraft.subclass_id,
        subclass_spell_variant: structuralDraft.subclass_spell_variant,
        advancement_mode: structuralDraft.advancement_mode,
        ability_increases:
          structuralDraft.advancement_mode === "asi"
            ? structuralDraft.ability_increases.filter(Boolean)
            : [],
        feat_id: structuralDraft.advancement_mode === "feat" ? structuralDraft.feat_id : "",
        feat_ability: structuralDraft.advancement_mode === "feat" ? structuralDraft.feat_ability : "",
        expertise_skills: expertiseTarget > 0 ? expertiseSkills : undefined,
        cantrips: cantripTarget > 0 ? selectedCantrips : undefined,
        prepared_spells: preparedTarget > 0 && maxSpellLevel > 0 ? selectedPrepared : undefined,
        bonus_spells: Number(preview.bonus_spell_count || 0) > 0 ? structuralDraft.bonus_spells : undefined,
        mystic_arcanum:
          (preview.arcanum_levels || []).length > 0 ? structuralDraft.mystic_arcanum : undefined,
        reason: milestoneReason || "领取里程碑升级",
        state_version: stateVersion,
      };
      const result = await commitCharacterLevelUp(gameId, character.character_id, payload);
      await onSuccess(result);
    } catch (err) {
      setSubmitError(err.message || "升级提交失败，请检查选项后重试。");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <TooltipSpellProvider
      spells={[
        preview?.spells,
        preview?.referenced_spells,
        character?.spells?.options,
        character?.referenced_spells,
      ]}
    >
    <div
      className="modal-overlay level-up-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="level-up-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="modal-content level-up-modal anime-pop">
        <header className="level-up-modal-header">
          <div className="level-up-title-group">
            <p className="eyebrow">
              <IconSpark size={13} /> D&amp;D 2024 角色升级卷宗
              {Number(character?.pending_level_ups || 0) > 0 && (
                <span className="level-up-token-pill">
                  待领取里程碑升级 ×{character.pending_level_ups}
                </span>
              )}
            </p>
            <h2 id="level-up-modal-title">
              {character.name} · {character.class_name_display || localizeClassName(character.class_name)}{" "}
              <span>
                {character.level}级 → {targetLevel}级
              </span>
            </h2>
          </div>
          <button
            type="button"
            className="btn-text level-up-close-btn"
            aria-label="关闭升级弹窗"
            disabled={submitting}
            onClick={onClose}
          >
            关闭
          </button>
        </header>

        <div className="level-up-modal-body">
          {previewError && (
            <div className="error-banner" role="alert">
              {previewError}
            </div>
          )}
          {submitError && (
            <div className="error-banner" role="alert">
              {submitError}
            </div>
          )}

          {!preview ? (
            <div className="level-up-loading-box" role="status">
              正在推演 {targetLevel} 级规则与属性变化…
            </div>
          ) : (
            <>
              {milestoneReason && (
                <div className="level-up-milestone-banner">
                  <strong>达成里程碑：</strong>
                  {milestoneReason}
                </div>
              )}
              {/* 顶部实时成长对照横幅 */}
              <section className="level-up-delta-strip" aria-label="本级核心数值变化预览">
                <div className="level-up-delta-cell">
                  <span>角色等级</span>
                  <strong>
                    Lv.{preview.old_level} → Lv.{preview.new_level}
                  </strong>
                </div>
                <div className="level-up-delta-cell is-highlight">
                  <span>
                    <DescriptionTooltip {...getTermTooltip("生命值", "生命上限成长")} />
                  </span>
                  <strong>
                    {hpMethod === "average"
                      ? `${preview.old_hp_max} → ${preview.projected_hp_max_average} (+${preview.average_hp_gain})`
                      : `投 1d${preview.hit_die} ${formatSigned(preview.new_con_mod)}${
                          preview.retro_con_hp > 0 ? ` (+${preview.retro_con_hp}追溯)` : ""
                        }${preview.feat_hp_bonus > 0 ? ` (+${preview.feat_hp_bonus}专长)` : ""}`}
                  </strong>
                </div>
                <div
                  className={`level-up-delta-cell ${
                    preview.new_proficiency_bonus > preview.old_proficiency_bonus ? "is-highlight" : ""
                  }`}
                >
                  <span>
                    <DescriptionTooltip {...getTermTooltip("熟练加值", "熟练加值")} />
                  </span>
                  <strong>
                    +{preview.old_proficiency_bonus} → +{preview.new_proficiency_bonus}
                  </strong>
                </div>
                <div className="level-up-delta-cell">
                  <span>
                    <DescriptionTooltip {...getTermTooltip("生命骰", "生命骰池")} />
                  </span>
                  <strong>
                    +1d{preview.hit_die}（共 {preview.new_level}d{preview.hit_die}）
                  </strong>
                </div>
              </section>

              {/* 1. 生命值成长方式选择 */}
              <section className="level-up-section">
                <div className="level-up-section-head">
                  <h3>生命值成长方式</h3>
                  <small>D&amp;D 2024 规则允许取生命骰固定均值或现场投掷</small>
                </div>
                <div className="level-up-hp-choices" role="radiogroup" aria-label="生命值成长方式">
                  <button
                    type="button"
                    className={`level-up-choice-card ${hpMethod === "average" ? "selected" : ""}`}
                    aria-pressed={hpMethod === "average"}
                    onClick={() => setHpMethod("average")}
                  >
                    <div className="choice-card-top">
                      <strong>取固定均值（稳健推荐）</strong>
                      <span className="choice-delta-badge">+{preview.average_hp_gain} HP</span>
                    </div>
                    <p>
                      固定基础 {Math.floor(preview.hit_die / 2) + 1} + 体质修正{" "}
                      {formatSigned(preview.new_con_mod)}
                      {preview.retro_con_hp > 0 ? ` + 体质提升追溯 +${preview.retro_con_hp}` : ""}
                      {preview.feat_hp_bonus > 0 ? ` + 专长/血脉加成 +${preview.feat_hp_bonus}` : ""}，生命上限升至{" "}
                      <strong>{preview.projected_hp_max_average}</strong>。
                    </p>
                  </button>
                  <button
                    type="button"
                    className={`level-up-choice-card ${hpMethod === "roll" ? "selected" : ""}`}
                    aria-pressed={hpMethod === "roll"}
                    onClick={() => setHpMethod("roll")}
                  >
                    <div className="choice-card-top">
                      <strong>
                        <IconD20 size={15} /> 现场投掷生命骰
                      </strong>
                      <span className="choice-delta-badge is-roll">1d{preview.hit_die}</span>
                    </div>
                    <p>
                      确认升级时现场投掷 <code>1d{preview.hit_die}</code> + 体质修正{" "}
                      {formatSigned(preview.new_con_mod)}（单级最低保底 +1）
                      {preview.retro_con_hp > 0 ? `，外加体质追溯 +${preview.retro_con_hp}` : ""}
                      {preview.feat_hp_bonus > 0 ? `，外加专长/血脉 +${preview.feat_hp_bonus}` : ""}，结果记入权威骰点记录。
                    </p>
                  </button>
                </div>
              </section>

              {/* 2. 本级新解锁职业特性与法术位 */}
              {((preview.new_features || []).length > 0 || slotChanges.length > 0) && (
                <section className="level-up-section">
                  <div className="level-up-section-head">
                    <h3>{preview.new_level} 级新解锁能力</h3>
                    <small>悬停带虚线的特性名称可查阅完整规则条文</small>
                  </div>
                  {(preview.new_features || []).length > 0 && (
                    <div className="level-up-feature-list">
                      {preview.new_features.map((feat, idx) => (
                        <div key={`${feat.name}-${idx}`} className="level-up-feature-pill">
                          <span className="feature-level-tag">{feat.level}级</span>
                          <DescriptionTooltip
                            label={feat.name_display || feat.name}
                            metadata={[`${feat.level}级特性`, feat.source_label].filter(Boolean)}
                            description={feat.description_display || feat.description}
                          />
                        </div>
                      ))}
                    </div>
                  )}
                  {slotChanges.length > 0 && (
                    <div className="level-up-slot-deltas">
                      <span className="slot-delta-title">法术位扩展：</span>
                      {slotChanges.map((sc) => (
                        <span key={sc.level} className="tag">
                          {sc.level}环法术位 {sc.oldCount} → <strong>{sc.newCount}</strong>
                        </span>
                      ))}
                    </div>
                  )}
                </section>
              )}

              {/* 3. 子职业与结社环境 */}
              {(preview.requires_subclass || (preview.spell_variants || []).length > 0) && (
                <section className="level-up-section">
                  <div className="level-up-section-head">
                    <h3>子职业道途选择</h3>
                    <small>3 级解锁专精道途，将决定后续子职特性与赠予法术</small>
                  </div>
                  {preview.requires_subclass && (
                    <div className="class-grid">
                      {(preview.subclasses || []).map((sub) => {
                        const isSelected = structuralDraft.subclass_id === sub.id;
                        return (
                          <button
                            type="button"
                            key={sub.id}
                            className={`class-card ${isSelected ? "selected" : ""}`}
                            aria-pressed={isSelected}
                            onClick={() =>
                              updateStructural((prev) => ({
                                ...prev,
                                subclass_id: sub.id,
                                subclass_spell_variant: "",
                                bonus_spells: [],
                              }))
                            }
                          >
                            <strong>{sub.name_display || sub.name}</strong>
                          </button>
                        );
                      })}
                    </div>
                  )}
                  {(preview.spell_variants || []).length > 0 && (
                    <div className="form-group" style={{ marginTop: 12 }}>
                      <label>结社法术环境</label>
                      <div className="opening-variant-tabs">
                        {preview.spell_variants.map((variant, vIdx) => {
                          const currentVar =
                            structuralDraft.subclass_spell_variant || preview.subclass_spell_variant;
                          return (
                            <button
                              type="button"
                              key={variant}
                              className={`opening-variant-tab ${currentVar === variant ? "active" : ""}`}
                              onClick={() =>
                                updateStructural((prev) => ({
                                  ...prev,
                                  subclass_spell_variant: variant,
                                }))
                              }
                            >
                              {preview.spell_variants_display?.[vIdx] || localizeSpellVariant(variant)}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </section>
              )}

              {/* 4. 属性值提升（+2）或 专长（通用专长 / 19级传奇恩惠） */}
              {preview.has_asi_or_feat && (
                <section className="level-up-section">
                  <div className="level-up-section-head">
                    <h3>
                      {preview.new_level} 级{preview.is_epic_boon_level ? "传奇恩惠 / 属性提升" : "属性提升或专长选择"}
                    </h3>
                    <div className="asi-feat-mode-switch" role="tablist" aria-label="属性提升或专长">
                      <button
                        type="button"
                        className={structuralDraft.advancement_mode === "asi" ? "active" : ""}
                        onClick={() =>
                          updateStructural((prev) => ({
                            ...prev,
                            advancement_mode: "asi",
                            feat_id: "",
                            feat_ability: "",
                          }))
                        }
                      >
                        属性值提升（+2）
                      </button>
                      <button
                        type="button"
                        className={structuralDraft.advancement_mode === "feat" ? "active" : ""}
                        onClick={() =>
                          updateStructural((prev) => ({
                            ...prev,
                            advancement_mode: "feat",
                            ability_increases: ["", ""],
                          }))
                        }
                      >
                        {preview.is_epic_boon_level ? "传奇恩惠 / 专长" : "习得专长"}
                      </button>
                    </div>
                  </div>

                  {structuralDraft.advancement_mode === "asi" ? (
                    <div className="asi-picker-panel">
                      <p className="spell-meta">
                        自由分配 2 点属性提升（可加在同一项属性 +2，或两项不同属性各 +1；上限 20）。提升体质将自动追溯补齐此前每级的生命值上限。
                      </p>
                      <div className="dual-grid">
                        {[0, 1].map((idx) => (
                          <div className="form-group" key={idx} style={{ marginBottom: 8 }}>
                            <label>第 {idx + 1} 点属性 +1</label>
                            <select
                              aria-label={`升级属性提升第${idx + 1}点`}
                              value={structuralDraft.ability_increases[idx] || ""}
                              onChange={(e) => {
                                const val = e.target.value;
                                updateStructural((prev) => {
                                  const next = [...prev.ability_increases];
                                  next[idx] = val;
                                  return { ...prev, ability_increases: next };
                                });
                              }}
                            >
                              <option value="">请选择属性 +1</option>
                              {STATS.map((stat) => {
                                const oldScore = Number(preview.old_stats?.[stat] ?? 10);
                                return (
                                  <option key={stat} value={stat} disabled={oldScore >= 20}>
                                    {localizeStat(stat)}（当前 {oldScore}，{formatAbilityModifier(oldScore)}）
                                  </option>
                                );
                              })}
                            </select>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <div className="feat-picker-panel">
                      {preview.is_epic_boon_level && (
                        <div className="opening-variant-tabs" style={{ marginBottom: 10 }}>
                          {[
                            { id: "epic_boon", label: "19级传奇恩惠（上限30）" },
                            { id: "general", label: "通用与起源专长" },
                            { id: "all", label: "全部可选专长" },
                          ].map((tab) => (
                            <button
                              type="button"
                              key={tab.id}
                              className={`opening-variant-tab ${featCategoryTab === tab.id ? "active" : ""}`}
                              onClick={() => setFeatCategoryTab(tab.id)}
                            >
                              {tab.label}
                            </button>
                          ))}
                        </div>
                      )}
                      <div className="level-up-feat-grid">
                        {filteredFeats.map((feat) => {
                          const isSelected = structuralDraft.feat_id === feat.id;
                          const featTooltip = getFeatTooltip(feat.id);
                          const abOptions = feat.ability_options || [];
                          return (
                            <button
                              type="button"
                              key={feat.id}
                              className={`class-card level-up-feat-card ${isSelected ? "selected" : ""}`}
                              aria-pressed={isSelected}
                              onClick={() =>
                                updateStructural((prev) => ({
                                  ...prev,
                                  feat_id: feat.id,
                                  feat_ability:
                                    abOptions.length === 1
                                      ? abOptions[0]
                                      : abOptions.includes(prev.feat_ability)
                                        ? prev.feat_ability
                                        : "",
                                }))
                              }
                            >
                              <div className="feat-card-head">
                                <strong>
                                  <DescriptionTooltip
                                    insideButton
                                    label={feat.name_display || feat.name}
                                    metadata={
                                      featTooltip.metadata.length
                                        ? featTooltip.metadata
                                        : [feat.category === "epic_boon" ? "D&D 2024 传奇恩惠" : "D&D 2024 专长"]
                                    }
                                    description={
                                      feat.description_display || feat.description || featTooltip.description
                                    }
                                  />
                                </strong>
                                {feat.category === "epic_boon" && (
                                  <span className="feat-cat-tag is-epic">传奇恩惠</span>
                                )}
                              </div>
                              <span className="choice-note">{feat.description_display || feat.description}</span>
                            </button>
                          );
                        })}
                      </div>

                      {activeFeat && (activeFeat.ability_options || []).length > 0 && (
                        <div className="feat-ability-subpicker">
                          <span>
                            为专长「<strong>{activeFeat.name_display || activeFeat.name}</strong>」选择 +1 属性：
                          </span>
                          <div className="opening-variant-tabs">
                            {activeFeat.ability_options.map((ab) => {
                              const cap = activeFeat.category === "epic_boon" ? 30 : 20;
                              const oldScore = Number(preview.old_stats?.[ab] ?? 10);
                              const isChosen = structuralDraft.feat_ability === ab;
                              return (
                                <button
                                  type="button"
                                  key={ab}
                                  disabled={oldScore >= cap}
                                  className={`opening-variant-tab ${isChosen ? "active" : ""}`}
                                  onClick={() =>
                                    updateStructural((prev) => ({
                                      ...prev,
                                      feat_ability: ab,
                                    }))
                                  }
                                >
                                  {localizeStat(ab)} {oldScore} → {Math.min(cap, oldScore + 1)}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {/* 六维属性前后对照条 */}
                  <div className="level-up-stat-preview-row" aria-label="升级后六维属性预览">
                    {STATS.map((stat) => {
                      const beforeVal = Number(preview.old_stats?.[stat] ?? 10);
                      const afterVal = Number(preview.new_stats?.[stat] ?? beforeVal);
                      const changed = afterVal !== beforeVal;
                      const info = getAbilityTooltip(stat, { score: afterVal });
                      return (
                        <div key={stat} className={`stat-preview-chip ${changed ? "is-upgraded" : ""}`}>
                          <span>
                            <DescriptionTooltip
                              label={localizeStat(stat)}
                              metadata={info.metadata}
                              description={info.description}
                            />
                          </span>
                          <strong>
                            {changed ? `${beforeVal} → ${afterVal}` : afterVal} ({formatAbilityModifier(afterVal)})
                          </strong>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}

              {/* 5. 技能专精选择 */}
              {needsExpertisePanel && (
                <section className="level-up-section">
                  <div className="level-up-section-head">
                    <h3>
                      <DescriptionTooltip {...getTermTooltip("专精", "技能专精选择")} />
                    </h3>
                    <span className="selection-counter-pill">
                      已选 {expertiseSkills.length} / {expertiseTarget}
                    </span>
                  </div>
                  <p className="spell-meta">
                    从已熟练技能中选择专精项，检定时将把<strong>双倍熟练加值</strong>（+
                    {preview.new_proficiency_bonus * 2}）计入结果。
                  </p>
                  <div className="class-grid skill-choice-grid">
                    {(preview.eligible_expertise_skills || []).map((skill) => {
                      const isSelected = expertiseSkills.includes(skill);
                      const rank = isSelected ? 2 : 1;
                      const mod = computeSkillModifier(
                        preview.new_stats,
                        skill,
                        rank,
                        preview.new_level,
                        preview.class_name,
                      );
                      const tip = getSkillTooltip(skill, { rank, modifier: mod });
                      return (
                        <button
                          type="button"
                          key={skill}
                          className={`class-card skill-choice-card ${isSelected ? "selected" : ""}`}
                          aria-pressed={isSelected}
                          disabled={!isSelected && expertiseSkills.length >= expertiseTarget}
                          onClick={() => toggleExpertise(skill)}
                        >
                          <strong>
                            <DescriptionTooltip
                              insideButton
                              label={localizeSkill(skill)}
                              metadata={tip.metadata}
                              description={tip.description}
                            />
                          </strong>
                          <span className="choice-note">
                            {isSelected ? `专精 · ${formatSigned(mod)}` : `熟练 · ${formatSigned(mod)}`}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </section>
              )}

              {/* 6. 施法者法术书升级（戏法、已准备/已知法术、逸闻额外法术、玄奥秘法） */}
              {preview.has_spellcasting &&
                (cantripTarget > 0 ||
                  (preparedTarget > 0 && maxSpellLevel > 0) ||
                  Number(preview.bonus_spell_count || 0) > 0 ||
                  (preview.arcanum_levels || []).length > 0) && (
                  <section className="level-up-section">
                    <div className="level-up-section-head">
                      <h3>
                        法术书升级（{localizeSpellcastingMode(preview.spellcasting_mode)} · 最高 {maxSpellLevel} 环）
                      </h3>
                      <small>已保留现有法术；可直接勾选新名额，或先取消一道旧法术替换为新法术</small>
                    </div>

                    {((preview.forced_cantrips || []).length > 0 || (preview.forced_spells || []).length > 0) && (
                      <div className="locked-field" style={{ marginBottom: 12 }}>
                        <strong>职业 / 子职 / 专长常驻赠予（不占自选额度）：</strong>{" "}
                        <SpellNames
                          names={[...(preview.forced_cantrips || []), ...(preview.forced_spells || [])]}
                          options={preview.spells || []}
                        />
                      </div>
                    )}

                    {cantripTarget > 0 && (
                      <div className="level-up-spell-block">
                        <div className="spell-block-header">
                          <h4>戏法（0 环）</h4>
                          <span
                            className={`selection-counter-pill ${
                              selectedCantrips.length === cantripTarget ? "is-complete" : ""
                            }`}
                          >
                            已选 {selectedCantrips.length} / {cantripTarget}
                          </span>
                        </div>
                        <div className="level-up-spell-grid">
                          {cantripOptions.map((spell) => {
                            const isChosen = selectedCantrips.includes(spell.name);
                            const tip = getSpellTooltipProps(spell);
                            return (
                              <button
                                type="button"
                                key={spell.name}
                                className={`level-up-spell-chip ${isChosen ? "selected" : ""}`}
                                aria-pressed={isChosen}
                                disabled={!isChosen && selectedCantrips.length >= cantripTarget}
                                onClick={() => toggleCantrip(spell.name)}
                              >
                                <DescriptionTooltip insideButton {...tip} />
                                <small>{spell.school_display || spell.school || "戏法"}</small>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {preparedTarget > 0 && maxSpellLevel > 0 && (
                      <div className="level-up-spell-block">
                        <div className="spell-block-header">
                          <h4>已准备 / 已知法术（1–{maxSpellLevel} 环）</h4>
                          <span
                            className={`selection-counter-pill ${
                              selectedPrepared.length === preparedTarget ? "is-complete" : ""
                            }`}
                          >
                            已选 {selectedPrepared.length} / {preparedTarget}
                          </span>
                        </div>
                        <div className="opening-variant-tabs" style={{ marginBottom: 10 }}>
                          <button
                            type="button"
                            className={`opening-variant-tab ${spellLevelTab === "all" ? "active" : ""}`}
                            onClick={() => setSpellLevelTab("all")}
                          >
                            全部环阶 ({preparedOptionsAll.length})
                          </button>
                          <button
                            type="button"
                            className={`opening-variant-tab ${spellLevelTab === "selected" ? "active" : ""}`}
                            onClick={() => setSpellLevelTab("selected")}
                          >
                            已选法术 ({selectedPrepared.length})
                          </button>
                          {availableSpellLevels.map((lvl) => (
                            <button
                              type="button"
                              key={lvl}
                              className={`opening-variant-tab ${String(spellLevelTab) === String(lvl) ? "active" : ""}`}
                              onClick={() => setSpellLevelTab(String(lvl))}
                            >
                              {lvl} 环
                            </button>
                          ))}
                        </div>
                        <div className="level-up-spell-grid">
                          {visiblePreparedOptions.map((spell) => {
                            const isChosen = selectedPrepared.includes(spell.name);
                            const tip = getSpellTooltipProps(spell);
                            return (
                              <button
                                type="button"
                                key={spell.name}
                                className={`level-up-spell-chip ${isChosen ? "selected" : ""}`}
                                aria-pressed={isChosen}
                                disabled={!isChosen && selectedPrepared.length >= preparedTarget}
                                onClick={() => togglePrepared(spell.name)}
                              >
                                <span className="spell-chip-main">
                                  <span className="spell-ring-badge">{spell.level}环</span>
                                  <DescriptionTooltip insideButton {...tip} />
                                </span>
                                <small>
                                  {[
                                    spell.school_display || spell.school,
                                    spell.concentration ? "专注" : "",
                                    spell.ritual ? "仪式" : "",
                                  ]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </small>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {Number(preview.bonus_spell_count || 0) > 0 && (
                      <div className="level-up-spell-block">
                        <div className="spell-block-header">
                          <h4>逸闻学院 · 魔法奥秘额外法术</h4>
                          <span
                            className={`selection-counter-pill ${
                              (structuralDraft.bonus_spells || []).length === preview.bonus_spell_count
                                ? "is-complete"
                                : ""
                            }`}
                          >
                            已选 {(structuralDraft.bonus_spells || []).length} / {preview.bonus_spell_count}
                          </span>
                        </div>
                        <div className="level-up-spell-grid">
                          {(preview.bonus_spell_options || []).map((spell) => {
                            const isChosen = (structuralDraft.bonus_spells || []).includes(spell.name);
                            const tip = getSpellTooltipProps(spell);
                            return (
                              <button
                                type="button"
                                key={`bonus-${spell.name}`}
                                className={`level-up-spell-chip ${isChosen ? "selected" : ""}`}
                                aria-pressed={isChosen}
                                disabled={
                                  !isChosen &&
                                  (structuralDraft.bonus_spells || []).length >= preview.bonus_spell_count
                                }
                                onClick={() => toggleBonusSpell(spell.name)}
                              >
                                <span className="spell-chip-main">
                                  <span className="spell-ring-badge">
                                    {Number(spell.level) === 0 ? "戏法" : `${spell.level}环`}
                                  </span>
                                  <DescriptionTooltip insideButton {...tip} />
                                </span>
                                <small>{spell.school_display || spell.school}</small>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {(preview.arcanum_levels || []).length > 0 && (
                      <div className="level-up-spell-block">
                        <div className="spell-block-header">
                          <h4>邪术师 · 玄奥秘法</h4>
                          <small>每个环阶选定一道秘法，每次长休可免法术位施展一次</small>
                        </div>
                        <div className="dual-grid">
                          {preview.arcanum_levels.map((arcLevel) => {
                            const arcSpells = (preview.spells || []).filter(
                              (sp) => Number(sp.level) === Number(arcLevel),
                            );
                            return (
                              <div className="form-group" key={arcLevel}>
                                <label>{arcLevel} 环玄奥秘法</label>
                                <select
                                  aria-label={`${arcLevel}环玄奥秘法`}
                                  value={structuralDraft.mystic_arcanum?.[String(arcLevel)] || ""}
                                  onChange={(e) => {
                                    const val = e.target.value;
                                    updateStructural((prev) => ({
                                      ...prev,
                                      mystic_arcanum: {
                                        ...(prev.mystic_arcanum || {}),
                                        [String(arcLevel)]: val,
                                      },
                                    }));
                                  }}
                                >
                                  <option value="">请选择 {arcLevel} 环法术</option>
                                  {arcSpells.map((sp) => (
                                    <option key={sp.name} value={sp.name}>
                                      {sp.name_display || sp.name}
                                    </option>
                                  ))}
                                </select>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </section>
                )}
            </>
          )}
        </div>

        <footer className="level-up-modal-footer">
          <div className="level-up-validation-hint" role="status" aria-live="polite">
            {loading ? (
              <span>正在同步规则校验…</span>
            ) : primaryValidationHint ? (
              <span className="is-pending">待完成：{primaryValidationHint}</span>
            ) : (
              <span className="is-ready">✓ 所有升级选项校验通过，可立即升至 {targetLevel} 级</span>
            )}
          </div>
          <div className="btn-row">
            <button type="button" className="btn-text" disabled={submitting} onClick={onClose}>
              暂不升级
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={submitting || loading || !preview || Boolean(primaryValidationHint)}
              onClick={handleCommit}
            >
              {submitting ? "正在落盘升级…" : `确认升至 ${targetLevel} 级`}
            </button>
          </div>
        </footer>
      </div>
    </div>
    </TooltipSpellProvider>
  );
}
