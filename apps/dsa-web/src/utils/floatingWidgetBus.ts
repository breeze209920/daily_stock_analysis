/**
 * 页眉「更多」菜单与浮动组件之间的单向信号通道。
 *
 * 移动端把浮标的入口并入页眉菜单后，页眉只负责「请求展开」，
 * 浮窗自己决定如何展开，避免页眉反向持有浮窗的内部状态。
 *
 * 互斥展开：三个浮动面板（助手 / 今日优选 / 权重日志）展开态都锚在右下角，
 * 同时展开会互相覆盖（宽度 400/440/288，bottom 只差 1rem）。
 * 这里维护「当前展开的槽位」，展开任意一个时通知其它槽位收起，保证同一时刻只展开一个。
 */
export type FloatingWidgetSlot = 'robot' | 'today' | 'weight';

type Handler = () => void;

const handlers = new Map<FloatingWidgetSlot, Set<Handler>>();
const collapseHandlers = new Map<FloatingWidgetSlot, Set<Handler>>();
const expandedListeners = new Set<(slot: FloatingWidgetSlot | null) => void>();

let expandedSlot: FloatingWidgetSlot | null = null;

function notifyExpandedChange(): void {
  expandedListeners.forEach((listener) => listener(expandedSlot));
}

export function openFloatingWidget(slot: FloatingWidgetSlot): void {
  setFloatingWidgetExpanded(slot, true);
  handlers.get(slot)?.forEach((handler) => handler());
}

/** 切换展开/收起：供左侧导航栏等常驻入口按钮使用。 */
export function toggleFloatingWidget(slot: FloatingWidgetSlot): void {
  if (expandedSlot === slot) {
    collapseHandlers.get(slot)?.forEach((handler) => handler());
    setFloatingWidgetExpanded(slot, false);
    return;
  }
  openFloatingWidget(slot);
}

export function getExpandedFloatingWidget(): FloatingWidgetSlot | null {
  return expandedSlot;
}

export function subscribeExpandedFloatingWidget(listener: (slot: FloatingWidgetSlot | null) => void): () => void {
  expandedListeners.add(listener);
  return () => {
    expandedListeners.delete(listener);
  };
}

/** 记录某个浮窗的展开/收起；展开时自动收起其它已展开的浮窗。 */
export function setFloatingWidgetExpanded(slot: FloatingWidgetSlot, expanded: boolean): void {
  if (expanded) {
    if (expandedSlot && expandedSlot !== slot) {
      collapseHandlers.get(expandedSlot)?.forEach((handler) => handler());
    }
    if (expandedSlot !== slot) {
      expandedSlot = slot;
      notifyExpandedChange();
    }
    return;
  }
  if (expandedSlot === slot) {
    expandedSlot = null;
    notifyExpandedChange();
  }
}

/** 订阅「其它浮窗展开，请你收起」信号。 */
export function subscribeFloatingCollapse(slot: FloatingWidgetSlot, handler: Handler): () => void {
  const bucket = collapseHandlers.get(slot) ?? new Set<Handler>();
  bucket.add(handler);
  collapseHandlers.set(slot, bucket);
  return () => {
    bucket.delete(handler);
    if (bucket.size === 0) collapseHandlers.delete(slot);
  };
}

export function subscribeFloatingWidget(slot: FloatingWidgetSlot, handler: Handler): () => void {
  const bucket = handlers.get(slot) ?? new Set<Handler>();
  bucket.add(handler);
  handlers.set(slot, bucket);
  return () => {
    bucket.delete(handler);
    if (bucket.size === 0) handlers.delete(slot);
  };
}
