import React from 'react';
import useSWR from 'swr';
import {
  Activity,
  BarChart3,
  Building2,
  Coins,
  Gauge,
  Newspaper,
  ShieldCheck,
  Target,
  TrendingUp,
} from 'lucide-react';
import { marketQuantApi } from '../../api/marketQuant';
import type {
  ForecastSummary,
  ReportDetails as ReportDetailsType,
  ReportStrategy,
  ReportSummary as ReportSummaryType,
} from '../../types/analysis';
import {
  buildStockOutlook,
  type OutlookDimension,
  type OutlookImpact,
  type StockOutlook,
} from '../../utils/stockOutlook';
import { Tooltip } from '../common';
import { industryHeatmapApi } from '../../api/industryHeatmap';
import { jiayiScoreApi } from '../../api/jiayiScore';
import { newsLinkApi } from '../../api/newsLink';

interface StockOutlookPanelProps {
  stockCode?: string;
  summary: ReportSummaryType;
  strategy?: ReportStrategy;
  details?: ReportDetailsType;
  kronosForecast?: ForecastSummary;
  currentPrice?: number;
  changePct?: number;
  /** 交易所/东财行业名：用于把行业热力图的当日涨跌对到该股所属行业（与个股栏分类同源） */
  industryName?: string;
}

const IMPACT_CLASS: Record<OutlookImpact, string> = {
  positive: 'text-danger',
  neutral: 'text-warning',
  negative: 'text-success',
};

const IMPACT_BG: Record<OutlookImpact, string> = {
  positive: 'bg-danger',
  neutral: 'bg-warning',
  negative: 'bg-success',
};

const DIMENSION_ICONS: Record<string, React.ReactNode> = {
  technical: <Activity className="h-3.5 w-3.5" />,
  volume: <BarChart3 className="h-3.5 w-3.5" />,
  turnover: <Gauge className="h-3.5 w-3.5" />,
  capital: <Coins className="h-3.5 w-3.5" />,
  news: <Newspaper className="h-3.5 w-3.5" />,
  sector: <Building2 className="h-3.5 w-3.5" />,
  volatility: <Activity className="h-3.5 w-3.5" />,
  liquidity: <BarChart3 className="h-3.5 w-3.5" />,
  performance: <TrendingUp className="h-3.5 w-3.5" />,
  valuation: <ShieldCheck className="h-3.5 w-3.5" />,
};

