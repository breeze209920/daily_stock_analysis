import { describe, expect, it } from 'vitest';
import {
  attachParsedApiError,
  createApiError,
  createParsedApiError,
  extractErrorPayloadText,
  formatParsedApiError,
  getParsedApiError,
  isApiRequestError,
  isAxiosApiError,
  isLocalConnectionFailure,
  isParsedApiError,
  parseApiError,
  toApiErrorMessage,
} from '../error';

describe('extractErrorPayloadText', () => {
  it('extracts plain text and ignores whitespace-only strings', () => {
    expect(extractErrorPayloadText('  出错了  ')).toBe('出错了');
    expect(extractErrorPayloadText('   ')).toBeNull();
  });

  it('handles array payloads with validation detail', () => {
    expect(extractErrorPayloadText([{ loc: ['x'], msg: '必填' }])).toContain('必填');
    expect(extractErrorPayloadText([1, 2])).toContain('1');
  });

  it('prefers detail.message / detail.error then top-level message fields', () => {
    expect(extractErrorPayloadText({ detail: { message: 'm1', error: 'e1' } })).toBe('m1');
    expect(extractErrorPayloadText({ detail: { error: 'e1' } })).toBe('e1');
    expect(extractErrorPayloadText({ message: 'm2', title: 't2' })).toBe('m2');
    expect(extractErrorPayloadText({ error: 'e2' })).toBe('e2');
    expect(extractErrorPayloadText({ title: 't3' })).toBe('t3');
    expect(extractErrorPayloadText({ reason: 'r4' })).toBe('r4');
    expect(extractErrorPayloadText({ description: 'd5' })).toBe('d5');
    expect(extractErrorPayloadText({ msg: 'm6' })).toBe('m6');
  });

  it('stringifies unknown records', () => {
    expect(extractErrorPayloadText({ weird: true })).toContain('weird');
  });
});

describe('parseApiError', () => {
  it('maps agent mode errors', () => {
    const parsed = parseApiError({ response: { status: 400, data: { detail: 'agent mode is not enabled' } } });
    expect(parsed.category).toBe('agent_disabled');
    expect(parsed.title).toBe('Agent 模式未开启');
  });

  it('maps missing stock_code params', () => {
    const parsed = parseApiError({ response: { status: 422, data: { detail: '必须提供 stock_code 或 stock_codes' } } });
    expect(parsed.category).toBe('missing_params');
  });

  it('maps oversell / portfolio busy errors', () => {
    expect(parseApiError({ response: { status: 400, data: { error: 'portfolio_oversell' } } }).category).toBe('portfolio_oversell');
    expect(parseApiError({ response: { status: 409, data: { message: 'portfolio ledger is busy' } } }).category).toBe('portfolio_busy');
  });

  it('maps alphasift errors by error code and message', () => {
    expect(parseApiError({ response: { status: 500, data: { error: 'alphasift_install_failed' } } }).title).toContain('AlphaSift');
    expect(parseApiError({ response: { status: 500, data: { error: 'alphasift_unavailable' } } }).title).toBe('AlphaSift 未就绪');
    expect(parseApiError({ response: { status: 500, data: { error: 'alphasift_adapter_unavailable' } } }).title).toContain('适配层');
    expect(parseApiError({ response: { status: 500, data: { error: 'alphasift_screen_task_not_found' } } }).title).toBe('选股任务不可恢复');
    expect(parseApiError({ response: { status: 500, data: { error: 'alphasift_screen_failed' } } }).category).toBe('upstream_network');
    expect(parseApiError({ message: 'cannot import alphasift.screen' }).title).toBe('AlphaSift 未就绪');
  });

  it('maps llm not configured errors', () => {
    const parsed = parseApiError({ response: { status: 500, data: { detail: 'all llm models failed; last error: none' } } });
    expect(parsed.category).toBe('llm_not_configured');
  });

  it('maps tool-call incompatibility and invalid tool structures', () => {
    expect(parseApiError({ response: { status: 400, data: { detail: 'does not support tools' } } }).category).toBe('model_tool_incompatible');
    expect(parseApiError({ response: { status: 400, data: { detail: 'thought_signature' } } }).category).toBe('invalid_tool_call');
  });

  it('maps timeouts including ECONNABORTED', () => {
    expect(parseApiError({ response: { status: 504, data: 'read timeout' } }).category).toBe('upstream_timeout');
    expect(parseApiError({ code: 'ECONNABORTED' }).category).toBe('upstream_timeout');
  });

  it('maps status codes 401/402/502/503/504', () => {
    expect(parseApiError({ response: { status: 401 } }).category).toBe('auth_error');
    expect(parseApiError({ response: { status: 402 } }).category).toBe('payment_required');
    expect(parseApiError({ response: { status: 502 } }).category).toBe('gateway_error');
    expect(parseApiError({ response: { status: 503 } }).category).toBe('gateway_error');
  });

  it('preserves machine activation failures instead of masking them as generic auth errors', () => {
    const parsed = parseApiError({
      response: {
        status: 401,
        data: {
          detail: {
            error: 'activation_failed',
            message: '无效的注册码',
          },
        },
      },
    });
    expect(parsed.category).toBe('activation_error');
    expect(parsed.title).toBe('激活失败');
    expect(parsed.message).toBe('无效的注册码');
  });

  it('maps upstream network and local connection failures', () => {
    expect(parseApiError({ response: { status: 500, data: { detail: 'proxy error' } } }).category).toBe('upstream_network');
    expect(parseApiError({ code: 'ERR_NETWORK' }).category).toBe('local_connection_failed');
    expect(parseApiError({ message: 'fetch failed' }).category).toBe('local_connection_failed');
  });

  it('maps upstream llm 400 and generic http errors', () => {
    expect(parseApiError({ response: { status: 400, data: { detail: 'openai rejected the request' } } }).category).toBe('upstream_llm_400');
    expect(parseApiError({ response: { status: 418, data: { detail: 'teapot' } } }).category).toBe('http_error');
    expect(parseApiError({ response: { status: 418 } }).message).toContain('418');
  });

  it('falls back to unknown for bare errors', () => {
    const parsed = parseApiError(new Error('boom'));
    expect(parsed.category).toBe('unknown');
    expect(parsed.rawMessage).toContain('boom');
  });
});

