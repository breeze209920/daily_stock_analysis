import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Layers3 } from 'lucide-react';

import type { OhlcFactorAdjustment, OhlcFactors } from '../../../api/dashboard';

/** 宽松取值：后端因子快照字段多且可能缺失，不能让单个坏值把整块面板打挂。 */
const num = (value: unknown): number | null => (
  typeof value === 'number' && Number.isFinite(value) ? value : null
);
const text = (value: unknown): string => (typeof value === 'string' ? value : '');
const fixed = (value: unknown, digits = 2): string => {
  const parsed = num(value);
  return parsed === null ? '--' : parsed.toFixed(digits);
};
const signed = (value: unknown, digits = 2): string => {
  const parsed = num(value);
  return parsed === null ? '--' : `${parsed > 0 ? '+' : ''}${parsed.toFixed(digits)}%`;
};
const record = (value: unknown): Record<string, unknown> => (
  value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : {}
);

export interface OhlcFactorStripProps {
  factors?: OhlcFactors;
  adjustment?: OhlcFactorAdjustment;
}

/** 一组「标签 + 值」，窄屏自动折行。 */
const Item: React.FC<{ label: string; value: string; tone?: string }> = ({ label, value, tone }) => (
  <span className="inline-flex items-baseline gap-1 whitespace-nowrap">
    <span className="text-microToken text-muted-text/80">{label}</span>
    <b className={tone ?? 'font-mono font-semibold text-foreground'}>{value}</b>
  </span>
);

const Row: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
    <span className="w-16 shrink-0 text-microToken font-semibold text-violet-500">{title}</span>
    {children}
  </div>
);

/**
 * 预测 OHLC 的技术因子核对区：与后端 ``src.services.ohlc_factors`` 一一对应。
 *
 * 默认只显示一行关键信号（均线排列 / 布林状态 / 量能 / 量价背离），避免给
 * 四价面板增加视觉噪音；展开后才呈现五类因子明细与本次生效的调整量。
 */
