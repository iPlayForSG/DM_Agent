import React, { useState } from "react";
import { IconEngine } from "./Icons";
import {
  ANTIGRAVITY_DEFAULT_MODEL,
  ANTIGRAVITY_MODEL_PRESETS,
  CODEX_DEFAULT_MODEL,
  DEFAULT_CLI_COMMANDS,
  DIRECT_API_PRESETS,
} from "../dndLabels";
import {
  CODEX_MODEL_PRESETS,
  OTHER_CLI_OPTIONS,
  PROVIDER_CHANNEL_CARDS,
  applyCliModelPresetToDraft,
  applyDirectApiPresetToDraft,
  cloneDraftAsNewProfile,
  formatProfileSummaryParts,
  getProviderGuide,
  getReasoningEffortChoices,
  hasCustomCliSettings,
  isLocalBaseUrl,
  resolveChannelCardId,
  switchDraftProvider,
} from "../modelProfileUi";

export default function ModelSettingsPanel({
  isLobbyLoading,
  modelReady,
  llmConnectionLabel,
  llmProfiles,
  activeLlmProfile,
  editingLlmProfile,
  llmDraft,
  setLlmDraft,
  isLlmSaving,
  shouldExpandModelPanel,
  setIsModelPanelOpen,
  llmStatusMessage,
  llmHealthMessage,
  onSelectProfile,
  onEditProfile,
  onBeginNewProfile,
  onDeleteProfile,
  onSaveConfig,
  onProbeHealth,
}) {
  const [confirmDeleteId, setConfirmDeleteId] = useState("");
  const isCreatingNew = !llmDraft.profile_id;
  const activeChannelCardId = resolveChannelCardId(llmDraft.provider);
  const providerGuide = getProviderGuide(llmDraft.provider);
  const effortChoices = getReasoningEffortChoices(llmDraft.provider, llmDraft.reasoning_effort);
  const canDeleteProfiles = llmProfiles.length > 1;

  function handleChannelSelect(card) {
    setConfirmDeleteId("");
    if (card.id === "other-cli") {
      const targetProvider = OTHER_CLI_OPTIONS.some((opt) => opt.provider === llmDraft.provider)
        ? llmDraft.provider
        : "claude-code";
      setLlmDraft((prev) => switchDraftProvider(prev, targetProvider));
      return;
    }
    setLlmDraft((prev) => switchDraftProvider(prev, card.provider));
  }

  return (
    <section className="lobby-panel model-settings-panel" aria-label="模型配置">
      <div className="panel-heading panel-heading-actions model-bar-header">
        <div className="model-bar-title">
          <span className="model-bar-icon">
            <IconEngine size={18} />
          </span>
          <div>
            <h3>模型设置</h3>
            <p className="info-text">
              点选卡片即可切换主持模型、清理过时档案，或新增本机订阅与 API 接口。
            </p>
          </div>
        </div>
        <div className="panel-actions">
          <span className={`connection-badge ${modelReady ? "is-ready" : "is-warn"}`}>
            <span className="status-dot" />
            {llmConnectionLabel}
          </span>
          <button
            type="button"
            className="mini-action is-accent"
            onClick={() => {
              setConfirmDeleteId("");
              onBeginNewProfile();
            }}
            disabled={isLlmSaving}
          >
            + 新建档案
          </button>
          <button
            type="button"
            className="mini-action"
            aria-expanded={shouldExpandModelPanel}
            onClick={() => {
              setConfirmDeleteId("");
              if (!shouldExpandModelPanel && activeLlmProfile && !llmDraft.profile_id) {
                onEditProfile(activeLlmProfile);
              } else {
                setIsModelPanelOpen((open) => !open);
              }
            }}
          >
            {shouldExpandModelPanel ? "收起设置" : "编辑参数"}
          </button>
        </div>
      </div>

      {/* 已保存模型档案卡片列表（替代原先拥挤的原生下拉框） */}
      <div className="saved-profiles-section" aria-label="已保存的模型档案">
        <div className="saved-profiles-toolbar">
          <span className="saved-profiles-count">
            已保存档案（{llmProfiles.length}）
          </span>
          {llmStatusMessage && !shouldExpandModelPanel && (
            <span className="saved-profiles-feedback" role="status">
              {llmStatusMessage}
            </span>
          )}
        </div>

        {isLobbyLoading && llmProfiles.length === 0 ? (
          <p className="empty-text">正在读取本地模型档案...</p>
        ) : llmProfiles.length === 0 ? (
          <p className="empty-text">暂无已保存的模型档案，请点击右上角「+ 新建档案」完成首次配置。</p>
        ) : (
          <div className="model-profile-grid">
            {llmProfiles.map((profile) => {
              const isEditingThis =
                shouldExpandModelPanel && llmDraft.profile_id === profile.profile_id;
              const isConfirmingDelete = confirmDeleteId === profile.profile_id;
              const summaryParts = formatProfileSummaryParts(profile);
              const missingApiKey =
                profile.provider === "openai-compatible" &&
                !profile.api_key_configured &&
                !isLocalBaseUrl(profile.raw_base_url || profile.base_url);

              return (
                <div
                  key={profile.profile_id}
                  className={[
                    "model-profile-card",
                    profile.active ? "is-active" : "",
                    isEditingThis ? "is-editing" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                >
                  <div className="model-profile-card-main">
                    <div className="model-profile-card-head">
                      <strong className="model-profile-name">{profile.label}</strong>
                      <div className="model-profile-badges">
                        {profile.active && (
                          <span className="profile-state-pill is-active">当前启用</span>
                        )}
                        {isEditingThis && (
                          <span className="profile-state-pill is-editing">编辑中</span>
                        )}
                        {missingApiKey && (
                          <span className="profile-state-pill is-warn">未填密钥</span>
                        )}
                      </div>
                    </div>

                    <div className="model-profile-meta" aria-label="档案模型摘要">
                      {summaryParts.map((part, idx) => (
                        <span
                          key={`${profile.profile_id}-meta-${idx}`}
                          className={`profile-meta-chip ${idx === 0 ? "is-provider" : ""}`}
                        >
                          {part}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="model-profile-card-actions">
                    {isConfirmingDelete ? (
                      <div className="profile-delete-confirm-inline" role="group" aria-label="确认删除模型档案">
                        <span className="profile-delete-hint">
                          {profile.active ? "删除后将自动切至其他档案" : "确定移除此档案？"}
                        </span>
                        <button
                          type="button"
                          className="mini-action is-danger-solid"
                          disabled={isLlmSaving}
                          onClick={async () => {
                            const ok = await onDeleteProfile(profile);
                            if (ok) setConfirmDeleteId("");
                          }}
                        >
                          确认删除
                        </button>
                        <button
                          type="button"
                          className="mini-action"
                          disabled={isLlmSaving}
                          onClick={() => setConfirmDeleteId("")}
                        >
                          取消
                        </button>
                      </div>
                    ) : (
                      <>
                        {!profile.active ? (
                          <button
                            type="button"
                            className="mini-action is-activate"
                            disabled={isLlmSaving}
                            onClick={() => {
                              setConfirmDeleteId("");
                              onSelectProfile(profile.profile_id);
                            }}
                          >
                            启用
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="mini-action"
                            disabled={isLlmSaving}
                            onClick={() => {
                              setConfirmDeleteId("");
                              onProbeHealth?.();
                            }}
                          >
                            检测连接
                          </button>
                        )}
                        <button
                          type="button"
                          className="mini-action"
                          disabled={isLlmSaving}
                          onClick={() => {
                            setConfirmDeleteId("");
                            onEditProfile(profile);
                          }}
                        >
                          {isEditingThis ? "正在编辑" : "编辑"}
                        </button>
                        <button
                          type="button"
                          className="mini-action is-danger-ghost"
                          disabled={isLlmSaving || !canDeleteProfiles}
                          title={
                            canDeleteProfiles
                              ? `删除档案「${profile.label}」`
                              : "至少需要保留一个模型档案；可直接编辑当前档案，或先新建档案再删除旧档案"
                          }
                          onClick={() => setConfirmDeleteId(profile.profile_id)}
                        >
                          删除
                        </button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 分步引导配置工作台 */}
      <div className={`model-workbench-collapse ${shouldExpandModelPanel ? "is-open" : ""}`}>
        <form className="model-settings-form" onSubmit={(e) => onSaveConfig(e, { activate: true })}>
          <div className="model-editor-mode-bar">
            <div className="model-editor-mode-copy">
              <span className={`editor-mode-tag ${isCreatingNew ? "is-new" : "is-edit"}`}>
                {isCreatingNew ? "新建档案" : "修改已有档案"}
              </span>
              <strong>
                {isCreatingNew
                  ? "创建新的模型档案"
                  : `正在修改：${editingLlmProfile?.label || llmDraft.profile_label || "未命名档案"}`}
              </strong>
              <span className="editor-mode-sub">
                {isCreatingNew
                  ? "保存后会新增一条独立档案，不会覆盖当前已有配置。"
                  : "点击保存将更新该档案参数；若想保留原档案，可点右侧「另存为新档案」。"}
              </span>
            </div>
            <div className="model-editor-mode-actions">
              {!isCreatingNew && (
                <button
                  type="button"
                  className="mini-action"
                  disabled={isLlmSaving}
                  onClick={() => setLlmDraft((prev) => cloneDraftAsNewProfile(prev))}
                >
                  另存为新档案
                </button>
              )}
              <button
                type="button"
                className="mini-action"
                disabled={isLlmSaving}
                onClick={() => setIsModelPanelOpen(false)}
              >
                收起
              </button>
            </div>
          </div>

          {/* 第一步：选择接入通道（卡片化，取代 6 项冗长下拉框） */}
          <div className="model-step-block">
            <div className="model-step-header">
              <span className="model-step-badge">第 1 步</span>
              <strong>选择接入方式</strong>
            </div>

            <div className="provider-channel-grid" role="radiogroup" aria-label="模型接入方式">
              {PROVIDER_CHANNEL_CARDS.map((card) => {
                const isSelected = activeChannelCardId === card.id;
                return (
                  <button
                    key={card.id}
                    type="button"
                    role="radio"
                    aria-checked={isSelected}
                    className={`provider-channel-card ${isSelected ? "is-selected" : ""}`}
                    disabled={isLlmSaving}
                    onClick={() => handleChannelSelect(card)}
                  >
                    <div className="provider-channel-top">
                      <strong>{card.title}</strong>
                      <span className="provider-channel-badge">{card.badge}</span>
                    </div>
                    <p>{card.summary}</p>
                  </button>
                );
              })}
            </div>

            {activeChannelCardId === "other-cli" && (
              <div className="other-cli-subpicker" role="group" aria-label="选择具体命令行工具">
                <span className="other-cli-label">选择工具：</span>
                <div className="api-preset-bar">
                  {OTHER_CLI_OPTIONS.map((option) => (
                    <button
                      key={option.provider}
                      type="button"
                      className={`api-preset-pill ${llmDraft.provider === option.provider ? "active" : ""}`}
                      disabled={isLlmSaving}
                      onClick={() => setLlmDraft((prev) => switchDraftProvider(prev, option.provider))}
                    >
                      {option.label}（{option.command}）
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="provider-guide-banner">
              <strong>{providerGuide.title}</strong>
              <ol className="provider-guide-steps">
                {providerGuide.steps.map((stepText, index) => (
                  <li key={index}>{stepText}</li>
                ))}
              </ol>
            </div>
          </div>

          {/* 第二步：模型预设与核心参数 */}
          <div className="model-step-block">
            <div className="model-step-header">
              <span className="model-step-badge">第 2 步</span>
              <strong>选择模型与参数</strong>
            </div>

            {llmDraft.provider === "openai-compatible" && (
              <div className="form-group api-preset-group">
                <label>常用服务商一键填充</label>
                <div className="api-preset-bar">
                  {DIRECT_API_PRESETS.map((preset) => {
                    const isActivePreset =
                      llmDraft.base_url.trim().replace(/\/+$/, "") ===
                      preset.base_url.replace(/\/+$/, "");
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        className={`api-preset-pill ${isActivePreset ? "active" : ""}`}
                        disabled={isLlmSaving}
                        onClick={() =>
                          setLlmDraft((prev) => applyDirectApiPresetToDraft(prev, preset))
                        }
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {llmDraft.provider === "antigravity-cli" && (
              <div className="form-group api-preset-group">
                <label>Google AI Plan 常用模型预设</label>
                <div className="api-preset-bar">
                  {ANTIGRAVITY_MODEL_PRESETS.map((preset) => {
                    const isActivePreset = llmDraft.model_name.trim() === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        className={`api-preset-pill ${isActivePreset ? "active" : ""}`}
                        disabled={isLlmSaving}
                        onClick={() =>
                          setLlmDraft((prev) =>
                            applyCliModelPresetToDraft(prev, preset, "Google AI Plan"),
                          )
                        }
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {llmDraft.provider === "codex-cli" && (
              <div className="form-group api-preset-group">
                <label>Codex 常用模型预设</label>
                <div className="api-preset-bar">
                  {CODEX_MODEL_PRESETS.map((preset) => {
                    const isActivePreset = llmDraft.model_name.trim() === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        className={`api-preset-pill ${isActivePreset ? "active" : ""}`}
                        disabled={isLlmSaving}
                        onClick={() =>
                          setLlmDraft((prev) => applyCliModelPresetToDraft(prev, preset, "Codex"))
                        }
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="model-settings-grid">
              <div className="form-group">
                <label>档案名称</label>
                <input
                  value={llmDraft.profile_label}
                  onChange={(e) =>
                    setLlmDraft((prev) => ({ ...prev, profile_label: e.target.value }))
                  }
                  placeholder="例如：主力跑团 · Hydrogen"
                  disabled={isLlmSaving}
                />
              </div>

              <div className="form-group">
                <label>模型 ID</label>
                <input
                  value={llmDraft.model_name}
                  onChange={(e) =>
                    setLlmDraft((prev) => ({ ...prev, model_name: e.target.value }))
                  }
                  placeholder={
                    llmDraft.provider === "openai-compatible"
                      ? "deepseek-chat / gpt-5.4 / gemini-2.5-pro"
                      : llmDraft.provider === "codex-cli"
                        ? CODEX_DEFAULT_MODEL
                        : llmDraft.provider === "antigravity-cli"
                          ? ANTIGRAVITY_DEFAULT_MODEL
                          : llmDraft.provider === "opencode-cli"
                            ? "如 openai/gpt-5，留空使用默认"
                            : "留空使用工具默认模型"
                  }
                  disabled={isLlmSaving}
                />
              </div>

              {llmDraft.provider === "openai-compatible" && (
                <>
                  <div className="form-group">
                    <label>接口地址（Base URL）</label>
                    <input
                      value={llmDraft.base_url}
                      onChange={(e) =>
                        setLlmDraft((prev) => ({ ...prev, base_url: e.target.value }))
                      }
                      placeholder="https://api.deepseek.com/v1"
                      disabled={isLlmSaving}
                    />
                  </div>

                  <div className="form-group">
                    <label className="form-label-with-tag">
                      <span>API Key</span>
                      {editingLlmProfile?.api_key_configured && (
                        <span className="saved-key-tag">已保存密钥</span>
                      )}
                    </label>
                    <input
                      type="password"
                      value={llmDraft.api_key}
                      onChange={(e) =>
                        setLlmDraft((prev) => ({ ...prev, api_key: e.target.value }))
                      }
                      placeholder={
                        editingLlmProfile?.api_key_configured
                          ? "留空则继续使用已保存密钥"
                          : isLocalBaseUrl(llmDraft.base_url)
                            ? "本机 Ollama / vLLM 可留空"
                            : "粘贴对应的 API Key"
                      }
                      autoComplete="new-password"
                      disabled={isLlmSaving}
                    />
                  </div>
                </>
              )}
            </div>

            {effortChoices.length > 0 && (
              <div className="form-group reasoning-effort-group">
                <label>思考档位（推理深度 vs 响应速度）</label>
                <div className="reasoning-effort-grid" role="radiogroup" aria-label="思考档位">
                  {effortChoices.map((choice) => {
                    const isSelected = llmDraft.reasoning_effort === choice.code;
                    return (
                      <button
                        key={choice.code}
                        type="button"
                        role="radio"
                        aria-checked={isSelected}
                        className={`reasoning-effort-card ${isSelected ? "is-selected" : ""}`}
                        disabled={isLlmSaving}
                        onClick={() =>
                          setLlmDraft((prev) => ({ ...prev, reasoning_effort: choice.code }))
                        }
                      >
                        <div className="reasoning-effort-head">
                          <strong>{choice.title}</strong>
                          <code>{choice.code}</code>
                        </div>
                        <small>{choice.hint}</small>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {llmDraft.provider !== "openai-compatible" && (
              <details
                className="model-advanced-details"
                open={hasCustomCliSettings(llmDraft) || undefined}
              >
                <summary>高级运行参数（命令路径与超时，一般保持默认即可）</summary>
                <div className="model-settings-grid model-advanced-grid">
                  <div className="form-group">
                    <label>CLI 命令或路径</label>
                    <input
                      value={llmDraft.cli_command}
                      onChange={(e) =>
                        setLlmDraft((prev) => ({ ...prev, cli_command: e.target.value }))
                      }
                      placeholder={DEFAULT_CLI_COMMANDS[llmDraft.provider] || "agy"}
                      disabled={isLlmSaving}
                    />
                  </div>
                  <div className="form-group">
                    <label>单轮超时上限（秒）</label>
                    <input
                      type="number"
                      min="10"
                      max="1800"
                      value={llmDraft.cli_timeout_s}
                      onChange={(e) =>
                        setLlmDraft((prev) => ({ ...prev, cli_timeout_s: e.target.value }))
                      }
                      disabled={isLlmSaving}
                    />
                  </div>
                </div>
              </details>
            )}
          </div>

          <div className="model-settings-footer">
            <p className="info-text" role="status">
              {llmStatusMessage ||
                llmHealthMessage ||
                (isCreatingNew
                  ? "填写完毕后点击「保存并启用」，即可切换到新模型档案。"
                  : "修改完成后点击「保存并启用」立即生效，也可点击「仅保存」留作备用档案。")}
            </p>
            <div className="model-footer-actions">
              {llmProfiles.length >= 1 && (
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={isLlmSaving}
                  onClick={(e) => onSaveConfig(e, { activate: false })}
                >
                  仅保存
                </button>
              )}
              <button type="submit" className="btn-primary" disabled={isLlmSaving}>
                {isLlmSaving ? "保存中..." : "保存并启用"}
              </button>
            </div>
          </div>
        </form>
      </div>
    </section>
  );
}
