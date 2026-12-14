import React from 'react';
import useSWR from 'swr';
import { Loader2 } from 'lucide-react';
import {
  marketForceMapApi,
  type MarketForceIndustry,
  type MarketForceStockMetrics,
} from '../../api/marketForceMap';
import { uiText } from '../../i18n/translate';
import { Tooltip } from '../common';

interface MarketForceContextHeaderProps {
  stockCode?: string | null;
  stockName?: string | null;
  currentPrice?: number | null;
  changePct?: number | null;
}

const num = (value: unknown): number | null => {
  if (value == null || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

const fmtYi = (value: unknown): string => {
  const parsed = num(value);
  return parsed == null ? '--' : `${parsed > 0 ? '+' : ''}${parsed.toFixed(2)} 亿`;
};

const fmtPct = (value: unknown): string => {
  const parsed = num(value);
  return parsed == null ? '--' : `${parsed > 0 ? '+' : ''}${parsed.toFixed(2)}%`;
};

const sourceLabel = (direct: boolean): string => (direct ? '个股' : '行业代理');

const toneClass = (value: unknown): string => {
  const parsed = num(value);
  if (parsed == null) return 'text-muted-text';
  return parsed > 0 ? 'text-danger' : parsed < 0 ? 'text-success' : 'text-foreground';
};

const MiniPriceSparkline: React.FC<{
  currentPrice: number;
  changePct: number | null;
  color: string;
}> = ({ currentPrice, changePct, color }) => {
  const isUp = (changePct ?? 0) >= 0;
  const range = Math.abs(changePct ?? 0) * 0.4 + 0.5;
  const pts = isUp
    ? [currentPrice - range * 1.2, currentPrice - range * 0.4, currentPrice - range * 0.8, currentPrice, currentPrice + range * 0.3]
    : [currentPrice + range * 1.2, currentPrice + range * 0.4, currentPrice + range * 0.8, currentPrice, currentPrice - range * 0.3];
  const width = 64;
  const height = 24;
  const pad = 1;
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const span = max - min || 1;
  const points = pts
    .map((value, index) => {
      const x = pad + (index / (pts.length - 1)) * (width - pad * 2);
      const y = height - pad - ((value - min) / span) * (height - pad * 2);
      return `${x},${y}`;
    })
    .join(' ');

  return (
    <svg
      data-testid="market-force-sparkline"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      aria-hidden="true"
      className="h-9 w-24 shrink-0 overflow-visible sm:h-10 sm:w-32"
    >
      <defs>
        <linearGradient id={`market-force-spark-${isUp ? 'up' : 'down'}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.2" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon
        points={`${pad},${height - pad} ${points} ${width - pad},${height - pad}`}
        fill={`url(#market-force-spark-${isUp ? 'up' : 'down'})`}
      />
      <polyline
        points={points}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
};

const findIndustry = (
  industries: MarketForceIndustry[],
  code: string,
  industryCode?: string,
): MarketForceIndustry | null => {
  for (const level1 of industries) {
    const level2s = level1.children ?? [];
    if (industryCode && (level1.code === industryCode || level2s.some((item) => item.code === industryCode))) {
      return level1;
    }
    if (level2s.some((item) => (item.members ?? []).includes(code))) return level1;
  }
  return null;
};

const MarketForceContextDetails: React.FC<{
  stockCode: string;
  stockName?: string | null;
  currentPrice?: number | null;
  changePct?: number | null;
}> = ({ stockCode, stockName, currentPrice, changePct }) => {
  const { data: snapshotResponse, error, isLoading } = useSWR(
    // 快照本身是全市场共享的，与个股无关；把 stockCode 放进 key 会让每次切换
    // 个股都重新拉一遍同一份快照（线上实测 5-8s），个股明细改由下面的独立 key 补齐。
    ['market-force-context', 'slim'],
    async () => {
      // 只要行业层：整包里 stocks 占 ~89%，直接拉全量会把页面拖死
      return marketForceMapApi.get(undefined, { slimStocks: true });
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  // 个股明细单独一路：切换个股只重取这一只（573B），快照命中会话缓存
  const { data: stockDetail } = useSWR(
    stockCode ? ['market-force-stock', stockCode] : null,
    async () => (await marketForceMapApi.getStocks([stockCode]))[stockCode],
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  // 估值单独一路：势力图快照只覆盖重点股，普通个股的 PE(TTM) 需要按代码现查
  const { data: valuation } = useSWR(
    stockCode ? ['market-force-valuation', stockCode] : null,
    () => marketForceMapApi.getValuation(stockCode),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  const snapshot = snapshotResponse?.success ? snapshotResponse.data : undefined;
  const stock: MarketForceStockMetrics | undefined = stockDetail;
  const industry = snapshot
    ? findIndustry(snapshot.industries ?? [], stockCode, stock?.industryCode)
    : null;
  const industryMetrics = industry?.metrics;

  const stockOrIndustry = (direct: unknown, fallback: unknown) => {
    const directValue = num(direct);
    return {
      value: directValue ?? num(fallback),
      direct: directValue != null,
    };
  };
  const main = stockOrIndustry(stock?.mainNetInflowYi, industryMetrics?.mainNetInflowYi);
  const hot = stockOrIndustry(stock?.hotMoneyNetBuyYi, industryMetrics?.hotMoneyNetBuyYi);
  const institution = stockOrIndustry(stock?.institutionNetBuyYi, industryMetrics?.institutionNetBuyYi);
  const holding = stockOrIndustry(
    stock?.institutionHoldingRatioPct,
    industryMetrics?.institutionHoldingRatioPct,
  );
  const executive = stockOrIndustry(
    stock?.executiveNetAmountYi,
    industryMetrics?.executiveNetAmountYi,
  );
  const margin = stockOrIndustry(stock?.marginBalanceYi, industryMetrics?.marginBalanceYi);
  const block = stockOrIndustry(stock?.blockTradeAmountYi, industryMetrics?.blockTradeAmountYi);
  const holdingCoverage = stock?.institutionCoverage ?? industryMetrics?.institutionCoverage;
  const industryChange = num(industryMetrics?.changePct);
  const stockChange = num(stock?.changePct);
  const displayPrice = num(currentPrice) ?? num(stock?.actualClose);
  const displayChange = num(changePct) ?? stockChange;
  const displayPriceColor = displayChange == null || displayChange === 0
    ? 'var(--foreground)'
    : displayChange > 0
      ? 'var(--home-price-up)'
      : 'var(--home-price-down)';
  const relativeStrength =
    stockChange != null && industryChange != null
      ? Number((stockChange - industryChange).toFixed(2))
      : null;
  const peTtm = num(valuation?.peTtm);
  // 亏损判定以后端 isLoss 为准（仅由 TTM 为负触发），静态/动态 PE 为负不参与该判定
  const peTtmIsLoss = valuation?.isLoss ?? (peTtm != null && peTtm < 0);
  const peTtmLabel = peTtmIsLoss ? '亏损' : peTtm != null && peTtm !== 0 ? peTtm.toFixed(2) : '--';
  const peTtmTooltip = [
    '市盈率(TTM)',
    valuation?.source ? `数据源：${valuation.source}` : null,
    valuation?.asOf ? `更新：${valuation.asOf}` : null,
    '静态市盈率为负不代表 TTM 亏损',
  ].filter(Boolean).join('；');

  // tone 只对「方向性指标」（净流入 / 净买 / 变动金额）套用涨红跌绿；
  // 持仓占比、融资余额这类非方向性数值保持中性，避免「2.60% 持仓占比」被误读成上涨。
  const rows: Array<{
    key: string;
    label: string;
    value: string;
    detail: string;
    raw: number | null;
    tone?: 'direction' | 'neutral';
  }> = snapshot ? [
    { key: 'main', label: '主力资金', value: fmtYi(main.value), detail: `${sourceLabel(main.direct)} · ${main.value == null ? '未覆盖' : '净流入'}`, raw: main.value },
    {
      key: 'hot',
      label: '游资热钱',
      value: fmtYi(hot.value),
      detail: `${sourceLabel(hot.direct)} · ${stock?.hotMoneyOnList ? '龙虎上榜' : '未上榜'}`,
      raw: hot.value,
    },
    { key: 'institution', label: '机构席位', value: fmtYi(institution.value), detail: `${sourceLabel(institution.direct)} · 席位合计`, raw: institution.value },
    {
      key: 'holding',
      label: '公募/私募',
      value: holding.value == null ? '--' : `${holding.value.toFixed(2)}%`,
      detail: `${sourceLabel(holding.direct)} · 覆盖 ${holdingCoverage ?? '--'}`,
      raw: holding.value,
      tone: 'neutral',
    },
    { key: 'foreign', label: '外资/北向', value: '--', detail: '个股北向明细待接入', raw: null },
    {
      key: 'executive',
      label: '高管/股东',
      value: fmtYi(executive.value),
      detail: `${sourceLabel(executive.direct)} · ${stock?.executiveEventCount ?? 0} 条变动`,
      raw: executive.value,
    },
    {
      key: 'margin',
      label: '融资盘',
      value: margin.value == null ? '--' : `${margin.value.toFixed(2)} 亿`,
      detail: `净买 ${fmtYi(stock?.marginNetBuyYi)} · ${sourceLabel(margin.direct)}`,
      raw: margin.value,
      tone: 'neutral',
    },
    {
      key: 'block',
      label: '大宗交易',
      value: fmtYi(block.value),
      detail: `${sourceLabel(block.direct)} · ${
        stock?.blockTradePremiumPct == null ? '无折溢率' : `折溢 ${fmtPct(stock.blockTradePremiumPct)}`
      }`,
      raw: block.value,
    },
  ] : [];

  return (
    <section
      data-testid="market-force-context-panel"
      className="w-full overflow-hidden rounded-lg border border-border/45 bg-background/30"
    >
      <div
        data-testid="market-force-panel-heading"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-border/35 px-2.5 py-2"
      >
        <span className="text-xs font-bold text-foreground">{uiText('auto.components.867')}</span>
        <span className="text-base font-extrabold text-foreground sm:text-lg">{stockName || stock?.name || stockCode}</span>
        <span data-testid="market-force-stock-code" className="font-mono text-xs font-semibold text-muted-text">
          {stockCode}
        </span>
        <span data-testid="market-force-quote" className="flex items-center gap-2.5 sm:ml-5">
          {displayPrice != null ? (
            <span
              data-testid="market-force-current-price"
              className="font-mono text-3xl font-extrabold leading-none sm:text-4xl"
              style={{ color: displayPriceColor }}
            >
              {displayPrice.toFixed(2)}
            </span>
          ) : null}
          <span
            data-testid="market-force-current-change"
            className="font-mono text-lg font-extrabold leading-none sm:text-xl"
            style={{ color: displayPriceColor }}
          >
            {fmtPct(displayChange)}
          </span>
          {displayPrice != null ? (
            <MiniPriceSparkline
              currentPrice={displayPrice}
              changePct={displayChange}
              color={displayPriceColor}
            />
          ) : null}
          {valuation ? (
            <Tooltip content={peTtmTooltip} side="top">
              <span
                data-testid="market-force-pe-ttm"
                className="flex flex-col justify-center leading-none"
              >
                <span className="text-microToken text-muted-text">{uiText('auto.components.2659')}</span>
                <span className="mt-0.5 font-mono text-xs font-bold tabular-nums text-foreground">
                  {peTtmLabel}
                </span>
              </span>
            </Tooltip>
          ) : null}
        </span>
      </div>
      {isLoading && !snapshot ? (
        <>
          <div className="grid grid-cols-2 divide-x divide-y divide-border/30 sm:grid-cols-4 xl:grid-cols-8">
            {Array.from({ length: 8 }).map((_, index) => (
              <div key={index} className="min-w-0 animate-pulse bg-background/20 px-2 py-2">
                <div className="h-2 w-12 rounded bg-hover/70" />
                <div className="mt-1.5 h-3 w-16 rounded bg-hover/60" />
              </div>
            ))}
          </div>
          <div className="flex items-center gap-1.5 border-t border-border/35 px-2.5 py-1 text-microToken text-muted-text">
            <Loader2 className="h-3 w-3 animate-spin" />
            {uiText('auto.components.868')}
          </div>
        </>
      ) : error || !snapshot ? (
        <div className="border-t border-border/35 px-2.5 py-2 text-caption text-muted-text">
          {uiText('auto.components.869')}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 divide-x divide-y divide-border/30 sm:grid-cols-4 xl:grid-cols-8">
            {rows.map((row) => (
              <div key={row.key} className="min-w-0 bg-background/20 px-2 py-1.5">
                <div className="flex items-center justify-between gap-1.5">
                  <span className="truncate text-microToken text-muted-text">{row.label}</span>
                  <span
                    className={`font-mono text-labelToken font-bold tabular-nums ${
                      row.tone === 'neutral' ? 'text-foreground' : toneClass(row.raw)
                    }`}
                  >{row.value}</span>
                </div>
                <div className="mt-0.5 truncate text-microToken text-muted-text">{row.detail}</div>
              </div>
            ))}
          </div>
          <div
            data-testid="market-force-context-meta"
            className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-border/35 px-2.5 py-1 text-microToken leading-4"
          >
            <span className="shrink-0 font-semibold text-foreground">{uiText('auto.components.870')}</span>
            <span className="shrink-0">{relativeStrength != null && relativeStrength < 0 ? uiText('auto.components.871') : uiText('auto.components.872')}</span>
            {industry ? (
              <span className="shrink-0 text-muted-text">
                {uiText('auto.components.738')} {industry.name} · <span className={toneClass(industryChange)}>{fmtPct(industryChange)}</span>
              </span>
            ) : null}
            <span className="shrink-0 text-muted-text">
              {uiText('auto.components.873')} <span className={`font-mono ${toneClass(relativeStrength)}`}>{fmtPct(relativeStrength)}</span>
            </span>
            <span className="min-w-0 text-muted-text/80">
              {uiText('auto.components.874')}
            </span>
          </div>
        </>
      )}
    </section>
  );
};

export const MarketForceContextHeader: React.FC<MarketForceContextHeaderProps> = ({
  stockCode,
  stockName,
  currentPrice,
  changePct,
}) => {
  if (!stockCode) return null;
  return (
    <MarketForceContextDetails
      stockCode={stockCode}
      stockName={stockName}
      currentPrice={currentPrice}
      changePct={changePct}
    />
  );
};
