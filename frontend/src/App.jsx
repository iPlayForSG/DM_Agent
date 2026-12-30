import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_VISIBLE_CHAT_ROUNDS,
  LOAD_MORE_CHAT_ROUNDS_STEP,
  computeChatRoundWindow,
} from "./chatPagination";
import DescriptionTooltip from "./DescriptionTooltip";
import LevelBuildChoices from "./LevelBuildChoices";
import CharacterSheetDetail, { SpellNames } from "./components/CharacterSheetDetail";
import LevelUpModal from "./components/LevelUpModal";
import TokenUsageMeter, { TurnTokenBadge } from "./components/TokenUsageMeter";
import {
  IconAdventurer,
  IconCompass,
  IconD20,
  IconEngine,
  IconQuill,
  IconSpark,
  IconSwords,
  IconTome,
} from "./components/Icons";
import MarkdownBlock from "./components/MarkdownBlock";
import {
  CampaignChroniclePanel,
  CharacterStatusCard,
  CombatantPanel,
  CompanionPanel,
  DmThinkingPanel,
  EvidencePanel,
  KnownWorldPanel,
  RollLedger,
  SceneActorPanel,
  TimelinePanel,
} from "./components/SessionPanels";
import EquipmentShopWorkbench, { ChoiceButton, SpellChoiceButton } from "./components/ShopCarousel";
import ModelSettingsPanel from "./components/ModelSettingsPanel";
import {
  computeSkillModifier,
  getAbilityTooltip,
  getBackgroundTooltip,
  getClassTooltip,
  getOriginFeatTooltip,
  getSkillTooltip,
  getSpeciesTooltip,
  getSpeciesTraitTooltip,
  getSpellTooltipProps,
  getTermTooltip,
} from "./dndGlossary";
import {
  ABILITY_METHOD_LABELS,
  ADVENTURE_SCALE_FILTERS,
  AI_GENERATED_ADVENTURE_ID,
  CUSTOM_OPENING_ADVENTURE_ID,
  ANTIGRAVITY_DEFAULT_MODEL,
  ANTIGRAVITY_DEFAULT_REASONING_EFFORT,
  ATTACK_RESOLUTION_OPTIONS,
  CLASS_RECOMMENDED_STAT_ORDER,
  CODEX_DEFAULT_MODEL,
  CODEX_DEFAULT_REASONING_EFFORT,
  CREATOR_STEPS,
  DEFAULT_CLI_COMMANDS,
  DEFAULT_STATS,
  EMPTY_ACTIONS,
  EMPTY_CHAR,
  EMPTY_ENCOUNTER_DRAFT,
  EMPTY_LLM_DRAFT,
  EMPTY_MON,
  EMPTY_PENDING_ITEM,
  POINT_BUY_COSTS,
  SHOW_DM_CONTROLS_IN_PLAYER_SESSION,
  SHOW_DM_ENCOUNTER_TEMPLATE_TOOLS,
  SHOW_WORKFLOW_TRACE_IN_PLAYER_SESSION,
  STATS,
  compactWorkflowMetadata,
  entriesToText,
  formatAbilityModifier,
  formatActorLabel,
  formatAttackSource,
  formatEquipmentLine,
  formatGoldLine,
  formatLlmHealthMessage,
  formatMonsterPreviewLine,
  formatMonsterSummary,
  formatResourceRecovery,
  formatSigned,
  formatSpellSlotLine,
  getSpellLevel,
  localizeAlignment,
  localizeBackgroundName,
  localizeClassName,
  localizeClassResource,
  localizeCreatureType,
  localizeEquipmentType,
  localizeName,
  localizeOriginFeat,
  localizeScene,
  localizeSide,
  localizeSize,
  localizeSkill,
  localizeSpeciesName,
  localizeSubclassName,
  localizeSpellcastingMode,
  localizeStat,
  mapMessages,
  parseEntries,
  recommendedStatsForClass,
  resolveStarterPreviewItems,
  workflowNodeLabel,
  workflowStatusLabel,
} from "./dndLabels";
import { isPlayerVisibleTimelineEvent } from "./narrativeRollUi";
import {
  createEmptyDmThinking,
  interruptedThinking,
  prepareDmRetryUiRollback,
  preparePlayerRewriteUiRollback,
} from "./retryUi";
import {
  buildThinkingFromInFlightTurn,
  didSubmittedMessageCommit,
  projectMessagesWithInFlightTurn,
} from "./inFlightTurnUi";
import { mergeRollRecords } from "./rollUi";
import { buildNewProfileDraft, draftFromProfile } from "./modelProfileUi";
import {
  addEncounterEnemy,
  advanceTurn,
  attackAction,
  castSpellAction,
  createGame,
  deleteCharacter,
  deleteCharacters,
  deleteGame,
  deleteGameMessage,
  deleteGames,
  deleteModelConfig,
  endEncounter,
  generateAbilityScores,
  loadActionOptions,
  loadCharacter,
  loadCharacterBuilder,
  loadCharacterCreationOptions,
  loadGame,
  loadLobby,
  loadModelConfig,
  loadModelHealth,
  loadMonsterTemplate,
  compactGameContext,
  removeEncounterCombatant,
  retryGameMessage,
  rewriteGameMessage,
  rollEncounterInitiative,
  saveCharacter,
  saveMonsterTemplate,
  savingThrowAction,
  selectAdventure,
  selectModelConfig,
  setEncounterInitiative,
  skillCheckAction,
  spawnEncounterTemplate,
  startEncounter,
  streamTurn,
  toggleGameCharacterEquip,
  toggleStandaloneCharacterEquip,
  updateCharacterPersona,
  updateCombatControl,
  updateModelConfig,
  updateReplyLength,
  useItemAction as itemActionRequest,
} from "./api";
import "./index.css";

function buildAttackDraftFromActors(actors, attackerRef, attackName, currentAttack) {
  if (!attackerRef) {
    return { ...EMPTY_ACTIONS.attack, target_ref: currentAttack.target_ref };
  }

  const actor = (actors || []).find((entry) => entry.ref === attackerRef);
  const attacks = actor?.attacks || [];
  const selectedAttack = attacks.find((entry) => entry.name === attackName) || attacks[0];

  return {
    ...currentAttack,
    attacker_ref: attackerRef,
    attack_name: selectedAttack?.name || "",
    attack_bonus: selectedAttack?.attack_bonus ?? 0,
    damage_expression: selectedAttack?.damage_expression || EMPTY_ACTIONS.attack.damage_expression,
    damage_type: selectedAttack?.damage_type || "",
  };
}

