import React, { useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { uiText } from '../../i18n/translate';
import { readAlertPopupEnabled } from '../../utils/persistedFlag';

type NoticeType = 'success' | 'error' | 'info' | 'warning';

/** 分组卡片内的单条摘要（用于同类提醒叠加展示） */
type NoticeGroupItem = {
  id: string;
  title: React.ReactNode;
  detail?: React.ReactNode;
  tone: NoticeType;
  onClick?: () => void;
};

type NoticeConfig = {
  message: React.ReactNode;
  description?: React.ReactNode;
  key?: React.Key;
  duration?: number;
  placement?: string;
  className?: string;
  onClick?: () => void;
  /**
   * 同类合并分组键：相同 groupKey 的提醒会聚合为一张卡片。
   * 用于避免移动端多条浮窗同时弹出、遮挡整屏（如 'exit' 离场 / 'entry' 入场）。
   */
  groupKey?: string;
  /** 分组卡片标题（缺省回退到 message） */
  groupLabel?: React.ReactNode;
  /** 本条在分组卡片内的摘要标题（如「鼎阳科技 (688112)」） */
  groupTitle?: React.ReactNode;
  /** 本条在分组卡片内的摘要说明（如「闪崩 -6.0%」） */
  groupDetail?: React.ReactNode;
  /**
   * 预警类浮窗标记：页眉「预警弹窗」总开关关闭时由 pushNotice 统一拦截，不弹出也不入队；
   * 调用方写入的预警日志不受影响。操作反馈类提示不要设置该标记。
   */
  alert?: boolean;
  [key: string]: any;
};

type Notice = NoticeConfig & {
  id: string;
  type: NoticeType;
  groupItems?: NoticeGroupItem[];
};

let notices: Notice[] = [];
let host: HTMLElement | null = null;
let root: Root | null = null;
let noticeSequence = 0;
const dismissTimers = new Map<string, number>();

/** 同时存在的卡片上限：超出时丢弃最旧的，避免移动端铺满整屏 */
const MAX_VISIBLE_CARDS = 6;
/** 分组卡片折叠时展示的条数：默认只露最严重的一条，其余折叠，减少浮层遮挡 */
const GROUP_COLLAPSED_COUNT = 1;
/** 单个分组最多保留的条目数 */
const MAX_GROUP_ITEMS = 20;

/** 严重度权重：分组内按严重度降序展示，error 永远排最前，同级保持新条目在前 */
const TONE_SEVERITY: Record<NoticeType, number> = {
  error: 3,
  warning: 2,
  info: 1,
  success: 0,
};

/** 分组静音本地存储前缀：值为上海时区的 YYYY-MM-DD，仅当天生效 */
const GROUP_MUTE_STORAGE_PREFIX = 'dsa:notice-group-muted:';

function todayShanghaiDate(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date());
}

function isGroupMutedToday(groupKey?: string): boolean {
  if (!groupKey || typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(`${GROUP_MUTE_STORAGE_PREFIX}${groupKey}`) === todayShanghaiDate();
  } catch {
    return false;
  }
}

function muteGroupToday(groupKey: string): void {
  try {
    window.localStorage.setItem(`${GROUP_MUTE_STORAGE_PREFIX}${groupKey}`, todayShanghaiDate());
  } catch {
    /* 本地存储不可用时仅不持久化静音标记 */
  }
}

/** 分组内条目按严重度稳定排序（error > warning > info > success，同级新在前） */
function sortGroupItems(items: NoticeGroupItem[]): NoticeGroupItem[] {
  return items
    .map((item, index) => ({ item, index }))
    .sort((a, b) => (TONE_SEVERITY[b.item.tone] - TONE_SEVERITY[a.item.tone]) || (a.index - b.index))
    .map(({ item }) => item);
}

/**
 * 提示浮窗配色：跟随深浅主题。
 * 深色主题：高饱和深底 + 浅色字；浅色主题：浅底 + 深色语义字，
 * 避免浅色界面里弹出「黑块」浮窗。
 */
