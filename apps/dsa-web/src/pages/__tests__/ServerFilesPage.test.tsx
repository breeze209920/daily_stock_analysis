import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ServerFilesPage } from '../ServerFilesPage';

const swrResponse: { value: any } = {
  value: { data: null, error: null, isLoading: false, mutate: vi.fn() },
};

vi.mock('swr', () => ({
  default: () => swrResponse.value,
}));

vi.mock('../../api/system', () => ({
  systemApi: { getServerTree: vi.fn() },
}));

const entry = (over: Record<string, unknown> = {}) => ({
  name: 'main.py',
  type: 'file',
  path: 'main.py',
  size: 2048,
  mtime: '2026-08-15T23:00:00+08:00',
  md5: null,
  ...over,
});

describe('ServerFilesPage', () => {
  beforeEach(() => {
    swrResponse.value = { data: null, error: null, isLoading: false, mutate: vi.fn() };
  });

  it('renders the deploy fingerprint and file list', () => {
    swrResponse.value = {
      data: {
        root: '/root/daily_stock_analysis',
        path: '',
        version: { version: '1.0.0', build_time: '2026-08-15T22:57:19+08:00', frontend_md5: 'abc', backend_md5: 'def', git_sha: '16decf0' },
        entries: [entry(), entry({ name: 'src', type: 'dir', path: 'src', size: null, md5: null })],
      },
      error: null,
      isLoading: false,
      mutate: vi.fn(),
    };
    render(<ServerFilesPage />);

    expect(screen.getByText('服务器目录浏览')).toBeInTheDocument();
    expect(screen.getByText('1.0.0')).toBeInTheDocument();
    expect(screen.getByText('abc')).toBeInTheDocument();
    expect(screen.getByText('main.py')).toBeInTheDocument();
    expect(screen.getByText('src/')).toBeInTheDocument();
    expect(screen.getByText('2.0 KB')).toBeInTheDocument();
  });

  it('shows login hint when the request is unauthorized', () => {
    swrResponse.value = {
      data: null,
      error: { response: { status: 401 } },
      isLoading: false,
      mutate: vi.fn(),
    };
    render(<ServerFilesPage />);
    expect(screen.getByText(/需要登录/)).toBeInTheDocument();
  });

  it('toggles md5 hashes on demand', () => {
    swrResponse.value = {
      data: {
        root: '/root/daily_stock_analysis',
        path: '',
        version: {},
        entries: [entry({ md5: '0123456789abcdef0123456789abcdef' })],
      },
      error: null,
      isLoading: false,
      mutate: vi.fn(),
    };
    render(<ServerFilesPage />);
    expect(screen.queryByText('0123456789abcdef0123456789abcdef')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox'));
    swrResponse.value = {
      data: {
        root: '/root/daily_stock_analysis',
        path: '',
        version: {},
        entries: [entry({ md5: '0123456789abcdef0123456789abcdef' })],
      },
      error: null,
      isLoading: false,
      mutate: vi.fn(),
    };
    render(<ServerFilesPage />);
    expect(screen.getByText('0123456789abcdef0123456789abcdef')).toBeInTheDocument();
  });
});
