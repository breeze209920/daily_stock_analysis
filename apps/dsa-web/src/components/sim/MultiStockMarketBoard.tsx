import React, { useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowUp,
  BarChart3,
  MoreHorizontal,
  Pin,
  PinOff,
  RefreshCw,
  Trash2,
  X,
} from 'lucide-react';
import type { RealtimeQuote } from '../../api/kline';
import type {
  MonitorDisplayField,
  MonitorGroupMode,
  MonitorSortKey,
  MultiStockMonitorItem,
} from '../../stores/multiStockMonitorStore';
import { useLongPress } from '../../hooks/useLongPress';
import {
  buildMonitorGroups,
  formatMonitorField,
  getMonitorOrderImbalance,
  MONITOR_FIELD_META,
  type MonitorForecastMetrics,
} from '../../utils/monitorMarketView';
import { pnlClass } from './shared';
import type { MonitorAccumulationSummary } from '../../utils/monitorAccumulation';
import { uiText } from '../../i18n/translate';

/** 与卡片吸筹徽标同配色：弱=天蓝 / 中=紫 / 强=品红 / 失效=灰。 */
const accumulationToneClass = {
  strong: 'border-fuchsia-400/45 bg-fuchsia-500/10 text-fuchsia-300',
  medium: 'border-violet-400/45 bg-violet-500/10 text-violet-300',
  weak: 'border-sky-400/45 bg-sky-500/10 text-sky-300',
  neutral: 'border-border/55 bg-background/45 text-muted-text',
} as const;

interface MultiStockMarketBoardProps {
  items: MultiStockMonitorItem[];
  quotes: ReadonlyMap<string, RealtimeQuote>;
  displayFields: MonitorDisplayField[];
  sortKey: MonitorSortKey;
  sortDirection: 'asc' | 'desc';
  groupMode: MonitorGroupMode;
  activeCodes: ReadonlySet<string>;
  /** 预测四价指标解析器：排序口径为 pred* 时使用 */
  forecastOf?: (code: string) => MonitorForecastMetrics | null;
  /** 主力吸筹摘要（与卡片同源）；无数据时不新增列，矩阵布局完全不变 */
  accumulationByCode?: ReadonlyMap<string, MonitorAccumulationSummary>;
  onOpenConsole: (item: MultiStockMonitorItem) => void;
  onRemove: (code: string) => void;
  onTogglePinned: (code: string) => void;
  onSetPeriod: (code: string, period: '1min' | 'day') => void;
  onSetGroup: (code: string, group: string) => void;
}

interface QuickMenuState {
  item: MultiStockMonitorItem;
  x: number;
  y: number;
}

