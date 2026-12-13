import { describe, expect, it } from 'vitest';

import type {
  AccumulationSignal,
  AccumulationZone,
  CapitalAccumulationAnalysis,
} from '../../api/capitalAccumulation';
import {
  buildForecastVerdict,
  buildMonitorAccumulation,
  buildMonitorAccumulationMap,
  evaluateAccumulationAlerts,
  evaluateAccumulationPosition,
} from '../monitorAccumulation';

const zone = (overrides: Partial<AccumulationZone> = {}): AccumulationZone => ({
  startDate: '2026-11-02',
  endDate: '2026-11-10',
  grade: 'strong',
  durationDays: 7,
  priceLow: 10,
  priceHigh: 11,
  strengthScore: 82,
  peakScore: 90,
  avgScore: 80,
  status: 'active',
  verification: { forwardBars: 5, verdict: 'pending', breakout: false },
  ...overrides,
} as AccumulationZone);

const signal = (level: AccumulationSignal['level'] = 'confirm'): AccumulationSignal => ({
  signal: 'early',
  level,
  triggerDate: '2026-11-10',
  score: 70,
  zonePreview: {
    startDate: '2026-11-08',
    endDate: '2026-11-10',
    durationDays: 3,
    strengthScore: 70,
    grade: 'medium',
    priceLow: 10,
    priceHigh: 11,
  },
  message: '连续 3 日温和放量，出现吸筹早期信号',
});

const analysis = (overrides: Partial<CapitalAccumulationAnalysis> = {}): CapitalAccumulationAnalysis => ({
  stockCode: '600000',
  generatedAt: '2026-11-10T15:00:00+08:00',
  barsUsed: 320,
  dataQuality: 'ok',
  zones: [zone()],
  activeZone: zone(),
  earlySignal: null,
  stats: { zones: 1, closed: 0, validated: 0, failed: 0 },
  ...overrides,
});

describe('evaluateAccumulationPosition / buildForecastVerdict', () => {
  it('区间内 / 上破 / 下破 / 无效价四态，含边界', () => {
    expect(evaluateAccumulationPosition(10, 10, 11)).toBe('inside');
    expect(evaluateAccumulationPosition(11, 10, 11)).toBe('inside');
    expect(evaluateAccumulationPosition(11.01, 10, 11)).toBe('above');
    expect(evaluateAccumulationPosition(9.99, 10, 11)).toBe('below');
    expect(evaluateAccumulationPosition(null, 10, 11)).toBe('unknown');
    expect(evaluateAccumulationPosition(10.5, 11, 10)).toBe('unknown');
  });

  it('动态收盘结论与 NextDayLiveMonitor 四价判定同口径', () => {
    expect(buildForecastVerdict(10.5, 10, 11)).toContain('落在吸筹区间内');
    expect(buildForecastVerdict(12, 10, 11)).toContain('不追高');
    expect(buildForecastVerdict(9, 10, 11)).toContain('偏弱');
    expect(buildForecastVerdict(null, 10, 11)).toContain('待盘中预测');
  });
});

