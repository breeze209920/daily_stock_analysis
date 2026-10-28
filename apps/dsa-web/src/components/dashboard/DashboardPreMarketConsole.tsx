import React from 'react';

import { PreMarketPlaybookConsole } from '../playbook/PreMarketPlaybookConsole';
import { TurnoverMonitorTab } from '../playbook/TurnoverMonitorTab';

/**
 * 推理中枢「盘前」页签：把盘前作战指引与盯盘池换手率监控收进同一块面板，
 * 不再需要切到 /playbook 再翻到换手率页签。
 */
export const DashboardPreMarketConsole: React.FC = () => (
  <div data-testid="dashboard-premarket-console" className="space-y-2">
    <PreMarketPlaybookConsole />
    <div className="rounded-xl border border-border/45 bg-background/25 p-3">
      <TurnoverMonitorTab />
    </div>
  </div>
);
