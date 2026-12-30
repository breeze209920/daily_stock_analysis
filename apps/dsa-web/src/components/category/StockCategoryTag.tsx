import React, { useState } from 'react';
import { Dropdown, message, Popover } from '../common';
type MenuProps = any;
import { User, HelpCircle, Check, ChevronDown, X, Tag as TagIcon, Sparkles } from 'lucide-react';
import type { StockCategoryTag as StockCategoryTagType, StockCategoryItem } from '../../types/stockCategory';
import { stockCategoryApi } from '../../api/stockCategory';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

// 常用推荐个性化标签
const PRESET_CUSTOM_TAGS = [
  '做T首选',
  '重点关注',
  '高股息',
  '次新股',
  '波段龙头',
  '机构重仓',
  '破位观察',
  '核心资产',
];

interface StockCategoryTagProps {
  tag?: StockCategoryTagType | null;
  stockCode?: string;
  stockName?: string;
  categoryCode?: string;
  categoryName?: string;
  categoryColor?: string;
  source?: string;
  confidence?: number;
  reason?: string | null;
  conceptTags?: string[];
  customTags?: string[];
  size?: 'xs' | 'sm' | 'md' | 'lg';
  showTooltip?: boolean;
  editable?: boolean;
  categories?: StockCategoryItem[];
  onCategoryChanged?: (newTag: StockCategoryTagType) => void;
  className?: string;
}

