import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { DataTooltipProvider } from '../DataTooltipProvider';

const renderWithProvider = (tree: React.ReactNode) =>
  render(
    <>
      <DataTooltipProvider />
      {tree}
    </>,
  );

describe('DataTooltipProvider', () => {
  it('data-tooltip 悬停时渲染主题化气泡，移出后消失', () => {
    renderWithProvider(
      <button type="button" data-tooltip="快捷补仓建仓 (+100股)">
        +
      </button>,
    );
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();

    const button = screen.getByRole('button');
    fireEvent.mouseOver(button);
    expect(screen.getByRole('tooltip')).toHaveTextContent('快捷补仓建仓 (+100股)');

    fireEvent.mouseOut(button);
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('交互元素的原生 title 被接管：气泡展示文案，悬停期间移除属性、移出后还原', () => {
    renderWithProvider(
      <button type="button" title="加入个股栏进行深度分析与回测">
        分析
      </button>,
    );
    const button = screen.getByRole('button');
    expect(button).toHaveAttribute('title', '加入个股栏进行深度分析与回测');

    fireEvent.mouseOver(button);
    expect(screen.getByRole('tooltip')).toHaveTextContent('加入个股栏进行深度分析与回测');
    expect(button).not.toHaveAttribute('title');

    fireEvent.mouseOut(button);
    expect(button).toHaveAttribute('title', '加入个股栏进行深度分析与回测');
  });

  it('信息型 title（非交互元素）保持原状，不受接管', () => {
    renderWithProvider(
      <div data-testid="cell" title="白酒: +2.5%">
        白酒
      </div>,
    );
    fireEvent.mouseOver(screen.getByTestId('cell'));

    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    expect(screen.getByTestId('cell')).toHaveAttribute('title', '白酒: +2.5%');
  });
});
