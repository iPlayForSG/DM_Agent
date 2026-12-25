"""Codex app-server 的临时、只读模型传输；仅转发公开正文的真实增量。"""

import atexit
from collections import deque
import json
import logging
import os
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time

_MCP_TRANSPORTS_CACHE: dict[str, dict[str, str]] = {}
_MCP_CACHE_LOCK = threading.Lock()
_SESSION_POOL_LOCK = threading.Lock()
_WARM_SESSIONS: dict[tuple, "_WarmCodexSession"] = {}


def _idle_timeout_seconds() -> float:
    try:
        return max(30.0, float(os.getenv("CODEX_SESSION_IDLE_TIMEOUT_S", "300")))
    except (TypeError, ValueError):
        return 300.0


def _sanitized_codex_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "LLM_PROFILES_B64"):
        env.pop(key, None)
    env["NO_COLOR"] = "1"
    return env


def clear_mcp_transports_cache() -> None:
    """清空 Codex MCP 传输配置缓存（供测试或配置变更后调用）。"""
    with _MCP_CACHE_LOCK:
        _MCP_TRANSPORTS_CACHE.clear()


def close_codex_sessions() -> None:
    """关闭所有热驻留的 Codex app-server 进程并清理临时工作目录。"""
    with _SESSION_POOL_LOCK:
        sessions = list(_WARM_SESSIONS.values())
        _WARM_SESSIONS.clear()
    for session in sessions:
        session.close()


atexit.register(close_codex_sessions)


class TransientModelConnectionError(RuntimeError):
    """服务端明确报告的临时连接失败；可重试模型请求，但不能重放游戏工具。"""


def app_server_command(executable: str, mcp_transports=None) -> list[str]:
    overrides = {
        "notify": "[]", "model_provider": '"openai"',
        "project_doc_max_bytes": "0", "web_search": '"disabled"',
        "features.hooks": "false", "features.plugins": "false", "features.apps": "false",
        "features.shell_tool": "false", "features.browser_use": "false",
        "features.computer_use": "false", "features.image_generation": "false",
        "features.memories": "false", "agents.enabled": "false",
        "features.multi_agent": "false", "features.view_image": "false", "features.code_mode": "false",
        "features.code_mode_host": "false", "features.in_app_browser": "false",
        "features.skip_host_skill_discovery": "true", "features.skill_search": "false",
        "features.unbounded_connection_retries": "false",
        "service_tier": '"default"', "otel.log_user_prompt": "false",
    }
    command = [executable, "app-server", "--stdio"]
    for key, value in overrides.items():
        command.extend(["--config", f"{key}={value}"])
    # 空表覆盖会与用户配置合并，不能清空已有 MCP；必须逐项明确禁用。
    for name, transport in (mcp_transports or {}).items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            logging.warning("Skipping invalid Codex MCP server name during isolation: %r", name)
            continue
        # 部分运行时注入的服务器只有客户端描述；覆盖整个条目，避免 enabled-only 条目缺少 transport。
        if transport == "stdio":
            definition = '{command="codex",enabled=false}'
        elif transport == "streamable_http":
            definition = '{url="http://127.0.0.1:9",enabled=false}'
        else:
            logging.warning("Skipping unknown Codex MCP transport for %s: %r", name, transport)
            continue
        command.extend(["--config", f"mcp_servers.{name}={definition}"])
    return command


def configured_mcp_transports(executable, *, directory, env, timeout_s, use_cache: bool = True):
    if use_cache:
        with _MCP_CACHE_LOCK:
            cached = _MCP_TRANSPORTS_CACHE.get(executable)
        if cached is not None:
            return dict(cached)
    try:
        result = subprocess.run([executable, "mcp", "list", "--json"], cwd=directory, env=env,
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=min(10, timeout_s), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        # 只取名称和协议类型，不复制原命令、URL、环境变量或服务器凭据。
        servers = json.loads(result.stdout) if result.returncode == 0 else None
        if not isinstance(servers, list):
            raise ValueError("invalid server list")
        transports = {server["name"]: server["transport"]["type"] for server in servers}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        logging.warning("Cannot inspect Codex MCP transports cleanly (%s); continuing without MCP overrides", exc)
        return {}
    with _MCP_CACHE_LOCK:
        _MCP_TRANSPORTS_CACHE[executable] = dict(transports)
    return transports


def _stop_process(process) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        # npm 的 .cmd 入口可能带有 Node/原生子进程；仅结束外壳会留下 stdout 和正在计费的请求。
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name != "nt":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=5)


