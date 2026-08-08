import { describe, expect, it, vi } from 'vitest';
import { generateUUID } from '../uuid';

describe('generateUUID', () => {
  it('uses crypto.randomUUID when available', () => {
    const cryptoMock = { randomUUID: vi.fn(() => '11111111-2222-4333-8444-555555555555') };
    vi.stubGlobal('crypto', cryptoMock);

    expect(generateUUID()).toBe('11111111-2222-4333-8444-555555555555');
    expect(cryptoMock.randomUUID).toHaveBeenCalled();

    vi.unstubAllGlobals();
  });

  it('falls back to random-based uuid v4 format', () => {
    const cryptoMock = {} as Crypto;
    vi.stubGlobal('crypto', cryptoMock);
    vi.spyOn(Math, 'random').mockReturnValue(0.5);

    const uuid = generateUUID();

    expect(uuid).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);

    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
});
