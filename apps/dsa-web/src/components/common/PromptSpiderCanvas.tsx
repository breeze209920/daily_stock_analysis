import React, { useEffect, useRef } from 'react';
import {
  SpiderSimulation,
  drawPromptSpiderFrame,
  normalizeSpiderConfig,
  spiderEventPositions,
  type SpiderCrawlEvent,
  type SpiderDisplayMode,
  type SpiderMotionEvent,
  type SpiderRenderTheme,
  type SpiderRuntimeConfig,
} from './promptSpiderEngine';
import {
  capturePageContentAt,
  collectVisiblePageCapturePoints,
  createSpiderPageSnapshot,
  SpiderPageContentScanner,
  spiderPageContentSignature,
  type SpiderPageCapture,
  type SpiderPageSnapshot,
} from './spiderPageCapture';
import { SpiderAutoTraversal, type SpiderTraversalPosition } from './spiderAutoTraversal';
import { persistSpiderSnapshot } from './spiderPersistence';
import {
  spiderTelemetryBus,
  type SpiderTelemetryEvent,
  type SpiderTelemetryPayload,
} from './spiderTelemetry';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { uiText } from '../../i18n/translate';

export interface PromptSpiderCanvasProps {
  events: SpiderCrawlEvent[];
  active: boolean;
  stockCode?: string;
  mode?: SpiderDisplayMode;
  theme?: SpiderRenderTheme;
  config?: Partial<SpiderRuntimeConfig> | null;
  interactive?: boolean;
  className?: string;
  onEvent?: (event: SpiderTelemetryEvent) => void;
}

const telemetryTypeForMotion = (
  event: SpiderMotionEvent,
): SpiderTelemetryEvent['type'] => {
  if (event.type === 'crawl-target') return 'trigger';
  return event.type;
};

const telemetryPayloadForMotion = (
  event: SpiderMotionEvent,
  simulation: SpiderSimulation,
): SpiderTelemetryPayload => ({
  position: { ...simulation.position },
  velocity: { ...simulation.velocity },
  facing: simulation.facing,
  action: simulation.action,
  webTension: simulation.snapshot().webTension,
  triggerCount: simulation.triggerCount,
  graspCount: simulation.graspCount,
  lastGrasp: simulation.lastGrasp,
  success: event.success,
  source: event.source,
  message: event.message,
});

