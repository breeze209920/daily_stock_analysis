import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';

import {
  BADGE_STYLE,
  TYPE_LABEL,
  type AlertLogItem,
} from '../../components/history/StockBarAlertLogs';
import { AppMessage } from '../../components/common/Message';
import { uiText } from '../../i18n/translate';
import { useAlertLogStore } from '../../stores/alertLogStore';
import {
  buildAlertDigest,
  summarizeAlertSeverities,
} from '../../utils/alertDigest';
import {
  ALERT_POPUPS_CLEARED_EVENT,
  readAlertPopupEnabled,
  readHeaderLogVisible,
  writeAlertPopupEnabled,
  writeHeaderLogVisible,
} from '../../utils/persistedFlag';

/**
 * 首页页眉「今日风控预警日志」滚动条。
 *
 * 从个股栏拆除后，日志数据仍由全局 alertLogStore 统一维护（个股栏盯盘、资金管理
 * 共写同一份）。本组件只读 store，并把横向滚动字幕放在页眉右侧空位：
 *   - 无日志时不占位，页眉保持干净；
 *   - 单行匀速滚动，悬停/聚焦暂停，减少动效偏好下退化为可拖动的静态文本；
 *   - 点击任一条预备副本外的条目即可打开该股控制台（与个股栏原行为一致）。
 */

/** 滚动速度约 46px/秒，与「交易五律」字幕一致；最慢一圈 18 秒。 */
const SCROLL_SPEED_PX_PER_SEC = 46;
const MIN_LOOP_SECONDS = 18;

