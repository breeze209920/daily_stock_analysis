import React from 'react';
import { QuantBacktestPanel } from '../components/backtest/QuantBacktestPanel';
import { AppPage, PageHeader } from '../components/common';
import { uiText } from '../i18n/translate';

const BacktestPage: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  return (
    <AppPage className="space-y-3" embedded={embedded}>
      <PageHeader
        compact={embedded}
        title={uiText('auto.pages.149')}
        description={uiText('auto.pages.150')}
      />
      <QuantBacktestPanel />
    </AppPage>
  );
};

export default BacktestPage;
