import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_VISIBLE_CHAT_ROUNDS,
  LOAD_MORE_CHAT_ROUNDS_STEP,
  computeChatRoundWindow,
} from "./chatPagination.js";
import { mapMessages } from "./dndLabels.js";

function buildSyntheticHistory(roundCount, { withOpeningDm = true } = {}) {
  const msgs = [];
  let idx = 0;
  if (withOpeningDm) {
    msgs.push({ index: idx, chatIndex: idx, sender: "dm", role: "assistant", text: "开场序幕" });
    idx += 1;
  }
  for (let r = 1; r <= roundCount; r += 1) {
    msgs.push({ index: idx, chatIndex: idx, sender: "player", role: "user", text: `第${r}轮行动` });
    idx += 1;
    msgs.push({ index: idx, chatIndex: idx, sender: "dm", role: "assistant", text: `第${r}轮剧情` });
    idx += 1;
  }
  return msgs;
}

test("默认只展示最近 5 轮对话，且保留原始 chatIndex 供重写与重试使用", () => {
  const msgs = buildSyntheticHistory(34, { withOpeningDm: true });
  const win = computeChatRoundWindow(msgs, DEFAULT_VISIBLE_CHAT_ROUNDS);

  assert.equal(win.totalRounds, 34);
  assert.equal(win.shownRounds, 5);
  assert.equal(win.hiddenRounds, 29);
  assert.equal(win.nextLoadCount, LOAD_MORE_CHAT_ROUNDS_STEP);
  assert.equal(win.displayedMessages.length, 10);
  assert.equal(win.displayedMessages[0].text, "第30轮行动");
  assert.equal(win.displayedMessages[0].chatIndex, msgs[win.sliceStart].chatIndex);
  assert.equal(win.displayedMessages.at(-1).text, "第34轮剧情");
});

test("每次点击加载更多向前多展示 10 轮，加载至顶时完整并入开场序幕", () => {
  const msgs = buildSyntheticHistory(24, { withOpeningDm: true });

  const step1 = computeChatRoundWindow(msgs, 5 + 10);
  assert.equal(step1.shownRounds, 15);
  assert.equal(step1.hiddenRounds, 9);
  assert.equal(step1.nextLoadCount, 9);
  assert.equal(step1.displayedMessages[0].text, "第10轮行动");

  const step2 = computeChatRoundWindow(msgs, 5 + 20);
  assert.equal(step2.shownRounds, 24);
  assert.equal(step2.hiddenRounds, 0);
  assert.equal(step2.sliceStart, 0);
  assert.equal(step2.displayedMessages[0].text, "开场序幕");
  assert.equal(step2.displayedMessages.length, msgs.length);
});

test("不足或恰好 5 轮时直接展示全部消息（含开场序幕）", () => {
  const msgs = buildSyntheticHistory(5, { withOpeningDm: true });
  const win = computeChatRoundWindow(msgs, 5);
  assert.equal(win.hiddenRounds, 0);
  assert.equal(win.sliceStart, 0);
  assert.equal(win.displayedMessages.length, 11);
});

test("mapMessages 跳过 tool_result 并保持 visibleDialogueCount 与后端压缩分隔标记 1:1 对齐", () => {
  const rawHistory = [
    { role: "assistant", content: "开场序幕" },
    { role: "user", content: "第1轮行动" },
    { role: "system", kind: "tool_result", content: '{"ok":true}' },
    { role: "assistant", content: "第1轮剧情" },
    { role: "user", content: "第2轮行动" },
    { role: "assistant", content: "第2轮剧情" },
  ];
  const mapped = mapMessages(rawHistory, []);
  assert.equal(mapped.length, 5);
  assert.deepEqual(
    mapped.map((m) => m.visibleDialogueCount),
    [1, 2, 3, 4, 5],
  );
});
