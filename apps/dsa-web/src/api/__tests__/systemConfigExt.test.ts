import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  SystemConfigConflictError,
  SystemConfigValidationError,
  systemConfigApi,
} from '../systemConfig';

const { get, post, put } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, put },
}));

describe('systemConfigApi 扩展', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    put.mockReset();
  });

  it('loads config with include_schema param', async () => {
    get.mockResolvedValueOnce({ data: { items: [{ key: 'a', value: 'b' }], config_version: 'v1' } });

    const result = await systemConfigApi.getConfig(false);

    expect(get).toHaveBeenCalledWith('/api/v1/system/config', { params: { include_schema: false } });
    expect(result.configVersion).toBe('v1');
  });

  it('exports env via both desktop and web entry points', async () => {
    get.mockResolvedValueOnce({ data: { content: 'KEY=1' } }).mockResolvedValueOnce({ data: { content: 'KEY=1' } });

    const env = await systemConfigApi.exportEnv();
    const desktop = await systemConfigApi.exportDesktopEnv();

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/system/config/export');
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/system/config/export');
    expect(env.content).toBe('KEY=1');
    expect(desktop.content).toBe('KEY=1');
  });

  it('loads config schema', async () => {
    get.mockResolvedValueOnce({ data: { schema_version: 'v1', categories: [] } });

    const result = await systemConfigApi.getSchema();

    expect(get).toHaveBeenCalledWith('/api/v1/system/config/schema');
    expect(result.schemaVersion).toBe('v1');
    expect(result.categories).toEqual([]);
  });

  it('loads scheduler status and runs now', async () => {
    get.mockResolvedValueOnce({ data: { running: false, next_run_at: null } });
    post.mockResolvedValueOnce({ data: { accepted: true, running: false } });

    const status = await systemConfigApi.getSchedulerStatus();
    const run = await systemConfigApi.runSchedulerNow();

    expect(get).toHaveBeenCalledWith('/api/v1/system/scheduler/status');
    expect(post).toHaveBeenCalledWith('/api/v1/system/scheduler/run-now');
    expect(status.running).toBe(false);
    expect(run.accepted).toBe(true);
  });

  it('validates config items', async () => {
    post.mockResolvedValueOnce({ data: { valid: true, issues: [] } });

    const result = await systemConfigApi.validate({
      items: [{ key: 'OPENAI_KEY', value: 'sk-123' }],
    });

    expect(post).toHaveBeenCalledWith('/api/v1/system/config/validate', {
      items: [{ key: 'OPENAI_KEY', value: 'sk-123' }],
    });
    expect(result.valid).toBe(true);
  });

  it('imports env via both entry points', async () => {
    post
      .mockResolvedValueOnce({ data: { success: true, message: 'ok' } })
      .mockResolvedValueOnce({ data: { success: true, message: 'ok' } });

    const payload = { configVersion: 'v1', content: 'A=1', reloadNow: false };
    const web = await systemConfigApi.importEnv(payload);
    const desktop = await systemConfigApi.importDesktopEnv(payload);

    expect(post).toHaveBeenNthCalledWith(1, '/api/v1/system/config/import', {
      config_version: 'v1',
      content: 'A=1',
      reload_now: false,
    });
    expect(post).toHaveBeenNthCalledWith(2, '/api/v1/system/config/import', {
      config_version: 'v1',
      content: 'A=1',
      reload_now: false,
    });
    expect(web.success).toBe(true);
    expect(desktop.success).toBe(true);
  });

  it('discovers LLM channel models with snake_case payload', async () => {
    post.mockResolvedValueOnce({ data: { models: ['gpt-4o'] } });

    const result = await systemConfigApi.discoverLLMChannelModels({
      name: 'openai',
      protocol: 'openai',
      baseUrl: 'https://api.openai.com',
      apiKey: 'sk-x',
      models: ['gpt-4o'],
    });

    expect(post).toHaveBeenCalledWith('/api/v1/system/config/llm/discover-models', {
      name: 'openai',
      protocol: 'openai',
      base_url: 'https://api.openai.com',
      api_key: 'sk-x',
      models: ['gpt-4o'],
      timeout_seconds: 20,
      use_saved_secret: false,
    });
    expect(result.models[0]).toBe('gpt-4o');
  });

  it('updates config with mask token and reload defaults', async () => {
    put.mockResolvedValueOnce({ data: { success: true, config_version: 'v2', applied_count: 3, skipped_masked_count: 0, reload_triggered: true, updated_keys: [], warnings: [] } });

    const result = await systemConfigApi.update({
      configVersion: 'v2',
      items: [{ key: 'A', value: '1' }],
    });

    expect(put).toHaveBeenCalledWith('/api/v1/system/config', {
      config_version: 'v2',
      mask_token: '******',
      reload_now: true,
      items: [{ key: 'A', value: '1' }],
    });
    expect(result.success).toBe(true);
    expect(result.appliedCount).toBe(3);
  });

  it('throws SystemConfigValidationError on 400 update', async () => {
    const validationRejection = {
      response: {
        status: 400,
        data: { message: '校验失败', issues: [{ key: 'A', message: '必填' }] },
      },
    };
    put.mockRejectedValueOnce(validationRejection).mockRejectedValueOnce(validationRejection);

    await expect(
      systemConfigApi.update({ configVersion: 'v2', items: [{ key: 'A', value: '' }] }),
    ).rejects.toBeInstanceOf(SystemConfigValidationError);
    await expect(
      systemConfigApi.update({ configVersion: 'v2', items: [{ key: 'A', value: '' }] }),
    ).rejects.toMatchObject({
      name: 'SystemConfigValidationError',
      issues: [{ key: 'A', message: '必填' }],
    });
  });

  it('throws SystemConfigConflictError on 409 update', async () => {
    const conflictRejection = {
      response: {
        status: 409,
        data: { message: '版本冲突', current_config_version: 'v9' },
      },
    };
    put.mockRejectedValueOnce(conflictRejection).mockRejectedValueOnce(conflictRejection);

    await expect(
      systemConfigApi.update({ configVersion: 'v2', items: [] }),
    ).rejects.toBeInstanceOf(SystemConfigConflictError);
    await expect(
      systemConfigApi.update({ configVersion: 'v2', items: [] }),
    ).rejects.toMatchObject({
      name: 'SystemConfigConflictError',
      currentConfigVersion: 'v9',
    });
  });

  it('rethrows unknown update errors', async () => {
    const err = new Error('network');
    put.mockRejectedValueOnce(err);

    await expect(systemConfigApi.update({ configVersion: 'v2', items: [] })).rejects.toThrow('network');
  });

  it('smoke tests generation backend with backend id and timeout', async () => {
    post.mockResolvedValueOnce({ data: { success: true, latency_ms: 5 } });

    await systemConfigApi.testGenerationBackend({ backendId: 'b1', timeoutSeconds: 60 });

    expect(post).toHaveBeenCalledWith('/api/v1/system/config/generation-backends/smoke-test', {
      mode: 'json',
      items: [],
      mask_token: '******',
      backend_id: 'b1',
      timeout_seconds: 60,
    });
  });
});
