/**
 * 持仓行内的实时 OHLC 四价预测条（2026-12-14 标尺可读性 + 紧凑化迭代）
 *
 * 把「预测四价」以最直观的方式塞进持仓行：
 * 1) 开/高/低/收四个数字，收盘按涨跌着色（A股涨红跌绿），与结论行合并为一行；
 * 2) 直接给出「预测收盘相对我成本的盈亏」——这是持仓者最关心的结论；
 * 3) 一条**常驻**的细价格标尺：**坐标只锚定预测区间 [low, high]，
 *    两端各留 18% 余量，紫带恒定占轨道约 3/4，是标尺的视觉主体**；
 *    轨道左右两端直接写出预测低 / 预测高，粗块是预测收盘，
 *    成本/现价/止损/止盈只作为细竖线叠上去；**落在区间外的价位不再拉宽坐标**，
 *    改用 ◀ / ▶ 在图例行标注，一眼可解释「成本为什么不在紫带里」。
 * 4) 置信度 / 自洽校验明确标注，低置信度给警示色，避免把面板档当确定结论。
 *
 * 与判断面板左右并排后，这里刻意不再自带边框/背景（由父容器统一给一张卡）。
 * 结论+四价、标尺、校验明细共 3 行**全部常驻**，不设展开 / 收起开关。
 *
 * 纯展示组件：数据由 useHoldingsOhlcForecast 提供，不在这里发请求。
 */


import type { OhlcForecast } from '../../api/dashboard';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { Tooltip } from '../common/Tooltip';
import { fmtPrice, pctToneClass } from './formatters';
import { palette } from '../../theme/tokens';

export interface HoldingOhlcStripProps {
  forecast: OhlcForecast;
  holding: HoldingView;
}

type Marker = {
  key: string;
  label: string;
  value: number;
  className: string;
  /** 越界虚线/端点用同一颜色，与图例圆点一一对应 */
  color: string;
  title: string;
  /** in = 画细竖线；left/right = 落在预测区间外，用 ◀/▶ 标注且不参与坐标 */
  side: 'in' | 'left' | 'right';
};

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

/** 越界 chip 的 hover 详情：明确「离预测区间边界差多少」，不再靠猜紫带为什么偏 */
function outOfRangeHint(m: Marker, forecast: OhlcForecast): string {
  const boundary = m.side === 'left' ? forecast.low : forecast.high;
  const diff = Math.abs(m.value - boundary);
  const pct = boundary > 0 ? (diff / boundary) * 100 : 0;
  const where = m.side === 'left' ? '低于预测低' : '高于预测高';
  return `${m.label} ${fmtPrice(m.value)} ${where} ${fmtPrice(boundary)}，差 ${diff.toFixed(2)}（${pct.toFixed(2)}%）。坐标只按预测区间铺开，该价位在标尺${m.side === 'left' ? '左' : '右'}端以 ${m.side === 'left' ? '◀' : '▶'} 和虚线示意。`;
}

/** 置信度徽标的颜色档：低=警示，中=中性，高=正向。 */
function confidenceTone(level?: string | null): string {
  if (level === '低') return 'border-amber-500/50 text-amber-500';
  if (level === '高') return 'border-emerald-500/50 text-emerald-500';
  return 'border-border/60 text-muted-text';
}