class _WarmCodexSession:
    """复用单个隔离只读的 codex app-server 进程；每轮仍创建独立 ephemeral thread。"""

    def __init__(self, pool_key: tuple, executable: str, mcp_transports: dict[str, str], env: dict[str, str], init_timeout_s: float):
        self.pool_key = pool_key
        self.executable = executable
        self.lock = threading.Lock()
        self._closed = False
        self._next_id = 1
        self._idle_timer: threading.Timer | None = None
        self._temp_dir = tempfile.TemporaryDirectory(prefix="dm-agent-codex-daemon-")
        self.directory = self._temp_dir.name
        self.messages: queue.Queue = queue.Queue()
        self.errors: deque[str] = deque(maxlen=8)
        self.process = subprocess.Popen(
            app_server_command(executable, mcp_transports),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=self.directory,
            env=env,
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
                {"clientInfo": {"name": "dm_agent", "version": "1.0.0"}, "capabilities": {"experimentalApi": True}},
                deadline=deadline,
                timeout_s=init_timeout_s,
            )
            self._send({"method": "initialized"})
        except Exception:
            self.close()
            raise

    def _read_output(self) -> None:
        try:
            for line in self.process.stdout:
                try:
                    self.messages.put(json.loads(line))
                except ValueError:
                    self.messages.put({"transport_error": "Codex app-server returned invalid JSON"})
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
        self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _receive(self, *, deadline: float, timeout_s: float, expired: threading.Event | None = None) -> dict:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (expired is not None and expired.is_set()):
            raise RuntimeError(f"codex-cli timed out after {timeout_s}s")
        try:
            value = self.messages.get(timeout=remaining)
        except queue.Empty as exc:
            raise RuntimeError(f"codex-cli timed out after {timeout_s}s") from exc
        if value is None:
            raise RuntimeError("Codex app-server closed before completion: " + " ".join(self.errors))
        if not isinstance(value, dict) or value.get("transport_error"):
            raise RuntimeError("Codex app-server returned an invalid protocol event")
        if "method" in value and "id" in value:
            self._send({"id": value["id"], "error": {"code": -32601, "message": "Host tools are disabled for this transport"}})
            raise RuntimeError("Codex requested a host tool in transport-only mode")
        return value

    def _request(self, method: str, params: dict, *, deadline: float, timeout_s: float, expired: threading.Event | None = None, buffered=None) -> dict:
        request_id = self._alloc_id()
        self._send({"id": request_id, "method": method, "params": params})
        while True:
            value = self._receive(deadline=deadline, timeout_s=timeout_s, expired=expired)
            if value.get("id") == request_id:
                if "error" in value:
                    raise RuntimeError(f"Codex {method} failed: {value['error'].get('message', 'protocol error')}")
                return value.get("result", {})
            if buffered is not None:
                buffered.append(value)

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

        def _evict_on_idle():
            if not self.lock.acquire(blocking=False):
                return
            try:
                with _SESSION_POOL_LOCK:
                    if _WARM_SESSIONS.get(self.pool_key) is self:
                        _WARM_SESSIONS.pop(self.pool_key, None)
                self.close()
            finally:
                self.lock.release()

        timer = threading.Timer(_idle_timeout_seconds(), _evict_on_idle)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_idle_timer()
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

    def stream_turn(self, prompt: str, *, schema: dict, model: str, effort: str, timeout_s: float):
        self._cancel_idle_timer()
        deadline = time.monotonic() + timeout_s
        expired = threading.Event()

        def _on_timeout():
            expired.set()
            self.close()

        timer = threading.Timer(timeout_s, _on_timeout)
        timer.daemon = True
        timer.start()
        healthy = False
        try:
            thread = self._request(
                "thread/start",
                {
                    "cwd": self.directory,
                    "model": model or None,
                    "modelProvider": "openai",
                    "approvalPolicy": "never",
                    "sandbox": "read-only",
                    "ephemeral": True,
                    "selectedCapabilityRoots": [],
                    "environments": [],
                    "runtimeWorkspaceRoots": [self.directory],
                    "baseInstructions": "You are a JSON language-model transport. Follow the supplied application conversation. Do not use host tools, read files, or execute commands.",
                    "developerInstructions": "Return only the schema-constrained response for the application.",
                },
                deadline=deadline,
                timeout_s=timeout_s,
                expired=expired,
            )
            thread_id = thread.get("thread", {}).get("id")
            if not thread_id or thread.get("thread", {}).get("ephemeral") is not True:
                raise RuntimeError("Codex did not create an ephemeral transport session")
            pending = deque()
            result = self._request(
                "turn/start",
                {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": prompt}],
                    "model": model or None,
                    "effort": effort or None,
                    "summary": "none",
                    "outputSchema": schema,
                    "serviceTierForTurn": "default",
                    "sandboxPolicy": {"type": "readOnly"},
                },
                deadline=deadline,
                timeout_s=timeout_s,
                expired=expired,
                buffered=pending,
            )
            turn_id = result.get("turn", {}).get("id")
            latest_usage: dict = {}
            while True:
                value = pending.popleft() if pending else self._receive(deadline=deadline, timeout_s=timeout_s, expired=expired)
                method, params = value.get("method"), value.get("params", {})
                if params.get("threadId") != thread_id or (params.get("turnId") and params["turnId"] != turn_id):
                    continue
                if method == "item/agentMessage/delta":
                    yield {"type": "agent_message_delta", "delta": params.get("delta", ""), "item_id": params.get("itemId", "")}
                elif method == "item/completed" and params.get("item", {}).get("type") == "agentMessage":
                    item = params["item"]
                    yield {"type": "item.completed", "item": {"type": "agent_message", "text": item.get("text", ""), "id": item.get("id", "")}}
                elif method in {"thread/tokenUsage/updated", "turn/tokenUsage", "token_count"}:
                    tu = params.get("tokenUsage") or params.get("usage") or {}
                    if isinstance(tu, dict):
                        last_u = tu.get("last") if isinstance(tu.get("last"), dict) else tu
                        if isinstance(last_u, dict) and last_u:
                            latest_usage = dict(last_u)
                elif method == "turn/completed":
                    turn = params.get("turn", {})
                    if turn.get("status") != "completed":
                        error = turn.get("error") or {}
                        info = error.get("codexErrorInfo") if isinstance(error, dict) else None
                        if isinstance(info, dict) and "httpConnectionFailed" in info:
                            status = (info.get("httpConnectionFailed") or {}).get("httpStatusCode")
                            if status is None or status in {408, 429} or (isinstance(status, int) and 500 <= status < 600):
                                raise TransientModelConnectionError("主持模型连接暂时失败。")
                        raise RuntimeError(f"Codex turn {turn.get('status')}: {turn.get('error') or 'not completed'}")
                    turn_usage = turn.get("usage") or params.get("usage") or latest_usage
                    completed_event = {"type": "turn.completed"}
                    if isinstance(turn_usage, dict) and turn_usage:
                        completed_event["usage"] = dict(turn_usage)
                    yield completed_event
                    healthy = True
                    break
        finally:
            timer.cancel()
            if healthy and self.is_alive():
                self._schedule_idle_timer()
            else:
                with _SESSION_POOL_LOCK:
                    if _WARM_SESSIONS.get(self.pool_key) is self:
                        _WARM_SESSIONS.pop(self.pool_key, None)
                self.close()


