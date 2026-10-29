import React, { useMemo, useState } from 'react';
import { Activity, ChevronDown, ChevronUp } from 'lucide-react';

import type { NextDayForecast } from '../../api/weather';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

interface NextDayMarketForecastProps {
  forecast: NextDayForecast | null;
  loading?: boolean;
}

const DIRECTION_TEXT: Record<string, string> = {
  up: '偏多',
  sideways: '横盘',
  down: '偏空',
  unknown: '待定',
};

const UP_COLOR = '#ef4444';
const FLAT_COLOR = '#94a3b8';
const DOWN_COLOR = '#22c55e';

// 概率一律保留 1 位小数：四舍五入到整数会把 4.25% / 38.76% / 56.99% 压成 4% / 39% / 57%，
// 三个数之间 19 个点的差距被抹平成不可比的粗粒度，方向判断容易失真。
function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '--';
  return `${(value * 100).toFixed(digits)}%`;
}

function num(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '--';
  return value.toFixed(digits);
}

/** 三段概率条：涨(红) / 平(灰) / 跌(绿) */
const ProbabilityBar: React.FC<{
  up: number | null;
  flat: number | null;
  down: number | null;
}> = ({ up, flat, down }) => {
  const segments = [
    { key: 'up', value: up ?? 0, color: UP_COLOR },
    { key: 'flat', value: flat ?? 0, color: FLAT_COLOR },
    { key: 'down', value: down ?? 0, color: DOWN_COLOR },
  ];
  const total = segments.reduce((acc, item) => acc + item.value, 0);
  const available = up !== null || flat !== null || down !== null;
  return (
    <span
      className="flex h-1.5 w-[84px] sm:w-[110px] rounded-full overflow-hidden bg-border/40"
      role="img"
      aria-label={
        available
          ? `上涨 ${pct(up)} / 横盘 ${pct(flat)} / 下跌 ${pct(down)}`
          : uiText('auto.components.2530')
      }
    >
      {available &&
        total > 0 &&
        segments.map((item) => (
          <span
            key={item.key}
            className="h-full"
            style={{ width: `${(item.value / total) * 100}%`, backgroundColor: item.color }}
          />
        ))}
    </span>
  );
};

function chipClass(tone: 'bullish' | 'bearish' | 'neutral'): string {
  if (tone === 'bullish') return 'bg-red-500/10 text-red-500 border-red-500/25';
  if (tone === 'bearish') return 'bg-green-500/10 text-green-500 border-green-500/25';
  return 'bg-surface/40 text-muted-text border-border/30';
}

/** 指标分组之间的竖向分隔线，替代此前把所有胶囊堆在同一行 */
const Divider: React.FC = () => (
  <span aria-hidden="true" className="hidden h-3 w-px bg-border/30 sm:block" />
);