export function HoldingOhlcStrip({ forecast, holding }: HoldingOhlcStripProps) {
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
   * 关键改动（2026-12-14）：坐标只由预测低/高决定。
   * 旧版把成本/现价/止损/止盈一起纳入 min/max，成本离预测区间远时坐标被拉宽、
   * 紫带只剩右侧一小段（分众传媒 002027：预测 5.63~5.70，成本 5.46），
   * 用户看不懂「紫色标尺怎么读」。现在紫带恒定是标尺主体，越界价位改用箭头外置标注。
   */
  const rawSpan = forecast.high - forecast.low;
  const span = Math.max(rawSpan, forecast.high * 0.004 || 0.01);
  const min = forecast.low - span * 0.18;
  const max = forecast.high + span * 0.18;

  // 只有真实存在的止损/止盈才进标记与图例，避免一排 "--"
  const markers: Marker[] = [
    { key: 'cost', label: '成本', value: cost, className: 'bg-sky-400', color: palette('cyan-12'), title: `成本 ${fmtPrice(cost)}` },
    { key: 'last', label: '现价', value: holding.price, className: 'bg-foreground/70', color: 'hsl(var(--foreground) / 0.7)', title: `现价 ${fmtPrice(holding.price)}` },
    { key: 'stop', label: '止损', value: holding.stopLoss, className: 'bg-success', color: 'hsl(var(--success))', title: `止损 ${fmtPrice(holding.stopLoss)}` },
    { key: 'target', label: '止盈', value: holding.takeProfit, className: 'bg-danger', color: 'hsl(var(--destructive))', title: `止盈 ${fmtPrice(holding.takeProfit)}` },
  ]
    .filter((m): m is Omit<Marker, 'side'> => typeof m.value === 'number' && Number.isFinite(m.value) && m.value > 0)
    .map((m) => ({
      ...m,
      side: m.value < min ? 'left' : m.value > max ? 'right' : 'in',
    }));

  const closeMarker = pctOf(forecast.close, min, max);
  const bandLeft = pctOf(forecast.low, min, max);
  const bandRight = pctOf(forecast.high, min, max);
  const hasLeftOut = markers.some((m) => m.side === 'left');
  const hasRightOut = markers.some((m) => m.side === 'right');

  return (
    <div data-testid={`holding-ohlc-${holding.code}`} className="min-w-0">
      {/* 第 1 行：结论 + 一行四价（旧版两行合并，纵向少一行） */}
      <div className="flex flex-wrap items-center gap-x-1 gap-y-0.5 text-caption">
        {vsCostPct != null ? (
          <span
            className={cn('shrink-0 whitespace-nowrap rounded px-1 py-0.5 font-mono text-xs font-bold', vsCostTone, 'bg-muted/40')}
            data-tooltip="预测收盘相对我的成本价"
          >
            较成本 {fmtPctSafe(vsCostPct)}
          </span>
        ) : null}
        <span className="inline-flex shrink-0 items-baseline gap-1 whitespace-nowrap rounded bg-violet-500/15 px-1 py-0.5">
          <span className="font-medium text-violet-500">预测 {targetLabel(forecast.target)}</span>
          <span className={cn('font-mono text-labelToken font-semibold', closeTone)}>
            {fmtPctSafe(forecast.changePct)}
          </span>
        </span>
        <span className="ml-auto flex shrink-0 flex-wrap items-baseline gap-x-1.5 text-caption">
          {fields.map((f) => (
            <span key={f.key} className="inline-flex items-baseline gap-0.5 whitespace-nowrap">
              <span className="text-muted-text">{f.label}</span>
              <b
                className={cn(
                  'font-mono text-labelToken font-semibold',
                  f.key === 'close' ? closeTone : 'text-foreground/85',
                )}
              >
                {fmtPrice(f.value)}
              </b>
            </span>
          ))}
        </span>
      </div>

      {/* 第 2 行：紫带标尺。两端数字 = 预测低/高，粗块 = 预测收盘，◀/▶ = 区间外价位 */}
      <div className="mt-0.5 flex min-w-0 items-center gap-1.5">
        <span
          className={cn('shrink-0 font-mono text-microToken', hasLeftOut ? 'text-violet-500' : 'text-muted-text')}
          data-tooltip={hasLeftOut ? '预测低 · 紫带左端；◀ 表示有价位低于它' : '预测低 · 紫带左端'}
        >
          {fmtPrice(forecast.low)}
        </span>
        <div
          className="relative h-3 min-w-0 flex-1"
          data-tooltip={`紫带 = 预测区间 ${fmtPrice(forecast.low)} ~ ${fmtPrice(forecast.high)}；粗块 = 预测收盘 ${fmtPrice(forecast.close)}`}
        >
          <div className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2 bg-border/50" />
          {/* 越界价位：从轨道端点向紫带边界画一段同色虚线，端点圆点对应下方带箭头的图例 chip */}
          {markers.filter((m) => m.side !== 'in').map((m) => {
            const isLeft = m.side === 'left';
            return (
              <span
                key={`out-${m.key}`}
                className="absolute top-1/2 h-0 border-t border-dashed opacity-90"
                style={{
                  left: `${isLeft ? 0 : bandRight}%`,
                  width: `${isLeft ? bandLeft : 100 - bandRight}%`,
                  borderColor: m.color,
                }}
                data-tooltip={`${m.title} 在预测区间之外`}
              >
                <i
                  className="absolute top-1/2 h-1.5 w-1.5 -translate-y-1/2 rounded-full"
                  style={{ left: isLeft ? 0 : undefined, right: isLeft ? undefined : 0, backgroundColor: m.color }}
                />
              </span>
            );
          })}
          <div
            className="absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full bg-violet-500/30"
            style={{ left: `${bandLeft}%`, width: `${Math.max(bandRight - bandLeft, 1)}%` }}
          />
          {markers.filter((m) => m.side === 'in').map((m) => (
            <span
              key={m.key}
              className={cn('absolute top-0.5 h-2 w-px', m.className)}
              style={{ left: `${pctOf(m.value, min, max)}%` }}
              data-tooltip={m.title}
            />
          ))}
          <span
            className={cn('absolute top-0 h-3 w-1.5 -translate-x-1/2 rounded-sm', closeBg)}
            style={{ left: `${closeMarker}%` }}
            data-tooltip={`预测收盘 ${fmtPrice(forecast.close)}`}
          />
          {hasLeftOut ? (
            <span className="absolute -left-1 top-0 text-microToken leading-3 text-violet-500" data-tooltip="有价位低于预测区间，见下方 ◀ 标注">◀</span>
          ) : null}
          {hasRightOut ? (
            <span className="absolute -right-1 top-0 text-microToken leading-3 text-violet-500" data-tooltip="有价位高于预测区间，见下方 ▶ 标注">▶</span>
          ) : null}
        </div>
        <span
          className={cn('shrink-0 font-mono text-microToken', hasRightOut ? 'text-violet-500' : 'text-muted-text')}
          data-tooltip={hasRightOut ? '预测高 · 紫带右端；▶ 表示有价位高于它' : '预测高 · 紫带右端'}
        >
          {fmtPrice(forecast.high)}
        </span>
      </div>

      {/* 第 3 行：校验元信息 + 停板，宽度稳定不挤占图例 */}
      <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-microToken text-muted-text">
        <span
          className={cn('whitespace-nowrap rounded border px-1 py-px', confidenceTone(forecast.confidence?.level))}
          data-tooltip="置信度来自动量与研判一致性；低置信度仅作参考"
        >
          置信 {forecast.confidence?.level ?? '--'}
          {typeof forecast.confidence?.score === 'number' ? ` ${Math.round(forecast.confidence.score * 100)}%` : ''}
        </span>
        {forecast.valid ? (
          <span className="whitespace-nowrap text-emerald-500" data-tooltip="四价自洽校验通过">✓自洽</span>
        ) : (
          <span className="whitespace-nowrap text-amber-500" data-tooltip={(forecast.issues ?? []).join('；')}>⚠校验</span>
        )}
        <span
          className="ml-auto whitespace-nowrap"
          data-tooltip={forecast.band ? '涨跌停边界，非预测区间' : '该市场或目标交易日无涨跌幅限制'}
        >
          {forecast.band
            ? `停板 ${fmtPrice(forecast.band.low)}~${fmtPrice(forecast.band.high)}`
            : '涨跌停 不适用'}
        </span>
      </div>

      {/* 第 4 行：价位图例，独立一行；窄列两列排布，宽列一行排开，不出现孤立单个标记 */}
      <div className="mt-0.5 grid grid-cols-2 items-center gap-x-1.5 gap-y-0.5 text-microToken text-muted-text xl:flex xl:flex-wrap">
        {markers.map((m) => {
          const arrow = m.side === 'left' ? '◀' : m.side === 'right' ? '▶' : '';
          if (!arrow) {
            return (
              <span key={m.key} className="whitespace-nowrap" data-tooltip={m.title}>
                <i className={cn('mr-0.5 inline-block h-1.5 w-1.5 rounded-full', m.className)} />
                {m.label}{fmtPrice(m.value)}
              </span>
            );
          }
          // 越界 chip：hover 展开「离预测区间边界差多少」，与标尺上的同色虚线一一对应
          return (
            <Tooltip key={m.key} content={outOfRangeHint(m, forecast)}>
              <span
                data-testid={`holding-out-chip-${holding.code}-${m.key}`}
                className="inline-flex cursor-help items-center whitespace-nowrap rounded border border-dashed border-violet-500/45 bg-violet-500/[0.06] px-1 py-px text-violet-500"
              >
                <i className={cn('mr-0.5 inline-block h-1.5 w-1.5 rounded-full', m.className)} />
                {arrow}{m.label}{fmtPrice(m.value)}
              </span>
            </Tooltip>
          );
        })}
      </div>
    </div>
  );
}

/** 与 formatters.fmtPct 同口径，避免重复引入 i18n；涨红跌绿由外层 class 决定。 */
function fmtPctSafe(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

export default HoldingOhlcStrip;
