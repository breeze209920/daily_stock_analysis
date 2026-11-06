import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { JiayiLiveMonitorItem } from '../../../api/jiayiScore';
import type { ForecastSummary } from '../../../types/analysis';
import { KronosNextDayProjection } from '../KronosNextDayProjection';

const { liveMock, klineMock } = vi.hoisted(() => ({ liveMock: vi.fn(), klineMock: vi.fn() }));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: { getLiveMonitor: liveMock },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: klineMock },
}));

/** 实时行情那一半的桩件（对照值与卡片同源是本次要锁的行为，故动态价取卡片同量级）。 */
const liveItem = (): JiayiLiveMonitorItem => ({
  stockCode: '600593',
  stockName: '大连圣亚',
  // 评分快照里是另一组数：正是 2026-10-16 线上截图里与卡片打架的那组
  prediction: { open: 8.25, high: 8.31, low: 8.06, close: 8.16 },
  predictionTradeDate: '2026-10-16',
  monitor: {
    predictionStatus: 'ok',
    predictionTargetDate: '2026-10-16',
    liveAvailable: true,
    session: 'intraday',
    isTrading: true,
    dynamic: {
      open: 48.9, high: 49.2, low: 48.5, last: 48.8, prevClose: 48.97, changePct: -0.35,
      vwap: 48.8, sessionProgress: 0.4, closeEstimate: 48.8,
      closeEstimateMethod: 'vwap_to_last', closeEstimateNote: '盘中预估',
      tradeDate: '2026-10-16', updatedAt: '2026-10-16T10:30:05+08:00',
      staleSeconds: 2, dataSource: 'eastmoney',
    },
    todayBias: { label: 'flat', changePct: -0.35, strength: 'weak', basis: 'vwap_to_last', note: null },
    compare: {
      comparable: true, openPct: null, highPct: null, lowPct: null, lastPct: null,
      rangePositionPct: null, breached: null, bandCovered: true,
    },
    // 当日四价的**实时预测**（随行情刷新）：与卡片那份固定预测是两组不同的数
    dynamicForecast: {
      open: 48.9, high: 50.0, low: 48.3, close: 48.7,
      remainingExtent: 0.6, progress: 0.4, method: 'remaining_vol', closed: false,
      caliber: {
        open: '集合竞价结果（已确定）',
        high: '随行情刷新的当日预测（现价＋剩余波动，取固定预测上限）',
        low: '随行情刷新的当日预测（现价−剩余波动，取固定预测下限）',
        close: '动态预估收盘（当日均价→最新价加权）',
      },
    },
    dynamicCompare: { openPct: 0.9, highPct: -0.56, lowPct: 0.42, closePct: -0.23, comparable: true },
    warnings: [],
  },
});

/** 面板已展示的次日 OHLC（大连圣亚 600593 的线上样例）。 */
const baseSummary = {
  lastClose: 48.97,
  nextDayOpen: 48.45,
  nextDayHigh: 50.28,
  nextDayLow: 48.1,
  nextDayClose: 48.81,
  nextDayChangePct: -0.33,
} as ForecastSummary;

/**
 * 「波动超出模型区间」提示的渲染契约（服务端判定见
 * src/services/kronos/service.py 的 AMPLITUDE_RISK_RATIO）。
 *
 * 提示是**有证据才打扰**：必须同时满足
 *   ① summary.nextDayRangeRisk === 'high'（服务端已判定模型区间窄于该股近期实际振幅）
 *   ② 近 20 日振幅与预测振幅两个字段都有值（提示要带出真实数字，不能只说"有风险"）
 * 任一不满足都不渲染 —— 因此下面的用例里"不展示"占三例，它们防的是误报与空提示。
 */