const TYPE_STYLES: Record<NoticeType, string> = {
  success: 'border-emerald-500/40 bg-emerald-50/95 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-950/95 dark:text-emerald-100',
  error: 'border-red-500/40 bg-red-50/95 text-red-700 dark:border-red-500/35 dark:bg-red-950/95 dark:text-red-100',
  info: 'border-sky-500/40 bg-sky-50/95 text-sky-700 dark:border-sky-500/30 dark:bg-sky-950/95 dark:text-sky-100',
  warning: 'border-amber-500/40 bg-amber-50/95 text-amber-700 dark:border-amber-500/35 dark:bg-amber-950/95 dark:text-amber-100',
};

/** 分组内单条的语义色点（保留每条自身的严重程度） */
const TONE_DOT: Record<NoticeType, string> = {
  success: 'bg-emerald-500',
  error: 'bg-red-500',
  info: 'bg-sky-500',
  warning: 'bg-amber-500',
};

function ensureHost(): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  if (host?.isConnected) return host;

  host = document.createElement('div');
  host.setAttribute('data-global-message-host', 'true');
  // 移动端兜底：限制总高度并允许滚动，任何情况下都不遮挡整屏。
  // 2026-12-29：从右上角改到左下角（移动端抬到底部导航之上、左右留边），避免固定浮层
  // 覆盖页头按钮、吸顶中控台页签条（含右侧隐藏页签）与面板右上角关键数字；
  // 桌面端宽度限制在 24rem 内，落在左侧个股栏区域，不压住主内容区的页签条。
  host.className = 'fixed left-3 right-3 bottom-20 z-toast flex w-auto max-h-[min(50dvh,30rem)] flex-col gap-2 overflow-y-auto md:left-4 md:right-auto md:bottom-4 md:w-[24rem]';
  document.body.appendChild(host);
  root = createRoot(host);
  return host;
}

