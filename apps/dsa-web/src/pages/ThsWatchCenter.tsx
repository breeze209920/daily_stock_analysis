import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import { ThsLoginModal } from '../components/broker/ThsLoginModal';
import { ConfirmDialog } from '../components/common/ConfirmDialog';
import { brokerThsApi } from '../api/brokerThs';
import type { BrokerEntrust, BrokerPosition, BrokerRiskStatus, BrokerTrade } from '../api/brokerThs';
import { klineApi } from '../api/kline';
import type { RealtimeQuote } from '../api/kline';
import { KLineViewButton } from '../components/charts/KLineViewButton';
import { IntradayMiniChart } from '../components/charts/IntradayMiniChart';
import { calcT0WatchlistSignal } from '../utils/t0WatchlistSignal';
import { calcT0Review } from '../utils/t0Review';
import type { T0CardSignal } from '../utils/t0WatchlistSignal';

interface AccountInfo {
  total_asset: number;
  available_cash: number;
  market_value: number;
  total_profit: number;
}

type OrderSide = 'buy' | 'sell';

interface PendingOrder {
  side: OrderSide;
  security: string;
  price: number;
  amount: number;
}

interface OrderMessage {
  type: 'success' | 'error';
  text: string;
}

interface WatchSignal {
  quote: RealtimeQuote;
  signal: T0CardSignal;
}

interface WatchSignal {
  quote: RealtimeQuote;
  signal: T0CardSignal;
}

interface AutoTradeSettings {
  master: boolean;
  maxOrderAmount: number;
  cooldownSec: number;
  dailyLimit: number;
}

interface AutoTradeLogItem {
  time: string;
  symbol: string;
  name: string;
  direction: OrderSide;
  price: number;
  amount: number;
  message: string;
  ok: boolean;
}

const DEFAULT_AUTO_TRADE_SETTINGS: AutoTradeSettings = {
  master: false,
  maxOrderAmount: 10000,
  cooldownSec: 300,
  dailyLimit: 5,
};

function loadFromStorage<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (raw) return { ...(fallback as Record<string, unknown>), ...JSON.parse(raw) } as T;
  } catch {
    // 忽略损坏的本地缓存
  }
  return fallback;
}

