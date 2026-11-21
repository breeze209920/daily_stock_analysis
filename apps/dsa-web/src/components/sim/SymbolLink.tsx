import type React from 'react';
import { lazy, Suspense, useCallback, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { LayoutDashboard } from 'lucide-react';
import { Tooltip } from '../common/Tooltip';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import { uiText } from '../../i18n/translate';

const StockKLineDrawer = lazy(() =>
  import('../charts/StockKLineDrawer').then((module) => ({
    default: module.StockKLineDrawer,
  })));

interface SymbolLinkProps {
  code: string;
  name?: string | null;
  /** 是否提供「进中控台」入口 */
  showConsole?: boolean;
}

/**
 * 台帐里的个股代码：点击直接看走势曲线图，旁侧可一键进中控台。
 *
 * 走势图复用全局 ``StockKLineDrawer``（多周期 K 线 + 分时），
 * 中控台跳转沿用首页既有的「导航 + 定位」链路（markConsoleNav + select/submit）。
 */
export const SymbolLink: React.FC<SymbolLinkProps> = ({ code, name, showConsole = true }) => {
  const navigate = useNavigate();
  const [chartOpen, setChartOpen] = useState(false);

  const goConsole = useCallback(() => {
    const store = useStockPoolStore.getState();
    const existing = store.stockBarItems.find(
      (item) =>
        item.stockCode
        && item.reportType !== 'market_review'
        && areStockCodesEquivalent(item.stockCode, code),
    );
    store.markConsoleNav();
    if (existing && existing.id > 0) {
      void store.selectHistoryItem(existing.id);
    } else {
      void store.submitAnalysis({
        stockCode: code,
        stockName: name || code,
        selectionSource: 'manual',
      });
    }
    navigate('/');
  }, [code, name, navigate]);

  if (!code) {
    return <span className="text-secondary-text">-</span>;
  }

  return (
    <span className="inline-flex items-center gap-1">
      <Tooltip content={uiText('auto.components.2455')}>
        <button
          type="button"
          onClick={() => setChartOpen(true)}
          className="font-medium text-primary hover:underline"
        >
          {code}
        </button>
      </Tooltip>
      {showConsole ? (
        <Tooltip content={uiText('auto.components.2456')}>
          <button
            type="button"
            onClick={goConsole}
            className="text-secondary-text hover:text-primary"
            aria-label={`${code} 进入中控台`}
          >
            <LayoutDashboard className="h-3.5 w-3.5" />
          </button>
        </Tooltip>
      ) : null}
      {chartOpen ? (
        <Suspense fallback={null}>
          <StockKLineDrawer
            isOpen
            onClose={() => setChartOpen(false)}
            stockCode={code}
            stockName={name ?? null}
          />
        </Suspense>
      ) : null}
    </span>
  );
};
