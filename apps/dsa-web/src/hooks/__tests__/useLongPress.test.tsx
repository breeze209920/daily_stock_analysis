import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useLongPress } from '../useLongPress';

function LongPressFixture({ onLongPress }: { onLongPress: () => void }) {
  const { longPressHandlers } = useLongPress({ delayMs: 420, onLongPress });
  return <button type="button" {...longPressHandlers}>长按目标</button>;
}

describe('useLongPress', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('fires after the hold delay', () => {
    vi.useFakeTimers();
    const onLongPress = vi.fn();
    render(<LongPressFixture onLongPress={onLongPress} />);
    const target = screen.getByRole('button', { name: '长按目标' });
    fireEvent.pointerDown(target, { clientX: 10, clientY: 10, pointerType: 'touch' });
    vi.advanceTimersByTime(420);
    expect(onLongPress).toHaveBeenCalledTimes(1);
  });

  it('cancels when the pointer moves like a scroll gesture', () => {
    vi.useFakeTimers();
    const onLongPress = vi.fn();
    render(<LongPressFixture onLongPress={onLongPress} />);
    const target = screen.getByRole('button', { name: '长按目标' });
    fireEvent.pointerDown(target, { clientX: 10, clientY: 10, pointerType: 'touch' });
    fireEvent.pointerMove(target, { clientX: 30, clientY: 10, pointerType: 'touch' });
    vi.advanceTimersByTime(600);
    expect(onLongPress).not.toHaveBeenCalled();
  });
});
