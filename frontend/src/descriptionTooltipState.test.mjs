import assert from "node:assert/strict";
import test from "node:test";
import { createTooltipController } from "./descriptionTooltipState.js";

function fixture() {
  let time = 0, serial = 0;
  const tasks = new Map();
  const controller = createTooltipController({ now: () => time,
    schedule: (callback, delay) => { const id = ++serial; tasks.set(id, { callback, at: time + delay }); return id; },
    cancel: (id) => tasks.delete(id),
  });
  return { controller, advance(delta) {
    const until = time + delta;
    while (true) {
      const next = [...tasks].filter(([, task]) => task.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      time = next[1].at; tasks.delete(next[0]); next[1].callback();
    }
    time = until;
  } };
}

test("连续悬停恰好1500毫秒后固定", () => {
  const { controller: c, advance } = fixture();
  c.enter("a"); advance(1499);
  assert.equal(c.getSnapshot().phase, "preview");
  advance(1); assert.deepEqual(c.getSnapshot(), { id: "a", phase: "pinned" });
});
test("提前移开取消固定，预览延迟关闭", () => {
  const { controller: c, advance } = fixture();
  c.enter("a"); advance(1400); c.leave("a"); advance(100);
  assert.equal(c.getSnapshot().phase, "preview");
  advance(80); assert.equal(c.getSnapshot().phase, "closed");
  advance(3000); assert.equal(c.getSnapshot().phase, "closed");
});
test("穿过触发词与浮窗的间隙暂停计时后继续", () => {
  const { controller: c, advance } = fixture();
  c.enter("a"); advance(1200); c.leave("a"); advance(100); c.enter("a"); advance(299);
  assert.equal(c.getSnapshot().phase, "preview"); advance(1);
  assert.equal(c.getSnapshot().phase, "pinned");
});
test("切换预览时旧计时器不能改变新窗口", () => {
  const { controller: c, advance } = fixture();
  c.enter("a"); advance(1200); c.leave("a"); c.enter("b"); advance(300);
  assert.deepEqual(c.getSnapshot(), { id: "b", phase: "preview" });
  advance(1200); assert.deepEqual(c.getSnapshot(), { id: "b", phase: "pinned" });
  c.close("a"); assert.equal(c.getSnapshot().id, "b");
});
test("固定后移开、点击空白和悬停其它词条都保持唯一窗口", () => {
  const { controller: c, advance } = fixture();
  c.enter("a"); advance(1500); c.leave("a"); c.dismissPreview("a"); c.enter("b"); c.pin("b"); advance(2000);
  assert.deepEqual(c.getSnapshot(), { id: "a", phase: "pinned" });
  c.close("a"); c.enter("b"); assert.equal(c.getSnapshot().id, "b");
});
test("键盘焦点只预览，明确激活固定，关闭不被旧定时器复活", () => {
  const { controller: c, advance } = fixture();
  c.focus("a"); advance(2000); assert.equal(c.getSnapshot().phase, "preview");
  c.pin("a"); assert.equal(c.getSnapshot().phase, "pinned");
  c.close("a"); advance(3000); assert.equal(c.getSnapshot().phase, "closed");
});
test("CK3 多层嵌套：父悬浮窗固定后可展开子法术面板、逐层固定与逐层关闭", () => {
  const { controller: c, advance } = fixture();
  c.enter("resource-guiding-bolt");
  advance(1500);
  assert.deepEqual(c.getLayers(), [
    { id: "resource-guiding-bolt", phase: "pinned", parentId: null },
  ]);

  // 在已固定的父窗内悬停《光导箭》，压入第 2 层预览
  c.enter("spell-guiding-bolt", "resource-guiding-bolt");
  assert.equal(c.getLayers().length, 2);
  assert.deepEqual(c.getLayers()[1], {
    id: "spell-guiding-bolt",
    phase: "preview",
    parentId: "resource-guiding-bolt",
  });

  // 移开子词条 180ms 后只收起第 2 层预览，父悬浮窗保持固定不关
  c.leave("spell-guiding-bolt");
  advance(180);
  assert.equal(c.getLayers().length, 1);
  assert.equal(c.getLayers()[0].id, "resource-guiding-bolt");

  // 再次悬停《光导箭》满 1.5 秒固定第 2 层，再在其内悬停第 3 层规则词条《优势》
  c.enter("spell-guiding-bolt", "resource-guiding-bolt");
  advance(1500);
  assert.equal(c.getLayers()[1].phase, "pinned");
  c.enter("term-advantage", "spell-guiding-bolt");
  assert.equal(c.getLayers().length, 3);
  assert.equal(c.getLayers()[2].id, "term-advantage");

  // 关闭第 2 层会连带剥离第 3 层，保留第 1 层；关闭第 1 层清空整栈
  c.close("spell-guiding-bolt");
  assert.equal(c.getLayers().length, 1);
  c.close("resource-guiding-bolt");
  assert.equal(c.getLayers().length, 0);
});

test("getLayerRole 为未打开词条返回稳定原始值 closed，避免悬停时全局重绘", () => {
  const { controller: c, advance } = fixture();
  assert.equal(c.getLayerRole("tip-a"), "closed");
  assert.equal(c.getLayerRole("tip-unopened"), "closed");

  c.enter("tip-a");
  assert.equal(c.getLayerRole("tip-a"), "preview:top");
  assert.equal(c.getLayerRole("tip-unopened"), "closed");

  advance(1500);
  assert.equal(c.getLayerRole("tip-a"), "pinned:top");
  c.enter("tip-b", "tip-a");
  assert.equal(c.getLayerRole("tip-a"), "pinned:buried");
  assert.equal(c.getLayerRole("tip-b"), "preview:top");
  assert.equal(c.getLayerRole("tip-unopened"), "closed");
});
