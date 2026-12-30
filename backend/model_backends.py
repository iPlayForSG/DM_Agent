"""Model transport adapters used by the LangGraph workflow."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from turn_stream import remaining_turn_seconds
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

_had_transformers = "transformers" in sys.modules
if not _had_transformers:
    # Prevent langchain_core's unused GPT2TokenizerFast fallback probe from loading ~850MB transformers+torch.
    sys.modules["transformers"] = None  # type: ignore[assignment]
try:
    import langchain_core.language_models.base  # noqa: F401
finally:
    if not _had_transformers and sys.modules.get("transformers") is None:
        sys.modules.pop("transformers", None)

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, message_chunk_to_message
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field


OPENAI_COMPATIBLE_PROVIDER = "openai-compatible"
INVALID_TOOL_ARGS_KEY = "__args_json_error__"
ANTIGRAVITY_CLI_PROVIDER = "antigravity-cli"
CLAUDE_CODE_PROVIDER = "claude-code"
CODEX_CLI_PROVIDER = "codex-cli"
GEMINI_CLI_PROVIDER = "gemini-cli"
OPENCODE_CLI_PROVIDER = "opencode-cli"
DEFAULT_MODEL_PROVIDER = CODEX_CLI_PROVIDER
DEFAULT_CODEX_MODEL = "gpt-5.6-terra"
DEFAULT_CODEX_REASONING_EFFORT = "high"
CODEX_REASONING_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
DEFAULT_ANTIGRAVITY_MODEL = "gemini-4-neon"
DEFAULT_ANTIGRAVITY_REASONING_EFFORT = "high"
ANTIGRAVITY_REASONING_EFFORTS = ("low", "medium", "high", "xhigh")
REASONING_EFFORT_PROVIDERS = (CODEX_CLI_PROVIDER, ANTIGRAVITY_CLI_PROVIDER)
SUPPORTED_MODEL_PROVIDERS = (
    OPENAI_COMPATIBLE_PROVIDER,
    CODEX_CLI_PROVIDER,
    ANTIGRAVITY_CLI_PROVIDER,
    CLAUDE_CODE_PROVIDER,
    GEMINI_CLI_PROVIDER,
    OPENCODE_CLI_PROVIDER,
)

CLI_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "content": {"type": "string"},
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "args_json": {"type": "string"},
                },
                "required": ["id", "name", "args_json"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["content", "tool_calls"],
    "additionalProperties": False,
}


def default_cli_command(provider: str) -> str:
    if provider == ANTIGRAVITY_CLI_PROVIDER:
        return "agy"
    if provider == CLAUDE_CODE_PROVIDER:
        return "claude"
    if provider == CODEX_CLI_PROVIDER:
        return "codex"
    if provider == GEMINI_CLI_PROVIDER:
        return "gemini"
    if provider == OPENCODE_CLI_PROVIDER:
        return "opencode"
    return ""


def default_model_name(provider: str) -> str:
    if provider == CODEX_CLI_PROVIDER:
        return DEFAULT_CODEX_MODEL
    if provider == ANTIGRAVITY_CLI_PROVIDER:
        return DEFAULT_ANTIGRAVITY_MODEL
    if provider == OPENAI_COMPATIBLE_PROVIDER:
        return "gpt-5.1"
    return ""


def default_reasoning_effort(provider: str) -> str:
    if provider == CODEX_CLI_PROVIDER:
        return DEFAULT_CODEX_REASONING_EFFORT
    if provider == ANTIGRAVITY_CLI_PROVIDER:
        return DEFAULT_ANTIGRAVITY_REASONING_EFFORT
    return ""


def resolve_cli_command(provider: str, configured: str = "") -> str:
    command = str(configured or default_cli_command(provider)).strip()
    if not command:
        return ""
    expanded = os.path.expanduser(command)
    if os.path.dirname(expanded):
        path = os.path.abspath(expanded)
        return path if os.path.isfile(path) else ""
    found = shutil.which(expanded)
    if found:
        return found
    if provider == ANTIGRAVITY_CLI_PROVIDER and expanded.lower() in {"agy", "agy.exe"}:
        candidates = []
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if local_app_data:
            candidates.append(os.path.join(local_app_data, "agy", "bin", "agy.exe"))
        candidates.append(os.path.expanduser("~/.local/bin/agy"))
        for candidate in candidates:
            if candidate and os.path.isfile(candidate):
                return candidate
    return ""


def probe_cli(provider: str, configured: str = "", timeout_s: float = 10.0) -> Dict[str, Any]:
    executable = resolve_cli_command(provider, configured)
    if not executable:
        return {
            "ready": False,
            "reason": "cli_not_found",
            "detail": f"Could not find {configured or default_cli_command(provider)} on PATH.",
            "command": configured or default_cli_command(provider),
        }
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except Exception as exc:
        return {
            "ready": False,
            "reason": "cli_probe_failed",
            "detail": str(exc),
            "command": executable,
        }
    detail = (completed.stdout or completed.stderr or "").strip()[:240]
    return {
        "ready": completed.returncode == 0,
        "reason": "ok" if completed.returncode == 0 else "cli_probe_failed",
        "detail": detail,
        "command": executable,
        "probe_scope": "installation",
        "auth_verified": False,
    }


def compact_openai_tool_schema(tool_def: Dict[str, Any]) -> Dict[str, Any]:
    """在不损失任何参数名、类型、约束或业务说明的前提下，剔除 Pydantic 生成的冗余 title / 空 default / nullable anyOf 噪音，大幅降低每步输入 Token 并提升注意力信噪比。"""

    def _clean_schema_node(node: Any) -> Any:
        if isinstance(node, list):
            return [_clean_schema_node(item) for item in node]
        if not isinstance(node, dict):
            return node

        # 折叠 Optional[T] 产生的 {"anyOf": [{"type": ...}, {"type": "null"}]}
        any_of = node.get("anyOf")
        if isinstance(any_of, list) and len(any_of) == 2:
            non_null = [item for item in any_of if not (isinstance(item, dict) and item.get("type") == "null")]
            null_items = [item for item in any_of if isinstance(item, dict) and item.get("type") == "null"]
            if len(non_null) == 1 and len(null_items) == 1 and isinstance(non_null[0], dict):
                merged = dict(non_null[0])
                for k, v in node.items():
                    if k != "anyOf" and k not in merged:
                        merged[k] = v
                node = merged

        cleaned: Dict[str, Any] = {}
        for key, value in node.items():
            # JSON Schema 元数据中的 title / additionalProperties / 字符串长度正则噪声可安全剥离（服务端仍用完整 Pydantic Schema 二次校验）
            if key == "title" and isinstance(value, str):
                continue
            if key in ("additionalProperties", "minLength", "maxLength", "maxItems", "pattern"):
                continue
            if key == "default" and (value in ("", None, False, 0, "normal", [], {})):
                continue
            if key in ("properties", "$defs") and isinstance(value, dict):
                cleaned[key] = {
                    prop_name: _clean_schema_node(prop_schema)
                    for prop_name, prop_schema in value.items()
                }
            else:
                cleaned[key] = _clean_schema_node(value)
        return cleaned

    if not isinstance(tool_def, dict):
        return tool_def
    fn = tool_def.get("function")
    if not isinstance(fn, dict):
        return _clean_schema_node(tool_def)
    compact_fn = dict(fn)
    if isinstance(compact_fn.get("parameters"), dict):
        compact_fn["parameters"] = _clean_schema_node(compact_fn["parameters"])
    return {**tool_def, "function": compact_fn}


class CodingAgentCLIChatModel(BaseChatModel):
    """Expose a coding-agent CLI as a constrained LangChain chat transport."""

    provider: str
    command: str = ""
    model_name: str = ""
    reasoning_effort: str = ""
    timeout_s: int = Field(default=300, ge=10, le=1800)
    reuse_codex_session: bool = True

    @property
    def _llm_type(self) -> str:
        return self.provider

    @property
    def _identifying_params(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "command": self.command,
            "model_name": self.model_name,
            "reasoning_effort": self.reasoning_effort,
        }

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: Optional[Any] = None,
        **kwargs: Any,
    ):
        normalized = [compact_openai_tool_schema(convert_to_openai_tool(tool)) for tool in tools]
        return self.bind(tools=normalized, tool_choice=tool_choice, **kwargs)

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[Any] = None,
        **kwargs: Any,
    ) -> ChatResult:
        del run_manager
        if self.provider in {CODEX_CLI_PROVIDER, ANTIGRAVITY_CLI_PROVIDER}:
            aggregate = None
            stream_iter = (
                self._stream_codex(messages, stop=stop, **kwargs)
                if self.provider == CODEX_CLI_PROVIDER
                else self._stream_antigravity(messages, stop=stop, **kwargs)
            )
            for generation in stream_iter:
                chunk = generation.message
                aggregate = chunk if aggregate is None else aggregate + chunk
            if aggregate is None:
                raise RuntimeError(f"{self.provider} stream returned no message")
            return ChatResult(
                generations=[ChatGeneration(message=message_chunk_to_message(aggregate))]
            )

        executable = resolve_cli_command(self.provider, self.command)
        if not executable:
            requested = self.command or default_cli_command(self.provider)
            raise RuntimeError(f"Coding-agent CLI was not found: {requested}")

        tools = list(kwargs.get("tools") or [])
        prompt = self._build_prompt(messages, tools, kwargs.get("tool_choice"))
        cli_env = dict(os.environ)
        for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "LLM_PROFILES_B64"):
            cli_env.pop(key, None)
        cli_env["NO_COLOR"] = "1"
        with tempfile.TemporaryDirectory(prefix="dm-agent-cli-") as temp_dir:
            command = self._build_command(executable, Path(temp_dir))
            completed = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=temp_dir,
                timeout=remaining_turn_seconds(self.timeout_s),
                check=False,
                env=cli_env,
            )
        if completed.returncode != 0:
            detail = self._safe_error_detail(completed.stderr or completed.stdout or "unknown CLI error")
            raise RuntimeError(f"{self.provider} exited with code {completed.returncode}: {detail}")

        payload = self._parse_output(completed.stdout)
        message = self._message_from_payload(payload)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[Any] = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del run_manager
        if self.provider == CODEX_CLI_PROVIDER:
            yield from self._stream_codex(messages, stop=stop, **kwargs)
            return
        if self.provider == ANTIGRAVITY_CLI_PROVIDER:
            yield from self._stream_antigravity(messages, stop=stop, **kwargs)
            return

        # Claude Code 目前只有完整结构化响应；仍返回合法 chunk，让上层统一聚合消息。
        result = self._generate(messages, stop=stop, **kwargs)
        message = result.generations[0].message
        yield ChatGenerationChunk(message=self._message_to_chunk(message))

    def _stream_codex(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop
        executable = resolve_cli_command(self.provider, self.command)
        if not executable:
            requested = self.command or default_cli_command(self.provider)
            raise RuntimeError(f"Coding-agent CLI was not found: {requested}")

        tools = list(kwargs.get("tools") or [])
        prompt = self._build_prompt(messages, tools, kwargs.get("tool_choice"))
        final_agent_text = ""
        streamed_structured_text = ""
        streamed_content = ""
        turn_completed = False
        turn_usage: Dict[str, Any] = {}
        fatal_error = ""

        for event in self._iter_codex_json_events(executable, prompt):
            event_type = str(event.get("type") or "")
            if event_type == "error":
                fatal_error = str(event.get("message") or "codex-cli event stream failed")
                continue
            if event_type == "turn.failed":
                error = event.get("error") or {}
                detail = error.get("message") if isinstance(error, dict) else error
                raise RuntimeError(f"codex-cli turn failed: {self._safe_error_detail(str(detail or 'unknown error'))}")
            if event_type == "turn.completed":
                turn_completed = True
                if isinstance(event.get("usage"), dict):
                    turn_usage = dict(event["usage"])
                continue
            if event_type in {"agent_message_delta", "item.agent_message.delta"}:
                delta_payload = event.get("delta") or ""
                if isinstance(delta_payload, dict):
                    delta_payload = delta_payload.get("text") or delta_payload.get("content") or ""
                streamed_structured_text += str(delta_payload)
                content_prefix = self._extract_partial_content(streamed_structured_text)
                if content_prefix:
                    if not content_prefix.startswith(streamed_content):
                        raise RuntimeError("codex-cli changed an already streamed content prefix")
                    delta = content_prefix[len(streamed_content):]
                    if delta:
                        streamed_content = content_prefix
                        yield ChatGenerationChunk(message=AIMessageChunk(content=delta))
                continue

            item = event.get("item") or {}
            if not isinstance(item, dict) or item.get("type") != "agent_message":
                continue
            text = str(item.get("text") or "")
            if event_type == "item.updated":
                streamed_structured_text = text
                content_prefix = self._extract_partial_content(text)
                if content_prefix:
                    if not content_prefix.startswith(streamed_content):
                        raise RuntimeError("codex-cli changed an already streamed content prefix")
                    delta = content_prefix[len(streamed_content):]
                    if delta:
                        streamed_content = content_prefix
                        yield ChatGenerationChunk(message=AIMessageChunk(content=delta))
            elif event_type == "item.completed":
                final_agent_text = text

        if fatal_error:
            raise RuntimeError(f"codex-cli event stream failed: {self._safe_error_detail(fatal_error)}")
        if not turn_completed:
            raise RuntimeError("codex-cli JSONL stream ended before turn.completed")
        if not final_agent_text:
            raise RuntimeError("codex-cli JSONL stream contained no completed agent message")

        payload = self._parse_output(final_agent_text)
        final_content = str(payload.get("content") or "")
        if not final_content.startswith(streamed_content):
            raise RuntimeError("codex-cli final content did not preserve the streamed prefix")
        remaining_content = final_content[len(streamed_content):]
        if remaining_content:
            yield ChatGenerationChunk(message=AIMessageChunk(content=remaining_content))

        tool_call_chunks = self._tool_call_chunks(payload)
        usage_kwargs = self._usage_kwargs_from_raw(turn_usage)
        if tool_call_chunks or not final_content or usage_kwargs:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="", tool_call_chunks=tool_call_chunks, **usage_kwargs)
            )

    def _stream_antigravity(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop
        executable = resolve_cli_command(self.provider, self.command)
        if not executable:
            requested = self.command or default_cli_command(self.provider)
            raise RuntimeError(f"Coding-agent CLI was not found: {requested}")

        tools = list(kwargs.get("tools") or [])
        tool_choice = kwargs.get("tool_choice")
        turn_envelope = self._build_turn_envelope(
            messages,
            tools,
            tool_choice,
            session_context=kwargs.get("session_context"),
        )
        turn_envelope["lazy_cold_start_prompt"] = lambda: self._build_prompt(messages, tools, tool_choice)
        prompt = ""
        final_agent_text = ""
        streamed_structured_text = ""
        streamed_content = ""
        turn_completed = False
        turn_usage: Dict[str, Any] = {}
        fatal_error = ""

        for event in self._iter_antigravity_json_events(executable, prompt, turn_envelope=turn_envelope):
            event_type = str(event.get("type") or "")
            if event_type == "error":
                fatal_error = str(event.get("message") or "antigravity-cli event stream failed")
                continue
            if event_type == "turn.completed":
                turn_completed = True
                if isinstance(event.get("usage"), dict):
                    turn_usage = dict(event["usage"])
                continue
            if event_type == "agent_message_reset":
                streamed_structured_text = ""
                continue
            if event_type == "agent_message_delta":
                delta_payload = str(event.get("delta") or "")
                streamed_structured_text += delta_payload
                content_prefix = self._extract_partial_content(streamed_structured_text)
                if content_prefix and content_prefix.startswith(streamed_content):
                    delta = content_prefix[len(streamed_content):]
                    if delta:
                        streamed_content = content_prefix
                        yield ChatGenerationChunk(message=AIMessageChunk(content=delta))
                continue
            item = event.get("item") or {}
            if isinstance(item, dict) and item.get("type") == "agent_message" and event_type == "item.completed":
                final_agent_text = str(item.get("text") or "")

        if fatal_error:
            raise RuntimeError(f"antigravity-cli event stream failed: {self._safe_error_detail(fatal_error)}")
        if not turn_completed:
            raise RuntimeError("antigravity-cli ACP stream ended before turn.completed")
        if not final_agent_text:
            raise RuntimeError("antigravity-cli ACP stream contained no completed agent message")

        payload = self._parse_output(final_agent_text)
        final_content = str(payload.get("content") or "")
        if final_content.startswith(streamed_content):
            remaining_content = final_content[len(streamed_content):]
        else:
            remaining_content = final_content if not streamed_content else ""
        if remaining_content:
            yield ChatGenerationChunk(message=AIMessageChunk(content=remaining_content))

        tool_call_chunks = self._tool_call_chunks(payload)
        usage_kwargs = self._usage_kwargs_from_raw(turn_usage)
        if tool_call_chunks or not final_content or usage_kwargs:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="", tool_call_chunks=tool_call_chunks, **usage_kwargs)
            )

    def _iter_antigravity_json_events(
        self,
        executable: str,
        prompt: str,
        *,
        turn_envelope: Optional[Dict[str, Any]] = None,
    ) -> Iterator[Dict[str, Any]]:
        from antigravity_transport import stream_antigravity_events
        from codex_transport import TransientModelConnectionError

        reuse = (
            self.reuse_codex_session
            and os.getenv("AGY_ACP_REUSE", "1").strip().lower() not in {"0", "false", "no"}
        )
        try:
            yield from stream_antigravity_events(
                executable,
                prompt,
                model=self.model_name,
                effort=self.reasoning_effort,
                timeout_s=remaining_turn_seconds(self.timeout_s),
                reuse_session=reuse,
                turn_envelope=turn_envelope,
            )
        except TransientModelConnectionError:
            raise
        except RuntimeError as exc:
            raise RuntimeError(self._safe_error_detail(str(exc))) from exc

    def _iter_codex_json_events(self, executable: str, prompt: str) -> Iterator[Dict[str, Any]]:
        from codex_transport import stream_codex_events, TransientModelConnectionError
        reuse = (
            self.reuse_codex_session
            and os.getenv("CODEX_APP_SERVER_REUSE", "1").strip().lower() not in {"0", "false", "no"}
        )
        try:
            yield from stream_codex_events(
                executable,
                prompt,
                schema=CLI_RESPONSE_SCHEMA,
                model=self.model_name,
                effort=self.reasoning_effort,
                timeout_s=remaining_turn_seconds(self.timeout_s),
                reuse_session=reuse,
            )
        except TransientModelConnectionError:
            raise
        except RuntimeError as exc:
            raise RuntimeError(self._safe_error_detail(str(exc))) from exc


    @staticmethod
    def _usage_kwargs_from_raw(raw_usage: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(raw_usage, dict) or not raw_usage:
            return {}
        from token_usage import normalize_single_call_usage

        normalized = normalize_single_call_usage(raw_usage=raw_usage)
        kwargs: Dict[str, Any] = {"response_metadata": {"raw_usage": dict(raw_usage)}}
        if normalized is not None:
            kwargs["usage_metadata"] = {
                "input_tokens": normalized.input_tokens,
                "output_tokens": normalized.output_tokens,
                "total_tokens": normalized.total_tokens,
                "input_token_details": {"cache_read": normalized.cached_input_tokens},
                "output_token_details": {"reasoning": normalized.reasoning_tokens},
            }
        return kwargs

    @classmethod
    def _message_from_payload(cls, payload: Dict[str, Any]) -> AIMessage:
        raw_usage = payload.get("__raw_usage__") if isinstance(payload.get("__raw_usage__"), dict) else None
        return AIMessage(
            content=str(payload.get("content") or ""),
            tool_calls=cls._tool_calls(payload),
            **cls._usage_kwargs_from_raw(raw_usage),
        )

    @classmethod
    def _message_to_chunk(cls, message: BaseMessage) -> AIMessageChunk:
        payload = {
            "tool_calls": list(getattr(message, "tool_calls", None) or []),
        }
        extra_kwargs: Dict[str, Any] = {}
        resp_meta = getattr(message, "response_metadata", None)
        usage_meta = getattr(message, "usage_metadata", None)
        if isinstance(resp_meta, dict) and resp_meta:
            extra_kwargs["response_metadata"] = dict(resp_meta)
        if isinstance(usage_meta, dict) and usage_meta:
            extra_kwargs["usage_metadata"] = dict(usage_meta)
        return AIMessageChunk(
            content=str(getattr(message, "content", "") or ""),
            tool_call_chunks=cls._tool_call_chunks(payload),
            **extra_kwargs,
        )

    @staticmethod
    def _tool_calls(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        tool_calls = []
        for index, item in enumerate(payload.get("tool_calls") or []):
            if not isinstance(item, dict) or not str(item.get("name") or "").strip():
                continue
            raw_args = item.get("args_json", item.get("args", {}))
            if isinstance(raw_args, str):
                stripped = raw_args.strip()
                if not stripped:
                    parsed_args: Dict[str, Any] = {}
                else:
                    try:
                        loaded = json.loads(stripped)
                    except json.JSONDecodeError as exc:
                        parsed_args = {
                            INVALID_TOOL_ARGS_KEY: f"args_json 不是合法 JSON（{exc.msg}，位置 {exc.pos}），请修正引号转义后重新调用。"
                        }
                    else:
                        if isinstance(loaded, dict):
                            parsed_args = loaded
                        else:
                            parsed_args = {
                                INVALID_TOOL_ARGS_KEY: f"args_json 必须反序列化为 JSON 对象，实际得到 {type(loaded).__name__}。"
                            }
            elif isinstance(raw_args, dict):
                parsed_args = dict(raw_args)
            elif raw_args is None:
                parsed_args = {}
            else:
                parsed_args = {
                    INVALID_TOOL_ARGS_KEY: f"工具参数必须是 JSON 对象，实际得到 {type(raw_args).__name__}。"
                }
            tool_calls.append(
                {
                    "id": str(item.get("id") or f"cli-call-{index + 1}"),
                    "name": str(item["name"]),
                    "args": parsed_args,
                }
            )
        return tool_calls

    @classmethod
    def _tool_call_chunks(cls, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [
            {
                "id": item["id"],
                "name": item["name"],
                "args": json.dumps(item["args"], ensure_ascii=False, separators=(",", ":")),
                "index": index,
            }
            for index, item in enumerate(cls._tool_calls(payload))
        ]

    @staticmethod
    def _extract_partial_content(raw_json: str) -> str:
        """Decode the complete prefix of the latest top-level structured `content` JSON string."""

        raw_str = str(raw_json or "")
        matches = list(re.finditer(r'\{\s*"content"\s*:\s*"', raw_str)) or list(
            re.finditer(r'"content"\s*:\s*"', raw_str)
        )
        if not matches:
            return ""
        match = matches[-1]
        source = raw_str[match.end() :]
        decoded: List[str] = []
        index = 0
        escapes = {"\"": "\"", "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
        while index < len(source):
            char = source[index]
            if char == '"':
                break
            if char != "\\":
                decoded.append(char)
                index += 1
                continue
            if index + 1 >= len(source):
                break
            escape = source[index + 1]
            if escape == "u":
                digits = source[index + 2:index + 6]
                if len(digits) < 4 or not re.fullmatch(r"[0-9A-Fa-f]{4}", digits):
                    break
                codepoint = int(digits, 16)
                if 0xD800 <= codepoint <= 0xDBFF:
                    low_prefix = source[index + 6:index + 8]
                    low_digits = source[index + 8:index + 12]
                    if low_prefix != "\\u" or not re.fullmatch(r"[0-9A-Fa-f]{4}", low_digits):
                        break
                    low = int(low_digits, 16)
                    if not 0xDC00 <= low <= 0xDFFF:
                        break
                    decoded.append(chr(0x10000 + ((codepoint - 0xD800) << 10) + (low - 0xDC00)))
                    index += 12
                    continue
                decoded.append(chr(codepoint))
                index += 6
                continue
            if escape not in escapes:
                break
            decoded.append(escapes[escape])
            index += 2
        return "".join(decoded)

    def _build_command(self, executable: str, temp_dir: Path) -> List[str]:
        if self.provider == CLAUDE_CODE_PROVIDER:
            command = [
                executable,
                "-p",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(CLI_RESPONSE_SCHEMA, separators=(",", ":")),
                "--tools",
                "",
                "--no-session-persistence",
            ]
            if self.model_name:
                command.extend(["--model", self.model_name])
            return command
        if self.provider == GEMINI_CLI_PROVIDER:
            command = [
                executable,
                "-p",
                "Follow stdin instructions and return strictly one JSON object matching the required schema.",
                "--output-format",
                "json",
                "--approval-mode",
                "plan",
            ]
            if self.model_name:
                command.extend(["--model", self.model_name])
            return command
        if self.provider == OPENCODE_CLI_PROVIDER:
            command = [
                executable,
                "run",
                "--pure",
                "--format",
                "json",
                "--dir",
                str(temp_dir),
            ]
            if self.model_name:
                command.extend(["--model", self.model_name])
            if self.reasoning_effort:
                command.extend(["--variant", self.reasoning_effort])
            command.append("Follow stdin instructions and return strictly one JSON object matching the required schema.")
            return command
        raise ValueError(f"Unsupported coding-agent CLI provider: {self.provider}")

    @staticmethod
    def _unescape_loose_json_string(raw_inner: str) -> str:
        """在保留内部未转义字面双引号的前提下，安全还原合法 JSON 转义序列（\\n、\\\"、\\\\、\\uXXXX 等）。"""
        out: List[str] = []
        idx = 0
        length = len(raw_inner)
        simple_escapes = {
            '"': '"',
            "\\": "\\",
            "/": "/",
            "b": "\b",
            "f": "\f",
            "n": "\n",
            "r": "\r",
            "t": "\t",
        }
        while idx < length:
            ch = raw_inner[idx]
            if ch != "\\" or idx + 1 >= length:
                out.append(ch)
                idx += 1
                continue
            nxt = raw_inner[idx + 1]
            if nxt in simple_escapes:
                out.append(simple_escapes[nxt])
                idx += 2
                continue
            if nxt == "u" and idx + 6 <= length:
                hex_digits = raw_inner[idx + 2 : idx + 6]
                if re.fullmatch(r"[0-9A-Fa-f]{4}", hex_digits):
                    code = int(hex_digits, 16)
                    if 0xD800 <= code <= 0xDBFF and idx + 12 <= length and raw_inner[idx + 6 : idx + 8] == "\\u":
                        low_hex = raw_inner[idx + 8 : idx + 12]
                        if re.fullmatch(r"[0-9A-Fa-f]{4}", low_hex):
                            low = int(low_hex, 16)
                            if 0xDC00 <= low <= 0xDFFF:
                                out.append(chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)))
                                idx += 12
                                continue
                    out.append(chr(code))
                    idx += 6
                    continue
            out.append(nxt)
            idx += 2
        return "".join(out)

    @classmethod
    def _extract_json_dict_from_text(cls, text: str) -> Dict[str, Any]:
        raw = str(text or "").strip()
        if not raw:
            raise ValueError("empty JSON payload")
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.IGNORECASE | re.DOTALL)
        if fenced:
            candidate = fenced.group(1).strip()
        else:
            start = raw.find("{")
            end = raw.rfind("}")
            candidate = raw[start : end + 1] if (start >= 0 and end > start) else raw
        try:
            parsed = json.loads(candidate, strict=False)
        except json.JSONDecodeError:
            # 1) 优先用 raw_decode 扫描所有独立顶层 JSON 对象：
            #    当模型偶发 `<thought>` 边界滑脱（如输出 `{JSON_1}Schema valid. Wait...{JSON_2}` 或末尾附带自检尾巴）时，
            #    精准提取最后一个完整合法的协议 JSON 对象，严禁将中间的自检碎碎念或私密工具入参吞入 content。
            decoder = json.JSONDecoder(strict=False)
            valid_schema_dicts: List[Dict[str, Any]] = []
            valid_partial_dicts: List[Dict[str, Any]] = []
            scan_pos = 0
            raw_len = len(raw)
            while scan_pos < raw_len:
                brace_idx = raw.find("{", scan_pos)
                if brace_idx < 0:
                    break
                try:
                    obj, end_idx = decoder.raw_decode(raw, brace_idx)
                except json.JSONDecodeError:
                    scan_pos = brace_idx + 1
                    continue
                if isinstance(obj, dict):
                    if "content" in obj and "tool_calls" in obj and isinstance(obj.get("tool_calls"), list):
                        valid_schema_dicts.append(obj)
                        scan_pos = max(brace_idx + 1, end_idx)
                        continue
                    if "content" in obj or "tool_calls" in obj:
                        valid_partial_dicts.append(obj)
                scan_pos = brace_idx + 1
            if valid_schema_dicts:
                return valid_schema_dicts[-1]
            if valid_partial_dicts:
                return valid_partial_dicts[-1]

            # 2) 单对象内部未转义英文双引号容错：锚定到最后一个 `{"content":` 起点，且严禁跨越含 `"tool_calls"` 的多对象边界
            open_positions = [m.start() for m in re.finditer(r'\{\s*"content"\s*:\s*"', candidate)]
            single_candidate = candidate[open_positions[-1] :] if open_positions else candidate
            m_forward = re.match(
                r'^\{\s*"content"\s*:\s*"(.*)"\s*,\s*"tool_calls"\s*:\s*(\[.*?\])\s*\}$',
                single_candidate,
                re.DOTALL,
            )
            if m_forward and '"tool_calls"' not in m_forward.group(1):
                tc_parsed = json.loads(m_forward.group(2), strict=False)
                if isinstance(tc_parsed, list):
                    return {
                        "content": cls._unescape_loose_json_string(m_forward.group(1)),
                        "tool_calls": tc_parsed,
                    }
            rev_positions = [m.start() for m in re.finditer(r'\{\s*"tool_calls"\s*:\s*\[', candidate)]
            rev_candidate = candidate[rev_positions[-1] :] if rev_positions else candidate
            m_reverse = re.match(
                r'^\{\s*"tool_calls"\s*:\s*(\[.*?\])\s*,\s*"content"\s*:\s*"(.*)"\s*\}$',
                rev_candidate,
                re.DOTALL,
            )
            if m_reverse and '"tool_calls"' not in m_reverse.group(2):
                tc_parsed = json.loads(m_reverse.group(1), strict=False)
                if isinstance(tc_parsed, list):
                    return {
                        "content": cls._unescape_loose_json_string(m_reverse.group(2)),
                        "tool_calls": tc_parsed,
                    }
            raise
        if not isinstance(parsed, dict):
            raise ValueError("response was not a JSON object")
        return parsed

    def _parse_output(self, stdout: str) -> Dict[str, Any]:
        raw = str(stdout or "").strip()
        if not raw:
            raise RuntimeError(f"{self.provider} returned an empty response")

        if self.provider == OPENCODE_CLI_PROVIDER:
            text_parts: List[str] = []
            parsed_any_event = False
            oc_usage = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0, "saw_tokens": False, "saw_cache": False}
            for line in raw.splitlines():
                line = line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                parsed_any_event = True
                if event.get("type") == "error":
                    detail = event.get("error") or event.get("message") or "opencode error"
                    raise RuntimeError(f"opencode-cli error: {self._safe_error_detail(str(detail))}")
                part = event.get("part")
                tok_obj = (
                    part.get("tokens")
                    if isinstance(part, dict) and isinstance(part.get("tokens"), dict)
                    else event.get("tokens")
                    if isinstance(event.get("tokens"), dict)
                    else None
                )
                if isinstance(tok_obj, dict):
                    oc_usage["saw_tokens"] = True
                    oc_usage["input"] += int(tok_obj.get("input") or 0)
                    oc_usage["output"] += int(tok_obj.get("output") or 0)
                    oc_usage["reasoning"] += int(tok_obj.get("reasoning") or 0)
                    cache_obj = tok_obj.get("cache")
                    if isinstance(cache_obj, dict):
                        oc_usage["saw_cache"] = True
                        oc_usage["cache_read"] += int(cache_obj.get("read") or 0)
                        oc_usage["cache_write"] += int(cache_obj.get("write") or 0)
                if "content" in event and "tool_calls" in event and isinstance(event.get("tool_calls"), list):
                    return event
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    text_parts.append(part["text"])
                elif isinstance(event.get("text"), str):
                    text_parts.append(event["text"])
                elif isinstance(event.get("content"), str) and event.get("type") in {"text", "message", "result", None}:
                    text_parts.append(event["content"])
            if text_parts:
                try:
                    extracted = self._extract_json_dict_from_text("".join(text_parts))
                except (ValueError, json.JSONDecodeError) as exc:
                    raise RuntimeError(f"{self.provider} returned invalid JSON: {exc}") from exc
                if oc_usage["saw_tokens"]:
                    raw_oc: Dict[str, Any] = {
                        "input": oc_usage["input"],
                        "output": oc_usage["output"],
                        "reasoning": oc_usage["reasoning"],
                    }
                    if oc_usage["saw_cache"]:
                        raw_oc["cache"] = {"read": oc_usage["cache_read"], "write": oc_usage["cache_write"]}
                    extracted = {**extracted, "__raw_usage__": raw_oc}
                return extracted
            if parsed_any_event:
                raise RuntimeError(f"{self.provider} returned no text response")

        try:
            payload = self._extract_json_dict_from_text(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"{self.provider} returned invalid JSON: {exc}") from exc

        if self.provider == CLAUDE_CODE_PROVIDER:
            outer_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
            payload = payload.get("structured_output") or payload
            if isinstance(payload, dict) and outer_usage:
                payload = {**payload, "__raw_usage__": outer_usage}
        elif self.provider == GEMINI_CLI_PROVIDER:
            if payload.get("error"):
                raise RuntimeError(f"gemini-cli error: {self._safe_error_detail(str(payload['error']))}")
            outer_stats = (
                payload.get("stats")
                if isinstance(payload.get("stats"), dict)
                else payload.get("usage")
                if isinstance(payload.get("usage"), dict)
                else None
            )
            if "response" in payload and not ("content" in payload and "tool_calls" in payload):
                inner = payload.get("response")
                if isinstance(inner, dict):
                    payload = inner
                else:
                    try:
                        payload = self._extract_json_dict_from_text(str(inner or ""))
                    except (ValueError, json.JSONDecodeError) as exc:
                        raise RuntimeError(f"gemini-cli returned invalid inner JSON: {exc}") from exc
            if isinstance(payload, dict) and outer_stats:
                payload = {**payload, "__raw_usage__": outer_stats}

        if not isinstance(payload, dict):
            raise RuntimeError(f"{self.provider} response was not a JSON object")
        return payload

    @staticmethod
    def _safe_error_detail(raw: str) -> str:
        detail = " ".join(str(raw or "").split())[-400:]
        detail = re.sub(r"(?i)(api[_ -]?key|authorization|bearer)\s*[:=]?\s*\S+", r"\1 [redacted]", detail)
        detail = re.sub(r"\b(?:sk|sess)-[A-Za-z0-9_-]{8,}\b", "[redacted]", detail)
        return detail

    @staticmethod
    def _serialize_transcript_and_tools(
        messages: Sequence[BaseMessage],
        tools: List[Dict[str, Any]],
    ) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        transcript = []
        for message in messages:
            role = getattr(message, "type", message.__class__.__name__)
            raw_content: Any = getattr(message, "content", "")
            # 避免 ToolMessage JSON 字符串在外层 transcript JSON 序列化时发生二次引号/换行转义膨胀（\" 与 \\n）
            if role == "tool" and isinstance(raw_content, str):
                stripped_content = raw_content.strip()
                if stripped_content.startswith("{") and stripped_content.endswith("}"):
                    try:
                        raw_content = json.loads(stripped_content)
                    except ValueError:
                        pass
            entry: Dict[str, Any] = {
                "role": role,
                "content": raw_content,
            }
            tool_name = getattr(message, "name", "")
            if role == "tool" and tool_name:
                entry["name"] = tool_name
            message_tool_calls = getattr(message, "tool_calls", None)
            if message_tool_calls:
                entry["tool_calls"] = message_tool_calls
            tool_call_id = getattr(message, "tool_call_id", "")
            if tool_call_id:
                entry["tool_call_id"] = tool_call_id
            transcript.append(entry)
        flat_tools = [
            item["function"]
            if isinstance(item, dict) and item.get("type") == "function" and isinstance(item.get("function"), dict)
            else item
            for item in (tools or [])
        ]
        return transcript, flat_tools

    @classmethod
    def _build_turn_envelope(
        cls,
        messages: Sequence[BaseMessage],
        tools: List[Dict[str, Any]],
        tool_choice: Any,
        *,
        session_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        transcript, flat_tools = cls._serialize_transcript_and_tools(messages, tools)
        envelope: Dict[str, Any] = {
            "transcript": transcript,
            "tools_json": json.dumps(flat_tools, ensure_ascii=False, separators=(",", ":"), default=str),
            "tool_choice": tool_choice,
        }
        if isinstance(session_context, dict) and session_context:
            envelope["session_context"] = dict(session_context)
        return envelope

    @classmethod
    def _build_prompt(cls, messages: Sequence[BaseMessage], tools: List[Dict[str, Any]], tool_choice: Any) -> str:
        transcript, flat_tools = cls._serialize_transcript_and_tools(messages, tools)
        # 按 KV Cache 前缀命中率与因果注意力机制组织：
        # 1) 完全静态的协议契约、REQUIRED_JSON_SCHEMA 与阶段恒定的 AVAILABLE_TOOLS_JSON 置于最前部（跨步/跨回合 100% 共享前缀）；
        # 2) 严格单调追加的 CONVERSATION_MESSAGES_JSON 置于最末尾，使玩家最新行动与刚返回的工具结果处于近因注意力峰值区。
        return (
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
            "Never invent tool names or mutate game state yourself.\n\n"
            f"REQUIRED_JSON_SCHEMA:\n{json.dumps(CLI_RESPONSE_SCHEMA, ensure_ascii=False, separators=(',', ':'))}\n\n"
            f"TOOL_CHOICE:{json.dumps(tool_choice, ensure_ascii=False, separators=(',', ':'))}\n"
            f"AVAILABLE_TOOLS_JSON:\n{json.dumps(flat_tools, ensure_ascii=False, separators=(',', ':'), default=str)}\n\n"
            f"CONVERSATION_MESSAGES_JSON:\n{json.dumps(transcript, ensure_ascii=False, separators=(',', ':'), default=str)}"
        )
