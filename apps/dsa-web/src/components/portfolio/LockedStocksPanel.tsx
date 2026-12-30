import React, { useEffect, useState, useMemo, useCallback } from 'react';
import { ResponsiveContainer, AreaChart, Area, XAxis, YAxis, Tooltip, CartesianGrid } from 'recharts';
import { motion, AnimatePresence } from 'motion/react';
import { lockedStocksApi, type LockedStock, type LockedStockReconciliation, type LockedStockLog, type LockedStockTransaction } from '../../api/lockedStocks';
import { formatLocalDateTime } from '../../utils/format';
import { klineApi } from '../../api/kline';
import { marketWatchApi } from '../../api/marketWatch';
import { Card, Button, Input } from '../common';
import { TransactionLedgerModal } from '../lockedStocks/TransactionLedgerModal';
import { T0SignalInsights } from '../lockedStocks/T0SignalInsights';
import { formatMoney } from '../../utils/portfolioFormat';
import { useT0Store } from '../../stores/t0Store';
import { Modal, notification } from '../common';
import { ChevronRight, ChevronDown } from 'lucide-react';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

export const LockedStocksPanel: React.FC = () => {
  const [stocks, setStocks] = useState<LockedStock[]>([]);
  const [loading, setLoading] = useState(true);
  const [filterLevel, setFilterLevel] = useState<string>('all');
  const [filterToday, setFilterToday] = useState<boolean>(false);
  const [selectedStock, setSelectedStock] = useState<LockedStock | null>(null);
  
  const [activeTab, setActiveTab] = useState<'trends' | 'logs'>('trends');
  const [reconciliations, setReconciliations] = useState<LockedStockReconciliation[]>([]);
  const [logs, setLogs] = useState<LockedStockLog[]>([]);
  const [loadingPanel, setLoadingPanel] = useState(false);

  // Form state
  const [isAdding, setIsAdding] = useState(false);
  const [addForm, setAddForm] = useState({ code: '', name: '', lockPrice: '', buyPrice: '', volume: '' });
  
  const [editingStockId, setEditingStockId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState({ buyPrice: '', lockPrice: '', volume: '' });

  // Ledger Modal State
  const [ledgerVisible, setLedgerVisible] = useState(false);
  const [ledgerStock, setLedgerStock] = useState<LockedStock | null>(null);

  // N1 Alerts
  const [n1Alerts, setN1Alerts] = useState<{stock: LockedStock, pnlPct: number, currentPrice: number}[]>([]);

  // Expanded Tree List State
  const [expandedRows, setExpandedRows] = useState<Set<number>>(new Set());
  const [transactionsMap, setTransactionsMap] = useState<Record<number, LockedStockTransaction[]>>({});
  const [loadingTx, setLoadingTx] = useState<Record<number, boolean>>({});

  const toggleRow = async (stockId: number) => {
    const newExpanded = new Set(expandedRows);
    if (newExpanded.has(stockId)) {
      newExpanded.delete(stockId);
      setExpandedRows(newExpanded);
    } else {
      newExpanded.add(stockId);
      setExpandedRows(newExpanded);
      
      if (!transactionsMap[stockId]) {
        setLoadingTx(prev => ({ ...prev, [stockId]: true }));
        try {
          const resp = await lockedStocksApi.getTransactions(stockId);
          if (resp.success) {
            setTransactionsMap(prev => ({ ...prev, [stockId]: resp.data }));
          }
        } catch {
          // ignore
        } finally {
          setLoadingTx(prev => ({ ...prev, [stockId]: false }));
        }
      }
    }
  };

  const fetchStocks = useCallback(async () => {
    try {
      const resp = await lockedStocksApi.getLockedStocks(
        undefined, 
        filterLevel === 'all' ? undefined : filterLevel, 
        filterToday ? true : undefined
      );
      if (resp.success) {
        setStocks(resp.data);
      }
    } catch {
      notification.error({ message: '获取锁定股票失败' });
    } finally {
      setLoading(false);
    }
  }, [filterLevel, filterToday]);

  useEffect(() => {
    fetchStocks();
  }, [fetchStocks]);

  const [currentQuotes, setCurrentQuotes] = useState<Record<string, number>>({});

  useEffect(() => {
    const fetchRealtimeData = async () => {
      const activeStocks = stocks.filter(s => s.status === 'active');
      if (activeStocks.length === 0) {
        setN1Alerts([]);
        setCurrentQuotes({});
        return;
      }
      try {
        const codes = activeStocks.map(s => s.code);
        const resp = await klineApi.getRealtimeQuotesBatch(codes);
        if (resp && resp.items) {
          const quotesMap: Record<string, number> = {};
          const alerts: typeof n1Alerts = [];
          
          for (const stock of activeStocks) {
            const quote = resp.items.find(q => q.stockCode === stock.code);
            if (quote && quote.price !== undefined) {
              quotesMap[stock.code] = quote.price;
              
              if (stock.buy_price > 0 && stock.priority === 'N1') {
                const pnlPct = ((quote.price - stock.buy_price) / stock.buy_price) * 100;
                // Alert threshold: > 5% or < -5%
                if (Math.abs(pnlPct) >= 5) {
                  alerts.push({ stock, pnlPct, currentPrice: quote.price });
                }
              }
            }
          }
          setCurrentQuotes(quotesMap);
          setN1Alerts(alerts.sort((a, b) => a.pnlPct - b.pnlPct)); // sort by worst first
        }
      } catch (err) {
        console.error("Failed to fetch realtime data", err);
      }
    };
    fetchRealtimeData();
    // Set up polling every 10 seconds for real-time updates
    const interval = setInterval(fetchRealtimeData, 10000);
    return () => clearInterval(interval);
  }, [stocks]);

  const handleSelectStock = async (stock: LockedStock) => {
    setSelectedStock(stock);
    setLoadingPanel(true);
    setActiveTab('trends');
    try {
      const [reconResp, logsResp] = await Promise.all([
        lockedStocksApi.getReconciliations(stock.id),
        lockedStocksApi.getLogs(stock.id)
      ]);
      if (reconResp.success) setReconciliations(reconResp.data);
      if (logsResp.success) setLogs(logsResp.data);
    } catch {
      notification.error({ message: '获取详情失败' });
    } finally {
      setLoadingPanel(false);
    }
  };

  const handleRunRecon = async () => {
    try {
      setLoading(true);
      const resp = await lockedStocksApi.runReconciliation();
      if (resp.success) {
        notification.success({ message: `对账成功，更新了 ${resp.reconciled_count} 条记录` });
        fetchStocks();
        if (selectedStock) {
          handleSelectStock(selectedStock);
        }
      }
    } catch {
      notification.error({ message: '手动对账失败' });
    } finally {
      setLoading(false);
    }
  };

  const handleUnlock = (stock: LockedStock) => {
    const settlePrice = currentQuotes[stock.code] ?? stock.lock_price;
    const remainingPnl = (settlePrice - stock.buy_price) * stock.volume;
    const estimatedTotal = (stock.total_realized_pnl || 0) + remainingPnl - (stock.buy_fee || 0);
    Modal.confirm?.({
      title: `确认平仓解锁 ${stock.name} (${stock.code})？`,
      content: `将以 ${settlePrice.toFixed(2)} 元结算剩余 ${stock.volume} 股（结算盈亏 ${formatMoney(remainingPnl)}），预计结算总盈亏 ${formatMoney(estimatedTotal)}（已含全部费用）。解锁后该持仓了结并退出盯盘，可在审计日志中追溯。`,
      okText: '确认平仓',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          const resp = await lockedStocksApi.unlockStock(stock.id, settlePrice);
          if (resp.success) {
            useT0Store.getState().removeT0(stock.code);
            const settledTotal = resp.data?.settlement?.settled_total;
            notification.success({
              message: '已平仓解锁并结算',
              description: settledTotal !== undefined ? `结算总盈亏：${formatMoney(settledTotal)}` : `${stock.name} 已解锁`,
            });
            fetchStocks();
            if (selectedStock?.id === stock.id) {
              setSelectedStock(null);
            }
          }
        } catch {
          notification.error({ message: '解锁失败' });
        }
      },
    });
  };

  const handleChangePriority = async (id: number, priority: string) => {
    try {
      const resp = await lockedStocksApi.updatePriority(id, priority);
      if (resp.success) {
        notification.success({ message: `已将优先级调整为 ${priority}` });
        fetchStocks();
        if (selectedStock?.id === id) {
          setSelectedStock({ ...selectedStock, priority });
        }
      }
    } catch {
      notification.error({ message: '优先级调整失败' });
    }
  };

  const handleAddSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const req = {
        code: addForm.code,
        name: addForm.name,
        lock_price: parseFloat(addForm.lockPrice),
        buy_price: parseFloat(addForm.buyPrice),
        volume: parseFloat(addForm.volume),
      };
      const resp = await lockedStocksApi.lockStock(req);
      if (resp.success) {
        useT0Store.getState().ensureT0(addForm.code);
        notification.success({ message: '股票已锁定' });
        setIsAdding(false);
        setAddForm({ code: '', name: '', lockPrice: '', buyPrice: '', volume: '' });
        fetchStocks();
      }
    } catch {
      notification.error({ message: '锁定失败，请检查输入' });
    }
  };

  const handleEditClick = (stock: LockedStock) => {
    setEditingStockId(stock.id);
    setEditForm({
      buyPrice: stock.buy_price.toString(),
      lockPrice: stock.lock_price.toString(),
      volume: stock.volume.toString()
    });
  };

  const handleEditSubmit = async (id: number) => {
    try {
      const req = {
        buy_price: parseFloat(editForm.buyPrice),
        lock_price: parseFloat(editForm.lockPrice),
        volume: parseFloat(editForm.volume),
      };
      const resp = await lockedStocksApi.updateStock(id, req);
      if (resp.success) {
        notification.success({ message: '股票锁定信息已更新' });
        setEditingStockId(null);
        fetchStocks();
      }
    } catch {
      notification.error({ message: '更新失败，请检查输入' });
    }
  };

  const handleDelete = (id: number) => {
    Modal.confirm?.({
      title: '删除锁定记录',
      content: '确定要删除此锁定记录吗？此操作不可撤销。',
      okText: '删除',
      okType: 'danger',
      onOk: () => confirmDelete(id),
    });
  };

  const confirmDelete = async (id: number) => {
    const stockToDelete = stocks.find((s) => s.id === id);
    try {
      const resp = await lockedStocksApi.deleteStock(id);
      if (resp.success) {
        if (stockToDelete?.code) {
          useT0Store.getState().removeT0(stockToDelete.code);
        }
        notification.success({ message: '记录已删除' });
        fetchStocks();
        if (selectedStock?.id === id) {
          setSelectedStock(null);
        }
      }
    } catch {
      notification.error({ message: '删除失败' });
    }
  };

  const totalMarketValue = useMemo(() => {
    return stocks.reduce((acc, stock) => acc + (stock.status === 'active' ? (stock.lock_price * stock.volume) : 0), 0);
  }, [stocks]);

  const handleGenerateSignals = async () => {
    try {
      await marketWatchApi.generateT0Signals();
      notification.success({ message: '已触发智能做T信号计算，请留意右上角通知中心。' });
    } catch {
      notification.error({ message: '触发做T信号计算失败' });
    }
  };

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-bold text-foreground">{uiText('auto.components.1831')}</h2>
          <p className="mt-1 text-sm text-secondary-text">
            {uiText('auto.components.1832')}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={handleGenerateSignals}>
            {uiText('auto.components.1833')}
          </Button>
          <Button variant="outline" onClick={() => setIsAdding(!isAdding)}>
            {isAdding ? uiText('auto.components.295') : uiText('auto.components.1834')}
          </Button>
          <Button variant="outline" onClick={handleRunRecon}>
            {uiText('auto.components.1835')}
          </Button>
          <Button variant="primary" onClick={() => window.open(lockedStocksApi.getExportUrl(), '_blank')}>
            {uiText('auto.components.314')}
          </Button>
        </div>
      </div>

      {/* 顶部过滤标签栏 */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border bg-muted/10 px-4 py-2">
        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground">{uiText('auto.components.1836')}</span>
          <Button variant={filterLevel === 'all' ? 'primary' : 'ghost'} size="sm" onClick={() => setFilterLevel('all')}>{uiText('auto.components.79')}</Button>
          <Button variant={filterLevel === 'high' ? 'primary' : 'ghost'} size="sm" onClick={() => setFilterLevel('high')}>{uiText('auto.components.1837')}</Button>
          <Button variant={filterLevel === 'medium' ? 'primary' : 'ghost'} size="sm" onClick={() => setFilterLevel('medium')}>{uiText('auto.components.1838')}</Button>
          <Button variant={filterLevel === 'low' ? 'primary' : 'ghost'} size="sm" onClick={() => setFilterLevel('low')}>{uiText('auto.components.1839')}</Button>
        </div>
        <div className="h-4 w-px bg-border"></div>
        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground">{uiText('auto.components.1840')}</span>
          <Button variant={filterToday ? 'primary' : 'ghost'} size="sm" onClick={() => setFilterToday(!filterToday)}>{uiText('auto.components.1841')}</Button>
        </div>
      </div>

      <div className="relative flex flex-1 flex-col gap-4 overflow-auto p-4 lg:flex-row">
        <div className="flex min-w-0 flex-1 flex-col gap-4">
          {/* N1 Alerts Block */}
          <AnimatePresence>
            {n1Alerts.length > 0 && (
              <motion.div initial={{ opacity: 0, y: -20 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, height: 0 }}>
                <Card className="p-4 bg-orange-500/10 border-orange-500/30">
                  <div className="flex items-center gap-2 text-orange-500 font-bold mb-3">
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" /></svg>
                    N1 核心标的异动预警 (波动 &ge; 5%)
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
                    {n1Alerts.map(alert => (
                      <div key={alert.stock.id} className="bg-background/50 rounded p-3 border border-border flex justify-between items-center cursor-pointer hover:bg-background transition-colors" onClick={() => handleSelectStock(alert.stock)}>
                        <div>
                          <div className="font-medium">{alert.stock.name} <span className="text-xs text-muted-foreground">{alert.stock.code}</span></div>
                          <div className="text-xs text-muted-foreground mt-1">{uiText('auto.components.25')} {alert.currentPrice} {uiText('auto.components.1842')} {alert.stock.buy_price}</div>
                        </div>
                        <div className={`font-bold text-lg ${alert.pnlPct > 0 ? 'text-red-500' : 'text-green-500'}`}>
                          {alert.pnlPct > 0 ? '+' : ''}{alert.pnlPct.toFixed(2)}%
                        </div>
                      </div>
                    ))}
                  </div>
                </Card>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Summary Cards */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <motion.div whileHover={{ scale: 1.02 }} transition={{ type: 'spring', stiffness: 300 }}>
              <Card className="p-4 bg-primary/10 border-primary/20 cursor-default transition-colors hover:bg-primary/15">
                <div className="text-sm text-muted-foreground">{uiText('auto.components.1843')}</div>
                <div className="text-2xl font-bold mt-1 text-primary">{stocks.filter(s => s.status === 'active').length} {uiText('auto.components.292')}</div>
              </Card>
            </motion.div>
            <motion.div whileHover={{ scale: 1.02 }} transition={{ type: 'spring', stiffness: 300 }}>
              <Card className="p-4 bg-primary/5 border-primary/10 cursor-default transition-colors hover:bg-primary/10">
                <div className="text-sm text-muted-foreground">{uiText('auto.components.1844')}</div>
                <div className="text-2xl font-bold mt-1 text-primary">{formatMoney(totalMarketValue)}</div>
              </Card>
            </motion.div>
          </div>

          {/* Add Form */}
          <AnimatePresence>
            {isAdding && (
              <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }}>
                <Card className="p-3 overflow-hidden shadow-sm border-primary/20 bg-muted/10">
                  <form onSubmit={handleAddSubmit} className="grid grid-cols-2 md:grid-cols-6 gap-3 items-end">
                    <div className="col-span-1">
                      <label className="block text-caption text-muted-foreground uppercase tracking-wider mb-1">{uiText('auto.components.1845')}</label>
                      <Input className="h-8 text-sm" value={addForm.code} onChange={e => setAddForm(prev => ({...prev, code: e.target.value}))} required placeholder={uiText('auto.components.1846')} />
                    </div>
                    <div className="col-span-1">
                      <label className="block text-caption text-muted-foreground uppercase tracking-wider mb-1">{uiText('auto.components.1847')}</label>
                      <Input className="h-8 text-sm" value={addForm.name} onChange={e => setAddForm(prev => ({...prev, name: e.target.value}))} required placeholder={uiText('auto.components.1848')} />
                    </div>
                    <div className="col-span-1">
                      <label className="block text-caption text-muted-foreground uppercase tracking-wider mb-1">{uiText('auto.components.1849')}</label>
                      <Input className="h-8 text-sm font-mono" type="number" step="0.01" value={addForm.buyPrice} onChange={e => setAddForm(prev => ({...prev, buyPrice: e.target.value}))} required />
                    </div>
                    <div className="col-span-1">
                      <label className="block text-caption text-muted-foreground uppercase tracking-wider mb-1">{uiText('auto.components.1850')}</label>
                      <Input className="h-8 text-sm font-mono" type="number" step="0.01" value={addForm.lockPrice} onChange={e => setAddForm(prev => ({...prev, lockPrice: e.target.value}))} required />
                    </div>
                    <div className="col-span-1">
                      <label className="block text-caption text-muted-foreground uppercase tracking-wider mb-1">{uiText('auto.components.1851')}</label>
                      <Input className="h-8 text-sm font-mono" type="number" value={addForm.volume} onChange={e => setAddForm(prev => ({...prev, volume: e.target.value}))} required />
                    </div>
                    <div className="col-span-2 md:col-span-1">
                      <Button type="submit" variant="primary" className="w-full h-8 text-xs">{uiText('auto.components.1852')}</Button>
                    </div>
                  </form>
                </Card>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Table */}
          <Card className="flex-1 min-h-[300px] overflow-hidden flex flex-col glass-panel-sm border-border/50 shadow-sm">
            <div className="overflow-x-auto">
              <table className="table-min-w-lg w-full whitespace-nowrap text-left border-collapse text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted/30">
                    <th className="p-3 w-10"></th>
                    <th className="p-3">{uiText('auto.components.1853')}</th>
                    <th className="p-3">{uiText('auto.components.557')}</th>
                    <th className="p-3">{uiText('auto.components.15')}</th>
                    <th className="p-3">{uiText('auto.components.1854')}</th>
                    <th className="p-3">{uiText('auto.components.1855')}</th>
                    <th className="p-3 text-right">{uiText('auto.components.1849')}</th>
                    <th className="p-3 text-right">{uiText('auto.components.884')}</th>
                    <th className="p-3 text-right">{uiText('auto.components.756')}</th>
                    <th className="p-3 text-right">{uiText('auto.components.1856')}</th>
                    <th className="p-3 text-center">{uiText('auto.components.748')}</th>
                  </tr>
                </thead>
                <tbody>
                  <AnimatePresence>
                    {stocks.map((stock, i) => (
                      <React.Fragment key={stock.id}>
                      <motion.tr 
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: i * 0.03 }}
                        key={stock.id} 
                        className={`border-b border-border hover:bg-muted/30 cursor-pointer transition-colors ${selectedStock?.id === stock.id ? 'bg-primary/5' : ''}`}
                        onClick={() => handleSelectStock(stock)}
                      >
                        <td className="p-3 text-center cursor-pointer" onClick={(e) => { e.stopPropagation(); toggleRow(stock.id); }}>
                          {expandedRows.has(stock.id) ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                        </td>
                        <td className="p-3" onClick={e => e.stopPropagation()}>
                          <select 
                            className="bg-transparent border border-border rounded text-xs px-1 py-0.5 outline-none focus:border-primary cursor-pointer"
                            value={stock.priority || 'N1'}
                            onChange={(e) => handleChangePriority(stock.id, e.target.value)}
                            disabled={stock.status !== 'active'}
                          >
                            <option value="N1">N1</option>
                            <option value="N2">N2</option>
                            <option value="N3">N3</option>
                          </select>
                        </td>
                        <td className="p-3">
                          {stock.value_level === 'high' && <span className="text-red-500 text-xs border border-red-500/30 px-1 rounded bg-red-500/10">{uiText('auto.components.1837')}</span>}
                          {stock.value_level === 'medium' && <span className="text-orange-500 text-xs border border-orange-500/30 px-1 rounded bg-orange-500/10">{uiText('auto.components.1838')}</span>}
                          {stock.value_level === 'low' && <span className="text-gray-500 text-xs border border-gray-500/30 px-1 rounded bg-gray-500/10">{uiText('auto.components.1839')}</span>}
                        </td>
                        <td className="p-3">
                          <span className={`px-2 py-1 text-xs rounded-full ${stock.status === 'active' ? 'bg-green-500/20 text-green-600' : 'bg-gray-500/20 text-gray-500'}`}>
                            {stock.status === 'active' ? uiText('auto.components.1857') : uiText('auto.components.1858')}
                          </span>
                        </td>
                        <td className="p-3 font-medium">
                          {stock.name} <span className="text-muted-foreground text-xs ml-1">{stock.code}</span>
                          {stock.is_today && <span className="ml-2 text-caption bg-blue-500/10 text-blue-500 px-1 rounded border border-blue-500/30">{uiText('auto.components.1859')}</span>}
                        </td>
                        <td className="p-3 text-muted-foreground">{formatLocalDateTime(stock.locked_at)}</td>
                        <td className="p-3 text-right font-mono">
                          {editingStockId === stock.id ? (
                            <div className="flex flex-col gap-1 items-end">
                              <Input type="number" step="0.01" className="w-24 h-7 text-xs px-2" value={editForm.buyPrice} onChange={e => setEditForm(p => ({...p, buyPrice: e.target.value}))} onClick={e => e.stopPropagation()} placeholder={uiText('auto.components.1849')} />
                              <Input type="number" step="0.01" className="w-24 h-7 text-xs px-2" value={editForm.lockPrice} onChange={e => setEditForm(p => ({...p, lockPrice: e.target.value}))} onClick={e => e.stopPropagation()} placeholder={uiText('auto.components.1850')} />
                            </div>
                          ) : (
                            formatMoney(stock.buy_price)
                          )}
                        </td>
                        <td className="p-3 text-right font-mono text-muted-foreground">
                          {currentQuotes[stock.code] !== undefined ? formatMoney(currentQuotes[stock.code]) : '-'}
                        </td>
                        <td className="p-3 text-right font-mono">
                          {editingStockId === stock.id ? (
                            <Input type="number" className="w-20 h-7 text-xs px-2" value={editForm.volume} onChange={e => setEditForm(p => ({...p, volume: e.target.value}))} onClick={e => e.stopPropagation()} />
                          ) : (
                            stock.volume
                          )}
                        </td>
                        <td className="p-3 text-right font-mono">
                          {stock.status === 'unlocked' ? (
                            (() => {
                              const settledTotal = (stock.total_realized_pnl || 0) - (stock.buy_fee || 0);
                              const settledColor = settledTotal > 0 ? 'text-red-500' : (settledTotal < 0 ? 'text-green-500' : 'text-gray-500');
                              return (
                                <div className="flex flex-col items-end">
                                  <div className={settledColor}>
                                    <span className="font-bold">{settledTotal > 0 ? '+' : ''}{formatMoney(settledTotal)}</span>
                                  </div>
                                  <div className="text-xs opacity-80 text-gray-500">{uiText('auto.components.1860')}</div>
                                </div>
                              );
                            })()
                          ) : currentQuotes[stock.code] !== undefined && stock.status === 'active' ? (
                            (() => {
                              const currentPrice = currentQuotes[stock.code];
                              const floatingPnl = (currentPrice - stock.buy_price) * stock.volume;
                              const totalPnl = floatingPnl + (stock.total_realized_pnl || 0) - (stock.buy_fee || 0);
                              
                              const floatingPnlPct = stock.buy_price > 0 ? ((currentPrice - stock.buy_price) / stock.buy_price) * 100 : 0;
                              
                              const isPositiveTotal = totalPnl > 0;
                              const isNegativeTotal = totalPnl < 0;
                              const totalColorClass = isPositiveTotal ? 'text-red-500' : (isNegativeTotal ? 'text-green-500' : 'text-gray-500');

                              const isPositiveFloat = floatingPnl > 0;
                              const floatColorClass = isPositiveFloat ? 'text-red-500' : (floatingPnl < 0 ? 'text-green-500' : 'text-gray-500');

                              return (
                                <div className="flex flex-col items-end">
                                  <div className={totalColorClass}>
                                    <span className="font-bold">{isPositiveTotal ? '+' : ''}{formatMoney(totalPnl)}</span>
                                  </div>
                                  <div className={`text-xs opacity-80 ${floatColorClass}`}>
                                    {uiText('auto.components.1861')} {isPositiveFloat ? '+' : ''}{formatMoney(floatingPnl)} ({isPositiveFloat ? '+' : ''}{floatingPnlPct.toFixed(2)}%)
                                  </div>
                                </div>
                              );
                            })()
                          ) : '-'}
                        </td>
                        <td className="p-3 text-center">
                          <div className="flex items-center justify-center gap-2">
                            {editingStockId === stock.id ? (
                              <>
                                <Button variant="primary" size="sm" onClick={(e) => { e.stopPropagation(); handleEditSubmit(stock.id); }}>{uiText('auto.components.1862')}</Button>
                                <Button variant="ghost" size="sm" onClick={(e) => { e.stopPropagation(); setEditingStockId(null); }}>{uiText('auto.components.295')}</Button>
                              </>
                            ) : (
                              <>
                                {stock.status === 'active' && (
                                  <Button variant="outline" size="sm" onClick={(e) => { e.stopPropagation(); handleUnlock(stock); }}>{uiText('auto.components.1863')}</Button>
                                )}
                                <Button variant="outline" size="sm" onClick={(e) => { e.stopPropagation(); setLedgerStock(stock); setLedgerVisible(true); }}>{uiText('auto.components.1864')}</Button>
                                <Button variant="ghost" size="sm" onClick={(e) => { e.stopPropagation(); handleEditClick(stock); }}>{uiText('auto.components.1865')}</Button>
                                <Button variant="ghost" size="sm" className="text-red-500 hover:text-red-600 hover:bg-red-500/10" onClick={(e) => { e.stopPropagation(); handleDelete(stock.id); }}>{uiText('auto.components.1284')}</Button>
                              </>
                            )}
                          </div>
                        </td>
                      </motion.tr>
                      {expandedRows.has(stock.id) && (
                        <tr key={`expanded-${stock.id}`} className="bg-muted/10 border-b border-border/50">
                          <td colSpan={10} className="p-0">
                            <motion.div 
                              initial={{ height: 0, opacity: 0 }}
                              animate={{ height: 'auto', opacity: 1 }}
                              className="overflow-hidden"
                            >
                              <div className="p-4 pl-12 border-l-4 border-l-primary/30">
                                <h4 className="text-sm font-medium mb-3 flex items-center gap-2">
                                  {uiText('auto.components.1866')}
                                  {loadingTx[stock.id] && <span className="text-xs text-muted-foreground animate-pulse">{uiText('auto.components.174')}</span>}
                                </h4>
                                {!loadingTx[stock.id] && transactionsMap[stock.id] && transactionsMap[stock.id].length > 0 ? (
                                  <table className="w-full text-xs text-left bg-background rounded border border-border/40">
                                    <thead className="bg-muted/30">
                                      <tr>
                                        <th className="p-2 w-20">{uiText('auto.components.737')}</th>
                                        <th className="p-2 w-32">{uiText('auto.components.766')}</th>
                                        <th className="p-2 text-right">{uiText('auto.components.1694')}</th>
                                        <th className="p-2 text-right">{uiText('auto.components.756')}</th>
                                        <th className="p-2 text-right">{uiText('auto.components.1698')}</th>
                                        <th className="p-2 text-right">{uiText('auto.components.1867')}</th>
                                      </tr>
                                    </thead>
                                    <tbody>
                                      {transactionsMap[stock.id].map(tx => (
                                        <tr key={tx.id} className="border-t border-border/40 hover:bg-muted/20">
                                          <td className="p-2">
                                            <span className={`px-2 py-0.5 rounded-full ${tx.transaction_type === 'buy' ? 'bg-red-500/10 text-red-500' : 'bg-green-500/10 text-green-500'}`}>
                                              {tx.transaction_type === 'buy' ? uiText('auto.components.1868') : uiText('auto.components.1869')}
                                            </span>
                                          </td>
                                          <td className="p-2 text-muted-foreground">{formatLocalDateTime(tx.trade_date)}</td>
                                          <td className="p-2 text-right font-mono">{formatMoney(tx.price)}</td>
                                          <td className="p-2 text-right font-mono">{tx.volume}</td>
                                          <td className="p-2 text-right font-mono text-muted-foreground">{formatMoney(tx.fee)}</td>
                                          <td className="p-2 text-right font-mono">
                                            {tx.transaction_type === 'sell' ? (
                                              <span className={tx.realized_pnl > 0 ? 'text-red-500' : (tx.realized_pnl < 0 ? 'text-green-500' : 'text-gray-500')}>
                                                {tx.realized_pnl > 0 ? '+' : ''}{formatMoney(tx.realized_pnl)}
                                              </span>
                                            ) : '-'}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                ) : (
                                  !loadingTx[stock.id] && <div className="text-xs text-muted-foreground py-2 italic">{uiText('auto.components.1870')}</div>
                                )}
                                
                                <div className="mt-4 pt-4 border-t border-border/40">
                                  <T0SignalInsights stockCode={stock.code} />
                                </div>
                              </div>
                            </motion.div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  ))}
                  </AnimatePresence>
                  {stocks.length === 0 && !loading && (
                    <tr>
                      <td colSpan={10} className="p-12 text-center">
                        <div className="flex flex-col items-center gap-3">
                          <div className="h-12 w-12 rounded-full bg-primary/10 flex items-center justify-center text-primary text-xl">🔒</div>
                          <p className="text-muted-foreground">{uiText('auto.components.1871')}</p>
                        </div>
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </Card>
        </div>

        {/* Side Panel Drawer */}
        <AnimatePresence>
          {selectedStock && (
            <motion.div 
              initial={{ x: 400, opacity: 0 }} 
              animate={{ x: 0, opacity: 1 }} 
              exit={{ x: 400, opacity: 0 }}
              transition={{ type: 'spring', damping: 25, stiffness: 200 }}
              className="z-10 flex w-full shrink-0 flex-col gap-4 lg:w-96"
            >
              <Card className="flex-1 flex flex-col p-4 overflow-hidden shadow-2xl border-primary/20 backdrop-blur-md bg-base/80">
                <div className="flex justify-between items-center mb-4">
                  <div>
                    <h3 className="font-bold text-lg">{selectedStock.name}</h3>
                    <div className="text-xs text-muted-foreground">{uiText('auto.components.1872')} {formatMoney(selectedStock.buy_price)}</div>
                  </div>
                  <Button variant="ghost" size="sm" onClick={() => setSelectedStock(null)}>{uiText('auto.components.207')}</Button>
                </div>

                {/* Tabs */}
                <div className="flex gap-4 border-b border-border mb-4">
                  <button 
                    className={`pb-2 text-sm font-medium transition-colors relative ${activeTab === 'trends' ? 'text-primary' : 'text-muted-foreground hover:text-foreground'}`}
                    onClick={() => setActiveTab('trends')}
                  >
                    {uiText('auto.components.1873')}
                    {activeTab === 'trends' && <motion.div layoutId="activetab" className="absolute bottom-0 left-0 right-0 h-[2px] bg-primary" />}
                  </button>
                  <button 
                    className={`pb-2 text-sm font-medium transition-colors relative ${activeTab === 'logs' ? 'text-primary' : 'text-muted-foreground hover:text-foreground'}`}
                    onClick={() => setActiveTab('logs')}
                  >
                    {uiText('auto.components.1874')}
                    {activeTab === 'logs' && <motion.div layoutId="activetab" className="absolute bottom-0 left-0 right-0 h-[2px] bg-primary" />}
                  </button>
                </div>

                {loadingPanel ? (
                  <div className="flex-1 flex items-center justify-center animate-pulse bg-muted/20 rounded">{uiText('auto.components.174')}</div>
                ) : activeTab === 'trends' ? (
                  reconciliations.length > 0 ? (
                    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex-1 flex flex-col h-full overflow-hidden">
                      <div className="h-48 mb-4 border border-border/50 rounded-xl overflow-hidden bg-background">
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart data={reconciliations} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
                            <defs>
                              <linearGradient id="colorPnl" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="5%" stopColor={palette('green-05')} stopOpacity={0.3}/>
                                <stop offset="95%" stopColor={palette('green-05')} stopOpacity={0}/>
                              </linearGradient>
                            </defs>
                            <CartesianGrid strokeDasharray="3 3" opacity={0.2} vertical={false} />
                            <XAxis dataKey="record_date" tickFormatter={val => val.substring(5)} tick={{ fontSize: 10 }} />
                            <YAxis hide domain={['auto', 'auto']} />
                            <Tooltip 
                              formatter={(value: any, name: any) => [
                                name === 'cumulative_pct_chg' ? `${value}%` : formatMoney(value),
                                name === 'cumulative_pct_chg' ? '累计涨跌' : '盈亏'
                              ]}
                              labelFormatter={(label: any) => `日期: ${label}`}
                            />
                            <Area type="monotone" dataKey="cumulative_pct_chg" stroke={palette('green-05')} strokeWidth={2} fillOpacity={1} fill="url(#colorPnl)" />
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                      <div className="flex-1 overflow-auto pr-2">
                        <h4 className="text-sm font-bold text-muted-foreground mb-2">{uiText('auto.components.1875')}</h4>
                        <div className="space-y-2">
                          {reconciliations.slice().reverse().map((r, i) => (
                            <motion.div 
                              initial={{ opacity: 0, x: 20 }} 
                              animate={{ opacity: 1, x: 0 }}
                              transition={{ delay: i * 0.05 }}
                              key={r.id} 
                              className="flex justify-between items-center p-2 rounded bg-muted/30 text-xs border border-border/30 hover:border-border transition-colors"
                            >
                              <span className="text-muted-foreground">{r.record_date}</span>
                              <span className="font-mono">¥{r.close_price.toFixed(2)}</span>
                              <span className={`font-mono ${r.daily_pct_chg > 0 ? 'text-red-500' : 'text-green-500'}`}>
                                {r.daily_pct_chg > 0 ? '+' : ''}{r.daily_pct_chg.toFixed(2)}%
                              </span>
                            </motion.div>
                          ))}
                        </div>
                      </div>
                    </motion.div>
                  ) : (
                    <div className="flex-1 flex flex-col items-center justify-center text-muted-foreground text-sm">
                      <p>{uiText('auto.components.1876')}</p>
                      <p className="mt-2 opacity-60">{uiText('auto.components.1877')}</p>
                    </div>
                  )
                ) : (
                  <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex-1 overflow-auto pr-2">
                    <h4 className="text-sm font-bold text-muted-foreground mb-2">{uiText('auto.components.1878')}</h4>
                    <div className="space-y-3 relative before:absolute before:inset-0 before:ml-[11px] before:-translate-x-px md:before:mx-auto md:before:translate-x-0 before:h-full before:w-0.5 before:bg-gradient-to-b before:from-transparent before:via-border before:to-transparent">
                      {logs.map((log, i) => (
                        <motion.div 
                          initial={{ opacity: 0, y: 10 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{ delay: i * 0.1 }}
                          key={log.id} 
                          className="relative flex items-start gap-4 p-3 rounded bg-muted/20 border border-border/50 text-xs ml-6"
                        >
                          <div className="absolute -left-[28px] top-3 w-3 h-3 bg-primary/20 border-2 border-primary rounded-full z-10 bg-background" />
                          <div className="flex-1 flex flex-col gap-1">
                            <div className="flex justify-between">
                              <span className="font-bold text-foreground capitalize">{log.action}</span>
                              <span className="text-muted-foreground/60">{new Date(log.created_at).toLocaleString()}</span>
                            </div>
                            <pre className="mt-1 text-caption text-muted-foreground bg-black/5 dark:bg-white/5 p-2 rounded whitespace-pre-wrap font-mono">
                              {log.details}
                            </pre>
                          </div>
                        </motion.div>
                      ))}
                      {logs.length === 0 && <p className="text-center text-muted-foreground mt-8 ml-0">{uiText('auto.components.1879')}</p>}
                    </div>
                  </motion.div>
                )}
              </Card>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
      {/* Modals */}
      <TransactionLedgerModal 
        visible={ledgerVisible} 
        stock={ledgerStock} 
        onClose={() => setLedgerVisible(false)} 
        onSuccess={() => {
          fetchStocks();
        }}
      />
    </div>
  );
};

export default LockedStocksPanel;
