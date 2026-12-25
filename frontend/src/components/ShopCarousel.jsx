import React, { useMemo, useState } from "react";
import DescriptionTooltip from "../DescriptionTooltip";
import {
  choiceClassName,
  formatGoldLine,
  localizeEquipmentType,
} from "../dndLabels";
import { getWeaponPropertyTooltip } from "../dndGlossary";

export function ChoiceButton({ selected = false, disabled = false, className = "", children, ...props }) {
  return (
    <button
      type="button"
      className={choiceClassName("class-card", selected, disabled, className)}
      aria-pressed={selected}
      disabled={disabled}
      {...props}
    >
      {children}
    </button>
  );
}

export function SpellChoiceButton({ selected = false, disabled = false, className = "", children, ...props }) {
  return (
    <button
      type="button"
      className={choiceClassName("spell-card", selected, disabled, className)}
      aria-pressed={selected}
      disabled={disabled}
      {...props}
    >
      {children}
    </button>
  );
}

const SHOP_CATEGORY_LABELS = {
  all: "全部商品",
  weapon: "武器",
  armor: "护甲与盾",
  gear: "冒险装备",
  consumable_group: "药水与消耗品",
  pack: "冒险套组",
  focus: "法器",
  tool: "工具与乐器",
  ammo: "弹药",
  book_clothing: "典籍与服饰",
};

function resolveCategoryGroup(type) {
  if (type === "potion" || type === "consumable" || type === "scroll") return "consumable_group";
  if (type === "book" || type === "clothing") return "book_clothing";
  return SHOP_CATEGORY_LABELS[type] ? type : "gear";
}

function renderItemStatBadges(item) {
  const badges = [];
  if (Number(item.bundle_size || 1) > 1) {
    badges.push({ key: "bundle", text: `每份 ${item.bundle_size}` });
  }
  if (item.damage_die) {
    const dmgType = item.damage_type_display || item.damage_type || "";
    badges.push({ key: "dmg", text: `${item.damage_die}${dmgType ? ` ${dmgType}` : ""}` });
  }
  if (item.healing_expression) {
    badges.push({ key: "heal", text: `恢复 ${item.healing_expression}` });
  }
  if (item.damage_expression && !item.damage_die) {
    const dmgType = item.damage_type_display || item.damage_type || "";
    badges.push({ key: "throw-dmg", text: `${item.damage_expression}${dmgType ? ` ${dmgType}` : ""}` });
  }
  if (item.armor_class_bonus) {
    const kindMap = { light: "轻甲", medium: "中甲", heavy: "重甲", shield: "盾牌" };
    const prefix = kindMap[item.armor_kind] ? `${kindMap[item.armor_kind]} · ` : "";
    const acText =
      item.armor_kind === "shield"
        ? `AC +${item.armor_class_bonus}`
        : item.armor_kind === "heavy"
          ? `AC ${10 + Number(item.armor_class_bonus)}`
          : item.armor_kind === "medium"
            ? `AC ${10 + Number(item.armor_class_bonus)}+敏捷(上限2)`
            : `AC ${10 + Number(item.armor_class_bonus)}+敏捷`;
    badges.push({ key: "ac", text: `${prefix}${acText}` });
  }
  return badges;
}

