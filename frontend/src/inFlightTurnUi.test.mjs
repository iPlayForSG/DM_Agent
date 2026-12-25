import test from "node:test";
import assert from "node:assert/strict";
import {
  buildThinkingFromInFlightTurn,
  didSubmittedMessageCommit,
  projectMessagesWithInFlightTurn,
} from "./inFlightTurnUi.js";
import { createEmptyDmThinking } from "./retryUi.js";

test("projectMessagesWithInFlightTurn appends running player message on reload mid-turn", () => {
  const base = [
    { index: 0, sender: "player", role: "user", text: "推开酒馆门" },
    { index: 1, sender: "dm", role: "assistant", text: "二楼有轻微声响。" },
  ];
  const projected = projectMessagesWithInFlightTurn(
    base,
    {
      turn_id: "turn-123",
      kind: "turn",
      player_message: "悄悄摸上二楼查看藏着的人",
    },
    "看看呢",
  );
  assert.equal(projected.length, 3);
  assert.equal(projected[2].sender, "player");
  assert.equal(projected[2].text, "悄悄摸上二楼查看藏着的人");
  assert.equal(projected[2].optimistic, true);
  assert.equal(projected[2].deliveryState, "processing");
  assert.match(projected[2].deliveryLabel, /后台生成中/);
});

test("projectMessagesWithInFlightTurn handles rewrite and retry branch projection", () => {
  const base = [
    { index: 0, sender: "player", role: "user", text: "旧行动1" },
    { index: 1, sender: "dm", role: "assistant", text: "旧回复1" },
    { index: 2, sender: "player", role: "user", text: "旧行动2" },
    { index: 3, sender: "dm", role: "assistant", text: "旧回复2" },
  ];
  const rewritten = projectMessagesWithInFlightTurn(
    base,
    {
      turn_id: "turn-rw",
      kind: "rewrite",
      target_message_index: 2,
      player_message: "改写后的行动2",
    },
    "g1",
  );
  assert.equal(rewritten.length, 3);
  assert.equal(rewritten[2].index, 2);
  assert.equal(rewritten[2].text, "改写后的行动2");
  assert.match(rewritten[2].deliveryLabel, /后台重写中/);

  const retried = projectMessagesWithInFlightTurn(
    base,
    {
      turn_id: "turn-rt",
      kind: "retry",
      target_message_index: 3,
      player_message: "旧行动2",
    },
    "g1",
  );
  assert.equal(retried.length, 3);
  assert.equal(retried[2].text, "旧行动2");
  assert.equal(Boolean(retried[2].optimistic), false);
});

test("buildThinkingFromInFlightTurn restores live output preview and elapsed timestamp", () => {
  const thinking = buildThinkingFromInFlightTurn(
    createEmptyDmThinking(),
    {
      turn_id: "turn-123",
      started_at_ms: 1700000000000,
      output_preview: "你屏住呼吸踏上第三级木阶……",
      segment_count: 1,
      waiting_for_model: true,
      roll_records: [{ record_id: "r1", total: 18, visibility: "hidden" }],
    },
    "已连接后台进行中的回合",
  );
  assert.equal(thinking.status, "running");
  assert.equal(thinking.expanded, true);
  assert.equal(thinking.startedAt, 1700000000000);
  assert.equal(thinking.output, "你屏住呼吸踏上第三级木阶……");
  assert.equal(thinking.rollRecords.length, 1);
  assert.equal(thinking.retryMessage, "已连接后台进行中的回合");
});

test("didSubmittedMessageCommit detects background commit vs external terminal advance", () => {
  const preVersion = "v10";
  const stillRunning = {
    state_version: "v10",
    in_flight_turn: { turn_id: "t1", player_message: "上二楼" },
    chat_history: [],
  };
  assert.equal(didSubmittedMessageCommit(stillRunning, preVersion, "上二楼"), false);

  const committedOwnTurn = {
    state_version: "v11",
    in_flight_turn: null,
    chat_history: [
      { role: "user", content: "上二楼" },
      { role: "assistant", content: "你看见了目标。" },
    ],
  };
  assert.equal(didSubmittedMessageCommit(committedOwnTurn, preVersion, "上二楼"), true);
  assert.equal(didSubmittedMessageCommit(committedOwnTurn, preVersion, "另一台设备试图发的新消息"), false);
});
