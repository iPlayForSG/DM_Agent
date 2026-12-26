import assert from "node:assert/strict";
import test from "node:test";
import {
  applyCliModelPresetToDraft,
  applyDirectApiPresetToDraft,
  buildNewProfileDraft,
  cloneDraftAsNewProfile,
  draftFromProfile,
  extractEndpointHost,
  formatProfileSummaryParts,
  getProviderGuide,
  getReasoningEffortChoices,
  hasCustomCliSettings,
  resolveChannelCardId,
  switchDraftProvider,
} from "./modelProfileUi.js";

test("formatProfileSummaryParts produces concise readable tags for CLI and API profiles", () => {
  assert.deepEqual(
    formatProfileSummaryParts({
      provider: "antigravity-cli",
      model_name: "gemini-4-hydrogen",
      reasoning_effort: "high",
    }),
    ["Google AI Plan", "gemini-4-hydrogen", "深度 (high)"],
  );

  assert.deepEqual(
    formatProfileSummaryParts({
      provider: "openai-compatible",
      model_name: "gpt-5.5",
      raw_base_url: "http://1.14.180.235:8088/v1",
    }),
    ["API 直连", "gpt-5.5", "1.14.180.235:8088"],
  );

  assert.deepEqual(
    formatProfileSummaryParts({
      provider: "openai-compatible",
      model_name: "qwen2.5:32b",
      raw_base_url: "http://127.0.0.1:11434/v1",
    }),
    ["本地接口", "qwen2.5:32b", "127.0.0.1:11434"],
  );
});

test("buildNewProfileDraft and switchDraftProvider keep new profile_id empty and auto-fill clean defaults", () => {
  const agyDraft = buildNewProfileDraft("antigravity-cli");
  assert.equal(agyDraft.profile_id, "");
  assert.equal(agyDraft.provider, "antigravity-cli");
  assert.equal(agyDraft.model_name, "gemini-4-neon");
  assert.equal(agyDraft.reasoning_effort, "high");
  assert.equal(agyDraft.cli_command, "agy");

  const apiDraft = switchDraftProvider(agyDraft, "openai-compatible");
  assert.equal(apiDraft.profile_id, "");
  assert.equal(apiDraft.provider, "openai-compatible");
  assert.equal(apiDraft.base_url, "https://api.deepseek.com/v1");
  assert.equal(apiDraft.model_name, "deepseek-chat");
  assert.equal(apiDraft.reasoning_effort, "");
});

test("editing an existing profile preserves custom profile_label across provider/preset clicks unless cloned", () => {
  const existing = draftFromProfile({
    profile_id: "llm-my-custom-id",
    label: "主力跑团档案",
    provider: "antigravity-cli",
    model_name: "gemini-4-neon",
    reasoning_effort: "high",
    cli_command: "agy",
    cli_timeout_s: 300,
  });

  const afterPreset = applyCliModelPresetToDraft(existing, {
    id: "gemini-4-hydrogen",
    label: "Gemini 4 Hydrogen（高速响应）",
    effort: "medium",
  });
  assert.equal(afterPreset.profile_id, "llm-my-custom-id");
  assert.equal(afterPreset.profile_label, "主力跑团档案");
  assert.equal(afterPreset.model_name, "gemini-4-hydrogen");

  const cloned = cloneDraftAsNewProfile(afterPreset);
  assert.equal(cloned.profile_id, "");
  assert.equal(cloned.profile_label, "主力跑团档案（新）");

  const apiPresetApplied = applyDirectApiPresetToDraft(buildNewProfileDraft("openai-compatible"), {
    id: "ollama",
    label: "本地 Ollama / vLLM",
    base_url: "http://127.0.0.1:11434/v1",
    model_name: "qwen2.5:32b",
    requires_key: false,
  });
  assert.equal(apiPresetApplied.profile_label, "本地 Ollama / vLLM");
  assert.equal(extractEndpointHost(apiPresetApplied.base_url), "127.0.0.1:11434");
});

test("provider guide, channel cards, effort choices and custom CLI detection cover all providers", () => {
  assert.equal(resolveChannelCardId("claude-code"), "other-cli");
  assert.equal(resolveChannelCardId("antigravity-cli"), "antigravity-cli");
  assert.equal(getProviderGuide("antigravity-cli").steps.length, 2);
  assert.equal(getReasoningEffortChoices("antigravity-cli").length, 4);
  assert.equal(getReasoningEffortChoices("openai-compatible").length, 0);
  assert.equal(hasCustomCliSettings({ provider: "antigravity-cli", cli_command: "agy", cli_timeout_s: 300 }), false);
  assert.equal(
    hasCustomCliSettings({ provider: "antigravity-cli", cli_command: "D:/bin/agy.cmd", cli_timeout_s: 300 }),
    true,
  );
});
