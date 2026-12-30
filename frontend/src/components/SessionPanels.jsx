import React, { useEffect, useState } from "react";
import DescriptionTooltip, { TooltipSpellProvider } from "../DescriptionTooltip";
import { formatRollDetail, rollOutcomeLabel, rollOutcomeTone, rollSettlementLabel } from "../rollUi";
import { BackpackLedger, SpellNames } from "./CharacterSheetDetail";
import {
  equipSlotLabel,
  equipSlotOrder,
  formatEquipStatLine,
  isBodyArmorLockedInCombat,
  isShieldItem,
  normalizeActiveInventory,
} from "../inventoryUi";
import { IconD20, IconSpark, IconSwords } from "./Icons";
import MarkdownBlock from "./MarkdownBlock";
import {
  SHOW_DM_CONTROLS_IN_PLAYER_SESSION,
  STATS,
  asMarkdownQuote,
  eventContent,
  eventLabel,
  eventSummary,
  formatAbilityModifier,
  formatAttackSummary,
  formatCombatantStateLine,
  formatHpBarLabel,
  formatMagicInitiateChoiceSummary,
  formatResourceRecovery,
  formatSigned,
  formatSpellSlotStatus,
  localizeClassName,
  localizeClassResource,
  localizeCreatureType,
  localizeDefeatState,
  localizeName,
  localizeOriginFeat,
  localizeSide,
  localizeSkill,
  localizeSpeciesName,
  localizeStat,
  localizeSubclassName,
} from "../dndLabels";
import {
  ALL_SKILL_KEYS,
  SKILL_GLOSSARY,
  computeSkillModifier,
  getAbilityTooltip,
  getFeatTooltip,
  getSkillTooltip,
  getSpeciesTooltip,
  getSpeciesTraitTooltip,
  getTermTooltip,
  getWeaponPropertyTooltip,
  resolveSkillKey,
} from "../dndGlossary";

export const RollLedger = React.memo(function RollLedger({ records = [], recorded = true }) {
  const hidden = records.filter((record) => record.visibility === "hidden").length;
  const labels = {
    dice: "掷骰",
    attack: "攻击检定",
    damage: "伤害",
    skill: "技能检定",
    save: "豁免",
    initiative: "先攻",
    ability: "属性骰",
  };
  return (
    <details className="turn-roll-ledger">
      <summary>
        <span className="roll-ledger-title">
          <IconD20 size={14} />
          <span>本轮骰点</span>
        </span>
        {recorded ? (
          <>
            <small className="roll-ledger-collapsed-hint">展开查看</small>
            <small className="roll-ledger-open-count">
              {`${records.length} 次${hidden ? ` · 含 ${hidden} 次暗骰` : ""}`}
            </small>
          </>
        ) : (
          <small>未记录</small>
        )}
      </summary>
      {records.length === 0 ? (
        <p className="roll-empty">{recorded ? "本轮没有执行掷骰。" : "此回合没有保存逐次骰点记录。"}</p>
      ) : (
        <ol className="roll-record-list">
          {records.map((record) => {
            const outcomeLabel = rollOutcomeLabel(record);
            const outcomeTone = rollOutcomeTone(record);
            return (
              <li
                key={record.record_id}
                className={`roll-record${outcomeTone ? ` tone-${outcomeTone}` : ""}`}
              >
                <div className="roll-record-heading">
                  <strong>
                    {record.actor ? `${record.actor} · ` : ""}
                    {record.kind === "skill" ? (
                      <DescriptionTooltip {...getSkillTooltip(record.label)} />
                    ) : record.kind === "save" ? (
                      String(record.label || "").endsWith("豁免") ? (
                        record.label
                      ) : (
                        <DescriptionTooltip
                          {...getAbilityTooltip(record.label)}
                          label={`${localizeStat(record.label)}豁免`}
                        />
                      )
                    ) : record.kind === "initiative" ? (
                      <DescriptionTooltip {...getTermTooltip("先攻加值", record.label || "先攻")} />
                    ) : (
                      record.label || labels[record.kind] || "掷骰"
                    )}
                  </strong>
                  <span className={`roll-visibility ${record.visibility}`}>
                    {record.visibility === "hidden" ? "暗骰" : "明骰"}
                  </span>
                </div>
                {record.target && <div className="roll-record-context">目标：{record.target}</div>}
                <div className="roll-equation">
                  <code>{record.expression}</code>
                  <span>{formatRollDetail(record)}</span>
                  <strong>= {record.total}</strong>
                </div>
                <div className="roll-record-context">
                  {record.roll_mode === "advantage" ? (
                    <>
                      <DescriptionTooltip {...getTermTooltip("优势", "优势")} /> ·{" "}
                    </>
                  ) : record.roll_mode === "disadvantage" ? (
                    <>
                      <DescriptionTooltip {...getTermTooltip("劣势", "劣势")} /> ·{" "}
                    </>
                  ) : (
                    ""
                  )}
                  {record.dc != null ? `目标值 ${record.dc} · ` : ""}
                  {outcomeLabel && (
                    <>
                      <strong className={`roll-outcome${outcomeTone ? ` tone-${outcomeTone}` : ""}`}>
                        {outcomeLabel}
                      </strong>
                      {" · "}
                    </>
                  )}
                  {rollSettlementLabel(record)}
                </div>
                {record.reason && <p className="roll-reason">{record.reason}</p>}
              </li>
            );
          })}
        </ol>
      )}
    </details>
  );
});

