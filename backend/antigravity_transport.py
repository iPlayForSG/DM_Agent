"""Antigravity CLI (`agy acp`) 热驻留只读模型传输层（基于 Paseo 同款 ACP stdio 协议）。"""

from __future__ import annotations

import atexit
from collections import deque
import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, Iterator, List, Optional

from codex_transport import TransientModelConnectionError, _stop_process
from token_usage import record_raw_transport_usage

logger = logging.getLogger(__name__)

_SESSION_POOL_LOCK = threading.Lock()
_WARM_SESSIONS: dict[str, List["_WarmAntigravitySession"]] = {}
_MAX_WARM_SESSIONS_PER_KEY = 2
_MAX_REUSED_TURNS_PER_SESSION = 40
_MAX_CROSS_TURN_STEPS_PER_SESSION = 120
_MAX_NON_COMBAT_CROSS_TURN_STEPS = 14
_MAX_INTRA_TURN_STEPS_PER_SESSION = 64
# 热会话内累计的回合内工具往返步（含 ToolMessage / live_state / 规则检索片段）达到阈值后，
# 一旦脱离活跃战斗即在下一回合自动轮换干净会话，及时释放 40k~80k 已完结战斗遗留的死工具上下文。
_POST_COMBAT_GC_ACCUMULATED_TOOL_STEPS = 8
_HARD_GC_ACCUMULATED_TOOL_STEPS = 24

# agy acp 底层对单次 session/prompt 用户输入有约 190KB UTF-8 硬截断上限（超出末尾会被截断为 `<truncated N bytes>`）；
# 设定 120KB 单包安全上限与 104KB 分片目标负载，预留 >70KB 安全裕度，彻底消除冷启动/重写/长章归档时的末尾截断。
_MAX_SINGLE_PROMPT_UTF8_BYTES = 120_000
_TARGET_CHUNK_BODY_UTF8_BYTES = 104_000
_COLD_START_TRANSPORT_HEADER = (
    "You are the language-model transport inside a D&D application. "
    "Do not inspect files, run commands, or use coding-agent tools. "
    "Follow the supplied conversation and return exactly one JSON object matching the required schema. "
    "If application tools are needed, put them in tool_calls (batching independent queries, ledger writes, "
    "simultaneous non-combat party checks, or in active combat the current single combatant's complete turn "
    "sequence ending at advance_turn), serialize each argument object into args_json, "
    "and keep content empty \"\" or at most one <=20-char Chinese status phrase without pre-writing story. "
    "Do not disclose private reasoning, hidden plot plans, or claim an outcome before a tool has resolved it. "
    "Otherwise return the final assistant text in content and an empty tool_calls array. "
    "Output raw JSON only without markdown code fences or preamble. "
    "Never invent tool names or mutate game state yourself."
)
_COLD_START_RESPONSE_SCHEMA_JSON = (
    '{"type":"object","properties":{"content":{"type":"string"},"tool_calls":{"type":"array","items":'
    '{"type":"object","properties":{"id":{"type":"string"},"name":{"type":"string"},"args_json":{"type":"string"}},'
    '"required":["id","name","args_json"],"additionalProperties":false}}},"required":["content","tool_calls"],'
    '"additionalProperties":false}'
)


def _utf8_len(text: str) -> int:
    return len(str(text or "").encode("utf-8"))


def _has_unescaped_at(text: str, pos: int) -> bool:
    """检查 `text[pos]` 处的反斜杠起始序列是否未被前序奇数个反斜杠转义。"""
    backslashes = 0
    idx = pos - 1
    while idx >= 0 and text[idx] == "\\":
        backslashes += 1
        idx -= 1
    return (backslashes % 2) == 0


def _find_safe_utf8_cut(text: str, max_bytes: int) -> int:
    """在不切断 UTF-8 多字节字符与 JSON 转义序列的前提下，于 `<= max_bytes` 范围内优先寻找段落/对话轮次/句子边界。"""
    if _utf8_len(text) <= max_bytes:
        return len(text)
    safe_budget = max(256, int(max_bytes))
    prefix_decoded = text.encode("utf-8")[:safe_budget].decode("utf-8", errors="ignore")
    limit_idx = max(1, len(prefix_decoded))
    floor_idx = max(1, int(limit_idx * 0.62))

    cut_idx = limit_idx
    found_boundary = False
    for sep, keep_len, check_escape in (
        ("\n\nUSER: ", 2, False),
        ("\nUSER: ", 1, False),
        ("\n\n", 2, False),
        ("\n", 1, False),
        ("\\nUSER: ", 2, True),
        ("\\n", 2, True),
        ("},{", 2, False),
        ("。", 1, False),
        ("！", 1, False),
        ("？", 1, False),
        ("；", 1, False),
        (", ", 2, False),
        (" ", 1, False),
    ):
        search_end = limit_idx
        while True:
            pos = text.rfind(sep, floor_idx, search_end)
            if pos < 0:
                break
            if check_escape and not _has_unescaped_at(text, pos):
                search_end = pos
                continue
            candidate = pos + keep_len
            if 0 < candidate <= limit_idx:
                cut_idx = candidate
                found_boundary = True
                break
        if found_boundary:
            break

    # 防护 JSON 字符串内部的 `\uXXXX` 或末尾悬挂单反斜杠 `\` 被从中间劈开
    u_match = re.search(r"(\\u[0-9A-Fa-f]{0,3})$", text[:cut_idx])
    if u_match and _has_unescaped_at(text, u_match.start(1)) and u_match.start(1) > 0:
        cut_idx = u_match.start(1)
    trailing_bs = 0
    scan = cut_idx - 1
    while scan >= 0 and text[scan] == "\\":
        trailing_bs += 1
        scan -= 1
    if (trailing_bs % 2) == 1 and cut_idx > 1:
        cut_idx -= 1

    return max(1, min(limit_idx, cut_idx))


def split_text_utf8_lossless(text: str, max_chunk_bytes: int = _TARGET_CHUNK_BODY_UTF8_BYTES) -> List[str]:
    """将任意长文本按自然边界无损切分为每块均 `<= max_chunk_bytes` UTF-8 字节的有序列表（拼接后 100% 恒等于原文）。"""
    raw = str(text or "")
    if not raw or _utf8_len(raw) <= max_chunk_bytes:
        return [raw]
    chunks: List[str] = []
    remaining = raw
    while remaining:
        if _utf8_len(remaining) <= max_chunk_bytes:
            chunks.append(remaining)
            break
        cut = _find_safe_utf8_cut(remaining, max_chunk_bytes)
        chunks.append(remaining[:cut])
        remaining = remaining[cut:]
    return chunks