export const StockCategoryTag: React.FC<StockCategoryTagProps> = ({
  tag,
  stockCode,
  stockName,
  categoryCode,
  categoryName,
  categoryColor,
  source,
  confidence,
  reason,
  conceptTags,
  customTags,
  size = 'sm',
  showTooltip = true,
  editable = false,
  categories,
  onCategoryChanged,
  className = '',
}) => {
  const [loading, setLoading] = useState(false);
  const [isTagInputOpen, setIsTagInputOpen] = useState(false);
  const [customTagInput, setCustomTagInput] = useState('');

  // 安全提取分类名称（若为复合对象或 Python dict 字符串如 {'name': '汽车零部件'} 则自动解构）
  const parseSafeName = (rawName: any): string => {
    if (!rawName) return '未分类';
    if (typeof rawName === 'object' && rawName.name) return String(rawName.name);
    const str = String(rawName).trim();
    if (str.startsWith('{') && str.includes('name')) {
      const match = str.match(/['"]name['"]\s*:\s*['"]([^'"]+)['"]/);
      if (match && match[1]) return match[1];
    }
    return str.replace(/^['"]+|['"]+$/g, '');
  };

  const code = tag?.category_code || categoryCode || 'uncategorized';
  const name = parseSafeName(tag?.category_name || categoryName);
  const color = tag?.category_color || categoryColor || (code === 'uncategorized' ? palette('blue-34') : palette('violet-04'));
  const src = tag?.source || source || 'auto';
  const conf = tag?.confidence ?? confidence ?? (code === 'uncategorized' ? 0 : 1.0);
  const reasonText = tag?.reason || reason || '';
  const effectiveStockCode = tag?.stock_code || stockCode || '';
  const effectiveStockName = tag?.stock_name || stockName || '';
  const currentConceptTags = tag?.concept_tags || conceptTags || [];
  const currentCustomTags = tag?.custom_tags || customTags || [];
  const trendLabel = tag?.trend_label;
  const trendReason = tag?.trend_reason;
  const trendStatus = tag?.trend_status;

  const sizeClasses = {
    xs: 'text-caption px-1.5 py-0.5 rounded',
    sm: 'text-labelToken px-2 py-0.5 rounded-md font-medium',
    md: 'text-xs px-2.5 py-1 rounded-lg font-medium',
    lg: 'text-sm px-3 py-1.5 rounded-lg font-semibold',
  };

  const handleSelectCategory = async (newCatCode: string) => {
    if (!effectiveStockCode || newCatCode === code) return;
    try {
      setLoading(true);
      const res = await stockCategoryApi.setManualCategory({
        stock_code: effectiveStockCode,
        category_code: newCatCode,
        stock_name: effectiveStockName,
        reason: '用户手动修改分类',
      });
      message.success(`已将 ${effectiveStockName || effectiveStockCode} 分类修改为【${res.category_name}】`);
      onCategoryChanged?.(res);
    } catch (err: any) {
      message.error(err?.response?.data?.message || '修改分类失败');
    } finally {
      setLoading(false);
    }
  };

  // 添加或移除自定义标签
  const handleToggleCustomTag = async (tagName: string) => {
    if (!effectiveStockCode || !tagName.trim()) return;
    const cleanTag = tagName.trim();
    const isExist = currentCustomTags.includes(cleanTag);
    const newTags = isExist
      ? currentCustomTags.filter((t) => t !== cleanTag)
      : [...currentCustomTags, cleanTag];

    try {
      const res = await stockCategoryApi.updateCustomTags(effectiveStockCode, newTags);
      message.success(isExist ? `已移除标签「${cleanTag}」` : `已添加标签「${cleanTag}」`);
      onCategoryChanged?.(res);
      setCustomTagInput('');
    } catch (err: any) {
      message.error(err?.response?.data?.message || '更新自定义标签失败');
    }
  };

  // 下拉菜单项：切换主分类 + 自定义标签管理
  const menuItems: MenuProps['items'] = [
    ...(categories || []).map((cat) => ({
      key: `cat_${cat.code}`,
      label: (
        <div className="flex items-center justify-between gap-3 py-0.5">
          <div className="flex items-center gap-2">
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: cat.color }}
            />
            <span className="text-xs font-medium">{cat.name}</span>
          </div>
          {cat.code === code && <Check className="w-3.5 h-3.5 text-primary" />}
        </div>
      ),
      onClick: () => handleSelectCategory(cat.code),
    })),
    {
      type: 'divider',
    },
    {
      key: 'custom_tags_action',
      label: (
        <div
          className="flex items-center gap-1.5 text-xs text-primary py-0.5"
          onClick={(e) => {
            e.stopPropagation();
            setIsTagInputOpen(true);
          }}
        >
          <TagIcon className="w-3.5 h-3.5" />
          <span>{uiText('auto.components.93')}</span>
        </div>
      ),
    },
  ];

  // Tooltip / Popover 浮层内容
  const popoverContent = (
    <div className="max-w-[300px] p-1 text-xs space-y-2 text-foreground">
      <div className="flex items-center justify-between border-b border-border/40 pb-1.5">
        <div className="flex items-center gap-1.5 font-semibold">
          <span
            className="w-2.5 h-2.5 rounded-full"
            style={{ backgroundColor: color }}
          />
          <span>{name}</span>
          <span className="text-caption text-muted-text font-normal">({code})</span>
        </div>
        <span className="text-caption px-1.5 py-0.5 rounded bg-muted/50 text-muted-text">
          {src === 'manual' ? uiText('auto.components.94') : uiText('auto.components.95')}
        </span>
      </div>

      {/* 板块大盘与全球联动研判态势 */}
      {trendLabel && (
        <div className="p-2 rounded-lg bg-amber-500/10 border border-amber-500/25 space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-labelToken font-bold text-amber-600 dark:text-amber-400 flex items-center gap-1">
              <span>{uiText('auto.components.96')}</span>
            </span>
            <span className="text-labelToken font-bold px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-500">
              {trendLabel}
            </span>
          </div>
          {trendReason && (
            <p className="text-captionHalfToken leading-relaxed text-secondary-text">
              {trendReason}
            </p>
          )}
        </div>
      )}

      {effectiveStockCode && (
        <div className="text-labelToken text-muted-text">
          {uiText('auto.components.97')} <span className="font-mono text-foreground font-medium">{effectiveStockCode}</span>{' '}
          {effectiveStockName && <span className="text-foreground">({effectiveStockName})</span>}
        </div>
      )}

      {src === 'auto' && (
        <div className="flex items-center justify-between text-labelToken">
          <span className="text-muted-text">{uiText('auto.components.98')}</span>
          <span className="font-medium text-emerald-500">{Math.round(conf * 100)}%</span>
        </div>
      )}

      {reasonText && (
        <div className="text-labelToken leading-relaxed text-gray-700 dark:text-gray-300 bg-gray-100/80 dark:bg-gray-800 p-1.5 rounded border border-gray-200 dark:border-gray-700 shadow-sm">
          <span className="text-gray-900 dark:text-gray-100 font-semibold">{uiText('auto.components.99')}</span>
          {reasonText}
        </div>
      )}

      {/* 概念标签展示 */}
      {currentConceptTags.length > 0 && (
        <div className="space-y-1">
          <div className="text-caption text-muted-text flex items-center gap-1">
            <Sparkles className="w-3 h-3 text-amber-500" />
            <span>{uiText('auto.components.100')}</span>
          </div>
          <div className="flex flex-wrap gap-1">
            {currentConceptTags.map((ct) => (
              <span
                key={ct}
                className="text-caption px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20"
              >
                {ct}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* 自定义标签展示与编辑 */}
      <div className="space-y-1.5 pt-1 border-t border-border/40">
        <div className="text-caption text-muted-text flex items-center justify-between">
          <span className="flex items-center gap-1">
            <TagIcon className="w-3 h-3 text-primary" />
            <span>{uiText('auto.components.101')}</span>
          </span>
          {editable && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                setIsTagInputOpen(!isTagInputOpen);
              }}
              className="text-caption text-primary hover:underline"
            >
              {isTagInputOpen ? uiText('auto.components.102') : uiText('auto.components.103')}
            </button>
          )}
        </div>

        {currentCustomTags.length > 0 ? (
          <div className="flex flex-wrap gap-1">
            {currentCustomTags.map((ut) => (
              <span
                key={ut}
                className="inline-flex items-center gap-1 text-caption px-1.5 py-0.5 rounded bg-primary/10 text-primary border border-primary/20"
              >
                {ut}
                {editable && (
                  <X
                    className="w-2.5 h-2.5 opacity-60 hover:opacity-100 cursor-pointer"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleToggleCustomTag(ut);
                    }}
                  />
                )}
              </span>
            ))}
          </div>
        ) : (
          <div className="text-caption text-muted-text/70 italic">{uiText('auto.components.104')}</div>
        )}

        {/* 快速添加标签交互区 */}
        {editable && isTagInputOpen && (
          <div className="pt-1.5 space-y-1.5 bg-muted/20 p-1.5 rounded border border-border/50">
            <div className="flex items-center gap-1">
              <input
                type="text"
                value={customTagInput}
                onChange={(e) => setCustomTagInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && customTagInput.trim()) {
                    e.preventDefault();
                    handleToggleCustomTag(customTagInput);
                  }
                }}
                placeholder={uiText('auto.components.105')}
                className="flex-1 text-labelToken px-1.5 py-0.5 bg-background border border-border rounded text-foreground outline-none focus:border-primary"
              />
              <button
                type="button"
                disabled={!customTagInput.trim()}
                onClick={() => handleToggleCustomTag(customTagInput)}
                className="px-2 py-0.5 text-caption bg-primary text-white rounded disabled:opacity-50"
              >
                {uiText('auto.components.106')}
              </button>
            </div>
            <div className="flex flex-wrap gap-1">
              {PRESET_CUSTOM_TAGS.map((pt) => {
                const isSelected = currentCustomTags.includes(pt);
                return (
                  <button
                    key={pt}
                    type="button"
                    onClick={() => handleToggleCustomTag(pt)}
                    className={`text-microToken px-1.5 py-0.5 rounded transition-all ${
                      isSelected
                        ? 'bg-primary text-white'
                        : 'bg-muted/60 text-secondary-text hover:bg-muted'
                    }`}
                  >
                    {isSelected ? `✓ ${pt}` : `+ ${pt}`}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {editable && (
        <div className="pt-1 text-caption text-muted-text text-center">
          {uiText('auto.components.107')}
        </div>
      )}
    </div>
  );

  const tagBadge = (
    <span
      data-testid={`stock-category-tag-${code}`}
      data-trend-status={trendStatus || undefined}
      className={`inline-flex min-w-0 max-w-full items-center gap-1 border transition-all duration-200 select-none ${sizeClasses[size]} ${
        editable ? 'cursor-pointer hover:opacity-85 active:scale-95' : 'cursor-default'
      } ${className}`}
      style={{
        backgroundColor: `${color}18`, // 10% 透明度背景
        borderColor: `${color}40`,     // 25% 透明度边框
        color: color,
      }}
    >
      <span
        className="w-1.5 h-1.5 rounded-full shrink-0"
        style={{ backgroundColor: color }}
      />
      <span className="max-w-[76px] truncate">{name}</span>
      {trendLabel && (
        <span
          className="max-w-[96px] shrink-0 truncate text-microToken font-bold px-1 py-0.2 rounded border leading-none bg-surface/60 shadow-xs"
          style={{
            borderColor: `${color}35`,
          }}
          aria-label={trendReason || trendLabel}
        >
          {trendLabel}
        </span>
      )}
      {src === 'manual' ? (
        <span aria-label={uiText('auto.components.94')}><User className="w-2.5 h-2.5 opacity-70 shrink-0" /></span>
      ) : conf < 0.6 ? (
        <span aria-label={uiText('auto.components.108')}><HelpCircle className="w-2.5 h-2.5 opacity-60 shrink-0" /></span>
      ) : null}
      {editable && <ChevronDown className="w-2.5 h-2.5 opacity-60 -mr-0.5" />}
    </span>
  );

  const wrappedWithTooltip = showTooltip ? (
    <Popover content={popoverContent} trigger="hover" placement="top">
      {tagBadge}
    </Popover>
  ) : (
    tagBadge
  );

  if (editable && menuItems && menuItems.length > 0) {
    return (
      <Dropdown menu={{ items: menuItems }} trigger={['click']} disabled={loading}>
        {wrappedWithTooltip}
      </Dropdown>
    );
  }

  return wrappedWithTooltip;
};

// ======================================================================
// 复合多标签组组件 (Primary Category + Concept Tags + Custom Tags)
// ======================================================================
interface StockCategoryTagGroupProps {
  tag?: StockCategoryTagType | null;
  stockCode?: string;
  stockName?: string;
  categories?: StockCategoryItem[];
  onCategoryChanged?: (newTag: StockCategoryTagType) => void;
  maxConceptTags?: number;
  maxCustomTags?: number;
  size?: 'xs' | 'sm' | 'md';
  editable?: boolean;
  className?: string;
}

export const StockCategoryTagGroup: React.FC<StockCategoryTagGroupProps> = ({
  tag,
  stockCode,
  stockName,
  categories,
  onCategoryChanged,
  maxConceptTags = 2,
  maxCustomTags = 2,
  size = 'xs',
  editable = true,
  className = '',
}) => {
  const conceptTags = tag?.concept_tags || [];
  const customTags = tag?.custom_tags || [];

  const visibleConcepts = conceptTags.slice(0, maxConceptTags);
  const visibleCustoms = customTags.slice(0, maxCustomTags);
  const remainingCount = Math.max(0, conceptTags.length - maxConceptTags) + Math.max(0, customTags.length - maxCustomTags);

  return (
    <div className={`inline-flex items-center flex-wrap gap-1 ${className}`}>
      {/* 1. 主分类标签 */}
      <StockCategoryTag
        tag={tag}
        stockCode={stockCode}
        stockName={stockName}
        categories={categories}
        onCategoryChanged={onCategoryChanged}
        size={size}
        editable={editable}
      />

      {/* 2. 核心概念标签 */}
      {visibleConcepts.map((ct) => (
        <span
          key={ct}
          className="text-caption px-1.5 py-0.2 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20 font-normal shrink-0"
        >
          {ct}
        </span>
      ))}

      {/* 3. 用户个性化标签 */}
      {visibleCustoms.map((ut) => (
        <span
          key={ut}
          className="text-caption px-1.5 py-0.2 rounded bg-primary/10 text-primary border border-primary/20 font-medium shrink-0"
        >
          {ut}
        </span>
      ))}

      {/* 4. 溢出标签指示器 */}
      {remainingCount > 0 && (
        <span
          className="text-microToken px-1 py-0.2 rounded bg-muted/60 text-muted-text border border-border/40 font-mono"
          aria-label={`还有 ${remainingCount} 个概念/自定义标签`}
        >
          +{remainingCount}
        </span>
      )}
    </div>
  );
};
