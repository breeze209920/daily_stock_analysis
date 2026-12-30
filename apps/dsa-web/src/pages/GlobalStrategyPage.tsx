/**
 * 全局最优策略页面
 *
 * 承载 P0–P4 量化内核的预览控制台。路由：/global-strategy。
 * 页面本身不做业务判断，所有口径与安全边界在 GlobalStrategyPanel 与后端 config 端点。
 */
import React from 'react';

import { GlobalStrategyPanel } from '../components/dashboard/GlobalStrategyPanel';

export const GlobalStrategyPage: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => (
  embedded ? (
    <div className="w-full">
      <GlobalStrategyPanel />
    </div>
  ) : (
    <div className="mx-auto w-full max-w-[1400px] space-y-4 px-4 py-6">
      <GlobalStrategyPanel />
    </div>
  )
);

export default GlobalStrategyPage;
