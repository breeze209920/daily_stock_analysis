/**
 * 页眉「更多」菜单与浮动组件之间的单向信号通道。
 *
 * 移动端把四个浮标的入口并入页眉菜单后，页眉只负责「请求展开」，
 * 浮窗自己决定如何展开，避免页眉反向持有四个浮窗的内部状态。
 */
export type FloatingWidgetSlot = 'spider' | 'robot' | 'today' | 'weight';

type Handler = () => void;

const handlers = new Map<FloatingWidgetSlot, Set<Handler>>();

export function openFloatingWidget(slot: FloatingWidgetSlot): void {
  handlers.get(slot)?.forEach((handler) => handler());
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
