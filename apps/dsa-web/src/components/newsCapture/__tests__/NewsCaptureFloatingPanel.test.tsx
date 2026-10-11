import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NewsCaptureFloatingPanel } from '../NewsCaptureFloatingPanel';
import { useNewsCaptureStore } from '../../../stores/newsCaptureStore';
import type { NewsCaptureItem } from '../../../api/newsCapture';

const listMock = vi.fn();
const createMock = vi.fn();
const fetchMock = vi.fn();

vi.mock('../../../api/newsCapture', () => ({
  newsCaptureApi: {
    list: (...args: unknown[]) => listMock(...args),
    create: (...args: unknown[]) => createMock(...args),
    fetchPage: (...args: unknown[]) => fetchMock(...args),
    update: vi.fn(),
    remove: vi.fn(),
    clear: vi.fn(),
    uploadScreenshot: vi.fn(),
    rerunOcr: vi.fn(),
    imageUrl: (id: number) => `/image/${id}`,
  },
}));

vi.mock('../../common', async () => {
  const actual = await vi.importActual<typeof import('../../common')>('../../common');
  return {
    ...actual,
    notification: { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() },
  };
});

const item = (over: Partial<NewsCaptureItem> = {}): NewsCaptureItem => ({
  id: 1,
  title: '茅台批价企稳',
  url: 'https://example.com/a',
  source: '示例财经',
  note: '',
  tags: '白酒',
  structured: null,
  ocr_text: '600519 贵州茅台 +3.21%',
  ocr_status: 'ok',
  has_image: true,
  image_mime: 'image/webp',
  image_width: 1200,
  image_height: 800,
  image_bytes: 102400,
  thumb_bytes: 4096,
  original_bytes: 2048000,
  captured_at: '2026-10-11T15:30:00',
  created_at: '2026-10-11T15:30:00',
  updated_at: '2026-10-11T15:30:00',
  ...over,
});

describe('NewsCaptureFloatingPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listMock.mockResolvedValue([]);
    useNewsCaptureStore.setState({ open: false });
  });

  it('默认收起，开关打开后才渲染悬浮面板', async () => {
    const { rerender } = render(<NewsCaptureFloatingPanel />);
    expect(screen.queryByTestId('news-capture-panel')).toBeNull();

    useNewsCaptureStore.setState({ open: true });
    rerender(<NewsCaptureFloatingPanel />);
    expect(screen.getByTestId('news-capture-panel')).toBeInTheDocument();
    await waitFor(() => expect(listMock).toHaveBeenCalled());
  });

  it('抓取网址后自动带出标题，保存时提交结构化数据', async () => {
    useNewsCaptureStore.setState({ open: true });
    fetchMock.mockResolvedValue({
      title: '茅台：批价企稳',
      description: '渠道反馈批价回升',
      site_name: '示例财经',
    });
    createMock.mockResolvedValue(item());

    render(<NewsCaptureFloatingPanel />);
    fireEvent.change(screen.getByPlaceholderText('粘贴资讯网页地址'), {
      target: { value: 'https://example.com/a' },
    });
    fireEvent.click(screen.getByRole('button', { name: '抓取' }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('https://example.com/a'));
    await waitFor(() =>
      expect(screen.getByPlaceholderText('标题（抓取后自动带出）')).toHaveValue('茅台：批价企稳'),
    );

    fireEvent.click(screen.getByRole('button', { name: '保存记录' }));
    await waitFor(() => expect(createMock).toHaveBeenCalled());
    const payload = createMock.mock.calls[0][0] as Record<string, unknown>;
    expect(payload.url).toBe('https://example.com/a');
    expect((payload.structured as Record<string, unknown>).site_name).toBe('示例财经');
  });

  it('列表展示记录并支持选中查看提取文字与压缩收益', async () => {
    useNewsCaptureStore.setState({ open: true });
    listMock.mockResolvedValue([item()]);

    render(<NewsCaptureFloatingPanel />);
    expect(await screen.findByText('茅台批价企稳')).toBeInTheDocument();

    fireEvent.click(screen.getByText('茅台批价企稳'));
    await waitFor(() => expect(screen.getByText(/截图文字/)).toBeInTheDocument());
    expect(screen.getByText(/600519 贵州茅台/)).toBeInTheDocument();
    expect(screen.getByText(/省 95%/)).toBeInTheDocument();
  });
});
