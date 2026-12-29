"""Codex 风格的长流程跑团双层上下文压缩引擎（Context Compaction）。

借鉴 OpenAI Codex (`codex-rs/core/src/compact.rs` & `auto_compact_window.rs`) 的核心设计：
1. 交接棒视角（Shift-Handoff Framing）：以 `CONTEXT CHECKPOINT COMPACTION` + `SUMMARY_PREFIX` 替代流水账摘要。
2. 倒序整条消息预算保留（Reverse Whole-Message Budget Retention）：消除字符硬截断造成的记忆黑洞与 KV Cache 漂移。
3. 双层跑团压缩：
   - 章内滚动交接（Rolling Intra-Chapter Handoff）：同一大章内对话轮数过多时，增量折叠旧检查点与刚滑出窗口的对话，不产生递归“摘要套摘要”。
   - 大章封存卷宗（Major Chapter Archive）：每完成一个大章（或单一无章节点跨度超过 24 轮并于休整/升级处收束）时，封存为不可变大章档案（常驻精要索引 + 2-hop 实体关键词按需深度召回），开启干净的下一章交接窗口。
4. 后台异步零阻塞与前缀签名校验（BackgroundCompactionCandidate）：回合提交后利用 `effort="low"` 异步预压缩，安装前校验历史前缀 SHA-256 签名，天然兼容玩家重试/回档改写。
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
import re
from threading import Lock
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from uuid import uuid4

from langchain_core.messages import HumanMessage

from models import (
    ArchivedChapterMemory,
    CampaignCompactionState,
    GameState,
    RollingHandoffCheckpoint,
    random_id,
)
from token_usage import capture_token_usage, estimate_text_tokens, record_model_usage

logger = logging.getLogger(__name__)

# Coding-Agent 风格上下文窗口预算与压缩后尾部保留参数
MIN_RECENT_MESSAGES = 4                   # 压缩后至少保留最近 2 个完整问答回合原文
MIN_COMPACTABLE_MESSAGES = 4              # 至少有 2 个完整回合可折叠时才执行自动滚动压缩
MAX_POST_COMPACT_RETAIN_MESSAGES = 24     # 压缩后最多保留最近 12 个完整回合原文
DEFAULT_CONTEXT_WINDOW_TOKENS = 200_000   # 默认有效高注意力上下文窗口（200k）
DEFAULT_AUTO_COMPACT_TOKEN_LIMIT = 160_000  # 默认达 80%（160k Tokens）自动触发滚动压缩
DEFAULT_POST_COMPACT_RETAIN_TOKENS = 20_000 # 参照 Codex COMPACT_USER_MESSAGE_MAX_TOKENS=20_000，压缩后保留约 20k Tokens 近期原文
ACTIVE_VERBATIM_SAFETY_CEILING_CHARS = 180_000  # 单轮原文硬安全阀（约 150k Tokens），常规状态下不做短窗截断

# 兼容显式按字符预算裁剪的辅助调用（如 _prepare_context 单元测试）
MAX_RECENT_MESSAGES = 12
BLOCK_STEP_MESSAGES = 6
RECENT_VERBATIM_BUDGET_CHARS = 18000
HARD_RECENT_CEILING_CHARS = 18000
SINGLE_MESSAGE_SAFE_CAP_CHARS = 24000

AUTO_ARCHIVE_SPAN_MESSAGES = 48           # 无显式章节的超长自由跑团在临近窗口阈值且逢里程碑时允许阶段归档
MAX_HANDOFF_HISTORY = 12                  # 保留最近 12 代滚动检查点供玩家回档秒级回退及对话流分隔标记展示


@dataclass(frozen=True)
class ContextWindowPolicy:
    """按 Coding Agent 标准为不同模型家族解析上下文窗口与自动压缩水位线（~80%）。"""

    context_window_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS
    auto_compact_token_limit: int = DEFAULT_AUTO_COMPACT_TOKEN_LIMIT
    retain_recent_tokens: int = DEFAULT_POST_COMPACT_RETAIN_TOKENS


def resolve_context_window_policy(provider: str = "", model_name: str = "") -> ContextWindowPolicy:
    prov = str(provider or "").strip().lower()
    model = str(model_name or "").strip().lower()

    if "32k" in model:
        win, lim, retain = 32_768, 26_000, 5_000
    elif "64k" in model:
        win, lim, retain = 65_536, 52_000, 8_000
    elif prov == "codex-cli" or any(k in model for k in ("gpt-5", "o3", "o4", "codex")):
        # OpenAI Codex (272k context window, ~200k auto-compact sweet spot)
        win, lim, retain = 272_000, 200_000, 24_000
    elif prov in {"antigravity-cli", "gemini-cli", "claude-code"} or any(
        k in model for k in ("gemini", "claude", "glm-4", "qwen-max", "minimax")
    ):
        # Gemini 200k 高速标准计费/注意力档 & Claude 200k 窗口：80% = 160k 自动压缩
        win, lim, retain = 200_000, 160_000, 20_000
    elif prov or model:
        # DeepSeek / GPT-4o / 通用 128k OpenAI 兼容模型：80% = 102.4k 自动压缩
        win, lim, retain = 128_000, 102_400, 16_000
    else:
        win, lim, retain = DEFAULT_CONTEXT_WINDOW_TOKENS, DEFAULT_AUTO_COMPACT_TOKEN_LIMIT, DEFAULT_POST_COMPACT_RETAIN_TOKENS

    try:
        env_win = int(os.getenv("DM_CONTEXT_WINDOW_TOKENS", "0") or 0)
    except ValueError:
        env_win = 0
    try:
        env_lim = int(os.getenv("DM_AUTO_COMPACT_TOKEN_LIMIT", "0") or 0)
    except ValueError:
        env_lim = 0

    if env_win >= 16_000:
        win = env_win
        if env_lim <= 0:
            lim = int(win * 0.8)
    if env_lim >= 8_000:
        lim = min(win, env_lim) if env_win >= 16_000 else env_lim
        win = max(win, lim)
    retain = min(retain, max(3_000, lim // 6))
    return ContextWindowPolicy(
        context_window_tokens=win,
        auto_compact_token_limit=lim,
        retain_recent_tokens=retain,
    )

DM_SUMMARY_PREFIX = (
    "【上一棒 DM 上下文检查点交接（CONTEXT CHECKPOINT HANDOFF）】"
    "另一位主持模型已将前序轮次的跑团过程整编为以下交接摘要；当前角色卡、HP、法术位、背包与世界档案已由系统确定性重注入。"
    "请直接在此脉络上无缝续写，承接人物微妙态度、口头承诺与未决伏笔，严禁重复已结算桥段或复用下方列出的近期高频修辞意象："
)


def _format_time_label(seconds: int) -> str:
    total = max(0, int(seconds or 0))
    day = total // 86400 + 1
    rem = total % 86400
    hours = rem // 3600
    minutes = (rem % 3600) // 60
    return f"第 {day} 天 {hours:02d}:{minutes:02d}"


def visible_dialogue_messages(state: GameState) -> List[Tuple[str, str]]:
    """提取面向故事流的可见对话序列 `(role, content)`，过滤内部 tool_result 系统记录。"""
    out: List[Tuple[str, str]] = []
    for msg in state.chat_history or []:
        kind = msg.get("kind", "") if isinstance(msg, dict) else getattr(msg, "kind", "")
        if kind == "tool_result":
            continue
        role = str(msg.get("role", "") if isinstance(msg, dict) else getattr(msg, "role", "")).strip().lower()
        if role not in {"user", "assistant"}:
            continue
        content = str(msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", ""))
        out.append((role, content))
    return out


def visible_prefix_signature(visible: Sequence[Tuple[str, str]], count: int) -> str:
    """计算前 `count` 条可见消息的确定性 SHA-256 前缀指纹，用于回档分支检测与异步候选校验。"""
    clamped = max(0, min(len(visible), int(count or 0)))
    if clamped == 0:
        return "empty:0"
    payload = json.dumps(list(visible[:clamped]), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{clamped}:{hashlib.sha256(payload).hexdigest()[:20]}"


def _rendered_message_len(role: str, content: str, single_cap: int = SINGLE_MESSAGE_SAFE_CAP_CHARS) -> int:
    prefix_len = 6 if role == "user" else 11  # "USER: " or "ASSISTANT: "
    return prefix_len + min(len(str(content or "").strip()), single_cap)


def compute_budgeted_history_cutoff(
    visible: Sequence[Tuple[str, str]],
    *,
    min_messages: int = MIN_RECENT_MESSAGES,
    max_messages: int = MAX_RECENT_MESSAGES,
    block_step: int = BLOCK_STEP_MESSAGES,
    char_budget: int = RECENT_VERBATIM_BUDGET_CHARS,
    hard_ceiling: int = HARD_RECENT_CEILING_CHARS,
) -> int:
    """Codex 风格的倒序整消息预算锚定窗口起点：
    1. 保证 `visible[cutoff:]` 与 `visible[:cutoff]` 严格无缝衔接，彻底消灭 `_clip_tail` 造成的记忆黑洞；
    2. 优先对齐偶数块步长（`block_step`），使连续数轮内近期对话前缀保持严格单调追加（命中 KV Cache）；
    3. 当近期窗口累计字数超出 `budget` 时，优先按成对问答（步长 2）向前收缩整条消息，仅在极端单条超长消息下才退化到单条最新消息边界，绝不半句腰斩普通对话。
    """
    total = len(visible)
    if total <= 1:
        return 0
    floor_msgs = max(2, int(min_messages or 4))
    cap_msgs = max(floor_msgs, int(max_messages or 12))
    step = max(2, int(block_step or 6))
    if step % 2 == 1:
        step += 1

    budget = min(int(char_budget or RECENT_VERBATIM_BUDGET_CHARS), int(hard_ceiling or HARD_RECENT_CEILING_CHARS))
    single_cap = min(SINGLE_MESSAGE_SAFE_CAP_CHARS, max(1200, budget - 32))

    # 兼容真实跑团首条消息为 DM 开场引言（['assistant', 'user', 'assistant', ...]）的奇偶偏移，确保切分点始终落在 USER 回合起点
    leading_offset = 1 if (total > 1 and visible[0][0] == "assistant" and visible[1][0] == "user") else 0
    pair_total = total - leading_offset

    # 先按块锚定计算候选起点（保持连续数轮内近期对话前缀严格单调追加，命中 KV Cache）
    if total <= floor_msgs or pair_total <= (cap_msgs - step + 2):
        anchored = 0
    else:
        base_keep = max(floor_msgs, cap_msgs - step + 2)
        pair_anchored = max(0, ((pair_total - base_keep) // step) * step)
        anchored = (leading_offset + pair_anchored) if pair_anchored > 0 else (leading_offset if total > cap_msgs else 0)

    if total - anchored > cap_msgs:
        anchored = total - cap_msgs
    if anchored > 0 and (anchored - leading_offset) % 2 == 1:
        anchored = max(leading_offset, anchored - 1)

    def _window_chars(start_idx: int) -> int:
        if start_idx >= total:
            return 0
        body = sum(_rendered_message_len(r, t, single_cap) for r, t in visible[start_idx:])
        newlines = max(0, total - start_idx - 1)
        return body + newlines

    # 第一阶段：按整轮（保持 USER 开头与成对上下文）收缩至预算内
    while (total - anchored) > 2 and _window_chars(anchored) > budget:
        if anchored == 0 and leading_offset == 1:
            anchored = 1
        else:
            anchored += 2

    # 第二阶段：仅当极端单条消息本身达数千字、成对保留仍超预算时，按整条消息退至最新 1 条完整消息
    while (total - anchored) > 1 and _window_chars(anchored) > budget:
        anchored += 1

    return max(0, min(total - 1, anchored))


def active_verbatim_start_index(
    state: GameState,
    visible: Optional[Sequence[Tuple[str, str]]] = None,
) -> int:
    """返回当前活跃上下文窗口的完整原文起点（上次压缩检查点或当前章起点）；未达窗口阈值前保持 100% 原文单调追加。"""
    vis = list(visible) if visible is not None else visible_dialogue_messages(state)
    total = len(vis)
    comp = state.campaign.compaction
    start = max(
        0,
        int(comp.chapter_start_visible_index or 0),
        int(comp.active_handoff.covered_visible_count or 0) if comp.active_handoff else 0,
    )
    return min(total, start)


def compute_active_verbatim_cutoff(
    state: GameState,
    visible: Optional[Sequence[Tuple[str, str]]] = None,
    *,
    safety_char_ceiling: int = ACTIVE_VERBATIM_SAFETY_CEILING_CHARS,
) -> int:
    """常规情况下返回 `active_verbatim_start_index`（零滑窗、100% 原文追加以最大化 KV Cache）；
    仅当单章未压缩原文异常超过安全上限（默认 180,000 字）时才按整轮对齐推进起点。
    """
    vis = list(visible) if visible is not None else visible_dialogue_messages(state)
    total = len(vis)
    start = active_verbatim_start_index(state, vis)
    if total - start <= MIN_RECENT_MESSAGES:
        return start
    ceiling = max(8_000, int(safety_char_ceiling or ACTIVE_VERBATIM_SAFETY_CEILING_CHARS))
    leading_offset = 1 if (total > 1 and vis[0][0] == "assistant" and vis[1][0] == "user") else 0

    def _chars_from(idx: int) -> int:
        return sum(len(text) + 12 for _, text in vis[idx:])

    cutoff = start
    while (total - cutoff) > MIN_RECENT_MESSAGES and _chars_from(cutoff) > ceiling:
        if cutoff == 0 and leading_offset == 1:
            cutoff = 1
        elif (cutoff - leading_offset) % 2 == 1:
            cutoff += 1
        else:
            cutoff += 2
    return min(total, cutoff)


def compute_post_compact_retain_cutoff(
    visible: Sequence[Tuple[str, str]],
    *,
    min_start: int = 0,
    retain_tokens: int = DEFAULT_POST_COMPACT_RETAIN_TOKENS,
    min_keep_messages: int = MIN_RECENT_MESSAGES,
    max_keep_messages: int = MAX_POST_COMPACT_RETAIN_MESSAGES,
) -> int:
    """参照 Codex `compact.rs`：当触发上下文窗口压缩时，从最新对话向后倒推保留约 `retain_tokens`（默认 20k Tokens）
    的完整近期回合原文，将更早部分折叠进检查点，使窗口水位立即回落且近期剧情衔接毫无断层。
    """
    total = len(visible)
    floor_keep = max(2, int(min_keep_messages or MIN_RECENT_MESSAGES))
    cap_keep = max(floor_keep, int(max_keep_messages or MAX_POST_COMPACT_RETAIN_MESSAGES))
    if total <= floor_keep:
        return max(0, min(total, int(min_start or 0)))

    leading_offset = 1 if (total > 1 and visible[0][0] == "assistant" and visible[1][0] == "user") else 0
    budget_tok = max(1_500, int(retain_tokens or DEFAULT_POST_COMPACT_RETAIN_TOKENS))

    idx = total
    kept_msgs = 0
    used_tokens = 0
    while idx > min_start and kept_msgs < cap_keep:
        msg_tok = estimate_text_tokens(visible[idx - 1][1]) + 10
        if kept_msgs >= floor_keep and (used_tokens + msg_tok) > budget_tok:
            break
        used_tokens += msg_tok
        kept_msgs += 1
        idx -= 1

    # 对齐到 USER 消息回合起点，绝不把单个问答对劈成两半
    if idx > min_start and idx < total and visible[idx][0] == "assistant":
        if idx + 1 <= total - floor_keep and visible[idx + 1][0] == "user":
            idx += 1
        elif idx - 1 >= min_start and visible[idx - 1][0] == "user":
            idx -= 1
    elif idx > 0 and (idx - leading_offset) % 2 == 1 and idx - 1 >= min_start and visible[idx - 1][0] == "user":
        idx -= 1

    return max(int(min_start or 0), min(total - floor_keep, idx))


def estimate_active_context_tokens(state: GameState) -> int:
    """估算当前单步模型请求的实际上下文窗口占用（系统规约 + 工具 Schema + 编年史/世界档案 + 当前未压缩完整对话 + 权威状态）。"""
    visible = visible_dialogue_messages(state)
    comp = state.campaign.compaction
    start = active_verbatim_start_index(state, visible)
    dialogue_tokens = sum(estimate_text_tokens(text) + 10 for _, text in visible[start:])
    handoff_tokens = (
        estimate_text_tokens(comp.active_handoff.handoff_markdown)
        if (comp.active_handoff and comp.active_handoff.handoff_markdown)
        else 0
    )
    archive_tokens = sum(
        estimate_text_tokens(arc.executive_digest) + 16
        for arc in (comp.chapter_archives or [])[-8:]
    )
    world_tokens = min(
        4_000,
        sum(
            estimate_text_tokens(getattr(entry.fact, "summary", "")) + 26
            for entry in (state.world.entries or {}).values()
        ),
    )
    state_tokens = 2_400 + len(state.characters or {}) * 450 + len(state.scene_actors or {}) * 120
    static_charter_and_tools_tokens = 14_500
    return static_charter_and_tools_tokens + dialogue_tokens + handoff_tokens + archive_tokens + world_tokens + state_tokens


def effective_context_tokens(state: GameState) -> int:
    """综合最近一轮服务端实测单步上下文 Token 与本地活跃窗口估算值，返回当前有效上下文窗口占用。"""
    estimated = estimate_active_context_tokens(state)
    comp = state.campaign.compaction
    measured = int(comp.last_context_tokens or 0)
    if measured > 0 and int(comp.last_context_turn or 0) == int(state.turn_number or 0):
        return max(measured, estimated)
    # 若旧存档尚未写入 last_context_tokens，可从最后一轮账单按调用步数折算单步上下文规模辅助校准
    last_tu = state.last_turn_token_usage
    if measured <= 0 and last_tu is not None and int(last_tu.llm_calls or 0) > 0 and int(last_tu.input_tokens or 0) > 0:
        per_step_approx = int(last_tu.input_tokens) // max(1, int(last_tu.llm_calls))
        if not comp.active_handoff or int(comp.active_handoff.covered_turn_number or 0) < int(state.turn_number or 0):
            return max(per_step_approx, estimated)
    return estimated


def render_anchored_recent_history(
    state: GameState,
    *,
    cutoff_override: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> Tuple[str, int]:
    """渲染当前活跃窗口内的完整可见对话，返回 `(rendered_text, cutoff_index)`。
    - 常规实时主持（`max_chars=None`）：保持上次压缩点以来的全部对话 100% 原文单调追加（直到上下文窗口 Token 水位触发压缩）；
    - 显式传入 `max_chars` 时：按给定字符预算执行整轮倒序锚定裁剪。
    """
    reconcile_compaction_for_state(state)
    visible = visible_dialogue_messages(state)
    if not visible:
        return "No previous visible conversation.", 0
    if cutoff_override is not None:
        cutoff = max(0, min(len(visible), int(cutoff_override)))
        single_cap = SINGLE_MESSAGE_SAFE_CAP_CHARS
    elif max_chars is not None:
        budget = max(1200, int(max_chars))
        active_start = active_verbatim_start_index(state, visible)
        cutoff = max(active_start, compute_budgeted_history_cutoff(visible, char_budget=budget, hard_ceiling=budget))
        single_cap = min(SINGLE_MESSAGE_SAFE_CAP_CHARS, max(800, budget - 24))
    else:
        cutoff = compute_active_verbatim_cutoff(state, visible)
        single_cap = SINGLE_MESSAGE_SAFE_CAP_CHARS

    window = visible[cutoff:]
    if not window:
        return "No previous visible conversation.", cutoff

    lines: List[str] = []
    for role, content in window:
        label = "USER" if role == "user" else "ASSISTANT"
        text = content.strip()
        if len(text) > single_cap:
            marker = "\n…[单条超长正文已省略中段]…\n"
            avail = max(120, single_cap - len(marker))
            head = text[: avail // 2].rstrip()
            tail = text[-(avail - avail // 2) :].lstrip()
            text = f"{head}{marker}{tail}"
        lines.append(f"{label}: {text}")
    return "\n".join(lines), cutoff


def _reconcile_trigger_anchor(
    visible: Sequence[Tuple[str, str]],
    triggered_count: int,
    triggered_sig: str,
    fallback_count: int,
) -> Tuple[int, str, bool]:
    total = len(visible)
    if triggered_count <= 0:
        return 0, "", False
    if triggered_count <= total and (
        not triggered_sig or triggered_sig == visible_prefix_signature(visible, triggered_count)
    ):
        return triggered_count, triggered_sig, False
    pos = max(0, min(total, int(fallback_count or 0)))
    if pos > 1 and visible[pos - 1][0] == "user":
        pos -= 1
    new_sig = visible_prefix_signature(visible, pos) if pos > 0 else ""
    return pos, new_sig, True


def reconcile_compaction_for_state(state: GameState) -> bool:
    """校验当前压缩状态与 `chat_history` 是否处于同一时间分支；若玩家执行过回档/重写则自动回退到匹配的祖先检查点。"""
    comp = state.campaign.compaction
    visible = visible_dialogue_messages(state)
    total = len(visible)
    changed = False

    # 1. 清理超出当前对话长度或前缀不匹配的章节归档
    valid_archives: List[ArchivedChapterMemory] = []
    for arc in comp.chapter_archives:
        if (
            0 <= arc.end_visible_index <= total
            and (
                not arc.history_prefix_sig
                or arc.history_prefix_sig == visible_prefix_signature(visible, arc.end_visible_index)
            )
        ):
            t_cnt, t_sig, t_mod = _reconcile_trigger_anchor(
                visible, arc.triggered_visible_count, arc.triggered_prefix_sig, arc.end_visible_index
            )
            if t_mod:
                arc.triggered_visible_count = t_cnt
                arc.triggered_prefix_sig = t_sig
                changed = True
            valid_archives.append(arc)
        else:
            changed = True
    if len(valid_archives) != len(comp.chapter_archives):
        comp.chapter_archives = valid_archives
        changed = True

    max_archive_end = max((arc.end_visible_index for arc in comp.chapter_archives), default=0)
    if comp.chapter_start_visible_index > total or comp.chapter_start_visible_index < max_archive_end:
        comp.chapter_start_visible_index = min(total, max_archive_end)
        changed = True

    # 2. 清理并核对历史检查点栈
    valid_history: List[RollingHandoffCheckpoint] = []
    for item in comp.handoff_history:
        if (
            comp.chapter_start_visible_index <= item.covered_visible_count <= total
            and item.history_prefix_sig == visible_prefix_signature(visible, item.covered_visible_count)
        ):
            t_cnt, t_sig, t_mod = _reconcile_trigger_anchor(
                visible, item.triggered_visible_count, item.triggered_prefix_sig, item.covered_visible_count
            )
            if t_mod:
                item.triggered_visible_count = t_cnt
                item.triggered_prefix_sig = t_sig
                changed = True
            valid_history.append(item)
        else:
            changed = True
    comp.handoff_history = valid_history[-MAX_HANDOFF_HISTORY:]

    # 3. 核对当前激活检查点；若因重写历史某轮失效，则自动退回最近一个合法祖先检查点
    active = comp.active_handoff
    if active is not None:
        is_valid = (
            comp.chapter_start_visible_index <= active.covered_visible_count <= total
            and active.history_prefix_sig == visible_prefix_signature(visible, active.covered_visible_count)
        )
        if not is_valid:
            fallback = comp.handoff_history[-1].model_copy(deep=True) if comp.handoff_history else None
            comp.active_handoff = fallback
            changed = True
        else:
            t_cnt, t_sig, t_mod = _reconcile_trigger_anchor(
                visible, active.triggered_visible_count, active.triggered_prefix_sig, active.covered_visible_count
            )
            if t_mod:
                active.triggered_visible_count = t_cnt
                active.triggered_prefix_sig = t_sig
                changed = True

    if changed:
        comp.last_context_tokens = estimate_active_context_tokens(state)
        comp.last_context_turn = int(state.turn_number or 0)
    return changed


def _compact_turn_pair_digest(user_text: str, dm_text: str, *, max_dm_chars: int = 220) -> str:
    """无损过渡桥接单轮浓缩：同时保留 DM 回复的开场态势与段尾最终结果/悬念，绝不只截前 140 字丢掉结局。"""
    u_clean = " ".join(str(user_text or "").split())
    if len(u_clean) > 90:
        u_clean = u_clean[:89].rstrip() + "…"

    d_clean = " ".join(str(dm_text or "").split())
    # 剥离冗长的行内工具徽标主体以浓缩纯叙事结果，同时保留核心结果信息
    d_clean = re.sub(r"\*\*(?:战斗|特性|法术|物品)｜([^*]{1,120})\*\*", r"[\1]", d_clean)
    d_clean = re.sub(r"\*骰点｜([^*]{1,120})\*", r"[\1]", d_clean)
    if len(d_clean) > max_dm_chars:
        head_len = int(max_dm_chars * 0.45)
        tail_len = max_dm_chars - head_len - 3
        d_clean = f"{d_clean[:head_len].rstrip()} … {d_clean[-tail_len:].lstrip()}"

    if u_clean and d_clean:
        return f"- 玩家「{u_clean}」 → 结果：{d_clean}"
    if d_clean:
        return f"- 推进：{d_clean}"
    return f"- 玩家：{u_clean}"


def render_uncompacted_bridge(
    state: GameState,
    *,
    cutoff_idx: int,
    max_chars: int = 1350,
) -> str:
    """为已滑出近期原文窗口（`< cutoff_idx`）但尚未被后台异步检查点吸收的过渡对话生成完整编年桥接。
    若历史跨度较长（如旧存档首次加载），采用均匀时间轴分段采样，绝不静默丢空中间全段。
    """
    reconcile_compaction_for_state(state)
    visible = visible_dialogue_messages(state)
    comp = state.campaign.compaction
    start_idx = comp.chapter_start_visible_index
    if comp.active_handoff and comp.active_handoff.covered_visible_count > start_idx:
        start_idx = comp.active_handoff.covered_visible_count

    end_idx = max(start_idx, min(len(visible), int(cutoff_idx)))
    if end_idx <= start_idx:
        return ""

    slice_msgs = visible[start_idx:end_idx]
    # 组装 (user, assistant) 回合对
    pairs: List[Tuple[str, str]] = []
    idx = 0
    while idx < len(slice_msgs):
        role, content = slice_msgs[idx]
        if role == "user":
            nxt_dm = slice_msgs[idx + 1][1] if (idx + 1 < len(slice_msgs) and slice_msgs[idx + 1][0] == "assistant") else ""
            pairs.append((content, nxt_dm))
            idx += 2 if nxt_dm else 1
        else:
            pairs.append(("", content))
            idx += 1

    if not pairs:
        return ""

    # 若未压缩回合对过多（例如旧存档首次载入 20+ 轮），按全时间轴均匀采样（首 + 中段均布 + 尾），不丢中段关键脉络
    max_pairs = 8
    if len(pairs) <= max_pairs:
        chosen = pairs
    else:
        chosen = [pairs[0]]
        mid_pool = pairs[1:-3]
        mid_slots = max_pairs - 4
        if mid_pool and mid_slots > 0:
            stride = max(1, len(mid_pool) / mid_slots)
            picked_indices = sorted({min(len(mid_pool) - 1, int(i * stride)) for i in range(mid_slots)})
            chosen.extend(mid_pool[i] for i in picked_indices)
        chosen.extend(pairs[-3:])

    per_dm_budget = max(130, min(240, max_chars // max(1, len(chosen)) - 60))
    lines = [_compact_turn_pair_digest(u, d, max_dm_chars=per_dm_budget) for u, d in chosen]
    joined = "\n".join(lines)
    if len(joined) <= max_chars:
        return joined
    out: List[str] = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > max_chars:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


def recall_relevant_chapter_archives(
    state: GameState,
    query_text: str = "",
    *,
    max_recalled: int = 2,
) -> List[ArchivedChapterMemory]:
    """当玩家输入、当前地点或当前出场场景人物命中过往已归档大章的实体关键词时，动态召回该章的深度交接卷宗。"""
    archives = list(state.campaign.compaction.chapter_archives or [])
    if not archives:
        return []

    probe_parts = [
        str(query_text or ""),
        str(state.campaign.current_location or ""),
        " ".join(
            actor.name
            for actor in (state.scene_actors or {}).values()
            if actor.name and not getattr(actor, "is_companion", False)
        ),
    ]
    if state.encounter and state.encounter.active:
        companion_ids = {
            aid for aid, actor in (state.scene_actors or {}).items() if getattr(actor, "is_companion", False)
        }
        probe_parts.append(
            " ".join(
                c.name
                for c in state.encounter.combatants.values()
                if c.name and c.side != "party" and c.combatant_id not in companion_ids
            )
        )
    probe = " ".join(p for p in probe_parts if p).strip().casefold()
    if not probe:
        return []

    scored: List[Tuple[int, int, ArchivedChapterMemory]] = []
    for arc in archives:
        hits = 0
        for kw in arc.entity_keywords or []:
            clean_kw = str(kw or "").strip()
            if len(clean_kw) >= 2 and clean_kw.casefold() in probe:
                hits += 2
        if arc.chapter_title and len(arc.chapter_title.strip()) >= 2 and arc.chapter_title.strip().casefold() in probe:
            hits += 3
        if hits > 0:
            scored.append((hits, arc.chapter_number, arc))

    scored.sort(key=lambda item: (-item[0], -item[1]))
    return [item[2] for item in scored[: max(1, int(max_recalled or 2))]]


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    text = str(raw_text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text
    if not candidate.startswith("{"):
        first = candidate.find("{")
        last = candidate.rfind("}")
        if first >= 0 and last > first:
            candidate = candidate[first : last + 1]
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _extract_entity_keywords_from_state_and_text(state: GameState, dialogue_text: str) -> List[str]:
    """从已知世界档案、场景人物、证据及对话文本中提取本章实际登场、供跨章 2-hop 召回的实体关键词。"""
    candidates: List[str] = []
    loc = str(state.campaign.current_location or "").strip()
    if loc and loc in dialogue_text:
        candidates.append(loc)
    for actor in (state.scene_actors or {}).values():
        if actor.name and not getattr(actor, "is_companion", False) and actor.name.strip() in dialogue_text:
            candidates.append(actor.name.strip())
    for ev in (state.evidence_records or [])[-12:]:
        if ev.title and ev.title.strip() in dialogue_text:
            candidates.append(ev.title.strip())
    for entry in (state.world.entries or {}).values():
        title = str(getattr(entry.fact, "title", "") or "").strip()
        if title and title in dialogue_text:
            candidates.append(title)
        if entry.discovery and entry.discovery.title and entry.discovery.title in dialogue_text:
            candidates.append(entry.discovery.title.strip())

    seen: set[str] = set()
    keywords: List[str] = []
    for item in candidates:
        clean = item.strip()
        if len(clean) < 2 or clean.casefold() in seen:
            continue
        seen.add(clean.casefold())
        keywords.append(clean)
        if len(keywords) >= 16:
            break
    return keywords


def _format_dialogue_slice_for_compactor(
    visible_slice: Sequence[Tuple[str, str]],
    *,
    max_total_chars: int = 18000,
) -> str:
    lines: List[str] = []
    for idx, (role, content) in enumerate(visible_slice, 1):
        speaker = "玩家" if role == "user" else "DM"
        clean = str(content or "").strip()
        if len(clean) > 2200:
            clean = clean[:1150].rstrip() + "\n…[中段细节略]…\n" + clean[-950:].lstrip()
        lines.append(f"[{idx}] {speaker}：{clean}")
    joined = "\n\n".join(lines)
    if len(joined) <= max_total_chars:
        return joined
    # 若单章累积超长，保留前部开端 + 后部主体（类似 Codex remove_first_item 保尾策略）
    head_budget = int(max_total_chars * 0.25)
    tail_budget = max_total_chars - head_budget - 32
    return joined[:head_budget].rstrip() + "\n\n…[更早轮次已按窗口裁剪]…\n\n" + joined[-tail_budget:].lstrip()


def _authoritative_hard_state_anchor(state: GameState) -> str:
    """向压缩模型提供当前已落盘的硬状态名称清单，提示其无需在交接摘要里重复背诵数值。"""
    party = "、".join(f"{c.name}({c.class_name} Lv{c.level})" for c in state.characters.values()) or "无"
    companions = "、".join(a.name for a in state.scene_actors.values() if a.is_companion) or "无"
    evidences = "、".join(e.title for e in (state.evidence_records or [])[-8:]) or "无"
    world_titles = "、".join(
        str(getattr(e.fact, "title", "") or "")
        for e in list((state.world.entries or {}).values())[-12:]
        if getattr(e.fact, "title", "")
    ) or "无"
    return (
        f"正式队员：{party}\n"
        f"当前同行盟友：{companions}\n"
        f"当前地点：{state.campaign.current_location or '未定'}\n"
        f"已落盘证据标题：{evidences}\n"
        f"已建档世界条目：{world_titles}"
    )


def _deterministic_fallback_rolling_handoff(
    state: GameState,
    visible_slice: Sequence[Tuple[str, str]],
    prev_handoff: Optional[RollingHandoffCheckpoint],
) -> Dict[str, Any]:
    """当无可用在线模型（离线测试）或模型返回非预期文本时的确定性无损回退构建器。"""
    pairs: List[Tuple[str, str]] = []
    idx = 0
    while idx < len(visible_slice):
        role, text = visible_slice[idx]
        if role == "user":
            dm_txt = visible_slice[idx + 1][1] if (idx + 1 < len(visible_slice) and visible_slice[idx + 1][0] == "assistant") else ""
            pairs.append((text, dm_txt))
            idx += 2 if dm_txt else 1
        else:
            pairs.append(("", text))
            idx += 1

    bullets = [_compact_turn_pair_digest(u, d, max_dm_chars=180) for u, d in pairs[-6:]]
    prev_block = ""
    if prev_handoff and prev_handoff.handoff_markdown:
        prev_clean = prev_handoff.handoff_markdown.strip()
        if len(prev_clean) > 420:
            prev_clean = prev_clean[:419].rstrip() + "…"
        prev_block = f"【前序阶段脉络】\n{prev_clean}\n"

    handoff_md = (
        f"{prev_block}【近期推进与现场脉络】\n"
        + ("\n".join(bullets) if bullets else "- 剧情持续推进中。")
    ).strip()
    pub_recap = "；".join(
        " ".join(u.split())[:42] for u, _ in pairs[-3:] if str(u or "").strip()
    )
    if pub_recap:
        pub_recap = f"近期行动脉络：{pub_recap}。"
    return {
        "handoff_markdown": handoff_md[:1350],
        "public_recap": pub_recap[:260],
        "overused_imagery_blacklist": list((prev_handoff.overused_imagery_blacklist if prev_handoff else [])[:4]),
    }


def _invoke_compactor_text(model: Any, prompt: str) -> str:
    resp = model.invoke([HumanMessage(content=prompt)])
    record_model_usage(resp, prompt_text=prompt, stage="context_compact")
    content = getattr(resp, "content", resp)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            str(item.get("text") if isinstance(item, dict) else item)
            for item in content
            if item
        ]
        return "\n".join(parts).strip()
    return str(content or "").strip()


def build_rolling_handoff_prompt(
    state: GameState,
    visible_slice: Sequence[Tuple[str, str]],
    prev_handoff: Optional[RollingHandoffCheckpoint],
) -> str:
    chapter_label = (
        f"第 {state.campaign.current_chapter_number} 章《{state.campaign.current_chapter_title}》"
        if state.campaign.current_chapter_title
        else (state.title or "当前跑团阶段")
    )
    prev_text = (
        prev_handoff.handoff_markdown.strip()
        if (prev_handoff and prev_handoff.handoff_markdown.strip())
        else "（本章首次建立交接检查点，无前序检查点）"
    )
    dialogue_block = _format_dialogue_slice_for_compactor(visible_slice)
    return (
        "你正在执行一次【D&D 5e 2024 跑团上下文检查点压缩（DM CONTEXT CHECKPOINT COMPACTION）】。\n"
        "请基于【本章上一版交接检查点】与【本批刚滑出近期原文窗口的对话记录】，为即将接棒主持下一回合的 DM 模型生成一份**单代更新后的完整交接检查点**（用新检查点整体替换旧检查点，保留旧检查点中仍未完结的重要伏笔与约定，剔除已过时琐事）。\n\n"
        "核心要求：\n"
        "1. **职责解耦**：角色 HP、AC、法术位、背包数量等硬数据会由系统自动重注入，**严禁**在交接摘要里抄写具体属性数字或道具流水账。\n"
        "2. **高保真叙事连续性**：重点保留①关键因果事件链与玩家抉择后果、②NPC 对队伍的微妙态度与双方许下的口头承诺/交易/未拆穿谎言、③未写入结构化账本的现场空间态势与伏笔、④明确区分 `[玩家已知]` 与 `[DM幕后未揭露]`、⑤紧接当下的待续焦点。\n"
        "3. **防复读镜头提示**：从刚滑出的 DM 回复中挑出 3~5 个已重复用过的动作分镜、比喻或拟声词组，列入 `overused_imagery_blacklist`，提醒下一棒 DM 换用全新镜头。\n"
        "4. **输出纯 JSON 对象**（不要包裹 Markdown 代码块，全部使用简体中文），严格包含以下 3 个字段：\n"
        '   - `"handoff_markdown"`: 面向下一棒 DM 的结构化交接正文（控制在 450~950 个中文字符，分条精炼写出：剧情因果、人物态度与约定、现场细节与公私边界、待续焦点）。\n'
        '   - `"public_recap"`: 面向玩家编年史面板展示的**完全无剧透**前情提要（控制在 100~220 个中文字符，严禁包含任何 `[DM幕后未揭露]` 秘密或幕后真凶）。\n'
        '   - `"overused_imagery_blacklist"`: 字符串数组（3~5 个近期高频修辞/动作词组）。\n\n'
        f"当前所属章节：{chapter_label}\n"
        f"系统已落盘硬状态锚点（无需重复背诵）：\n{_authoritative_hard_state_anchor(state)}\n\n"
        f"【本章上一版交接检查点】：\n{prev_text}\n\n"
        f"【本批新增滑出窗口的对话记录】：\n{dialogue_block}"
    )


def build_chapter_archive_prompt(
    state: GameState,
    *,
    chapter_number: int,
    chapter_title: str,
    chapter_summary: str,
    visible_slice: Sequence[Tuple[str, str]],
    prev_handoff: Optional[RollingHandoffCheckpoint],
) -> str:
    prev_text = (
        prev_handoff.handoff_markdown.strip()
        if (prev_handoff and prev_handoff.handoff_markdown.strip())
        else "（无前序滚动检查点）"
    )
    dialogue_block = _format_dialogue_slice_for_compactor(visible_slice)
    return (
        "你正在执行一次【D&D 5e 2024 大章完结记忆封存压缩（MAJOR CHAPTER ARCHIVE COMPACTION）】。\n"
        f"战役刚刚完成了第 {chapter_number} 章《{chapter_title}》。请将该大章的全部剧情过程浓缩封存为一份不可变的【大章历史卷宗】，供后续第 {chapter_number + 1}+ 章跨章节长线主持使用。\n\n"
        "输出纯 JSON 对象（不要包裹 Markdown 代码块，全部使用简体中文），严格包含以下 4 个字段：\n"
        '1. `"executive_digest"`: 常驻主线索引精要（120~220 个中文字符），浓缩本章核心战果、关键抉择与留给后续章节的直接因果。\n'
        '2. `"detailed_handoff"`: 跨章深度召回卷宗（450~850 个中文字符），详述本章结识的重要 NPC 恩怨态度与未兑现承诺、势力关系变化、未回收的暗线伏笔（明确标注 `[玩家已知]` 与 `[DM幕后未揭露]`）。\n'
        '3. `"public_summary"`: 面向玩家《战役编年史》展示的**完全无剧透**大章纪事摘要（120~240 个中文字符，严禁泄露未揭晓的幕后黑手与暗线）。\n'
        '4. `"entity_keywords"`: 字符串数组（6~14 个本章涉及的核心具名 NPC、势力、关键地点与重要证物中文名，用于后续章节提到时自动 2-hop 召回本卷宗）。\n\n'
        f"系统登记的章节完结摘要：{chapter_summary or '（未附额外摘要）'}\n"
        f"系统已落盘硬状态锚点：\n{_authoritative_hard_state_anchor(state)}\n\n"
        f"【本章累积滚动交接检查点】：\n{prev_text}\n\n"
        f"【本章未归档对话记录】：\n{dialogue_block}"
    )


@dataclass
class CompactionCandidate:
    """后台投机压缩或同步整编产出的原子候选包，安装前必须校验前缀签名。"""

    candidate_id: str
    game_id: str
    kind: str  # "rolling" | "chapter" | "chapter_and_rolling"
    verify_visible_count: int
    verify_prefix_sig: str
    new_chapter_archive: Optional[ArchivedChapterMemory] = None
    next_chapter_start_index: Optional[int] = None
    new_rolling_handoff: Optional[RollingHandoffCheckpoint] = None
    token_usage: Dict[str, Any] = field(default_factory=dict)


def _detect_unarchived_completed_chapter(state: GameState) -> Optional[Tuple[int, str, str]]:
    """检查是否存在已完结（`completed_chapters`）但尚未封存进 `compaction.chapter_archives` 的大章。"""
    archived_nums = {arc.chapter_number for arc in (state.campaign.compaction.chapter_archives or [])}
    for ch in sorted(state.campaign.completed_chapters or [], key=lambda item: item.chapter_number):
        if ch.status == "completed" and ch.chapter_number not in archived_nums:
            return ch.chapter_number, ch.title, ch.summary
    return None


def should_schedule_compaction(
    state: GameState,
    *,
    recent_milestone: bool = False,
    provider: str = "",
    model_name: str = "",
) -> Optional[str]:
    """按 Coding Agent 上下文窗口水位线判断是否需要启动后台压缩：返回 `'chapter'`、`'rolling'` 或 `None`。
    1. 大章完结（`completed_chapters` 新增完结章）：封存不可变大章卷宗（`'chapter'`）；
    2. 章内对话过多：仅当单步实际上下文窗口 Token 达到 `auto_compact_token_limit`（默认窗口的 ~80%，如 200k 窗口下的 160k Tokens）时才触发 `'rolling'`。
    """
    if state.campaign.phase in {"character_creation", "adventure_selection", "setup"}:
        return None
    reconcile_compaction_for_state(state)
    visible = visible_dialogue_messages(state)
    if len(visible) <= MIN_RECENT_MESSAGES:
        return None

    # 1. 大章完结归档最高优先级（自然叙事分章边界）
    if _detect_unarchived_completed_chapter(state) is not None:
        return "chapter"

    comp = state.campaign.compaction
    if provider or model_name:
        policy = resolve_context_window_policy(provider, model_name)
    elif int(comp.auto_compact_token_limit or 0) >= 8_000:
        lim = int(comp.auto_compact_token_limit)
        win = max(lim, int(comp.context_window_tokens or DEFAULT_CONTEXT_WINDOW_TOKENS))
        policy = ContextWindowPolicy(
            context_window_tokens=win,
            auto_compact_token_limit=lim,
            retain_recent_tokens=min(DEFAULT_POST_COMPACT_RETAIN_TOKENS, max(3_000, lim // 6)),
        )
    else:
        policy = resolve_context_window_policy()

    current_tokens = effective_context_tokens(state)

    # 2. 无显式章节完结的超长线自由跑团：满 24 轮、恰逢长休/升级里程碑且上下文已达压缩水位的 75% 时封存阶段大章
    unarchived_span = len(visible) - comp.chapter_start_visible_index
    if (
        recent_milestone
        and unarchived_span >= AUTO_ARCHIVE_SPAN_MESSAGES
        and current_tokens >= int(policy.auto_compact_token_limit * 0.75)
    ):
        return "chapter"

    # 3. Coding-Agent 上下文窗口水位触发章内滚动压缩（活跃战斗中除非逼近硬窗口 92% 否则暂缓到战后）
    if state.encounter and state.encounter.active:
        if current_tokens < int(policy.context_window_tokens * 0.92):
            return None

    if current_tokens < policy.auto_compact_token_limit:
        return None

    covered = active_verbatim_start_index(state, visible)
    rolling_target = compute_post_compact_retain_cutoff(
        visible,
        min_start=covered,
        retain_tokens=policy.retain_recent_tokens,
    )
    if (rolling_target - covered) >= MIN_COMPACTABLE_MESSAGES:
        return "rolling"
    return None


def generate_compaction_candidate(
    state: GameState,
    model: Any = None,
    *,
    force_rolling: bool = False,
    force_chapter: bool = False,
    auto_window_rolling: bool = False,
    provider: str = "",
    model_name: str = "",
) -> Optional[CompactionCandidate]:
    """在工作副本上执行大章归档压缩与/或上下文窗口水位滚动交接压缩，产出带前缀签名的 `CompactionCandidate`。"""
    work = state.model_copy(deep=True)
    reconcile_compaction_for_state(work)
    visible = visible_dialogue_messages(work)
    total = len(visible)
    if total == 0:
        return None

    comp = work.campaign.compaction
    if provider or model_name:
        policy = resolve_context_window_policy(provider, model_name)
    elif int(comp.auto_compact_token_limit or 0) >= 8_000:
        lim = int(comp.auto_compact_token_limit)
        win = max(lim, int(comp.context_window_tokens or DEFAULT_CONTEXT_WINDOW_TOKENS))
        policy = ContextWindowPolicy(
            context_window_tokens=win,
            auto_compact_token_limit=lim,
            retain_recent_tokens=min(DEFAULT_POST_COMPACT_RETAIN_TOKENS, max(3_000, lim // 6)),
        )
    else:
        policy = resolve_context_window_policy()

    unarchived_chapter = _detect_unarchived_completed_chapter(work)
    do_chapter = bool(unarchived_chapter is not None or force_chapter)

    trigger_vis_count = total - 1 if (total > 1 and visible[total - 1][0] == "user") else total
    trigger_vis_sig = visible_prefix_signature(visible, trigger_vis_count)

    new_archive: Optional[ArchivedChapterMemory] = None
    next_chapter_start: Optional[int] = None
    new_handoff: Optional[RollingHandoffCheckpoint] = None

    with capture_token_usage() as usage_cap:
        if do_chapter:
            if unarchived_chapter is not None:
                ch_num, ch_title, ch_summary = unarchived_chapter
            else:
                existing_max = max((a.chapter_number for a in comp.chapter_archives), default=0)
                ch_num = max(existing_max + 1, int(work.campaign.current_chapter_number or (existing_max + 1)))
                ch_title = work.campaign.current_chapter_title or f"阶段卷宗 {ch_num}"
                ch_summary = work.campaign.current_chapter_summary or ""

            # 大章完结时将整章归档到章节完成点（保留最新 1 轮在近期窗口衔接新章开场）
            default_arc_cut = compute_post_compact_retain_cutoff(
                visible,
                min_start=comp.chapter_start_visible_index,
                retain_tokens=min(8_000, policy.retain_recent_tokens),
            )
            archive_end = max(
                comp.chapter_start_visible_index,
                default_arc_cut if not unarchived_chapter else max(default_arc_cut, total - 2),
            )
            if archive_end > comp.chapter_start_visible_index:
                prev_hd = (
                    comp.active_handoff
                    if (comp.active_handoff and comp.active_handoff.covered_visible_count >= comp.chapter_start_visible_index)
                    else None
                )
                delta_start = (
                    prev_hd.covered_visible_count
                    if (prev_hd and prev_hd.covered_visible_count > comp.chapter_start_visible_index)
                    else comp.chapter_start_visible_index
                )
                chapter_slice = visible[delta_start:archive_end]
                full_chapter_text = "\n".join(txt for _, txt in visible[comp.chapter_start_visible_index : archive_end])
                auto_keywords = _extract_entity_keywords_from_state_and_text(work, full_chapter_text)

                parsed_arc: Optional[Dict[str, Any]] = None
                if model is not None:
                    try:
                        prompt = build_chapter_archive_prompt(
                            work,
                            chapter_number=ch_num,
                            chapter_title=ch_title,
                            chapter_summary=ch_summary,
                            visible_slice=chapter_slice,
                            prev_handoff=prev_hd,
                        )
                        raw_out = _invoke_compactor_text(model, prompt)
                        parsed_arc = _extract_json_object(raw_out)
                    except Exception as exc:
                        logger.warning("Chapter archive LLM call failed, falling back to deterministic archive: %s", exc)

                if not parsed_arc:
                    fb = _deterministic_fallback_rolling_handoff(work, chapter_slice, prev_hd)
                    exec_digest = ch_summary.strip() or fb["public_recap"] or f"完结第 {ch_num} 章《{ch_title}》。"
                    parsed_arc = {
                        "executive_digest": exec_digest[:240],
                        "detailed_handoff": fb["handoff_markdown"][:900],
                        "public_summary": (ch_summary.strip() or exec_digest)[:240],
                        "entity_keywords": auto_keywords,
                    }

                merged_keywords = list(
                    dict.fromkeys(
                        [
                            *(str(k).strip() for k in (parsed_arc.get("entity_keywords") or []) if len(str(k).strip()) >= 2),
                            *auto_keywords,
                        ]
                    )
                )[:16]
                new_archive = ArchivedChapterMemory(
                    archive_id=random_id("arc"),
                    chapter_number=ch_num,
                    chapter_title=ch_title,
                    start_visible_index=comp.chapter_start_visible_index,
                    end_visible_index=archive_end,
                    archived_at_turn=int(work.turn_number),
                    archived_at_time=_format_time_label(work.rules_time_seconds),
                    triggered_visible_count=trigger_vis_count,
                    triggered_prefix_sig=trigger_vis_sig,
                    history_prefix_sig=visible_prefix_signature(visible, archive_end),
                    executive_digest=str(parsed_arc.get("executive_digest") or ch_summary or ch_title).strip()[:280],
                    detailed_handoff=str(parsed_arc.get("detailed_handoff") or ch_summary or ch_title).strip()[:1200],
                    public_summary=str(parsed_arc.get("public_summary") or ch_summary or ch_title).strip()[:280],
                    entity_keywords=merged_keywords,
                )
                next_chapter_start = archive_end

        effective_chapter_start = next_chapter_start if next_chapter_start is not None else comp.chapter_start_visible_index
        effective_prev_hd = None if next_chapter_start is not None else comp.active_handoff
        covered = max(
            effective_chapter_start,
            effective_prev_hd.covered_visible_count if effective_prev_hd else 0,
        )

        # 计算滚动压缩终点：按 Coding Agent 规范保留尾部约 retain_recent_tokens（20k Tokens）完整原文；手动点击“整编记忆”强制压缩时至少折叠至最新 2 轮之前
        rolling_target = compute_post_compact_retain_cutoff(
            visible,
            min_start=covered,
            retain_tokens=policy.retain_recent_tokens,
        )
        if force_rolling and (rolling_target - covered) < 2 and total > MIN_RECENT_MESSAGES:
            manual_cut = max(covered, total - MIN_RECENT_MESSAGES)
            if manual_cut < total and visible[manual_cut][0] == "assistant" and manual_cut + 1 <= total - 2:
                manual_cut += 1
            rolling_target = manual_cut

        evicted_count = rolling_target - covered
        current_tokens = effective_context_tokens(work)
        do_rolling = evicted_count > 0 and (
            force_rolling
            or (
                (auto_window_rolling or current_tokens >= policy.auto_compact_token_limit)
                and evicted_count >= MIN_COMPACTABLE_MESSAGES
            )
        )

        if do_rolling:
            rolling_slice = visible[covered:rolling_target]
            parsed_hd: Optional[Dict[str, Any]] = None
            if model is not None:
                try:
                    prompt = build_rolling_handoff_prompt(work, rolling_slice, effective_prev_hd)
                    raw_out = _invoke_compactor_text(model, prompt)
                    parsed_hd = _extract_json_object(raw_out)
                except Exception as exc:
                    logger.warning("Rolling compaction LLM call failed, using deterministic fallback: %s", exc)

            if not parsed_hd or not str(parsed_hd.get("handoff_markdown") or "").strip():
                parsed_hd = _deterministic_fallback_rolling_handoff(work, rolling_slice, effective_prev_hd)

            blacklist = [
                str(item).strip()[:40]
                for item in (parsed_hd.get("overused_imagery_blacklist") or [])
                if str(item).strip()
            ][:6]
            next_win = int(comp.window_number or 0) + 1
            new_handoff = RollingHandoffCheckpoint(
                checkpoint_id=random_id("cmp"),
                window_number=next_win,
                chapter_number=int(work.campaign.current_chapter_number or 0),
                chapter_title=str(work.campaign.current_chapter_title or ""),
                start_visible_index=effective_chapter_start,
                covered_visible_count=rolling_target,
                covered_turn_number=int(work.turn_number),
                triggered_visible_count=trigger_vis_count,
                triggered_prefix_sig=trigger_vis_sig,
                history_prefix_sig=visible_prefix_signature(visible, rolling_target),
                handoff_markdown=str(parsed_hd.get("handoff_markdown") or "").strip()[:1600],
                public_recap=str(parsed_hd.get("public_recap") or "").strip()[:320],
                overused_imagery_blacklist=blacklist,
            )

    if new_archive is None and new_handoff is None:
        return None

    verify_count = (
        new_handoff.covered_visible_count
        if new_handoff is not None
        else (new_archive.end_visible_index if new_archive is not None else 0)
    )
    kind = (
        "chapter_and_rolling"
        if (new_archive is not None and new_handoff is not None)
        else ("chapter" if new_archive is not None else "rolling")
    )
    usage_dict = usage_cap.delta.model_dump(mode="json") if usage_cap.delta.llm_calls > 0 else {}
    return CompactionCandidate(
        candidate_id=uuid4().hex,
        game_id=str(work.game_id or ""),
        kind=kind,
        verify_visible_count=verify_count,
        verify_prefix_sig=visible_prefix_signature(visible, verify_count),
        new_chapter_archive=new_archive,
        next_chapter_start_index=next_chapter_start,
        new_rolling_handoff=new_handoff,
        token_usage=usage_dict,
    )


def apply_compaction_candidate(state: GameState, candidate: CompactionCandidate) -> Optional[Dict[str, Any]]:
    """原子校验并安装 `CompactionCandidate`（若玩家已回档导致历史前缀不匹配，则安全丢弃候选）。"""
    reconcile_compaction_for_state(state)
    visible = visible_dialogue_messages(state)
    if candidate.verify_visible_count > len(visible):
        return None
    if visible_prefix_signature(visible, candidate.verify_visible_count) != candidate.verify_prefix_sig:
        return None

    comp = state.campaign.compaction
    applied_any = False

    if candidate.new_chapter_archive is not None:
        arc = candidate.new_chapter_archive.model_copy(deep=True)
        comp.chapter_archives = [
            existing for existing in comp.chapter_archives if existing.chapter_number != arc.chapter_number
        ]
        comp.chapter_archives.append(arc)
        comp.chapter_archives.sort(key=lambda item: (item.chapter_number, item.end_visible_index))
        if candidate.next_chapter_start_index is not None:
            comp.chapter_start_visible_index = max(comp.chapter_start_visible_index, candidate.next_chapter_start_index)
        comp.active_handoff = None
        comp.handoff_history = []
        comp.window_number = int(comp.window_number or 0) + 1
        applied_any = True

    if candidate.new_rolling_handoff is not None:
        hd = candidate.new_rolling_handoff.model_copy(deep=True)
        if hd.covered_visible_count >= comp.chapter_start_visible_index and (
            comp.active_handoff is None or hd.covered_visible_count > comp.active_handoff.covered_visible_count
        ):
            comp.window_number = max(int(comp.window_number or 0) + 1, int(hd.window_number or 1))
            hd.window_number = comp.window_number
            comp.active_handoff = hd
            comp.handoff_history = [
                *(h for h in comp.handoff_history if h.covered_visible_count < hd.covered_visible_count),
                hd.model_copy(deep=True),
            ][-MAX_HANDOFF_HISTORY:]
            applied_any = True

    if not applied_any:
        return None

    # 压缩生效后立即将上下文水位刷新为压缩后的活跃窗口估算值，防止旧水位在下一轮重复触发压缩
    comp.last_context_tokens = estimate_active_context_tokens(state)
    comp.last_context_turn = int(state.turn_number or 0)

    marker_after_count = 0
    marker_chapter_num = 0
    if candidate.new_rolling_handoff is not None and comp.active_handoff is not None:
        marker_after_count = int(comp.active_handoff.triggered_visible_count or comp.active_handoff.covered_visible_count or 0)
        marker_chapter_num = int(comp.active_handoff.chapter_number or 0)
    elif candidate.new_chapter_archive is not None:
        marker_after_count = int(candidate.new_chapter_archive.triggered_visible_count or candidate.new_chapter_archive.end_visible_index or 0)
        marker_chapter_num = int(candidate.new_chapter_archive.chapter_number or 0)

    return {
        "patch": {
            "campaign": {
                "compaction": comp.model_dump(mode="json"),
            }
        },
        "token_usage": dict(candidate.token_usage or {}),
        "kind": "chapter" if candidate.new_chapter_archive is not None else "rolling",
        "window_number": comp.window_number,
        "chapter_number": marker_chapter_num,
        "after_visible_count": marker_after_count,
    }


@dataclass
class PendingCompactionTask:
    game_id: str
    key: Tuple[Any, ...]
    future: Future
    candidate_id: str = field(default_factory=lambda: uuid4().hex)


def _compaction_schedule_key(
    state: GameState,
    kind: str,
    *,
    provider: str = "",
    model_name: str = "",
) -> Tuple[Any, ...]:
    visible = visible_dialogue_messages(state)
    policy = resolve_context_window_policy(provider, model_name)
    covered = active_verbatim_start_index(state, visible)
    target = compute_post_compact_retain_cutoff(
        visible,
        min_start=covered,
        retain_tokens=policy.retain_recent_tokens,
    )
    unarchived = _detect_unarchived_completed_chapter(state)
    return (
        kind,
        unarchived[0] if unarchived else 0,
        state.campaign.compaction.chapter_start_visible_index,
        target,
        visible_prefix_signature(visible, target),
    )


class CompactionQueue:
    """线程安全的后台上下文压缩队列（Post-Turn 异步执行，Pre-Turn 原子校验安装，零前台阻塞）。"""

    def __init__(
        self,
        generator: Optional[Callable[[GameState], Optional[CompactionCandidate]]] = None,
        max_workers: int = 1,
    ):
        self._generator = generator
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ctx-compact")
        self._pending: Dict[str, PendingCompactionTask] = {}
        self._lock = Lock()
        self.last_error: str = ""

    def schedule(
        self,
        state: GameState,
        model: Any = None,
        *,
        recent_milestone: bool = False,
        force_rolling: bool = False,
        force_chapter: bool = False,
        provider: str = "",
        model_name: str = "",
    ) -> bool:
        trigger_kind = (
            "chapter"
            if force_chapter
            else (
                "rolling"
                if force_rolling
                else should_schedule_compaction(
                    state,
                    recent_milestone=recent_milestone,
                    provider=provider,
                    model_name=model_name,
                )
            )
        )
        if not trigger_kind:
            return False
        key = _compaction_schedule_key(state, trigger_kind, provider=provider, model_name=model_name)
        with self._lock:
            existing = self._pending.get(state.game_id)
            if existing and existing.key == key and not existing.future.done():
                return False
            snapshot = state.model_copy(deep=True)

            def _run() -> Optional[CompactionCandidate]:
                if self._generator is not None:
                    return self._generator(snapshot)
                return generate_compaction_candidate(
                    snapshot,
                    model=model,
                    force_rolling=force_rolling,
                    force_chapter=force_chapter or (trigger_kind == "chapter"),
                    auto_window_rolling=(trigger_kind == "rolling" and not force_rolling),
                    provider=provider,
                    model_name=model_name,
                )

            future = self._executor.submit(_run)
            self._pending[state.game_id] = PendingCompactionTask(
                game_id=state.game_id,
                key=key,
                future=future,
            )
            return True

    def peek_if_ready(self, game_id: str) -> Optional[Tuple[str, CompactionCandidate]]:
        with self._lock:
            pending = self._pending.get(game_id)
            if not pending or not pending.future.done():
                return None
            task_id = pending.candidate_id
            future = pending.future

        try:
            candidate = future.result()
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("Context compaction background task failed for game %s: %s", game_id, exc)
            self.acknowledge(game_id, task_id)
            return None

        if not isinstance(candidate, CompactionCandidate):
            self.acknowledge(game_id, task_id)
            return None
        return task_id, candidate

    def acknowledge(self, game_id: str, task_id: str) -> None:
        if not task_id:
            return
        with self._lock:
            pending = self._pending.get(game_id)
            if pending is not None and pending.candidate_id == task_id:
                self._pending.pop(game_id, None)

    def clear(self, game_id: str) -> None:
        with self._lock:
            pending = self._pending.pop(game_id, None)
        if pending:
            pending.future.cancel()

    def close(self) -> None:
        with self._lock:
            items = list(self._pending.values())
            self._pending.clear()
        for item in items:
            item.future.cancel()
        self._executor.shutdown(wait=False)