def _stream_with_warm_session(executable: str, prompt: str, *, schema: dict, model: str, effort: str, timeout_s: float):
    env = _sanitized_codex_env()
    with tempfile.TemporaryDirectory(prefix="dm-agent-codex-probe-") as probe_dir:
        mcp_transports = configured_mcp_transports(executable, directory=probe_dir, env=env, timeout_s=timeout_s)
    pool_key = (executable, tuple(sorted(mcp_transports.items())))

    for attempt in range(2):
        session: _WarmCodexSession | None = None
        acquired = False
        reused = False
        with _SESSION_POOL_LOCK:
            existing = _WARM_SESSIONS.get(pool_key)
            if existing is not None:
                if not existing.is_alive():
                    _WARM_SESSIONS.pop(pool_key, None)
                    existing.close()
                elif existing.lock.acquire(blocking=False):
                    session = existing
                    acquired = True
                    reused = True
                else:
                    # 另一个并发调用正在使用热驻留进程；本次直接走一次性隔离进程，避免相互阻塞。
                    session = None
            if session is None and existing is None:
                session = _WarmCodexSession(pool_key, executable, mcp_transports, env, timeout_s)
                session.lock.acquire()
                acquired = True
                _WARM_SESSIONS[pool_key] = session

        if session is None:
            yield from _stream_codex_oneshot(executable, prompt, schema=schema, model=model, effort=effort, timeout_s=timeout_s)
            return

        yielded_any = False
        try:
            for event in session.stream_turn(prompt, schema=schema, model=model, effort=effort, timeout_s=timeout_s):
                yielded_any = True
                yield event
            return
        except (BrokenPipeError, OSError, RuntimeError) as exc:
            # 若复用的旧进程在空闲期间已退出且本轮尚未输出任何增量，透明重建一次。
            if reused and not yielded_any and attempt == 0 and not isinstance(exc, TransientModelConnectionError):
                with _SESSION_POOL_LOCK:
                    if _WARM_SESSIONS.get(pool_key) is session:
                        _WARM_SESSIONS.pop(pool_key, None)
                session.close()
                continue
            raise
        finally:
            if acquired:
                session.lock.release()


