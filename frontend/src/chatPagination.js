export const DEFAULT_VISIBLE_CHAT_ROUNDS = 5;
export const LOAD_MORE_CHAT_ROUNDS_STEP = 10;

/**
 * 将对话消息序列按“玩家提问 → DM/系统响应”切分为对话轮次（开场前导 DM 序幕归入第 1 轮），
 * 并按 `visibleRoundLimit` 返回仅包含尾部近期轮次的切片及折叠统计。
 * 注意：保留每条消息原始对象与 `index` / `chatIndex` 引用不变，确保重写、重试、删除索引 100% 准确。
 */
export function computeChatRoundWindow(messages = [], visibleRoundLimit = DEFAULT_VISIBLE_CHAT_ROUNDS) {
  const list = Array.isArray(messages) ? messages : [];
  if (list.length === 0) {
    return {
      displayedMessages: [],
      sliceStart: 0,
      totalRounds: 0,
      shownRounds: 0,
      hiddenRounds: 0,
      hiddenMessages: 0,
      nextLoadCount: 0,
    };
  }

  const playerIndices = [];
  for (let idx = 0; idx < list.length; idx += 1) {
    if (list[idx]?.sender === "player") {
      playerIndices.push(idx);
    }
  }

  // 若存在玩家消息，第 1 条玩家消息之前的开场白并入第 1 轮（避免加载到顶时剩单条开场白悬空）
  const roundStarts =
    playerIndices.length === 0
      ? [0]
      : [0, ...playerIndices.slice(1)];

  const totalRounds = roundStarts.length;
  const clampedLimit = Math.max(1, Number.parseInt(visibleRoundLimit, 10) || DEFAULT_VISIBLE_CHAT_ROUNDS);

  if (totalRounds <= clampedLimit) {
    return {
      displayedMessages: list,
      sliceStart: 0,
      totalRounds,
      shownRounds: totalRounds,
      hiddenRounds: 0,
      hiddenMessages: 0,
      nextLoadCount: 0,
    };
  }

  const firstShownRoundIdx = totalRounds - clampedLimit;
  const sliceStart = roundStarts[firstShownRoundIdx];
  const hiddenRounds = firstShownRoundIdx;

  return {
    displayedMessages: list.slice(sliceStart),
    sliceStart,
    totalRounds,
    shownRounds: clampedLimit,
    hiddenRounds,
    hiddenMessages: sliceStart,
    nextLoadCount: Math.min(LOAD_MORE_CHAT_ROUNDS_STEP, hiddenRounds),
  };
}