describe('buildMonitorAccumulation', () => {
  it('活跃强吸筹 + 现价在区间内：可准备买入，口径同源', () => {
    const result = buildMonitorAccumulation({
      code: '600000',
      analysis: analysis(),
      currentPrice: 10.5,
      dynamicClose: 10.6,
    });
    expect(result).not.toBeNull();
    expect(result!.status).toBe('active');
    expect(result!.active).toBe(true);
    expect(result!.grade).toBe('strong');
    expect(result!.position).toBe('inside');
    expect(result!.forecastPosition).toBe('inside');
    expect(result!.tone).toBe('strong');
    expect(result!.canPrep).toBe(true);
    expect(result!.label).toContain('进行中');
    expect(result!.verdict).toContain('可留意准备买入');
    expect(result!.forecastVerdict).toContain('落在吸筹区间内');
    expect(result!.detail).toContain('非逐笔资金流');
  });

  it('现价上破区间：不追高但仍可查看预案，动态收盘上破同样标注', () => {
    const result = buildMonitorAccumulation({
      code: '600000', analysis: analysis(), currentPrice: 12, dynamicClose: 12.2,
    });
    expect(result!.position).toBe('above');
    expect(result!.verdict).toContain('不追高');
    expect(result!.forecastVerdict).toContain('不追高');
    expect(result!.canPrep).toBe(true); // 上破只是不追高，不是结构失效
  });

  it('现价跌破下沿：结构失效一票否决，不显示准备买入', () => {
    const result = buildMonitorAccumulation({
      code: '600000', analysis: analysis(), currentPrice: 9.5,
    });
    expect(result!.position).toBe('below');
    expect(result!.verdict).toContain('结构失效');
    expect(result!.canPrep).toBe(false);
    expect(result!.tone).toBe('neutral');
  });

  it('无实时行情时退用动态/固定收盘，不伪造现价', () => {
    const byDynamic = buildMonitorAccumulation({
      code: '600000', analysis: analysis(), dynamicClose: 10.4,
    });
    expect(byDynamic!.position).toBe('inside');
    const byFixed = buildMonitorAccumulation({
      code: '600000', analysis: analysis(), fixedClose: 9.2,
    });
    expect(byFixed!.position).toBe('below');
    const none = buildMonitorAccumulation({ code: '600000', analysis: analysis() });
    expect(none!.position).toBe('unknown');
    expect(none!.verdict).toContain('待盘中确认');
  });

  it('活跃优先于最近闭合区间（复用 pickActionableZone）', () => {
    const result = buildMonitorAccumulation({
      code: '600000',
      analysis: analysis({
        zones: [zone({ status: 'closed', priceLow: 20, priceHigh: 21 }), zone({ status: 'active' })],
        activeZone: zone(),
      }),
      currentPrice: 10.5,
    });
    expect(result!.low).toBe(10);
    expect(result!.active).toBe(true);
  });

  it('仅有早期信号：不伪造区间，只给观察结论', () => {
    const result = buildMonitorAccumulation({
      code: '600000',
      analysis: analysis({ zones: [], activeZone: null, earlySignal: signal() }),
      currentPrice: 10.5,
    });
    expect(result!.status).toBe('early');
    expect(result!.zone).toBeNull();
    expect(result!.canPrep).toBe(false);
    expect(result!.label).toBe('吸筹·早期');
    expect(result!.verdict).toContain('先观察');
  });

  it('无区间无信号返回 null（面板/矩阵布局完全不变）', () => {
    expect(buildMonitorAccumulation({ code: '600000', analysis: analysis({ zones: [], activeZone: null }) })).toBeNull();
    expect(buildMonitorAccumulation({ code: '600000', analysis: null })).toBeNull();
  });

  it('批量构造只收录有摘要的代码', () => {
    const map = buildMonitorAccumulationMap([
      { code: '600000', analysis: analysis(), currentPrice: 10.5 },
      { code: '600001', analysis: analysis({ zones: [], activeZone: null }) },
    ]);
    expect(map.size).toBe(1);
    expect(map.has('600000')).toBe(true);
  });
});

describe('evaluateAccumulationAlerts', () => {
  const items = [{ code: '600000', name: '浦发银行' }, { code: '600001', name: '邯郸钢铁' }];

  it('活跃中/强吸筹才提醒，弱吸筹只展示不弹', () => {
    const summaries = buildMonitorAccumulationMap([
      { code: '600000', analysis: analysis(), currentPrice: 10.5 },
      { code: '600001', analysis: analysis({ zones: [zone({ grade: 'weak' })], activeZone: null }), currentPrice: 10.5 },
    ]);
    const result = evaluateAccumulationAlerts(items, summaries);
    expect(result.activeKeys.size).toBe(1);
    expect(result.newAlerts[0].type).toBe('accum_active');
    expect(result.newAlerts[0].severity).toBe('info');
    expect(result.newAlerts[0].name).toBe('浦发银行');
  });

  it('跌破下沿为 critical，且不重复弹活跃提醒', () => {
    const summaries = buildMonitorAccumulationMap([
      { code: '600000', analysis: analysis(), currentPrice: 9.5 },
    ]);
    const result = evaluateAccumulationAlerts(items, summaries);
    expect(result.newAlerts).toHaveLength(1);
    expect(result.newAlerts[0].type).toBe('accum_break');
    expect(result.newAlerts[0].severity).toBe('critical');
  });

  it('早期信号仅 confirm/strong 提醒，watch 静默', () => {
    const confirm = evaluateAccumulationAlerts(
      items,
      buildMonitorAccumulationMap([{ code: '600000', analysis: analysis({ zones: [], activeZone: null, earlySignal: signal('confirm') }) }]),
    );
    expect(confirm.newAlerts[0].type).toBe('accum_early');
    const watch = evaluateAccumulationAlerts(
      items,
      buildMonitorAccumulationMap([{ code: '600000', analysis: analysis({ zones: [], activeZone: null, earlySignal: signal('watch') }) }]),
    );
    expect(watch.newAlerts).toHaveLength(0);
  });

  it('previouslyActive 去重：只在状态首次出现时给 newAlerts', () => {
    const summaries = buildMonitorAccumulationMap([
      { code: '600000', analysis: analysis(), currentPrice: 10.5 },
    ]);
    const first = evaluateAccumulationAlerts(items, summaries);
    expect(first.newAlerts).toHaveLength(1);
    const second = evaluateAccumulationAlerts(items, summaries, first.activeKeys);
    expect(second.newAlerts).toHaveLength(0);
    expect(second.activeKeys.size).toBe(1);
  });
});
