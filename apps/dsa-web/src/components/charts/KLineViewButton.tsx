import React, { lazy, Suspense, useEffect, useState } from 'react';
import { klineApi } from '../../api/kline';
import { normalizeStockCode } from '../../utils/stockCode';

const StockKLineDrawer = lazy(() =>
  import('./StockKLineDrawer').then((module) => ({
    default: module.StockKLineDrawer,
  })));

/** 股票名称缓存：提醒历史/规则列表等多处共用，避免重复请求 */
const stockNameCache = new Map<string, string>();

interface KLineViewButtonProps {
  /** 股票代码（支持 SH600519 / 600519 / 600519.SH 等格式） */
  code: string;
  /** 已知的股票名称（可选；为空时自动通过行情接口补全） */
  name?: string | null;
  /** 按钮自定义样式类 */
  className?: string;
  /** 按钮文案，默认「K线」 */
  label?: string;
  /** 是否在按钮旁展示补全后的股票名称（表格场景） */
  showName?: boolean;
}

/**
 * 统一 K 线查看入口：与选股/历史趋势/做T盯盘共用同一套
 * StockKLineDrawer → MultiPeriodKLineChart → klineApi 数据链路，
 * 保证「盯盘 / 提醒提示 / 选股」各处 K 线图口径完全一致；
 * 名称未传时自动通过实时行情接口补全（带缓存），K 线抽屉标题与列表展示保持一致。
 */
export const KLineViewButton: React.FC<KLineViewButtonProps> = ({
  code,
  name,
  className,
  label = 'K线',
  showName = false,
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const normalized = normalizeStockCode(code || '');
  const isAShare = /^\d{6}$/.test(normalized);
  const cachedName = name || (isAShare ? stockNameCache.get(normalized) : undefined);
  const [resolvedName, setResolvedName] = useState<string | null>(cachedName ?? null);

  // 名称补全：仅 A 股且未传入名称时发起一次轻量行情请求，结果缓存复用
  useEffect(() => {
    if (!isAShare || name || resolvedName || stockNameCache.has(normalized)) return;
    let mounted = true;
    klineApi
      .getRealtimeQuote(normalized)
      .then((quote) => {
        if (!mounted) return;
        const resolved = quote.stockName || quote.stockCode;
        if (resolved) {
          stockNameCache.set(normalized, resolved);
          setResolvedName(resolved);
        }
      })
      .catch(() => {
        // 名称获取失败时仅显示代码，不影响 K 线功能
      });
    return () => {
      mounted = false;
    };
  }, [isAShare, name, normalized, resolvedName]);

  // 仅 A 股（6 位数字代码）提供 K 线入口；港股/美股/指数等暂不渲染
  if (!isAShare) {
    return null;
  }

  const displayName = resolvedName || normalized;

  return (
    <>
      {showName && resolvedName ? (
        <span className="text-secondary-text">{resolvedName}</span>
      ) : null}
      <button
        type="button"
        onMouseEnter={() => klineApi.prefetchMultiPeriodKLine?.(normalized, { periods: ['1min', 'day'], withAnnotations: false, fast: true })}
        onTouchStart={() => klineApi.prefetchMultiPeriodKLine?.(normalized, { periods: ['1min', 'day'], withAnnotations: false, fast: true })}
        onClick={(e) => {
          e.stopPropagation();
          setIsOpen(true);
        }}
        className={
          className ??
          'inline-flex items-center gap-1 rounded-md border border-border/40 px-1.5 py-0.5 text-xs font-medium text-secondary-text transition-colors hover:border-primary/40 hover:text-primary'
        }
        title={`查看 ${displayName} K线`}
      >
        {label}
      </button>
      {isOpen ? (
        <Suspense fallback={null}>
          <StockKLineDrawer
            isOpen
            onClose={() => setIsOpen(false)}
            stockCode={normalized}
            stockName={displayName}
          />
        </Suspense>
      ) : null}
    </>
  );
};

export default KLineViewButton;
