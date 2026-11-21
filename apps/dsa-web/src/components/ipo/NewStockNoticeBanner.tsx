import type React from 'react';
import { InlineAlert } from '../common';
import type { NewStockNotice } from '../../types/newStocks';

interface NewStockNoticeBannerProps {
  notices: NewStockNotice[];
  /** 定位到对应列表行 */
  onLocate: (code: string) => void;
  onDismiss: () => void;
}

/** 今日新股提醒条：展示提醒数量与最近一条摘要，可定位或忽略 */
export const NewStockNoticeBanner: React.FC<NewStockNoticeBannerProps> = ({
  notices,
  onLocate,
  onDismiss,
}) => {
  if (notices.length === 0) {
    return null;
  }

  const latest = notices[notices.length - 1];
  const hasWarning = notices.some((notice) => notice.severity === 'warning');

  return (
    <InlineAlert
      variant={hasWarning ? 'warning' : 'info'}
      title={`今日新股提醒（${notices.length} 条）`}
      message={`最近：${latest.name}（${latest.code}）· ${latest.message}`}
      action={(
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="text-sm font-medium underline"
            onClick={() => onLocate(latest.code)}
          >
            查看
          </button>
          <button type="button" className="text-sm underline opacity-80" onClick={onDismiss}>
            忽略
          </button>
        </div>
      )}
    />
  );
};
