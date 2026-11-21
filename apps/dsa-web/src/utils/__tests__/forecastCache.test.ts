import { beforeEach, describe, expect, it } from 'vitest';
import { clearForecastCache, loadForecastCache, saveForecastCache } from '../forecastCache';

describe('forecastCache', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('round-trips a forecast snapshot by normalized stock code', () => {
    const snapshot = { success: true, stockCode: '600519', aiJudgment: '核心结论' };
    saveForecastCache('SH600519', snapshot);

    expect(loadForecastCache<typeof snapshot>('600519')).toEqual(snapshot);
  });

  it('isolates cached forecasts by prediction parameter scope', () => {
    const threeDay = { success: true, marker: '3d' };
    const sevenDay = { success: true, marker: '7d' };

    saveForecastCache('600519', threeDay, '3d');
    saveForecastCache('600519', sevenDay, '7d');

    expect(loadForecastCache<typeof threeDay>('600519', '3d')).toEqual(threeDay);
    expect(loadForecastCache<typeof sevenDay>('600519', '7d')).toEqual(sevenDay);
    expect(loadForecastCache('600519', 'default')).toBeNull();
  });

  it('isolates pre-close and post-close snapshots with explicit session scopes', () => {
    const preClose = { success: true, session: 'preclose' };
    const postClose = { success: true, session: 'postclose' };

    saveForecastCache('600519', preClose, '120:1:kronos-mini:0.3:0.9:3:1:2026-09-21:preclose');
    saveForecastCache('600519', postClose, '120:1:kronos-mini:0.3:0.9:3:1:2026-09-21:postclose');

    expect(loadForecastCache('600519', '120:1:kronos-mini:0.3:0.9:3:1:2026-09-21:preclose')).toEqual(preClose);
    expect(loadForecastCache('600519', '120:1:kronos-mini:0.3:0.9:3:1:2026-09-21:postclose')).toEqual(postClose);
  });

  it('clears cached snapshots', () => {
    saveForecastCache('600519', { success: true });
    clearForecastCache();
    expect(loadForecastCache('600519')).toBeNull();
  });
});
