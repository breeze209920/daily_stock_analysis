import React, { useState } from 'react';
import { Layers, SlidersHorizontal, Sparkles, Tag as TagIcon, TrendingUp, TrendingDown } from 'lucide-react';
import { Popover } from '../common';
import type { CategoryInsightItem, StockCategoryItem, CategoryTrendItem } from '../../types/stockCategory';
import { DEFAULT_CATEGORY_TRENDS } from '../../utils/stockCategoryHelper';
import { MOMENTUM_TONE_TEXT, formatSignedPct, momentumTone } from '../../utils/categoryMomentum';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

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
  /** 全市场当日平均涨跌（%），用于「全部」chip 的实时口径；缺省时不显示 */
  marketAvgChangePct?: number | null;
  onOpenManager?: () => void;
  /** 次级动作行右侧的附加控件（个股栏的排序下拉即挂在这里，与规则管理同一行） */
  trailing?: React.ReactNode;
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
  marketAvgChangePct = null,
  onOpenManager,
  trailing,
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
          <div className="text-labelToken text-muted-text mt-1">{cat.description || uiText('auto.components.72')}</div>
        </div>
      );
    }

    const isAvgUp = insight.avg_change_pct > 0;
    const isAvgDown = insight.avg_change_pct < 0;

    return (
      <div className="p-1 text-xs space-y-2 max-w-[260px] text-foreground">
        <div className="flex items-center justify-between border-b border-border/40 pb-1.5">
          <div className="flex items-center gap-1.5 font-semibold">
            <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: cat.color }} />
            <span>{cat.name} {uiText('auto.components.73')}</span>
          </div>
          <span className="text-caption text-muted-text">{insight.stock_count} {uiText('auto.components.74')}</span>
        </div>

        {/* 行情涨跌指标 */}
        <div className="grid grid-cols-2 gap-2 bg-muted/20 p-1.5 rounded">
          <div>
            <div className="text-caption text-muted-text">{uiText('auto.components.75')}</div>
            <div
              className={`text-xs font-semibold font-mono flex items-center gap-0.5 ${
                isAvgUp ? 'text-danger' : isAvgDown ? 'text-success' : 'text-muted-text'
              }`}
            >
              {isAvgUp ? <TrendingUp className="w-3 h-3" /> : isAvgDown ? <TrendingDown className="w-3 h-3" /> : null}
              {insight.avg_change_pct > 0 ? `+${insight.avg_change_pct}%` : `${insight.avg_change_pct}%`}
            </div>
          </div>
          <div>
            <div className="text-caption text-muted-text">{uiText('auto.components.76')}</div>
            <div className="text-xs font-medium font-mono">
              <span className="text-danger">{insight.up_count}</span>
              <span className="text-muted-text mx-0.5">/</span>
              <span className="text-success">{insight.down_count}</span>
            </div>
          </div>
        </div>

        {/* 领涨强势股 */}
        {insight.strong_stocks && Array.isArray(insight.strong_stocks) && insight.strong_stocks.length > 0 && (
          <div className="space-y-1">
            <div className="text-caption text-muted-text font-medium">{uiText('auto.components.77')}</div>
            <div className="space-y-0.5">
              {insight.strong_stocks.map((st) => (
                <div key={st.code} className="flex items-center justify-between text-labelToken">
                  <span className="text-foreground">{st.name}</span>
                  <span className={`font-mono font-medium ${st.change_pct >= 0 ? 'text-danger' : 'text-success'}`}>
                    {formatSignedPct(st.change_pct)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* 覆盖行业：与「行业热力图（势力图）」同一份数据，逐条对上，红涨绿跌 */}
        {Array.isArray(insight.matched_industries) && insight.matched_industries.length > 0 && (
          <div className="space-y-1 border-t border-border/40 pt-1.5">
            <div className="text-caption text-muted-text font-medium">{uiText('auto.components.78')}</div>
            <div className="space-y-0.5">
              {insight.matched_industries.map((row) => (
                <div key={row.name} className="flex items-center justify-between text-labelToken">
                  <span className="min-w-0 truncate text-foreground">{row.name}</span>
                  <span className={`ml-2 shrink-0 font-mono font-medium ${row.change_pct >= 0 ? 'text-danger' : 'text-success'}`}>
                    {formatSignedPct(row.change_pct)}
                  </span>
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
      {/* 1. 一级分类筛选条：单行横向滚动。
          2026-10-11 改：原先「自动换行平铺全显示」在分类变多（现 10 个 + 全部 + 题材 + 规则管理）
          后会折成 4~6 行，把个股列表整段挤下去；改成单行滚动后高度恒定、不随分类增减跳动。
          每枚 chip 直接给当日实时涨跌（与「行业热力图」同源，A 股口径：红涨绿跌）。 */}
      <div
        data-testid="stock-category-filter-bar"
        className="grid grid-cols-[repeat(auto-fill,minmax(76px,1fr))] gap-1 px-0.5 py-1"
      >
        {/* "全部" 选项 */}
        <button
          type="button"
          data-testid="category-filter-all"
          onClick={() => onSelectCategory('all')}
          className={`relative flex min-w-0 flex-col gap-0.5 rounded-lg border px-1.5 py-1 text-left font-medium transition-all duration-200 ${
            selectedCategory === 'all'
              ? 'bg-primary text-primary-foreground border-primary shadow-md'
              : 'bg-surface/80 hover:bg-surface border-border/60 text-secondary-text hover:text-foreground'
          }`}
        >
          <span className="flex min-w-0 items-center gap-1">
            <Layers className="h-3 w-3 shrink-0 opacity-80" />
            <span className="truncate text-captionHalfToken tracking-wide">{uiText('auto.components.79')}</span>
          </span>
          <span
            data-testid="category-momentum-all"
            className={`truncate font-mono text-caption font-bold leading-none ${
              selectedCategory === 'all' ? 'text-white/90' : MOMENTUM_TONE_TEXT[momentumTone(marketAvgChangePct)]
            }`}
            aria-label={marketAvgChangePct != null ? `全市场当日平均涨跌 ${formatSignedPct(marketAvgChangePct)}` : uiText('auto.components.2472')}
          >
            {marketAvgChangePct != null ? formatSignedPct(marketAvgChangePct) : '—'}
          </span>
          {typeof totalCount === 'number' && (
            <span
              className={`absolute -top-1.5 -right-1.5 text-microToken min-w-[16px] h-[16px] px-1 flex items-center justify-center rounded-full font-bold shadow-sm border ${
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
          // 当日实时势力（行业热力图折算）；无数据时回退到静态 trend 标签，绝不编造行情
          const liveInsight = insightMap.get(cat.code);
          const liveChangePct = liveInsight ? liveInsight.avg_change_pct : null;
          const liveTone = momentumTone(liveChangePct);

          const btn = (
            <button
              type="button"
              data-testid={`category-filter-${cat.code}`}
              onClick={() => onSelectCategory(cat.code)}
              className={`relative flex min-w-0 flex-col gap-0.5 rounded-lg border px-1.5 py-1 text-left font-medium transition-all duration-200 ${
                isSelected
                  ? 'border-transparent text-white shadow-md font-semibold'
                  : 'bg-surface/80 hover:bg-surface border-border/60 text-secondary-text hover:text-foreground'
              }`}
              style={{
                backgroundColor: isSelected ? cat.color : undefined,
                borderColor: !isSelected ? `${cat.color}40` : undefined,
              }}
            >
              {/* 上行：分类名（+分类色点）；下行：当日实时涨跌。两行结构让同一列宽下名称再长也不挤压涨跌 */}
              <span className="flex min-w-0 items-center gap-1">
                <span
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${isSelected ? 'bg-white' : ''}`}
                  style={{ backgroundColor: isSelected ? palette('white-08') : cat.color }}
                />
                <span className="truncate text-captionHalfToken tracking-wide">{cat.name}</span>
              </span>
              {liveChangePct != null ? (
                <span
                  data-testid={`category-momentum-${cat.code}`}
                  className={`truncate font-mono text-caption font-bold leading-none ${
                    isSelected ? 'text-white/90' : MOMENTUM_TONE_TEXT[liveTone]
                  }`}
                  aria-label={`${cat.name} 当日 ${formatSignedPct(liveChangePct)}，涨 ${liveInsight?.up_count ?? 0} / 跌 ${liveInsight?.down_count ?? 0}`}
                >
                  {formatSignedPct(liveChangePct)}
                </span>
              ) : trend ? (
                <span
                  className={`truncate text-caption leading-none ${isSelected ? 'text-white/90' : 'opacity-90'}`}
                  aria-label={`${trend.trend_label}：${trend.trend_reason}`}
                >
                  {trend.trend_label}
                </span>
              ) : (
                <span className="truncate text-caption leading-none text-muted-text">—</span>
              )}
              {count > 0 && (
                <span
                  className={`absolute -top-1.5 -right-1.5 text-microToken min-w-[16px] h-[16px] px-1 flex items-center justify-center rounded-full font-bold shadow-sm border ${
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
      </div>

      {/* 次级动作：题材/标签（左）+ 规则管理（右）。独立成行，不占分类网格的格子
          （否则会出现「最后一格孤零零占一行」的残行）。 */}
      <div className="flex items-center justify-between gap-1.5 px-0.5">
        {/* 题材概念/个性标签切换开关 */}
        {safeSubTags.length > 0 && (
          <button
            type="button"
            onClick={() => setShowSubTags(!showSubTags)}
            className={`flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-colors shrink-0 ${
              showSubTags || safeSelectedSubTags.length > 0
                ? 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/30'
                : 'text-muted-text hover:text-foreground bg-surface/50 border-border/50'
            }`}
          >
            <TagIcon className="w-3 h-3" />
            <span className="text-labelToken">{uiText('auto.components.80')}</span>
            {safeSelectedSubTags.length > 0 && (
              <span className="w-1.5 h-1.5 rounded-full bg-amber-500 shrink-0" />
            )}
          </button>
        )}

        {/* 分类管理入口按钮 + 宿主附加控件（排序下拉），同一行右对齐 */}
        {(onOpenManager || trailing) && (
          <div className="flex shrink-0 items-center gap-1.5">
            {onOpenManager && (
              <Tooltip content={uiText('auto.components.81')}>
                <button
                  type="button"
                  data-testid="open-category-manager-btn"
                  onClick={onOpenManager}
                  aria-label={uiText('auto.components.82')}
                  className="flex items-center justify-center rounded-lg border border-border/50 p-1.5 text-muted-text transition-colors shrink-0 hover:bg-surface hover:text-foreground"
                >
                  <SlidersHorizontal className="w-3.5 h-3.5" />
                </button>
              </Tooltip>
            )}
            {trailing}
          </div>
        )}
      </div>

      {/* 2. 二级题材概念与个性化标签过滤条：自动换行平铺全显示 */}
      {showSubTags && safeSubTags.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 py-1 px-1 bg-muted/20 rounded-lg border border-border/40 animate-fadeIn">
          <div className="flex items-center gap-1 text-labelToken text-muted-text shrink-0 mr-1">
            <Sparkles className="w-3 h-3 text-amber-500" />
            <span>{uiText('auto.components.83')}</span>
          </div>
          {safeSubTags.map((tag) => {
            const isSelected = safeSelectedSubTags.includes(tag);
            return (
              <button
                key={tag}
                type="button"
                onClick={() => onToggleSubTag?.(tag)}
                className={`text-caption px-2 py-0.5 rounded-full font-medium transition-all shrink-0 border ${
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
