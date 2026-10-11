import { describe, expect, it } from 'vitest';
import { buildCategoryInsights, formatSignedPct, momentumTone } from '../categoryMomentum';
import type { StockCategoryItem } from '../../types/stockCategory';
import type { IndustryHeatmapItem } from '../../api/industryHeatmap';

const category = (over: Partial<StockCategoryItem> & { code: string; name: string }): StockCategoryItem => ({
  color: '#8b5cf6',
  keywords: [],
  priority: 1,
  sort_order: 1,
  is_system: true,
  is_active: true,
  stock_count: 0,
  ...over,
});

const industry = (over: Partial<IndustryHeatmapItem> & { name: string; changePct: number }): IndustryHeatmapItem => ({
  memberCount: 10,
  upCount: 6,
  downCount: 4,
  flatCount: 0,
  amountYi: 100,
  ...over,
});

describe('momentumTone / formatSignedPct', () => {
  it('A 股口径：正=涨(up) 负=跌(down) 零/缺失=平(flat)', () => {
    expect(momentumTone(1.2)).toBe('up');
    expect(momentumTone(-1.2)).toBe('down');
    expect(momentumTone(0)).toBe('flat');
    expect(momentumTone(Number.NaN)).toBe('flat');
    expect(momentumTone(null)).toBe('flat');
  });

  it('带符号百分比不丢正号', () => {
    expect(formatSignedPct(2.1)).toBe('+2.10%');
    expect(formatSignedPct(-0.8)).toBe('-0.80%');
    expect(formatSignedPct(0)).toBe('0.00%');
    expect(formatSignedPct(null)).toBe('--');
  });
});

describe('buildCategoryInsights', () => {
  it('按行业名/关键词匹配并加权聚合涨跌与家数', () => {
    const insights = buildCategoryInsights(
      [category({ code: 'tech', name: '科技', keywords: ['半导体', '电子'] })],
      [
        industry({ name: '半导体', changePct: 3, memberCount: 10, upCount: 9, downCount: 1, leader: { code: '688981', name: '中芯国际', changePct: 6.2 } }),
        industry({ name: '电子元件', changePct: -1, memberCount: 30, upCount: 5, downCount: 25, laggard: { code: '002241', name: '歌尔股份', changePct: -4.4 } }),
        industry({ name: '银行', changePct: 0.4, memberCount: 20, upCount: 12, downCount: 8 }),
      ],
    );

    expect(insights).toHaveLength(1);
    const tech = insights[0];
    // (3*10 + -1*30) / 40 = 0.00
    expect(tech.avg_change_pct).toBe(0);
    expect(tech.up_count).toBe(14);
    expect(tech.down_count).toBe(26);
    expect(tech.stock_count).toBe(40);
    // 领涨取涨幅最高的行业龙头；领跌取同批次的落后标的
    expect(tech.strong_stocks[0]).toMatchObject({ name: '中芯国际', change_pct: 6.2 });
    expect(tech.strong_stocks[1]).toMatchObject({ name: '歌尔股份', change_pct: -4.4 });
  });

  it('匹配不到行业的分类不产出条目（不编造行情）', () => {
    const insights = buildCategoryInsights(
      [category({ code: 'unknown_sector', name: '冷门板块', keywords: [] })],
      [industry({ name: '银行', changePct: 0.4 })],
    );
    expect(insights).toEqual([]);
  });

  it('空输入安全返回空数组', () => {
    expect(buildCategoryInsights([], [])).toEqual([]);
    expect(buildCategoryInsights([category({ code: 'tech', name: '科技' })], [])).toEqual([]);
  });

  // 2026-10-11 按线上真实行业名单（Mongo stock_agent.stock_basic.industry = 证监会大类全称，86 个）校准。
  // 旧别名按东财/申万短名写，这批全是漏的；这里逐条锁死，防止再次回归成"数据未覆盖"。
  it.each([
    ['tech', '科技', '计算机、通信和其他电子设备制造业'],
    ['computer', '计算机', '软件和信息技术服务业'],
    ['comm', '通信', '电信、广播电视和卫星传输服务'],
    ['consumer', '消费', '食品制造业'],
    ['finance', '金融', '资本市场服务'],
    ['energy', '能源化工', '化学原料和化学制品制造业'],
    ['manufacturing', '高端制造', '汽车制造业'],
    ['medical', '医药生物', '医药制造业'],
    ['construct', '建筑', '房屋建筑业'],
    ['agri', '农业', '畜牧业'],
  ])('真实行业名对齐：分类 %s 能匹配到「%s」', (code, name, industryName) => {
    const insights = buildCategoryInsights(
      [category({ code, name, keywords: [] })],
      [industry({ name: industryName, changePct: 2, memberCount: 20 })],
    );
    expect(insights).toHaveLength(1);
    expect(insights[0].matched_industries?.[0]?.name).toBe(industryName);
  });
});