const fmtMoney = (value?: number) =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}`
    : '';

const fmtPct = (value?: number) =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
    : '';

export interface HeaderAlertTickerProps {
  /** 点击日志条目：打开该股控制台详情 */
  onSelectLog?: (log: AlertLogItem) => void;
  className?: string;
}

export const HeaderAlertTicker: React.FC<HeaderAlertTickerProps> = ({ onSelectLog, className = '' }) => {
  const logs = useAlertLogStore((s) => s.logs);
  const clearLogs = useAlertLogStore((s) => s.clearLogs);
  const measureRef = useRef<HTMLDivElement | null>(null);
  const [loopSeconds, setLoopSeconds] = useState(MIN_LOOP_SECONDS);
  // 预警弹窗总开关：localStorage 记忆，默认弹出；关闭后拦截全部带 alert 标记的预警浮窗（只控弹窗，不控日志条）
  const [alertPopupEnabled, setAlertPopupEnabled] = useState<boolean>(() => readAlertPopupEnabled());
  // 页眉日志滚动条：默认折叠为严重度摘要，展开状态单独记忆
  const [logsVisible, setLogsVisible] = useState<boolean>(() => readHeaderLogVisible());

  const toggleAlertPopup = () => {
    const next = !alertPopupEnabled;
    setAlertPopupEnabled(next);
    writeAlertPopupEnabled(next);
    // 关闭时立即清掉屏幕上现存的所有预警浮窗，不必等自动消失；操作反馈类提示保留
    if (!next) {
      AppMessage.destroyAlerts();
      // 通知自绘浮窗（如 PriceAlertWatcher 智能提醒）同步收起
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event(ALERT_POPUPS_CLEARED_EVENT));
      }
    }
  };

  const toggleLogsVisible = () => {
    const next = !logsVisible;
    setLogsVisible(next);
    writeHeaderLogVisible(next);
  };

  // 按真实内容宽度反推时长：日志条数变化时阅读速度保持一致。
  useEffect(() => {
    const group = measureRef.current;
    if (!group) return undefined;

    const measure = () => {
      const width = group.scrollWidth;
      if (width <= 0) return;
      const seconds = Math.max(MIN_LOOP_SECONDS, width / SCROLL_SPEED_PX_PER_SEC);
      setLoopSeconds((prev) => (Math.abs(prev - seconds) < 0.5 ? prev : seconds));
    };

    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(group);
    return () => observer.disconnect();
  }, [logs, logsVisible]);

  // 频率治理：同一只股票 + 同一类型的重复提醒合并为一条，并按严重度（严重 → 关注 → 提示）排序
  const digest = useMemo(() => buildAlertDigest(logs.slice(0, 60)), [logs]);
  const visibleGroups = useMemo(() => digest.slice(0, 20), [digest]);
  const severitySummary = useMemo(() => summarizeAlertSeverities(logs), [logs]);

  // 预警弹窗总开关：常驻显示（无日志时也在），否则清空日志后无法再切回
  const alertPopupToggle = (
    <button
      type="button"
      data-testid="alert-popup-toggle"
      aria-pressed={alertPopupEnabled}
      aria-label={alertPopupEnabled ? '预警弹窗：弹出中，点击关闭' : '预警弹窗：已关闭，点击开启'}
      data-tooltip={
        alertPopupEnabled
          ? '预警弹窗：开启中（覆盖 LH / 入场 / 离场 / 目标价等全部预警浮窗，不影响预警日志），点击关闭'
          : '预警弹窗：已关闭（预警日志仍照常记录），点击开启'
      }
      onClick={toggleAlertPopup}
      className={`flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 text-caption font-semibold transition-colors ${
        alertPopupEnabled
          ? 'border-primary/40 bg-primary/10 text-primary hover:bg-primary/20'
          : 'border-border/50 bg-background/60 text-muted-text hover:text-foreground'
      }`}
    >
      {alertPopupEnabled ? <Eye className="h-3 w-3" aria-hidden="true" /> : <EyeOff className="h-3 w-3" aria-hidden="true" />}
      <span>{alertPopupEnabled ? '弹窗' : '不弹窗'}</span>
    </button>
  );

  // 日志折叠开关：只控制页眉滚动日志展开/折叠，不影响预警记录与弹窗
  const logToggle = (
    <button
      type="button"
      data-testid="log-visibility-toggle"
      aria-pressed={logsVisible}
      aria-expanded={logsVisible}
      aria-label={logsVisible ? '收起页眉预警日志' : '展开页眉预警日志'}
      data-tooltip={logsVisible ? '收起页眉预警日志滚动条（预警仍继续记录）' : '展开页眉预警日志滚动条'}
      onClick={toggleLogsVisible}
      className={`flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 text-caption font-semibold transition-colors ${
        logsVisible
          ? 'border-primary/40 bg-primary/10 text-primary hover:bg-primary/20'
          : 'border-border/60 bg-background/60 text-secondary-text hover:text-foreground'
      }`}
    >
      {logsVisible ? <EyeOff className="h-3 w-3" aria-hidden="true" /> : <Eye className="h-3 w-3" aria-hidden="true" />}
      <span>{logsVisible ? '收起日志' : '展开日志'}</span>
    </button>
  );

  // 无日志时仅保留常驻开关，页眉保持干净
  if (logs.length === 0) {
    return (
      <div className={`ui-shell-ticker flex h-10 shrink-0 items-center gap-1.5 rounded-lg px-2 ${className}`} data-testid="header-alert-ticker">
        <span className="whitespace-nowrap text-caption text-muted-text">预警弹窗</span>
        {alertPopupToggle}
      </div>
    );
  }

  const renderGroup = (clone: boolean) => (
    <div
      key={clone ? 'clone' : 'primary'}
      ref={clone ? undefined : measureRef}
      aria-hidden={clone ? 'true' : undefined}
      className={`flex shrink-0 items-center${clone ? ' alert-log-ticker__clone' : ''}`}
    >
      {visibleGroups.map((group) => {
        const log = group.log;
        const badgeStyle = BADGE_STYLE[log.type] ?? BADGE_STYLE.target;
        const typeLabel = TYPE_LABEL[log.type] ?? log.type;
        // 副本仅供无缝衔接，不可聚焦/点击，避免同一条日志出现两个可点目标。
        const interactive = !!onSelectLog && !clone;
        const hasTradeDetail =
          typeof log.price === 'number' ||
          typeof log.quantity === 'number' ||
          typeof log.pnl === 'number';
        const pnlColor =
          typeof log.pnl === 'number' && log.pnl !== 0
            ? log.pnl > 0
              ? 'text-danger'
              : 'text-success'
            : 'text-secondary-text';
        const content = (
          <>
            <span className="font-semibold text-foreground">{log.name} ({log.code})</span>
            <span className={`rounded border px-1 text-nanoToken font-bold ${badgeStyle}`}>{typeLabel}</span>
            {group.count > 1 ? (
              <span
                data-testid={`alert-merged-count-${group.key}`}
                data-tooltip={`已合并 ${group.count} 条同股同类提醒（保留最新一条）`}
                className="rounded bg-primary/10 px-1 font-mono text-nanoToken font-bold text-primary"
              >
                ×{group.count}
              </span>
            ) : null}
            <span className="text-secondary-text">{log.message}</span>
            {hasTradeDetail ? (
              <span className="flex items-center gap-1.5 font-mono text-microToken">
                {typeof log.price === 'number' && (
                  <span className="text-secondary-text">{uiText('auto.components.1511')} {log.price.toFixed(2)}</span>
                )}
                {typeof log.quantity === 'number' && (
                  <span className="text-secondary-text">{uiText('auto.components.115')} {log.quantity}</span>
                )}
                {typeof log.pnl === 'number' && (
                  <span className={pnlColor}>
                    {uiText('auto.components.1512')} {fmtMoney(log.pnl)} ({fmtPct(log.pnlPct)})
                  </span>
                )}
              </span>
            ) : null}
            <span className="font-mono text-microToken text-muted-text">{log.time}</span>
            <span className="mx-2.5 text-caption text-warning/40" aria-hidden="true">◆</span>
          </>
        );
        const className = `flex shrink-0 items-center gap-1.5 whitespace-nowrap text-caption ${
          interactive ? 'cursor-pointer rounded px-1 transition-colors hover:bg-primary/10' : ''
        }`;

        return interactive ? (
          <button
            key={group.key}
            type="button"
            data-severity={group.severity}
            data-merged-count={group.count > 1 ? group.count : undefined}
            onClick={() => onSelectLog?.(log)}
            data-tooltip={uiText('auto.components.2552')}
            className={className}
          >
            {content}
          </button>
        ) : (
          <span
            key={group.key}
            data-severity={group.severity}
            data-merged-count={group.count > 1 ? group.count : undefined}
            className={className}
          >
            {content}
          </span>
        );
      })}
    </div>
  );

  return (
    <div
      className={`alert-log-ticker ui-shell-ticker flex h-10 min-w-0 items-center gap-2 rounded-lg px-2 ${className}`}
      data-testid="header-alert-ticker"
    >
      <div className="flex shrink-0 items-center gap-1.5">
        <span className="ui-shell-ticker__dot relative inline-flex h-2 w-2 rounded-full" />
        <span
          className="ui-shell-ticker__label whitespace-nowrap text-caption font-bold uppercase tracking-wider"
          data-tooltip={`预警 ${logs.length} 条`}
        >
          预警
        </span>
      </div>

      {logToggle}

      {alertPopupToggle}

      {logsVisible ? (
        /* 悬停暂停便于逐条读全；减少动效偏好下改为可横向拖动的静态文本（见 index.css） */
        <div className="alert-log-ticker__viewport min-w-0 flex-1 overflow-hidden">
          <div
            className="alert-log-ticker__track flex w-max items-center"
            style={{ animationDuration: `${loopSeconds}s` }}
          >
            {renderGroup(false)}
            {renderGroup(true)}
          </div>
        </div>
      ) : (
        <div
          data-testid="alert-ticker-collapsed-summary"
          className="min-w-0 flex-1 truncate text-caption text-muted-text"
        >
          已折叠 {logs.length} 条：严重 {severitySummary.critical} · 关注 {severitySummary.warning} · 提示 {severitySummary.info}
        </div>
      )}

      <button
        type="button"
        onClick={clearLogs}
        className="shrink-0 whitespace-nowrap text-caption text-muted-text transition-colors hover:text-foreground"
      >
        {uiText('auto.components.1510')}
      </button>
    </div>
  );
};
