import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { KLineViewButton } from '../KLineViewButton';

vi.mock('../StockKLineDrawer', () => ({
  StockKLineDrawer: (props: { isOpen: boolean; stockCode: string | null }) => (
    <div data-testid="kline-drawer" data-open={props.isOpen ? 'true' : 'false'}>
      {props.stockCode}
    </div>
  ),
}));

describe('KLineViewButton', () => {
  it('renders for a plain A-share code and opens the drawer on click', () => {
    render(<KLineViewButton code="600519" name="贵州茅台" />);
    const button = screen.getByRole('button', { name: 'K线' });
    expect(button).toBeInTheDocument();

    fireEvent.click(button);
    expect(screen.getByTestId('kline-drawer')).toHaveAttribute('data-open', 'true');
    expect(screen.getByTestId('kline-drawer')).toHaveTextContent('600519');
  });

  it('normalizes SH/SZ-prefixed codes before opening the drawer', () => {
    render(<KLineViewButton code="SH600519" />);
    fireEvent.click(screen.getByRole('button', { name: 'K线' }));
    expect(screen.getByTestId('kline-drawer')).toHaveTextContent('600519');
  });

  it('renders nothing for non-A-share targets (HK / account names / market scopes)', () => {
    const { container, rerender } = render(<KLineViewButton code="HK00700" />);
    expect(container.firstChild).toBeNull();

    rerender(<KLineViewButton code="portfolio-9" />);
    expect(container.firstChild).toBeNull();

    rerender(<KLineViewButton code="" />);
    expect(container.firstChild).toBeNull();
  });

  it('stops event propagation so row clicks are not swallowed', () => {
    const onRowClick = vi.fn();
    render(
      // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions
      <div onClick={onRowClick}>
        <KLineViewButton code="300750" />
      </div>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'K线' }));
    expect(onRowClick).not.toHaveBeenCalled();
  });
});
