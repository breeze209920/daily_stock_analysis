import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { KLineViewButton } from '../KLineViewButton';

vi.mock('../StockKLineDrawer', () => ({
  StockKLineDrawer: (props: { isOpen: boolean; stockCode: string | null; stockName: string | null }) => (
    <div data-testid="kline-drawer" data-open={props.isOpen ? 'true' : 'false'}>
      {props.stockCode}|{props.stockName ?? ''}
    </div>
  ),
}));

const getRealtimeQuote = vi.hoisted(() => vi.fn());

vi.mock('../../../api/kline', () => ({
  klineApi: {
    getRealtimeQuote,
  },
}));

describe('KLineViewButton', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getRealtimeQuote.mockReset();
    // 默认返回一个有效名称，避免未设置实现时返回 undefined 导致 then 链报错
    getRealtimeQuote.mockResolvedValue({ stockName: '贵州茅台', stockCode: '600519' });
  });

  it('renders for a plain A-share code and opens the drawer on click', () => {
    render(<KLineViewButton code="600519" name="贵州茅台" />);
    const button = screen.getByRole('button', { name: 'K线' });
    expect(button).toBeInTheDocument();

    fireEvent.click(button);
    expect(screen.getByTestId('kline-drawer')).toHaveAttribute('data-open', 'true');
    expect(screen.getByTestId('kline-drawer')).toHaveTextContent('600519');
  });

  it('normalizes SZ-prefixed codes before opening the drawer', () => {
    render(<KLineViewButton code="SZ000001" />);
    fireEvent.click(screen.getByRole('button', { name: 'K线' }));
    expect(screen.getByTestId('kline-drawer')).toHaveTextContent('000001');
  });

  it('resolves the stock name via realtime quote when name is not provided', async () => {
    render(<KLineViewButton code="600519" />);
    await waitFor(() => expect(getRealtimeQuote).toHaveBeenCalledWith('600519'));

    fireEvent.click(screen.getByRole('button', { name: 'K线' }));
    expect(screen.getByTestId('kline-drawer')).toHaveTextContent('600519|贵州茅台');
  });

  it('shows the resolved name next to the button when showName is enabled', async () => {
    getRealtimeQuote.mockResolvedValue({ stockName: '宁德时代', stockCode: '300750' });
    render(<KLineViewButton code="300750" showName />);
    await waitFor(() => expect(screen.getByText('宁德时代')).toBeInTheDocument());
  });

  it('does not fetch again for a cached name', async () => {
    getRealtimeQuote.mockResolvedValue({ stockName: '五粮液', stockCode: '000858' });
    const first = render(<KLineViewButton code="000858" showName />);
    await waitFor(() => expect(getRealtimeQuote).toHaveBeenCalledTimes(1));
    first.unmount();

    getRealtimeQuote.mockClear();
    render(<KLineViewButton code="000858" showName />);
    await waitFor(() => expect(screen.getByText('五粮液')).toBeInTheDocument());
    expect(getRealtimeQuote).not.toHaveBeenCalled();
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
