import { useCallback, useEffect, useRef } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';

interface LongPressOptions {
  delayMs?: number;
  onLongPress: () => void;
}

/**
 * Pointer-based long press that yields to scrolling and dragging. A short
 * movement cancels the timer so touch scrolling never opens quick actions.
 */
export function useLongPress({
  delayMs = 420,
  onLongPress,
}: LongPressOptions) {
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const originRef = useRef<{ x: number; y: number } | null>(null);
  const firedRef = useRef(false);

  const cancel = useCallback(() => {
    if (timerRef.current != null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    originRef.current = null;
  }, []);

  useEffect(() => cancel, [cancel]);

  const onPointerDown = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    cancel();
    firedRef.current = false;
    originRef.current = { x: event.clientX, y: event.clientY };
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      firedRef.current = true;
      onLongPress();
    }, delayMs);
  }, [cancel, delayMs, onLongPress]);

  const onPointerMove = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const origin = originRef.current;
    if (!origin) return;
    if (Math.hypot(event.clientX - origin.x, event.clientY - origin.y) > 8) cancel();
  }, [cancel]);

  return {
    consumedByLongPress: () => {
      const consumed = firedRef.current;
      firedRef.current = false;
      return consumed;
    },
    longPressHandlers: {
      onPointerDown,
      onPointerMove,
      onPointerUp: cancel,
      onPointerLeave: cancel,
      onPointerCancel: cancel,
    },
  };
}
