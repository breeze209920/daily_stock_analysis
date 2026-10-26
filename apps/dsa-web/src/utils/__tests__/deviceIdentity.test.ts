import { beforeEach, describe, expect, it } from 'vitest';
import {
  getDeviceMachineCode,
  resetDeviceMachineCodeForTests,
  rotateDeviceMachineCode,
  setDeviceMachineCode,
} from '../deviceIdentity';

describe('deviceIdentity', () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetDeviceMachineCodeForTests();
  });

  it('keeps one stable device code for the same browser', () => {
    const first = getDeviceMachineCode();
    const second = getDeviceMachineCode();

    expect(first).toMatch(/^STOCK(?:-[A-F0-9]{6})+$/);
    expect(second).toBe(first);
    expect(window.localStorage.getItem('dsa:device-machine-code')).toBe(first);
  });

  it('restores an existing valid device code', () => {
    const existing = 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF';
    window.localStorage.setItem('dsa:device-machine-code', existing);
    resetDeviceMachineCodeForTests();

    expect(getDeviceMachineCode()).toBe(existing);
  });

  it('can persist an explicitly configured device code', () => {
    const configuredCode = 'STOCK-111111-222222-333333-444444-555555-666666';

    expect(setDeviceMachineCode(configuredCode)).toBe(configuredCode);
    expect(getDeviceMachineCode()).toBe(configuredCode);
    expect(window.localStorage.getItem('dsa:device-machine-code')).toBe(configuredCode);
  });

  it('rotates a legacy shared device code', () => {
    const sharedCode = 'STOCK-3DC06B-6D11C2-E7FFB7-CFC717-51CEB4-DC814B';
    window.localStorage.setItem('dsa:device-machine-code', sharedCode);
    resetDeviceMachineCodeForTests();

    const rotated = rotateDeviceMachineCode();

    expect(rotated).not.toBe(sharedCode);
    expect(getDeviceMachineCode()).toBe(rotated);
    expect(window.localStorage.getItem('dsa:device-machine-code')).toBe(rotated);
  });
});
