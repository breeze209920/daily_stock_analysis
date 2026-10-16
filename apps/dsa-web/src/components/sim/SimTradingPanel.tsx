import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import useSWR from 'swr';
import { ArrowLeftRight, History, RefreshCw, ScrollText, WalletCards } from 'lucide-react';
import { simApi } from '../../api/sim';
import { jiayiScoreApi } from '../../api/jiayiScore';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Tooltip } from '../common/Tooltip';
import { JiayiPredictionLine, JiayiRoeCell, JiayiScoreCard } from '../common/JiayiScoreCard';
import { formatDateTime, formatNumber } from '../../utils/format';
import type { SimOrder, SimPosition, SimTrade } from '../../types/sim';
import {
  Cell,
  DataTable,
  OrderStatusTag,
  pnlClass,
  Row,
  SideTag,
  SimSection,
  SimSegmentedControl,
  SourceTag,
  type SimSegmentItem,
} from './shared';
import { SymbolLink } from './SymbolLink';
import { ManualOrderTicket } from './ManualOrderTicket';

interface SimTradingPanelProps {
  accountId: number | null;
  accountName: string;
  onChanged: () => Promise<void> | void;
}

type TradeRecordTab = 'positions' | 'orders' | 'trades';

/** 秒数 → mm:ss（撤销建仓窗口倒计时）。 */
const formatCountdown = (seconds: number): string => {
  const mm = String(Math.floor(seconds / 60)).padStart(2, '0');
  const ss = String(seconds % 60).padStart(2, '0');
  return `${mm}:${ss}`;
};

