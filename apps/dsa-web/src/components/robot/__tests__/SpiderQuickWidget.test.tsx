import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SpiderQuickWidget } from '../SpiderQuickWidget';
import { useCrawlerStore } from '../../../stores/crawlerStore';

vi.mock('framer-motion', async () => {
  const React = await import('react');
  return {
    motion: {
      div: ({ children }: { children?: ReactNode }) => React.createElement('div', null, children),
    },
  };
});

vi.mock('../../common/CrawlerSpiderPanel', async () => {
  const React = await import('react');
  return {
    CrawlerSpiderPanel: ({ onFullscreenChange }: {
      onFullscreenChange?: (open: boolean) => void;
    }) => React.createElement(
      'button',
      {
        type: 'button',
        'data-testid': 'mock-fullscreen',
        onClick: () => onFullscreenChange?.(false),
      },
      '关闭全屏',
    ),
  };
});

vi.mock('../../common', async () => {
  const React = await import('react');
  return {
    Tooltip: ({ children }: { children?: ReactNode }) => React.createElement(
      React.Fragment,
      null,
      children,
    ),
  };
});

vi.mock('../SpiderCrawlSummary', async () => {
  const React = await import('react');
  return {
    SpiderCrawlSummary: ({ stockCode, onClose }: {
      stockCode?: string;
      onClose?: () => void;
    }) => React.createElement(
      'div',
      { 'data-testid': 'mock-persistent-summary' },
      stockCode,
      React.createElement(
        'button',
        { type: 'button', onClick: onClose },
        '关闭结果',
      ),
    ),
  };
});

vi.mock('../../../utils/wsClient', () => ({
  wsClient: { send: vi.fn() },
}));

describe('SpiderQuickWidget full-page result persistence', () => {
  beforeEach(() => {
    useCrawlerStore.setState({
      enabled: true,
      activeStock: '600623',
      stateByCode: {},
    });
  });

  afterEach(() => {
    cleanup();
  });

  it('keeps the result panel after the fullscreen panel closes', () => {
    render(<SpiderQuickWidget />);

    fireEvent.click(screen.getByLabelText('打开蜘蛛全页自动采集'));
    expect(screen.getByTestId('mock-fullscreen')).toBeInTheDocument();
    expect(screen.queryByTestId('spider-persistent-result')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('mock-fullscreen'));

    expect(screen.queryByTestId('mock-fullscreen')).not.toBeInTheDocument();
    expect(screen.getByTestId('spider-persistent-result')).toHaveTextContent('600623');

    fireEvent.click(screen.getByText('关闭结果'));
    expect(screen.queryByTestId('spider-persistent-result')).not.toBeInTheDocument();
  });
});
