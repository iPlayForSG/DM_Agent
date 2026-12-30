"""长流程战役编年史与 Codex 双层记忆编译（分板块保底配额 + 跨章按需召回）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from context_compact import (
    DM_SUMMARY_PREFIX,
    compute_active_verbatim_cutoff,
    compute_budgeted_history_cutoff,
    recall_relevant_chapter_archives,
    reconcile_compaction_for_state,
    render_uncompacted_bridge,
    visible_dialogue_messages,
)
from models import GameState


def format_campaign_time(seconds: int) -> str:
    """将游戏内累计秒数格式化为可读战役历法（第 X 天 HH:MM）。"""
    total = max(0, int(seconds or 0))
    day = total // 86400 + 1
    rem = total % 86400
    hours = rem // 3600
    minutes = (rem % 3600) // 60
    return f"第 {day} 天 {hours:02d}:{minutes:02d}"


def append_chronicle_entry(state: GameState, kind: str, title: str, summary: str) -> Dict[str, Any]:
    """向战役编年史追加一条结构化里程碑记录（休整、战斗收尾、章节推进、升级等）。"""
    entry = {
        "turn": int(state.turn_number),
        "time": format_campaign_time(state.rules_time_seconds),
        "kind": str(kind or "event").strip(),
        "title": str(title or "").strip()[:120],
        "summary": str(summary or "").strip()[:320],
    }
    state.campaign.chronicle_entries.append(entry)
    if len(state.campaign.chronicle_entries) > 80:
        state.campaign.chronicle_entries = state.campaign.chronicle_entries[-80:]
    return entry


def _compact_line(text: str, limit: int = 180) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _fit_lines_within_budget(header: str, lines: List[str], budget: int) -> str:
    if not lines or budget <= len(header) + 8:
        return ""
    kept: List[str] = []
    used = len(header) + 1
    for line in lines:
        clean = str(line or "").rstrip()
        if not clean:
            continue
        if used + len(clean) + 1 <= budget:
            kept.append(clean)
            used += len(clean) + 1
        else:
            rem = budget - used - 1
            if not kept and rem > 48:
                kept.append(clean[: rem - 1].rstrip() + "…")
            break
    if not kept:
        return ""
    return f"{header}\n" + "\n".join(kept)


def compute_anchored_history_start(
    total_messages: int,
    *,
    min_window: int = 8,
    block_step: int = 6,
) -> int:
    """兼容旧调用签名：按固定块步长锚定近期对话窗口起点。实际带字数预算的窗口起点请优先使用 `compute_budgeted_history_cutoff`。"""
    total = max(0, int(total_messages or 0))
    step = max(2, int(block_step or 6))
    floor_win = max(2, int(min_window or 8))
    if total <= floor_win + step - 1:
        return 0
    return max(0, ((total - floor_win) // step) * step)


def format_recalled_chapter_archives(
    state: GameState,
    query_text: str = "",
    *,
    max_chars: int = 1600,
) -> str:
    """为尾部近因注意力区（Tier 3）按需召回命中的过往大章深度档案，避免污染 Tier 1 静态前缀。"""
    reconcile_compaction_for_state(state)
    recalled = recall_relevant_chapter_archives(state, query_text=query_text, max_recalled=2)
    if not recalled:
        return ""
    blocks: List[str] = []
    per_budget = max(420, (max_chars - 40) // len(recalled))
    for arc in recalled:
        detail = str(arc.detailed_handoff or arc.executive_digest or "").strip()
        if not detail:
            continue
        if len(detail) > per_budget:
            detail = detail[: per_budget - 1].rstrip() + "…"
        blocks.append(f"· 第 {arc.chapter_number} 章《{arc.chapter_title}》（{arc.archived_at_time or '已归档'}）：\n{detail}")
    return "\n\n".join(blocks)[:max_chars].strip()


def compile_campaign_chronicle(
    state: GameState,
    max_chars: int = 5600,
    recent_chat_window: Optional[int] = None,
    *,
    anchored_cutoff: Optional[int] = None,
) -> str:
    """编译分板块保底配额的长流程战役记忆（Tier 1 跨回合准静态层）：
    1. 战役主线与已归档大章常驻精要索引（配额 ~24%）
    2. Codex 风格当前章滚动交接检查点 + 未压缩过渡对话无损桥接（配额 ~36%）
    3. 队伍掌握的核心证据与角色重大经历（独立保底配额 ~22%，绝不被前序章节挤饿死）
    4. 战役编年史里程碑、近期搜索与日志（配额 ~18%，闲置配额自动顺延共享）
    """
    reconcile_compaction_for_state(state)
    visible = visible_dialogue_messages(state)
    cutoff = (
        max(0, min(len(visible), int(anchored_cutoff)))
        if anchored_cutoff is not None
        else (
            compute_active_verbatim_cutoff(state, visible)
            if recent_chat_window is None
            else max(0, len(visible) - max(0, int(recent_chat_window)))
        )
    )
    comp = state.campaign.compaction

    # --- 板块 1：战役主线与已归档大章索引 ---
    arc_lines: List[str] = []
    adventure = state.campaign.selected_adventure()
    if adventure:
        arc_lines.append(f"当前冒险：《{adventure.title}》")
        if adventure.summary:
            arc_lines.append(f"冒险前提：{_compact_line(adventure.summary, 220)}")
    else:
        arc_lines.append(f"当前战役：{state.title or state.game_id or '未命名战役'}")
    if state.campaign.current_location:
        arc_lines.append(f"当前位置：{state.campaign.current_location}")
    if state.campaign.active_objectives:
        arc_lines.append("当前目标：" + "；".join(state.campaign.active_objectives[:6]))
    if state.campaign.current_chapter_title:
        chapter_prefix = f"第 {state.campaign.current_chapter_number} 章 " if state.campaign.current_chapter_number else ""
        summary_suffix = (
            f"（{_compact_line(state.campaign.current_chapter_summary, 160)}）"
            if state.campaign.current_chapter_summary
            else ""
        )
        arc_lines.append(f"当前章节：{chapter_prefix}《{state.campaign.current_chapter_title}》{summary_suffix}")

    archived_nums = {a.chapter_number for a in (comp.chapter_archives or [])}
    for arc in (comp.chapter_archives or [])[-8:]:
        digest = _compact_line(arc.executive_digest or arc.public_summary, 210)
        arc_lines.append(f"- [已归档大章 {arc.chapter_number}] 《{arc.chapter_title}》：{digest}")
    for chapter in (state.campaign.completed_chapters or [])[-5:]:
        if chapter.chapter_number in archived_nums:
            continue
        status_text = "已完成" if chapter.status == "completed" else "进行中"
        arc_lines.append(
            f"- 第 {chapter.chapter_number} 章《{chapter.title}》（{status_text}）：{_compact_line(chapter.summary, 180)}"
        )

    # --- 板块 2：Codex 当前章交接检查点 + 过渡桥接 ---
    handoff_parts: List[str] = []
    if comp.active_handoff and comp.active_handoff.handoff_markdown.strip():
        hd = comp.active_handoff
        handoff_parts.append(
            f"{DM_SUMMARY_PREFIX}\n"
            f"（检查点代数 #{hd.window_number} · 已覆盖前 {hd.covered_visible_count} 条对话）\n"
            f"{hd.handoff_markdown.strip()}"
        )
        if hd.overused_imagery_blacklist:
            handoff_parts.append(
                "【防复读换镜提示】前序轮次已高频使用以下修辞/分镜，后续描写请彻底换用新意象："
                + "、".join(hd.overused_imagery_blacklist)
            )

    bridge_budget = 950 if handoff_parts else 1450
    bridge_text = render_uncompacted_bridge(state, cutoff_idx=cutoff, max_chars=bridge_budget)
    if bridge_text:
        bridge_title = "【检查点之后的过渡轮次脉络】" if handoff_parts else "【更早剧情摘要】"
        handoff_parts.append(f"{bridge_title}\n{bridge_text}")

    # --- 板块 3（保底配额）：核心证据与角色重大经历 ---
    ev_and_exp_lines: List[str] = []
    if state.evidence_records:
        for item in reversed(state.evidence_records[-10:]):
            holder = state.characters.get(item.holder_character_id or "")
            holder_text = f"（持有者：{holder.name}）" if holder else ""
            ev_and_exp_lines.append(f"- [证据] {item.title}{holder_text}：{_compact_line(item.summary, 150)}")
    for char in state.characters.values():
        if char.major_experiences:
            ev_and_exp_lines.append(
                f"- [经历·{char.name}] " + "；".join(_compact_line(e, 95) for e in char.major_experiences[-4:])
            )

    # --- 板块 4：编年史里程碑、近期搜索与日志 ---
    log_milestone_lines: List[str] = []
    if state.campaign.chronicle_entries:
        for item in reversed(state.campaign.chronicle_entries[-10:]):
            when = item.get("time") or f"T{item.get('turn', 0)}"
            title = item.get("title") or item.get("kind") or "事件"
            summary = _compact_line(item.get("summary", ""), 160)
            log_milestone_lines.append(f"- [{when}] {title}：{summary}")
    if state.search_records:
        for item in reversed(state.search_records[-4:]):
            log_milestone_lines.append(f"- [搜索] {item.target_ref}：{_compact_line(item.summary, 120)}")
    if state.adventure_log:
        for entry in reversed(state.adventure_log[-5:]):
            log_milestone_lines.append(f"- [日志] {_compact_line(entry, 130)}")

    # 按保底预算组装，未用完的配额顺延给其余板块
    total_budget = max(1600, int(max_chars or 5600))
    q_arc = int(total_budget * 0.25)
    q_evidence = int(total_budget * 0.23) if ev_and_exp_lines else 0
    q_handoff = int(total_budget * 0.36) if handoff_parts else 0
    q_logs = max(320, total_budget - q_arc - q_evidence - q_handoff)

    sec_arc = _fit_lines_within_budget("【战役主线与章节】", arc_lines, q_arc + (300 if not handoff_parts else 0))
    spare = max(0, q_arc - len(sec_arc))

    sec_evidence = _fit_lines_within_budget("【队伍掌握的证据与重大经历】", ev_and_exp_lines, q_evidence + spare // 2)
    spare2 = max(0, (q_evidence + spare // 2) - len(sec_evidence))

    sec_handoff = ""
    if handoff_parts:
        raw_hd_section = "【前序剧情交接检查点】\n" + "\n\n".join(handoff_parts)
        hd_limit = q_handoff + spare - spare // 2 + spare2
        if len(raw_hd_section) <= hd_limit:
            sec_handoff = raw_hd_section
        elif hd_limit > 160:
            sec_handoff = raw_hd_section[: hd_limit - 1].rstrip() + "…"

    used_so_far = sum(len(s) + 2 for s in (sec_arc, sec_handoff, sec_evidence) if s)
    rem_for_logs = max(q_logs, total_budget - used_so_far)
    sec_logs = _fit_lines_within_budget("【战役编年史与近期记录】", log_milestone_lines, rem_for_logs)

    ordered_sections = [s for s in (sec_arc, sec_handoff, sec_evidence, sec_logs) if s]
    combined = "\n\n".join(ordered_sections).strip()
    if len(combined) <= total_budget:
        return combined
    return combined[: total_budget - 1].rstrip() + "…"
