const CONFIGURED_BACKEND_BASE = (import.meta.env?.VITE_BACKEND_URL || "").replace(/\/$/, "");
const BACKEND_BASE = import.meta.env?.DEV ? "" : CONFIGURED_BACKEND_BASE;
const API_PREFIX = BACKEND_BASE ? `${BACKEND_BASE}/api/v1` : "/api/v1";

function readableHttpError(response, detail = "") {
  const normalizedDetail = String(detail || "").trim();
  if (response.status >= 500) return "模型或后端服务暂时不可用，请稍后重新载入存档确认进度。";
  if (normalizedDetail && !/^\d{3}(?:\s+OK)?$/i.test(normalizedDetail)) return normalizedDetail;
  if (response.status === 404) return "没有找到对应的存档或页面，请返回主页重新选择。";
  return `请求未能完成（${response.status}）。请稍后重试。`;
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_PREFIX}${path}`, {
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
      ...options,
    });
  } catch (error) {
    if (error?.name === "AbortError") throw new Error("主持服务等待超时，请重新载入存档确认当前进度。");
    throw new Error("无法连接后端服务，请确认启动脚本仍在运行，然后刷新页面重试。");
  }

  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json();
      detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail || payload);
    } catch {
      // ignore JSON parse errors for empty bodies
    }
    throw Object.assign(new Error(readableHttpError(response, detail)), {
      status: response.status,
      detail,
    });
  }

  return response.json();
}

function parseSseBlock(block) {
  let event = "message";
  const dataLines = [];

  for (const rawLine of block.split(/\r?\n/)) {
    if (!rawLine || rawLine.startsWith(":")) continue;

    const separatorIndex = rawLine.indexOf(":");
    const field = separatorIndex >= 0 ? rawLine.slice(0, separatorIndex) : rawLine;
    let value = separatorIndex >= 0 ? rawLine.slice(separatorIndex + 1) : "";
    if (value.startsWith(" ")) value = value.slice(1);

    if (field === "event") event = value || "message";
    if (field === "data") dataLines.push(value);
  }

  if (dataLines.length === 0) return null;

  const rawData = dataLines.join("\n");
  let data = rawData;
  try {
    data = JSON.parse(rawData);
  } catch {
    // SSE data can be plain text. Keep it as-is when it is not JSON.
  }

  return { event, data };
}

function streamErrorMessage(data) {
  if (!data) return "流式回合请求失败。";
  if (data.code === "turn_not_committed") {
    const rawDetail = String(data.detail || "").trim();
    const isConn = /连接|connection|httpConnectionFailed/i.test(rawDetail);
    const reason = isConn ? "模型连接失败" : "本次尝试未能完成";
    const cleanDetail = !isConn
      ? rawDetail
          .replace(/^回合失败，原剧情分支未改变。?$/, "")
          .replace(/^连续工具调用失败，本回合已回滚[：:]\s*/, "规则工具结算冲突：")
          .replace(/^本回合执行失败，已保留回合前状态[：:]\s*/, "")
          .trim()
      : "";
    const detailSuffix = cleanDetail ? `（${cleanDetail}）` : "";
    return `${reason}${detailSuffix}，所有待定变化均未提交，原剧情已保留。可以重新尝试。`;
  }
  const detail = typeof data === "string" ? data : data.detail || data.error || JSON.stringify(data);
  if (/connection error|connection reset|peer closed|timed?\s*out|network|dm agent request failed|model invocation failed/i.test(String(detail))) {
    return "模型服务连接中断。请重新载入存档确认当前进度后再试。";
  }
  return detail;
}

export async function loadLobby() {
  const [gamesPayload, charactersPayload, classesPayload, monstersPayload] = await Promise.all([
    request("/games"),
    request("/characters"),
    request("/library/classes"),
    request("/monsters"),
  ]);

  return {
    games: gamesPayload.games || [],
    characters: charactersPayload.characters || [],
    classes: classesPayload.classes || [],
    monsters: monstersPayload.monsters || [],
  };
}

export async function loadSpells(className) {
  const payload = await request(`/library/spells/${encodeURIComponent(className)}`);
  return payload.spells || [];
}

export async function loadCharacterCreationOptions(payload) {
  return request("/rules/character-creation-options", { method: "POST", body: JSON.stringify(payload) });
}

export async function loadCharacterBuilder() {
  return request("/rules/character-builder");
}

export async function generateAbilityScores(payload) {
  return request("/rules/ability-scores", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function saveCharacter(draft) {
  return request("/characters", {
    method: "POST",
    body: JSON.stringify(draft),
  });
}

export async function loadCharacter(identifier) {
  return request(`/characters/${encodeURIComponent(identifier)}`);
}

export async function updateCharacterPersona(identifier, payload) {
  return request(`/characters/${encodeURIComponent(identifier)}/persona`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function toggleStandaloneCharacterEquip(identifier, payload) {
  return request(`/characters/${encodeURIComponent(identifier)}/equip`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function toggleGameCharacterEquip(gameId, characterId, payload) {
  return request(
    `/games/${encodeURIComponent(gameId)}/characters/${encodeURIComponent(characterId)}/equip`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function deleteCharacter(identifier) {
  return request(`/characters/${encodeURIComponent(identifier)}/delete`, {
    method: "POST",
  });
}

export async function deleteCharacters(identifiers) {
  return request("/characters/batch-delete", {
    method: "POST",
    body: JSON.stringify({ ids: identifiers }),
  });
}

export async function saveMonsterTemplate(draft) {
  return request("/monsters", {
    method: "POST",
    body: JSON.stringify(draft),
  });
}

export async function loadMonsterTemplate(monsterId) {
  return request(`/monsters/${encodeURIComponent(monsterId)}`);
}

export async function createGame(payload) {
  return request("/games", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateCombatControl(gameId, characterId, controller, stateVersion) {
  return request(`/games/${encodeURIComponent(gameId)}/characters/${encodeURIComponent(characterId)}/combat-control`, {
    method: "PUT",
    body: JSON.stringify({ controller, state_version: stateVersion }),
  });
}

export async function previewCharacterLevelUp(gameId, characterId, payload = {}) {
  return request(`/games/${encodeURIComponent(gameId)}/characters/${encodeURIComponent(characterId)}/level-up-options`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function commitCharacterLevelUp(gameId, characterId, payload = {}) {
  return request(`/games/${encodeURIComponent(gameId)}/characters/${encodeURIComponent(characterId)}/level-up`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function loadGame(gameId) {
  return request(`/games/${encodeURIComponent(gameId)}`);
}

export async function deleteGame(gameId) {
  return request(`/games/${encodeURIComponent(gameId)}/delete`, {
    method: "POST",
  });
}

export async function deleteGames(gameIds) {
  return request("/games/batch-delete", {
    method: "POST",
    body: JSON.stringify({ ids: gameIds }),
  });
}

export async function deleteGameMessage(gameId, messageIndex) {
  return request(`/games/${encodeURIComponent(gameId)}/messages/${encodeURIComponent(messageIndex)}/delete`, {
    method: "POST",
  });
}

export async function rewriteGameMessage(gameId, messageIndex, message, handlers, options = {}) {
  const payload = options.expectedStateVersion
    ? { message, expected_state_version: options.expectedStateVersion }
    : { message };
  if (handlers) {
    return requestTurnStream(
      `/games/${encodeURIComponent(gameId)}/messages/${messageIndex}/rewrite?stream=true`,
      payload,
      handlers,
      options,
    );
  }
  return request(`/games/${encodeURIComponent(gameId)}/messages/${encodeURIComponent(messageIndex)}/rewrite`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function retryGameMessage(gameId, messageIndex, handlers, options = {}) {
  const payload = options.expectedStateVersion
    ? { expected_state_version: options.expectedStateVersion }
    : {};
  if (handlers) {
    return requestTurnStream(
      `/games/${encodeURIComponent(gameId)}/messages/${messageIndex}/retry?stream=true`,
      payload,
      handlers,
      options,
    );
  }
  return request(`/games/${encodeURIComponent(gameId)}/messages/${encodeURIComponent(messageIndex)}/retry`, {
    method: "POST",
    ...(options.expectedStateVersion ? { body: JSON.stringify(payload) } : {}),
  });
}

export async function loadActionOptions(gameId) {
  return request(`/games/${encodeURIComponent(gameId)}/action-options`);
}

export async function updateReplyLength(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/reply-length`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function compactGameContext(gameId, { archiveChapter = false, expectedStateVersion } = {}) {
  const payload = { archive_chapter: Boolean(archiveChapter) };
  if (expectedStateVersion) {
    payload.expected_state_version = expectedStateVersion;
  }
  return request(`/games/${encodeURIComponent(gameId)}/compact`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resetGameTokenUsage(gameId) {
  return request(`/games/${encodeURIComponent(gameId)}/token-usage/reset`, {
    method: "POST",
  });
}


export async function loadModelConfig() {
  return request("/llm/config");
}

export async function loadModelHealth() {
  return request("/health/llm");
}

export async function updateModelConfig(payload) {
  return request("/llm/config", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function selectModelConfig(profileId) {
  return request("/llm/config/select", {
    method: "POST",
    body: JSON.stringify({ profile_id: profileId }),
  });
}

export async function deleteModelConfig(profileId) {
  return request(`/llm/profiles/${encodeURIComponent(profileId)}/delete`, {
    method: "POST",
  });
}

export async function selectAdventure(gameId, adventureId, options = {}) {
  return request(`/games/${encodeURIComponent(gameId)}/select-adventure`, {
    method: "POST",
    body: JSON.stringify({ adventure_id: adventureId, ...options }),
  });
}

export async function startEncounter(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/start`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function addEncounterEnemy(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/add-enemy`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function spawnEncounterTemplate(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/spawn-template`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function endEncounter(gameId) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/end`, {
    method: "POST",
  });
}

export async function removeEncounterCombatant(gameId, combatantRef) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/remove-combatant`, {
    method: "POST",
    body: JSON.stringify({ combatant_ref: combatantRef }),
  });
}

export async function setEncounterInitiative(gameId, combatantRef, initiative) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/set-initiative`, {
    method: "POST",
    body: JSON.stringify({ combatant_ref: combatantRef, initiative }),
  });
}

export async function rollEncounterInitiative(gameId, combatantRef) {
  return request(`/games/${encodeURIComponent(gameId)}/encounters/roll-initiative`, {
    method: "POST",
    body: JSON.stringify({ combatant_ref: combatantRef }),
  });
}

export async function submitTurn(gameId, message, options = {}) {
  const payload = options.expectedStateVersion
    ? { message, expected_state_version: options.expectedStateVersion }
    : { message };
  return request(`/games/${encodeURIComponent(gameId)}/turns`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function streamTurn(gameId, message, handlers = {}, options = {}) {
  const payload = options.expectedStateVersion
    ? { message, expected_state_version: options.expectedStateVersion }
    : { message };
  return requestTurnStream(`/games/${encodeURIComponent(gameId)}/turns/stream`, payload, handlers, options);
}

export async function readStreamChunk(reader, timeoutMs = 45000, externalSignal = null) {
  let timer;
  let onExternalAbort;
  try {
    const races = [
      reader.read(),
      new Promise((_, reject) => {
        timer = setTimeout(() => {
          reject(new Error("主持连接长时间没有响应，请重新载入存档确认进度；不要重复发送同一行动。"));
          void reader.cancel().catch(() => {});
        }, timeoutMs);
      }),
    ];
    if (externalSignal) {
      races.push(
        new Promise((_, reject) => {
          onExternalAbort = () => {
            const abortErr = Object.assign(new Error("连接已切至最新存档同步。"), {
              name: "AbortError",
              abortedExternal: true,
            });
            reject(abortErr);
            void reader.cancel().catch(() => {});
          };
          if (externalSignal.aborted) {
            onExternalAbort();
          } else {
            externalSignal.addEventListener("abort", onExternalAbort, { once: true });
          }
        }),
      );
    }
    return await Promise.race(races);
  } finally {
    clearTimeout(timer);
    if (externalSignal && onExternalAbort) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }
}

async function requestTurnStream(path, body, handlers, requestOptions = {}) {
  let response;
  const externalSignal = requestOptions?.signal || null;
  const controller = new AbortController();
  let timedOutHeader = false;
  const headerTimeout = setTimeout(() => {
    timedOutHeader = true;
    controller.abort();
  }, 45000);
  const forwardExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) controller.abort();
    else externalSignal.addEventListener("abort", forwardExternalAbort, { once: true });
  }
  try {
    response = await fetch(`${API_PREFIX}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
  } catch (error) {
    if (externalSignal?.aborted) {
      throw Object.assign(new Error("连接已切至最新存档同步。"), {
        name: "AbortError",
        abortedExternal: true,
      });
    }
    if (error?.name === "AbortError" || timedOutHeader) {
      throw new Error("主持连接等待超时，请重新载入存档确认进度；不要重复发送同一行动。");
    }
    throw new Error("无法连接后端服务，请确认启动脚本仍在运行，然后刷新页面重试。");
  } finally {
    clearTimeout(headerTimeout);
    if (externalSignal) externalSignal.removeEventListener("abort", forwardExternalAbort);
  }

  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json();
      detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail || payload);
    } catch {
      // ignore JSON parse errors for empty bodies
    }
    throw Object.assign(new Error(readableHttpError(response, detail)), {
      status: response.status,
      detail,
    });
  }

  if (!response.body) {
    const payload = await response.json();
    handlers.onResult?.(payload, "turn.completed");
    return payload;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let finalPayload = null;
  let streamError = null;

  const dispatchBlock = (block) => {
    const parsed = parseSseBlock(block);
    if (!parsed) return;

    handlers.onEvent?.(parsed.event, parsed.data);
    if (parsed.event === "agent.output.started") handlers.onAgentOutput?.(parsed.data, "started");
    if (parsed.event === "agent.output.delta") handlers.onAgentOutput?.(parsed.data, "delta");
    if (parsed.event === "agent.output.completed") handlers.onAgentOutput?.(parsed.data, "completed");
    if (parsed.event === "turn.node") handlers.onNode?.(parsed.data);
    if (parsed.event === "rag.completed") handlers.onRag?.(parsed.data);
    if (parsed.event === "tool.completed") handlers.onTool?.(parsed.data);
    if (parsed.event === "roll.recorded") handlers.onRoll?.(parsed.data?.roll_records || []);
    if (parsed.event === "validation.note") handlers.onValidation?.(parsed.data);
    if (parsed.event === "turn.completed" || parsed.event === "turn.input_required") {
      finalPayload = parsed.data;
      handlers.onResult?.(parsed.data, parsed.event);
    }
    if (parsed.event === "turn.error") {
      streamError = new Error(streamErrorMessage(parsed.data));
      streamError.turnFailure = parsed.data;
      handlers.onError?.(parsed.data);
    }
  };

  try {
    for (;;) {
      const { done, value } = await readStreamChunk(reader, 45000, externalSignal);
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || "";
      for (const block of blocks) dispatchBlock(block);
      // 收到服务端已提交的最终载荷即可完成；不能再等待代理或浏览器关闭 TCP 连接。
      if (finalPayload || streamError) break;
    }
  } catch (error) {
    if (streamError) throw streamError;
    if (error?.abortedExternal || externalSignal?.aborted) throw error;
    if (error?.message?.includes("长时间没有响应")) throw error;
    throw new Error("与主持服务的连接意外中断，请重新载入存档确认当前进度。");
  } finally {
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }

  buffer += decoder.decode();
  if (buffer.trim()) dispatchBlock(buffer);

  if (streamError) throw streamError;
  if (!finalPayload) throw new Error("流式回合没有返回结果。");
  return finalPayload;
}

export async function advanceTurn(gameId) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/advance-turn`, {
    method: "POST",
  });
}

export async function attackAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/attack`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function skillCheckAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/skill-check`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function savingThrowAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/saving-throw`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function castSpellAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/cast-spell`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function useItemAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/use-item`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function useFeatureAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/use-feature`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function currencyAction(gameId, payload) {
  return request(`/games/${encodeURIComponent(gameId)}/actions/currency`, {
    method: "POST", body: JSON.stringify(payload),
  });
}
