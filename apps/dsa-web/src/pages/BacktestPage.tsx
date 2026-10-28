import React from 'react';
import { QuantBacktestPanel } from '../components/backtest/QuantBacktestPanel';
import { AppPage, PageHeader } from '../components/common';

const BacktestPage: React.FC = () => {
  return (
    <AppPage className="space-y-3">
      <PageHeader
        eyebrow="研究"
        title="分布式量化回测"
        description="策略参数、异步回测任务与资金曲线集中在同一工作区；重计算在后台节点执行，页面只负责配置与结果呈现。"
      />
      <QuantBacktestPanel />
    </AppPage>
  );
};

export default BacktestPage;