export function DmThinkingPanel({ thinking, onToggle }) {
  const isRunning = thinking?.status === "running";
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!isRunning) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [isRunning]);
  if (!thinking || thinking.status === "idle") return null;
  const isError = thinking.status === "error";
  const isWaiting = thinking.status === "waiting";
  const title = isRunning ? "主持人处理中…" : isError ? "主持过程" : isWaiting ? "等待你的选择" : "主持过程";
  const elapsed = thinking.startedAt ? Math.max(0, Math.floor((now - thinking.startedAt) / 1000)) : 0;
  const statusLabel = isRunning ? `${elapsed} 秒` : isError ? "已中断" : isWaiting ? "待继续" : "已完成";
  const activity = thinking.waitingForModel
    ? `正在等待主持模型${thinking.segmentCount > 1 ? `的第 ${thinking.segmentCount} 次响应` : "响应"}，继续判断和组织剧情。`
    : "正在处理行动和规则结算。";
  const liveEventSummaries = (thinking.events || [])
    .filter((ev) => ev?.summary && ev.node_name !== "turn_started")
    .map((ev) => `- ${ev.summary}`);
  const body =
    thinking.output ||
    (liveEventSummaries.length > 0
      ? `已完成步骤：\n${liveEventSummaries.join("\n")}`
      : isRunning
        ? "正在建立回合上下文并等待首步规则裁定…"
        : "本轮没有额外的公开过程文本。");

  return (
    <section className={`dm-thinking-panel thinking-${thinking.status}`} aria-label="主持人的思考过程">
      <button
        type="button"
        className="dm-thinking-toggle"
        aria-expanded={thinking.expanded}
        aria-controls="dm-thinking-output"
        onClick={onToggle}
      >
        <span className={`dm-thinking-chevron ${thinking.expanded ? "expanded" : ""}`} aria-hidden="true">
          ›
        </span>
        <span className="dm-thinking-title">{title}</span>
        <span className="dm-thinking-status" role="status" aria-live="polite">
          {statusLabel}
        </span>
      </button>
      {isError && thinking.errorMessage && (
        <p className="dm-inline-error" role="alert">
          {thinking.errorMessage}
        </p>
      )}
      {isRunning && thinking.retryMessage && (
        <p className="dm-reconnect-status" role="status">
          {thinking.retryMessage}
        </p>
      )}
      {thinking.expanded && (
        <div
          id="dm-thinking-output"
          className="dm-thinking-output markdown-body"
          data-streamed-chars={thinking.output.length}
        >
          {isRunning && (
            <p className="dm-current-activity" role="status">
              {activity}
              {elapsed >= 45 ? " 等待较久，连接仍由心跳检查；请勿重复发送。" : ""}
            </p>
          )}
          <MarkdownBlock>{asMarkdownQuote(body)}</MarkdownBlock>
        </div>
      )}
    </section>
  );
}

const CHRONICLE_KIND_LABELS = {
  adventure_start: "开篇",
  chapter: "章节",
  milestone: "里程碑",
  level_up: "升级",
  combat: "战果",
  rest: "休整",
  event: "纪事",
};

function CollapsiblePanelCard({ title, countLabel, initialOpen = true, extraClass = "", children }) {
  const [isOpen, setIsOpen] = useState(initialOpen);
  return (
    <details
      className={`panel-card timeline-panel collapsible-panel ${extraClass}`.trim()}
      open={isOpen}
      onToggle={(event) => setIsOpen(event.currentTarget.open)}
    >
      <summary className="panel-heading collapsible-panel-summary">
        <span className="collapsible-panel-title">
          <span className="collapsible-chevron" aria-hidden="true">
            {isOpen ? "▾" : "▸"}
          </span>
          <h3>{title}</h3>
        </span>
        <span className="collapsible-panel-meta">{countLabel}</span>
      </summary>
      <div className="collapsible-panel-body">{children}</div>
    </details>
  );
}

function stripRedundantChapterPrefix(title) {
  return String(title || "")
    .replace(/^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节幕篇]|Chapter\s*\d+)\s*[:：·\-—]?\s*/i, "")
    .trim();
}

export const CampaignChroniclePanel = React.memo(function CampaignChroniclePanel({
  campaign,
  initialOpen = true,
  onCompactContext,
  isCompacting = false,
  compactDisabled = false,
  compactNotice = "",
}) {
  const entries = [...(campaign?.chronicle_entries || [])].reverse();
  const completedChapters = campaign?.completed_chapters || [];
  const currentChapterTitle = stripRedundantChapterPrefix(campaign?.current_chapter_title || "");
  const currentChapterNumber = campaign?.current_chapter_number || 0;
  const currentChapterSummary = campaign?.current_chapter_summary || "";
  const currentLocation = campaign?.current_location || "";
  const activeObjectives = campaign?.active_objectives || [];
  const compaction = campaign?.compaction || null;
  const activeRecap = compaction?.active_recap || null;
  const chapterArchives = compaction?.chapter_archives || [];
  const contextTokens = Number(compaction?.context_tokens || 0);
  const contextWindowTokens = Number(compaction?.context_window_tokens || 272000);
  const autoCompactLimitTokens = Number(compaction?.auto_compact_token_limit || 218000);
  const contextUsagePercent = Number(compaction?.context_usage_percent || 0);
  const formatCompactK = (n) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1).replace(/\.0$/, "")}k` : String(n));
  const archivedChapterNumbers = new Set(chapterArchives.map((arc) => Number(arc?.chapter_number)));
  const unarchivedChapters = completedChapters.filter(
    (ch) => !archivedChapterNumbers.has(Number(ch?.chapter_number)),
  );
  const canShowCompactControl =
    typeof onCompactContext === "function" &&
    Boolean(campaign?.phase) &&
    !["character_creation", "party_creation", "adventure_selection"].includes(campaign.phase);
  const milestoneCount = entries.filter((item) => item?.kind === "milestone" || item?.kind === "chapter").length;

  return (
    <CollapsiblePanelCard
      title="战役编年史"
      countLabel={
        milestoneCount > 0
          ? `${entries.length} 条纪事 · ${milestoneCount} 项里程碑`
          : `${entries.length} 条纪事`
      }
      initialOpen={initialOpen}
      extraClass="chronicle-panel"
    >
      {(currentChapterTitle || currentLocation || activeObjectives.length > 0) && (
        <div className="chronicle-chapter-banner">
          {currentChapterTitle && (
            <div className="chronicle-chapter-title">
              <span className="chronicle-kind-badge kind-chapter">
                {currentChapterNumber ? `第 ${currentChapterNumber} 章` : "当前章节"}
              </span>
              <strong>{currentChapterTitle}</strong>
            </div>
          )}
          {currentChapterSummary && <p className="chronicle-chapter-summary">{currentChapterSummary}</p>}
          {currentLocation && <div className="chronicle-location-line">当前位置：{currentLocation}</div>}
          {activeObjectives.length > 0 && (
            <ul className="chronicle-objective-list">
              {activeObjectives.slice(0, 4).map((obj, idx) => (
                <li key={`${idx}-${obj}`}>{obj}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {(activeRecap?.public_recap || canShowCompactControl) && (
        <div className="chronicle-recap-card">
          <div className="chronicle-recap-head">
            <div className="chronicle-recap-meta">
              <span className="chronicle-kind-badge kind-chapter">前情提要</span>
              {activeRecap?.window_number > 0 && (
                <span className="chronicle-entry-time">
                  检查点 #{activeRecap.window_number}
                  {activeRecap.covered_turn_number ? ` · 截至回合 #${activeRecap.covered_turn_number}` : ""}
                </span>
              )}
            </div>
            {canShowCompactControl && (
              <button
                type="button"
                className="btn-secondary btn-sm chronicle-compact-btn"
                disabled={compactDisabled || isCompacting}
                onClick={() => onCompactContext()}
              >
                {isCompacting ? "整编中…" : "整编记忆"}
              </button>
            )}
          </div>
          {contextTokens > 0 && (
            <div className="chronicle-context-meter" title="单步活跃上下文窗口实时占用；达到自动压缩阈值或完结大章时才触发压缩，期间保持 100% 完整原文追加">
              <div className="chronicle-context-meter-row">
                <span>
                  上下文窗口：<strong>{formatCompactK(contextTokens)}</strong> / {formatCompactK(contextWindowTokens)} Tokens（{contextUsagePercent.toFixed(1)}%）
                </span>
                <span>达 {formatCompactK(autoCompactLimitTokens)} 自动压缩</span>
              </div>
              <div className="chronicle-context-meter-track" aria-hidden="true">
                <div
                  className="chronicle-context-meter-fill"
                  style={{ width: `${Math.min(100, Math.max(2, contextUsagePercent))}%` }}
                />
              </div>
            </div>
          )}
          <p className="chronicle-recap-body">
            {activeRecap?.public_recap ||
              "当前章节对话保持完整原文追加；当上下文窗口达到自动压缩水位或完结大章时自动整编，也可随时点击“整编记忆”手动压缩。"}
          </p>
          {compactNotice && (
            <div className="chronicle-compact-notice" role="status">
              {compactNotice}
            </div>
          )}
        </div>
      )}

      {chapterArchives.length > 0 && (
        <div className="chronicle-archives-group" aria-label="已归档大章卷宗">
          <div className="chronicle-completed-label">已归档大章卷宗（{chapterArchives.length}）：</div>
          {chapterArchives.map((arc) => (
            <details key={`arc-${arc.chapter_number}`} className="chronicle-archive-item">
              <summary className="chronicle-archive-summary">
                <span>
                  第 {arc.chapter_number} 章 ·{" "}
                  <strong>{stripRedundantChapterPrefix(arc.chapter_title) || "完结篇章"}</strong>
                </span>
                {arc.archived_at_turn > 0 && (
                  <span className="chronicle-entry-time">回合 #{arc.archived_at_turn}</span>
                )}
              </summary>
              {arc.public_summary && <p className="chronicle-archive-body">{arc.public_summary}</p>}
            </details>
          ))}
        </div>
      )}

      {unarchivedChapters.length > 0 && (
        <div className="chronicle-completed-strip">
          <span className="chronicle-completed-label">已完结章节（{unarchivedChapters.length}）：</span>
          {unarchivedChapters.map((ch) => (
            <span key={ch.chapter_number} className="tag">
              第 {ch.chapter_number} 章 · {stripRedundantChapterPrefix(ch.title)}
            </span>
          ))}
        </div>
      )}

      <div className="timeline-list">
        {entries.length === 0 ? (
          <p className="empty-text">尚未载入编年史纪事。完成章节、达成剧情里程碑、休整或结束重要战斗后将在此铭刻。</p>
        ) : (
          entries.map((entry, idx) => {
            const kind = entry?.kind || "event";
            const kindLabel = CHRONICLE_KIND_LABELS[kind] || "纪事";
            const timeMeta = [
              entry?.time || "",
              Number.isFinite(Number(entry?.turn)) ? `回合 #${entry.turn}` : "",
            ]
              .filter(Boolean)
              .join(" · ");
            return (
              <div key={`${entry?.turn || 0}-${entry?.title || "e"}-${idx}`} className={`timeline-item chronicle-entry is-${kind}`}>
                <div className="chronicle-entry-head">
                  <span className={`chronicle-kind-badge kind-${kind}`}>{kindLabel}</span>
                  {timeMeta && <span className="chronicle-entry-time">{timeMeta}</span>}
                </div>
                <div className="timeline-summary">{entry?.title || kindLabel}</div>
                {entry?.summary && <div className="timeline-content">{entry.summary}</div>}
              </div>
            );
          })
        )}
      </div>
    </CollapsiblePanelCard>
  );
});