def _wrap_raw_multipart_steps(raw_prompt: str, max_body_bytes: int = _TARGET_CHUNK_BODY_UTF8_BYTES) -> List[str]:
    """通用单包字节护栏：将任意超出单包安全上限的原始 Prompt 无损封装为多步顺序缓存段 + 最终拼接执行段。"""
    if _utf8_len(raw_prompt) <= _MAX_SINGLE_PROMPT_UTF8_BYTES:
        return [raw_prompt]
    segments = split_text_utf8_lossless(raw_prompt, max_body_bytes)
    total = len(segments)
    if total <= 1:
        return [raw_prompt]
    steps: List[str] = []
    for idx, seg in enumerate(segments, start=1):
        if idx < total:
            steps.append(
                f"[TRANSPORT_MULTIPART_BUFFER {idx}/{total} — DO NOT THINK OR ADJUDICATE YET]\n"
                f"单次请求超出单包字节上限，现按原文无损拆分为 {total} 段顺序送达。"
                f"请将下方 `<<<SEGMENT_{idx}_START>>>` 与 `<<<SEGMENT_{idx}_END>>>` 之间的原文完整保留在上下文中，"
                "切勿提前构思剧情、规划或调用工具，立即原样输出：\n"
                '{"content":"","tool_calls":[]}\n'
                f"<<<SEGMENT_{idx}_START>>>\n{seg}\n<<<SEGMENT_{idx}_END>>>"
            )
        else:
            steps.append(
                f"[TRANSPORT_MULTIPART_FINAL {idx}/{total} — CONCATENATE SEGMENTS 1..{total} AND EXECUTE NOW]\n"
                f"请将前序 `<<<SEGMENT_1>>>` 至下方 `<<<SEGMENT_{total}>>>` 的内部原文按顺序无缝拼接（段与段之间不添加任何额外字符）"
                "以还原完整无损请求，随后严格遵照完整指令与 REQUIRED_JSON_SCHEMA 立即执行并仅输出一个裸 JSON 对象（不要包裹 Markdown 代码块）：\n"
                f"<<<SEGMENT_{idx}_START>>>\n{seg}\n<<<SEGMENT_{idx}_END>>>"
            )
    return steps


def build_antigravity_prompt_steps(
    effective_prompt: str,
    *,
    is_cold_start: bool = False,
    turn_envelope: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """确保发往 `agy acp` `session/prompt` 的每一个单步负载均严格 `<= _MAX_SINGLE_PROMPT_UTF8_BYTES`（120KB）。
    - 常规 <120KB 请求：原样单步直发（零额外开销）；
    - 超长冷启动请求（如长章节中重启后端或执行重写/重试）：优先按语义拆分为「协议+工具表+前序系统规则与较早历史预热步」+「近期对话与实时战术状态+玩家最新行动正式步」，保留首尾注意力结构与高 KV Cache 命中；
    - 任意其它超长单包（如 218k 窗口整章压缩或超大工具增量）：自动退化为无损多段拼接护栏。
    """
    if _utf8_len(effective_prompt) <= _MAX_SINGLE_PROMPT_UTF8_BYTES:
        return [effective_prompt]

    if is_cold_start and isinstance(turn_envelope, dict):
        transcript = turn_envelope.get("transcript")
        if (
            isinstance(transcript, list)
            and len(transcript) >= 2
            and isinstance(transcript[0], dict)
            and transcript[0].get("role") == "system"
        ):
            sys_text = str(transcript[0].get("content") or "")
            non_sys = list(transcript[1:])
            tools_json = str(turn_envelope.get("tools_json") or "[]")
            tool_choice_json = json.dumps(
                turn_envelope.get("tool_choice"),
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            )
            non_sys_json = json.dumps(
                non_sys,
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            )
            preamble = (
                f"{_COLD_START_TRANSPORT_HEADER}\n\n"
                f"REQUIRED_JSON_SCHEMA:\n{_COLD_START_RESPONSE_SCHEMA_JSON}\n\n"
                f"TOOL_CHOICE:{tool_choice_json}\n"
                f"AVAILABLE_TOOLS_JSON:\n{tools_json}"
            )
            preamble_bytes = _utf8_len(preamble)
            non_sys_bytes = _utf8_len(non_sys_json)
            if (
                _utf8_len(sys_text) > 24_000
                and preamble_bytes < (_TARGET_CHUNK_BODY_UTF8_BYTES - 16_000)
                and non_sys_bytes < (_TARGET_CHUNK_BODY_UTF8_BYTES - 20_000)
            ):
                first_sys_budget = max(16_000, _TARGET_CHUNK_BODY_UTF8_BYTES - preamble_bytes - 900)
                first_cut = _find_safe_utf8_cut(sys_text, first_sys_budget)
                if 0 < first_cut < len(sys_text):
                    sys_parts: List[str] = [sys_text[:first_cut]]
                    rest_sys = sys_text[first_cut:]
                    final_sys_budget = max(16_000, _TARGET_CHUNK_BODY_UTF8_BYTES - non_sys_bytes - 1_400)
                    while _utf8_len(rest_sys) > final_sys_budget:
                        mid_cut = _find_safe_utf8_cut(rest_sys, _TARGET_CHUNK_BODY_UTF8_BYTES - 900)
                        if mid_cut <= 0 or mid_cut >= len(rest_sys):
                            break
                        sys_parts.append(rest_sys[:mid_cut])
                        rest_sys = rest_sys[mid_cut:]
                    sys_parts.append(rest_sys)

                    total_parts = len(sys_parts)
                    if total_parts >= 2:
                        semantic_steps: List[str] = []
                        for idx, s_part in enumerate(sys_parts, start=1):
                            if idx == 1:
                                semantic_steps.append(
                                    f"{preamble}\n\n"
                                    f"<DM_SYSTEM_CONTEXT part=\"1/{total_parts}\">\n{s_part}\n</DM_SYSTEM_CONTEXT>\n\n"
                                    f"[TRANSPORT_CONTEXT_SEED 1/{total_parts} — DO NOT THINK OR ADJUDICATE YET] "
                                    "以上为协议契约、当前可用工具表与 <DM_SYSTEM_CONTEXT> 第 1 部分；实时权威状态与玩家本轮最新行动将在最后一部分送达。"
                                    '请勿提前构思剧情或调用工具，立即仅输出：{"content":"","tool_calls":[]}'
                                )
                            elif idx < total_parts:
                                semantic_steps.append(
                                    f"<DM_SYSTEM_CONTEXT part=\"{idx}/{total_parts}\">\n{s_part}\n</DM_SYSTEM_CONTEXT>\n\n"
                                    f"[TRANSPORT_CONTEXT_SEED {idx}/{total_parts} — DO NOT THINK OR ADJUDICATE YET] "
                                    f"以上为 <DM_SYSTEM_CONTEXT> 第 {idx} 部分；实时权威状态与玩家本轮最新行动将在最后一部分送达。"
                                    '请勿提前构思剧情或调用工具，立即仅输出：{"content":"","tool_calls":[]}'
                                )
                            else:
                                semantic_steps.append(
                                    f"<DM_SYSTEM_CONTEXT part=\"{total_parts}/{total_parts}\">\n{s_part}\n</DM_SYSTEM_CONTEXT>\n\n"
                                    f"CONVERSATION_MESSAGES_JSON:\n{non_sys_json}\n\n"
                                    f"REQUIRED_JSON_SCHEMA:\n{_COLD_START_RESPONSE_SCHEMA_JSON}\n\n"
                                    f"[TRANSPORT_CONTEXT_COMPLETE {total_parts}/{total_parts}] "
                                    "前序预载的全部系统规则、工具定义、历史对话与上方最新权威状态及玩家本轮行动已完整送达。"
                                    "注意：<DM_SYSTEM_CONTEXT> 内的叙事准则用于约束你要放入 JSON `\"content\"` 字段中的剧情正文，绝不取代外层 JSON 传输协议。"
                                    "若需调用工具，将其填入 `\"tool_calls\"` 且 `\"content\"` 置为 `\"\"`；若无需调用工具，将完整纯简体中文剧情正文填入 `\"content\"` 且 `\"tool_calls\"` 置为 `[]`。"
                                    "你的整条回复必须且只能是一个以 `{` 开头、以 `}` 结尾的裸 JSON 对象，严禁直接输出裸文本或包裹 Markdown 代码块。"
                                )
                        guarded_steps: List[str] = []
                        for st in semantic_steps:
                            guarded_steps.extend(_wrap_raw_multipart_steps(st))
                        return guarded_steps

    return _wrap_raw_multipart_steps(effective_prompt)

def _is_valid_structured_agy_output(text: str) -> bool:
    """校验 `agy acp` 最终文本是否可被解析为含 `content` 或 `tool_calls` 的合法传输层 JSON 对象。"""
    from model_backends import CodingAgentCLIChatModel

    try:
        parsed = CodingAgentCLIChatModel._extract_json_dict_from_text(text)
    except Exception:
        return False
    return isinstance(parsed, dict) and ("content" in parsed or "tool_calls" in parsed)


_FORMAT_REPAIR_PROMPT = (
    "[TRANSPORT_FORMAT_REPAIR] 你刚才的上一条回复未能解析为合法的 REQUIRED_JSON_SCHEMA JSON 对象"
    "（例如直接输出了未包裹 JSON 的纯文本剧情、返回为空、或字符串内存在未转义格式错误）。\n"
    "请保持你刚才已经确定的规则裁定与剧情内容不变，立即将其封装为单个严格合法的裸 JSON 对象重新输出：\n"
    f"REQUIRED_JSON_SCHEMA:\n{_COLD_START_RESPONSE_SCHEMA_JSON}\n"
    "- 若本步需要调用工具：`\"content\"` 填 `\"\"`，工具调用填入 `\"tool_calls\"`（其中 `\"args_json\"` 必须是转义合法的 JSON 字符串）；\n"
    "- 若本步无需调用工具：将完整纯简体中文剧情正文填入 `\"content\"` 字符串（内部换行转义为 `\\n`，内部英文双引号转义为 `\\\"` 或改用中文引号 `“”`），`\"tool_calls\"` 填 `[]`。\n"
    "整条回复首字符必须是 `{`，末字符必须是 `}`，严禁输出 ```json 代码块或任何额外解释。"
)


_EFFORT_FALLBACK_ORDER = ("xhigh", "high", "medium", "low")
_TRANSIENT_MARKERS = (
    "429",
    "502",
    "503",
    "504",
    "rate limit",
    "quota",
    "temporarily unavailable",
    "connection",
    "timed out",
    "timeout",
    "overloaded",
)


def _idle_timeout_seconds() -> float:
    try:
        return max(30.0, float(os.getenv("AGY_SESSION_IDLE_TIMEOUT_S", "1800")))
    except (TypeError, ValueError):
        return 1800.0


def _sanitized_agy_env() -> dict[str, str]:
    env = dict(os.environ)
    # 移除应用侧直连 API 凭据，确保 agy acp 严格使用用户本机 Google AI Plan 登录态。
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "LLM_PROFILES_B64"):
        env.pop(key, None)
    env["NO_COLOR"] = "1"
    return env


