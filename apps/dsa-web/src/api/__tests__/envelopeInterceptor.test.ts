import axios from 'axios';
import { describe, expect, it } from 'vitest';

import {
  envelopeInterceptorEnabled,
  installEnvelopeUnwrapInterceptor,
} from '../envelopeInterceptor';
import { isApiEnvelope, unwrapEnvelope } from '../utils';

describe('isApiEnvelope', () => {
  it('识别 snake_case 统一包络', () => {
    expect(isApiEnvelope({ success: true, data: { foo_bar: 1 } })).toBe(true);
  });

  it('识别仅含 success/data 的最小包络', () => {
    expect(isApiEnvelope({ success: false, data: null })).toBe(true);
  });

  it('拒绝裸对象 / 数组 / null / 非对象', () => {
    expect(isApiEnvelope({ foo: 1 })).toBe(false);
    expect(isApiEnvelope([1, 2])).toBe(false);
    expect(isApiEnvelope(null)).toBe(false);
    expect(isApiEnvelope('x')).toBe(false);
  });

  it('拒绝只有 data 没有 success 的领域对象', () => {
    expect(isApiEnvelope({ data: [1, 2], total: 2 })).toBe(false);
  });
});

describe('unwrapEnvelope 双模兼容', () => {
  it('包络：取出 data 并 camelCase 化', () => {
    const result = unwrapEnvelope<{ fooBar: number }>({ success: true, data: { foo_bar: 1 } });
    expect(result.fooBar).toBe(1);
  });

  it('裸对象：原样返回（迁移前调用点零破坏）', () => {
    const bare = { code: '000001', name: '平安银行' };
    expect(unwrapEnvelope(bare)).toBe(bare);
  });

  it('裸数组：原样返回', () => {
    const bare = [1, 2, 3];
    expect(unwrapEnvelope(bare)).toBe(bare);
  });

  it('包络缺少 data：保留既有报错语义', () => {
    expect(() => unwrapEnvelope({ success: true, detail: 'oops' })).toThrow('oops');
  });
});

describe('installEnvelopeUnwrapInterceptor', () => {
  it('默认关闭判定：仅真值开启', () => {
    expect(envelopeInterceptorEnabled({})).toBe(false);
    expect(envelopeInterceptorEnabled({ VITE_RESPONSE_ENVELOPE: '0' })).toBe(false);
    expect(envelopeInterceptorEnabled({ VITE_RESPONSE_ENVELOPE: 'true' })).toBe(true);
    expect(envelopeInterceptorEnabled({ VITE_RESPONSE_ENVELOPE: 'ON' })).toBe(true);
  });

  it('成功响应：解包包络为裸数据并 camelCase 化', async () => {
    const client = axios.create();
    const eject = installEnvelopeUnwrapInterceptor(client);
    client.defaults.adapter = async (config) => ({
      data: { success: true, message: null, data: { foo_bar: 42 } },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    });
    const response = await client.get('/api/v1/x');
    expect(response.data).toEqual({ fooBar: 42 });
    eject();
  });

  it('成功响应：裸数据 / 数组原样透传', async () => {
    const client = axios.create();
    const eject = installEnvelopeUnwrapInterceptor(client);
    client.defaults.adapter = async (config) => ({
      data: [1, 2, 3],
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    });
    const response = await client.get('/api/v1/list');
    expect(response.data).toEqual([1, 2, 3]);
    eject();
  });

  it('eject 后不再解包', async () => {
    const client = axios.create();
    const eject = installEnvelopeUnwrapInterceptor(client);
    eject();
    client.defaults.adapter = async (config) => ({
      data: { success: true, data: { a: 1 } },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    });
    const response = await client.get('/api/v1/x');
    expect(response.data).toEqual({ success: true, data: { a: 1 } });
  });

  it('错误响应不被成功分支触碰：detail 原样保留', async () => {
    const client = axios.create();
    const eject = installEnvelopeUnwrapInterceptor(client);
    client.defaults.adapter = async (config) => {
      const err = new Error('Request failed with status code 400') as Error & {
        config?: unknown;
        response?: unknown;
        isAxiosError?: boolean;
      };
      err.isAxiosError = true;
      err.config = config;
      err.response = { status: 400, data: { detail: 'bad' }, statusText: 'Bad', headers: {}, config };
      throw err;
    };
    let detail: unknown;
    try {
      await client.get('/api/v1/x');
    } catch (error) {
      detail = (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
    }
    expect(detail).toBe('bad');
    eject();
  });
});
