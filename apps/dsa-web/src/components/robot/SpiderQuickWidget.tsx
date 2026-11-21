import React, { useCallback, useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Bug } from 'lucide-react';
import clsx from 'clsx';

import { CrawlerSpiderPanel } from '../common/CrawlerSpiderPanel';
import { SpiderCrawlSummary } from './SpiderCrawlSummary';
import { Tooltip } from '../common';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { useRobotStore } from '../../stores/robotStore';
import { subscribeFloatingWidget } from '../../utils/floatingWidgetBus';
import { wsClient } from '../../utils/wsClient';
import './SpiderQuickWidget.css';
import { uiText } from '../../i18n/translate';

export const SpiderQuickWidget: React.FC = () => {
  const enabled = useCrawlerStore((state) => state.enabled);
  const activeStock = useCrawlerStore((state) => state.activeStock);
  // 助手浮窗展开时让位：否则会被 z-[100] 的助手卡片盖住，点击直接落空
  const robotExpanded = useRobotStore((state) => state.widgetExpanded);
  const phase = useCrawlerStore((state) =>
    activeStock ? state.stateByCode[activeStock]?.phase ?? 'idle' : 'idle'
  );
  const [fullscreen, setFullscreen] = useState(false);
  const [opened, setOpened] = useState(false);
  const [resultOpen, setResultOpen] = useState(false);
  const running = phase === 'queued' || phase === 'running';

  const handleOpen = useCallback(() => {
    useCrawlerStore.getState().setEnabled(true);
    wsClient.send({ type: 'crawler_control', enabled: true });
    if (activeStock) {
      wsClient.send({ type: 'subscribe_crawler', code: activeStock });
    }
    setOpened(true);
    setResultOpen(false);
    setFullscreen(true);
  }, [activeStock]);

  // 移动端入口收进页眉「更多」菜单，这里只响应展开请求
  useEffect(() => subscribeFloatingWidget('spider', handleOpen), [handleOpen]);

  const handleFullscreenChange = useCallback((open: boolean) => {
    if (!open) {
      setFullscreen(false);
      if (activeStock) setResultOpen(true);
    }
  }, [activeStock]);

  if (!enabled) return null;

  return (
    <>
      <motion.div
        data-testid="spider-quick-widget"
        drag
        dragMomentum={false}
        dragConstraints={{ left: 0, right: window.innerWidth - 80, top: 0, bottom: window.innerHeight - 50 }}
        initial={{ opacity: 0, scale: 0.82, y: 8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ type: 'spring', stiffness: 320, damping: 24 }}
        className={clsx(
          'spider-quick-widget fixed right-6 z-[92] max-lg:hidden cursor-grab active:cursor-grabbing',
          robotExpanded && 'is-shifted',
        )}
      >
        <Tooltip content={uiText('auto.components.189')} side="top">
          <button
            type="button"
            aria-label={uiText('auto.components.2002')}
            aria-expanded={fullscreen}
            onClick={handleOpen}
            className={clsx('spider-quick-button', running && 'is-running')}
          >
            <span className="spider-quick-web" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span className="spider-quick-icon" aria-hidden="true">
              <Bug size={18} strokeWidth={1.8} />
            </span>
            <span className={clsx('spider-quick-status', running && 'is-running')} aria-hidden="true" />
          </button>
        </Tooltip>
      </motion.div>

      {fullscreen ? (
        <CrawlerSpiderPanel
          stockCode={activeStock ?? undefined}
          forceFullscreen
          renderInline={false}
          onFullscreenChange={handleFullscreenChange}
        />
      ) : null}

      {!fullscreen && opened && resultOpen && activeStock ? (
        <div className="spider-quick-result" data-testid="spider-persistent-result">
          <SpiderCrawlSummary
            key={activeStock}
            stockCode={activeStock}
            onClose={() => setResultOpen(false)}
          />
        </div>
      ) : null}
    </>
  );
};

