import { describe, expect, it } from 'vitest';

import {
  buildAlertDigest,
  severityOfAlert,
  summarizeAlertSeverities,
} from '../alertDigest';
import type { AlertLogItem } from '../../stores/alertLogStore';

const log = (extra: Partial<AlertLogItem> = {}): AlertLogItem => ({
  id: 'log-1',
  code: '600506',
  name: '统一股份',
  type: 'lh_near',
  message: '现价 14.82 接近预测最低',
  time: '21:09:34',
  ...extra,
});

describe('alertDigest · 预警频率治理', () => {
  it('按类型映射严重度，未知类型回退为提示', () => {
    expect(severityOfAlert('crash')).toBe('critical');
    expect(severityOfAlert('loss')).toBe('critical');
    expect(severityOfAlert('lh_imminent')).toBe('critical');
    expect(severityOfAlert('profit')).toBe('warning');
    expect(severityOfAlert('buy')).toBe('warning');
    expect(severityOfAlert('signal')).toBe('info');
    expect(severityOfAlert('lh_near')).toBe('info');
  });

  it('同股同类型合并为一条并保留最新文案，不同股票或类型分开', () => {
    const groups = buildAlertDigest([
      log({ id: 'a', type: 'crash', message: '最新闪崩' }),
      log({ id: 'b', type: 'crash', message: '较早闪崩' }),
      log({ id: 'c', type: 'crash', code: '003029', name: '吉大正元', message: '另一只股闪崩' }),
      log({ id: 'd', type: 'surge', message: '同股不同类' }),
    ]);

    expect(groups).toHaveLength(3);
    const crashGroup = groups.find((group) => group.key === '600506:crash');
    expect(crashGroup?.count).toBe(2);
    expect(crashGroup?.log.message).toBe('最新闪崩');
    expect(groups.find((group) => group.key === '003029:crash')?.count).toBe(1);
    expect(groups.find((group) => group.key === '600506:surge')?.count).toBe(1);
  });

  it('合并结果按严重度（严重 → 关注 → 提示）排序，同严重度保持原有先后', () => {
    const groups = buildAlertDigest([
      log({ id: '1', code: '000001', type: 'signal' }),
      log({ id: '2', code: '000002', type: 'profit' }),
      log({ id: '3', code: '000003', type: 'crash' }),
      log({ id: '4', code: '000004', type: 'surge' }),
      log({ id: '5', code: '000005', type: 'plunge' }),
    ]);

    expect(groups.map((group) => `${group.log.code}:${group.severity}`)).toEqual([
      '000003:critical',
      '000005:critical',
      '000002:warning',
      '000004:warning',
      '000001:info',
    ]);
  });

  it('严重度摘要按原始条数统计（不是合并后的分组数）', () => {
    const summary = summarizeAlertSeverities([
      log({ id: '1', type: 'crash' }),
      log({ id: '2', type: 'crash' }),
      log({ id: '3', type: 'profit' }),
      log({ id: '4', type: 'lh_near' }),
    ]);
    expect(summary).toEqual({ critical: 2, warning: 1, info: 1 });
  });
});
