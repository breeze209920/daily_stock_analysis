/**
 * 持仓行内的实时 OHLC 四价预测条（2026-12-12 迭代）
 *
 * 把「预测四价」以最直观的方式塞进持仓行：
 * 1) 开/高/低/收四个数字，收盘按涨跌着色（A股涨红跌绿）；
 * 2) 直接给出「预测收盘相对我成本的盈亏」——这是持仓者最关心的结论；
 * 3) 一条价格标尺：以预测区间 [low, high] + 成本/现价 + 止损/止盈（有才画）为坐标，
 *    把各关键价位同轴定位；涨跌停带只是边界参考，不主导视觉；
 * 4) 置信度 / 自洽校验明确标注，低置信度给警示色，避免把面板档当确定结论。
 *
 * 纯展示组件：数据由 useHoldingsOhlcForecast 提供，不在这里发请求。
 */

import type { OhlcForecast } from '../../api/dashboard';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { fmtPrice, pctToneClass } from './formatters';

export interface HoldingOhlcStripProps {
  forecast: OhlcForecast;
  holding: HoldingView;
  /** 是否展开详细标尺；收起时只显示四价数字一行。 */
  expanded?: boolean;
}

type Marker = { key: string; label: string; value: number; className: string; title: string };

/** 计算一组价位在标尺上的百分比位置（0~100），超出区间会 clamp 到两端。 */
function pctOf(value: number, min: number, max: number): number {
  if (max <= min) return 50;
  return Math.max(0, Math.min(100, ((value - min) / (max - min)) * 100));
}

/** 后端 target 是英文枚举，翻译成中文展示；已是日期的原样返回。 */
function targetLabel(target?: string | null): string {
  if (!target) return '下一交易日';
  const map: Record<string, string> = {
    next_session: '下一交易日',
    next_day: '次日',
    current_session: '当日',
    today: '当日',
  };
  return map[target] ?? target;
}

/** 置信度徽标的颜色档：低=警示，中=中性，高=正向。 */
function confidenceTone(level?: string | null): string {
  if (level === '低') return 'border-amber-500/50 text-amber-500';
  if (level === '高') return 'border-emerald-500/50 text-emerald-500';
  return 'border-border/60 text-muted-text';
}

