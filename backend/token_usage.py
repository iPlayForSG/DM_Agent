"""多模型 Token 消耗与 Prompt Cache 命中率统计引擎。

兼容并统一归一化以下所有模型接入的精确账单回传与降级估算：
- OpenAI / OpenRouter / SiliconFlow / vLLM (`usage_metadata` & `prompt_tokens_details.cached_tokens`)
- DeepSeek 官方 API (`prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` / `reasoning_tokens`)
- Codex CLI (`thread/tokenUsage/updated` -> `inputTokens`, `cachedInputTokens`, `outputTokens`, `reasoningOutputTokens`)
- Claude Code CLI & Anthropic (`input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens`)
- Gemini CLI & Gemini API (`stats.models.*.tokens` / `cachedContentTokenCount` / `thoughtsTokenCount`)
- OpenCode CLI (`step_finish` -> `tokens.input`, `tokens.cache.read`, `tokens.output`, `tokens.reasoning`)
- 未回传服务端账单的接入（如部分本地代理或 ACP 流）：自动提供 CJK 感知的本地 Token 估算并明确标记 `estimated_calls`。
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import math
from typing import Any, Dict, Iterator, List, Optional, Sequence

from models import TokenUsageSummary
from turn_stream import emit_turn_stream_event


def _as_nonneg_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _first_int(mapping: Dict[str, Any], *keys: str) -> Optional[int]:
    for key in keys:
        if key in mapping:
            val = _as_nonneg_int(mapping.get(key))
            if val is not None:
                return val
    return None


def compute_cache_hit_rate(cached_input_tokens: int, eligible_input_tokens: int, cache_reported_calls: int) -> Optional[float]:
    """计算输入缓存命中率（0.0 ~ 100.0%）。仅当接入回传了缓存字段或命中 > 0 且分母 > 0 时返回数值。"""
    cached = max(0, int(cached_input_tokens or 0))
    eligible = max(0, int(eligible_input_tokens or 0))
    if (int(cache_reported_calls or 0) <= 0 and cached <= 0) or eligible <= 0:
        return None
    ratio = min(1.0, max(0.0, cached / eligible))
    return round(ratio * 100.0, 1)


def finalize_usage_summary(summary: TokenUsageSummary) -> TokenUsageSummary:
    """刷新派生字段（total_tokens、上限钳制与 cache_hit_rate）。"""
    inp = max(0, int(summary.input_tokens or 0))
    out = max(0, int(summary.output_tokens or 0))
    cached = min(inp, max(0, int(summary.cached_input_tokens or 0)))
    cache_write = max(0, int(summary.cache_write_tokens or 0))
    reasoning = max(0, int(summary.reasoning_tokens or 0))
    eligible = min(inp, max(cached, int(summary.cache_eligible_input_tokens or 0)))
    total = max(inp + out, int(summary.total_tokens or 0))
    hit_rate = compute_cache_hit_rate(cached, eligible, int(summary.cache_reported_calls or 0))
    return TokenUsageSummary(
        input_tokens=inp,
        cached_input_tokens=cached,
        cache_write_tokens=cache_write,
        output_tokens=out,
        reasoning_tokens=reasoning,
        total_tokens=total,
        llm_calls=max(0, int(summary.llm_calls or 0)),
        exact_calls=max(0, int(summary.exact_calls or 0)),
        estimated_calls=max(0, int(summary.estimated_calls or 0)),
        cache_reported_calls=max(0, int(summary.cache_reported_calls or 0)),
        cache_eligible_input_tokens=eligible,
        cache_hit_rate=hit_rate,
    )


def merge_token_usage(
    left: Optional[TokenUsageSummary],
    right: Optional[TokenUsageSummary],
) -> TokenUsageSummary:
    a = left or TokenUsageSummary()
    b = right or TokenUsageSummary()
    return finalize_usage_summary(
        TokenUsageSummary(
            input_tokens=int(a.input_tokens or 0) + int(b.input_tokens or 0),
            cached_input_tokens=int(a.cached_input_tokens or 0) + int(b.cached_input_tokens or 0),
            cache_write_tokens=int(a.cache_write_tokens or 0) + int(b.cache_write_tokens or 0),
            output_tokens=int(a.output_tokens or 0) + int(b.output_tokens or 0),
            reasoning_tokens=int(a.reasoning_tokens or 0) + int(b.reasoning_tokens or 0),
            total_tokens=int(a.total_tokens or 0) + int(b.total_tokens or 0),
            llm_calls=int(a.llm_calls or 0) + int(b.llm_calls or 0),
            exact_calls=int(a.exact_calls or 0) + int(b.exact_calls or 0),
            estimated_calls=int(a.estimated_calls or 0) + int(b.estimated_calls or 0),
            cache_reported_calls=int(a.cache_reported_calls or 0) + int(b.cache_reported_calls or 0),
            cache_eligible_input_tokens=int(a.cache_eligible_input_tokens or 0) + int(b.cache_eligible_input_tokens or 0),
        )
    )


def _extract_gemini_stats_dict(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """解析 gemini-cli `stats.models.<name>.tokens` 汇总结构。"""
    models = raw.get("models")
    if isinstance(models, dict) and models:
        prompt_sum = 0
        out_sum = 0
        cached_sum = 0
        thought_sum = 0
        total_sum = 0
        saw_cached_key = False
        found_any = False
        for m_info in models.values():
            if not isinstance(m_info, dict):
                continue
            tok = m_info.get("tokens") if isinstance(m_info.get("tokens"), dict) else m_info
            if not isinstance(tok, dict):
                continue
            p = _first_int(tok, "prompt", "input", "prompt_tokens", "input_tokens")
            o = _first_int(tok, "candidates", "output", "completion_tokens", "output_tokens")
            c = _first_int(tok, "cached", "cached_tokens", "cache_read")
            th = _first_int(tok, "thoughts", "reasoning", "reasoning_tokens")
            tot = _first_int(tok, "total", "total_tokens")
            if any(v is not None for v in (p, o, tot)):
                found_any = True
                prompt_sum += p or 0
                out_sum += o or 0
                if c is not None:
                    saw_cached_key = True
                    cached_sum += c
                thought_sum += th or 0
                total_sum += tot or ((p or 0) + (o or 0) + (th or 0))
        if found_any:
            return {
                "input_tokens": prompt_sum,
                "output_tokens": out_sum + thought_sum if out_sum == 0 and thought_sum > 0 else out_sum,
                "cached_input_tokens": cached_sum,
                "reasoning_tokens": thought_sum,
                "total_tokens": max(total_sum, prompt_sum + out_sum),
                "cache_reported": saw_cached_key or cached_sum > 0,
            }
    return None


def normalize_single_call_usage(
    *,
    usage_metadata: Optional[Dict[str, Any]] = None,
    response_metadata: Optional[Dict[str, Any]] = None,
    raw_usage: Optional[Dict[str, Any]] = None,
) -> Optional[TokenUsageSummary]:
    """从单次模型响应的元数据中提取精确 Token 与缓存命中计数；若完全无服务端数据则返回 None。"""
    um = dict(usage_metadata) if isinstance(usage_metadata, dict) else {}
    rm = dict(response_metadata) if isinstance(response_metadata, dict) else {}

    candidates: List[Dict[str, Any]] = []
    if isinstance(raw_usage, dict) and raw_usage:
        candidates.append(raw_usage)
    for key in ("raw_usage", "token_usage", "usage", "usageMetadata", "tokenUsage"):
        sub = rm.get(key)
        if isinstance(sub, dict) and sub:
            if isinstance(sub.get("last"), dict):
                candidates.append(sub["last"])
            else:
                candidates.append(sub)
    if um:
        candidates.append(um)

    if not candidates:
        return None

    # First check nested Gemini CLI stats structure
    for cand in candidates:
        gem = _extract_gemini_stats_dict(cand)
        if gem:
            inp = int(gem["input_tokens"])
            cached = min(inp, int(gem["cached_input_tokens"]))
            out = int(gem["output_tokens"])
            cache_rep = bool(gem["cache_reported"])
            return finalize_usage_summary(
                TokenUsageSummary(
                    input_tokens=inp,
                    cached_input_tokens=cached,
                    output_tokens=out,
                    reasoning_tokens=int(gem["reasoning_tokens"]),
                    total_tokens=max(int(gem["total_tokens"]), inp + out),
                    llm_calls=1,
                    exact_calls=1,
                    cache_reported_calls=1 if cache_rep else 0,
                    cache_eligible_input_tokens=inp if cache_rep else 0,
                )
            )

    # Merge raw dict views (prefer raw provider usage for cache nuances, fallback to LangChain UsageMetadata)
    merged: Dict[str, Any] = {}
    for cand in reversed(candidates):
        merged.update(cand)

    # Detect raw Anthropic additive input schema:
    # Anthropic raw `usage` separates `input_tokens` (uncached), `cache_read_input_tokens`, `cache_creation_input_tokens`.
    has_anthropic_cache_keys = (
        "cache_read_input_tokens" in merged or "cache_creation_input_tokens" in merged
    )
    # Detect OpenCode `cache: {read, write}` schema
    opencode_cache = merged.get("cache") if isinstance(merged.get("cache"), dict) else None

    raw_input = _first_int(
        merged,
        "prompt_tokens",
        "input_tokens",
        "inputTokens",
        "promptTokenCount",
        "input",
    )
    # DeepSeek may report prompt_cache_hit_tokens + prompt_cache_miss_tokens
    ds_hit = _as_nonneg_int(merged.get("prompt_cache_hit_tokens"))
    ds_miss = _as_nonneg_int(merged.get("prompt_cache_miss_tokens"))
    if raw_input is None and (ds_hit is not None or ds_miss is not None):
        raw_input = (ds_hit or 0) + (ds_miss or 0)

    raw_output = _first_int(
        merged,
        "completion_tokens",
        "output_tokens",
        "outputTokens",
        "candidatesTokenCount",
        "output",
    )
    raw_total = _first_int(merged, "total_tokens", "totalTokens", "totalTokenCount", "total")

    # Simple scalar `tokens: 42` fallback (e.g. minimal Gemini stats)
    if raw_input is None and raw_output is None and raw_total is None:
        scalar_tok = _as_nonneg_int(merged.get("tokens"))
        if scalar_tok is not None and scalar_tok > 0:
            return finalize_usage_summary(
                TokenUsageSummary(
                    input_tokens=scalar_tok,
                    output_tokens=0,
                    total_tokens=scalar_tok,
                    llm_calls=1,
                    exact_calls=1,
                )
            )
        return None

    # Extract cached read tokens & whether cache reporting is active on this provider
    cache_reported = False
    cached_read = 0
    cache_write = 0

    prompt_details = merged.get("prompt_tokens_details") if isinstance(merged.get("prompt_tokens_details"), dict) else {}
    in_details = merged.get("input_token_details") if isinstance(merged.get("input_token_details"), dict) else {}

    if ds_hit is not None or ds_miss is not None:
        cache_reported = True
        cached_read = ds_hit or 0
    elif has_anthropic_cache_keys:
        cache_reported = True
        cached_read = _as_nonneg_int(merged.get("cache_read_input_tokens")) or 0
        cache_write = _as_nonneg_int(merged.get("cache_creation_input_tokens")) or 0
    elif opencode_cache is not None:
        cache_reported = True
        cached_read = _first_int(opencode_cache, "read", "cached") or 0
        cache_write = _first_int(opencode_cache, "write", "creation") or 0
    else:
        for src_dict, keys in (
            (
                merged,
                (
                    "cachedInputTokens",
                    "cachedReadTokens",
                    "cached_read_tokens",
                    "cached_input_tokens",
                    "cached_tokens",
                    "cachedContentTokenCount",
                    "cached",
                ),
            ),
            (prompt_details, ("cached_tokens", "cache_read")),
            (in_details, ("cache_read", "priority_cache_read", "flex_cache_read")),
        ):
            for k in keys:
                if k in src_dict and _as_nonneg_int(src_dict.get(k)) is not None:
                    cache_reported = True
                    cached_read = max(cached_read, int(_as_nonneg_int(src_dict.get(k)) or 0))
        for src_dict, keys in (
            (merged, ("cachedWriteTokens", "cached_write_tokens", "cache_write_tokens")),
            (in_details, ("cache_creation", "cache_write")),
            (prompt_details, ("cache_creation_tokens",)),
        ):
            for k in keys:
                val = _as_nonneg_int(src_dict.get(k))
                if val is not None:
                    cache_reported = True
                    cache_write = max(cache_write, val)

    # Extract reasoning tokens
    comp_details = merged.get("completion_tokens_details") if isinstance(merged.get("completion_tokens_details"), dict) else {}
    out_details = merged.get("output_token_details") if isinstance(merged.get("output_token_details"), dict) else {}
    reasoning = (
        _first_int(
            merged,
            "reasoningOutputTokens",
            "reasoning_output_tokens",
            "reasoning_tokens",
            "thoughtsTokenCount",
            "thoughtTokens",
            "thought_tokens",
            "reasoning",
        )
        or _first_int(comp_details, "reasoning_tokens", "reasoning")
        or _first_int(out_details, "reasoning", "priority_reasoning", "flex_reasoning")
        or 0
    )

    inp = raw_input or 0
    out = raw_output or 0

    # Reconcile additive schemas (Anthropic raw JSON, Antigravity ACP raw usage, & OpenCode raw step_finish)
    # where `input_tokens`/`inputTokens`/`input` reports uncached input tokens separately from `cachedReadTokens`.
    has_agy_additive_cache = ("cachedReadTokens" in merged or "cachedWriteTokens" in merged)
    if (has_anthropic_cache_keys or has_agy_additive_cache) and "prompt_tokens" not in merged:
        if raw_total is None or raw_total >= inp + cached_read + cache_write + out:
            inp = inp + cached_read + cache_write
        elif inp < cached_read:
            inp = inp + cached_read + cache_write
    elif opencode_cache is not None and inp < cached_read:
        inp = inp + cached_read + cache_write

    if inp == 0 and out == 0 and (raw_total or 0) == 0:
        return None

    if inp == 0 and out == 0 and (raw_total or 0) > 0:
        inp = int(raw_total or 0)

    cached_read = min(inp, cached_read)
    total = max(raw_total or 0, inp + out)

    return finalize_usage_summary(
        TokenUsageSummary(
            input_tokens=inp,
            cached_input_tokens=cached_read,
            cache_write_tokens=cache_write,
            output_tokens=out,
            reasoning_tokens=reasoning,
            total_tokens=total,
            llm_calls=1,
            exact_calls=1,
            estimated_calls=0,
            cache_reported_calls=1 if (cache_reported or cached_read > 0) else 0,
            cache_eligible_input_tokens=inp if (cache_reported or cached_read > 0) else 0,
        )
    )


def estimate_text_tokens(text: str) -> int:
    """对未回传服务端 usage 的模型传输提供 CJK + UTF-8 感知的本地 Token 近似估算。"""
    if not text:
        return 0
    cjk_chars = 0
    ascii_chars = 0
    other_chars = 0
    for ch in str(text):
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3400 <= code <= 0x4DBF
            or 0x3000 <= code <= 0x303F
            or 0xFF00 <= code <= 0xFFEF
        ):
            cjk_chars += 1
        elif code < 0x80:
            ascii_chars += 1
        else:
            other_chars += 1
    estimated = cjk_chars * 0.85 + ascii_chars / 3.8 + other_chars * 1.1
    return max(1, int(math.ceil(estimated)))


def estimate_call_usage(
    *,
    prompt_messages: Optional[Sequence[Any]] = None,
    prompt_text: str = "",
    output_text: str = "",
    tool_calls: Optional[Sequence[Any]] = None,
    tools_count: int = 0,
) -> TokenUsageSummary:
    in_parts: List[str] = []
    if prompt_text:
        in_parts.append(str(prompt_text))
    for msg in prompt_messages or []:
        content = getattr(msg, "content", "")
        if isinstance(content, list):
            content = json.dumps(content, ensure_ascii=False, default=str)
        in_parts.append(str(content or ""))
        tc = getattr(msg, "tool_calls", None)
        if tc:
            in_parts.append(json.dumps(tc, ensure_ascii=False, default=str))

    input_est = estimate_text_tokens("\n".join(in_parts)) + max(0, int(tools_count)) * 55 + 12

    out_parts = [str(output_text or "")]
    if tool_calls:
        out_parts.append(json.dumps(list(tool_calls), ensure_ascii=False, default=str))
    output_est = max(1, estimate_text_tokens("\n".join(p for p in out_parts if p)))

    return finalize_usage_summary(
        TokenUsageSummary(
            input_tokens=input_est,
            output_tokens=output_est,
            total_tokens=input_est + output_est,
            llm_calls=1,
            exact_calls=0,
            estimated_calls=1,
            cache_reported_calls=0,
            cache_eligible_input_tokens=0,
        )
    )


def extract_or_estimate_message_usage(
    ai_message: Any,
    *,
    prompt_messages: Optional[Sequence[Any]] = None,
    prompt_text: str = "",
    tools_count: int = 0,
) -> TokenUsageSummary:
    usage_meta = getattr(ai_message, "usage_metadata", None)
    resp_meta = getattr(ai_message, "response_metadata", None)
    exact = normalize_single_call_usage(
        usage_metadata=usage_meta if isinstance(usage_meta, dict) else None,
        response_metadata=resp_meta if isinstance(resp_meta, dict) else None,
    )
    if exact is not None:
        return exact

    content = getattr(ai_message, "content", "")
    if isinstance(content, list):
        content = "".join(
            str(item.get("text", "")) if isinstance(item, dict) else str(item)
            for item in content
        )
    tool_calls = getattr(ai_message, "tool_calls", None) or []
    return estimate_call_usage(
        prompt_messages=prompt_messages,
        prompt_text=prompt_text,
        output_text=str(content or ""),
        tool_calls=tool_calls,
        tools_count=tools_count,
    )


class TokenUsageCapture:
    def __init__(self, initial: Optional[TokenUsageSummary] = None) -> None:
        self.initial = finalize_usage_summary(initial or TokenUsageSummary())
        self.delta = TokenUsageSummary()
        self.last_call_context_tokens: int = 0
        self.peak_call_context_tokens: int = 0

    @property
    def summary(self) -> TokenUsageSummary:
        return merge_token_usage(self.initial, self.delta)

    def record(self, call_usage: TokenUsageSummary, *, stage: str = "dm_model") -> TokenUsageSummary:
        self.delta = merge_token_usage(self.delta, call_usage)
        if stage == "dm_model":
            call_ctx = int(call_usage.input_tokens or 0) + int(call_usage.output_tokens or 0)
            if call_ctx > 0:
                self.last_call_context_tokens = call_ctx
                self.peak_call_context_tokens = max(self.peak_call_context_tokens, call_ctx)
        turn_total = self.summary
        emit_turn_stream_event(
            "llm.usage",
            {
                "stage": stage,
                "call_usage": call_usage.model_dump(mode="json"),
                "turn_usage": turn_total.model_dump(mode="json"),
            },
        )
        return turn_total


_ACTIVE_USAGE_CAPTURE: ContextVar[Optional[TokenUsageCapture]] = ContextVar(
    "dm_agent_active_usage_capture",
    default=None,
)


@contextmanager
def capture_token_usage(initial: Optional[TokenUsageSummary] = None) -> Iterator[TokenUsageCapture]:
    capture = TokenUsageCapture(initial=initial)
    token = _ACTIVE_USAGE_CAPTURE.set(capture)
    try:
        yield capture
    finally:
        _ACTIVE_USAGE_CAPTURE.reset(token)


def record_model_usage(
    ai_message: Any,
    *,
    prompt_messages: Optional[Sequence[Any]] = None,
    prompt_text: str = "",
    tools_count: int = 0,
    stage: str = "dm_model",
) -> TokenUsageSummary:
    call_usage = extract_or_estimate_message_usage(
        ai_message,
        prompt_messages=prompt_messages,
        prompt_text=prompt_text,
        tools_count=tools_count,
    )
    active = _ACTIVE_USAGE_CAPTURE.get()
    if active is not None:
        active.record(call_usage, stage=stage)
    return call_usage


def record_raw_transport_usage(
    raw_usage: Optional[Dict[str, Any]],
    *,
    prompt_text: str = "",
    output_text: str = "",
    stage: str = "dm_context_seed",
) -> Optional[TokenUsageSummary]:
    """记录传输层分步预热（如超长冷启动分片）额外产生的模型调用账单，计入总 Token 与缓存统计但不污染 `dm_model` 单步窗口水位。"""
    active = _ACTIVE_USAGE_CAPTURE.get()
    if active is None:
        return None
    exact = (
        normalize_single_call_usage(raw_usage=raw_usage)
        if isinstance(raw_usage, dict) and raw_usage
        else None
    )
    if exact is not None:
        call_usage = exact
    elif prompt_text:
        call_usage = estimate_call_usage(prompt_text=prompt_text, output_text=output_text)
    else:
        return None
    active.record(call_usage, stage=stage)
    return call_usage
