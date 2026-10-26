import type React from 'react';
import { useState } from 'react';
import type { ParsedApiError } from '../../api/error';
import { Badge, ConfirmDialog, Drawer, InlineAlert } from '../common';
import type { NewStockItem, NewStockReviewDecision } from '../../types/newStocks';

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
            <span>上市日 {item.listingDate ?? '--'}</span>
            <span>首个交易日 {item.firstTradingDate ?? '--'}</span>
            <span>已交易 {item.tradingDaysElapsed} 个交易日</span>
            <span>板块：{item.boardLabel}</span>
            <span>日常涨跌幅 ±{item.afterLimitPct}%</span>
            {item.state === 'in_window' && item.noLimitTradingDays > 1 ? (
              <span>无涨跌幅期剩余 {item.remainingWindowDays} 个交易日</span>
            ) : null}
            <Badge variant={item.state === 'in_window' ? 'info' : 'default'}>{item.stateLabel}</Badge>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-text">
            <span>复核状态：{REVIEW_STATUS_LABEL[item.reviewStatus]}</span>
            <span>最近计算：{item.lastComputedAt}</span>
            {item.reviewedAt ? <span>复核时间：{item.reviewedAt}</span> : null}
          </div>
          {item.reviewNote ? (
            <div className="mt-2 text-muted-text">上次备注：{item.reviewNote}</div>
          ) : null}
        </div>

        {/* 冲突说明 */}
        {item.conflict ? (
          <InlineAlert
            variant="danger"
            title="多源数据冲突"
            message={item.conflictDetail ?? '各数据源返回的上市日不一致，请人工确认。'}
          />
        ) : null}

        {/* 各数据源取值明细 */}
        <div>
          <h3 className="mb-2 text-sm font-semibold text-foreground">数据源取值</h3>
          <div className="overflow-x-auto rounded-xl border border-border/50">
            <table className="w-full min-w-[360px] text-left text-xs">
              <thead className="border-b border-border/60 text-muted-text">
                <tr>
                  <th className="px-3 py-2 font-medium">数据源</th>
                  <th className="px-3 py-2 font-medium">取值</th>
                  <th className="px-3 py-2 font-medium">状态</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {item.sources.length === 0 ? (
                  <tr>
                    <td className="px-3 py-2 text-muted-text" colSpan={3}>暂无数据源明细</td>
                  </tr>
                ) : item.sources.map((source) => (
                  <tr key={source.key}>
                    <td className="px-3 py-2 text-foreground">{source.label}</td>
                    <td className="px-3 py-2 font-mono text-secondary-text">{source.value ?? '--'}</td>
                    <td className="px-3 py-2">
                      <Badge variant={source.ok ? 'success' : 'danger'}>
                        {source.ok ? '有效' : '缺失'}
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
          <div className="mb-1 font-semibold text-foreground">K 线校验证据</div>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <span>首个有效 K 线：{item.evidence.firstBar ?? '--'}</span>
            <span>K 线数量：{item.evidence.barsCount ?? '--'}</span>
            <span>IPO 日期：{item.evidence.ipoDate ?? '--'}</span>
          </div>
        </div>

        {/* 复核表单 */}
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-foreground">复核处理</h3>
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
              <span>修正后的上市日</span>
              <input
                type="date"
                value={listingDate}
                onChange={(event) => setListingDate(event.target.value)}
                aria-label="修正后的上市日"
                className="h-10 min-w-0 w-full max-w-full rounded-xl border border-border/60 bg-transparent px-3 text-sm text-foreground focus:outline-none"
              />
            </label>
          ) : null}

          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            <span>复核备注</span>
            <textarea
              value={note}
              onChange={(event) => setNote(event.target.value)}
              aria-label="复核备注"
              rows={3}
              placeholder="补充说明（可选）"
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
              取消
            </button>
            <button
              type="button"
              onClick={() => setConfirmOpen(true)}
              disabled={submitDisabled}
              className="rounded-lg border border-cyan/30 bg-primary-gradient px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting ? '提交中…' : '提交复核'}
            </button>
          </div>
        </div>
      </div>

      <ConfirmDialog
        isOpen={confirmOpen}
        isDanger={decision === 'reject'}
        title="确认提交复核结果"
        message={`确定对 ${item.name}（${item.code}）执行「${DECISION_LABEL[decision]}」吗？`}
        confirmText="提交"
        cancelText="取消"
        onConfirm={handleConfirm}
        onCancel={() => setConfirmOpen(false)}
      />
    </Drawer>
  );
};