export const PromptSpiderCanvas: React.FC<PromptSpiderCanvasProps> = ({
  events,
  active,
  stockCode = '',
  mode = 'local',
  theme = 'dark',
  config,
  interactive = true,
  className = '',
  onEvent,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const simulationRef = useRef<SpiderSimulation | null>(null);
  const eventsRef = useRef(events);
  const activeRef = useRef(active);
  const modeRef = useRef(mode);
  const themeRef = useRef(theme);
  const configRef = useRef(normalizeSpiderConfig(config));
  const stockCodeRef = useRef(stockCode);
  const onEventRef = useRef(onEvent);
  const captureSequenceRef = useRef(0);
  const persistenceQueueRef = useRef<Promise<void>>(Promise.resolve());
  const traversalRunRef = useRef(0);

  useEffect(() => {
    eventsRef.current = events;
    activeRef.current = active;
    modeRef.current = mode;
    themeRef.current = theme;
    configRef.current = normalizeSpiderConfig(config);
    stockCodeRef.current = stockCode;
    onEventRef.current = onEvent;
    simulationRef.current?.setConfig(config);
  }, [active, config, events, mode, onEvent, stockCode, theme]);

  const emitMotionEvents = (
    simulation: SpiderSimulation,
    motionEvents: SpiderMotionEvent[],
    currentMode: SpiderDisplayMode,
  ) => {
    for (const motionEvent of motionEvents) {
      const telemetry = spiderTelemetryBus.publish({
        stockCode: stockCodeRef.current,
        type: telemetryTypeForMotion(motionEvent),
        mode: currentMode,
        payload: telemetryPayloadForMotion(motionEvent, simulation),
      });
      onEventRef.current?.(telemetry);
      if (
        currentMode === 'fullscreen'
        && motionEvent.type === 'grasp-commit'
        && motionEvent.success
      ) {
        const capturePoint = motionEvent.point ?? simulation.lastGrasp?.target;
        if (capturePoint) {
          const pageCapture = capturePageContentAt(capturePoint);
          captureSequenceRef.current += 1;
          const captureTelemetry = spiderTelemetryBus.publish({
            stockCode: stockCodeRef.current,
            type: 'content-capture',
            mode: currentMode,
            payload: {
              ...telemetryPayloadForMotion(motionEvent, simulation),
              pageCapture,
              capturedCount: captureSequenceRef.current,
            },
          });
          onEventRef.current?.(captureTelemetry);
        }
      }
    }
  };

  const emitPageSnapshot = (snapshot: SpiderPageSnapshot) => {
    const telemetry = spiderTelemetryBus.publish({
      stockCode: stockCodeRef.current,
      type: 'page-snapshot',
      mode: modeRef.current,
      payload: {
        pageSnapshot: snapshot,
        capturedCount: snapshot.items.length,
        message: snapshot.complete ? 'page-traversal-complete' : 'page-traversal-running',
      },
    });
    useCrawlerStore
      .getState()
      .ingestPageSnapshot(stockCodeRef.current || 'global', snapshot);
    onEventRef.current?.(telemetry);
  };

  const queuePageSnapshotPersistence = (
    snapshot: SpiderPageSnapshot,
    newItems: SpiderPageCapture[],
    onSettled?: (success: boolean) => void,
  ) => {
    const code = stockCodeRef.current || 'global';
    const persist = async () => {
      useCrawlerStore.getState().setPagePersistence(code, {
        storageState: 'saving',
        storageError: null,
      });
      try {
        // 后端按 itemKey 合并分片；这里按 500 条切分，避免大页面单请求过重。
        const outcome = await persistSpiderSnapshot({
          stock_code: code,
          run_id: snapshot.runId || snapshot.id,
          page_url: snapshot.pageUrl,
          page_title: snapshot.pageTitle,
          round: snapshot.round,
          progress: snapshot.progress,
          complete: snapshot.complete,
          candidate_count: snapshot.candidateCount,
          visited_segments: snapshot.segmentIndex + 1,
          total_segments: snapshot.totalSegments,
          coverage: snapshot.coverage ?? {},
          items: newItems as unknown as Array<Record<string, unknown>>,
          page_key: snapshot.pageUrl || '__page__',
          depth: 0,
          link_count: 0,
          status: 'ok',
        }, {
          chunkSize: 500,
          attempts: 4,
          baseDelayMs: 400,
        });
        useCrawlerStore.getState().setPagePersistence(code, {
          persistedItems: outcome.itemCount,
          storageState: 'saved',
          storageError: null,
          complete: snapshot.complete,
        });
        onSettled?.(true);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        useCrawlerStore.getState().setPagePersistence(code, {
          storageState: 'error',
          storageError: message,
        });
        onSettled?.(false);
      }
    };
    persistenceQueueRef.current = persistenceQueueRef.current
      .catch(() => undefined)
      .then(persist);
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return;
    const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    let frame = 0;
    let disposed = false;
    let lastFrame = performance.now();
    let lastPositionPush = -Infinity;
    let lastCaptureTargetScan = -Infinity;
    let captureTargets: Array<{ x: number; y: number }> = [];
    let autoTraversal: SpiderAutoTraversal | null = null;
    // 全页扫描按帧切片推进；未完成时不再 consume 新的滚动目标，避免重复扫描。
    let pendingScan: {
      scanner: SpiderPageContentScanner;
      traversal: SpiderTraversalPosition;
    } | null = null;
    const traversalRound = 1;
    let traversalRunId = '';
    let completionDispatched = false;
    const collectedPageItems = new Map<string, SpiderPageCapture>();
    const started = performance.now();
    const initialWidth = Math.max(260, canvas.clientWidth || 360);
    const initialHeight = modeRef.current === 'fullscreen'
      ? Math.max(320, canvas.clientHeight || window.innerHeight)
      : 108;
    simulationRef.current = new SpiderSimulation(
      initialWidth,
      initialHeight,
      configRef.current,
      { reducedMotion, seed: 13 + stockCodeRef.current.length * 17 },
    );

    const resize = () => {
      const width = Math.max(260, canvas.clientWidth || 360);
      const height = modeRef.current === 'fullscreen'
        ? Math.max(320, canvas.clientHeight || window.innerHeight)
        : 108;
      const dpr = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
      if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
      }
      const simulation = simulationRef.current;
      if (
        simulation
        && (Math.abs(simulation.bounds.width - width) > 1 || Math.abs(simulation.bounds.height - height) > 1)
      ) {
        simulation.resize(width, height);
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return null;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { ctx, width, height };
    };

    const render = (now: number) => {
      if (disposed) return;
      const surface = resize();
      const simulation = simulationRef.current;
      if (surface && simulation) {
        const dt = Math.min(0.04, Math.max(0, (now - lastFrame) / 1000));
        lastFrame = now;
        simulation.setActive(activeRef.current);
        simulation.setConfig(configRef.current);
        if (modeRef.current === 'fullscreen' && activeRef.current) {
          if (!autoTraversal) {
            traversalRunRef.current += 1;
            traversalRunId = `${stockCodeRef.current || 'page'}-${Date.now()}-${traversalRunRef.current}`;
            autoTraversal = new SpiderAutoTraversal(document, window);
            autoTraversal.setCrawlSpeed(configRef.current.crawlSpeed);
            autoTraversal.begin(now);
          }
          autoTraversal?.setCrawlSpeed(configRef.current.crawlSpeed);
          if (!pendingScan) {
            const traversal = autoTraversal?.consume(now);
            if (traversal) {
              pendingScan = {
                scanner: new SpiderPageContentScanner(document, 20000),
                traversal,
              };
            }
          }
          if (pendingScan) {
            const finished = pendingScan.scanner.runBatch(6, 800);
            if (finished) {
              const { scanner, traversal } = pendingScan;
              pendingScan = null;
              const scan = scanner.result();
              const newItems: SpiderPageCapture[] = [];
              for (const capture of scan.items) {
                const itemKey = capture.itemKey || capture.id;
                const previous = collectedPageItems.get(itemKey);
                const comparable = JSON.stringify({
                  text: capture.element?.text,
                  ariaLabel: capture.element?.ariaLabel,
                  testId: capture.element?.testId,
                  attributes: capture.element?.attributes,
                });
                const previousComparable = previous
                  ? JSON.stringify({
                    text: previous.element?.text,
                    ariaLabel: previous.element?.ariaLabel,
                    testId: previous.element?.testId,
                    attributes: previous.element?.attributes,
                  })
                  : '';
                if (previous && previousComparable === comparable) continue;
                collectedPageItems.set(itemKey, capture);
                newItems.push(capture);
              }
              const contentSignature = spiderPageContentSignature(
                [...collectedPageItems.values()],
              );
              const advanced = autoTraversal?.advance(now, contentSignature);
              const position = advanced ?? autoTraversal?.position(traversal.complete) ?? traversal;
              const snapshot = createSpiderPageSnapshot({
                runId: traversalRunId,
                items: newItems,
                itemCount: collectedPageItems.size,
                candidateCount: Math.max(scan.candidateCount, collectedPageItems.size),
                complete: position.complete,
                progress: position.progress,
                segmentIndex: traversal.index,
                totalSegments: position.total,
                round: traversalRound,
                doc: document,
                coverage: {
                  ...position.coverage,
                  rootsScanned: scan.rootsScanned,
                  shadowRoots: scan.shadowRoots,
                  sameOriginFrames: scan.sameOriginFrames,
                  scanTruncated: scan.truncated,
                },
                truncated: scan.truncated,
                rootsScanned: scan.rootsScanned,
              });
              emitPageSnapshot(snapshot);
              queuePageSnapshotPersistence(snapshot, newItems, (stored) => {
                if (!position.complete || completionDispatched) return;
                if (!stored) return;
                completionDispatched = true;
                autoTraversal?.restore();
                const persistedItems = useCrawlerStore
                  .getState()
                  .pageProgressByCode[stockCodeRef.current || 'global']?.persistedItems ?? 0;
                window.dispatchEvent(new CustomEvent('dsa:spider-traversal-complete', {
                  detail: {
                    stockCode: stockCodeRef.current,
                    itemCount: persistedItems,
                    progress: 100,
                  },
                }));
              });
            }
            // !finished：扫描未完，先把当前帧交还给渲染循环，下一帧继续。
          }
        }
        if (
          modeRef.current === 'fullscreen'
          && activeRef.current
          && now - lastCaptureTargetScan >= 450
        ) {
          captureTargets = collectVisiblePageCapturePoints();
          lastCaptureTargetScan = now;
        }
        simulation.setExternalTargets(
          activeRef.current
            ? [
              ...spiderEventPositions(eventsRef.current, surface.width, surface.height),
              ...(modeRef.current === 'fullscreen' ? captureTargets : []),
            ]
            : [],
          modeRef.current === 'fullscreen' ? captureTargets : [],
        );
        const snapshot = simulation.step(dt, now);
        emitMotionEvents(simulation, simulation.drainEvents(), modeRef.current);
        if (now - lastPositionPush >= 12) {
          const telemetry = spiderTelemetryBus.publish({
            stockCode: stockCodeRef.current,
            type: 'position',
            mode: modeRef.current,
            payload: {
              position: snapshot.position,
              velocity: snapshot.velocity,
              facing: snapshot.facing,
              action: snapshot.action,
              webTension: snapshot.webTension,
              triggerCount: snapshot.triggerCount,
              graspCount: snapshot.graspCount,
              lastGrasp: snapshot.lastGrasp,
            },
          });
          onEventRef.current?.(telemetry);
          lastPositionPush = now;
        }
        drawPromptSpiderFrame(
          surface.ctx,
          surface.width,
          surface.height,
          reducedMotion ? 0 : (now - started) / 1000,
          eventsRef.current,
          activeRef.current,
          reducedMotion,
          simulation,
          themeRef.current,
        );
      }
      if (!reducedMotion) frame = requestAnimationFrame(render);
    };

    render(performance.now());
    const reducedMotionTimer = reducedMotion
      ? window.setInterval(() => render(performance.now()), 120)
      : 0;
    const observer = typeof ResizeObserver !== 'undefined'
      ? new ResizeObserver(() => render(performance.now()))
      : null;
    observer?.observe(canvas);
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible' && !reducedMotion) {
        lastFrame = performance.now();
        if (!frame) frame = requestAnimationFrame(render);
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      disposed = true;
      if (frame) cancelAnimationFrame(frame);
      if (reducedMotionTimer) window.clearInterval(reducedMotionTimer);
      autoTraversal?.restore();
      observer?.disconnect();
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [stockCode]);

  const triggerAt = (x: number, y: number) => {
    const simulation = simulationRef.current;
    if (!simulation || !interactive) return;
    const now = performance.now();
    if (simulation.triggerGrasp({ x, y }, now, 'pointer')) {
      emitMotionEvents(simulation, simulation.drainEvents(), modeRef.current);
    }
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    triggerAt(event.clientX - rect.left, event.clientY - rect.top);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLCanvasElement>) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    const simulation = simulationRef.current;
    if (!simulation) return;
    triggerAt(simulation.bounds.width * 0.5, simulation.bounds.height * 0.5);
  };

  return (
    <canvas
      ref={canvasRef}
      data-testid="prompt-spider-canvas"
      data-mode={mode}
      data-theme={theme}
      data-auto-traversal={mode === 'fullscreen' ? 'true' : 'false'}
      tabIndex={interactive ? 0 : -1}
      onPointerDown={interactive ? handlePointerDown : undefined}
      onKeyDown={interactive ? handleKeyDown : undefined}
      className={`block w-full touch-none outline-none ${
        mode === 'fullscreen' ? 'h-full min-h-[320px]' : 'h-[108px]'
      } ${interactive ? 'cursor-crosshair' : ''} ${className}`}
      aria-label={mode === 'fullscreen'
        ? uiText('auto.components.2501')
        : uiText('auto.components.2502')}
    />
  );
};
