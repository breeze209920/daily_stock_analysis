/** 仅用于本地验收动态流图的独立入口（vite dev 打开 /flow-preview.html）。 */
import React from 'react';
import { createRoot } from 'react-dom/client';
import './index.css';
import { IndustryCapitalFlowGraph } from './components/dashboard/IndustryCapitalFlowGraph';
import type { IndustryFlowData, IndustryFlowPeriod, IndustryFlowNode } from './api/industryFlow';

const NAMES = [
  '电子', '电力设备', '医药生物', '机械设备', '有色金属', '计算机', '通信', '汽车',
  '食品饮料', '基础化工', '国防军工', '传媒', '公用事业', '房地产', '银行', '非银金融',
  '建筑装饰', '建筑材料', '交通运输', '商贸零售', '社会服务', '纺织服饰', '轻工制造',
  '农林牧渔', '煤炭', '石油石化', '环保', '钢铁', '家用电器', '综合', '美容护理',
];

function buildData(period: IndustryFlowPeriod): IndustryFlowData {
  const industries: IndustryFlowNode[] = NAMES.map((name, i) => {
    const changePct = Math.round((Math.sin(i * 1.7) * 4.2 + (period === '1d' ? 0.3 : -1.6)) * 100) / 100;
    const amountYi = Math.round((140 + 3400 / (1 + i * 0.13)) * 10) / 10;
    const netFlowYi = Math.round(amountYi * changePct * 10) / 100;
    const up = 20 + ((i * 7) % 60);
    const down = 10 + ((i * 11) % 45);
    return {
      code: `8010${String(i).padStart(2, '0')}.SI`,
      name, changePct, amountYi,
      memberCount: up + down, memberTotal: up + down + 2,
      upCount: up, downCount: down, flatCount: 2,
      leader: null, laggard: null,
      netFlowYi,
      flowStrength: Math.min(1, Math.abs(netFlowYi) / 40),
      netFlowRatio: changePct / 100,
      breadth: up / (up + down),
    };
  });
  const peak = Math.max(...industries.map((n) => Math.abs(n.netFlowYi)));
  industries.forEach((n) => { n.flowStrength = Math.abs(n.netFlowYi) / peak; });

  const sinks = industries.filter((n) => n.netFlowYi > 0);
  const sources = industries.filter((n) => n.netFlowYi < 0);
  const totalIn = sinks.reduce((s, n) => s + n.netFlowYi, 0) || 1;
  const flows = [];
  for (const s of sources) {
    for (const t of sinks) {
      flows.push({
        source: s.code,
        target: t.code,
        amountYi: Math.round((-s.netFlowYi) * (t.netFlowYi / totalIn) * 100) / 100,
        strength: 0,
      });
    }
  }
  flows.sort((a, b) => b.amountYi - a.amountYi);
  const top = flows.slice(0, 48);
  const max = top[0]?.amountYi || 1;
  top.forEach((f) => { f.strength = f.amountYi / max; });

  return {
    tradeDate: '2026-10-17',
    generatedAt: new Date().toISOString(),
    period,
    periodDays: period === '1d' ? 1 : period === '5d' ? 5 : 20,
    minMembers: 3,
    levelScheme: '申万',
    source: 'preview',
    method: 'amount_x_change_pct',
    methodNote: '资金动能 = 成交额 × 涨跌幅（推导值，非逐笔主力资金）',
    market: {
      netFlowYi: industries.reduce((s, n) => s + n.netFlowYi, 0),
      inflowYi: totalIn,
      outflowYi: sources.reduce((s, n) => s - n.netFlowYi, 0),
      totalAmountYi: industries.reduce((s, n) => s + n.amountYi, 0),
      avgChangePct: 0.4,
    },
    industries,
    flows: top,
    flowCoverage: 0.86,
    shownInflowYi: totalIn * 0.86,
    stats: {
      industryCount: 31, subIndustryCount: 124,
      upIndustries: sinks.length, downIndustries: sources.length, flatIndustries: 0,
      avgChangePct: 0.4, medianChangePct: 0.2,
    },
    universeSize: 5372,
    matchedCount: 5200,
    unmatchedCount: 12,
    totalAmountYi: industries.reduce((s, n) => s + n.amountYi, 0),
  };
}

const App: React.FC = () => {
  const [period, setPeriod] = React.useState<IndustryFlowPeriod>('1d');
  const data = React.useMemo(() => buildData(period), [period]);
  return <IndustryCapitalFlowGraph data={data} period={period} onPeriodChange={setPeriod} onOpenMarket={() => {}} />;
};

createRoot(document.getElementById('root')!).render(<App />);
