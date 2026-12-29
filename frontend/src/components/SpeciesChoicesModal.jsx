import React, { useEffect, useState } from "react";
import { commitCharacterSpeciesChoices, fetchCharacterSpeciesOptions } from "../api";
import DescriptionTooltip from "../DescriptionTooltip";
import { IconSpark } from "./Icons";
import { localizeClassName, localizeOriginFeat, localizeSkill, localizeSpeciesName } from "../dndLabels";
import { getOriginFeatTooltip, getSkillTooltip } from "../dndGlossary";

export default function SpeciesChoicesModal({
  gameId,
  character,
  stateVersion = "",
  onClose,
  onSuccess,
}) {
  const [optionsData, setOptionsData] = useState(null);
  const [draft, setDraft] = useState(() => ({ ...(character?.species_choices || {}) }));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    fetchCharacterSpeciesOptions(gameId, character.character_id)
      .then((data) => {
        if (cancelled) return;
        setOptionsData(data);
        const existing = { ...(data.current_choices || {}) };
        const fields = data.choice_schema?.fields || [];
        for (const field of fields) {
          if (!existing[field.key]) {
            if (field.kind === "spell_ability") {
              const classAb = String(character?.spells?.ability || "").toUpperCase();
              existing[field.key] = ["INT", "WIS", "CHA"].includes(classAb)
                ? classAb
                : field.options?.[0]?.id || "CHA";
            } else if (field.kind === "select" && field.options?.length > 0) {
              existing[field.key] = field.options[0].id;
            }
          }
        }
        setDraft(existing);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || "加载种族起源选项失败。");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [gameId, character?.character_id]);

  const fields = optionsData?.choice_schema?.fields || [];
  const speciesLabel =
    optionsData?.species_display || character?.species_display || localizeSpeciesName(character?.species);

  const missingField = fields.find((field) => field.required && !String(draft[field.key] || "").trim());

  async function handleSubmit() {
    if (missingField || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      const result = await commitCharacterSpeciesChoices(gameId, character.character_id, {
        species_choices: draft,
        state_version: stateVersion || undefined,
      });
      await onSuccess(result);
    } catch (err) {
      setError(err.message || "保存种族起源选项失败，请重试。");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="modal-overlay level-up-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="species-choices-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="modal-content level-up-modal species-choices-modal anime-pop">
        <header className="level-up-modal-header">
          <div className="level-up-title-group">
            <p className="eyebrow">
              <IconSpark size={13} /> D&amp;D 2024 种族与血脉起源卷宗
            </p>
            <h2 id="species-choices-modal-title">
              {character.name} · {speciesLabel} ·{" "}
              <span>
                {character.class_name_display || localizeClassName(character.class_name)} {character.level}级
              </span>
            </h2>
          </div>
          <button
            type="button"
            className="btn-text level-up-close-btn"
            aria-label="关闭种族特性弹窗"
            disabled={submitting}
            onClick={onClose}
          >
            关闭
          </button>
        </header>

        <div className="level-up-modal-body">
          {error && (
            <div className="error-banner" role="alert">
              {error}
            </div>
          )}

          {loading ? (
            <div className="level-up-loading-box" role="status">
              正在加载 {speciesLabel} 的《玩家手册 2024》血脉与起源选项…
            </div>
          ) : fields.length === 0 ? (
            <p className="info-text">{speciesLabel} 的全部种族特性均已自动生效，无需额外手动选择子项。</p>
          ) : (
            fields.map((field) => {
              const currentValue = draft[field.key] || "";
              if (field.kind === "origin_feat") {
                return (
                  <section key={field.key} className="level-up-section">
                    <div className="level-up-section-head">
                      <h3>{field.label}</h3>
                      {optionsData?.background_origin_feat_display && (
                        <span className="level-up-section-hint">
                          背景已带：{optionsData.background_origin_feat_display}
                        </span>
                      )}
                    </div>
                    {field.description && <p className="spell-meta">{field.description}</p>}
                    <div className="class-grid" style={{ marginTop: 10 }}>
                      {(optionsData?.origin_feats || []).map((feat) => {
                        const tip = getOriginFeatTooltip(feat.name);
                        const selected = currentValue === feat.name;
                        return (
                          <button
                            key={feat.id}
                            type="button"
                            disabled={feat.already_from_background}
                            className={`choice-card ${selected ? "selected" : ""}`}
                            onClick={() => setDraft((prev) => ({ ...prev, [field.key]: feat.name }))}
                          >
                            <strong>
                              <DescriptionTooltip
                                insideButton
                                label={feat.name_display || tip.label || localizeOriginFeat(feat.name)}
                                metadata={tip.metadata}
                                description={tip.description}
                              />
                            </strong>
                            <span className="choice-note">
                              {feat.already_from_background ? "背景已赋予（不可重复）" : "起源专长"}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </section>
                );
              }

              if (field.kind === "skill") {
                const allowedSet = new Set(field.allowed_skills || []);
                const skillEntries = (optionsData?.skills || []).filter(
                  (sk) => allowedSet.size === 0 || allowedSet.has(sk.name),
                );
                return (
                  <section key={field.key} className="level-up-section">
                    <div className="level-up-section-head">
                      <h3>{field.label}</h3>
                      <span className="level-up-section-hint">悬停虚线可查阅技能检定说明</span>
                    </div>
                    {field.description && <p className="spell-meta">{field.description}</p>}
                    <div className="class-grid skill-choice-grid" style={{ marginTop: 10 }}>
                      {skillEntries.map((sk) => {
                        const tip = getSkillTooltip(sk.name, { rank: 1 });
                        const selected = currentValue === sk.name;
                        const isExistingNonCurrent =
                          sk.already_proficient && optionsData?.current_choices?.[field.key] !== sk.name;
                        return (
                          <button
                            key={sk.id}
                            type="button"
                            disabled={isExistingNonCurrent}
                            className={`choice-card skill-choice-card ${selected ? "selected" : ""}`}
                            onClick={() => setDraft((prev) => ({ ...prev, [field.key]: sk.name }))}
                          >
                            <strong>
                              <DescriptionTooltip
                                insideButton
                                label={sk.name_display || tip.label || localizeSkill(sk.name)}
                                metadata={tip.metadata}
                                description={tip.description}
                              />
                            </strong>
                            <span className="choice-note">
                              {isExistingNonCurrent ? "角色已熟练该技能" : tip.metadata?.[0] || "技能熟练"}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </section>
                );
              }

              if (field.kind === "spell_ability") {
                return (
                  <section key={field.key} className="level-up-section">
                    <div className="level-up-section-head">
                      <h3>{field.label}</h3>
                      <span className="level-up-section-hint">决定血脉/遗赠法术的命中与豁免 DC</span>
                    </div>
                    <div className="btn-row" style={{ marginTop: 8 }}>
                      {(field.options || []).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          className={currentValue === opt.id ? "btn-primary" : "btn-secondary"}
                          onClick={() => setDraft((prev) => ({ ...prev, [field.key]: opt.id }))}
                        >
                          {opt.name_display}（{opt.id}）
                        </button>
                      ))}
                    </div>
                  </section>
                );
              }

              return (
                <section key={field.key} className="level-up-section">
                  <div className="level-up-section-head">
                    <h3>{field.label}</h3>
                  </div>
                  <div className="class-grid" style={{ marginTop: 10 }}>
                    {(field.options || []).map((opt) => {
                      const selected = currentValue === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          className={`choice-card ${selected ? "selected" : ""}`}
                          onClick={() =>
                            setDraft((prev) => ({
                              ...prev,
                              [field.key]: opt.id,
                              ...(opt.default_ability && !prev.spellcasting_ability
                                ? { spellcasting_ability: opt.default_ability }
                                : {}),
                            }))
                          }
                        >
                          <strong>
                            <DescriptionTooltip
                              insideButton
                              label={opt.name_display || opt.id}
                              metadata={[
                                opt.damage_type_display && `元素：${opt.damage_type_display}`,
                                opt.resistance_display && `抗性：${opt.resistance_display}`,
                                opt.speed && `速度 ${opt.speed} 尺`,
                                opt.darkvision && `黑暗视觉 ${opt.darkvision} 尺`,
                              ].filter(Boolean)}
                              description={opt.description || ""}
                            />
                          </strong>
                          {opt.description && (
                            <span className="choice-note">
                              {opt.description.length > 52 ? `${opt.description.slice(0, 52)}…` : opt.description}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </section>
              );
            })
          )}
        </div>

        <footer className="level-up-modal-footer">
          <div className="level-up-footer-hint">
            {missingField ? `请先完成：${missingField.label}` : "确认后将立即同步角色特性、熟练技能、先天法术与资源池。"}
          </div>
          <div className="btn-row">
            <button type="button" className="btn-secondary" disabled={submitting} onClick={onClose}>
              取消
            </button>
            {fields.length > 0 && (
              <button
                type="button"
                className="btn-primary"
                disabled={Boolean(missingField) || submitting || loading}
                onClick={handleSubmit}
              >
                {submitting ? "保存中…" : "确认生效"}
              </button>
            )}
          </div>
        </footer>
      </div>
    </div>
  );
}
