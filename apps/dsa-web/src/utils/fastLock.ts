import { notification } from 'antd';
import { lockedStocksApi } from '../api/lockedStocks';
import { watchlistApi } from '../api/watchlist';
import { useT0Store } from '../stores/t0Store';

export interface FastLockParams {
  stockCode: string;
  stockName: string;
  currentPrice?: number;
}

export const executeFastLock = async ({ stockCode, stockName, currentPrice = 0 }: FastLockParams): Promise<boolean> => {
  try {
    await lockedStocksApi.lockStock({
      code: stockCode,
      name: stockName,
      buy_price: currentPrice,
      lock_price: currentPrice,
      volume: 100,
      priority: 'N1',
      is_today: true
    });
    
    await watchlistApi.upsert({
      symbol: stockCode,
      level: 'special',
    });
    
    useT0Store.getState().ensureT0(stockCode);
    
    notification.success({ 
      message: '已静默买入', 
      description: `${stockName} 已加入持仓盯盘：实时涨跌、做T信号与止盈止损风控预警已自动开启。` 
    });
    return true;
  } catch (err: any) {
    notification.error({ message: '锁定失败', description: err.message || '未知错误' });
    return false;
  }
};