def _prepare_isolated_gemini_home(target_dir: Path) -> Optional[Path]:
    """构建仅含 Google AI Plan 登录凭据、剔除全局重型 MCP 与第三方 Skills 的纯净 gemini-dir，每步可削减 5k+ 无关工具 Token。"""
    if os.getenv("AGY_ISOLATE_GEMINI_DIR", "1").strip().lower() in {"0", "false", "no"}:
        return None
    raw_source = os.getenv("AGY_SOURCE_GEMINI_DIR", "").strip()
    source_dir = Path(raw_source) if raw_source else (Path.home() / ".gemini")
    if not source_dir.is_dir():
        return None
    try:
        iso_appdata = target_dir / "antigravity-cli"
        iso_appdata.mkdir(parents=True, exist_ok=True)
        (target_dir / "config").mkdir(parents=True, exist_ok=True)
        copied_auth = False
        for fname in ("oauth_creds.json", "google_accounts.json", "installation_id", "state.json"):
            src = source_dir / fname
            if src.is_file():
                shutil.copy2(src, target_dir / fname)
                if fname == "oauth_creds.json":
                    copied_auth = True
        source_appdata = source_dir / "antigravity-cli"
        for fname in ("jetski_state.pbtxt", "installation_id"):
            src = source_appdata / fname
            if src.is_file():
                shutil.copy2(src, iso_appdata / fname)
                if fname == "jetski_state.pbtxt":
                    copied_auth = True
        return target_dir if copied_auth else None
    except Exception:
        return None


def acp_server_command(executable: str, *, gemini_dir: Optional[str] = None) -> list[str]:
    cmd = [
        executable,
        "acp",
        "--include-default-customizations=false",
        "--disable-telemetry",
        "--sandbox",
    ]
    if gemini_dir:
        cmd.append(f"--gemini-dir={gemini_dir}")
    return cmd


