import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { MarketForceIndustry } from '../../../api/marketForceMap';
import { FACTOR_DEFINITIONS, buildFactorModel } from '../../../utils/forceFactorModel';
import { FactorForceCanvas } from '../FactorForceCanvas';

const industries: MarketForceIndustry[] = [
  { code: '801080', name: '电子', level: 1, metrics: { changePct: 1.2, amountYi: 512 } },
  { code: '801780', name: '银行', level: 1, metrics: { changePct: -0.4, amountYi: 308 } },
];
const factorModel = buildFactorModel(industries);
// 节点顺序：市场中枢(1) + 因子(FACTOR_DEFINITIONS) + 一级行业(2)
const TOTAL_NODES = 1 + FACTOR_DEFINITIONS.length + industries.length;

describe('FactorForceCanvas · 画布交互的键盘等价入口', () => {
  it('方向键切换节点焦点并激活行业，Esc 清除焦点', () => {
    const onSelectIndustry = vi.fn();
    const onSelectStock = vi.fn();
    render(
      <FactorForceCanvas
        industries={industries}
        stocks={{}}
        factorModel={factorModel}
        onSelectIndustry={onSelectIndustry}
        onSelectStock={onSelectStock}
      />,
    );

    const canvas = screen.getByRole('application');
    const status = screen.getByTestId('factor-force-keyboard-status');
    expect(canvas).toHaveAttribute('tabindex', '0');
    expect(canvas.getAttribute('aria-label')).toContain('方向键切换节点');

    fireEvent.keyDown(canvas, { key: 'ArrowRight' });
    expect(status).toHaveTextContent(new RegExp(`节点 1/${TOTAL_NODES}`));

    fireEvent.keyDown(canvas, { key: 'End' });
    expect(status).toHaveTextContent(new RegExp(`节点 ${TOTAL_NODES}/${TOTAL_NODES}.*银行`));
    fireEvent.keyDown(canvas, { key: 'Enter' });
    expect(onSelectIndustry).toHaveBeenLastCalledWith('801780');

    fireEvent.keyDown(canvas, { key: 'ArrowLeft' });
    expect(status).toHaveTextContent(new RegExp(`节点 ${TOTAL_NODES - 1}/${TOTAL_NODES}.*电子`));
    fireEvent.keyDown(canvas, { key: ' ' });
    expect(onSelectIndustry).toHaveBeenLastCalledWith('801080');

    fireEvent.keyDown(canvas, { key: 'Escape' });
    expect(status).toHaveTextContent('');
  });

  it('Enter 激活因子节点等价于鼠标点击（切换因子高亮）', () => {
    render(
      <FactorForceCanvas industries={industries} stocks={{}} factorModel={factorModel} />,
    );
    const canvas = screen.getByRole('application');
    const firstFactor = FACTOR_DEFINITIONS[0];

    fireEvent.keyDown(canvas, { key: 'Home' });
    fireEvent.keyDown(canvas, { key: 'ArrowRight' });
    expect(screen.getByTestId('factor-force-keyboard-status')).toHaveTextContent(
      new RegExp(`节点 2/.*${firstFactor.label}`),
    );

    const factorButton = screen.getByRole('button', { name: firstFactor.shortLabel });
    expect(factorButton.className).not.toContain('is-active');

    fireEvent.keyDown(canvas, { key: 'Enter' });
    expect(screen.getByRole('button', { name: firstFactor.shortLabel }).className).toContain('is-active');
  });
});
