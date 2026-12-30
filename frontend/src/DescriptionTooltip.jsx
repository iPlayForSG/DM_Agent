import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { createPortal } from "react-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { descriptionTooltipController as controller } from "./descriptionTooltipState";
import { normalizeDescriptionMarkdown } from "./descriptionMarkdown";
import { getSpellTooltipProps, getTermTooltip } from "./dndGlossary";

const TooltipLayerContext = createContext({
  parentId: null,
  depth: 0,
  parentPopupRef: null,
  ancestryLabels: [],
});

const TooltipSpellContext = createContext(new Map());

const CORE_NESTED_RULE_TERMS = [
  "四分之三掩护",
  "半身掩护",
  "附赠动作",
  "豁免检定",
  "死亡豁免",
  "英雄激励",
  "熟练加值",
  "预备施法",
  "已知施法",
  "仪式",
  "专注",
  "反应",
  "优势",
  "劣势",
  "倒地",
  "失能",
  "魅惑",
  "恐慌",
  "中毒",
  "目盲",
  "耳聋",
  "石化",
  "麻痹",
  "震慑",
  "束缚",
  "受擒",
  "擒抱",
  "隐形",
  "昏迷",
  "短休",
  "长休",
];

function escapeRegExp(str) {
  return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function buildSpellLookupMap(sources, inheritedMap) {
  const next = new Map(inheritedMap || []);
  const ingest = (src) => {
    if (!src) return;
    if (Array.isArray(src)) {
      for (const item of src) {
        if (item && typeof item === "object" && item.name) {
          next.set(String(item.name).trim(), item);
          if (item.name_display) next.set(String(item.name_display).trim(), item);
        } else {
          ingest(item);
        }
      }
      return;
    }
    if (src instanceof Map) {
      for (const [k, v] of src.entries()) {
        if (k && v) next.set(String(k).trim(), v);
      }
      return;
    }
    if (typeof src === "object") {
      for (const [k, v] of Object.entries(src)) {
        if (v && typeof v === "object" && (v.description || v.desc || v.school != null || v.level != null)) {
          const key = String(v.name || k).trim();
          if (key) next.set(key, v);
          if (v.name_display) next.set(String(v.name_display).trim(), v);
        }
      }
    }
  };
  ingest(sources);
  return next;
}

function computeSpellSourceSignature(sources) {
  const parts = [];
  const visit = (src) => {
    if (!src) return;
    if (Array.isArray(src)) {
      for (const item of src) {
        if (item && typeof item === "object" && item.name) {
          parts.push(`${item.name}:${item.name_display || ""}:${(item.description || item.desc || "").length}`);
        } else {
          visit(item);
        }
      }
      return;
    }
    if (src instanceof Map) {
      for (const [k, v] of src.entries()) {
        if (k && v) parts.push(`${k}:${(v.description || v.desc || "").length}`);
      }
      return;
    }
    if (typeof src === "object") {
      for (const [k, v] of Object.entries(src)) {
        if (v && typeof v === "object" && (v.description || v.desc || v.school != null || v.level != null)) {
          parts.push(`${v.name || k}:${v.name_display || ""}:${(v.description || v.desc || "").length}`);
        }
      }
    }
  };
  visit(sources);
  return parts.join("|");
}

export function TooltipSpellProvider({ spells, children }) {
  const inherited = useContext(TooltipSpellContext);
  const signature = computeSpellSourceSignature(spells);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const merged = useMemo(() => buildSpellLookupMap(spells, inherited), [signature, inherited]);
  return <TooltipSpellContext.Provider value={merged}>{children}</TooltipSpellContext.Provider>;
}

function extractLeadingParenPrefixSpell(label, spellMap) {
  const raw = String(label || "").trim();
  const match = raw.match(/^([^（(]+?)\s*[（(].+[）)]$/);
  if (!match) return null;
  const candidate = match[1].trim();
  return spellMap.get(candidate) || null;
}

export default function DescriptionTooltip({
  label,
  description,
  metadata = [],
  extra = "",
  insideButton = false,
  className = "",
}) {
  const tooltipId = useId();
  const { parentId, depth, parentPopupRef, ancestryLabels } = useContext(TooltipLayerContext);
  const spellMap = useContext(TooltipSpellContext);
  const getRoleSnapshot = useCallback(() => controller.getLayerRole(tooltipId), [tooltipId]);
  const layerRole = useSyncExternalStore(controller.subscribe, getRoleSnapshot, getRoleSnapshot);
  const open = layerRole !== "closed";
  const pinned = layerRole.startsWith("pinned:");
  const isTopLayer = layerRole.endsWith(":top");

  const triggerRef = useRef(null);
  const popupRef = useRef(null);
  const closeRef = useRef(null);
  const positionRef = useRef(null);
  const ignoreFocusRef = useRef(false);
  const keyboardPinRef = useRef(false);
  const pointerTypeRef = useRef("mouse");
  const [pointer, setPointer] = useState(null);
  const activePointer = isTopLayer ? pointer : null;

  const hasDescription = Boolean(String(description || "").trim());
  const renderedDescription = useMemo(
    () => (open ? normalizeDescriptionMarkdown(description) : ""),
    [open, description],
  );
  const scalingLabel = /^\*\*戏法强化/.test(extra) ? "戏法强化" : "升环施法";
  const scalingDescription = useMemo(
    () =>
      open && extra
        ? normalizeDescriptionMarkdown(String(extra).replace(/^\*\*(?:升环施法|戏法强化)[。:：]?\*\*[。:：]?\s*/u, ""))
        : "",
    [open, extra],
  );

  const nextAncestry = useMemo(
    () => (open ? [...ancestryLabels, String(label || "").trim()].filter(Boolean) : ancestryLabels),
    [open, ancestryLabels, label],
  );

  const relatedHeaderSpell = useMemo(
    () => (open && depth < 3 ? extractLeadingParenPrefixSpell(label, spellMap) : null),
    [open, depth, label, spellMap],
  );

  const nestedMatcher = useMemo(() => {
    if (!open || depth >= 3) return null;
    const blocked = new Set(nextAncestry);
    const entries = new Map();

    for (const [spName, spObj] of spellMap.entries()) {
      const clean = String(spName || "").trim();
      if (clean.length < 2 || blocked.has(clean)) continue;
      const tip = getSpellTooltipProps(spObj, clean);
      if (tip.description) {
        entries.set(clean, { kind: "spell", ...tip });
      }
    }

    for (const term of CORE_NESTED_RULE_TERMS) {
      if (blocked.has(term) || entries.has(term)) continue;
      const tip = getTermTooltip(term, term);
      if (tip.description && !blocked.has(tip.label)) {
        entries.set(term, { kind: "term", ...tip });
      }
    }

    const keys = [...entries.keys()].sort((a, b) => b.length - a.length);
    if (keys.length === 0) return null;
    return {
      entries,
      regex: new RegExp(`(${keys.map(escapeRegExp).join("|")})`, "g"),
    };
  }, [open, depth, nextAncestry, spellMap]);

  const markdownComponents = useMemo(() => {
    if (!nestedMatcher) return undefined;
    const linkedOnce = new Set();

    const linkifyString = (text, keyPrefix) => {
      if (!text || typeof text !== "string") return text;
      const parts = text.split(nestedMatcher.regex);
      if (parts.length <= 1) return text;
      return parts.map((segment, idx) => {
        if (!segment) return null;
        const hit = nestedMatcher.entries.get(segment);
        if (!hit || linkedOnce.has(segment)) return segment;
        linkedOnce.add(segment);
        return (
          <DescriptionTooltip
            key={`${keyPrefix}-nested-${segment}-${idx}`}
            label={segment}
            description={hit.description}
            metadata={hit.metadata}
            extra={hit.extra || ""}
            className={hit.kind === "spell" ? "nested-spell-trigger" : "nested-term-trigger"}
          />
        );
      });
    };

    const transformChildren = (children, prefix) =>
      React.Children.map(children, (child, index) => {
        if (typeof child === "string") return linkifyString(child, `${prefix}-${index}`);
        if (
          !React.isValidElement(child) ||
          child.type === "code" ||
          child.type === "pre" ||
          child.type === "a" ||
          child.type === DescriptionTooltip
        ) {
          return child;
        }
        if (child.props?.children) {
          return React.cloneElement(child, {
            children: transformChildren(child.props.children, `${prefix}-${index}`),
          });
        }
        return child;
      });

    return {
      p: ({ children }) => <p>{transformChildren(children, "p")}</p>,
      li: ({ children }) => <li>{transformChildren(children, "li")}</li>,
      blockquote: ({ children }) => <blockquote>{transformChildren(children, "bq")}</blockquote>,
      td: ({ children }) => <td>{transformChildren(children, "td")}</td>,
    };
  }, [nestedMatcher]);

  // 鼠标进度圈移动不应重新解析长规则原文；未打开的词条完全跳过 Markdown 解析。
  const body = useMemo(
    () =>
      open ? (
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
          {renderedDescription}
        </ReactMarkdown>
      ) : null,
    [open, renderedDescription, markdownComponents],
  );
  const scaling = useMemo(
    () =>
      open && extra ? (
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
          {scalingDescription}
        </ReactMarkdown>
      ) : null,
    [open, extra, scalingDescription, markdownComponents],
  );

  const updatePointer = (event) => {
    if (event.pointerType === "touch") return;
    event.stopPropagation();
    controller.enter(tooltipId, parentId);
    const activeLayers = controller.getLayers();
    const top = activeLayers[activeLayers.length - 1];
    if (!top || top.id !== tooltipId || top.phase !== "preview") return;
    setPointer({
      x: Math.min(event.clientX + 14, window.innerWidth - 20),
      y: Math.min(event.clientY + 16, window.innerHeight - 20),
    });
  };
  const enter = (event) => {
    if (event.pointerType === "touch") return;
    event.stopPropagation();
    keyboardPinRef.current = false;
    controller.enter(tooltipId, parentId);
    updatePointer(event);
  };
  const leave = (event) => {
    event?.stopPropagation?.();
    setPointer(null);
    controller.leave(tooltipId);
  };
  const close = () => {
    setPointer(null);
    controller.close(tooltipId);
    // 返回触发词的键盘焦点不能立即重新打开刚关闭的窗口。
    ignoreFocusRef.current = true;
    triggerRef.current?.focus?.({ preventScroll: true });
    queueMicrotask(() => {
      ignoreFocusRef.current = false;
    });
  };

  useEffect(() => {
    if (!hasDescription) controller.close(tooltipId);
    return () => controller.close(tooltipId);
  }, [tooltipId, hasDescription]);

  useLayoutEffect(() => {
    if (!open || !hasDescription) return undefined;
    const place = () => {
      const anchor = triggerRef.current;
      const popup = popupRef.current;
      if (!anchor || !popup) return;
      const rect = anchor.getBoundingClientRect();
      const width = popup.offsetWidth;
      const height = popup.offsetHeight;
      let left;
      let top;
      if (pinned && positionRef.current) {
        ({ left, top } = positionRef.current);
      } else if (depth > 0 && parentPopupRef?.current) {
        const pRect = parentPopupRef.current.getBoundingClientRect();
        const gap = 10;
        const fitsRight = pRect.right + gap + width <= window.innerWidth - 12;
        const fitsLeft = pRect.left - gap - width >= 12;
        if (fitsRight) {
          left = pRect.right + gap;
          top = rect.top - 12;
        } else if (fitsLeft) {
          left = pRect.left - gap - width;
          top = rect.top - 12;
        } else {
          left = pRect.left + 16;
          top = rect.bottom + 8;
        }
      } else {
        left = rect.left;
        const below = rect.bottom + 8;
        top = below + height <= window.innerHeight - 12 ? below : rect.top - height - 8;
      }
      left = Math.max(12, Math.min(left, window.innerWidth - width - 12));
      top = Math.max(12, Math.min(top, window.innerHeight - height - 12));
      positionRef.current = { left, top };
      Object.assign(popup.style, { left: `${left}px`, top: `${top}px` });
    };
    place();
    if (pinned && keyboardPinRef.current) {
      keyboardPinRef.current = false;
      closeRef.current?.focus();
    }
    const observer = new ResizeObserver(place);
    observer.observe(popupRef.current);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, pinned, hasDescription, description, extra, depth, parentPopupRef]);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event) => {
      const targetEl = event.target instanceof Element ? event.target : null;
      const clickedTooltip = targetEl?.closest?.("[data-tooltip-depth]");
      if (clickedTooltip) {
        const clickedDepth = Number(clickedTooltip.getAttribute("data-tooltip-depth") || 0);
        if (clickedDepth >= depth) return;
      }
      if (!triggerRef.current?.contains(event.target) && !popupRef.current?.contains(event.target)) {
        controller.dismissPreview(tooltipId);
      }
    };
    const escape = (event) => {
      if (!isTopLayer || event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      setPointer(null);
      controller.close(tooltipId);
      ignoreFocusRef.current = true;
      triggerRef.current?.focus?.({ preventScroll: true });
      queueMicrotask(() => {
        ignoreFocusRef.current = false;
      });
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape, true);
    };
  }, [open, isTopLayer, tooltipId, depth]);

  if (!hasDescription) return <span className={className || undefined}>{label}</span>;
  const triggerClassName = ["description-trigger", className].filter(Boolean).join(" ");
  const TriggerTag = insideButton ? "span" : "button";

  const childLayerContext = {
    parentId: tooltipId,
    depth: depth + 1,
    parentPopupRef: popupRef,
    ancestryLabels: nextAncestry,
  };

  const relatedSpellTip = relatedHeaderSpell
    ? getSpellTooltipProps(relatedHeaderSpell, relatedHeaderSpell.name_display || relatedHeaderSpell.name)
    : null;

  const depthPrefix = depth > 0 ? `第 ${depth + 1} 层 · ` : "";

  return (
    <>
      <TriggerTag
        type={insideButton ? undefined : "button"}
        className={triggerClassName}
        ref={triggerRef}
        aria-describedby={open && !pinned ? tooltipId : undefined}
        aria-controls={open ? tooltipId : undefined}
        aria-expanded={insideButton ? undefined : open}
        aria-haspopup={insideButton ? undefined : "dialog"}
        onPointerEnter={enter}
        onPointerMove={updatePointer}
        onPointerLeave={leave}
        onPointerDown={(event) => {
          pointerTypeRef.current = event.pointerType;
        }}
        onFocus={
          insideButton
            ? undefined
            : () => {
                if (!ignoreFocusRef.current) {
                  const top = controller.getLayers().slice(-1)[0];
                  if (top?.id !== tooltipId) setPointer(null);
                  controller.focus(tooltipId, parentId);
                }
              }
        }
        onBlur={
          insideButton
            ? undefined
            : (event) => {
                if (!popupRef.current?.contains(event.relatedTarget) && !activePointer) {
                  controller.dismissPreview(tooltipId);
                }
              }
        }
        onClick={(event) => {
          if (insideButton) {
            if (pointerTypeRef.current === "touch") {
              event.stopPropagation();
              controller.pin(tooltipId, parentId);
            } else {
              controller.enter(tooltipId, parentId);
            }
            return;
          }
          event.stopPropagation();
          if (event.detail === 0 || pointerTypeRef.current === "touch") {
            keyboardPinRef.current = event.detail === 0;
            controller.pin(tooltipId, parentId);
          } else {
            controller.enter(tooltipId, parentId);
          }
        }}
      >
        {label}
      </TriggerTag>
      {open &&
        createPortal(
          <TooltipLayerContext.Provider value={childLayerContext}>
            <div
              className={`description-tooltip ${pinned ? "is-pinned" : "is-preview"} ${depth > 0 ? "is-nested" : ""}`}
              id={tooltipId}
              data-tooltip-depth={depth}
              style={{ zIndex: 1000 + depth * 10 }}
              role={pinned ? "dialog" : "tooltip"}
              aria-label={pinned ? `${label}说明` : undefined}
              ref={popupRef}
              onPointerEnter={enter}
              onPointerMove={updatePointer}
              onPointerLeave={leave}
              onClick={(event) => event.stopPropagation()}
            >
              <div className="description-tooltip-header">
                <div>
                  <strong className="description-tooltip-title">{label}</strong>
                  <span className="description-tooltip-mode">
                    {pinned
                      ? `${depthPrefix}已固定`
                      : activePointer
                        ? `${depthPrefix}悬停 1.5 秒固定`
                        : `${depthPrefix}按回车固定`}
                  </span>
                </div>
                <button
                  type="button"
                  className="description-tooltip-close"
                  ref={closeRef}
                  aria-label="关闭说明"
                  onClick={(event) => {
                    event.stopPropagation();
                    close();
                  }}
                >
                  ×
                </button>
              </div>
              <div className="description-tooltip-scroll">
                {metadata.length > 0 && (
                  <div className="description-tooltip-meta">{metadata.filter(Boolean).join(" · ")}</div>
                )}
                {relatedSpellTip && relatedSpellTip.description && (
                  <div className="description-tooltip-related">
                    <span className="description-tooltip-related-label">法术面板</span>
                    <DescriptionTooltip
                      label={`《${relatedSpellTip.label}》`}
                      description={relatedSpellTip.description}
                      metadata={relatedSpellTip.metadata}
                      extra={relatedSpellTip.extra}
                      className="nested-spell-trigger"
                    />
                    {relatedSpellTip.metadata?.slice(0, 2).length > 0 && (
                      <small className="description-tooltip-related-meta">
                        {relatedSpellTip.metadata.slice(0, 2).join(" · ")}
                      </small>
                    )}
                  </div>
                )}
                <div className="description-tooltip-body">{body}</div>
                {extra && (
                  <div className="description-tooltip-extra">
                    <strong>{scalingLabel}</strong>
                    {scaling}
                  </div>
                )}
              </div>
            </div>
            {isTopLayer && !pinned && activePointer && (
              <span
                className="description-cursor-spinner"
                aria-hidden="true"
                style={{ left: activePointer.x, top: activePointer.y, zIndex: 1005 + depth * 10 }}
              />
            )}
          </TooltipLayerContext.Provider>,
          document.body,
        )}
    </>
  );
}
