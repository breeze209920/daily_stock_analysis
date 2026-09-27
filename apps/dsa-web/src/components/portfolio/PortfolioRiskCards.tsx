import React from 'react';
import { Card } from '../../components/common/Card';
import type {
  PortfolioRiskResponse,
  PortfolioSnapshotResponse,
  PortfolioCostMethod,
} from '../../types/portfolio';
import type { DecisionSignalItem } from '../../types/decisionSignals';
import { formatPct } from '../../utils/portfolioFormat';
import { getDecisionActionLabel } from '../../utils/decisionAction';

interface PortfolioRiskCardsProps {
  risk: PortfolioRiskResponse | null;
  snapshot: PortfolioSnapshotResponse | null;
  costMethod: PortfolioCostMethod;
  text: any; // PORTFOLIO_TEXT[language]
  decisionActionLabels: any;
}

export const PortfolioRiskCards: React.FC<PortfolioRiskCardsProps> = ({
  risk,
  snapshot,
  costMethod,
  text,
  decisionActionLabels,
}) => {
  const decisionSignalRiskPreviewItems = (risk?.decisionSignalRisk?.items ?? []).slice(0, 3);
  const formatDecisionSignalRiskAction = (signal: Partial<DecisionSignalItem>): string => (
    getDecisionActionLabel(
      signal.action,
      signal.actionLabel,
      null,
      text.alert,
      decisionActionLabels,
    ) ?? text.alert
  );

  return (
    <section className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
      <Card padding="md">
        <h3 className="text-sm font-semibold text-foreground mb-2">{text.drawdownMonitor}</h3>
        <div className="text-xs text-secondary-text space-y-1">
          <div>{text.maxDrawdown}: {formatPct(risk?.drawdown?.maxDrawdownPct)}</div>
          <div>{text.currentDrawdown}: {formatPct(risk?.drawdown?.currentDrawdownPct)}</div>
          <div>{text.alert}: {risk?.drawdown?.alert ? text.yes : text.no}</div>
        </div>
      </Card>
      <Card padding="md">
        <h3 className="text-sm font-semibold text-foreground mb-2">{text.stopLossWarning}</h3>
        <div className="text-xs text-secondary-text space-y-1">
          <div>{text.triggeredCount}: {risk?.stopLoss?.triggeredCount ?? 0}</div>
          <div>{text.nearCount}: {risk?.stopLoss?.nearCount ?? 0}</div>
          <div>{text.alert}: {risk?.stopLoss?.nearAlert ? text.yes : text.no}</div>
        </div>
      </Card>
      <Card padding="md">
        <h3 className="text-sm font-semibold text-foreground mb-2">{text.scope}</h3>
        <div className="text-xs text-secondary-text space-y-1">
          <div>{text.accountCount}: {snapshot?.accountCount ?? 0}</div>
          <div>{text.currency}: {snapshot?.currency || 'CNY'}</div>
          <div>{text.costMethodShort}: {(snapshot?.costMethod || costMethod).toUpperCase()}</div>
        </div>
      </Card>
      <Card padding="md">
        <h3 className="text-sm font-semibold text-foreground mb-2">{text.aiRiskSignals}</h3>
        <div className="text-xs text-secondary-text space-y-1">
          {risk?.decisionSignalRisk?.available === false ? (
            <div className="text-warning">{text.aiRiskUnavailable}</div>
          ) : (
            <>
              <div>{text.aiRiskTotal}: {risk?.decisionSignalRisk?.total ?? 0}</div>
              <div>
                {text.sellSignals}: {risk?.decisionSignalRisk?.actions?.sell ?? 0} · {text.reduceSignals}: {risk?.decisionSignalRisk?.actions?.reduce ?? 0} · {text.alertSignals}: {risk?.decisionSignalRisk?.actions?.alert ?? 0}
              </div>
              {decisionSignalRiskPreviewItems.length > 0 ? (
                <div className="space-y-1 pt-1">
                  {decisionSignalRiskPreviewItems.map((item: any) => (
                    <div key={`${item.accountId ?? 'all'}-${item.market}-${item.symbol}-${item.signal.id ?? item.signal.action}`} className="truncate text-foreground">
                      {item.symbol} · {formatDecisionSignalRiskAction(item.signal)}
                    </div>
                  ))}
                </div>
              ) : (
                <div>{text.noAiRiskSignals}</div>
              )}
            </>
          )}
        </div>
      </Card>
    </section>
  );
};