def _stream_codex_oneshot(executable: str, prompt: str, *, schema: dict, model: str,
                          effort: str, timeout_s: float):
    deadline = time.monotonic() + timeout_s
    with tempfile.TemporaryDirectory(prefix="dm-agent-codex-") as directory:
        env = _sanitized_codex_env()
        mcp_transports = configured_mcp_transports(executable, directory=directory, env=env, timeout_s=timeout_s)
        timeout_s = max(0.01, deadline - time.monotonic())
        process = subprocess.Popen(
            app_server_command(executable, mcp_transports), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, cwd=directory, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), start_new_session=os.name != "nt",
        )
        messages = queue.Queue()
        errors = deque(maxlen=8)
        expired = threading.Event()

        def read_output():
            try:
                for line in process.stdout:
                    try:
                        messages.put(json.loads(line))
                    except ValueError:
                        messages.put({"transport_error": "Codex app-server returned invalid JSON"})
            finally:
                messages.put(None)

        def read_errors():
            for line in process.stderr:
                errors.append(line[-400:])

        def timeout():
            expired.set()
            _stop_process(process)

        readers = [threading.Thread(target=read_output, daemon=True), threading.Thread(target=read_errors, daemon=True)]
        for reader in readers:
            reader.start()
        timer = threading.Timer(timeout_s, timeout)
        timer.daemon = True
        timer.start()

        def send(value):
            process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
            process.stdin.flush()

        def receive():
            remaining = deadline - time.monotonic()
            if remaining <= 0 or expired.is_set():
                raise RuntimeError(f"codex-cli timed out after {timeout_s}s")
            try:
                value = messages.get(timeout=remaining)
            except queue.Empty as exc:
                raise RuntimeError(f"codex-cli timed out after {timeout_s}s") from exc
            if value is None:
                raise RuntimeError("Codex app-server closed before completion: " + " ".join(errors))
            if not isinstance(value, dict) or value.get("transport_error"):
                raise RuntimeError("Codex app-server returned an invalid protocol event")
            if "method" in value and "id" in value:
                # 这是模型传输而不是另一个自主编程代理；拒绝意外的客户端工具/审批请求。
                send({"id": value["id"], "error": {"code": -32601, "message": "Host tools are disabled for this transport"}})
                raise RuntimeError("Codex requested a host tool in transport-only mode")
            return value

        def request(method, request_id, params, buffered=None):
            send({"id": request_id, "method": method, "params": params})
            while True:
                value = receive()
                if value.get("id") == request_id:
                    if "error" in value:
                        raise RuntimeError(f"Codex {method} failed: {value['error'].get('message', 'protocol error')}")
                    return value.get("result", {})
                if buffered is not None:
                    buffered.append(value)

        try:
            request("initialize", 1, {"clientInfo": {"name": "dm_agent", "version": "1.0.0"},
                                      "capabilities": {"experimentalApi": True}})
            send({"method": "initialized"})
            thread = request("thread/start", 2, {
                "cwd": directory, "model": model or None, "modelProvider": "openai",
                "approvalPolicy": "never", "sandbox": "read-only", "ephemeral": True,
                "selectedCapabilityRoots": [], "environments": [],
                "runtimeWorkspaceRoots": [directory],
                "baseInstructions": "You are a JSON language-model transport. Follow the supplied application conversation. Do not use host tools, read files, or execute commands.",
                "developerInstructions": "Return only the schema-constrained response for the application.",
            })
            thread_id = thread.get("thread", {}).get("id")
            if not thread_id or thread.get("thread", {}).get("ephemeral") is not True:
                raise RuntimeError("Codex did not create an ephemeral transport session")
            pending = deque()
            result = request("turn/start", 3, {
                "threadId": thread_id, "input": [{"type": "text", "text": prompt}],
                "model": model or None, "effort": effort or None, "summary": "none",
                "outputSchema": schema, "serviceTierForTurn": "default",
                "sandboxPolicy": {"type": "readOnly"},
            }, buffered=pending)
            turn_id = result.get("turn", {}).get("id")
            latest_usage: dict = {}
            while True:
                value = pending.popleft() if pending else receive()
                method, params = value.get("method"), value.get("params", {})
                if params.get("threadId") != thread_id or (params.get("turnId") and params["turnId"] != turn_id):
                    continue
                if method == "item/agentMessage/delta":
                    yield {"type": "agent_message_delta", "delta": params.get("delta", ""), "item_id": params.get("itemId", "")}
                elif method == "item/completed" and params.get("item", {}).get("type") == "agentMessage":
                    item = params["item"]
                    yield {"type": "item.completed", "item": {"type": "agent_message", "text": item.get("text", ""), "id": item.get("id", "")}}
                elif method in {"thread/tokenUsage/updated", "turn/tokenUsage", "token_count"}:
                    tu = params.get("tokenUsage") or params.get("usage") or {}
                    if isinstance(tu, dict):
                        last_u = tu.get("last") if isinstance(tu.get("last"), dict) else tu
                        if isinstance(last_u, dict) and last_u:
                            latest_usage = dict(last_u)
                elif method == "turn/completed":
                    turn = params.get("turn", {})
                    if turn.get("status") != "completed":
                        error = turn.get("error") or {}
                        info = error.get("codexErrorInfo") if isinstance(error, dict) else None
                        if isinstance(info, dict) and "httpConnectionFailed" in info:
                            status = (info.get("httpConnectionFailed") or {}).get("httpStatusCode")
                            if status is None or status in {408, 429} or (isinstance(status, int) and 500 <= status < 600):
                                raise TransientModelConnectionError("主持模型连接暂时失败。")
                        raise RuntimeError(f"Codex turn {turn.get('status')}: {turn.get('error') or 'not completed'}")
                    turn_usage = turn.get("usage") or params.get("usage") or latest_usage
                    completed_event = {"type": "turn.completed"}
                    if isinstance(turn_usage, dict) and turn_usage:
                        completed_event["usage"] = dict(turn_usage)
                    yield completed_event
                    break
                # reasoning/* 等内部事件不属于公开剧情正文，不进入应用 UI 或持久化记录。
        finally:
            timer.cancel()
            _stop_process(process)
            for reader in readers:
                reader.join(timeout=2)
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe is not None:
                    pipe.close()


def stream_codex_events(executable: str, prompt: str, *, schema: dict, model: str,
                        effort: str, timeout_s: float, reuse_session: bool = False):
    if reuse_session:
        yield from _stream_with_warm_session(
            executable, prompt, schema=schema, model=model, effort=effort, timeout_s=timeout_s
        )
        return
    yield from _stream_codex_oneshot(
        executable, prompt, schema=schema, model=model, effort=effort, timeout_s=timeout_s
    )
