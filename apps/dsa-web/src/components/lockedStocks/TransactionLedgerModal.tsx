import React, { useEffect, useState } from 'react';
import { Modal, Form, Input, Button, Table, notification, Tag, Typography, Space } from 'antd';
import { lockedStocksApi, type LockedStock, type LockedStockTransaction } from '../../api/lockedStocks';
import { formatMoney } from '../../utils/portfolioFormat';
import { addPriceAlert, getStockPriceAlerts, removePriceAlert, type PriceAlertConfig } from '../../hooks/usePriceAlert';

const { Text } = Typography;

interface TransactionLedgerModalProps {
  visible: boolean;
  stock: LockedStock | null;
  onClose: () => void;
  onSuccess: () => void;
  /** 实时现价（用于清仓默认价与浮动盈亏展示） */
  currentPrice?: number | null;
}

export const TransactionLedgerModal: React.FC<TransactionLedgerModalProps> = ({ visible, stock, onClose, onSuccess, currentPrice }) => {
  const [transactions, setTransactions] = useState<LockedStockTransaction[]>([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [closing, setClosing] = useState(false);
  const [priceAlerts, setPriceAlerts] = useState<PriceAlertConfig[]>([]);
  const [form] = Form.useForm();
  const [alertForm] = Form.useForm();

  // 加载目标价提醒列表
  const refreshPriceAlerts = React.useCallback(() => {
    if (stock?.code) {
      setPriceAlerts(getStockPriceAlerts(stock.code));
    }
  }, [stock?.code]);

  useEffect(() => {
    if (visible && stock) {
      refreshPriceAlerts();
    }
  }, [visible, stock, refreshPriceAlerts]);

  useEffect(() => {
    if (visible && stock) {
      fetchTransactions();
      form.resetFields();
    }
  }, [visible, stock]);

  const type = Form.useWatch('transaction_type', form);
  const price = Form.useWatch('price', form);
  const volume = Form.useWatch('volume', form);

  useEffect(() => {
    if (type && price && volume) {
      const p = Number(price);
      const v = Number(volume);
      if (p > 0 && v > 0) {
        const amount = p * v;
        // 佣金：万分之2.5，最低 5 元
        const commission = Math.max(5, amount * 0.00025);
        // 过户费：十万分之一 (0.001%)
        const transferFee = amount * 0.00001;
        let totalFee = commission + transferFee;
        
        // 印花税：仅卖出收取，万分之5 (0.05%)
        if (type === 'sell') {
          const stampDuty = amount * 0.0005;
          totalFee += stampDuty;
        }
        
        form.setFieldValue('fee', totalFee.toFixed(2));
      }
    }
  }, [type, price, volume, form]);

  const fetchTransactions = async () => {
    if (!stock) return;
    setLoading(true);
    try {
      const resp = await lockedStocksApi.getTransactions(stock.id);
      if (resp.success) {
        setTransactions(resp.data);
      }
    } catch {
      notification.error({ message: '获取对账明细失败' });
    } finally {
      setLoading(false);
    }
  };

  /** 清仓卖出了结：以当前价卖出剩余全部数量（后端自动解锁） */
  const handleClosePosition = async () => {
    if (!stock || stock.volume <= 0) return;
    const sellPrice = Number((currentPrice ?? stock.lock_price).toFixed(2));
    const settledEstimate = (sellPrice - stock.buy_price) * stock.volume + (stock.total_realized_pnl || 0) - (stock.buy_fee || 0);
    Modal.confirm({
      title: `确认清仓卖出 ${stock.name} (${stock.code})？`,
      content: `将以当前价 ${sellPrice.toFixed(2)} 卖出剩余 ${stock.volume} 股，预计结算总盈亏 ${formatMoney(settledEstimate)}（已含全部费用）。卖出后该持仓自动了结并移除盯盘。`,
      okText: '确认清仓',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        setClosing(true);
        try {
          const resp = await lockedStocksApi.addTransaction(stock.id, {
            transaction_type: 'sell',
            trade_date: new Date().toISOString(),
            price: Number((currentPrice ?? stock.lock_price).toFixed(2)),
            volume: stock.volume,
            fee: 0,
            notes: '清仓卖出了结',
          });
          if (resp.success) {
            notification.success({ message: '已清仓了结', description: `${stock.name} 持仓已全部卖出并解锁。` });
            fetchTransactions();
            onSuccess();
          }
        } catch (e: any) {
          notification.error({ message: '清仓失败', description: e.response?.data?.detail || e.message });
        } finally {
          setClosing(false);
        }
      },
    });
  };

  /** 新增目标价提醒 */
  const handleAddPriceAlert = async (values: any) => {
    if (!stock) return;
    const targetPrice = Number(values.target_price);
    if (!targetPrice || targetPrice <= 0) {
      notification.error({ message: '请输入有效目标价' });
      return;
    }
    addPriceAlert({
      stockCode: stock.code,
      stockName: stock.name,
      targetPrice,
      direction: values.direction || 'above',
      note: values.note || '',
    });
    notification.success({ message: '目标价提醒已设置', description: `${stock.name} ${targetPrice.toFixed(2)} 元（${values.direction === 'below' ? '下穿' : '上穿'}触发），到价自动推送。` });
    alertForm.resetFields();
    refreshPriceAlerts();
  };

  const handleAddTransaction = async (values: any) => {
    if (!stock) return;
    setSubmitting(true);
    try {
      const resp = await lockedStocksApi.addTransaction(stock.id, {
        transaction_type: values.transaction_type,
        trade_date: new Date().toISOString(), // Use current time for quick entry
        price: Number(values.price),
        volume: Number(values.volume),
        fee: Number(values.fee || 0),
        notes: values.notes || ''
      });
      if (resp.success) {
        notification.success({ message: '交易已记录' });
        form.resetFields();
        fetchTransactions();
        onSuccess(); // Refresh parent stock list
      }
    } catch (e: any) {
      notification.error({ message: '添加交易失败', description: e.response?.data?.detail || e.message });
    } finally {
      setSubmitting(false);
    }
  };

  const columns = [
    { title: '时间', dataIndex: 'trade_date', render: (val: string) => new Date(val).toLocaleString() },
    { title: '类型', dataIndex: 'transaction_type', render: (val: string) => val === 'buy' ? <Tag color="red">买入(做多)</Tag> : <Tag color="green">卖出(平仓)</Tag> },
    { title: '价格', dataIndex: 'price', render: (val: number) => formatMoney(val) },
    { title: '数量', dataIndex: 'volume' },
    { title: '手续费', dataIndex: 'fee', render: (val: number) => formatMoney(val) },
    { title: '已实现盈亏', dataIndex: 'realized_pnl', render: (val: number, rec: any) => rec.transaction_type === 'sell' ? (
        <span className={val > 0 ? 'text-red-500' : (val < 0 ? 'text-green-500' : 'text-gray-500')}>
            {val > 0 ? '+' : ''}{formatMoney(val)}
        </span>
    ) : '-' },
    { title: '备注', dataIndex: 'notes' },
  ];

  return (
    <Modal
      title={`${stock?.name} (${stock?.code}) - T0多段式对账明细`}
      open={visible}
      onCancel={onClose}
      footer={null}
      width={900}
    >
      <div className="mb-4 p-3 bg-muted/20 rounded flex flex-wrap items-center gap-x-6 gap-y-2">
        <div><Text type="secondary">现价：</Text><Text strong>{currentPrice != null ? formatMoney(currentPrice) : '--'}</Text></div>
        <div><Text type="secondary">当前持仓量：</Text><Text strong>{stock?.volume}</Text></div>
        <div><Text type="secondary">当前持仓均价：</Text><Text strong>{formatMoney(stock?.buy_price || 0)}</Text></div>
        {currentPrice != null && stock?.buy_price ? (
          (() => {
            const profitPct = ((currentPrice - stock.buy_price) / stock.buy_price) * 100;
            return (
              <div>
                <Text type="secondary">浮动盈亏：</Text>
                <Text strong className={profitPct >= 0 ? 'text-red-500' : 'text-green-500'}>
                  {profitPct >= 0 ? '+' : ''}{profitPct.toFixed(2)}%
                </Text>
              </div>
            );
          })()
        ) : null}
        <div><Text type="secondary">累计手续费：</Text><Text strong>{formatMoney(stock?.total_fee || 0)}</Text></div>
        <div><Text type="secondary">累计已实现盈亏：</Text><Text strong className={stock?.total_realized_pnl && stock.total_realized_pnl > 0 ? 'text-red-500' : (stock?.total_realized_pnl && stock.total_realized_pnl < 0 ? 'text-green-500' : '')}>{formatMoney(stock?.total_realized_pnl || 0)}</Text></div>
        {(() => {
          const realized = stock?.total_realized_pnl || 0;
          const buyFee = stock?.buy_fee || 0;
          if (stock?.status === 'unlocked') {
            const settledTotal = realized - buyFee;
            return (
              <div>
                <Text type="secondary">结算总盈亏（含费用）：</Text>
                <Text strong className={settledTotal > 0 ? 'text-red-500' : (settledTotal < 0 ? 'text-green-500' : '')}>
                  {settledTotal > 0 ? '+' : ''}{formatMoney(settledTotal)}
                </Text>
              </div>
            );
          }
          if (currentPrice != null && stock?.buy_price) {
            const floatingValue = (currentPrice - stock.buy_price) * (stock?.volume || 0);
            const total = floatingValue + realized - buyFee;
            return (
              <div>
                <Text type="secondary">综合盈亏（含费用）：</Text>
                <Text strong className={total > 0 ? 'text-red-500' : (total < 0 ? 'text-green-500' : '')}>
                  {total > 0 ? '+' : ''}{formatMoney(total)}
                </Text>
              </div>
            );
          }
          return null;
        })()}
        <div className="ml-auto">
          <Button danger onClick={handleClosePosition} loading={closing} disabled={!stock || stock.volume <= 0}>
            清仓卖出了结
          </Button>
        </div>
      </div>

      {/* 目标价提醒 */}
      <div className="mb-4 rounded border border-border p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-sm font-semibold">🎯 目标价提醒</span>
          <span className="text-xs text-muted-text">到价后浏览器推送提醒（单次触发）</span>
        </div>
        <Form form={alertForm} layout="inline" onFinish={handleAddPriceAlert} className="mb-2">
          <Form.Item name="direction" initialValue="above">
            <select className="h-8 rounded border border-border px-2 text-sm bg-background text-foreground outline-none">
              <option value="above">上穿提醒（看涨）</option>
              <option value="below">下穿提醒（风控）</option>
            </select>
          </Form.Item>
          <Form.Item name="target_price" rules={[{ required: true, message: '目标价' }]}>
            <Input type="number" step="0.01" placeholder={`目标价（现价 ${currentPrice != null ? currentPrice.toFixed(2) : '--'}）`} className="w-36" />
          </Form.Item>
          <Form.Item name="note">
            <Input placeholder="备注（可选）" className="w-40" />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" size="small">添加提醒</Button>
          </Form.Item>
        </Form>
        {priceAlerts.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {priceAlerts.map((a) => (
              <span key={a.id} className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-xs">
                <span className={a.direction === 'above' ? 'text-red-500' : 'text-emerald-500'}>
                  {a.direction === 'above' ? '上穿' : '下穿'} {a.targetPrice.toFixed(2)}
                </span>
                {a.note ? <span className="text-muted-text">· {a.note}</span> : null}
                <button
                  type="button"
                  onClick={() => { removePriceAlert(a.id); refreshPriceAlerts(); }}
                  className="ml-0.5 text-muted-text hover:text-danger transition-colors"
                  title="删除提醒"
                >
                  ✕
                </button>
              </span>
            ))}
          </div>
        ) : (
          <p className="text-xs text-muted-text/70">暂未设置目标价提醒</p>
        )}
      </div>
      
      <Form form={form} layout="vertical" onFinish={handleAddTransaction} className="mb-4 p-3 border border-border rounded bg-muted/10">
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-3 items-end">
          <Form.Item name="transaction_type" label="操作类型" rules={[{ required: true, message: '选择操作' }]} className="mb-0">
            <select className="w-full h-8 rounded border border-border px-2 text-sm bg-background text-foreground outline-none">
              <option value="">请选择</option>
              <option value="buy">买入 (做多)</option>
              <option value="sell">卖出 (平仓)</option>
            </select>
          </Form.Item>
          <Form.Item name="price" label="成交价格" rules={[{ required: true, message: '价格' }]} className="mb-0">
            <Input type="number" step="0.01" placeholder="价格" className="w-full h-8" />
          </Form.Item>
          <Form.Item name="volume" label="成交数量" rules={[{ required: true, message: '数量' }]} className="mb-0">
            <Space.Compact className="w-full">
              <Input type="number" placeholder="数量" className="w-full h-8" />
              <Button onClick={() => form.setFieldValue('volume', stock?.volume || 0)} className="h-8 px-2 text-xs">全仓</Button>
            </Space.Compact>
          </Form.Item>
          <Form.Item name="fee" label="预估手续费" className="mb-0">
            <Input type="number" step="0.01" placeholder="手续费" className="w-full h-8" />
          </Form.Item>
          <Form.Item name="notes" label="交易备注" className="mb-0">
            <Input placeholder="选填" className="w-full h-8" />
          </Form.Item>
          <Form.Item className="mb-0">
            <Button type="primary" htmlType="submit" loading={submitting} className="w-full h-8">
              记录流水
            </Button>
          </Form.Item>
        </div>
      </Form>

      <Table 
        dataSource={transactions} 
        columns={columns} 
        rowKey="id" 
        loading={loading}
        pagination={{ pageSize: 10 }}
        size="small"
      />
    </Modal>
  );
};
