"""长流程战役编年史与三层记忆编译。"""

from __future__ import annotations

from typing import Any, Dict, List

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
    if len(state.campaign.chronicle_entries) > 60:
        state.campaign.chronicle_entries = state.campaign.chronicle_entries[-60:]
    return entry


def _compact_line(text: str, limit: int = 180) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def compute_anchored_history_start(
    total_messages: int,
    *,
    min_window: int = 8,
    block_step: int = 6,
) -> int:
    """按固定块步长锚定近期对话窗口起点，避免每回合滑动 2 条消息冲刷全部历史 KV Cache。"""
    total = max(0, int(total_messages or 0))
    step = max(2, int(block_step or 6))
    floor_win = max(2, int(min_window or 8))
    if total <= floor_win + step - 1:
        return 0
    return max(0, ((total - floor_win) // step) * step)


def _episodic_digest(
    state: GameState,
    recent_chat_window: int,
    *,
    anchored_cutoff: int | None = None,
) -> List[str]:
    """将滑出近期对话窗口的旧轮次压缩为结构化剧集摘要，避免长跑团失忆。"""
    history = [
        msg
        for msg in (state.chat_history or [])
        if (msg.get("kind") if isinstance(msg, dict) else getattr(msg, "kind", "")) != "tool_result"
    ]
    cutoff = (
        max(0, min(len(history), int(anchored_cutoff)))
        if anchored_cutoff is not None
        else (
            compute_anchored_history_start(len(history))
            if recent_chat_window == 12
            else max(0, len(history) - max(0, int(recent_chat_window or 0)))
        )
    )
    if cutoff <= 0:
        return []
    older = history[:cutoff]
    if not older:
        return []

    sampled = list(older) if len(older) <= 8 else (list(older[:2]) + list(older[-6:]))
    lines: List[str] = []
    for msg in sampled:
        role = msg.get("role", "") if isinstance(msg, dict) else getattr(msg, "role", "")
        raw_content = msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")
        if role not in ("user", "assistant"):
            continue
        speaker = "玩家" if role == "user" else "DM"
        content = _compact_line(raw_content, 140)
        if content:
            lines.append(f"- [{speaker}] {content}")
    return lines


def compile_campaign_chronicle(
    state: GameState,
    max_chars: int = 4200,
    recent_chat_window: int = 12,
    *,
    anchored_cutoff: int | None = None,
) -> str:
    """编译三层长流程战役记忆：战役主线与章节、编年史里程碑、滑出窗口的剧情摘要、证据与重大经历。
    注意：实时钟点与回合号放在尾部 state_summary，不在编年史首行输出，以保证跨回合 KV Cache 前缀稳定。
    """
    sections: List[str] = []

    # 1. 战役主线与章节（不含每轮递增的 turn_number / 秒数）
    arc_lines: List[str] = []
    adventure = state.campaign.selected_adventure()
    if adventure:
        arc_lines.append(f"当前冒险：《{adventure.title}》")
        if adventure.summary:
            arc_lines.append(f"冒险前提：{_compact_line(adventure.summary, 240)}")
    else:
        arc_lines.append(f"当前战役：{state.title or state.game_id or '未命名战役'}")
    if state.campaign.current_location:
        arc_lines.append(f"当前位置：{state.campaign.current_location}")
    if state.campaign.active_objectives:
        arc_lines.append("当前目标：" + "；".join(state.campaign.active_objectives[:6]))
    if state.campaign.current_chapter_title:
        chapter_prefix = f"第 {state.campaign.current_chapter_number} 章 " if state.campaign.current_chapter_number else ""
        summary_suffix = f"（{_compact_line(state.campaign.current_chapter_summary, 160)}）" if state.campaign.current_chapter_summary else ""
        arc_lines.append(f"当前章节：{chapter_prefix}《{state.campaign.current_chapter_title}》{summary_suffix}")
    if state.campaign.completed_chapters:
        for chapter in state.campaign.completed_chapters[-5:]:
            status_text = "已完成" if chapter.status == "completed" else "进行中"
            arc_lines.append(
                f"- 第 {chapter.chapter_number} 章《{chapter.title}》（{status_text}）：{_compact_line(chapter.summary, 180)}"
            )
    sections.append("【战役主线与章节】\n" + "\n".join(arc_lines))

    # 2. 编年史里程碑（长短休、战斗、升级、章节节点）
    if state.campaign.chronicle_entries:
        milestones = []
        for item in state.campaign.chronicle_entries[-12:]:
            when = item.get("time") or f"T{item.get('turn', 0)}"
            title = item.get("title") or item.get("kind") or "事件"
            summary = _compact_line(item.get("summary", ""), 180)
            milestones.append(f"- [{when}] {title}：{summary}")
        sections.append("【战役编年史】\n" + "\n".join(milestones))

    # 3. 滑出近期对话窗口的历史摘要
    digest_lines = _episodic_digest(state, recent_chat_window, anchored_cutoff=anchored_cutoff)
    if digest_lines:
        sections.append("【更早剧情摘要】\n" + "\n".join(digest_lines))

    # 4. 关键证据与搜索记录
    if state.evidence_records:
        ev_lines = []
        for item in state.evidence_records[-10:]:
            holder = state.characters.get(item.holder_character_id or "")
            holder_text = f"（持有者：{holder.name}）" if holder else ""
            ev_lines.append(f"- {item.title}{holder_text}：{_compact_line(item.summary, 160)}")
        sections.append("【队伍掌握的证据】\n" + "\n".join(ev_lines))

    if state.search_records:
        sr_lines = []
        for item in state.search_records[-6:]:
            sr_lines.append(f"- 搜索 {item.target_ref}：{_compact_line(item.summary, 140)}")
        sections.append("【近期搜索结果】\n" + "\n".join(sr_lines))

    # 5. 角色重大经历与近期冒险日志
    exp_lines = []
    for char in state.characters.values():
        if char.major_experiences:
            exp_lines.append(
                f"- {char.name}：" + "；".join(_compact_line(e, 100) for e in char.major_experiences[-4:])
            )
    if exp_lines:
        sections.append("【角色重大经历】\n" + "\n".join(exp_lines))

    if state.adventure_log:
        log_lines = [f"- {_compact_line(entry, 160)}" for entry in state.adventure_log[-8:]]
        sections.append("【近期冒险日志】\n" + "\n".join(log_lines))

    combined = "\n\n".join(sections).strip()
    if len(combined) <= max_chars:
        return combined
    kept: List[str] = []
    remaining = max_chars
    for block in sections:
        if len(block) + 2 <= remaining:
            kept.append(block)
            remaining -= len(block) + 2
        elif remaining > 120:
            kept.append(block[: remaining - 1].rstrip() + "…")
            break
    return "\n\n".join(kept).strip()