def resolve_acp_model_id(
    model: str,
    effort: str,
    available_model_ids: Optional[List[str]] = None,
) -> str:
    """将基础模型名（如 gemini-4-neon）与推理强度（low/medium/high/xhigh）解析为 ACP 权威 modelId。"""
    raw_model = str(model or "").strip() or "gemini-4-neon"
    raw_effort = str(effort or "").strip().lower()
    available = set(available_model_ids or [])

    # 若用户直接填写了完整 modelId（例如 gemini-4-carbon-high 或 gemini-pro-orchestrator-neon）
    if not available:
        if raw_effort and not raw_model.endswith(f"-{raw_effort}") and "orchestrator" not in raw_model:
            for suffix in ("-low", "-medium", "-high", "-xhigh"):
                if raw_model.endswith(suffix):
                    return raw_model
            return f"{raw_model}-{raw_effort}"
        return raw_model

    if raw_model in available:
        if not raw_effort:
            return raw_model
        # 允许在已有后缀基础上按当前选定 effort 覆盖
        base = raw_model
        for suffix in ("-low", "-medium", "-high", "-xhigh"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        candidate = f"{base}-{raw_effort}"
        if candidate in available:
            return candidate
        return raw_model

    base = raw_model
    for suffix in ("-low", "-medium", "-high", "-xhigh"):
        if base.endswith(suffix):
            if not raw_effort:
                raw_effort = suffix[1:]
            base = base[: -len(suffix)]
            break

    if raw_effort:
        direct = f"{base}-{raw_effort}"
        if direct in available:
            return direct
        # 例如 gemini-4-carbon 最高支持 high，当用户选 xhigh 时自动收敛至最高可用档位
        start_idx = _EFFORT_FALLBACK_ORDER.index(raw_effort) if raw_effort in _EFFORT_FALLBACK_ORDER else 0
        for fallback in (*_EFFORT_FALLBACK_ORDER[start_idx:], *_EFFORT_FALLBACK_ORDER[:start_idx]):
            candidate = f"{base}-{fallback}"
            if candidate in available:
                return candidate

    for default_eff in ("high", "medium", "low", "xhigh"):
        candidate = f"{base}-{default_eff}"
        if candidate in available:
            return candidate

    if base in available:
        return base
    return raw_model


def _cleanup_conversations_async(
    executable: str,
    session_ids: List[str],
    env: dict[str, str],
    gemini_dir: Optional[str] = None,
) -> None:
    ids = [sid for sid in session_ids if sid]
    if not ids:
        return

    def _run_clean() -> None:
        if gemini_dir and not os.path.isdir(gemini_dir):
            return
        try:
            cmd = [executable]
            if gemini_dir:
                cmd.append(f"--gemini-dir={gemini_dir}")
            cmd.extend(["conversations", "clean", "-y", *ids])
            subprocess.run(
                cmd,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except Exception:
            pass

    threading.Thread(target=_run_clean, daemon=True, name="agy-session-clean").start()


def close_antigravity_sessions() -> None:
    """关闭所有热驻留的 Antigravity ACP 进程并清理临时会话。"""
    with _SESSION_POOL_LOCK:
        sessions = [sess for bucket in _WARM_SESSIONS.values() for sess in bucket]
        _WARM_SESSIONS.clear()
    for session in sessions:
        session.close()


atexit.register(close_antigravity_sessions)


class _WarmAntigravitySession:
    """复用单个隔离只读的 `agy acp` 进程；每轮创建无 MCP 的独立 session 并自动回收落盘记录。"""

    def __init__(self, pool_key: str, executable: str, env: dict[str, str], init_timeout_s: float):
        self.pool_key = pool_key
        self.executable = executable
        self.env = dict(env)
        self.lock = threading.Lock()
        self._closed = False
        self._next_id = 1
        self._idle_timer: Optional[threading.Timer] = None
        self._ephemeral_session_ids: List[str] = []
        self._active_session_id: str = ""
        self._active_model_key: tuple[str, str] = ("", "")
        self._active_tools_json: str = ""
        self._active_known_tool_schemas: Dict[str, str] = {}
        self._active_tool_names: List[str] = []
        self._active_sent_non_sys: List[str] = []
        self._active_sent_count: int = 0
        self._active_prompt_steps: int = 0
        self._active_accumulated_tool_steps: int = 0
        self._active_turn_count: int = 0
        self._active_game_id: str = ""
        self._active_pre_turn_history_sig: str = ""
        self._active_turn_user_input: str = ""
        self._active_last_assistant_text: str = ""
        self._active_last_chronicle: str = ""
        self._active_chapter_archive_sig: str = ""
        self._active_last_world_context: str = ""
        self._active_known_world_lines: Dict[str, str] = {}
        self._temp_dir = tempfile.TemporaryDirectory(prefix="dm-agent-agy-daemon-")
        base_temp = Path(self._temp_dir.name)
        workspace_dir = base_temp / "workspace"
        workspace_dir.mkdir(parents=True, exist_ok=True)
        self.directory = str(workspace_dir)
        iso_home = _prepare_isolated_gemini_home(base_temp / "gemini_home")
        self.isolated_gemini_dir: Optional[str] = str(iso_home) if iso_home is not None else None
        self.messages: queue.Queue = queue.Queue()
        self.errors: deque[str] = deque(maxlen=8)
        self.process = subprocess.Popen(
            acp_server_command(executable, gemini_dir=self.isolated_gemini_dir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=self.directory,
            env=self.env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt",
        )
        self._readers = [
            threading.Thread(target=self._read_output, daemon=True),
            threading.Thread(target=self._read_errors, daemon=True),
        ]
        for reader in self._readers:
            reader.start()
        try:
            deadline = time.monotonic() + max(5.0, min(init_timeout_s, 30.0))
            self._request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientInfo": {"name": "dm_agent", "version": "1.0.0"},
                    "clientCapabilities": {},
                },
                deadline=deadline,
                timeout_s=init_timeout_s,
            )
        except Exception:
            self.close()
            raise

    def _read_output(self) -> None:
        try:
            for line in self.process.stdout:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    self.messages.put(json.loads(stripped))
                except ValueError:
                    self.messages.put({"transport_error": "Antigravity ACP server returned invalid JSON"})
        finally:
            self.messages.put(None)

    def _read_errors(self) -> None:
        try:
            for line in self.process.stderr:
                self.errors.append(line[-400:])
        except Exception:
            pass

    def _alloc_id(self) -> int:
        req_id = self._next_id
        self._next_id += 1
        return req_id

    def _send(self, value: dict) -> None:
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **value}, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _receive(
        self,
        *,
        deadline: float,
        timeout_s: float,
        expired: Optional[threading.Event] = None,
    ) -> dict:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (expired is not None and expired.is_set()):
            raise RuntimeError(f"antigravity-cli timed out after {timeout_s}s")
        try:
            value = self.messages.get(timeout=remaining)
        except queue.Empty as exc:
            raise RuntimeError(f"antigravity-cli timed out after {timeout_s}s") from exc
        if value is None:
            raise RuntimeError("Antigravity ACP server closed before completion: " + " ".join(self.errors))
        if not isinstance(value, dict) or value.get("transport_error"):
            raise RuntimeError("Antigravity ACP server returned an invalid protocol event")
        if "method" in value and "id" in value:
            # 严格只做模型传输层；拒绝任何宿主文件读写、终端执行或权限弹窗请求。
            self._send({
                "id": value["id"],
                "error": {"code": -32601, "message": "Host tools are disabled for this transport"},
            })
            raise RuntimeError(f"Antigravity requested a host tool ({value.get('method')}) in transport-only mode")
        return value

    def _request(
        self,
        method: str,
        params: dict,
        *,
        deadline: float,
        timeout_s: float,
        expired: Optional[threading.Event] = None,
        on_notification: Optional[Any] = None,
    ) -> dict:
        request_id = self._alloc_id()
        self._send({"id": request_id, "method": method, "params": params})
        while True:
            value = self._receive(deadline=deadline, timeout_s=timeout_s, expired=expired)
            if value.get("id") == request_id:
                if "error" in value:
                    err_obj = value.get("error") or {}
                    msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    lowered = str(msg or "").casefold()
                    if any(marker in lowered for marker in _TRANSIENT_MARKERS):
                        raise TransientModelConnectionError(f"Antigravity 模型连接暂时失败：{msg}")
                    raise RuntimeError(f"Antigravity {method} failed: {msg or 'protocol error'}")
                return value.get("result", {})
            if callable(on_notification) and "method" in value:
                on_notification(value)

    def is_alive(self) -> bool:
        if self._closed:
            return False
        poll = getattr(self.process, "poll", None)
        if callable(poll):
            return poll() is None
        return getattr(self.process, "returncode", None) is None

    def _cancel_idle_timer(self) -> None:
        timer = self._idle_timer
        self._idle_timer = None
        if timer is not None:
            timer.cancel()

    def _schedule_idle_timer(self) -> None:
        self._cancel_idle_timer()
        if self._closed:
            return

        def _evict_on_idle() -> None:
            if not self.lock.acquire(blocking=False):
                return
            try:
                with _SESSION_POOL_LOCK:
                    bucket = _WARM_SESSIONS.get(self.pool_key)
                    if bucket and self in bucket:
                        bucket.remove(self)
                        if not bucket:
                            _WARM_SESSIONS.pop(self.pool_key, None)
                self.close()
            finally:
                self.lock.release()

        timer = threading.Timer(_idle_timeout_seconds(), _evict_on_idle)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _flush_ephemeral_sessions(self, *, force: bool = False) -> None:
        if not self._ephemeral_session_ids:
            return
        if not force and len(self._ephemeral_session_ids) < 6:
            return
        batch = list(self._ephemeral_session_ids)
        self._ephemeral_session_ids.clear()
        _cleanup_conversations_async(
            self.executable,
            batch,
            self.env,
            gemini_dir=self.isolated_gemini_dir,
        )

    def _reset_active_conversation_tracking(self) -> None:
        self._active_session_id = ""
        self._active_model_key = ("", "")
        self._active_tools_json = ""
        self._active_known_tool_schemas = {}
        self._active_tool_names = []
        self._active_sent_non_sys = []
        self._active_sent_count = 0
        self._active_prompt_steps = 0
        self._active_accumulated_tool_steps = 0
        self._active_turn_count = 0
        self._active_game_id = ""
        self._active_pre_turn_history_sig = ""
        self._active_turn_user_input = ""
        self._active_last_assistant_text = ""
        self._active_last_chronicle = ""
        self._active_chapter_archive_sig = ""
        self._active_last_world_context = ""
        self._active_known_world_lines = {}

    @staticmethod
    def _prose_fingerprint(text: str) -> str:
        """剥离后处理补入的行内骰点/战斗/特性/物品标记与空白后提取正文指纹，避免同会话跨回合重复回灌模型自己刚写出的长正文。"""
        if not text:
            return ""
        cleaned = re.sub(r"\*\*[^*\n]+｜[^*\n]+\*\*", "", str(text))
        cleaned = re.sub(r"\*[^*\n]+｜[^*\n]+\*", "", cleaned)
        return re.sub(r"\s+", "", cleaned)

    @staticmethod
    def _parse_tools_catalog(tools_json: str) -> Optional[tuple[List[str], Dict[str, tuple[Dict[str, Any], str]]]]:
        if not tools_json:
            return [], {}
        try:
            parsed = json.loads(tools_json)
        except Exception:
            return None
        if not isinstance(parsed, list):
            return None
        names: List[str] = []
        by_name: Dict[str, tuple[Dict[str, Any], str]] = {}
        for item in parsed:
            if not isinstance(item, dict):
                return None
            tname = str(item.get("name") or "").strip()
            if not tname:
                return None
            names.append(tname)
            by_name[tname] = (item, json.dumps(item, ensure_ascii=False, separators=(",", ":"), default=str))
        return names, by_name

    def _build_tools_delta_block(self, next_tools_json: str) -> tuple[str, Dict[str, str], List[str]]:
        """在热驻留会话内仅发送新增工具的 Schema 与禁用/恢复的工具名列表，避免每步重复传输 2.3 万字符完整工具表。"""
        if not next_tools_json or next_tools_json == self._active_tools_json:
            return "", dict(self._active_known_tool_schemas), list(self._active_tool_names)
        parsed = self._parse_tools_catalog(next_tools_json)
        if parsed is None or not self._active_known_tool_schemas:
            next_known = dict(self._active_known_tool_schemas)
            next_names = list(self._active_tool_names)
            if parsed is not None:
                p_names, p_map = parsed
                next_names = p_names
                next_known.update({k: raw_j for k, (_, raw_j) in p_map.items()})
            return f"UPDATED_AVAILABLE_TOOLS_JSON:\n{next_tools_json}", next_known, next_names

        next_names, next_map = parsed
        prev_active = set(self._active_tool_names)
        added_schemas: List[Dict[str, Any]] = []
        re_enabled: List[str] = []
        for tname in next_names:
            tool_obj, raw_j = next_map[tname]
            if self._active_known_tool_schemas.get(tname) != raw_j:
                added_schemas.append(tool_obj)
            elif tname not in prev_active:
                re_enabled.append(tname)
        disabled = [tname for tname in self._active_tool_names if tname not in next_map]
        merged_known = {
            **self._active_known_tool_schemas,
            **{tname: raw_j for tname, (_, raw_j) in next_map.items()},
        }
        if not added_schemas and not re_enabled and not disabled:
            return "", merged_known, next_names

        delta_payload: Dict[str, Any] = {}
        if added_schemas:
            delta_payload["added_tool_schemas"] = added_schemas
        if re_enabled:
            delta_payload["re_enabled_tools"] = re_enabled
        if disabled:
            delta_payload["disabled_tools"] = disabled
        block = (
            "AVAILABLE_TOOLS_DELTA_JSON（前序已声明且未列入 disabled_tools 的工具继续可用；严禁调用 disabled_tools）：\n"
            + json.dumps(delta_payload, ensure_ascii=False, separators=(",", ":"), default=str)
        )
        return block, merged_known, next_names

    def _close_session_id(self, session_id: str) -> bool:
        if not session_id:
            return True
        self._ephemeral_session_ids.append(session_id)
        if not self.is_alive():
            return False
        try:
            close_deadline = time.monotonic() + 3.0
            self._request(
                "session/close",
                {"sessionId": session_id},
                deadline=close_deadline,
                timeout_s=3.0,
            )
            return True
        except Exception:
            return False

    def _close_active_conversation(self) -> bool:
        sid = self._active_session_id
        self._reset_active_conversation_tracking()
        if not sid:
            return True
        return self._close_session_id(sid)

    def close(self) -> None:
        if self._closed:
            return
        self._cancel_idle_timer()
        try:
            self._close_active_conversation()
        except Exception:
            pass
        self._closed = True
        try:
            _stop_process(self.process)
        except Exception:
            pass
        for reader in self._readers:
            if reader.is_alive():
                reader.join(timeout=2)
        for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        try:
            self._temp_dir.cleanup()
        except Exception:
            pass
        self._flush_ephemeral_sessions(force=True)

    def stream_turn(
        self,
        prompt: str,
        *,
        model: str,
        effort: str,
        timeout_s: float,
        turn_envelope: Optional[Dict[str, Any]] = None,
    ) -> Iterator[Dict[str, Any]]:
        self._cancel_idle_timer()
        deadline = time.monotonic() + timeout_s
        expired = threading.Event()

        def _on_timeout() -> None:
            expired.set()
            self.close()

        timer = threading.Timer(timeout_s, _on_timeout)
        timer.daemon = True
        timer.start()
        healthy = False
        session_id = ""
        keep_session_open = False
        requested_model_key = (str(model or "").strip(), str(effort or "").strip().lower())

        transcript: List[Dict[str, Any]] = []
        serialized_non_sys: List[str] = []
        next_tools_json = ""
        session_ctx: Optional[Dict[str, Any]] = None
        if isinstance(turn_envelope, dict) and isinstance(turn_envelope.get("transcript"), list):
            transcript = list(turn_envelope["transcript"])
            next_tools_json = str(turn_envelope.get("tools_json") or "")
            if isinstance(turn_envelope.get("session_context"), dict):
                session_ctx = dict(turn_envelope["session_context"])
            if len(transcript) >= 2:
                serialized_non_sys = [
                    json.dumps(item, ensure_ascii=False, separators=(",", ":"), default=str)
                    for item in transcript[1:]
                ]

        can_reuse_intra_turn = (
            bool(self._active_session_id)
            and self._active_prompt_steps < _MAX_INTRA_TURN_STEPS_PER_SESSION
            and requested_model_key == self._active_model_key
            and len(transcript) > self._active_sent_count >= 2
            and len(serialized_non_sys) > len(self._active_sent_non_sys) >= 1
            and serialized_non_sys[: len(self._active_sent_non_sys)] == self._active_sent_non_sys
        )

        ctx_in_combat = bool(session_ctx.get("in_combat")) if isinstance(session_ctx, dict) else False
        needs_tool_debris_gc = (
            self._active_accumulated_tool_steps >= _HARD_GC_ACCUMULATED_TOOL_STEPS
            or (
                not ctx_in_combat
                and (
                    self._active_accumulated_tool_steps >= _POST_COMBAT_GC_ACCUMULATED_TOOL_STEPS
                    or self._active_prompt_steps >= _MAX_NON_COMBAT_CROSS_TURN_STEPS
                )
            )
        )

        can_reuse_cross_turn = (
            not can_reuse_intra_turn
            and not needs_tool_debris_gc
            and bool(self._active_session_id)
            and self._active_turn_count < _MAX_REUSED_TURNS_PER_SESSION
            and self._active_prompt_steps < _MAX_CROSS_TURN_STEPS_PER_SESSION
            and requested_model_key == self._active_model_key
            and len(transcript) == 2
            and isinstance(session_ctx, dict)
            and bool(self._active_game_id)
            and str(session_ctx.get("game_id") or "") == self._active_game_id
            and bool(session_ctx.get("has_prev_pair"))
            and str(session_ctx.get("prev_history_sig") or "") == self._active_pre_turn_history_sig
            and str(session_ctx.get("prev_user_input") or "") == self._active_turn_user_input
        )

        next_known_schemas = dict(self._active_known_tool_schemas)
        next_active_tool_names = list(self._active_tool_names)

        try:
            if can_reuse_intra_turn:
                session_id = self._active_session_id
                raw_delta = transcript[self._active_sent_count :]
                # 模型自身的上一条 AIMessage 已在同会话上下文中，仅回传实际执行的 ToolMessage / 系统追问增量，避免重复传输大体积工具入参
                compact_delta = [entry for entry in raw_delta if entry.get("role") != "ai"] or raw_delta
                tools_block, next_known_schemas, next_active_tool_names = self._build_tools_delta_block(next_tools_json)
                effective_prompt = (
                    (f"{tools_block}\n\n" if tools_block else "")
                    + "INCREMENTAL_CONVERSATION_APPEND_JSON:\n"
                    + json.dumps(compact_delta, ensure_ascii=False, separators=(",", ":"), default=str)
                    + "\n\n请基于上方刚执行完毕的工具结果继续裁定本轮 D&D 5e 2024 回合（本批仅执行了上方返回的 tool_call_id；"
                    "若处于活跃战斗且轮到单个单位行动，请将该单位本回合完整动作链与末尾 advance_turn 合并在一次 tool_calls 中提交并在 advance_turn 处停下；"
                    "若无需更多工具，则将纯简体中文最终剧情正文（严禁夹杂英文单词）填入 JSON 的 \"content\" 字符串字段，并令 \"tool_calls\": []）。"
                    "你的整条回复必须且只能是一个以 `{` 开头、以 `}` 结尾、严格符合 REQUIRED_JSON_SCHEMA 的裸 JSON 对象（`{\"content\":\"...\",\"tool_calls\":[...]}`），严禁脱离 JSON 外壳直接输出纯文本或包裹 Markdown 代码块。"
                )
            elif can_reuse_cross_turn and session_ctx is not None:
                session_id = self._active_session_id
                tools_block, next_known_schemas, next_active_tool_names = self._build_tools_delta_block(next_tools_json)
                next_chronicle = str(session_ctx.get("chronicle") or "")
                has_archive_sig = "chapter_archive_sig" in session_ctx
                next_archive_sig = str(session_ctx.get("chapter_archive_sig") or "")
                next_world = str(session_ctx.get("world_context") or "")
                next_world_map = (
                    dict(session_ctx["world_entries_map"])
                    if isinstance(session_ctx.get("world_entries_map"), dict)
                    else None
                )
                turn_tail = str(session_ctx.get("turn_tail") or "")
                committed_prev_reply = str(session_ctx.get("prev_assistant_reply") or "")
                parts: List[str] = []
                if tools_block:
                    parts.append(tools_block)
                # 跨回合热会话已完整亲历本轮链内的全部原对话与工具调用，仅在大章归档变更时才同步全量编年史（常规过渡与滚动检查点在下次新建会话时自动载入）
                if has_archive_sig:
                    if next_chronicle and next_archive_sig != self._active_chapter_archive_sig:
                        parts.append(f"UPDATED_CAMPAIGN_CHRONICLE:\n{next_chronicle}")
                elif next_chronicle and next_chronicle != self._active_last_chronicle:
                    parts.append(f"UPDATED_CAMPAIGN_CHRONICLE:\n{next_chronicle}")
                if next_world_map is not None:
                    changed_world_lines = [
                        line
                        for eid, line in next_world_map.items()
                        if self._active_known_world_lines.get(eid) != line
                    ]
                    if changed_world_lines:
                        parts.append("UPDATED_WORLD_ARCHIVE_DELTA:\n" + "\n".join(changed_world_lines))
                elif next_world and next_world != self._active_last_world_context:
                    parts.append(f"UPDATED_WORLD_ARCHIVE:\n{next_world}")
                if committed_prev_reply and (
                    self._prose_fingerprint(committed_prev_reply)
                    != self._prose_fingerprint(self._active_last_assistant_text)
                ):
                    parts.append(f"COMMITTED_PREVIOUS_TURN_FINAL_TEXT:\n{committed_prev_reply}")
                if turn_tail:
                    parts.append(f"NEW_PLAYER_TURN_AUTHORITATIVE_STATE:\n{turn_tail}")
                parts.append(
                    "NEW_PLAYER_ACTION_JSON:\n"
                    + json.dumps(transcript[1], ensure_ascii=False, separators=(",", ":"), default=str)
                )
                parts.append(
                    "请基于上方同步的最新权威状态与前序全部系统规则，开始裁定本轮玩家的新行动（活跃战斗中处理当前单个行动者时，请将其本回合完整动作链与末尾 advance_turn 在同一次 tool_calls 中一并提交并在 advance_turn 处停下；"
                    "若无需调用工具，则将纯简体中文叙事正文填入 JSON 的 \"content\" 字符串字段并令 \"tool_calls\": []，严禁夹杂任何英文单词）。"
                    "你的整条回复必须且只能是一个以 `{` 开头、以 `}` 结尾、符合 REQUIRED_JSON_SCHEMA 的裸 JSON 对象（`{\"content\":\"...\",\"tool_calls\":[...]}`），严禁直接输出裸文本或包裹 Markdown 代码块。"
                )
                effective_prompt = "\n\n".join(parts)
            else:
                if self._active_session_id:
                    if not self._close_active_conversation():
                        raise RuntimeError("Failed to close previous Antigravity ACP conversation cleanly")
                session_info = self._request(
                    "session/new",
                    {"cwd": self.directory, "mcpServers": []},
                    deadline=deadline,
                    timeout_s=timeout_s,
                    expired=expired,
                )
                session_id = str(session_info.get("sessionId") or "")
                if not session_id:
                    raise RuntimeError("Antigravity ACP did not return a sessionId")

                models_meta = session_info.get("models") or {}
                current_model_id = str(models_meta.get("currentModelId") or "")
                available_models = [
                    str(m.get("modelId") or "")
                    for m in (models_meta.get("availableModels") or [])
                    if isinstance(m, dict) and m.get("modelId")
                ]
                # 注意：保持 ACP 默认的 default 模式，绝不切入 plan 模式（plan 模式会在底层自动注入 /plan 软件开发规划提示并触发重度 PLANNER_RESPONSE 思考开销）；
                # 沙盒隔离已由临时空目录、mcpServers=[]、--sandbox 及 _receive() 的 -32601 宿主工具拦截严格保证。
                resolved_model = resolve_acp_model_id(model, effort, available_models)
                if resolved_model and resolved_model != current_model_id:
                    self._request(
                        "session/set_model",
                        {"sessionId": session_id, "modelId": resolved_model},
                        deadline=deadline,
                        timeout_s=timeout_s,
                        expired=expired,
                    )
                effective_prompt = prompt
                parsed_initial_tools = self._parse_tools_catalog(next_tools_json)
                if parsed_initial_tools is not None:
                    init_names, init_map = parsed_initial_tools
                    next_active_tool_names = init_names
                    next_known_schemas = {tname: raw_j for tname, (_, raw_j) in init_map.items()}
                else:
                    next_active_tool_names = []
                    next_known_schemas = {}

            is_cold_start = not (can_reuse_intra_turn or can_reuse_cross_turn)
            prompt_steps = build_antigravity_prompt_steps(
                effective_prompt,
                is_cold_start=is_cold_start,
                turn_envelope=turn_envelope,
            )

            requires_structured_json = bool(
                turn_envelope is not None or "REQUIRED_JSON_SCHEMA" in effective_prompt
            )
            extra_repair_steps = 0
            total_prompt_steps = len(prompt_steps)
            for step_idx, step_prompt in enumerate(prompt_steps, start=1):
                is_final_step = step_idx == total_prompt_steps
                prompt_req_id = self._alloc_id()
                self._send({
                    "id": prompt_req_id,
                    "method": "session/prompt",
                    "params": {
                        "sessionId": session_id,
                        "prompt": [{"type": "text", "text": step_prompt}],
                    },
                })

                chunks: List[str] = []
                latest_usage: Dict[str, Any] = {}
                while True:
                    value = self._receive(deadline=deadline, timeout_s=timeout_s, expired=expired)
                    if value.get("id") == prompt_req_id:
                        if "error" in value:
                            err_obj = value.get("error") or {}
                            msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                            lowered = str(msg or "").casefold()
                            if any(marker in lowered for marker in _TRANSIENT_MARKERS):
                                raise TransientModelConnectionError(f"Antigravity 模型连接暂时失败：{msg}")
                            raise RuntimeError(f"Antigravity session/prompt failed: {msg or 'turn error'}")
                        res_obj = value.get("result") if isinstance(value.get("result"), dict) else {}
                        turn_usage = (
                            res_obj.get("usage")
                            or res_obj.get("usageMetadata")
                            or res_obj.get("tokenUsage")
                            or latest_usage
                        )
                        full_text = "".join(chunks)
                        if not is_final_step:
                            record_raw_transport_usage(
                                turn_usage if isinstance(turn_usage, dict) else None,
                                prompt_text=step_prompt,
                                output_text=full_text,
                                stage="dm_context_seed",
                            )
                            break

                        # 会话内即时 JSON 外壳自愈：若模型在恢复暂停回合或收尾叙事时误输出了裸剧情文本/非合法 JSON，
                        # 趁同一热 session_id 拥有 ~99% KV Cache 立即补发 1 次轻量格式封装指令，避免整个暂停回合报错回滚。
                        if requires_structured_json and not _is_valid_structured_agy_output(full_text):
                            record_raw_transport_usage(
                                turn_usage if isinstance(turn_usage, dict) else None,
                                prompt_text=step_prompt,
                                output_text=full_text,
                                stage="dm_format_repair",
                            )
                            extra_repair_steps += 1
                            yield {"type": "agent_message_reset"}
                            repair_req_id = self._alloc_id()
                            self._send({
                                "id": repair_req_id,
                                "method": "session/prompt",
                                "params": {
                                    "sessionId": session_id,
                                    "prompt": [{"type": "text", "text": _FORMAT_REPAIR_PROMPT}],
                                },
                            })
                            repair_chunks: List[str] = []
                            repair_latest_usage: Dict[str, Any] = {}
                            while True:
                                rep_val = self._receive(deadline=deadline, timeout_s=timeout_s, expired=expired)
                                if rep_val.get("id") == repair_req_id:
                                    if "error" in rep_val:
                                        err_obj = rep_val.get("error") or {}
                                        msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                                        lowered = str(msg or "").casefold()
                                        if any(marker in lowered for marker in _TRANSIENT_MARKERS):
                                            raise TransientModelConnectionError(f"Antigravity 模型连接暂时失败：{msg}")
                                        raise RuntimeError(f"Antigravity session/prompt failed: {msg or 'repair error'}")
                                    rep_res = rep_val.get("result") if isinstance(rep_val.get("result"), dict) else {}
                                    turn_usage = (
                                        rep_res.get("usage")
                                        or rep_res.get("usageMetadata")
                                        or rep_res.get("tokenUsage")
                                        or repair_latest_usage
                                    )
                                    full_text = "".join(repair_chunks)
                                    break
                                if rep_val.get("method") != "session/update":
                                    continue
                                rep_params = rep_val.get("params") or {}
                                if rep_params.get("sessionId") != session_id:
                                    continue
                                rep_upd = rep_params.get("update") or {}
                                rep_meta_agy = (
                                    ((rep_upd.get("_meta") or {}).get("antigravity") or {})
                                    if isinstance(rep_upd.get("_meta"), dict)
                                    else {}
                                )
                                rep_u = (
                                    rep_upd.get("usage")
                                    or rep_upd.get("usageMetadata")
                                    or rep_meta_agy.get("turnUsage")
                                    or rep_params.get("usage")
                                )
                                if isinstance(rep_u, dict) and rep_u:
                                    repair_latest_usage = dict(rep_u)
                                if rep_upd.get("sessionUpdate") == "agent_message_chunk":
                                    rep_c = rep_upd.get("content") or {}
                                    if isinstance(rep_c, dict) and rep_c.get("type") == "text":
                                        rep_delta = str(rep_c.get("text") or "")
                                        if rep_delta:
                                            repair_chunks.append(rep_delta)
                                            yield {"type": "agent_message_delta", "delta": rep_delta}

                        yield {
                            "type": "item.completed",
                            "item": {"type": "agent_message", "id": "agy-msg", "text": full_text},
                        }
                        completed_event: Dict[str, Any] = {"type": "turn.completed"}
                        if isinstance(turn_usage, dict) and turn_usage:
                            completed_event["usage"] = dict(turn_usage)
                        yield completed_event
                        healthy = True
                        if len(transcript) >= 2:
                            keep_session_open = True
                            self._active_session_id = session_id
                            self._active_model_key = requested_model_key
                            self._active_tools_json = next_tools_json
                            self._active_known_tool_schemas = next_known_schemas
                            self._active_tool_names = next_active_tool_names
                            self._active_sent_non_sys = serialized_non_sys
                            self._active_sent_count = len(transcript)
                            reused_any = can_reuse_intra_turn or can_reuse_cross_turn
                            executed_steps = total_prompt_steps + extra_repair_steps
                            self._active_prompt_steps = (
                                (self._active_prompt_steps + executed_steps)
                                if reused_any
                                else executed_steps
                            )
                            if can_reuse_intra_turn:
                                self._active_turn_count = max(1, self._active_turn_count)
                                self._active_accumulated_tool_steps += 1
                            elif can_reuse_cross_turn:
                                self._active_turn_count += 1
                            else:
                                self._active_turn_count = 1
                                self._active_accumulated_tool_steps = 1 if len(transcript) > 2 else 0
                            try:
                                from model_backends import CodingAgentCLIChatModel

                                parsed_out = CodingAgentCLIChatModel._extract_json_dict_from_text(full_text)
                                if isinstance(parsed_out, dict) and not parsed_out.get("tool_calls"):
                                    self._active_last_assistant_text = str(parsed_out.get("content") or "").strip()
                            except Exception:
                                pass
                            if isinstance(session_ctx, dict) and session_ctx.get("game_id"):
                                self._active_game_id = str(session_ctx.get("game_id") or "")
                                self._active_pre_turn_history_sig = str(session_ctx.get("curr_history_sig") or "")
                                self._active_turn_user_input = str(session_ctx.get("curr_user_input") or "")
                                self._active_last_chronicle = str(session_ctx.get("chronicle") or "")
                                self._active_chapter_archive_sig = str(session_ctx.get("chapter_archive_sig") or "")
                                self._active_last_world_context = str(session_ctx.get("world_context") or "")
                                if isinstance(session_ctx.get("world_entries_map"), dict):
                                    self._active_known_world_lines = dict(session_ctx["world_entries_map"])
                            elif not can_reuse_intra_turn:
                                self._active_game_id = ""
                                self._active_pre_turn_history_sig = ""
                                self._active_turn_user_input = ""
                                self._active_last_chronicle = ""
                                self._active_chapter_archive_sig = ""
                                self._active_last_world_context = ""
                                self._active_known_world_lines = {}
                        break

                    if value.get("method") != "session/update":
                        continue
                    params = value.get("params") or {}
                    if params.get("sessionId") != session_id:
                        continue
                    update = params.get("update") or {}
                    meta_agy = ((update.get("_meta") or {}).get("antigravity") or {}) if isinstance(update.get("_meta"), dict) else {}
                    upd_usage = (
                        update.get("usage")
                        or update.get("usageMetadata")
                        or meta_agy.get("turnUsage")
                        or params.get("usage")
                    )
                    if isinstance(upd_usage, dict) and upd_usage:
                        latest_usage = dict(upd_usage)
                    if update.get("sessionUpdate") == "agent_message_chunk":
                        content = update.get("content") or {}
                        if isinstance(content, dict) and content.get("type") == "text":
                            delta_text = str(content.get("text") or "")
                            if delta_text:
                                chunks.append(delta_text)
                                if is_final_step:
                                    yield {"type": "agent_message_delta", "delta": delta_text}
        finally:
            timer.cancel()
            if session_id and not keep_session_open:
                if session_id == self._active_session_id:
                    self._reset_active_conversation_tracking()
                if not self._close_session_id(session_id):
                    healthy = False
            if healthy and self.is_alive():
                self._flush_ephemeral_sessions(force=False)
                self._schedule_idle_timer()
            else:
                self._reset_active_conversation_tracking()
                with _SESSION_POOL_LOCK:
                    bucket = _WARM_SESSIONS.get(self.pool_key)
                    if bucket and self in bucket:
                        bucket.remove(self)
                        if not bucket:
                            _WARM_SESSIONS.pop(self.pool_key, None)
                self.close()


