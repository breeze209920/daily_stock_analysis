import { describe, expect, it } from 'vitest';
import {
  getCategoryDescription,
  getCategoryDescriptionZh,
  getCategoryTitle,
  getCategoryTitleZh,
  getFieldDescriptionZh,
  getFieldOptionLabel,
  getFieldOptionLabelZh,
  getFieldTitleZh,
} from '../systemConfigI18n';

describe('systemConfigI18n', () => {
  it('returns zh category titles and descriptions with fallbacks', () => {
    expect(getCategoryTitleZh('ai_model')).toBe('AI 模型');
    expect(getCategoryTitleZh('backtest')).toBe('回测配置');
    expect(getCategoryTitle('ai_model', undefined, 'en')).toBe('AI models');
    expect(getCategoryTitle('ai_model')).toBe('AI 模型');
    expect(getCategoryTitle('unknown' as never, '回退', 'en')).toBe('回退');
    expect(getCategoryDescriptionZh('notification')).toContain('机器人');
    expect(getCategoryDescription('base', undefined, 'en')).toContain('Manage watchlists');
    expect(getCategoryDescription('unknown' as never, '回退描述')).toBe('回退描述');
    expect(getCategoryDescription('unknown' as never)).toBe('');
  });

  it('returns field titles and descriptions with fallbacks', () => {
    expect(getFieldTitleZh('STOCK_LIST')).toBe('自选股列表');
    expect(getFieldTitleZh('NOT_A_KEY', '回退标题')).toBe('回退标题');
    expect(getFieldTitleZh('NOT_A_KEY')).toBe('NOT_A_KEY');
    expect(getFieldDescriptionZh('NEWS_MAX_AGE_DAYS')).toContain('天');
    expect(getFieldDescriptionZh('NOT_A_KEY', '回退')).toBe('回退');
  });

  it('resolves option labels with normalization and fallback matching', () => {
    expect(getFieldOptionLabelZh('LOG_LEVEL', 'debug')).toBe('调试');
    expect(getFieldOptionLabelZh('LOG_LEVEL', ' DEBUG ')).toBe('调试');
    expect(getFieldOptionLabelZh('AGENT_SKILL_ROUTING', 'auto')).toBe('自动（按市场状态）');
    expect(getFieldOptionLabelZh('REPORT_LANGUAGE', 'zh')).toBe('中文');
    expect(getFieldOptionLabel('LOG_LEVEL', 'debug', undefined, 'en')).toBe('Debug');
    expect(getFieldOptionLabelZh('NOT_A_KEY', 'raw-value', '回退')).toBe('回退');
    expect(getFieldOptionLabelZh('NOT_A_KEY', 'raw-value')).toBe('raw-value');
    expect(getFieldOptionLabelZh('LOG_LEVEL', 'unknown-level', '回退')).toBe('回退');
    // fallback 标签命中 map 时返回规范化标签
    expect(getFieldOptionLabelZh('GENERATION_FALLBACK_BACKEND', 'x', '默认模型配置')).toBe('默认模型配置');
  });

  it('normalizes option tokens case-insensitively', () => {
    expect(getFieldOptionLabelZh('NEWS_STRATEGY_PROFILE', 'ULTRA_SHORT')).toBe('超短线（1天）');
  });
});
