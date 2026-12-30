import React, { useMemo, useState } from 'react';
import { formatDateTimeIntl } from '../../utils/format';
import { motion } from 'motion/react';
import {
  Activity,
  BarChart3,
  Globe2,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import type {
  MarketReviewIndexItem,
  MarketReviewReport,
  MarketReviewSectorRotation,
  PreMarketIndexGroup,
  PreMarketSectorGroup,
} from '../../api/preMarket';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

// ---------------------------------------------------------------------------
// 类型定义
// ---------------------------------------------------------------------------
interface MarketReviewDashboardProps {
  indexReview?: MarketReviewReport['index_review'];
  indexGroups?: PreMarketIndexGroup[];
  sectorGroups?: PreMarketSectorGroup[];
  sentiment?: MarketReviewReport['market_assessment']['sentiment'];
  sentimentScore?: number;
  collectedAt?: string;
}

type PeriodKey = 'day' | 'week' | 'month';
const PERIOD_LABELS: Record<PeriodKey, string> = { day: '日线', week: '周线', month: '月线' };

const pctColor = (v: number) => v > 0 ? 'text-red-500' : v < 0 ? 'text-green-500' : 'text-muted-text';
const pctBg = (v: number) => v > 0 ? 'bg-red-500/10 border-red-500/25 text-red-500' : v < 0 ? 'bg-green-500/10 border-green-500/25 text-green-500' : 'bg-muted/30 border-border/30 text-muted-text';
const signed = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`;

function heatColor(pct: number): string {
  const c = Math.max(-5, Math.min(5, pct));
  if (c > 0) return `rgba(239,68,68,${Math.round((c / 5) * 80) / 100})`;
  if (c < 0) return `rgba(34,197,94,${Math.round((-c / 5) * 80) / 100})`;
  return 'rgba(100,116,139,0.08)';
}

// SVG 迷你折线图
const MiniSparkline: React.FC<{ scores: number[]; color: string }> = ({ scores, color }) => {
  const id = React.useId();
  if (scores.length < 2) return null;
  const w = 88, h = 26, pad = 2;
  const min = Math.min(...scores), max = Math.max(...scores), range = max - min || 1;
  const pts = scores.map((v, i) => {
    const x = pad + (i / (scores.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - min) / range) * (h - pad * 2);
    return `${x},${y}`;
  });
  const lastPt = pts[pts.length - 1].split(',');
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" style={{ overflow: 'visible' }}>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.20" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={`${pad},${h - pad} ${pts.join(' ')} ${w - pad},${h - pad}`} fill={`url(#${id})`} />
      <polyline points={pts.join(' ')} fill="none" stroke={color} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx={Number(lastPt[0])} cy={Number(lastPt[1])} r="2.5" fill={color} />
    </svg>
  );
};

// SVG 弧形情绪仪表盘
function arcPath(cx: number, cy: number, r: number, sa: number, ea: number): string {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const x1 = cx + r * Math.cos(toRad(sa)), y1 = cy + r * Math.sin(toRad(sa));
  const x2 = cx + r * Math.cos(toRad(ea)), y2 = cy + r * Math.sin(toRad(ea));
  return `M ${x1} ${y1} A ${r} ${r} 0 ${ea - sa > 180 ? 1 : 0} 1 ${x2} ${y2}`;
}