export function EquipmentShopWorkbench({
  items = [],
  quantities = {},
  onQuantityChange,
  onClearCart,
  budgetGp = 0,
  spentGp = 0,
  remainingGp = 0,
  pendingItem,
  hasPendingItem = false,
  pendingTouched = false,
  onUpdatePendingItem,
}) {
  const [activeCategory, setActiveCategory] = useState("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [onlyAffordable, setOnlyAffordable] = useState(false);
  const [onlySelected, setOnlySelected] = useState(false);

  const purchasedEntries = useMemo(() => {
    const byId = Object.fromEntries(items.map((item) => [item.id, item]));
    return Object.entries(quantities || {})
      .filter(([, qty]) => Number(qty) > 0)
      .map(([itemId, qty]) => {
        const item = byId[itemId];
        if (!item) return null;
        const quantity = Number(qty);
        const unitCost = Number(item.cost_gp || 0);
        return {
          item,
          quantity,
          unitCost,
          subtotalGp: unitCost * quantity,
          totalUnits: quantity * Number(item.bundle_size || 1),
        };
      })
      .filter(Boolean);
  }, [items, quantities]);

  const categoryStats = useMemo(() => {
    const order = [
      "all",
      "weapon",
      "armor",
      "gear",
      "consumable_group",
      "pack",
      "focus",
      "tool",
      "ammo",
      "book_clothing",
    ];
    const counts = Object.fromEntries(order.map((key) => [key, { total: 0, selectedKinds: 0 }]));
    for (const item of items) {
      const cat = resolveCategoryGroup(item.type);
      counts.all.total += 1;
      if (counts[cat]) counts[cat].total += 1;
      if (Number(quantities?.[item.id] || 0) > 0) {
        counts.all.selectedKinds += 1;
        if (counts[cat]) counts[cat].selectedKinds += 1;
      }
    }
    return order
      .filter((key) => key === "all" || counts[key].total > 0)
      .map((key) => ({
        key,
        label: SHOP_CATEGORY_LABELS[key] || key,
        total: counts[key].total,
        selectedKinds: counts[key].selectedKinds,
      }));
  }, [items, quantities]);

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return items.filter((item) => {
      const quantity = Number(quantities?.[item.id] || 0);
      if (activeCategory !== "all" && resolveCategoryGroup(item.type) !== activeCategory) {
        return false;
      }
      if (onlySelected && quantity <= 0) return false;
      if (onlyAffordable && Number(item.cost_gp || 0) > remainingGp && quantity <= 0) {
        return false;
      }
      if (!q) return true;
      const haystack = [
        item.name_display,
        item.name,
        item.type_display,
        localizeEquipmentType(item.type),
        item.damage_die,
        item.damage_type_display,
        item.description_display,
        item.description,
        ...(item.properties_display || item.properties || []),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [items, quantities, activeCategory, onlySelected, onlyAffordable, remainingGp, searchQuery]);

  const totalPurchasedStacks = purchasedEntries.length + (hasPendingItem ? 1 : 0);
  const totalPurchasedPieces = purchasedEntries.reduce((sum, entry) => sum + entry.quantity, 0);
  const spentRatio = budgetGp > 0 ? Math.min(100, Math.max(0, Math.round((spentGp / budgetGp) * 100))) : 0;
  const isOverBudget = remainingGp < 0;

  return (
    <div className="outfitter-shell">
      <div className={`budget-ledger-bar ${isOverBudget ? "is-over" : ""}`} role="status" aria-live="polite">
        <div className="budget-ledger-metrics">
          <div className="budget-metric">
            <span>起始总预算</span>
            <strong>{formatGoldLine(budgetGp)}</strong>
          </div>
          <div className="budget-metric">
            <span>已购花费</span>
            <strong>{formatGoldLine(spentGp)}</strong>
          </div>
          <div className={`budget-metric is-highlight ${isOverBudget ? "is-danger" : ""}`}>
            <span>{isOverBudget ? "超出预算" : "当前剩余金币"}</span>
            <strong>{isOverBudget ? `-${formatGoldLine(Math.abs(remainingGp))}` : formatGoldLine(remainingGp)}</strong>
          </div>
        </div>
        <div className="budget-progress-wrap">
          <div className="budget-progress-track" aria-hidden="true">
            <div className="budget-progress-fill" style={{ width: `${spentRatio}%` }} />
          </div>
          <small className="budget-progress-note">
            {isOverBudget
              ? `已超支 ${Math.abs(remainingGp)} 金币，请减少商品或调低待定装备预留金币。`
              : `已选 ${totalPurchasedStacks} 类行装；未花完的 ${Math.max(0, remainingGp)} 金币将在开局时自动装入角色钱袋。`}
          </small>
        </div>
      </div>

      <div className="shop-workbench">
        <section className="shop-catalog-pane" aria-label="起始行商目录">
          <div className="shop-toolbar">
            <div className="shop-search-row">
              <input
                type="search"
                className="shop-search-input"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="搜索装备名、伤害或词条（如：灵巧、治疗药水、提灯、1d8、工具）…"
                aria-label="搜索商店装备"
              />
              <div className="shop-quick-toggles">
                <button
                  type="button"
                  className={`shop-filter-chip ${onlyAffordable ? "active" : ""}`}
                  aria-pressed={onlyAffordable}
                  onClick={() => setOnlyAffordable((prev) => !prev)}
                >
                  仅看买得起
                </button>
                <button
                  type="button"
                  className={`shop-filter-chip ${onlySelected ? "active" : ""}`}
                  aria-pressed={onlySelected}
                  onClick={() => setOnlySelected((prev) => !prev)}
                >
                  仅看已购{purchasedEntries.length > 0 ? ` (${purchasedEntries.length})` : ""}
                </button>
              </div>
            </div>

            <div className="shop-category-tabs" role="tablist" aria-label="装备分类">
              {categoryStats.map((cat) => (
                <button
                  type="button"
                  role="tab"
                  key={cat.key}
                  aria-selected={activeCategory === cat.key}
                  className={`shop-category-tab ${activeCategory === cat.key ? "active" : ""}`}
                  onClick={() => setActiveCategory(cat.key)}
                >
                  <span>{cat.label}</span>
                  <small>{cat.total}</small>
                  {cat.selectedKinds > 0 && cat.key !== "all" && (
                    <em className="shop-tab-bought-badge">已选 {cat.selectedKinds}</em>
                  )}
                </button>
              ))}
            </div>
          </div>

          {filteredItems.length === 0 ? (
            <div className="shop-empty-state">
              <p>没有找到符合当前筛选条件的装备。</p>
              {(searchQuery || onlyAffordable || onlySelected || activeCategory !== "all") && (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setSearchQuery("");
                    setOnlyAffordable(false);
                    setOnlySelected(false);
                    setActiveCategory("all");
                  }}
                >
                  重置筛选条件
                </button>
              )}
            </div>
          ) : (
            <div className="shop-items-grid">
              {filteredItems.map((item) => {
                const itemName = item.name_display || item.name;
                const quantity = Number(quantities?.[item.id] || 0);
                const costGp = Number(item.cost_gp || 0);
                const canAffordMore = costGp <= remainingGp;
                const statBadges = renderItemStatBadges(item);
                const rawProps = item.properties || [];
                const displayProps = item.properties_display || rawProps;
                const typeLabel = item.type_display || localizeEquipmentType(item.type);

                return (
                  <article
                    key={item.id}
                    className={`shop-card shop-catalog-card ${quantity > 0 ? "selected" : ""} ${
                      !canAffordMore && quantity === 0 ? "is-unaffordable" : ""
                    }`}
                  >
                    <div className="shop-card-copy">
                      <div className="shop-card-title-row">
                        <div className="timeline-summary">
                          <DescriptionTooltip
                            label={itemName}
                            metadata={[typeLabel, formatGoldLine(costGp), ...statBadges.map((b) => b.text)]}
                            description={
                              item.description_display || item.description || item.notes_display || item.notes
                            }
                          />
                        </div>
                        <span className={`shop-price-tag ${!canAffordMore && quantity === 0 ? "muted" : ""}`}>
                          {costGp} 金币
                        </span>
                      </div>

                      <div className="shop-card-tags">
                        <span className="shop-meta-pill">{typeLabel}</span>
                        {statBadges.map((badge) => (
                          <span key={badge.key} className="shop-meta-pill is-stat">
                            {badge.text}
                          </span>
                        ))}
                        {rawProps.map((rawProp, idx) => {
                          const propInfo = getWeaponPropertyTooltip(displayProps[idx] || rawProp);
                          return (
                            <span key={`${item.id}-${rawProp}`} className="shop-meta-pill is-prop">
                              <DescriptionTooltip
                                label={propInfo.label}
                                metadata={propInfo.metadata}
                                description={propInfo.description}
                              />
                            </span>
                          );
                        })}
                      </div>

                      {quantity > 0 && (
                        <div className="shop-bought-indicator">
                          已购 ×{quantity}
                          {Number(item.bundle_size || 1) > 1 ? `（共 ${quantity * Number(item.bundle_size)} 件）` : ""}
                          {" · "}小计 {costGp * quantity} 金币
                        </div>
                      )}
                    </div>

                    <div className="quantity-stepper" aria-label={`${itemName}数量`}>
                      <button
                        type="button"
                        aria-label={`减少${itemName}数量`}
                        disabled={quantity === 0}
                        onClick={() => onQuantityChange(item.id, quantity - 1)}
                      >
                        −
                      </button>
                      <output aria-label={`${itemName}当前数量`}>{quantity}</output>
                      <button
                        type="button"
                        aria-label={`增加${itemName}数量`}
                        disabled={!canAffordMore}
                        title={!canAffordMore ? `剩余金币不足（需 ${costGp} 金币）` : `购买 ${itemName}`}
                        onClick={() => onQuantityChange(item.id, quantity + 1)}
                      >
                        +
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <aside className="shop-cart-pane" aria-label="已购行囊清单">
          <div className="shop-cart-card">
            <div className="shop-cart-header">
              <div>
                <h3>已购行囊清单</h3>
                <span className="shop-cart-subtitle">
                  {totalPurchasedStacks > 0
                    ? `共 ${totalPurchasedStacks} 类（${totalPurchasedPieces + (hasPendingItem ? Number(pendingItem?.quantity || 1) : 0)} 份）`
                    : "尚未选购任何物品"}
                </span>
              </div>
              {purchasedEntries.length > 0 && (
                <button type="button" className="mini-action" onClick={onClearCart}>
                  清空已购
                </button>
              )}
            </div>

            {purchasedEntries.length === 0 && !hasPendingItem ? (
              <div className="shop-cart-empty">
                <p>行囊还是空的。</p>
                <small>在左侧货架点击“+”即可添置装备；任何未花费的金币都会留在你的角色钱袋中。</small>
              </div>
            ) : (
              <div className="shop-cart-list">
                {purchasedEntries.map(({ item, quantity, unitCost, subtotalGp, totalUnits }) => {
                  const itemName = item.name_display || item.name;
                  const canAffordOneMore = unitCost <= remainingGp;
                  return (
                    <div key={item.id} className="shop-cart-item">
                      <div className="shop-cart-item-main">
                        <div className="shop-cart-item-title">
                          <DescriptionTooltip
                            label={itemName}
                            metadata={[
                              item.type_display || localizeEquipmentType(item.type),
                              `单价 ${unitCost} 金币`,
                            ]}
                            description={
                              item.description_display || item.description || item.notes_display || item.notes
                            }
                          />
                          {item.auto_equip && <span className="cart-equip-tag">自动装备</span>}
                        </div>
                        <div className="shop-cart-item-meta">
                          <span>
                            单价 {unitCost} 金币
                            {Number(item.bundle_size || 1) > 1 ? ` · 共 ${totalUnits} 件` : ""}
                          </span>
                          <strong>{subtotalGp} 金币</strong>
                        </div>
                      </div>
                      <div className="shop-cart-item-actions">
                        <div className="quantity-stepper is-compact">
                          <button
                            type="button"
                            aria-label={`减少${itemName}`}
                            onClick={() => onQuantityChange(item.id, quantity - 1)}
                          >
                            −
                          </button>
                          <output>{quantity}</output>
                          <button
                            type="button"
                            aria-label={`增加${itemName}`}
                            disabled={!canAffordOneMore}
                            title={!canAffordOneMore ? "剩余金币不足" : undefined}
                            onClick={() => onQuantityChange(item.id, quantity + 1)}
                          >
                            +
                          </button>
                        </div>
                        <button
                          type="button"
                          className="cart-remove-btn"
                          aria-label={`移除${itemName}`}
                          title="从行囊移除"
                          onClick={() => onQuantityChange(item.id, 0)}
                        >
                          ×
                        </button>
                      </div>
                    </div>
                  );
                })}

                {hasPendingItem && (
                  <div className="shop-cart-item is-pending">
                    <div className="shop-cart-item-main">
                      <div className="shop-cart-item-title">
                        <strong>{pendingItem.name}</strong>
                        <span className="cart-equip-tag">待 DM 裁定</span>
                      </div>
                      <div className="shop-cart-item-meta">
                        <span>数量 ×{pendingItem.quantity || 1}</span>
                        <strong>{Number(pendingItem.reserved_cost_gp || 0)} 金币</strong>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="cart-remove-btn"
                      aria-label="清除自定义待定装备"
                      title="清除待定装备"
                      onClick={() => {
                        onUpdatePendingItem("name", "");
                        onUpdatePendingItem("quantity", 1);
                        onUpdatePendingItem("reserved_cost_gp", 0);
                        onUpdatePendingItem("notes", "");
                      }}
                    >
                      ×
                    </button>
                  </div>
                )}
              </div>
            )}

            <div className="shop-cart-footer">
              <div className="shop-cart-footer-row">
                <span>商品与预留合计</span>
                <strong>{formatGoldLine(spentGp)}</strong>
              </div>
              <div className={`shop-cart-footer-row is-balance ${isOverBudget ? "is-danger" : ""}`}>
                <span>{isOverBudget ? "预算缺口" : "结余入袋金币"}</span>
                <strong>{formatGoldLine(remainingGp)}</strong>
              </div>
            </div>
          </div>

          <details className="pending-custom-disclosure" open={hasPendingItem || pendingTouched}>
            <summary>
              <span>自定义待定装备（可选）</span>
              <small>{hasPendingItem ? `已预留 ${pendingItem?.reserved_cost_gp || 0} 金币` : "家传信物 / 特殊行装"}</small>
            </summary>
            <div className="pending-custom-body">
              <div className="form-group">
                <label>名称</label>
                <input
                  value={pendingItem?.name || ""}
                  onChange={(e) => onUpdatePendingItem("name", e.target.value)}
                  placeholder="例如：家传短刃、破损怀表"
                />
              </div>
              <div className="dual-grid">
                <div className="form-group">
                  <label>数量</label>
                  <input
                    type="number"
                    min="1"
                    value={pendingItem?.quantity ?? 1}
                    onChange={(e) => onUpdatePendingItem("quantity", Number.parseInt(e.target.value || "1", 10))}
                  />
                </div>
                <div className="form-group">
                  <label>预留金币</label>
                  <input
                    type="number"
                    min="0"
                    value={pendingItem?.reserved_cost_gp ?? 0}
                    onChange={(e) =>
                      onUpdatePendingItem("reserved_cost_gp", Number.parseInt(e.target.value || "0", 10))
                    }
                  />
                </div>
              </div>
              <div className="form-group" style={{ marginBottom: 6 }}>
                <label>外观与设定说明</label>
                <input
                  value={pendingItem?.notes || ""}
                  onChange={(e) => onUpdatePendingItem("notes", e.target.value)}
                  placeholder="开局后由主持人裁定具体规则属性"
                />
              </div>
            </div>
          </details>
        </aside>
      </div>
    </div>
  );
}

export default EquipmentShopWorkbench;
