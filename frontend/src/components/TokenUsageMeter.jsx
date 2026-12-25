import React, { useEffect, useRef, useState } from "react";

const CONFIGURED_BACKEND_BASE = (import.meta.env?.VITE_BACKEND_URL || "").replace(/\/$/, "");
const BACKEND_BASE = import.meta.env?.DEV ? "" : CONFIGURED_BACKEND_BASE;
const API_PREFIX = BACKEND_BASE ? `${BACKEND_BASE}/api/v1` : "/api/v1";

function formatCompactTokens(count) {
  const num = Number(count || 0);
  if (!Number.isFinite(num) || num <= 0) return "0";
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 10_000) return `${(num / 1_000).toFixed(1)}k`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(2)}k`;
  return Math.round(num).toLocaleString();
}

function formatExactTokens(count) {
  const num = Number(count || 0);
  if (!Number.isFinite(num) || num <= 0) return "0";
  return Math.round(num).toLocaleString();
}

function deriveEffectiveUsage(cumulativeUsage, liveTurnUsage, isStreaming) {
  const base = cumulativeUsage || {};
  const baseIn = Number(base.input_tokens || 0);
  const baseOut = Number(base.output_tokens || 0);
  const baseCached = Number(base.cached_input_tokens || 0);
  const baseCacheWrite = Number(base.cache_write_tokens || 0);
  const baseReasoning = Number(base.reasoning_tokens || 0);
  const baseTotal = Math.max(Number(base.total_tokens || 0), baseIn + baseOut);
  const baseCalls = Number(base.llm_calls || 0);
  const baseExact = Number(base.exact_calls || 0);
  const baseEstimated = Number(base.estimated_calls || 0);
  const baseCacheRep = Number(base.cache_reported_calls || 0);
  const baseEligible = Number(base.cache_eligible_input_tokens || 0);

  if (!isStreaming || !liveTurnUsage || Number(liveTurnUsage.llm_calls || 0) <= 0) {
    const hitRate =
      base.cache_hit_rate !== null && base.cache_hit_rate !== undefined
        ? Number(base.cache_hit_rate)
        : (baseCacheRep > 0 || baseCached > 0) && baseEligible > 0
          ? Number(((Math.min(baseCached, baseEligible) / baseEligible) * 100).toFixed(1))
          : null;
    return {
      input_tokens: baseIn,
      cached_input_tokens: baseCached,
      cache_write_tokens: baseCacheWrite,
      output_tokens: baseOut,
      reasoning_tokens: baseReasoning,
      total_tokens: baseTotal,
      llm_calls: baseCalls,
      exact_calls: baseExact,
      estimated_calls: baseEstimated,
      cache_reported_calls: baseCacheRep,
      cache_eligible_input_tokens: baseEligible,
      cache_hit_rate: hitRate,
    };
  }

  const liveIn = Number(liveTurnUsage.input_tokens || 0);
  const liveOut = Number(liveTurnUsage.output_tokens || 0);
  const liveCached = Number(liveTurnUsage.cached_input_tokens || 0);
  const liveCacheWrite = Number(liveTurnUsage.cache_write_tokens || 0);
  const liveReasoning = Number(liveTurnUsage.reasoning_tokens || 0);
  const liveTotal = Math.max(Number(liveTurnUsage.total_tokens || 0), liveIn + liveOut);
  const liveCalls = Number(liveTurnUsage.llm_calls || 0);
  const liveExact = Number(liveTurnUsage.exact_calls || 0);
  const liveEstimated = Number(liveTurnUsage.estimated_calls || 0);
  const liveCacheRep = Number(liveTurnUsage.cache_reported_calls || 0);
  const liveEligible = Number(liveTurnUsage.cache_eligible_input_tokens || 0);

  const mergedIn = baseIn + liveIn;
  const mergedOut = baseOut + liveOut;
  const mergedCached = Math.min(mergedIn, baseCached + liveCached);
  const mergedEligible = Math.min(mergedIn, baseEligible + liveEligible);
  const mergedCacheRep = baseCacheRep + liveCacheRep;
  const hitRate =
    (mergedCacheRep > 0 || mergedCached > 0) && mergedEligible > 0
      ? Number(((Math.min(mergedCached, mergedEligible) / mergedEligible) * 100).toFixed(1))
      : null;

  return {
    input_tokens: mergedIn,
    cached_input_tokens: mergedCached,
    cache_write_tokens: baseCacheWrite + liveCacheWrite,
    output_tokens: mergedOut,
    reasoning_tokens: baseReasoning + liveReasoning,
    total_tokens: baseTotal + liveTotal,
    llm_calls: baseCalls + liveCalls,
    exact_calls: baseExact + liveExact,
    estimated_calls: baseEstimated + liveEstimated,
    cache_reported_calls: mergedCacheRep,
    cache_eligible_input_tokens: mergedEligible,
    cache_hit_rate: hitRate,
  };
}

function cacheTierClass(hitRate) {
  if (hitRate === null || hitRate === undefined) return "is-none";
  const num = Number(hitRate);
  if (num >= 50) return "is-high";
  if (num > 0) return "is-mid";
  return "is-zero";
}

export function TurnTokenBadge({ usage }) {
  if (!usage || Number(usage.total_tokens || 0) <= 0) return null;
  const isEstimated = Number(usage.estimated_calls || 0) > 0 && Number(usage.exact_calls || 0) === 0;
  const hasCache = usage.cache_hit_rate !== null && usage.cache_hit_rate !== undefined;
  const calls = Number(usage.llm_calls || 0);

  return (
    <div className="turn-token-strip" aria-label="本轮模型 Token 与缓存统计">
      <span className="turn-token-total">
        {isEstimated ? "≈ " : ""}Token {formatExactTokens(usage.total_tokens)}
      </span>
      <span className="turn-token-detail">
        输入 {formatExactTokens(usage.input_tokens)}
        {hasCache ? `（缓存 ${Number(usage.cache_hit_rate).toFixed(1)}%）` : ""} · 输出{" "}
        {formatExactTokens(usage.output_tokens)}
        {Number(usage.reasoning_tokens || 0) > 0 ? `（含推理 ${formatExactTokens(usage.reasoning_tokens)}）` : ""}
        {calls > 1 ? ` · ${calls} 步请求` : ""}
      </span>
    </div>
  );
}

export default function TokenUsageMeter({
  gameId,
  gameState,
  liveTurnUsage = null,
  isStreaming = false,
  resetDisabled = false,
  onSyncGameState,
}) {
  const [open, setOpen] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [resetError, setResetError] = useState("");
  const containerRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    function handleOutsideClick(event) {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setOpen(false);
      }
    }
    function handleEscape(event) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", handleOutsideClick);
    window.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutsideClick);
      window.removeEventListener("keydown", handleEscape);
    };
  }, [open]);

  const cumulativeRaw = gameState?.token_usage || null;
  const effective = deriveEffectiveUsage(cumulativeRaw, liveTurnUsage, isStreaming);
  const recentTurn =
    isStreaming && liveTurnUsage && Number(liveTurnUsage.llm_calls || 0) > 0
      ? liveTurnUsage
      : gameState?.last_turn_token_usage || null;

  const hasAnyUsage = effective.total_tokens > 0 || effective.llm_calls > 0;
  const isPureEstimated = effective.estimated_calls > 0 && effective.exact_calls === 0;
  const isMixedEstimated = effective.estimated_calls > 0 && effective.exact_calls > 0;
  const hitRate = effective.cache_hit_rate;
  const hasCacheRate = hitRate !== null && hitRate !== undefined;
  const uncachedInput = Math.max(0, effective.input_tokens - effective.cached_input_tokens);
  const turnCount = Math.max(0, Number(gameState?.turn_number || 0));
  const avgCallsPerTurn =
    turnCount > 0 && effective.llm_calls > 0 ? (effective.llm_calls / turnCount).toFixed(1) : null;

  async function handleReset() {
    if (!gameId || resetting || resetDisabled) return;
    setResetting(true);
    setResetError("");
    try {
      const resp = await fetch(`${API_PREFIX}/games/${encodeURIComponent(gameId)}/token-usage/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
      if (!resp.ok) {
        let detail = "";
        try {
          const body = await resp.json();
          detail = typeof body.detail === "string" ? body.detail : "";
        } catch {
          // ignore
        }
        throw new Error(detail || `重置失败（HTTP ${resp.status}）`);
      }
      const data = await resp.json();
      if (data?.game_state && onSyncGameState) {
        await onSyncGameState(data.game_state);
      }
    } catch (err) {
      setResetError(err.message || "重置 Token 统计失败，请确认主持后端已加载新版接口。");
    } finally {
      setResetting(false);
    }
  }

  return (
    <div className="token-meter-anchor" ref={containerRef}>
      <button
        type="button"
        className={`token-meter-pill ${open ? "is-open" : ""} ${isStreaming ? "is-streaming" : ""}`}
        aria-expanded={open}
        aria-haspopup="dialog"
        title="查看本局累计 Token 消耗与 Prompt Cache 缓存命中率明细"
        onClick={() => {
          setResetError("");
          setOpen((prev) => !prev);
        }}
      >
        <span className="token-meter-icon" aria-hidden="true">
          ◈
        </span>
        <span className="token-meter-main">
          Token{" "}
          <strong>
            {isPureEstimated && hasAnyUsage ? "≈" : ""}
            {formatCompactTokens(effective.total_tokens)}
          </strong>
        </span>
        {hasCacheRate && (
          <span className={`token-cache-chip ${cacheTierClass(hitRate)}`}>
            缓存 {hitRate.toFixed(0)}%
          </span>
        )}
      </button>

      {open && (
        <section className="token-meter-popover anime-pop" role="dialog" aria-label="Token 与缓存命中统计账本">
          <header className="token-popover-head">
            <div>
              <h4>Token 与缓存账本</h4>
              <small>
                {!hasAnyUsage
                  ? "等待下一轮模型调用回传"
                  : isPureEstimated
                    ? "本地字符近似估算（当前接入未回传账单）"
                    : isMixedEstimated
                      ? `服务端精确 ${effective.exact_calls} 次 + 估算 ${effective.estimated_calls} 次`
                      : `服务端精确账单 · 共 ${effective.llm_calls} 次请求`}
              </small>
            </div>
            <button
              type="button"
              className="btn-text token-popover-close"
              onClick={() => setOpen(false)}
              aria-label="收起 Token 账本"
            >
              收起
            </button>
          </header>

          {/* Prompt Cache 命中率主卡片 */}
          <div className={`token-cache-hero ${cacheTierClass(hitRate)}`}>
            <div className="token-cache-hero-top">
              <span>Prompt Cache 输入缓存命中率</span>
              <strong>{hasCacheRate ? `${hitRate.toFixed(1)}%` : "未回传"}</strong>
            </div>
            <div className="token-cache-bar-track" aria-hidden="true">
              <div
                className="token-cache-bar-fill"
                style={{ width: `${hasCacheRate ? Math.min(100, Math.max(0, hitRate)) : 0}%` }}
              />
            </div>
            <p className="token-cache-note">
              {hasCacheRate ? (
                <>
                  缓存复用 <strong>{formatExactTokens(effective.cached_input_tokens)}</strong> / 输入{" "}
                  {formatExactTokens(effective.cache_eligible_input_tokens || effective.input_tokens)} Token（未命中新输入{" "}
                  {formatExactTokens(uncachedInput)}
                  {effective.cache_write_tokens > 0
                    ? ` · 缓存写入 ${formatExactTokens(effective.cache_write_tokens)}`
                    : ""}
                  ）
                </>
              ) : hasAnyUsage ? (
                "当前接入方式未单独上报 cached_tokens 字段，下方仅统计总输入与输出消耗。"
              ) : (
                "支持 OpenAI / DeepSeek / Claude / Gemini / Codex CLI 等前缀缓存命中率自动核算。"
              )}
            </p>
          </div>

          {/* 本局累计 4 宫格 */}
          <div className="token-metrics-grid">
            <div className="token-metric-box">
              <span>本局总计 Token</span>
              <strong>
                {isPureEstimated && hasAnyUsage ? "≈ " : ""}
                {formatExactTokens(effective.total_tokens)}
              </strong>
              <small>输入 + 输出合计</small>
            </div>
            <div className="token-metric-box">
              <span>累计输入（Prompt）</span>
              <strong>{formatExactTokens(effective.input_tokens)}</strong>
              <small>
                {effective.cached_input_tokens > 0
                  ? `含缓存命中 ${formatExactTokens(effective.cached_input_tokens)}`
                  : "含系统规则与历史上下文"}
              </small>
            </div>
            <div className="token-metric-box">
              <span>累计输出（Completion）</span>
              <strong>{formatExactTokens(effective.output_tokens)}</strong>
              <small>
                {effective.reasoning_tokens > 0
                  ? `含推理思考 ${formatExactTokens(effective.reasoning_tokens)}`
                  : "叙事正文与工具参数"}
              </small>
            </div>
            <div className="token-metric-box">
              <span>模型请求次数</span>
              <strong>{effective.llm_calls} 次</strong>
              <small>
                {avgCallsPerTurn ? `平均每回合 ${avgCallsPerTurn} 次调用` : "多步工具会增加单轮请求"}
              </small>
            </div>
          </div>

          {/* 本轮或上一轮消耗对照 */}
          {recentTurn && Number(recentTurn.total_tokens || 0) > 0 && (
            <div className="token-last-turn-box">
              <div className="token-last-turn-head">
                <span>{isStreaming ? "本轮实时消耗（推演中…）" : "最近一轮消耗"}</span>
                <strong>
                  {Number(recentTurn.estimated_calls || 0) > 0 && Number(recentTurn.exact_calls || 0) === 0
                    ? "≈ "
                    : ""}
                  {formatExactTokens(recentTurn.total_tokens)} Token
                </strong>
              </div>
              <div className="token-last-turn-meta">
                输入 {formatExactTokens(recentTurn.input_tokens)}
                {recentTurn.cache_hit_rate !== null && recentTurn.cache_hit_rate !== undefined
                  ? `（命中缓存 ${formatExactTokens(recentTurn.cached_input_tokens)} · ${Number(recentTurn.cache_hit_rate).toFixed(1)}%）`
                  : ""}
                {" · "}输出 {formatExactTokens(recentTurn.output_tokens)}
                {Number(recentTurn.reasoning_tokens || 0) > 0
                  ? `（推理 ${formatExactTokens(recentTurn.reasoning_tokens)}）`
                  : ""}
                {" · "}
                {Number(recentTurn.llm_calls || 1)} 步调用
              </div>
            </div>
          )}

          {resetError && (
            <p className="token-reset-error" role="alert">
              {resetError}
            </p>
          )}

          <footer className="token-popover-foot">
            <span>回退或重试历史消息仍保留已发生的累计消耗</span>
            <button
              type="button"
              className="mini-action"
              disabled={!hasAnyUsage || resetting || resetDisabled || isStreaming}
              onClick={handleReset}
            >
              {resetting ? "清零中…" : "重置计数"}
            </button>
          </footer>
        </section>
      )}
    </div>
  );
}
