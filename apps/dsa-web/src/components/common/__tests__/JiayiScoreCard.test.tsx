import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { JiayiRoeCell, JiayiScoreCard, JiayiPredictionLine, fourPricesEqual } from '../JiayiScoreCard';
import type { JiayiPrediction, JiayiScoreItem } from '../../../api/jiayiScore';

const item: JiayiScoreItem = {
  code: '600825',
  name: '新华传媒',
  tradeDate: '2026-10-08',
  compositeScore: 71.4,
  rating: 'B',
  ratingLabel: '上涨潜力较强',
  prediction: {
    open: 6.9,
    high: 7.12,
    low: 6.66,
    close: 7.05,
    prevClose: 6.71,
    confidence: 62,
    probUp: 55,
    changePct: 4.3,
    source: 'panel',
    rawOpen: 6.82,
    rawHigh: 7.03,
    rawLow: 6.31,
    rawClose: 6.58,
    note: '开盘/收盘为幅度收缩+锚定昨收后的展示口径（模型对次日幅度无信息量），不可用于判断涨停；最高/最低为模型原始输出，可表达上行空间。',
  },
  dimensions: {
    prediction: { score: 72.3, label: '预测面', weight: 0.35, baseWeight: 0.35, proxy: false, reasons: ['预测上行空间 +6.11%', '预测回撤 0.75%'] },
    technical: { score: 61.2, label: '技术面', weight: 0.25, baseWeight: 0.25, proxy: false, reasons: ['多头排列'] },
    capital: { score: 55, label: '资金面', weight: 0.2, baseWeight: 0.2, proxy: false, reasons: ['成交额 8.2 亿'] },
    fundamental: { score: null, label: '基本面', weight: 0, baseWeight: 0.2, proxy: false, reasons: ['基本面数据缺失'] },
  },
  weightsUsed: { prediction: 0.35, technical: 0.25, capital: 0.2 },
  missingDimensions: ['fundamental'],
  missingLabels: ['基本面'],
  reasons: ['预测面：预测上行空间 +6.11%'],
  fundamentals: null,
};

