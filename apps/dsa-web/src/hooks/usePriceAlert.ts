/**
 * usePriceAlert — K线价格预警 Hook
 *
 * 功能：
 * 1. 用户可设置目标价（上穿/下穿触发）
 * 2. 当实时行情满足条件时，以浏览器 Notification API 推送提醒
 * 3. 并在 UI 层返回已触发的警报列表供展示
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { areStockCodesEquivalent } from '../utils/stockCode';

export type AlertDirection = 'above' | 'below';

export interface PriceAlertConfig {
  id: string;
  stockCode: string;
  stockName?: string;
  targetPrice: number;
  direction: AlertDirection; // above = 价格上穿目标价; below = 价格下穿目标价
  note?: string;
  createdAt: number;
}

export interface TriggeredAlert extends PriceAlertConfig {
  triggeredAt: number;
  triggeredPrice: number;
}

const STORAGE_KEY = 'dsa_price_alerts';

export function loadPriceAlerts(): PriceAlertConfig[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as PriceAlertConfig[]) : [];
  } catch {
    return [];
  }
}

export function savePriceAlerts(alerts: PriceAlertConfig[]): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(alerts));
  } catch { /* ignore */ }
}

/** 新增目标价提醒（持久化），返回新提醒 */
export function addPriceAlert(config: Omit<PriceAlertConfig, 'id' | 'createdAt'>): PriceAlertConfig {
  const alert: PriceAlertConfig = {
    ...config,
    id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    createdAt: Date.now(),
  };
  savePriceAlerts([...loadPriceAlerts(), alert]);
  return alert;
}

/** 删除目标价提醒（持久化） */
export function removePriceAlert(id: string): void {
  savePriceAlerts(loadPriceAlerts().filter((a) => a.id !== id));
}

/** 查询某只股票的全部目标价提醒 */
export function getStockPriceAlerts(stockCode: string): PriceAlertConfig[] {
  // 台账里的代码可能来自不同入口（`HK00700` / `00700.HK` / `SH600519`），
  // 全等比较会让「写法不同的同一只票」查不到自己的提醒。
  return loadPriceAlerts().filter((a) => areStockCodesEquivalent(a.stockCode, stockCode));
}

/** 请求浏览器通知权限（一次性） */
async function requestNotifyPermission(): Promise<boolean> {
  if (!('Notification' in window)) return false;
  if (Notification.permission === 'granted') return true;
  if (Notification.permission === 'denied') return false;
  const perm = await Notification.requestPermission();
  return perm === 'granted';
}

function sendBrowserNotification(title: string, body: string): void {
  if (typeof window === 'undefined' || !('Notification' in window)) return;
  if (Notification.permission !== 'granted') return;
  try {
    const n = new Notification(title, { body, icon: '/vite.svg', tag: title });
    setTimeout(() => n.close(), 8000);
  } catch { /* ignore */ }
}

export function usePriceAlert(stockCode: string | null | undefined, currentPrice: number | null | undefined) {
  const [alerts, setAlerts] = useState<PriceAlertConfig[]>(() => loadPriceAlerts());
  const [triggered, setTriggered] = useState<TriggeredAlert[]>([]);
  const lastPriceRef = useRef<number | null>(null);
  const notifyPermRef = useRef(false);

  // 初始化通知权限
  useEffect(() => {
    requestNotifyPermission().then((ok) => { notifyPermRef.current = ok; });
  }, []);

  // 价格变化时检查警报
  useEffect(() => {
    if (!stockCode || currentPrice == null) return;
    const prev = lastPriceRef.current;
    lastPriceRef.current = currentPrice;
    if (prev === null) return; // 首次不触发

    const myAlerts = alerts.filter((a) => areStockCodesEquivalent(a.stockCode, stockCode));
    for (const alert of myAlerts) {
      const wasAbove = prev >= alert.targetPrice;
      const wasBelow = prev <= alert.targetPrice;
      const nowAbove = currentPrice >= alert.targetPrice;
      const nowBelow = currentPrice <= alert.targetPrice;

      let triggered = false;
      if (alert.direction === 'above' && !wasAbove && nowAbove) triggered = true;
      if (alert.direction === 'below' && !wasBelow && nowBelow) triggered = true;

      if (triggered) {
        const ta: TriggeredAlert = {
          ...alert,
          triggeredAt: Date.now(),
          triggeredPrice: currentPrice,
        };

        window.setTimeout(() => {
          setTriggered((prev) => [ta, ...prev].slice(0, 20));
          
          // 触发后自动移除该警报（单次触发）
          setAlerts((prev) => {
            const next = prev.filter((a) => a.id !== alert.id);
            savePriceAlerts(next);
            return next;
          });
        }, 0);

        const dirStr = alert.direction === 'above' ? '上穿' : '下穿';
        const title = `📢 价格预警 ${alert.stockName || alert.stockCode}`;
        const body = `当前价格 ${currentPrice.toFixed(2)} 已${dirStr}目标价 ${alert.targetPrice.toFixed(2)}${alert.note ? `\n备注：${alert.note}` : ''}`;
        sendBrowserNotification(title, body);
      }
    }
  }, [stockCode, currentPrice, alerts]);

  const addAlert = useCallback((config: Omit<PriceAlertConfig, 'id' | 'createdAt'>) => {
    const newAlert: PriceAlertConfig = {
      ...config,
      id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      createdAt: Date.now(),
    };
    setAlerts((prev) => {
      const next = [...prev, newAlert];
      savePriceAlerts(next);
      return next;
    });
    // 首次添加时请求权限
    requestNotifyPermission().then((ok) => { notifyPermRef.current = ok; });
    return newAlert.id;
  }, []);

  const removeAlert = useCallback((id: string) => {
    setAlerts((prev) => {
      const next = prev.filter((a) => a.id !== id);
      savePriceAlerts(next);
      return next;
    });
  }, []);

  const clearTriggered = useCallback(() => setTriggered([]), []);

  const stockAlerts = alerts.filter((a) => a.stockCode === (stockCode ?? ''));

  return { alerts: stockAlerts, allAlerts: alerts, triggered, addAlert, removeAlert, clearTriggered };
}