describe('parsed error helpers', () => {
  it('creates and validates parsed errors', () => {
    const parsed = createParsedApiError({ title: 'T', message: 'M', rawMessage: '  M  ', status: 400, category: 'http_error' });
    expect(parsed.rawMessage).toBe('M');
    expect(isParsedApiError(parsed)).toBe(true);
    expect(isParsedApiError({})).toBe(false);
  });

  it('formats parsed errors with title prefix', () => {
    expect(formatParsedApiError(createParsedApiError({ title: 'T', message: 'M', status: 400, category: 'http_error' }))).toBe('T：M');
    expect(formatParsedApiError(createParsedApiError({ title: 'T', message: 'T', status: 400, category: 'http_error' }))).toBe('T');
    expect(formatParsedApiError(createParsedApiError({ title: ' ', message: 'M', status: 400, category: 'http_error' }))).toBe('M');
  });

  it('gets parsed error from nested carrier', () => {
    const parsed = createParsedApiError({ title: 'T', message: 'M', status: 400, category: 'http_error' });
    expect(getParsedApiError({ parsedError: parsed })).toBe(parsed);
    expect(getParsedApiError({ response: { status: 401 } }).category).toBe('auth_error');
  });

  it('creates ApiRequestError with metadata', () => {
    const parsed = createParsedApiError({ title: 'T', message: 'M', status: 429, category: 'http_error' });
    const err = createApiError(parsed, { response: { status: 429 }, code: 'E1', cause: new Error('cause') });
    expect(err.name).toBe('ApiRequestError');
    expect(err.status).toBe(429);
    expect(err.category).toBe('http_error');
    expect(err.code).toBe('E1');
    expect((err.cause as Error).message).toBe('cause');
    expect(isApiRequestError(err)).toBe(true);
  });

  it('attaches parsed error to plain errors and rewrites message', () => {
    const err = new Error('raw boom');
    attachParsedApiError(err);
    expect(err.name).toBe('ApiRequestError');
    expect((err as any).parsedError.category).toBe('unknown');
  });

  it('detects local connection failures and axios errors', () => {
    expect(isLocalConnectionFailure({ code: 'ERR_NETWORK' })).toBe(true);
    expect(isLocalConnectionFailure({ response: { status: 500 } })).toBe(false);
    expect(isAxiosApiError(new Error('x'))).toBe(false);
  });

  it('converts to a user-facing message with fallback', () => {
    const parsed = createParsedApiError({ title: 'T', message: 'M', status: 400, category: 'http_error' });
    expect(toApiErrorMessage({ parsedError: parsed })).toBe('T：M');
  });
});
