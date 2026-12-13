import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { HoldingForecastHelpButton } from '../HoldingForecastHelp';

describe('HoldingForecastHelpButton 四价预测条帮助', () => {
  it('点击「?」打开说明，完整覆盖数字口径、紫色标尺与使用提醒', () => {
    render(<HoldingForecastHelpButton />);
    const trigger = screen.getByTestId('holding-forecast-help-trigger');
    expect(trigger.getAttribute('aria-label')).toBe('查看四价预测条说明');
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(trigger);

    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    const text = screen.getByTestId('holding-forecast-help-content').textContent ?? '';
    expect(text).toContain('较成本');
    expect(text).toContain('不是胜率');
    expect(text).toContain('预测区间');
    expect(text).toContain('停板');
    expect(text).toContain('不会自动下单');
    expect(text).toContain('涨跌停带');
  });

  it('ESC 关闭后可再次打开', () => {
    render(<HoldingForecastHelpButton />);
    const trigger = screen.getByTestId('holding-forecast-help-trigger');

    fireEvent.click(trigger);
    expect(screen.getByRole('dialog')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(trigger);
    expect(screen.getByRole('dialog')).toBeTruthy();
  });

  it('点击遮罩关闭说明', () => {
    render(<HoldingForecastHelpButton />);
    fireEvent.click(screen.getByTestId('holding-forecast-help-trigger'));
    const dialog = screen.getByRole('dialog');
    expect(dialog.parentElement).toBeTruthy();
    fireEvent.click(dialog.parentElement!);
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
