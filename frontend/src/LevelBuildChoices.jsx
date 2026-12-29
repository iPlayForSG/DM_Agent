import DescriptionTooltip from "./DescriptionTooltip";
import { ChoiceButton } from "./components/ShopCarousel";
import { formatSigned, localizeSpellVariant, localizeSubclassName } from "./dndLabels";
import {
  computeSkillModifier,
  getAbilityTooltip,
  getSkillTooltip,
  getTermTooltip,
} from "./dndGlossary";

const ABILITIES = ["strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"];

export default function LevelBuildChoices({
  profile,
  draft,
  setDraft,
  loading,
  error,
  formatSkill,
  formatStat,
  extraProficientSkills = [],
}) {
  if (!profile) return <p className="info-text" role="status">{error || "正在加载所选等级的规则…"}</p>;
  const selectedExpertise = draft.expertise_skills || [];
  const proficientSet = new Set([
    ...Object.entries(draft.skill_proficiencies || {})
      .filter(([, rank]) => Number(rank) > 0)
      .map(([skill]) => skill),
    ...extraProficientSkills,
  ]);
  const expertiseOptions = Array.from(proficientSet)
    .filter(
      (skill) =>
        draft.class_name !== "Wizard" ||
        ["Arcana", "History", "Investigation", "Medicine", "Nature", "Religion"].includes(skill),
    )
    .map((skill) => [skill, 1]);
  const profTooltip = getTermTooltip("熟练加值", `熟练加值 +${profile.proficiency_bonus}`);
  const expertiseTerm = getTermTooltip("专精", "技能专精");

  return (
    <section className="builder-preview-card level-build-choices">
      <div className="level-choices-header">
        <h3>{draft.level || 1}级职业成长</h3>
        <p className="spell-meta">
          生命上限 {profile.hp_max} ·{" "}
          <DescriptionTooltip
            label={profTooltip.label}
            metadata={profTooltip.metadata}
            description={profTooltip.description}
          />
        </p>
      </div>
      {loading && <p className="info-text" role="status">正在更新等级预览…</p>}
      {error && <p className="info-text" role="alert">{error}</p>}

      {Number(draft.level || 1) >= 3 && (
        <div className="form-group">
          <label>子职业</label>
          <select
            aria-label="子职业"
            value={draft.subclass_id || ""}
            onChange={(event) =>
              setDraft((current) => ({
                ...current,
                subclass_id: event.target.value,
                subclass_spell_variant: "",
                bonus_spells: [],
                selectedCantrips: [],
                selectedSpells: [],
                mystic_arcanum: {},
              }))
            }
          >
            <option value="">请选择子职业</option>
            {profile.subclasses.map((subclass) => (
              <option key={subclass.id} value={subclass.id}>
                {subclass.name_display || localizeSubclassName(subclass.name)}
              </option>
            ))}
          </select>
        </div>
      )}

      {(profile.spell_variants || []).length > 0 && (
        <div className="form-group">
          <label>结社法术环境</label>
          <select
            aria-label="结社法术环境"
            value={draft.subclass_spell_variant || profile.spell_variants[0]}
            onChange={(event) =>
              setDraft((current) => ({
                ...current,
                subclass_spell_variant: event.target.value,
                selectedSpells: [],
                selectedCantrips: [],
              }))
            }
          >
            {profile.spell_variants.map((variant, vIdx) => (
              <option key={variant} value={variant}>
                {profile.spell_variants_display?.[vIdx] || localizeSpellVariant(variant)}
              </option>
            ))}
          </select>
        </div>
      )}

      {profile.ability_increase_levels.length > 0 && (
        <>
          <h4>升级属性提升</h4>
          <p className="spell-meta">
            使用可重复选择的“属性值提升”专长：每次分配两点，可选同一属性两次；上限20。19级也可用此专长作为史诗恩惠的替代选择。
          </p>
          {profile.ability_increase_levels.map((level) => (
            <div className="form-group" key={level}>
              <label>{level}级 · 两点属性提升</label>
              <div className="dual-grid">
                {[0, 1].map((index) => (
                  <select
                    key={index}
                    aria-label={`${level}级属性提升第${index + 1}点`}
                    value={draft.ability_increases?.[level]?.[index] || ""}
                    onChange={(event) =>
                      setDraft((current) => {
                        const choices = [...(current.ability_increases?.[level] || ["", ""])];
                        choices[index] = event.target.value;
                        return {
                          ...current,
                          ability_increases: { ...current.ability_increases, [level]: choices },
                        };
                      })
                    }
                  >
                    <option value="">选择属性 +1</option>
                    {ABILITIES.map((ability) => (
                      <option key={ability} value={ability}>
                        {formatStat(ability)}
                      </option>
                    ))}
                  </select>
                ))}
              </div>
            </div>
          ))}
          <p className="timeline-content">
            最终属性：
            {ABILITIES.map((ability, idx) => {
              const info = getAbilityTooltip(ability, { score: profile.stats[ability] });
              return (
                <span key={ability}>
                  {idx > 0 && " · "}
                  <DescriptionTooltip
                    label={`${formatStat(ability)} ${profile.stats[ability]}`}
                    metadata={info.metadata}
                    description={info.description}
                  />
                </span>
              );
            })}
          </p>
        </>
      )}

      {profile.expertise_count > 0 && (
        <div className="form-group">
          <label>
            <DescriptionTooltip
              label={expertiseTerm.label}
              metadata={expertiseTerm.metadata}
              description={expertiseTerm.description}
            />{" "}
            · 已选 {selectedExpertise.length}/{profile.expertise_count}
          </label>
          <p className="spell-meta">先选择下方职业技能，再从已熟练技能中选出专精（熟练加值翻倍）。</p>
          <div className="class-grid skill-choice-grid">
            {expertiseOptions.map(([skill]) => {
              const isSelected = selectedExpertise.includes(skill);
              const rank = isSelected ? 2 : 1;
              const mod = computeSkillModifier(
                profile.stats || draft.stats,
                skill,
                rank,
                draft.level || 1,
                draft.class_name,
              );
              const skillTooltip = getSkillTooltip(skill, { rank, modifier: mod });
              return (
                <ChoiceButton
                  className="skill-choice-card"
                  selected={isSelected}
                  key={skill}
                  disabled={!isSelected && selectedExpertise.length >= profile.expertise_count}
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      expertise_skills: (current.expertise_skills || []).includes(skill)
                        ? current.expertise_skills.filter((value) => value !== skill)
                        : [...(current.expertise_skills || []), skill],
                    }))
                  }
                >
                  <strong>
                    <DescriptionTooltip
                      insideButton
                      label={formatSkill(skill)}
                      metadata={skillTooltip.metadata}
                      description={skillTooltip.description}
                    />
                  </strong>
                  <span className="choice-note">
                    {isSelected ? `专精 · ${formatSigned(mod)}` : `熟练 · ${formatSigned(mod)}`}
                  </span>
                </ChoiceButton>
              );
            })}
          </div>
        </div>
      )}

      <details className="sheet-section" open={profile.features.length <= 6}>
        <summary>已获得的职业特性 · {profile.features.length} 项（悬停虚线查看规则）</summary>
        <div className="feature-pill-list" style={{ marginTop: 8 }}>
          {profile.features.map((feature, index) => (
            <p className="timeline-content" key={`${feature.name}-${index}`}>
              <span className="feature-level-tag">{feature.level}级</span>{" "}
              <DescriptionTooltip
                label={feature.name_display || feature.name}
                metadata={[`${feature.level}级职业特性`, feature.source_label].filter(Boolean)}
                description={feature.description_display || feature.description}
              />
            </p>
          ))}
        </div>
        <p className="spell-meta">特性会记录到角色卡；战斗风格、祈唤等特性内部选择及具体效果按对应规则处理。</p>
      </details>
    </section>
  );
}