const MonitorMatrixRow = React.memo(function MonitorMatrixRow({
  item,
  quote,
  displayFields,
  gridTemplateColumns,
  active,
  accumulation,
  showAccumulationColumn,
  onOpen,
  onLongPress,
  onTogglePinned,
}: {
  item: MultiStockMonitorItem;
  quote?: RealtimeQuote;
  displayFields: MonitorDisplayField[];
  gridTemplateColumns: string;
  active: boolean;
  accumulation?: MonitorAccumulationSummary | null;
  showAccumulationColumn: boolean;
  onOpen: () => void;
  onLongPress: (x: number, y: number) => void;
  onTogglePinned: () => void;
}) {
  const rowRef = useRef<HTMLDivElement>(null);
  const { longPressHandlers, consumedByLongPress } = useLongPress({
    onLongPress: () => {
      const rect = rowRef.current?.getBoundingClientRect();
      onLongPress(rect?.left ?? 24, (rect?.top ?? 24) + 28);
    },
  });
  const changePct = Number(quote?.changePct);
  const abnormal = Number.isFinite(changePct) && Math.abs(changePct) >= 3;
  const priceMove = Number.isFinite(changePct) && changePct !== 0;

  return (
    <div
      ref={rowRef}
      role="row"
      tabIndex={0}
      data-testid="monitor-matrix-row"
      data-code={item.code}
      {...longPressHandlers}
      onClick={() => {
        if (!consumedByLongPress()) onOpen();
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpen();
        }
      }}
      className={`grid min-w-0 cursor-pointer items-center border-b border-border/25 px-2 text-labelToken transition-colors hover:bg-cyan/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-cyan/50 ${
        abnormal
          ? 'bg-warning/[0.08]'
          : active
            ? 'bg-danger/[0.07]'
            : priceMove
              ? 'bg-background/18'
              : 'bg-transparent'
      }`}
      style={{ gridTemplateColumns, minHeight: 36 }}
    >
      <div className="sticky left-0 z-[1] flex min-w-0 items-center gap-1.5 bg-card/95 pr-2">
        <span
          className={`h-1.5 w-1.5 shrink-0 rounded-full ${
            active ? 'animate-pulse bg-danger' : priceMove ? 'bg-cyan' : 'bg-muted-text/50'
          }`}
          aria-hidden="true"
        />
        <span className="min-w-0 truncate font-semibold text-foreground">{item.name || item.code}</span>
        <span className="shrink-0 font-mono text-microToken text-muted-text">{item.code}</span>
        {item.customGroup ? (
          <span className="max-w-14 shrink-0 truncate rounded border border-border/40 px-1 text-nanoToken text-muted-text">
            {item.customGroup}
          </span>
        ) : null}
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onTogglePinned();
          }}
          aria-label={item.pinned ? `取消置顶 ${item.name || item.code}` : `置顶 ${item.name || item.code}`}
          className={`ml-auto flex h-6 w-6 shrink-0 items-center justify-center rounded ${
            item.pinned ? 'text-warning' : 'text-muted-text/55 hover:text-foreground'
          }`}
        >
          <Pin className="h-3 w-3" fill={item.pinned ? 'currentColor' : 'none'} />
        </button>
      </div>
      {displayFields.map((field) => {
        const value = formatMonitorField(field, quote);
        const numericTone = field === 'changePct'
          ? quote?.changePct
          : field === 'bidAskRatio'
            ? getMonitorOrderImbalance(quote)
            : null;
        const tone = field === 'changePct' || field === 'bidAskRatio'
          ? pnlClass(numericTone)
          : 'text-secondary-text';
        return (
          <span
            key={field}
            className={`min-w-0 truncate px-1 text-right font-mono tabular-nums ${tone}`}
            data-tooltip={`${MONITOR_FIELD_META[field].label} ${value}`}
          >
            {value}
          </span>
        );
      })}
      {showAccumulationColumn ? (
        <span
          className="flex min-w-0 justify-end"
          data-tooltip={accumulation?.detail ?? '暂无主力吸筹区间（日线量价代理口径）'}
        >
          {accumulation ? (
            <span
              className={`max-w-full truncate rounded border px-1 py-0.5 text-microToken ${accumulationToneClass[accumulation.tone]}`}
              data-testid={`monitor-matrix-accum-${item.code}`}
              data-accum-status={accumulation.status}
            >
              {accumulation.label}
            </span>
          ) : (
            <span className="px-1 text-muted-text/45">--</span>
          )}
        </span>
      ) : null}
      <span className="flex justify-end">
        <button
          type="button"
          aria-label={`${item.name || item.code} 快捷操作`}
          onClick={(event) => {
            event.stopPropagation();
            const rect = event.currentTarget.getBoundingClientRect();
            onLongPress(rect.left, rect.bottom + 4);
          }}
          className="flex h-6 w-6 items-center justify-center rounded text-muted-text/60 hover:bg-hover hover:text-foreground"
        >
          <MoreHorizontal className="h-3.5 w-3.5" />
        </button>
      </span>
    </div>
  );
});

