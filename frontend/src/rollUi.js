export function mergeRollRecords(current = [], incoming = []) {
  const merged = new Map(current.map((record) => [record.record_id, record]));
  for (const record of incoming) {
    if (record?.record_id) merged.set(record.record_id, record);
  }
  return [...merged.values()];
}

export function rollSettlementLabel(record) {
  return {
    pending: "待提交", committed: "已记录", rolled_back: "本轮未提交",
    not_applied: "工具未成功", unknown: "提交状态待确认",
  }[record.settlement] || "待提交";
}

function keptNaturalDie(record) {
  // 旧记录只从实际保留的 d20 读取自然骰值；绝不按修正后总值或被丢弃的骰值误判。
  const kept = Array.isArray(record?.kept) ? record.kept : [];
  const dice = Array.isArray(record?.dice) ? record.dice : [];
  return record?.natural ?? (kept.length === 1 ? kept[0] : dice.length === 1 ? dice[0] : null);
}

export function rollOutcomeTone(record) {
  if (!record) return "";
  const natural = keptNaturalDie(record);
  if (record.kind === "attack") {
    const critical = record.critical ?? (natural === 20);
    if (critical) return "crit-success";
    if (natural === 1 && record.success === false) return "crit-fail";
  } else if (record.kind === "skill" || record.kind === "save") {
    if (record.critical === true || (natural === 20 && record.success !== false)) return "crit-success";
    if (natural === 1 && record.success === false) return "crit-fail";
  } else if (record.kind === "damage" && record.critical) {
    return "crit-success";
  }
  if (record.success === true) return "success";
  if (record.success === false) return "fail";
  return "";
}

export function rollOutcomeLabel(record) {
  const natural = keptNaturalDie(record);
  if (record.kind === "attack") {
    const critical = record.critical ?? (natural === 20);
    if (critical) return natural === 20 ? "自然20 · 重击" : "重击";
    if (natural === 1 && record.success === false) return "自然1 · 自动未命中";
  }
  if (record.kind === "skill" || record.kind === "save") {
    if (record.label === "死亡豁免") {
      if (natural === 20 && record.success !== false) return "自然20 · 大成功（恢复1HP）";
      if (natural === 1 && record.success === false) return "自然1 · 大失败（记2次失败）";
    }
    if (record.critical === true || (natural === 20 && record.success !== false)) {
      return "自然20 · 大成功";
    }
    if (natural === 1 && record.success === false) {
      return "自然1 · 大失败";
    }
  }
  if (record.kind === "damage" && record.critical) return "重击伤害";
  return record.success == null ? "" : record.success ? "成功" : "失败";
}
