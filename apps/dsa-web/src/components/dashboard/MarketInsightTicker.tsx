import React, { useEffect, useRef, useState } from 'react';
import { Lightbulb } from 'lucide-react';

import { Tooltip } from '../common';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { UiTextKey } from '../../i18n/uiText';

/**
 * 交易认知五条铁律（实时推理中枢 · 天气模组滚动字幕）。
 *
 * 文案只保留核心观点与记忆点，不做解释性铺陈；顺序即认知升级路径：
 * 概率思维 → 成本意识/风控 → 戒暴富 → 守规则 → 信系统。
 * 正文走 uiText 键，运营可在「设置 → 文案配置」直接改并即时生效。
 */
export const MARKET_INSIGHT_KEYS = [
  'dashboard.insight.1',
  'dashboard.insight.2',
  'dashboard.insight.3',
  'dashboard.insight.4',
  'dashboard.insight.5',
] as const satisfies readonly UiTextKey[];

/** 滚动速度约 46px/秒（中文连续阅读的舒适上限），最慢一圈 20 秒，避免极窄屏拖沓。 */
const SCROLL_SPEED_PX_PER_SEC = 46;
const MIN_LOOP_SECONDS = 20;

export const MarketInsightTicker: React.FC = () => {
  const { t } = useUiLanguage();
  const insightLines = MARKET_INSIGHT_KEYS.map((key) => t(key));
  const measureRef = useRef<HTMLDivElement | null>(null);
  const [loopSeconds, setLoopSeconds] = useState(MIN_LOOP_SECONDS);

  // 按真实内容宽度反推一圈时长：窄屏与宽屏的阅读速度保持一致，不会出现「宽屏偏快」。
  useEffect(() => {
    const group = measureRef.current;
    if (!group) return undefined;

    const measure = () => {
      const width = group.scrollWidth;
      if (width <= 0) return;
      const seconds = Math.max(MIN_LOOP_SECONDS, width / SCROLL_SPEED_PX_PER_SEC);
      setLoopSeconds((prev) => (Math.abs(prev - seconds) < 0.5 ? prev : seconds));
    };

    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(group);
    return () => observer.disconnect();
  }, []);

  const renderGroup = (key: string, clone: boolean) => (
    <div
      key={key}
      ref={clone ? undefined : measureRef}
      aria-hidden={clone ? 'true' : undefined}
      className={`flex shrink-0 items-center${clone ? ' market-insight-ticker__clone' : ''}`}
    >
      {insightLines.map((line) => (
        <React.Fragment key={line}>
          <span className="whitespace-nowrap text-labelToken font-medium text-foreground/85 sm:text-xsToken">
            {line}
          </span>
          <span className="mx-2.5 text-caption text-primary/40" aria-hidden="true">◆</span>
        </React.Fragment>
      ))}
    </div>
  );

  return (
    <div
      className="market-insight-ticker flex items-center gap-2 rounded-md border border-border/25 bg-surface/20 px-1.5 py-1"
      data-testid="market-insight-ticker"
    >
      <Tooltip
        focusable
        side="bottom"
        className="shrink-0"
        content={
          <div className="flex flex-col gap-0.5">
            {insightLines.map((line) => (
              <span key={line}>{line}</span>
            ))}
          </div>
        }
      >
        <span className="inline-flex items-center gap-1 rounded border border-primary/25 bg-primary/10 px-1.5 py-0.5 text-caption font-semibold text-primary">
          <Lightbulb className="h-2.5 w-2.5" aria-hidden="true" />
          {t('dashboard.insight.label')}
        </span>
      </Tooltip>

      {/* 悬停暂停便于读全；减少动效偏好下改为可横向拖动的静态文本（见 index.css） */}
      <div className="market-insight-ticker__viewport min-w-0 flex-1 overflow-hidden">
        <div
          className="market-insight-ticker__track flex w-max items-center"
          style={{ animationDuration: `${loopSeconds}s` }}
        >
          {renderGroup('primary', false)}
          {renderGroup('clone', true)}
        </div>
      </div>
    </div>
  );
};