export const OhlcFactorStrip: React.FC<OhlcFactorStripProps> = ({ factors, adjustment }) => {
  const [open, setOpen] = useState(false);
  if (!factors?.available) return null;

  const signals = record(factors.signals);
  const ma = record(factors.ma);
  const boll = record(factors.bollinger);
  const volume = record(factors.volume);
  const candle = record(factors.candle);
  const trend = record(factors.trend);
  const maValues = record(ma.values);
  const maDeviation = record(ma.deviationPct);
  const maSlope = record(ma.slope);
  const volMa = record(volume.ma);
  const returns = record(trend.returnsPct);

  const summary: string[] = [];
  const alignment = text(signals.maAlignmentCn);
  if (alignment) summary.push(`均线 ${alignment}`);
  const bollState = text(signals.bollStateCn);
  if (bollState && bollState !== '带宽正常') summary.push(bollState);
  const touched = text(signals.bollTouchedCn);
  if (touched) summary.push(touched);
  const volumeState = text(signals.volumeStateCn);
  if (volumeState && volumeState !== '量能平稳') summary.push(volumeState);
  const divergence = text(signals.volumeDivergenceCn);
  if (divergence && divergence !== '无明显量价背离') summary.push(divergence);
  if (signals.nearSwingLow === true) summary.push('贴近前低');
  if (signals.nearSwingHigh === true) summary.push('贴近前高');

  const modes: Array<[string, string]> = [
    ['trend', '趋势'], ['momentum', '动量'], ['volume', '量能'], ['volatility', '波动'],
  ];
  const hints = record(factors.dimensionHints);

  return (
    <div data-testid="dashboard-ohlc-factors" className="mb-2 rounded border border-violet-500/20 bg-violet-500/5 px-2 py-1.5">
      <button
        type="button"
        data-testid="dashboard-ohlc-factors-toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 text-left text-caption text-muted-text"
      >
        {open
          ? <ChevronDown className="h-3 w-3 shrink-0 text-violet-500" />
          : <ChevronRight className="h-3 w-3 shrink-0 text-violet-500" />}
        <Layers3 className="h-3 w-3 shrink-0 text-violet-500" />
        <span className="shrink-0 font-semibold text-foreground">技术因子</span>
        <span className="shrink-0 font-mono text-violet-500">v2 · {factors.barsUsed ?? '--'} 根</span>
        {summary.length > 0
          ? <span className="truncate">{summary.join(' · ')}</span>
          : <span>因子中性，无显著信号</span>}
      </button>

      {open ? (
        <div className="mt-1.5 space-y-1.5 border-t border-violet-500/15 pt-1.5 text-caption">
          <Row title="均线">
            {(['ma5', 'ma10', 'ma20', 'ma30'] as const).map((key) => (
              <Item key={key} label={key.toUpperCase()} value={fixed(maValues[key])} />
            ))}
            <Item label="排列" value={alignment || '--'} tone="font-semibold text-foreground" />
            <Item label="偏离MA20" value={signed(maDeviation.ma20)} />
            <Item label="斜率MA20" value={fixed(maSlope.ma20, 3)} />
          </Row>

          <Row title="布林">
            <Item label="%B" value={fixed(boll.pctB, 3)} />
            <Item label="带宽" value={`${fixed(boll.bandwidthPct)}%`} />
            <Item label="上/中/下" value={`${fixed(boll.upper)} / ${fixed(boll.mid)} / ${fixed(boll.lower)}`} />
            <Item label="状态" value={text(boll.stateCn) || '--'} tone="font-semibold text-foreground" />
            {text(boll.touchedCn) ? <Item label="触轨" value={text(boll.touchedCn)} /> : null}
          </Row>

          <Row title="量能">
            <Item label="量比5/10" value={`${fixed(volume.ratio5d)} / ${fixed(volume.ratio10d)}`} />
            <Item label="MA5V/MA10V" value={`${fixed(volMa.ma5v, 0)} / ${fixed(volMa.ma10v, 0)}`} />
            <Item label="状态" value={text(volume.stateCn) || '--'} tone="font-semibold text-foreground" />
            <Item label="背离" value={text(volume.divergenceCn) || '无明显量价背离'} tone="font-semibold text-foreground" />
          </Row>

          <Row title="K 线">
            <Item label="实体" value={signed(candle.bodyPct)} />
            <Item label="上/下影" value={`${fixed(candle.upperWickPct, 1)}% / ${fixed(candle.lowerWickPct, 1)}%`} />
            <Item label="前低/前高" value={`${fixed(candle.swingLow)} / ${fixed(candle.swingHigh)}`} />
            <Item label="振幅" value={`${fixed(candle.rangePct)}%`} />
          </Row>

          <Row title="趋势">
            <Item label="1/3/5/10/20日" value={['ret1dPct', 'ret3dPct', 'ret5dPct', 'ret10dPct', 'ret20dPct']
              .map((key) => signed(returns[key], 1)).join(' / ')} />
            <Item label="ATR14" value={fixed(trend.atr14)} />
            <Item label="ATR%" value={`${fixed(trend.atrPct)}%`} />
            <Item label="实现波动" value={`${fixed(trend.realizedVolPct)}%`} />
          </Row>

          <Row title="四维">
            {modes.map(([key, label]) => (
              <Item key={key} label={label} value={text(hints[key]) || '--'} tone="font-semibold text-foreground" />
            ))}
          </Row>

          {adjustment ? (
            <Row title="本次调整">
              <Item label="漂移衰减" value={fixed(adjustment.driftDamping, 2)} />
              <Item label="均值回归" value={signed(adjustment.meanReversionPct, 3)} />
              <Item label="影线缩放" value={fixed(adjustment.wickScale, 2)} />
              <Item label="置信度修正" value={signed(adjustment.confidenceDelta, 3)} />
              <Item label="基准漂移" value={signed(adjustment.baseDriftPct, 3)} />
              <Item label="口径" value={adjustment.mode === 'off' ? 'v1 旧口径' : 'v2 因子口径'} tone="font-semibold text-violet-500" />
            </Row>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};
