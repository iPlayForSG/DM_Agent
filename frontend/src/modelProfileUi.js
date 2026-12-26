import {
  ANTIGRAVITY_DEFAULT_MODEL,
  ANTIGRAVITY_DEFAULT_REASONING_EFFORT,
  ANTIGRAVITY_MODEL_PRESETS,
  ANTIGRAVITY_REASONING_EFFORTS,
  CODEX_DEFAULT_MODEL,
  CODEX_DEFAULT_REASONING_EFFORT,
  CODEX_REASONING_EFFORTS,
  DEFAULT_CLI_COMMANDS,
  DIRECT_API_PRESETS,
} from "./dndLabels.js";

export const OTHER_CLI_PROVIDERS = ["claude-code", "gemini-cli", "opencode-cli"];

export const PROVIDER_SHORT_LABELS = {
  "antigravity-cli": "Google AI Plan",
  "codex-cli": "Codex 订阅",
  "openai-compatible": "API 直连",
  "claude-code": "Claude Code",
  "gemini-cli": "Gemini CLI",
  "opencode-cli": "OpenCode",
};

export const PROVIDER_CHANNEL_CARDS = [
  {
    id: "antigravity-cli",
    provider: "antigravity-cli",
    title: "Google AI Plan",
    badge: "免密钥 · 本机 agy",
    summary: "直接复用本机 Antigravity 登录额度，可用 Gemini 4 系列与 Claude。",
  },
  {
    id: "codex-cli",
    provider: "codex-cli",
    title: "Codex 订阅",
    badge: "免密钥 · 本机 codex",
    summary: "直接复用本机 OpenAI Codex 登录额度，默认搭配 GPT-5.6 Terra。",
  },
  {
    id: "openai-compatible",
    provider: "openai-compatible",
    title: "API Key / 本地模型",
    badge: "OpenAI 兼容接口",
    summary: "接入 DeepSeek、OpenAI、Gemini API、硅基流动，或连接本机 Ollama。",
  },
  {
    id: "other-cli",
    provider: "claude-code",
    title: "其他本机 CLI",
    badge: "Claude / Gemini / OpenCode",
    summary: "调用本机已登录的其他命令行工具进行主持，无需额外填写密钥。",
  },
];

export const OTHER_CLI_OPTIONS = [
  { provider: "claude-code", label: "Claude Code", command: "claude" },
  { provider: "gemini-cli", label: "Gemini CLI", command: "gemini" },
  { provider: "opencode-cli", label: "OpenCode", command: "opencode" },
];

export const CODEX_MODEL_PRESETS = [
  { id: "gpt-5.6-terra", label: "GPT-5.6 Terra（旗舰主力）", effort: "high" },
  { id: "gpt-5.4", label: "GPT-5.4（均衡快速）", effort: "medium" },
];

export const REASONING_EFFORT_OPTIONS = {
  low: {
    title: "轻快",
    code: "low",
    hint: "响应最快，适合日常闲聊",
  },
  medium: {
    title: "均衡",
    code: "medium",
    hint: "兼顾速度与规则准确度",
  },
  high: {
    title: "深度",
    code: "high",
    hint: "推荐复杂检定与战斗裁定",
  },
  xhigh: {
    title: "极限",
    code: "xhigh",
    hint: "多步深推演，耗时较长",
  },
  max: {
    title: "Max",
    code: "max",
    hint: "Codex 高阶深度推演",
  },
  ultra: {
    title: "Ultra",
    code: "ultra",
    hint: "Codex 最高推理预算",
  },
};

const AUTO_GENERATED_LABELS = new Set([
  "",
  "Google AI Plan · Gemini 4 Neon",
  "Codex · GPT-5.6 Terra",
  "Claude Code 本机订阅",
  "Gemini CLI 本机订阅",
  "OpenCode 本机代理",
  ...DIRECT_API_PRESETS.map((preset) => preset.label),
  ...ANTIGRAVITY_MODEL_PRESETS.map((preset) => `Antigravity · ${preset.label}`),
  ...ANTIGRAVITY_MODEL_PRESETS.map((preset) => `Google AI Plan · ${preset.label}`),
  ...CODEX_MODEL_PRESETS.map((preset) => `Codex · ${preset.label}`),
]);

export function isLocalBaseUrl(url = "") {
  return /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:\/|$)/i.test(String(url || "").trim());
}

