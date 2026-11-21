import React, { useEffect } from 'react';
import { crawlerApi, type CrawlerOhlcPayload } from '../../api/crawler';
import { toCamelCase } from '../../api/utils';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { wsClient } from '../../utils/wsClient';

/**
 * Bridges the console's currently focused stock to the Crawl4AI WebSocket channel.
 * It lives at app level so the OHLC card itself stays free of connection lifecycle.
 */
export const CrawlerSpiderController: React.FC = () => {
  const activeStock = useCrawlerStore((state) => state.activeStock);
  const setEnabled = useCrawlerStore((state) => state.setEnabled);
  const setData = useCrawlerStore((state) => state.setData);
  const setPhase = useCrawlerStore((state) => state.setPhase);

  useEffect(() => {
    return wsClient.subscribe((message) => {
      if (message?.type === 'crawler_ohlc' && message.code && message.data) {
        const payload = toCamelCase<CrawlerOhlcPayload>(message.data);
        setData(String(message.code), payload);
      } else if (message?.type === 'crawler_error' && message.code) {
        setPhase(String(message.code), 'error', String(message.error || 'Crawl4AI 抓取失败'));
      } else if (message?.type === 'crawler_subscribed' && message.code) {
        setPhase(String(message.code), 'running');
      }
    });
  }, [setData, setPhase]);

  useEffect(() => {
    setEnabled(true);
    wsClient.send({ type: 'crawler_control', enabled: true });
    const code = activeStock;
    if (!code) return;

    setPhase(code, 'queued');
    wsClient.send({ type: 'subscribe_crawler', code });
    let alive = true;
    crawlerApi.getLatest(code)
      .then((payload) => {
        if (alive && payload) setData(code, payload);
      })
      .catch(() => {
        // WebSocket push remains the primary path; cache lookup failure is non-fatal.
      });

    return () => {
      alive = false;
      wsClient.send({ type: 'unsubscribe_crawler', code });
    };
  }, [activeStock, setData, setEnabled, setPhase]);

  return null;
};