export const SimTradingPanel: React.FC<SimTradingPanelProps> = ({ accountId, accountName, onChanged }) => {
  const [positions, setPositions] = useState<SimPosition[]>([]);
  const [orders, setOrders] = useState<SimOrder[]>([]);
  const [trades, setTrades] = useState<SimTrade[]>([]);
  const [symbol, setSymbol] = useState('600519');
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [orderType, setOrderType] = useState<'market' | 'limit'>('market');
  const [quantity, setQuantity] = useState('100');
  const [limitPrice, setLimitPrice] = useState('');
  const [reason, setReason] = useState('');
  const [pending, setPending] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [recordTab, setRecordTab] = useState<TradeRecordTab>('positions');
  // 撤销建仓窗口倒计时：仅当存在可撤销的人工买入建仓单时开启秒级定时器
  const [now, setNow] = useState(() => Date.now());
  const hasUndoWindow = orders.some(
    (item) =>
      item.source === 'manual' &&
      item.side === 'buy' &&
      item.status === 'filled' &&
      item.manualUndoEligible === true,
  );
  useEffect(() => {
    if (!hasUndoWindow) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasUndoWindow]);

  /** 剩余可撤销秒数：非窗口内或已到点返回 null（到点自动隐藏按钮）。 */
  const manualUndoRemaining = (item: SimOrder): number | null => {
    if (
      item.source !== 'manual' ||
      item.side !== 'buy' ||
      item.status !== 'filled' ||
      item.manualUndoEligible !== true
    ) {
      return null;
    }
    const deadline = item.manualUndoDeadline ? Date.parse(item.manualUndoDeadline) : NaN;
    if (!Number.isFinite(deadline)) return null;
    const remaining = Math.floor((deadline - now) / 1000);
    return remaining > 0 ? remaining : null;
  };

  const load = useCallback(async () => {
    if (!accountId) {
      setPositions([]);
      setOrders([]);
      setTrades([]);
      return;
    }
    try {
      const [pos, ord, trd] = await Promise.all([
        simApi.listPositions(accountId),
        simApi.listOrders(accountId),
        simApi.listTrades(accountId),
      ]);
      setPositions(pos);
      setOrders(ord);
      setTrades(trd);
    } catch (err) {
      setError(err instanceof Error ? err.message : '交易数据加载失败');
    }
  }, [accountId]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  // ── 甲乙综合评分（按持仓代码批量取）：5 分钟定时刷新；持仓为空时不发请求 ──
  const positionCodes = useMemo(
    () => Array.from(new Set(positions.map((item) => item.symbol).filter(Boolean))).sort(),
    [positions],
  );
  const { data: scoreLookup } = useSWR(
    accountId && positionCodes.length ? ['jiayi-score-stocks', positionCodes.join(',')] : null,
    () => jiayiScoreApi.getStocks(positionCodes),
    { refreshInterval: 5 * 60 * 1000, dedupingInterval: 5 * 60 * 1000, revalidateOnFocus: false },
  );
  const scores = scoreLookup?.items ?? {};

  const submitOrder = async () => {
    if (!accountId || !pending) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const order = await simApi.createOrder(accountId, {
        symbol: String(pending.symbol),
        side: pending.side as 'buy' | 'sell',
        quantity: Number(pending.quantity),
        orderType: pending.orderType as 'market' | 'limit',
        limitPrice: Number(pending.limitPrice) || 0,
        reason: String(pending.reason ?? ''),
        note: '人工下单',
      });
      const text = order.status === 'filled'
        ? `已成交：${order.symbol} ${order.side === 'buy' ? '买入' : '卖出'} ${order.quantityFilled} @ ${formatNumber(order.avgFillPrice)}，费用 ${formatNumber(order.fee)}`
        : `委托已提交（${order.status}）：${order.errorMessage || '等待撮合'}`;
      setNotice(text);
      setPending(null);
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '下单失败');
      setPending(null);
    } finally {
      setBusy(false);
    }
  };

  const cancelOrder = async (orderId: number) => {
    if (!accountId) return;
    setError(null);
    try {
      await simApi.cancelOrder(accountId, orderId);
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '撤单失败');
    }
  };

  const refreshPrices = async () => {
    if (!accountId) return;
    setBusy(true);
    try {
      setPositions(await simApi.refreshPositions(accountId));
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '行情刷新失败');
    } finally {
      setBusy(false);
    }
  };

  const settle = async () => {
    if (!accountId) return;
    setBusy(true);
    try {
      const result = await simApi.settleOrders(accountId);
      setNotice(result.filledCount ? `本次撮合成交 ${result.filledCount} 笔挂单` : '暂无挂单可成交');
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '撮合失败');
    } finally {
      setBusy(false);
    }
  };

  const prefillOrder = (
    nextSymbol: string,
    nextSide: 'buy' | 'sell',
    nextQuantity: number,
    nextReason: string,
  ) => {
    setSymbol(nextSymbol);
    setSide(nextSide);
    setOrderType('market');
    setQuantity(String(Math.max(100, Math.floor(nextQuantity / 100) * 100)));
    setReason(nextReason);
  };

  if (!accountId) {
    return <InlineAlert variant="info" message="请先在「资金管理」中创建并选择模拟账户。" />;
  }

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <SimSection
        title="人工下单"
        subtitle="人机协同：委托与成交会留痕，并纳入人工与自动执行的对比统计"
        icon={ArrowLeftRight}
        tone="primary"
      >
        <ManualOrderTicket
          accountId={accountId}
          symbol={symbol}
          onSymbolChange={setSymbol}
          side={side}
          onSideChange={setSide}
          orderType={orderType}
          onOrderTypeChange={setOrderType}
          quantity={quantity}
          onQuantityChange={setQuantity}
          limitPrice={limitPrice}
          onLimitPriceChange={setLimitPrice}
          reason={reason}
          onReasonChange={setReason}
          positions={positions}
          onSubmit={() => {
            const qty = Number(quantity);
            if (!symbol) {
              setError('请填写标的代码');
              return;
            }
            if (!Number.isFinite(qty) || qty <= 0) {
              setError('数量必须大于 0');
              return;
            }
            setError(null);
            setPending({
              symbol,
              side,
              orderType,
              quantity: qty,
              limitPrice: Number(limitPrice) || 0,
              reason,
            });
          }}
        >
          <Button variant="secondary" onClick={() => void settle()} disabled={busy}>
            撮合挂单
          </Button>
          <span className="text-xs text-secondary-text">账户：{accountName}</span>
          <span className="text-xs text-muted-text">市价单按最新行情成交，限价单未达价则挂起等待</span>
        </ManualOrderTicket>
      </SimSection>

      <SimSection
        title="交易记录"
        subtitle="持仓、委托和成交使用同一账户口径；A 股当日买入次日才可卖"
        icon={recordTab === 'positions' ? WalletCards : recordTab === 'orders' ? ScrollText : History}
        actions={
          recordTab === 'positions' ? (
            <Button size="sm" variant="ghost" onClick={() => void refreshPrices()} disabled={busy}>
              <RefreshCw className="h-4 w-4" /> 刷新行情
            </Button>
          ) : recordTab === 'orders' ? (
            <Button size="sm" variant="secondary" onClick={() => void settle()} disabled={busy}>
              撮合挂单
            </Button>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => void load()} disabled={busy}>
              <RefreshCw className="h-4 w-4" /> 刷新
            </Button>
          )
        }
      >
        <div className="mb-3">
          <SimSegmentedControl<TradeRecordTab>
            label="交易记录分类"
            value={recordTab}
            onChange={setRecordTab}
            items={[
              { value: 'positions', label: '当前持仓', count: positions.length, icon: WalletCards },
              { value: 'orders', label: '委托记录', count: orders.length, icon: ScrollText },
              { value: 'trades', label: '成交明细', count: trades.length, icon: History },
            ] satisfies SimSegmentItem<TradeRecordTab>[]}
          />
        </div>
        {recordTab === 'positions' ? (
          <DataTable
            head={['代码', '名称', '持仓', '可卖', '成本', '现价', '市值', '浮动盈亏', '盈亏比例', '综合分/评级', 'ROE', '预测四价', '快捷操作']}
            isEmpty={!positions.length}
            empty="暂无持仓，可先在上方提交买入委托"
            minWidthClass="min-w-[1240px]"
          >
            {positions.map((item) => (
              <Row key={item.id}>
                <Cell><SymbolLink code={item.symbol} name={item.name} /></Cell>
                <Cell className="text-secondary-text">{item.name}</Cell>
                <Cell>{item.quantity}</Cell>
                <Cell className={item.availableQuantity > 0 ? '' : 'text-muted-text'}>{item.availableQuantity}</Cell>
                <Cell>{formatNumber(item.avgCost)}</Cell>
                <Cell>{formatNumber(item.lastPrice)}</Cell>
                <Cell>{formatNumber(item.marketValue)}</Cell>
                <Cell className={pnlClass(item.unrealizedPnl)}>{formatNumber(item.unrealizedPnl)}</Cell>
                <Cell className={pnlClass(item.pnlPct)}>{item.pnlPct.toFixed(2)}%</Cell>
                <Cell>
                  <JiayiScoreCard item={scores[item.symbol]} compact />
                </Cell>
                <Cell>
                  <JiayiRoeCell fundamentals={scores[item.symbol]?.fundamentals} />
                </Cell>
                <Cell>
                  <JiayiPredictionLine prediction={scores[item.symbol]?.prediction} compact />
                </Cell>
                <Cell>
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="xsm"
                      variant="ghost"
                      onClick={() => prefillOrder(item.symbol, 'buy', 100, `给 ${item.name || item.symbol} 加仓`)}
                    >
                      加仓 100
                    </Button>
                    {item.availableQuantity > 0 ? (
                      <>
                        <Button
                          size="xsm"
                          variant="ghost"
                          onClick={() => prefillOrder(
                            item.symbol,
                            'sell',
                            item.availableQuantity / 2,
                            `卖出 ${item.name || item.symbol} 半仓`,
                          )}
                        >
                          卖半仓
                        </Button>
                        <Button
                          size="xsm"
                          variant="danger-subtle"
                          onClick={() => prefillOrder(
                            item.symbol,
                            'sell',
                            item.availableQuantity,
                            `卖出 ${item.name || item.symbol} 全部可卖持仓`,
                          )}
                        >
                          全卖
                        </Button>
                      </>
                    ) : null}
                  </div>
                </Cell>
              </Row>
            ))}
          </DataTable>
        ) : null}

        {recordTab === 'orders' ? (
          <DataTable
            head={['时间', '来源', '代码', '方向', '类型', '数量', '成交价', '费用', '状态', '说明', '操作']}
            isEmpty={!orders.length}
            empty="暂无委托，人工和自动委托会统一显示在这里"
            minWidthClass="min-w-[980px]"
          >
            {orders.map((item) => {
              const undoRemaining = manualUndoRemaining(item);
              return (
                <Row key={item.id}>
                  <Cell className="text-secondary-text">{formatDateTime(item.createdAt)}</Cell>
                  <Cell><SourceTag source={item.source} /></Cell>
                  <Cell><SymbolLink code={item.symbol} name={item.name} /></Cell>
                  <Cell><SideTag side={item.side} /></Cell>
                  <Cell>{item.orderType === 'limit' ? '限价' : '市价'}</Cell>
                  <Cell>{item.quantity}</Cell>
                  <Cell>{item.quantityFilled ? formatNumber(item.avgFillPrice) : '-'}</Cell>
                  <Cell>{formatNumber(item.fee)}</Cell>
                  <Cell>
                    <div className="flex items-center gap-1.5">
                      <OrderStatusTag status={item.status} />
                      {item.undoReverted ? (
                        <Tooltip content={item.undoDetail || undefined}>
                          <span className="text-caption text-warning">
                            已撤销建仓
                          </span>
                        </Tooltip>
                      ) : null}
                    </div>
                  </Cell>
                  <Cell className="max-w-[240px] truncate text-secondary-text">
                    {item.undoReverted ? (
                      <Tooltip content={item.undoDetail || item.reason}>
                        <span className="text-warning">
                          {item.undoDetail || item.reason}
                        </span>
                      </Tooltip>
                    ) : item.status === 'rejected' || item.status === 'pending' ? (
                      item.errorMessage || item.reason
                    ) : (
                      item.reason
                    )}
                  </Cell>
                  <Cell>
                    {item.status === 'pending' || item.status === 'partially_filled' ? (
                      <Button size="xsm" variant="danger-subtle" onClick={() => void cancelOrder(item.id)}>
                        撤单
                      </Button>
                    ) : undoRemaining !== null ? (
                      <div className="flex items-center gap-1.5">
                        <Button size="xsm" variant="danger-subtle" onClick={() => void cancelOrder(item.id)}>
                          撤销建仓
                        </Button>
                        <span className="font-mono text-caption tabular-nums text-secondary-text">
                          {formatCountdown(undoRemaining)}
                        </span>
                      </div>
                    ) : null}
                  </Cell>
                </Row>
              );
            })}
          </DataTable>
        ) : null}

        {recordTab === 'trades' ? (
          <DataTable
            head={['时间', '来源', '代码', '方向', '价格', '数量', '成交额', '费用', '已实现盈亏']}
            isEmpty={!trades.length}
            empty="暂无成交，撮合成功后会写入交易明细"
            minWidthClass="min-w-[860px]"
          >
            {trades.map((item) => (
              <Row key={item.id}>
                <Cell className="text-secondary-text">{formatDateTime(item.createdAt)}</Cell>
                <Cell><SourceTag source={item.source} /></Cell>
                <Cell><SymbolLink code={item.symbol} name={item.name} /></Cell>
                <Cell><SideTag side={item.side} /></Cell>
                <Cell>{formatNumber(item.price)}</Cell>
                <Cell>{item.quantity}</Cell>
                <Cell>{formatNumber(item.notional)}</Cell>
                <Cell>{formatNumber(item.fee)}</Cell>
                <Cell className={pnlClass(item.realizedPnl)}>{formatNumber(item.realizedPnl)}</Cell>
              </Row>
            ))}
          </DataTable>
        ) : null}
      </SimSection>

      <ConfirmDialog
        isOpen={pending !== null}
        title="确认下单"
        message={`${pending?.side === 'buy' ? '买入' : '卖出'} ${pending?.symbol ?? ''} ${pending?.quantity ?? ''} 股（${pending?.orderType === 'limit' ? `限价 ${pending?.limitPrice}` : '市价'}）。确认提交？`}
        confirmText={busy ? '提交中...' : '确认下单'}
        cancelText="取消"
        isDanger={pending?.side === 'sell'}
        onCancel={() => setPending(null)}
        onConfirm={() => void submitOrder()}
      />
    </div>
  );
};
