import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ComprehensiveAnalysisPanel } from '../ComprehensiveAnalysisPanel';
import type { ComprehensiveAnalysisData } from '../../../types/analysis';

const analysis: ComprehensiveAnalysisData = {
  version: '1.0',
  overall: {
    score: 68.4,
    direction: 'bullish',
    confidence: 'medium',
    confidenceLabel: '中等',
    coverage: 0.83,
    availableDimensions: 5,
    totalDimensions: 6,
    summary: '多维综合评分 68.4，方向 bullish。',
  },
  dimensions: {
    technical: {
      key: 'technical',
      label: '技术趋势',
      score: 76,
      direction: 'bullish',
      status: 'available',
      summary: '技术趋势偏bullish。',
      sources: ['quant_score_engine'],
      evidence: [],
      warnings: [],
    },
    industry: {
      key: 'industry',
      label: '行业板块',
      score: 64,
      direction: 'bullish',
      status: 'partial',
      summary: '电子综合景气 64.0 分。',
      sources: ['pre_market.sector_groups'],
      evidence: [],
      warnings: [],
    },
  },
  recommendation: {
    action: 'add',
    label: '逢低加仓',
    score: 68.4,
    confidence: 'medium',
    confidenceLabel: '中等',
    position: '35%-50%，确认后加仓',
    thesis: '多维证据偏积极，但仍应按计划分批。',
    entryStrategy: '仅在量价确认后介入。',
    exitStrategy: '跌破关键支撑时离场。',
    hardVetoes: [],
  },
  dataAlignment: {
    status: 'partial',
    sources: ['quant_score_engine'],
    warnings: ['集合竞价结论为行情推算代理'],
    missingDimensions: ['institutional_capital'],
  },
};

describe('ComprehensiveAnalysisPanel', () => {
  it('renders the unified score, dimensions and action baseline', () => {
    render(<ComprehensiveAnalysisPanel analysis={analysis} language="zh" />);

    expect(screen.getByTestId('comprehensive-analysis-panel')).toBeVisible();
    expect(screen.getByText('多维综合研判')).toBeVisible();
    expect(screen.getByText('逢低加仓')).toBeVisible();
    expect(screen.getByText((_, element) => element?.textContent === '综合评分 68.4')).toBeVisible();
    expect(screen.getByText('技术趋势')).toBeVisible();
    expect(screen.getByText('行业板块')).toBeVisible();
    expect(screen.getByText('35%-50%，确认后加仓')).toBeVisible();
    expect(screen.getByText('集合竞价结论为行情推算代理')).toBeVisible();
  });

  it('缺失维度不再叠加「未知」方向，收敛为单一「缺失」状态标注', () => {
    render(
      <ComprehensiveAnalysisPanel
        analysis={{
          ...analysis,
          dimensions: {
            ...analysis.dimensions,
            institutional_capital: {
              key: 'institutional_capital',
              label: '机构资金',
              score: null,
              direction: 'unknown',
              status: 'unavailable',
              summary: '未获取到机构资金数据。',
              sources: [],
              evidence: [],
              warnings: [],
            },
          },
        }}
        language="zh"
      />,
    );

    // 维度仍渲染，状态徽标标注「缺失」，分值占位为 --
    expect(screen.getByText('机构资金')).toBeVisible();
    expect(screen.getByText('缺失')).toBeVisible();
    expect(screen.getByText('--')).toBeVisible();
    // 缺失维度不再叠加方向「未知」（与「缺失」徽标是同一空值的两种说法）
    expect(screen.queryByText('未知')).not.toBeInTheDocument();
  });
});
