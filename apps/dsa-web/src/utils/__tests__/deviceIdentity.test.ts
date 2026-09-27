import { beforeEach, describe, expect, it } from 'vitest';
import {
  getDeviceMachineCode,
  resetDeviceMachineCodeForTests,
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

  it('adopts a server-issued account machine code', () => {
    const accountCode = 'STOCK-111111-222222-333333-444444-555555-666666';

    expect(setDeviceMachineCode(accountCode)).toBe(accountCode);
    expect(getDeviceMachineCode()).toBe(accountCode);
    expect(window.localStorage.getItem('dsa:device-machine-code')).toBe(accountCode);
  });
});