describe('KronosNextDayProjection 高波动提示', () => {
  it('把「固定预测生成后不变」放在最高/最低卡片内', () => {
    render(<KronosNextDayProjection summary={baseSummary} />);

    const range = screen.getByTestId('kronos-fixed-range');
    expect(within(range).getByTestId('kronos-fixed-immutable')).toHaveTextContent('固定预测生成后不变');
  });

  it('固定预测涨跌幅只使用目标日预测开盘作为基准', () => {
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          nextDayModelRawOpen: 48.3,
          nextDayModelRawClose: 48.6,
        }}
      />,
    );

    expect(screen.getByTestId('kronos-fused-open-pct')).toHaveTextContent('0.00%');
    expect(screen.getByTestId('kronos-fused-high-pct')).toHaveTextContent('+3.78%');
    expect(screen.getByTestId('kronos-fused-low-pct')).toHaveTextContent('-0.72%');
    expect(screen.getByTestId('kronos-fused-close-pct')).toHaveTextContent('+0.74%');
    expect(screen.getByTestId('kronos-model-raw-close')).toHaveTextContent('+0.62%');

    // 前收盘和旧口径涨跌幅不得再进入固定预测卡片。
    expect(screen.queryByText('较前收盘')).not.toBeInTheDocument();
    expect(screen.queryByText('-1.06%')).not.toBeInTheDocument();
    expect(screen.queryByText('-0.33%')).not.toBeInTheDocument();
  });

  it('nextDayRangeRisk=high 时展示「波动超出模型区间」，并带上两个振幅与倍数', () => {
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          nextDayRangeRisk: 'high',
          nextDayRecentAmplitudePct: 7.38,
          nextDayPredAmplitudePct: 3.91,
          nextDayAmplitudeRatio: 1.89,
        }}
      />,
    );

    // 除文案外还要断言两个活数据与倍数：提示必须给出"为什么说它波动超出区间"的依据
    const hint = screen.getByTestId('kronos-amplitude-risk-hint');
    expect(hint).toBeInTheDocument();
    expect(hint.textContent).toContain('波动超出模型区间');
    expect(hint.textContent).toContain('7.38%');
    expect(hint.textContent).toContain('3.91%');
    expect(hint.textContent).toContain('1.9 倍');
    expect(hint.textContent).toContain('容易被实际影线击穿');
  });

  it('nextDayRangeRisk=normal 时不展示提示', () => {
    // normal = 预测区间已覆盖该股近期实际波动，此时提示属于误报
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          nextDayRangeRisk: 'normal',
          nextDayRecentAmplitudePct: 3.0,
          nextDayPredAmplitudePct: 3.9,
          nextDayAmplitudeRatio: 0.77,
        }}
      />,
    );

    expect(screen.queryByTestId('kronos-amplitude-risk-hint')).not.toBeInTheDocument();
  });

  it('缺风险字段（旧数据 / 确定性兜底引擎）时不展示提示', () => {
    // 这两个振幅字段是 2026-10-08 新增的：此前生成的报告 payload 里没有它们，
    // 确定性兜底引擎在拿不到历史 K 线时也会给出 None → 都按"不展示"处理
    render(<KronosNextDayProjection summary={baseSummary} />);

    expect(screen.queryByTestId('kronos-amplitude-risk-hint')).not.toBeInTheDocument();
  });

  it('risk=high 但振幅字段缺失时不展示（避免出现没有数据的提示）', () => {
    // 字段齐备性守卫：只判 risk 会让提示退化成一句没有数字的空话
    render(<KronosNextDayProjection summary={{ ...baseSummary, nextDayRangeRisk: 'high' }} />);

    expect(screen.queryByTestId('kronos-amplitude-risk-hint')).not.toBeInTheDocument();
  });
});

/**
 * 「盘中降级（锚点过期）」提示的渲染契约。
 *
 * 成因：盘中 require_intraday=True 本应走联网分支注入当日实时 bar，但 6 个数据源全失败时
 * _prepare_history_df 会**静默回退仓库**，锚点停在上一交易日 —— 这正是
 * 「开盘预测比实际高很多」的成因（实测 600641 2026-10-09 13:38：锚点 10-08 收 45.32，
 * 次日实际开 44.20）。因此必须显式告知，且此类结果不写入预测台账。
 */
describe('KronosNextDayProjection 盘中降级提示', () => {
  it('dataFreshness.intradayDegraded=true 时展示降级提示，并改写数据状态文案', () => {
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          dataFreshness: { marketPhase: 'intraday', intradayDegraded: true, asOfDate: '2026-10-08' },
        }}
        asOfDate="2026-10-08"
      />,
    );

    const hint = screen.getByTestId('kronos-intraday-degraded-hint');
    expect(hint).toBeInTheDocument();
    expect(hint.textContent).toContain('本次为降级预测');
    expect(hint.textContent).toContain('不计入预测台账');
    // 状态文案必须改为「取数失败」：绝不能在锚点过期时还说成「已含当日实时行情」
    expect(screen.getByText('盘中实时取数失败，锚点已回落至上一交易日收盘')).toBeInTheDocument();
    expect(screen.queryByText('盘中，已含当日实时行情（未收盘）')).not.toBeInTheDocument();
  });

  it('未降级时不展示降级提示，保留原有的盘中乐观文案', () => {
    render(
      <KronosNextDayProjection
        summary={{ ...baseSummary, dataFreshness: { marketPhase: 'intraday' } }}
      />,
    );

    expect(screen.queryByTestId('kronos-intraday-degraded-hint')).not.toBeInTheDocument();
    expect(screen.getByText('盘中，已含当日实时行情（未收盘）')).toBeInTheDocument();
  });
});

