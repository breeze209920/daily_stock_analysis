import { describe, expect, it } from 'vitest';
import { useAnalysisStore } from '../analysisStore';
import type { AnalysisResult, AnalysisReport } from '../../types/analysis';

const result: AnalysisResult = { stockCode: '600519' } as AnalysisResult;
const report = { id: 1, meta: { queryId: 'q', stockCode: '600519', stockName: '贵州茅台', reportType: 'daily', createdAt: '2026-08-04' }, summary: {} } as unknown as AnalysisReport;

describe('analysisStore 分析状态机', () => {
  it('setResult clears error/history and switches back to analysis view', () => {
    useAnalysisStore.getState().setError({ message: 'boom' } as never);
    useAnalysisStore.getState().setHistoryReport(report);
    useAnalysisStore.getState().setResult(result);
    const s = useAnalysisStore.getState();
    expect(s.result).toBe(result);
    expect(s.error).toBeNull();
    expect(s.isHistoryView).toBe(false);
    expect(s.historyReport).toBeNull();
  });

  it('setHistoryReport switches to history view and clears result', () => {
    useAnalysisStore.getState().setResult(result);
    useAnalysisStore.getState().setHistoryReport(report);
    const s = useAnalysisStore.getState();
    expect(s.isHistoryView).toBe(true);
    expect(s.historyReport).toBe(report);
    expect(s.result).toBeNull();
    expect(s.error).toBeNull();
  });

  it('reset restores initial state', () => {
    useAnalysisStore.getState().setResult(result);
    useAnalysisStore.getState().setHistoryReport(report);
    useAnalysisStore.getState().reset();
    const s = useAnalysisStore.getState();
    expect(s.isLoading).toBe(false);
    expect(s.result).toBeNull();
    expect(s.error).toBeNull();
    expect(s.isHistoryView).toBe(false);
    expect(s.historyReport).toBeNull();
  });

  it('resetToAnalysis exits history view and keeps the current result', () => {
    useAnalysisStore.getState().setHistoryReport(report);
    useAnalysisStore.getState().setResult(result);
    useAnalysisStore.getState().resetToAnalysis();
    const s = useAnalysisStore.getState();
    expect(s.isHistoryView).toBe(false);
    expect(s.historyReport).toBeNull();
    expect(s.result).toBe(result); // 保留当前结果
  });
});
