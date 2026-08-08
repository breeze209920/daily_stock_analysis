import type React from 'react';
import { useState, useCallback, useRef, useEffect, useMemo } from 'react';
import { ScrollArea } from '../common';
import { DashboardStateBlock } from '../dashboard';
import { StockBarItemComponent } from './StockBarItem';
import type { StockBarItem as StockBarItemType } from '../../types/analysis';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useRealtimeQuotesBatch } from '../../hooks';
import { lockedStocksApi, type LockedStock } from '../../api/lockedStocks';
import { executeFastLock } from '../../utils/fastLock';
import { notification } from 'antd';
import { calcCES } from '../../utils/compositeSignal';
import type { CESVerdict } from '../../utils/compositeSignal';
import { useT0Store } from '../../stores/t0Store';
import { TransactionLedgerModal } from '../lockedStocks/TransactionLedgerModal';
import { getStockPriceAlerts, removePriceAlert } from '../../hooks/usePriceAlert';
import { sendNotification } from '../../utils/notificationUtils';
import useSWR from 'swr';
import { LayoutGroup, motion, AnimatePresence } from 'framer-motion';
import { RefreshCw, LayoutGrid, Briefcase, TrendingUp, Activity, TrendingDown, Clock, Newspaper, Sparkles } from 'lucide-react';
import { valueAssessmentApi, type ValueAssessment } from '../../api/valueAssessment';
import { stocksApi, type EngineSignalItem } from '../../api/stocks';
import { StockAutocomplete } from '../StockAutocomplete';
import { calcT0WatchlistSignal } from '../../utils/t0WatchlistSignal';
import { newsLinkApi, type NewsLinkStock } from '../../api/newsLink';
import { NewsSignalList } from './NewsSignalList';
import { screeningApi, type ScreeningTaskStatus } from '../../api/screening';

/** 评估更新时间：ISO → 北京时间 HH:mm（显式 Asia/Shanghai，避免浏览器时区偏差） */
const formatAssessmentTime = (iso?: string | null) => {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
};

/** 三档价值分段样式：各自独立背景色，直观区分；卡片上不再单独贴评级标签 */
const TIER_SEGMENT_META = {
  high: {
    label: '高价值',
    hint: '值得入手',
    className: 'rounded-xl border border-emerald-500/25 bg-emerald-500/5',
    dot: 'bg-emerald-400',
    text: 'text-emerald-400',
  },
  medium: {
    label: '中等价值',
    hint: '不建议入手',
    className: 'rounded-xl border border-amber-500/15 bg-amber-500/[0.03]',
    dot: 'bg-amber-400/60',
    text: 'text-amber-400/80',
  },
  low: {
    label: '低价值',
    hint: '完全远离',
    className: 'rounded-xl border border-red-500/15 bg-red-500/[0.03]',
    dot: 'bg-red-400/60',
    text: 'text-red-400/80',
  },
} as const;

/** 个股栏选项卡：持仓与价值档位各自独立，避免「持仓排在前位」被误读为「真实高价值」 */
export type StockBarTab = 'all' | 'today' | 'holdings' | 'high' | 'medium' | 'low' | 'pending' | 'news';

const STOCK_BAR_TABS: { key: StockBarTab; label: string; dot: string; Icon: React.ElementType }[] = [
  { key: 'all', label: '全部', dot: 'bg-primary', Icon: LayoutGrid },
  { key: 'today', label: '今日推荐', dot: 'bg-amber-400', Icon: Sparkles },
  { key: 'holdings', label: '💼 持仓', dot: 'bg-amber-400', Icon: Briefcase },
  { key: 'high', label: '高价值', dot: 'bg-emerald-400', Icon: TrendingUp },
  { key: 'medium', label: '中等价值', dot: 'bg-amber-400/60', Icon: Activity },
  { key: 'low', label: '低价值', dot: 'bg-red-400/60', Icon: TrendingDown },
  { key: 'pending', label: '待评估', dot: 'bg-muted-text/50', Icon: Clock },
  { key: 'news', label: '资讯信号', dot: 'bg-sky-400', Icon: Newspaper },
];

/** 个股栏排序模式：价值（默认，评估分高者在前）/ 引擎评分 / 实时涨幅 */
type StockBarSortMode = 'value' | 'engine' | 'pct';

const STOCK_BAR_SORTS: { key: StockBarSortMode; label: string; title: string }[] = [
  { key: 'value', label: '价值', title: '按价值评估分降序（默认）' },
  { key: 'engine', label: '引擎', title: '按引擎评分降序（≥62 看多 / ≤38 看空）' },
  { key: 'pct', label: '涨幅', title: '按实时涨跌幅降序' },
];

const FALLBACK_TAB_ORDER: StockBarTab[] = ['today', 'high', 'medium', 'low', 'pending', 'holdings', 'all'];

export interface AlertLogItem {
  id: string;
  code: string;
  name: string;
  type: 'entry' | 'profit' | 'loss' | 'crash' | 'surge' | 'plunge' | 'target';
  message: string;
  time: string;
}

interface StockBarProps {
  items: StockBarItemType[];
  isLoading: boolean;
  selectedStockCode?: string;
  selectedRecordId?: number;
  onItemClick: (recordId: number) => void;
  onDeleteStock?: (stockCode: string) => Promise<void> | void;
  onReanalyzeStock?: (stockCode: string, stockName: string) => void;
  /** 添加股票：提交深度分析任务，完成后自动进入个股栏 */
  onAddStock?: (stockCode: string, stockName?: string, source?: 'manual' | 'autocomplete') => void;
  isDeleting?: boolean;
  className?: string;
}

/**
 * 个股栏组件：以股票维度展示历史分析记录，每只股票只显示一条。
 * 大盘复盘可作为 MARKET 项参与展示，并按最近分析时间排序。
 */
