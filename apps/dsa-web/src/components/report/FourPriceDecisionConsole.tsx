import type React from 'react';
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Gauge,
  Radar,
  ShieldAlert,
  Target,
} from 'lucide-react';
import type { FourPriceDecision, FourPriceRadarItem } from '../../utils/fourPriceDecision';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

interface FourPriceDecisionConsoleProps {
  decision: FourPriceDecision;
}

const signedPct = (value: number | null, digits = 2): string =>
  value === null ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(digits)}%`;

const price = (value: number | null): string =>
  value === null ? '--' : value.toFixed(2);

const toneClass = (value: number | null): string =>
  value === null || value === 0 ? 'text-foreground' : value > 0 ? 'text-danger' : 'text-success';

const PriceCell: React.FC<{
  label: string;
  value: number | null;
  changePct: number | null;
  accent?: boolean;
}> = ({ label, value, changePct, accent = false }) => (
  <div className={accent ? 'bg-primary/[0.055] px-2 py-1' : 'px-2 py-1'}>
    <div className="flex items-center justify-between gap-2">
      <span className="text-microToken font-medium text-muted-text">{label}</span>
      <span className={`font-mono text-microToken ${toneClass(changePct)}`}>{signedPct(changePct)}</span>
    </div>
    <div className={`mt-0.5 font-mono text-lgToken font-bold leading-none tabular-nums ${accent ? 'text-primary' : 'text-foreground'}`}>
      {price(value)}
    </div>
  </div>
);

const Metric: React.FC<{
  label: string;
  value: React.ReactNode;
  hint?: string;
  tone?: string;
}> = ({ label, value, hint, tone = 'text-foreground' }) => (
  <div className="min-w-0 border-t border-border/35 px-1.5 py-0.5 first:border-t-0 sm:border-l sm:border-t-0 sm:first:border-l-0">
    <div className="truncate text-microToken text-muted-text">{label}</div>
    <div className={`mt-0.5 truncate font-mono text-labelToken font-semibold tabular-nums ${tone}`}>{value}</div>
    {hint ? <div className="mt-0.5 truncate text-microToken text-muted-text">{hint}</div> : null}
  </div>
);

const RadarChart: React.FC<{ items: FourPriceRadarItem[] }> = ({ items }) => {
  const axes = items.filter((item) => item.score !== null).slice(0, 6);
  if (axes.length < 3) {
    return (
      <div className="flex h-[118px] items-center justify-center rounded-md border border-dashed border-border/50 text-caption text-muted-text">
        {uiText('auto.components.1905')}
      </div>
    );
  }
  const cx = 110;
  const cy = 64;
  const radius = 40;
  const pointAt = (index: number, ratio: number) => {
    const angle = -Math.PI / 2 + (index / axes.length) * Math.PI * 2;
    return {
      x: cx + Math.cos(angle) * radius * ratio,
      y: cy + Math.sin(angle) * radius * ratio,
      lx: cx + Math.cos(angle) * (radius + 15),
      ly: cy + Math.sin(angle) * (radius + 15),
    };
  };
  const polygon = axes
    .map((item, index) => {
      const point = pointAt(index, clampScore(item.score) / 100);
      return `${point.x.toFixed(1)},${point.y.toFixed(1)}`;
    })
    .join(' ');

  return (
    <svg
      viewBox="0 0 220 136"
      className="h-[118px] w-full"
      role="img"
      aria-label={uiText('auto.components.1906')}
    >
      {[0.25, 0.5, 0.75, 1].map((ratio) => (
        <polygon
          key={ratio}
          points={axes
            .map((_, index) => {
              const point = pointAt(index, ratio);
              return `${point.x.toFixed(1)},${point.y.toFixed(1)}`;
            })
            .join(' ')}
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.09"
          strokeWidth="1"
        />
      ))}
      {axes.map((item, index) => {
        const point = pointAt(index, 1);
        const label = pointAt(index, 1.36);
        return (
          <g key={item.key}>
            <line
              x1={cx}
              y1={cy}
              x2={point.x}
              y2={point.y}
              stroke="currentColor"
              strokeOpacity="0.12"
            />
            <text
              x={label.lx}
              y={label.ly}
              textAnchor={label.lx < cx - 4 ? 'end' : label.lx > cx + 4 ? 'start' : 'middle'}
              dominantBaseline="middle"
              fill="currentColor"
              opacity="0.62"
              fontSize="7.5"
            >
              {item.label}
            </text>
          </g>
        );
      })}
      <polygon points={polygon} fill="hsl(var(--primary) / 0.2)" stroke="hsl(var(--primary))" strokeWidth="1.6" />
      {axes.map((item, index) => {
        const point = pointAt(index, clampScore(item.score) / 100);
        return (
          <circle
            key={item.key}
            cx={point.x}
            cy={point.y}
            r="2.4"
            fill="hsl(var(--primary))"
          />
        );
      })}
    </svg>
  );
};

const clampScore = (score: number | null): number =>
  score === null ? 0 : Math.max(0, Math.min(100, score));

const ContractLine: React.FC<{ label: string; children: React.ReactNode }> = ({
  label,
  children,
}) => (
  <div className="grid grid-cols-[4rem_minmax(0,1fr)] gap-2 border-t border-border/30 py-1 first:border-t-0 first:pt-0 last:pb-0">
    <div className="text-microToken text-muted-text">{label}</div>
    <div className="min-w-0 text-caption leading-4 text-foreground/85">{children}</div>
  </div>
);

export const FourPriceDecisionConsole: React.FC<FourPriceDecisionConsoleProps> = ({
  decision,
}) => {
  const directionIcon = decision.direction === 'bullish'
    ? <ArrowUpRight className="h-3.5 w-3.5 text-danger" />
    : decision.direction === 'bearish'
      ? <ArrowDownRight className="h-3.5 w-3.5 text-success" />
      : <Activity className="h-3.5 w-3.5 text-warning" />;

  return (
    <section
      data-testid="four-price-decision-console"
      // 与「近一月预测 vs 实际」卡同一套表面：同圆角、同底色、同描边强度，两张卡上下相邻时不跳色
      className="overflow-hidden rounded-xl border border-border/45 bg-background/35 shadow-sm"
    >
      <header className="flex flex-wrap items-center gap-x-1.5 gap-y-1 border-b border-border/50 px-2 py-1">
        <span className="flex items-center gap-1 text-labelToken font-semibold text-foreground">
          <Target className="h-3 w-3 text-primary" />
          {uiText('auto.components.1907')}
        </span>
        <span className="rounded border border-primary/25 bg-primary/10 px-1.5 py-px font-mono text-microToken text-primary">
          {uiText('auto.components.17')} {decision.targetDate || '--'}
        </span>
        <span className="rounded border border-border/50 bg-background/40 px-1.5 py-px text-microToken text-muted-text">
          {uiText('auto.components.283')} {decision.asOfDate || '--'}
        </span>
        <span className="rounded border border-border/50 bg-background/40 px-1.5 py-px text-microToken text-muted-text">
          {decision.sourceLabel}
        </span>
        <span className="ml-auto hidden text-microToken text-muted-text lg:inline">
          {uiText('auto.components.1908')}
        </span>
      </header>

      <div className="grid grid-cols-2 divide-x divide-y divide-border/35 border-b border-border/45 sm:grid-cols-4 sm:divide-y-0">
        <PriceCell label={uiText('auto.components.1909')} value={decision.open} changePct={decision.openGapPct} />
        <PriceCell
          label={uiText('auto.components.217')}
          value={decision.high}
          changePct={decision.high !== null && decision.prevClose !== null
            ? ((decision.high / decision.prevClose - 1) * 100)
            : null}
        />
        <PriceCell
          label={uiText('auto.components.1910')}
          value={decision.low}
          changePct={decision.low !== null && decision.prevClose !== null
            ? ((decision.low / decision.prevClose - 1) * 100)
            : null}
        />
        <PriceCell label={uiText('auto.components.301')} value={decision.close} changePct={decision.expectedClosePct} accent />
      </div>

      <div className="grid lg:grid-cols-[minmax(0,1.35fr)_minmax(240px,0.65fr)]">
        <div className="min-w-0 border-b border-border/45 p-1.5 lg:border-b-0 lg:border-r">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="flex items-center gap-1 text-labelToken font-semibold text-foreground">
              {directionIcon}
              {uiText('auto.components.1911')}
            </span>
            <span className="rounded border border-border/50 bg-background/40 px-1.5 py-px text-microToken text-secondary-text">
              {decision.directionLabel}
            </span>
            <span className="rounded border border-primary/25 bg-primary/10 px-1.5 py-px text-microToken font-semibold text-primary">
              {decision.actionLabel}
            </span>
            <span className="ml-auto text-microToken text-muted-text">
              {uiText('auto.components.593')} {decision.confidenceLabel}
            </span>
          </div>

          <div className="mt-1.5 grid grid-cols-2 overflow-hidden rounded-md border border-border/40 bg-background/25 sm:grid-cols-3 lg:grid-cols-3">
            <Metric
              label={uiText('auto.components.1912')}
              value={decision.probUp === null ? '--' : `${decision.probUp.toFixed(1)}%`}
              hint={uiText('auto.components.1913')}
              tone={decision.probUp === null ? 'text-muted-text' : decision.probUp >= 50 ? 'text-danger' : 'text-success'}
            />
            <Metric
              label={uiText('auto.components.1914')}
              value={signedPct(decision.expectedClosePct)}
              hint={uiText('auto.components.1915')}
              tone={toneClass(decision.expectedClosePct)}
            />
            <Metric
              label={uiText('auto.components.1916')}
              value={signedPct(decision.actionClosePct)}
              hint={`现价 ${price(decision.currentPrice)}`}
              tone={toneClass(decision.actionClosePct)}
            />
            <Metric
              label={uiText('auto.components.216')}
              value={signedPct(decision.upRoomPct)}
              hint={`最高 ${price(decision.high)}`}
              tone={toneClass(decision.upRoomPct)}
            />
            <Metric
              label={uiText('auto.components.1917')}
              value={signedPct(decision.downRiskPct)}
              hint={`最低 ${price(decision.low)}`}
              tone={toneClass(decision.downRiskPct)}
            />
            <Metric
              label={uiText('auto.components.1918')}
              value={decision.closePositionPct === null ? '--' : `${decision.closePositionPct.toFixed(0)}%`}
              hint={uiText('auto.components.1919')}
            />
          </div>

          <div className="mt-1.5 space-y-1 text-caption">
            <div className="flex gap-2">
              <span className="w-[3.3rem] shrink-0 text-muted-text">{uiText('auto.components.1920')}</span>
              <span className="min-w-0 leading-4 text-foreground/85">{decision.thesis}</span>
            </div>
            <div className="flex gap-2">
              <span className="w-[3.3rem] shrink-0 text-muted-text">{uiText('auto.components.748')}</span>
              <span className="min-w-0 leading-4 text-foreground/85">{decision.actionReason}</span>
            </div>
            <div className="flex gap-2">
              <span className="w-[3.3rem] shrink-0 text-muted-text">{uiText('auto.components.1921')}</span>
              <span className="min-w-0 leading-4 text-foreground/85">{decision.position}</span>
            </div>
          </div>
        </div>

        <div className="min-w-0 p-1.5">
          <div className="flex items-center gap-1.5">
            <Radar className="h-3 w-3 text-primary" />
            <span className="text-labelToken font-semibold text-foreground">{uiText('auto.components.1922')}</span>
            <span className="ml-auto text-microToken text-muted-text">
              {decision.radar.filter((item) => item.score !== null).length}/{decision.radar.length} {uiText('auto.components.364')}
            </span>
          </div>
          <RadarChart items={decision.radar} />
          <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-microToken">
            {decision.radar.slice(0, 6).map((item) => (
              <Tooltip key={item.key} content={item.summary} className="min-w-0">
                <div className="flex min-w-0 items-center justify-between gap-2">
                  <span className="truncate text-muted-text">{item.label}</span>
                  <span className="shrink-0 font-mono font-semibold text-foreground">
                    {item.score === null ? '--' : `${item.score} · ${item.value}`}
                  </span>
                </div>
              </Tooltip>
            ))}
          </div>
        </div>
      </div>

      <div className="grid border-t border-border/45 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1.08fr)]">
        <div className="min-w-0 border-b border-border/45 p-1.5 lg:border-b-0 lg:border-r">
          <div className="flex items-center gap-1.5">
            <Gauge className="h-3 w-3 text-primary" />
            <span className="text-labelToken font-semibold text-foreground">{uiText('auto.components.710')}</span>
            <span className="ml-auto text-microToken text-muted-text">{uiText('auto.components.1923')}</span>
          </div>
          <ol className="mt-1 space-y-0.5 text-microToken leading-4 text-secondary-text">
            {decision.basis.slice(0, 5).map((item, index) => (
              <li key={item} className="flex gap-1.5">
                <span className="w-3 shrink-0 text-right font-mono text-muted-text">{index + 1}</span>
                <span>{item}</span>
              </li>
            ))}
          </ol>
        </div>

        <div className="min-w-0 p-1.5">
          <div className="flex items-center gap-1.5">
            <ShieldAlert className="h-3 w-3 text-warning" />
            <span className="text-labelToken font-semibold text-foreground">{uiText('auto.components.1924')}</span>
            <span className="text-microToken text-muted-text">{uiText('auto.components.1925')}</span>
            <span className="ml-auto rounded border border-border/50 bg-background/40 px-1.5 py-px text-microToken text-secondary-text">
              {decision.actionLabel}
            </span>
          </div>
          <div className="mt-1">
            <ContractLine label={uiText('auto.components.1926')}>{decision.directionLabel} · {decision.trendLabel}</ContractLine>
            <ContractLine label={uiText('auto.components.1755')}>{decision.position}</ContractLine>
            <ContractLine label={uiText('auto.components.1927')}>{decision.entry}</ContractLine>
            <ContractLine label={uiText('auto.components.1928')}>{decision.exit}</ContractLine>
            <ContractLine label={uiText('auto.components.1929')}>
              {decision.riskWarnings.length > 0 ? decision.riskWarnings.join('；') : uiText('auto.components.1930')}
            </ContractLine>
            <ContractLine label={uiText('auto.components.1931')}>{decision.limitations.join('；')}</ContractLine>
          </div>
        </div>
      </div>
    </section>
  );
};

export default FourPriceDecisionConsole;