export function TimelinePanel({ timeline, title = "时间线", emptyText = "还没有记录。", initialOpen = true }) {
  return (
    <CollapsiblePanelCard title={title} countLabel={`${timeline.length} 条记录`} initialOpen={initialOpen}>
      <div className="timeline-list">
        {timeline.length === 0 && <p className="empty-text">{emptyText}</p>}
        {timeline.map((event) => {
          const content = eventContent(event);
          return (
            <div key={event.event_id} className="timeline-item">
              <div className="timeline-type">{eventLabel(event.type)}</div>
              <div className="timeline-summary">{eventSummary(event)}</div>
              {content && (
                <div className="timeline-content markdown-body">
                  <MarkdownBlock>{content}</MarkdownBlock>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </CollapsiblePanelCard>
  );
}

export function EvidencePanel({ evidence = [], initialOpen = true }) {
  return (
    <CollapsiblePanelCard title="线索与证据" countLabel={`${evidence.length} 条`} initialOpen={initialOpen}>
      <div className="timeline-list">
        {evidence.length === 0 && <p className="empty-text">DM 尚未确认需要长期保留的线索。</p>}
        {evidence.map((item) => {
          const provenance = [item.source_ref, item.location].filter(Boolean).join(" · ");
          return (
            <div key={item.evidence_id} className="timeline-item">
              <div className="timeline-summary">{item.title}</div>
              {item.summary && <div className="timeline-content">{item.summary}</div>}
              {provenance && <div className="timeline-type">{provenance}</div>}
              {item.tags?.length > 0 && <div className="timeline-content">标签：{item.tags.join("、")}</div>}
            </div>
          );
        })}
      </div>
    </CollapsiblePanelCard>
  );
}

export function KnownWorldPanel({ entries = [], initialOpen = true }) {
  if (!entries.length) return null;
  return (
    <CollapsiblePanelCard title="战役见闻" countLabel={`${entries.length} 项`} initialOpen={initialOpen}>
      <div className="timeline-list">
        {entries.map(({ id, title, summary }) => (
          <div key={id} className="timeline-item">
            <div className="timeline-summary">{title}</div>
            <div className="timeline-content">{summary}</div>
          </div>
        ))}
      </div>
    </CollapsiblePanelCard>
  );
}

export function CombatStatusStrip({ entries = [], name, loading = false }) {
  const labels = { buff: "增益", debuff: "减益", concentration: "专注", status: "状态" };
  return (
    <aside className="combat-status-strip" aria-label={`${name}当前状态`}>
      {loading ? (
        <span className="combat-status-empty">状态待同步</span>
      ) : entries.length === 0 ? (
        <span className="combat-status-empty">暂无状态记录</span>
      ) : (
        entries.map((entry) => (
          <div key={entry.id} className={`combat-status-entry status-${entry.kind}`}>
            <span className="combat-status-kind">{labels[entry.kind] || "状态"}</span>
            <div>
              <DescriptionTooltip
                label={entry.name}
                description={entry.description}
                metadata={[entry.source].filter(Boolean)}
              />
              {entry.summary && <div className="combat-status-summary">{entry.summary}</div>}
              {entry.source && <div className="combat-status-source">{entry.source}</div>}
            </div>
          </div>
        ))
      )}
    </aside>
  );
}

export function SceneActorPanel({ actors = [], ready = true }) {
  const visible = actors.filter((actor) => actor.scene_actor && !actor.is_companion && actor.status_entries?.length > 0);
  if (visible.length === 0) return null;
  return (
    <section className="side-section">
      <div className="side-section-header">
        <h3>场景人物状态</h3>
        <span>{visible.length} 人</span>
      </div>
      <div className="timeline-list">
        {visible.map((actor) => (
          <div key={actor.ref} className="timeline-item">
            <strong>{actor.name}</strong>
            <CombatStatusStrip name={actor.name} entries={actor.status_entries} loading={!ready} />
          </div>
        ))}
      </div>
    </section>
  );
}

function CompanionStatusCard({
  companion,
  encounter,
  onToggleControl,
  controlDisabled = false,
  statusReady = true,
}) {
  const [isOpen, setIsOpen] = useState(false);
  const [inventoryOpen, setInventoryOpen] = useState(true);
  const actorRef = companion.ref || companion.combatant_id;
  const concealed = Boolean(companion.conceal_companion_stats);
  const stats = companion.stats || null;
  const traits = concealed ? [] : companion.traits || [];
  const actionEntries = concealed ? [] : companion.action_entries || [];
  const attacks = concealed ? [] : companion.attacks || [];
  const inventory = concealed
    ? []
    : (companion.items?.length ? companion.items : companion.inventory || []).filter(
        (item) => Number(item?.quantity ?? 1) > 0,
      );
  const statuses = companion.status_effects || [];
  const defeatState = companion.defeat_state || "active";
  const controller = companion.combat_controller === "player" ? "player" : "dm";
  const creatureLabel = companion.creature_type ? localizeCreatureType(companion.creature_type) : "盟友";
  const subtitleParts = ["同行盟友", creatureLabel];

  return (
    <details
      className="party-card party-card-companion"
      open={isOpen}
      onToggle={(event) => setIsOpen(event.currentTarget.open)}
    >
      <summary>
        <span className="avatar avatar-companion">盟</span>
        <span className="party-card-title">
          <strong>{companion.name}</strong>
          <span>
            {subtitleParts.join(" · ")}
            {!isOpen && (
              <>
                {" · "}
                {concealed || companion.hp_max == null
                  ? "实力未明"
                  : formatHpBarLabel(companion.hp_current, companion.hp_max)}
              </>
            )}
          </span>
        </span>
        <span className="party-card-summary-actions">
          {onToggleControl && !concealed && (
            <button
              type="button"
              className="combat-control-button"
              disabled={controlDisabled}
              aria-label={`${companion.name}：${
                controller === "player" ? "玩家控制，切换为 DM 控制" : "DM 控制，切换为玩家控制"
              }`}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                onToggleControl(actorRef, controller === "player" ? "dm" : "player");
              }}
            >
              {controller === "player" ? "玩家控制" : "DM 控制"}
            </button>
          )}
        </span>
      </summary>

      <div className="party-card-body">
        {companion.companion_role && (
          <div className="companion-role-note">{companion.companion_role}</div>
        )}
        {concealed || companion.hp_max == null ? (
          <p className="info-text">该同行人物的真实身手与底细尚未在战斗中显露。</p>
        ) : (
          <>
            <div className="hp-bar">
              <div
                className="fill"
                style={{
                  width: `${
                    companion.hp_max > 0
                      ? Math.max(0, Math.min(100, (companion.hp_current / companion.hp_max) * 100))
                      : 0
                  }%`,
                }}
              />
              <span className="text">{formatHpBarLabel(companion.hp_current, companion.hp_max)}</span>
            </div>

            <div className="party-vitals">
              <span>
                <DescriptionTooltip {...getTermTooltip("护甲等级", "护甲")} /> {companion.ac}
              </span>
              <span>
                <DescriptionTooltip {...getTermTooltip("先攻加值", "先攻")} />{" "}
                {formatSigned(companion.initiative_bonus || 0)}
              </span>
              <span>类型 {creatureLabel}</span>
            </div>

            {stats && (
              <div className="stats-hex compact">
                {STATS.map((stat) => {
                  const score = stats[stat] ?? 10;
                  const abilityInfo = getAbilityTooltip(stat, { score });
                  return (
                    <div key={stat} className="stat-point">
                      <span className="label">
                        <DescriptionTooltip
                          label={localizeStat(stat)}
                          metadata={abilityInfo.metadata}
                          description={abilityInfo.description}
                        />
                      </span>
                      <span className="val">{score}</span>
                      <span className="mod">{formatAbilityModifier(score)}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}

        {(statuses.length > 0 || defeatState !== "active") && (
          <div className="tags">
            {defeatState !== "active" && (
              <span className="tag">
                <DescriptionTooltip {...getTermTooltip(localizeDefeatState(defeatState))} />
              </span>
            )}
            {statuses.map((status) => (
              <span key={status} className="tag">
                <DescriptionTooltip {...getTermTooltip(status, status)} />
              </span>
            ))}
          </div>
        )}

        {(encounter?.active || !statusReady || companion.status_entries?.length > 0) && (
          <CombatStatusStrip
            name={companion.name}
            entries={companion.status_entries}
            loading={!statusReady}
          />
        )}

        {traits.length > 0 && (
          <section className="sheet-section">
            <h4>特性</h4>
            <div className="timeline-content">
              {traits.map((trait, idx) => (
                <React.Fragment key={`${actorRef}-trait-${trait.name}-${idx}`}>
                  {idx > 0 && "、"}
                  <DescriptionTooltip
                    label={trait.name}
                    metadata={["同行盟友特性"]}
                    description={trait.description}
                  />
                </React.Fragment>
              ))}
            </div>
          </section>
        )}

        {(actionEntries.length > 0 || attacks.length > 0) && (
          <section className="sheet-section">
            <h4>战斗动作</h4>
            {actionEntries.length > 0
              ? actionEntries.map((entry, idx) => (
                  <div key={`${actorRef}-act-${entry.name}-${idx}`} className="sheet-row">
                    <DescriptionTooltip
                      label={entry.name}
                      metadata={["同行盟友动作"]}
                      description={entry.description}
                    />
                  </div>
                ))
              : attacks.slice(0, 5).map((attack) => (
                  <div key={`${actorRef}-atk-${localizeName(attack)}`} className="sheet-row">
                    <span>{formatAttackSummary(attack)}</span>
                  </div>
                ))}
          </section>
        )}

        {!concealed && (
          <details
            className="sheet-section inventory-disclosure"
            open={inventoryOpen}
            onToggle={(event) => setInventoryOpen(event.currentTarget.open)}
          >
            <summary>
              <h4>物品栏</h4>
              <span>{inventory.length} 项</span>
            </summary>
            <BackpackLedger
              compact
              items={normalizeActiveInventory(inventory)}
              emptyText="暂无携带物品。"
            />
          </details>
        )}
      </div>
    </details>
  );
}

export const CompanionPanel = React.memo(function CompanionPanel({
  companions = [],
  encounter,
  onToggleControl,
  controlDisabled = false,
  statusReady = true,
}) {
  if (!companions || companions.length === 0) return null;
  return (
    <section className="side-section companion-panel" aria-label="同行盟友">
      <div className="side-section-header">
        <h3>同行盟友</h3>
        <span>{companions.length} 人 · 随队助战</span>
      </div>
      <div className="party-list">
        {companions.map((companion) => (
          <CompanionStatusCard
            key={companion.ref || companion.combatant_id}
            companion={companion}
            encounter={encounter}
            onToggleControl={onToggleControl}
            controlDisabled={controlDisabled}
            statusReady={statusReady}
          />
        ))}
      </div>
    </section>
  );
});

export const CombatantPanel = React.memo(function CombatantPanel({
  encounter,
  combatants,
  statusByRef = {},
  statusReady = true,
  initiativeDrafts,
  setInitiativeDrafts,
  saveEncounterInitiative,
  rerollEncounterInitiative,
  dropEncounterCombatant,
  localActionsLocked = false,
}) {
  const nextActorId = encounter?.active && encounter?.turn_order_started ? encounter.current_combatant_id : null;
  return (
    <section className="side-section combat-panel">
      <div className="side-section-header">
        <h3>
          <IconSwords size={15} className="inline-section-icon" /> 场上形势
        </h3>
        {encounter?.active && (
          <span className="combat-round-pill">
            {encounter.turn_order_started ? `第 ${encounter.round_number} 轮` : "先攻准备"}
          </span>
        )}
      </div>
      {!encounter?.active ? (
        <p className="empty-text">当前没有战斗。</p>
      ) : (
        <div className="combatant-list" aria-label="先攻行动顺序">
          <p className="combat-order-hint">
            {!encounter.active
              ? "本次战斗已结束"
              : encounter.turn_order_started
                ? `第 ${encounter.round_number} 轮 · 按先攻顺序`
                : "等待先攻确定"}
          </p>
          {combatants.map((combatant, index) => {
            const hasNumericHp = combatant.hp_max != null && combatant.hp_current != null;
            const hpPct =
              hasNumericHp && combatant.hp_max > 0
                ? Math.max(0, Math.min(100, (combatant.hp_current / combatant.hp_max) * 100))
                : 0;
            return (
              <div
                key={combatant.combatant_id}
                className={`combatant-item side-${combatant.side || "enemy"} ${
                  nextActorId === combatant.combatant_id ? "combatant-active" : ""
                }`}
                aria-current={nextActorId === combatant.combatant_id ? "step" : undefined}
              >
                <div className="timeline-summary combatant-heading">
                  <span>
                    <span className="combat-order-number">{index + 1}</span>
                    {combatant.name} · {localizeSide(combatant.side)}
                  </span>
                  {nextActorId === combatant.combatant_id ? (
                    <span className="combatant-turn-badge" title="下一次对话从该行动者继续">
                      接下来行动
                    </span>
                  ) : (
                    !hasNumericHp &&
                    combatant.health_status && (
                      <span className={`combatant-health-pill band-${combatant.health_band || "unknown"}`}>
                        {combatant.health_status}
                      </span>
                    )
                  )}
                </div>
                {hasNumericHp && (
                  <div className="combatant-mini-hp" aria-hidden="true">
                    <div className="combatant-mini-hp-fill" style={{ width: `${hpPct}%` }} />
                  </div>
                )}
                <div className="timeline-content">{formatCombatantStateLine(combatant)}</div>
                <CombatStatusStrip
                  name={combatant.name}
                  entries={statusByRef[combatant.linked_character_id || combatant.combatant_id]}
                  loading={!statusReady}
                />
                {combatant.surprised_at_start && (
                  <div className="timeline-content combatant-flag">开战时被突袭 · 仅影响先攻</div>
                )}
                {combatant.initiative_roll_mode && combatant.initiative_roll_mode !== "normal" && (
                  <div className="timeline-content combatant-flag">
                    先攻{combatant.initiative_roll_mode === "advantage" ? "优势" : "劣势"}
                  </div>
                )}
                {SHOW_DM_CONTROLS_IN_PLAYER_SESSION && (
                  <fieldset
                    className="pending-action-scope"
                    disabled={localActionsLocked}
                    aria-label="先攻和战斗单位操作"
                  >
                    <div className="action-grid" style={{ marginTop: 10 }}>
                      <input
                        value={initiativeDrafts[combatant.combatant_id] ?? ""}
                        onChange={(e) =>
                          setInitiativeDrafts((prev) => ({ ...prev, [combatant.combatant_id]: e.target.value }))
                        }
                        placeholder="先攻"
                      />
                      <button className="btn-secondary" onClick={() => saveEncounterInitiative(combatant.combatant_id)}>
                        设置先攻
                      </button>
                      <button
                        className="btn-secondary"
                        onClick={() => rerollEncounterInitiative(combatant.combatant_id)}
                      >
                        重掷先攻
                      </button>
                    </div>
                    {!combatant.linked_character_id && (
                      <div className="btn-row" style={{ marginTop: 10 }}>
                        <button className="btn-danger" onClick={() => dropEncounterCombatant(combatant.combatant_id)}>
                          移除
                        </button>
                      </div>
                    )}
                  </fieldset>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
});

export function TurnActionResources({ character, actor, encounter }) {
  const inCombat = Boolean(encounter?.active);
  const combatant = Object.values(encounter?.combatants || {}).find(
    (entry) => entry.linked_character_id === character.character_id,
  );
  const ownTurn = Boolean(combatant && encounter?.current_combatant_id === combatant.combatant_id);
  const actionsMax = ownTurn ? Math.max(1, Number(encounter?.turn_actions_max || 1)) : 1;
  const actionsUsed = ownTurn
    ? Number(encounter?.turn_actions_used ?? (encounter?.turn_action_used ? actionsMax : 0))
    : 0;
  const actionsRemaining = encounter?.turn_action_used ? 0 : Math.max(1, actionsMax - actionsUsed);
  const slots = [
    {
      label: "动作",
      used: encounter?.turn_action_used,
      total: actionsMax,
      remaining: actionsRemaining,
      hasExtra: ownTurn && actionsMax > 1,
    },
    {
      label: "附赠动作",
      used: encounter?.turn_bonus_action_used,
      total: 1,
      remaining: encounter?.turn_bonus_action_used ? 0 : 1,
    },
    {
      label: "反应",
      used: combatant && encounter?.reactions_used?.[combatant.combatant_id],
      reaction: true,
      total: 1,
      remaining: combatant && encounter?.reactions_used?.[combatant.combatant_id] ? 0 : 1,
    },
  ];
  return (
    <section className="sheet-section turn-resources" aria-label="行动额度">
      <h4>
        行动额度 <span>{inCombat ? "剩余 / 本轮额度" : "战斗中的基础额度"}</span>
      </h4>
      <div className="turn-resource-grid">
        {slots.map((slot) => {
          let value = "1 次";
          let note = "每次自己的回合";
          let stateClass = "ready";
          if (inCombat) {
            value = `— / ${slot.total}`;
            stateClass = "waiting";
            if (!encounter.turn_order_started) note = "等待先攻";
            else if (!combatant || !actor) note = "等待状态";
            else if (!actor.can_act) {
              value = `0 / ${slot.total}`;
              note = "无法行动";
              stateClass = "spent";
            }
            // turn_* 是当前行动者的槽位，不能当作非当前角色的剩余量。
            else if (!ownTurn && !slot.reaction) {
              note = "等待回合";
              stateClass = "waiting";
            } else {
              value = `${slot.used ? 0 : slot.remaining} / ${slot.total}`;
              note = slot.used
                ? "已使用"
                : slot.reaction
                  ? "需满足触发条件"
                  : slot.hasExtra
                    ? "含额外动作"
                    : "可用";
              stateClass = slot.used ? "spent" : "ready";
            }
          }
          return (
            <div className={`turn-resource is-${stateClass}`} key={slot.label}>
              <span>
                <DescriptionTooltip {...getTermTooltip(slot.label, slot.label)} />
              </span>
              <strong>{value}</strong>
              <small>{note}</small>
            </div>
          );
        })}
      </div>
      <p className="turn-resource-note">在自己回合开始时恢复。动作如潮或加速术提供的额外动作自动计入本轮额度。</p>
    </section>
  );
}

export const CharacterStatusCard = React.memo(function CharacterStatusCard({
  character,
  actor,
  encounter,
  primary = false,
  onToggleControl,
  controlDisabled,
  onOpenLevelUp,
  levelUpDisabled = false,
  onToggleEquip,
  equipDisabled = false,
  statusReady = true,
}) {
  const [isOpen, setIsOpen] = useState(primary);
  const [inventoryOpen, setInventoryOpen] = useState(true);
  const stats = character?.stats || {};
  const resources = Object.entries(actor?.resources || character?.resources || {});
  const inventory = normalizeActiveInventory(actor?.items?.length ? actor.items : character?.inventory || []);
  const equippedItems = inventory
    .filter((item) => Boolean(item.is_equipped))
    .sort((a, b) => equipSlotOrder(a) - equipSlotOrder(b));
  const backpackItems = inventory.filter((item) => !item.is_equipped);
  const hasEquippedShield = equippedItems.some((it) => isShieldItem(it));
  const equippedLightTotal = equippedItems
    .filter((it) => it.type === "weapon" && (it.properties || []).some((p) => p === "Light" || p === "轻型"))
    .reduce((sum, it) => sum + Number(it.quantity || 1), 0);
  const dualWieldReady = !hasEquippedShield && equippedLightTotal >= 2;
  const spells = actor?.spells || character?.spells || {};
  const cantrips = spells.cantrips || [];
  const prepared = spells.prepared || [];
  const slots = Object.entries(spells.slots || {}).filter(([, slot]) => Number(slot?.total ?? slot ?? 0) > 0);
  const pendingLevelUps = Number(actor?.pending_level_ups ?? character?.pending_level_ups ?? 0);
  const milestoneReasons = actor?.pending_level_up_reasons?.length
    ? actor.pending_level_up_reasons
    : character?.pending_level_up_reasons || [];
  const nextMilestoneReason = milestoneReasons[0] || "";
  const earnedFeats = actor?.feats?.length ? actor.feats : character?.feats || [];
  const canLevelUpLevel = Number(character?.level || 1) < 20;
  const inCombat = Boolean(encounter?.active);
  const skills = (
    actor?.skills ||
    Object.entries(character?.skill_proficiencies || {})
      .filter(([, rank]) => Number(rank) > 0)
      .map(([name]) => name)
  );
  const saves = (
    actor?.saves ||
    Object.entries(character?.save_proficiencies || {})
      .filter(([, prof]) => Boolean(prof))
      .map(([name]) => name)
  );
  const classFeatures = actor?.class_features || character?.class_features || [];
  const rawSpecies = actor?.species || character?.species || character?.race || "";
  const speciesLabel =
    actor?.species_display ||
    character?.species_display ||
    (rawSpecies ? localizeSpeciesName(rawSpecies) : "");
  const subspeciesLabel = actor?.subspecies_display || character?.subspecies_display || "";
  const speciesBannerLabel = subspeciesLabel ? `${speciesLabel}（${subspeciesLabel}）` : speciesLabel;
  const speciesTooltipInfo = getSpeciesTooltip(rawSpecies);
  const speciesTraits =
    (actor?.species_traits?.length ? actor.species_traits : character?.species_traits) || [];
  const darkvisionFeet = Number(actor?.darkvision_feet ?? character?.darkvision_feet ?? 0);
  const damageResistancesDisplay =
    actor?.damage_resistances_display?.length
      ? actor.damage_resistances_display
      : character?.damage_resistances_display || [];
  const rankBySkillKey = {};
  for (const [rawKey, rank] of Object.entries(character?.skill_proficiencies || {})) {
    const resolved = resolveSkillKey(rawKey);
    if (resolved) rankBySkillKey[resolved] = Math.max(Number(rankBySkillKey[resolved] || 0), Number(rank || 0));
  }
  for (const expSkill of character?.expertise_skills || []) {
    const resolved = resolveSkillKey(expSkill);
    if (resolved && rankBySkillKey[resolved] > 0) rankBySkillKey[resolved] = 2;
  }
  const statuses = character?.status_effects || [];
  const defeatState = character?.defeat_state || "active";

  return (
    <TooltipSpellProvider
      spells={[spells.options, actor?.referenced_spells, character?.referenced_spells]}
    >
    <details
      className={`party-card ${primary ? "party-card-primary" : ""}`}
      open={isOpen}
      onToggle={(event) => setIsOpen(event.currentTarget.open)}
    >
      <summary>
        <span className="avatar">{primary ? "主" : "伴"}</span>
        <span className="party-card-title">
          <strong>{character.name}</strong>
          <span>
            {character.gender ? `${character.gender} · ` : ""}
            {speciesBannerLabel ? `${speciesBannerLabel} · ` : ""}
            {character.class_name_display || localizeClassName(character.class_name)} · {character.level}级
            {!isOpen && ` · ${formatHpBarLabel(character.hp_current, character.hp_max)}`}
          </span>
        </span>
        <span className="party-card-summary-actions">
          {!isOpen && onOpenLevelUp && canLevelUpLevel && pendingLevelUps > 0 && (
            <button
              type="button"
              className="party-level-up-badge"
              disabled={levelUpDisabled || inCombat}
              title={inCombat ? "战斗结束后可领取里程碑升级" : `领取升级并升至 ${Number(character.level || 1) + 1} 级`}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                onOpenLevelUp(character.character_id);
              }}
            >
              <IconSpark size={11} /> 升至 {Number(character.level || 1) + 1}级
            </button>
          )}
          {!primary && (
            <button
              type="button"
              className="combat-control-button"
              disabled={controlDisabled}
              aria-label={`${character.name}：${
                actor?.combat_controller === "player" ? "玩家控制，切换为 DM 控制" : "DM 控制，切换为玩家控制"
              }`}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                onToggleControl(
                  character.character_id,
                  actor?.combat_controller === "player" ? "dm" : "player",
                );
              }}
            >
              {actor?.combat_controller === "player" ? "玩家控制" : "DM 控制"}
            </button>
          )}
        </span>
      </summary>
      <div className="party-card-body">
        {onOpenLevelUp && canLevelUpLevel && pendingLevelUps > 0 && (
          <div className="party-level-up-strip has-token">
            <div className="party-level-up-copy-block">
              <span className="party-level-up-copy">
                达成里程碑升级资格{pendingLevelUps > 1 ? ` ×${pendingLevelUps}` : ""}
              </span>
              {nextMilestoneReason && (
                <small className="party-level-up-reason">{nextMilestoneReason}</small>
              )}
            </div>
            <button
              type="button"
              className="btn-primary party-level-up-btn"
              disabled={levelUpDisabled || inCombat}
              title={inCombat ? "战斗进行中无法升级" : `打开 ${character.name} 的升级卷宗`}
              onClick={() => onOpenLevelUp(character.character_id)}
            >
              {inCombat
                ? "战后可升级"
                : `领取升至 ${Number(character.level || 1) + 1} 级`}
            </button>
          </div>
        )}
        <div className="hp-bar">
          <div
            className="fill"
            style={{
              width: `${character.hp_max > 0 ? Math.max(0, Math.min(100, (character.hp_current / character.hp_max) * 100)) : 0}%`,
            }}
          />
          <span className="text">{formatHpBarLabel(character.hp_current, character.hp_max)}</span>
        </div>
        <div className="party-vitals">
          <span>
            <DescriptionTooltip {...getTermTooltip("护甲等级", "护甲")} /> {character.ac}
          </span>
          <span>
            <DescriptionTooltip {...getTermTooltip("移动速度", "速度")} /> {character.speed}
          </span>
          <span>
            <DescriptionTooltip {...getTermTooltip("先攻加值", "先攻")} /> {formatSigned(character.initiative_bonus)}
          </span>
        </div>
        <div className="stats-hex compact">
          {STATS.map((stat) => {
            const score = stats[stat] ?? 10;
            const abilityInfo = getAbilityTooltip(stat, { score });
            return (
              <div key={stat} className="stat-point">
                <span className="label">
                  <DescriptionTooltip
                    label={localizeStat(stat)}
                    metadata={abilityInfo.metadata}
                    description={abilityInfo.description}
                  />
                </span>
                <span className="val">{score}</span>
                <span className="mod">{formatAbilityModifier(score)}</span>
              </div>
            );
          })}
        </div>
        {(statuses.length > 0 ||
          defeatState !== "active" ||
          character.inspiration ||
          character.hiding ||
          darkvisionFeet > 0 ||
          damageResistancesDisplay.length > 0) && (
          <div className="tags">
            {darkvisionFeet > 0 && (
              <span className="tag">
                <DescriptionTooltip
                  label={`黑暗视觉 ${darkvisionFeet}尺`}
                  metadata={["种族感官"]}
                  description={`在 ${darkvisionFeet} 尺范围内将微光光照视作明亮光照，将黑暗视作微光光照（黑暗中分辨灰阶明暗）。`}
                />
              </span>
            )}
            {damageResistancesDisplay.length > 0 && (
              <span className="tag">
                <DescriptionTooltip
                  label={`抗性：${damageResistancesDisplay.join("、")}`}
                  metadata={["种族伤害抗性"]}
                  description={`天生具有 ${damageResistancesDisplay.join("、")} 伤害抗性，受到该类型伤害时自动减半。`}
                />
              </span>
            )}
            {character.hiding && (
              <span className="tag">
                <DescriptionTooltip
                  {...getTermTooltip("躲藏中", `躲藏中 · 发现 DC ${character.hiding.stealth_total}`)}
                />
              </span>
            )}
            {character.inspiration && (
              <span className="tag">
                <DescriptionTooltip {...getTermTooltip("英雄激励", "激励")} />
              </span>
            )}
            {defeatState !== "active" && (
              <span className="tag">
                <DescriptionTooltip {...getTermTooltip(localizeDefeatState(defeatState))} />
              </span>
            )}
            {statuses.map((status) => (
              <span key={status} className="tag">
                <DescriptionTooltip {...getTermTooltip(status, status)} />
              </span>
            ))}
          </div>
        )}
        {(encounter?.active || !statusReady || actor?.status_entries?.length > 0 || character.concentration_spell) && (
          <CombatStatusStrip name={character.name} entries={actor?.status_entries} loading={!statusReady} />
        )}
        <TurnActionResources character={character} actor={actor} encounter={encounter} />
        {resources.length > 0 && (
          <section className="sheet-section">
            <h4>职业资源</h4>
            {resources.map(([name, resource]) => (
              <div key={name} className="class-resource-entry">
                <div className="sheet-row">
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
                <small>
                  {resource.short_rest_recovery
                    ? `短休恢复 ${resource.short_rest_recovery} 次；长休恢复全部`
                    : `${formatResourceRecovery(resource)}恢复全部`}
                </small>
              </div>
            ))}
          </section>
        )}
        {(cantrips.length > 0 || prepared.length > 0 || slots.length > 0) && (
          <section className="sheet-section">
            <h4>法术</h4>
            {slots.length > 0 && (
              <div className="tags">
                {slots.map((slot) => (
                  <span key={slot[0]} className="tag">
                    {formatSpellSlotStatus(slot)}
                  </span>
                ))}
              </div>
            )}
            {cantrips.length > 0 && (
              <div className="timeline-content">
                戏法：<SpellNames names={cantrips} options={spells.options} />
              </div>
            )}
            {prepared.length > 0 && (
              <div className="timeline-content">
                准备：<SpellNames names={prepared} options={spells.options} />
              </div>
            )}
          </section>
        )}
        <section className="sheet-section equip-section">
          <div className="equip-section-head">
            <h4>装备栏</h4>
            <span>{equippedItems.length} 项</span>
          </div>
          {equippedItems.length === 0 ? (
            <p className="empty-text">未穿戴武器或护甲（可在下方行囊点击「装备」）。</p>
          ) : (
            <div className="equipment-slot-list compact">
              {equippedItems.map((item) => {
                const rawProps = item.properties || [];
                const displayProps = item.properties_display || rawProps;
                const qty = Number(item.quantity || 1);
                const statLine = formatEquipStatLine(item, { dualWieldReady });
                const isBodyArmorLocked = isBodyArmorLockedInCombat(item, inCombat);
                return (
                  <div key={`${character.character_id}-eq-${item._invIndex}-${item.name}`} className="equip-slot-card compact">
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
                        disabled={equipDisabled || isBodyArmorLocked}
                        title={isBodyArmorLocked ? "战斗进行中无法穿脱护甲" : "卸下并收回行囊"}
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
        {(character.appearance || character.personality || character.backstory) && (
          <details className="sheet-section">
            <summary>人设扮演卷宗</summary>
            {character.appearance && (
              <div className="timeline-content">
                <strong>外貌：</strong>
                {character.appearance}
              </div>
            )}
            {character.personality && (
              <div className="timeline-content">
                <strong>性格与口癖：</strong>
                {character.personality}
              </div>
            )}
            {character.backstory && (
              <div className="timeline-content">
                <strong>过往与执念：</strong>
                {character.backstory}
              </div>
            )}
          </details>
        )}
        {speciesTraits.length > 0 && (
          <details className="sheet-section">
            <summary>
              种族特性 ·{" "}
              <DescriptionTooltip
                label={speciesBannerLabel || speciesLabel}
                metadata={speciesTooltipInfo.metadata}
                description={speciesTooltipInfo.description}
              />
            </summary>
            <div className="timeline-content">
              {speciesTraits.map((trait, idx) => {
                const fallbackTip = getSpeciesTraitTooltip(trait.name || trait.id);
                return (
                  <React.Fragment key={`${character.character_id}-sptrait-${trait.id || trait.name}-${idx}`}>
                    {idx > 0 && "、"}
                    <DescriptionTooltip
                      label={trait.name_display || fallbackTip.label || trait.name}
                      metadata={[trait.source_label || "D&D 2024 种族特性"].filter(Boolean)}
                      description={trait.description || fallbackTip.description}
                    />
                  </React.Fragment>
                );
              })}
            </div>
          </details>
        )}
        {(character.origin_feat || earnedFeats.length > 0) && (
          <section className="sheet-section">
            <h4>专长</h4>
            <div className="timeline-content">
              {[...(character.origin_feat ? [character.origin_feat] : []), ...earnedFeats].map((featName, idx) => {
                const info = getFeatTooltip(featName);
                const miSummary = formatMagicInitiateChoiceSummary(character, featName);
                const mergedDesc = miSummary
                  ? [miSummary, info.description].filter(Boolean).join("\n\n")
                  : info.description;
                return (
                  <React.Fragment key={`${featName}-${idx}`}>
                    {idx > 0 && "、"}
                    <DescriptionTooltip
                      label={info.label || localizeOriginFeat(featName)}
                      metadata={info.metadata}
                      description={mergedDesc}
                    />
                  </React.Fragment>
                );
              })}
            </div>
          </section>
        )}
        {classFeatures.length > 0 && (
          <details className="sheet-section">
            <summary>
              职业特性 ·{" "}
              {character.subclass_name
                ? localizeSubclassName(character.subclass_name)
                : localizeClassName(character.class_name)}{" "}
              · {character.level}级
            </summary>
            {classFeatures.map((feature, index) => (
              <div className="timeline-content" key={`${feature.name}-${index}`}>
                {feature.level}级 ·{" "}
                <DescriptionTooltip
                  label={feature.name_display || feature.name}
                  metadata={[`${feature.level}级职业特性`, feature.source_label].filter(Boolean)}
                  description={feature.description_display || feature.description}
                />
              </div>
            ))}
          </details>
        )}
        <section className="sheet-section">
          <h4>技能与豁免</h4>
          {skills.length > 0 && (
            <div className="timeline-content">
              熟练技能：
              {skills.map((skill, idx) => {
                const resolved = resolveSkillKey(skill);
                const rank = Number(rankBySkillKey[resolved] || 1);
                const mod = computeSkillModifier(
                  stats,
                  resolved,
                  rank,
                  character.level || 1,
                  character.class_name,
                );
                const info = getSkillTooltip(skill, { rank, modifier: mod });
                return (
                  <React.Fragment key={skill}>
                    {idx > 0 && "、"}
                    <DescriptionTooltip
                      label={`${localizeSkill(skill)}${rank >= 2 ? "（专精）" : ""} ${formatSigned(mod)}`}
                      metadata={info.metadata}
                      description={info.description}
                    />
                  </React.Fragment>
                );
              })}
            </div>
          )}
          {saves.length > 0 && (
            <div className="timeline-content">
              <DescriptionTooltip {...getTermTooltip("豁免检定", "豁免")} />：
              {saves.map((save, idx) => {
                const saveScore = Number(stats[save] ?? 10);
                const profBonus = 2 + Math.floor((Math.max(1, Number(character.level || 1)) - 1) / 4);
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
            </div>
          )}
          <details style={{ marginTop: 6 }}>
            <summary className="spell-meta" style={{ cursor: "pointer" }}>
              查看全部 18 项技能检定与说明
            </summary>
            <div className="sheet-skill-matrix" style={{ marginTop: 8 }}>
              {ALL_SKILL_KEYS.map((skillKey) => {
                const rank = Number(rankBySkillKey[skillKey] || 0);
                const mod = computeSkillModifier(
                  stats,
                  skillKey,
                  rank,
                  character.level || 1,
                  character.class_name,
                );
                const info = getSkillTooltip(skillKey, { rank, modifier: mod });
                const abilityShort = localizeStat(SKILL_GLOSSARY[skillKey]?.ability || "");
                return (
                  <div
                    key={skillKey}
                    className={`sheet-skill-row ${
                      rank >= 2 ? "is-expertise" : rank === 1 ? "is-proficient" : ""
                    }`}
                  >
                    <span className="sheet-skill-name">
                      <span className="sheet-skill-dot" aria-hidden="true" />
                      <DescriptionTooltip
                        label={`${info.label}${rank >= 2 ? "（专精）" : ""}`}
                        metadata={info.metadata}
                        description={info.description}
                      />
                      <small className="sheet-skill-ability">{abilityShort}</small>
                    </span>
                    <span className="sheet-skill-mod">{formatSigned(mod)}</span>
                  </div>
                );
              })}
            </div>
          </details>
        </section>
        <details
          className="sheet-section inventory-disclosure"
          open={inventoryOpen}
          onToggle={(event) => setInventoryOpen(event.currentTarget.open)}
        >
          <summary>
            <h4>物品栏（行囊）</h4>
            <span>{backpackItems.length} 项</span>
          </summary>
          <BackpackLedger
            compact
            items={backpackItems}
            inCombat={inCombat}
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
        </details>
      </div>
    </details>
    </TooltipSpellProvider>
  );
});