export function extractEndpointHost(url = "") {
  const clean = String(url || "").trim();
  if (!clean) return "";
  try {
    const parsed = new URL(clean);
    return parsed.host || "";
  } catch {
    return clean.replace(/^https?:\/\//i, "").split("/")[0] || "";
  }
}

export function resolveChannelCardId(provider = "") {
  return OTHER_CLI_PROVIDERS.includes(provider) ? "other-cli" : provider || "openai-compatible";
}

export function getProviderGuide(provider = "openai-compatible") {
  switch (provider) {
    case "antigravity-cli":
      return {
        title: "Google AI Plan 本机免密接入",
        steps: [
          "确认本机已安装并登录 Antigravity（在终端输入 agy 能正常运行即可）。",
          "在下方点选所需模型与思考档位，无需填写 API Key，保存后即可开团。",
        ],
      };
    case "codex-cli":
      return {
        title: "OpenAI Codex 订阅免密接入",
        steps: [
          "确认本机已安装 Codex CLI，并已在终端执行 codex login 完成登录。",
          "选择模型与思考档位后直接保存，无需填写 API Key。",
        ],
      };
    case "claude-code":
    case "gemini-cli":
    case "opencode-cli": {
      const cmd = DEFAULT_CLI_COMMANDS[provider] || provider;
      const name = PROVIDER_SHORT_LABELS[provider] || "本机 CLI";
      return {
        title: `${name} 本机登录接入`,
        steps: [
          `先在本机终端安装 ${cmd} 并完成账号登录验证。`,
          "模型 ID 可留空以使用工具默认模型，直接点击「保存并启用」即可。",
        ],
      };
    }
    case "openai-compatible":
    default:
      return {
        title: "OpenAI 兼容 API / 本地模型直连",
        steps: [
          "点选下方常用服务商可自动填入接口地址与推荐模型，也可手动填写自定义地址。",
          "填入对应的 API Key 后保存；若连接本机 Ollama / vLLM，密钥可留空。",
        ],
      };
  }
}

export function formatProfileSummaryParts(profile = {}) {
  const provider = profile.provider || "openai-compatible";
  const parts = [];

  if (provider === "openai-compatible" && isLocalBaseUrl(profile.raw_base_url || profile.base_url)) {
    parts.push("本地接口");
  } else {
    parts.push(PROVIDER_SHORT_LABELS[provider] || provider);
  }

  if (profile.model_name) {
    parts.push(profile.model_name);
  } else if (provider !== "openai-compatible") {
    parts.push("默认模型");
  }

  if (
    (provider === "antigravity-cli" || provider === "codex-cli") &&
    profile.reasoning_effort
  ) {
    const effortMeta = REASONING_EFFORT_OPTIONS[profile.reasoning_effort];
    parts.push(effortMeta ? `${effortMeta.title} (${profile.reasoning_effort})` : profile.reasoning_effort);
  }

  if (provider === "openai-compatible") {
    const host = extractEndpointHost(profile.raw_base_url || profile.base_url);
    if (host) parts.push(host);
  }

  return parts;
}

export function defaultLabelForProvider(provider = "antigravity-cli") {
  if (provider === "antigravity-cli") return "Google AI Plan · Gemini 4 Neon（旗舰推理）";
  if (provider === "codex-cli") return "Codex · GPT-5.6 Terra（旗舰主力）";
  if (provider === "claude-code") return "Claude Code 本机订阅";
  if (provider === "gemini-cli") return "Gemini CLI 本机订阅";
  if (provider === "opencode-cli") return "OpenCode 本机代理";
  return "";
}

export function draftFromProfile(profile = {}) {
  const provider = profile.provider || "openai-compatible";
  return {
    profile_id: profile.profile_id || "",
    profile_label: profile.label || "",
    provider,
    model_name:
      profile.model_name ||
      (provider === "codex-cli"
        ? CODEX_DEFAULT_MODEL
        : provider === "antigravity-cli"
          ? ANTIGRAVITY_DEFAULT_MODEL
          : ""),
    reasoning_effort:
      profile.reasoning_effort ||
      (provider === "codex-cli"
        ? CODEX_DEFAULT_REASONING_EFFORT
        : provider === "antigravity-cli"
          ? ANTIGRAVITY_DEFAULT_REASONING_EFFORT
          : ""),
    base_url: profile.raw_base_url || profile.base_url || "",
    api_key: "",
    cli_command: profile.cli_command || DEFAULT_CLI_COMMANDS[provider] || "",
    cli_timeout_s: profile.cli_timeout_s || 300,
  };
}

export function buildNewProfileDraft(preferredProvider = "antigravity-cli") {
  const provider = PROVIDER_SHORT_LABELS[preferredProvider] ? preferredProvider : "antigravity-cli";
  if (provider === "openai-compatible") {
    const deepseek = DIRECT_API_PRESETS[0];
    return {
      profile_id: "",
      profile_label: deepseek?.label || "",
      provider: "openai-compatible",
      model_name: deepseek?.model_name || "",
      reasoning_effort: "",
      base_url: deepseek?.base_url || "",
      api_key: "",
      cli_command: "",
      cli_timeout_s: 300,
    };
  }
  return {
    profile_id: "",
    profile_label: defaultLabelForProvider(provider),
    provider,
    model_name:
      provider === "codex-cli"
        ? CODEX_DEFAULT_MODEL
        : provider === "antigravity-cli"
          ? ANTIGRAVITY_DEFAULT_MODEL
          : "",
    reasoning_effort:
      provider === "codex-cli"
        ? CODEX_DEFAULT_REASONING_EFFORT
        : provider === "antigravity-cli"
          ? ANTIGRAVITY_DEFAULT_REASONING_EFFORT
          : "",
    base_url: "",
    api_key: "",
    cli_command: DEFAULT_CLI_COMMANDS[provider] || "",
    cli_timeout_s: 300,
  };
}

export function switchDraftProvider(prevDraft = {}, nextProvider = "openai-compatible") {
  const currentLabel = String(prevDraft.profile_label || "").trim();
  const isEditingExisting = Boolean(prevDraft.profile_id);
  const shouldReplaceLabel = !isEditingExisting && AUTO_GENERATED_LABELS.has(currentLabel);

  let nextLabel = prevDraft.profile_label || "";
  let nextBaseUrl = prevDraft.base_url || "";
  let nextModelName = "";

  if (nextProvider === "openai-compatible") {
    const defaultPreset = DIRECT_API_PRESETS[0];
    nextBaseUrl = prevDraft.base_url || defaultPreset?.base_url || "";
    nextModelName =
      prevDraft.provider === "openai-compatible"
        ? prevDraft.model_name || ""
        : defaultPreset?.model_name || "";
    if (shouldReplaceLabel) {
      nextLabel = defaultPreset?.label || "";
    }
  } else {
    if (nextProvider === "codex-cli") nextModelName = CODEX_DEFAULT_MODEL;
    else if (nextProvider === "antigravity-cli") nextModelName = ANTIGRAVITY_DEFAULT_MODEL;
    if (shouldReplaceLabel) {
      nextLabel = defaultLabelForProvider(nextProvider);
    }
  }

  return {
    ...prevDraft,
    provider: nextProvider,
    profile_label: nextLabel,
    model_name: nextModelName,
    reasoning_effort:
      nextProvider === "codex-cli"
        ? CODEX_DEFAULT_REASONING_EFFORT
        : nextProvider === "antigravity-cli"
          ? ANTIGRAVITY_DEFAULT_REASONING_EFFORT
          : "",
    base_url: nextProvider === "openai-compatible" ? nextBaseUrl : "",
    cli_command: DEFAULT_CLI_COMMANDS[nextProvider] || "",
  };
}

export function applyDirectApiPresetToDraft(prevDraft = {}, preset) {
  if (!preset) return prevDraft;
  const currentLabel = String(prevDraft.profile_label || "").trim();
  const canAutoRename = !prevDraft.profile_id && AUTO_GENERATED_LABELS.has(currentLabel);
  return {
    ...prevDraft,
    provider: "openai-compatible",
    profile_label: canAutoRename || !currentLabel ? preset.label : prevDraft.profile_label,
    base_url: preset.base_url,
    model_name: preset.model_name,
    api_key: preset.requires_key ? prevDraft.api_key : "",
  };
}

export function applyCliModelPresetToDraft(prevDraft = {}, preset, prefix = "Google AI Plan") {
  if (!preset) return prevDraft;
  const currentLabel = String(prevDraft.profile_label || "").trim();
  const canAutoRename = !prevDraft.profile_id && AUTO_GENERATED_LABELS.has(currentLabel);
  const generatedLabel = `${prefix} · ${preset.label}`;
  return {
    ...prevDraft,
    profile_label: canAutoRename || !currentLabel ? generatedLabel : prevDraft.profile_label,
    model_name: preset.id,
    reasoning_effort: preset.effort || prevDraft.reasoning_effort || "high",
  };
}

export function cloneDraftAsNewProfile(prevDraft = {}) {
  const baseLabel = String(prevDraft.profile_label || "").trim();
  const nextLabel = baseLabel
    ? baseLabel.endsWith("（新）")
      ? baseLabel
      : `${baseLabel}（新）`
    : defaultLabelForProvider(prevDraft.provider);
  return {
    ...prevDraft,
    profile_id: "",
    profile_label: nextLabel,
  };
}

export function getReasoningEffortChoices(provider = "", currentEffort = "") {
  if (provider === "antigravity-cli") {
    return ANTIGRAVITY_REASONING_EFFORTS.map((code) => REASONING_EFFORT_OPTIONS[code]).filter(Boolean);
  }
  if (provider === "codex-cli") {
    const baseCodes = ["low", "medium", "high", "xhigh"];
    const extraCodes = CODEX_REASONING_EFFORTS.filter(
      (code) => !baseCodes.includes(code) && (code === currentEffort || code === "max" || code === "ultra"),
    );
    return [...baseCodes, ...extraCodes].map((code) => REASONING_EFFORT_OPTIONS[code]).filter(Boolean);
  }
  return [];
}

export function hasCustomCliSettings(draft = {}) {
  const provider = draft.provider || "";
  if (!provider || provider === "openai-compatible") return false;
  const defaultCmd = DEFAULT_CLI_COMMANDS[provider] || "";
  const currentCmd = String(draft.cli_command || "").trim();
  const timeout = Number(draft.cli_timeout_s || 300);
  return Boolean((currentCmd && currentCmd !== defaultCmd) || timeout !== 300);
}
