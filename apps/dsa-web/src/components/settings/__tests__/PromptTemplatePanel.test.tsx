import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PromptCatalogItem } from '../../../api/promptTemplates';
import { notification } from '../../common';
import { PromptTemplatePanel } from '../PromptTemplatePanel';

const apiMock = vi.hoisted(() => ({
  getCatalog: vi.fn(),
  getPrompt: vi.fn(),
  updatePrompt: vi.fn(),
  resetPrompt: vi.fn(),
  preview: vi.fn(),
  listVersions: vi.fn(),
  restoreVersion: vi.fn(),
}));

// 保留真实的错误解析工具，只替换网络调用
vi.mock('../../../api/promptTemplates', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api/promptTemplates')>();
  return { ...actual, promptTemplatesApi: apiMock };
});

const SYSTEM_PROMPT: PromptCatalogItem = {
  id: 'system.analysis',
  kind: 'prompt',
  group: 'prompt',
  title: '个股分析系统提示词',
  description: 'LLM 个股分析的系统提示词',
  source_path: 'src/prompts/analysis.py',
  variables: ['stock_code', 'news'],
  default_content: '默认分析提示词',
  override_content: null,
  updated_at: null,
  updated_by: null,
};

const REPORT_TEMPLATE: PromptCatalogItem = {
  id: 'report.daily',
  kind: 'template',
  group: 'template',
  title: '每日报告模板',
  description: 'Jinja 日报模板',
  source_path: 'src/reports/daily.j2',
  variables: ['report_data'],
  default_content: '默认日报模板',
  override_content: '自定义日报模板',
  updated_at: '2026-10-01T00:00:00Z',
  updated_by: 'admin',
};

const ITEMS: PromptCatalogItem[] = [SYSTEM_PROMPT, REPORT_TEMPLATE];

function authError(status: number) {
  return Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data: { detail: '需要管理员权限' } },
  });
}

