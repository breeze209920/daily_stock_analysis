import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntelligentImport } from '../IntelligentImport';
import { SystemConfigConflictError } from '../../../api/systemConfig';

const { parseImport, update, onMerged, extractFromImage } = vi.hoisted(() => ({
  parseImport: vi.fn(),
  update: vi.fn(),
  onMerged: vi.fn(),
  extractFromImage: vi.fn(),
}));

vi.mock('../../../api/stocks', () => ({
  stocksApi: {
    parseImport,
    extractFromImage,
  },
}));

vi.mock('../../../api/systemConfig', async () => {
  const actual = await vi.importActual<typeof import('../../../api/systemConfig')>('../../../api/systemConfig');
  return {
    ...actual,
    systemConfigApi: {
      ...actual.systemConfigApi,
      update,
    },
  };
});

describe('IntelligentImport', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('opens the matching hidden file input when the picker buttons are clicked', () => {
    const { container } = render(
      <IntelligentImport
        stockListValue="SH600000"
        configVersion="v1"
        maskToken="******"
        onMerged={onMerged}
      />,
    );

    const inputs = container.querySelectorAll('input[type="file"]');
    expect(inputs).toHaveLength(2);

    const imageClick = vi.fn();
    const dataClick = vi.fn();

    Object.defineProperty(inputs[0], 'click', {
      value: imageClick,
      configurable: true,
    });
    Object.defineProperty(inputs[1], 'click', {
      value: dataClick,
      configurable: true,
    });

    fireEvent.click(screen.getByRole('button', { name: '选择图片' }));
    fireEvent.click(screen.getByRole('button', { name: '选择文件' }));

    expect(imageClick).toHaveBeenCalledTimes(1);
    expect(dataClick).toHaveBeenCalledTimes(1);
  });

  it('does not open hidden file inputs when the import actions are disabled', () => {
    const { container } = render(
      <IntelligentImport
        stockListValue="SH600000"
        configVersion="v1"
        maskToken="******"
        onMerged={onMerged}
        disabled
      />,
    );

    const inputs = container.querySelectorAll('input[type="file"]');
    expect(inputs).toHaveLength(2);

    const imageClick = vi.fn();
    const dataClick = vi.fn();

    Object.defineProperty(inputs[0], 'click', {
      value: imageClick,
      configurable: true,
    });
    Object.defineProperty(inputs[1], 'click', {
      value: dataClick,
      configurable: true,
    });

    fireEvent.click(screen.getByRole('button', { name: '选择图片' }));
    fireEvent.click(screen.getByRole('button', { name: '选择文件' }));

    expect(imageClick).not.toHaveBeenCalled();
    expect(dataClick).not.toHaveBeenCalled();
  });

  it('refreshes config state after a config version conflict', async () => {
    parseImport.mockResolvedValue({
      items: [{ code: 'SZ000001', name: 'Ping An Bank', confidence: 'high' }],
      codes: [],
    });
    update.mockRejectedValue(
      new SystemConfigConflictError('配置版本冲突', 'v2'),
    );

    render(
      <IntelligentImport
        stockListValue="SH600000"
        configVersion="v1"
        maskToken="******"
        onMerged={onMerged}
      />,
    );

    fireEvent.change(screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...'), {
      target: { value: '000001' },
    });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));

    await screen.findByText('SZ000001');

    fireEvent.click(screen.getByRole('button', { name: '合并到自选股' }));

    await waitFor(() => {
      expect(update).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(onMerged).toHaveBeenCalledWith('SH600000,SZ000001');
    });
    expect(await screen.findByText('配置已更新，请再次点击「合并到自选股」')).toBeInTheDocument();
  });

  it('normalizes existing mixed separators when merging into watchlist', async () => {
    parseImport.mockResolvedValue({
      items: [{ code: 'HK00700', name: 'Tencent', confidence: 'high' }],
      codes: [],
    });
    update.mockResolvedValue({ success: true });

    render(
      <IntelligentImport
        stockListValue="SH600000，SH600519 AAPL"
        configVersion="v1"
        maskToken="******"
        onMerged={onMerged}
      />,
    );

    fireEvent.change(screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...'), {
      target: { value: 'HK00700' },
    });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));

    await screen.findByText('HK00700');

    fireEvent.click(screen.getByRole('button', { name: '合并到自选股' }));

    await waitFor(() => {
      expect(update).toHaveBeenCalledWith({
        configVersion: 'v1',
        maskToken: '******',
        reloadNow: true,
        items: [{ key: 'STOCK_LIST', value: 'SH600000,SH600519,AAPL,HK00700' }],
      });
    });
    await waitFor(() => {
      expect(onMerged).toHaveBeenCalledWith('SH600000,SH600519,AAPL,HK00700');
    });
  });
  it('extracts stock items from a dropped image and renders confidence badges', async () => {
    extractFromImage.mockResolvedValue({
      items: [
        { code: 'SH600519', name: '贵州茅台', confidence: 'high' },
        { code: 'SZ000001', name: null, confidence: 'low' },
        { code: 'HK00700', name: '腾讯控股', confidence: 'medium' },
      ],
      codes: [],
    });

    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );

    const dropZone = container.querySelector('[class*="min-h-[96px]"]')!;
    const file = new File(['fake'], 'screenshot.png', { type: 'image/png' });
    fireEvent.drop(dropZone, { dataTransfer: { files: [file] } });

    expect(await screen.findByText('SH600519')).toBeInTheDocument();
    expect(screen.getByText('(贵州茅台)')).toBeInTheDocument();
    expect(screen.getByText('(腾讯控股)')).toBeInTheDocument();
    expect(screen.getAllByText('高').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('中').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('低').length).toBeGreaterThanOrEqual(1);
    expect(extractFromImage).toHaveBeenCalledWith(file);
  });

  it('rejects image files with an unsupported extension', async () => {
    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );
    const imageInput = container.querySelector('#intelligent-import-image')!;
    fireEvent.change(imageInput, { target: { files: [new File(['x'], 'scan.pdf', { type: 'application/pdf' })] } });
    expect(await screen.findByText('图片仅支持 JPG、PNG、WebP、GIF')).toBeInTheDocument();
    expect(extractFromImage).not.toHaveBeenCalled();
  });

  it('rejects image files larger than 5MB', async () => {
    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );
    const dropZone = container.querySelector('[class*="min-h-[96px]"]')!;
    const big = new File([new ArrayBuffer(5 * 1024 * 1024 + 1)], 'big.png', { type: 'image/png' });
    fireEvent.drop(dropZone, { dataTransfer: { files: [big] } });
    expect(await screen.findByText('图片不超过 5MB')).toBeInTheDocument();
    expect(extractFromImage).not.toHaveBeenCalled();
  });

  it('maps image recognition failures to a rate-limit response message', async () => {
    extractFromImage.mockRejectedValue({ response: { status: 429 }, data: { detail: 'Too Many Requests' } });
    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );
    const imageInput = container.querySelector('#intelligent-import-image')!;
    fireEvent.change(imageInput, { target: { files: [new File(['x'], 'a.png', { type: 'image/png' })] } });
    expect(await screen.findByText('请求未成功完成（HTTP 429）。')).toBeInTheDocument();
  });

  it('surfaces the parsed message when image recognition fails', async () => {
    extractFromImage.mockRejectedValue(new Error('vision api exploded'));
    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );
    const dropZone = container.querySelector('[class*="min-h-[96px]"]')!;
    fireEvent.drop(dropZone, { dataTransfer: { files: [new File(['x'], 'a.png', { type: 'image/png' })] } });
    expect(await screen.findByText('vision api exploded')).toBeInTheDocument();
  });

  it('parses dropped data files and rejects oversized ones', async () => {
    parseImport.mockResolvedValue({ items: [{ code: 'SH601318', name: '中国平安', confidence: 'high' }], codes: [] });
    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );
    const dropZone = container.querySelector('[class*="min-h-[96px]"]')!;
    fireEvent.drop(dropZone, { dataTransfer: { files: [new File(['a,b,c'], 'list.csv', { type: 'text/csv' })] } });
    expect(await screen.findByText('SH601318')).toBeInTheDocument();

    fireEvent.drop(dropZone, { dataTransfer: { files: [new File([new ArrayBuffer(2 * 1024 * 1024 + 1)], 'big.csv', { type: 'text/csv' })] } });
    expect(await screen.findByText('文件不超过 2MB')).toBeInTheDocument();
  });

  it('parses pasted text, clears the textarea and handles failures', async () => {
    parseImport.mockResolvedValue({ items: [{ code: 'SH600036', name: '招商银行', confidence: 'medium' }], codes: [] });
    render(<IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />);

    const textarea = screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...');
    fireEvent.change(textarea, { target: { value: '600036 招商银行' } });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));

    expect(await screen.findByText('SH600036')).toBeInTheDocument();
    expect(textarea).toHaveValue('');
    expect(parseImport).toHaveBeenCalledWith(undefined, '600036 招商银行');

    parseImport.mockRejectedValue(new Error('bad format'));
    fireEvent.change(textarea, { target: { value: '^^^' } });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));
    expect(await screen.findByText('bad format')).toBeInTheDocument();
  });

  it('rejects pasted text over 100KB', async () => {
    render(<IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />);
    const textarea = screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...');
    fireEvent.change(textarea, { target: { value: 'A'.repeat(100 * 1024 + 1) } });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));
    expect(await screen.findByText('粘贴文本不超过 100KB')).toBeInTheDocument();
    expect(parseImport).not.toHaveBeenCalled();
  });

  it('ignores empty pastes and highlights the drop zone while dragging', () => {
    const { container } = render(
      <IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />,
    );
    fireEvent.click(screen.getByRole('button', { name: '解析' }));
    expect(parseImport).not.toHaveBeenCalled();

    const dropZone = container.querySelector('[class*="min-h-[96px]"]')!;
    fireEvent.dragOver(dropZone);
    expect(dropZone.className).toContain('settings-drag-active');
    fireEvent.dragLeave(dropZone);
    expect(dropZone.className).not.toContain('settings-drag-active');
  });

  it('manages the imported item list with toggle, select-all, remove and clear actions', async () => {
    parseImport.mockResolvedValue({
      items: [
        { code: 'SH600519', name: '贵州茅台', confidence: 'high' },
        { code: 'SZ000001', name: null, confidence: 'low' },
      ],
      codes: [],
    });
    render(<IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />);
    fireEvent.change(screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...'), { target: { value: '600519,000001' } });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));
    await screen.findByText('SH600519');

    // 全选 → 合并按钮可用
    fireEvent.click(screen.getByRole('button', { name: '全选当前' }));
    // 取消选择
    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    // 移除单条
    fireEvent.click(screen.getAllByRole('button', { name: '×' })[0]);
    expect(screen.queryByText('SH600519')).not.toBeInTheDocument();
    // 清空
    fireEvent.click(screen.getByRole('button', { name: '清空' }));
    expect(screen.queryByText('SZ000001')).not.toBeInTheDocument();
  });

  it('requires a loaded config before merging', async () => {
    parseImport.mockResolvedValue({ items: [{ code: 'SH600519', confidence: 'high' }], codes: [] });
    render(<IntelligentImport stockListValue="" configVersion="" maskToken="******" onMerged={onMerged} />);
    fireEvent.change(screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...'), { target: { value: '600519' } });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));
    await screen.findByText('SH600519');
    fireEvent.click(screen.getByRole('button', { name: '合并到自选股' }));
    expect(await screen.findByText('请先加载配置后再合并')).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });

  it('shows the raw error when the merge request fails', async () => {
    parseImport.mockResolvedValue({ items: [{ code: 'SH600519', confidence: 'high' }], codes: [] });
    update.mockRejectedValue(new Error('backend down'));
    render(<IntelligentImport stockListValue="" configVersion="v1" maskToken="******" onMerged={onMerged} />);
    fireEvent.change(screen.getByPlaceholderText('或粘贴 CSV/Excel 复制的文本...'), { target: { value: '600519' } });
    fireEvent.click(screen.getByRole('button', { name: '解析' }));
    await screen.findByText('SH600519');
    fireEvent.click(screen.getByRole('button', { name: '合并到自选股' }));
    expect(await screen.findByText('backend down')).toBeInTheDocument();
  });

});
