import React from 'react';
import { PortfolioSignalSummary } from '../../components/decision-signals/DecisionSignalDisplay';
import type { PortfolioPositionItem } from '../../types/portfolio';

export type FlatPosition = PortfolioPositionItem & {
  accountId: number;
  accountName: string;
};
import type { DecisionSignalItem } from '../../types/decisionSignals';
import type { WatchlistItem } from '../../types/watchlist';
import {
  formatPositionPrice,
  formatPositionMoney,
  formatSignedPct,
  hasPositionPrice,
  getPositionPriceLabel,
} from '../../utils/portfolioFormat';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

interface PortfolioPositionsTableProps {
  positionRows: FlatPosition[];
  activeQuoteStock: string | null;
  positionAnalysisLoadingKey: string | null;
  signalByPositionKey: Map<string, DecisionSignalItem>;
  handleRowClick: (row: FlatPosition) => void;
  handleToggleWatch: (symbol: string, market: string) => Promise<void>;
  handleAnalyzePosition: (row: FlatPosition) => Promise<void>;
  watchlistMap: Map<string, WatchlistItem>;
  advisorySymbol: string | null;
  setAdvisorySymbol: (val: string | null) => void;
  advisoryAccountId: number | undefined;
  setAdvisoryAccountId: (val: number | undefined) => void;
  text: any;
  t: any;
}

export const PortfolioPositionsTable: React.FC<PortfolioPositionsTableProps> = ({
  positionRows,
  activeQuoteStock,
  positionAnalysisLoadingKey,
  signalByPositionKey,
  handleRowClick,
  handleToggleWatch,
  handleAnalyzePosition,
  watchlistMap,
  advisorySymbol,
  setAdvisorySymbol,
  setAdvisoryAccountId,
  text,
  t,
}) => {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-[860px] w-full text-sm">
        <thead className="text-xs text-secondary-text border-b border-border/70">
          <tr>
            <th className="text-left py-2 pr-2">{text.account}</th>
            <th className="text-left py-2 pr-2">{text.code}</th>
            <th className="text-right py-2 pr-2">{text.quantity}</th>
            <th className="text-right py-2 pr-2">{text.avgCost}</th>
            <th className="text-right py-2 pr-2">{text.lastPrice}</th>
            <th className="text-right py-2 pr-2">{text.marketValue}</th>
            <th className="text-right py-2 pr-3">{text.unrealizedPnl}</th>
            <th className="text-right py-2 pr-3">{text.returnPct}</th>
            <th className="min-w-[9rem] text-right py-2 pr-3">{t('decisionSignals.portfolioColumn')}</th>
            <th className="w-24 text-center py-2 pr-2">{uiText('auto.components.1895')}</th>
            <th className="w-20 text-right py-2">{text.action}</th>
          </tr>
        </thead>
        <tbody>
          {positionRows.map((row, rowIndex) => {
            const rowKey = `${row.accountId}-${row.symbol}-${row.market}`;
            const analyzing = positionAnalysisLoadingKey === rowKey;
            const signal = signalByPositionKey.get(rowKey);
            return (
            <tr 
              key={`${rowKey}-${rowIndex}`}
              className={`border-b border-border/50 hover:bg-hover cursor-pointer transition-colors ${activeQuoteStock === row.symbol ? 'bg-primary/10' : ''}`}
              onClick={() => void handleRowClick(row)}
            >
              <td className="py-2 pr-2 text-secondary-text">{row.accountName}</td>
              <td className="py-2 pr-2 font-mono text-foreground">{row.symbol}</td>
              <td className="py-2 pr-2 text-right">{row.quantity.toFixed(2)}</td>
              <td className="py-2 pr-2 text-right">{row.avgCost.toFixed(4)}</td>
              <td className="py-2 pr-2 text-right">
                <div>{formatPositionPrice(row)}</div>
                <div className={`text-labelToken ${hasPositionPrice(row) ? 'text-secondary-text' : 'text-warning'}`}>
                  {getPositionPriceLabel(row)}
                </div>
              </td>
              <td className="py-2 pr-2 text-right">{formatPositionMoney(row.marketValueBase, row)}</td>
              <td
                className={`py-2 pr-3 text-right ${
                  hasPositionPrice(row)
                    ? row.unrealizedPnlBase >= 0
                      ? 'text-success'
                      : 'text-danger'
                    : 'text-secondary-text'
                }`}
              >
                {formatPositionMoney(row.unrealizedPnlBase, row)}
              </td>
              <td
                className={`py-2 pr-3 text-right ${
                  hasPositionPrice(row) && row.unrealizedPnlPct !== null && row.unrealizedPnlPct !== undefined
                    ? row.unrealizedPnlPct >= 0
                      ? 'text-success'
                      : 'text-danger'
                    : 'text-secondary-text'
                }`}
              >
                {hasPositionPrice(row) && row.unrealizedPnlPct !== null && row.unrealizedPnlPct !== undefined
                  ? formatSignedPct(row.unrealizedPnlPct)
                  : '-'}
              </td>
              <td className="py-2 pr-3 text-right text-labelToken">
                {signal ? (
                  <PortfolioSignalSummary item={signal} loading={false} />
                ) : (
                  <span className="text-secondary-text">-</span>
                )}
              </td>
              <td className="py-2 pr-2 text-center text-xs">
                {(() => {
                  const watchItem = watchlistMap.get(row.symbol);
                  const wLevel = watchItem?.level ?? null;
                  if (wLevel === 'special') {
                    return (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleToggleWatch(row.symbol, row.market);
                        }}
                        className="watch-btn watch-btn--special"
                        title={uiText('auto.components.1896')}
                      >
                        {uiText('auto.components.1897')}
                      </button>
                    );
                  }
                  if (wLevel === 'watch') {
                    return (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleToggleWatch(row.symbol, row.market);
                        }}
                        className="watch-btn watch-btn--watch"
                        title={uiText('auto.components.1898')}
                      >
                        {uiText('auto.components.1899')}
                      </button>
                    );
                  }
                  return (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleToggleWatch(row.symbol, row.market);
                      }}
                      className="watch-btn watch-btn--none"
                      title={uiText('auto.components.1900')}
                    >
                      {uiText('auto.components.1901')}
                    </button>
                  );
                })()}
              </td>
              <td className="py-2 text-right">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    void handleAnalyzePosition(row);
                  }}
                  disabled={analyzing}
                  className="btn-secondary px-2 py-1 text-xs disabled:cursor-wait disabled:opacity-60"
                >
                  {analyzing ? text.submitting : text.analyze}
                </button>
                <button
                  type="button"
                  id={`advisory-btn-${row.symbol}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (advisorySymbol === row.symbol) {
                      setAdvisorySymbol(null);
                    } else {
                      setAdvisorySymbol(row.symbol);
                      setAdvisoryAccountId(row.accountId);
                    }
                  }}
                  style={{
                    marginLeft: 4,
                    padding: '3px 8px',
                    fontSize: 11,
                    borderRadius: 6,
                    border: advisorySymbol === row.symbol
                      ? `1px solid ${palette('orange-11')}`
                      : '1px solid rgba(249,115,22,0.4)',
                    background: advisorySymbol === row.symbol
                      ? 'rgba(249,115,22,0.2)'
                      : 'rgba(249,115,22,0.06)',
                    color: palette('orange-13'),
                    cursor: 'pointer',
                    fontWeight: 600,
                  }}
                  title={uiText('auto.components.1902')}
                >
                  {advisorySymbol === row.symbol ? uiText('auto.components.1903') : uiText('auto.components.1904')}
                </button>
              </td>
            </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};