/**
 * 「收盘前不得出现下一交易日预测」的渲染契约（2026-10-14 用户要求）。
 *
 * 成因：锚点就是「今天」且今天尚未收盘时，等于用未完成的当日 bar 外推次日
 * （实测 10-14 11:45 在展示 10-15 的预测），结果必然不精确。
 * 后端在 data_freshness 显式给出 `anchor_unfinished_today`，前端据此**完全不渲染**
 * 预测价、预测日与详情 —— 下面逐项锁定"不出现"。
 */
describe('KronosNextDayProjection 收盘前拦截下一交易日预测', () => {
  const blockedSummary: ForecastSummary = {
    ...baseSummary,
    dataFreshness: {
      marketPhase: 'intraday',
      asOfDate: '2026-10-14',
      anchorUnfinishedToday: true,
    },
  };

  it('anchorUnfinishedToday=true 时展示拦截说明，且不出现任何预测价与预测日', () => {
    render(
      <KronosNextDayProjection
        summary={blockedSummary}
        nextTradingDate="2026-10-15"
        asOfDate="2026-10-14"
      />,
    );

    const blocked = screen.getByTestId('kronos-next-day-blocked');
    expect(blocked).toBeInTheDocument();
    expect(blocked.textContent).toContain('今日尚未收盘');
    expect(blocked.textContent).toContain('收盘后');

    // 关键：四个预测价、口径标签、模型原始值、预测区间一律不得出现
    expect(screen.queryByText('48.45')).not.toBeInTheDocument();
    expect(screen.queryByText('50.28')).not.toBeInTheDocument();
    expect(screen.queryByText('48.10')).not.toBeInTheDocument();
    expect(screen.queryByText('48.81')).not.toBeInTheDocument();
    expect(screen.queryByText('下一交易日')).not.toBeInTheDocument();
    expect(screen.queryByText('预测 OHLC')).not.toBeInTheDocument();
    expect(screen.queryByText('开盘（融合预测）')).not.toBeInTheDocument();
    expect(screen.queryByText('收盘（融合预测）')).not.toBeInTheDocument();
    expect(screen.queryByTestId('kronos-model-raw-open')).not.toBeInTheDocument();
    // 预测日（下一次预测目标日）本身也不出现
    expect(screen.queryByText(/2026-10-15/)).not.toBeInTheDocument();
    // 详情入口与详情面板同样不出现
    expect(screen.queryByText('详情')).not.toBeInTheDocument();
  });

  it('未标记该字段时照旧渲染预测（收盘后 / 盘前场景不受影响）', () => {
    render(
      <KronosNextDayProjection
        summary={{ ...baseSummary, dataFreshness: { marketPhase: 'postclose' } }}
      />,
    );

    expect(screen.queryByTestId('kronos-next-day-blocked')).not.toBeInTheDocument();
    expect(screen.getByText('48.45')).toBeInTheDocument();
  });

  it('传入本交易日预测四价时，展示「本交易日」而仍不出现次日预测日', () => {
    // 用户要求（2026-10-14）：拦截次日预测的同时，当天该有的预测四价不能丢。
    // 数据来自上一交易日收盘后已生成的评分快照，调用方已校验数据日早于今天。
    render(
      <KronosNextDayProjection
        summary={blockedSummary}
        nextTradingDate="2026-10-15"
        asOfDate="2026-10-14"
        todayPrediction={{
          open: 9.11,
          high: 9.3,
          low: 8.95,
          close: 8.99,
          prevClose: 9.03,
          targetDate: '2026-10-14',
        }}
        todayPredictionLabel="Kronos 面板"
      />,
    );

    const block = screen.getByTestId('kronos-today-prediction');
    expect(block).toBeInTheDocument();
    expect(block.textContent).toContain('本交易日');
    expect(block.textContent).toContain('预测 OHLC');
    expect(block.textContent).toContain('Kronos 面板');
    // 显式标出预测日（=今天），避免用户把它与「数据截至（锚点）」混淆成前一日的预测
    expect(screen.getByTestId('kronos-today-target-date')).toHaveTextContent('2026-10-14（周三）');
    // 四价全部展示；涨跌幅只使用本交易日预测开盘 9.11 作为基准
    expect(screen.getByText('9.11')).toBeInTheDocument();
    expect(screen.getByText('9.30')).toBeInTheDocument();
    expect(screen.getByText('8.95')).toBeInTheDocument();
    expect(screen.getByText('8.99')).toBeInTheDocument();
    expect(screen.getByTestId('kronos-today-开盘-pct')).toHaveTextContent('0.00%');
    expect(screen.getByTestId('kronos-today-最高-pct')).toHaveTextContent('+2.09%');
    expect(screen.getByTestId('kronos-today-最低-pct')).toHaveTextContent('-1.76%');
    expect(screen.getByTestId('kronos-today-收盘-pct')).toHaveTextContent('-1.32%');
    expect(screen.queryByText('较前收盘')).not.toBeInTheDocument();

    // 仍然不得出现「下一交易日」口径与次日预测日
    expect(screen.queryByText('下一交易日')).not.toBeInTheDocument();
    expect(screen.queryByText('开盘（融合预测）')).not.toBeInTheDocument();
    expect(screen.queryByText(/2026-10-15/)).not.toBeInTheDocument();
    // 未传 stockCode 时不该凭空长出实时动态行
    expect(screen.queryByTestId('next-day-live-monitor')).not.toBeInTheDocument();
  });

  it('本交易日分支（今日未收盘）同样渲染实时动态行，并对照本交易日预测四价', async () => {
    liveMock.mockResolvedValue({ items: [liveItem()], missing: [], fetchedAt: null });
    klineMock.mockResolvedValue({ periods: [] });

    render(
      <KronosNextDayProjection
        summary={blockedSummary}
        nextTradingDate="2026-10-15"
        asOfDate="2026-10-14"
        stockCode="600593"
        todayPrediction={{
          open: 9.11, high: 9.3, low: 8.95, close: 8.99,
          prevClose: 9.03, targetDate: '2026-10-14',
        }}
        todayPredictionLabel="Kronos 面板"
      />,
    );

    // 实时动态行出现，行内「预测」＝后端随行情刷新的动态四价（48.9 / 50 / 48.3 / 48.7）
    expect(await screen.findByTestId('next-day-live-open-ref')).toHaveTextContent('实时开盘');
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('已实现最高');
    // 对照的「固定预测」＝本卡上方那组本交易日预测四价（9.11 / 9.30 / 8.95 / 8.99），
    // 现在只占底部一行（不再逐格平行摆放）
    const fixedRefs = screen.getByTestId('next-day-live-fixed-refs');
    expect(fixedRefs).toHaveTextContent('开 9.11');
    expect(fixedRefs).toHaveTextContent('高 9.3');
    expect(fixedRefs).toHaveTextContent('低 8.95');
    expect(fixedRefs).toHaveTextContent('收 8.99');
    expect(liveMock).toHaveBeenCalledWith(
      ['600593'],
      expect.objectContaining({ open: 9.11, high: 9.3, low: 8.95, close: 8.99, targetDate: '2026-10-14' }),
    );
  });
});

