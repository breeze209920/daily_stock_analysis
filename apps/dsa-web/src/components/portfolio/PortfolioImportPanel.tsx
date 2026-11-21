import React, { useState, useEffect, useCallback } from 'react';
import { Card, InlineAlert } from '../../components/common';
import { portfolioApi } from '../../api/portfolio';
import type { PortfolioImportBrokerItem, PortfolioImportParseResponse, PortfolioImportCommitResponse } from '../../types/portfolio';
import type { ParsedApiError } from '../../api/error';
import { getParsedApiError } from '../../api/error';
import { getCsvCommitVariant, getCsvParseVariant, formatBrokerLabel } from '../../utils/portfolioFormat';
import { uiText } from '../../i18n/translate';

const FALLBACK_BROKERS: PortfolioImportBrokerItem[] = [
  { broker: 'huatai', aliases: ['htsc'], displayName: '华泰' },
  { broker: 'citic', aliases: ['zhongxin'], displayName: '中信' },
  { broker: 'cmb', aliases: ['cmbchina', 'zhaoshang'], displayName: '招商' },
];

const PORTFOLIO_INPUT_CLASS = 'w-full rounded-md border border-input bg-transparent px-3 py-1.5 text-sm shadow-sm transition-colors placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring';
const PORTFOLIO_SELECT_CLASS = `${PORTFOLIO_INPUT_CLASS} appearance-none pr-10`;
const PORTFOLIO_FILE_PICKER_CLASS = 'btn-secondary flex-1 justify-center relative overflow-hidden cursor-pointer';

interface PortfolioImportPanelProps {
  writableAccountId?: number;
  onRefresh: () => Promise<void>;
  setError: (err: ParsedApiError | null) => void;
}

export const PortfolioImportPanel: React.FC<PortfolioImportPanelProps> = ({
  writableAccountId,
  onRefresh,
  setError,
}) => {
  const [brokers, setBrokers] = useState<PortfolioImportBrokerItem[]>([]);
  const [selectedBroker, setSelectedBroker] = useState('huatai');
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [csvDryRun, setCsvDryRun] = useState(true);
  const [csvParsing, setCsvParsing] = useState(false);
  const [csvCommitting, setCsvCommitting] = useState(false);
  const [csvParseResult, setCsvParseResult] = useState<PortfolioImportParseResponse | null>(null);
  const [csvCommitResult, setCsvCommitResult] = useState<PortfolioImportCommitResponse | null>(null);
  const [brokerLoadWarning, setBrokerLoadWarning] = useState<string | null>(null);

  const loadBrokers = useCallback(async () => {
    try {
      const response = await portfolioApi.listImportBrokers();
      const brokerItems = response.brokers || [];
      if (brokerItems.length === 0) {
        setBrokers(FALLBACK_BROKERS);
        setBrokerLoadWarning('券商列表接口返回为空，已回退为内置券商列表。');
        setSelectedBroker((prev) => !FALLBACK_BROKERS.some((item) => item.broker === prev) ? FALLBACK_BROKERS[0].broker : prev);
        return;
      }
      setBrokers(brokerItems);
      setBrokerLoadWarning(null);
      setSelectedBroker((prev) => !brokerItems.some((item) => item.broker === prev) ? brokerItems[0].broker : prev);
    } catch {
      setBrokers(FALLBACK_BROKERS);
      setBrokerLoadWarning('券商列表接口不可用，已回退为内置券商列表。');
      setSelectedBroker((prev) => !FALLBACK_BROKERS.some((item) => item.broker === prev) ? FALLBACK_BROKERS[0].broker : prev);
    }
  }, []);

  useEffect(() => {
    void loadBrokers();
  }, [loadBrokers]);

  const handleParseCsv = async () => {
    if (!csvFile) return;
    try {
      setCsvParsing(true);
      const parsed = await portfolioApi.parseCsvImport(selectedBroker, csvFile);
      setCsvParseResult(parsed);
      setCsvCommitResult(null);
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setCsvParsing(false);
    }
  };

  const handleCommitCsv = async () => {
    if (!csvFile) return;
    if (!writableAccountId) {
      setError(getParsedApiError(new Error('请先在右上角选择具体账户，再进行录入或导入提交。')));
      return;
    }
    try {
      setCsvCommitting(true);
      const committed = await portfolioApi.commitCsvImport(writableAccountId, selectedBroker, csvFile, csvDryRun);
      setCsvCommitResult(committed);
      if (!csvDryRun) {
        await onRefresh();
      }
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setCsvCommitting(false);
    }
  };

  return (
    <Card padding="md">
      <h3 className="text-sm font-semibold text-foreground mb-3">{uiText('auto.components.1886')}</h3>
      <div className="space-y-2">
        {brokerLoadWarning ? (
          <InlineAlert
            variant="warning"
            className="rounded-lg px-2 py-1 text-xs shadow-none"
            message={brokerLoadWarning}
          />
        ) : null}
        <div className="grid grid-cols-2 gap-2">
          <select className={PORTFOLIO_SELECT_CLASS} value={selectedBroker} onChange={(e) => setSelectedBroker(e.target.value)}>
            {brokers.length > 0 ? (
              brokers.map((item: PortfolioImportBrokerItem) => <option key={item.broker} value={item.broker}>{formatBrokerLabel(item.broker, item.displayName)}</option>)
            ) : (
              <option value="huatai">{uiText('auto.components.1887')}</option>
            )}
          </select>
          <label className={PORTFOLIO_FILE_PICKER_CLASS}>
            {uiText('auto.components.1888')}
            <input type="file" accept=".csv" className="hidden"
              onChange={(e) => setCsvFile(e.target.files && e.target.files[0] ? e.target.files[0] : null)} />
          </label>
        </div>
        <div className="flex items-center gap-2 text-xs text-secondary-text">
          <input id="csv-dry-run" type="checkbox" checked={csvDryRun} onChange={(e) => setCsvDryRun(e.target.checked)} />
          <label htmlFor="csv-dry-run">{uiText('auto.components.1889')}</label>
        </div>
        <div className="flex gap-2">
          <button type="button" className="btn-secondary flex-1" disabled={!csvFile || csvParsing} onClick={() => void handleParseCsv()}>
            {csvParsing ? uiText('auto.components.1890') : uiText('auto.components.1891')}
          </button>
          <button type="button" className="btn-secondary flex-1"
            disabled={!csvFile || !writableAccountId || csvCommitting} onClick={() => void handleCommitCsv()}>
            {csvCommitting ? uiText('auto.components.1892') : uiText('auto.components.1893')}
          </button>
        </div>
        {csvParseResult ? (
          <InlineAlert
            variant={getCsvParseVariant(csvParseResult)}
            title={uiText('auto.components.1894')}
            message={`有效 ${csvParseResult.recordCount} 条，跳过 ${csvParseResult.skippedCount} 条，错误 ${csvParseResult.errorCount} 条。`}
            className="rounded-lg px-3 py-2 text-xs shadow-none"
          />
        ) : null}
        {csvCommitResult ? (
          <InlineAlert
            variant={getCsvCommitVariant(csvCommitResult, csvDryRun)}
            title={csvDryRun ? uiText('auto.components.2576') : uiText('auto.components.2577')}
            message={`${csvDryRun ? '预演检查' : '实际写入'}：写入 ${csvCommitResult.insertedCount} 条，重复 ${csvCommitResult.duplicateCount} 条，失败 ${csvCommitResult.failedCount} 条。`}
            className="rounded-lg px-3 py-2 text-xs shadow-none"
          />
        ) : null}
      </div>
    </Card>
  );
};
