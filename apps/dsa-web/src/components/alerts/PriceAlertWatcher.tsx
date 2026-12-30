import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { BellRing, Info, VolumeX, X } from 'lucide-react';

import { alertsApi } from '../../api/alerts';
import type { AlertTriggerItem } from '../../types/alerts';
import { ALERT_POPUPS_CLEARED_EVENT, readAlertPopupEnabled } from '../../utils/persistedFlag';
import { pollIntervalMs } from '../../utils/realtime';
import { Button } from '../common/Button';
import { uiText } from '../../i18n/translate';

/** 轮询间隔：后台 worker 本身按分钟级评测，这里 20 秒拉一次足够「及时」又不打扰服务。 */
const DEFAULT_POLL_MS = 20_000;
/** 同屏最多堆叠的提醒数，其余静默丢弃（避免一次性刷屏）。 */
const MAX_STACK = 3;
/** 单条提醒自动收起时间。 */
const AUTO_DISMISS_MS = 30_000;
/** 静音时长（点击「静音 30 分钟」后不再弹窗，但仍继续跟进游标）。 */
const MUTE_MS = 30 * 60 * 1000;
const SEEN_KEY = 'price-alert-watcher-last-id';
const MUTE_KEY = 'price-alert-watcher-muted-until';
/** 只弹「个股实时价」类信号：组合风控 / 大盘红绿灯等由各自面板负责，避免弹窗混杂。 */
const POPUP_DATA_SOURCE = 'realtime_quote';

const readNumber = (key: string): number => {
  try {
    const raw = window.localStorage.getItem(key);
    const value = Number(raw);
    return Number.isFinite(value) ? value : 0;
  } catch {
    return 0;
  }
};

const writeNumber = (key: string, value: number) => {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    /* 隐身模式等场景忽略 */
  }
};

/** 从触发原因里取个股中文名（关键价位规则的文案形如「先导智能（300450）…」）。 */
const stockNameOf = (trigger: AlertTriggerItem): string => {
  const reason = String(trigger.reason || '');
  const matched = reason.match(/([\u4e00-\u9fa5A-Za-z0-9*]+)\s*[（(]\s*([0-9]{6})\s*[)）]/);
  if (matched && matched[2] === trigger.target) return matched[1];
  return '';
};

const fmtNumber = (value?: number | null, digits = 2): string =>
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--';

const fmtTime = (value?: string | null): string => {
  const text = String(value || '');
  if (!text) return '';
  const parsed = new Date(text);
  if (Number.isNaN(parsed.getTime())) return text.slice(11, 19);
  return parsed.toLocaleTimeString('zh-CN', { hour12: false });
};

/**
 * 智能提醒弹窗守护：轮询告警触发，把**新的个股价位信号**以醒目弹窗推给用户。
 *
 * 免打扰设计（对应需求「准确无遗漏、不频繁打扰」）：
 *   - 首屏只记游标不弹历史，避免打开页面时一次性刷出一屏旧提醒；
 *   - 按触发 id 递增去重，同一条只弹一次（后台另有冷却与指纹抑制重复触发）；
 *   - 页面隐藏时不打扰；同屏最多 MAX_STACK 条，单条 30 秒自动收起；
 *   - 可一键「静音 30 分钟」，静音期间仍推进游标，恢复后不会补弹旧提醒。
 */
