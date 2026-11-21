import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  AlertTriangle,
  Bug,
  CheckCircle2,
  Download,
  Loader2,
  Maximize2,
  Moon,
  Radio,
  ScanLine,
  Sun,
  Target,
  X,
} from 'lucide-react';
import { useTheme } from 'next-themes';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { useSpiderSettingsStore } from '../../stores/spiderSettingsStore';
import { crawlerApi } from '../../api/crawler';
import { cn } from '../../utils/cn';
import { PromptSpiderCanvas } from './PromptSpiderCanvas';
import { SpiderCrawlSummary } from '../robot/SpiderCrawlSummary';
import {
  buildCrawlerSpiderEvents,
  normalizeSpiderConfig,
  type SpiderRenderTheme,
  type SpiderRuntimeConfig,
} from './promptSpiderEngine';
import {
  spiderTelemetryBus,
  type SpiderTelemetryEvent,
} from './spiderTelemetry';
import type { SpiderPageCapture } from './spiderPageCapture';
import { Tooltip } from './Tooltip';
import { uiText } from '../../i18n/translate';

const price = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
);

const timeOf = (value?: string | null): string => {
  if (!value) return '--';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '--';
  return parsed.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
};

export const CrawlerSpiderPanel: React.FC<{
  stockCode?: string;
  config?: Partial<SpiderRuntimeConfig> | null;
  onEvent?: (event: SpiderTelemetryEvent) => void;
  forceFullscreen?: boolean;
  renderInline?: boolean;
  onFullscreenChange?: (open: boolean) => void;
}> = ({
  stockCode,
  config,
  onEvent,
  forceFullscreen,
  renderInline = true,
  onFullscreenChange,
}) => {
  const enabled = useCrawlerStore((state) => state.enabled);
  const dataByCode = useCrawlerStore((state) => state.dataByCode);
  const stateByCode = useCrawlerStore((state) => state.stateByCode);
  const pageProgressByCode = useCrawlerStore((state) => state.pageProgressByCode);
  const hydratePageSnapshot = useCrawlerStore((state) => state.hydratePageSnapshot);
  const spiderSettings = useSpiderSettingsStore((state) => state.config);
  const { resolvedTheme, setTheme } = useTheme();
  const visualTheme: SpiderRenderTheme = resolvedTheme === 'light' ? 'light' : 'dark';
  const [fullscreen, setFullscreen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const openedOnceRef = React.useRef(false);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [capturesByCode, setCapturesByCode] = useState<Record<string, SpiderPageCapture>>({});
  const payload = stockCode ? dataByCode[stockCode] : undefined;
  const pageStorageCode = stockCode || 'global';
  const state = stockCode ? stateByCode[stockCode] : undefined;
  const phase = state?.phase ?? 'idle';
  const active = enabled && (phase === 'queued' || phase === 'running');
  const spiderActive = enabled && (active || fullscreen);
  const latest = payload?.latestBar;
  const liveSnapshot = payload?.liveSnapshot;
  const indicators = payload?.indicators;
  const spiderEvents = useMemo(
    () => buildCrawlerSpiderEvents(payload, phase),
    [payload, phase],
  );
  const runtimeConfig = useMemo(
    () => normalizeSpiderConfig({ ...spiderSettings, ...(config ?? {}) }),
    [config, spiderSettings],
  );
  const latestCapture = capturesByCode[pageStorageCode]
    ?? spiderTelemetryBus.getState(pageStorageCode)?.lastCapture
    ?? null;
  const latestPageProgress = stockCode
    ? pageProgressByCode[pageStorageCode] ?? null
    : pageProgressByCode.global ?? null;
  const latestCapturedItem = latestPageProgress?.recentItems.at(-1) ?? latestCapture;
  const traversalLabel = !latestPageProgress
    ? '自动遍历'
    : latestPageProgress.phase === 'limited' || latestPageProgress.coverage.truncated
      ? '覆盖受限'
      : latestPageProgress.storageState === 'error'
        ? '落库失败'
        : latestPageProgress.complete && latestPageProgress.storageState === 'saving'
          ? '数据落库中'
          : latestPageProgress.complete
            ? '遍历完成'
            : latestPageProgress.phase === 'settling'
              ? '动态内容复核'
              : '自动遍历';

  const exportPageSnapshot = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const snapshot = await crawlerApi.getLatestPageSnapshot(pageStorageCode);
      if (!snapshot) return;
      const blob = new Blob(
        [JSON.stringify(snapshot, null, 2)],
        { type: 'application/json;charset=utf-8' },
      );
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `spider-${pageStorageCode}-${snapshot.runId}.json`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (error) {
      useCrawlerStore.getState().setPagePersistence(pageStorageCode, {
        storageState: 'error',
        storageError: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setExporting(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    void crawlerApi.getLatestPageSnapshot(pageStorageCode)
      .then((snapshot) => {
        if (!snapshot || cancelled) return;
        const current = useCrawlerStore.getState().pageProgressByCode[pageStorageCode];
        if (current?.storageState === 'saving') return;
        hydratePageSnapshot(pageStorageCode, snapshot);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [hydratePageSnapshot, pageStorageCode]);

  useEffect(() => {
    return spiderTelemetryBus.subscribe(pageStorageCode, (event) => {
      if (event.type !== 'content-capture' || !event.payload.pageCapture) return;
      setCapturesByCode((current) => ({
        ...current,
        [pageStorageCode]: event.payload.pageCapture as SpiderPageCapture,
      }));
    });
  }, [pageStorageCode, stockCode]);

  useEffect(() => {
    if (!fullscreen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setFullscreen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [fullscreen]);

  useEffect(() => {
    const onTraversalComplete = (event: Event) => {
      const detail = (event as CustomEvent<{ stockCode?: string }>).detail;
      if (detail?.stockCode && stockCode && detail.stockCode !== stockCode) return;
      // 2026-10-24：遍历完成后不再自动收起。小页面上整页遍历 3~4 秒就结束，自动关闭
      // 会让用户几乎看不到结果；全屏右侧的结果卡已经承载结论，退出交给用户手动点。
      if (fullscreen) return;
      window.setTimeout(() => {
        panelRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }, 320);
    };
    window.addEventListener('dsa:spider-traversal-complete', onTraversalComplete);
    return () => window.removeEventListener('dsa:spider-traversal-complete', onTraversalComplete);
  }, [stockCode, fullscreen]);

  useEffect(() => {
    if (typeof forceFullscreen === 'boolean') {
      setFullscreen(forceFullscreen);
    }
  }, [forceFullscreen]);

  useEffect(() => {
    if (fullscreen) {
      openedOnceRef.current = true;
    } else if (openedOnceRef.current) {
      onFullscreenChange?.(false);
    }
  }, [fullscreen, onFullscreenChange]);

  if (!renderInline && !fullscreen) return null;

  if (!enabled) {
    return (
      <div className="mt-1.5 flex items-center gap-1.5 rounded-md border border-border/40 bg-background/35 px-2 py-1 text-[9px] text-muted-text">
        <Bug className="h-3 w-3 opacity-50" />
        {uiText('auto.components.180')}
      </div>
    );
  }

  return (
    <div
      ref={panelRef}
      data-testid="crawler-spider-panel"
      data-theme={visualTheme}
      className={cn(
        'relative mt-1.5 overflow-hidden rounded-md border px-2 py-1.5',
        visualTheme === 'light'
          ? 'border-sky-600/20 bg-[linear-gradient(135deg,rgba(240,249,255,0.92),rgba(236,253,245,0.78))] text-foreground shadow-sm'
          : 'border-sky-500/25 bg-[#080b0c] text-slate-200',
      )}
    >
      <div className="relative z-[1] flex flex-wrap items-center gap-x-2 gap-y-1 text-[9px]">
        <span className="inline-flex items-center gap-1 font-bold text-sky-400">
          <Bug className={`h-3 w-3 ${active ? 'animate-pulse' : ''}`} />
          Crawl4AI
        </span>
        <span className="inline-flex items-center gap-1 rounded border border-sky-500/20 bg-background/65 px-1 py-px text-foreground/80">
          {active ? <Loader2 className="h-3 w-3 animate-spin" /> : phase === 'error' ? (
            <AlertTriangle className="h-3 w-3 text-amber-500" />
          ) : payload ? (
            <CheckCircle2 className="h-3 w-3 text-emerald-500" />
          ) : (
            <Radio className="h-3 w-3" />
          )}
          {active ? uiText('auto.components.181') : phase === 'error' ? uiText('auto.components.182') : payload ? uiText('auto.components.183') : uiText('auto.components.184')}
        </span>
        {payload ? (
          <>
            <span className="font-mono text-foreground/80">
              O {price(liveSnapshot?.open ?? latest?.open)} H {price(liveSnapshot?.high ?? latest?.high)}{' '}
              L {price(liveSnapshot?.low ?? latest?.low)} C {price(liveSnapshot?.close ?? latest?.close)}
            </span>
            <span className="text-muted-text">
              {payload.bars.length} {uiText('auto.components.185')} {timeOf(payload.fetchedAt)}
            </span>
            <span className="rounded border border-emerald-500/20 bg-emerald-500/10 px-1 py-px text-emerald-500">
              {uiText('auto.components.186')}
            </span>
            {liveSnapshot?.renderedDom ? (
              <span className="rounded border border-sky-500/20 bg-sky-500/10 px-1 py-px text-sky-400">
                {uiText('auto.components.187')}
              </span>
            ) : null}
          </>
        ) : state?.error ? (
          <Tooltip content={state.error}>
            <span className="truncate text-amber-500">{state.error}</span>
          </Tooltip>
        ) : (
          <span className="text-muted-text">{uiText('auto.components.188')}</span>
        )}
        <Tooltip content={uiText('auto.components.189')} className="ml-auto">
          <button
            type="button"
            data-testid="spider-fullscreen-open"
            aria-label={uiText('auto.components.189')}
            onClick={() => setFullscreen(true)}
            className="inline-flex h-5 w-5 items-center justify-center rounded border border-sky-500/25 bg-background/60 text-sky-400 transition hover:border-sky-400/60 hover:text-sky-300"
          >
            <Maximize2 className="h-3 w-3" />
          </button>
        </Tooltip>
      </div>
      {!fullscreen ? (
        <div
          data-testid={active ? 'crawler-spider-effect' : undefined}
          className="relative mt-1 overflow-hidden rounded border border-emerald-400/15 bg-[radial-gradient(circle_at_28%_40%,rgba(72,215,166,0.08),transparent_55%)]"
        >
          <PromptSpiderCanvas
            events={spiderEvents}
            active={active}
            stockCode={stockCode}
            theme={visualTheme}
            config={runtimeConfig}
            onEvent={onEvent}
          />
        </div>
      ) : null}
      {payload ? (
        <div className="relative z-[1] mt-1 flex flex-wrap gap-x-2 gap-y-0.5 font-mono text-[8px] text-muted-text">
          <span>MA5 {price(indicators?.ma?.ma5)}</span>
          <span>MACD {indicators?.macd?.status ?? '--'}</span>
          <span>RSI {indicators?.rsi?.value?.toFixed(2) ?? '--'}</span>
          <span>KDJ K {indicators?.kdj?.k?.toFixed(2) ?? '--'}</span>
          <span>BOLL {indicators?.boll?.widthPct?.toFixed(2) ?? '--'}%</span>
          <span>ATR {indicators?.atrPct?.toFixed(2) ?? '--'}%</span>
          <span>DOM {payload.dataQuality.domNodes ?? 0}</span>
          <span>XHR {payload.dataQuality.asyncRequests ?? 0}</span>
          {payload.domArtifact ? <span>{uiText('auto.components.190')}</span> : null}
          <span className="ml-auto opacity-70">{`#${payload.checksum.slice(0, 10)}`}</span>
        </div>
      ) : null}
      {latestPageProgress ? (
        <div
          data-testid="crawler-page-capture-summary"
          className="relative z-[1] mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[8px] text-muted-text"
        >
          <span>{traversalLabel}</span>
          <span>{uiText('auto.components.191')} {latestPageProgress.itemCount} {uiText('auto.components.192')}</span>
          <span>{uiText('auto.components.193')} {latestPageProgress.persistedItems} {uiText('auto.components.192')}</span>
          <span>
            {uiText('auto.components.194')} {String(latestPageProgress.coverage.visitedSegments ?? 0)}/
            {String(latestPageProgress.coverage.totalSegments ?? 0)} {uiText('auto.components.195')}
          </span>
          {latestPageProgress.coverage.scrollContainers ? (
            <span>{uiText('auto.components.196')} {String(latestPageProgress.coverage.scrollContainers)}</span>
          ) : null}
          {latestPageProgress.storageState === 'error' ? (
            <Tooltip content={latestPageProgress.storageError || uiText('auto.components.2476')}>
              <span className="text-amber-500">{uiText('auto.components.197')}</span>
            </Tooltip>
          ) : null}
        </div>
      ) : null}
      {latestCapturedItem ? (
        <div
          data-testid="crawler-page-capture"
          data-capture-id={latestCapturedItem.id}
          className="relative z-[1] mt-1 flex min-w-0 items-center gap-1 rounded border border-cyan-500/20 bg-cyan-500/5 px-1.5 py-1 text-[8px] text-muted-text"
        >
          <Target className="h-2.5 w-2.5 shrink-0 text-cyan-600 dark:text-cyan-400" />
          <span className="shrink-0 font-semibold text-cyan-700 dark:text-cyan-400">
            {uiText('auto.components.198')} {latestCapturedItem.element?.tag ?? '--'}
          </span>
          <span className="min-w-0 truncate">
            {latestCapturedItem.element?.text || latestCapturedItem.element?.ariaLabel || latestCapturedItem.reason || '--'}
          </span>
          <span className="ml-auto shrink-0 font-mono">
            {Math.round(latestCapturedItem.point.x)},{Math.round(latestCapturedItem.point.y)}
          </span>
        </div>
      ) : null}
      {fullscreen && typeof document !== 'undefined' ? createPortal(
        <div
          data-testid="spider-fullscreen"
          role="dialog"
          aria-modal="true"
          aria-label={uiText('auto.components.199')}
          data-theme={visualTheme}
          data-overlay="entire-page"
          className={cn(
            'pointer-events-none fixed inset-0 z-[160] overflow-hidden bg-transparent text-foreground',
            visualTheme === 'dark' && 'text-slate-100',
          )}
        >
          <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_45%,transparent_20%,rgba(0,0,0,0.08)_100%)] dark:bg-[radial-gradient(circle_at_50%_45%,transparent_28%,rgba(0,0,0,0.24)_100%)]" />
          <div
            className={cn(
              'pointer-events-auto absolute inset-x-0 top-0 z-20 flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-2 text-[10px] backdrop-blur-[2px]',
              visualTheme === 'light'
                ? 'border-emerald-700/15 bg-background/80'
                : 'border-emerald-400/20 bg-[#07100e]/80',
            )}
          >
            <span className="inline-flex items-center gap-1 font-bold text-emerald-600 dark:text-emerald-400">
              <Bug className="h-4 w-4" />
              Crawl4AI
            </span>
            <span
              data-testid="spider-auto-traversal-status"
              className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400"
            >
              <ScanLine className="h-3.5 w-3.5" />
              {traversalLabel}{' '}
              {Math.round((latestPageProgress?.progress ?? 0) * 100)}% ·{' '}
              {latestPageProgress?.itemCount ?? 0} {uiText('auto.components.200')}{' '}
              {latestPageProgress?.persistedItems ?? 0} {uiText('auto.components.192')}
            </span>
            <Tooltip content={uiText('auto.components.201')}>
              <button
                type="button"
                data-testid="spider-page-export"
                aria-label={uiText('auto.components.202')}
                disabled={exporting || !latestPageProgress?.persistedItems}
                onClick={() => void exportPageSnapshot()}
                className="inline-flex h-8 w-8 items-center justify-center rounded border border-border/60 text-muted-text hover:border-cyan-400/50 hover:text-cyan-400 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {exporting
                  ? <Loader2 className="h-4 w-4 animate-spin" />
                  : <Download className="h-4 w-4" />}
              </button>
            </Tooltip>
            <Tooltip content={visualTheme === 'light' ? uiText('auto.components.2477') : uiText('auto.components.2478')}>
              <button
                type="button"
                data-testid="spider-fullscreen-theme"
                aria-label={visualTheme === 'light' ? uiText('auto.components.2477') : uiText('auto.components.2478')}
                onClick={() => setTheme(visualTheme === 'light' ? 'dark' : 'light')}
                className="ml-auto inline-flex h-8 w-8 items-center justify-center rounded border border-border/60 text-muted-text hover:border-sky-400/50 hover:text-foreground"
              >
                {visualTheme === 'light' ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
              </button>
            </Tooltip>
            <Tooltip content={uiText('auto.components.203')}>
              <button
                type="button"
                data-testid="spider-fullscreen-close"
                aria-label={uiText('auto.components.203')}
                onClick={() => setFullscreen(false)}
                className="inline-flex h-8 w-8 items-center justify-center rounded border border-border/60 text-muted-text hover:border-fuchsia-400/50 hover:text-fuchsia-300"
              >
                <X className="h-4 w-4" />
              </button>
            </Tooltip>
          </div>
          <div className="absolute inset-0 z-10">
            <PromptSpiderCanvas
              events={spiderEvents}
              active={spiderActive}
              stockCode={stockCode}
              mode="fullscreen"
              theme={visualTheme}
              config={runtimeConfig}
              interactive={false}
              onEvent={onEvent}
            />
          </div>
          <div className="pointer-events-auto absolute bottom-3 right-3 top-14 z-30 flex items-start overflow-hidden">
            <SpiderCrawlSummary key={stockCode ?? 'global'} stockCode={stockCode} />
          </div>
        </div>,
        document.body,
      ) : null}
    </div>
  );
};