describe('JiayiScoreCard', () => {
  it('展示综合分 / 评级 / 预测四价口径 / 四维与缺失标注', () => {
    render(<JiayiScoreCard item={item} generatedAt="2026-10-09T19:31:02" />);

    expect(screen.getByTestId('jiayi-score-card')).toBeInTheDocument();
    expect(screen.getByText('71.4')).toBeInTheDocument();
    expect(screen.getByText('B · 上涨潜力较强')).toBeInTheDocument();

    // 预测四价（2 位小数）+ 口径标注
    expect(screen.getByText('6.90')).toBeInTheDocument();
    expect(screen.getByText('7.12')).toBeInTheDocument();
    expect(screen.getByText('6.66')).toBeInTheDocument();
    expect(screen.getByText('7.05')).toBeInTheDocument();
    expect(screen.getByText('Kronos 面板')).toBeInTheDocument();

    // 预测口径提示（note）+ 原始收盘「展示 / 原始」对照
    expect(screen.getByText('口径')).toBeInTheDocument();
    expect(screen.getByText(/不可用于判断涨停/)).toBeInTheDocument();
    expect(screen.getByText(/收盘「展示 \/ 原始」对照/)).toBeInTheDocument();
    expect(screen.getByText(/6\.58/)).toBeInTheDocument();

    // 四维：名称 + 分值 + 权重
    expect(screen.getByText('预测面')).toBeInTheDocument();
    expect(screen.getByText('72.3')).toBeInTheDocument();
    expect(screen.getByText('技术面')).toBeInTheDocument();
    expect(screen.getByText('资金面')).toBeInTheDocument();
    expect(screen.getAllByText('基本面').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('权重 35%').length).toBe(1);

    // 缺失维度收敛为一处汇总提示：维度卡内不再重复「数据缺失，权重已重分配」
    expect(screen.getByText(/缺失维度：基本面（数据缺失，权重已在其余维度重分配）/)).toBeInTheDocument();
    expect(screen.queryByText('数据缺失，权重已重分配')).not.toBeInTheDocument();

    // 数据时间（新鲜度）
    expect(screen.getByText('数据时间')).toBeInTheDocument();
  });

  it('把概览、实时预测和辅助研判收进同一张综合评分卡', () => {
    render(
      <JiayiScoreCard
        item={item}
        overviewSlot={<span>市场情绪 22</span>}
        predictionSlot={<span>实时预测动态</span>}
        auxiliarySlot={<span>策略点位与量化信号</span>}
      />,
    );

    const card = screen.getByTestId('jiayi-score-card');
    expect(within(card).getByTestId('jiayi-score-overview')).toHaveTextContent('市场情绪 22');
    expect(within(card).getByTestId('jiayi-score-prediction')).toHaveTextContent('实时预测动态');
    expect(within(card).getByTestId('jiayi-score-auxiliary')).toHaveTextContent('策略点位与量化信号');
  });

  it('未入选评分池（无综合分）时不渲染四维空壳，收敛为一行说明', () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          compositeScore: null,
          rating: null,
          ratingLabel: '',
          dimensions: {},
          weightsUsed: {},
          missingDimensions: ['prediction', 'technical', 'capital', 'fundamental'],
          missingLabels: ['预测面', '技术面', '资金面', '基本面'],
        }}
      />,
    );

    // 四个维度权重与分值全空，不再渲染「权重 0%」的空壳网格
    expect(screen.queryByText('权重 0%')).not.toBeInTheDocument();
    expect(screen.queryByText('预测面')).not.toBeInTheDocument();
    // 收敛为紧凑状态条；四价仍照常渲染
    expect(screen.getByText('未评分')).toBeInTheDocument();
    expect(screen.getByText('未入选评分池，仅保留全量四价参考')).toBeInTheDocument();
    expect(screen.getByText('6.90')).toBeInTheDocument();
    expect(screen.queryByText('/ 100 综合分')).not.toBeInTheDocument();
  });

  it('全量四价补评条目展示实际综合分、评级与可追溯补评徽标', () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          compositeScore: 63.8,
          rating: 'B',
          ratingLabel: '上涨潜力较强',
          scoreMode: 'full_four_price_supplement',
          scoreBasis: {
            priceSource: 'engine',
            quantSnapshotCovered: true,
            quantSnapshotDate: '2026-10-20',
            kronosCalled: false,
            dimensionsAvailable: ['prediction', 'technical', 'capital', 'fundamental'],
          },
          prediction: {
            ...item.prediction!,
            source: 'engine',
            note: '全量个股四价：确定性引擎；综合分按该四价与量化快照补评（不调用 Kronos）',
          },
          missingDimensions: [],
          missingLabels: [],
        }}
      />,
    );

    expect(screen.getByText('63.8')).toBeInTheDocument();
    expect(screen.getByText('B · 上涨潜力较强')).toBeInTheDocument();
    expect(screen.getByTestId('jiayi-score-supplement')).toHaveTextContent('四价补评');
    expect(screen.getByText(/综合分按该四价与量化快照补评/)).toBeInTheDocument();
    expect(screen.queryByText('未入选评分池 · 仅有全量四价')).not.toBeInTheDocument();
  });

  it('代理口径维度显式标注', () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          missingDimensions: [],
          dimensions: {
            ...item.dimensions,
            fundamental: { score: 50, label: '基本面', weight: 0.11, baseWeight: 0.2, proxy: true, reasons: ['代理口径：仅流通市值'] },
          },
        }}
      />,
    );

    expect(screen.getByText('代理口径')).toBeInTheDocument();
  });

  it('悬停维度分值展示依据（使用项目 Tooltip，而非原生 title）', async () => {
    render(<JiayiScoreCard item={item} />);

    fireEvent.mouseEnter(screen.getByText('72.3'));
    await waitFor(() =>
      expect(screen.getByRole('tooltip')).toHaveTextContent(/预测上行空间 \+6\.11%/),
    );
  });

  it('详情形态展示结构化基本面（ROE + 报告期 + 来源）', () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          fundamentals: {
            roe: 13.44,
            roeReportDate: '2025-12-31',
            pe: 6.5,
            pb: 0.9,
            dividendYield: 5.2,
            marketCapYi: 9000.1,
            source: 'tencent_quote+eastmoney_roe',
          },
        }}
      />,
    );

    expect(screen.getByText('基本面（真实口径）')).toBeInTheDocument();
    expect(screen.getByText('13.44%')).toBeInTheDocument();
    expect(screen.getByText('(2025 年报)')).toBeInTheDocument();
    expect(screen.getByText('6.50')).toBeInTheDocument();
    expect(screen.getByText('0.90')).toBeInTheDocument();
    expect(screen.getByText('5.20%')).toBeInTheDocument();
    expect(screen.getByText('9000.10')).toBeInTheDocument();
    // 来源展示为可读中文（技术标识 → 中文名）
    expect(screen.getByText('数据来源：腾讯行情 + 东财年报')).toBeInTheDocument();
  });

  it('详情形态 ROE 悬停展示具体数值 + 报告期 + 数据来源（与列表页同源）', async () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          fundamentals: {
            roe: 13.44,
            roeReportDate: '2025-12-31',
            pe: 6.5,
            source: 'tencent_quote+eastmoney_roe',
          },
        }}
      />,
    );

    fireEvent.mouseEnter(screen.getByText('13.44%'));
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/ROE 13\.44%（2025 年报，加权）/);
    expect(tip).toHaveTextContent('报告期 2025-12-31');
    expect(tip).toHaveTextContent('数据来源：腾讯行情 + 东财年报');
  });

  it('详情形态 PE 悬停展示口径与数据来源（细分到行情源，不含财报源）', async () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          fundamentals: {
            pe: 6.5,
            source: 'tencent_quote+eastmoney_roe',
            quoteDate: '20251009',
          },
        }}
      />,
    );

    fireEvent.mouseEnter(screen.getByText('6.50'));
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/动态市盈率（PE）：6\.50/);
    expect(tip).toHaveTextContent('口径：腾讯行情「动态市盈率」字段');
    expect(tip).toHaveTextContent('行情日期 20251009');
    expect(tip).toHaveTextContent('数据来源：腾讯行情');
    // PE 来自行情源，提示里不应出现财报源
    expect(tip).not.toHaveTextContent('东财年报');
  });

  it('详情形态 PB 悬停展示口径与数据来源', async () => {
    render(
      <JiayiScoreCard item={{ ...item, fundamentals: { pb: 0.9, source: 'tencent_quote+eastmoney_roe' } }} />,
    );

    fireEvent.mouseEnter(screen.getByText('0.90'));
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/市净率（PB）：0\.90/);
    expect(tip).toHaveTextContent('数据来源：腾讯行情');
  });

  it('详情形态 股息率 悬停展示口径与数据来源（含未交叉验证的如实标注）', async () => {
    render(
      <JiayiScoreCard item={{ ...item, fundamentals: { dividendYield: 5.2, source: 'tencent_quote' } }} />,
    );

    fireEvent.mouseEnter(screen.getByText('5.20%'));
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/股息率：5\.20%/);
    expect(tip).toHaveTextContent(/未经独立源交叉验证|未获独立源交叉验证/);
    expect(tip).toHaveTextContent('数据来源：腾讯行情');
  });

  it('JiayiRoeCell（列表页独立列）悬停展示具体数值与数据来源，缺失态也有说明', async () => {
    const { unmount } = render(
      <JiayiRoeCell
        fundamentals={{ roe: 2.94, roeReportDate: '2025-12-31', source: 'tencent_quote+eastmoney_roe' }}
      />,
    );
    // 列内只显示数值本身，明细走悬停提示
    const value = screen.getByText('2.94%');
    fireEvent.mouseEnter(value);
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/ROE 2\.94%（2025 年报，加权）/);
    expect(tip).toHaveTextContent('报告期 2025-12-31');
    expect(tip).toHaveTextContent('数据来源：腾讯行情 + 东财年报');
    unmount();

    // 缺失态：-- 同样有悬停说明
    render(<JiayiRoeCell fundamentals={null} />);
    const placeholder = screen.getByText('--');
    fireEvent.mouseEnter(placeholder);
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/暂无 ROE 数据/);
  });

  it('item 为空时渲染「暂无综合评分」空态', () => {
    render(<JiayiScoreCard item={null} />);
    expect(screen.getByText('暂无综合评分')).toBeInTheDocument();
  });

  it('compact 形态仅渲染综合分 + 评级，供表格单元格复用', () => {
    render(<JiayiScoreCard item={item} compact />);
    expect(screen.getByText('71.4')).toBeInTheDocument();
    expect(screen.getByText('B')).toBeInTheDocument();
    // compact 不渲染四维明细
    expect(screen.queryByText('预测面')).not.toBeInTheDocument();
  });

  it('compact 形态提供「口径」Tooltip 角标，悬停可见口径说明', async () => {
    render(<JiayiScoreCard item={item} compact />);
    const badge = screen.getByText('口径');
    fireEvent.mouseEnter(badge);
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/不可用于判断涨停/);
  });

  it('showUpside 时展示「上行空间 = 预测最高 / 昨收 − 1」并标注预测最高（融合口径）', () => {
    render(<JiayiPredictionLine prediction={item.prediction} showUpside />);
    expect(screen.getByText(/上行空间 \+6\.11%/)).toBeInTheDocument();
    expect(screen.getByText('预测最高')).toBeInTheDocument();
    expect(screen.getByText('7.12')).toBeInTheDocument();
  });

  it('预测四价缺失时给出显式提示', () => {
    render(<JiayiPredictionLine prediction={null} />);
    expect(screen.getByText('预测四价缺失')).toBeInTheDocument();
  });
});

