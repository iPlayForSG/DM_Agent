import { createEmptyDmThinking } from "./retryUi.js";
import { mergeRollRecords } from "./rollUi.js";

export function projectMessagesWithInFlightTurn(mappedMessages = [], inFlightTurn = null, gameId = "") {
  const settled = (mappedMessages || []).filter((item) => !item?.optimistic);
  if (!inFlightTurn) return settled;

  const kind = String(inFlightTurn.kind || "turn");
  const text = String(inFlightTurn.player_message || "").trim();
  const targetIndex = inFlightTurn.target_message_index;
  const turnKey = inFlightTurn.turn_id || gameId || "inflight";

  if (kind === "retry" && Number.isInteger(targetIndex)) {
    return settled.filter((item) => Number.isInteger(item.index) && item.index < targetIndex);
  }

  if (kind === "rewrite" && Number.isInteger(targetIndex)) {
    const preceding = settled.filter((item) => Number.isInteger(item.index) && item.index < targetIndex);
    if (!text) return preceding;
    return [
      ...preceding,
      {
        index: targetIndex,
        chatIndex: null,
        role: "user",
        sender: "player",
        text,
        optimistic: true,
        inFlightBackend: true,
        optimisticMessageId: `inflight-${turnKey}`,
        renderKey: `inflight-rewrite-${turnKey}`,
        deliveryState: "processing",
        deliveryLabel: "主持后台重写中…",
      },
    ];
  }

  if (!text) return settled;

  const lastSettled = settled[settled.length - 1];
  if (lastSettled?.sender === "player" && String(lastSettled.text || "").trim() === text) {
    return settled;
  }

  return [
    ...settled,
    {
      index: settled.length,
      chatIndex: null,
      role: "user",
      sender: "player",
      text,
      optimistic: true,
      inFlightBackend: true,
      optimisticMessageId: `inflight-${turnKey}`,
      renderKey: `inflight-player-${turnKey}`,
      deliveryState: "processing",
      deliveryLabel: "主持后台生成中…",
    },
  ];
}

export function buildThinkingFromInFlightTurn(currentThinking, inFlightTurn, statusNotice = "") {
  if (!inFlightTurn) return currentThinking || createEmptyDmThinking();
  const base = currentThinking?.status === "running" ? currentThinking : createEmptyDmThinking();
  const preview = String(inFlightTurn.output_preview || "");
  const existingOutput = String(base.output || "");
  const output = preview.length >= existingOutput.length ? preview : existingOutput;
  const retryMessage =
    String(inFlightTurn.retry_message || "").trim() ||
    statusNotice ||
    base.retryMessage ||
    "主持人正在后台继续生成本轮剧情，完成后将自动同步…";

  return {
    ...base,
    status: "running",
    expanded: currentThinking?.status === "running" ? Boolean(currentThinking.expanded) : true,
    startedAt: Number(inFlightTurn.started_at_ms || base.startedAt || Date.now()),
    output,
    segmentCount: Math.max(Number(inFlightTurn.segment_count || 0), Number(base.segmentCount || 0)),
    waitingForModel: Boolean(inFlightTurn.waiting_for_model),
    retryMessage,
    errorMessage: "",
    rollRecords: mergeRollRecords(base.rollRecords || [], inFlightTurn.roll_records || []),
  };
}

export function didSubmittedMessageCommit(latestState, preTurnStateVersion, submittedMessage = "") {
  if (!latestState || latestState.in_flight_turn) return false;
  const nextVersion = String(latestState.state_version || "").trim();
  const prevVersion = String(preTurnStateVersion || "").trim();
  if (!nextVersion || (prevVersion && nextVersion === prevVersion)) return false;

  const cleanSubmitted = String(submittedMessage || "").trim();
  if (!cleanSubmitted) {
    return Boolean(prevVersion && nextVersion !== prevVersion);
  }

  const pendingOriginal = String(latestState.pending_turn?.original_input || "").trim();
  if (pendingOriginal && pendingOriginal === cleanSubmitted) {
    return true;
  }

  const visibleMessages = (latestState.chat_history || []).filter((msg) => msg?.kind !== "tool_result");
  for (let idx = visibleMessages.length - 1; idx >= 0; idx -= 1) {
    const entry = visibleMessages[idx];
    if (entry?.role === "user") {
      return String(entry.content || "").trim() === cleanSubmitted;
    }
  }
  return false;
}