const SentimentGauge: React.FC<{ score?: number }> = ({ score }) => {
  const s = score ?? 50;
  const theme = s >= 60
    ? { arc: palette('red-09'), glow: 'rgba(239,68,68,0.25)', label: '乐观', sub: '偏多行情' }
    : s <= 40
    ? { arc: palette('green-10'), glow: 'rgba(34,197,94,0.25)', label: '悲观', sub: '偏空防守' }
    : { arc: palette('violet-06'), glow: 'rgba(167,139,250,0.25)', label: '中性', sub: '震荡观望' };
  const cx = 56, cy = 56, r = 40;
  // 量表几何：画布 112×72、圆心 (56,56)、半径 40。弧从 210°（左下）起，
  // 沿角度递增方向经顶部画到 330°（右下），共 120°；0 分落起点、100 分落终点。
  //
  // 别再写回 `sa - (s / 100) * 240`：那是按 240° 量表算的，而这里只画 120° 弧，
  // 于是 score=47 会得到 97.2°（指向正下方）——指针 ny = 56 + 34·sin(97.2°) = 89.7，
  // 超出 72 的画布高度（进度弧端点 y = 95.7 也被裁掉），表现就是「指针不在圈中」。
  const START_ANGLE = 210;
  const SWEEP_ANGLE = 120;
  const fa = START_ANGLE + (s / 100) * SWEEP_ANGLE;
  const nr = (fa * Math.PI) / 180;
  // 指针落在半径 r 的环线上（不是环内侧），端点上看起来就是进度弧末端的圆点
  const nx = cx + r * Math.cos(nr), ny = cy + r * Math.sin(nr);
  return (
    <div className="flex flex-col items-center">
      <svg width={112} height={72} viewBox="0 0 112 72" aria-hidden="true">
        <path d={arcPath(cx, cy, r, START_ANGLE, START_ANGLE + SWEEP_ANGLE)} fill="none" stroke="rgba(100,116,139,0.15)" strokeWidth="7" strokeLinecap="round" />
        {score !== undefined && <path d={arcPath(cx, cy, r, START_ANGLE, fa)} fill="none" stroke={theme.arc} strokeWidth="7" strokeLinecap="round" style={{ filter: `drop-shadow(0 0 4px ${theme.glow})` }} />}
        {score !== undefined && <circle data-testid="sentiment-gauge-marker" cx={nx} cy={ny} r="4" fill={theme.arc} />}
        <text x={cx} y={cy + 6} textAnchor="middle" fontSize="16" fontWeight="700" fill={score !== undefined ? theme.arc : palette('blue-33')}>{score !== undefined ? s : '—'}</text>
      </svg>
      <div className="text-center -mt-1">
        <span className="text-xs font-bold" style={{ color: score !== undefined ? theme.arc : palette('blue-33') }}>{theme.label}</span>
        <p className="text-caption text-muted-text">{theme.sub}</p>
      </div>
    </div>
  );
};