function formatSigned(value: number, digits = 2): string {
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

const DimensionBar: React.FC<{ item: OutlookDimension }> = ({ item }) => (
  <div className="min-w-0">
    <div className="flex items-center justify-between gap-2">
      <span className="flex min-w-0 items-center gap-1.5 text-caption font-medium text-secondary-text">
        <span className={IMPACT_CLASS[item.impact]}>{DIMENSION_ICONS[item.key]}</span>
        <span className="truncate">{item.label}</span>
        {/* 计权与否必须看得见：面板展示 10 维，但方向分只由计权维（按可用项归一化）决定 */}
        <span
          className={`shrink-0 rounded px-1 py-px text-[10px] font-bold ${
            item.counted
              ? 'bg-primary/10 text-primary'
              : 'bg-border/40 text-muted-text'
          }`}
        >
          {item.counted ? `权重 ${Math.round(item.weight * 100)}%` : '仅展示'}
        </span>
      </span>
      <span className={`font-mono text-caption font-bold ${IMPACT_CLASS[item.impact]}`}>
        {item.score}
      </span>
    </div>
    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-border/35">
      <div
        className={`h-full rounded-full ${IMPACT_BG[item.impact]} ${!item.available ? 'opacity-35' : ''}`}
        style={{ width: `${item.score}%` }}
      />
    </div>
    <div className="mt-1 flex items-center justify-between gap-2 text-[10px] text-muted-text">
      {/* 缺数据只在左侧值槽标注一次（item.value 缺失时本身即为「数据未覆盖」），
          右侧不再重复同一句；面板底部「数据提示」是聚合汇总，两处不再互相复读。 */}
      <span className="truncate">{item.value}</span>
      {item.available ? <span className="shrink-0">{item.summary}</span> : null}
    </div>
  </div>
);

const ProjectionChart: React.FC<{ outlook: StockOutlook }> = ({ outlook }) => {
  const points = outlook.projection.points.filter((point) => point.kind !== 'stop');
  const stop = outlook.projection.points.find((point) => point.kind === 'stop');
  if (points.length < 2 || outlook.projection.max <= outlook.projection.min) {
    return (
      <div className="flex h-[170px] items-center justify-center rounded-xl border border-dashed border-border/50 text-xs text-muted-text">
        暂无足够数据绘制未来路径
      </div>
    );
  }
  const width = 360;
  const height = 160;
  const padding = 28;
  const min = outlook.projection.min;
  const max = outlook.projection.max;
  const xFor = (index: number) => padding + index * ((width - padding * 2) / (points.length - 1));
  const yFor = (price: number) => height - padding - ((price - min) / (max - min)) * (height - padding * 2);
  const polyline = points.map((point, index) => `${xFor(index)},${yFor(point.price)}`).join(' ');
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="h-[170px] w-full" role="img" aria-label="个股未来价格路径">
      <defs>
        <linearGradient id="outlook-area" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="hsl(var(--primary))" stopOpacity="0.22" />
          <stop offset="100%" stopColor="hsl(var(--primary))" stopOpacity="0" />
        </linearGradient>
      </defs>
      {[0, 0.5, 1].map((ratio) => {
        const y = padding + ratio * (height - padding * 2);
        const value = max - ratio * (max - min);
        return (
          <g key={ratio}>
            <line x1={padding} x2={width - padding} y1={y} y2={y} stroke="currentColor" strokeOpacity="0.08" />
            <text x={0} y={y + 3} fill="currentColor" opacity="0.45" fontSize="8">
              {value.toFixed(2)}
            </text>
          </g>
        );
      })}
      {stop ? (
        <>
          <line
            x1={padding}
            x2={width - padding}
            y1={yFor(stop.price)}
            y2={yFor(stop.price)}
            stroke="hsl(var(--color-success))"
            strokeDasharray="4 4"
            strokeOpacity="0.7"
          />
          <text x={width - padding} y={yFor(stop.price) - 4} textAnchor="end" fill="currentColor" opacity="0.6" fontSize="8">
            防守 {stop.price.toFixed(2)}
          </text>
        </>
      ) : null}
      <polygon
        points={`${xFor(0)},${height - padding} ${polyline} ${xFor(points.length - 1)},${height - padding}`}
        fill="url(#outlook-area)"
      />
      <polyline
        points={polyline}
        fill="none"
        stroke="hsl(var(--primary))"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {points.map((point, index) => (
        <g key={`${point.kind}-${point.label}`}>
          <circle
            cx={xFor(index)}
            cy={yFor(point.price)}
            r="4"
            fill={point.kind === 'current' ? 'hsl(var(--foreground))' : 'hsl(var(--primary))'}
          />
          <text
            x={xFor(index)}
            y={yFor(point.price) - 9}
            textAnchor="middle"
            fill="currentColor"
            fontSize="9"
            fontWeight="600"
          >
            {point.price.toFixed(2)}
          </text>
          <text x={xFor(index)} y={height - 6} textAnchor="middle" fill="currentColor" opacity="0.55" fontSize="8">
            {point.label}
          </text>
        </g>
      ))}
    </svg>
  );
};

