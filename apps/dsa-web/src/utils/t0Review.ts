/**
 * 做T复盘统计（当日成交口径）
 *
 * 基于当日成交记录，按 FIFO 把「先买入、后卖出」的同日成交配对成做T轮次：
 *   - 轮次盈亏 = (卖出价 - 买入价) × 配对数量（不含手续费/印花税）
 *   - 卖出发生在当日买入之前的部分视为卖出底仓，不计算做T盈亏
 *   - 胜率 = 盈利轮次 / 总轮次
 */

export interface ReviewTrade {
  symbol: string;
  name: string;
  operation: string;
  price: number;
  amount: number;
  deal_time: string;
}

export interface RoundTrip {
  symbol: string;
  name: string;
  buyPrice: number;
  sellPrice: number;
  shares: number;
  profit: number;
  profitRate: number;
  buyTime: string;
  sellTime: string;
}

export interface StockReview {
  symbol: string;
  name: string;
  buyAmount: number;
  sellAmount: number;
  buyShares: number;
  sellShares: number;
  roundTrips: RoundTrip[];
  t0Profit: number;
  winCount: number;
  lossCount: number;
  winRate: number;
}

export interface T0ReviewResult {
  totalTrades: number;
  buyAmount: number;
  sellAmount: number;
  netFlow: number;
  stocks: StockReview[];
  totalProfit: number;
  totalRoundTrips: number;
  winRate: number;
}

export function isBuyOperation(operation: string): boolean {
  return operation.includes('买入');
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

export function calcT0Review(trades: ReviewTrade[]): T0ReviewResult {
  const grouped = new Map<string, ReviewTrade[]>();
  for (const trade of trades) {
    const list = grouped.get(trade.symbol) ?? [];
    list.push(trade);
    grouped.set(trade.symbol, list);
  }

  const stocks: StockReview[] = [];
  let totalProfit = 0;
  let totalRoundTrips = 0;
  let winCount = 0;
  let buyAmount = 0;
  let sellAmount = 0;

  for (const [symbol, list] of grouped) {
    list.sort((a, b) => (a.deal_time ?? '').localeCompare(b.deal_time ?? ''));

    const buyQueue: { price: number; shares: number; time: string }[] = [];
    const roundTrips: RoundTrip[] = [];
    let stockBuyAmount = 0;
    let stockSellAmount = 0;
    let stockBuyShares = 0;
    let stockSellShares = 0;

    for (const trade of list) {
      if (isBuyOperation(trade.operation)) {
        buyQueue.push({ price: trade.price, shares: trade.amount, time: trade.deal_time });
        stockBuyAmount += trade.price * trade.amount;
        stockBuyShares += trade.amount;
        continue;
      }

      let remaining = trade.amount;
      stockSellAmount += trade.price * trade.amount;
      stockSellShares += trade.amount;
      while (remaining > 0 && buyQueue.length > 0) {
        const lot = buyQueue[0];
        const matched = Math.min(lot.shares, remaining);
        const profit = (trade.price - lot.price) * matched;
        roundTrips.push({
          symbol,
          name: trade.name || symbol,
          buyPrice: lot.price,
          sellPrice: trade.price,
          shares: matched,
          profit: round2(profit),
          profitRate: lot.price > 0 ? round2(((trade.price - lot.price) / lot.price) * 100) : 0,
          buyTime: lot.time,
          sellTime: trade.deal_time,
        });
        remaining -= matched;
        lot.shares -= matched;
        if (lot.shares <= 0) {
          buyQueue.shift();
        }
      }
    }

    const stockProfit = round2(roundTrips.reduce((sum, trip) => sum + trip.profit, 0));
    const wins = roundTrips.filter((trip) => trip.profit > 0).length;
    const losses = roundTrips.filter((trip) => trip.profit <= 0).length;

    stocks.push({
      symbol,
      name: list[0]?.name || symbol,
      buyAmount: round2(stockBuyAmount),
      sellAmount: round2(stockSellAmount),
      buyShares: stockBuyShares,
      sellShares: stockSellShares,
      roundTrips,
      t0Profit: stockProfit,
      winCount: wins,
      lossCount: losses,
      winRate: round2(roundTrips.length ? (wins / roundTrips.length) * 100 : 0),
    });

    totalProfit += stockProfit;
    totalRoundTrips += roundTrips.length;
    winCount += wins;
    buyAmount += stockBuyAmount;
    sellAmount += stockSellAmount;
  }

  return {
    totalTrades: trades.length,
    buyAmount: round2(buyAmount),
    sellAmount: round2(sellAmount),
    netFlow: round2(sellAmount - buyAmount),
    stocks,
    totalProfit: round2(totalProfit),
    totalRoundTrips,
    winRate: round2(totalRoundTrips ? (winCount / totalRoundTrips) * 100 : 0),
  };
}