// 全球市场联动卡片行
const GlobalMarketRow: React.FC<{ indexGroups?: PreMarketIndexGroup[] }> = ({ indexGroups }) => {
  if (!indexGroups?.length) return <div className="text-xs text-muted-text/60 italic text-center py-3 rounded-xl border border-dashed border-border/40">{uiText('auto.components.1005')}</div>;
  const flagMap: Record<string, string> = { us: '🇺🇸', a50_fx: '🇨🇳', kr: '🇰🇷', hk: '🇭🇰', jp: '🇯🇵', eu: '🇪🇺' };
  // 列宽自适应：按容器宽度自动决定能放几列（每列至少 9rem），卡片再等分剩余宽度。
  // 之前写死 lg:grid-cols-6，而实际只有 5 个市场 → 空出一列、每列被压窄。
  return (
    <div
      data-testid="global-market-row"
      className="grid grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] gap-1.5"
    >
      {indexGroups.map((g) => (
        <div key={g.region} className="rounded-xl border border-border/40 bg-surface/50 p-2 flex flex-col gap-1 transition-all hover:border-border/70 hover:bg-surface/80">
          <div className="flex items-center justify-between gap-1">
            <span className="text-xs">{flagMap[g.region] ?? '🌐'}</span>
            <span className={`text-xs font-mono font-bold shrink-0 ${pctColor(g.avg_change_pct)}`}>{signed(g.avg_change_pct)}</span>
          </div>
          <span className="text-labelToken font-semibold text-foreground leading-tight truncate min-w-0">{g.label}</span>
          <div className="flex flex-col gap-0.5">
            {g.indices.slice(0, 2).map((item) => (
              <div key={item.code} className="flex items-center justify-between text-caption">
                {/* 行内 flex 的 truncate 必须再配 min-w-0：flex 子项默认 min-width:auto 不会收缩，
                    否则「纳斯达克综合指数」这类长名会撑破窄卡，把右侧涨跌幅挤成两行、各行右端错位。 */}
                <span className="text-muted-text truncate min-w-0 mr-1">{item.name}</span>
                <span className={`font-mono shrink-0 ${pctColor(item.change_pct)}`}>{signed(item.change_pct)}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
};

// MACD 状态映射
const MACD_STATUS_LABEL: Record<string, string> = {
  golden_cross_zero: '零轴上金叉', golden_cross: '金叉', bullish: '多头',
  crossing_up: '上穿零轴', crossing_down: '下穿零轴', bearish: '空头', death_cross: '死叉', neutral: '中性',
};

// A股三大指数卡片
const IndexCard: React.FC<{ idx: MarketReviewIndexItem; period: PeriodKey }> = ({ idx, period }) => {
  const sparkScores = useMemo(() => {
    const buildFromChanges = (changes: number[]) => {
      if (!changes.length) return [];
      let base = 100;
      const pts: number[] = [base];
      changes.forEach((c) => { base = base * (1 + c / 100); pts.push(base); });
      return pts;
    };
    if (period === 'week') return buildFromChanges(idx.week_changes ?? []);
    if (period === 'month') return buildFromChanges(idx.month_changes ?? []);
    const changes = idx.kline?.recent_changes ?? [];
    if (!changes.length) return [idx.close];
    let base = idx.close;
    const prePts: number[] = [];
    [...changes].reverse().forEach((c) => { base = base / (1 + c / 100); prePts.unshift(base); });
    return [...prePts, idx.close];
  }, [idx, period]);

  const isPeriodDataMissing = (period === 'week' && !idx.week_changes?.length) || (period === 'month' && !idx.month_changes?.length);
  const arcColor = idx.change_pct > 0 ? palette('red-09') : idx.change_pct < 0 ? palette('green-10') : palette('blue-39');
  const macdKey = idx.macd_status ?? '';
  const macdLabel = MACD_STATUS_LABEL[macdKey] ?? macdKey;
  const macdClass = ['golden_cross_zero', 'golden_cross', 'bullish'].includes(macdKey)
    ? 'bg-red-500/10 text-red-500 border-red-500/25'
    : ['bearish', 'death_cross'].includes(macdKey)
    ? 'bg-green-500/10 text-green-500 border-green-500/25'
    : 'bg-muted/30 text-muted-text border-border/30';
  const scoreColor = idx.signal_score >= 60 ? 'bg-red-500/70' : idx.signal_score <= 40 ? 'bg-green-500/70' : 'bg-amber-500/70';
  const scoreTextColor = idx.signal_score >= 60 ? 'text-red-500' : idx.signal_score <= 40 ? 'text-green-500' : 'text-amber-500';

  return (
    <div className="rounded-xl border border-border/40 bg-surface/50 p-2.5 flex flex-col gap-2 transition-all hover:border-border/70 hover:shadow-md">
      <div className="flex items-center justify-between gap-1">
        {/* 同上：行内 truncate 需配 min-w-0，否则长指数名会把右侧涨跌幅挤出卡片右边缘 */}
        <span className="text-xs font-bold text-foreground truncate min-w-0">{idx.name}</span>
        <span className={`text-xs font-mono font-bold shrink-0 ${pctColor(idx.change_pct)}`}>{signed(idx.change_pct)}</span>
      </div>
      <div className="flex items-center justify-between">
        <span className="text-sm font-mono font-bold text-foreground">{idx.close.toFixed(2)}</span>
        <span className="inline-flex px-1.5 py-0.5 rounded border text-caption font-bold bg-violet-500/10 text-violet-500 border-violet-500/30 whitespace-nowrap">{idx.trend_label}</span>
      </div>
      {isPeriodDataMissing
        ? <div className="text-caption text-muted-text/50 text-center py-1">{PERIOD_LABELS[period]}{uiText('auto.components.1006')}</div>
        : sparkScores.length >= 2 ? <div className="flex justify-center"><MiniSparkline scores={sparkScores} color={arcColor} /></div> : null}
      {period === 'day' && idx.kline ? (
        <div className="text-caption text-muted-text">
          {uiText('auto.components.1007')}{idx.kline.up_days}{uiText('auto.components.806')} {idx.kline.down_days}{uiText('auto.components.807')}
        </div>
      ) : null}
      <div>
        <div className="flex items-center justify-between text-caption text-muted-text mb-0.5">
          <span>{uiText('auto.components.1008')}</span>
          <span className={`font-bold ${scoreTextColor}`}>{idx.signal_score}</span>
        </div>
        <div className="h-1 rounded-full bg-muted/30 overflow-hidden">
          <div className={`h-full rounded-full transition-all ${scoreColor}`} style={{ width: `${Math.max(2, Math.min(100, idx.signal_score))}%` }} />
        </div>
      </div>
      <div className="flex flex-wrap gap-1">
        {macdLabel && (
          <span className={`inline-flex px-1.5 py-0.5 rounded border text-caption font-bold ${macdClass}`}>
            MACD <span>{macdLabel}</span>
          </span>
        )}
        {idx.rsi_6 !== undefined && <span className="inline-flex px-1.5 py-0.5 rounded border text-caption bg-muted/30 text-muted-text border-border/30">RSI6 {idx.rsi_6.toFixed(1)}</span>}
      </div>
      <div className="text-caption font-mono text-muted-text">
        MA5 {idx.ma5?.toFixed(1) ?? '—'} · MA10 {idx.ma10?.toFixed(1) ?? '—'} · MA20 {idx.ma20?.toFixed(1) ?? '—'}
      </div>
      <div className="flex gap-1.5 text-caption">
        <span className="text-green-500">{uiText('auto.components.631')} {(idx.support_levels ?? []).slice(0, 2).join('/') || '—'}</span>
        <span className="text-red-500">{uiText('auto.components.632')} {(idx.resistance_levels ?? []).slice(0, 2).join('/') || '—'}</span>
      </div>
      {period !== 'day' && !isPeriodDataMissing && (
        <div className="flex flex-wrap gap-1">
          {(period === 'week' ? idx.week_changes ?? [] : idx.month_changes ?? []).map((c, i) => (
            <span key={i} className={`text-microToken px-1 py-px rounded font-mono border ${pctBg(c)}`}>{signed(c)}</span>
          ))}
        </div>
      )}
    </div>
  );
};

// 板块热力表
const SectorHeatTable: React.FC<{
  sectorGroups?: PreMarketSectorGroup[];
  sectorRotation?: Record<string, MarketReviewSectorRotation>;
}> = ({ sectorGroups, sectorRotation }) => {
  const [tab, setTab] = useState<'industry' | 'concept'>('industry');
  const items = useMemo(() => {
    if (sectorGroups) {
      const g = sectorGroups.find((sg) => sg.key === tab);
      if (g) return [...g.top, ...g.bottom].sort((a, b) => b.change_pct - a.change_pct);
    }
    if (sectorRotation?.[tab]) {
      const rot = sectorRotation[tab];
      return [...rot.top, ...rot.bottom].sort((a, b) => b.change_pct - a.change_pct);
    }
    return [];
  }, [sectorGroups, sectorRotation, tab]);

  return (
    <div>
      <div className="flex items-center gap-2 mb-2">
        {(['industry', 'concept'] as const).map((key) => (
          <button key={key} type="button" onClick={() => setTab(key)}
            className={`px-3 py-0.5 rounded-full text-labelToken font-medium border transition-all ${tab === key ? 'bg-primary text-primary-foreground border-primary' : 'bg-surface/50 text-muted-text border-border/40 hover:border-border/70'}`}>
            {key === 'industry' ? uiText('auto.components.1009') : uiText('auto.components.1010')}
          </button>
        ))}
      </div>
      {sectorRotation?.[tab]?.top?.[0] || sectorRotation?.[tab]?.bottom?.[0] ? (
        <div className="mb-2 text-caption text-muted-text">
          {uiText('auto.components.1011')}{sectorRotation?.[tab]?.top?.[0]?.name || '—'} {uiText('auto.components.1012')}{sectorRotation?.[tab]?.bottom?.[0]?.name || '—'}
        </div>
      ) : null}
      {items.length === 0
        ? <div className="text-xs text-muted-text/60 italic text-center py-3 rounded-xl border border-dashed border-border/40">{uiText('auto.components.1013')}</div>
        : (
          <div className="grid grid-cols-3 sm:grid-cols-4 lg:grid-cols-6 gap-1.5">
            {items.slice(0, 18).map((board) => (
              <div key={board.name} className="rounded-lg border border-border/30 p-1.5 text-center transition-all hover:border-border/60" style={{ backgroundColor: heatColor(board.change_pct) }}>
                <div className="text-labelToken font-semibold text-foreground truncate leading-tight">{board.name}</div>
                <div className={`text-labelToken font-mono font-bold mt-0.5 ${pctColor(board.change_pct)}`}>{signed(board.change_pct)}</div>
              </div>
            ))}
          </div>
        )}
    </div>
  );
};

// 盘面核心指标行
const SentimentMetricsRow: React.FC<{
  sentiment?: MarketReviewReport['market_assessment']['sentiment'];
}> = ({ sentiment }) => {
  const stats = sentiment?.market_stats;
  if (!stats) return null;
  const metrics: { label: string; value: string; color: string }[] = [
    { label: '成交额', value: stats.total_amount ? `${(stats.total_amount as number).toFixed(0)} 亿` : '—', color: 'text-foreground' },
    { label: '上涨', value: stats.up_count ? `${stats.up_count}` : '—', color: 'text-red-500' },
    { label: '下跌', value: stats.down_count ? `${stats.down_count}` : '—', color: 'text-green-500' },
    { label: '涨停', value: stats.limit_up_count ? `${stats.limit_up_count}` : '—', color: 'text-red-500' },
    { label: '跌停', value: stats.limit_down_count ? `${stats.limit_down_count}` : '—', color: 'text-green-500' },
  ];
  const margin = sentiment?.margin as Record<string, number | string> | undefined;
  if (margin?.margin_balance) {
    const bal = Number(margin.margin_balance);
    if (!isNaN(bal)) metrics.push({ label: '融资融券', value: `${(bal / 1e8).toFixed(0)} 亿`, color: 'text-foreground' });
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {metrics.map((m) => (
        <div key={m.label} className="flex flex-col items-center rounded-lg border border-border/40 bg-surface/40 px-2 py-1 min-w-[48px]">
          <span className="text-microToken text-muted-text">{m.label}</span>
          <span className={`text-xs font-mono font-bold ${m.color}`}>{m.value}</span>
        </div>
      ))}
    </div>
  );
};

// 主组件
export const MarketReviewDashboard: React.FC<MarketReviewDashboardProps> = ({
  indexReview, indexGroups, sectorGroups, sentiment, sentimentScore, collectedAt,
}) => {
  const [period, setPeriod] = useState<PeriodKey>('day');
  const indices = indexReview?.indices ?? [];
  const sectorRotation = indexReview?.sector_rotation;

  return (
    <motion.div initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3, ease: 'easeOut' }} className="flex flex-col gap-3">
      {/* 大盘研判摘要框已移除：改由 PreMarketAnalysisPanel 的「大盘研判」行统一渲染一次，
          否则同一段摘要文字会在这张卡里出现两遍。 */}
      {/* 顶部：周期切换器 + 时间戳 */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex gap-1">
          {(Object.entries(PERIOD_LABELS) as [PeriodKey, string][]).map(([key, label]) => (
            <button key={key} type="button" onClick={() => setPeriod(key)}
              className={`px-2.5 py-0.5 rounded-full text-labelToken font-medium border transition-all ${period === key ? 'bg-primary text-primary-foreground border-primary shadow-sm' : 'bg-surface/50 text-muted-text border-border/40 hover:text-foreground hover:border-border/70'}`}>
              {label}
            </button>
          ))}
        </div>
        {collectedAt && (
          <span className="text-caption text-muted-text/70 shrink-0">
            {formatDateTimeIntl(collectedAt, { locale: 'zh-CN', fields: { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }, empty: '' })}
          </span>
        )}
      </div>

      {/* Row1：全球市场联动 */}
      <div>
        <div className="flex items-center gap-1.5 mb-1.5">
          <Globe2 className="w-3.5 h-3.5 text-primary" />
          <span className="text-xs font-bold text-foreground">{uiText('auto.components.1014')}</span>
        </div>
        <GlobalMarketRow indexGroups={indexGroups} />
      </div>

      {/* Row2：市场情绪仪表盘 + 盘面核心指标 */}
      <div className="rounded-xl border border-border/40 bg-surface/40 p-2.5 flex flex-col sm:flex-row items-start sm:items-center gap-3">
        <div className="shrink-0">
          <div className="flex items-center gap-1.5 mb-1">
            <Activity className="w-3.5 h-3.5 text-primary" />
            <span className="text-xs font-bold text-foreground">{uiText('auto.components.1015')}</span>
          </div>
          <SentimentGauge score={sentimentScore} />
        </div>
        <div className="flex-1 min-w-0">
          <div className="text-labelToken text-muted-text/80 mb-2 leading-relaxed">{sentiment?.text ?? uiText('auto.components.1016')}</div>
          <SentimentMetricsRow sentiment={sentiment} />
        </div>
      </div>

      {/* Row3：A股三大指数卡片 */}
      {indices.length > 0 ? (
        <div>
          <div className="flex items-center gap-1.5 mb-1.5">
            <BarChart3 className="w-3.5 h-3.5 text-primary" />
            <span className="text-xs font-bold text-foreground">{uiText('auto.components.1017')} {PERIOD_LABELS[period]}{uiText('auto.components.1018')}</span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {indices.map((idx) => <IndexCard key={idx.code} idx={idx} period={period} />)}
          </div>
        </div>
      ) : (
        <div className="text-xs text-muted-text/60 italic text-center py-3 rounded-xl border border-dashed border-border/40">{uiText('auto.components.1019')}</div>
      )}

      {/* Row4：板块热力表 */}
      <div>
        <div className="flex items-center gap-1.5 mb-1.5">
          <TrendingUp className="w-3.5 h-3.5 text-primary" />
          <span className="text-xs font-bold text-foreground">{uiText('auto.components.1020')}</span>
          <TrendingDown className="w-3.5 h-3.5 text-muted-text" />
        </div>
        <SectorHeatTable sectorGroups={sectorGroups} sectorRotation={sectorRotation} />
      </div>
    </motion.div>
  );
};

export default MarketReviewDashboard;