/** 同类叠加卡片：默认折叠，展示前 N 条 + 展开按钮 */
const NoticeGroupCard: React.FC<{ notice: Notice; onClose: () => void }> = ({ notice, onClose }) => {
  const [expanded, setExpanded] = useState(false);
  const items = notice.groupItems ?? [];
  const visibleItems = expanded ? items : items.slice(0, GROUP_COLLAPSED_COUNT);

  return (
    <div
      className={`rounded-xl border px-3 py-2.5 shadow-2xl backdrop-blur-sm ${TYPE_STYLES[notice.type]} ${notice.className || ''}`}
    >
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="min-w-0 truncate text-sm font-semibold">{notice.groupLabel ?? notice.message}</span>
            <span className="shrink-0 rounded-full bg-black/10 px-1.5 py-px text-caption font-bold dark:bg-white/15">
              {items.length} {uiText('auto.components.292')}
            </span>
          </div>

          <div className="mt-1.5 space-y-1">
            {visibleItems.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={item.onClick}
                aria-label={typeof item.title === 'string' ? `直达「${item.title}」控制台详情` : undefined}
                className="flex w-full items-center gap-2 rounded-lg bg-black/5 px-2 py-1 text-left transition-colors hover:bg-black/10 dark:bg-white/10 dark:hover:bg-white/15"
              >
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${TONE_DOT[item.tone]}`} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-semibold">{item.title}</span>
                  {item.detail ? (
                    <span className="block truncate text-labelToken opacity-80">{item.detail}</span>
                  ) : null}
                </span>
              </button>
            ))}
          </div>

          {items.length > GROUP_COLLAPSED_COUNT ? (
            <button
              type="button"
              onClick={() => setExpanded((value) => !value)}
              className="mt-1.5 text-labelToken font-semibold opacity-80 transition-opacity hover:opacity-100"
            >
              {expanded ? uiText('auto.components.293') : `展开全部 ${items.length} 只 ▾`}
            </button>
          ) : null}
        </div>

        <button
          type="button"
          data-testid="notice-group-mute-today"
          aria-label="该组提醒今日不再提示"
          className="shrink-0 whitespace-nowrap rounded-md px-1.5 py-1 text-labelToken font-semibold opacity-80 transition-opacity hover:bg-black/5 hover:opacity-100 dark:hover:bg-white/10"
          onClick={() => {
            if (notice.groupKey) muteGroupToday(notice.groupKey);
            if (notice.groupKey) destroyGroup(notice.groupKey);
            else onClose();
          }}
        >
          今日不再提示
        </button>
        <button
          type="button"
          aria-label={uiText('auto.components.294')}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-lg leading-none opacity-70 transition-opacity hover:bg-black/5 hover:opacity-100 dark:hover:bg-white/10"
          onClick={onClose}
        >
          ×
        </button>
      </div>
    </div>
  );
};

function renderNotices() {
  if (!ensureHost() || !root) return;
  root.render(
    <>
      {notices.map((notice) =>
        notice.groupItems ? (
          <NoticeGroupCard
            key={notice.id}
            notice={notice}
            onClose={() => destroyNotice(notice.key ?? notice.id)}
          />
        ) : (
          <div
            key={notice.id}
            role={notice.type === 'error' ? 'alert' : 'status'}
            onClick={notice.onClick}
            className={`cursor-pointer rounded-xl border px-4 py-3 shadow-2xl backdrop-blur-sm transition-opacity ${TYPE_STYLES[notice.type]} ${notice.className || ''}`}
          >
            <div className="flex items-start gap-3">
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold">{notice.message}</div>
                {notice.description ? <div className="mt-1 text-xs opacity-85">{notice.description}</div> : null}
              </div>
              <button
                type="button"
                aria-label={uiText('auto.components.294')}
                className="shrink-0 text-lg leading-none opacity-70 hover:opacity-100"
                onClick={(event) => {
                  event.stopPropagation();
                  destroyNotice(notice.key ?? notice.id);
                }}
              >
                ×
              </button>
            </div>
          </div>
        ),
      )}
    </>,
  );
}

function removeNotice(id: React.Key) {
  notices = notices.filter((notice) => notice.id !== String(id) && notice.key !== id);
  const timer = dismissTimers.get(String(id));
  if (timer !== undefined) {
    window.clearTimeout(timer);
    dismissTimers.delete(String(id));
  }
  renderNotices();
}

function destroyNotice(id: React.Key) {
  removeNotice(id);
}

/** 按分组键移除聚合卡片（如关闭预警弹窗开关时立即清掉现存卡片）。 */
function destroyGroup(groupKey: string) {
  const matched = notices.filter((notice) => notice.groupKey === groupKey);
  if (matched.length === 0) return;
  matched.forEach((notice) => {
    const timer = dismissTimers.get(notice.id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      dismissTimers.delete(notice.id);
    }
  });
  notices = notices.filter((notice) => notice.groupKey !== groupKey);
  renderNotices();
}

/** 移除全部带 alert 标记的预警浮窗（分组卡与单条卡都清），操作反馈类提示保留。 */
function destroyAlerts() {
  const matched = notices.filter((notice) => notice.alert);
  if (matched.length === 0) return;
  matched.forEach((notice) => {
    const timer = dismissTimers.get(notice.id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      dismissTimers.delete(notice.id);
    }
  });
  notices = notices.filter((notice) => !notice.alert);
  renderNotices();
}

/** 登记/刷新某张卡片的自动消失计时器 */
function scheduleDismiss(notice: Notice, durationOverride?: number) {
  if (typeof window === 'undefined') return;
  const previous = dismissTimers.get(notice.id);
  if (previous !== undefined) {
    window.clearTimeout(previous);
  }
  const duration = durationOverride ?? notice.duration ?? 4.5;
  if (duration > 0) {
    const timer = window.setTimeout(
      () => removeNotice(notice.key ?? notice.id),
      duration * 1000,
    );
    dismissTimers.set(notice.id, timer);
  }
}

function appendNotice(notice: Notice) {
  notices = [...notices, notice];
  // 卡片总数封顶，丢弃最旧的（避免移动端满屏遮挡）
  if (notices.length > MAX_VISIBLE_CARDS) {
    const dropped = notices.slice(0, notices.length - MAX_VISIBLE_CARDS);
    for (const item of dropped) {
      const timer = dismissTimers.get(item.id);
      if (timer !== undefined) {
        window.clearTimeout(timer);
        dismissTimers.delete(item.id);
      }
    }
    notices = notices.slice(notices.length - MAX_VISIBLE_CARDS);
  }
}

function pushNotice(type: NoticeType, args: string | NoticeConfig) {
  const config: NoticeConfig = typeof args === 'string' ? { message: args } : args;

  // ── 全局「预警弹窗」总开关：关闭时静默丢弃所有带 alert 标记的预警浮窗 ──
  // 调用方（如 StockBar）在 notify 之前/之后照常写入预警日志，不受此处拦截影响。
  if (config.alert && !readAlertPopupEnabled()) {
    return () => {};
  }

  // ── 同类合并：相同 groupKey 的提醒叠加进同一张卡片 ──
  if (config.groupKey) {
    // 当日已静音的分组：不再弹出（「今日不再提示」按钮写入的标记）
    if (isGroupMutedToday(config.groupKey)) {
      return () => {};
    }
    const existing = notices.find((notice) => notice.groupKey === config.groupKey);
    const item: NoticeGroupItem = {
      id: String(config.key ?? `group-item-${Date.now()}-${noticeSequence++}`),
      title: config.groupTitle ?? config.message,
      detail: config.groupDetail,
      tone: type,
      onClick: config.onClick,
    };

    if (existing) {
      const nextItems = sortGroupItems([item, ...(existing.groupItems ?? [])]).slice(0, MAX_GROUP_ITEMS);
      existing.groupItems = nextItems;
      // 卡片整体配色取组内最高严重度，避免后到的 info 把 error 卡片降级
      existing.type = nextItems[0]?.tone ?? type;
      existing.className = config.className;
      renderNotices();
      scheduleDismiss(existing, config.duration);
      return () => removeNotice(existing.key ?? existing.id);
    }

    const notice: Notice = { ...config, id: item.id, type, groupItems: [item] };
    appendNotice(notice);
    renderNotices();
    scheduleDismiss(notice, config.duration);
    return () => removeNotice(notice.key ?? notice.id);
  }

  // ── 单条卡片：保持原有行为 ──
  const id = String(config.key ?? `message-${Date.now()}-${noticeSequence++}`);
  const notice: Notice = { ...config, id, type };

  if (config.key !== undefined) {
    notices = notices.filter((item) => item.key !== config.key);
  }
  appendNotice(notice);
  renderNotices();
  scheduleDismiss(notice, config.duration);
  return () => removeNotice(config.key ?? id);
}

export const MessageContainer: React.FC = () => null;

export const AppMessage = {
  success: (args: string | NoticeConfig) => pushNotice('success', args),
  error: (args: string | NoticeConfig) => pushNotice('error', args),
  info: (args: string | NoticeConfig) => pushNotice('info', args),
  warning: (args: string | NoticeConfig) => pushNotice('warning', args),
    destroy: (key?: React.Key) => {
      if (key === undefined) {
        notices = [];
        dismissTimers.forEach((timer) => window.clearTimeout(timer));
        dismissTimers.clear();
        renderNotices();
        return;
      }
      removeNotice(key);
    },
    /** 按 groupKey 移除整组聚合浮窗（如 'lh'），用于开关关闭时即时清除。 */
    destroyGroup,
    /** 移除全部带 alert 标记的预警浮窗，操作反馈类提示保留；用于关闭「预警弹窗」总开关时即时清除。 */
    destroyAlerts,
};

export const notification = AppMessage;
export const message = AppMessage;
