import type { MonitorAgentRun } from '../../api/monitorAgents';
import type { SceneCandle } from './agentSceneRenderer';

/** 次日 OHLC 预测：只接受通过验证、有限正数且满足 OHLC 包络的数据。 */
export function forecastFromRun(run: MonitorAgentRun | null): SceneCandle | null {
  if (!run?.ohlc || run.validation?.verdict === 'reject' || run.ohlc.valid === false) return null;

  const pick = (key: 'open' | 'high' | 'low' | 'close'): number | null => {
    const value = run.ohlc?.[key];
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  };
  const open = pick('open');
  const high = pick('high');
  const low = pick('low');
  const close = pick('close');
  if (open == null || high == null || low == null || close == null) return null;
  if (Math.min(open, high, low, close) <= 0) return null;
  if (high + 1e-9 < Math.max(open, close) || low - 1e-9 > Math.min(open, close) || high + 1e-9 < low) {
    return null;
  }
  return { o: open, h: high, l: low, c: close, v: 0 };
}

/** 控制台与画布共用同一验证门控，避免无效四价被当成有效预测展示。 */
export function formatForecastTextFromRun(run: MonitorAgentRun | null): string | null {
  const forecast = forecastFromRun(run);
  if (!forecast) return null;
  return `OHLC ${forecast.o.toFixed(2)}/${forecast.h.toFixed(2)}/${forecast.l.toFixed(2)}/${forecast.c.toFixed(2)}`;
}
