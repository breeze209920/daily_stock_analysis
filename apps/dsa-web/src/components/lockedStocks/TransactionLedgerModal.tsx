import React, { useCallback, useEffect, useState } from 'react';
import { Modal, Form, Input, Button, Table, notification, Tag, Typography, Space } from '../common';
import { lockedStocksApi, type LockedStock, type LockedStockTransaction } from '../../api/lockedStocks';
import { calcTradeFee, formatMoney } from '../../utils/portfolioFormat';
import { formatLocalDateTime } from '../../utils/format';
import { addPriceAlert, getStockPriceAlerts, removePriceAlert, type PriceAlertConfig } from '../../hooks/usePriceAlert';
import { useT0Store } from '../../stores/t0Store';
import { uiText } from '../../i18n/translate';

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

  const fetchTransactions = useCallback(async () => {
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
  }, [stock]);

  useEffect(() => {
    if (visible && stock) {
      fetchTransactions();
      form.resetFields();
    }
  }, [visible, stock, fetchTransactions, form]);

  const type = Form.useWatch('transaction_type', form);
  const price = Form.useWatch('price', form);
  const volume = Form.useWatch('volume', form);

  useEffect(() => {
    if (type && price && volume) {
      const p = Number(price);
      const v = Number(volume);
      if (p > 0 && v > 0) {
        form.setFieldValue('fee', calcTradeFee(type as 'buy' | 'sell', p, v).toFixed(2));
      }
    }
  }, [type, price, volume, form]);

  /** 清仓卖出了结：以当前价卖出剩余全部数量（后端自动解锁） */
  const handleClosePosition = async () => {
    if (!stock || stock.volume <= 0) return;
    const sellPrice = Number((currentPrice ?? stock.lock_price).toFixed(2));
    const settledEstimate = (sellPrice - stock.buy_price) * stock.volume + (stock.total_realized_pnl || 0) - (stock.buy_fee || 0);
    Modal.confirm?.({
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
            useT0Store.getState().removeT0(stock.code);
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
    { title: '时间', dataIndex: 'trade_date', render: (val: string) => formatLocalDateTime(val) },
    { title: '类型', dataIndex: 'transaction_type', render: (val: string) => val === 'buy' ? <Tag color="red">{uiText('auto.components.1670')}</Tag> : <Tag color="green">{uiText('auto.components.1671')}</Tag> },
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
        <div><Text type="secondary">{uiText('auto.components.1651')}</Text><Text strong>{currentPrice != null ? formatMoney(currentPrice) : '--'}</Text></div>
        <div><Text type="secondary">{uiText('auto.components.1672')}</Text><Text strong>{stock?.volume}</Text></div>
        <div><Text type="secondary">{uiText('auto.components.1673')}</Text><Text strong>{formatMoney(stock?.buy_price || 0)}</Text></div>
        {currentPrice != null && stock?.buy_price ? (
          (() => {
            const profitPct = ((currentPrice - stock.buy_price) / stock.buy_price) * 100;
            return (
              <div>
                <Text type="secondary">{uiText('auto.components.1654')}</Text>
                <Text strong className={profitPct >= 0 ? 'text-red-500' : 'text-green-500'}>
                  {profitPct >= 0 ? '+' : ''}{profitPct.toFixed(2)}%
                </Text>
              </div>
            );
          })()
        ) : null}
        <div><Text type="secondary">{uiText('auto.components.1674')}</Text><Text strong>{formatMoney(stock?.total_fee || 0)}</Text></div>
        <div><Text type="secondary">{uiText('auto.components.1675')}</Text><Text strong className={stock?.total_realized_pnl && stock.total_realized_pnl > 0 ? 'text-red-500' : (stock?.total_realized_pnl && stock.total_realized_pnl < 0 ? 'text-green-500' : '')}>{formatMoney(stock?.total_realized_pnl || 0)}</Text></div>
        {(() => {
          const realized = stock?.total_realized_pnl || 0;
          const buyFee = stock?.buy_fee || 0;
          if (stock?.status === 'unlocked') {
            const settledTotal = realized - buyFee;
            return (
              <div>
                <Text type="secondary">{uiText('auto.components.1676')}</Text>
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
                <Text type="secondary">{uiText('auto.components.1677')}</Text>
                <Text strong className={total > 0 ? 'text-red-500' : (total < 0 ? 'text-green-500' : '')}>
                  {total > 0 ? '+' : ''}{formatMoney(total)}
                </Text>
              </div>
            );
          }
          return null;
        })()}
        <div className="ml-auto">
          <Button variant="danger" onClick={handleClosePosition} isLoading={closing} disabled={!stock || stock.volume <= 0}>
            {uiText('auto.components.1678')}
          </Button>
        </div>
      </div>

      {/* 目标价提醒 */}
      <div className="mb-4 rounded border border-border p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-sm font-semibold">{uiText('auto.components.1679')}</span>
          <span className="text-xs text-muted-text">{uiText('auto.components.1680')}</span>
        </div>
        <Form form={alertForm} layout="inline" onFinish={handleAddPriceAlert} className="mb-2">
          <Form.Item name="direction" initialValue="above">
            <select className="h-8 rounded border border-border px-2 text-sm bg-background text-foreground outline-none">
              <option value="above">{uiText('auto.components.1681')}</option>
              <option value="below">{uiText('auto.components.1682')}</option>
            </select>
          </Form.Item>
          <Form.Item name="target_price" rules={[{ required: true, message: '目标价' }]}>
            <Input type="number" step="0.01" placeholder={`目标价（现价 ${currentPrice != null ? currentPrice.toFixed(2) : '--'}）`} className="w-36" />
          </Form.Item>
          <Form.Item name="note">
            <Input placeholder={uiText('auto.components.1683')} className="w-40" />
          </Form.Item>
          <Form.Item>
            <Button variant="primary" type="submit" size="sm">{uiText('auto.components.1684')}</Button>
          </Form.Item>
        </Form>
        {priceAlerts.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {priceAlerts.map((a) => (
              <span key={a.id} className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-xs">
                <span className={a.direction === 'above' ? 'text-red-500' : 'text-emerald-500'}>
                  {a.direction === 'above' ? uiText('auto.components.1685') : uiText('auto.components.1686')} {a.targetPrice.toFixed(2)}
                </span>
                {a.note ? <span className="text-muted-text">· {a.note}</span> : null}
                <button
                  type="button"
                  onClick={() => { removePriceAlert(a.id); refreshPriceAlerts(); }}
                  className="ml-0.5 text-muted-text hover:text-danger transition-colors"
                  title={uiText('auto.components.1687')}
                >
                  ✕
                </button>
              </span>
            ))}
          </div>
        ) : (
          <p className="text-xs text-muted-text/70">{uiText('auto.components.1688')}</p>
        )}
      </div>
      
      <Form form={form} layout="vertical" onFinish={handleAddTransaction} className="mb-4 p-3 border border-border rounded bg-muted/10">
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-3 items-end">
          <Form.Item name="transaction_type" label={uiText('auto.components.1689')} rules={[{ required: true, message: '选择操作' }]} className="mb-0">
            <select className="w-full h-8 rounded border border-border px-2 text-sm bg-background text-foreground outline-none">
              <option value="">{uiText('auto.components.1690')}</option>
              <option value="buy">{uiText('auto.components.1691')}</option>
              <option value="sell">{uiText('auto.components.1692')}</option>
            </select>
          </Form.Item>
          <Form.Item name="price" label={uiText('auto.components.1693')} rules={[{ required: true, message: '价格' }]} className="mb-0">
            <Input type="number" step="0.01" placeholder={uiText('auto.components.1694')} className="w-full h-8" />
          </Form.Item>
          <Form.Item name="volume" label={uiText('auto.components.1695')} rules={[{ required: true, message: '数量' }]} className="mb-0">
            <Space.Compact className="w-full">
              <Input type="number" placeholder={uiText('auto.components.756')} className="w-full h-8" />
              <Button onClick={() => form.setFieldValue('volume', stock?.volume || 0)} className="h-8 px-2 text-xs">{uiText('auto.components.1696')}</Button>
            </Space.Compact>
          </Form.Item>
          <Form.Item name="fee" label={uiText('auto.components.1697')} className="mb-0">
            <Input type="number" step="0.01" placeholder={uiText('auto.components.1698')} className="w-full h-8" />
          </Form.Item>
          <Form.Item name="notes" label={uiText('auto.components.1699')} className="mb-0">
            <Input placeholder={uiText('auto.components.1700')} className="w-full h-8" />
          </Form.Item>
          <Form.Item className="mb-0">
            <Button variant="primary" type="submit" isLoading={submitting} className="w-full h-8">
              {uiText('auto.components.1701')}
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
        size="sm"
      />
    </Modal>
  );
};