export const StockOutlookPanel: React.FC<StockOutlookPanelProps> = ({
  stockCode,
  summary,
  strategy,
  details,
  kronosForecast,
  currentPrice,
  changePct,
  industryName,
}) => {
  const { data: marketQuant, isLoading: isMarketQuantLoading } = useSWR(
    stockCode ? ['market-quant-stock-outlook', stockCode] : null,
    () => marketQuantApi.getStock(stockCode!),
    {
      refreshInterval: 15 * 60 * 1000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );
  // ── 打通「未覆盖」的维度：行业（热力图同源）/ 估值（甲乙快照）/ 新闻（个股新闻信号）──
  // 与个股栏分类 chip 用同一个 SWR key，命中同一份热力图缓存，两处读同一种红绿。
  // 带 code 拉一次热力图：顺带回传该股所属行业（后端用同一份 code→industry 词典，纯读）。
  // 这是「行业板块」维度此前"数据未覆盖"的唯一可读来源。
  const { data: heatmap } = useSWR(
    stockCode ? ['outlook-industry-heatmap', stockCode] : null,
    async () => (await industryHeatmapApi.get(3, undefined, stockCode!)).data ?? null,
    { refreshInterval: 5 * 60_000, revalidateOnFocus: false, errorRetryCount: 1 },
  );
  const { data: scoreItem } = useSWR(
    stockCode ? ['outlook-jiayi-score', stockCode] : null,
    async () => {
      const lookup = await jiayiScoreApi.getStocks([stockCode!]);
      return lookup.items?.[stockCode!] ?? null;
    },
    { refreshInterval: 15 * 60 * 1000, revalidateOnFocus: false, shouldRetryOnError: false },
  );
  const { data: newsSignal } = useSWR(
    stockCode ? ['outlook-news-signal', stockCode] : null,
    async () => (await newsLinkApi.getStockSignal(stockCode!)).data ?? null,
    { refreshInterval: 15 * 60 * 1000, revalidateOnFocus: false, shouldRetryOnError: false },
  );
  const industryChanges = React.useMemo(() => {
    const map: Record<string, number> = {};
    for (const item of heatmap?.industries ?? []) {
      if (item?.name && Number.isFinite(Number(item.changePct))) map[item.name] = Number(item.changePct);
    }
    return map;
  }, [heatmap]);
  const outlook = React.useMemo(() => buildStockOutlook({
    summary,
    strategy,
    rawResult: details?.rawResult,
    contextSnapshot: details?.contextSnapshot,
    sectorRankings: details?.sectorRankings,
    kronosForecast,
    marketQuant,
    currentPrice,
    changePct,
    industryName: industryName ?? heatmap?.stockIndustry?.industry ?? undefined,
    industryChanges,
    fundamentals: scoreItem?.fundamentals
      ? {
        pe: scoreItem.fundamentals.peTtm ?? scoreItem.fundamentals.pe ?? undefined,
        pb: scoreItem.fundamentals.pb ?? undefined,
        roe: scoreItem.fundamentals.roe ?? undefined,
      }
      : undefined,
    newsSignal: newsSignal
      ? { impact: newsSignal.news_impact, count: newsSignal.news_count, stance: newsSignal.stance, explanation: newsSignal.explanation }
      : undefined,
  }), [
    changePct,
    currentPrice,
    details,
    kronosForecast,
    marketQuant,
    strategy,
    summary,
    industryName,
    industryChanges,
    scoreItem,
    newsSignal,
  ]);
  const standard = outlook.marketStandard;
  const standardTone = standard.strictOpportunity
    ? 'border-danger/30 bg-danger/5 text-danger'
    : standard.grade.startsWith('B')
      ? 'border-warning/30 bg-warning/5 text-warning'
      : 'border-border/50 bg-background/35 text-secondary-text';
  const lowCoverage = outlook.completeness < 60;

  return (
    <section data-testid="stock-outlook-panel" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Target className="h-4 w-4" />
          </span>
          <div>
            <h3 className="text-sm font-semibold text-foreground">核心结果统计与未来研判</h3>
            <p className="text-[10px] text-muted-text">开盘点位至当日行情的多维聚合 · 概率为模型估计值</p>
          </div>
        </div>
        <div className="flex items-center gap-2 text-[10px]">
          <span className="rounded-full border border-border/50 bg-background/50 px-2 py-0.5 text-muted-text">
            研判覆盖度 <span className="font-mono font-bold text-foreground">{outlook.completeness}%</span>
          </span>
          <span className="text-muted-text">截至 {outlook.asOf.slice(0, 16).replace('T', ' ')}</span>
        </div>
      </div>

      <div className={`rounded-xl border px-3 py-2.5 ${standardTone}`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-caption font-semibold">雷达统一数据标准</span>
            {standard.available ? (
              <>
                <span className="rounded-full border border-current/25 px-2 py-0.5 text-[10px] font-semibold">
                  {standard.grade}
                </span>
                <span className="text-[10px] text-muted-text">
                  雷达行情质量 <span className="font-mono font-semibold text-foreground">{standard.qualityScore ?? '--'}</span>
                </span>
                <span className="text-[10px] text-muted-text">
                  {/* 与报告头的「盘面数据日」区分：此处的数据日 / 预测日来自全市场量化雷达仓库，口径不同，故加「雷达」限定词 */}
                  雷达数据日 {standard.tradeDate || '--'} · 预测日 {standard.targetTradeDate || '--'}
                </span>
              </>
            ) : (
              <span className="text-[10px] text-muted-text">
                {isMarketQuantLoading ? '正在同步个股雷达结论' : '个股未进入最新全市场快照'}
              </span>
            )}
          </div>
          {standard.available ? (
            <span className="text-[10px] font-medium">
              {standard.strictOpportunity
                ? standard.entryCondition || '已通过全部严格条件'
                : standard.hardFilterReasons.length > 0
                  ? `严格门禁未通过：${standard.hardFilterReasons.join('、')}`
                  : '未达到严格机会门槛'}
            </span>
          ) : null}
        </div>
        {standard.available && !standard.strictOpportunity ? (
          <p className="mt-1.5 text-[10px] leading-4 text-muted-text">
            备选观察不会触发严格买入
            {lowCoverage ? ` · 研判字段覆盖 ${outlook.completeness}%，缺失项按中性处理` : ''}
            {standard.qualityScore != null ? ` · 雷达行情质量分 ${standard.qualityScore}` : ''}
          </p>
        ) : null}
      </div>

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(280px,1.1fr)]">
        <div className="rounded-xl border border-border/45 bg-background/25 p-3">
          <div className="flex items-center justify-between">
            <span className="text-caption font-semibold text-secondary-text">短线入场 · 未来 1-2 天</span>
            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold text-primary">
              {outlook.shortTerm.entryStatus}
            </span>
          </div>
          <div className="mt-3 flex items-end gap-2">
            <span className="font-mono text-3xl font-bold leading-none text-foreground">
              {outlook.shortTerm.successProbability.toFixed(0)}
            </span>
            <span className="pb-0.5 text-sm text-muted-text">% 成功率</span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-border/35">
            <div
              className="h-full rounded-full bg-gradient-to-r from-primary/55 to-primary"
              style={{ width: `${outlook.shortTerm.successProbability}%` }}
            />
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 text-[10px]">
            <div className="rounded-lg bg-background/45 p-2">
              <div className="text-muted-text">预期收益</div>
              <div className={`mt-0.5 font-mono text-sm font-bold ${outlook.shortTerm.expectedReturnPct >= 0 ? 'text-danger' : 'text-success'}`}>
                {formatSigned(outlook.shortTerm.expectedReturnPct)}
              </div>
            </div>
            <div className="rounded-lg bg-background/45 p-2">
              <div className="text-muted-text">持有周期</div>
              <div className="mt-0.5 text-xs font-semibold text-foreground">{outlook.shortTerm.holdingPeriod}</div>
            </div>
          </div>
          <div className="mt-3 space-y-1.5 text-[10px]">
            <div className="flex justify-between gap-2">
              <span className="text-muted-text">入场区间</span>
              <span className="font-mono text-foreground">
                {outlook.shortTerm.entryLow?.toFixed(2) ?? '--'} ~ {outlook.shortTerm.entryHigh?.toFixed(2) ?? '--'}
              </span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-muted-text">短线目标</span>
              <span className="font-mono font-semibold text-danger">{outlook.shortTerm.targetPrice?.toFixed(2) ?? '--'}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-muted-text">防守位</span>
              <span className="font-mono font-semibold text-success">{outlook.shortTerm.stopLoss?.toFixed(2) ?? '--'}</span>
            </div>
          </div>
          <div className="mt-3 border-t border-border/30 pt-2 text-[10px] leading-snug text-muted-text">
            {outlook.shortTerm.reasons.join(' · ')}
          </div>
        </div>

        <div className="rounded-xl border border-border/45 bg-background/25 p-3">
          <div className="flex items-center justify-between">
            <span className="text-caption font-semibold text-secondary-text">长线趋势 · 20-60 天</span>
            <span className="rounded-full bg-warning/10 px-2 py-0.5 text-[10px] font-semibold text-warning">
              {outlook.longTerm.trend}
            </span>
          </div>
          <div className="mt-3 flex items-end gap-2">
            <span className={`font-mono text-3xl font-bold leading-none ${outlook.longTerm.expectedReturnPct >= 0 ? 'text-danger' : 'text-success'}`}>
              {formatSigned(outlook.longTerm.expectedReturnPct)}
            </span>
            <span className="pb-0.5 text-xs text-muted-text">潜在收益</span>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 text-[10px]">
            <div className="rounded-lg bg-background/45 p-2">
              <div className="text-muted-text">长线目标</div>
              <div className="mt-0.5 font-mono text-sm font-bold text-primary">{outlook.longTerm.targetPrice?.toFixed(2) ?? '--'}</div>
            </div>
            <div className="rounded-lg bg-background/45 p-2">
              <div className="text-muted-text">模型置信</div>
              <div className="mt-0.5 font-mono text-sm font-bold text-foreground">{outlook.longTerm.confidence}%</div>
            </div>
          </div>
          <div className="mt-3 space-y-1.5 text-[10px]">
            <div className="flex justify-between gap-2">
              <span className="text-muted-text">综合评分</span>
              <span className="font-mono text-foreground">{outlook.longTerm.score}/100</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-muted-text">风险等级</span>
              <span className="font-semibold text-warning">{outlook.longTerm.riskLevel}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-muted-text">评估周期</span>
              <span className="text-foreground">{outlook.longTerm.horizon}</span>
            </div>
          </div>
          <div className="mt-3 border-t border-border/30 pt-2 text-[10px] leading-snug text-muted-text">
            {outlook.longTerm.reasons.join(' · ')}
          </div>
        </div>

        <div className="rounded-xl border border-border/45 bg-background/25 p-3">
          <div className="flex items-center justify-between">
            <span className="text-caption font-semibold text-secondary-text">未来路径</span>
            <span className="text-[10px] text-muted-text">现价 → 短线 → 长线</span>
          </div>
          <ProjectionChart outlook={outlook} />
          {outlook.dataWarnings.length > 0 ? (
            <Tooltip content={outlook.dataWarnings.join('；')} className="w-full">
              <div className="line-clamp-2 text-left text-[10px] leading-snug text-muted-text">
                数据提示：{outlook.dataWarnings.join('、')}
              </div>
            </Tooltip>
          ) : (
            <div className="text-[10px] text-success">关键维度数据覆盖完整</div>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-border/40 bg-background/20 p-3">
        <div className="mb-3 flex items-center gap-2">
          <BarChart3 className="h-4 w-4 text-primary" />
          <span className="text-xs font-semibold text-foreground">多维市场数据整合</span>
          {/* 口径写清楚：方向分 = 计权维度按"有数据的那些"归一化；波动/成交额/估值只作风险与质量标签 */}
          <span className="text-[10px] text-muted-text">
            方向分仅由计权维度按「已有数据的那些」归一化得出（缺口降权，不用 50 分替它们投票）
          </span>
          <span className="ml-auto shrink-0 rounded-full border border-border/50 bg-background/50 px-2 py-0.5 text-[10px] text-muted-text">
            方向维已用 {outlook.usableDimensionCount}/{outlook.countedDimensionCount} · 覆盖 {outlook.directionCoverage}%
          </span>
        </div>
        <div className="grid gap-x-5 gap-y-3 md:grid-cols-2 xl:grid-cols-3">
          {outlook.dimensions.map((item) => (
            <DimensionBar key={item.key} item={item} />
          ))}
        </div>
      </div>
    </section>
  );
};