export default function App() {
  const [view, setView] = useState("home");
  const [sideTab, setSideTab] = useState("party");
  const [isModelPanelOpen, setIsModelPanelOpen] = useState(false);
  const [games, setGames] = useState([]);
  const [characters, setCharacters] = useState([]);
  const [monsters, setMonsters] = useState([]);
  const [builder, setBuilder] = useState({
    ability_generation: {},
    species: [],
    backgrounds: [],
    origin_feats: [],
    magic_initiate_options: {},
    classes: [],
    equipment_shop_items: [],
  });
  const [spellList, setSpellList] = useState([]);
  const [charDraft, setCharDraft] = useState({ ...EMPTY_CHAR });
  const [monsterDraft, setMonsterDraft] = useState({ ...EMPTY_MON });
  const [encounterDraft, setEncounterDraft] = useState({ ...EMPTY_ENCOUNTER_DRAFT });
  const [encounterMonsterPreview, setEncounterMonsterPreview] = useState(null);
  const [initiativeDrafts, setInitiativeDrafts] = useState({});
  const [selectedGameChars, setSelectedGameChars] = useState([]);
  const [newGameId, setNewGameId] = useState("");
  const [activeGameId, setActiveGameId] = useState(null);
  const [gameState, setGameState] = useState(null);
  const [actionOptions, setActionOptions] = useState({ actors: [] });
  const [actionDraft, setActionDraft] = useState({ ...EMPTY_ACTIONS });
  const [messages, setMessages] = useState([]);
  const [levelProfile, setLevelProfile] = useState(null);
  const [levelProfileError, setLevelProfileError] = useState("");
  const [levelProfileLoading, setLevelProfileLoading] = useState(false);
  const [workflowEvents, setWorkflowEvents] = useState([]);
  const [dmThinking, setDmThinking] = useState(createEmptyDmThinking);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState("");
  const [replyLengthDraft, setReplyLengthDraft] = useState({ min_chars: "", max_chars: "" });
  const [isReplyLengthSaving, setIsReplyLengthSaving] = useState(false);
  const [replyLengthMessage, setReplyLengthMessage] = useState("");
  const [llmConfig, setLlmConfig] = useState(null);
  const [llmHealth, setLlmHealth] = useState(null);
  const [llmDraft, setLlmDraft] = useState({ ...EMPTY_LLM_DRAFT });
  const [isLlmSaving, setIsLlmSaving] = useState(false);
  const [llmStatusMessage, setLlmStatusMessage] = useState("");
  const [pendingAdventureId, setPendingAdventureId] = useState(null);
  const [adventureScaleFilter, setAdventureScaleFilter] = useState("all");
  const [isBuilderLoading, setIsBuilderLoading] = useState(false);
  const [isAbilityGenerating, setIsAbilityGenerating] = useState(false);
  const [isLobbyLoading, setIsLobbyLoading] = useState(true);
  const [creatorStep, setCreatorStep] = useState(0);
  const [selectedCharacter, setSelectedCharacter] = useState(null);
  const [isCharacterLoading, setIsCharacterLoading] = useState(false);
  const [isPersonaSaving, setIsPersonaSaving] = useState(false);
  const [isEquipSaving, setIsEquipSaving] = useState(false);
  const [adventureOpeningDrafts, setAdventureOpeningDrafts] = useState({});
  const [rewriteTarget, setRewriteTarget] = useState(null);
  const [retryingMessageIndex, setRetryingMessageIndex] = useState(null);
  const [deleteRequest, setDeleteRequest] = useState(null);
  const [levelUpCharacterId, setLevelUpCharacterId] = useState("");
  const [levelUpNotice, setLevelUpNotice] = useState(null);
  const [gameDeleteMode, setGameDeleteMode] = useState(false);
  const [selectedGameDeleteIds, setSelectedGameDeleteIds] = useState([]);
  const [characterDeleteMode, setCharacterDeleteMode] = useState(false);
  const [selectedCharacterDeleteIds, setSelectedCharacterDeleteIds] = useState([]);
  const [isControlSaving, setIsControlSaving] = useState(false);
  const [isCompactingContext, setIsCompactingContext] = useState(false);
  const [compactNotice, setCompactNotice] = useState("");
  const [visibleChatRounds, setVisibleChatRounds] = useState(DEFAULT_VISIBLE_CHAT_ROUNDS);

  const messagesEndRef = useRef(null);
  const chatWindowRef = useRef(null);
  const chatPrependScrollRef = useRef(null);
  const chatInputRef = useRef(null);
  const activeGameIdRef = useRef(null);
  const currentStateVersionRef = useRef("");
  const activeStreamAbortRef = useRef(null);
  const localTurnMutationRef = useRef(null);
  const activeInFlightWatchGameRef = useRef(null);
  const lastFocusCheckAtRef = useRef(0);
  const prevMessageCountRef = useRef(0);
  const inFlightPollTokenRef = useRef(0);
  const latestTurnNumberRef = useRef(0);
  const gameLifecycleRef = useRef(0);
  const gameSyncRequestRef = useRef(0);
  const optimisticMessageIdRef = useRef(0);

  const applyBuilderCatalog = useCallback((rules) => {
    setBuilder({
      ability_generation: rules.ability_generation || {},
      species: rules.species || [],
      backgrounds: rules.backgrounds || [],
      origin_feats: rules.origin_feats || [],
      magic_initiate_options: rules.magic_initiate_options || {},
      classes: rules.classes || [],
      equipment_shop_items: rules.equipment_shop_items || [],
    });
  }, []);

  const applyLlmConfig = useCallback((payload) => {
    const nextConfig = payload || {};
    const nextProfiles = nextConfig.profiles || [];
    const activeProfile =
      nextProfiles.find((profile) => profile.profile_id === nextConfig.active_profile_id) || nextProfiles[0] || {};
    const provider = activeProfile.provider || nextConfig.provider || "codex-cli";
    setLlmConfig(nextConfig);
    setLlmDraft({
      profile_id: activeProfile.profile_id || "",
      profile_label: activeProfile.label || "",
      provider,
      model_name:
        activeProfile.model_name ||
        nextConfig.model_name ||
        (provider === "codex-cli"
          ? CODEX_DEFAULT_MODEL
          : provider === "antigravity-cli"
            ? ANTIGRAVITY_DEFAULT_MODEL
            : ""),
      reasoning_effort:
        activeProfile.reasoning_effort ||
        nextConfig.reasoning_effort ||
        (provider === "codex-cli"
          ? CODEX_DEFAULT_REASONING_EFFORT
          : provider === "antigravity-cli"
            ? ANTIGRAVITY_DEFAULT_REASONING_EFFORT
            : ""),
      base_url: activeProfile.raw_base_url || nextConfig.raw_base_url || nextConfig.base_url || "",
      api_key: "",
      cli_command:
        activeProfile.cli_command ||
        nextConfig.cli_command ||
        DEFAULT_CLI_COMMANDS[provider] ||
        "",
      cli_timeout_s: activeProfile.cli_timeout_s || nextConfig.cli_timeout_s || 300,
    });
  }, []);

  const refreshLobby = useCallback(async () => {
    setIsBuilderLoading(true);
    setError("");
    const [lobbyResult, rulesResult, llmResult, llmHealthResult] = await Promise.allSettled([
      loadLobby(),
      loadCharacterBuilder(),
      loadModelConfig(),
      loadModelHealth(),
    ]);
    let nextError = "";

    if (lobbyResult.status === "fulfilled") {
      setGames(lobbyResult.value.games || []);
      setCharacters(lobbyResult.value.characters || []);
      setMonsters(lobbyResult.value.monsters || []);
    } else {
      nextError = lobbyResult.reason?.message || "加载大厅失败。";
    }

    if (rulesResult.status === "fulfilled") {
      applyBuilderCatalog(rulesResult.value);
    } else if (!nextError) {
      nextError = rulesResult.reason?.message || "加载角色构筑规则失败。";
    }

    if (llmResult.status === "fulfilled") {
      applyLlmConfig(llmResult.value);
    } else if (!nextError) {
      nextError = llmResult.reason?.message || "加载模型配置失败。";
    }

    if (llmHealthResult.status === "fulfilled") {
      setLlmHealth(llmHealthResult.value);
    } else {
      setLlmHealth({ ready: false, reason: "health_check_failed" });
    }

    setIsBuilderLoading(false);
    setIsLobbyLoading(false);
    if (nextError) setError(nextError);
  }, [applyBuilderCatalog, applyLlmConfig]);

  useEffect(() => {
    void refreshLobby();
  }, [refreshLobby]);

  useEffect(() => {
    setVisibleChatRounds(DEFAULT_VISIBLE_CHAT_ROUNDS);
    setLiveCompactionMarker(null);
    chatPrependScrollRef.current = null;
  }, [activeGameId]);

  useEffect(() => {
    const messageCountChanged = messages.length !== prevMessageCountRef.current;
    prevMessageCountRef.current = messages.length;
    const container = chatWindowRef.current;
    if (container && isLoading && !messageCountChanged) {
      const distanceFromBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
      if (distanceFromBottom > 140) return;
    }
    messagesEndRef.current?.scrollIntoView({ behavior: isLoading ? "auto" : "smooth" });
  }, [messages, isLoading, dmThinking.output]);

  useEffect(() => {
    if (!SHOW_DM_CONTROLS_IN_PLAYER_SESSION) return;
    const nextDrafts = {};
    for (const combatant of gameState?.encounter?.initiative_order
      ?.map((id) => gameState?.encounter?.combatants?.[id])
      .filter(Boolean) || []) {
      nextDrafts[combatant.combatant_id] = combatant.initiative ?? "";
    }
    setInitiativeDrafts(nextDrafts);
  }, [gameState?.encounter]);

  const baseClassDef = builder.classes.find((c) => c.name === charDraft.class_name);
  const levelRequest = JSON.stringify({
    class_name: charDraft.class_name,
    species: charDraft.species || "Human",
    origin_feat: charDraft.origin_feat || "",
    species_choices: charDraft.species_choices || {},
    feat_choices: charDraft.feat_choices || {},
    level: Number(charDraft.level || 1),
    subclass_id: charDraft.subclass_id || "",
    stats: charDraft.stats,
    subclass_spell_variant: charDraft.subclass_spell_variant || "",
    bonus_spells: charDraft.bonus_spells || [],
    ability_increases: charDraft.ability_increases || {},
    mystic_arcanum: charDraft.mystic_arcanum || {},
  });
  const currentLevelProfile = levelProfile?.request === levelRequest ? levelProfile.value : null;
  const classDef = currentLevelProfile ? { ...baseClassDef, ...currentLevelProfile.class_config } : baseClassDef;

  useEffect(() => {
    const request = JSON.parse(levelRequest);
    let cancelled = false;
    if (!request.class_name) {
      setLevelProfile(null);
      setLevelProfileLoading(false);
      return undefined;
    }
    setLevelProfileLoading(true);
    setLevelProfileError("");
    loadCharacterCreationOptions(request)
      .then((value) => {
        if (cancelled) return;
        setLevelProfile({ request: levelRequest, value });
        setSpellList(value.spells || []);
      })
      .catch((err) => {
        if (!cancelled) setLevelProfileError(err.message || "等级规则加载失败。");
      })
      .finally(() => {
        if (!cancelled) setLevelProfileLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [levelRequest]);

  const selectedSpeciesDef = builder.species.find((s) => s.name === charDraft.species) || null;
  const resolvedDraftGender =
    charDraft.gender_mode === "custom"
      ? String(charDraft.gender_custom || "").trim()
      : String(charDraft.gender_mode || "").trim();
  const background = builder.backgrounds.find((b) => b.name === charDraft.background_name);
  const backgroundSkills = new Set(background?.skill_proficiencies || []);
  const draftSpeciesChoices = charDraft.species_choices || {};
  const speciesSkills = new Set(
    [
      charDraft.species === "Human" ? draftSpeciesChoices.skill : "",
      charDraft.species === "Elf" ? draftSpeciesChoices.keen_senses_skill : "",
    ].filter(Boolean),
  );
  const fixedOriginSkills = new Set([...backgroundSkills, ...speciesSkills]);
  const builderReady = builder.species.length > 0 && builder.backgrounds.length > 0 && builder.classes.length > 0;
  const pointBuyRules = builder.ability_generation?.point_buy || { budget: 27, minimum: 8, maximum: 15 };
  const starterOptions = classDef?.starter_equipment_options || [];
  const selectedStarterOption =
    starterOptions.find((option) => option.id === charDraft.starter_option_id) || starterOptions[0] || null;
  const starterChoiceGroups = selectedStarterOption?.choices || [];
  const starterChoicesComplete = starterChoiceGroups.every((group) => Boolean(charDraft.starter_choice_ids[group.id]));
  const starterEquipment = resolveStarterPreviewItems(selectedStarterOption, charDraft.starter_choice_ids);
  const starterGoldGp = Number(selectedStarterOption?.gold_gp || 0);
  const equipmentShopItems = builder.equipment_shop_items || [];
  const equipmentShopById = Object.fromEntries(equipmentShopItems.map((item) => [item.id, item]));
  const equipmentShopByName = Object.fromEntries(
    equipmentShopItems.flatMap((item) => [
      [item.name, item],
      [item.name_display || item.name, item],
    ]),
  );
  const characterNameCounts = {};
  for (const entry of characters) {
    const clean = String(entry?.name || "").trim();
    if (clean) characterNameCounts[clean] = (characterNameCounts[clean] || 0) + 1;
  }
  const duplicateCharacterNames = new Set(
    Object.entries(characterNameCounts)
      .filter(([, count]) => count > 1)
      .map(([name]) => name),
  );
  function formatCharacterCardSubtitle(character) {
    if (!character) return "";
    const parts = [];
    if (character.gender) parts.push(character.gender);
    const speciesLabel =
      character.species_display || (character.species ? localizeSpeciesName(character.species) : "");
    if (speciesLabel) parts.push(speciesLabel);
    const clsLabel = character.class_name_display || localizeClassName(character.class_name);
    const clsWithSub = character.subclass_name
      ? `${clsLabel}（${localizeSubclassName(character.subclass_name)}）`
      : clsLabel;
    if (clsWithSub) parts.push(clsWithSub);
    parts.push(`${character.level || 1}级`);
    if (duplicateCharacterNames.has(String(character.name || "").trim())) {
      const shortId = String(character.character_id || "").replace(/^char-/, "").slice(-4);
      if (shortId) parts.push(`#${shortId}`);
    }
    return parts.join(" · ");
  }
  const starterResources = Object.entries(classDef?.resources || {});
  const startingSpellSlots = Object.entries(classDef?.starting_spell_slots || {});
  const cantripOptions = spellList.filter(
    (spell) => getSpellLevel(spell) === 0 && !(currentLevelProfile?.forced_cantrips || []).includes(spell.name),
  );
  const levelOnePreparedSpells = spellList.filter(
    (spell) =>
      getSpellLevel(spell) > 0 &&
      getSpellLevel(spell) <= Number(currentLevelProfile?.max_spell_level || 1) &&
      !(currentLevelProfile?.forced_spells || []).includes(spell.name),
  );
  const startingCantripCount = Number(classDef?.starting_cantrips || 0);
  const startingPreparedSpellCount = Number(classDef?.starting_prepared_spells || 0);
  const hasCantripSelection = Boolean(classDef?.spellcasting_ability) && startingCantripCount > 0;
  const hasLevelOneSpellcasting =
    Boolean(classDef?.spellcasting_ability) && startingSpellSlots.some(([, total]) => Number(total) > 0);
  const cantripSelectionComplete = !hasCantripSelection || charDraft.selectedCantrips.length === startingCantripCount;
  const spellSelectionComplete =
    !hasLevelOneSpellcasting ||
    startingPreparedSpellCount === 0 ||
    charDraft.selectedSpells.length === startingPreparedSpellCount;
  const classSkillTarget = Number(classDef?.skills_to_choose || 0);
  const selectedClassSkillCount = Object.entries(charDraft.skill_proficiencies || {}).filter(
    ([skill, rank]) => Number(rank) > 0 && !fixedOriginSkills.has(skill),
  ).length;
  const pointBuySpent = STATS.reduce(
    (total, stat) => total + (POINT_BUY_COSTS[Number(charDraft.stats?.[stat] || 0)] ?? 0),
    0,
  );
  const pointBuyRemaining = Number(pointBuyRules.budget || 27) - pointBuySpent;
  const abilityGenerationMethod = charDraft.ability_generation_method || "point_buy";
  const abilityPool = charDraft.ability_pool || [];
  const abilityAssignments = charDraft.ability_assignments || {};
  const abilityAssignmentComplete =
    abilityGenerationMethod === "point_buy" ||
    (abilityPool.length === STATS.length && STATS.every((stat) => abilityAssignments[stat]));
  const computedHpMax = currentLevelProfile?.hp_max || 10;
  const customPurchaseBudgetGp = Number(classDef?.custom_purchase_budget_gp || 0);
  const customPurchaseEntries = Object.entries(charDraft.custom_purchase_items || {}).filter(
    ([, quantity]) => Number(quantity) > 0,
  );
  const customPurchaseSpentGp = customPurchaseEntries.reduce(
    (total, [itemId, quantity]) => total + Number(equipmentShopById[itemId]?.cost_gp || 0) * Number(quantity || 0),
    0,
  );
  const hasPendingCustomItem = Boolean(charDraft.custom_pending_item?.name?.trim());
  const pendingCustomCostGp = hasPendingCustomItem ? Number(charDraft.custom_pending_item?.reserved_cost_gp || 0) : 0;
  const equipmentBudgetGp = charDraft.equipment_mode === "custom_purchase" ? customPurchaseBudgetGp : starterGoldGp;
  const equipmentSpentGp =
    (charDraft.equipment_mode === "custom_purchase" ? customPurchaseSpentGp : 0) + pendingCustomCostGp;
  const equipmentRemainingGp = equipmentBudgetGp - equipmentSpentGp;
  const pendingCustomTouched =
    Boolean(charDraft.custom_pending_item?.notes?.trim()) ||
    Number(charDraft.custom_pending_item?.reserved_cost_gp || 0) !== 0 ||
    Number(charDraft.custom_pending_item?.quantity || 1) !== 1;
  const customPurchasePreviewItems = customPurchaseEntries
    .map(([itemId, quantity]) => ({ ...equipmentShopById[itemId], purchase_quantity: Number(quantity || 0) }))
    .filter((item) => item?.id);
  const pendingCustomPreviewItem = hasPendingCustomItem
    ? {
        name: charDraft.custom_pending_item.name.trim(),
        quantity: Number(charDraft.custom_pending_item.quantity || 1),
        type: "gear",
        notes: charDraft.custom_pending_item.notes?.trim() || "由主持人在角色创建后补充具体属性",
      }
    : null;
  const finalEquipmentPreview = [
    ...(charDraft.equipment_mode === "custom_purchase"
      ? customPurchasePreviewItems.map((item) => ({
          name: item.name_display || item.name,
          quantity: Number(item.bundle_size || 1) * Number(item.purchase_quantity || 1),
          type: item.type_display || localizeEquipmentType(item.type),
          damage_expression: item.damage_die || "",
          armor_class_bonus: Number(item.armor_class_bonus || 0),
        }))
      : starterEquipment),
    ...(pendingCustomPreviewItem ? [pendingCustomPreviewItem] : []),
  ].map((item) => ({
    ...item,
    ...(currentLevelProfile?.weapon_previews?.[item.name] || {}),
    description:
      item.description_display ||
      item.description ||
      equipmentShopByName[item.name]?.description_display ||
      equipmentShopByName[item.name]?.description ||
      "",
  }));

  const actorList = (actionOptions.actors || []).map((a) => ({ value: a.ref, label: formatActorLabel(a) }));
  // 只接受同版本的动作选项，避免取消暂停后的新快照被迟到的旧选项继续锁住。
  const localActionsLocked =
    Boolean(gameState?.pending_turn) ||
    Boolean(gameState?.in_flight_turn) ||
    Boolean(
      gameState &&
        actionOptions.state_version === gameState.state_version &&
        actionOptions.local_actions_allowed === false,
    );
  const localActionBlockMessage =
    actionOptions.local_actions_block_reason ||
    (gameState?.in_flight_turn
      ? "当前回合仍在后台生成中，请等待本轮主持完成后再操作。"
      : "请先完成或取消当前剧情选择，再执行本地动作或修改本局设置。");
  const charActors = (actionOptions.actors || []).filter((a) => a.type === "character");
  const encounterSummary = actionOptions.encounter || { active: false };
  const currentActorEntry = (actionOptions.actors || []).find((actor) => actor.is_current_actor);
  const attackActor = (actionOptions.actors || []).find((a) => a.ref === actionDraft.attack.attacker_ref);
  const attackChoices = attackActor?.attacks || [];
  const spellActor = charActors.find((a) => a.ref === actionDraft.spell.caster_ref);
  const spellOptionEntries = spellActor?.spells?.options || [];
  const spellOptions = spellOptionEntries.map((spell) => ({
    name: spell.name,
    label: spell.requires_slot
      ? `${spell.name}（${spell.level}环${spell.available ? "" : " · 无法术位"}）`
      : `${spell.name}（戏法）`,
  }));
  const selectedSpellOption = spellOptionEntries.find((spell) => spell.name === actionDraft.spell.spell_name);
  const itemActor = charActors.find((a) => a.ref === actionDraft.item.user_ref);
  const selectedItemOption = (itemActor?.items || []).find((item) => item.name === actionDraft.item.item_name);
  const skillActor = (actionOptions.actors || []).find((a) => a.ref === actionDraft.skill.actor_ref);
  const saveTargetActor = (actionOptions.actors || []).find((a) => a.ref === actionDraft.save.target_ref);
  const attackTurnLocked = Boolean(encounterSummary.active && attackActor && !attackActor.is_current_actor);
  const spellTurnLocked = Boolean(
    encounterSummary.active &&
      spellActor &&
      !spellActor.is_current_actor &&
      selectedSpellOption?.action_cost !== "reaction",
  );
  const skillTurnLocked = Boolean(encounterSummary.active && skillActor && !skillActor.is_current_actor);
  const itemTurnLocked = Boolean(encounterSummary.active && itemActor && !itemActor.is_current_actor);
  const attackMetadataLocked = attackChoices.length > 0 && Boolean(actionDraft.attack.attack_name);
  const attackButtonDisabled =
    !actionDraft.attack.attacker_ref ||
    !actionDraft.attack.target_ref ||
    attackTurnLocked ||
    (attackChoices.length > 0 && !actionDraft.attack.attack_name) ||
    (attackChoices.length === 0 && !String(actionDraft.attack.damage_expression || "").trim());
  const advanceTurnDisabled = !encounterSummary.active;
  const castButtonDisabled =
    !selectedSpellOption ||
    spellTurnLocked ||
    spellActor?.can_act === false ||
    selectedSpellOption?.available === false ||
    (selectedSpellOption?.action_cost === "reaction" && spellActor?.reaction_available === false) ||
    ((selectedSpellOption?.requires_attack_target || selectedSpellOption?.requires_effect_target) &&
      !actionDraft.spell.target_ref) ||
    ((selectedSpellOption?.damage_types || []).length > 1 && !actionDraft.spell.damage_type) ||
    (selectedSpellOption.requires_slot &&
      !selectedSpellOption.available_slot_levels.includes(Number(actionDraft.spell.slot_level || 0)));
  const useItemDisabled =
    !selectedItemOption ||
    itemTurnLocked ||
    Number(actionDraft.item.quantity || 1) <= 0 ||
    Number(actionDraft.item.quantity || 1) > Number(selectedItemOption.quantity || 0);
  const isRewriteInFlight = Boolean(rewriteTarget && isLoading);
  // 重写提交后，旧分支里的 interrupt 选择也属于待回退投影，不能在新快照返回前继续显示。
  const pendingTurn = isRewriteInFlight ? null : gameState?.pending_turn || null;
  const isPlayerChoicePending = pendingTurn?.kind === "player_choice";
  const isLegacyConfirmationPending = pendingTurn?.kind === "tool_confirmation";
  const playerChoiceOptions =
    isPlayerChoicePending && Array.isArray(pendingTurn?.details?.options)
      ? pendingTurn.details.options.map((option) => String(option || "").trim()).filter(Boolean)
      : [];
  const pendingOriginalInput = String(pendingTurn?.original_input || "").trim();
  const lastAuthoritativeMessage = messages.reduce((last, item) => (item.optimistic ? last : item), null);
  const pendingInputAlreadyRecorded =
    pendingOriginalInput &&
    lastAuthoritativeMessage?.sender === "player" &&
    String(lastAuthoritativeMessage.text || "").trim() === pendingOriginalInput;
  let visibleMessages = messages;
  if (pendingOriginalInput && !pendingInputAlreadyRecorded) {
    const firstOptimisticIndex = messages.findIndex((item) => item.optimistic);
    const insertionIndex = firstOptimisticIndex < 0 ? messages.length : firstOptimisticIndex;
    const pendingContextMessage = {
      index: insertionIndex,
      chatIndex: null,
      role: "user",
      sender: "player",
      text: pendingOriginalInput,
      pendingContext: true,
      renderKey: `pending-player-${activeGameId}-${pendingOriginalInput}`,
    };
    visibleMessages = [
      ...messages.slice(0, insertionIndex),
      pendingContextMessage,
      ...messages.slice(insertionIndex),
    ];
  }
  const [liveCompactionMarker, setLiveCompactionMarker] = useState(null);
  const chatRoundWindow = useMemo(
    () => computeChatRoundWindow(visibleMessages, visibleChatRounds),
    [visibleMessages, visibleChatRounds],
  );
  const compactionMarkersByCount = useMemo(() => {
    const map = new Map();
    const persisted = gameState?.campaign?.compaction?.markers;
    if (Array.isArray(persisted)) {
      for (const marker of persisted) {
        const count = Number(marker?.after_visible_count || 0);
        if (count > 0) map.set(count, marker);
      }
    }
    const liveCount = Number(liveCompactionMarker?.after_visible_count || 0);
    if (liveCount > 0 && !map.has(liveCount)) {
      map.set(liveCount, liveCompactionMarker);
    }
    return map;
  }, [gameState?.campaign?.compaction?.markers, liveCompactionMarker]);

  useLayoutEffect(() => {
    const anchor = chatPrependScrollRef.current;
    const container = chatWindowRef.current;
    if (!anchor || !container) return;
    chatPrependScrollRef.current = null;
    const addedHeight = container.scrollHeight - anchor.prevScrollHeight;
    if (addedHeight > 0) {
      container.scrollTop = anchor.prevScrollTop + addedHeight;
    }
  }, [visibleChatRounds, chatRoundWindow.sliceStart]);

  function handleLoadMoreChatRounds() {
    const container = chatWindowRef.current;
    if (container) {
      chatPrependScrollRef.current = {
        prevScrollHeight: container.scrollHeight,
        prevScrollTop: container.scrollTop,
      };
    }
    setVisibleChatRounds((prev) => prev + LOAD_MORE_CHAT_ROUNDS_STEP);
  }

  function handleShowAllChatRounds() {
    const container = chatWindowRef.current;
    if (container) {
      chatPrependScrollRef.current = {
        prevScrollHeight: container.scrollHeight,
        prevScrollTop: container.scrollTop,
      };
    }
    setVisibleChatRounds(Math.max(DEFAULT_VISIBLE_CHAT_ROUNDS, chatRoundWindow.totalRounds));
  }

  const chatComposerDisabled = gameState?.campaign?.phase === "adventure_selection";
  const isGameMutationBusy = isLoading || isReplyLengthSaving || isControlSaving || isCompactingContext;
  const chatSubmitDisabled = chatComposerDisabled || isGameMutationBusy;
  const selectedGameDeleteSet = new Set(selectedGameDeleteIds);
  const selectedCharacterDeleteSet = new Set(selectedCharacterDeleteIds);
  const selectedGameDeleteCount = selectedGameDeleteIds.length;
  const selectedCharacterDeleteCount = selectedCharacterDeleteIds.length;
  const llmProfiles = llmConfig?.profiles || [];
  const activeLlmProfile = llmProfiles.find((profile) => profile.profile_id === llmConfig?.active_profile_id) || null;
  const editingLlmProfile = llmProfiles.find((profile) => profile.profile_id === llmDraft.profile_id) || null;
  const llmHealthMessage = formatLlmHealthMessage(llmHealth);
  const llmConnectionLabel = isLobbyLoading
    ? "读取中"
    : llmHealth?.ready
      ? llmConfig?.provider === "openai-compatible"
        ? "接口可用"
        : "CLI 就绪"
      : llmConfig?.configured
        ? "连接异常"
        : "待补全配置";
  const llmAuthorizationFailed = Number(llmHealth?.status_code) === 401;

  useEffect(() => {
    if (!encounterDraft.monster_id) {
      setEncounterMonsterPreview(null);
      return;
    }

    let cancelled = false;
    loadMonsterTemplate(encounterDraft.monster_id)
      .then((monster) => {
        if (!cancelled) setEncounterMonsterPreview(monster);
      })
      .catch(() => {
        if (!cancelled) setEncounterMonsterPreview(null);
      });

    return () => {
      cancelled = true;
    };
  }, [encounterDraft.monster_id]);

  // 每次游戏状态刷新后同步当前所选攻击者的最新武器/动作元数据。
  useEffect(() => {
    setActionDraft((prev) => {
      if (!prev.attack.attacker_ref) return prev;
      const nextAttack = buildAttackDraftFromActors(
        actionOptions.actors,
        prev.attack.attacker_ref,
        prev.attack.attack_name,
        prev.attack,
      );
      if (
        nextAttack.attack_name === prev.attack.attack_name &&
        nextAttack.attack_bonus === prev.attack.attack_bonus &&
        nextAttack.damage_expression === prev.attack.damage_expression &&
        nextAttack.damage_type === prev.attack.damage_type
      ) {
        return prev;
      }
      return { ...prev, attack: nextAttack };
    });
  }, [actionOptions.actors]);

  function freshCharacterDraft() {
    return {
      ...EMPTY_CHAR,
      species_choices: {},
      stats: { ...DEFAULT_STATS },
      ability_generation_method: "point_buy",
      ability_rolls: [],
      ability_pool: [],
      ability_assignments: {},
      starter_choice_ids: {},
      custom_purchase_items: {},
      custom_pending_item: { ...EMPTY_PENDING_ITEM },
      skill_proficiencies: {},
      selectedCantrips: [],
      selectedSpells: [],
    };
  }

  async function loadBuilderCatalog(clearError = true) {
    try {
      setIsBuilderLoading(true);
      if (clearError) setError("");
      const rules = await loadCharacterBuilder();
      applyBuilderCatalog(rules);
      return true;
    } catch (err) {
      setError(err.message || "加载角色构筑规则失败。");
      return false;
    } finally {
      setIsBuilderLoading(false);
    }
  }

  async function saveLlmConfig(event, { activate = true } = {}) {
    event?.preventDefault?.();
    const profileLabel = llmDraft.profile_label.trim();
    const provider = llmDraft.provider || "openai-compatible";
    const modelName = llmDraft.model_name.trim();
    const baseUrl = llmDraft.base_url.trim();
    if (!profileLabel) return setLlmStatusMessage("请先填写档案名称。");
    if (provider === "openai-compatible" && !modelName) return setLlmStatusMessage("请填写模型 ID。");
    if (provider === "openai-compatible" && !baseUrl) return setLlmStatusMessage("请填写接口地址（Base URL）。");

    setIsLlmSaving(true);
    setLlmStatusMessage("");
    setError("");
    try {
      const payload = {
        profile_id: llmDraft.profile_id,
        profile_label: profileLabel,
        provider,
        model_name: modelName,
        reasoning_effort: llmDraft.reasoning_effort || "",
        base_url: baseUrl,
        cli_command: llmDraft.cli_command.trim(),
        cli_timeout_s: Number(llmDraft.cli_timeout_s) || 300,
        activate: Boolean(activate),
      };
      const nextKey = llmDraft.api_key.trim();
      if (nextKey) payload.api_key = nextKey;
      const result = await updateModelConfig(payload);
      const nextLlm = result.llm || result;

      if (activate) {
        applyLlmConfig(nextLlm);
        const health = await loadModelHealth();
        setLlmHealth(health);
        setLlmStatusMessage(
          health.ready
            ? provider === "openai-compatible"
              ? `档案「${profileLabel}」已保存并启用，接口连接正常。`
              : `档案「${profileLabel}」已保存并启用，本机 CLI 已就绪。`
            : `档案「${profileLabel}」已保存，但${formatLlmHealthMessage(health)}`,
        );
      } else {
        setLlmConfig(nextLlm);
        const savedProfile =
          (nextLlm.profiles || []).find(
            (item) =>
              (llmDraft.profile_id && item.profile_id === llmDraft.profile_id) ||
              item.label === profileLabel,
          ) || null;
        if (savedProfile) {
          setLlmDraft(draftFromProfile(savedProfile));
        }
        setLlmStatusMessage(`档案「${profileLabel}」已保存为备用档案，当前启用模型保持不变。`);
      }
    } catch (err) {
      setLlmStatusMessage(err.message || "保存模型配置失败。");
    } finally {
      setIsLlmSaving(false);
    }
  }

  async function chooseLlmProfile(profileId) {
    if (!profileId || isLlmSaving) return;
    setIsLlmSaving(true);
    setLlmStatusMessage("");
    setError("");
    try {
      const result = await selectModelConfig(profileId);
      const nextLlm = result.llm || result;
      applyLlmConfig(nextLlm);
      const switched =
        (nextLlm.profiles || []).find((item) => item.profile_id === nextLlm.active_profile_id) || null;
      const health = await loadModelHealth();
      setLlmHealth(health);
      const switchedTitle = switched?.label ? `「${switched.label}」` : "所选模型档案";
      setLlmStatusMessage(
        health.ready
          ? health.provider === "openai-compatible"
            ? `已启用${switchedTitle}，接口连接正常。`
            : `已启用${switchedTitle}，本机 CLI 已就绪。`
          : `已切换至${switchedTitle}，但${formatLlmHealthMessage(health)}`,
      );
    } catch (err) {
      setLlmStatusMessage(err.message || "切换模型档案失败。");
    } finally {
      setIsLlmSaving(false);
    }
  }

  async function probeCurrentLlmHealth() {
    if (isLlmSaving) return;
    setIsLlmSaving(true);
    setLlmStatusMessage("");
    try {
      const health = await loadModelHealth();
      setLlmHealth(health);
      setLlmStatusMessage(
        health.ready
          ? health.provider === "openai-compatible"
            ? "连接检测通过：当前模型接口响应正常。"
            : "连接检测通过：本机 CLI 命令可正常启动。"
          : formatLlmHealthMessage(health),
      );
    } catch (err) {
      setLlmStatusMessage(err.message || "连接检测失败。");
    } finally {
      setIsLlmSaving(false);
    }
  }

  function editLlmProfile(profile) {
    if (!profile) return;
    setLlmDraft(draftFromProfile(profile));
    setLlmStatusMessage("");
    setIsModelPanelOpen(true);
  }

  function beginNewLlmProfile() {
    setLlmDraft(buildNewProfileDraft(llmConfig?.provider || "antigravity-cli"));
    setLlmStatusMessage("");
    setIsModelPanelOpen(true);
  }

  async function removeLlmProfile(profile) {
    if (!profile?.profile_id || isLlmSaving) return false;
    setIsLlmSaving(true);
    setLlmStatusMessage("");
    setError("");
    try {
      const wasActive = Boolean(profile.active || profile.profile_id === llmConfig?.active_profile_id);
      const wasEditingTarget = llmDraft.profile_id === profile.profile_id;
      const result = await deleteModelConfig(profile.profile_id);
      const nextLlm = result.llm || result;
      if (wasActive || wasEditingTarget) {
        applyLlmConfig(nextLlm);
      } else {
        setLlmConfig(nextLlm);
      }
      if (wasActive) {
        const health = await loadModelHealth();
        setLlmHealth(health);
        const fallbackProfile =
          (nextLlm.profiles || []).find((item) => item.profile_id === nextLlm.active_profile_id) || null;
        setLlmStatusMessage(
          fallbackProfile
            ? `已删除「${profile.label}」，并自动切换至「${fallbackProfile.label}」。`
            : `已删除档案「${profile.label}」。`,
        );
      } else {
        setLlmStatusMessage(`已删除档案「${profile.label}」。`);
      }
      return true;
    } catch (err) {
      setLlmStatusMessage(err.message || "删除模型档案失败。");
      return false;
    } finally {
      setIsLlmSaving(false);
    }
  }

  async function openCreator() {
    setCharDraft(freshCharacterDraft());
    setCreatorStep(0);
    setSpellList([]);
    setView("creator");
    if (!builderReady) {
      await loadBuilderCatalog(false);
    }
  }

  function openCharacterLibrary() {
    setError("");
    setSelectedCharacter(null);
    setView("characters");
  }

  async function openCharacterSheet(identifier) {
    if (!identifier) return;
    try {
      setError("");
      setIsCharacterLoading(true);
      setView("characters");
      const character = await loadCharacter(identifier);
      setSelectedCharacter(character);
    } catch (err) {
      setError(err.message || "读取角色卡失败。");
    } finally {
      setIsCharacterLoading(false);
    }
  }

  function beginDeleteRequest(kind, entries) {
    const ids = [...new Set(entries.map((entry) => entry.id).filter(Boolean))];
    if (ids.length === 0) return;
    setError("");
    const targetLabel =
      ids.length === 1
        ? entries.find((entry) => entry.id === ids[0])?.label || ids[0]
        : `${ids.length} ${kind === "game" ? "个已保存游戏" : "张角色卡模板"}`;
    setDeleteRequest({
      kind,
      ids,
      label: targetLabel,
      count: ids.length,
      step: 1,
      busy: false,
    });
  }

  function requestGameDeletion(game) {
    beginDeleteRequest("game", [{ id: game.game_id, label: game.title || game.game_id }]);
  }

  function requestCharacterDeletion(character) {
    const subtitle = formatCharacterCardSubtitle(character);
    beginDeleteRequest("character", [
      {
        id: character.character_id,
        label: subtitle ? `${character.name}（${subtitle}）` : character.name || character.character_id,
      },
    ]);
  }

  function toggleGameDeleteMode() {
    const nextMode = !gameDeleteMode;
    setGameDeleteMode(nextMode);
    if (!nextMode) setSelectedGameDeleteIds([]);
  }

  function toggleCharacterDeleteMode() {
    const nextMode = !characterDeleteMode;
    setCharacterDeleteMode(nextMode);
    if (!nextMode) setSelectedCharacterDeleteIds([]);
  }

  function toggleGameDeleteSelection(gameId) {
    setSelectedGameDeleteIds((prev) =>
      prev.includes(gameId) ? prev.filter((item) => item !== gameId) : [...prev, gameId],
    );
  }

  function toggleCharacterDeleteSelection(characterId) {
    setSelectedCharacterDeleteIds((prev) =>
      prev.includes(characterId) ? prev.filter((item) => item !== characterId) : [...prev, characterId],
    );
  }

  function requestSelectedGameDeletion() {
    const entries = games
      .filter((game) => selectedGameDeleteSet.has(game.game_id))
      .map((game) => ({ id: game.game_id, label: game.title || game.game_id }));
    beginDeleteRequest("game", entries);
  }

  function requestSelectedCharacterDeletion() {
    const entries = characters
      .filter((character) => selectedCharacterDeleteSet.has(character.character_id))
      .map((character) => ({ id: character.character_id, label: character.name || character.character_id }));
    beginDeleteRequest("character", entries);
  }

  function selectAllGameDeletes() {
    setSelectedGameDeleteIds(games.map((game) => game.game_id));
  }

  function selectAllCharacterDeletes() {
    setSelectedCharacterDeleteIds(characters.map((character) => character.character_id));
  }

  function clearGameDeleteSelection() {
    setSelectedGameDeleteIds([]);
  }

  function clearCharacterDeleteSelection() {
    setSelectedCharacterDeleteIds([]);
  }

  async function confirmDeleteRequest() {
    if (!deleteRequest || deleteRequest.busy) return;
    if (deleteRequest.step < 2) {
      setDeleteRequest((current) => (current ? { ...current, step: current.step + 1 } : current));
      return;
    }

    const current = deleteRequest;
    const targetIds = current.ids || [];
    try {
      setError("");
      setDeleteRequest({ ...current, busy: true });
      if (current.kind === "game") {
        if (targetIds.length === 1) {
          await deleteGame(targetIds[0]);
        } else {
          await deleteGames(targetIds);
        }
        setSelectedGameDeleteIds((prev) => prev.filter((item) => !targetIds.includes(item)));
        setGameDeleteMode(false);
        if (targetIds.includes(activeGameIdRef.current)) leaveGame();
      } else {
        if (targetIds.length === 1) {
          await deleteCharacter(targetIds[0]);
        } else {
          await deleteCharacters(targetIds);
        }
        setSelectedCharacterDeleteIds((prev) => prev.filter((item) => !targetIds.includes(item)));
        setCharacterDeleteMode(false);
        setSelectedGameChars((prev) => prev.filter((item) => !targetIds.includes(item)));
        if (targetIds.includes(selectedCharacter?.character_id)) {
          setSelectedCharacter(null);
        }
      }
      setDeleteRequest(null);
      await refreshLobby();
    } catch (err) {
      setDeleteRequest((latest) => (latest ? { ...latest, busy: false } : latest));
      const message = err.message || "删除失败。";
      setError(
        message.includes("Method Not Allowed") || message.includes("405")
          ? "当前后端进程尚未加载删除接口。请重新运行 start.cmd 后再试。"
          : message,
      );
    }
  }

  function cancelDeleteRequest() {
    if (!deleteRequest?.busy) setDeleteRequest(null);
  }

  function renderBuilderLoadState(title) {
    if (isBuilderLoading) {
      return <p className="info-text">角色构筑规则加载中...</p>;
    }

    return (
      <div className="timeline-item">
        <div className="timeline-summary">{title}暂未载入</div>
        <div className="timeline-content">请点击下方按钮重新加载角色构筑规则。</div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="btn-secondary" onClick={() => loadBuilderCatalog()}>
            重新加载规则目录
          </button>
        </div>
      </div>
    );
  }

  function replyLengthDraftFromState(state) {
    const campaign = state?.campaign || {};
    return {
      min_chars: campaign.reply_min_chars ? String(campaign.reply_min_chars) : "",
      max_chars: campaign.reply_max_chars ? String(campaign.reply_max_chars) : "",
    };
  }

  function applyGameSnapshot(state, options, { preserveRewrite = false, statusNotice = "" } = {}) {
    latestTurnNumberRef.current = Number(state?.turn_number || 0);
    currentStateVersionRef.current = String(state?.state_version || "");
    setLiveCompactionMarker(null);
    setGameState(state);
    const mapped = mapMessages(state.chat_history || [], state.timeline || []);
    if (state?.in_flight_turn) {
      setMessages(
        projectMessagesWithInFlightTurn(mapped, state.in_flight_turn, state.game_id || activeGameIdRef.current),
      );
      setDmThinking((current) => buildThinkingFromInFlightTurn(current, state.in_flight_turn, statusNotice));
      setIsLoading(true);
    } else {
      setMessages(mapped);
    }
    if (options) setActionOptions(options);
    setReplyLengthDraft(replyLengthDraftFromState(state));
    if (!preserveRewrite) setRewriteTarget(null);
  }

  function abortActiveStreamSession(reason = "reset") {
    const activeStream = activeStreamAbortRef.current;
    if (!activeStream) return;
    if (reason === "sync") activeStream.abortedBySync = true;
    activeStreamAbortRef.current = null;
    try {
      activeStream.controller.abort();
    } catch {
      // ignore abort errors
    }
  }

  function beginGameLifecycle(gameId) {
    abortActiveStreamSession("reset");
    localTurnMutationRef.current = null;
    activeInFlightWatchGameRef.current = null;
    inFlightPollTokenRef.current += 1;
    const lifecycleToken = gameLifecycleRef.current + 1;
    gameLifecycleRef.current = lifecycleToken;
    gameSyncRequestRef.current += 1;
    activeGameIdRef.current = gameId;
    currentStateVersionRef.current = "";
    setActiveGameId(gameId);
    setRetryingMessageIndex(null);
    return lifecycleToken;
  }

  function isCurrentGameLifecycle(gameId, lifecycleToken) {
    return activeGameIdRef.current === gameId && gameLifecycleRef.current === lifecycleToken;
  }

  function leaveGame() {
    abortActiveStreamSession("reset");
    localTurnMutationRef.current = null;
    activeInFlightWatchGameRef.current = null;
    inFlightPollTokenRef.current += 1;
    gameLifecycleRef.current += 1;
    gameSyncRequestRef.current += 1;
    activeGameIdRef.current = null;
    currentStateVersionRef.current = "";
    latestTurnNumberRef.current = 0;
    setActiveGameId(null);
    setGameState(null);
    setActionOptions({ actors: [] });
    setActionDraft({ ...EMPTY_ACTIONS });
    setMessages([]);
    setWorkflowEvents([]);
    setDmThinking(createEmptyDmThinking());
    setRewriteTarget(null);
    setRetryingMessageIndex(null);
    setInput("");
    setReplyLengthDraft({ min_chars: "", max_chars: "" });
    setReplyLengthMessage("");
    setIsReplyLengthSaving(false);
    setIsLoading(false);
    setPendingAdventureId(null);
    setAdventureOpeningDrafts({});
    setError("");
    setSideTab("party");
    setView("home");
  }

  async function watchInFlightTurn(
    gameId,
    initialInFlight,
    lifecycleToken,
    { manageLoading = true, statusNotice = "" } = {},
  ) {
    const pollToken = ++inFlightPollTokenRef.current;
    activeInFlightWatchGameRef.current = gameId;
    const baseStateVersion = String(initialInFlight?.base_state_version || currentStateVersionRef.current || "");
    const submittedMessage = String(initialInFlight?.player_message || "").trim();
    const turnKind = String(initialInFlight?.kind || "turn");
    const makePreviewFingerprint = (snap) =>
      snap
        ? `${snap.turn_id || ""}:${snap.updated_at_ms || 0}:${(snap.output_preview || "").length}:${snap.waiting_for_model}:${snap.retry_message || ""}:${(snap.roll_records || []).length}`
        : "";
    let lastPreviewKey = makePreviewFingerprint(initialInFlight);
    let pollAttempt = 0;
    if (manageLoading && isCurrentGameLifecycle(gameId, lifecycleToken)) {
      setIsLoading(true);
    }
    try {
      while (isCurrentGameLifecycle(gameId, lifecycleToken) && inFlightPollTokenRef.current === pollToken) {
        const delayMs = pollAttempt < 4 ? 1600 : pollAttempt < 12 ? 2400 : 3200;
        pollAttempt += 1;
        await new Promise((resolve) => setTimeout(resolve, delayMs));
        if (!isCurrentGameLifecycle(gameId, lifecycleToken) || inFlightPollTokenRef.current !== pollToken) {
          return { committed: false, cancelled: true };
        }
        let latest;
        try {
          latest = await loadGame(gameId);
        } catch {
          // 短暂网络波动时继续等待下次轮询，避免移动端刚切回前台时误报失败。
          continue;
        }
        if (!isCurrentGameLifecycle(gameId, lifecycleToken) || inFlightPollTokenRef.current !== pollToken) {
          return { committed: false, cancelled: true };
        }
        if (latest?.in_flight_turn) {
          const nextPreviewKey = makePreviewFingerprint(latest.in_flight_turn);
          if (nextPreviewKey !== lastPreviewKey) {
            lastPreviewKey = nextPreviewKey;
            applyGameSnapshot(latest, undefined, { statusNotice });
          }
          continue;
        }
        activeInFlightWatchGameRef.current = null;
        await syncGame(gameId, latest, { lifecycleToken, skipInFlightWatch: true });
        const committed = Boolean(
          baseStateVersion && latest?.state_version && latest.state_version !== baseStateVersion,
        );
        if (committed) {
          setDmThinking((current) =>
            current.status === "running"
              ? {
                  ...current,
                  status: latest?.pending_turn ? "waiting" : "completed",
                  expanded: false,
                  waitingForModel: false,
                  retryMessage: "",
                  errorMessage: "",
                }
              : current,
          );
          setError("");
          return { committed: true, state: latest };
        }
        const failMessage = "后台主持回合未能完成，原存档进度已完整保留，可重新发送。";
        setDmThinking((current) => ({
          ...current,
          status: "error",
          expanded: false,
          waitingForModel: false,
          retryMessage: "",
          errorMessage: failMessage,
        }));
        setError(failMessage);
        if (submittedMessage && turnKind !== "retry" && turnKind !== "select_adventure") {
          setInput((current) => (current.trim() ? current : submittedMessage));
        }
        return { committed: false, state: latest };
      }
      return { committed: false, cancelled: true };
    } finally {
      if (inFlightPollTokenRef.current === pollToken && activeInFlightWatchGameRef.current === gameId) {
        activeInFlightWatchGameRef.current = null;
      }
      if (manageLoading && isCurrentGameLifecycle(gameId, lifecycleToken) && inFlightPollTokenRef.current === pollToken) {
        setIsLoading(false);
      }
    }
  }

  async function syncGame(gameId, state, options = {}) {
    const lifecycleToken = options.lifecycleToken ?? gameLifecycleRef.current;
    if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;

    if (!state?.in_flight_turn) {
      inFlightPollTokenRef.current += 1;
      if (activeInFlightWatchGameRef.current === gameId) {
        activeInFlightWatchGameRef.current = null;
      }
    }

    const syncRequestId = gameSyncRequestRef.current + 1;
    gameSyncRequestRef.current = syncRequestId;
    applyGameSnapshot(state, options.actionOptions, {
      preserveRewrite: options.preserveRewrite,
      statusNotice: options.statusNotice || "",
    });
    if (state?.in_flight_turn && !options.skipInFlightWatch) {
      void watchInFlightTurn(gameId, state.in_flight_turn, lifecycleToken, {
        manageLoading: true,
        statusNotice: options.statusNotice || "",
      });
    }
    const hasFreshProvidedOptions = Boolean(
      options.actionOptions &&
        state?.state_version &&
        options.actionOptions.state_version === state.state_version,
    );
    if (hasFreshProvidedOptions || state?.in_flight_turn) {
      return;
    }
    const expectedTurnNumber = Number(state?.turn_number || 0);
    const expectedStateVersion = String(state?.state_version || "");
    void loadActionOptions(gameId)
      .then((nextActionOptions) => {
        if (
          isCurrentGameLifecycle(gameId, lifecycleToken) &&
          gameSyncRequestRef.current === syncRequestId &&
          latestTurnNumberRef.current === expectedTurnNumber &&
          (!expectedStateVersion || currentStateVersionRef.current === expectedStateVersion)
        ) {
          setActionOptions(nextActionOptions || { actors: [] });
        }
      })
      .catch(() => {
        // 权威快照依然可用，附加动作投影加载失败时不中断主视图。
      });
  }

  useEffect(() => {
    const handleVisibilityOrFocus = () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      const gameId = activeGameIdRef.current;
      const lifecycleToken = gameLifecycleRef.current;
      if (!gameId) return;
      if (
        activeStreamAbortRef.current?.gameId === gameId ||
        localTurnMutationRef.current === gameId ||
        activeInFlightWatchGameRef.current === gameId
      ) {
        return;
      }
      const now = Date.now();
      if (now - lastFocusCheckAtRef.current < 2000) return;
      lastFocusCheckAtRef.current = now;
      void loadGame(gameId)
        .then(async (latest) => {
          if (!isCurrentGameLifecycle(gameId, lifecycleToken) || !latest) return;
          const localVersion = currentStateVersionRef.current;
          if (!latest.in_flight_turn && latest.state_version && latest.state_version !== localVersion) {
            if (activeStreamAbortRef.current?.gameId === gameId) {
              abortActiveStreamSession("sync");
            }
            await syncGame(gameId, latest, { lifecycleToken });
            setDmThinking((current) =>
              current.status === "running"
                ? {
                    ...current,
                    status: latest?.pending_turn ? "waiting" : "completed",
                    expanded: false,
                    waitingForModel: false,
                    retryMessage: "",
                    errorMessage: "",
                  }
                : current,
            );
            setError("");
          } else if (
            latest.in_flight_turn &&
            !activeStreamAbortRef.current &&
            localTurnMutationRef.current !== gameId &&
            activeInFlightWatchGameRef.current !== gameId
          ) {
            await syncGame(gameId, latest, {
              lifecycleToken,
              statusNotice: "已切回页面，正在同步后台主持进度…",
            });
          }
        })
        .catch(() => {});
    };
    document.addEventListener("visibilitychange", handleVisibilityOrFocus);
    window.addEventListener("focus", handleVisibilityOrFocus);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityOrFocus);
      window.removeEventListener("focus", handleVisibilityOrFocus);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function saveReplyLengthSettings() {
    if (localActionsLocked) {
      setReplyLengthMessage(localActionBlockMessage);
      return;
    }
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (!gameId || isReplyLengthSaving || isLoading || !isCurrentGameLifecycle(gameId, lifecycleToken)) return;
    const minChars = normalizeReplyLengthValue(replyLengthDraft.min_chars);
    const maxChars = normalizeReplyLengthValue(replyLengthDraft.max_chars);
    if (minChars && maxChars && minChars > maxChars) {
      setReplyLengthMessage("最小字数不能大于最大字数。");
      return;
    }

    setIsReplyLengthSaving(true);
    setReplyLengthMessage("");
    try {
      const result = await updateReplyLength(gameId, { min_chars: minChars, max_chars: maxChars });
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      await syncGame(gameId, result.game_state, { preserveRewrite: true, lifecycleToken });
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setReplyLengthMessage("已应用。");
    } catch (err) {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setReplyLengthMessage(err.message || "保存失败。");
    } finally {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setIsReplyLengthSaving(false);
    }
  }

  async function handleCompactContext() {
    if (localActionsLocked) {
      setCompactNotice(localActionBlockMessage);
      return;
    }
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (!gameId || isGameMutationBusy || !isCurrentGameLifecycle(gameId, lifecycleToken)) return;
    setIsCompactingContext(true);
    setCompactNotice("");
    try {
      const result = await compactGameContext(gameId, {
        expectedStateVersion: currentStateVersionRef.current || undefined,
      });
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      if (result?.game_state) {
        await syncGame(gameId, result.game_state, { preserveRewrite: true, lifecycleToken });
      }
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        setCompactNotice(
          result?.compacted
            ? `已整编至记忆检查点 #${result.window_number || 1}。`
            : "当前对话仍在近期完整记忆窗口内，无需额外压缩。",
        );
      }
    } catch (err) {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        setCompactNotice(err.message || "整编记忆失败。");
      }
    } finally {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        setIsCompactingContext(false);
      }
    }
  }

  function normalizeReplyLengthValue(value) {
    const trimmed = String(value || "").trim();
    if (!trimmed) return 0;
    const parsed = Number.parseInt(trimmed, 10);
    return Number.isFinite(parsed) ? Math.max(0, parsed) : 0;
  }

  function replyLengthSummary() {
    const minChars = normalizeReplyLengthValue(replyLengthDraft.min_chars);
    const maxChars = normalizeReplyLengthValue(replyLengthDraft.max_chars);
    if (!minChars && !maxChars) return "不限制";
    if (minChars && maxChars) return `${minChars}-${maxChars} 字`;
    if (minChars) return `至少 ${minChars} 字`;
    return `至多 ${maxChars} 字`;
  }

  function formatAttackOption(attack) {
    const attackBonus = attack.attack_bonus >= 0 ? `+${attack.attack_bonus}` : `${attack.attack_bonus}`;
    const details = [attackBonus, attack.damage_expression];
    if (attack.damage_type_display || attack.damage_type) {
      details.push(attack.damage_type_display || attack.damage_type);
    }
    return `${localizeName(attack)}（${details.join(" / ")}）`;
  }

  function handleAttackActorChange(attackerRef) {
    setActionDraft((prev) => ({
      ...prev,
      attack: buildAttackDraftFromActors(actionOptions.actors, attackerRef, "", prev.attack),
    }));
  }

  function handleCurrentActorAttackLoad() {
    if (!currentActorEntry?.ref) return;
    setActionDraft((prev) => ({
      ...prev,
      attack: buildAttackDraftFromActors(actionOptions.actors, currentActorEntry.ref, "", prev.attack),
      skill: { ...prev.skill, actor_ref: currentActorEntry.ref, skill_name: "" },
      spell:
        currentActorEntry.type === "character"
          ? buildSpellDraft(currentActorEntry.ref, "", prev.spell)
          : prev.spell,
      item:
        currentActorEntry.type === "character"
          ? { ...prev.item, user_ref: currentActorEntry.ref, item_name: "" }
          : prev.item,
    }));
  }

  function handleAttackOptionChange(attackName) {
    setActionDraft((prev) => ({
      ...prev,
      attack: buildAttackDraftFromActors(actionOptions.actors, prev.attack.attacker_ref, attackName, prev.attack),
    }));
  }

  function buildSpellDraft(casterRef, spellName, currentSpell) {
    const actor = charActors.find((entry) => entry.ref === casterRef);
    const options = actor?.spells?.options || [];
    const selectedSpell = options.find((entry) => entry.name === spellName) || options[0];

    return {
      ...currentSpell,
      caster_ref: casterRef,
      spell_name: selectedSpell?.name || "",
      target_ref: "",
      damage_type: selectedSpell?.damage_types?.length === 1 ? selectedSpell.damage_types[0] : "",
      slot_level: selectedSpell
        ? selectedSpell.requires_slot
          ? (selectedSpell.available_slot_levels[0] ?? 0)
          : 0
        : 0,
    };
  }

  function handleSpellCasterChange(casterRef) {
    setActionDraft((prev) => ({ ...prev, spell: buildSpellDraft(casterRef, "", prev.spell) }));
  }

  function handleSpellOptionChange(spellName) {
    setActionDraft((prev) => ({
      ...prev,
      spell: buildSpellDraft(prev.spell.caster_ref, spellName, prev.spell),
    }));
  }

  function handleItemUserChange(userRef) {
    setActionDraft((prev) => ({ ...prev, item: { ...prev.item, user_ref: userRef, item_name: "" } }));
  }

  async function enterGame(gameId) {
    const lifecycleToken = beginGameLifecycle(gameId);
    setIsLoading(true);
    setError("");
    setGameState(null);
    setMessages([]);
    setWorkflowEvents([]);
    setDmThinking(createEmptyDmThinking());
    setActionOptions({ actors: [] });
    setRewriteTarget(null);
    setLevelUpCharacterId("");
    setLevelUpNotice(null);
    setInput("");
    setReplyLengthMessage("");
    setSideTab("party");
    setView("chat");
    let attachedInFlight = false;
    try {
      const state = await loadGame(gameId);
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      attachedInFlight = Boolean(state?.in_flight_turn);
      await syncGame(gameId, state, {
        lifecycleToken,
        statusNotice: attachedInFlight ? "已连接后台进行中的回合，正在同步生成进度…" : "",
      });
    } catch (err) {
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      leaveGame();
      setError(err.message || "读取游戏存档失败。");
    } finally {
      if (!attachedInFlight && isCurrentGameLifecycle(gameId, lifecycleToken)) setIsLoading(false);
    }
  }

  function adjustStat(stat, delta) {
    const currentValue = Number(charDraft.stats?.[stat] || 0);
    const nextValue = currentValue + delta;
    const minimum = Number(pointBuyRules.minimum || 8);
    const maximum = Number(pointBuyRules.maximum || 15);
    if (nextValue < minimum || nextValue > maximum) return;

    const currentCost = POINT_BUY_COSTS[currentValue];
    const nextCost = POINT_BUY_COSTS[nextValue];
    if (
      Number.isFinite(currentCost) &&
      Number.isFinite(nextCost) &&
      delta > 0 &&
      nextCost - currentCost > pointBuyRemaining
    ) {
      return;
    }

    setError("");
    setCharDraft((prev) => ({ ...prev, stats: { ...prev.stats, [stat]: nextValue } }));
  }

  function resetStatsToMinimum() {
    const minimum = Number(pointBuyRules.minimum || 8);
    setError("");
    setCharDraft((prev) => ({
      ...prev,
      stats: Object.fromEntries(STATS.map((stat) => [stat, minimum])),
    }));
  }

  function applyRecommendedStats() {
    setError("");
    setCharDraft((prev) => ({
      ...prev,
      stats: recommendedStatsForClass(prev.class_name),
    }));
  }

  function clearCustomPurchaseCart() {
    setError("");
    setCharDraft((prev) => ({
      ...prev,
      custom_purchase_items: {},
    }));
  }

  function applyAbilityPool(method, pool, rolls = []) {
    const normalizedPool = [...(pool || [])].sort((left, right) => Number(right.score) - Number(left.score));
    const preferredOrder = CLASS_RECOMMENDED_STAT_ORDER[charDraft.class_name] || STATS;
    const assignments = {};
    const stats = {};
    preferredOrder.forEach((stat, index) => {
      const slot = normalizedPool[index];
      if (!slot) return;
      assignments[stat] = slot.slot_id;
      stats[stat] = Number(slot.score);
    });
    setCharDraft((prev) => ({
      ...prev,
      ability_generation_method: method,
      ability_rolls: method === "rolled" ? rolls : [],
      ability_pool: normalizedPool,
      ability_assignments: assignments,
      stats: { ...prev.stats, ...stats },
    }));
  }

  async function setAbilityGenerationMethod(method) {
    setError("");
    if (method === "point_buy") {
      setCharDraft((prev) => ({
        ...prev,
        ability_generation_method: "point_buy",
        ability_rolls: [],
        ability_pool: [],
        ability_assignments: {},
        stats: recommendedStatsForClass(prev.class_name),
      }));
      return;
    }

    try {
      setIsAbilityGenerating(true);
      const result = await generateAbilityScores({ method });
      applyAbilityPool(method, result.pool || [], result.rolls || []);
    } catch (err) {
      setError(err.message || "无法生成属性值，请稍后重试。");
    } finally {
      setIsAbilityGenerating(false);
    }
  }

  function assignAbilitySlot(stat, slotId) {
    setError("");
    setCharDraft((prev) => {
      const assignments = { ...(prev.ability_assignments || {}) };
      const previousSlotId = assignments[stat];
      const previousOwner = STATS.find((candidate) => candidate !== stat && assignments[candidate] === slotId);
      assignments[stat] = slotId;
      if (previousOwner && previousSlotId) assignments[previousOwner] = previousSlotId;
      const poolById = Object.fromEntries((prev.ability_pool || []).map((slot) => [slot.slot_id, slot]));
      const stats = Object.fromEntries(
        STATS.map((name) => [name, Number(poolById[assignments[name]]?.score || 0)]),
      );
      return { ...prev, ability_assignments: assignments, stats };
    });
  }

  function setEquipmentMode(mode) {
    setError("");
    setCharDraft((prev) => ({
      ...prev,
      equipment_mode: mode,
      custom_purchase_items: mode === "custom_purchase" ? prev.custom_purchase_items : {},
    }));
  }

  function setCustomPurchaseQuantity(itemId, quantity) {
    const nextQuantity = Math.max(0, Number(quantity || 0));
    setError("");
    setCharDraft((prev) => {
      const nextItems = { ...(prev.custom_purchase_items || {}) };
      if (nextQuantity <= 0) delete nextItems[itemId];
      else nextItems[itemId] = nextQuantity;
      return { ...prev, custom_purchase_items: nextItems };
    });
  }

  function updatePendingCustomItem(field, value) {
    setError("");
    setCharDraft((prev) => ({
      ...prev,
      custom_pending_item: {
        ...(prev.custom_pending_item || EMPTY_PENDING_ITEM),
        [field]: value,
      },
    }));
  }

  function chooseSpecies(speciesName) {
    const spDef = builder.species.find((s) => s.name === speciesName);
    const fields = spDef?.choice_schema?.fields || [];
    const nextChoices = {};
    for (const field of fields) {
      if (field.kind === "spell_ability") {
        nextChoices[field.key] = field.options?.[0]?.id || "CHA";
      } else if (field.kind === "select" && field.options?.length > 0) {
        nextChoices[field.key] = field.options[0].id;
      }
    }
    setError("");
    setCharDraft((p) => ({
      ...p,
      species: speciesName,
      species_choices: nextChoices,
    }));
  }

  function updateDraftSpeciesChoice(key, value) {
    setError("");
    setCharDraft((p) => {
      const nextChoices = { ...(p.species_choices || {}), [key]: value };
      if (key === "origin_feat") {
        const miOpt = builder.magic_initiate_options?.[value];
        if (miOpt) {
          nextChoices.magic_initiate_ability = miOpt.default_ability || "INT";
          nextChoices.magic_initiate_cantrips = [];
          nextChoices.magic_initiate_spell = "";
        } else {
          delete nextChoices.magic_initiate_ability;
          delete nextChoices.magic_initiate_cantrips;
          delete nextChoices.magic_initiate_spell;
        }
      }
      const nextProf = { ...(p.skill_proficiencies || {}) };
      if ((key === "skill" || key === "keen_senses_skill") && value) {
        delete nextProf[value];
      }
      return {
        ...p,
        species_choices: nextChoices,
        skill_proficiencies: nextProf,
      };
    });
  }

  function updateOriginMagicInitiate(patch) {
    setError("");
    setCharDraft((p) => {
      const prevOrigin = p.feat_choices?.origin || {};
      return {
        ...p,
        feat_choices: {
          ...(p.feat_choices || {}),
          origin: {
            ...prevOrigin,
            feat_id: p.origin_feat,
            ...patch,
          },
        },
      };
    });
  }

  function chooseClass(c) {
    setError("");
    const baseSkills = Object.fromEntries((background?.skill_proficiencies || []).map((skill) => [skill, 1]));
    setCharDraft((p) => ({
      ...p,
      class_name: c.name,
      subclass_id: "",
      subclass_spell_variant: "",
      bonus_spells: [],
      ability_increases: {},
      expertise_skills: [],
      mystic_arcanum: {},
      starter_option_id: c.starter_equipment_options?.[0]?.id || "",
      starter_choice_ids: {},
      equipment_mode: "starter_package",
      custom_purchase_items: {},
      custom_pending_item: { ...EMPTY_PENDING_ITEM },
      stats: recommendedStatsForClass(c.name),
      ability_generation_method: "point_buy",
      ability_rolls: [],
      ability_pool: [],
      ability_assignments: {},
      skill_proficiencies: baseSkills,
      selectedCantrips: [],
      selectedSpells: [],
    }));
    setSpellList([]);
  }

  function chooseBackground(name) {
    const bg = builder.backgrounds.find((x) => x.name === name);
    const nextSkills = Object.fromEntries(
      (classDef?.skill_choices || [])
        .filter((skill) => Number(charDraft.skill_proficiencies?.[skill] || 0) > 0 && !speciesSkills.has(skill))
        .map((skill) => [skill, 1]),
    );
    for (const skill of bg?.skill_proficiencies || []) nextSkills[skill] = 1;
    setError("");
    setCharDraft((p) => {
      const nextSpChoices = { ...(p.species_choices || {}) };
      if (
        p.species === "Human" &&
        nextSpChoices.origin_feat &&
        nextSpChoices.origin_feat === bg?.origin_feat &&
        nextSpChoices.origin_feat !== "Skilled"
      ) {
        nextSpChoices.origin_feat = "";
      }
      if (p.species === "Human" && nextSpChoices.skill && (bg?.skill_proficiencies || []).includes(nextSpChoices.skill)) {
        nextSpChoices.skill = "";
      }
      if (
        p.species === "Elf" &&
        nextSpChoices.keen_senses_skill &&
        (bg?.skill_proficiencies || []).includes(nextSpChoices.keen_senses_skill)
      ) {
        nextSpChoices.keen_senses_skill = "";
      }
      const nextFeatChoices = { ...(p.feat_choices || {}) };
      const bgMiOpt = builder.magic_initiate_options?.[bg?.origin_feat || ""];
      if (bgMiOpt) {
        if (nextFeatChoices.origin?.feat_id !== bg?.origin_feat) {
          nextFeatChoices.origin = {
            feat_id: bg.origin_feat,
            spellcasting_ability: bgMiOpt.default_ability || "WIS",
            cantrips: [],
            spell: "",
          };
        }
      } else {
        delete nextFeatChoices.origin;
      }
      return {
        ...p,
        background_name: name,
        origin_feat: bg?.origin_feat || "",
        species_choices: nextSpChoices,
        feat_choices: nextFeatChoices,
        skill_proficiencies: nextSkills,
        expertise_skills: [],
      };
    });
  }

  function toggleSkill(skill) {
    if (fixedOriginSkills.has(skill)) return;
    const selected = Number(charDraft.skill_proficiencies?.[skill] || 0) > 0;
    const picked = Object.entries(charDraft.skill_proficiencies || {}).filter(
      ([name, rank]) => !fixedOriginSkills.has(name) && Number(rank) > 0 && name !== skill,
    );
    if (!selected && picked.length >= classSkillTarget) {
      return setError(`该职业最多只能额外选择 ${classSkillTarget} 项技能。`);
    }
    setError("");
    setCharDraft((p) => ({
      ...p,
      skill_proficiencies: { ...p.skill_proficiencies, [skill]: selected ? 0 : 1 },
      expertise_skills: selected
        ? (p.expertise_skills || []).filter((name) => name !== skill)
        : p.expertise_skills,
    }));
  }

  function chooseStarterOption(optionId) {
    setError("");
    setCharDraft((p) => ({ ...p, starter_option_id: optionId, starter_choice_ids: {} }));
  }

  function chooseStarterChoice(groupId, optionId) {
    setError("");
    setCharDraft((p) => ({ ...p, starter_choice_ids: { ...p.starter_choice_ids, [groupId]: optionId } }));
  }

  function togglePreparedSpell(spellName) {
    if (!hasLevelOneSpellcasting) {
      setError("当前职业在所选等级没有可准备的法术位。");
      return;
    }

    const selected = charDraft.selectedSpells.includes(spellName);
    if (
      !selected &&
      startingPreparedSpellCount > 0 &&
      charDraft.selectedSpells.length >= startingPreparedSpellCount
    ) {
      setError(
        `${classDef?.name_display || localizeClassName(classDef?.name)} 需要准确选择 ${startingPreparedSpellCount} 个 1 环及以上法术。`,
      );
      return;
    }

    setError("");
    setCharDraft((p) => ({
      ...p,
      selectedSpells: selected
        ? p.selectedSpells.filter((x) => x !== spellName)
        : [...p.selectedSpells, spellName],
    }));
  }

  function toggleCantrip(spellName) {
    if (!hasCantripSelection) {
      setError("当前职业在此构筑中不获得戏法。");
      return;
    }

    const selected = charDraft.selectedCantrips.includes(spellName);
    if (!selected && charDraft.selectedCantrips.length >= startingCantripCount) {
      setError(
        `${classDef?.name_display || localizeClassName(classDef?.name)} 需要准确选择 ${startingCantripCount} 个戏法。`,
      );
      return;
    }

    setError("");
    setCharDraft((p) => ({
      ...p,
      selectedCantrips: selected
        ? p.selectedCantrips.filter((x) => x !== spellName)
        : [...p.selectedCantrips, spellName],
    }));
  }

  function validateCreatorStep(stepIndex) {
    if (!builderReady) return "角色构筑规则尚未加载完成。";

    if (stepIndex === 0) {
      if (!charDraft.name.trim()) return "请先填写角色名称。";
      if (!charDraft.gender_mode) return "请先选择角色性别。";
      if (charDraft.gender_mode === "custom" && !String(charDraft.gender_custom || "").trim()) {
        return "请填写自定义性别内容。";
      }
      if (!charDraft.species) return "请先选择种族。";
      if (!charDraft.background_name) return "请先选择背景。";
      const spFields = selectedSpeciesDef?.choice_schema?.fields || [];
      for (const field of spFields) {
        if (field.required && !String(charDraft.species_choices?.[field.key] || "").trim()) {
          return `请先完成种族特性选择：${field.label}。`;
        }
      }
      const spMiOpt = builder.magic_initiate_options?.[charDraft.species_choices?.origin_feat || ""];
      if (charDraft.species === "Human" && spMiOpt) {
        const cList = charDraft.species_choices?.magic_initiate_cantrips || [];
        if (cList.length !== 2) return `请为人类博才多艺【${spMiOpt.feat_display}】选择 2 道戏法。`;
        if (!String(charDraft.species_choices?.magic_initiate_spell || "").trim()) {
          return `请为人类博才多艺【${spMiOpt.feat_display}】选择 1 道一环法术。`;
        }
      }
      const bgMiOpt = builder.magic_initiate_options?.[charDraft.origin_feat || ""];
      if (bgMiOpt) {
        const origSpec = charDraft.feat_choices?.origin || {};
        if ((origSpec.cantrips || []).length !== 2) {
          return `请为出身背景【${bgMiOpt.feat_display}】选择 2 道戏法。`;
        }
        if (!String(origSpec.spell || "").trim()) {
          return `请为出身背景【${bgMiOpt.feat_display}】选择 1 道一环法术。`;
        }
      }
    }

    if (stepIndex === 1) {
      if (!charDraft.class_name) return "请先选择职业。";
      if (levelProfileLoading || !currentLevelProfile) {
        return levelProfileError || "正在计算当前等级的构筑规则。";
      }
      const coreErrors = (currentLevelProfile.choice_errors || []).filter(
        (text) => !text.includes("玄奥秘法") && !text.includes("额外法术"),
      );
      if (coreErrors.length) return coreErrors[0];
      if ((charDraft.expertise_skills || []).length !== currentLevelProfile.expertise_count) {
        return `请选择 ${currentLevelProfile.expertise_count} 项技能专精。`;
      }
      if (abilityGenerationMethod === "point_buy" && pointBuyRemaining < 0) {
        return "属性购点超出预算，请调低属性。";
      }
      if (!abilityAssignmentComplete) return "请先为六项属性分配完整的属性值。";
      if (selectedClassSkillCount !== classSkillTarget) {
        return `请准确选择 ${classSkillTarget} 项职业技能。`;
      }
    }

    if (stepIndex === 2) {
      if (!classDef) return "请先完成职业选择。";
      if (charDraft.equipment_mode === "starter_package") {
        if (starterOptions.length > 0 && !selectedStarterOption) return "请选择一个起始装备方案。";
        if (!starterChoicesComplete) return "起始装备的子选项还没有选完。";
      }
      if (charDraft.equipment_mode === "custom_purchase" && customPurchaseBudgetGp <= 0) {
        return "当前职业没有可用的自定义购买预算。";
      }
      if (!hasPendingCustomItem && pendingCustomTouched) return "自定义待定装备需要先填写名称。";
      if (hasPendingCustomItem && Number(charDraft.custom_pending_item?.quantity || 0) <= 0) {
        return "自定义待定装备的数量必须大于 0。";
      }
      if (equipmentRemainingGp < 0) {
        return `装备花费超出预算 ${Math.abs(equipmentRemainingGp)} 金币，请减少购买或降低预留预算。`;
      }
    }

    if (stepIndex === 3) {
      if (levelProfileLoading || !currentLevelProfile) return levelProfileError || "等级规则尚未就绪。";
      if (currentLevelProfile.choice_errors?.length) return currentLevelProfile.choice_errors[0];
      if (hasCantripSelection && cantripOptions.length === 0) {
        return "戏法目录还没加载出来，请重新选择职业后再试。";
      }
      if (hasLevelOneSpellcasting && startingPreparedSpellCount > 0 && levelOnePreparedSpells.length === 0) {
        return "已准备法术目录还没加载出来，请重新选择职业后再试。";
      }
      if (!cantripSelectionComplete) return `请准确选择 ${startingCantripCount} 个戏法。`;
      if (!spellSelectionComplete) return `请准确选择 ${startingPreparedSpellCount} 个已准备法术。`;
    }

    return "";
  }

  function goToCreatorStep(nextStep) {
    const clampedStep = Math.max(0, Math.min(CREATOR_STEPS.length - 1, nextStep));
    if (clampedStep > creatorStep) {
      const stepError = validateCreatorStep(creatorStep);
      if (stepError) {
        setError(stepError);
        return;
      }
    }
    setError("");
    setCreatorStep(clampedStep);
  }

  async function saveChar() {
    try {
      for (let stepIndex = 0; stepIndex < CREATOR_STEPS.length - 1; stepIndex += 1) {
        const stepError = validateCreatorStep(stepIndex);
        if (stepError) {
          setError(stepError);
          setCreatorStep(stepIndex);
          return;
        }
      }
      setError("");
      const mergedCreateSkills = { ...(charDraft.skill_proficiencies || {}) };
      for (const spSkill of speciesSkills) {
        mergedCreateSkills[spSkill] = Math.max(1, Number(mergedCreateSkills[spSkill] || 0));
      }
      await saveCharacter({
        name: charDraft.name.trim(),
        gender: resolvedDraftGender,
        appearance: String(charDraft.appearance || "").trim(),
        personality: String(charDraft.personality || "").trim(),
        backstory: String(charDraft.backstory || "").trim(),
        species: charDraft.species,
        species_choices: charDraft.species_choices || {},
        feat_choices: charDraft.feat_choices || {},
        background_name: charDraft.background_name,
        origin_feat: charDraft.origin_feat,
        class_name: charDraft.class_name,
        level: Number(charDraft.level || 1),
        subclass_id: charDraft.subclass_id || "",
        subclass_spell_variant: charDraft.subclass_spell_variant || "",
        bonus_spells: charDraft.bonus_spells || [],
        base_stats: charDraft.stats,
        ability_increases: charDraft.ability_increases || {},
        expertise_skills: charDraft.expertise_skills || [],
        mystic_arcanum: charDraft.mystic_arcanum || {},
        starter_option_id: charDraft.starter_option_id,
        starter_choice_ids: charDraft.starter_choice_ids,
        equipment_mode: charDraft.equipment_mode,
        custom_purchase_items: charDraft.custom_purchase_items,
        custom_pending_item: charDraft.custom_pending_item,
        hp_current: computedHpMax,
        hp_max: computedHpMax,
        stats: charDraft.stats,
        ability_generation_method: abilityGenerationMethod,
        ability_rolls: charDraft.ability_rolls,
        skill_proficiencies: mergedCreateSkills,
        spells: { cantrips: charDraft.selectedCantrips, prepared: charDraft.selectedSpells },
        inventory: [],
      });
      setCharDraft(freshCharacterDraft());
      setCreatorStep(0);
      setSpellList([]);
      setView("home");
      await refreshLobby();
    } catch (err) {
      setError(err.message || "保存角色失败。");
    }
  }

  async function saveMonster() {
    try {
      setError("");
      await saveMonsterTemplate({
        monster_id: monsterDraft.monster_id || undefined,
        name: monsterDraft.name,
        size: monsterDraft.size,
        creature_type: monsterDraft.creature_type,
        alignment: monsterDraft.alignment,
        challenge_rating: monsterDraft.challenge_rating,
        ac: monsterDraft.ac,
        hp_max: monsterDraft.hp_max,
        initiative_bonus: monsterDraft.initiative_bonus,
        speed: monsterDraft.speed,
        notes: monsterDraft.notes,
        traits: parseEntries(monsterDraft.traitsText, "特性"),
        actions: parseEntries(monsterDraft.actionsText, "动作"),
        reactions: parseEntries(monsterDraft.reactionsText, "反应"),
        bonus_actions: parseEntries(monsterDraft.bonusActionsText, "附赠动作"),
      });
      setMonsterDraft({ ...EMPTY_MON });
      await refreshLobby();
    } catch (err) {
      setError(err.message || "保存怪物模板失败。");
    }
  }

  async function openMonster(monsterId) {
    try {
      const m = await loadMonsterTemplate(monsterId);
      setMonsterDraft({
        monster_id: m.monster_id,
        name: m.name,
        size: m.size || "中型",
        creature_type: m.creature_type || "野兽",
        alignment: m.alignment || "无阵营",
        challenge_rating: m.challenge_rating || "1",
        ac: m.ac ?? 10,
        hp_max: m.hp_max ?? 10,
        initiative_bonus: m.initiative_bonus ?? 0,
        speed: m.speed ?? 30,
        notes: m.notes || "",
        traitsText: entriesToText(m.traits),
        actionsText: entriesToText(m.actions),
        reactionsText: entriesToText(m.reactions),
        bonusActionsText: entriesToText(m.bonus_actions),
      });
      setView("monsters");
    } catch (err) {
      setError(err.message || "读取怪物模板失败。");
    }
  }

  async function makeGame() {
    const gameId = newGameId.trim();
    if (!gameId) return setError("请输入游戏存档 ID。");
    if (selectedGameChars.length === 0) return setError("请至少选择一名队伍角色。");
    try {
      setError("");
      const result = await createGame({ game_id: gameId, title: gameId, character_ids: selectedGameChars });
      const lifecycleToken = beginGameLifecycle(gameId);
      setWorkflowEvents([]);
      setRewriteTarget(null);
      setReplyLengthMessage("");
      setSideTab("party");
      setView("chat");
      applyGameSnapshot(result.game_state, result.action_options);
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setInput("");
      await refreshLobby().catch(() => {});
    } catch (err) {
      setError(err.message || "创建游戏失败。");
    }
  }

  async function handleSaveCharacterPersona(characterId, draft) {
    if (!characterId || isPersonaSaving) return false;
    setIsPersonaSaving(true);
    setError("");
    try {
      const result = await updateCharacterPersona(characterId, draft);
      if (result?.character) {
        setSelectedCharacter(result.character);
      }
      await refreshLobby().catch(() => {});
      return true;
    } catch (err) {
      setError(err.message || "保存角色人设失败。");
      return false;
    } finally {
      setIsPersonaSaving(false);
    }
  }

  async function handleToggleStandaloneEquip(characterId, equipPayload) {
    if (!characterId || isEquipSaving) return;
    setIsEquipSaving(true);
    setError("");
    try {
      const result = await toggleStandaloneCharacterEquip(characterId, equipPayload);
      if (result?.character) {
        setSelectedCharacter(result.character);
      }
      await refreshLobby().catch(() => {});
    } catch (err) {
      setError(err.message || "切换装备状态失败。");
    } finally {
      setIsEquipSaving(false);
    }
  }

  function updateAdventureOpeningDraft(key, patch) {
    setAdventureOpeningDrafts((prev) => ({
      ...prev,
      [key]: {
        ...(prev[key] || {}),
        ...patch,
      },
    }));
  }

  async function chooseAdventure(adventureId, options = {}, pendingKey = adventureId) {
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (!gameId || isGameMutationBusy || localActionsLocked || !isCurrentGameLifecycle(gameId, lifecycleToken)) {
      return;
    }
    localTurnMutationRef.current = gameId;
    setIsLoading(true);
    setPendingAdventureId(pendingKey);
    setError("");
    try {
      const result = await selectAdventure(gameId, adventureId, options);
      if (localTurnMutationRef.current === gameId) {
        localTurnMutationRef.current = null;
      }
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      await syncGame(gameId, result.game_state, { lifecycleToken });
    } catch (err) {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setError(err.message || "选择冒险失败。");
    } finally {
      if (localTurnMutationRef.current === gameId) {
        localTurnMutationRef.current = null;
      }
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        setPendingAdventureId(null);
        if (activeInFlightWatchGameRef.current !== gameId) {
          setIsLoading(false);
        }
      }
    }
  }

  function createTurnStreamHandlers(gameId, lifecycleToken) {
    const pushWorkflowEvent = (event) => {
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      if (SHOW_WORKFLOW_TRACE_IN_PLAYER_SESSION) {
        setWorkflowEvents((prev) => [...prev.slice(-29), event]);
      }
      setDmThinking((current) => {
        const previous = current.events[current.events.length - 1];
        if (
          previous?.node_name === event?.node_name &&
          previous?.status === event?.status &&
          previous?.summary === event?.summary
        ) {
          return current;
        }
        return { ...current, events: [...current.events.slice(-11), event] };
      });
    };
    return {
      onEvent: (eventName, data) => {
        if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
        if (eventName === "turn.started") {
          setDmThinking((current) => ({
            ...current,
            startedAt: Date.now(),
            turnUsage: null,
            rollRecords: mergeRollRecords(current.rollRecords, data?.roll_records || []),
          }));
          setMessages((current) =>
            current.map((message) =>
              message.optimistic && message.deliveryState === "sending"
                ? { ...message, deliveryState: "processing", deliveryLabel: "主持处理中…" }
                : message,
            ),
          );
          pushWorkflowEvent({
            node_name: "turn_started",
            status: "started",
            summary: data?.mode === "resume" ? "恢复暂停回合" : "启动新回合",
            metadata: { mode: data?.mode, checkpoint_backend: data?.checkpoint_backend },
          });
        }
        if (eventName === "agent.output.retrying") {
          setDmThinking((current) => ({
            ...current,
            output: current.waitingForModel
              ? current.output.slice(0, current.segmentStart ?? current.output.length)
              : current.output,
            retryMessage: data.message,
            waitingForModel: true,
          }));
        }
        if (eventName === "llm.usage" && data?.turn_usage) {
          setDmThinking((current) => ({
            ...current,
            turnUsage: data.turn_usage,
          }));
        }
        if (eventName === "turn.error") {
          setDmThinking((current) => ({ ...current, status: "error", expanded: false }));
        }
        if (eventName === "turn.finished") {
          setDmThinking((current) => ({
            ...current,
            status: ["error", "failed"].includes(data?.status)
              ? "error"
              : data?.status === "input_required"
                ? "waiting"
                : "completed",
            expanded: false,
          }));
        }
      },
      onAgentOutput: (data, phase) => {
        if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
        setDmThinking((current) => {
          if (phase === "started") {
            const needsSeparator =
              current.segmentCount > 0 && current.output && !current.output.endsWith("\n\n");
            return {
              ...current,
              output: needsSeparator ? `${current.output}\n\n` : current.output,
              segmentCount: current.segmentCount + 1,
              segmentStart: current.output.length,
              waitingForModel: true,
            };
          }
          if (phase === "delta" && data?.text) {
            return { ...current, retryMessage: "", output: `${current.output}${data.text}` };
          }
          if (phase === "completed") return { ...current, waitingForModel: false };
          return current;
        });
      },
      onRoll: (records) => {
        if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
        setDmThinking((current) => ({
          ...current,
          rollRecords: mergeRollRecords(current.rollRecords, records),
        }));
      },
      onResult: (data) => {
        if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
        setDmThinking((current) => ({
          ...current,
          waitingForModel: false,
          status:
            data?.turn_status === "input_required"
              ? "waiting"
              : data?.turn_status === "failed"
                ? "error"
                : "completed",
          expanded: false,
          retryMessage: "",
          errorMessage: data?.turn_status === "failed" ? data.response : "",
          rollRecords: data?.roll_records || [],
          turnUsage: data?.token_usage || current.turnUsage || null,
        }));
      },
      onNode: (node) => {
        if (node?.metadata?.compaction_marker?.after_visible_count > 0) {
          setLiveCompactionMarker(node.metadata.compaction_marker);
        }
        pushWorkflowEvent(node);
      },
      onRag: (data) => {
        const snippetCount = Number(data?.snippet_count || 0);
        pushWorkflowEvent({
          node_name: "rag_completed",
          status: "completed",
          summary: snippetCount > 0 ? `检索到 ${snippetCount} 条规则片段。` : data?.reason || "未触发规则检索。",
          metadata: {
            intent: data?.intent,
            query_count: data?.query_count,
            snippet_count: data?.snippet_count,
            source_count: data?.source_count,
          },
        });
      },
      onTool: (data) => {
        const rawStatus = data?.status || "completed";
        const status = rawStatus === "success" ? "success" : rawStatus === "failed" ? "error" : rawStatus;
        pushWorkflowEvent({
          node_name: "tool_completed",
          status,
          summary: data?.summary || `${data?.tool_name || "tool"} completed.`,
          metadata: { tool_name: data?.tool_name },
        });
      },
      onValidation: (data) => {
        pushWorkflowEvent({
          node_name: "validation_note",
          status: "noted",
          summary: data?.note || "状态校验记录。",
          metadata: {
            note_index: data?.index,
            validator: data?.validator,
            severity: data?.severity,
            action: data?.action,
          },
        });
      },
    };
  }

  function createStreamSession(gameId, baseStateVersion) {
    abortActiveStreamSession("reset");
    const session = {
      controller: new AbortController(),
      gameId,
      baseStateVersion,
      abortedBySync: false,
    };
    activeStreamAbortRef.current = session;
    return session;
  }

  function clearStreamSession(session) {
    if (activeStreamAbortRef.current === session) {
      activeStreamAbortRef.current = null;
    }
  }

  async function recoverTurnAfterDisconnect({
    gameId,
    preTurnStateVersion,
    submittedMessage = "",
    err,
    streamSession,
    lifecycleToken,
  }) {
    if (streamSession?.abortedBySync || err?.abortedExternal) {
      return { handled: true };
    }
    if (err?.turnFailure) {
      return { handled: false };
    }
    let latest;
    try {
      latest = await loadGame(gameId);
    } catch {
      return { handled: false };
    }
    if (!isCurrentGameLifecycle(gameId, lifecycleToken) || !latest) {
      return { handled: true };
    }
    if (latest.in_flight_turn) {
      setError("");
      await syncGame(gameId, latest, {
        lifecycleToken,
        skipInFlightWatch: true,
        statusNotice: "流式连接中断，已切换为后台进度同步，请稍候…",
      });
      await watchInFlightTurn(gameId, latest.in_flight_turn, lifecycleToken, {
        manageLoading: false,
        statusNotice: "流式连接中断，已切换为后台进度同步，请稍候…",
      });
      return { handled: true };
    }
    if (didSubmittedMessageCommit(latest, preTurnStateVersion, submittedMessage)) {
      setError("");
      await syncGame(gameId, latest, { lifecycleToken });
      setDmThinking((current) => ({
        ...current,
        status: latest?.pending_turn ? "waiting" : "completed",
        expanded: false,
        waitingForModel: false,
        retryMessage: "",
        errorMessage: "",
      }));
      return { handled: true };
    }
    if (preTurnStateVersion && latest.state_version && latest.state_version !== preTurnStateVersion) {
      await syncGame(gameId, latest, { lifecycleToken });
      const syncNotice = "检测到存档已有新剧情，已自动同步最新进度；刚才输入的内容已保留在输入框中。";
      setDmThinking((current) => ({
        ...current,
        status: "idle",
        expanded: false,
        waitingForModel: false,
        retryMessage: "",
        errorMessage: "",
      }));
      setError(syncNotice);
      if (submittedMessage) {
        setInput((current) => (current.trim() ? current : submittedMessage));
      }
      return { handled: true };
    }
    return { handled: false };
  }

  async function submitChatMessage(rawMessage, options = {}) {
    const message = String(rawMessage || "").trim();
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (!message || !gameId || isGameMutationBusy || !isCurrentGameLifecycle(gameId, lifecycleToken)) return;
    if (gameState?.campaign?.phase === "adventure_selection") return setError("请先选择冒险。");

    const preTurnStateVersion = String(gameState?.state_version || "");
    const streamSession = createStreamSession(gameId, preTurnStateVersion);
    const optimisticMessageId = `${gameId}-${++optimisticMessageIdRef.current}`;
    // 玩家需要在网络回合开始前确认自己的发言已经进入对话；权威快照返回后会替换这条临时消息。
    setMessages((current) => {
      const settledMessages = current.filter((item) => !item.optimistic);
      return [
        ...settledMessages,
        {
          index: settledMessages.length,
          chatIndex: null,
          role: "user",
          sender: "player",
          text: message,
          optimistic: true,
          optimisticMessageId,
          renderKey: `pending-player-${gameId}-${message}`,
          deliveryState: "sending",
        },
      ];
    });
    setIsLoading(true);
    setError("");
    setWorkflowEvents([]);
    setDmThinking({
      ...createEmptyDmThinking(),
      status: "running",
      expanded: true,
      rollRecords: gameState?.pending_turn?.roll_records || [],
    });
    if (options.clearInput) setInput("");
    try {
      const result = await streamTurn(gameId, message, createTurnStreamHandlers(gameId, lifecycleToken), {
        expectedStateVersion: preTurnStateVersion,
        signal: streamSession.controller.signal,
      });
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      await syncGame(gameId, result.game_state, { lifecycleToken });
    } catch (err) {
      clearStreamSession(streamSession);
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        const recovery = await recoverTurnAfterDisconnect({
          gameId,
          preTurnStateVersion,
          submittedMessage: message,
          err,
          streamSession,
          lifecycleToken,
        });
        if (!recovery.handled && isCurrentGameLifecycle(gameId, lifecycleToken)) {
          setDmThinking((current) => interruptedThinking(current, err));
          setError(err.message || "发送消息失败。");
          setMessages((current) =>
            current.map((item) =>
              item.optimisticMessageId === optimisticMessageId ? { ...item, deliveryState: "failed" } : item,
            ),
          );
          setInput((current) => (current.trim() ? current : message));
        }
      }
    } finally {
      clearStreamSession(streamSession);
      if (isCurrentGameLifecycle(gameId, lifecycleToken) && activeInFlightWatchGameRef.current !== gameId) {
        setDmThinking((current) =>
          current.status === "running" ? { ...current, status: "completed", expanded: false } : current,
        );
        setIsLoading(false);
      }
    }
  }

  async function retryDmMessage(message) {
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (
      message?.sender !== "dm" ||
      !Number.isInteger(message.index) ||
      !gameId ||
      rewriteTarget ||
      isGameMutationBusy ||
      !isCurrentGameLifecycle(gameId, lifecycleToken)
    ) {
      return;
    }

    const hasLaterMessages = messages.some(
      (item) => !item.optimistic && Number.isInteger(item.index) && item.index > message.index,
    );
    if (
      hasLaterMessages &&
      !window.confirm("重试会回到这条主持回复之前，并移除之后的剧情、状态变化和时间线记录。继续？")
    ) {
      return;
    }

    const preTurnStateVersion = String(gameState?.state_version || "");
    const streamSession = createStreamSession(gameId, preTurnStateVersion);
    const retryUiRollback = prepareDmRetryUiRollback(
      {
        messages,
        workflowEvents,
        dmThinking,
      },
      message.index,
    );
    const retryUiSnapshot = retryUiRollback.snapshot;
    setRetryingMessageIndex(message.index);
    setIsLoading(true);
    setError("");
    // 重试在服务端会回到该主持回复之前；前端同步先移除同一回复及其后续展示，避免旧内容和新请求并存。
    setMessages(retryUiRollback.next.messages);
    setWorkflowEvents(retryUiRollback.next.workflowEvents);
    setDmThinking({ ...retryUiRollback.next.dmThinking, status: "running", expanded: true });
    try {
      const result = await retryGameMessage(
        gameId,
        message.index,
        createTurnStreamHandlers(gameId, lifecycleToken),
        {
          expectedStateVersion: preTurnStateVersion,
          signal: streamSession.controller.signal,
        },
      );
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      await syncGame(gameId, result.game_state, {
        lifecycleToken,
      });
    } catch (err) {
      clearStreamSession(streamSession);
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        const recovery = await recoverTurnAfterDisconnect({
          gameId,
          preTurnStateVersion,
          submittedMessage: "",
          err,
          streamSession,
          lifecycleToken,
        });
        if (!recovery.handled && isCurrentGameLifecycle(gameId, lifecycleToken)) {
          // HTTP/网络层失败表示服务端没有返回新的权威快照；恢复被乐观移除的整组回复投影。
          setMessages(retryUiSnapshot.messages);
          setWorkflowEvents(retryUiSnapshot.workflowEvents);
          setDmThinking((current) => interruptedThinking(current, err));
          setError(err.message || "重试本回合失败。请稍后再试。");
        }
      }
    } finally {
      clearStreamSession(streamSession);
      if (isCurrentGameLifecycle(gameId, lifecycleToken) && activeInFlightWatchGameRef.current !== gameId) {
        setIsLoading(false);
        setRetryingMessageIndex(null);
      }
    }
  }

  async function deleteMessageFromHere(message) {
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (!gameId || isGameMutationBusy || !isCurrentGameLifecycle(gameId, lifecycleToken)) return;
    const confirmed = window.confirm("删除会回到这条消息出现之前，并移除后续剧情、状态变化和时间线记录。继续？");
    if (!confirmed) return;

    setIsLoading(true);
    setError("");
    setWorkflowEvents([]);
    try {
      const result = await deleteGameMessage(gameId, message.index);
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      await syncGame(gameId, result.game_state, { lifecycleToken });
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setInput("");
    } catch (err) {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setError(err.message || "删除消息失败。");
    } finally {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setIsLoading(false);
    }
  }

  function startRewriteFromMessage(message) {
    if (message.sender !== "player" || isGameMutationBusy) return;
    setError("");
    setRewriteTarget({ index: message.index, text: message.text, previousInput: input });
    setInput(message.text);
    window.requestAnimationFrame(() => chatInputRef.current?.focus());
  }

  function cancelRewrite() {
    setInput(rewriteTarget?.previousInput || "");
    setRewriteTarget(null);
  }

  async function submitRewriteMessage(rawMessage) {
    const message = String(rawMessage || "").trim();
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (
      !message ||
      !gameId ||
      !rewriteTarget ||
      isGameMutationBusy ||
      !isCurrentGameLifecycle(gameId, lifecycleToken)
    ) {
      return;
    }

    const preTurnStateVersion = String(gameState?.state_version || "");
    const streamSession = createStreamSession(gameId, preTurnStateVersion);
    const targetMessageIndex = rewriteTarget.index;
    const optimisticMessageId = `${gameId}-rewrite-${++optimisticMessageIdRef.current}`;
    const rewriteUiRollback = preparePlayerRewriteUiRollback(
      {
        messages,
        workflowEvents,
        dmThinking,
      },
      targetMessageIndex,
      message,
      optimisticMessageId,
    );
    const rewriteUiSnapshot = rewriteUiRollback.snapshot;
    setIsLoading(true);
    setError("");
    // “重写”确认后立即切断旧分支；服务端仍负责按 rewind snapshot 恢复真正的权威状态。
    setMessages(rewriteUiRollback.next.messages);
    setWorkflowEvents(rewriteUiRollback.next.workflowEvents);
    setDmThinking({ ...rewriteUiRollback.next.dmThinking, status: "running", expanded: true });
    setInput("");
    try {
      const result = await rewriteGameMessage(
        gameId,
        targetMessageIndex,
        message,
        createTurnStreamHandlers(gameId, lifecycleToken),
        {
          expectedStateVersion: preTurnStateVersion,
          signal: streamSession.controller.signal,
        },
      );
      if (!isCurrentGameLifecycle(gameId, lifecycleToken)) return;
      await syncGame(gameId, result.game_state, { lifecycleToken });
    } catch (err) {
      clearStreamSession(streamSession);
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) {
        const recovery = await recoverTurnAfterDisconnect({
          gameId,
          preTurnStateVersion,
          submittedMessage: message,
          err,
          streamSession,
          lifecycleToken,
        });
        if (!recovery.handled && isCurrentGameLifecycle(gameId, lifecycleToken)) {
          // 请求失败时没有可采用的新权威快照，恢复提交前的完整对话和临时投影。
          setMessages(rewriteUiSnapshot.messages);
          setWorkflowEvents(rewriteUiSnapshot.workflowEvents);
          setDmThinking((current) => interruptedThinking(current, err));
          setError(err.message || "重写消息失败。");
          setInput((current) => (current.trim() ? current : message));
        }
      }
    } finally {
      clearStreamSession(streamSession);
      if (isCurrentGameLifecycle(gameId, lifecycleToken) && activeInFlightWatchGameRef.current !== gameId) {
        setIsLoading(false);
      }
    }
  }

  async function sendMessage() {
    if (rewriteTarget) {
      await submitRewriteMessage(input);
      return;
    }
    await submitChatMessage(input, { clearInput: true });
  }

  async function handleLevelUpSuccess(result) {
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    setLevelUpCharacterId("");
    if (result?.summary) {
      setLevelUpNotice({
        summary: result.summary,
        rollRecords: result.roll_records || [],
      });
    }
    if (gameId && result?.game_state) {
      await syncGame(gameId, result.game_state, {
        lifecycleToken,
        actionOptions: result.action_options,
      });
    }
  }

  async function toggleCombatControl(characterId, controller) {
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    if (!gameId || isGameMutationBusy || localActionsLocked) return;
    setIsControlSaving(true);
    try {
      const result = await updateCombatControl(gameId, characterId, controller, gameState.state_version);
      await syncGame(gameId, result.game_state, { lifecycleToken, actionOptions: result.action_options });
    } catch (err) {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setError(err.message || "切换控制失败。");
    } finally {
      setIsControlSaving(false);
    }
  }

  async function handleToggleGameEquip(characterId, equipPayload) {
    if (!activeGameId || !gameState || isEquipSaving) return;
    if (!allowLocalMutation()) return;
    const gameId = activeGameId;
    const lifecycleToken = gameLifecycleRef.current;
    setIsEquipSaving(true);
    setError("");
    try {
      const result = await toggleGameCharacterEquip(gameId, characterId, {
        ...equipPayload,
        state_version: gameState.state_version || "",
      });
      await syncGame(gameId, result.game_state, { lifecycleToken, actionOptions: result.action_options });
    } catch (err) {
      if (isCurrentGameLifecycle(gameId, lifecycleToken)) setError(err.message || "切换装备状态失败。");
    } finally {
      setIsEquipSaving(false);
    }
  }

  async function respondToPendingTurn(response) {
    await submitChatMessage(response);
  }

  function allowLocalMutation() {
    if (!localActionsLocked) return true;
    setError(localActionBlockMessage);
    return false;
  }

  async function createEncounterFromNames() {
    if (!activeGameId || !allowLocalMutation()) return;
    const enemyNames = encounterDraft.enemy_names
      .split("\n")
      .map((name) => name.trim())
      .filter(Boolean);
    if (enemyNames.length === 0) return setError("请至少输入一个敌人名称。");
    try {
      setError("");
      const result = await startEncounter(activeGameId, {
        enemy_names: enemyNames,
        enemy_hp: Number(encounterDraft.enemy_hp || 10),
        enemy_ac: Number(encounterDraft.enemy_ac || 10),
      });
      await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "开始遭遇失败。");
    }
  }

  async function createEncounterFromTemplate() {
    if (!activeGameId || !allowLocalMutation()) return;
    if (!encounterDraft.monster_id) return setError("请选择一个怪物模板。");
    try {
      setError("");
      const result = await spawnEncounterTemplate(activeGameId, {
        monster_id: encounterDraft.monster_id,
        quantity: Number(encounterDraft.quantity || 1),
        custom_name: encounterDraft.custom_name,
        side: encounterDraft.template_side,
        hp_override: encounterDraft.hp_override === "" ? null : Number(encounterDraft.hp_override),
      });
      await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "生成怪物模板遭遇失败。");
    }
  }

  async function addQuickEnemy() {
    if (!activeGameId || !allowLocalMutation()) return;
    if (!encounterDraft.quick_enemy_name.trim()) return setError("请输入敌人名称。");
    try {
      setError("");
      const result = await addEncounterEnemy(activeGameId, {
        name: encounterDraft.quick_enemy_name.trim(),
        hp_max: Number(encounterDraft.quick_enemy_hp || 10),
        ac: Number(encounterDraft.quick_enemy_ac || 10),
        initiative_bonus: Number(encounterDraft.quick_enemy_initiative_bonus || 0),
        side: encounterDraft.quick_enemy_side,
      });
      await syncGame(activeGameId, result.game_state);
      setEncounterDraft((prev) => ({ ...prev, quick_enemy_name: "" }));
    } catch (err) {
      setError(err.message || "添加敌人失败。");
    }
  }

  async function finishEncounter() {
    if (!activeGameId || !allowLocalMutation()) return;
    try {
      setError("");
      const result = await endEncounter(activeGameId);
      await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "结束遭遇失败。");
    }
  }

  async function dropEncounterCombatant(combatantRef) {
    if (!activeGameId || !allowLocalMutation()) return;
    try {
      setError("");
      const result = await removeEncounterCombatant(activeGameId, combatantRef);
      await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "移除单位失败。");
    }
  }

  async function saveEncounterInitiative(combatantRef) {
    if (!activeGameId || !allowLocalMutation()) return;
    try {
      setError("");
      const result = await setEncounterInitiative(
        activeGameId,
        combatantRef,
        Number(initiativeDrafts[combatantRef] || 0),
      );
      await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "设置先攻失败。");
    }
  }

  async function rerollEncounterInitiative(combatantRef) {
    if (!activeGameId || !allowLocalMutation()) return;
    try {
      setError("");
      const result = await rollEncounterInitiative(activeGameId, combatantRef);
      await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "重掷先攻失败。");
    }
  }

  async function runAction(kind) {
    if (!activeGameId || !allowLocalMutation()) return;
    try {
      let result;
      if (kind === "advance") result = await advanceTurn(activeGameId);
      if (kind === "attack") {
        const { attack_name: _attackName, ...payload } = actionDraft.attack;
        result = await attackAction(activeGameId, { ...payload, attack_bonus: Number(payload.attack_bonus) });
      }
      if (kind === "spell") {
        result = await castSpellAction(activeGameId, {
          ...actionDraft.spell,
          slot_level: Number(actionDraft.spell.slot_level || 0),
        });
      }
      if (kind === "skill") {
        result = await skillCheckAction(activeGameId, {
          ...actionDraft.skill,
          dc: Number(actionDraft.skill.dc || 0),
          modifier: actionDraft.skill.modifier === "" ? null : Number(actionDraft.skill.modifier),
        });
      }
      if (kind === "save") {
        result = await savingThrowAction(activeGameId, {
          ...actionDraft.save,
          dc: Number(actionDraft.save.dc || 0),
          modifier: actionDraft.save.modifier === "" ? null : Number(actionDraft.save.modifier),
        });
      }
      if (kind === "item") {
        result = await itemActionRequest(activeGameId, {
          ...actionDraft.item,
          quantity: Number(actionDraft.item.quantity || 1),
        });
      }
      if (result?.game_state) await syncGame(activeGameId, result.game_state);
    } catch (err) {
      setError(err.message || "执行动作失败。");
    }
  }

  const encounter = gameState?.encounter;
  const combatants = encounter?.initiative_order?.map((id) => encounter.combatants[id]).filter(Boolean) || [];
  const timeline = (gameState?.timeline || []).filter(isPlayerVisibleTimelineEvent).slice(-12).reverse();
  const evidenceRecords = gameState?.evidence_records || [];
  const knownWorldEntries = gameState?.known_world || [];
  const partyCharacters = Object.values(gameState?.characters || {});
  const activeCharacterId = gameState?.primary_character_id || partyCharacters[0]?.character_id || "";
  const characterActorById = Object.fromEntries(charActors.map((actor) => [actor.ref, actor]));
  const allActorById = Object.fromEntries((actionOptions?.actors || []).map((actor) => [actor.ref, actor]));
  const companionActors = Object.values(gameState?.scene_actors || {})
    .filter((actor) => actor?.is_companion)
    .map((actor) => ({
      ...actor,
      ref: actor.combatant_id,
      combat_controller:
        allActorById[actor.combatant_id]?.combat_controller ||
        gameState?.combat_controllers?.[actor.combatant_id] ||
        "dm",
      ...(allActorById[actor.combatant_id] || {}),
    }));
  const currentCombatant = encounter?.combatants?.[encounter.current_combatant_id];
  const statusProjectionCurrent = Boolean(gameState && actionOptions?.state_version === gameState.state_version);
  const combatStatusByRef = Object.fromEntries(
    (actionOptions?.actors || []).map((actor) => [actor.ref, actor.status_entries || []]),
  );
  const isCombatantPlayerControlled = (cmb) =>
    Boolean(
      (cmb?.side === "party" &&
        cmb?.linked_character_id &&
        characterActorById[cmb.linked_character_id]?.combat_controller === "player") ||
        (cmb?.is_companion &&
          (allActorById[cmb.combatant_id]?.combat_controller ||
            gameState?.combat_controllers?.[cmb.combatant_id]) === "player"),
    );
  const canCombatantTakeTurnInUi = (cmb) => {
    if (!cmb || Number(cmb.hp_current ?? 0) <= 0 || (cmb.defeat_state || "active") !== "active") {
      return false;
    }
    const incapSet = new Set([
      "incapacitated",
      "unconscious",
      "paralyzed",
      "stunned",
      "petrified",
      "失能",
      "昏迷",
      "昏迷不醒",
      "麻痹",
      "震慑",
      "石化",
    ]);
    return !(cmb.status_effects || []).some((s) => incapSet.has(String(s || "").trim().toLowerCase()));
  };
  const anyCapablePlayerCombatant = Object.values(encounter?.combatants || {}).some(
    (cmb) => isCombatantPlayerControlled(cmb) && canCombatantTakeTurnInUi(cmb),
  );
  const takeoverCandidates = Object.values(encounter?.combatants || {})
    .filter(
      (cmb) =>
        (cmb?.side === "party" || cmb?.side === "ally") &&
        (Boolean(cmb?.linked_character_id) || Boolean(cmb?.is_companion)) &&
        canCombatantTakeTurnInUi(cmb) &&
        !isCombatantPlayerControlled(cmb),
    )
    .map((cmb) => ({
      ref: cmb.linked_character_id || cmb.combatant_id,
      name: cmb.name,
    }));
  const playerDecisionAvailable =
    !encounter?.active ||
    Boolean(isCombatantPlayerControlled(currentCombatant) && canCombatantTakeTurnInUi(currentCombatant));
  const isSessionView = !["home", "new_game", "creator", "characters", "monsters"].includes(view);
  const modelReady = Boolean(llmHealth?.ready);
  const shouldExpandModelPanel = isModelPanelOpen || Boolean(!isLobbyLoading && llmHealth && !llmHealth.ready);

  return (
    <div className={`app-container ${isSessionView ? "is-session-mode" : ""}`}>
      {isSessionView && (
        <header className="session-topbar" aria-label="游戏会话导航">
          <div className="session-topbar-brand">
            <div className="brand">
              <span className="brand-mark">
                <IconD20 size={18} />
              </span>
              <span>DM Agent</span>
            </div>
            <div className="session-topbar-divider" aria-hidden="true" />
            <div className="session-campaign-meta">
              <strong className="session-campaign-title">{gameState?.title || activeGameId}</strong>
              <div className="session-meta-pills">
                <span className="meta-pill">场景：{localizeScene(gameState?.scene || "setup")}</span>
                <span className="meta-pill">回合：{gameState?.turn_number ?? 0}</span>
                {encounter?.active && (
                  <span className="meta-pill meta-pill-combat">
                    <IconSwords size={12} /> 战斗进行中
                  </span>
                )}
              </div>
            </div>
          </div>
          <nav className="menu-items session-nav-actions" aria-label="会话视图切换">
            <TokenUsageMeter
              gameId={activeGameId}
              gameState={gameState}
              liveTurnUsage={dmThinking?.turnUsage}
              isStreaming={isLoading}
              resetDisabled={isGameMutationBusy || localActionsLocked}
              onSyncGameState={(nextState) => syncGame(activeGameId, nextState)}
            />
            <span className="menu-active-info">当前游戏：{activeGameId}</span>
            <button onClick={() => setView("chat")} className={view === "chat" ? "active" : ""}>
              对话
            </button>
            <button onClick={() => setView("status")} className={view === "status" ? "active" : ""}>
              编年史
            </button>
            <button className="btn-danger" onClick={leaveGame}>
              返回主页
            </button>
          </nav>
        </header>
      )}

      <main className="main-content">
        {error && (
          <div className="list-item error-banner" role="alert">
            {error}
          </div>
        )}

        {levelUpCharacterId && gameState?.characters?.[levelUpCharacterId] && (
          <LevelUpModal
            key={`${levelUpCharacterId}-${gameState.characters[levelUpCharacterId].level}`}
            gameId={activeGameId}
            character={gameState.characters[levelUpCharacterId]}
            stateVersion={gameState.state_version || ""}
            onClose={() => setLevelUpCharacterId("")}
            onSuccess={handleLevelUpSuccess}
          />
        )}

        {deleteRequest && (
          <div className="modal-overlay" role="dialog" aria-modal="true" aria-labelledby="delete-confirm-title">
            <div className="modal-content delete-confirm-modal anime-pop">
              <div className="delete-confirm-header">
                <span className="danger-mark">!</span>
                <div>
                  <p className="eyebrow">删除确认 {deleteRequest.step} / 2</p>
                  <h2 id="delete-confirm-title">
                    确认删除{deleteRequest.kind === "game" ? "已保存游戏" : "角色卡模板"}
                  </h2>
                </div>
              </div>
              <p className="delete-confirm-copy">
                即将删除 <strong>{deleteRequest.label}</strong>。这个操作会移除本地保存文件，不能从界面内撤销。
              </p>
              <div className="confirm-step-track" aria-label="删除确认进度">
                {[1, 2].map((step) => (
                  <span key={step} className={`confirm-step ${deleteRequest.step >= step ? "active" : ""}`}>
                    步骤 {step}
                  </span>
                ))}
              </div>
              <div className="btn-row">
                <button
                  type="button"
                  className="btn-text"
                  disabled={deleteRequest.busy}
                  onClick={cancelDeleteRequest}
                >
                  取消
                </button>
                <button
                  type="button"
                  className="btn-danger"
                  disabled={deleteRequest.busy}
                  onClick={confirmDeleteRequest}
                >
                  {deleteRequest.busy
                    ? "正在删除..."
                    : deleteRequest.step < 2
                      ? "第一次确认"
                      : "第二次确认并删除"}
                </button>
              </div>
            </div>
          </div>
        )}

        {view === "home" && (
          <div className="home-container anime-fade-in">
            <section className="lobby-hero">
              <div className="lobby-title-block">
                <div className="eyebrow">
                  <IconCompass size={14} /> DM Agent · 2024 规则编年台
                </div>
                <h1 className="title-hero">D&amp;D 2024 跑团主持台</h1>
                <p className="subtitle">
                  今晚的羊皮卷已经铺开。开启一局新的冒险编年，或先在典藏册中打磨你的角色卡。
                </p>
                <div className="hero-ledger-pills" aria-label="桌面存档概览">
                  <span className="hero-pill">
                    <strong>{games.length}</strong> 局存档战役
                  </span>
                  <span className="hero-pill">
                    <strong>{characters.length}</strong> 张角色模板
                  </span>
                  <span className={`hero-pill ${modelReady ? "is-ready" : "is-warn"}`}>
                    <span className="status-dot" />
                    {activeLlmProfile?.label || "待配置模型"} · {llmConnectionLabel}
                  </span>
                </div>
              </div>
              <div className="card-grid" aria-label="主要操作">
                <button type="button" className="bento-card glow-hover" onClick={() => setView("new_game")}>
                  <div className="card-icon">
                    <IconD20 size={24} />
                  </div>
                  <div className="bento-card-copy">
                    <span className="bento-tag">新战役开桌</span>
                    <h3>新建游戏</h3>
                    <p>开一张新桌，召集已创建的冒险者进入剧幕。</p>
                  </div>
                </button>
                <button type="button" className="bento-card glow-hover" onClick={openCreator}>
                  <div className="card-icon">
                    <IconAdventurer size={22} />
                  </div>
                  <div className="bento-card-copy">
                    <span className="bento-tag">1–20 级构筑</span>
                    <h3>创建角色卡</h3>
                    <p>定下出身、六维属性、起始行装与法术书。</p>
                  </div>
                </button>
                <button type="button" className="bento-card glow-hover" onClick={openCharacterLibrary}>
                  <div className="card-icon">
                    <IconTome size={22} />
                  </div>
                  <div className="bento-card-copy">
                    <span className="bento-tag">名册与卡面</span>
                    <h3>角色卡模板</h3>
                    <p>翻阅已保存冒险者的完整属性、特性与物品栏。</p>
                  </div>
                </button>
              </div>
            </section>

            <ModelSettingsPanel
              isLobbyLoading={isLobbyLoading}
              modelReady={modelReady}
              llmConnectionLabel={llmConnectionLabel}
              llmProfiles={llmProfiles}
              activeLlmProfile={activeLlmProfile}
              editingLlmProfile={editingLlmProfile}
              llmDraft={llmDraft}
              setLlmDraft={setLlmDraft}
              isLlmSaving={isLlmSaving}
              shouldExpandModelPanel={shouldExpandModelPanel}
              setIsModelPanelOpen={setIsModelPanelOpen}
              llmStatusMessage={llmStatusMessage}
              llmHealthMessage={llmHealthMessage}
              onSelectProfile={chooseLlmProfile}
              onEditProfile={editLlmProfile}
              onBeginNewProfile={beginNewLlmProfile}
              onDeleteProfile={removeLlmProfile}
              onSaveConfig={saveLlmConfig}
              onProbeHealth={probeCurrentLlmHealth}
            />

            <section className="lobby-grid">
              <div className="lobby-panel">
                <div className="panel-heading panel-heading-actions">
                  <h3>已保存游戏</h3>
                  <div className="panel-actions">
                    <span>{games.length} 局</span>
                    {games.length > 0 && (
                      <button type="button" className="mini-action" onClick={toggleGameDeleteMode}>
                        {gameDeleteMode ? "完成" : "批量选择"}
                      </button>
                    )}
                  </div>
                </div>
                <div className="scroll-list">
                  {games.length === 0 && <p className="empty-text">还没有已保存的游戏。</p>}
                  {games.map((game) => (
                    <div
                      key={game.game_id}
                      className={`list-item split-list-item ${
                        selectedGameDeleteSet.has(game.game_id) ? "is-selected" : ""
                      }`}
                    >
                      <button
                        type="button"
                        className="list-main-action"
                        aria-pressed={gameDeleteMode ? selectedGameDeleteSet.has(game.game_id) : undefined}
                        onClick={() =>
                          gameDeleteMode ? toggleGameDeleteSelection(game.game_id) : enterGame(game.game_id)
                        }
                      >
                        {gameDeleteMode && (
                          <span
                            className={`selection-box ${
                              selectedGameDeleteSet.has(game.game_id) ? "checked" : ""
                            }`}
                          />
                        )}
                        <span className="icon">
                          <IconD20 size={18} />
                        </span>
                        <span className="list-entry-copy">
                          <strong>{game.title}</strong>
                          <small>
                            {localizeScene(game.scene)}
                            {game.encounter_active ? " · 战斗中" : ""}
                          </small>
                        </span>
                      </button>
                      {!gameDeleteMode && (
                        <button
                          type="button"
                          className="delete-inline"
                          aria-label={`删除游戏 ${game.title || game.game_id}`}
                          title="删除游戏"
                          onClick={() => requestGameDeletion(game)}
                        >
                          删除
                        </button>
                      )}
                    </div>
                  ))}
                  {gameDeleteMode && (
                    <div className="batch-delete-bar">
                      <span>已选择 {selectedGameDeleteCount} 局</span>
                      <button type="button" className="btn-text" onClick={clearGameDeleteSelection}>
                        清空
                      </button>
                      <button type="button" className="btn-secondary" onClick={selectAllGameDeletes}>
                        全选
                      </button>
                      <button
                        type="button"
                        className="btn-danger"
                        disabled={selectedGameDeleteCount === 0}
                        onClick={requestSelectedGameDeletion}
                      >
                        删除所选
                      </button>
                    </div>
                  )}
                </div>
              </div>

              <div className="lobby-panel">
                <div className="panel-heading panel-heading-actions">
                  <h3>角色卡模板</h3>
                  <div className="panel-actions">
                    <span>{characters.length} 张</span>
                    {characters.length > 0 && (
                      <button type="button" className="mini-action" onClick={toggleCharacterDeleteMode}>
                        {characterDeleteMode ? "完成" : "批量选择"}
                      </button>
                    )}
                  </div>
                </div>
                <div className="scroll-list">
                  {characters.length === 0 && (
                    <p className="empty-text">还没有角色卡。先创建一张角色卡，再开局。</p>
                  )}
                  {characters.map((character) => (
                    <div
                      key={character.character_id}
                      className={`list-item split-list-item ${
                        selectedCharacterDeleteSet.has(character.character_id) ? "is-selected" : ""
                      }`}
                    >
                      <button
                        type="button"
                        className="list-main-action"
                        aria-pressed={
                          characterDeleteMode
                            ? selectedCharacterDeleteSet.has(character.character_id)
                            : undefined
                        }
                        onClick={() =>
                          characterDeleteMode
                            ? toggleCharacterDeleteSelection(character.character_id)
                            : openCharacterSheet(character.character_id)
                        }
                      >
                        {characterDeleteMode && (
                          <span
                            className={`selection-box ${
                              selectedCharacterDeleteSet.has(character.character_id) ? "checked" : ""
                            }`}
                          />
                        )}
                        <span className="icon">
                          <IconAdventurer size={18} />
                        </span>
                        <span className="list-entry-copy">
                          <strong>{character.name}</strong>
                          <small>{formatCharacterCardSubtitle(character)}</small>
                        </span>
                      </button>
                      {!characterDeleteMode && (
                        <button
                          type="button"
                          className="delete-inline"
                          aria-label={`删除角色卡 ${character.name}`}
                          title="删除角色卡"
                          onClick={() => requestCharacterDeletion(character)}
                        >
                          删除
                        </button>
                      )}
                    </div>
                  ))}
                  {characterDeleteMode && (
                    <div className="batch-delete-bar">
                      <span>已选择 {selectedCharacterDeleteCount} 张</span>
                      <button type="button" className="btn-text" onClick={clearCharacterDeleteSelection}>
                        清空
                      </button>
                      <button type="button" className="btn-secondary" onClick={selectAllCharacterDeletes}>
                        全选
                      </button>
                      <button
                        type="button"
                        className="btn-danger"
                        disabled={selectedCharacterDeleteCount === 0}
                        onClick={requestSelectedCharacterDeletion}
                      >
                        删除所选
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </section>
          </div>
        )}

        {view === "characters" && (
          <div className="character-library anime-slide-up">
            <header className="library-header">
              <div>
                <p className="eyebrow">角色卡模板</p>
                <h1>玩家角色册</h1>
                <p className="info-text">查看已保存角色的完整卡面，再决定带谁入局。</p>
              </div>
              <div className="btn-row">
                <button className="btn-text" onClick={() => setView("home")}>
                  返回主页
                </button>
                <button className="btn-primary" onClick={openCreator}>
                  创建新角色
                </button>
              </div>
            </header>
            <div className="character-library-layout">
              <aside className="character-roster panel-card">
                <div className="panel-heading panel-heading-actions">
                  <h3>已保存角色</h3>
                  <div className="panel-actions">
                    <span>{characters.length} 张</span>
                    {characters.length > 0 && (
                      <button type="button" className="mini-action" onClick={toggleCharacterDeleteMode}>
                        {characterDeleteMode ? "完成" : "批量选择"}
                      </button>
                    )}
                  </div>
                </div>
                <div className="scroll-list">
                  {characters.length === 0 && (
                    <p className="empty-text">还没有角色卡。先创建一张角色卡，再回来查看。</p>
                  )}
                  {characters.map((character) => (
                    <div
                      key={character.character_id}
                      className={`character-roster-row ${
                        selectedCharacterDeleteSet.has(character.character_id) ? "is-selected" : ""
                      }`}
                    >
                      <button
                        type="button"
                        className={`character-roster-item ${
                          selectedCharacter?.character_id === character.character_id ? "selected" : ""
                        }`}
                        aria-pressed={
                          characterDeleteMode
                            ? selectedCharacterDeleteSet.has(character.character_id)
                            : undefined
                        }
                        onClick={() =>
                          characterDeleteMode
                            ? toggleCharacterDeleteSelection(character.character_id)
                            : openCharacterSheet(character.character_id)
                        }
                      >
                        {characterDeleteMode && (
                          <span
                            className={`selection-box ${
                              selectedCharacterDeleteSet.has(character.character_id) ? "checked" : ""
                            }`}
                          />
                        )}
                        <span className="avatar">
                          <IconAdventurer size={18} />
                        </span>
                        <span>
                          <strong>{character.name}</strong>
                          <small>{formatCharacterCardSubtitle(character)}</small>
                        </span>
                      </button>
                      {!characterDeleteMode && (
                        <button
                          type="button"
                          className="delete-inline roster-delete"
                          aria-label={`删除角色卡 ${character.name}`}
                          title="删除角色卡"
                          onClick={() => requestCharacterDeletion(character)}
                        >
                          删除
                        </button>
                      )}
                    </div>
                  ))}
                  {characterDeleteMode && (
                    <div className="batch-delete-bar">
                      <span>已选择 {selectedCharacterDeleteCount} 张</span>
                      <button type="button" className="btn-text" onClick={clearCharacterDeleteSelection}>
                        清空
                      </button>
                      <button type="button" className="btn-secondary" onClick={selectAllCharacterDeletes}>
                        全选
                      </button>
                      <button
                        type="button"
                        className="btn-danger"
                        disabled={selectedCharacterDeleteCount === 0}
                        onClick={requestSelectedCharacterDeletion}
                      >
                        删除所选
                      </button>
                    </div>
                  )}
                </div>
              </aside>
              <section className="character-sheet-stage">
                {isCharacterLoading ? (
                  <div className="character-sheet-empty">
                    <h2>读取角色卡中...</h2>
                    <p className="info-text">正在从本地存档载入完整角色信息。</p>
                  </div>
                ) : (
                  <CharacterSheetDetail
                    character={selectedCharacter}
                    onSavePersona={handleSaveCharacterPersona}
                    isPersonaSaving={isPersonaSaving}
                    onToggleEquip={handleToggleStandaloneEquip}
                    equipDisabled={isEquipSaving}
                  />
                )}
              </section>
            </div>
          </div>
        )}

        {view === "creator" && (
          <div className="creator-container anime-slide-up">
            <div className="panel-card creator-folio-card">
              <div className="creator-top-toolbar">
                <div>
                  <p className="eyebrow">D&amp;D 2024 角色构筑器</p>
                  <h2>角色构筑</h2>
                </div>
                <button type="button" className="btn-text" onClick={() => setView("home")}>
                  返回主页
                </button>
              </div>

              <div className="step-indicator" role="navigation" aria-label="建卡步骤">
                {CREATOR_STEPS.map((step, index) => (
                  <React.Fragment key={step.id}>
                    <button
                      type="button"
                      className={`step ${creatorStep === index ? "active" : ""} ${creatorStep > index ? "done" : ""}`}
                      onClick={() => goToCreatorStep(index)}
                    >
                      <span className="step-index">{index + 1}</span>
                      <span className="step-label">{step.label}</span>
                    </button>
                    {index < CREATOR_STEPS.length - 1 && <div className="line" />}
                  </React.Fragment>
                ))}
              </div>

              <aside className="creator-live-summary is-sticky-hud" aria-label="当前构筑与点数预算看板">
                <div className="summary-chip">
                  <span>冒险者 / 出身</span>
                  <strong>{charDraft.name.trim() || "未命名"}</strong>
                  <small>
                    {resolvedDraftGender ? `${resolvedDraftGender} · ` : ""}
                    {localizeSpeciesName(charDraft.species)} ·{" "}
                    {background?.name_display || localizeBackgroundName(charDraft.background_name) || "待选背景"}
                  </small>
                </div>
                <div className="summary-chip">
                  <span>职业与体魄</span>
                  <strong>
                    {charDraft.level || 1}级 ·{" "}
                    {classDef?.name_display || localizeClassName(charDraft.class_name) || "待选职业"}
                  </strong>
                  <small>生命上限 {computedHpMax} HP</small>
                </div>
                <button
                  type="button"
                  className={`summary-chip is-interactive ${
                    creatorStep === 1 ? "is-focused" : ""
                  } ${
                    abilityGenerationMethod === "point_buy"
                      ? pointBuyRemaining < 0
                        ? "is-danger"
                        : pointBuyRemaining === 0
                          ? "is-complete"
                          : "is-pending"
                      : abilityAssignmentComplete
                        ? "is-complete"
                        : "is-pending"
                  }`}
                  onClick={() => goToCreatorStep(1)}
                  title="点击前往属性与构筑步骤"
                >
                  <span>属性点数</span>
                  <strong>
                    {abilityGenerationMethod === "point_buy"
                      ? `剩余 ${pointBuyRemaining} / ${pointBuyRules.budget} 点`
                      : ABILITY_METHOD_LABELS[abilityGenerationMethod]}
                  </strong>
                  <small>
                    {abilityGenerationMethod === "point_buy"
                      ? pointBuyRemaining === 0
                        ? "27 点已分配完毕"
                        : pointBuyRemaining > 0
                          ? `已用 ${pointBuySpent} 点，还可加点`
                          : `超出预算 ${Math.abs(pointBuyRemaining)} 点`
                      : `已分配 ${STATS.filter((s) => abilityAssignments[s]).length}/${STATS.length} 项`}
                  </small>
                </button>
                <button
                  type="button"
                  className={`summary-chip is-interactive ${
                    creatorStep === 1 || creatorStep === 3 ? "is-focused" : ""
                  } ${
                    classDef && selectedClassSkillCount === classSkillTarget && cantripSelectionComplete && spellSelectionComplete
                      ? "is-complete"
                      : "is-pending"
                  }`}
                  onClick={() => goToCreatorStep(classDef?.spellcasting_ability && selectedClassSkillCount === classSkillTarget ? 3 : 1)}
                  title="查看技能与法术选择进度"
                >
                  <span>技能 / 法术</span>
                  <strong>
                    {classDef ? `技能 ${selectedClassSkillCount}/${classSkillTarget}` : "待选职业"}
                  </strong>
                  <small>
                    {!classDef
                      ? "选定职业后解锁"
                      : classDef.spellcasting_ability
                        ? `戏法 ${charDraft.selectedCantrips.length}/${startingCantripCount}${
                            startingPreparedSpellCount > 0
                              ? ` · 法术 ${charDraft.selectedSpells.length}/${startingPreparedSpellCount}`
                              : ""
                          }`
                        : `背景另赠 ${backgroundSkills.size} 项熟练`}
                  </small>
                </button>
                <button
                  type="button"
                  className={`summary-chip is-interactive ${
                    creatorStep === 2 ? "is-focused" : ""
                  } ${
                    !classDef
                      ? ""
                      : equipmentRemainingGp < 0
                        ? "is-danger"
                        : "is-gold"
                  }`}
                  onClick={() => goToCreatorStep(2)}
                  title="点击前往起始装备与行商商店"
                >
                  <span>起始金币</span>
                  <strong>
                    {!classDef
                      ? "待选职业"
                      : charDraft.equipment_mode === "custom_purchase"
                        ? `剩余 ${equipmentRemainingGp} 金币`
                        : `随身 ${equipmentRemainingGp} 金币`}
                  </strong>
                  <small>
                    {!classDef
                      ? "按职业决定起始资金"
                      : charDraft.equipment_mode === "custom_purchase"
                        ? `总预算 ${equipmentBudgetGp} · 已购 ${customPurchaseEntries.length + (hasPendingCustomItem ? 1 : 0)} 类`
                        : `标准套装${starterChoicesComplete ? "已选齐" : "待选子项"}`}
                  </small>
                </button>
              </aside>

              {creatorStep === 0 && (
                <>
                  <div className="identity-top-grid">
                    <div className="form-group">
                      <label>角色名</label>
                      <input
                        placeholder="为你的冒险者命名，例如：沐瑞安（同名角色卡也会独立保存）"
                        value={charDraft.name}
                        onChange={(e) => setCharDraft((p) => ({ ...p, name: e.target.value }))}
                      />
                    </div>
                    <div className="form-group">
                      <label>性别</label>
                      <div className="gender-picker" role="group" aria-label="角色性别">
                        {[
                          { id: "男", label: "男" },
                          { id: "女", label: "女" },
                          { id: "custom", label: "自定义" },
                        ].map((option) => (
                          <button
                            type="button"
                            key={option.id}
                            className={charDraft.gender_mode === option.id ? "selected" : ""}
                            aria-pressed={charDraft.gender_mode === option.id}
                            onClick={() => {
                              setError("");
                              setCharDraft((p) => ({ ...p, gender_mode: option.id }));
                            }}
                          >
                            {option.label}
                          </button>
                        ))}
                      </div>
                      {charDraft.gender_mode === "custom" && (
                        <input
                          className="gender-custom-input"
                          maxLength={24}
                          placeholder="请输入自定义性别"
                          aria-label="自定义性别"
                          value={charDraft.gender_custom || ""}
                          onChange={(e) => {
                            setError("");
                            setCharDraft((p) => ({ ...p, gender_custom: e.target.value }));
                          }}
                        />
                      )}
                    </div>
                    <div className="form-group">
                      <label>创建等级</label>
                      <select
                        aria-label="创建等级"
                        value={charDraft.level || 1}
                        onChange={(event) => {
                          const level = Number(event.target.value);
                          setCharDraft((draft) => ({
                            ...draft,
                            level,
                            subclass_id: level >= 3 ? draft.subclass_id : "",
                            ability_increases: {},
                            expertise_skills: [],
                            mystic_arcanum: {},
                            subclass_spell_variant: "",
                            bonus_spells: [],
                            selectedCantrips: [],
                            selectedSpells: [],
                          }));
                        }}
                      >
                        {Array.from({ length: 20 }, (_, index) => index + 1).map((level) => (
                          <option key={level} value={level}>
                            {level} 级
                          </option>
                        ))}
                      </select>
                      <p className="spell-meta">默认1级；升级生命使用固定成长值，装备沿用职业起始方案。</p>
                    </div>
                  </div>
                  <div className="form-group">
                    <label>种族（悬停虚线可查看特性详解）</label>
                    {builder.species.length === 0 ? (
                      renderBuilderLoadState("种族目录")
                    ) : (
                      <>
                        <div className="class-grid">
                          {builder.species.map((species) => {
                            const spTooltip = getSpeciesTooltip(species.name, species);
                            return (
                              <ChoiceButton
                                key={species.id}
                                selected={charDraft.species === species.name}
                                onClick={() => chooseSpecies(species.name)}
                              >
                                <strong>
                                  <DescriptionTooltip
                                    insideButton
                                    label={species.name_display || localizeSpeciesName(species.name)}
                                    metadata={spTooltip.metadata}
                                    description={spTooltip.description}
                                  />
                                </strong>
                                <span className="choice-note">
                                  速度 {species.speed || 30} 尺 · {(species.traits || []).length} 项特性
                                </span>
                              </ChoiceButton>
                            );
                          })}
                        </div>
                        {selectedSpeciesDef && (selectedSpeciesDef.traits || []).length > 0 && (
                          <div className="species-trait-bar">
                            <span className="species-trait-bar-label">
                              {selectedSpeciesDef.name_display || localizeSpeciesName(selectedSpeciesDef.name)}特性：
                            </span>
                            {(selectedSpeciesDef.traits || []).map((rawTrait, idx) => {
                              const displayTrait = selectedSpeciesDef.traits_display?.[idx] || rawTrait;
                              const traitTooltip = getSpeciesTraitTooltip(rawTrait);
                              return (
                                <span key={rawTrait} className="tag">
                                  <DescriptionTooltip
                                    label={traitTooltip.label || displayTrait}
                                    metadata={traitTooltip.metadata}
                                    description={traitTooltip.description}
                                  />
                                </span>
                              );
                            })}
                          </div>
                        )}
                        {(selectedSpeciesDef?.choice_schema?.fields || []).length > 0 && (
                          <div className="species-subchoice-box">
                            {(selectedSpeciesDef.choice_schema.fields || []).map((field) => {
                              const currentVal = charDraft.species_choices?.[field.key] || "";
                              if (field.kind === "origin_feat") {
                                const humanMiOpt = builder.magic_initiate_options?.[currentVal];
                                const humanMiCantrips = charDraft.species_choices?.magic_initiate_cantrips || [];
                                const humanMiSpell = charDraft.species_choices?.magic_initiate_spell || "";
                                const humanMiAbility =
                                  charDraft.species_choices?.magic_initiate_ability ||
                                  humanMiOpt?.default_ability ||
                                  "INT";
                                return (
                                  <div key={field.key} className="species-subchoice-group">
                                    <label>{field.label}</label>
                                    <div className="class-grid">
                                      {(builder.origin_feats || []).map((feat) => {
                                        const isBgDuplicate =
                                          charDraft.origin_feat &&
                                          feat.name === charDraft.origin_feat &&
                                          feat.name !== "Skilled";
                                        const tip = getOriginFeatTooltip(feat.name);
                                        return (
                                          <ChoiceButton
                                            key={feat.id || feat.name}
                                            selected={currentVal === feat.name}
                                            disabled={Boolean(isBgDuplicate)}
                                            onClick={() => updateDraftSpeciesChoice(field.key, feat.name)}
                                          >
                                            <strong>
                                              <DescriptionTooltip
                                                insideButton
                                                label={feat.name_display || tip.label}
                                                metadata={tip.metadata}
                                                description={tip.description}
                                              />
                                            </strong>
                                            <span className="choice-note">
                                              {isBgDuplicate ? "背景已提供" : "额外起源专长"}
                                            </span>
                                          </ChoiceButton>
                                        );
                                      })}
                                    </div>
                                    {humanMiOpt && (
                                      <div className="species-subchoice-box" style={{ marginTop: "0.75rem" }}>
                                        <div className="species-subchoice-group">
                                          <label>{humanMiOpt.feat_display} · 施法属性</label>
                                          <div className="btn-row">
                                            {[
                                              { id: "INT", label: "智力" },
                                              { id: "WIS", label: "感知" },
                                              { id: "CHA", label: "魅力" },
                                            ].map((ab) => (
                                              <button
                                                key={ab.id}
                                                type="button"
                                                className={humanMiAbility === ab.id ? "btn-primary" : "btn-secondary"}
                                                onClick={() =>
                                                  updateDraftSpeciesChoice("magic_initiate_ability", ab.id)
                                                }
                                              >
                                                {ab.label}
                                              </button>
                                            ))}
                                          </div>
                                        </div>
                                        <div className="species-subchoice-group">
                                          <label>
                                            {humanMiOpt.feat_display} · 选择 2 道戏法（已选 {humanMiCantrips.length}/2）
                                          </label>
                                          <div className="class-grid skill-choice-grid">
                                            {(humanMiOpt.cantrips || []).map((sp) => {
                                              const isSel = humanMiCantrips.includes(sp.name);
                                              return (
                                                <ChoiceButton
                                                  key={sp.name}
                                                  className="skill-choice-card"
                                                  selected={isSel}
                                                  disabled={!isSel && humanMiCantrips.length >= 2}
                                                  onClick={() => {
                                                    const next = isSel
                                                      ? humanMiCantrips.filter((x) => x !== sp.name)
                                                      : [...humanMiCantrips, sp.name].slice(0, 2);
                                                    updateDraftSpeciesChoice("magic_initiate_cantrips", next);
                                                  }}
                                                >
                                                  <strong>
                                                    <DescriptionTooltip
                                                      insideButton
                                                      label={sp.name}
                                                      metadata={[sp.casting_time, sp.range, sp.duration].filter(Boolean)}
                                                      description={sp.description}
                                                    />
                                                  </strong>
                                                  <span className="choice-note">{sp.casting_time || "戏法"}</span>
                                                </ChoiceButton>
                                              );
                                            })}
                                          </div>
                                        </div>
                                        <div className="species-subchoice-group">
                                          <label>{humanMiOpt.feat_display} · 选择 1 道常驻一环法术（每长休免费 1 次）</label>
                                          <div className="class-grid skill-choice-grid">
                                            {(humanMiOpt.level1_spells || []).map((sp) => (
                                              <ChoiceButton
                                                key={sp.name}
                                                className="skill-choice-card"
                                                selected={humanMiSpell === sp.name}
                                                onClick={() =>
                                                  updateDraftSpeciesChoice("magic_initiate_spell", sp.name)
                                                }
                                              >
                                                <strong>
                                                  <DescriptionTooltip
                                                    insideButton
                                                    label={sp.name}
                                                    metadata={[sp.casting_time, sp.range, sp.duration].filter(Boolean)}
                                                    description={sp.description}
                                                  />
                                                </strong>
                                                <span className="choice-note">{sp.casting_time || "1环法术"}</span>
                                              </ChoiceButton>
                                            ))}
                                          </div>
                                        </div>
                                      </div>
                                    )}
                                  </div>
                                );
                              }
                              if (field.kind === "skill") {
                                const allowedSkills = field.allowed_skills || [];
                                return (
                                  <div key={field.key} className="species-subchoice-group">
                                    <label>{field.label}</label>
                                    <div className="class-grid skill-choice-grid">
                                      {allowedSkills.map((sk) => {
                                        const inBg = backgroundSkills.has(sk);
                                        const tip = getSkillTooltip(sk, { rank: 1 });
                                        return (
                                          <ChoiceButton
                                            key={sk}
                                            className="skill-choice-card"
                                            selected={currentVal === sk}
                                            disabled={inBg}
                                            onClick={() => updateDraftSpeciesChoice(field.key, sk)}
                                          >
                                            <strong>
                                              <DescriptionTooltip
                                                insideButton
                                                label={tip.label}
                                                metadata={tip.metadata}
                                                description={tip.description}
                                              />
                                            </strong>
                                            <span className="choice-note">
                                              {inBg ? "背景已提供" : tip.metadata?.[0] || "技能熟练"}
                                            </span>
                                          </ChoiceButton>
                                        );
                                      })}
                                    </div>
                                  </div>
                                );
                              }
                              if (field.kind === "spell_ability") {
                                return (
                                  <div key={field.key} className="species-subchoice-group">
                                    <label>{field.label}</label>
                                    <div className="btn-row">
                                      {(field.options || []).map((opt) => (
                                        <button
                                          key={opt.id}
                                          type="button"
                                          className={currentVal === opt.id ? "btn-primary" : "btn-secondary"}
                                          onClick={() => updateDraftSpeciesChoice(field.key, opt.id)}
                                        >
                                          {opt.name_display}
                                        </button>
                                      ))}
                                    </div>
                                  </div>
                                );
                              }
                              return (
                                <div key={field.key} className="species-subchoice-group">
                                  <label>{field.label}</label>
                                  <div className="class-grid">
                                    {(field.options || []).map((opt) => (
                                      <ChoiceButton
                                        key={opt.id}
                                        selected={currentVal === opt.id}
                                        onClick={() => updateDraftSpeciesChoice(field.key, opt.id)}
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
                                            {opt.description.length > 44
                                              ? `${opt.description.slice(0, 44)}…`
                                              : opt.description}
                                          </span>
                                        )}
                                      </ChoiceButton>
                                    ))}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                  <div className="form-group">
                    <label>出身背景（自动赠送 2 项技能熟练与 1 项起源专长）</label>
                    {builder.backgrounds.length === 0 ? (
                      renderBuilderLoadState("背景目录")
                    ) : (
                      <div className="class-grid background-choice-grid">
                        {builder.backgrounds.map((bg) => {
                          const bgTooltip = getBackgroundTooltip(bg);
                          const bgSkillNames = (bg.skill_proficiencies || []).map(localizeSkill).join("、");
                          return (
                            <ChoiceButton
                              key={bg.id}
                              selected={charDraft.background_name === bg.name}
                              onClick={() => chooseBackground(bg.name)}
                            >
                              <strong>
                                <DescriptionTooltip
                                  insideButton
                                  label={bg.name_display || localizeBackgroundName(bg.name)}
                                  metadata={bgTooltip.metadata}
                                  description={bgTooltip.description}
                                />
                              </strong>
                              {bg.origin_feat_display && (
                                <span className="choice-note">专长：{bg.origin_feat_display}</span>
                              )}
                              {bgSkillNames && <span className="choice-note">技能：{bgSkillNames}</span>}
                            </ChoiceButton>
                          );
                        })}
                      </div>
                    )}
                  </div>
                  <div className="form-group">
                    <label>出身收益（起源专长与背景技能）</label>
                    <div className="locked-field origin-benefit-strip">
                      {background ? (
                        <div className="origin-benefit-items">
                          <span>
                            起源专长：
                            <DescriptionTooltip
                              {...getOriginFeatTooltip(background.origin_feat || charDraft.origin_feat)}
                              label={
                                background.origin_feat_display ||
                                localizeOriginFeat(charDraft.origin_feat)
                              }
                            />
                          </span>
                          {(background.skill_proficiencies || []).length > 0 && (
                            <span>
                              赠送技能熟练：
                              {(background.skill_proficiencies || []).map((skill, index) => {
                                const info = getSkillTooltip(skill, { rank: 1, providedByBackground: true });
                                return (
                                  <React.Fragment key={skill}>
                                    {index > 0 && "、"}
                                    <DescriptionTooltip
                                      label={info.label}
                                      metadata={info.metadata}
                                      description={info.description}
                                    />
                                  </React.Fragment>
                                );
                              })}
                            </span>
                          )}
                        </div>
                      ) : (
                        "选择背景后自动获得对应起源专长与两项技能熟练"
                      )}
                    </div>
                    {(() => {
                      const bgMiOpt = builder.magic_initiate_options?.[charDraft.origin_feat || ""];
                      if (!bgMiOpt) return null;
                      const origSpec = charDraft.feat_choices?.origin || {};
                      const selCantrips = origSpec.cantrips || [];
                      const selSpell = origSpec.spell || "";
                      const selAb = origSpec.spellcasting_ability || bgMiOpt.default_ability || "WIS";
                      return (
                        <div className="species-subchoice-box" style={{ marginTop: "0.75rem" }}>
                          <div className="species-subchoice-group">
                            <label>{bgMiOpt.feat_display} · 施法属性</label>
                            <div className="btn-row">
                              {[
                                { id: "INT", label: "智力" },
                                { id: "WIS", label: "感知" },
                                { id: "CHA", label: "魅力" },
                              ].map((ab) => (
                                <button
                                  key={ab.id}
                                  type="button"
                                  className={selAb === ab.id ? "btn-primary" : "btn-secondary"}
                                  onClick={() => updateOriginMagicInitiate({ spellcasting_ability: ab.id })}
                                >
                                  {ab.label}
                                </button>
                              ))}
                            </div>
                          </div>
                          <div className="species-subchoice-group">
                            <label>
                              {bgMiOpt.feat_display} · 选择 2 道戏法（已选 {selCantrips.length}/2）
                            </label>
                            <div className="class-grid skill-choice-grid">
                              {(bgMiOpt.cantrips || []).map((sp) => {
                                const isSel = selCantrips.includes(sp.name);
                                return (
                                  <ChoiceButton
                                    key={sp.name}
                                    className="skill-choice-card"
                                    selected={isSel}
                                    disabled={!isSel && selCantrips.length >= 2}
                                    onClick={() => {
                                      const next = isSel
                                        ? selCantrips.filter((x) => x !== sp.name)
                                        : [...selCantrips, sp.name].slice(0, 2);
                                      updateOriginMagicInitiate({ cantrips: next });
                                    }}
                                  >
                                    <strong>
                                      <DescriptionTooltip
                                        insideButton
                                        label={sp.name}
                                        metadata={[sp.casting_time, sp.range, sp.duration].filter(Boolean)}
                                        description={sp.description}
                                      />
                                    </strong>
                                    <span className="choice-note">{sp.casting_time || "戏法"}</span>
                                  </ChoiceButton>
                                );
                              })}
                            </div>
                          </div>
                          <div className="species-subchoice-group">
                            <label>{bgMiOpt.feat_display} · 选择 1 道常驻一环法术（每长休免费 1 次）</label>
                            <div className="class-grid skill-choice-grid">
                              {(bgMiOpt.level1_spells || []).map((sp) => (
                                <ChoiceButton
                                  key={sp.name}
                                  className="skill-choice-card"
                                  selected={selSpell === sp.name}
                                  onClick={() => updateOriginMagicInitiate({ spell: sp.name })}
                                >
                                  <strong>
                                    <DescriptionTooltip
                                      insideButton
                                      label={sp.name}
                                      metadata={[sp.casting_time, sp.range, sp.duration].filter(Boolean)}
                                      description={sp.description}
                                    />
                                  </strong>
                                  <span className="choice-note">{sp.casting_time || "1环法术"}</span>
                                </ChoiceButton>
                              ))}
                            </div>
                          </div>
                        </div>
                      );
                    })()}
                  </div>

                  <details className="persona-creator-card" open>
                    <summary>
                      <span>人设扮演卷宗（选填 · 酒馆式人物设定）</span>
                      <small>补充外貌、口癖与执念后，DM 会在 NPC 互动与即兴剧情中自然呼应</small>
                    </summary>
                    <div className="persona-creator-body">
                      <div className="dual-grid">
                        <div className="form-group">
                          <label>外貌与衣着特征</label>
                          <textarea
                            className="text-block persona-textarea-compact"
                            placeholder="例如：银白短发，左眉有一道浅疤，斗篷下总挂着一枚褪色铜铃…"
                            value={charDraft.appearance || ""}
                            onChange={(e) => setCharDraft((p) => ({ ...p, appearance: e.target.value }))}
                          />
                        </div>
                        <div className="form-group">
                          <label>性格、举止与说话口癖</label>
                          <textarea
                            className="text-block persona-textarea-compact"
                            placeholder="例如：言辞克制简短，思考时习惯摩挲铜戒；讨厌居高临下的命令口吻…"
                            value={charDraft.personality || ""}
                            onChange={(e) => setCharDraft((p) => ({ ...p, personality: e.target.value }))}
                          />
                        </div>
                      </div>
                      <div className="form-group" style={{ marginBottom: 4 }}>
                        <label>过往背景、秘密或个人执念</label>
                        <textarea
                          className="text-block"
                          placeholder="例如：曾是海港守夜人的学徒，随身带着失踪兄长留下的半截黑铁钥匙，一直在打听沉船之夜的幸存者…"
                          value={charDraft.backstory || ""}
                          onChange={(e) => setCharDraft((p) => ({ ...p, backstory: e.target.value }))}
                        />
                      </div>
                    </div>
                  </details>
                </>
              )}

              {creatorStep === 1 && (
                <>
                  <div className="form-group">
                    <label>职业（悬停虚线可查看定位、生命骰与豁免）</label>
                    {builder.classes.length === 0 ? (
                      renderBuilderLoadState("职业目录")
                    ) : (
                      <div className="class-grid">
                        {builder.classes.map((cls) => {
                          const clsTooltip = getClassTooltip(cls.name, cls);
                          return (
                            <ChoiceButton
                              key={cls.id}
                              selected={charDraft.class_name === cls.name}
                              disabled={isAbilityGenerating}
                              onClick={() => chooseClass(cls)}
                            >
                              <strong>
                                <DescriptionTooltip
                                  insideButton
                                  label={cls.name_display || localizeClassName(cls.name)}
                                  metadata={clsTooltip.metadata}
                                  description={clsTooltip.description}
                                />
                              </strong>
                              {cls.custom_purchase_budget_gp > 0 && (
                                <span className="choice-note">起始预算 {cls.custom_purchase_budget_gp} 金币</span>
                              )}
                            </ChoiceButton>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  <section className="ability-workbench" aria-label="六维属性与点数分配">
                    <div className="ability-workbench-top">
                      <div>
                        <h3>六维属性分配</h3>
                        <p className="spell-meta">
                          当前{" "}
                          <DescriptionTooltip
                            {...getTermTooltip("生命值", `生命上限 ${computedHpMax} HP`)}
                          />{" "}
                          （由职业生命骰与体质调整值实时计算）
                        </p>
                      </div>
                      <div className="ability-method-picker" role="group" aria-label="属性生成方式">
                        {Object.entries(ABILITY_METHOD_LABELS).map(([method, label]) => (
                          <button
                            type="button"
                            key={method}
                            className={abilityGenerationMethod === method ? "selected" : ""}
                            aria-pressed={abilityGenerationMethod === method}
                            disabled={!classDef || isAbilityGenerating}
                            onClick={() => abilityGenerationMethod !== method && setAbilityGenerationMethod(method)}
                          >
                            {label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {abilityGenerationMethod === "point_buy" ? (
                      <>
                        <div
                          className={`point-buy-banner ${
                            pointBuyRemaining < 0
                              ? "is-over"
                              : pointBuyRemaining === 0
                                ? "is-complete"
                                : "is-available"
                          }`}
                          role="status"
                          aria-live="polite"
                        >
                          <div className="point-buy-metrics">
                            <div className="point-buy-primary">
                              <span>剩余可用属性点</span>
                              <strong>
                                {pointBuyRemaining} <small>/ {pointBuyRules.budget} 点</small>
                              </strong>
                            </div>
                            <div className="point-buy-secondary">
                              <span>已消耗 {pointBuySpent} 点 · 范围 {pointBuyRules.minimum}–{pointBuyRules.maximum}（14–15 每级需 2 点）</span>
                              <div className="budget-progress-track" aria-hidden="true">
                                <div
                                  className="budget-progress-fill"
                                  style={{
                                    width: `${Math.min(
                                      100,
                                      Math.max(0, Math.round((pointBuySpent / Number(pointBuyRules.budget || 27)) * 100)),
                                    )}%`,
                                  }}
                                />
                              </div>
                            </div>
                          </div>
                          <div className="point-buy-actions">
                            <button
                              type="button"
                              className="btn-secondary"
                              onClick={resetStatsToMinimum}
                              title="将六项属性全部归回 8 点，释放全部 27 点自由加点"
                            >
                              全部重置为 8（释放 27 点）
                            </button>
                            <button
                              type="button"
                              className="btn-secondary"
                              onClick={applyRecommendedStats}
                              title="按当前所选职业的主属性优先级一键分配 27 点"
                            >
                              按职业推荐分配
                            </button>
                          </div>
                        </div>

                        <div className="stats-editor">
                          {STATS.map((stat) => {
                            const currentVal = Number(charDraft.stats[stat] ?? 10);
                            const minVal = Number(pointBuyRules.minimum || 8);
                            const maxVal = Number(pointBuyRules.maximum || 15);
                            const currentCost = POINT_BUY_COSTS[currentVal] ?? 0;
                            const nextCost = POINT_BUY_COSTS[currentVal + 1];
                            const stepCost = Number.isFinite(nextCost) ? nextCost - currentCost : null;
                            const canDecrease = currentVal > minVal;
                            const canIncrease =
                              currentVal < maxVal && Number.isFinite(stepCost) && stepCost <= pointBuyRemaining;
                            const abilityInfo = getAbilityTooltip(stat, { score: currentVal });

                            return (
                              <div key={stat} className="stat-card">
                                <div className="stat-card-head">
                                  <span className="stat-name">
                                    <DescriptionTooltip
                                      label={abilityInfo.label}
                                      metadata={abilityInfo.metadata}
                                      description={abilityInfo.description}
                                    />
                                  </span>
                                  <span className="stat-spent-badge">已耗 {currentCost} 点</span>
                                </div>
                                <div className="stat-row">
                                  <button
                                    type="button"
                                    disabled={!canDecrease}
                                    aria-label={`降低${abilityInfo.label}`}
                                    onClick={() => adjustStat(stat, -1)}
                                  >
                                    −
                                  </button>
                                  <span className="stat-val">
                                    {currentVal}
                                    <small className="stat-mod-inline">
                                      {formatAbilityModifier(currentVal)}
                                    </small>
                                  </span>
                                  <button
                                    type="button"
                                    disabled={!canIncrease}
                                    aria-label={`提高${abilityInfo.label}`}
                                    title={
                                      currentVal >= maxVal
                                        ? `购点上限为 ${maxVal}`
                                        : !canIncrease
                                          ? `剩余点数不足（升至 ${currentVal + 1} 需 ${stepCost} 点）`
                                          : `消耗 ${stepCost} 点升至 ${currentVal + 1}`
                                    }
                                    onClick={() => adjustStat(stat, 1)}
                                  >
                                    +
                                  </button>
                                </div>
                                <div className="stat-card-foot">
                                  {currentVal >= maxVal
                                    ? `已达购点上限 ${maxVal}`
                                    : stepCost <= pointBuyRemaining
                                      ? `下一级 +1 需 ${stepCost} 点`
                                      : `差 ${stepCost - pointBuyRemaining} 点可升至 ${currentVal + 1}`}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </>
                    ) : (
                      <>
                        <div className="ability-pool-header">
                          <span>
                            {abilityGenerationMethod === "rolled" ? "本次 4d6 去最低骰池" : "标准数组（15 / 14 / 13 / 12 / 10 / 8）"}
                          </span>
                          {abilityGenerationMethod === "rolled" && (
                            <button
                              type="button"
                              className="btn-secondary"
                              disabled={isAbilityGenerating}
                              onClick={() => setAbilityGenerationMethod("rolled")}
                            >
                              {isAbilityGenerating ? "掷骰中…" : "重新掷骰"}
                            </button>
                          )}
                        </div>
                        <div className="ability-pool" aria-live="polite">
                          {abilityPool.map((slot) => (
                            <div key={slot.slot_id} className="ability-pool-slot">
                              {slot.dice?.length > 0 ? (
                                slot.dice.map((die, index) => (
                                  <span
                                    key={`${slot.slot_id}-${index}`}
                                    className={index === slot.dropped_index ? "dropped" : ""}
                                  >
                                    {die}
                                  </span>
                                ))
                              ) : (
                                <span>{slot.score}</span>
                              )}
                              {slot.dice?.length > 0 && <strong>= {slot.score}</strong>}
                            </div>
                          ))}
                        </div>
                        <div className="stats-editor ability-assignment-editor">
                          {STATS.map((stat) => {
                            const abilityInfo = getAbilityTooltip(stat, { score: charDraft.stats[stat] });
                            return (
                              <label key={stat} className="ability-assignment-row">
                                <span className="stat-name">
                                  <DescriptionTooltip
                                    label={abilityInfo.label}
                                    metadata={abilityInfo.metadata}
                                    description={abilityInfo.description}
                                  />
                                </span>
                                <select
                                  value={abilityAssignments[stat] || ""}
                                  onChange={(event) => assignAbilitySlot(stat, event.target.value)}
                                >
                                  {abilityPool.map((slot, index) => (
                                    <option key={slot.slot_id} value={slot.slot_id}>
                                      {slot.score} · 第 {index + 1} 组
                                    </option>
                                  ))}
                                </select>
                                <strong>
                                  {charDraft.stats[stat]}{" "}
                                  <small className="stat-mod-inline">
                                    {formatAbilityModifier(charDraft.stats[stat])}
                                  </small>
                                </strong>
                              </label>
                            );
                          })}
                        </div>
                      </>
                    )}
                  </section>

                  {classDef && (
                    <LevelBuildChoices
                      profile={
                        currentLevelProfile ||
                        (levelProfile?.value.class_name === charDraft.class_name &&
                        levelProfile.value.level === Number(charDraft.level || 1)
                          ? levelProfile.value
                          : null)
                      }
                      draft={charDraft}
                      setDraft={setCharDraft}
                      loading={levelProfileLoading}
                      error={levelProfileError}
                      formatSkill={localizeSkill}
                      formatStat={localizeStat}
                      extraProficientSkills={Array.from(fixedOriginSkills)}
                    />
                  )}

                  <div className="form-group" style={{ marginTop: 24 }}>
                    <div className="section-heading-bar">
                      <label style={{ marginBottom: 0 }}>职业技能（悬停虚线查看每项技能适用检定）</label>
                      {classDef && (
                        <span
                          className={`counter-pill ${
                            selectedClassSkillCount === classSkillTarget ? "is-complete" : "is-pending"
                          }`}
                        >
                          已选 {selectedClassSkillCount} / {classSkillTarget} 项
                          {selectedClassSkillCount < classSkillTarget
                            ? `（还需选 ${classSkillTarget - selectedClassSkillCount} 项）`
                            : "（已选满）"}
                        </span>
                      )}
                    </div>
                    {!classDef ? (
                      <p className="info-text">先选择职业，才能分配职业技能。</p>
                    ) : (
                      <>
                        {backgroundSkills.size > 0 && (
                          <p className="spell-meta" style={{ marginTop: 6 }}>
                            背景已自动赋予熟练：
                            {Array.from(backgroundSkills).map((skill, idx) => {
                              const mod = computeSkillModifier(
                                currentLevelProfile?.stats || charDraft.stats,
                                skill,
                                1,
                                charDraft.level || 1,
                                charDraft.class_name,
                              );
                              const info = getSkillTooltip(skill, {
                                rank: 1,
                                modifier: mod,
                                providedByBackground: true,
                              });
                              return (
                                <React.Fragment key={skill}>
                                  {idx > 0 && "、"}
                                  <DescriptionTooltip
                                    label={`${info.label} (${formatSigned(mod)})`}
                                    metadata={info.metadata}
                                    description={info.description}
                                  />
                                </React.Fragment>
                              );
                            })}
                          </p>
                        )}
                        <div className="class-grid skill-choice-grid" style={{ marginTop: 10 }}>
                          {(classDef?.skill_choices || []).map((skill) => {
                            const providedByBackground = backgroundSkills.has(skill);
                            const providedBySpecies = speciesSkills.has(skill);
                            const providedByOrigin = providedByBackground || providedBySpecies;
                            const selected = Number(charDraft.skill_proficiencies[skill] || 0) > 0 || providedByOrigin;
                            const isExpertise = (charDraft.expertise_skills || []).includes(skill);
                            const rank = isExpertise ? 2 : selected ? 1 : 0;
                            const effectiveStats = currentLevelProfile?.stats || charDraft.stats;
                            const mod = computeSkillModifier(
                              effectiveStats,
                              skill,
                              rank,
                              charDraft.level || 1,
                              charDraft.class_name,
                            );
                            const skillInfo = getSkillTooltip(skill, {
                              rank,
                              modifier: mod,
                              providedByBackground,
                            });

                            return (
                              <ChoiceButton
                                key={skill}
                                className="skill-choice-card"
                                selected={selected}
                                disabled={providedByOrigin}
                                onClick={() => toggleSkill(skill)}
                              >
                                <strong>
                                  <DescriptionTooltip
                                    insideButton
                                    label={skillInfo.label}
                                    metadata={skillInfo.metadata}
                                    description={skillInfo.description}
                                  />
                                </strong>
                                <span className="choice-note">
                                  {providedByBackground
                                    ? `背景已提供 · ${formatSigned(mod)}`
                                    : providedBySpecies
                                      ? `种族已提供 · ${formatSigned(mod)}`
                                      : `${skillInfo.metadata[0]?.replace("关联属性：", "") || ""} · ${formatSigned(mod)}`}
                                </span>
                              </ChoiceButton>
                            );
                          })}
                        </div>
                      </>
                    )}
                  </div>
                </>
              )}

              {creatorStep === 2 && (
                <>
                  <div className="form-group">
                    <label>起始行装获取方式</label>
                    {!classDef ? (
                      <p className="info-text">先选择职业，才能设置起始装备或进入起始行商商店。</p>
                    ) : (
                      <div className="class-grid dual-mode-grid">
                        <ChoiceButton
                          selected={charDraft.equipment_mode === "starter_package"}
                          onClick={() => setEquipmentMode("starter_package")}
                        >
                          <strong>标准职业套装</strong>
                          <p className="spell-meta">按职业推荐行装一键配发，附带起始零钱</p>
                        </ChoiceButton>
                        <ChoiceButton
                          selected={charDraft.equipment_mode === "custom_purchase"}
                          onClick={() => setEquipmentMode("custom_purchase")}
                        >
                          <strong>行商自购商店（120+ 装备）</strong>
                          <p className="spell-meta">
                            持 {formatGoldLine(customPurchaseBudgetGp)} 自由选购武器、护甲、药水与工具
                          </p>
                        </ChoiceButton>
                      </div>
                    )}
                  </div>

                  {classDef && charDraft.equipment_mode === "starter_package" && (
                    <div className="starter-package-workbench">
                      <div>
                        <div className="form-group">
                          <label>起始装备包</label>
                          {starterOptions.length === 0 ? (
                            <p className="info-text">当前职业还没有起始装备包元数据。</p>
                          ) : (
                            <div className="class-grid">
                              {starterOptions.map((option) => (
                                <ChoiceButton
                                  key={option.id}
                                  selected={selectedStarterOption?.id === option.id}
                                  onClick={() => chooseStarterOption(option.id)}
                                >
                                  <strong>{option.label_display || option.label}</strong>
                                  <p className="spell-meta">附带 {formatGoldLine(option.gold_gp)}</p>
                                  {(option.description_display || option.description) && (
                                    <span className="choice-note">
                                      {option.description_display || option.description}
                                    </span>
                                  )}
                                </ChoiceButton>
                              ))}
                            </div>
                          )}
                        </div>
                        {starterChoiceGroups.map((group) => (
                          <div key={group.id} className="form-group">
                            <label>{group.label_display || group.label}</label>
                            <p className="info-text">{group.description_display || group.description}</p>
                            <div className="class-grid" style={{ marginTop: 12 }}>
                              {(group.options || []).map((option) => (
                                <ChoiceButton
                                  key={option.id}
                                  selected={charDraft.starter_choice_ids[group.id] === option.id}
                                  onClick={() => chooseStarterChoice(group.id, option.id)}
                                >
                                  <strong>{option.label_display || option.label}</strong>
                                </ChoiceButton>
                              ))}
                            </div>
                          </div>
                        ))}
                      </div>

                      <aside className="builder-preview-card starter-package-preview">
                        <div className="shop-cart-header">
                          <div>
                            <h3>套装行囊与金币清单</h3>
                            <span className="shop-cart-subtitle">
                              {selectedStarterOption?.label_display || selectedStarterOption?.label || "标准套装"}
                            </span>
                          </div>
                          <span className="shop-price-tag">{formatGoldLine(equipmentRemainingGp)}</span>
                        </div>
                        {finalEquipmentPreview.length === 0 ? (
                          <p className="info-text">该方案不附带预设装备，全部以金币发放。</p>
                        ) : (
                          <div className="timeline-list">
                            {finalEquipmentPreview.map((item, index) => (
                              <div key={`${item.name}-${index}`} className="timeline-item">
                                <div className="timeline-summary">
                                  <DescriptionTooltip
                                    label={item.name_display || item.name}
                                    description={
                                      item.description_display || item.description || item.notes_display || item.notes
                                    }
                                  />
                                </div>
                                <div className="timeline-content">
                                  {formatEquipmentLine(item) || localizeEquipmentType(item.type)}
                                </div>
                                {(item.notes_display || item.notes) && (
                                  <div className="timeline-content">{item.notes_display || item.notes}</div>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                        <div className="shop-cart-footer" style={{ marginTop: 12 }}>
                          <div className="shop-cart-footer-row is-balance">
                            <span>随身入袋金币</span>
                            <strong>{formatGoldLine(equipmentRemainingGp)}</strong>
                          </div>
                        </div>
                      </aside>
                    </div>
                  )}

                  {classDef && charDraft.equipment_mode === "custom_purchase" && (
                    <EquipmentShopWorkbench
                      items={equipmentShopItems}
                      quantities={charDraft.custom_purchase_items}
                      onQuantityChange={setCustomPurchaseQuantity}
                      onClearCart={clearCustomPurchaseCart}
                      budgetGp={equipmentBudgetGp}
                      spentGp={equipmentSpentGp}
                      remainingGp={equipmentRemainingGp}
                      pendingItem={charDraft.custom_pending_item}
                      hasPendingItem={hasPendingCustomItem}
                      pendingTouched={pendingCustomTouched}
                      onUpdatePendingItem={updatePendingCustomItem}
                    />
                  )}
                </>
              )}

              {creatorStep === 3 && (
                <>
                  <div className="builder-preview-grid">
                    <div className="builder-preview-card">
                      <h3>职业资源</h3>
                      {!classDef ? (
                        <p className="info-text">选择职业后即可预览所选等级的资源。</p>
                      ) : starterResources.length === 0 ? (
                        <p className="info-text">当前职业没有可追踪的职业资源。</p>
                      ) : (
                        <div className="timeline-list">
                          {starterResources.map(([name, resource]) => (
                            <div key={name} className="timeline-item">
                              <div className="timeline-summary">
                                <DescriptionTooltip
                                  label={resource.display_name || localizeClassResource(name)}
                                  description={
                                    resource.rules_text_display ||
                                    resource.rules_text ||
                                    resource.description_display ||
                                    resource.description
                                  }
                                  metadata={[resource.rules_source].filter(Boolean)}
                                />{" "}
                                · {resource.current_value}/{resource.max_value}
                              </div>
                              <div className="timeline-content">
                                恢复方式：
                                <DescriptionTooltip
                                  {...getTermTooltip(
                                    formatResourceRecovery(resource),
                                    formatResourceRecovery(resource),
                                  )}
                                />
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="builder-preview-card">
                      <h3>起始法术位</h3>
                      {!classDef ? (
                        <p className="info-text">选择职业后即可预览所选等级的法术位。</p>
                      ) : !classDef.spellcasting_ability ? (
                        <p className="info-text">当前职业起始时不具备施法能力。</p>
                      ) : startingSpellSlots.length === 0 ? (
                        <div>
                          <p className="info-text">该职业在所选等级没有可用法术位。</p>
                          <p className="spell-meta">
                            施法属性：
                            <DescriptionTooltip
                              {...getAbilityTooltip(classDef.spellcasting_ability)}
                            />{" "}
                            · 方式：
                            <DescriptionTooltip
                              {...getTermTooltip(localizeSpellcastingMode(classDef.spellcasting_mode))}
                            />
                          </p>
                        </div>
                      ) : (
                        <div>
                          <p className="spell-meta">
                            施法属性：
                            <DescriptionTooltip
                              {...getAbilityTooltip(classDef.spellcasting_ability)}
                            />{" "}
                            · 方式：
                            <DescriptionTooltip
                              {...getTermTooltip(localizeSpellcastingMode(classDef.spellcasting_mode))}
                            />
                          </p>
                          <div className="timeline-list">
                            {startingSpellSlots.map((slot) => (
                              <div key={slot[0]} className="timeline-item">
                                <div className="timeline-summary">{formatSpellSlotLine(slot)}</div>
                                <div className="timeline-content">
                                  {charDraft.class_name === "Warlock"
                                    ? "契约法术位：短休或长休后恢复。"
                                    : "长休后恢复全部法术位。"}
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="form-group">
                    <div className="section-heading-bar">
                      <label style={{ marginBottom: 0 }}>戏法（悬停虚线查看法术全文与戏法强化）</label>
                      {hasCantripSelection && (
                        <span
                          className={`counter-pill ${
                            cantripSelectionComplete ? "is-complete" : "is-pending"
                          }`}
                        >
                          已选 {charDraft.selectedCantrips.length} / {startingCantripCount}
                        </span>
                      )}
                    </div>
                    {!classDef?.spellcasting_ability ? (
                      <p className="info-text">当前职业在此构筑器中没有施法能力。</p>
                    ) : !hasCantripSelection ? (
                      <p className="info-text">当前职业在所选等级不获得戏法。</p>
                    ) : (
                      <div>
                        <p className="spell-meta">需要选择 {startingCantripCount} 个戏法。</p>
                        {cantripOptions.length === 0 ? (
                          <p className="info-text">当前职业没有可用的戏法列表。</p>
                        ) : (
                          <div className="spell-grid">
                            {cantripOptions.map((spell) => {
                              const spellTip = getSpellTooltipProps(spell);
                              return (
                                <SpellChoiceButton
                                  key={spell.id || spell.name}
                                  selected={charDraft.selectedCantrips.includes(spell.name)}
                                  onClick={() => toggleCantrip(spell.name)}
                                >
                                  <h4>
                                    <DescriptionTooltip
                                      insideButton
                                      label={localizeName(spell)}
                                      metadata={spellTip.metadata}
                                      description={spellTip.description}
                                      extra={spellTip.extra}
                                    />
                                  </h4>
                                  <p className="spell-meta">
                                    戏法 · {spell.school_display || spell.school}
                                    {spell.casting_time ? ` · ${spell.casting_time}` : ""}
                                  </p>
                                </SpellChoiceButton>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                  <div className="form-group">
                    <div className="section-heading-bar">
                      <label style={{ marginBottom: 0 }}>已准备法术（悬停虚线查看法术全文与升环效果）</label>
                      {hasLevelOneSpellcasting && startingPreparedSpellCount > 0 && (
                        <span
                          className={`counter-pill ${
                            spellSelectionComplete ? "is-complete" : "is-pending"
                          }`}
                        >
                          已选 {charDraft.selectedSpells.length} / {startingPreparedSpellCount}
                        </span>
                      )}
                    </div>
                    {currentLevelProfile?.bonus_spell_count > 0 && (
                      <div className="form-group">
                        <label>逸闻学院额外法术 · 选择2项</label>
                        {[0, 1].map((index) => (
                          <select
                            key={index}
                            aria-label={`逸闻学院额外法术${index + 1}`}
                            value={charDraft.bonus_spells?.[index] || ""}
                            onChange={(event) =>
                              setCharDraft((draft) => {
                                const choices = [...(draft.bonus_spells || ["", ""])];
                                choices[index] = event.target.value;
                                return { ...draft, bonus_spells: choices };
                              })
                            }
                          >
                            <option value="">请选择</option>
                            {currentLevelProfile.bonus_spell_options.map((spell) => (
                              <option key={spell.name} value={spell.name}>
                                {spell.level}环 · {localizeName(spell)}
                              </option>
                            ))}
                          </select>
                        ))}
                      </div>
                    )}
                    {(currentLevelProfile?.forced_spells?.length > 0 ||
                      currentLevelProfile?.forced_cantrips?.length > 0) && (
                      <p className="info-text">
                        职业自动获得（不占选择名额）：
                        <SpellNames
                          names={[
                            ...(currentLevelProfile.forced_cantrips || []),
                            ...(currentLevelProfile.forced_spells || []),
                          ]}
                          options={spellList}
                        />
                      </p>
                    )}
                    {(currentLevelProfile?.arcanum_levels || []).map((level) => (
                      <div className="form-group" key={level}>
                        <label>{level}环玄奥秘法</label>
                        <select
                          aria-label={`${level}环玄奥秘法`}
                          value={charDraft.mystic_arcanum?.[level] || ""}
                          onChange={(event) =>
                            setCharDraft((draft) => ({
                              ...draft,
                              mystic_arcanum: { ...draft.mystic_arcanum, [level]: event.target.value },
                            }))
                          }
                        >
                          <option value="">请选择</option>
                          {spellList
                            .filter((spell) => spell.level === level)
                            .map((spell) => (
                              <option key={spell.name} value={spell.name}>
                                {localizeName(spell)}
                              </option>
                            ))}
                        </select>
                      </div>
                    ))}
                    {!classDef?.spellcasting_ability ? (
                      <p className="info-text">当前职业在此构筑器中没有施法能力。</p>
                    ) : !hasLevelOneSpellcasting ? (
                      <p className="info-text">当前职业在所选等级没有可准备的法术位。</p>
                    ) : (
                      <div>
                        <p className="spell-meta">需要选择 {startingPreparedSpellCount} 个 1 环及以上法术。</p>
                        {levelOnePreparedSpells.length === 0 ? (
                          <p className="info-text">当前职业没有可用的 1 环及以上法术列表。</p>
                        ) : (
                          <div className="spell-grid">
                            {levelOnePreparedSpells.map((spell) => {
                              const spellTip = getSpellTooltipProps(spell);
                              return (
                                <SpellChoiceButton
                                  key={spell.id || spell.name}
                                  selected={charDraft.selectedSpells.includes(spell.name)}
                                  onClick={() => togglePreparedSpell(spell.name)}
                                >
                                  <h4>
                                    <DescriptionTooltip
                                      insideButton
                                      label={localizeName(spell)}
                                      metadata={spellTip.metadata}
                                      description={spellTip.description}
                                      extra={spellTip.extra}
                                    />
                                  </h4>
                                  <p className="spell-meta">
                                    {spell.level} 环 · {spell.school_display || spell.school}
                                    {spell.concentration ? " · 专注" : ""}
                                    {spell.ritual ? " · 仪式" : ""}
                                  </p>
                                </SpellChoiceButton>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </>
              )}

              {creatorStep === 4 && (
                <div className="builder-preview-grid review-grid">
                  <div className="builder-preview-card">
                    <h3>基础信息</h3>
                    <div className="timeline-summary">{charDraft.name || "未命名角色"}</div>
                    <div className="timeline-content">
                      {resolvedDraftGender ? `${resolvedDraftGender} · ` : ""}
                      <DescriptionTooltip
                        {...getSpeciesTooltip(charDraft.species, selectedSpeciesDef)}
                        label={localizeSpeciesName(charDraft.species)}
                      />{" "}
                      ·{" "}
                      <DescriptionTooltip
                        {...getBackgroundTooltip(background || charDraft.background_name)}
                        label={background?.name_display || localizeBackgroundName(charDraft.background_name)}
                      />
                    </div>
                    <div className="timeline-content">
                      起源专长：
                      <DescriptionTooltip
                        {...getOriginFeatTooltip(background?.origin_feat || charDraft.origin_feat)}
                        label={background?.origin_feat_display || localizeOriginFeat(charDraft.origin_feat)}
                      />
                    </div>
                    {charDraft.appearance?.trim() && (
                      <div className="timeline-content">外貌：{charDraft.appearance.trim()}</div>
                    )}
                    {charDraft.personality?.trim() && (
                      <div className="timeline-content">性格与口癖：{charDraft.personality.trim()}</div>
                    )}
                    {charDraft.backstory?.trim() && (
                      <div className="timeline-content">过往与执念：{charDraft.backstory.trim()}</div>
                    )}
                  </div>
                  <div className="builder-preview-card">
                    <h3>职业构筑 · {charDraft.level || 1}级</h3>
                    <p className="spell-meta">
                      {currentLevelProfile?.subclass_name
                        ? `${localizeSubclassName(currentLevelProfile.subclass_name)} · `
                        : ""}
                      <DescriptionTooltip
                        {...getTermTooltip(
                          "熟练加值",
                          `熟练加值 +${currentLevelProfile?.proficiency_bonus || 2}`,
                        )}
                      />
                    </p>
                    <div className="timeline-summary">
                      <DescriptionTooltip
                        {...getClassTooltip(charDraft.class_name, classDef)}
                        label={classDef?.name_display || localizeClassName(charDraft.class_name)}
                      />
                    </div>
                    <div className="timeline-content">
                      生命上限 {computedHpMax} · 属性生成：{ABILITY_METHOD_LABELS[abilityGenerationMethod]}
                      {abilityGenerationMethod === "point_buy" ? `（剩余 ${pointBuyRemaining} 点）` : ""}
                    </div>
                    <div className="timeline-content">
                      {STATS.map((stat, idx) => {
                        const val = currentLevelProfile?.stats?.[stat] ?? charDraft.stats[stat];
                        const info = getAbilityTooltip(stat, { score: val });
                        return (
                          <React.Fragment key={stat}>
                            {idx > 0 && " · "}
                            <DescriptionTooltip
                              label={`${localizeStat(stat)} ${val}`}
                              metadata={info.metadata}
                              description={info.description}
                            />
                          </React.Fragment>
                        );
                      })}
                    </div>
                    <div className="timeline-content" style={{ marginTop: 6 }}>
                      <strong>熟练技能：</strong>
                      {Object.entries(charDraft.skill_proficiencies || {})
                        .filter(([, rank]) => Number(rank) > 0)
                        .map(([skill], idx) => {
                          const isExp = (charDraft.expertise_skills || []).includes(skill);
                          const rank = isExp ? 2 : 1;
                          const mod = computeSkillModifier(
                            currentLevelProfile?.stats || charDraft.stats,
                            skill,
                            rank,
                            charDraft.level || 1,
                            charDraft.class_name,
                          );
                          const info = getSkillTooltip(skill, {
                            rank,
                            modifier: mod,
                            providedByBackground: backgroundSkills.has(skill),
                          });
                          return (
                            <React.Fragment key={skill}>
                              {idx > 0 && "、"}
                              <DescriptionTooltip
                                label={`${info.label}${isExp ? "（专精）" : ""} ${formatSigned(mod)}`}
                                metadata={info.metadata}
                                description={info.description}
                              />
                            </React.Fragment>
                          );
                        })}
                    </div>
                  </div>
                  <div className="builder-preview-card">
                    <h3>装备与随身金币</h3>
                    <div className="timeline-summary">
                      {charDraft.equipment_mode === "custom_purchase"
                        ? "行商自购装备"
                        : selectedStarterOption?.label_display || selectedStarterOption?.label || "标准套装"}
                    </div>
                    <div className="timeline-content">
                      总预算 {formatGoldLine(equipmentBudgetGp)} · 花费 {formatGoldLine(equipmentSpentGp)} ·{" "}
                      <strong>随身余钱 {formatGoldLine(equipmentRemainingGp)}</strong>
                    </div>
                    {finalEquipmentPreview.length === 0 ? (
                      <p className="info-text">未选购装备，资金将全部作为金币携带。</p>
                    ) : (
                      <div className="timeline-list">
                        {finalEquipmentPreview.map((item, index) => (
                          <div key={`${item.name}-${index}`} className="timeline-item">
                            <div className="timeline-summary">
                              <DescriptionTooltip
                                label={item.name_display || item.name}
                                description={
                                  item.description_display || item.description || item.notes_display || item.notes
                                }
                              />
                            </div>
                            <div className="timeline-content">
                              {formatEquipmentLine(item) || localizeEquipmentType(item.type)}
                            </div>
                            {(item.notes_display || item.notes) && (
                              <div className="timeline-content">{item.notes_display || item.notes}</div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className="builder-preview-card">
                    <h3>法术</h3>
                    {!classDef?.spellcasting_ability ? (
                      <p className="info-text">该职业起始时没有施法能力。</p>
                    ) : (
                      <>
                        <div className="timeline-content">
                          戏法：
                          {charDraft.selectedCantrips.length ? (
                            <SpellNames names={charDraft.selectedCantrips} options={spellList} />
                          ) : (
                            "无"
                          )}
                        </div>
                        <div className="timeline-content">
                          已准备：
                          {charDraft.selectedSpells.length ? (
                            <SpellNames names={charDraft.selectedSpells} options={spellList} />
                          ) : (
                            "无"
                          )}
                        </div>
                        <div className="timeline-content">
                          施法属性：
                          <DescriptionTooltip {...getAbilityTooltip(classDef.spellcasting_ability)} /> · 方式：
                          <DescriptionTooltip
                            {...getTermTooltip(localizeSpellcastingMode(classDef.spellcasting_mode))}
                          />
                        </div>
                      </>
                    )}
                  </div>
                </div>
              )}

              <div className="btn-row creator-nav">
                <button
                  className="btn-text"
                  onClick={() => (creatorStep === 0 ? setView("home") : goToCreatorStep(creatorStep - 1))}
                >
                  {creatorStep === 0 ? "返回" : "上一步"}
                </button>
                {creatorStep < CREATOR_STEPS.length - 1 ? (
                  <button className="btn-primary" onClick={() => goToCreatorStep(creatorStep + 1)}>
                    下一步
                  </button>
                ) : (
                  <button className="btn-success" onClick={saveChar}>
                    保存角色
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        {view === "monsters" && (
          <div className="creator-container anime-slide-up">
            <div className="manager-layout">
              <div className="panel-card">
                <div className="btn-row" style={{ marginTop: 0, marginBottom: 12 }}>
                  <h2 style={{ margin: 0 }}>怪物模板</h2>
                  <button className="btn-secondary" onClick={() => setMonsterDraft({ ...EMPTY_MON })}>
                    新建
                  </button>
                </div>
                <div className="timeline-list">
                  {monsters.length === 0 && <p className="empty-text">还没有怪物模板。</p>}
                  {monsters.map((monster) => (
                    <button
                      type="button"
                      key={monster.monster_id}
                      className="timeline-item timeline-button"
                      onClick={() => openMonster(monster.monster_id)}
                    >
                      <div className="timeline-summary">{monster.name}</div>
                      <div className="timeline-content">{formatMonsterSummary(monster)}</div>
                    </button>
                  ))}
                </div>
              </div>
              <div className="panel-card">
                <h2>{monsterDraft.monster_id ? "编辑怪物" : "新建怪物"}</h2>
                <div className="form-group">
                  <label>名称</label>
                  <input
                    value={monsterDraft.name}
                    onChange={(e) => setMonsterDraft((p) => ({ ...p, name: e.target.value }))}
                  />
                </div>
                <div className="dual-grid">
                  <div className="form-group">
                    <label>体型</label>
                    <input
                      value={monsterDraft.size}
                      onChange={(e) => setMonsterDraft((p) => ({ ...p, size: e.target.value }))}
                      placeholder={localizeSize(monsterDraft.size)}
                    />
                  </div>
                  <div className="form-group">
                    <label>类型</label>
                    <input
                      value={monsterDraft.creature_type}
                      onChange={(e) => setMonsterDraft((p) => ({ ...p, creature_type: e.target.value }))}
                      placeholder={localizeCreatureType(monsterDraft.creature_type)}
                    />
                  </div>
                  <div className="form-group">
                    <label>阵营</label>
                    <input
                      value={monsterDraft.alignment}
                      onChange={(e) => setMonsterDraft((p) => ({ ...p, alignment: e.target.value }))}
                      placeholder={localizeAlignment(monsterDraft.alignment)}
                    />
                  </div>
                  <div className="form-group">
                    <label>挑战等级</label>
                    <input
                      value={monsterDraft.challenge_rating}
                      onChange={(e) => setMonsterDraft((p) => ({ ...p, challenge_rating: e.target.value }))}
                    />
                  </div>
                  <div className="form-group">
                    <label>护甲等级</label>
                    <input
                      type="number"
                      value={monsterDraft.ac}
                      onChange={(e) =>
                        setMonsterDraft((p) => ({ ...p, ac: Number.parseInt(e.target.value || "0", 10) }))
                      }
                    />
                  </div>
                  <div className="form-group">
                    <label>生命值</label>
                    <input
                      type="number"
                      value={monsterDraft.hp_max}
                      onChange={(e) =>
                        setMonsterDraft((p) => ({ ...p, hp_max: Number.parseInt(e.target.value || "0", 10) }))
                      }
                    />
                  </div>
                </div>
                <div className="form-group">
                  <label>特性</label>
                  <textarea
                    className="text-block"
                    value={monsterDraft.traitsText}
                    onChange={(e) => setMonsterDraft((p) => ({ ...p, traitsText: e.target.value }))}
                  />
                </div>
                <div className="form-group">
                  <label>动作</label>
                  <textarea
                    className="text-block"
                    value={monsterDraft.actionsText}
                    onChange={(e) => setMonsterDraft((p) => ({ ...p, actionsText: e.target.value }))}
                  />
                </div>
                <div className="form-group">
                  <label>备注</label>
                  <textarea
                    className="text-block"
                    value={monsterDraft.notes}
                    onChange={(e) => setMonsterDraft((p) => ({ ...p, notes: e.target.value }))}
                  />
                </div>
                <div className="btn-row">
                  <button className="btn-text" onClick={() => setView("home")}>
                    返回
                  </button>
                  <button className="btn-success" onClick={saveMonster} disabled={!monsterDraft.name.trim()}>
                    保存怪物
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {view === "new_game" && (
          <div className="modal-overlay">
            <div className="modal-content anime-pop">
              <p className="eyebrow">新建战役存档</p>
              <h2>新建游戏</h2>
              <p className="info-text">为这次冒险取一个存档名，然后选择要同行的角色。</p>
              <input
                className="input-lg"
                placeholder="例如：黑冢初探"
                value={newGameId}
                onChange={(e) => setNewGameId(e.target.value)}
              />
              <h3>队伍角色</h3>
              <p className="info-text">
                已选择 {selectedGameChars.length} 名角色。被选中的角色会加入本局队伍。
              </p>
              {characters.length === 0 ? (
                <div className="timeline-item">
                  <div className="timeline-summary">还没有可用角色</div>
                  <div className="timeline-content">
                    请先到“角色构筑”里保存至少一名角色，再回来建局。
                  </div>
                </div>
              ) : (
                <div className="char-select-list">
                  {characters.map((character) => (
                    <button
                      type="button"
                      key={character.character_id}
                      className={`char-option ${
                        selectedGameChars.includes(character.character_id) ? "selected" : ""
                      }`}
                      aria-pressed={selectedGameChars.includes(character.character_id)}
                      onClick={() =>
                        setSelectedGameChars((prev) =>
                          prev.includes(character.character_id)
                            ? prev.filter((item) => item !== character.character_id)
                            : [...prev, character.character_id],
                        )
                      }
                    >
                      <div className="avatar">
                        <IconAdventurer size={18} />
                      </div>
                      <span>
                        {character.name} · {formatCharacterCardSubtitle(character)}
                      </span>
                    </button>
                  ))}
                </div>
              )}
              <div className="btn-row">
                <button className="btn-text" onClick={() => setView("home")}>
                  取消
                </button>
                <button className="btn-primary" onClick={makeGame}>
                  创建并进入
                </button>
              </div>
            </div>
          </div>
        )}

        {view === "chat" && (
          <div className="chat-layout">
            <div className="session-content">
              <div className="chat-main-column">
                <div className="chat-window" ref={chatWindowRef}>
                  {gameState?.campaign?.phase === "adventure_selection" && (
                    <div className="panel-card adventure-selection-card">
                      <div className="panel-heading">
                        <h3>
                          <IconSpark size={16} className="inline-section-icon" /> 选择冒险模组
                        </h3>
                        <span>短 / 中 / 长篇经典模组 · DM 即兴开场</span>
                      </div>
                      <div className="adventure-filter-tabs" role="tablist" aria-label="按篇幅筛选模组">
                        {ADVENTURE_SCALE_FILTERS.map((filter) => {
                          const allHooks = gameState?.campaign?.available_adventures || [];
                          const count =
                            filter.id === "all"
                              ? allHooks.length
                              : allHooks.filter((item) => {
                                  const scale =
                                    item.scale ||
                                    (item.adventure_id === AI_GENERATED_ADVENTURE_ID ? "improv" : "small");
                                  return scale === filter.id;
                                }).length;
                          return (
                            <button
                              key={filter.id}
                              type="button"
                              role="tab"
                              aria-selected={adventureScaleFilter === filter.id}
                              className={`adventure-filter-tab ${adventureScaleFilter === filter.id ? "active" : ""}`}
                              onClick={() => setAdventureScaleFilter(filter.id)}
                            >
                              {filter.label}
                              <span className="adventure-filter-count">{count}</span>
                            </button>
                          );
                        })}
                      </div>
                      <div className="timeline-list">
                        {(gameState?.campaign?.available_adventures || [])
                          .filter((hook) => {
                            if (adventureScaleFilter === "all") return true;
                            const scale =
                              hook.scale || (hook.adventure_id === AI_GENERATED_ADVENTURE_ID ? "improv" : "small");
                            return scale === adventureScaleFilter;
                          })
                          .map((hook) => {
                            const isAiGeneratedAdventure = hook.adventure_id === AI_GENERATED_ADVENTURE_ID;
                            const isPendingAdventure = pendingAdventureId === hook.adventure_id;
                            const scale = hook.scale || (isAiGeneratedAdventure ? "improv" : "small");
                            const scaleLabel =
                              hook.scale_label ||
                              (isAiGeneratedAdventure
                                ? "DM 即兴 / 自拟开场"
                                : scale === "large"
                                  ? "长篇战役"
                                  : scale === "medium"
                                    ? "中篇模组"
                                    : "短篇模组");
                            const altOpenings =
                              hook.alternate_openings?.length > 0
                                ? hook.alternate_openings
                                : hook.opening_scene
                                  ? [
                                      {
                                        opening_id: "open-default",
                                        label: "默认开场",
                                        starting_location: hook.setting || "",
                                        opening_scene: hook.opening_scene,
                                      },
                                    ]
                                  : [];
                            const hookDraft = adventureOpeningDrafts[hook.adventure_id] || {};
                            const selectedOpeningId =
                              hookDraft.opening_id || altOpenings[0]?.opening_id || "";
                            const activePresetOpening =
                              altOpenings.find((opt) => opt.opening_id === selectedOpeningId) ||
                              altOpenings[0] ||
                              null;
                            const isCustomModuleOpening = hookDraft.mode === "custom";
                            const improvMode = hookDraft.improv_mode || "ai";

                            return (
                              <div key={hook.adventure_id} className={`timeline-item adventure-hook-card scale-card-${scale}`}>
                                <div className="adventure-hook-header">
                                  <div className="timeline-summary">{hook.title}</div>
                                  <span className={`scale-badge scale-${scale}`}>{scaleLabel}</span>
                                </div>
                                <div className="adventure-meta-badges">
                                  {hook.recommended_levels && <span>等级：{hook.recommended_levels}</span>}
                                  {hook.estimated_chapters && <span>篇幅：{hook.estimated_chapters}</span>}
                                  {hook.setting && <span>舞台：{hook.setting}</span>}
                                  {hook.tone && <span>基调：{hook.tone}</span>}
                                  {hook.difficulty && <span>难度：{hook.difficulty}</span>}
                                </div>
                                <div className="timeline-content">{hook.summary}</div>
                                {hook.tags?.length > 0 && (
                                  <div className="tags adventure-hook-tags">
                                    {hook.tags.map((tag) => (
                                      <span key={tag} className="tag">
                                        {tag}
                                      </span>
                                    ))}
                                  </div>
                                )}

                                {!isAiGeneratedAdventure && altOpenings.length > 0 && (
                                  <div className="opening-selector-box">
                                    <div className="opening-selector-header">
                                      <span className="opening-selector-title">第一幕开场镜头</span>
                                      <div className="opening-variant-tabs" role="tablist" aria-label={`${hook.title}开场分支`}>
                                        {altOpenings.map((opt) => (
                                          <button
                                            type="button"
                                            role="tab"
                                            key={opt.opening_id}
                                            aria-selected={!isCustomModuleOpening && selectedOpeningId === opt.opening_id}
                                            className={`opening-variant-tab ${
                                              !isCustomModuleOpening && selectedOpeningId === opt.opening_id ? "active" : ""
                                            }`}
                                            disabled={isGameMutationBusy || localActionsLocked}
                                            onClick={() =>
                                              updateAdventureOpeningDraft(hook.adventure_id, {
                                                mode: "preset",
                                                opening_id: opt.opening_id,
                                              })
                                            }
                                          >
                                            {opt.label}
                                          </button>
                                        ))}
                                        <button
                                          type="button"
                                          role="tab"
                                          aria-selected={isCustomModuleOpening}
                                          className={`opening-variant-tab is-custom-tab ${
                                            isCustomModuleOpening ? "active" : ""
                                          }`}
                                          disabled={isGameMutationBusy || localActionsLocked}
                                          onClick={() =>
                                            updateAdventureOpeningDraft(hook.adventure_id, {
                                              mode: "custom",
                                              custom_starting_location:
                                                hookDraft.custom_starting_location ??
                                                (activePresetOpening?.starting_location || hook.setting || ""),
                                              custom_opening_scene:
                                                hookDraft.custom_opening_scene ??
                                                (activePresetOpening?.opening_scene || hook.opening_scene || ""),
                                            })
                                          }
                                        >
                                          自定义改写开场
                                        </button>
                                      </div>
                                    </div>

                                    {isCustomModuleOpening ? (
                                      <div className="opening-custom-editor">
                                        <div className="opening-custom-row">
                                          <label>起始地点</label>
                                          <input
                                            value={hookDraft.custom_starting_location ?? ""}
                                            placeholder="例如：橡树镇酒馆后巷"
                                            disabled={isGameMutationBusy || localActionsLocked}
                                            onChange={(e) =>
                                              updateAdventureOpeningDraft(hook.adventure_id, {
                                                custom_starting_location: e.target.value,
                                              })
                                            }
                                          />
                                        </div>
                                        <div className="opening-custom-row">
                                          <div className="section-heading-bar" style={{ marginBottom: 4 }}>
                                            <label style={{ marginBottom: 0 }}>自拟第一幕开场正文（保留本模组幕后世界与人物暗线）</label>
                                            <button
                                              type="button"
                                              className="mini-action"
                                              onClick={() =>
                                                updateAdventureOpeningDraft(hook.adventure_id, {
                                                  custom_opening_scene: "",
                                                })
                                              }
                                            >
                                              清空重写
                                            </button>
                                          </div>
                                          <textarea
                                            className="text-block"
                                            rows={4}
                                            placeholder="直接写下你想要的第一幕开场画面，或基于原模组开场白微调处境…"
                                            value={hookDraft.custom_opening_scene ?? ""}
                                            disabled={isGameMutationBusy || localActionsLocked}
                                            onChange={(e) =>
                                              updateAdventureOpeningDraft(hook.adventure_id, {
                                                custom_opening_scene: e.target.value,
                                              })
                                            }
                                          />
                                        </div>
                                      </div>
                                    ) : (
                                      <div className="opening-scene-preview">
                                        {activePresetOpening?.starting_location && (
                                          <div className="opening-location-tag">
                                            起始镜头：{activePresetOpening.starting_location}
                                          </div>
                                        )}
                                        <p>{activePresetOpening?.opening_scene || hook.opening_scene}</p>
                                      </div>
                                    )}
                                  </div>
                                )}

                                {isAiGeneratedAdventure && (
                                  <div className="opening-selector-box">
                                    <div className="opening-selector-header">
                                      <span className="opening-selector-title">自由开局方式</span>
                                      <div className="opening-variant-tabs" role="tablist" aria-label="自由开局模式">
                                        <button
                                          type="button"
                                          role="tab"
                                          aria-selected={improvMode === "ai"}
                                          className={`opening-variant-tab ${improvMode === "ai" ? "active" : ""}`}
                                          disabled={isGameMutationBusy || localActionsLocked}
                                          onClick={() =>
                                            updateAdventureOpeningDraft(hook.adventure_id, { improv_mode: "ai" })
                                          }
                                        >
                                          DM 即兴构思（可写引子）
                                        </button>
                                        <button
                                          type="button"
                                          role="tab"
                                          aria-selected={improvMode === "direct"}
                                          className={`opening-variant-tab is-custom-tab ${
                                            improvMode === "direct" ? "active" : ""
                                          }`}
                                          disabled={isGameMutationBusy || localActionsLocked}
                                          onClick={() =>
                                            updateAdventureOpeningDraft(hook.adventure_id, { improv_mode: "direct" })
                                          }
                                        >
                                          玩家自拟第一幕（直接开演）
                                        </button>
                                      </div>
                                    </div>

                                    {improvMode === "ai" ? (
                                      <div className="opening-custom-editor">
                                        <label>期望的开场情境 / 题材引子（选填 · 留空则由 DM 结合角色人设自由构思）</label>
                                        <textarea
                                          className="text-block persona-textarea-compact"
                                          placeholder="例如：希望从一场大雪封山的边陲修道院晚钟命案开始，偏哥特悬疑调查；或者直接从潜入走私船舱被发现的危机开局…"
                                          value={hookDraft.opening_prompt || ""}
                                          disabled={isGameMutationBusy || localActionsLocked}
                                          onChange={(e) =>
                                            updateAdventureOpeningDraft(hook.adventure_id, {
                                              opening_prompt: e.target.value,
                                            })
                                          }
                                        />
                                      </div>
                                    ) : (
                                      <div className="opening-custom-editor">
                                        <div className="dual-grid">
                                          <div className="opening-custom-row">
                                            <label>自拟战役标题（选填）</label>
                                            <input
                                              placeholder="例如：霜冠山脉的灰烬"
                                              value={hookDraft.custom_title || ""}
                                              disabled={isGameMutationBusy || localActionsLocked}
                                              onChange={(e) =>
                                                updateAdventureOpeningDraft(hook.adventure_id, {
                                                  custom_title: e.target.value,
                                                })
                                              }
                                            />
                                          </div>
                                          <div className="opening-custom-row">
                                            <label>起始地点（选填）</label>
                                            <input
                                              placeholder="例如：北境灰狼驿站二楼"
                                              value={hookDraft.custom_starting_location || ""}
                                              disabled={isGameMutationBusy || localActionsLocked}
                                              onChange={(e) =>
                                                updateAdventureOpeningDraft(hook.adventure_id, {
                                                  custom_starting_location: e.target.value,
                                                })
                                              }
                                            />
                                          </div>
                                        </div>
                                        <div className="opening-custom-row">
                                          <label>第一幕开场镜头正文（必填 · 将原样作为本局开篇场景，无需等待生成）</label>
                                          <textarea
                                            className="text-block"
                                            rows={4}
                                            placeholder="写下你想要的开局第一幕描写，开启后即可直接在下一回合行动…"
                                            value={hookDraft.custom_opening_scene || ""}
                                            disabled={isGameMutationBusy || localActionsLocked}
                                            onChange={(e) =>
                                              updateAdventureOpeningDraft(hook.adventure_id, {
                                                custom_opening_scene: e.target.value,
                                              })
                                            }
                                          />
                                        </div>
                                      </div>
                                    )}
                                  </div>
                                )}

                                <div className="btn-row" style={{ marginTop: 12 }}>
                                  {isAiGeneratedAdventure && improvMode === "direct" ? (
                                    <button
                                      className="btn-primary"
                                      disabled={
                                        isGameMutationBusy ||
                                        localActionsLocked ||
                                        !String(hookDraft.custom_opening_scene || "").trim()
                                      }
                                      onClick={() =>
                                        chooseAdventure(
                                          CUSTOM_OPENING_ADVENTURE_ID,
                                          {
                                            custom_title: String(hookDraft.custom_title || "").trim(),
                                            custom_starting_location: String(
                                              hookDraft.custom_starting_location || "",
                                            ).trim(),
                                            custom_opening_scene: String(
                                              hookDraft.custom_opening_scene || "",
                                            ).trim(),
                                          },
                                          CUSTOM_OPENING_ADVENTURE_ID,
                                        )
                                      }
                                    >
                                      {pendingAdventureId === CUSTOM_OPENING_ADVENTURE_ID
                                        ? "开启自拟第一幕中..."
                                        : "以自拟第一幕直接开演"}
                                    </button>
                                  ) : (
                                    <button
                                      className="btn-primary"
                                      disabled={
                                        isGameMutationBusy ||
                                        localActionsLocked ||
                                        (!isAiGeneratedAdventure &&
                                          isCustomModuleOpening &&
                                          !String(hookDraft.custom_opening_scene || "").trim())
                                      }
                                      onClick={() =>
                                        chooseAdventure(
                                          hook.adventure_id,
                                          isAiGeneratedAdventure
                                            ? {
                                                opening_prompt: String(hookDraft.opening_prompt || "").trim(),
                                              }
                                            : isCustomModuleOpening
                                              ? {
                                                  custom_starting_location: String(
                                                    hookDraft.custom_starting_location || "",
                                                  ).trim(),
                                                  custom_opening_scene: String(
                                                    hookDraft.custom_opening_scene || "",
                                                  ).trim(),
                                                }
                                              : {
                                                  opening_id: selectedOpeningId,
                                                },
                                        )
                                      }
                                    >
                                      {isPendingAdventure && isAiGeneratedAdventure
                                        ? "主持人现场构思中..."
                                        : isPendingAdventure
                                          ? "准备战役世界中..."
                                          : isAiGeneratedAdventure
                                            ? "让 DM 即兴开场"
                                            : `以此开场进入：《${hook.title}》`}
                                    </button>
                                  )}
                                </div>
                              </div>
                            );
                          })}
                      </div>
                    </div>
                  )}

                  {gameState?.campaign?.phase !== "adventure_selection" &&
                    chatRoundWindow.hiddenRounds > 0 && (
                      <div className="chat-history-loader" role="region" aria-label="更早的对话记录">
                        <span className="chat-history-loader-meta">
                          已折叠前序 {chatRoundWindow.hiddenRounds} 轮对话（当前展示最近{" "}
                          {chatRoundWindow.shownRounds} 轮）
                        </span>
                        <div className="chat-history-loader-actions">
                          <button
                            type="button"
                            className="btn-secondary btn-sm"
                            onClick={handleLoadMoreChatRounds}
                          >
                            加载更早 {chatRoundWindow.nextLoadCount} 轮
                          </button>
                          {chatRoundWindow.hiddenRounds > LOAD_MORE_CHAT_ROUNDS_STEP && (
                            <button
                              type="button"
                              className="btn-text btn-sm"
                              onClick={handleShowAllChatRounds}
                            >
                              展开全部
                            </button>
                          )}
                        </div>
                      </div>
                    )}

                  {chatRoundWindow.displayedMessages.map((message, localIndex) => {
                    const globalIndex = chatRoundWindow.sliceStart + localIndex;
                    const previousMessage = visibleMessages[globalIndex - 1];
                    const canRetryDmMessage =
                      message.sender === "dm" &&
                      !message.pendingContext &&
                      previousMessage?.sender === "player" &&
                      Number.isInteger(message.index);
                    const isFailedDmMessage = canRetryDmMessage && message.turnStatus === "failed";
                    const compactionMarker = Number.isInteger(message.visibleDialogueCount)
                      ? compactionMarkersByCount.get(message.visibleDialogueCount) || null
                      : null;
                    return (
                      <div
                        key={message.renderKey || `${message.sender}-${message.index ?? globalIndex}`}
                        className={`message-stack ${message.sender} ${
                          message.narrativeMode === "combat"
                            ? "combat-narrative"
                            : message.narrativeMode === "rules_feedback"
                              ? "rules-feedback"
                              : ""
                        }`}
                      >
                        {message.sender === "dm" && (
                          <>
                            <RollLedger records={message.rollRecords} recorded={message.rollRecordsRecorded} />
                            <TurnTokenBadge
                              usage={
                                Number.isInteger(message.chatIndex)
                                  ? gameState?.chat_history?.[message.chatIndex]?.token_usage
                                  : null
                              }
                            />
                          </>
                        )}
                        <div className={`message ${message.sender} anime-pop`}>
                          <div className="avatar">
                            {message.sender === "dm" ? "主" : message.sender === "system" ? "系" : "玩"}
                          </div>
                          <div className="bubble markdown-body">
                            {message.narrativeMode === "rules_feedback" && (
                              <strong className="rules-feedback-label">行动需要调整</strong>
                            )}
                            <MarkdownBlock
                              highlightQuotes
                              highlightNarrativeRolls={message.sender === "dm"}
                            >
                              {message.text}
                            </MarkdownBlock>
                          </div>
                        </div>
                        {message.optimistic ? (
                          <div
                            className={`message-delivery-status ${message.deliveryState}`}
                            role="status"
                            aria-live="polite"
                          >
                            {message.deliveryState === "failed"
                              ? "发送失败，内容已放回输入框，可再次发送。"
                              : message.deliveryLabel || "发送中…"}
                          </div>
                        ) : !message.pendingContext ? (
                          <div
                            className={`message-actions ${isFailedDmMessage ? "failed-turn-actions" : ""}`}
                            aria-label="消息操作"
                          >
                            {canRetryDmMessage && (
                              <button
                                type="button"
                                className="retry-message-button"
                                onClick={() => retryDmMessage(message)}
                                disabled={isGameMutationBusy || Boolean(rewriteTarget)}
                              >
                                {retryingMessageIndex === message.index
                                  ? "正在重试…"
                                  : isFailedDmMessage
                                    ? "重试本回合"
                                    : "重试"}
                              </button>
                            )}
                            <button
                              type="button"
                              className="delete-message-button"
                              onClick={() => deleteMessageFromHere(message)}
                              disabled={isGameMutationBusy}
                            >
                              删除
                            </button>
                            {message.sender === "player" && (
                              <button
                                type="button"
                                onClick={() => startRewriteFromMessage(message)}
                                disabled={isGameMutationBusy}
                              >
                                修改并重写
                              </button>
                            )}
                          </div>
                        ) : null}
                        {compactionMarker && (
                          <div
                            className={`chat-compaction-divider ${
                              compactionMarker.kind === "chapter" ? "is-chapter" : ""
                            }`}
                            role="status"
                            aria-label="剧情上下文已压缩"
                            title={
                              compactionMarker.kind === "chapter"
                                ? `第 ${compactionMarker.chapter_number || ""} 章剧情已归档压缩，近期对话仍保留完整原文`.trim()
                                : compactionMarker.window_number
                                  ? `前序对话已整编至上下文检查点 #${compactionMarker.window_number}，近期对话仍保留完整原文`
                                  : "前序对话已整编压缩，近期对话仍保留完整原文"
                            }
                          >
                            <span className="chat-compaction-divider-line" aria-hidden="true" />
                            <span className="chat-compaction-divider-label">剧情上下文已压缩</span>
                            <span className="chat-compaction-divider-line" aria-hidden="true" />
                          </div>
                        )}
                      </div>
                    );
                  })}

                  {isPlayerChoicePending && (
                    <div className="pending-turn-card">
                      {dmThinking.status === "idle" && pendingTurn.roll_records?.length > 0 && (
                        <RollLedger records={pendingTurn.roll_records} />
                      )}
                      <div className="pending-turn-title">轮到你选择</div>
                      <div className="pending-turn-prompt">
                        {pendingTurn.prompt || "DM 正在等待你决定接下来的方向。"}
                      </div>
                      <div className="pending-turn-actions">
                        {pendingTurn.details?.allow_cancel !== false && (
                          <button
                            className="btn-text"
                            onClick={() => respondToPendingTurn("暂不决定")}
                            disabled={isGameMutationBusy}
                          >
                            暂不决定
                          </button>
                        )}
                        {playerChoiceOptions.map((option) => (
                          <button
                            key={option}
                            className="btn-primary"
                            onClick={() => respondToPendingTurn(option)}
                            disabled={isGameMutationBusy}
                          >
                            {option}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {isLegacyConfirmationPending && (
                    <div className="pending-turn-card">
                      <div className="pending-turn-title">需要重新描述行动</div>
                      <div className="pending-turn-prompt">
                        这个暂停来自旧版交互策略，其中的暂存变化不会提交。清理后即可重新描述你的决定。
                      </div>
                      <div className="pending-turn-actions">
                        <button
                          className="btn-primary"
                          onClick={() => respondToPendingTurn("清理旧暂停")}
                          disabled={isGameMutationBusy}
                        >
                          清理并返回
                        </button>
                      </div>
                    </div>
                  )}

                  {(isLoading || ["waiting", "error"].includes(dmThinking.status)) &&
                    dmThinking.status !== "idle" && <RollLedger records={dmThinking.rollRecords} />}

                  <DmThinkingPanel
                    thinking={{ ...dmThinking, errorMessage: dmThinking.errorMessage || error }}
                    onToggle={() => setDmThinking((current) => ({ ...current, expanded: !current.expanded }))}
                  />

                  {SHOW_WORKFLOW_TRACE_IN_PLAYER_SESSION && workflowEvents.length > 0 && (
                    <div className="workflow-trace">
                      {workflowEvents.map((event, index) => {
                        const metadataLine = compactWorkflowMetadata(event?.metadata || {});
                        return (
                          <div
                            key={`${event?.node_name || "node"}-${index}`}
                            className={`workflow-event workflow-${event?.status || "completed"}`}
                          >
                            <div className="workflow-event-header">
                              <span className="workflow-event-title">
                                {workflowNodeLabel(event?.node_name)}
                              </span>
                              <span className="workflow-event-status">
                                {workflowStatusLabel(event?.status)}
                              </span>
                            </div>
                            {event?.summary && (
                              <div className="workflow-event-summary">{event.summary}</div>
                            )}
                            {metadataLine && <div className="workflow-event-meta">{metadataLine}</div>}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {isLoading && dmThinking.status === "idle" && (
                    <div className="loading-indicator">
                      {pendingAdventureId === AI_GENERATED_ADVENTURE_ID
                        ? "主持人正在构思冒险..."
                        : gameState?.campaign?.phase === "adventure_selection"
                          ? "主持人正在准备冒险..."
                          : "主持人思考中..."}
                    </div>
                  )}
                  <div ref={messagesEndRef} />
                </div>

                <div className="chat-composer-dock">
                  {levelUpNotice && (
                    <div className="level-up-notice-banner" role="status">
                      <div className="level-up-notice-text">
                        <IconSpark size={14} />
                        <span>{levelUpNotice.summary}</span>
                      </div>
                      <button
                        type="button"
                        className="btn-text"
                        onClick={() => setLevelUpNotice(null)}
                        aria-label="关闭升级提示"
                      >
                        知道了
                      </button>
                    </div>
                  )}
                  {encounter?.active && !playerDecisionAvailable && !localActionsLocked && (
                    <div className="combat-continue-bar">
                      <span>
                        {anyCapablePlayerCombatant
                          ? `当前轮到非玩家控制单位行动${currentCombatant?.name ? `（${currentCombatant.name}）` : ""}`
                          : takeoverCandidates.length > 0
                            ? "主控角色已倒地或失能 · 可推进一轮盟友作战与死亡豁免，或接管在场同伴"
                            : "己方在场成员均已失去行动能力"}
                      </span>
                      <div className="combat-continue-actions">
                        {!anyCapablePlayerCombatant &&
                          takeoverCandidates.slice(0, 2).map((ally) => (
                            <button
                              key={ally.ref}
                              type="button"
                              className="btn-text combat-takeover-btn"
                              disabled={isGameMutationBusy || isControlSaving}
                              onClick={() => toggleCombatControl(ally.ref, "player")}
                            >
                              接管 {ally.name}
                            </button>
                          ))}
                        <button
                          type="button"
                          className="btn-secondary combat-continue"
                          disabled={isGameMutationBusy}
                          onClick={() =>
                            submitChatMessage(
                              anyCapablePlayerCombatant
                                ? "继续战斗，结算到下一位玩家行动。"
                                : takeoverCandidates.length > 0
                                  ? "继续推进本轮战斗，结算在场盟友与敌方行动及倒地角色的死亡豁免。"
                                  : "己方在场成员均已倒下，请结算当前战局结果与后续发展。",
                            )
                          }
                        >
                          {anyCapablePlayerCombatant
                            ? "继续战斗至玩家行动"
                            : takeoverCandidates.length > 0
                              ? "推进本轮战况"
                              : "推进战局收尾"}
                        </button>
                      </div>
                    </div>
                  )}

                  {rewriteTarget && (
                    <div className="rewrite-bar">
                      <span>正在从第 {rewriteTarget.index + 1} 条玩家消息重写</span>
                      <button type="button" onClick={cancelRewrite} disabled={isLoading}>
                        取消
                      </button>
                    </div>
                  )}

                  {llmHealth && !llmHealth.ready && (
                    <div className="chat-model-warning" role="status">
                      {llmHealthMessage} 返回主页检查“模型设置”后再继续游戏。
                    </div>
                  )}

                  <details className="chat-control-menu">
                    <summary>
                      <span className="chat-control-label">
                        <IconQuill size={14} /> 主持文本
                      </span>
                      <small>{replyLengthSummary()} · Enter 发送 / Shift+Enter 换行</small>
                    </summary>
                    {localActionsLocked && (
                      <p className="info-text" role="status">
                        {localActionBlockMessage}
                      </p>
                    )}
                    <div className="chat-control-grid">
                      <label>
                        <span>最少字数</span>
                        <input
                          type="number"
                          min="0"
                          max="3000"
                          inputMode="numeric"
                          value={replyLengthDraft.min_chars}
                          onChange={(e) =>
                            setReplyLengthDraft((prev) => ({ ...prev, min_chars: e.target.value }))
                          }
                          placeholder="不限"
                          disabled={isLoading || isReplyLengthSaving || localActionsLocked}
                        />
                      </label>
                      <label>
                        <span>最多字数</span>
                        <input
                          type="number"
                          min="0"
                          max="4000"
                          inputMode="numeric"
                          value={replyLengthDraft.max_chars}
                          onChange={(e) =>
                            setReplyLengthDraft((prev) => ({ ...prev, max_chars: e.target.value }))
                          }
                          placeholder="不限"
                          disabled={isLoading || isReplyLengthSaving || localActionsLocked}
                        />
                      </label>
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={saveReplyLengthSettings}
                        disabled={isReplyLengthSaving || isLoading || !activeGameId || localActionsLocked}
                      >
                        {isReplyLengthSaving ? "保存中..." : "应用"}
                      </button>
                    </div>
                    <p className="info-text" style={{ marginTop: 6, fontSize: "0.78rem" }}>
                      常规剧情按此区间展开；入战与战斗轮次中，DM 会自动将字数目标酌情收敛为剧情设定的 60%–80%。
                    </p>
                    {replyLengthMessage && <div className="chat-control-note">{replyLengthMessage}</div>}
                  </details>

                  <div className="input-area">
                    <textarea
                      ref={chatInputRef}
                      value={input}
                      onChange={(e) => setInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault();
                          sendMessage();
                        }
                      }}
                      placeholder={
                        gameState?.campaign?.phase === "adventure_selection"
                          ? "请先选择冒险。"
                          : isPlayerChoicePending
                            ? "可点击上方选项，也可以输入你自己的决定。"
                            : rewriteTarget
                              ? "修改这条行动，然后从这里重新开始..."
                              : isLoading
                                ? "可以先写下下一步行动..."
                                : "描述你的行动..."
                      }
                      disabled={chatComposerDisabled}
                    />
                    <button
                      onClick={sendMessage}
                      disabled={chatSubmitDisabled || llmAuthorizationFailed || !input.trim()}
                    >
                      {rewriteTarget ? "重写" : "发送"}
                    </button>
                  </div>
                </div>
              </div>

              <aside className="session-sidepanel" aria-label="会话角色与战局面板">
                <div className="sidepanel-tabs" role="tablist" aria-label="右侧面板分类">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={sideTab === "party"}
                    className={`sidepanel-tab ${sideTab === "party" ? "active" : ""}`}
                    onClick={() => setSideTab("party")}
                  >
                    队伍与战局
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={sideTab === "lore"}
                    className={`sidepanel-tab ${sideTab === "lore" ? "active" : ""}`}
                    onClick={() => setSideTab("lore")}
                  >
                    线索与编年
                    {((gameState?.campaign?.chronicle_entries?.length || 0) > 0 ||
                      evidenceRecords.length > 0 ||
                      knownWorldEntries.length > 0) && (
                      <span className="tab-count-badge">
                        {(gameState?.campaign?.chronicle_entries?.length || 0) +
                          evidenceRecords.length +
                          knownWorldEntries.length}
                      </span>
                    )}
                  </button>
                </div>

                {sideTab === "party" ? (
                  <>
                    {SHOW_DM_CONTROLS_IN_PLAYER_SESSION && (
                      <fieldset
                        className="pending-action-scope"
                        disabled={localActionsLocked}
                        aria-label="本地游戏操作"
                      >
                        {localActionsLocked && (
                          <p className="info-text" role="status">
                            {localActionBlockMessage}
                          </p>
                        )}
                        <div className="panel-card">
                          <h3>遭遇设置</h3>
                          <div className="timeline-list">
                            {encounterSummary.active && (
                              <button className="btn-danger" onClick={finishEncounter}>
                                结束遭遇
                              </button>
                            )}
                            <div className="form-group">
                              <label>按名称快速开战</label>
                              <textarea
                                className="text-block"
                                value={encounterDraft.enemy_names}
                                onChange={(e) =>
                                  setEncounterDraft((p) => ({ ...p, enemy_names: e.target.value }))
                                }
                                placeholder={"地精\n强盗队长"}
                              />
                            </div>
                            <div className="dual-grid">
                              <div className="form-group">
                                <label>敌方生命</label>
                                <input
                                  type="number"
                                  value={encounterDraft.enemy_hp}
                                  onChange={(e) =>
                                    setEncounterDraft((p) => ({ ...p, enemy_hp: e.target.value }))
                                  }
                                />
                              </div>
                              <div className="form-group">
                                <label>敌方护甲</label>
                                <input
                                  type="number"
                                  value={encounterDraft.enemy_ac}
                                  onChange={(e) =>
                                    setEncounterDraft((p) => ({ ...p, enemy_ac: e.target.value }))
                                  }
                                />
                              </div>
                            </div>
                            <button className="btn-secondary" onClick={createEncounterFromNames}>
                              创建命名遭遇
                            </button>
                            {SHOW_DM_ENCOUNTER_TEMPLATE_TOOLS && (
                              <>
                                <div className="form-group">
                                  <label>从怪物模板生成</label>
                                  <select
                                    value={encounterDraft.monster_id}
                                    onChange={(e) =>
                                      setEncounterDraft((p) => ({ ...p, monster_id: e.target.value }))
                                    }
                                  >
                                    <option value="">选择怪物模板</option>
                                    {monsters.map((monster) => (
                                      <option key={monster.monster_id} value={monster.monster_id}>
                                        {monster.name} · 挑战等级 {monster.challenge_rating}
                                      </option>
                                    ))}
                                  </select>
                                </div>
                                <div className="dual-grid">
                                  <div className="form-group">
                                    <label>数量</label>
                                    <input
                                      type="number"
                                      value={encounterDraft.quantity}
                                      onChange={(e) =>
                                        setEncounterDraft((p) => ({ ...p, quantity: e.target.value }))
                                      }
                                    />
                                  </div>
                                  <div className="form-group">
                                    <label>自定义名称</label>
                                    <input
                                      value={encounterDraft.custom_name}
                                      onChange={(e) =>
                                        setEncounterDraft((p) => ({ ...p, custom_name: e.target.value }))
                                      }
                                      placeholder="可选"
                                    />
                                  </div>
                                </div>
                                <div className="dual-grid">
                                  <div className="form-group">
                                    <label>阵营</label>
                                    <select
                                      value={encounterDraft.template_side}
                                      onChange={(e) =>
                                        setEncounterDraft((p) => ({ ...p, template_side: e.target.value }))
                                      }
                                    >
                                      <option value="enemy">敌方</option>
                                      <option value="party">队伍</option>
                                      <option value="ally">友方</option>
                                    </select>
                                  </div>
                                  <div className="form-group">
                                    <label>生命值覆盖</label>
                                    <input
                                      value={encounterDraft.hp_override}
                                      onChange={(e) =>
                                        setEncounterDraft((p) => ({ ...p, hp_override: e.target.value }))
                                      }
                                      placeholder="可选"
                                    />
                                  </div>
                                </div>
                                {encounterMonsterPreview && (
                                  <div className="timeline-item">
                                    <div className="timeline-summary">{encounterMonsterPreview.name}</div>
                                    <div className="timeline-content">
                                      {formatMonsterPreviewLine(encounterMonsterPreview)}
                                    </div>
                                  </div>
                                )}
                                <button className="btn-secondary" onClick={createEncounterFromTemplate}>
                                  生成模板遭遇
                                </button>
                              </>
                            )}
                            <div className="section-divider" style={{ margin: "8px 0" }} />
                            <div className="form-group">
                              <label>快速添加敌人</label>
                              <input
                                value={encounterDraft.quick_enemy_name}
                                onChange={(e) =>
                                  setEncounterDraft((p) => ({ ...p, quick_enemy_name: e.target.value }))
                                }
                                placeholder="敌人名称"
                              />
                            </div>
                            <div className="dual-grid">
                              <div className="form-group">
                                <label>生命值</label>
                                <input
                                  type="number"
                                  value={encounterDraft.quick_enemy_hp}
                                  onChange={(e) =>
                                    setEncounterDraft((p) => ({ ...p, quick_enemy_hp: e.target.value }))
                                  }
                                />
                              </div>
                              <div className="form-group">
                                <label>护甲等级</label>
                                <input
                                  type="number"
                                  value={encounterDraft.quick_enemy_ac}
                                  onChange={(e) =>
                                    setEncounterDraft((p) => ({ ...p, quick_enemy_ac: e.target.value }))
                                  }
                                />
                              </div>
                            </div>
                            <div className="form-group">
                              <label>先攻加值</label>
                              <input
                                type="number"
                                value={encounterDraft.quick_enemy_initiative_bonus}
                                onChange={(e) =>
                                  setEncounterDraft((p) => ({
                                    ...p,
                                    quick_enemy_initiative_bonus: e.target.value,
                                  }))
                                }
                              />
                            </div>
                            <div className="form-group">
                              <label>快速敌人阵营</label>
                              <select
                                value={encounterDraft.quick_enemy_side}
                                onChange={(e) =>
                                  setEncounterDraft((p) => ({ ...p, quick_enemy_side: e.target.value }))
                                }
                              >
                                <option value="enemy">敌方</option>
                                <option value="party">队伍</option>
                                <option value="ally">友方</option>
                              </select>
                            </div>
                            <button className="btn-secondary" onClick={addQuickEnemy}>
                              加入当前遭遇
                            </button>
                          </div>
                        </div>
                        <div className="panel-card">
                          <h3>战斗动作</h3>
                          <div className="timeline-list">
                            <div className="timeline-item">
                              <div className="timeline-summary">当前行动者</div>
                              <div className="timeline-content">
                                {encounterSummary.active
                                  ? `${encounterSummary.current_actor_name || "未知"}（${localizeSide(
                                      encounterSummary.current_actor_side || "",
                                    )}）`
                                  : "当前没有激活遭遇。"}
                              </div>
                            </div>
                            <button
                              className="btn-secondary"
                              onClick={handleCurrentActorAttackLoad}
                              disabled={!currentActorEntry}
                            >
                              载入当前行动者
                            </button>
                            <button
                              className="btn-primary"
                              onClick={() => runAction("advance")}
                              disabled={advanceTurnDisabled}
                            >
                              推进回合
                            </button>
                            <div className="action-grid">
                              <select
                                value={actionDraft.attack.attacker_ref}
                                onChange={(e) => handleAttackActorChange(e.target.value)}
                              >
                                <option value="">攻击者</option>
                                {actorList.map((actor) => (
                                  <option key={`atk-${actor.value}`} value={actor.value}>
                                    {actor.label}
                                  </option>
                                ))}
                              </select>
                              <select
                                value={actionDraft.attack.attack_name}
                                onChange={(e) => handleAttackOptionChange(e.target.value)}
                                disabled={!actionDraft.attack.attacker_ref || attackChoices.length === 0}
                              >
                                <option value="">
                                  {actionDraft.attack.attacker_ref ? "攻击方式" : "请先选择攻击者"}
                                </option>
                                {attackChoices.map((attack) => (
                                  <option
                                    key={`${actionDraft.attack.attacker_ref}-${attack.name}`}
                                    value={attack.name}
                                  >
                                    {formatAttackOption(attack)}
                                  </option>
                                ))}
                              </select>
                              <select
                                value={actionDraft.attack.target_ref}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    attack: { ...p.attack, target_ref: e.target.value },
                                  }))
                                }
                              >
                                <option value="">目标</option>
                                {actorList.map((actor) => (
                                  <option key={`tgt-${actor.value}`} value={actor.value}>
                                    {actor.label}
                                  </option>
                                ))}
                              </select>
                              <input
                                value={actionDraft.attack.attack_bonus}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    attack: { ...p.attack, attack_bonus: e.target.value },
                                  }))
                                }
                                placeholder="攻击加值"
                                readOnly={attackMetadataLocked}
                              />
                              <input
                                value={actionDraft.attack.damage_expression}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    attack: { ...p.attack, damage_expression: e.target.value },
                                  }))
                                }
                                placeholder="伤害表达式"
                                readOnly={attackMetadataLocked}
                              />
                              <input
                                value={actionDraft.attack.damage_type}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    attack: { ...p.attack, damage_type: e.target.value },
                                  }))
                                }
                                placeholder="伤害类型"
                                readOnly={attackMetadataLocked}
                              />
                              <select
                                value={actionDraft.attack.resolution_mode}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    attack: { ...p.attack, resolution_mode: e.target.value },
                                  }))
                                }
                              >
                                {ATTACK_RESOLUTION_OPTIONS.map((option) => (
                                  <option key={option.value} value={option.value}>
                                    {option.label}
                                  </option>
                                ))}
                              </select>
                              <button
                                className="btn-secondary"
                                onClick={() => runAction("attack")}
                                disabled={attackButtonDisabled}
                              >
                                执行攻击
                              </button>
                            </div>
                            {attackTurnLocked && (
                              <div className="timeline-content">当前不是该单位的回合，攻击已锁定。</div>
                            )}
                            {attackMetadataLocked && (
                              <div className="timeline-content">
                                当前攻击数据来自{" "}
                                {formatAttackSource(
                                  attackChoices.find((attack) => attack.name === actionDraft.attack.attack_name)
                                    ?.source,
                                )}
                                ，但你仍可切换普通伤害、非致命或俘获模式。
                              </div>
                            )}
                            <div className="action-grid">
                              <select
                                value={actionDraft.spell.caster_ref}
                                onChange={(e) => handleSpellCasterChange(e.target.value)}
                              >
                                <option value="">施法者</option>
                                {charActors.map((actor) => (
                                  <option key={`spell-${actor.ref}`} value={actor.ref}>
                                    {actor.name}
                                  </option>
                                ))}
                              </select>
                              <select
                                value={actionDraft.spell.spell_name}
                                onChange={(e) => handleSpellOptionChange(e.target.value)}
                              >
                                <option value="">法术</option>
                                {spellOptions.map((spell) => (
                                  <option key={spell.name} value={spell.name}>
                                    {spell.label}
                                  </option>
                                ))}
                              </select>
                              <input
                                value={actionDraft.spell.slot_level}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    spell: { ...p.spell, slot_level: e.target.value },
                                  }))
                                }
                                placeholder="法术位"
                                disabled={!selectedSpellOption?.requires_slot}
                              />
                              {(selectedSpellOption?.requires_attack_target ||
                                selectedSpellOption?.requires_effect_target) && (
                                <select
                                  aria-label="法术目标"
                                  value={actionDraft.spell.target_ref || ""}
                                  onChange={(e) =>
                                    setActionDraft((p) => ({
                                      ...p,
                                      spell: { ...p.spell, target_ref: e.target.value },
                                    }))
                                  }
                                >
                                  <option value="">法术攻击目标</option>
                                  {actorList.map((actor) => (
                                    <option key={`spell-target-${actor.value}`} value={actor.value}>
                                      {actor.label}
                                    </option>
                                  ))}
                                </select>
                              )}
                              {(selectedSpellOption?.damage_types || []).length > 1 && (
                                <select
                                  aria-label="法术伤害类型"
                                  value={actionDraft.spell.damage_type || ""}
                                  onChange={(e) =>
                                    setActionDraft((p) => ({
                                      ...p,
                                      spell: { ...p.spell, damage_type: e.target.value },
                                    }))
                                  }
                                >
                                  <option value="">伤害类型</option>
                                  {selectedSpellOption.damage_types.map((type) => (
                                    <option key={type} value={type}>
                                      {selectedSpellOption.damage_type_labels?.[type] || type}
                                    </option>
                                  ))}
                                </select>
                              )}
                              <button
                                className="btn-secondary"
                                onClick={() => runAction("spell")}
                                disabled={castButtonDisabled}
                              >
                                执行施法
                              </button>
                            </div>
                            <div className="action-grid">
                              <select
                                value={actionDraft.skill.actor_ref}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    skill: { ...p.skill, actor_ref: e.target.value },
                                  }))
                                }
                              >
                                <option value="">检定者</option>
                                {actorList.map((actor) => (
                                  <option key={`skill-${actor.value}`} value={actor.value}>
                                    {actor.label}
                                  </option>
                                ))}
                              </select>
                              <select
                                value={actionDraft.skill.skill_name}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    skill: { ...p.skill, skill_name: e.target.value },
                                  }))
                                }
                              >
                                <option value="">技能</option>
                                {(skillActor?.skills || []).map((skill) => (
                                  <option key={skill} value={skill}>
                                    {localizeSkill(skill)}
                                  </option>
                                ))}
                              </select>
                              <input
                                value={actionDraft.skill.dc}
                                onChange={(e) =>
                                  setActionDraft((p) => ({ ...p, skill: { ...p.skill, dc: e.target.value } }))
                                }
                                placeholder="难度值"
                              />
                              <button
                                className="btn-secondary"
                                onClick={() => runAction("skill")}
                                disabled={
                                  !actionDraft.skill.actor_ref || !actionDraft.skill.skill_name || skillTurnLocked
                                }
                              >
                                执行技能检定
                              </button>
                            </div>
                            <div className="action-grid">
                              <select
                                value={actionDraft.save.target_ref}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    save: { ...p.save, target_ref: e.target.value },
                                  }))
                                }
                              >
                                <option value="">目标</option>
                                {actorList.map((actor) => (
                                  <option key={`save-${actor.value}`} value={actor.value}>
                                    {actor.label}
                                  </option>
                                ))}
                              </select>
                              <select
                                value={actionDraft.save.save_name}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    save: { ...p.save, save_name: e.target.value },
                                  }))
                                }
                              >
                                <option value="">豁免</option>
                                {(saveTargetActor?.saves || []).map((saveName) => (
                                  <option key={saveName} value={saveName}>
                                    {localizeStat(saveName)}
                                  </option>
                                ))}
                              </select>
                              <input
                                value={actionDraft.save.dc}
                                onChange={(e) =>
                                  setActionDraft((p) => ({ ...p, save: { ...p.save, dc: e.target.value } }))
                                }
                                placeholder="难度值"
                              />
                              <button
                                className="btn-secondary"
                                onClick={() => runAction("save")}
                                disabled={!actionDraft.save.target_ref || !actionDraft.save.save_name}
                              >
                                执行豁免
                              </button>
                            </div>
                            <div className="action-grid">
                              <select
                                value={actionDraft.item.user_ref}
                                onChange={(e) => handleItemUserChange(e.target.value)}
                              >
                                <option value="">使用者</option>
                                {charActors.map((actor) => (
                                  <option key={`item-${actor.ref}`} value={actor.ref}>
                                    {actor.name}
                                  </option>
                                ))}
                              </select>
                              <select
                                value={actionDraft.item.item_name}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    item: { ...p.item, item_name: e.target.value },
                                  }))
                                }
                              >
                                <option value="">物品</option>
                                {(itemActor?.items || []).map((item) => (
                                  <option key={item.name} value={item.name}>{`${item.name} (${item.quantity})`}</option>
                                ))}
                              </select>
                              <input
                                value={actionDraft.item.quantity}
                                onChange={(e) =>
                                  setActionDraft((p) => ({
                                    ...p,
                                    item: { ...p.item, quantity: e.target.value },
                                  }))
                                }
                                placeholder="数量"
                              />
                              <button
                                className="btn-secondary"
                                onClick={() => runAction("item")}
                                disabled={useItemDisabled}
                              >
                                使用物品
                              </button>
                            </div>
                          </div>
                        </div>
                      </fieldset>
                    )}

                    <section className="side-section party-panel">
                      <div className="side-section-header">
                        <h3>队伍状态</h3>
                        <span>{partyCharacters.length} 人</span>
                      </div>
                      {partyCharacters.length === 0 ? (
                        <p className="empty-text">当前队伍还没有角色。</p>
                      ) : (
                        <div className="party-list">
                          {partyCharacters.map((character) => (
                            <CharacterStatusCard
                              key={character.character_id}
                              character={character}
                              actor={characterActorById[character.character_id]}
                              encounter={encounter}
                              primary={character.character_id === activeCharacterId}
                              onToggleControl={toggleCombatControl}
                              controlDisabled={isGameMutationBusy || localActionsLocked}
                              onOpenLevelUp={(charId) => {
                                setError("");
                                setLevelUpCharacterId(charId);
                              }}
                              levelUpDisabled={isGameMutationBusy || localActionsLocked}
                              onToggleEquip={handleToggleGameEquip}
                              equipDisabled={isGameMutationBusy || localActionsLocked || isEquipSaving}
                              statusReady={statusProjectionCurrent}
                            />
                          ))}
                        </div>
                      )}
                    </section>
                    <CompanionPanel
                      companions={companionActors}
                      encounter={encounter}
                      onToggleControl={toggleCombatControl}
                      controlDisabled={isGameMutationBusy || localActionsLocked}
                      statusReady={statusProjectionCurrent}
                    />
                    <SceneActorPanel actors={actionOptions?.actors} ready={statusProjectionCurrent} />
                    <CombatantPanel
                      encounter={encounter}
                      combatants={combatants}
                      statusByRef={combatStatusByRef}
                      statusReady={statusProjectionCurrent}
                      initiativeDrafts={initiativeDrafts}
                      setInitiativeDrafts={setInitiativeDrafts}
                      saveEncounterInitiative={saveEncounterInitiative}
                      rerollEncounterInitiative={rerollEncounterInitiative}
                      dropEncounterCombatant={dropEncounterCombatant}
                      localActionsLocked={localActionsLocked}
                    />
                  </>
                ) : (
                  <>
                    <CampaignChroniclePanel
                      campaign={gameState?.campaign}
                      onCompactContext={handleCompactContext}
                      isCompacting={isCompactingContext}
                      compactDisabled={isGameMutationBusy || localActionsLocked}
                      compactNotice={compactNotice}
                    />
                    <EvidencePanel evidence={evidenceRecords} />
                    <KnownWorldPanel entries={knownWorldEntries} />
                    <TimelinePanel
                      timeline={timeline}
                      title="近期时间线"
                      emptyText="这局游戏还没有时间线记录。"
                    />
                  </>
                )}
              </aside>
            </div>
          </div>
        )}

        {view === "status" && (
          <div className="status-screen anime-fade-in">
            <div className="status-layout">
              <div className="status-main-stack">
                <CampaignChroniclePanel
                  campaign={gameState?.campaign}
                  onCompactContext={handleCompactContext}
                  isCompacting={isCompactingContext}
                  compactDisabled={isGameMutationBusy || localActionsLocked}
                  compactNotice={compactNotice}
                />
                <TimelinePanel
                  timeline={timeline}
                  title="近期行动时间线"
                  emptyText="这局游戏还没有时间线记录。"
                />
              </div>
              <div className="status-side-stack">
                <EvidencePanel evidence={evidenceRecords} />
                <KnownWorldPanel entries={knownWorldEntries} />
                <CompanionPanel
                  companions={companionActors}
                  encounter={encounter}
                  onToggleControl={toggleCombatControl}
                  controlDisabled={isGameMutationBusy || localActionsLocked}
                  statusReady={statusProjectionCurrent}
                />
                <SceneActorPanel actors={actionOptions?.actors} ready={statusProjectionCurrent} />
                <CombatantPanel
                  encounter={encounter}
                  combatants={combatants}
                  statusByRef={combatStatusByRef}
                  statusReady={statusProjectionCurrent}
                  initiativeDrafts={initiativeDrafts}
                  setInitiativeDrafts={setInitiativeDrafts}
                  saveEncounterInitiative={saveEncounterInitiative}
                  rerollEncounterInitiative={rerollEncounterInitiative}
                  dropEncounterCombatant={dropEncounterCombatant}
                />
              </div>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