function MonitorQuickMenu({
  state,
  groups,
  onClose,
  onOpenConsole,
  onTogglePinned,
  onSetPeriod,
  onSetGroup,
  onRemove,
}: {
  state: QuickMenuState;
  groups: string[];
  onClose: () => void;
  onOpenConsole: () => void;
  onTogglePinned: () => void;
  onSetPeriod: (period: '1min' | 'day') => void;
  onSetGroup: (group: string) => void;
  onRemove: () => void;
}) {
  const [groupDraft, setGroupDraft] = useState(state.item.customGroup);
  const left = typeof window === 'undefined' ? state.x : Math.min(state.x, window.innerWidth - 244);
  const top = typeof window === 'undefined' ? state.y : Math.min(state.y, window.innerHeight - 320);
  return createPortal(
    <div className="fixed inset-0 z-[120]" onPointerDown={onClose}>
      <div
        role="dialog"
        aria-label={`${state.item.name || state.item.code} 快捷操作`}
        className="fixed w-60 overflow-hidden rounded-lg border border-border/70 bg-elevated shadow-2xl"
        style={{ left: Math.max(8, left), top: Math.max(8, top) }}
        onPointerDown={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-border/50 px-3 py-2">
          <span className="min-w-0 truncate text-xs font-semibold text-foreground">
            {state.item.name || state.item.code}
          </span>
          <button type="button" onClick={onClose} aria-label={uiText('auto.components.2062')} className="text-muted-text hover:text-foreground">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
        <div className="grid grid-cols-2 gap-1 p-2 text-caption">
          <button type="button" onClick={onOpenConsole} className="flex items-center gap-1.5 rounded px-2 py-2 text-left hover:bg-hover">
            <BarChart3 className="h-3.5 w-3.5 text-cyan" /> {uiText('auto.components.2063')}
          </button>
          <button type="button" onClick={onTogglePinned} className="flex items-center gap-1.5 rounded px-2 py-2 text-left hover:bg-hover">
            {state.item.pinned ? <PinOff className="h-3.5 w-3.5 text-warning" /> : <Pin className="h-3.5 w-3.5 text-warning" />}
            {state.item.pinned ? uiText('auto.components.2064') : uiText('auto.components.2065')}
          </button>
          <button type="button" onClick={() => onSetPeriod('1min')} className="flex items-center gap-1.5 rounded px-2 py-2 text-left hover:bg-hover">
            <RefreshCw className="h-3.5 w-3.5 text-success" /> {uiText('auto.components.2066')}
          </button>
          <button type="button" onClick={() => onSetPeriod('day')} className="flex items-center gap-1.5 rounded px-2 py-2 text-left hover:bg-hover">
            <ArrowUp className="h-3.5 w-3.5 text-danger" /> {uiText('auto.components.2067')}
          </button>
        </div>
        <div className="border-t border-border/50 p-2">
          <label className="block text-microToken text-muted-text" htmlFor={`monitor-group-${state.item.code}`}>
            {uiText('auto.components.2068')}
          </label>
          <div className="mt-1 flex gap-1">
            <input
              id={`monitor-group-${state.item.code}`}
              list="monitor-group-options"
              value={groupDraft}
              maxLength={20}
              onChange={(event) => setGroupDraft(event.target.value)}
              placeholder={uiText('auto.components.2069')}
              className="h-7 min-w-0 flex-1 rounded border border-border/60 bg-background px-2 text-caption text-foreground outline-none focus:border-cyan/50"
            />
            <datalist id="monitor-group-options">
              {groups.map((group) => <option key={group} value={group} />)}
            </datalist>
            <button
              type="button"
              onClick={() => {
                onSetGroup(groupDraft);
                onClose();
              }}
              className="rounded bg-cyan/10 px-2 text-caption font-semibold text-cyan hover:bg-cyan/20"
            >
              {uiText('auto.components.1862')}
            </button>
          </div>
        </div>
        <button
          type="button"
          onClick={onRemove}
          className="flex w-full items-center gap-1.5 border-t border-border/50 px-3 py-2 text-left text-caption text-danger hover:bg-danger/10"
        >
          <Trash2 className="h-3.5 w-3.5" /> {uiText('auto.components.2070')}
        </button>
      </div>
    </div>,
    document.body,
  );
}

export const MultiStockMarketBoard: React.FC<MultiStockMarketBoardProps> = ({
  items,
  quotes,
  displayFields,
  sortKey,
  sortDirection,
  groupMode,
  activeCodes,
  forecastOf,
  accumulationByCode,
  onOpenConsole,
  onRemove,
  onTogglePinned,
  onSetPeriod,
  onSetGroup,
}) => {
  const [quickMenu, setQuickMenu] = useState<QuickMenuState | null>(null);
  const groups = useMemo(
    () => buildMonitorGroups({ items, quotes, groupMode, sortKey, sortDirection, forecastOf }),
    [forecastOf, groupMode, items, quotes, sortDirection, sortKey],
  );
  const customGroups = useMemo(
    () => Array.from(new Set(items.map((item) => item.customGroup).filter(Boolean))).sort(),
    [items],
  );
  const showAccumulationColumn = Boolean(accumulationByCode && accumulationByCode.size > 0);
  const accumColumnWidth = showAccumulationColumn ? 92 : 0;
  const gridTemplateColumns = `minmax(180px, 1.6fr) repeat(${displayFields.length}, minmax(68px, 1fr))${showAccumulationColumn ? ' 92px' : ''} 34px`;

  return (
    <section
      className="overflow-hidden rounded-lg border border-border/60 bg-card/72"
      aria-label={uiText('auto.components.2071')}
      data-testid="multi-stock-market-board"
    >
      <div className="overflow-x-auto">
        <div
          style={{
            contain: 'layout paint style',
            minWidth: Math.max(680, 214 + displayFields.length * 68 + accumColumnWidth),
          }}
        >
          <div
            role="row"
            className="sticky top-0 z-20 grid items-center border-b border-border/55 bg-surface/95 px-2 py-1.5 text-microToken font-semibold uppercase tracking-wide text-muted-text backdrop-blur"
            style={{ gridTemplateColumns }}
          >
            <span className="sticky left-0 z-[1] bg-surface/95">{uiText('auto.components.336')}</span>
            {displayFields.map((field) => (
              <span key={field} className="text-right">{MONITOR_FIELD_META[field].shortLabel}</span>
            ))}
            {showAccumulationColumn ? <span className="text-right">吸筹</span> : null}
            <span />
          </div>
          <div className="max-h-[min(68vh,720px)] overflow-y-auto overscroll-contain">
            {groups.map((group) => (
              <div key={group.key} role="rowgroup">
                {groupMode !== 'none' ? (
                  <div className="sticky top-[31px] z-10 flex items-center justify-between border-b border-border/35 bg-background/95 px-2 py-1 text-microToken font-semibold text-secondary-text backdrop-blur">
                    <span>{group.label}</span>
                    <span className="font-mono text-muted-text">{group.items.length}</span>
                  </div>
                ) : null}
                {group.items.map((item) => (
                  <MonitorMatrixRow
                    key={item.code}
                    item={item}
                    quote={quotes.get(item.code)}
                    displayFields={displayFields}
                    gridTemplateColumns={gridTemplateColumns}
                    active={activeCodes.has(item.code)}
                    accumulation={accumulationByCode?.get(item.code) ?? null}
                    showAccumulationColumn={showAccumulationColumn}
                    onOpen={() => onOpenConsole(item)}
                    onLongPress={(x, y) => setQuickMenu({ item, x, y })}
                    onTogglePinned={() => onTogglePinned(item.code)}
                  />
                ))}
              </div>
            ))}
          </div>
        </div>
      </div>
      {quickMenu ? (
        <MonitorQuickMenu
          key={quickMenu.item.code}
          state={quickMenu}
          groups={customGroups}
          onClose={() => setQuickMenu(null)}
          onOpenConsole={() => {
            onOpenConsole(quickMenu.item);
            setQuickMenu(null);
          }}
          onTogglePinned={() => onTogglePinned(quickMenu.item.code)}
          onSetPeriod={(period) => {
            onSetPeriod(quickMenu.item.code, period);
            setQuickMenu(null);
          }}
          onSetGroup={(group) => onSetGroup(quickMenu.item.code, group)}
          onRemove={() => {
            onRemove(quickMenu.item.code);
            setQuickMenu(null);
          }}
        />
      ) : null}
    </section>
  );
};

export default MultiStockMarketBoard;
