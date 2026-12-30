export const TOOLTIP_PIN_DELAY = 1500;
export const TOOLTIP_HIDE_DELAY = 180;
export const MAX_TOOLTIP_DEPTH = 5;

export function createTooltipController({ now = Date.now, schedule = setTimeout, cancel = clearTimeout } = {}) {
  let layers = Object.freeze([]);
  let snapshot = { id: null, phase: "closed" };
  const listeners = new Set();
  let pinTimer;
  let closeTimer;
  let timerOwnerId = null;
  let enteredAt = null;
  let elapsed = 0;

  const publish = (nextLayers) => {
    layers = Object.freeze(nextLayers.map((l) => Object.freeze({ ...l })));
    const top = layers[layers.length - 1];
    snapshot = top ? { id: top.id, phase: top.phase } : { id: null, phase: "closed" };
    listeners.forEach((listener) => listener());
  };

  const cancelTimers = () => {
    cancel(pinTimer);
    cancel(closeTimer);
    pinTimer = undefined;
    closeTimer = undefined;
  };

  const open = (id, parentId = null) => {
    if (!id) return false;
    if (parentId == null) {
      const hasOtherPinnedRoot = layers.some((l) => l.phase === "pinned") && layers[0]?.id !== id;
      if (hasOtherPinnedRoot) return false;
      if (layers.length > 0 && layers[0].id === id) {
        if (layers.length > 1 && layers.slice(1).some((l) => l.phase === "pinned")) {
          return false;
        }
        if (timerOwnerId === id) cancel(closeTimer);
        return true;
      }
      cancelTimers();
      elapsed = 0;
      enteredAt = null;
      timerOwnerId = id;
      publish([{ id, phase: "preview", parentId: null }]);
      return true;
    }

    const parentIdx = layers.findIndex((l) => l.id === parentId);
    if (parentIdx === -1) return false;
    if (layers.slice(parentIdx + 1).some((l) => l.phase === "pinned" && l.id !== id)) {
      return false;
    }
    const existingIdx = layers.findIndex((l) => l.id === id);
    if (existingIdx !== -1) {
      if (timerOwnerId === id) cancel(closeTimer);
      return true;
    }
    if (parentIdx + 1 >= MAX_TOOLTIP_DEPTH) return false;
    cancelTimers();
    elapsed = 0;
    enteredAt = null;
    timerOwnerId = id;
    publish([...layers.slice(0, parentIdx + 1), { id, phase: "preview", parentId }]);
    return true;
  };

  const close = (id) => {
    const idx = layers.findIndex((l) => l.id === id);
    if (idx === -1) return;
    cancelTimers();
    elapsed = 0;
    enteredAt = null;
    timerOwnerId = null;
    publish(layers.slice(0, idx));
  };

  return {
    getSnapshot: () => snapshot,
    getLayers: () => layers,
    getLayerRole(id) {
      if (!id || layers.length === 0) return "closed";
      const idx = layers.findIndex((l) => l.id === id);
      if (idx === -1) return "closed";
      const isTop = idx === layers.length - 1;
      return `${layers[idx].phase}:${isTop ? "top" : "buried"}`;
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    focus: (id, parentId = null) => open(id, parentId),
    enter(id, parentId = null) {
      const existingIdx = layers.findIndex((l) => l.id === id);
      if (existingIdx !== -1 && existingIdx < layers.length - 1) {
        if (timerOwnerId === id) cancel(closeTimer);
        return;
      }
      if (!open(id, parentId)) return;
      const layer = layers.find((l) => l.id === id);
      if (!layer || layer.phase === "pinned") return;
      if (timerOwnerId === id && enteredAt !== null) return;
      if (timerOwnerId !== id) {
        elapsed = 0;
        timerOwnerId = id;
      }
      enteredAt = now();
      cancel(pinTimer);
      pinTimer = schedule(() => {
        const curIdx = layers.findIndex((l) => l.id === id);
        if (curIdx !== -1 && layers[curIdx].phase === "preview" && timerOwnerId === id && enteredAt !== null) {
          cancelTimers();
          enteredAt = null;
          elapsed = 0;
          publish(
            layers.map((l, idx) => (idx <= curIdx ? { ...l, phase: "pinned" } : l)),
          );
        }
      }, Math.max(0, TOOLTIP_PIN_DELAY - elapsed));
    },
    leave(id) {
      const idx = layers.findIndex((l) => l.id === id);
      if (idx === -1 || layers[idx].phase === "pinned") return;
      if (idx < layers.length - 1) {
        if (timerOwnerId === id && enteredAt !== null) {
          elapsed += Math.max(0, now() - enteredAt);
          enteredAt = null;
          cancel(pinTimer);
        }
        return;
      }
      if (timerOwnerId === id && enteredAt !== null) {
        elapsed += Math.max(0, now() - enteredAt);
      }
      enteredAt = null;
      cancel(pinTimer);
      cancel(closeTimer);
      timerOwnerId = id;
      closeTimer = schedule(() => {
        const top = layers[layers.length - 1];
        if (top && top.id === id && top.phase === "preview") close(id);
      }, TOOLTIP_HIDE_DELAY);
    },
    pin(id, parentId = null) {
      if (!open(id, parentId)) return;
      const idx = layers.findIndex((l) => l.id === id);
      if (idx === -1) return;
      cancelTimers();
      enteredAt = null;
      elapsed = 0;
      publish(layers.map((l, i) => (i <= idx ? { ...l, phase: "pinned" } : l)));
    },
    dismissPreview(id) {
      const idx = layers.findIndex((l) => l.id === id);
      if (idx !== -1 && layers[idx].phase === "preview" && idx === layers.length - 1) {
        close(id);
      }
    },
    close,
    closeAll() {
      if (layers.length === 0) return;
      cancelTimers();
      elapsed = 0;
      enteredAt = null;
      timerOwnerId = null;
      publish([]);
    },
  };
}

export const descriptionTooltipController = createTooltipController();