/**
 * 实时动态行与本卡「同源」的契约。
 *
 * 2026-10-16 线上截图：卡片的固定预测是 8.29 / 8.48 / 8.20 / 8.34，动态行却列着
 * 8.25 / 8.31 / 8.06 / 8.16（评分快照那组），一张卡上两组预测数字。动态行必须吃
 * 卡片自己显示的那组四价，并把同一组交给后端算偏差与风险提示。
 */
describe('KronosNextDayProjection 实时动态行与卡片同源', () => {
  beforeEach(() => {
    liveMock.mockReset();
    klineMock.mockReset();
    klineMock.mockResolvedValue({ periods: [] });
    liveMock.mockResolvedValue({ items: [liveItem()], missing: [], fetchedAt: null });
  });

  it('卡片四价与动态预测各归其位：卡片那组作为「固定预测」对照，行内预测用后端的动态四价', async () => {
    render(
      <KronosNextDayProjection
        summary={baseSummary}
        nextTradingDate="2026-10-16"
        stockCode="600593"
      />,
    );

    // 行内「预测」＝后端随行情刷新的动态四价（48.9 / 50.0 / 48.3 / 48.7）
    expect(await screen.findByTestId('next-day-live-open-ref')).toHaveTextContent('实时开盘');
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('已实现最高');
    expect(screen.getByTestId('next-day-live-low-ref')).toHaveTextContent('已实现最低');
    expect(screen.getByTestId('next-day-live-last-ref')).toHaveTextContent('最新价');
    // 卡片上方那组（48.45 / 50.28 / 48.10 / 48.81）以一行「固定预测」对照留在四价块底部
    const fixedRefs = screen.getByTestId('next-day-live-fixed-refs');
    expect(fixedRefs).toHaveTextContent('开 48.45');
    expect(fixedRefs).toHaveTextContent('高 50.28');
    expect(fixedRefs).toHaveTextContent('低 48.1');
    expect(fixedRefs).toHaveTextContent('收 48.81');
    // 快照那组不再出现在卡片的任何一处
    expect(screen.queryByText(/预测收盘 8.16/)).not.toBeInTheDocument();
    expect(liveMock).toHaveBeenCalledWith(
      ['600593'],
      expect.objectContaining({
        open: 48.45, high: 50.28, low: 48.1, close: 48.81, prevClose: 48.97, targetDate: '2026-10-16',
      }),
    );
  });
});

