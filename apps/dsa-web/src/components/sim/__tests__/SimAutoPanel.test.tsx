import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SimAutoStatus } from '../../../types/sim';
import { SimAutoPanel } from '../SimAutoPanel';
import { simApi } from '../../../api/sim';

vi.mock('../../../api/sim', () => ({
  simApi: {
    getAutoStatus: vi.fn(),
    listSignals: vi.fn(),
    strategyCatalog: vi.fn(),
    startAuto: vi.fn(),
    stopAuto: vi.fn(),
    updateAutoConfig: vi.fn(),
    duplicateStrategy: vi.fn(),
    tuneStrategy: vi.fn(),
  },
}));

const catalog = [
  { type: 'momentum_follow', label: '动量跟随', description: '跟随趋势', defaults: {} },
];

// 后端 strategy.params 经 toCamelCase 转驼峰后回填表单；门禁默认关闭，此处给出非默认值以验证回填。
const autoStatus = {
  enabled: false,
  lastSummary: '',
  tickSeconds: 300,
  running: false,
  strategy: {
    id: 1,
    accountId: 1,
    name: '全自动操盘',
    strategyType: 'momentum_follow',
    strategyLabel: '动量跟随',
    symbols: [],
    params: {
      compositeGateEnabled: false,
      compositeMinScore: 71,
      compositeMinPredictionConfidence: 22,
      compositeRequirePrediction: false,
    },
    status: 'stopped',
    autoTrade: true,
    maxPositionPct: 0.15,
    stopLossPct: 0.08,
    takeProfitPct: 0.2,
    lastSignal: '',
    errorMessage: '',
  },
  universeMode: 'auto',
  universeSize: 10,
  riskLimits: {},
  entryPolicy: {},
  exitPolicy: {},
  t0: {
    config: {
      enabled: false,
      highPct: 0.8,
      lowPct: 0.2,
      ratio: 0.3,
      minSpreadPct: 0.8,
      settlementHhmm: '14:40',
      maxRounds: 1,
    },
    stats: { rounds: 0, closed: 0, open: 0, expired: 0, success: 0, successRatePct: 0, totalPnl: 0 },
  },
  candidates: [],
  snapshot: {},
} as unknown as SimAutoStatus;

const renderPanel = () =>
  render(
    <MemoryRouter>
      <SimAutoPanel accountId={1} onChanged={() => undefined} />
    </MemoryRouter>,
  );

/** 展开「操盘配置」并等待后端配置回填完成 */
const openConfig = async () => {
  fireEvent.click(await screen.findByRole('button', { name: /展开配置/ }));
  await waitFor(() =>
    expect((screen.getByLabelText('最小综合评分') as HTMLInputElement).value).toBe('71'),
  );
};

const selectValue = (label: string) => (screen.getByLabelText(label) as HTMLSelectElement).value;
const inputEl = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

describe('SimAutoPanel 甲乙综合评分门禁', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(simApi.strategyCatalog).mockResolvedValue(catalog);
    vi.mocked(simApi.getAutoStatus).mockResolvedValue(autoStatus);
    vi.mocked(simApi.listSignals).mockResolvedValue([]);
    vi.mocked(simApi.updateAutoConfig).mockResolvedValue(autoStatus);
  });

  it('渲染门禁开关与三项参数，未启用时后三项置灰', async () => {
    renderPanel();
    await openConfig();

    expect(selectValue('启用综合评分门禁')).toBe('off');
    expect(inputEl('最小综合评分')).toHaveValue(71);
    expect(inputEl('最小预测置信度')).toHaveValue(22);
    expect(selectValue('必须存在预测四价')).toBe('off');

    // 门禁未启用 → 后三项不可编辑
    expect(inputEl('最小综合评分')).toBeDisabled();
    expect(inputEl('最小预测置信度')).toBeDisabled();
    expect(screen.getByLabelText('必须存在预测四价')).toBeDisabled();
  });

  it('开启门禁并调整参数后，保存时字段正确透传', async () => {
    renderPanel();
    await openConfig();

    fireEvent.change(screen.getByLabelText('启用综合评分门禁'), { target: { value: 'on' } });
    expect(inputEl('最小综合评分')).not.toBeDisabled();

    fireEvent.change(inputEl('最小综合评分'), { target: { value: '80' } });
    fireEvent.change(inputEl('最小预测置信度'), { target: { value: '35' } });
    fireEvent.change(screen.getByLabelText('必须存在预测四价'), { target: { value: 'on' } });

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }));

    await waitFor(() => expect(simApi.updateAutoConfig).toHaveBeenCalledTimes(1));
    expect(simApi.updateAutoConfig).toHaveBeenCalledWith(
      expect.objectContaining({
        compositeGateEnabled: true,
        compositeMinScore: 80,
        compositeMinPredictionConfidence: 35,
        compositeRequirePrediction: true,
      }),
    );
  });
});
