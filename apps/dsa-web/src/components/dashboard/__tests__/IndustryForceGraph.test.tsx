import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { IndustryForceGraph } from '../IndustryForceGraph';
import type { ForceNodeInput } from '../../../utils/forceGraphLayout';

const CHILD = (over: Partial<ForceNodeInput> = {}): ForceNodeInput => ({
  code: '801016.SI',
  name: '种植业',
  changePct: 1.2,
  amountYi: 120,
  memberCount: 12,
  memberTotal: 12,
  upCount: 8,
  downCount: 4,
  flatCount: 0,
  children: [],
  ...over,
});

const INDUSTRIES: ForceNodeInput[] = [
  {
    code: '801010.SI',
    name: '农林牧渔',
    changePct: 1.1,
    amountYi: 300,
    memberCount: 30,
    memberTotal: 30,
    upCount: 20,
    downCount: 9,
    flatCount: 1,
    children: [CHILD()],
  },
  {
    code: '801080.SI',
    name: '电子',
    changePct: -0.8,
    amountYi: 900,
    memberCount: 42,
    memberTotal: 42,
    upCount: 12,
    downCount: 30,
    flatCount: 0,
    children: [CHILD({ code: '801081.SI', name: '半导体' })],
  },
];

/** jsdom 里 canvas 没有真实布局，手动给一个矩形，点击才能换算成画布内坐标。 */
const stubCanvasRect = (canvas: HTMLElement, width = 720, height = 420) => {
  canvas.getBoundingClientRect = () =>
    ({ left: 0, top: 0, right: width, bottom: height, width, height, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
};

const clickCanvasCenter = () => {
  const canvas = screen.getByTestId('industry-force-canvas');
  stubCanvasRect(canvas);
  // 圆心 = 大盘节点（组件默认 720x420）
  fireEvent.click(canvas, { clientX: 360, clientY: 210 });
  return canvas;
};

describe('IndustryForceGraph', () => {
  it('点圆心的大盘节点走「看大盘」回调，而不是就地展开', () => {
    const onOpenMarket = vi.fn();
    render(<IndustryForceGraph industries={INDUSTRIES} onOpenMarket={onOpenMarket} />);

    const wrap = screen.getByTestId('industry-force-graph');
    const expandedBefore = wrap.getAttribute('data-expanded');

    clickCanvasCenter();

    expect(onOpenMarket).toHaveBeenCalledTimes(1);
    // 展开状态不该被这次点击改动（展开/收起交给了右上角按钮）
    expect(wrap.getAttribute('data-expanded')).toBe(expandedBefore);
  });

  it('没有传回调时点圆心不报错', () => {
    render(<IndustryForceGraph industries={INDUSTRIES} />);
    expect(() => clickCanvasCenter()).not.toThrow();
  });

  it('右上角按钮一键展开 / 收起全部二级行业', () => {
    render(<IndustryForceGraph industries={INDUSTRIES} />);
    const wrap = screen.getByTestId('industry-force-graph');
    const button = screen.getByTestId('industry-force-toggle-all');

    // 默认展开成交额前几个大类：这里两个大类都在默认集合里
    expect(Number(wrap.getAttribute('data-expanded'))).toBeGreaterThan(0);

    fireEvent.click(button);
    expect(Number(wrap.getAttribute('data-expanded'))).toBe(0);

    fireEvent.click(button);
    expect(Number(wrap.getAttribute('data-expanded'))).toBe(INDUSTRIES.length);
  });

  it('画布给出可读的 aria 说明，且不渲染任何说明性文案', () => {
    render(<IndustryForceGraph industries={INDUSTRIES} />);
    const canvas = screen.getByTestId('industry-force-canvas');

    expect(canvas.getAttribute('aria-label')).toContain('行业势力图');
    expect(canvas.getAttribute('aria-label')).toContain('电子');
    // 不在界面里写「怎么用」的说明文字（只有色彩图例）
    expect(screen.queryByText(/点击|悬停|拖动/)).toBeNull();
  });
});