/**
 * L3/L4 读数（区间 / 概率 / 相对强弱）的渲染契约（2026-11-06）。
 *
 * 三层是**追加**读数：四价的开/高/低/收布局不变，三条新文案只并排放在底部脚注；
 * 任一字段缺失时整条不渲染，保证旧接口下的布局与接入前完全一致。
 */
describe('KronosNextDayProjection L3/L4 读数', () => {
  it('有值时不改动四价，只追加收盘区间、概率与截面强弱', () => {
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          nextDayRangeLow: 47.62,
          nextDayRangeHigh: 50.32,
          nextDayRangeLevel: 0.8,
          nextDayProbUp: 57.3,
          nextDayProbCalibration: 'isotonic:v1-2026-11-06',
          nextDayRelStrengthRank: 128,
          nextDayRelStrengthN: 5231,
          nextDayRelStrengthPct: 88,
          nextDayRelStrengthBand: '偏强',
        }}
      />,
    );

    expect(screen.getByText(/收盘区间 47.62~50.32（目标覆盖 80%）/)).toBeInTheDocument();
    expect(screen.getByText(/次日收涨概率 57.3%/)).toBeInTheDocument();
    expect(screen.getByText(/截面强弱 第 128\/5231（88分位·偏强）/)).toBeInTheDocument();
    // 四价仍在原位，没有被新读数替换或重排
    expect(screen.getByText('48.45')).toBeInTheDocument();
    expect(screen.getByText('50.28')).toBeInTheDocument();
    expect(screen.getByText('48.10')).toBeInTheDocument();
    expect(screen.getByText('48.81')).toBeInTheDocument();
  });

  it('行业中性字段有值时与全市场分位并列展示，并带上行业名', () => {
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          nextDayRelStrengthRank: 128,
          nextDayRelStrengthN: 5231,
          nextDayRelStrengthPct: 88,
          nextDayRelStrengthBand: '偏强',
          nextDayRelStrengthIndustryPct: 72,
          nextDayRelStrengthIndustryRank: 3,
          nextDayRelStrengthIndustryBand: '偏强',
          nextDayRelStrengthIndustryN: 42,
          nextDayRelStrengthIndustryName: '电子',
        }}
      />,
    );

    expect(screen.getByText(/截面强弱 第 128\/5231（88分位·偏强）/)).toBeInTheDocument();
    const industry = screen.getByTestId('kronos-industry-strength');
    expect(industry).toHaveTextContent('行业内 第 3/42（72分位·偏强）· 电子');
  });

  it('行业组样本不足（字段缺失）时只展示全市场分位，不渲染行业行', () => {
    render(
      <KronosNextDayProjection
        summary={{
          ...baseSummary,
          nextDayRelStrengthRank: 128,
          nextDayRelStrengthN: 5231,
          nextDayRelStrengthPct: 88,
          nextDayRelStrengthBand: '偏强',
        }}
      />,
    );

    expect(screen.getByText(/截面强弱 第 128\/5231/)).toBeInTheDocument();
    expect(screen.queryByTestId('kronos-industry-strength')).not.toBeInTheDocument();
  });

  it('旧数据没有 L3/L4 字段时不渲染任何新读数', () => {
    render(<KronosNextDayProjection summary={baseSummary} />);

    expect(screen.queryByText(/收盘区间/)).not.toBeInTheDocument();
    expect(screen.queryByText(/次日收涨概率/)).not.toBeInTheDocument();
    expect(screen.queryByText(/截面强弱/)).not.toBeInTheDocument();
    expect(screen.queryByText(/行业内/)).not.toBeInTheDocument();
  });
});
