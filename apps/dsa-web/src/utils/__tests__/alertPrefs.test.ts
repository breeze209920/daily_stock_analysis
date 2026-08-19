import { describe, expect, it, beforeEach } from 'vitest';
import { DEFAULT_ALERT_PREFS, loadAlertPrefs, saveAlertPrefs } from '../alertPrefs';

describe('alertPrefs 提醒个性化设置', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('无存储时返回默认全开 + 10 分钟冷却', () => {
    const prefs = loadAlertPrefs();
    expect(prefs.cooldownMinutes).toBe(10);
    expect(Object.values(prefs.enabled).every(Boolean)).toBe(true);
  });

  it('保存后可恢复', () => {
    saveAlertPrefs({ enabled: { ...DEFAULT_ALERT_PREFS.enabled, loss: false }, cooldownMinutes: 30, stopLossPct: -8.0 });
    const prefs = loadAlertPrefs();
    expect(prefs.enabled.loss).toBe(false);
    expect(prefs.enabled.profit).toBe(true);
    expect(prefs.cooldownMinutes).toBe(30);
    expect(prefs.stopLossPct).toBe(-8.0);
  });

  it('部分存储与非法值回退默认', () => {
    localStorage.setItem('dsa_alert_prefs', JSON.stringify({ enabled: { crash: false }, cooldownMinutes: 999 }));
    const prefs = loadAlertPrefs();
    expect(prefs.enabled.crash).toBe(false);
    expect(prefs.enabled.entry).toBe(true);
    expect(prefs.cooldownMinutes).toBe(10); // 999 超界回退默认
  });

  it('损坏 JSON 回退默认', () => {
    localStorage.setItem('dsa_alert_prefs', '{bad json');
    const prefs = loadAlertPrefs();
    expect(prefs.cooldownMinutes).toBe(10);
    expect(prefs.enabled.loss).toBe(true);
  });
});
