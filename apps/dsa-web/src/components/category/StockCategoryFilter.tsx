import React, { useState } from 'react';
import { Layers, SlidersHorizontal, Sparkles, Tag as TagIcon, TrendingUp, TrendingDown } from 'lucide-react';
import { Popover } from '../common';
import type { CategoryInsightItem, StockCategoryItem, CategoryTrendItem } from '../../types/stockCategory';
import { DEFAULT_CATEGORY_TRENDS } from '../../utils/stockCategoryHelper';
import { Tooltip } from '../common';

interface StockCategoryFilterProps {
  categories: StockCategoryItem[];
  selectedCategory: string; // 'all' 或具体 category_code
  onSelectCategory: (code: string) => void;
  categoryCounts?: Record<string, number>;
  totalCount?: number;
  // 板块涨跌态势字典
  trends?: Record<string, CategoryTrendItem>;
  // 二级标签筛选（概念标签/自定义标签）
  availableSubTags?: string[];
  selectedSubTags?: string[];
  onToggleSubTag?: (tag: string) => void;
  // 分类行情概览雷达数据
  insights?: CategoryInsightItem[];
  onOpenManager?: () => void;
  className?: string;
}

export const StockCategoryFilter: React.FC<StockCategoryFilterProps> = ({
  categories = [],
  selectedCategory = 'all',
  onSelectCategory,
  categoryCounts = {},
  totalCount,
  trends = {},
  availableSubTags = [],
  selectedSubTags = [],
  onToggleSubTag,
  insights = [],
  onOpenManager,
  className = '',
}) => {
  const [showSubTags, setShowSubTags] = useState(false);

  // 安全提取数组，坚决防御非数组或异常数据结构
  const safeCategories = Array.isArray(categories) ? categories : [];
  const safeInsights = Array.isArray(insights) ? insights : [];
  const safeSubTags = Array.isArray(availableSubTags) ? availableSubTags : [];
  const safeSelectedSubTags = Array.isArray(selectedSubTags) ? selectedSubTags : [];
  const safeCategoryCounts = categoryCounts && typeof categoryCounts === 'object' ? categoryCounts : {};

  // 构造 code -> insight 映射
  const insightMap = new Map<string, CategoryInsightItem>();
  safeInsights.forEach((i) => {
    if (i && i.category_code) {
      insightMap.set(i.category_code, i);
    }
  });

  // 渲染分类行情雷达浮窗内容
  const renderInsightPopover = (cat: StockCategoryItem) => {
    if (!cat) return null;
    const insight = insightMap.get(cat.code);
    if (!insight) {
      return (
        <div className="p-1 text-xs text-secondary-text max-w-[200px]">
          <div className="font-semibold text-foreground">{cat.name} ({cat.code})</div>
          <div className="text-[11px] text-muted-text mt-1">{cat.description || '暂无分类描述'}</div>
        </div>
      );
    }

    const isAvgUp = insight.avg_change_pct > 0;
    const isAvgDown = insight.avg_change_pct < 0;

    const trend = trends?.[cat.code] || DEFAULT_CATEGORY_TRENDS[cat.code];

    return (
      <div className="p-1 text-xs space-y-2 max-w-[260px] text-foreground">
        <div className="flex items-center justify-between border-b border-border/40 pb-1.5">
          <div className="flex items-center gap-1.5 font-semibold">
            <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: cat.color }} />
            <span>{cat.name} 板块概览</span>
          </div>
          <span className="text-[10px] text-muted-text">{insight.stock_count} 只标的</span>
        </div>

        {/* 全球联动趋势态势 */}
        {trend && (
          <div className="p-1.5 rounded bg-amber-500/10 border border-amber-500/25 space-y-1">
            <div className="flex items-center justify-between">
              <span className="text-[10.5px] font-bold text-amber-600 dark:text-amber-400">大盘与外围联动</span>
              <span className="text-[10px] font-bold px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-500">
                {trend.trend_label}
              </span>
            </div>
            {trend.trend_reason && (
              <div className="text-[10px] text-secondary-text leading-tight">
                {trend.trend_reason}
              </div>
            )}
          </div>
        )}

        {/* 行情涨跌指标 */}
        <div className="grid grid-cols-2 gap-2 bg-muted/20 p-1.5 rounded">
          <div>
            <div className="text-[10px] text-muted-text">平均涨跌</div>
            <div
              className={`text-xs font-semibold font-mono flex items-center gap-0.5 ${
                isAvgUp ? 'text-emerald-500' : isAvgDown ? 'text-rose-500' : 'text-muted-text'
              }`}
            >
              {isAvgUp ? <TrendingUp className="w-3 h-3" /> : isAvgDown ? <TrendingDown className="w-3 h-3" /> : null}
              {insight.avg_change_pct > 0 ? `+${insight.avg_change_pct}%` : `${insight.avg_change_pct}%`}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-muted-text">涨/跌家数</div>
            <div className="text-xs font-medium font-mono">
              <span className="text-emerald-500">{insight.up_count}</span>
              <span className="text-muted-text mx-0.5">/</span>
              <span className="text-rose-500">{insight.down_count}</span>
            </div>
          </div>
        </div>

        {/* 领涨强势股 */}
        {insight.strong_stocks && Array.isArray(insight.strong_stocks) && insight.strong_stocks.length > 0 && (
          <div className="space-y-1">
            <div className="text-[10px] text-muted-text font-medium">板块领涨标的：</div>
            <div className="space-y-0.5">
              {insight.strong_stocks.map((st) => (
                <div key={st.code} className="flex items-center justify-between text-[11px]">
                  <span className="text-foreground">{st.name}</span>
                  <span className="font-mono text-emerald-500 font-medium">+{st.change_pct}%</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div className={`space-y-1.5 ${className}`}>
      {/* 1. 一级主分类筛选条：自动换行平铺全显示，不使用横向滚动 */}
      <div
        data-testid="stock-category-filter-bar"
        className="flex flex-wrap items-center gap-1.5 py-1 px-0.5"
      >
        {/* "全部" 选项 */}
        <button
          type="button"
          data-testid="category-filter-all"
          onClick={() => onSelectCategory('all')}
          className={`relative flex items-center gap-1.5 pl-2 pr-3 py-1.5 rounded-lg text-xs font-medium transition-all duration-200 shrink-0 border ${
            selectedCategory === 'all'
              ? 'bg-primary text-primary-foreground border-primary shadow-md scale-[1.02]'
              : 'bg-surface/80 hover:bg-surface border-border/60 text-secondary-text hover:text-foreground'
          }`}
        >
          <Layers className="w-3.5 h-3.5 opacity-80" />
          <span className="tracking-wide">全部</span>
          {typeof totalCount === 'number' && (
            <span
              className={`absolute -top-1.5 -right-1.5 text-[9px] min-w-[16px] h-[16px] px-1 flex items-center justify-center rounded-full font-bold shadow-sm border ${
                selectedCategory === 'all'
                  ? 'bg-white text-primary border-transparent'
                  : 'bg-primary text-primary-foreground border-primary'
              }`}
            >
              {totalCount}
            </span>
          )}
        </button>

        {/* 各个主分类标签 */}
        {safeCategories.map((cat) => {
          if (!cat || !cat.code) return null;
          const isSelected = selectedCategory === cat.code;
          const count = safeCategoryCounts[cat.code] ?? cat.stock_count ?? 0;
          const trend = trends?.[cat.code] || DEFAULT_CATEGORY_TRENDS[cat.code];

          const btn = (
            <button
              type="button"
              data-testid={`category-filter-${cat.code}`}
              onClick={() => onSelectCategory(cat.code)}
              className={`relative flex items-center gap-1.5 pl-2 pr-3 py-1.5 rounded-lg text-xs font-medium transition-all duration-200 shrink-0 border ${
                isSelected
                  ? 'border-transparent text-white shadow-md font-semibold scale-[1.02]'
                  : 'bg-surface/80 hover:bg-surface border-border/60 text-secondary-text hover:text-foreground'
              }`}
              style={{
                backgroundColor: isSelected ? cat.color : undefined,
                borderColor: !isSelected ? `${cat.color}40` : undefined,
              }}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${isSelected ? 'bg-white' : ''}`}
                style={{ backgroundColor: isSelected ? '#ffffff' : cat.color }}
              />
              <span className="tracking-wide">{cat.name}</span>
              {trend && (
                <span
                  className="text-[14px] leading-none shrink-0 opacity-90"
                  aria-label={`${trend.trend_label}：${trend.trend_reason}`}
                >
                  {Array.from(trend.trend_label)[0]}
                </span>
              )}
              {count > 0 && (
                <span
                  className={`absolute -top-1.5 -right-1.5 text-[9px] min-w-[16px] h-[16px] px-1 flex items-center justify-center rounded-full font-bold shadow-sm border ${
                    isSelected 
                      ? 'bg-white border-transparent' 
                      : 'bg-primary text-primary-foreground border-primary'
                  }`}
                  style={isSelected ? { color: cat.color } : {}}
                >
                  {count}
                </span>
              )}
            </button>
          );

          return (
            <Popover key={cat.code} content={renderInsightPopover(cat)} trigger="hover" placement="bottom">
              {btn}
            </Popover>
          );
        })}

        {/* 题材概念/个性标签切换开关 */}
        {safeSubTags.length > 0 && (
          <button
            type="button"
            onClick={() => setShowSubTags(!showSubTags)}
            className={`flex items-center gap-1 px-2 py-1 rounded-lg text-xs border transition-colors shrink-0 ${
              showSubTags || safeSelectedSubTags.length > 0
                ? 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/30'
                : 'text-muted-text hover:text-foreground bg-surface/50 border-border/50'
            }`}
          >
            <TagIcon className="w-3 h-3" />
            <span className="text-[11px]">题材/标签</span>
            {safeSelectedSubTags.length > 0 && (
              <span className="w-1.5 h-1.5 rounded-full bg-amber-500 shrink-0" />
            )}
          </button>
        )}

        {/* 分类管理入口按钮 */}
        {onOpenManager && (
          <Tooltip content="管理分类体系与规则">
            <button
              type="button"
              data-testid="open-category-manager-btn"
              onClick={onOpenManager}
              className="flex items-center gap-1 px-2 py-1 rounded-lg text-xs text-muted-text hover:text-foreground hover:bg-surface border border-border/50 transition-colors shrink-0 ml-auto"
            >
              <SlidersHorizontal className="w-3 h-3" />
              <span className="text-[11px]">规则管理</span>
            </button>
          </Tooltip>
        )}
      </div>

      {/* 2. 二级题材概念与个性化标签过滤条：自动换行平铺全显示 */}
      {showSubTags && safeSubTags.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 py-1 px-1 bg-muted/20 rounded-lg border border-border/40 animate-fadeIn">
          <div className="flex items-center gap-1 text-[11px] text-muted-text shrink-0 mr-1">
            <Sparkles className="w-3 h-3 text-amber-500" />
            <span>精选题材：</span>
          </div>
          {safeSubTags.map((tag) => {
            const isSelected = safeSelectedSubTags.includes(tag);
            return (
              <button
                key={tag}
                type="button"
                onClick={() => onToggleSubTag?.(tag)}
                className={`text-[10px] px-2 py-0.5 rounded-full font-medium transition-all shrink-0 border ${
                  isSelected
                    ? 'bg-amber-500 text-white border-amber-500 shadow-xs'
                    : 'bg-surface/80 text-secondary-text hover:text-foreground border-border/60 hover:bg-surface'
                }`}
              >
                {isSelected ? `✓ ${tag}` : tag}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
