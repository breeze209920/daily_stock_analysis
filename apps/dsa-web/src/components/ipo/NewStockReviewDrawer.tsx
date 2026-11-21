import type React from 'react';
import { useState } from 'react';
import type { ParsedApiError } from '../../api/error';
import { Badge, ConfirmDialog, Drawer, InlineAlert } from '../common';
import type { NewStockItem, NewStockReviewDecision } from '../../types/newStocks';
import { uiText } from '../../i18n/translate';

interface NewStockReviewDrawerProps {
  item: NewStockItem;
  submitting: boolean;
  error: ParsedApiError | null;
  onClose: () => void;
  onSubmit: (decision: NewStockReviewDecision, listingDate?: string, note?: string) => void;
}

const DECISION_LABEL: Record<NewStockReviewDecision, string> = {
  confirm: '通过',
  reject: '驳回',
  correct: '修正上市日',
};

const REVIEW_STATUS_LABEL: Record<NewStockItem['reviewStatus'], string> = {
  none: '未复核',
  pending: '待复核',
  confirmed: '已通过',
  rejected: '已驳回',
};

/** 复核抽屉：展示各数据源取值明细与冲突说明，提交通过 / 驳回 / 修正 */
export const NewStockReviewDrawer: React.FC<NewStockReviewDrawerProps> = ({
  item,
  submitting,
  error,
  onClose,
  onSubmit,
}) => {
  const [decision, setDecision] = useState<NewStockReviewDecision>('confirm');
  const [listingDate, setListingDate] = useState(item.listingDate ?? '');
  const [note, setNote] = useState('');
  const [confirmOpen, setConfirmOpen] = useState(false);

  const needListingDate = decision === 'correct' && !listingDate.trim();
  const submitDisabled = submitting || needListingDate;

  const handleConfirm = () => {
    setConfirmOpen(false);
    onSubmit(
      decision,
      decision === 'correct' ? listingDate.trim() : undefined,
      note.trim() ? note.trim() : undefined,
    );
  };

  return (
    <Drawer
      isOpen
      onClose={onClose}
      title={`复核 · ${item.name}（${item.code}）`}
    >
      <div className="space-y-5">
        {/* 基础信息 */}
        <div className="rounded-xl border border-border/50 bg-surface/40 p-3 text-xs text-secondary-text">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span>{uiText('auto.components.1585')} {item.listingDate ?? '--'}</span>
            <span>{uiText('auto.components.1586')} {item.firstTradingDate ?? '--'}</span>
            <span>{uiText('auto.components.1587')} {item.tradingDaysElapsed} {uiText('auto.components.1588')}</span>
            <span>{uiText('auto.components.1589')}{item.boardLabel}</span>
            <span>{uiText('auto.components.1590')}{item.afterLimitPct}%</span>
            {item.state === 'in_window' && item.noLimitTradingDays > 1 ? (
              <span>{uiText('auto.components.1591')} {item.remainingWindowDays} {uiText('auto.components.1588')}</span>
            ) : null}
            <Badge variant={item.state === 'in_window' ? 'info' : 'default'}>{item.stateLabel}</Badge>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-text">
            <span>{uiText('auto.components.1592')}{REVIEW_STATUS_LABEL[item.reviewStatus]}</span>
            <span>{uiText('auto.components.1593')}{item.lastComputedAt}</span>
            {item.reviewedAt ? <span>{uiText('auto.components.1594')}{item.reviewedAt}</span> : null}
          </div>
          {item.reviewNote ? (
            <div className="mt-2 text-muted-text">{uiText('auto.components.1595')}{item.reviewNote}</div>
          ) : null}
        </div>

        {/* 冲突说明 */}
        {item.conflict ? (
          <InlineAlert
            variant="danger"
            title={uiText('auto.components.1596')}
            message={item.conflictDetail ?? '各数据源返回的上市日不一致，请人工确认。'}
          />
        ) : null}

        {/* 各数据源取值明细 */}
        <div>
          <h3 className="mb-2 text-sm font-semibold text-foreground">{uiText('auto.components.1597')}</h3>
          <div className="overflow-x-auto rounded-xl border border-border/50">
            <table className="w-full min-w-[360px] text-left text-xs">
              <thead className="border-b border-border/60 text-muted-text">
                <tr>
                  <th className="px-3 py-2 font-medium">{uiText('auto.components.20')}</th>
                  <th className="px-3 py-2 font-medium">{uiText('auto.components.1598')}</th>
                  <th className="px-3 py-2 font-medium">{uiText('auto.components.15')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {item.sources.length === 0 ? (
                  <tr>
                    <td className="px-3 py-2 text-muted-text" colSpan={3}>{uiText('auto.components.1599')}</td>
                  </tr>
                ) : item.sources.map((source) => (
                  <tr key={source.key}>
                    <td className="px-3 py-2 text-foreground">{source.label}</td>
                    <td className="px-3 py-2 font-mono text-secondary-text">{source.value ?? '--'}</td>
                    <td className="px-3 py-2">
                      <Badge variant={source.ok ? 'success' : 'danger'}>
                        {source.ok ? uiText('auto.components.1600') : uiText('auto.components.1061')}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* K 线证据 */}
        <div className="rounded-xl border border-border/50 bg-surface/40 p-3 text-xs text-secondary-text">
          <div className="mb-1 font-semibold text-foreground">{uiText('auto.components.1601')}</div>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <span>{uiText('auto.components.1602')}{item.evidence.firstBar ?? '--'}</span>
            <span>{uiText('auto.components.1603')}{item.evidence.barsCount ?? '--'}</span>
            <span>{uiText('auto.components.1604')}{item.evidence.ipoDate ?? '--'}</span>
          </div>
        </div>

        {/* 复核表单 */}
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-foreground">{uiText('auto.components.1605')}</h3>
          <div className="flex flex-wrap gap-2">
            {(Object.keys(DECISION_LABEL) as NewStockReviewDecision[]).map((key) => (
              <button
                key={key}
                type="button"
                onClick={() => setDecision(key)}
                className={`rounded-lg border px-3 py-1.5 text-xs transition-colors ${
                  decision === key
                    ? 'border-primary/50 bg-primary/10 font-medium text-primary'
                    : 'border-border/60 text-secondary-text hover:bg-hover'
                }`}
              >
                {DECISION_LABEL[key]}
              </button>
            ))}
          </div>

          {decision === 'correct' ? (
            <label className="flex min-w-0 w-full flex-col gap-1 text-xs text-secondary-text">
              <span>{uiText('auto.components.1606')}</span>
              <input
                type="date"
                value={listingDate}
                onChange={(event) => setListingDate(event.target.value)}
                aria-label={uiText('auto.components.1606')}
                className="h-10 min-w-0 w-full max-w-full rounded-xl border border-border/60 bg-transparent px-3 text-sm text-foreground focus:outline-none"
              />
            </label>
          ) : null}

          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            <span>{uiText('auto.components.1607')}</span>
            <textarea
              value={note}
              onChange={(event) => setNote(event.target.value)}
              aria-label={uiText('auto.components.1607')}
              rows={3}
              placeholder={uiText('auto.components.1608')}
              className="rounded-xl border border-border/60 bg-transparent px-3 py-2 text-sm text-foreground focus:outline-none"
            />
          </label>

          {error ? <InlineAlert variant="danger" title={error.title} message={error.message} /> : null}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-border/70 px-4 py-2 text-sm text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
            >
              {uiText('auto.components.295')}
            </button>
            <button
              type="button"
              onClick={() => setConfirmOpen(true)}
              disabled={submitDisabled}
              className="rounded-lg border border-cyan/30 bg-primary-gradient px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting ? uiText('auto.components.758') : uiText('auto.components.1609')}
            </button>
          </div>
        </div>
      </div>

      <ConfirmDialog
        isOpen={confirmOpen}
        isDanger={decision === 'reject'}
        title={uiText('auto.components.1610')}
        message={`确定对 ${item.name}（${item.code}）执行「${DECISION_LABEL[decision]}」吗？`}
        confirmText={uiText('auto.components.1611')}
        cancelText={uiText('auto.components.295')}
        onConfirm={handleConfirm}
        onCancel={() => setConfirmOpen(false)}
      />
    </Drawer>
  );
};