/**
 * 详情页「甲乙综合评分」卡并排对照「Kronos 模型」四价的渲染契约。
 *
 * 未入选评分池的个股只拿到「全量四价」兜底档（本地确定性引擎），此时卡片默认只有
 * 引擎那一行 —— 收盘后要与 Kronos 口径、与实际三方核对，就必须把 Kronos 四价也摆出来。
 */
describe('JiayiScoreCard Kronos 四价对照行', () => {
  const kronosPrediction: JiayiPrediction = {
    open: 6.95,
    high: 7.2,
    low: 6.6,
    close: 7.1,
    prevClose: 6.71,
    confidence: 60,
    probUp: 52,
    changePct: 5.81,
    source: 'panel',
    rawOpen: null,
    rawHigh: null,
    rawLow: null,
    rawClose: null,
    note: '',
  };

  it('本卡四价是本地引擎口径时，渲染「Kronos 面板基准 / 本地引擎对照」两行表', () => {
    render(
      <JiayiScoreCard
        item={{ ...item, prediction: { ...item.prediction!, source: 'engine' } }}
        kronosPrediction={kronosPrediction}
      />,
    );

    const compare = screen.getByTestId('jiayi-kronos-compare');
    // 块标题 + 两行口径标签：说清这是两套独立模型，而不是同一套数字的两种写法
    expect(within(compare).getByText('四价口径对照')).toBeInTheDocument();
    expect(within(compare).getByText('Kronos 面板')).toBeInTheDocument();
    expect(within(compare).getByText('本地引擎')).toBeInTheDocument();
    expect(within(compare).getByText('基准')).toBeInTheDocument();
    expect(within(compare).getByText('兜底')).toBeInTheDocument();
    // 基准优先：Kronos 面板一行排在本地引擎之前
    const text = compare.textContent ?? '';
    expect(text.indexOf('Kronos 面板')).toBeGreaterThanOrEqual(0);
    expect(text.indexOf('Kronos 面板')).toBeLessThan(text.indexOf('本地引擎'));
    // 两行四价都进表（Kronos 基准行 / 引擎对照行）
    for (const value of ['6.95', '7.20', '6.60', '7.10', '6.90', '7.12', '6.66', '7.05']) {
      expect(within(compare).getByText(value)).toBeInTheDocument();
    }
  });

  it('条目带 fusedPrediction 时，对照表追加「相互辅助结果」第三行与归因说明', () => {
    render(
      <JiayiScoreCard
        item={{
          ...item,
          prediction: { ...item.prediction!, source: 'engine' },
          fusedPrediction: {
            open: 8.957,
            high: 9.038,
            low: 8.755,
            close: 8.863,
            mode: 'aligned_weighted',
            consistency: 'aligned',
            divergencePct: 0.481,
            panelWeight: 0.6,
            pullLambda: 0.3,
            divergenceTolPct: 1.0,
            perPriceDiff: { open: 0.063, high: 0.087, low: 0.117, close: 0.043 },
            clipped: false,
            baseSource: 'panel_engine_fusion',
            panel: { open: 8.982, high: 9.073, low: 8.802, close: 8.88 },
            engine: { open: 8.919, high: 8.986, low: 8.685, close: 8.837 },
          },
        }}
        kronosPrediction={kronosPrediction}
      />,
    );

    const compare = screen.getByTestId('jiayi-kronos-compare');
    // 第三行：相互辅助结果（面板 ↔ 引擎融合）
    expect(within(compare).getByText('相互辅助结果')).toBeInTheDocument();
    expect(within(compare).getByText('融合')).toBeInTheDocument();
    for (const value of ['8.96', '9.04', '8.76', '8.86']) {
      expect(within(compare).getByText(value)).toBeInTheDocument();
    }
    // 归因说明：同向 → 按面板权重加权；且排在基准行之后
    const note = screen.getByTestId('jiayi-compare-fused-note');
    expect(note).toHaveTextContent('两档同向');
    expect(note).toHaveTextContent('60%');
    const text = compare.textContent ?? '';
    expect(text.indexOf('Kronos 面板')).toBeLessThan(text.indexOf('相互辅助结果'));
  });

  it('本卡四价已是面板口径、但条目自带融合时，仍用融合两侧渲染三行对照', () => {
    // 覆盖回归：评分池内条目 prediction.source === 'panel'，此前会走 JiayiPredictionLine 而丢掉融合行
    render(
      <JiayiScoreCard
        item={{
          ...item,
          fusedPrediction: {
            open: 24.948,
            high: 25.267,
            low: 24.112,
            close: 24.275,
            mode: 'divergent_panel_pull',
            consistency: 'divergent',
            divergencePct: -2.639,
            panelWeight: 0.6,
            pullLambda: 0.3,
            divergenceTolPct: 1.0,
            perPriceDiff: { open: 0.181, high: 0.034, low: 0.119, close: 0.662 },
            clipped: false,
            baseSource: 'panel_engine_fusion',
            panel: { open: 24.894, high: 25.257, low: 24.076, close: 24.076 },
            engine: { open: 25.075, high: 25.291, low: 24.195, close: 24.738 },
          },
        }}
      />,
    );

    const compare = screen.getByTestId('jiayi-kronos-compare');
    expect(within(compare).getByText('Kronos 面板')).toBeInTheDocument();
    expect(within(compare).getByText('本地引擎')).toBeInTheDocument();
    expect(within(compare).getByText('相互辅助结果')).toBeInTheDocument();
    // 融合两侧与融合结果的四价都进表（部分数值重复，用文本包含断言）
    const tableText = compare.textContent ?? '';
    for (const value of ['24.89', '25.26', '24.08', '25.07', '25.29', '24.20', '24.74', '24.95', '25.27', '24.11', '24.27']) {
      expect(tableText).toContain(value);
    }
    // 背离分支说明
    expect(screen.getByTestId('jiayi-compare-fused-note')).toHaveTextContent('两档背离');
    expect(screen.getByTestId('jiayi-compare-fused-note')).toHaveTextContent('30%');
  });

  it('无 fusedPrediction 时不渲染相互辅助行', () => {
    render(
      <JiayiScoreCard
        item={{ ...item, prediction: { ...item.prediction!, source: 'engine' } }}
        kronosPrediction={kronosPrediction}
      />,
    );
    expect(screen.queryByText('相互辅助结果')).not.toBeInTheDocument();
    expect(screen.queryByTestId('jiayi-compare-fused-note')).not.toBeInTheDocument();
  });

  it('悬停「两套独立模型」可看到两套口径的说明', async () => {
    render(
      <JiayiScoreCard
        item={{ ...item, prediction: { ...item.prediction!, source: 'engine' } }}
        kronosPrediction={kronosPrediction}
      />,
    );

    fireEvent.mouseEnter(screen.getByText('两套独立模型 · 口径不同，四价不必相同'));
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/Kronos 面板/);
    expect(tip).toHaveTextContent(/本地引擎/);
    expect(tip).toHaveTextContent(/全市场确定性引擎/);
  });

  it('本卡四价已是 Kronos 面板口径时不重复渲染对照行', () => {
    render(<JiayiScoreCard item={item} kronosPrediction={kronosPrediction} />);

    expect(screen.queryByTestId('jiayi-kronos-compare')).not.toBeInTheDocument();
    expect(screen.getAllByText('Kronos 面板')).toHaveLength(1);
  });

  it('公共池四价与详情页同源（两行完全相同）时退化为单行，不再显示自相矛盾的对照表', () => {
    // 后端同源快照可能不带 source，测试用 undefined 模拟；运行时仅用于比较，显式放宽类型。
    const sameFour = { ...kronosPrediction, source: undefined } as unknown as JiayiPrediction;
    render(
      <JiayiScoreCard
        item={{ ...item, prediction: { ...item.prediction!, ...sameFour } as JiayiPrediction }}
        kronosPrediction={sameFour}
      />,
    );

    // 同源：不渲染对照表，也不出现「两套独立模型」的矛盾说明；四价只出现一次
    expect(screen.queryByTestId('jiayi-kronos-compare')).not.toBeInTheDocument();
    expect(screen.queryByText('两套独立模型 · 口径不同，四价不必相同')).not.toBeInTheDocument();
    expect(screen.getAllByText('6.95')).toHaveLength(1);
  });

  it('fourPricesEqual 只在开高低收全部一致时判同源（含 0.005 容差与缺失兜底）', () => {
    expect(fourPricesEqual(
      { open: 38.61, high: 42.68, low: 36.65, close: 42.40 },
      { open: 38.61, high: 42.68, low: 36.65, close: 42.40 },
    )).toBe(true);
    expect(fourPricesEqual(
      { open: 38.61, high: 42.68, low: 36.65, close: 42.40 },
      { open: 38.61, high: 42.68, low: 36.65, close: 42.41 },
    )).toBe(false);
    expect(fourPricesEqual(null, { open: 1, high: 1, low: 1, close: 1 })).toBe(false);
  });
});
