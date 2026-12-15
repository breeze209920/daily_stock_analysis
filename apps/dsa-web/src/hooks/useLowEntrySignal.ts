/**
 * useLowEntrySignal — 临时持仓「到达 L」信号状态机
 *
 * 解决单一闪烁的三个体验问题：
 *   1) 去重：同一波触及期间只闪一次，不随每次行情推送反复触发；
 *   2) 触发时间：记录当日首次触及时刻（localStorage 按交易日隔离），可展示「14:32 触及」；
 *   3) 可停止：用户点「知道了」或 15s 后自动停止闪烁，价格离开 L 区间后重置，再次进入才重新提醒。
 *
 * 合规：仅为数据信号，不构成买入指令。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  evaluateLowEntrySignal,
  type LowEntrySignal,
} from '../utils/tempHoldingEntryDecision';

const FLASH_TIMEOUT_MS = 15_000;

interface LowEntryRecord {
  firstHitAt: number | null;
}

function storageKey(code: string, tradeDate: string): string {
  return `dsa:low-entry:${tradeDate}:${code}`;
}

function loadRecord(code: string, tradeDate: string): LowEntryRecord {
  if (typeof localStorage === 'undefined') return { firstHitAt: null };
  try {
    const raw = localStorage.getItem(storageKey(code, tradeDate));
    if (!raw) return { firstHitAt: null };
    const parsed = JSON.parse(raw) as Partial<LowEntryRecord>;
    return {
      firstHitAt: typeof parsed.firstHitAt === 'number' && Number.isFinite(parsed.firstHitAt)
        ? parsed.firstHitAt : null,
    };
  } catch {
    return { firstHitAt: null };
  }
}

function saveRecord(code: string, tradeDate: string, record: LowEntryRecord): void {
  if (typeof localStorage === 'undefined') return;
  try {
    localStorage.setItem(storageKey(code, tradeDate), JSON.stringify(record));
  } catch { /* 隐私模式 / 配额不足：静默降级，不影响信号展示 */ }
}

export interface UseLowEntrySignalResult {
  signal: LowEntrySignal | null;
  /** 是否处于闪烁期（触及/接近且未确认知晓、未超时） */
  flashing: boolean;
  /** 当日首次触及时间戳 */
  firstHitAt: number | null;
  /** 停止本次闪烁（记住用户已看到） */
  acknowledge: () => void;
}

export function useLowEntrySignal(params: {
  code: string;
  tradeDate: string;
  price: number | null | undefined;
  predLow: number | null | undefined;
}): UseLowEntrySignalResult {
  const { code, tradeDate, price, predLow } = params;
  const signal = evaluateLowEntrySignal(price, predLow);
  // 信号状态键：idle / near / hit —— 只在状态切换时做副作用，避免每次推送重复触发
  const signalKey = signal ? (signal.hit ? 'hit' : 'near') : 'idle';

  const [record, setRecord] = useState<LowEntryRecord>(() => loadRecord(code, tradeDate));
  const [flashing, setFlashing] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  // 用哨兵初始化：首次触及 (prev='init' !== 'hit') 必须触发，
  // 不能初始化为当前 signalKey，否则首次进入就被当成"同波重复"而不闪。
  const prevKeyRef = useRef<string>('init');

  // 交易日/股票切换：重新读取对应记录并复位本次会话状态
  useEffect(() => {
    setRecord(loadRecord(code, tradeDate));
    setFlashing(false);
    setAcknowledged(false);
    prevKeyRef.current = 'init';
  }, [code, tradeDate]);

  useEffect(() => {
    const prev = prevKeyRef.current;
    prevKeyRef.current = signalKey;

    if (signalKey === 'idle') {
      setFlashing(false);
      setAcknowledged(false); // 离开 L 区间：下次再进入可重新提醒
      return;
    }
    // 同一波触及内不重复触发
    if (prev === signalKey || acknowledged) {
      setFlashing(false);
      return;
    }

    setFlashing(true);
    const now = Date.now();
    // 直接按当前 code/tradeDate 读持久化，避免函数式更新在切换股票时
    // 把上一只票的 firstHitAt 带过来（存储本身已按交易日+代码隔离）。
    const persisted = loadRecord(code, tradeDate);
    if (persisted.firstHitAt != null) {
      setRecord(persisted);
    } else {
      const next = { firstHitAt: now };
      saveRecord(code, tradeDate, next);
      setRecord(next);
    }
  }, [signalKey, code, tradeDate, acknowledged]);

  // 闪烁自动收敛：15s 后停闪，但信号条与首次触发时间继续保留
  useEffect(() => {
    if (!flashing) return;
    const timer = window.setTimeout(() => setFlashing(false), FLASH_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [flashing]);

  const acknowledge = useCallback(() => {
    setAcknowledged(true);
    setFlashing(false);
  }, []);

  return { signal, flashing, firstHitAt: record.firstHitAt, acknowledge };
}

/** 把时间戳格式化为 HH:mm（当日），仅用于展示 */
export function formatHitTime(ts: number | null): string {
  if (ts == null || !Number.isFinite(ts)) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