export const StockBar: React.FC<StockBarProps> = ({
  items,
  isLoading,
  selectedStockCode,
  selectedRecordId,
  onItemClick,
  onDeleteStock,
  onReanalyzeStock,
  onAddStock,
  isDeleting = false,
  className = '',
}) => {
  const { t } = useUiLanguage();
  const isMarketReview = useCallback((code: string) => code === 'MARKET', []);
  const [lockedDetails, setLockedDetails] = useState<Map<string, LockedStock>>(new Map());
  // 替换原有弹窗使用的 lockTarget 逻辑
  const handleLockTarget = async (code: string, name: string) => {
    const currentPrice = quotes.get(code)?.price || 0;
    const success = await executeFastLock({ stockCode: code, stockName: name, currentPrice });
    if (success) {
      useT0Store.getState().ensureT0(code);
      lockedStocksApi.getLockedStocks('active').then((res) => {
        if (res.success && res.data) {
          const m = new Map<string, LockedStock>();
          res.data.forEach((s) => m.set(s.code, s));
          setLockedDetails(m);
        }
      }).catch(() => {});
    }
  };
  const [ledgerTarget, setLedgerTarget] = useState<LockedStock | null>(null);
  const [alertLogs, setAlertLogs] = useState<AlertLogItem[]>([]);
  // 记录上一轮价格，用于目标价上穿/下穿判定
  const prevPriceRef = useRef<Record<string, number>>({});

  const addAlertLog = useCallback((code: string, name: string, type: 'entry' | 'profit' | 'loss' | 'crash' | 'surge' | 'plunge' | 'target', message: string) => {
    const timeStr = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    setAlertLogs((prev) => {
      const newLog: AlertLogItem = {
        id: `${code}_${type}_${Date.now()}`,
        code,
        name,
        type,
        message,
        time: timeStr
      };
      return [newLog, ...prev].slice(0, 20);
    });
  }, []);

  useEffect(() => {
    // 获取当前已锁定的股票列表及其详细信息，用以匹配买入价格
    lockedStocksApi.getLockedStocks('active').then((res) => {
      if (res.success && res.data) {
        const m = new Map<string, LockedStock>();
        res.data.forEach((s) => m.set(s.code, s));
        setLockedDetails(m);
        // 持仓股自动启用 T+0 做T盯盘（幂等）
        const ensureT0 = useT0Store.getState().ensureT0;
        res.data.forEach((s) => { if (s.code) ensureT0(s.code); });
      }
    }).catch(() => {});
  }, []);


    // ── 今日推荐：最新完成的筛选任务精选池（60 秒轮询，失败静默） ──
  const { data: todayScreening } = useSWR<ScreeningTaskStatus>(
    '/api/v1/screening/tasks/latest',
    screeningApi.getLatestTask,
    {
      refreshInterval: 60_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 30_000,
    },
  );
  const todayRecommendStocks = useMemo(() => {
    if (!todayScreening || todayScreening.status !== 'completed') return [];
    return Array.isArray(todayScreening.final_stocks) ? todayScreening.final_stocks : [];
  }, [todayScreening]);
  const todayRecommendTime = useMemo(() => {
    if (!todayScreening?.completed_at && !todayScreening?.created_at) return '';
    const value = todayScreening.completed_at || todayScreening.created_at || '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getMonth() + 1}月${date.getDate()}日 ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }, [todayScreening]);

  const realTimeCodes = useMemo(() =>
    [
      ...new Set([
        ...items.map((item) => item.stockCode),
        ...todayRecommendStocks.map((stock) => stock.code),
      ]),
    ].filter((code) => code && !isMarketReview(code)),
    [items, todayRecommendStocks, isMarketReview],
  );
  const { quotes, isLoading: isQuotesLoading } = useRealtimeQuotesBatch(realTimeCodes);

  // ── K线引擎评分列（本系统日线多周期信号，10 分钟随后端缓存刷新） ──
  const { data: engineSignalsData } = useSWR(
    realTimeCodes.length > 0 ? ['stockbar-engine-signals', realTimeCodes.join(',')] : null,
    () => stocksApi.getEngineSignals(realTimeCodes),
    {
      refreshInterval: 10 * 60 * 1000,
      keepPreviousData: true,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      dedupingInterval: 60_000,
    },
  );
  const engineSignalsByCode = useMemo(() => {
    const map = new Map<string, EngineSignalItem>();
    if (engineSignalsData?.items) {
      engineSignalsData.items.forEach((item) => map.set(item.stock_code, item));
    }
    return map;
  }, [engineSignalsData]);

  // 记录上一次的判定结果，避免重复通知
  const prevVerdictRef = useRef<Record<string, CESVerdict>>({});
  // 记录已通知过的警报信息，防止在 WebSocket 频繁推送下重复弹窗 (key: code_alertType, value: timestamp)
  const notifiedAlertsRef = useRef<Record<string, number>>({});

  useEffect(() => {
    const now = Date.now();
    const NOTIFICATION_COOLDOWN = 10 * 60 * 1000; // 10 分钟冷却期，避免频繁轰炸

    const checkCooldownAndNotify = (key: string, type: 'entry' | 'profit' | 'loss' | 'crash' | 'surge' | 'plunge' | 'target', messageText: string, notifyFn: () => void) => {
      const lastNotified = notifiedAlertsRef.current[key] || 0;
      if (now - lastNotified > NOTIFICATION_COOLDOWN) {
        notifiedAlertsRef.current[key] = now;
        notifyFn();
        const code = key.split('_')[0];
        const stockItem = items.find((item) => item.stockCode === code);
        const name = stockItem ? (stockItem.stockName || code) : code;
        addAlertLog(code, name, type, messageText);
      }
    };

    items.forEach((item) => {
      const code = item.stockCode;
      if (!code) return;

      const quote = quotes.get(code);
      if (!quote || quote.price === undefined || quote.price <= 0) return;

      const lockedStock = lockedDetails.get(code);

      // 0. 大盘指数专属大跌风控警报
      if (isMarketReview(code)) {
        if (quote.changePct !== undefined && quote.changePct <= -2.0) {
          checkCooldownAndNotify(`MARKET_crash_warn`, 'crash', `大盘大跌 ${quote.changePct}%，系统风险上升`, () => {
            notification.warning({
              message: `🚨 大盘系统性暴跌警报`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">A股大盘指数 (MARKET)</div>
                  <div className="text-xs text-red-400 font-bold mt-1">
                    当前大盘跌幅已达 {quote.changePct}%！触及大盘风控红色预警线，建议降低总仓位，防范系统性个股普跌风险。
                  </div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-red-500/40 shadow-lg',
            });
          });
        }
        return;
      }

      // 1. 计算个股的多维度 CES 信号
      const ces = item.action ? calcCES({
        action: item.action,
        reportTime: item.lastAnalysisTime ?? undefined,
        strategy: null,
        currentPrice: quote.price,
        changePct: quote.changePct,
        volumeRatio: quote.volumeRatio,
        chip: undefined,
        high: quote.high,
        low: quote.low,
        open: quote.open,
      }) : null;

      const currentVerdict = ces?.verdict ?? null;
      const prevVerdict = prevVerdictRef.current[code];

      // 2. 经典入场机会提醒（仅在有分析结论时触发）
      if (ces && currentVerdict === 'prime_entry' && prevVerdict !== 'prime_entry') {
        prevVerdictRef.current[code] = currentVerdict;
        checkCooldownAndNotify(`${code}_entry`, 'entry', `赶紧可入场: ${ces.signals.map(s => s.label).join(', ')}`, () => {
          notification.success({
            message: `🚀 发现个股最佳击球点，赶紧可入场`,
            description: (
              <div className="space-y-1 mt-1 text-sm">
                <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                <div className="text-secondary-text">关键分析依据：<span className="text-red-400 font-bold">{ces.signals.map(s => s.label).join(' | ')}</span></div>
                <div className="text-xs text-muted-text mt-1.5">当前价：{quote.price} 元，当日涨幅：{quote.changePct ? `${quote.changePct > 0 ? '+' : ''}${quote.changePct}%` : '—'}</div>
              </div>
            ),
            duration: 15,
            placement: 'topRight',
            className: 'backdrop-blur-md bg-background/80 border border-primary/20 shadow-lg',
          });
        });
      }

      // 3. 持仓股止盈止损多维度提醒
      if (lockedStock && lockedStock.buy_price > 0) {
        const buyPrice = lockedStock.buy_price;
        const profitPct = ((quote.price - buyPrice) / buyPrice) * 100;

        // 止盈触发 (+8% 触发一级提醒，+15% 触发强力提醒)
        if (profitPct >= 15.0) {
          checkCooldownAndNotify(`${code}_profit_15`, 'profit', `浮盈已达 +${profitPct.toFixed(2)}%，赶紧可离场`, () => {
            notification.info({
              message: `💰 持仓股 [强力止盈] 赶紧可离场`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-red-400 font-bold">{quote.price}</span> 元，成本价：{buyPrice} 元</div>
                  <div className="text-xs text-red-400 font-bold mt-1">分析依据：累计浮盈已达 +{profitPct.toFixed(2)}%！赶紧可离场，锁定丰厚收益。</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-red-500/30 shadow-lg',
            });
          });
        } else if (profitPct >= 8.0) {
          checkCooldownAndNotify(`${code}_profit_8`, 'profit', `浮盈已达 +${profitPct.toFixed(2)}%，触及第一止盈线，赶紧可离场`, () => {
            notification.info({
              message: `💰 持仓股 [触及止盈线] 赶紧可离场`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-red-400 font-medium">{quote.price}</span> 元，成本价：{buyPrice} 元</div>
                  <div className="text-xs text-red-400 font-semibold mt-1">分析依据：浮盈达到 +{profitPct.toFixed(2)}%。关注量价配合，赶紧可离场。</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/80 border border-red-500/20 shadow-lg',
            });
          });
        }

        // 止损触发 (-5% 触发一级止损预警，-8% 触发强制止损风控)
        if (profitPct <= -8.0) {
          checkCooldownAndNotify(`${code}_loss_8`, 'loss', `浮亏达 ${profitPct.toFixed(2)}%，触及铁律，赶紧可离场`, () => {
            notification.error({
              message: `⚠️ 持仓股 [铁律止损] 赶紧可离场`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-emerald-400 font-bold">{quote.price}</span> 元，成本价：{buyPrice} 元</div>
                  <div className="text-xs text-emerald-400 font-bold mt-1">分析依据：亏损已达 {profitPct.toFixed(2)}%！触及终极防线，赶紧可离场。</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-emerald-500/40 shadow-lg',
            });
          });
        } else if (profitPct <= -5.0) {
          checkCooldownAndNotify(`${code}_loss_5`, 'loss', `浮亏达到 ${profitPct.toFixed(2)}%，触及预警，赶紧可离场`, () => {
            notification.error({
              message: `⚠️ 持仓股 [触及止损预警] 控制风险`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-emerald-400 font-semibold">{quote.price}</span> 元，成本价：{buyPrice} 元，止损位：{(buyPrice * 0.92).toFixed(2)} 元</div>
                  <div className="text-xs text-emerald-400 font-medium mt-1">分析依据：亏损达到 {profitPct.toFixed(2)}%，逼近 -8% 铁律止损线。</div>
                  <div className="text-xs text-muted-text mt-1 border-t border-border/30 pt-1">预案：跌破止损位即减仓 50%，反抽无力再清仓；不破位则继续持有观察。</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/80 border border-emerald-500/20 shadow-lg',
            });
          });
        }
      }

      // 3.5 持仓股放量异动预警（放量急拉/急杀，仅针对已标记买入的持仓）
      if (lockedStock) {
        const volRatio = quote.volumeRatio ?? 0;
        const chgPct = quote.changePct ?? 0;
        if (volRatio >= 3 && chgPct >= 3.0) {
          checkCooldownAndNotify(`${code}_surge`, 'surge', `持仓放量急拉 ${chgPct.toFixed(2)}%（量比 ${volRatio.toFixed(1)}），注意高抛做T或止盈`, () => {
            notification.warning({
              message: `📈 持仓股 [放量急拉] 做T窗口`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-red-400 font-bold">{quote.price}</span> 元，当日涨幅 +{chgPct.toFixed(2)}%，量比 {volRatio.toFixed(1)}</div>
                  <div className="text-xs text-red-400 font-bold mt-1">分析依据：持仓股放量急拉，注意冲高回落风险，可考虑高抛做T或分批止盈。</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-amber-500/30 shadow-lg',
            });
          });
        } else if (volRatio >= 3 && chgPct <= -3.0) {
          checkCooldownAndNotify(`${code}_plunge`, 'plunge', `持仓放量急杀 ${chgPct.toFixed(2)}%（量比 ${volRatio.toFixed(1)}），谨防破位，控制风险`, () => {
            notification.warning({
              message: `📉 持仓股 [放量急杀] 风险预警`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-emerald-400 font-bold">{quote.price}</span> 元，当日跌幅 {chgPct.toFixed(2)}%，量比 {volRatio.toFixed(1)}</div>
                  <div className="text-xs text-emerald-400 font-bold mt-1">分析依据：持仓股放量急杀，抛压沉重，谨防快速破位，建议按止损纪律执行。</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-emerald-500/30 shadow-lg',
            });
          });
        }
      }

      // 4. 盘中闪崩预警 (日内跌幅过深变化， changePct <= -6.0%)
      if (quote.changePct !== undefined && quote.changePct <= -6.0) {
        checkCooldownAndNotify(`${code}_crash_warn`, 'crash', `日内大跌跌幅已达 ${quote.changePct}%，谨防闪崩破位，赶紧可离场`, () => {
          notification.warning({
            message: `⚡ 盘中闪崩异常警报，赶紧可离场`,
            description: (
              <div className="space-y-1 mt-1 text-sm">
                <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                <div className="text-xs text-emerald-400 font-bold mt-1">分析依据：当日跌幅已达 {quote.changePct}%！盘中出现剧烈抛压，存在快速破位风险，赶紧可离场。</div>
              </div>
            ),
            duration: 15,
            placement: 'topRight',
            className: 'backdrop-blur-md bg-background/80 border border-warning/30 shadow-lg',
          });
        });
      }
      
      // 4.5 目标价提醒（上穿/下穿，单次触发后自动移除）
      const targetAlerts = getStockPriceAlerts(code);
      if (targetAlerts.length > 0) {
        const prevPrice = prevPriceRef.current[code];
        if (prevPrice != null && prevPrice > 0) {
          for (const ta of targetAlerts) {
            const crossed =
              ta.direction === 'above'
                ? prevPrice < ta.targetPrice && quote.price >= ta.targetPrice
                : prevPrice > ta.targetPrice && quote.price <= ta.targetPrice;
            if (!crossed) continue;
            const dirStr = ta.direction === 'above' ? '上穿' : '下穿';
            removePriceAlert(ta.id);
            addAlertLog(code, item.stockName || code, 'target', `价格 ${quote.price.toFixed(2)} 已${dirStr}目标价 ${ta.targetPrice.toFixed(2)}`);
            notification.info({
              message: `🎯 目标价提醒：${item.stockName || code}`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-gray-800">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">当前价：<span className="text-red-400 font-bold">{quote.price.toFixed(2)}</span> 元，已{dirStr}目标价 <span className="font-mono font-bold">{ta.targetPrice.toFixed(2)}</span> 元</div>
                  {ta.note ? <div className="text-xs text-muted-text">备注：{ta.note}</div> : null}
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-primary/30 shadow-lg',
            });
            sendNotification(`🎯 目标价提醒 ${item.stockName || code}`, `现价 ${quote.price.toFixed(2)} 已${dirStr}目标价 ${ta.targetPrice.toFixed(2)}${ta.note ? `（${ta.note}）` : ''}`);
          }
        }
        prevPriceRef.current[code] = quote.price;
      }

      // 更新 verdict 快照
      if (currentVerdict !== null) {
        prevVerdictRef.current[code] = currentVerdict;
      }
    });
  }, [quotes, items, isMarketReview, lockedDetails, addAlertLog]);

  // 排序模式：价值（默认）/ 引擎评分 / 实时涨幅
  const [sortMode, setSortMode] = useState<StockBarSortMode>('value');

  // ── 个股价值时效评估数据源（先于排序，供价值视角排序使用） ──────
  const assessmentCodesKey = realTimeCodes.join(',');
  const { data: assessmentData, mutate: mutateAssessments, isValidating: isAssessing } = useSWR(
    assessmentCodesKey ? `/api/v1/stocks/value-assessments?codes=${assessmentCodesKey}` : null,
    () => valueAssessmentApi.getValueAssessments(realTimeCodes),
    {
      refreshInterval: 60_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 10_000,
    },
  );
  const [refreshingAssessments, setRefreshingAssessments] = useState(false);
  const handleRefreshAssessments = useCallback(async () => {
    if (refreshingAssessments) return;
    setRefreshingAssessments(true);
    try {
      await valueAssessmentApi.refreshValueAssessments(realTimeCodes);
      await mutateAssessments();
      // 后台异步计算，稍后再拉一次最新结果
      window.setTimeout(() => { void mutateAssessments(); }, 8000);
    } catch {
      // 刷新失败静默，等待下一次轮询自动恢复
    } finally {
      setRefreshingAssessments(false);
    }
  }, [realTimeCodes, mutateAssessments, refreshingAssessments]);

  const assessmentsByCode = useMemo(() => {
    const map = new Map<string, ValueAssessment>();
    (assessmentData?.items || []).forEach((assessment) => {
      if (assessment.code) map.set(assessment.code, assessment);
    });
    return map;
  }, [assessmentData]);

  // ── 全球资讯 → 个股影响信号（资讯面 × 外围姿态融合，10 分钟轮询） ────
  const {
    data: newsLinkData,
    mutate: mutateNewsLinks,
    isValidating: isNewsLoading,
  } = useSWR(
    '/api/v1/news-link/stocks',
    () => newsLinkApi.getLinkedStocks({ lookback_hours: 24, min_abs_impact: 5, limit: 30 }),
    {
      refreshInterval: 600_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 120_000,
    },
  );
  const newsStocks = useMemo<NewsLinkStock[]>(() => newsLinkData?.data?.stocks ?? [], [newsLinkData]);
  const newsMeta = newsLinkData?.data?.meta;


  const sortedItems = useMemo(() => {
    return [...items].sort((a, b) => {
      const isAMarket = isMarketReview(a.stockCode);
      const isBMarket = isMarketReview(b.stockCode);
      // 大盘置顶
      if (isAMarket && !isBMarket) return -1;
      if (!isAMarket && isBMarket) return 1;
      if (isAMarket && isBMarket) return 0;

      // 引擎评分视角：评分高者在前（数据缺失按 -1 沉底）
      if (sortMode === 'engine') {
        const aEngine = engineSignalsByCode.get(a.stockCode)?.score ?? -1;
        const bEngine = engineSignalsByCode.get(b.stockCode)?.score ?? -1;
        if (aEngine !== bEngine) return bEngine - aEngine;
      } else if (sortMode === 'pct') {
        const aQuote = quotes.get(a.stockCode);
        const bQuote = quotes.get(b.stockCode);
        const aPct = aQuote?.changePct !== undefined ? aQuote.changePct : -999;
        const bPct = bQuote?.changePct !== undefined ? bQuote.changePct : -999;
        if (aPct !== bPct) return bPct - aPct;
        const aEngine = engineSignalsByCode.get(a.stockCode)?.score ?? -1;
        const bEngine = engineSignalsByCode.get(b.stockCode)?.score ?? -1;
        if (aEngine !== bEngine) return bEngine - aEngine;
      } else {
        // 价值视角（默认）：评估分高者在前（与是否持仓无关）
        const aScore = assessmentsByCode.get(a.stockCode)?.score ?? -1;
        const bScore = assessmentsByCode.get(b.stockCode)?.score ?? -1;
        if (aScore !== bScore) return bScore - aScore;
      }

      const aQuote = quotes.get(a.stockCode);
      const bQuote = quotes.get(b.stockCode);
      const aPct = aQuote?.changePct !== undefined ? aQuote.changePct : -999;
      const bPct = bQuote?.changePct !== undefined ? bQuote.changePct : -999;
      return bPct - aPct;
    });
  }, [items, quotes, isMarketReview, assessmentsByCode, engineSignalsByCode, sortMode]);

  // ── 价值评估分组：按评级分组（高/中/低），未评估归入待评估分组 ──
  const tierSegments = useMemo(() => {
    const groups: Record<'high' | 'medium' | 'low', StockBarItemType[]> = {
      high: [],
      medium: [],
      low: [],
    };
    const pending: StockBarItemType[] = [];
    sortedItems.forEach((item) => {
      if (isMarketReview(item.stockCode)) return;
      const rating = assessmentsByCode.get(item.stockCode)?.rating;
      if (rating === 'high' || rating === 'medium' || rating === 'low') {
        groups[rating].push(item);
      } else {
        pending.push(item);
      }
    });
    return { groups, pending };
  }, [sortedItems, assessmentsByCode, isMarketReview]);

  // ── 选项卡：默认进入首个非空档位；显式点击后精确停留在所点档位 ──
  const [activeTab, setActiveTab] = useState<StockBarTab>('all');
  const [tabChosen, setTabChosen] = useState(false);
  // 新增：实时盯盘快捷信号过滤器
  const [activeSignal, setActiveSignal] = useState<'buy' | 't0' | 'stop' | null>(null);

  // ── 添加股票：搜索并提交深度分析，完成后自动进入个股栏 ──────────
  const [addOpen, setAddOpen] = useState(false);
  const [addQuery, setAddQuery] = useState('');

  const handleAddStock = useCallback((code: string, name?: string, source?: 'manual' | 'autocomplete') => {
    const normalized = (code || '').trim().toUpperCase();
    if (!normalized) return;
    const eq = (c: string) => c.replace(/[.SHZSZ]/g, '');
    const already = items.some((item) => item.stockCode && eq(item.stockCode) === eq(normalized));
    if (already) {
      notification.info({
        message: '已在个股栏',
        description: `${name || normalized} 已在个股栏中，可直接点击查看。`,
        placement: 'topRight',
        duration: 3,
      });
    } else {
      onAddStock?.(normalized, name || undefined, source ?? 'manual');
      notification.success({
        message: '已提交深度分析',
        description: `${name || normalized} 分析完成后将自动进入个股栏并开始实时盯盘。`,
        placement: 'topRight',
        duration: 4,
      });
    }
    setAddQuery('');
    setAddOpen(false);
  }, [items, onAddStock]);

  // ── 实时盯盘摘要：买入时机 + 做T机会 + 触及止损（收集具体条目，用于直接展示） ──────
  const liveWatchSummary = useMemo(() => {
    const buyItems: StockBarItemType[] = [];
    const t0Items: StockBarItemType[] = [];
    const stopItems: StockBarItemType[] = [];
    
    items.forEach((item) => {
      if (isMarketReview(item.stockCode)) return;
      const quote = quotes.get(item.stockCode);
      if (!quote || quote.price == null || quote.price <= 0) return;
      
      // 1. 买入时机
      if (item.action) {
        const ces = calcCES({
          action: item.action,
          reportTime: item.lastAnalysisTime ?? undefined,
          strategy: null,
          currentPrice: quote.price,
          changePct: quote.changePct,
          volumeRatio: quote.volumeRatio,
          chip: undefined,
        });
        if (ces && (ces.verdict === 'prime_entry' || ces.verdict === 'entry_ok')) {
          buyItems.push(item);
        }
      }
      
      // 2. 做T机会
      if (quote.isTrading) {
        const sig = calcT0WatchlistSignal(quote);
        if (sig.action === 'SELL_T' || sig.action === 'BUY_T') {
          t0Items.push(item);
        }
      }
      
      // 3. 触及止损 (亏损 >= 5%)
      const locked = lockedDetails.get(item.stockCode);
      if (locked && locked.buy_price > 0 && quote.price) {
        if (((quote.price - locked.buy_price) / locked.buy_price) * 100 <= -5.0) {
          stopItems.push(item);
        }
      }
    });
    
    return {
      buyWindows: buyItems.length,
      buyItems,
      t0Signals: t0Items.length,
      t0Items,
      stopWarnings: stopItems.length,
      stopItems
    };
  }, [items, quotes, isMarketReview, lockedDetails]);



  const lockedInfoOf = useCallback((code: string) => {
    const s = lockedDetails.get(code);
    const q = quotes.get(code);
    if (!s || !s.buy_price || !q || q.price == null || q.price <= 0) return null;
    return {
      buyPrice: s.buy_price,
      volume: s.volume || 0,
      profitPct: ((q.price - s.buy_price) / s.buy_price) * 100,
    };
  }, [lockedDetails, quotes]);

  const renderBarItem = useCallback((item: StockBarItemType) => {
    const code = item.stockCode || '';
    const isMarket = isMarketReview(code);
    const isSelected = selectedRecordId === item.id || selectedStockCode === code;

    return (
      <motion.div
        layout
        key={`${code}-${item.id}`}
        className="flex items-start gap-2 group"
      >
        <StockBarItemComponent
          item={item}
          isViewing={isSelected}
          onClick={onItemClick}
          onDelete={onDeleteStock}
          onReanalyze={onReanalyzeStock}
          onLock={(c, n) => void handleLockTarget(c, n)}
          isLocked={lockedDetails.has(code)}
          lockedInfo={lockedInfoOf(code)}
          onManage={(c) => {
            const ls = lockedDetails.get(c);
            if (ls) setLedgerTarget(ls);
          }}
          isDeleting={isDeleting}
          isMarketReview={isMarket}
          quote={quotes.get(code)}
          isQuoteLoading={isQuotesLoading}
          assessment={assessmentsByCode.get(code) || null}
          engineSignal={engineSignalsByCode.get(code)}
        />
      </motion.div>
    );
  }, [
    selectedRecordId,
    selectedStockCode,
    onDeleteStock,
    isDeleting,
    onItemClick,
    onReanalyzeStock,
    quotes,
    lockedDetails,
    isQuotesLoading,
    assessmentsByCode,
    isMarketReview,
    lockedInfoOf,
    engineSignalsByCode,
  ]);

  // ── 持仓特别关注：总览（只数 / 浮动盈亏合计） ──────────────────────
  const holdingItems = useMemo(() => {
    const list: { code: string; name: string; buyPrice: number; volume: number; profitPct: number; pnlValue: number }[] = [];
    lockedDetails.forEach((s, code) => {
      const q = quotes.get(code);
      if (!q || q.price == null || q.price <= 0 || !s.buy_price) return;
      const profitPct = ((q.price - s.buy_price) / s.buy_price) * 100;
      list.push({
        code,
        name: s.name || code,
        buyPrice: s.buy_price,
        volume: s.volume || 0,
        profitPct,
        pnlValue: (q.price - s.buy_price) * (s.volume || 0),
      });
    });
    // 持仓视角：按浮盈亏降序排列（仅作展示顺序，不代表价值评级）
    return list.sort((a, b) => b.profitPct - a.profitPct);
  }, [lockedDetails, quotes]);

  const totalPnlValue = holdingItems.reduce((sum, h) => sum + h.pnlValue, 0);
  const totalCost = holdingItems.reduce((sum, h) => sum + h.buyPrice * h.volume, 0);
  const totalPnlPct = totalCost > 0 ? (totalPnlValue / totalCost) * 100 : 0;

  // ── 持仓选项卡：个股栏中已标记持仓的股票（按浮盈亏降序，持仓视角） ──
  const holdingBarItems = useMemo(() => {
    const profitOf = (code: string) => {
      const s = lockedDetails.get(code);
      const q = quotes.get(code);
      if (!s || !s.buy_price || !q || q.price == null || q.price <= 0) return -Infinity;
      return ((q.price - s.buy_price) / s.buy_price) * 100;
    };
    return sortedItems
      .filter((item) => lockedDetails.has(item.stockCode))
      .sort((a, b) => profitOf(b.stockCode) - profitOf(a.stockCode));
  }, [sortedItems, lockedDetails, quotes]);

  // ── 分组实时信号摘要：各 TAB 内的买入/做T/止损预警数 ──────────
  const groupSignalSummary = useMemo(() => {
    const compute = (groupItems: StockBarItemType[]) => {
      let buyWindows = 0, t0Signals = 0, stopWarnings = 0;
      groupItems.forEach((item) => {
        if (isMarketReview(item.stockCode)) return;
        const quote = quotes.get(item.stockCode);
        if (!quote || quote.price == null || quote.price <= 0) return;
        if (item.action) {
          const ces = calcCES({ action: item.action, reportTime: item.lastAnalysisTime ?? undefined, strategy: null, currentPrice: quote.price, changePct: quote.changePct, volumeRatio: quote.volumeRatio, chip: undefined });
          if (ces && (ces.verdict === 'prime_entry' || ces.verdict === 'entry_ok')) buyWindows++;
        }
        if (quote.isTrading) {
          const sig = calcT0WatchlistSignal(quote);
          if (sig.action === 'SELL_T' || sig.action === 'BUY_T') t0Signals++;
        }
        const locked = lockedDetails.get(item.stockCode);
        if (locked && locked.buy_price > 0 && quote.price) {
          if (((quote.price - locked.buy_price) / locked.buy_price) * 100 <= -5.0) stopWarnings++;
        }
      });
      return { buyWindows, t0Signals, stopWarnings };
    };
    const nonMarket = sortedItems.filter(i => !isMarketReview(i.stockCode));
    return {
      all: compute(nonMarket),
      high: compute(tierSegments.groups.high),
      medium: compute(tierSegments.groups.medium),
      low: compute(tierSegments.groups.low),
      pending: compute(tierSegments.pending),
      holdings: compute(holdingBarItems),
    };
  }, [sortedItems, tierSegments, holdingBarItems, quotes, lockedDetails, isMarketReview]);

  // ── 选项卡数量与生效页（当前页为空时回落到第一个非空选项卡） ──
  const tabCounts: Record<StockBarTab, number> = {
    all: sortedItems.filter(item => !isMarketReview(item.stockCode)).length,
    today: todayRecommendStocks.length,
    holdings: holdingItems.length,
    high: tierSegments.groups.high.length,
    medium: tierSegments.groups.medium.length,
    low: tierSegments.groups.low.length,
    pending: tierSegments.pending.length,
    news: newsStocks.length,
  };
  // 当前展示选项卡：未显式选择时按「价值优先」回退——高价值 → 中等 → 低 → 待评估 → 持仓，
  // 保证新加入的股票（未评估）默认可见，同时避免「有持仓就默认持仓页」的误导；
  // 用户显式点击后精确展示所点档位，空档位显示空态文案而非静默跳走
  const firstNonEmptyTab: StockBarTab = FALLBACK_TAB_ORDER.find((k) => tabCounts[k] > 0) ?? 'all';
  const effectiveTab: StockBarTab = tabChosen ? activeTab : firstNonEmptyTab;

  // 资讯信号卡片点击：若该股票已在个股栏中，跳转到对应分析记录
  const handleNewsSelect = useCallback((code: string) => {
    const item = items.find((it) => {
      const eq = (c: string) => (c || '').replace(/[.SHZSZ]/g, '');
      return it.stockCode && eq(it.stockCode) === eq(code);
    });
    if (item) onItemClick(item.id);
  }, [items, onItemClick]);

  // 今日推荐点击：已在个股栏则打开报告，否则提交深度分析进入个股栏
  const handleRecommendSelect = useCallback((code: string) => {
    const eq = (c: string) => (c || '').replace(/[.SHZSZ]/g, '');
    const item = items.find((it) => it.stockCode && eq(it.stockCode) === eq(code));
    if (item) {
      onItemClick(item.id);
      return;
    }
    const stock = todayRecommendStocks.find((s) => s.code === code);
    onAddStock?.(code, stock?.name || undefined, 'manual');
  }, [items, onItemClick, onAddStock, todayRecommendStocks]);

  return (
    <aside className={`glass-card overflow-hidden flex flex-col transform-gpu ${className}`}>
      <ScrollArea
        viewportClassName="p-4"
        testId="home-stock-bar-scroll"
      >
        {/* 个股栏标题栏：标题 + 添加股票 + 状态提示 */}
        <div className="mb-3 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-[11px] font-bold text-secondary-text uppercase tracking-wider select-none">
            <svg className="h-3.5 w-3.5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
            {t('stockBar.title')}
          </span>
          <button
            type="button"
            onClick={() => setAddOpen((v) => !v)}
            aria-expanded={addOpen}
            className={`flex items-center gap-1 rounded-md px-1.5 py-1 text-[10px] font-medium transition-colors ${
              addOpen ? 'bg-primary/15 text-primary' : 'text-muted-text hover:bg-primary/10 hover:text-primary'
            }`}
          >
            <svg className="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
            {addOpen ? '收起' : '添加'}
          </button>
        </div>

        {/* 添加股票搜索（提交深度分析任务，完成后自动进入个股栏） */}
        {addOpen && (
          <div className="mb-3 rounded-xl border border-primary/20 bg-primary/5 p-2">
            <StockAutocomplete
              value={addQuery}
              onChange={setAddQuery}
              onSubmit={handleAddStock}
              placeholder="输入代码 / 名称 / 拼音搜索"
              className="!h-9 !px-2.5 !text-xs"
            />
            <div className="mt-1.5 px-0.5 text-[9px] leading-snug text-muted-text">
              添加后将自动发起深度分析，分析完成后该股进入个股栏并开始实时盯盘。
            </div>
          </div>
        )}

        {/* 今日风控预警实时日志 */}
        {alertLogs.length > 0 && (
          <div className="mb-4 rounded-xl border border-warning/20 bg-warning/5 p-3.5 animate-in fade-in duration-300">
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-1.5 text-[11px] font-bold text-warning uppercase tracking-wider select-none">
                <span className="relative flex h-2 w-2">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-red-400 opacity-75"></span>
                  <span className="relative inline-flex rounded-full h-2 w-2 bg-red-500"></span>
                </span>
                🛡️ 今日风控预警日志 ({alertLogs.length})
              </div>
              <button 
                onClick={() => setAlertLogs([])} 
                className="text-[10px] text-muted-text hover:text-foreground transition-colors"
              >
                清空
              </button>
            </div>
            <div className="max-h-36 overflow-y-auto space-y-1.5 pr-1 scrollbar-thin">
              {alertLogs.map((log) => {
                const badgeStyle = {
                  entry: 'bg-red-500/10 text-red-400 border-red-500/20',
                  profit: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
                  loss: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
                  crash: 'bg-red-600/10 text-red-500 border-red-600/20',
                  surge: 'bg-orange-500/10 text-orange-400 border-orange-500/20',
                  plunge: 'bg-red-700/10 text-red-400 border-red-700/20',
                  target: 'bg-primary/10 text-primary border-primary/25',
                }[log.type];

                const typeLabel = {
                  entry: '最佳入场',
                  profit: '持仓止盈',
                  loss: '触及止损',
                  crash: '盘中闪崩',
                  surge: '放量急拉',
                  plunge: '放量急杀',
                  target: '目标价',
                }[log.type];

                return (
                  <div key={log.id} className="flex flex-col gap-1 rounded bg-card/40 border border-border/40 p-2 text-[10px] hover:bg-card/70 transition-colors">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-foreground">{log.name} ({log.code})</span>
                      <span className="text-[9px] text-muted-text font-mono">{log.time}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className={`px-1 rounded border text-[8px] font-bold ${badgeStyle}`}>{typeLabel}</span>
                      <span className="text-secondary-text truncate flex-1">{log.message}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {isLoading ? (
          <DashboardStateBlock
            loading
            compact
            title={t('stockBar.loading')}
          />
        ) : items.length === 0 ? (
          <DashboardStateBlock
            title={t('stockBar.emptyTitle')}
            description={addOpen ? t('stockBar.emptyDescription') : '点击上方「添加」按钮搜索股票，或完成首次分析后自动展示'}
            icon={(
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            )}
          />
        ) : (
          <LayoutGroup>
            <div className="space-y-1.5">
              {/* 价值评估状态条：最后更新时间 + 手动触发 */}
              <div className="flex items-center gap-2 rounded-lg border border-primary/20 bg-primary/5 px-2 py-1.5">
                <span className="text-[10px] font-semibold text-secondary-text">📊 价值评估</span>
                <span className="text-[10px] font-mono text-muted-text">
                  {assessmentData?.last_updated_at
                    ? `更新 ${formatAssessmentTime(assessmentData.last_updated_at)}${assessmentData.session ? ` · ${assessmentData.session === 'open' ? '开盘后' : '收盘后'}` : ''}`
                    : '暂无评估数据'}
                </span>
                <button
                  type="button"
                  onClick={handleRefreshAssessments}
                  disabled={refreshingAssessments || isAssessing}
                  aria-label="立即执行价值评估"
                  className="ml-auto flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-medium text-primary hover:bg-primary/10 transition-colors disabled:opacity-40"
                >
                  <RefreshCw className={`h-3 w-3 ${refreshingAssessments ? 'animate-spin' : ''}`} />
                  {refreshingAssessments ? '评估中' : '评估'}
                </button>
              </div>

              {/* 实时盯盘快捷过滤器：买入时机 / 做T机会 / 触及止损（点击展开对应的个股卡片） */}
              <div className="flex flex-col gap-2 rounded-lg border border-primary/15 bg-primary/[0.04] p-2">
                <div className="flex flex-wrap items-center gap-3 text-[10px] leading-none">
                  <span className="flex items-center gap-1 font-bold text-primary/90">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                    实时盯盘
                  </span>
                  
                  <button 
                    type="button"
                    onClick={() => setActiveSignal(prev => prev === 'buy' ? null : 'buy')}
                    className={`flex items-center gap-1 px-2 py-1.5 rounded-md transition-all cursor-pointer ${activeSignal === 'buy' ? 'bg-danger/15 text-danger font-bold ring-1 ring-danger/30 shadow-sm' : 'text-muted-text hover:bg-black/5 hover:text-foreground'}`}
                  >
                    ⚡ 买入时机
                    <span className={`font-mono font-bold ${liveWatchSummary.buyWindows > 0 ? (activeSignal === 'buy' ? 'text-danger' : 'text-danger') : ''}`}>{liveWatchSummary.buyWindows}</span>
                  </button>

                  <button 
                    type="button"
                    onClick={() => setActiveSignal(prev => prev === 't0' ? null : 't0')}
                    className={`flex items-center gap-1 px-2 py-1.5 rounded-md transition-all cursor-pointer ${activeSignal === 't0' ? 'bg-amber-400/15 text-amber-500 font-bold ring-1 ring-amber-400/30 shadow-sm' : 'text-muted-text hover:bg-black/5 hover:text-foreground'}`}
                  >
                    🔄 做T机会
                    <span className={`font-mono font-bold ${liveWatchSummary.t0Signals > 0 ? (activeSignal === 't0' ? 'text-amber-500' : 'text-amber-400') : ''}`}>{liveWatchSummary.t0Signals}</span>
                  </button>

                  <button 
                    type="button"
                    onClick={() => setActiveSignal(prev => prev === 'stop' ? null : 'stop')}
                    className={`flex items-center gap-1 px-2 py-1.5 rounded-md transition-all cursor-pointer ${activeSignal === 'stop' ? 'bg-success/15 text-success font-bold ring-1 ring-success/30 shadow-sm' : 'text-muted-text hover:bg-black/5 hover:text-foreground'}`}
                  >
                    ⚠ 触及止损
                    <span className={`font-mono font-bold ${liveWatchSummary.stopWarnings > 0 ? (activeSignal === 'stop' ? 'text-success' : 'text-success') : ''}`}>{liveWatchSummary.stopWarnings}</span>
                  </button>
                </div>

                {/* 展开的卡片列表 */}
                <AnimatePresence>
                  {activeSignal && (
                    <motion.div
                      initial={{ height: 0, opacity: 0 }}
                      animate={{ height: 'auto', opacity: 1 }}
                      exit={{ height: 0, opacity: 0 }}
                      className="overflow-hidden"
                    >
                      <div className="mt-2 space-y-2 border-t border-primary/10 pt-3 pb-1">
                        {activeSignal === 'buy' && liveWatchSummary.buyItems.length > 0 ? liveWatchSummary.buyItems.map(renderBarItem) : null}
                        {activeSignal === 't0' && liveWatchSummary.t0Items.length > 0 ? liveWatchSummary.t0Items.map(renderBarItem) : null}
                        {activeSignal === 'stop' && liveWatchSummary.stopItems.length > 0 ? liveWatchSummary.stopItems.map(renderBarItem) : null}
                        
                        {(activeSignal === 'buy' && liveWatchSummary.buyItems.length === 0) || 
                         (activeSignal === 't0' && liveWatchSummary.t0Items.length === 0) || 
                         (activeSignal === 'stop' && liveWatchSummary.stopItems.length === 0) ? (
                          <div className="text-center text-[10px] text-muted-text py-2 bg-background/40 rounded-lg">暂无符合当前条件的个股</div>
                        ) : null}
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>

              {/* 大盘复盘置顶 */}
              {sortedItems.filter((item) => isMarketReview(item.stockCode)).map(renderBarItem)}

              {/* 排序模式：价值 / 引擎评分 / 实时涨幅 */}
              <div className="flex items-center justify-between gap-2 px-2 pt-2 pb-0">
                <span className="text-[9px] font-semibold text-muted-text/70 uppercase tracking-wider select-none">
                  排序
                </span>
                <div role="group" aria-label="个股排序方式" className="flex gap-1">
                  {STOCK_BAR_SORTS.map((sm) => {
                    const active = sortMode === sm.key;
                    return (
                      <button
                        key={sm.key}
                        type="button"
                        aria-label={sm.title}
                        aria-pressed={active}
                        onClick={() => setSortMode(sm.key)}
                        className={`rounded-md px-2 py-0.5 text-[10px] font-medium transition-colors ${
                          active
                            ? 'bg-primary/15 text-primary ring-1 ring-primary/25'
                            : 'text-muted-text hover:bg-surface/60 hover:text-foreground ring-1 ring-border/40'
                        }`}
                      >
                        {sm.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 选项卡：App底部导航栏风格的图标+角标设计 */}
              <div
                role="tablist"
                aria-label="个股栏视图切换"
                data-testid="stock-bar-tabs"
                className="flex flex-wrap items-end justify-start gap-4 px-2 py-3"
              >
                {STOCK_BAR_TABS.map((tab) => {
                  const active = effectiveTab === tab.key;
                  const count = tabCounts[tab.key];
                  return (
                    <button
                      key={tab.key}
                      type="button"
                      role="tab"
                      id={`stock-bar-tab-${tab.key}`}
                      aria-selected={active}
                      aria-controls={`stock-bar-panel-${tab.key}`}
                      onClick={() => {
                        setActiveTab(tab.key);
                        setTabChosen(true);
                      }}
                      className="group relative flex flex-col items-center justify-center gap-1.5 focus:outline-none"
                    >
                      {/* 图标容器 */}
                      <div
                        className={`relative flex h-10 w-10 items-center justify-center rounded-2xl transition-all duration-300 ${
                          active
                            ? 'bg-primary/10 text-primary shadow-sm ring-1 ring-primary/20 scale-110'
                            : 'bg-surface/50 text-muted-text hover:bg-surface hover:text-foreground ring-1 ring-border/50 hover:ring-border hover:shadow-sm'
                        }`}
                      >
                        <tab.Icon className={`h-5 w-5 transition-transform ${active ? 'scale-110' : 'group-hover:scale-110'}`} />
                        
                        {/* 数量角标 (类似 iOS 通知角标) */}
                        {count > 0 && (
                          <div className={`absolute -right-2 -top-2 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[9px] font-bold tracking-tighter text-white shadow-sm ring-2 ring-background transition-transform ${active ? 'scale-110' : ''}`}
                               style={{ backgroundColor: active ? 'hsl(var(--primary))' : 'hsl(var(--danger))' }}>
                            {count > 99 ? '99+' : count}
                          </div>
                        )}
                      </div>
                      {/* 文字标签 */}
                      <span className={`text-[10px] font-medium transition-colors ${active ? 'text-primary' : 'text-muted-text group-hover:text-foreground'}`}>
                        {tab.label}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* 内容区 */}
              <AnimatePresence mode="wait">
                <motion.div
                  key={effectiveTab}
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.2 }}
                >
                  {/* 全部个股选项卡 — 按分组渲染 + 顶部信号摘要 */}
                  {effectiveTab === 'all' && (
                    <div role="tabpanel" id="stock-bar-panel-all" aria-labelledby="stock-bar-tab-all" className="space-y-3">
                      {/* 实时信号摘要条 */}
                      {(groupSignalSummary.all.buyWindows > 0 || groupSignalSummary.all.t0Signals > 0 || groupSignalSummary.all.stopWarnings > 0) && (
                        <div className="flex flex-wrap items-center gap-2.5 rounded-lg border border-primary/20 bg-primary/[0.04] px-2.5 py-1.5 text-[10px] leading-none">
                          {groupSignalSummary.all.buyWindows > 0 && (
                            <span className="flex items-center gap-1 font-bold text-danger"><span className="h-1.5 w-1.5 rounded-full bg-danger animate-pulse" />⚡ {groupSignalSummary.all.buyWindows} 入场机会</span>
                          )}
                          {groupSignalSummary.all.t0Signals > 0 && (
                            <span className="flex items-center gap-1 font-bold text-amber-400"><span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />🔄 {groupSignalSummary.all.t0Signals} 做T信号</span>
                          )}
                          {groupSignalSummary.all.stopWarnings > 0 && (
                            <span className="flex items-center gap-1 font-bold text-success">⚠ {groupSignalSummary.all.stopWarnings} 触及止损</span>
                          )}
                        </div>
                      )}
                      {sortMode === 'engine' ? (
                        /* 引擎评分视图：扁平化按评分降序（真正的「引擎优先」视角） */
                        <>
                          <div className="flex items-center gap-1.5 px-1 text-[10px] font-bold text-violet-400">
                            <span className="h-1.5 w-1.5 rounded-full bg-violet-400" />⚙ 引擎评分视图（评分高者在前）
                            {engineSignalsByCode.size === 0 && (
                              <span className="font-normal text-muted-text/60">· 信号加载中，缺失评分沉底</span>
                            )}
                          </div>
                          {sortedItems.filter((i) => !isMarketReview(i.stockCode)).map(renderBarItem)}
                        </>
                      ) : (
                        <>
                          {/* 持仓分组 */}
                          {holdingBarItems.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-[10px] font-bold text-amber-400">
                                <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />💼 持仓 ({holdingBarItems.length})
                                {groupSignalSummary.holdings.stopWarnings > 0 && <span className="text-danger ml-1">· ⚠ {groupSignalSummary.holdings.stopWarnings} 触止损</span>}
                              </div>
                              {holdingBarItems.map(renderBarItem)}
                            </div>
                          )}
                          {/* 高价值分组 */}
                          {tierSegments.groups.high.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-[10px] font-bold text-emerald-400">
                                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />高价值 ({tierSegments.groups.high.length})
                                {groupSignalSummary.high.buyWindows > 0 && <span className="text-danger ml-1">· ⚡ {groupSignalSummary.high.buyWindows} 入场</span>}
                                {groupSignalSummary.high.t0Signals > 0 && <span className="text-amber-400 ml-1">· 🔄 {groupSignalSummary.high.t0Signals} 做T</span>}
                              </div>
                              {tierSegments.groups.high.map(renderBarItem)}
                            </div>
                          )}
                          {/* 中等价值分组 */}
                          {tierSegments.groups.medium.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-[10px] font-bold text-amber-400/80">
                                <span className="h-1.5 w-1.5 rounded-full bg-amber-400/60" />中等价值 ({tierSegments.groups.medium.length})
                                {groupSignalSummary.medium.t0Signals > 0 && <span className="text-amber-400 ml-1">· 🔄 {groupSignalSummary.medium.t0Signals} 做T</span>}
                              </div>
                              {tierSegments.groups.medium.map(renderBarItem)}
                            </div>
                          )}
                          {/* 低价值分组 */}
                          {tierSegments.groups.low.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-[10px] font-bold text-red-400/80">
                                <span className="h-1.5 w-1.5 rounded-full bg-red-400/60" />低价值 ({tierSegments.groups.low.length})
                              </div>
                              {tierSegments.groups.low.map(renderBarItem)}
                            </div>
                          )}
                          {/* 待评估分组 */}
                          {tierSegments.pending.length > 0 && (
                            <div className="space-y-1.5 opacity-70">
                              <div className="flex items-center gap-1.5 px-1 text-[10px] font-bold text-muted-text">
                                <span className="h-1.5 w-1.5 rounded-full bg-muted-text/50" />待评估 ({tierSegments.pending.length})
                              </div>
                              {tierSegments.pending.map(renderBarItem)}
                            </div>
                          )}
                        </>
                      )}
                      {/* 空态 */}
                      {sortedItems.filter(i => !isMarketReview(i.stockCode)).length === 0 && (
                        <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-[10px] text-muted-text">暂无监控个股，请在上方搜索添加。</div>
                      )}
                    </div>
                  )}

              {/* 今日推荐选项卡：最新筛选任务精选池（未分析点击即提交深度分析） */}
              {effectiveTab === 'today' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-today"
                  aria-labelledby="stock-bar-tab-today"
                  className="space-y-1.5"
                >
                  {todayRecommendStocks.length > 0 ? (
                    <>
                      <div className="flex flex-wrap items-center gap-1.5 px-1 text-[10px] font-bold text-amber-400">
                        <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />
                        🎯 今日精选（{todayRecommendStocks.length} 只）
                        {todayRecommendTime && (
                          <span className="font-normal text-muted-text">· {todayRecommendTime}</span>
                        )}
                        <span className="font-normal text-muted-text/70">点击查看 / 提交分析</span>
                      </div>
                      {todayRecommendStocks.map((stock) => {
                        const quote = quotes.get(stock.code);
                        const price = quote?.price ?? stock.price;
                        const changePct = quote?.changePct ?? stock.change_pct;
                        return (
                          <button
                            key={stock.code}
                            type="button"
                            onClick={() => handleRecommendSelect(stock.code)}
                            className="w-full rounded-xl border border-amber-500/20 bg-amber-500/[0.04] p-2 text-left transition-colors hover:border-amber-500/40 hover:bg-amber-500/[0.08]"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex min-w-0 items-center gap-1.5">
                                <span className="truncate text-xs font-bold text-foreground">{stock.name || stock.code}</span>
                                <span className="shrink-0 font-mono text-[10px] text-muted-text">{stock.code}</span>
                              </div>
                              <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-bold ${
                                (stock.score ?? 0) >= 80
                                  ? 'bg-danger/10 text-danger'
                                  : 'bg-amber-500/15 text-amber-400'
                              }`}>
                                {(stock.score ?? 0) >= 80 ? '🔥' : '⭐'} {stock.score ?? '-'}分
                              </span>
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px]">
                              {typeof price === 'number' && price > 0 ? (
                                <span className="font-mono text-foreground">{price.toFixed(2)}</span>
                              ) : null}
                              {typeof changePct === 'number' && (
                                <span className={`font-mono ${changePct >= 0 ? 'text-danger' : 'text-success'}`}>
                                  {changePct >= 0 ? '+' : ''}{changePct.toFixed(2)}%
                                </span>
                              )}
                              <span className="text-muted-text">短期 {stock.short_term || '观察'}</span>
                            </div>
                            {stock.reason ? (
                              <p className="mt-1 line-clamp-2 text-[10px] leading-relaxed text-muted-text">{stock.reason}</p>
                            ) : null}
                          </button>
                        );
                      })}
                    </>
                  ) : (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-[10px] text-muted-text">
                      暂无今日推荐。前往「选股」页提交筛选任务后，精选池将自动展示在这里。
                    </div>
                  )}
                </div>
              )}

              {/* 持仓选项卡：成本 / 浮盈亏 / 止损做T提醒（持仓视角，与价值评级无关） */}
              {effectiveTab === 'holdings' && (
                <div role="tabpanel" id="stock-bar-panel-holdings" aria-labelledby="stock-bar-tab-holdings" className="space-y-1.5">
                  {holdingItems.length > 0 && (
                    <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 p-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-1.5 text-[11px] font-bold text-amber-400 uppercase tracking-wider select-none">
                          <span className="relative flex h-2 w-2">
                            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-amber-400 opacity-75"></span>
                            <span className="relative inline-flex rounded-full h-2 w-2 bg-amber-500"></span>
                          </span>
                          💼 持仓盯盘（{holdingItems.length} 只）
                        </span>
                        <span
                          className={`text-[11px] font-mono font-bold ${totalPnlValue >= 0 ? 'text-danger' : 'text-success'}`}
                          title="按持仓成本与当前价估算"
                        >
                          浮盈亏 {totalPnlValue >= 0 ? '+' : ''}{totalPnlValue.toFixed(0)} 元（{totalPnlPct >= 0 ? '+' : ''}{totalPnlPct.toFixed(1)}%）
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {holdingItems.map((h) => (
                          <span
                            key={h.code}
                            className={`inline-flex items-center gap-0.5 rounded border px-1 py-0.5 text-[9px] font-mono leading-none ${
                              h.profitPct >= 0
                                ? 'border-danger/20 bg-danger/5 text-danger'
                                : 'border-success/20 bg-success/5 text-success'
                            }`}
                            title={`${h.name} · 成本 ${h.buyPrice.toFixed(2)}`}
                          >
                            {h.name.length > 4 ? `${h.name.slice(0, 4)}…` : h.name}
                            {h.profitPct >= 0 ? '+' : ''}{h.profitPct.toFixed(1)}%
                          </span>
                        ))}
                      </div>
                      {/* 止损预警列表 */}
                      {groupSignalSummary.holdings.stopWarnings > 0 && (
                        <div className="mt-2 space-y-1">
                          <div className="text-[9px] font-bold text-danger mb-1">⚠ 以下持仓已触及止损预警：</div>
                          {holdingBarItems.filter((item) => {
                            const locked = lockedDetails.get(item.stockCode);
                            const q = quotes.get(item.stockCode);
                            if (!locked?.buy_price || !q?.price) return false;
                            return ((q.price - locked.buy_price) / locked.buy_price) * 100 <= -5.0;
                          }).map((item) => {
                            const locked = lockedDetails.get(item.stockCode)!;
                            const q = quotes.get(item.stockCode)!;
                            const pnl = ((q.price! - locked.buy_price) / locked.buy_price) * 100;
                            return (
                              <div key={item.stockCode} className="flex items-center gap-2 rounded-md border border-danger/30 bg-danger/5 px-2 py-1 text-[9px]">
                                <span className="font-bold text-danger">{item.stockName || item.stockCode}</span>
                                <span className="font-mono text-danger">{pnl.toFixed(1)}%</span>
                                <span className="text-muted-text ml-auto font-mono">止损位 {(locked.buy_price * 0.92).toFixed(2)}</span>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                  {holdingBarItems.length > 0 ? (
                    <div className="space-y-1.5">
                      {holdingBarItems.map(renderBarItem)}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-[10px] text-muted-text">
                      {holdingItems.length > 0
                        ? '持仓未加入个股栏：点击上方「添加」搜索股票，加入后可查看完整盯盘卡片。'
                        : '暂无持仓个股。点击个股卡片上的「标记买入」后，将在这里展示成本与浮盈亏。'}
                    </div>
                  )}
                  {holdingBarItems.length > 0 && holdingItems.length > holdingBarItems.length && (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-1 text-center text-[9px] leading-snug text-muted-text">
                      另有 {holdingItems.length - holdingBarItems.length} 只持仓未加入个股栏，可在上方「添加」中搜索加入。
                    </div>
                  )}
                </div>
              )}

              {/* 价值选项卡：真实高价值 / 中等价值 / 低价值（按评估分排序，与持仓无关） */}
              {(effectiveTab === 'high' || effectiveTab === 'medium' || effectiveTab === 'low') && (
                <div
                  role="tabpanel"
                  id={`stock-bar-panel-${effectiveTab}`}
                  aria-labelledby={`stock-bar-tab-${effectiveTab}`}
                  className={`p-1.5 ${TIER_SEGMENT_META[effectiveTab].className}`}
                >
                  <div className={`flex items-center gap-1.5 px-1 py-0.5 text-[10px] font-bold select-none ${TIER_SEGMENT_META[effectiveTab].text}`}>
                    <span className={`h-1.5 w-1.5 rounded-full ${TIER_SEGMENT_META[effectiveTab].dot}`} />
                    {TIER_SEGMENT_META[effectiveTab].label}
                    <span className="font-normal text-muted-text">
                      {TIER_SEGMENT_META[effectiveTab].hint} ({tierSegments.groups[effectiveTab].length})
                    </span>
                  </div>
                  {/* 该分组实时信号摘要 */}
                  {(groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].buyWindows > 0 || groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].t0Signals > 0 || groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].stopWarnings > 0) && (
                    <div className="flex flex-wrap items-center gap-2 rounded-md border border-primary/15 bg-primary/[0.03] px-2 py-1 mt-1 text-[9px] leading-none">
                      {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].buyWindows > 0 && (
                        <span className="flex items-center gap-1 font-bold text-danger"><span className="h-1.5 w-1.5 rounded-full bg-danger animate-pulse" />⚡ {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].buyWindows} 入场机会</span>
                      )}
                      {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].t0Signals > 0 && (
                        <span className="flex items-center gap-1 font-bold text-amber-400"><span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />🔄 {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].t0Signals} 做T信号</span>
                      )}
                      {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].stopWarnings > 0 && (
                        <span className="flex items-center gap-1 font-bold text-success">⚠ {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].stopWarnings} 触及止损</span>
                      )}
                    </div>
                  )}
                  <div className="mt-1 space-y-1.5">
                    {tierSegments.groups[effectiveTab].length > 0 ? (
                      tierSegments.groups[effectiveTab].map(renderBarItem)
                    ) : (
                      <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-[10px] text-muted-text">
                        暂无{TIER_SEGMENT_META[effectiveTab].label}个股。点击上方「评估」或等待每日评估窗口后自动归入。
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* 待评估选项卡：数据不足 / 未到评估窗口 */}
              {effectiveTab === 'pending' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-pending"
                  aria-labelledby="stock-bar-tab-pending"
                  className="rounded-xl border border-border/40 bg-surface/30 p-1.5"
                >
                  <div className="flex items-center gap-1.5 px-1 py-0.5 text-[10px] font-bold text-muted-text select-none">
                    <span className="h-1.5 w-1.5 rounded-full bg-muted-text/50" />
                    待评估标的
                    <span className="font-normal text-muted-text">({tierSegments.pending.length})</span>
                  </div>
                  <div className="mt-1 space-y-1.5 opacity-70">
                    {tierSegments.pending.length > 0 ? (
                      tierSegments.pending.map(renderBarItem)
                    ) : (
                      <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-[10px] text-muted-text">
                        暂无待评估标的，所有个股均已获得最新评级。
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* 资讯信号选项卡：全球资讯 → 个股影响权重（资讯面 70% + 外围姿态 30%） */}
              {effectiveTab === 'news' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-news"
                  aria-labelledby="stock-bar-tab-news"
                  className="space-y-1.5"
                >
                  <NewsSignalList
                    stocks={newsStocks}
                    meta={newsMeta}
                    isLoading={isNewsLoading}
                    onRefresh={() => { void mutateNewsLinks(); }}
                    onSelect={handleNewsSelect}
                  />
                </div>
              )}
                </motion.div>
              </AnimatePresence>
            </div>
          </LayoutGroup>
        )}
      </ScrollArea>
      
      {ledgerTarget && (
        <TransactionLedgerModal
          visible={!!ledgerTarget}
          stock={ledgerTarget}
          currentPrice={quotes.get(ledgerTarget.code)?.price ?? null}
          onClose={() => setLedgerTarget(null)}
          onSuccess={() => {
            lockedStocksApi.getLockedStocks('active').then((res) => {
              if (res.success && res.data) {
                const m = new Map<string, LockedStock>();
                res.data.forEach((s) => m.set(s.code, s));
                setLockedDetails(m);
              }
            }).catch(() => {});
          }}
        />
      )}
    </aside>
  );
};