def _stream_antigravity_oneshot(
    executable: str,
    prompt: str,
    *,
    model: str,
    effort: str,
    timeout_s: float,
    turn_envelope: Optional[Dict[str, Any]] = None,
) -> Iterator[Dict[str, Any]]:
    env = _sanitized_agy_env()
    session = _WarmAntigravitySession("__oneshot__", executable, env, timeout_s)
    try:
        yield from session.stream_turn(
            prompt, model=model, effort=effort, timeout_s=timeout_s, turn_envelope=turn_envelope
        )
    finally:
        session.close()


def stream_antigravity_events(
    executable: str,
    prompt: str,
    *,
    model: str,
    effort: str,
    timeout_s: float,
    reuse_session: bool = True,
    turn_envelope: Optional[Dict[str, Any]] = None,
) -> Iterator[Dict[str, Any]]:
    if not reuse_session:
        yield from _stream_antigravity_oneshot(
            executable, prompt, model=model, effort=effort, timeout_s=timeout_s, turn_envelope=turn_envelope
        )
        return

    env = _sanitized_agy_env()
    pool_key = executable

    for attempt in range(2):
        session: Optional[_WarmAntigravitySession] = None
        acquired = False
        reused = False
        with _SESSION_POOL_LOCK:
            bucket = _WARM_SESSIONS.setdefault(pool_key, [])
            dead_sessions = [item for item in bucket if not item.is_alive()]
            for dead in dead_sessions:
                bucket.remove(dead)
            # 1) 优先匹配正在承载当前多步回合增量上下文的会话槽
            env_transcript = (
                turn_envelope.get("transcript")
                if isinstance(turn_envelope, dict) and isinstance(turn_envelope.get("transcript"), list)
                else None
            )
            env_session_ctx = (
                turn_envelope.get("session_context")
                if isinstance(turn_envelope, dict) and isinstance(turn_envelope.get("session_context"), dict)
                else None
            )
            env_game_id = str((env_session_ctx or {}).get("game_id") or "")
            if env_transcript and len(env_transcript) > 2:
                first_non_sys = json.dumps(
                    env_transcript[1], ensure_ascii=False, separators=(",", ":"), default=str
                )
                for candidate in bucket:
                    if (
                        candidate._active_session_id
                        and candidate._active_sent_non_sys
                        and candidate._active_sent_non_sys[0] == first_non_sys
                        and candidate.lock.acquire(blocking=False)
                    ):
                        session = candidate
                        acquired = True
                        reused = True
                        break
            # 2) 其次匹配同一存档（game_id）跨回合热会话，保留已预热的云端 TPU 副本 KV Cache
            if session is None and env_game_id:
                for candidate in bucket:
                    if (
                        candidate._active_session_id
                        and candidate._active_game_id == env_game_id
                        and candidate.lock.acquire(blocking=False)
                    ):
                        session = candidate
                        acquired = True
                        reused = True
                        break
            # 3) 对于无 game_id 的后台任务（如 WorldPrep）或新存档，优先使用未绑定特定存档跨回合热会话的槽位或扩容第 2 槽位，避免驱逐前台热存档会话
            if session is None:
                for candidate in bucket:
                    if not candidate._active_game_id and candidate.lock.acquire(blocking=False):
                        session = candidate
                        acquired = True
                        reused = True
                        break
            if session is None and len(bucket) < _MAX_WARM_SESSIONS_PER_KEY:
                session = _WarmAntigravitySession(pool_key, executable, env, timeout_s)
                session.lock.acquire()
                acquired = True
                bucket.append(session)
            # 仅前台其它存档请求（env_game_id 非空）才允许轮换已绑定的空闲存档槽；无 game_id 的后台任务（如并发执行的 WorldPrep + Compaction）绝不驱逐前台热存档会话，宁可降级走临时 oneshot
            if session is None and env_game_id:
                for candidate in bucket:
                    if candidate.lock.acquire(blocking=False):
                        session = candidate
                        acquired = True
                        reused = True
                        break
        for dead in dead_sessions:
            dead.close()

        if session is None:
            yield from _stream_antigravity_oneshot(
                executable, prompt, model=model, effort=effort, timeout_s=timeout_s, turn_envelope=turn_envelope
            )
            return

        yielded_any = False
        try:
            for event in session.stream_turn(
                prompt, model=model, effort=effort, timeout_s=timeout_s, turn_envelope=turn_envelope
            ):
                yielded_any = True
                yield event
            return
        except (BrokenPipeError, OSError, RuntimeError) as exc:
            if reused and not yielded_any and attempt == 0 and not isinstance(exc, TransientModelConnectionError):
                with _SESSION_POOL_LOCK:
                    bucket = _WARM_SESSIONS.get(pool_key)
                    if bucket and session in bucket:
                        bucket.remove(session)
                        if not bucket:
                            _WARM_SESSIONS.pop(pool_key, None)
                session.close()
                continue
            raise
        finally:
            if acquired:
                session.lock.release()
