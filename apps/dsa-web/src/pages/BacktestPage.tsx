import React from 'react';
import { QuantBacktestPanel } from '../components/backtest/QuantBacktestPanel';

const BacktestPage: React.FC = () => {
  return (
    <div className="w-full h-full min-h-screen bg-background">
      <div className="px-4 py-4 sm:px-6 lg:px-8 max-w-[1600px] mx-auto">
        <header className="mb-6">
          <h1 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            分布式量化回测
          </h1>
          <p className="mt-2 text-sm text-muted-text max-w-2xl">
            基于 Celery 异步队列与 VectorBT 向量化引擎。您可以自由配置策略因子参数，所有繁重的全量数据回测推演将在后台节点集群中毫秒级完成，并为您渲染资金曲线。
          </p>
        </header>

        <main className="w-full">
          <QuantBacktestPanel />
        </main>
      </div>
    </div>
  );
};

export default BacktestPage;
