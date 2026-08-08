import React, { useState, useEffect, useRef } from 'react';
import { Drawer, Loading } from '../common';
import { MultiPeriodKLineChart } from './MultiPeriodKLineChart';
import { PredictionPanel } from '../common/PredictionPanel';
import { executeFastLock } from '../../utils/fastLock';
import { useT0Store } from '../../stores/t0Store';
import { ChevronDown, ChevronUp, Sparkles, Target } from 'lucide-react';
import { klineApi, type KLinePeriodData, type KLinePeriod, type ChipDistributionInfo } from '../../api/kline';
import { lockedStocksApi } from '../../api/lockedStocks';
import { areStockCodesEquivalent } from '../../utils/stockCode';

const ALL_PERIODS: KLinePeriod[] = ['1min', 'day', 'week', 'month'];
const PERIOD_LABEL: Record<string, string> = {
  '1min': '分时', day: '日K', week: '周K', month: '月K',
};

interface StockKLineDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  stockCode: string | null;
  stockName: string | null;
}

export const StockKLineDrawer: React.FC<StockKLineDrawerProps> = ({
  isOpen,
  onClose,
  stockCode,
  stockName,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [periods, setPeriods] = useState<KLinePeriodData[]>([]);
  const [chip, setChip] = useState<ChipDistributionInfo | undefined>(undefined);
  const [latestAction, setLatestAction] = useState<string | undefined>(undefined);
  const [activePeriod, setActivePeriod] = useState<KLinePeriod>('1min');
  const loadedPeriodsRef = useRef<Set<KLinePeriod>>(new Set());
  const [showForecast, setShowForecast] = useState(false);
  // 响应回填的股票名称（调用方未传名称时，K 线接口返回 stockName 用于标题展示）
  const [resolvedName, setResolvedName] = useState<string | null>(null);

  const [costPrice, setCostPrice] = useState<number | null>(null);
  const isT0Enabled = useT0Store((s) => (stockCode ? s.isT0(stockCode) : false));
  const toggleT0 = useT0Store((s) => s.toggleT0);

  // 拉取当前股票持仓买入价（用于 K 线买入成本线）
  useEffect(() => {
    if (!stockCode) return;
    let mounted = true;
    lockedStocksApi.getLockedStocks('active')
      .then((res) => {
        if (!mounted || !res?.data) return;
        const item = res.data.find((s) => areStockCodesEquivalent(s.code, stockCode));
        setCostPrice(item && item.buy_price > 0 ? item.buy_price : null);
      })
      .catch(() => { /* 未持仓/接口异常时忽略，不显示成本线 */ });
    return () => { mounted = false; };
  }, [stockCode]);

  // 首次打开加载分时 + 日K
  useEffect(() => {
    if (!isOpen || !stockCode) {
      loadedPeriodsRef.current = new Set();
      return;
    }
    let isMounted = true;
    const fetchData = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await klineApi.getMultiPeriodKLine(stockCode, {
          periods: ['1min', 'day'],
          withAnnotations: true,
        });
        if (isMounted) {
          setPeriods(res.periods || []);
          setChip(res.chip ?? undefined);
          setLatestAction(res.latestAction ?? undefined);
          if (!stockName && res.stockName) {
            setResolvedName(res.stockName);
          }
          loadedPeriodsRef.current = new Set(['1min', 'day']);
        }
      } catch (err) {
        if (isMounted) setError(err instanceof Error ? err.message : '获取 K 线数据失败');
      } finally {
        if (isMounted) setLoading(false);
      }
    };
    fetchData();
    return () => { isMounted = false; };
  }, [isOpen, stockCode]);

  // 切换周期时按需加载
  const handlePeriodChange = async (p: KLinePeriod) => {
    setActivePeriod(p);
    if (!stockCode || loadedPeriodsRef.current.has(p)) return;
    setLoading(true);
    try {
      const loaded = Array.from(loadedPeriodsRef.current) as KLinePeriod[];
      const toFetch = [...loaded, p] as KLinePeriod[];
      const res = await klineApi.getMultiPeriodKLine(stockCode, { periods: toFetch, withAnnotations: true });
      loadedPeriodsRef.current.add(p);
      setPeriods(res.periods || []);
    } catch {/**/}
    finally { setLoading(false); }
  };

  return (
    <Drawer
      isOpen={isOpen}
      onClose={onClose}
      title={stockName || resolvedName ? `${stockName || resolvedName} (${stockCode}) 走势分析` : '走势分析'}
      width="max-w-4xl"
    >
      <div className="p-4 flex flex-col gap-3">
        {/* 周期切换标签 + 快捷操作（做T盯盘 / 标记买入） */}
        <div className="flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={() => { if (stockCode) toggleT0(stockCode); }}
            aria-pressed={isT0Enabled}
            className={`flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium ring-1 transition-all ${
              isT0Enabled
                ? 'bg-emerald-500/15 text-emerald-400 ring-emerald-500/40'
                : 'text-secondary-text ring-border/40 hover:ring-border hover:text-foreground'
            }`}
          >
            <Target className="h-3.5 w-3.5" />
            {isT0Enabled ? '已加做T盯盘' : '加入做T盯盘'}
          </button>
          {stockCode && (
            <button
              type="button"
              onClick={() => void executeFastLock({ stockCode: stockCode || '', stockName: stockName || stockCode || '', currentPrice: 0 })}
              className="flex items-center gap-1 rounded-lg bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/40 px-2.5 py-1 text-xs font-medium transition-all hover:bg-amber-500/25"
            >
              💼 标记买入
            </button>
          )}
          <span className="mx-1 h-4 w-px bg-border/50" />
          {ALL_PERIODS.map((p) => (
            <button
              key={p} type="button"
              onClick={() => handlePeriodChange(p)}
              className={`rounded-lg px-3 py-1 text-xs font-medium transition-all ${
                activePeriod === p
                  ? 'bg-primary/15 text-primary ring-1 ring-primary/40'
                  : 'text-secondary-text hover:bg-hover hover:text-foreground'
              }`}
            >
              {PERIOD_LABEL[p] ?? p}
            </button>
          ))}
          {loading && (
            <span className="ml-2 text-xs text-secondary-text animate-pulse">加载中...</span>
          )}
        </div>

        <div style={{ height: 600 }} className="relative">
          {loading && periods.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-3">
              <Loading />
              <span className="text-sm text-secondary-text">正在加载 K 线数据...</span>
            </div>
          ) : error ? (
            <div className="flex h-full items-center justify-center text-red-500">{error}</div>
          ) : periods.length > 0 ? (
            <MultiPeriodKLineChart
              stockCode={stockCode!}
              stockName={stockName || undefined}
              periods={periods}
              activePeriod={activePeriod}
              height={560}
              chip={chip}
              latestAction={latestAction}
              costPrice={costPrice}
            />
          ) : (
            <div className="flex h-full items-center justify-center text-muted-text">暂无 K 线数据</div>
          )}
        </div>

        {/* 未来预测（K线 → 预测未来 → 做T 闭环） */}
        {stockCode && (
          <div className="rounded-xl border border-primary/20 bg-primary/5 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowForecast((v) => !v)}
              aria-expanded={showForecast}
              className="flex w-full items-center justify-between px-3 py-2.5 text-left transition-colors hover:bg-primary/10"
            >
              <span className="flex items-center gap-2 text-sm font-bold text-primary">
                <Sparkles className="h-4 w-4" />
                未来预测 · 做T计划
              </span>
              <span className="flex items-center gap-2 text-xs text-secondary-text">
                <span className="hidden sm:inline">预测未来走势、关键价位与当日做T建议</span>
                {showForecast ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </span>
            </button>
            {showForecast && (
              <div className="border-t border-primary/15 px-2 py-3 sm:px-3">
                <PredictionPanel stockCode={stockCode} />
              </div>
            )}
          </div>
        )}
      </div>

    </Drawer>
  );
};
