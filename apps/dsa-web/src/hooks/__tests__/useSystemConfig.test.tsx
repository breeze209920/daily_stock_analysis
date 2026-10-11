import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useSystemConfig } from '../useSystemConfig';

const { getConfig, validate, update } = vi.hoisted(() => ({
  getConfig: vi.fn(),
  validate: vi.fn(),
  update: vi.fn(),
}));

vi.mock('../../api/systemConfig', () => ({
  systemConfigApi: {
    getConfig,
    validate,
    update,
  },
  SystemConfigConflictError: class extends Error {},
  SystemConfigValidationError: class extends Error {
    issues: unknown[] = [];
    parsedError = {
      title: 'validation error',
      message: 'validation error',
      rawMessage: 'validation error',
      category: 'http_error',
    };
  },
}));

const sampleConfig = {
  configVersion: 'v1',
  maskToken: '******',
  items: [
    {
      key: 'STOCK_LIST',
      value: 'SH600000',
      rawValueExists: true,
      isMasked: false,
      schema: {
        key: 'STOCK_LIST',
        category: 'base',
        dataType: 'string',
        uiControl: 'textarea',
        isSensitive: false,
        isRequired: false,
        isEditable: true,
        options: [],
        validation: {},
        displayOrder: 1,
      },
    },
  ],
};

const sampleLlmConfig = {
  ...sampleConfig,
  items: [
    ...sampleConfig.items,
    {
      key: 'LLM_CHANNELS',
      value: 'primary',
      rawValueExists: true,
      isMasked: false,
      schema: {
        key: 'LLM_CHANNELS',
        category: 'ai_model',
        dataType: 'string',
        uiControl: 'textarea',
        isSensitive: false,
        isRequired: false,
        isEditable: true,
        options: [],
        validation: {},
        displayOrder: 10,
      },
    },
    {
      key: 'LITELLM_MODEL',
      value: 'gpt-5.0',
      rawValueExists: true,
      isMasked: false,
      schema: {
        key: 'LITELLM_MODEL',
        category: 'ai_model',
        dataType: 'string',
        uiControl: 'text',
        isSensitive: false,
        isRequired: false,
        isEditable: true,
        options: [],
        validation: {},
        displayOrder: 20,
      },
    },
    {
      key: 'OPENAI_BASE_URL',
      value: 'https://api.openai.com/v1',
      rawValueExists: true,
      isMasked: false,
      schema: {
        key: 'OPENAI_BASE_URL',
        category: 'ai_model',
        dataType: 'string',
        uiControl: 'text',
        isSensitive: false,
        isRequired: false,
        isEditable: true,
        options: [],
        validation: {},
        displayOrder: 30,
      },
    },
    {
      key: 'OPENAI_VISION_MODEL',
      value: 'gpt-4o-vision',
      rawValueExists: true,
      isMasked: false,
      schema: {
        key: 'OPENAI_VISION_MODEL',
        category: 'ai_model',
        dataType: 'string',
        uiControl: 'text',
        isSensitive: false,
        isRequired: false,
        isEditable: true,
        options: [],
        validation: {},
        displayOrder: 35,
      },
    },
  ],
};

