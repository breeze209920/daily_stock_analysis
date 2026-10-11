import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NotepadPage } from '../NotepadPage';
import { notepadApi, type NoteItem } from '../../api/notepad';

vi.mock('../../api/notepad', () => ({
  notepadApi: {
    list: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
    clear: vi.fn(),
  },
}));

const api = vi.mocked(notepadApi);

const note = (over: Partial<NoteItem> = {}): NoteItem => ({
  id: 1,
  title: '复盘要点',
  content: '只看量价，不追高',
  pinned: false,
  created_at: '2026-10-11T10:00:00',
  updated_at: '2026-10-11T10:00:00',
  ...over,
});

describe('NotepadPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.list.mockResolvedValue([]);
  });

  it('空列表时给出引导，并选中第一条笔记', async () => {
    render(<NotepadPage />);
    expect(await screen.findByText('还没有笔记')).toBeInTheDocument();
    expect(screen.getByText('选一条笔记开始写')).toBeInTheDocument();
  });

  it('加载后自动打开第一条，正文进入编辑器', async () => {
    api.list.mockResolvedValue([note()]);
    render(<NotepadPage />);

    const titleInput = await screen.findByLabelText('标题');
    expect(titleInput).toHaveValue('复盘要点');
    expect(screen.getByLabelText('正文')).toHaveValue('只看量价，不追高');
  });

  it('标题过滤把不匹配的笔记从列表里去掉', async () => {
    api.list.mockResolvedValue([
      note(),
      note({ id: 2, title: '宁德时代', content: '关注储能' }),
    ]);
    render(<NotepadPage />);
    await screen.findByLabelText('标题');

    fireEvent.change(screen.getByLabelText('搜索标题或正文'), { target: { value: '宁德' } });

    expect(screen.getByText('宁德时代')).toBeInTheDocument();
    expect(screen.queryByText('复盘要点')).not.toBeInTheDocument();
  });

  it('编辑后自动保存并回写列表', async () => {
    api.list.mockResolvedValue([note()]);
    api.update.mockResolvedValue(note({ title: '改过的标题', updated_at: '2026-10-11T11:00:00' }));
    render(<NotepadPage />);

    const titleInput = await screen.findByLabelText('标题');
    fireEvent.change(titleInput, { target: { value: '改过的标题' } });

    await waitFor(() =>
      expect(api.update).toHaveBeenCalledWith(1, { title: '改过的标题', content: '只看量价，不追高' }),
    );
    expect(await screen.findByText('已保存')).toBeInTheDocument();
  });

  it('新建笔记走 create，并把新笔记设为当前编辑对象', async () => {
    api.list.mockResolvedValue([]);
    api.create.mockResolvedValue(note({ id: 9, title: '', content: '' }));
    render(<NotepadPage />);
    await screen.findByText('还没有笔记');

    fireEvent.click(screen.getByTestId('notepad-new'));

    await waitFor(() => expect(api.create).toHaveBeenCalledTimes(1));
    expect(await screen.findByLabelText('标题')).toHaveValue('');
    expect(screen.getAllByText('无标题').length).toBeGreaterThan(0);
  });

  it('置顶按钮调用 update 并把笔记排到最前', async () => {
    api.list.mockResolvedValue([
      note({ id: 1, title: '普通笔记', updated_at: '2026-10-11T12:00:00' }),
      note({ id: 2, title: '老笔记', updated_at: '2026-10-10T09:00:00' }),
    ]);
    api.update.mockResolvedValue(note({ id: 2, title: '老笔记', pinned: true }));
    render(<NotepadPage />);
    await screen.findByLabelText('标题');

    fireEvent.click(screen.getByText('老笔记'));   // 先选中要置顶的那条
    fireEvent.click(screen.getByLabelText('置顶'));

    await waitFor(() => expect(api.update).toHaveBeenCalledWith(2, { pinned: true }));
    const listTitles = within(screen.getByTestId('notepad-list'))
      .getAllByText(/笔记$/)
      .map((el) => el.textContent);
    expect(listTitles[0]).toBe('老笔记');
  });

  it('删除需要确认，确认后调用 remove 并从列表移除', async () => {
    api.list.mockResolvedValue([note({ id: 1, title: '待删笔记' })]);
    api.remove.mockResolvedValue(undefined);
    render(<NotepadPage />);
    await screen.findByLabelText('标题');

    fireEvent.click(screen.getByLabelText('删除'));
    expect(await screen.findByText('删除这条笔记？')).toBeInTheDocument();
    expect(api.remove).not.toHaveBeenCalled();

    // 行内垃圾桶与弹窗确认按钮同名，确认按钮是弹窗里的那一个（最后渲染）。
    const deleteButtons = screen.getAllByRole('button', { name: '删除' });
    fireEvent.click(deleteButtons[deleteButtons.length - 1]);
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith(1));
    await waitFor(() => expect(screen.queryByText('待删笔记')).not.toBeInTheDocument());
  });

  it('加载失败时给出可读提示，不白屏', async () => {
    api.list.mockRejectedValue(new Error('boom'));
    render(<NotepadPage />);
    expect(await screen.findByText('加载失败，请刷新重试')).toBeInTheDocument();
  });
});