export const PriceAlertWatcher: React.FC<{ pollMs?: number }> = ({ pollMs }) => {
  // 显式传入的节奏（含测试）原样使用；默认节奏按盘中/收盘后自适应
  const resolvedPollMs = pollMs ?? pollIntervalMs(DEFAULT_POLL_MS, 60_000);
  const [queue, setQueue] = useState<AlertTriggerItem[]>([]);
  const [muted, setMuted] = useState<boolean>(() => readNumber(MUTE_KEY) > Date.now());
  const lastIdRef = useRef<number>(readNumber(SEEN_KEY));
  const initializedRef = useRef(false);

  const push = useCallback((trigger: AlertTriggerItem) => {
    setQueue((prev) => {
      if (prev.some((item) => item.id === trigger.id)) return prev;
      return [...prev, trigger].slice(-MAX_STACK);
    });
  }, []);

  useEffect(() => {
    let alive = true;

    const poll = async () => {
      try {
        const response = await alertsApi.listTriggers({ page: 1, pageSize: 20 });
        if (!alive) return;
        const items = [...(response.items || [])].sort((a, b) => a.id - b.id);
        const newest = items.length ? items[items.length - 1].id : lastIdRef.current;
        if (!initializedRef.current) {
          // 首屏只对齐游标：历史提醒已在「告警中心」里，不重复弹
          initializedRef.current = true;
          lastIdRef.current = Math.max(lastIdRef.current, newest);
          writeNumber(SEEN_KEY, lastIdRef.current);
          return;
        }
        const fresh = items.filter(
          (item) => item.id > lastIdRef.current && item.dataSource === POPUP_DATA_SOURCE,
        );
        if (!fresh.length) return;
        lastIdRef.current = Math.max(lastIdRef.current, newest);
        writeNumber(SEEN_KEY, lastIdRef.current);
        // 预警弹窗总开关关闭：游标照常前进（不补弹旧提醒），仅不弹浮窗
        if (!readAlertPopupEnabled()) return;
        if (Date.now() < readNumber(MUTE_KEY)) return;
        fresh.forEach(push);
      } catch {
        /* 提醒链路失败不打扰主流程：下一轮继续 */
      }
    };

    void poll();
    // 页面隐藏时跳过本轮，但计时继续顺延（隐藏页面不发请求）
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      timer = window.setTimeout(() => {
        if (!document.hidden) void poll();
        schedule();
      }, resolvedPollMs);
    };
    schedule();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [resolvedPollMs, push]);

  // 页眉关闭「预警弹窗」总开关时，立即收起已展示的提醒卡片
  useEffect(() => {
    const handleCleared = () => setQueue([]);
    window.addEventListener(ALERT_POPUPS_CLEARED_EVENT, handleCleared);
    return () => window.removeEventListener(ALERT_POPUPS_CLEARED_EVENT, handleCleared);
  }, []);

  useEffect(() => {
    if (!queue.length) return;
    const timer = window.setTimeout(
      () => setQueue((prev) => prev.slice(1)),
      AUTO_DISMISS_MS,
    );
    return () => window.clearTimeout(timer);
  }, [queue]);

  // 静音到点自动解除（避免一直显示「已静音」）
  useEffect(() => {
    if (!muted) return;
    const remaining = Math.max(0, readNumber(MUTE_KEY) - Date.now());
    const timer = window.setTimeout(() => setMuted(false), remaining);
    return () => window.clearTimeout(timer);
  }, [muted]);

  const mute = useCallback(() => {
    const until = Date.now() + MUTE_MS;
    setMuted(true);
    writeNumber(MUTE_KEY, until);
    setQueue([]);
  }, []);

  if (!queue.length) return null;

  return (
    <div
      data-testid="price-alert-popup"
      className="pointer-events-none fixed right-3 top-3 z-[calc(var(--z-toast)+10)] flex w-[min(92vw,26rem)] flex-col gap-2"
    >
      {queue.map((trigger) => {
        const name = stockNameOf(trigger);
        return (
          <div
            key={trigger.id}
            role="alert"
            className="pointer-events-auto overflow-hidden rounded-xl border-2 border-warning/60 bg-card/98 shadow-2xl ring-1 ring-warning/20 backdrop-blur"
          >
            <div className="flex items-center gap-2 border-b border-warning/30 bg-warning/15 px-3 py-2">
              <BellRing className="h-4 w-4 shrink-0 text-warning" />
              <span className="text-sm font-bold text-foreground">
                {name ? `${name} ${trigger.target}` : trigger.target}
              </span>
              <span className="font-mono text-xs font-semibold text-warning">
                {uiText('auto.components.25')} {fmtNumber(trigger.observedValue)}
              </span>
              {trigger.threshold != null ? (
                <span className="ml-auto font-mono text-labelToken text-muted-text">
                  {uiText('auto.components.26')} {fmtNumber(trigger.threshold)}
                </span>
              ) : null}
            </div>
            <div className="space-y-2 px-3 py-2">
              <p className="text-xs leading-5 text-secondary-text">{trigger.reason || uiText('auto.components.27')}</p>
              <div className="flex flex-wrap items-center gap-2 text-labelToken text-muted-text">
                <span className="flex items-center gap-1">
                  <Info className="h-3 w-3" />
                  {trigger.dataTimestamp ? `${fmtTime(trigger.dataTimestamp)} 行情` : uiText('auto.components.28')}
                </span>
                <span>{uiText('auto.components.29')} {fmtTime(trigger.triggeredAt) || '--'}</span>
              </div>
            </div>
            <div className="flex items-center justify-end gap-2 border-t border-border/50 px-3 py-2">
              <Button size="xsm" variant="ghost" onClick={mute}>
                <VolumeX className="mr-1 h-3.5 w-3.5" /> {uiText('auto.components.30')}
              </Button>
              <Button
                size="xsm"
                variant="secondary"
                onClick={() => setQueue((prev) => prev.filter((item) => item.id !== trigger.id))}
              >
                <X className="mr-1 h-3.5 w-3.5" /> {uiText('auto.components.31')}
              </Button>
            </div>
          </div>
        );
      })}
      {muted ? (
        <div className="pointer-events-auto self-end rounded-md border border-border/50 bg-background/85 px-2 py-1 text-right text-labelToken text-muted-text">
          {uiText('auto.components.32')}
        </div>
      ) : null}
    </div>
  );
};

export default PriceAlertWatcher;
