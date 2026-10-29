import React, { useEffect, useState } from 'react';
import { Activity, Crosshair } from 'lucide-react';
import {
  spiderTelemetryBus,
  type SpiderTelemetryState,
} from './spiderTelemetry';
import { uiText } from '../../i18n/translate';

const ACTION_LABEL: Record<SpiderTelemetryState['action'], string> = {
  idle: '巡游',
  windup: '前摇',
  strike: '抓取',
  feedback: '反馈',
  release: '释放',
};

export const SpiderFourPriceLink: React.FC<{ stockCode?: string }> = ({ stockCode }) => {
  const [telemetry, setTelemetry] = useState<SpiderTelemetryState | null>(null);

  useEffect(() => {
    if (!stockCode) {
      return;
    }
    let timer = 0;
    let lastBatchedUpdate = 0;
    const unsubscribe = spiderTelemetryBus.subscribe(stockCode, (event) => {
      const urgent = event.type !== 'position';
      const elapsed = performance.now() - lastBatchedUpdate;
      if (urgent || elapsed >= 120) {
        lastBatchedUpdate = performance.now();
        setTelemetry(spiderTelemetryBus.getState(stockCode));
        return;
      }
      if (timer) return;
      timer = window.setTimeout(() => {
        timer = 0;
        lastBatchedUpdate = performance.now();
        setTelemetry(spiderTelemetryBus.getState(stockCode));
      }, 0);
    });
    return () => {
      unsubscribe();
      if (timer) window.clearTimeout(timer);
    };
  }, [stockCode]);

  const current = telemetry?.stockCode === stockCode
    ? telemetry
    : stockCode
      ? spiderTelemetryBus.getState(stockCode)
      : null;
  if (!current) return null;

  return (
    <div
      data-testid="spider-four-price-link"
      data-latency-ms={current.latencyMs.toFixed(3)}
      className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded border border-fuchsia-500/20 bg-fuchsia-500/5 px-1.5 py-1 font-mono text-[8px] text-muted-text dark:border-fuchsia-400/20"
    >
      <span className="inline-flex items-center gap-1 font-sans font-semibold text-fuchsia-600 dark:text-fuchsia-400">
        <Activity className="h-3 w-3" />
        {uiText('auto.components.508')}
      </span>
      <span className="inline-flex items-center gap-1">
        <Crosshair className="h-2.5 w-2.5" />
        {current.position.x.toFixed(0)},{current.position.y.toFixed(0)}
      </span>
      <span>{uiText('auto.components.509')} {(current.webTension * 100).toFixed(0)}%</span>
      <span>{ACTION_LABEL[current.action]}</span>
      <span>{uiText('auto.components.198')} {current.graspCount}/{current.triggerCount}</span>
      {current.lastCapture ? (
        <span
          data-testid="spider-captured-content"
          data-capture-id={current.lastCapture.id}
          className="max-w-full truncate text-cyan-700 dark:text-cyan-400"
        >
          {uiText('auto.components.510')} {current.capturedCount} · {current.lastCapture.element?.text || current.lastCapture.reason || '--'}
        </span>
      ) : null}
      {current.pageSnapshot ? (
        <span
          data-testid="spider-page-snapshot"
          data-snapshot-id={current.pageSnapshot.id}
          className="text-emerald-600 dark:text-emerald-400"
        >
          {uiText('auto.components.511')} {Math.round(current.pageSnapshot.progress * 100)}{uiText('auto.components.512')} {current.pageSnapshot.items.length} {uiText('auto.components.192')}
        </span>
      ) : null}
      <span className={current.latencyMs <= 16 ? 'text-emerald-500' : 'text-amber-500'}>
        {uiText('auto.components.513')} {current.latencyMs.toFixed(2)}ms
      </span>
    </div>
  );
};
