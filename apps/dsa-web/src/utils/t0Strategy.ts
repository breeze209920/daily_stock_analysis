import type { KLineBar } from '../api/kline';

export type T0SignalType =
  | 'HOLD'        // 日内窄幅震荡 (暂无做T空间)
  | 'SELL_T'      // 高抛减仓 (向上偏离5格)
  | 'BUY_T'       // 低位承接 (向下偏离5格)
  | 'WATCH_SPIKE' // 五格急冲，先稳住观察 (快速拉升防洗盘)
  | 'BACK_VWAP';  // 回落均线再买入/卖出 (靠近黄线)

export interface T0Signal {
  date: string;
  type: T0SignalType;
  desc: string;
  whiteVal: number; // 现价
  yellowVal: number; // 均价(VWAP)
  /** 现价偏离黄线格数（正=上偏），用于评分与提示 */
  gridsFromVwap?: number;
  /** 现价偏离 0 轴（昨收）格数（正=上涨） */
  gridsFromAxis?: number;
  /** 当前 VWAP 值 */
  vwap?: number;
  /** 是否处于尾盘纪律时段（14:40 后禁开新T仓） */
  isLateSession?: boolean;
}

/** 做T尾盘纪律：14:40 后停止新开 T 仓（只减不加） */
export function isLateSessionTime(date: string): boolean {
  const m = /(\d{2}):(\d{2})/.exec(date);
  if (!m) return false;
  const h = Number(m[1]);
  const min = Number(m[2]);
  return h > 14 || (h === 14 && min >= 40);
}

export interface T0StrategyResult {
  signals: T0Signal[];
  currentStatus: T0SignalType;
  currentDesc: string;
}

/**
 * 智能 T+0 决策算法
 * @param bars 1min K线数据
 * @param preClose 昨收价 (0轴基准)
 * @param gridPct 一格的百分比定义，默认 0.5% (0.005)
 */
export function calcT0Signals(bars: KLineBar[], preClose: number, gridPct: number = 0.005): T0StrategyResult {
  const signals: T0Signal[] = [];
  const n = bars.length;
  if (n === 0 || preClose <= 0) {
    return { signals, currentStatus: 'HOLD', currentDesc: '无数据或缺少昨收价基准' };
  }

  const gridValue = preClose * gridPct; // 1格的绝对价值

  let cumVol = 0;
  let cumAmount = 0;

  // 滑动量窗：O(1) 均量更新，替代逐点内层 O(5) 循环
  let volSum5 = 0;
  let volLen5 = 0;
  
  let currentStatus: T0SignalType = 'HOLD';
  let currentDesc: string = '数据计算中...';

  for (let i = 0; i < n; i++) {
    const bar = bars[i];
    const close = bar.close;
    const vol = bar.volume || 0;
    
    if (close == null) continue;

    cumVol += vol;
    cumAmount += close * vol;
    const vwap = cumVol > 0 ? cumAmount / cumVol : close; // 黄线

    const diffFromVwap = close - vwap; // 白线与黄线的差值
    const diffFromAxis = close - preClose; // 白线与0轴的差值
    
    const gridsFromVwap = diffFromVwap / gridValue;
    const gridsFromAxis = diffFromAxis / gridValue;

    if (i < 5) {
      volSum5 += vol;
      volLen5 = Math.min(5, volLen5 + 1);
      currentStatus = 'HOLD';
      currentDesc = '早盘波动期，日内暂无T点 (观望)';
      continue;
    }

    // 计算斜率（急冲判定），取前3分钟的价格差，并加入放量校验
    let isSpike = false;
    if (i >= 3) {
      const prev3Close = bars[i - 3].close;
      if (prev3Close != null) {
        const spikeGrids = (close - prev3Close) / gridValue;
        
        // 滑动窗口均量：最近 5 根（不含当前）的平均成交量
        const avgVol5 = volLen5 > 0 ? volSum5 / volLen5 : 0;
        const isVolumeSpike = vol > avgVol5 * 1.5;

        if (spikeGrids >= 3 && isVolumeSpike) { // 3分钟内急拉超过3格 且 显著放量
          isSpike = true;
        }
      }
    }
    // 当前根计算完毕后并入量窗，保持窗口 = [max(0,i-5), i)
    volSum5 += vol;
    volLen5 = Math.min(5, volLen5 + 1);
    if (volLen5 > 5) {
      volSum5 -= bars[i - 5].volume || 0;
      volLen5 = 5;
    }

    let sigType: T0SignalType = 'HOLD';
    let sigDesc = '日内上下空间有限，暂无做T空间';

    if (Math.abs(gridsFromVwap) <= 3) {
      // 窄幅震荡，靠近黄线
      sigType = 'HOLD';
      sigDesc = '黄白线3格内横盘，日内暂无做T空间';
      
      // 如果之前是偏离状态，现在回落到均线附近，提示机会
      if (signals.length > 0) {
        const lastSig = signals[signals.length - 1];
        if ((lastSig.type === 'SELL_T' || lastSig.type === 'WATCH_SPIKE') && diffFromVwap < gridValue) {
          sigType = 'BACK_VWAP';
          sigDesc = '回落均线再买入 (纪律执行，减少追高)';
        } else if (lastSig.type === 'BUY_T' && diffFromVwap > -gridValue) {
          sigType = 'BACK_VWAP';
          sigDesc = '反弹靠近黄线，T仓卖出机会';
        }
      }
    } else {
      // 偏离超3格，判断是向上还是向下，以及距离0轴距离
      if (gridsFromVwap > 3 && gridsFromAxis > 5) {
        if (isSpike) {
          sigType = 'WATCH_SPIKE';
          sigDesc = '五格急冲，先稳住观察 (小心主力洗盘，避免卖飞)';
        } else {
          sigType = 'SELL_T';
          sigDesc = '高位减仓机会 (向上偏离5格，建议卖出，等回踩接回)';
        }
      } else if (gridsFromVwap < -3 && gridsFromAxis < -5) {
        sigType = 'BUY_T';
        sigDesc = '低位承接机会 (向下偏离5格，建议买入，等反弹卖出)';
      }
    }

    // 尾盘纪律：14:40 后禁止新开 T 仓（只减不加，避免隔夜风险）
    const isLateSession = isLateSessionTime(bar.date);
    if (isLateSession && sigType === 'BUY_T') {
      sigType = 'HOLD';
      sigDesc = '尾盘纪律（14:40后禁开新T仓）：只减不加，等待下一交易日低吸机会';
    }

    currentStatus = sigType;
    currentDesc = sigDesc;

    // 只有状态改变，或者遇到急冲等关键点才记录 Marker（避免每分钟都在图上画点）
    if (signals.length === 0 || signals[signals.length - 1].type !== sigType || isSpike) {
      // 过滤掉连续相同的 HOLD
      if (!(signals.length > 0 && signals[signals.length - 1].type === 'HOLD' && sigType === 'HOLD')) {
        signals.push({
          date: bar.date,
          type: sigType,
          desc: sigDesc,
          whiteVal: close,
          yellowVal: vwap,
          gridsFromVwap,
          gridsFromAxis,
          vwap,
          isLateSession,
        });
      }
    }
  }

  return { signals, currentStatus, currentDesc };
}