describe('PromptTemplatePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.getCatalog.mockResolvedValue({ items: ITEMS });
    apiMock.getPrompt.mockImplementation(async (id: string) => (
      id === REPORT_TEMPLATE.id ? REPORT_TEMPLATE : SYSTEM_PROMPT
    ));
    apiMock.updatePrompt.mockResolvedValue({ version: 1, warnings: [] });
    apiMock.resetPrompt.mockResolvedValue({ version: 2 });
    apiMock.preview.mockResolvedValue({ rendered: '渲染结果', errors: [], warnings: [] });
    apiMock.listVersions.mockResolvedValue({ items: [] });
    apiMock.restoreVersion.mockResolvedValue({ version: 3 });
    vi.spyOn(notification, 'success').mockImplementation(() => () => {});
    vi.spyOn(notification, 'error').mockImplementation(() => () => {});
    vi.spyOn(notification, 'warning').mockImplementation(() => () => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads the catalog and groups entries by group with kind and override markers', async () => {
    render(<PromptTemplatePanel />);

    await waitFor(() => expect(apiMock.getCatalog).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('系统提示词')).toBeInTheDocument();
    expect(screen.getByText('报告模板')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /个股分析系统提示词/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /每日报告模板/ })).toBeInTheDocument();
    expect(screen.getByText('提示词')).toBeInTheDocument();
    expect(screen.getAllByText('模板').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('已覆盖')).toBeInTheDocument();
    expect(screen.getByText('默认')).toBeInTheDocument();

    // 默认选中的是第一条，且无覆盖时展示内置默认内容
    expect(screen.getByLabelText('编辑内容：个股分析系统提示词')).toHaveValue('默认分析提示词');
    expect(apiMock.getCatalog.mock.calls.length).toBe(1);
  });

  it('shows the timeliness policy and the stale badge for date-bound overrides', async () => {
    const marketPhase: PromptCatalogItem = {
      id: 'prompt.market.phase',
      kind: 'prompt',
      group: 'prompt',
      title: '市场阶段上下文段落',
      description: '注入分析提示词的市场阶段段落',
      source_path: 'src/market_phase_prompt.py',
      variables: [],
      default_content: '默认市场阶段段落',
      override_content: '## 市场阶段上下文\n- 最新可复用完整日线日期：2025-12-31',
      updated_at: '2026-10-01T00:00:00',
      updated_by: 'admin',
      freshness: {
        policy: true,
        max_age_days: 7,
        time_bound: true,
        date_tokens: ['2025-12-31'],
        latest_date: '2025-12-31',
        expires_at: '2026-01-07',
        is_stale: true,
      },
    };
    apiMock.getCatalog.mockResolvedValue({ items: [marketPhase] });
    apiMock.getPrompt.mockResolvedValue(marketPhase);

    render(<PromptTemplatePanel />);
    await waitFor(() => expect(apiMock.getCatalog).toHaveBeenCalled());

    expect(await screen.findByText('已过期')).toBeInTheDocument();
    expect(screen.getByText(/已超过 7 天有效期/)).toBeInTheDocument();
  });

  it('filters entries by keyword', async () => {
    render(<PromptTemplatePanel />);
    await waitFor(() => expect(apiMock.getCatalog).toHaveBeenCalled());

    const search = await screen.findByRole('searchbox');
    fireEvent.change(search, { target: { value: '日报' } });

    expect(screen.queryByRole('button', { name: /个股分析系统提示词/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /每日报告模板/ })).toBeInTheDocument();

    fireEvent.change(search, { target: { value: '不存在的关键词' } });
    expect(screen.getByText('没有匹配的条目')).toBeInTheDocument();
  });

  it('saves the override, shows a success notice and refreshes the entry', async () => {
    apiMock.getPrompt.mockResolvedValue({ ...REPORT_TEMPLATE, override_content: '新的日报模板' });

    render(<PromptTemplatePanel />);
    await waitFor(() => expect(apiMock.getCatalog).toHaveBeenCalled());

    fireEvent.click(await screen.findByRole('button', { name: /每日报告模板/ }));
    const editor = screen.getByLabelText('编辑内容：每日报告模板');
    expect(editor).toHaveValue('自定义日报模板');

    fireEvent.change(editor, { target: { value: '新的日报模板' } });
    fireEvent.click(screen.getByRole('button', { name: '保存覆盖' }));

    await waitFor(() => {
      expect(apiMock.updatePrompt).toHaveBeenCalledWith('report.daily', '新的日报模板');
      expect(apiMock.getPrompt).toHaveBeenCalledWith('report.daily');
    });
    expect(notification.success).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('已保存覆盖'),
    }));
    await waitFor(() => expect(screen.getByLabelText('编辑内容：每日报告模板')).toHaveValue('新的日报模板'));
    // 保存成功后刷新条目，草稿状态归零
    await waitFor(() => expect(screen.getByRole('button', { name: '保存覆盖' })).toBeDisabled());
  });

  it('keeps the draft and lists backend 422 validation errors', async () => {
    apiMock.updatePrompt.mockRejectedValue(Object.assign(new Error('Request failed with status code 422'), {
      response: { status: 422, data: { errors: ['模板缺少 report_data 变量', 'Jinja 语法错误'] } },
    }));

    render(<PromptTemplatePanel />);
    await waitFor(() => expect(apiMock.getCatalog).toHaveBeenCalled());

    fireEvent.click(await screen.findByRole('button', { name: /每日报告模板/ }));
    fireEvent.change(screen.getByLabelText('编辑内容：每日报告模板'), { target: { value: '有问题的模板' } });
    fireEvent.click(screen.getByRole('button', { name: '保存覆盖' }));

    expect(await screen.findByText('模板缺少 report_data 变量')).toBeInTheDocument();
    expect(screen.getByText('Jinja 语法错误')).toBeInTheDocument();
    expect(screen.getByText('内容校验未通过')).toBeInTheDocument();
    // 422 时不能丢失用户编辑内容
    expect(screen.getByLabelText('编辑内容：每日报告模板')).toHaveValue('有问题的模板');
  });

  it('shows an admin-only hint instead of the editor when the request is unauthorized', async () => {
    apiMock.getCatalog.mockRejectedValue(authError(403));

    render(<PromptTemplatePanel />);

    expect(await screen.findByText('需要管理员权限才能管理 Prompt 与报告模板。')).toBeInTheDocument();
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/编辑内容/)).not.toBeInTheDocument();
  });

  it('confirms before restoring the default content and clears the override afterwards', async () => {
    apiMock.getPrompt.mockResolvedValue({ ...REPORT_TEMPLATE, override_content: null });

    render(<PromptTemplatePanel />);
    await waitFor(() => expect(apiMock.getCatalog).toHaveBeenCalled());

    fireEvent.click(await screen.findByRole('button', { name: /每日报告模板/ }));
    fireEvent.click(await screen.findByRole('button', { name: '恢复默认' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('恢复默认内容')).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: '恢复默认' }));

    await waitFor(() => expect(apiMock.resetPrompt).toHaveBeenCalledWith('report.daily'));
    expect(notification.success).toHaveBeenCalledWith(expect.objectContaining({ message: '已恢复默认内容' }));
    await waitFor(() => expect(screen.getByLabelText('编辑内容：每日报告模板')).toHaveValue('默认日报模板'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
