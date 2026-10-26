import { describe, expect, it } from 'vitest';

import {
  estimateTextWidth,
  resolveLabelPlacements,
  type LabelCandidate,
  type LabelRect,
} from '../svgLabelLayout';

function candidate(overrides: Partial<LabelCandidate> & { id: string }): LabelCandidate {
  return {
    x: 0,
    y: 0,
    anchor: 'start',
    width: 60,
    height: 14,
    angle: 0,
    radius: 10,
    ...overrides,
  };
}

const overlaps = (a: LabelRect, b: LabelRect) =>
  a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

describe('svgLabelLayout', () => {
  it('不重叠的候选各自保留在首选位置', () => {
    const placements = resolveLabelPlacements([
      candidate({ id: 'a', x: 100, y: 100, angle: 0 }),
      candidate({ id: 'b', x: 100, y: 300, angle: 0 }),
    ]);
    expect(placements.get('a')?.x).toBe(100);
    expect(placements.get('b')?.x).toBe(100);
  });

  it('相邻标签会错开而不是叠在一起（重影修复的核心）', () => {
    const placements = resolveLabelPlacements([
      candidate({ id: 'a', x: 300, y: 100, angle: -Math.PI / 2 + 0.05 }),
      candidate({ id: 'b', x: 320, y: 104, angle: -Math.PI / 2 + 0.25 }),
    ]);
    expect(placements.size).toBe(2);
    const a = placements.get('a')!;
    const b = placements.get('b')!;
    const rectA: LabelRect = {
      left: Math.min(a.x, a.anchor === 'end' ? a.x - 60 : a.x),
      right: Math.min(a.x, a.anchor === 'end' ? a.x - 60 : a.x) + 60,
      top: a.y - 11,
      bottom: a.y + 4,
    };
    const rectB: LabelRect = {
      left: Math.min(b.x, b.anchor === 'end' ? b.x - 60 : b.x),
      right: Math.min(b.x, b.anchor === 'end' ? b.x - 60 : b.x) + 60,
      top: b.y - 11,
      bottom: b.y + 4,
    };
    expect(overlaps(rectA, rectB)).toBe(false);
  });

  it('避让中心文字与节点圆', () => {
    const center: LabelRect = { left: 240, top: 140, right: 360, bottom: 180 };
    const placements = resolveLabelPlacements(
      [candidate({ id: 'a', x: 300, y: 150, angle: 0 })],
      [center],
    );
    const placement = placements.get('a');
    expect(placement).toBeTruthy();
    expect(placement!.y).not.toBe(150);
  });

  it('画布边界内的标签不会被裁切', () => {
    const placements = resolveLabelPlacements(
      [candidate({ id: 'edge', x: 6, y: 20, anchor: 'start', angle: Math.PI })],
      [],
      { width: 400, height: 200 },
    );
    const placement = placements.get('edge');
    if (placement) {
      const left = placement.anchor === 'end' ? placement.x - 60 : placement.x;
      expect(left).toBeGreaterThanOrEqual(0);
    }
  });

  it('实在放不下时宁可不画，也不产生重叠', () => {
    const blockers: LabelRect[] = [];
    // 用障碍物铺满整个候选区域
    for (let y = 0; y < 200; y += 8) {
      blockers.push({ left: 0, top: y, right: 400, bottom: y + 8 });
    }
    const placements = resolveLabelPlacements(
      [candidate({ id: 'a', x: 200, y: 100, angle: 0 })],
      blockers,
      { width: 400, height: 200 },
    );
    expect(placements.size).toBe(0);
  });

  it('文本宽度估算：中文按 1em、ASCII 更窄', () => {
    expect(estimateTextWidth('银行', 12)).toBe(24);
    expect(estimateTextWidth('BK', 12)).toBeLessThan(24);
    expect(estimateTextWidth('银行BK', 12)).toBeGreaterThan(24);
  });
});