export const ThsWatchCenter: React.FC = () => {
  const [isLoginModalOpen, setIsLoginModalOpen] = useState(false);
  const [isConnected, setIsConnected] = useState(false);
  const [nodeHealthy, setNodeHealthy] = useState(true);
  const [lastSyncAt, setLastSyncAt] = useState<Date | null>(null);
  const [accountInfo, setAccountInfo] = useState<AccountInfo | null>(null);
  const [positions, setPositions] = useState<BrokerPosition[]>([]);
  const [orders, setOrders] = useState<BrokerEntrust[]>([]);
  const [trades, setTrades] = useState<BrokerTrade[]>([]);
  const [loading, setLoading] = useState(false);
  const [watchSignals, setWatchSignals] = useState<Record<string, WatchSignal>>({});

  // 交易操作区
  const [orderSide, setOrderSide] = useState<OrderSide>('buy');
  const [orderSymbol, setOrderSymbol] = useState('');
  const [orderPrice, setOrderPrice] = useState('');
  const [orderAmount, setOrderAmount] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [pendingOrder, setPendingOrder] = useState<PendingOrder | null>(null);
  const [cancelTarget, setCancelTarget] = useState<string | null>(null);
  const [cancelAllOpen, setCancelAllOpen] = useState(false);
  const [orderMessage, setOrderMessage] = useState<OrderMessage | null>(null);
  const [autoTradeSettings, setAutoTradeSettings] = useState<AutoTradeSettings>(() =>
    loadFromStorage('thsAutoTradeSettings', DEFAULT_AUTO_TRADE_SETTINGS)
  );
  const [autoTradeStocks, setAutoTradeStocks] = useState<Record<string, boolean>>(() =>
    loadFromStorage('thsAutoTradeStocks', {})
  );
  const [autoTradeLog, setAutoTradeLog] = useState<AutoTradeLogItem[]>([]);
  const [riskStatus, setRiskStatus] = useState<BrokerRiskStatus | null>(null);
  const [expandedReview, setExpandedReview] = useState<Record<string, boolean>>({});
  const [armTarget, setArmTarget] = useState<{ key: string; name: string } | null>(null);
  const [notifyEnabled, setNotifyEnabled] = useState<boolean>(() => {
    try {
      return localStorage.getItem('thsNotifyEnabled') === '1';
    } catch {
      return false;
    }
  });
  const messageTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const seenRef = useRef<{ orders: Set<string>; trades: Set<string> }>({ orders: new Set(), trades: new Set() });
  const primedRef = useRef(false);
  const priceHistoryRef = useRef<Record<string, number[]>>({});
  const orderAreaRef = useRef<HTMLDivElement | null>(null);
  const positionsRef = useRef<BrokerPosition[]>(positions);
  const autoTradeSettingsRef = useRef(autoTradeSettings);
  const autoTradeStocksRef = useRef(autoTradeStocks);
  const lastAutoTradeRef = useRef<Record<string, { ts: number; dir: OrderSide }>>({});
  const autoTradeDailyRef = useRef({ date: '', count: 0 });
  const autoTradeInFlightRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    return () => {
      if (messageTimer.current) {
        clearTimeout(messageTimer.current);
      }
    };
  }, []);

  useEffect(() => {
    positionsRef.current = positions;
  }, [positions]);

  useEffect(() => {
    autoTradeSettingsRef.current = autoTradeSettings;
  }, [autoTradeSettings]);

  useEffect(() => {
    autoTradeStocksRef.current = autoTradeStocks;
  }, [autoTradeStocks]);

  useEffect(() => {
    try {
      localStorage.setItem('thsAutoTradeSettings', JSON.stringify(autoTradeSettings));
    } catch {
      // localStorage 不可用时忽略
    }
  }, [autoTradeSettings]);

  useEffect(() => {
    try {
      localStorage.setItem('thsAutoTradeStocks', JSON.stringify(autoTradeStocks));
    } catch {
      // localStorage 不可用时忽略
    }
  }, [autoTradeStocks]);

  useEffect(() => {
    try {
      localStorage.setItem('thsNotifyEnabled', notifyEnabled ? '1' : '0');
    } catch {
      // localStorage 不可用时忽略
    }
  }, [notifyEnabled]);

  const showOrderMessage = useCallback((type: 'success' | 'error', text: string) => {
    if (messageTimer.current) {
      clearTimeout(messageTimer.current);
    }
    setOrderMessage({ type, text });
    messageTimer.current = setTimeout(() => setOrderMessage(null), 6000);
  }, []);

  const notify = useCallback(
    (title: string, body: string) => {
      if (!notifyEnabled) return;
      try {
        if (typeof Notification === 'undefined') return;
        if (Notification.permission === 'granted') {
          new Notification(title, { body });
        } else if (Notification.permission !== 'denied') {
          void Notification.requestPermission().then((perm) => {
            if (perm === 'granted') new Notification(title, { body });
          });
        }
      } catch {
        // 通知不可用时忽略
      }
    },
    [notifyEnabled]
  );

  const appendAutoTradeLog = useCallback((item: Omit<AutoTradeLogItem, 'time'>) => {
    setAutoTradeLog((prev) =>
      [{ ...item, time: new Date().toLocaleTimeString('zh-CN') }, ...prev].slice(0, 50)
    );
  }, []);

  const fetchBrokerData = useCallback(async () => {
    setLoading(true);
    try {
      const [accData, posData, orderData, tradeData, riskData] = await Promise.all([
        brokerThsApi.getAccount(),
        brokerThsApi.getPositions(),
        brokerThsApi.getOrders(),
        brokerThsApi.getTrades(),
        brokerThsApi.getRisk().catch(() => null),
      ]);
      setAccountInfo(accData);
      setPositions(posData);
      setOrders(orderData);
      setTrades(tradeData);
      if (riskData) setRiskStatus(riskData);
      setIsConnected(true);

      // 新委托/新成交浏览器通知（首次拉取只登记不通知）
      const seen = seenRef.current;
      if (!primedRef.current) {
        primedRef.current = true;
        for (const o of orderData) {
          seen.orders.add(o.entrust_no || `${o.symbol}-${o.entrust_time}`);
        }
        for (const t of tradeData) {
          seen.trades.add(t.deal_no || `${t.symbol}-${t.deal_time}`);
        }
      } else {
        for (const o of orderData) {
          const k = o.entrust_no || `${o.symbol}-${o.entrust_time}`;
          if (!seen.orders.has(k)) {
            seen.orders.add(k);
            notify('新委托已提交', `${o.name || o.symbol} ${o.operation || ''} ${o.amount} 股 @ ${o.price.toFixed(2)}`);
          }
        }
        for (const t of tradeData) {
          const k = t.deal_no || `${t.symbol}-${t.deal_time}`;
          if (!seen.trades.has(k)) {
            seen.trades.add(k);
            notify('新成交回报', `${t.name || t.symbol} ${t.operation || ''} ${t.amount} 股 @ ${t.price.toFixed(2)}，金额 ${t.amount_money.toFixed(2)} 元`);
          }
        }
      }
    } catch (err) {
      console.error('Failed to fetch broker data', err);
      showOrderMessage('error', '拉取账户数据失败，请检查 Windows 节点与后端配置');
    } finally {
      setLoading(false);
    }
  }, [showOrderMessage, notify]);

  const handleLoginSuccess = () => {
    setIsConnected(true);
    fetchBrokerData();
  };

  // ── 节点心跳：每 30s 校验节点真实连通性 ───────────────────────────
  useEffect(() => {
    if (!isConnected) return;
    let cancelled = false;
    const beat = async () => {
      try {
        await brokerThsApi.sync();
        if (!cancelled) {
          setNodeHealthy(true);
          setLastSyncAt(new Date());
        }
      } catch {
        if (!cancelled) setNodeHealthy(false);
      }
    };
    beat();
    const timer = setInterval(beat, 30000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [isConnected]);

  // ── 实时盯盘信号：按持仓轮询行情并计算 T+0 信号 ──────────────────
  const positionCodes = useMemo(
    () => positions.map((p) => p.symbol.slice(-6)).filter(Boolean).join(','),
    [positions]
  );

  const review = useMemo(() => calcT0Review(trades), [trades]);

  useEffect(() => {
    if (!isConnected || !positionCodes) return;
    const codes = positionCodes.split(',');
    let cancelled = false;
    const loadQuotes = async () => {
      try {
        const res = await klineApi.getRealtimeQuotesBatch(codes);
        if (cancelled) return;
        const next: Record<string, WatchSignal> = {};
        for (const quote of res.items) {
          const key = quote.stockCode?.slice(-6);
          if (!key) continue;
          const history = priceHistoryRef.current[key] ?? [];
          const price = quote.price;
          const nextHistory = price && price > 0 ? [...history, price].slice(-30) : history;
          priceHistoryRef.current[key] = nextHistory;
          next[key] = { quote, signal: calcT0WatchlistSignal(quote, nextHistory) };
        }
        setWatchSignals(next);
      } catch {
        // 行情源不可用时静默保留上次信号
      }
    };
    loadQuotes();
    const timer = setInterval(loadQuotes, 10000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [isConnected, positionCodes]);

  const maybeAutoTrade = useCallback(
    async (pos: BrokerPosition, item: WatchSignal): Promise<boolean> => {
      const key = pos.symbol.slice(-6);
      const { signal, quote } = item;
      if (signal.action !== 'BUY_T' && signal.action !== 'SELL_T') return false;
      const settings = autoTradeSettingsRef.current;
      if (!settings.master || !autoTradeStocksRef.current[key]) return false;

      const today = new Date().toISOString().slice(0, 10);
      const daily = autoTradeDailyRef.current;
      if (daily.date !== today) {
        daily.date = today;
        daily.count = 0;
      }
      if (daily.count >= settings.dailyLimit) return false;

      const dir: OrderSide = signal.action === 'SELL_T' ? 'sell' : 'buy';
      const now = Date.now();
      const last = lastAutoTradeRef.current[key];
      if (last && last.dir === dir && now - last.ts < settings.cooldownSec * 1000) return false;
      if (autoTradeInFlightRef.current.has(key)) return false;

      const price = quote.price ?? quote.prevClose;
      if (!price || price <= 0) return false;

      let amount: number;
      if (dir === 'buy') {
        amount = Math.max(100, Math.floor(settings.maxOrderAmount / price));
      } else {
        const avail = pos.available_amount || pos.amount;
        if (avail <= 0) return false;
        amount = Math.min(avail, Math.max(100, Math.floor(settings.maxOrderAmount / price)));
        if (amount <= 0) amount = avail; // 零股可全部卖出
      }

      autoTradeInFlightRef.current.add(key);
      try {
        const res =
          dir === 'buy'
            ? await brokerThsApi.buy({ security: key, price, amount }, true)
            : await brokerThsApi.sell({ security: key, price, amount }, true);
        lastAutoTradeRef.current[key] = { ts: now, dir };
        daily.count += 1;
        appendAutoTradeLog({ symbol: key, name: pos.name, direction: dir, price, amount, message: res.message, ok: true });
        showOrderMessage('success', `自动委托已提交 ${pos.name} ${dir === 'buy' ? '买入' : '卖出'} ${amount} 股 @ ${price.toFixed(2)}`);
        notify('自动委托已提交', `${pos.name} ${dir === 'buy' ? '买入' : '卖出'} ${amount} 股 @ ${price.toFixed(2)}`);
        void fetchBrokerData();
        return true;
      } catch (err) {
        const raw = (err as { message?: string })?.message ?? '委托提交失败';
        const reason = raw.includes('已拦截') || raw.includes('冷却中') ? raw : '请检查节点连接';
        appendAutoTradeLog({ symbol: key, name: pos.name, direction: dir, price, amount, message: reason, ok: false });
        showOrderMessage('error', `自动委托未提交 ${pos.name}: ${reason}`);
        notify('自动委托提交失败', `${pos.name} ${dir === 'buy' ? '买入' : '卖出'} ${amount} 股，${reason}`);
        return false;
      } finally {
        autoTradeInFlightRef.current.delete(key);
      }
    },
    [appendAutoTradeLog, showOrderMessage, fetchBrokerData, notify]
  );

  // ── 自动交易：信号到价后自动提交（受总开关/单股武装/上限/冷却约束）──
  useEffect(() => {
    if (!isConnected || !autoTradeSettings.master) return;
    let cancelled = false;
    const run = async () => {
      for (const pos of positionsRef.current) {
        if (cancelled) return;
        const key = pos.symbol.slice(-6);
        if (!autoTradeStocks[key]) continue;
        const item = watchSignals[key];
        if (!item) continue;
        await maybeAutoTrade(pos, item);
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, [isConnected, autoTradeSettings, autoTradeStocks, watchSignals, maybeAutoTrade]);

  const quickFillPosition = (pos: BrokerPosition, side: OrderSide) => {
    setOrderSide(side);
    setOrderSymbol(pos.symbol.slice(-6));
    setOrderPrice(pos.current_price.toFixed(2));
    setOrderAmount(side === 'buy' ? '100' : String(pos.available_amount || pos.amount));
  };

  const signalBadgeClass = (action: T0CardSignal['action']) => {
    switch (action) {
      case 'BUY_T':
        return 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200';
      case 'SELL_T':
        return 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200';
      case 'WATCH_SPIKE':
        return 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200';
      case 'BACK_VWAP':
        return 'bg-indigo-100 text-indigo-800 dark:bg-indigo-900 dark:text-indigo-200';
      default:
        return 'bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300';
    }
  };

  const canFillFromSignal = (signal: T0CardSignal) =>
    signal.action === 'BUY_T' || signal.action === 'SELL_T' || signal.action === 'BACK_VWAP';

  const fillFromSignal = (pos: BrokerPosition, item: WatchSignal) => {
    const { signal, quote } = item;
    const side: OrderSide = signal.action === 'SELL_T' ? 'sell' : 'buy';
    setOrderSide(side);
    setOrderSymbol(pos.symbol.slice(-6));
    const price = quote.price ?? quote.prevClose;
    if (price && price > 0) setOrderPrice(price.toFixed(2));
    setOrderAmount(side === 'buy' ? '100' : String(pos.available_amount || pos.amount));
    orderAreaRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    showOrderMessage('success', `已按「${signal.label}」信号填入委托单，提交前请确认`);
  };

  const validateOrder = (): string | null => {
    const symbol = orderSymbol.trim();
    if (!/^\d{6}$/.test(symbol)) {
      return '证券代码需为 6 位数字';
    }
    const price = Number(orderPrice);
    if (!(price > 0)) {
      return '委托价格必须大于 0';
    }
    const amount = Number(orderAmount);
    if (!(Number.isInteger(amount) && amount > 0)) {
      return '委托数量必须为正整数';
    }
    return null;
  };

  const handleSubmitClick = () => {
    const error = validateOrder();
    if (error) {
      showOrderMessage('error', error);
      return;
    }
    setPendingOrder({
      side: orderSide,
      security: orderSymbol.trim(),
      price: Number(orderPrice),
      amount: Number(orderAmount),
    });
  };

  const placePendingOrder = async () => {
    if (!pendingOrder) return;
    setSubmitting(true);
    try {
      const { side, security, price, amount } = pendingOrder;
      const res =
        side === 'buy'
          ? await brokerThsApi.buy({ security, price, amount })
          : await brokerThsApi.sell({ security, price, amount });
      showOrderMessage(
        'success',
        `${side === 'buy' ? '买入' : '卖出'}委托已提交: ${res.message}${res.order_id ? `（委托号 ${res.order_id}）` : ''}`
      );
      notify(side === 'buy' ? '买入委托已提交' : '卖出委托已提交', `${security} ${amount} 股 @ ${price.toFixed(2)}`);
      setPendingOrder(null);
      if (side === 'sell') {
        setOrderAmount('');
      }
      await fetchBrokerData();
    } catch (err) {
      console.error('Order failed', err);
      showOrderMessage('error', '委托提交失败，请检查节点连接后重试');
    } finally {
      setSubmitting(false);
    }
  };

  const confirmCancelOrder = async () => {
    if (!cancelTarget) return;
    setSubmitting(true);
    try {
      const res = await brokerThsApi.cancel(cancelTarget);
      showOrderMessage('success', `撤单请求已提交: ${res.message}`);
      notify('撤单请求已提交', `委托号 ${cancelTarget}`);
      setCancelTarget(null);
      await fetchBrokerData();
    } catch (err) {
      console.error('Cancel failed', err);
      showOrderMessage('error', '撤单失败，请检查节点连接后重试');
    } finally {
      setSubmitting(false);
    }
  };

  const confirmCancelAll = async () => {
    setSubmitting(true);
    try {
      const res = await brokerThsApi.cancelAll();
      showOrderMessage('success', `全部撤单已发起: ${res.message}`);
      setCancelAllOpen(false);
      await fetchBrokerData();
    } catch (err) {
      console.error('Cancel all failed', err);
      showOrderMessage('error', '全部撤单失败，请检查节点连接后重试');
    } finally {
      setSubmitting(false);
    }
  };

  const formatMoney = (val: number) => {
    return new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' }).format(val);
  };

  const formatPercentage = (val: number) => {
    return `${val > 0 ? '+' : ''}${val.toFixed(2)}%`;
  };

  const inputClass =
    'w-full rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-900 px-3 py-2 text-sm text-gray-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-blue-500';

  return (
    <div className="p-6 max-w-7xl mx-auto min-h-screen">
      <div className="flex justify-between items-center mb-8">
        <div>
          <h1 className="text-3xl font-extrabold text-gray-900 dark:text-white tracking-tight">同花顺交易中心 (Node节点版)</h1>
          <p className="mt-2 text-sm text-gray-500 dark:text-gray-400">基于 easytrader 安全对接真实的交易客户端，实现毫秒级盯盘</p>
        </div>
        <div>
          {!isConnected ? (
            <button
              onClick={() => setIsLoginModalOpen(true)}
              className="inline-flex items-center px-5 py-2.5 border border-transparent text-sm font-medium rounded-lg shadow-sm text-white bg-blue-600 hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 transition-all transform hover:scale-105"
            >
              绑定同花顺
            </button>
          ) : (
            <div className="flex items-center space-x-2">
              <span className="flex h-3 w-3 relative">
                <span className={`animate-ping absolute inline-flex h-full w-full rounded-full ${nodeHealthy ? 'bg-green-400' : 'bg-amber-400'} opacity-75`}></span>
                <span className={`relative inline-flex rounded-full h-3 w-3 ${nodeHealthy ? 'bg-green-500' : 'bg-amber-500'}`}></span>
              </span>
              <span className={`text-sm font-medium ${nodeHealthy ? 'text-green-600 dark:text-green-400' : 'text-amber-600 dark:text-amber-400'}`}>
                {nodeHealthy ? '节点在线' : '节点异常'}
              </span>
              {lastSyncAt && (
                <span className="text-xs text-gray-400 dark:text-gray-500">上次同步 {lastSyncAt.toLocaleTimeString('zh-CN')}</span>
              )}
              <button
                type="button"
                onClick={() => setNotifyEnabled((v) => !v)}
                className={`ml-2 p-2 ${notifyEnabled ? 'text-blue-500' : 'text-gray-400 hover:text-blue-500'}`}
                aria-label="浏览器通知"
                title={notifyEnabled ? '浏览器通知已开启' : '浏览器通知已关闭'}
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" /></svg>
              </button>
              <button
                onClick={fetchBrokerData}
                disabled={loading}
                className={`ml-4 p-2 ${loading ? 'text-blue-500 cursor-not-allowed opacity-50' : 'text-gray-500 hover:text-blue-500'}`}
                aria-label="手动刷新"
              >
                <svg className={`w-5 h-5 ${loading ? 'animate-spin' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path></svg>
              </button>
            </div>
          )}
        </div>
      </div>

      {!isConnected && (
        <div className="bg-gradient-to-r from-blue-50 to-indigo-50 dark:from-gray-800 dark:to-gray-800 rounded-2xl p-10 text-center border border-blue-100 dark:border-gray-700 shadow-sm mt-12">
          <svg className="mx-auto h-16 w-16 text-blue-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
          </svg>
          <h3 className="mt-4 text-lg font-medium text-gray-900 dark:text-white">未连接到 Windows 交易节点</h3>
          <p className="mt-2 text-sm text-gray-500 dark:text-gray-400 max-w-md mx-auto">
            为了确保账户安全和稳定性，系统采用分布式节点架构。请确保您的 Windows 机器上已运行同花顺及 Node 脚本，并在后端配置了对应的 Node IP。
          </p>
          <button
            onClick={() => setIsLoginModalOpen(true)}
            className="mt-6 inline-flex items-center px-4 py-2 border border-transparent text-sm font-medium rounded-md shadow-sm text-blue-700 bg-blue-100 hover:bg-blue-200 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 transition-colors"
          >
            发起安全连接
          </button>
        </div>
      )}

      {isConnected && accountInfo && (
        <div className="space-y-8 animate-fade-in-up">
          {/* Account Overview Cards */}
          <div className="grid grid-cols-1 md:grid-cols-4 gap-6">
            {[
              { title: '总资产 (元)', value: accountInfo.total_asset, isMoney: true },
              { title: '可用资金 (元)', value: accountInfo.available_cash, isMoney: true },
              { title: '股票市值 (元)', value: accountInfo.market_value, isMoney: true },
              { title: '总浮动盈亏', value: accountInfo.total_profit, isMoney: true, isProfit: true },
            ].map((stat, idx) => (
              <div key={idx} className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 p-6 relative overflow-hidden group hover:shadow-md transition-shadow">
                <div className="absolute -right-4 -top-4 w-16 h-16 bg-blue-50 dark:bg-gray-700 rounded-full opacity-50 group-hover:scale-150 transition-transform duration-500"></div>
                <dt className="text-sm font-medium text-gray-500 dark:text-gray-400 truncate">{stat.title}</dt>
                <dd className={`mt-2 text-2xl font-bold ${stat.isProfit ? (stat.value > 0 ? 'text-red-500' : 'text-green-500') : 'text-gray-900 dark:text-white'}`}>
                  {stat.isMoney ? formatMoney(stat.value) : stat.value}
                </dd>
              </div>
            ))}
          </div>

          {/* Realtime T+0 Signals */}
          {Object.keys(watchSignals).length > 0 && (
            <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
              <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center">
                <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">实时盯盘信号（T+0）</h3>
                <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-200">10s 自动刷新</span>
              </div>
              <div className="p-6 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {positions.map((pos) => {
                  const item = watchSignals[pos.symbol.slice(-6)];
                  if (!item) return null;
                  const { signal, quote } = item;
                  const autoKey = pos.symbol.slice(-6);
                  const autoOn = !!autoTradeStocks[autoKey];
                  const lastAuto = lastAutoTradeRef.current[autoKey];
                  const cooling =
                    !!lastAuto &&
                    lastAuto.dir === (signal.action === 'SELL_T' ? 'sell' : 'buy') &&
                    Date.now() - lastAuto.ts < autoTradeSettings.cooldownSec * 1000;
                  return (
                    <div key={pos.symbol} className="border border-gray-200 dark:border-gray-700 rounded-xl p-4 flex flex-col">
                      <div className="flex items-start justify-between">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-bold text-gray-900 dark:text-white">{pos.name}</span>
                            <span className="text-xs text-gray-500">{pos.symbol.toUpperCase()}</span>
                            <KLineViewButton
                              code={pos.symbol.slice(-6)}
                              name={pos.name}
                              className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium text-blue-600 hover:bg-blue-50 dark:text-blue-400 dark:hover:bg-gray-700 transition-colors"
                            />
                          </div>
                          <div className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                            现价 <span className="font-semibold text-gray-900 dark:text-white">{quote.price ? quote.price.toFixed(2) : '-'}</span>
                            <span className="ml-2">偏离黄线 {signal.gridsFromVwap.toFixed(1)} 格</span>
                            <span className="ml-2">振幅 {signal.amplitudePct.toFixed(2)}%</span>
                          </div>
                        </div>
                        <div className="flex flex-col items-end">
                          <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${signalBadgeClass(signal.action)}`}>
                            {signal.label}
                          </span>
                          <span className="mt-1 text-xs text-gray-500 dark:text-gray-400">评分 {signal.score}</span>
                        </div>
                      </div>
                      <p className="mt-2 text-xs text-gray-600 dark:text-gray-400 leading-relaxed">{signal.reason}</p>
                      {/* 内嵌迷你分时图：与主 K 线同一条数据链路，60s 缓存刷新 */}
                      <div className="mt-2 rounded-lg border border-gray-100 dark:border-gray-700/60 p-1.5">
                        <IntradayMiniChart stockCode={autoKey} height={64} />
                      </div>
                      <div className="mt-2 space-y-1 text-xs">
                        {signal.entryHint && <div className="text-emerald-600 dark:text-emerald-400">低吸: {signal.entryHint}</div>}
                        {signal.exitHint && <div className="text-red-500 dark:text-red-400">高抛: {signal.exitHint}</div>}
                        {signal.stopHint && <div className="text-gray-500 dark:text-gray-400">止损: {signal.stopHint}</div>}
                      </div>
                      <button
                        type="button"
                        onClick={() => fillFromSignal(pos, item)}
                        disabled={!canFillFromSignal(signal)}
                        className="mt-3 w-full inline-flex justify-center items-center px-3 py-1.5 text-xs font-medium rounded-lg text-white bg-blue-600 hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        填入委托单
                      </button>
                      <div className="mt-2 flex items-center justify-between border-t border-gray-100 dark:border-gray-700 pt-2">
                        <span className="text-xs text-gray-500 dark:text-gray-400">到价自动提交</span>
                        <div className="flex items-center gap-2">
                          {cooling && <span className="text-[10px] text-gray-400">冷却中</span>}
                          <button
                            type="button"
                            disabled={!autoTradeSettings.master}
                            onClick={() => {
                              if (autoOn) {
                                setAutoTradeStocks((prev) => ({ ...prev, [autoKey]: false }));
                              } else {
                                setArmTarget({ key: autoKey, name: pos.name });
                              }
                            }}
                            className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors disabled:opacity-40 ${
                              autoOn
                                ? 'bg-green-500 text-white'
                                : 'bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'
                            }`}
                          >
                            {autoOn ? '自动提交中' : '自动提交'}
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Auto Trade Settings */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
            <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center">
              <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">自动交易设置</h3>
              <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200">
                真实委托 · 高风险
              </span>
            </div>
            <div className="p-6">
              <div className="flex flex-wrap items-end gap-4">
                <div className="flex items-center gap-3">
                  <span className="text-sm font-medium text-gray-700 dark:text-gray-300">总开关</span>
                  <button
                    type="button"
                    aria-pressed={autoTradeSettings.master}
                    onClick={() =>
                      setAutoTradeSettings((prev) => ({ ...prev, master: !prev.master }))
                    }
                    className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
                      autoTradeSettings.master
                        ? 'bg-red-500 text-white'
                        : 'bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'
                    }`}
                  >
                    自动交易总开关
                  </button>
                  {riskStatus && (
                    <span className="text-xs text-gray-400">
                      服务端风控：今日自动委托 {riskStatus.order_count} / {riskStatus.daily_order_limit} 次 · 金额 {riskStatus.total_amount.toFixed(0)} / {riskStatus.daily_amount_limit.toFixed(0)} 元
                    </span>
                  )}
                </div>
                <div>
                  <label htmlFor="ths-auto-max-amount" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                    每单最大金额（元）
                  </label>
                  <input
                    id="ths-auto-max-amount"
                    type="number"
                    min="0"
                    step="100"
                    value={autoTradeSettings.maxOrderAmount}
                    onChange={(e) =>
                      setAutoTradeSettings((prev) => ({ ...prev, maxOrderAmount: Math.max(0, Number(e.target.value) || 0) }))
                    }
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="ths-auto-cooldown" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                    冷却时间（秒）
                  </label>
                  <input
                    id="ths-auto-cooldown"
                    type="number"
                    min="0"
                    step="10"
                    value={autoTradeSettings.cooldownSec}
                    onChange={(e) =>
                      setAutoTradeSettings((prev) => ({ ...prev, cooldownSec: Math.max(0, Number(e.target.value) || 0) }))
                    }
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="ths-auto-daily-limit" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                    每日自动委托上限（次）
                  </label>
                  <input
                    id="ths-auto-daily-limit"
                    type="number"
                    min="1"
                    step="1"
                    value={autoTradeSettings.dailyLimit}
                    onChange={(e) =>
                      setAutoTradeSettings((prev) => ({ ...prev, dailyLimit: Math.max(1, Math.floor(Number(e.target.value) || 1)) }))
                    }
                    className={inputClass}
                  />
                </div>
              </div>
              <p className="mt-3 text-xs text-gray-400 dark:text-gray-500">
                开启总开关后，需在信号卡上单独「自动提交」武装个股；触发低吸/高抛信号时自动按现价提交真实委托。除前端约束外，服务端风控会强校验单笔金额、每日次数/金额上限与同向冷却（429 拦截）。
              </p>

              {autoTradeLog.length > 0 && (
                <div className="mt-5 border-t border-gray-100 dark:border-gray-700 pt-4">
                  <h4 className="text-sm font-semibold text-gray-900 dark:text-white mb-3">自动委托日志</h4>
                  <ul className="space-y-1.5 text-xs">
                    {autoTradeLog.map((log, idx) => (
                      <li key={idx} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-gray-600 dark:text-gray-400">
                        <span className="text-gray-400">{log.time}</span>
                        <span className="font-medium text-gray-900 dark:text-white">{log.name}</span>
                        <span className={log.direction === 'buy' ? 'text-red-500' : 'text-emerald-600'}>
                          {log.direction === 'buy' ? '买入' : '卖出'}
                        </span>
                        <span>{log.amount} 股 @ {log.price.toFixed(2)}</span>
                        <span className={log.ok ? 'text-green-600 dark:text-green-400' : 'text-red-500'}>
                          {log.message}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>

          {/* Trading Operation Area */}
          <div ref={orderAreaRef} className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
            <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700">
              <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">交易操作区</h3>
              <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                通过 Windows 节点向同花顺交易客户端提交<strong>真实委托</strong>，提交前请确认价格与数量
              </p>
            </div>
            <div className="p-6">
              {orderMessage && (
                <div
                  className={`mb-4 px-4 py-3 rounded-lg text-sm ${
                    orderMessage.type === 'success'
                      ? 'bg-green-50 text-green-700 dark:bg-green-900/30 dark:text-green-300'
                      : 'bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300'
                  }`}
                  role="alert"
                >
                  {orderMessage.text}
                </div>
              )}

              <div className="flex space-x-2 mb-5">
                <button
                  type="button"
                  onClick={() => setOrderSide('buy')}
                  className={`px-5 py-2 text-sm font-medium rounded-lg transition-colors ${
                    orderSide === 'buy'
                      ? 'bg-red-500 text-white shadow-sm'
                      : 'bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'
                  }`}
                >
                  买入
                </button>
                <button
                  type="button"
                  onClick={() => setOrderSide('sell')}
                  className={`px-5 py-2 text-sm font-medium rounded-lg transition-colors ${
                    orderSide === 'sell'
                      ? 'bg-emerald-500 text-white shadow-sm'
                      : 'bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'
                  }`}
                >
                  卖出
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-4 gap-4 items-end">
                <div>
                  <label htmlFor="ths-order-symbol" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                    证券代码
                  </label>
                  <input
                    id="ths-order-symbol"
                    type="text"
                    inputMode="numeric"
                    maxLength={6}
                    placeholder="如 600519"
                    value={orderSymbol}
                    onChange={(e) => setOrderSymbol(e.target.value)}
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="ths-order-price" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                    委托价格
                  </label>
                  <input
                    id="ths-order-price"
                    type="number"
                    min="0.001"
                    step="0.001"
                    placeholder="0.00"
                    value={orderPrice}
                    onChange={(e) => setOrderPrice(e.target.value)}
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="ths-order-amount" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                    委托数量（股）
                  </label>
                  <input
                    id="ths-order-amount"
                    type="number"
                    min="1"
                    step="1"
                    placeholder="100"
                    value={orderAmount}
                    onChange={(e) => setOrderAmount(e.target.value)}
                    className={inputClass}
                  />
                </div>
                <div>
                  <button
                    type="button"
                    onClick={handleSubmitClick}
                    disabled={submitting}
                    className={`w-full inline-flex justify-center items-center px-5 py-2 text-sm font-medium rounded-lg shadow-sm text-white focus:outline-none focus:ring-2 focus:ring-offset-2 transition-colors disabled:opacity-50 ${
                      orderSide === 'buy'
                        ? 'bg-red-500 hover:bg-red-600 focus:ring-red-500'
                        : 'bg-emerald-500 hover:bg-emerald-600 focus:ring-emerald-500'
                    }`}
                  >
                    {submitting ? '提交中...' : orderSide === 'buy' ? '提交买入委托' : '提交卖出委托'}
                  </button>
                </div>
              </div>
              <p className="mt-3 text-xs text-gray-400 dark:text-gray-500">
                提示：可从下方持仓行的「买入/卖出」或上方 T+0 信号卡「填入委托单」快速填单；卖出数量默认为可用持仓。
              </p>
            </div>
          </div>

          {/* Today Orders */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
            <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center">
              <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">当日委托</h3>
              <div className="flex space-x-2">
                {orders.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setCancelAllOpen(true)}
                    disabled={submitting}
                    className="inline-flex items-center px-3 py-1.5 text-xs font-medium rounded-lg border border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700 disabled:opacity-50"
                  >
                    全部撤单
                  </button>
                )}
                <button
                  type="button"
                  onClick={fetchBrokerData}
                  className="inline-flex items-center px-3 py-1.5 text-xs font-medium rounded-lg border border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700"
                >
                  刷新委托
                </button>
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-gray-200 dark:divide-gray-700">
                <thead className="bg-gray-50 dark:bg-gray-900">
                  <tr>
                    <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">委托时间</th>
                    <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">代码/名称</th>
                    <th scope="col" className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">方向</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">委托价</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">委托量</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">成交量</th>
                    <th scope="col" className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">状态</th>
                    <th scope="col" className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">操作</th>
                  </tr>
                </thead>
                <tbody className="bg-white dark:bg-gray-800 divide-y divide-gray-200 dark:divide-gray-700">
                  {orders.map((order, idx) => {
                    const isBuy = order.operation.includes('买入');
                    return (
                      <tr key={`${order.entrust_no || order.entrust_time}-${idx}`} className="hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors">
                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500 dark:text-gray-400">{order.entrust_time || '-'}</td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="text-sm font-semibold text-gray-900 dark:text-white">{order.name || '-'}</div>
                          <div className="text-xs text-gray-500">{order.symbol.toUpperCase()}</div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-center">
                          <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${isBuy ? 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200' : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200'}`}>
                            {order.operation || (isBuy ? '买入' : '卖出')}
                          </span>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{order.price.toFixed(2)}</td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{order.amount}</td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm text-gray-500">{order.deal_amount}</td>
                        <td className="px-6 py-4 whitespace-nowrap text-center text-sm text-gray-500 dark:text-gray-400">{order.status || '-'}</td>
                        <td className="px-6 py-4 whitespace-nowrap text-center text-sm font-medium">
                          <button
                            type="button"
                            onClick={() => setCancelTarget(order.entrust_no)}
                            disabled={!order.entrust_no || submitting}
                            className="text-orange-600 hover:text-orange-800 dark:text-orange-400 dark:hover:text-orange-300 disabled:opacity-40 disabled:cursor-not-allowed"
                          >
                            撤单
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {orders.length === 0 && <div className="py-12 text-center text-gray-500">暂无当日委托</div>}
            </div>
          </div>

          {/* Today Trades */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
            <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center">
              <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">当日成交</h3>
              <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300">
                {trades.length} 笔
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-gray-200 dark:divide-gray-700">
                <thead className="bg-gray-50 dark:bg-gray-900">
                  <tr>
                    <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">成交时间</th>
                    <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">代码/名称</th>
                    <th scope="col" className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">方向</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">成交价</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">成交量</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">成交金额</th>
                  </tr>
                </thead>
                <tbody className="bg-white dark:bg-gray-800 divide-y divide-gray-200 dark:divide-gray-700">
                  {trades.map((trade, idx) => {
                    const isBuy = trade.operation.includes('买入');
                    return (
                      <tr key={`${trade.deal_no || trade.deal_time}-${idx}`} className="hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors">
                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500 dark:text-gray-400">{trade.deal_time || '-'}</td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="text-sm font-semibold text-gray-900 dark:text-white">{trade.name || '-'}</div>
                          <div className="text-xs text-gray-500">{trade.symbol.toUpperCase()}</div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-center">
                          <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${isBuy ? 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200' : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200'}`}>
                            {trade.operation || (isBuy ? '买入' : '卖出')}
                          </span>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm font-semibold text-gray-900 dark:text-white">{trade.price.toFixed(2)}</td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{trade.amount}</td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm text-gray-500">{trade.amount_money.toFixed(2)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {trades.length === 0 && <div className="py-12 text-center text-gray-500">暂无当日成交</div>}
            </div>
          </div>

          {/* T+0 Review */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
            <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center">
              <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">做T复盘统计（当日）</h3>
              <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300">
                未计手续费/印花税
              </span>
            </div>
            <div className="p-6">
              <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4">
                <div className="rounded-lg border border-gray-100 dark:border-gray-700 p-4">
                  <dt className="text-xs font-medium text-gray-500 dark:text-gray-400">成交笔数</dt>
                  <dd className="mt-1 text-xl font-bold text-gray-900 dark:text-white">{review.totalTrades}</dd>
                </div>
                <div className="rounded-lg border border-gray-100 dark:border-gray-700 p-4">
                  <dt className="text-xs font-medium text-gray-500 dark:text-gray-400">买入金额</dt>
                  <dd className="mt-1 text-xl font-bold text-gray-900 dark:text-white">{formatMoney(review.buyAmount)}</dd>
                </div>
                <div className="rounded-lg border border-gray-100 dark:border-gray-700 p-4">
                  <dt className="text-xs font-medium text-gray-500 dark:text-gray-400">卖出金额</dt>
                  <dd className="mt-1 text-xl font-bold text-gray-900 dark:text-white">{formatMoney(review.sellAmount)}</dd>
                </div>
                <div className="rounded-lg border border-gray-100 dark:border-gray-700 p-4">
                  <dt className="text-xs font-medium text-gray-500 dark:text-gray-400">T+0 已实现盈亏</dt>
                  <dd className={`mt-1 text-xl font-bold ${review.totalProfit > 0 ? 'text-red-500' : review.totalProfit < 0 ? 'text-green-500' : 'text-gray-900 dark:text-white'}`}>
                    {review.totalProfit > 0 ? '+' : ''}{review.totalProfit.toFixed(2)}
                  </dd>
                </div>
                <div className="rounded-lg border border-gray-100 dark:border-gray-700 p-4">
                  <dt className="text-xs font-medium text-gray-500 dark:text-gray-400">完成轮次</dt>
                  <dd className="mt-1 text-xl font-bold text-gray-900 dark:text-white">{review.totalRoundTrips}</dd>
                </div>
                <div className="rounded-lg border border-gray-100 dark:border-gray-700 p-4">
                  <dt className="text-xs font-medium text-gray-500 dark:text-gray-400">胜率</dt>
                  <dd className="mt-1 text-xl font-bold text-gray-900 dark:text-white">{review.winRate.toFixed(1)}%</dd>
                </div>
              </div>

              {review.stocks.length > 0 && (
                <div className="mt-6 overflow-x-auto">
                  <table className="min-w-full divide-y divide-gray-200 dark:divide-gray-700">
                    <thead className="bg-gray-50 dark:bg-gray-900">
                      <tr>
                        <th scope="col" className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">代码/名称</th>
                        <th scope="col" className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">买入金额</th>
                        <th scope="col" className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">卖出金额</th>
                        <th scope="col" className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">轮次</th>
                        <th scope="col" className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">T+0 盈亏</th>
                        <th scope="col" className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">胜率</th>
                        <th scope="col" className="px-4 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">明细</th>
                      </tr>
                    </thead>
                    <tbody className="bg-white dark:bg-gray-800 divide-y divide-gray-200 dark:divide-gray-700">
                      {review.stocks.map((stock) => {
                        const expanded = !!expandedReview[stock.symbol];
                        const profitColor =
                          stock.t0Profit > 0
                            ? 'text-red-500'
                            : stock.t0Profit < 0
                              ? 'text-green-500'
                              : 'text-gray-900 dark:text-white';
                        return (
                          <React.Fragment key={stock.symbol}>
                            <tr className="hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors">
                              <td className="px-4 py-3 whitespace-nowrap">
                                <div className="text-sm font-semibold text-gray-900 dark:text-white">{stock.name}</div>
                                <div className="text-xs text-gray-500">{stock.symbol.toUpperCase()}</div>
                              </td>
                              <td className="px-4 py-3 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{stock.buyAmount.toFixed(2)}</td>
                              <td className="px-4 py-3 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{stock.sellAmount.toFixed(2)}</td>
                              <td className="px-4 py-3 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{stock.roundTrips.length}</td>
                              <td className={`px-4 py-3 whitespace-nowrap text-right text-sm font-semibold ${profitColor}`}>
                                {stock.t0Profit > 0 ? '+' : ''}{stock.t0Profit.toFixed(2)}
                              </td>
                              <td className="px-4 py-3 whitespace-nowrap text-right text-sm text-gray-900 dark:text-white">{stock.winRate.toFixed(1)}%</td>
                              <td className="px-4 py-3 whitespace-nowrap text-center text-sm font-medium">
                                <div className="flex items-center justify-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => setExpandedReview((prev) => ({ ...prev, [stock.symbol]: !prev[stock.symbol] }))}
                                    className="text-blue-600 hover:text-blue-800 dark:text-blue-400 dark:hover:text-blue-300"
                                  >
                                    {expanded ? '收起' : '查看'}
                                  </button>
                                  <KLineViewButton
                                    code={stock.symbol.slice(-6)}
                                    name={stock.name}
                                    className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium text-blue-600 hover:bg-blue-50 dark:text-blue-400 dark:hover:bg-gray-700 transition-colors"
                                  />
                                </div>
                              </td>
                            </tr>
                            {expanded && stock.roundTrips.length > 0 && (
                              <tr>
                                <td colSpan={7} className="px-6 py-4 bg-gray-50 dark:bg-gray-900">
                                  <div className="space-y-1.5 text-xs text-gray-600 dark:text-gray-400">
                                    {stock.roundTrips.map((trip, idx) => (
                                      <div key={idx} className="flex flex-wrap items-center gap-x-3 gap-y-1">
                                        <span className="text-gray-400">#{idx + 1}</span>
                                        <span>买 {trip.buyTime} @ {trip.buyPrice.toFixed(2)}</span>
                                        <span className="text-gray-300 dark:text-gray-600">→</span>
                                        <span>卖 {trip.sellTime} @ {trip.sellPrice.toFixed(2)}</span>
                                        <span>{trip.shares} 股</span>
                                        <span className={trip.profit > 0 ? 'text-red-500' : 'text-green-500'}>
                                          {trip.profit > 0 ? '+' : ''}{trip.profit.toFixed(2)} 元（{trip.profitRate.toFixed(2)}%）
                                        </span>
                                      </div>
                                    ))}
                                  </div>
                                </td>
                              </tr>
                            )}
                          </React.Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {review.stocks.length === 0 && (
                <div className="mt-4 py-8 text-center text-gray-500">今日暂无成交，做T复盘为空</div>
              )}
            </div>
          </div>

          {/* Positions Table */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
            <div className="px-6 py-5 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center">
              <h3 className="text-lg leading-6 font-semibold text-gray-900 dark:text-white">持仓明细监控</h3>
              <div className="flex space-x-2">
                <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200">
                  A股交易中
                </span>
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-gray-200 dark:divide-gray-700">
                <thead className="bg-gray-50 dark:bg-gray-900">
                  <tr>
                    <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">代码/名称</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">最新价</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">持仓/可用</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">成本价</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">浮动盈亏</th>
                    <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">盈亏比例</th>
                    <th scope="col" className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">操作</th>
                  </tr>
                </thead>
                <tbody className="bg-white dark:bg-gray-800 divide-y divide-gray-200 dark:divide-gray-700">
                  {positions.map((pos) => {
                    const isProfit = pos.floating_profit > 0;
                    const colorClass = isProfit ? 'text-red-500' : 'text-green-500';
                    return (
                      <tr key={pos.symbol} className="hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors">
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="flex flex-col">
                            <span className="text-sm font-semibold text-gray-900 dark:text-white">{pos.name}</span>
                            <span className="text-xs text-gray-500">{pos.symbol.toUpperCase()}</span>
                          </div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm font-bold text-gray-900 dark:text-white">
                          {pos.current_price.toFixed(2)}
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-right">
                          <div className="text-sm text-gray-900 dark:text-white">{pos.amount}</div>
                          <div className="text-xs text-gray-500">可卖: {pos.available_amount}</div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm text-gray-500">
                          {pos.cost_price.toFixed(3)}
                        </td>
                        <td className={`px-6 py-4 whitespace-nowrap text-right text-sm font-semibold ${colorClass}`}>
                          {pos.floating_profit > 0 ? '+' : ''}{pos.floating_profit.toFixed(2)}
                        </td>
                        <td className={`px-6 py-4 whitespace-nowrap text-right text-sm font-bold ${colorClass}`}>
                          <div className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${isProfit ? 'bg-red-100 text-red-800' : 'bg-green-100 text-green-800'}`}>
                            {formatPercentage(pos.floating_profit_rate)}
                          </div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-center text-sm font-medium space-x-2">
                          <button
                            type="button"
                            onClick={() => quickFillPosition(pos, 'buy')}
                            className="text-red-600 hover:text-red-800 dark:text-red-400 dark:hover:text-red-300"
                          >
                            买入
                          </button>
                          <button
                            type="button"
                            onClick={() => quickFillPosition(pos, 'sell')}
                            className="text-emerald-600 hover:text-emerald-800 dark:text-emerald-400 dark:hover:text-emerald-300"
                          >
                            卖出
                          </button>
                          <button className="text-blue-600 hover:text-blue-900 dark:text-blue-400 dark:hover:text-blue-300">设预警</button>
                          <button className="text-indigo-600 hover:text-indigo-900 dark:text-indigo-400 dark:hover:text-indigo-300">智能诊断</button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {positions.length === 0 && (
                <div className="py-12 text-center text-gray-500">暂无持仓数据</div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 委托确认弹窗（真实委托） */}
      <ConfirmDialog
        isOpen={pendingOrder !== null}
        title={pendingOrder?.side === 'buy' ? '确认买入委托' : '确认卖出委托'}
        message={
          pendingOrder
            ? `将向同花顺交易客户端提交${pendingOrder.side === 'buy' ? '买入' : '卖出'}委托：\n证券 ${pendingOrder.security}\n价格 ${pendingOrder.price.toFixed(2)} 元 × 数量 ${pendingOrder.amount} 股\n\n这是一笔真实委托，确认无误后再提交。`
            : ''
        }
        confirmText="确认提交"
        cancelText="再检查一下"
        isDanger={pendingOrder?.side === 'sell'}
        onConfirm={placePendingOrder}
        onCancel={() => setPendingOrder(null)}
      />

      {/* 单笔撤单确认 */}
      <ConfirmDialog
        isOpen={cancelTarget !== null}
        title="确认撤单"
        message={`确定撤销委托号 ${cancelTarget ?? ''} 的当日委托吗？`}
        confirmText="确认撤单"
        cancelText="取消"
        isDanger
        onConfirm={confirmCancelOrder}
        onCancel={() => setCancelTarget(null)}
      />

      {/* 全部撤单确认 */}
      <ConfirmDialog
        isOpen={cancelAllOpen}
        title="确认全部撤单"
        message={`确定撤销全部 ${orders.length} 笔当日委托吗？`}
        confirmText="确认全部撤单"
        cancelText="取消"
        isDanger
        onConfirm={confirmCancelAll}
        onCancel={() => setCancelAllOpen(false)}
      />

      {/* 自动交易武装确认 */}
      <ConfirmDialog
        isOpen={armTarget !== null}
        title="自动交易风险确认"
        message={
          armTarget
            ? `开启 ${armTarget.name} 的「到价自动提交」后，当 T+0 信号出现低吸/高抛时，系统将自动向同花顺提交真实委托（按现价、受每单金额上限与冷却约束）。请再次确认已核对设置。`
            : ''
        }
        confirmText="我已了解风险，开启"
        cancelText="取消"
        isDanger
        onConfirm={() => {
          if (armTarget) {
            setAutoTradeStocks((prev) => ({ ...prev, [armTarget.key]: true }));
          }
          setArmTarget(null);
        }}
        onCancel={() => setArmTarget(null)}
      />

      <ThsLoginModal
        isOpen={isLoginModalOpen}
        onClose={() => setIsLoginModalOpen(false)}
        onSuccess={handleLoginSuccess}
      />
    </div>
  );
};
