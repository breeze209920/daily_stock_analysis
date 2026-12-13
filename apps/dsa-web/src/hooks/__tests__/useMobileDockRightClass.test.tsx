import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { useRobotStore } from '../../stores/robotStore';
import { useMobileDockRightClass, type MobileDockSlot } from '../useMobileDockRightClass';

const rightFor = (slot: MobileDockSlot) =>
  renderHook(() => useMobileDockRightClass(slot)).result.current;

describe('useMobileDockRightClass', () => {
  beforeEach(() => {
    useRobotStore.setState({ isWidgetVisible: true });
  });

  it('全部可见时按 1.5 / 4.75 / 8 / 11.25rem 排布', () => {
    expect(rightFor('robot')).toBe('right-6');
    expect(rightFor('weight')).toBe('right-[4.75rem]');
    expect(rightFor('today')).toBe('right-[8rem]');
    expect(rightFor('t0')).toBe('right-[11.25rem]');
  });

  it('助手关闭后其余浮标整体右移一格，横排仍贴右边缘', () => {
    useRobotStore.setState({ isWidgetVisible: false });

    expect(rightFor('weight')).toBe('right-6');
    expect(rightFor('today')).toBe('right-[4.75rem]');
    expect(rightFor('t0')).toBe('right-[8rem]');
  });
});
