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
import { readLhAlertPopupEnabled, writeLhAlertPopupEnabled } from '../../utils/persistedFlag';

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
  // 「预测四价 LH 预警」浮窗开关：localStorage 记忆，默认弹出
  const [lhPopupEnabled, setLhPopupEnabled] = useState<boolean>(() => readLhAlertPopupEnabled());

  const toggleLhPopup = () => {
    const next = !lhPopupEnabled;
    setLhPopupEnabled(next);
    writeLhAlertPopupEnabled(next);
    // 关闭时立即清掉屏幕上现存的 LH 聚合浮窗，不必等自动消失
    if (!next) AppMessage.destroyGroup('lh');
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
  }, [logs]);

  const entries = useMemo(() => logs.slice(0, 20), [logs]);

  // 「预测四价 LH 预警」浮窗开关：常驻显示（无日志时也在），否则清空日志后无法再切回
  const lhToggle = (
    <button
      type="button"
      data-testid="lh-popup-toggle"
      aria-pressed={lhPopupEnabled}
      aria-label={lhPopupEnabled ? '预测四价预警浮窗：弹出中，点击关闭' : '预测四价预警浮窗：已关闭，点击开启'}
      data-tooltip={lhPopupEnabled ? '预警浮窗：弹出中，点击改为不显示' : '预警浮窗：已关闭，点击改为弹出'}
      onClick={toggleLhPopup}
      className={`flex shrink-0 items-center gap-1 rounded-lg border px-1.5 py-0.5 text-caption font-semibold transition-colors ${
        lhPopupEnabled
          ? 'border-primary/40 bg-primary/10 text-primary hover:bg-primary/20'
          : 'border-border/50 bg-background/60 text-muted-text hover:text-foreground'
      }`}
    >
      {lhPopupEnabled ? <Eye className="h-3 w-3" aria-hidden="true" /> : <EyeOff className="h-3 w-3" aria-hidden="true" />}
      <span>{lhPopupEnabled ? '弹窗' : '不显示'}</span>
    </button>
  );

  // 无日志时仅保留常驻开关，页眉保持干净
  if (logs.length === 0) {
    return (
      <div className={`flex h-10 shrink-0 items-center gap-1.5 rounded-xl border border-border/40 bg-background/50 px-2 ${className}`} data-testid="header-alert-ticker">
        <span className="whitespace-nowrap text-caption text-muted-text">预警浮窗</span>
        {lhToggle}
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
      {entries.map((log) => {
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
            key={log.id}
            type="button"
            onClick={() => onSelectLog?.(log)}
            data-tooltip={uiText('auto.components.2552')}
            className={className}
          >
            {content}
          </button>
        ) : (
          <span key={log.id} className={className}>{content}</span>
        );
      })}
    </div>
  );

  return (
    <div
      className={`alert-log-ticker flex h-10 min-w-0 items-center gap-2 rounded-xl border border-warning/25 bg-warning/5 px-2 ${className}`}
      data-testid="header-alert-ticker"
    >
      <div className="flex shrink-0 items-center gap-1.5">
        <span className="relative flex h-2 w-2">
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-red-400 opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-red-500" />
        </span>
        <span
          className="whitespace-nowrap text-caption font-bold uppercase tracking-wider text-warning"
          data-tooltip={`预警 ${logs.length} 条`}
        >
          预警
        </span>
      </div>

      {lhToggle}

      {/* 悬停暂停便于逐条读全；减少动效偏好下改为可横向拖动的静态文本（见 index.css） */}
      <div className="alert-log-ticker__viewport min-w-0 flex-1 overflow-hidden">
        <div
          className="alert-log-ticker__track flex w-max items-center"
          style={{ animationDuration: `${loopSeconds}s` }}
        >
          {renderGroup(false)}
          {renderGroup(true)}
        </div>
      </div>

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
