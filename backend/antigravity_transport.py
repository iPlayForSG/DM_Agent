"""Antigravity CLI (`agy acp`) 热驻留只读模型传输层（基于 Paseo 同款 ACP stdio 协议）。"""

from __future__ import annotations

import atexit
from collections import deque
import json
import logging
import os
import queue
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, Iterator, List, Optional

from codex_transport import TransientModelConnectionError, _stop_process

logger = logging.getLogger(__name__)

_SESSION_POOL_LOCK = threading.Lock()
_WARM_SESSIONS: dict[str, List["_WarmAntigravitySession"]] = {}
_MAX_WARM_SESSIONS_PER_KEY = 2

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
        return max(30.0, float(os.getenv("AGY_SESSION_IDLE_TIMEOUT_S", "300")))
    except (TypeError, ValueError):
        return 300.0


def _sanitized_agy_env() -> dict[str, str]:
    env = dict(os.environ)
    # 移除应用侧直连 API 凭据，确保 agy acp 严格使用用户本机 Google AI Plan 登录态。
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "LLM_PROFILES_B64"):
        env.pop(key, None)
    env["NO_COLOR"] = "1"
    return env


def acp_server_command(executable: str) -> list[str]:
    return [
        executable,
        "acp",
        "--include-default-customizations=false",
        "--sandbox",
    ]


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


def _cleanup_conversations_async(executable: str, session_ids: List[str], env: dict[str, str]) -> None:
    ids = [sid for sid in session_ids if sid]
    if not ids:
        return

    def _run_clean() -> None:
        try:
            subprocess.run(
                [executable, "conversations", "clean", "-y", *ids],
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
        self._active_sent_non_sys: List[str] = []
        self._active_sent_count: int = 0
        self._active_prompt_steps: int = 0
        self._temp_dir = tempfile.TemporaryDirectory(prefix="dm-agent-agy-daemon-")
        self.directory = self._temp_dir.name
        self.messages: queue.Queue = queue.Queue()
        self.errors: deque[str] = deque(maxlen=8)
        self.process = subprocess.Popen(
            acp_server_command(executable),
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
        _cleanup_conversations_async(self.executable, batch, self.env)

    def _reset_active_conversation_tracking(self) -> None:
        self._active_session_id = ""
        self._active_model_key = ("", "")
        self._active_tools_json = ""
        self._active_sent_non_sys = []
        self._active_sent_count = 0
        self._active_prompt_steps = 0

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
        if isinstance(turn_envelope, dict) and isinstance(turn_envelope.get("transcript"), list):
            transcript = list(turn_envelope["transcript"])
            next_tools_json = str(turn_envelope.get("tools_json") or "")
            if len(transcript) >= 2:
                serialized_non_sys = [
                    json.dumps(item, ensure_ascii=False, separators=(",", ":"), default=str)
                    for item in transcript[1:]
                ]

        can_reuse_open_session = (
            bool(self._active_session_id)
            and self._active_prompt_steps < 16
            and requested_model_key == self._active_model_key
            and len(transcript) > self._active_sent_count >= 2
            and len(serialized_non_sys) > len(self._active_sent_non_sys) >= 1
            and serialized_non_sys[: len(self._active_sent_non_sys)] == self._active_sent_non_sys
        )

        try:
            if can_reuse_open_session:
                session_id = self._active_session_id
                delta_entries = transcript[self._active_sent_count :]
                tools_changed = bool(next_tools_json and next_tools_json != self._active_tools_json)
                effective_prompt = (
                    (f"UPDATED_AVAILABLE_TOOLS_JSON:\n{next_tools_json}\n\n" if tools_changed else "")
                    + "INCREMENTAL_CONVERSATION_APPEND_JSON:\n"
                    + json.dumps(delta_entries, ensure_ascii=False, separators=(",", ":"), default=str)
                    + "\n\nContinue adjudicating this D&D 5e 2024 turn from the newly appended tool call(s) and tool result(s) above. "
                    "Obey all prior system rules and return raw JSON only matching REQUIRED_JSON_SCHEMA without markdown fences."
                )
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

            prompt_req_id = self._alloc_id()
            self._send({
                "id": prompt_req_id,
                "method": "session/prompt",
                "params": {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": effective_prompt}],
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
                        self._active_sent_non_sys = serialized_non_sys
                        self._active_sent_count = len(transcript)
                        self._active_prompt_steps = (
                            (self._active_prompt_steps + 1) if can_reuse_open_session else 1
                        )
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
            # 优先匹配正在承载当前多步回合增量上下文的会话槽，确保 90%+ 同会话 KV Cache 命中
            if isinstance(turn_envelope, dict) and isinstance(turn_envelope.get("transcript"), list) and len(turn_envelope["transcript"]) > 2:
                first_non_sys = json.dumps(
                    turn_envelope["transcript"][1], ensure_ascii=False, separators=(",", ":"), default=str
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
            if session is None:
                for candidate in bucket:
                    if candidate.lock.acquire(blocking=False):
                        session = candidate
                        acquired = True
                        reused = True
                        break
            if session is None and len(bucket) < _MAX_WARM_SESSIONS_PER_KEY:
                session = _WarmAntigravitySession(pool_key, executable, env, timeout_s)
                session.lock.acquire()
                acquired = True
                bucket.append(session)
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