describe('useSystemConfig', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getConfig.mockResolvedValue(sampleConfig);
    validate.mockResolvedValue({ valid: true, issues: [] });
    update.mockResolvedValue({ warnings: [] });
  });

  it('keeps load callback stable after a successful load', async () => {
    const { result } = renderHook(() => useSystemConfig());
    const firstLoad = result.current.load;

    await act(async () => {
      await result.current.load();
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    expect(getConfig).toHaveBeenCalledTimes(1);
    expect(result.current.load).toBe(firstLoad);
  });

  it('normalizes STOCK_LIST separators before saving', async () => {
    const savedConfig = {
      ...sampleConfig,
      items: sampleConfig.items.map((item) => (
        item.key === 'STOCK_LIST'
          ? { ...item, value: 'SH600000,SH600519,AAPL' }
          : item
      )),
    };

    getConfig.mockResolvedValueOnce(sampleConfig);
    getConfig.mockResolvedValueOnce(savedConfig);

    const { result } = renderHook(() => useSystemConfig());

    await act(async () => {
      await result.current.load();
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    act(() => {
      result.current.setDraftValue('STOCK_LIST', 'SH600000，SH600519\nAAPL');
    });

    await act(async () => {
      await result.current.save();
    });

    expect(validate).toHaveBeenCalledWith({
      items: [{ key: 'STOCK_LIST', value: 'SH600000,SH600519,AAPL' }],
    });
    expect(update).toHaveBeenCalledWith({
      configVersion: 'v1',
      maskToken: '******',
      reloadNow: true,
      items: [{ key: 'STOCK_LIST', value: 'SH600000,SH600519,AAPL' }],
    });
  });

  it('keeps legacy LLM provider fields in save payload without hidden-field migration', async () => {
    const savedConfig = {
      ...sampleLlmConfig,
      items: sampleLlmConfig.items.map((item) => {
        if (item.key === 'LITELLM_MODEL') {
          return { ...item, value: 'qwen/qwen2.5' };
        }
        if (item.key === 'OPENAI_BASE_URL') {
          return { ...item, value: 'https://api.example.org/v1' };
        }
        if (item.key === 'OPENAI_VISION_MODEL') {
          return { ...item, value: 'gpt-4o-mini-vision' };
        }
        return item;
      }),
    };

    getConfig.mockResolvedValueOnce(sampleLlmConfig);
    getConfig.mockResolvedValueOnce(savedConfig);

    const { result } = renderHook(() => useSystemConfig());

    await act(async () => {
      await result.current.load();
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    act(() => {
      result.current.setDraftValue('LITELLM_MODEL', 'qwen/qwen2.5');
      result.current.setDraftValue('OPENAI_BASE_URL', 'https://api.example.org/v1');
      result.current.setDraftValue('OPENAI_VISION_MODEL', 'gpt-4o-mini-vision');
    });

    expect(result.current.hasDirty).toBe(true);

    await act(async () => {
      await result.current.save();
    });

    expect(validate).toHaveBeenCalledTimes(1);
    expect(validate).toHaveBeenCalledWith({
      items: [
        { key: 'LITELLM_MODEL', value: 'qwen/qwen2.5' },
        { key: 'OPENAI_BASE_URL', value: 'https://api.example.org/v1' },
        { key: 'OPENAI_VISION_MODEL', value: 'gpt-4o-mini-vision' },
      ],
    });
    expect(update).toHaveBeenCalledTimes(1);
    expect(update).toHaveBeenCalledWith({
      configVersion: 'v1',
      maskToken: '******',
      reloadNow: true,
      items: [
        { key: 'LITELLM_MODEL', value: 'qwen/qwen2.5' },
        { key: 'OPENAI_BASE_URL', value: 'https://api.example.org/v1' },
        { key: 'OPENAI_VISION_MODEL', value: 'gpt-4o-mini-vision' },
      ],
    });
    expect(result.current.serverItems.find((item) => item.key === 'OPENAI_BASE_URL')?.value).toBe('https://api.example.org/v1');
    expect(result.current.serverItems.find((item) => item.key === 'OPENAI_VISION_MODEL')?.value).toBe('gpt-4o-mini-vision');
    expect(result.current.hasDirty).toBe(false);
    expect(result.current.dirtyCount).toBe(0);
  });

  it('only resets local draft edits without mutating server values for LLM fields', async () => {
    const current = sampleLlmConfig;
    getConfig.mockResolvedValueOnce(current);

    const { result } = renderHook(() => useSystemConfig());

    await act(async () => {
      await result.current.load();
    });

    act(() => {
      result.current.setDraftValue('LITELLM_MODEL', 'qwen/qwen2.5');
      result.current.setDraftValue('OPENAI_BASE_URL', 'https://api.example.org/v1');
    });

    expect(result.current.hasDirty).toBe(true);
    expect(result.current.dirtyCount).toBe(2);

    act(() => {
      result.current.resetDraft();
    });

    expect(result.current.hasDirty).toBe(false);
    expect(result.current.dirtyCount).toBe(0);

    await act(async () => {
      await result.current.save();
    });

    expect(validate).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('preserves unrelated runtime model fields when saving non-runtime config keys', async () => {
    const stockUpdatedConfig = {
      ...sampleLlmConfig,
      items: sampleLlmConfig.items.map((item) => {
        if (item.key === 'STOCK_LIST') {
          return { ...item, value: 'SH600000,SH600519' };
        }
        return item;
      }),
    };

    getConfig.mockResolvedValueOnce(sampleLlmConfig);
    getConfig.mockResolvedValueOnce(stockUpdatedConfig);

    const { result } = renderHook(() => useSystemConfig());

    await act(async () => {
      await result.current.load();
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    act(() => {
      result.current.setDraftValue('STOCK_LIST', 'SH600000,SH600519');
    });

    expect(result.current.hasDirty).toBe(true);
    expect(result.current.dirtyCount).toBe(1);

    await act(async () => {
      await result.current.save();
    });

    expect(validate).toHaveBeenCalledTimes(1);
    expect(validate).toHaveBeenCalledWith({
      items: [{ key: 'STOCK_LIST', value: 'SH600000,SH600519' }],
    });
    expect(update).toHaveBeenCalledTimes(1);
    expect(update).toHaveBeenCalledWith({
      configVersion: 'v1',
      maskToken: '******',
      reloadNow: true,
      items: [{ key: 'STOCK_LIST', value: 'SH600000,SH600519' }],
    });

    expect(result.current.serverItems.find((item) => item.key === 'LITELLM_MODEL')?.value).toBe('gpt-5.0');
    expect(result.current.serverItems.find((item) => item.key === 'OPENAI_BASE_URL')?.value).toBe('https://api.openai.com/v1');
    expect(result.current.serverItems.find((item) => item.key === 'OPENAI_VISION_MODEL')?.value).toBe('gpt-4o-vision');
    expect(result.current.hasDirty).toBe(false);
    expect(result.current.dirtyCount).toBe(0);
  });
  it('save without dirty changes shows a no-op toast', async () => {
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    const res = await act(async () => {
      return result.current.save();
    });
    expect(res).toMatchObject({ success: true, message: '当前没有可保存的修改' });
    expect(result.current.toast).toMatchObject({ type: 'success', message: '当前没有可保存的修改。' });
    expect(validate).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('save surfaces validation failures with issues', async () => {
    validate.mockReset();
    validate.mockResolvedValue({ valid: false, issues: [{ key: 'STOCK_LIST', code: 'x', message: '格式错误', severity: 'error' }] });
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    act(() => {
      result.current.setDraftValue('STOCK_LIST', 'SH600519');
    });
    const res = await act(async () => {
      return result.current.save();
    });
    expect(res.success).toBe(false);
    expect(res.issues).toHaveLength(1);
    expect(result.current.retryAction).toBe('save');
    expect(result.current.issueByKey.STOCK_LIST).toHaveLength(1);
    expect(update).not.toHaveBeenCalled();
  });

  it('save catches SystemConfigValidationError thrown by update', async () => {
    const { SystemConfigValidationError } = await import('../../api/systemConfig');
    validate.mockReset();
    update.mockReset();
    validate.mockResolvedValue({ valid: true, issues: [] });
    update.mockRejectedValue(new SystemConfigValidationError('校验失败', [], undefined));
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    act(() => {
      result.current.setDraftValue('STOCK_LIST', 'SH600000,SH600519');
    });
    const res = await act(async () => {
      return result.current.save();
    });
    expect(res.success).toBe(false);
    expect(result.current.saveError).toMatchObject({ title: 'validation error' });
    expect(result.current.retryAction).toBe('save');
  });

  it('save catches SystemConfigConflictError and rebuilds a conflict message', async () => {
    const { SystemConfigConflictError } = await import('../../api/systemConfig');
    const conflict = new SystemConfigConflictError('版本冲突');
    (conflict as any).parsedError = {
      title: '配置版本冲突',
      message: '版本冲突',
      rawMessage: 'raw',
      status: 409,
      category: 'http_error',
    };
    validate.mockReset();
    update.mockReset();
    validate.mockResolvedValue({ valid: true, issues: [] });
    update.mockRejectedValue(conflict);
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    act(() => {
      result.current.setDraftValue('STOCK_LIST', 'SH600000,SH600519');
    });
    const res = await act(async () => {
      return result.current.save();
    });
    expect(res.success).toBe(false);
    expect(result.current.saveError).toMatchObject({ title: '配置版本冲突' });
  });

  it('save catches generic errors and exposes toast error state', async () => {
    validate.mockReset();
    update.mockReset();
    validate.mockResolvedValue({ valid: true, issues: [] });
    update.mockRejectedValue(new Error('network down'));
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    act(() => {
      result.current.setDraftValue('STOCK_LIST', 'SH600000,SH600519');
    });
    const res = await act(async () => {
      return result.current.save();
    });
    expect(res.success).toBe(false);
    expect(result.current.saveError).not.toBeNull();
    expect(result.current.toast?.type).toBe('error');
  });

  it('retry re-runs load after a load failure', async () => {
    getConfig.mockReset();
    getConfig.mockRejectedValueOnce(new Error('first failure')).mockResolvedValueOnce(sampleConfig);
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    expect(result.current.loadError).not.toBeNull();
    expect(result.current.retryAction).toBe('load');
    await act(async () => {
      await result.current.retry();
    });
    expect(result.current.loadError).toBeNull();
    expect(result.current.serverItems).toHaveLength(1);
  });

  it('clearToast clears the toast state', async () => {
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    await act(async () => {
      await result.current.save();
    });
    expect(result.current.toast).not.toBeNull();
    act(() => {
      result.current.clearToast();
    });
    expect(result.current.toast).toBeNull();
  });

  it('applyPartialUpdate merges draft values in bulk', async () => {
    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    act(() => {
      result.current.applyPartialUpdate([
        { key: 'STOCK_LIST', value: 'SH600000,SH600519' },
        { key: 'UNKNOWN_KEY', value: 'v' },
      ]);
    });
    expect(result.current.dirtyCount).toBe(1);
    expect(result.current.hasDirty).toBe(true);
  });

  it('always exposes the system category even when the backend returns no system fields', async () => {
    // 后端在 system 分类下没有任何配置字段（分类导航是按字段推断的），
    // 不兜底的话「系统设置」会整体消失，账号认证/版本信息/配置备份/中控台水印都看不到。
    getConfig.mockResolvedValue(sampleConfig);

    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });

    expect(sampleConfig.items.every((item) => item.schema.category !== 'system')).toBe(true);
    expect(result.current.categories.map((category) => category.category)).toContain('system');
    expect(result.current.itemsByCategory.system ?? []).toHaveLength(0);
  });

  it('keeps the system category selected after reloading config', async () => {
    getConfig.mockResolvedValue(sampleConfig);

    const { result } = renderHook(() => useSystemConfig());
    await act(async () => {
      await result.current.load();
    });
    act(() => {
      result.current.setActiveCategory('system');
    });
    expect(result.current.activeCategory).toBe('system');

    await act(async () => {
      await result.current.load();
    });
    expect(result.current.activeCategory).toBe('system');
  });

});
