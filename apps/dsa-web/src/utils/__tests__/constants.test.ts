import { describe, expect, it } from 'vitest';
import { resolveApiBaseUrl } from '../constants';

describe('resolveApiBaseUrl', () => {
  it('uses same-origin API on local loopback hosts', () => {
    expect(resolveApiBaseUrl('https://stock.example.com', 'localhost')).toBe('');
    expect(resolveApiBaseUrl('https://stock.example.com', '127.0.0.1')).toBe('');
    expect(resolveApiBaseUrl('https://stock.example.com', '[::1]')).toBe('');
  });

  it('keeps an explicit API URL for deployed non-loopback hosts', () => {
    expect(resolveApiBaseUrl('https://stock.example.com', 'stock.example.com')).toBe(
      'https://stock.example.com',
    );
  });

  it('falls back to same-origin when no API URL is configured', () => {
    expect(resolveApiBaseUrl('', 'stock.example.com')).toBe('');
  });
});