export function HoldingOhlcStrip({ forecast, holding, expanded = false }: HoldingOhlcStripProps) {
  if (!forecast.available) return null;

  const closeTone = pctToneClass(forecast.changePct);
  const closeBg = forecast.changePct > 0 ? 'bg-danger' : forecast.changePct < 0 ? 'bg-success' : 'bg-secondary-text';

  // 预测收盘相对「我的成本」的盈亏——持仓者真正关心的结论
  const cost = holding.avgCost;
  const hasCost = typeof cost === 'number' && Number.isFinite(cost) && cost > 0;
  const vsCostPct = hasCost && forecast.close > 0 ? ((forecast.close - cost) / cost) * 100 : null;
  const vsCostTone = pctToneClass(vsCostPct);

  const fields: Array<{ key: string; label: string; value: number | null }> = [
    { key: 'open', label: '开', value: forecast.open },
    { key: 'high', label: '高', value: forecast.high },
    { key: 'low', label: '低', value: forecast.low },
    { key: 'close', label: '收', value: forecast.close },
  ];

  /**
   * 标尺坐标：以预测四价区间 [low, high] 为骨架，叠加成本/现价/止损/止盈。
   * 关键修正：不再把涨跌停带 band 纳入坐标（它是 ±10% 的边界，会把真正有用的
   * 预测/成本/现价全挤在中间一小段，正是截图里"看不清"的根因）。
   */
  const candidates = [
    forecast.low,
    forecast.high,
    hasCost ? cost : null,
    holding.price,
    holding.stopLoss,
    holding.takeProfit,
  ].filter((v): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0);
  const padRatio = 0.08;
  const rawMin = candidates.length ? Math.min(...candidates) : forecast.low;
  const rawMax = candidates.length ? Math.max(...candidates) : forecast.high;
  const span = Math.max(rawMax - rawMin, rawMax * 0.01 || 1);
  const min = rawMin - span * padRatio;
  const max = rawMax + span * padRatio;

  // 只有真实存在的止损/止盈才进标记与图例，避免一排 "--"
  const markers: Marker[] = [
    {
      key: 'cost',
      label: '成本',
      value: cost,
      className: 'bg-sky-400',
      title: `成本 ${fmtPrice(cost)}`,
    },
    {
      key: 'last',
      label: '现价',
      value: holding.price,
      className: 'bg-foreground/70',
      title: `现价 ${fmtPrice(holding.price)}`,
    },
    {
      key: 'stop',
      label: '止损',
      value: holding.stopLoss,
      className: 'bg-success',
      title: `止损 ${fmtPrice(holding.stopLoss)}`,
    },
    {
      key: 'target',
      label: '止盈',
      value: holding.takeProfit,
      className: 'bg-danger',
      title: `止盈 ${fmtPrice(holding.takeProfit)}`,
    },
  ].filter((m) => typeof m.value === 'number' && Number.isFinite(m.value) && m.value > 0);

  const closeMarker = pctOf(forecast.close, min, max);
  const bandLeft = pctOf(forecast.low, min, max);
  const bandRight = pctOf(forecast.high, min, max);

  return (
    <div
      data-testid={`holding-ohlc-${holding.code}`}
      className="col-span-2 mt-0.5 rounded border border-violet-500/20 bg-violet-500/[0.04] px-2 py-1.5 sm:col-span-full"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px]">
        <span className="rounded bg-violet-500/15 px-1.5 py-0.5 font-medium text-violet-500">
          预测 {targetLabel(forecast.target)}
        </span>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
          {fields.map((f) => (
            <span key={f.key} className="inline-flex items-baseline gap-0.5 whitespace-nowrap">
              <span className="text-muted-text">{f.label}</span>
              <b
                className={cn(
                  'font-mono text-[11px] font-semibold',
                  f.key === 'close' ? closeTone : 'text-foreground/85',
                )}
              >
                {fmtPrice(f.value)}
              </b>
            </span>
          ))}
        </div>
        <span className={cn('whitespace-nowrap font-mono text-[11px]', closeTone)}>{fmtPctSafe(forecast.changePct)}</span>
        {vsCostPct != null ? (
          <span
            className={cn('whitespace-nowrap rounded px-1 py-px font-mono text-[11px]', vsCostTone, 'bg-muted/40')}
            title="预测收盘相对我的成本价"
          >
            较成本 {fmtPctSafe(vsCostPct)}
          </span>
        ) : null}
        <span
          className={cn('whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px]', confidenceTone(forecast.confidence?.level))}
          title="置信度来自动量与研判一致性；低置信度仅作参考"
        >
          置信 {forecast.confidence?.level ?? '--'}
          {typeof forecast.confidence?.score === 'number' ? ` ${Math.round(forecast.confidence.score * 100)}%` : ''}
        </span>
        {forecast.valid ? (
          <span className="whitespace-nowrap text-[10px] text-emerald-500" title="四价自洽校验通过">✓自洽</span>
        ) : (
          <span className="whitespace-nowrap text-[10px] text-amber-500" title={(forecast.issues ?? []).join('；')}>⚠校验</span>
        )}
      </div>

      {expanded ? (
        <div className="mt-1.5 px-0.5">
          {/* 价格标尺：预测区间为浅色带，收盘为强标记，成本/现价/止损/止盈为细标记 */}
          <div className="relative h-7">
            <div className="absolute inset-x-0 top-3.5 h-px bg-border/60" />
            <div
              className="absolute top-3 h-2 rounded-full bg-violet-500/25"
              style={{ left: `${bandLeft}%`, width: `${Math.max(bandRight - bandLeft, 1)}%` }}
              title={`预测区间 ${fmtPrice(forecast.low)} ~ ${fmtPrice(forecast.high)}`}
            />
            {markers.map((m) => {
              const pos = pctOf(m.value, min, max);
              return (
                <span
                  key={m.key}
                  className={cn('absolute top-2 h-3.5 w-px', m.className)}
                  style={{ left: `${pos}%` }}
                  title={m.title}
                />
              );
            })}
            {/* 预测收盘：强标记 + 下方价位 */}
            <span
              className={cn('absolute top-1.5 h-5 w-2 -translate-x-1/2 rounded-sm', closeBg)}
              style={{ left: `${closeMarker}%` }}
              title={`预测收盘 ${fmtPrice(forecast.close)}`}
            />
            <span
              className={cn('absolute top-[22px] -translate-x-1/2 font-mono text-[9px]', closeTone)}
              style={{ left: `${closeMarker}%` }}
            >
              {fmtPrice(forecast.close)}
            </span>
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9px] text-muted-text">
            {markers.map((m) => (
              <span key={m.key} className="whitespace-nowrap">
                <i className={cn('mr-1 inline-block h-1.5 w-1.5 rounded-full', m.className)} />
                {m.label}{fmtPrice(m.value)}
              </span>
            ))}
            <span className="ml-auto whitespace-nowrap" title="涨跌停边界，非预测区间">
              停板 {fmtPrice(forecast.band?.low)}~{fmtPrice(forecast.band?.high)}
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** 与 formatters.fmtPct 同口径，避免重复引入 i18n；涨红跌绿由外层 class 决定。 */
function fmtPctSafe(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

export default HoldingOhlcStrip;
