import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { useRobotStore } from '../../stores/robotStore';
import { useMobileDockRightClass, type MobileDockSlot } from '../useMobileDockRightClass';

const rightFor = (slot: MobileDockSlot) =>
  renderHook(() => useMobileDockRightClass(slot)).result.current;

describe('useMobileDockRightClass', () => {
  beforeEach(() => {
    useCrawlerStore.setState({ enabled: true });
    useRobotStore.setState({ isWidgetVisible: true });
  });

  it('全部可见时按 1.5 / 4.75 / 8 / 11.25 / 14.5rem 排布', () => {
    expect(rightFor('spider')).toBe('right-6');
    expect(rightFor('robot')).toBe('right-[4.75rem]');
    expect(rightFor('weight')).toBe('right-[8rem]');
    expect(rightFor('today')).toBe('right-[11.25rem]');
    expect(rightFor('t0')).toBe('right-[14.5rem]');
  });

  it('蜘蛛关闭后其余浮标整体右移一格，横排仍贴右边缘', () => {
    useCrawlerStore.setState({ enabled: false });

    expect(rightFor('robot')).toBe('right-6');
    expect(rightFor('weight')).toBe('right-[4.75rem]');
    expect(rightFor('today')).toBe('right-[8rem]');
    expect(rightFor('t0')).toBe('right-[11.25rem]');
  });

  it('助手关闭但蜘蛛可见时同样补位', () => {
    useRobotStore.setState({ isWidgetVisible: false });

    // 助手自身不渲染，其右移仍只看蜘蛛；权重 / 今日优选 / T+0 依次顶上
    expect(rightFor('robot')).toBe('right-[4.75rem]');
    expect(rightFor('weight')).toBe('right-[4.75rem]');
    expect(rightFor('today')).toBe('right-[8rem]');
    expect(rightFor('t0')).toBe('right-[11.25rem]');
  });

  it('蜘蛛与助手都关闭后只保留权重 / 今日优选 / T+0 三格', () => {
    useCrawlerStore.setState({ enabled: false });
    useRobotStore.setState({ isWidgetVisible: false });

    expect(rightFor('weight')).toBe('right-6');
    expect(rightFor('today')).toBe('right-[4.75rem]');
    expect(rightFor('t0')).toBe('right-[8rem]');
  });
});
