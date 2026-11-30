import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, BrainCircuit, RefreshCw, ShieldCheck, Target, X } from 'lucide-react';
import './SpiderCrawlSummary.css';
import { uiText } from '../../i18n/translate';
import apiClient from '../../api';

interface OrbitAnalysis {
  stock: {
    code: string;
    name: string;
    quote: {
      price: number | null;
      prevClose: number | null;
      high: number | null;
      low: number | null;
    };
  };
  periods: Record<string, {
    indicators: {
      atr: number | null;
      rsi: { value: number | null };
      macd: { status: string; hist: number | null };
    };
    bars: Array<{ close: number; high: number; low: number }>;
  }>;
  reasoning: {
    summary: string;
    trendText: string;
    flowText: string;
    nearestSupport: { price: number } | null;
    nearestResistance: { price: number } | null;
  };
  score: { value: number; label: string };
  quality: { score: number };
}

interface StageForecast {
  key: string;
  label: string;
  window: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

function clamp(value: number, low: number, high: number): number {
  return Math.min(high, Math.max(low, value));
}

function buildStageForecast(data: OrbitAnalysis): StageForecast[] {
  const quote = data.stock.quote;
  const daily = data.periods['1d'];
  const price = quote.price ?? daily?.bars.at(-1)?.close ?? 0;
  if (!price) return [];
  const previousClose = quote.prevClose ?? daily?.bars.at(-2)?.close ?? price;
  const atr = Math.max(price * 0.006, daily?.indicators.atr ?? price * 0.015);
  const support = data.reasoning.nearestSupport?.price ?? price - atr * 2.2;
  const resistance = data.reasoning.nearestResistance?.price ?? price + atr * 2.2;
  const rsi = daily?.indicators.rsi.value ?? 50;
  const macd = daily?.indicators.macd;
  const macdBias = macd?.status === 'golden_cross'
    ? 0.9
    : macd?.status === 'bullish'
      ? 0.55
      : macd?.status === 'dead_cross'
        ? -0.9
        : macd?.status === 'bearish'
          ? -0.55
          : 0;
  const trendBias = clamp((price / previousClose - 1) * 8 + (rsi - 50) / 90 + macdBias, -1.2, 1.2);
  const safe = (open: number, close: number, spread: number) => {
    const stageOpen = clamp(open, support, resistance);
    const stageClose = clamp(close, support, resistance);
    return {
      open: stageOpen,
      high: clamp(Math.max(stageOpen, stageClose) + atr * spread, support, Math.max(resistance, stageOpen, stageClose)),
      low: clamp(Math.min(stageOpen, stageClose) - atr * spread, Math.min(support, stageOpen, stageClose), resistance),
      close: stageClose,
    };
  };
  const auctionOpen = clamp(previousClose + atr * trendBias * 0.16, support, resistance);
  const morning = safe(auctionOpen, auctionOpen + atr * trendBias * 0.32, 0.24);
  const afternoonAnchor = (morning.close + price) / 2;
  const afternoon = safe(afternoonAnchor, price + atr * trendBias * 0.2, 0.3);
  const closeEstimate = clamp(price + atr * trendBias * 0.24, support, resistance);
  const closing = safe(afternoon.close, closeEstimate, 0.18);
  const auction = safe(auctionOpen, auctionOpen, 0.12);
  return [
    { key: 'auction', label: '集合竞价', window: '09:15-09:25', ...auction },
    { key: 'morning', label: '早盘路径', window: '09:30-11:30', ...morning },
    { key: 'afternoon', label: '午后路径', window: '13:00-14:30', ...afternoon },
    { key: 'close', label: '尾盘收敛', window: '14:30-15:00', ...closing },
  ];
}

const money = (value: number) => value.toFixed(2);
const summaryCache = new Map<string, OrbitAnalysis>();

export const clearSpiderSummaryCache = () => summaryCache.clear();

export interface SpiderCrawlSummaryProps {
  stockCode?: string;
  className?: string;
  onClose?: () => void;
}

export const SpiderCrawlSummary: React.FC<SpiderCrawlSummaryProps> = ({
  stockCode,
  className,
  onClose,
}) => {
  const cached = stockCode ? summaryCache.get(stockCode) ?? null : null;
  const [data, setData] = useState<OrbitAnalysis | null>(cached);
  const [loading, setLoading] = useState(Boolean(stockCode && !cached));
  const [error, setError] = useState<string | null>(null);
  const requestSequenceRef = useRef(0);

  const load = useCallback(async () => {
    const code = stockCode;
    if (!code) {
      setLoading(false);
      return;
    }
    const sequence = requestSequenceRef.current + 1;
    requestSequenceRef.current = sequence;
    setLoading(true);
    setError(null);
    try {
      // `/orbit/api/` 为历史遗留网关前缀（其余 api 模块不使用），
      // 路径保持不变以兼容网关路由，传输层统一走 apiClient
      // （带 X-Device-Machine-Code 头、超时与网络重试框架）。
      const body = await apiClient.get<{ data: OrbitAnalysis }>(
        `/orbit/api/analysis/${encodeURIComponent(code)}`,
        { headers: { Accept: 'application/json' } },
      );
      if (requestSequenceRef.current !== sequence) return;
      summaryCache.set(code, body.data.data);
      setData(body.data.data);
    } catch (reason) {
      if (requestSequenceRef.current !== sequence) return;
      setError(reason instanceof Error ? reason.message : '全页分析数据暂不可用');
    } finally {
      if (requestSequenceRef.current === sequence) setLoading(false);
    }
  }, [stockCode]);

  useEffect(() => {
    // The initial request updates state only after its asynchronous response.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
    return () => {
      requestSequenceRef.current += 1;
    };
  }, [load, stockCode]);

  const stages = useMemo(() => data ? buildStageForecast(data) : [], [data]);
  const plan = useMemo(() => {
    if (!data) return [];
    const support = data.reasoning.nearestSupport?.price;
    const resistance = data.reasoning.nearestResistance?.price;
    return [
      `聚焦采集：补齐 ${stockCode} 的七周期 OHLCV、逐笔主动买卖、公告与动态页证据。`,
      `交叉验证：${support ? `支撑 ${support.toFixed(2)}` : '下方支撑待确认'} / ${resistance ? `压力 ${resistance.toFixed(2)}` : '上方压力待确认'}，与实时价和成交量同步校验。`,
      `趋势推演：${data.reasoning.trendText}；${data.reasoning.flowText}。`,
      '风控执行：若价格跌破核心支撑或动态页出现负向事件，降低预测置信度并优先控制仓位。',
    ];
  }, [data, stockCode]);

  return (
    <section
      className={['spider-crawl-summary', className].filter(Boolean).join(' ')}
      data-testid="spider-crawl-summary"
    >
      <header className="spider-summary-head">
        <div>
          <span>FULL-PAGE RESULT</span>
          <h3>{uiText('auto.components.1994')}</h3>
        </div>
        <div className="spider-summary-actions">
          <button type="button" onClick={() => void load()} disabled={loading} aria-label={uiText('auto.components.1995')}>
            <RefreshCw className={loading ? 'animate-spin' : ''} />
          </button>
          {onClose ? (
            <button type="button" onClick={onClose} aria-label={uiText('auto.components.1996')}>
              <X />
            </button>
          ) : null}
        </div>
      </header>

      {loading && !data ? (
        <div className="spider-summary-state"><Activity className="animate-pulse" /> {uiText('auto.components.1997')}</div>
      ) : error && !data ? (
        <div className="spider-summary-state is-error">{error}</div>
      ) : data ? (
        <>
          <div className="spider-summary-score">
            <BrainCircuit />
            <div>
              <strong>{data.stock.name} · {data.score.label}</strong>
              <p>{data.reasoning.summary}</p>
            </div>
            <span>{Math.round(data.score.value)}</span>
          </div>

          <div className="spider-summary-title">
            <span><Target /> {uiText('auto.components.1998')}</span>
            <small>{uiText('auto.components.1946')} {Math.round(data.quality.score)}%</small>
          </div>
          <div className="spider-stage-grid">
            {stages.map((stage) => (
              <article key={stage.key} className="spider-stage-price">
                <div>
                  <strong>{stage.label}</strong>
                  <small>{stage.window}</small>
                </div>
                <dl>
                  <div><dt>O</dt><dd>{money(stage.open)}</dd></div>
                  <div><dt>H</dt><dd>{money(stage.high)}</dd></div>
                  <div><dt>L</dt><dd>{money(stage.low)}</dd></div>
                  <div><dt>C</dt><dd>{money(stage.close)}</dd></div>
                </dl>
              </article>
            ))}
          </div>

          <div className="spider-summary-title">
            <span><ShieldCheck /> {uiText('auto.components.1999')}</span>
          </div>
          <ol className="spider-plan-list">
            {plan.map((item) => <li key={item}>{item}</li>)}
          </ol>
          <p className="spider-summary-caveat">
            {uiText('auto.components.2000')}
          </p>
        </>
      ) : (
        <div className="spider-summary-state">{uiText('auto.components.2001')}</div>
      )}
    </section>
  );
};