export const NextDayMarketForecast: React.FC<NextDayMarketForecastProps> = ({
  forecast,
  loading = false,
}) => {
  // 依据区默认收起：预测结论（方向/概率/区间）先给到，需要时再展开看权重与证据
  const [expanded, setExpanded] = useState(false);

  const evidenceLines = useMemo(() => {
    if (!forecast) return [];
    return forecast.dimensions
      .filter((item) => item.status !== 'missing')
      .map((item) => ({
        key: item.key,
        label: item.label,
        score: item.score,
        weight: item.weight ?? 0,
        contribution: item.contribution ?? 0,
        status: item.status,
        text: item.evidence[0] ?? '',
        source: item.source,
        asOf: item.as_of,
      }))
      // 按「对综合分的贡献」绝对值排序：原先按后端维度声明顺序平铺，看不出谁在主导方向
      .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
  }, [forecast]);

  if (!forecast) {
    return (
      <div className="mt-2 flex items-center gap-2 text-[10px] text-muted-text/70" data-testid="next-day-forecast">
        <Activity className="w-3 h-3" />
        <span>{uiText('auto.components.1040')}</span>
      </div>
    );
  }

  const { direction, volatility, volume, capital_flow: capital, sentiment, data_support: support } = forecast;
  const degraded = forecast.status === 'insufficient_data';
  const points = volatility.points ?? null;
  const directionTone =
    direction.label === 'up' ? 'bullish' : direction.label === 'down' ? 'bearish' : 'neutral';
  const volumeTone =
    volume.regime === '放量' && (volume.expected_change_pct ?? 0) > 0
      ? 'bullish'
      : volume.regime === '放量'
        ? 'bearish'
        : 'neutral';

  return (
    <div
      className="rounded-lg border border-border/25 bg-surface/10 px-2.5 py-1.5"
      data-testid="next-day-forecast"
      data-status={forecast.status}
    >
      {/* ── 标题行：日期 / 方向 / 综合分 / 数据支撑 / 展开 ── */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="flex items-center gap-1 text-[10px] font-semibold text-muted-text">
          <Activity className="w-3 h-3 text-primary" />
          <span>{`次日预报 ${forecast.target_trade_date ?? ''}`.trim()}</span>
        </span>

        {degraded ? (
          <span className="px-1.5 py-[2px] rounded-md border border-amber-500/25 bg-amber-500/10 text-amber-400 text-[10px] font-medium">
            {`数据不足：缺少 ${support.missing_dimensions.slice(0, 3).join('、') || uiText('auto.components.1041')}`}
          </span>
        ) : (
          <>
            <Tooltip content={`综合分 ${num(direction.composite_score, 2)}｜置信度 ${direction.confidence}`}>
              <span className={`px-1.5 py-[2px] rounded-md border text-[10px] font-semibold ${chipClass(directionTone)}`}>
                {`方向 ${DIRECTION_TEXT[direction.label] ?? direction.label_cn}`}
              </span>
            </Tooltip>
            {/* 综合分直接显示：原先只写在 hover 的 title 里，不展开就看不到；格式与依据区分项分值一致 */}
            <span className="text-[10px] font-mono text-muted-text" data-testid="composite-score">
              {direction.composite_score === null || direction.composite_score === undefined
                ? uiText('auto.components.1042')
                : `综合分 ${direction.composite_score > 0 ? '+' : ''}${direction.composite_score.toFixed(2)}`}
            </span>
          </>
        )}

        {/* ml-auto 必须留在 Tooltip 的触发壳上（它才是 flex 子项），否则右侧对齐会失效 */}
        <span className="ml-auto flex items-center gap-1">
          <Tooltip content={support.notes.join('；') || undefined}>
            <span className="text-[10px] font-mono text-muted-text">
              {`${support.available_dimensions}/${support.total_dimensions}`}
            </span>
          </Tooltip>
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            aria-label={expanded ? uiText('auto.components.2531') : uiText('auto.components.2532')}
            aria-expanded={expanded}
            className="p-0.5 rounded hover:bg-surface/50 text-muted-text transition-colors"
          >
            {expanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
          </button>
        </span>
      </div>

      {/* ── 结论行：概率 / 区间 / 量能·资金·情绪 分组排列 ── */}
      {!degraded && (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-border/15 pt-1.5 text-[10px]">
          <span className="flex items-center gap-1.5">
            <span className="text-muted-text/60">{uiText('auto.components.556')}</span>
            <ProbabilityBar
              up={direction.probabilities.up}
              flat={direction.probabilities.flat}
              down={direction.probabilities.down}
            />
            <span className="font-mono text-muted-text">
              {`${pct(direction.probabilities.up)} / ${pct(direction.probabilities.flat)} / ${pct(direction.probabilities.down)}`}
            </span>
          </span>

          <Divider />

          {points && (
            <span className="flex items-center gap-1">
              <span className="text-muted-text/60">{uiText('auto.components.452')}</span>
              <span className="font-mono text-foreground">
                {`${num(points.pred_low)} ~ ${num(points.pred_high)}`}
              </span>
            </span>
          )}

          <Divider />

          <span className="flex flex-wrap items-center gap-1.5">
            <Tooltip content={volume.evidence.join('；')}>
              <span className={`px-1.5 py-[2px] rounded-md border text-[10px] font-medium ${chipClass(volumeTone)}`}>
                {`量能 ${volume.regime ?? '--'} ${
                  volume.expected_change_pct === null || volume.expected_change_pct === undefined
                    ? ''
                    : `${volume.expected_change_pct > 0 ? '+' : ''}${num(volume.expected_change_pct, 1)}%`
                }`.trim()}
              </span>
            </Tooltip>
            <Tooltip content={capital.evidence.join('；')}>
              <span className="px-1.5 py-[2px] rounded-md border border-border/30 bg-surface/40 text-[10px] text-foreground">
                {`资金 ${capital.label}`}
              </span>
            </Tooltip>
            <Tooltip content={sentiment.evidence.join('；')}>
              <span className="px-1.5 py-[2px] rounded-md border border-border/30 bg-surface/40 text-[10px] text-foreground">
                {`情绪 ${sentiment.label.replace(/^情绪/, '')}`}
              </span>
            </Tooltip>
          </span>
        </div>
      )}

      {loading && <span className="mt-1 block text-[10px] text-muted-text/60">{uiText('auto.components.1043')}</span>}

      {expanded && (
        <div
          className="mt-1.5 flex flex-col gap-1 rounded-md border border-border/15 bg-surface/20 px-2 py-1.5 text-[10px] text-muted-text"
          data-testid="next-day-forecast-evidence"
        >
          {forecast.explain.summary && <span className="text-foreground">{forecast.explain.summary}</span>}
          {/* 每行：分值 / 维度 / 权重×贡献 / 证据（悬停看来源与数据时间）；按贡献绝对值从大到小 */}
          {evidenceLines.map((line) => (
            <Tooltip key={line.key} content={`${line.source}${line.asOf ? ` · ${line.asOf}` : ''}`} className="flex">
              <span className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                <span className={`w-9 shrink-0 text-right font-mono font-semibold ${(line.score ?? 0) > 0 ? 'text-red-500' : (line.score ?? 0) < 0 ? 'text-green-500' : ''}`}>
                  {line.score === null ? '--' : `${line.score > 0 ? '+' : ''}${line.score.toFixed(2)}`}
                </span>
                <span className="w-[4.5rem] shrink-0 text-muted-text/70">
                  {line.label}
                  {line.status === 'partial' && (
                    <Tooltip content={uiText('auto.components.1044')}>
                      <span className="text-amber-400/70">{uiText('auto.components.1045')}</span>
                    </Tooltip>
                  )}
                </span>
                <Tooltip content={uiText('auto.components.1046')}>
                  <span className="shrink-0 font-mono text-muted-text/45">
                    {`${line.weight.toFixed(2)}×${line.contribution >= 0 ? '+' : ''}${line.contribution.toFixed(3)}`}
                  </span>
                </Tooltip>
                <span className="min-w-0 flex-1">{line.text}</span>
              </span>
            </Tooltip>
          ))}
          {forecast.explain.risks.map((risk) => (
            <span key={risk} className="text-amber-400/80">{risk}</span>
          ))}
          <span className="text-muted-text/50">{forecast.target_note}</span>
        </div>
      )}
    </div>
  );
};
