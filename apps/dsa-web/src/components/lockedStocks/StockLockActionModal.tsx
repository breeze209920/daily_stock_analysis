import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Form, Input, InputNumber, Modal, notification, Radio, Spin, Tag, Typography } from '../common';
import { lockedStocksApi, type LockedStock } from '../../api/lockedStocks';
import { watchlistApi } from '../../api/watchlist';
import { useT0Store } from '../../stores/t0Store';
import { bootstrapHoldingWatch } from '../../utils/holdingBootstrap';
import { calcTradeFee, formatMoney } from '../../utils/portfolioFormat';
import { uiText } from '../../i18n/translate';

const { Text } = Typography;

interface StockLockActionModalProps {
  visible: boolean;
  /** 个股来源为已知代码；持仓模块「新增持仓」传空串并在表单内录入 */
  stockCode: string;
  stockName: string;
  /** 实时现价：未锁定作默认买入价，已锁定作默认补仓/清仓价 */
  currentPrice?: number | null;
  onClose: () => void;
  /** 锁定状态变化后通知外部刷新（个股栏持仓详情等） */
  onChanged: () => void;
  /**
   * 手动录入模式（持仓模块「新增持仓」路口）：无预设代码时展示代码/名称输入框，
   * 提交仍走 lockedStocksApi.lockStock —— 与个股「标记已买入」完全同一个接口与落库。
   * 默认 false，既有调用点（个股栏/紧张图/盯盘页）行为不变。
   */
  allowManualEntry?: boolean;
}

type Phase = 'checking' | 'lock' | 'manage';

export const StockLockActionModal: React.FC<StockLockActionModalProps> = ({
  visible,
  stockCode,
  stockName,
  currentPrice,
  onClose,
  onChanged,
  allowManualEntry = false,
}) => {
  const [phase, setPhase] = useState<Phase>('checking');
  const [lockedStock, setLockedStock] = useState<LockedStock | null>(null);
  const [action, setAction] = useState<'add' | 'close' | null>(null);
  const [category, setCategory] = useState<'buy' | 'watch'>('buy');
  const [submitting, setSubmitting] = useState(false);
  /** 读取锁定状态失败（超时/网络/鉴权）：已降级为录入表单，需显式告知用户 */
  const [readFailed, setReadFailed] = useState(false);
  const [lockForm] = Form.useForm();
  const [opForm] = Form.useForm();
  // 现价快照：弹窗打开期间实时价刷新不重置用户已填内容
  const priceRef = useRef<number | null>(currentPrice ?? null);
  priceRef.current = currentPrice ?? null;

  const refreshLocked = useCallback(() => {
    if (!visible) return;
    // 手动录入模式且无预设代码：无需读取锁定状态，直接进入录入表单
    if (!stockCode && allowManualEntry) {
      setLockedStock(null);
      setPhase('lock');
      setCategory('buy');
      setReadFailed(false);
      lockForm.setFieldsValue({ buy_price: priceRef.current && priceRef.current > 0 ? priceRef.current : undefined, volume: 100 });
      return;
    }
    if (!stockCode) return;
    setPhase('checking');
    setCategory('buy');
    setReadFailed(false);
    lockedStocksApi.getLockedStocks('active')
      .then((res) => {
        const hit = res.success && res.data ? res.data.find((s) => s.code === stockCode) : undefined;
        setLockedStock(hit ?? null);
        setPhase(hit ? 'manage' : 'lock');
        const defaultPrice = priceRef.current && priceRef.current > 0 ? priceRef.current : (hit?.buy_price || hit?.lock_price || 0);
        if (!hit) {
          lockForm.setFieldsValue({ buy_price: defaultPrice || undefined, volume: 100 });
        } else {
          setAction(null);
          opForm.setFieldsValue({ price: defaultPrice || undefined, volume: undefined });
        }
      })
      .catch(() => {
        // 读取失败按未锁定走录入表单，提交仍由后端校验
        setReadFailed(true);
        setLockedStock(null);
        setPhase('lock');
        lockForm.setFieldsValue({
          buy_price: priceRef.current && priceRef.current > 0 ? priceRef.current : undefined,
          volume: 100,
        });
      });
  }, [visible, stockCode, allowManualEntry, lockForm, opForm]);

  useEffect(() => {
    if (visible && (stockCode || allowManualEntry)) {
      refreshLocked();
    }
  }, [visible, stockCode, allowManualEntry, refreshLocked]);

  const handleLockSubmit = async (values: { buy_price?: number; volume?: number; stock_code?: string; stock_name?: string }) => {
    const price = Number(values.buy_price);
    const volume = Number(values.volume);
    // 手动录入模式用表单里的代码/名称；个股来源沿用 props（不暴露给用户改，避免口径分裂）
    const manualCode = allowManualEntry ? String(values.stock_code ?? '').trim() : '';
    const manualName = allowManualEntry ? String(values.stock_name ?? '').trim() : '';
    const effectiveCode = manualCode || stockCode;
    const effectiveName = manualName || stockName || effectiveCode;
    if (!effectiveCode) {
      notification.error({ message: '请输入股票代码' });
      return;
    }
    if (!(price > 0) || !(volume > 0)) {
      notification.error({ message: '请输入真实的买入价格与股数' });
      return;
    }
    setSubmitting(true);
    try {
      await lockedStocksApi.lockStock({
        code: effectiveCode,
        name: effectiveName,
        buy_price: price,
        lock_price: price,
        volume,
        priority: 'N1',
        is_today: true,
      });
      // 盯盘数据初始化：自选/T+0 + 止盈止损规则 + 真实账户记账（全部 best-effort，失败不回滚锁定）
      await watchlistApi.upsert({ symbol: effectiveCode, level: 'special' });
      useT0Store.getState().ensureT0(effectiveCode);
      const bootstrap = await bootstrapHoldingWatch({
        code: effectiveCode,
        name: effectiveName,
        buyPrice: price,
        volume,
      });
      const risks: string[] = [];
      if (bootstrap.stopRuleCreated) risks.push('默认止损 -5%');
      if (bootstrap.takeRuleCreated) risks.push('止盈 +10%');
      if (bootstrap.portfolioTraded) risks.push('已同步真实账户记账');
      notification.success({
        message: '已锁定（记录买入）',
        description: risks.length
          ? `${effectiveName} 以 ${price.toFixed(2)} 元买入 ${volume} 股，已加入持仓盯盘：${risks.join('、')}。`
          : `${effectiveName} 以 ${price.toFixed(2)} 元买入 ${volume} 股，已加入持仓盯盘：实时涨跌、做T信号与止盈止损风控预警自动开启。`,
      });
      onChanged();
      onClose();
    } catch (e: any) {
      notification.error({ message: '锁定失败', description: e.response?.data?.detail || e.message || '未知错误' });
    } finally {
      setSubmitting(false);
    }
  };

  const handleWatchSubmit = async () => {
    setSubmitting(true);
    try {
      useT0Store.getState().ensureT0(stockCode);
      notification.success({
        message: '已加入 T+0 窗观望',
        description: `${stockName} 已加入 T+0 实时监控矩阵，时时动态观察涨跌并接收做T/涨跌提醒（未记录买入）。`,
      });
      onChanged();
      onClose();
    } catch (e: any) {
      notification.error({ message: '加入 T+0 窗失败', description: e?.message || '未知错误' });
    } finally {
      setSubmitting(false);
    }
  };

  const handleAddMore = async (values: { price?: number; volume?: number }) => {
    if (!lockedStock) return;
    const price = Number(values.price);
    const volume = Number(values.volume);
    if (!(price > 0) || !(volume > 0)) {
      notification.error({ message: '请输入真实的补仓价格与股数' });
      return;
    }
    setSubmitting(true);
    try {
      const resp = await lockedStocksApi.addTransaction(lockedStock.id, {
        transaction_type: 'buy',
        trade_date: new Date().toISOString(),
        price,
        volume,
        fee: Number(calcTradeFee('buy', price, volume).toFixed(2)),
        notes: '个股栏补仓',
      });
      if (resp.success) {
        notification.success({
          message: '已补仓',
          description: `${stockName} 以 ${price.toFixed(2)} 元补仓 ${volume} 股，持仓成本已更新。`,
        });
        onChanged();
        refreshLocked();
      }
    } catch (e: any) {
      notification.error({ message: '补仓失败', description: e.response?.data?.detail || e.message });
    } finally {
      setSubmitting(false);
    }
  };

  const handleCloseAll = async (values: { price?: number }) => {
    if (!lockedStock) return;
    const settlePrice = Number(values.price);
    if (!(settlePrice > 0)) {
      notification.error({ message: '请输入真实的清仓价格' });
      return;
    }
    const remainingPnl = (settlePrice - lockedStock.buy_price) * lockedStock.volume;
    const estimatedTotal = remainingPnl + (lockedStock.total_realized_pnl || 0) - (lockedStock.buy_fee || 0);
    Modal.confirm?.({
      title: `确认清仓 ${stockName} (${stockCode})？`,
      content: `将以 ${settlePrice.toFixed(2)} 元结算剩余 ${lockedStock.volume} 股，预计结算总盈亏 ${formatMoney(estimatedTotal)}（已含费用）。清仓后该持仓了结并退出盯盘。`,
      okText: '确认清仓',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        setSubmitting(true);
        try {
          const resp = await lockedStocksApi.unlockStock(lockedStock.id, settlePrice);
          if (resp.success) {
            useT0Store.getState().removeT0(stockCode);
            notification.success({ message: '已清仓解锁', description: `${stockName} 持仓已全部卖出并了结。` });
            onChanged();
            onClose();
          }
        } catch (e: any) {
          notification.error({ message: '清仓失败', description: e.response?.data?.detail || e.message });
        } finally {
          setSubmitting(false);
        }
      },
    });
  };

  const defaultPrice = priceRef.current && priceRef.current > 0 ? priceRef.current : 0;

  return (
    <Modal
      title={
        lockedStock
          ? `${stockName} (${stockCode}) - 持仓管理`
          : allowManualEntry && !stockCode
            ? '新增持仓（记录买入）'
            : `记录买入（锁定） ${stockName} (${stockCode})`
      }
      open={visible}
      onCancel={onClose}
      footer={null}
      width={520}
    >
      {phase === 'checking' && (
        <div className="py-8 flex flex-col items-center gap-2">
          <Spin />
          <Text type="secondary">{uiText('auto.components.1637')}</Text>
        </div>
      )}

      {phase === 'lock' && readFailed && (
        <Text type="warning" className="block mb-3">
          {uiText('auto.components.2733')}
        </Text>
      )}

      {phase === 'lock' && (
        <div className="mb-4">
          <div className="mb-2 text-sm font-semibold">{uiText('auto.components.1638')}</div>
          <Radio.Group
            value={category}
            onChange={(e: { target: { value: 'buy' | 'watch' } }) => setCategory(e.target.value)}
            optionType="button"
            buttonStyle="solid"
            className="flex"
          >
            <Radio.Button value="buy" className="flex-1 text-center">{uiText('auto.components.1639')}</Radio.Button>
            <Radio.Button value="watch" className="flex-1 text-center">{uiText('auto.components.1640')}</Radio.Button>
          </Radio.Group>
        </div>
      )}
      {phase === 'lock' && category === 'buy' && (
        <Form form={lockForm} layout="vertical" onFinish={handleLockSubmit}>
          <div className="mb-3 text-sm text-muted-text">
            {uiText('auto.components.1641')}
          </div>
          {/* 手动录入模式（持仓模块「新增持仓」）：无预设代码时先录入代码与名称，再走同一 lockStock 接口 */}
          {allowManualEntry && !stockCode ? (
            <div className="grid grid-cols-2 gap-3">
              <Form.Item name="stock_code" label="股票代码" rules={[{ required: true, message: '请输入股票代码' }]}>
                <Input placeholder="如 688112" />
              </Form.Item>
              <Form.Item name="stock_name" label="股票名称（可选）">
                <Input placeholder="如 黑鸭科技" />
              </Form.Item>
            </div>
          ) : null}
          <Form.Item name="buy_price" label={uiText('auto.components.1642')} rules={[{ required: true, message: '请输入买入价格' }]}>
            <InputNumber min={0.01} precision={2} style={{ width: '100%' }} placeholder={uiText('auto.components.1643')} />
          </Form.Item>
          <Form.Item name="volume" label={uiText('auto.components.1644')} rules={[{ required: true, message: '请输入买入股数' }]}>
            <InputNumber min={1} precision={0} style={{ width: '100%' }} placeholder={uiText('auto.components.1645')} />
          </Form.Item>
          {defaultPrice > 0 && (
            <div className="mb-3 text-xs text-muted-text">{uiText('auto.components.1646')}{formatMoney(defaultPrice)}{uiText('auto.components.1647')}</div>
          )}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>{uiText('auto.components.295')}</Button>
            <Button variant="primary" type="submit" isLoading={submitting}>{uiText('auto.components.1648')}</Button>
          </div>
        </Form>
      )}

      {phase === 'lock' && category === 'watch' && (
        <div className="flex flex-col gap-3">
          <div className="p-3 bg-muted/10 rounded text-sm text-muted-text">
            {uiText('auto.components.1649')}
          </div>
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>{uiText('auto.components.295')}</Button>
            <Button variant="primary" type="submit" isLoading={submitting} onClick={() => void handleWatchSubmit()}>
              {uiText('auto.components.1650')}
            </Button>
          </div>
        </div>
      )}

      {phase === 'manage' && lockedStock && (
        <div className="flex flex-col gap-3">
          <div className="p-3 bg-muted/20 rounded flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
            <div>
              <Text type="secondary">{uiText('auto.components.1651')}</Text>
              <Text strong>{defaultPrice > 0 ? formatMoney(defaultPrice) : '--'}</Text>
            </div>
            <div>
              <Text type="secondary">{uiText('auto.components.1652')}</Text>
              <Text strong>{lockedStock.volume} {uiText('auto.components.40')}</Text>
            </div>
            <div>
              <Text type="secondary">{uiText('auto.components.1653')}</Text>
              <Text strong>{formatMoney(lockedStock.buy_price || 0)}</Text>
            </div>
            <div>
              <Text type="secondary">{uiText('auto.components.1654')}</Text>
              {(() => {
                const profitPct = defaultPrice > 0 && lockedStock.buy_price > 0
                  ? ((defaultPrice - lockedStock.buy_price) / lockedStock.buy_price) * 100
                  : 0;
                return (
                  <Text strong className={profitPct >= 0 ? 'text-red-500' : 'text-green-500'}>
                    {profitPct >= 0 ? '+' : ''}{profitPct.toFixed(2)}%
                  </Text>
                );
              })()}
            </div>
            <Tag color="gold">{uiText('auto.components.1655')}</Tag>
          </div>

          <div className="flex gap-2">
            <Button
              variant={action === 'add' ? 'primary' : 'secondary'}
              className={action === 'add' ? 'bg-amber-500 border-amber-500' : ''}
              onClick={() => setAction(action === 'add' ? null : 'add')}
            >
              {uiText('auto.components.1656')}
            </Button>
            <Button
              danger={action === 'close'}
              variant={action === 'close' ? 'primary' : 'secondary'}
              onClick={() => setAction(action === 'close' ? null : 'close')}
            >
              {uiText('auto.components.1657')}
            </Button>
          </div>

          {action === 'add' && (
            <Form form={opForm} layout="inline" onFinish={handleAddMore} className="p-3 bg-muted/10 rounded flex flex-wrap gap-2">
              <Form.Item name="price" label={uiText('auto.components.1658')} rules={[{ required: true, message: '请输入补仓价格' }]}>
                <InputNumber min={0.01} precision={2} placeholder={uiText('auto.components.1659')} style={{ width: 130 }} />
              </Form.Item>
              <Form.Item name="volume" label={uiText('auto.components.1660')} rules={[{ required: true, message: '请输入补仓股数' }]}>
                <InputNumber min={1} precision={0} placeholder={uiText('auto.components.1661')} style={{ width: 110 }} />
              </Form.Item>
              <Button variant="primary" type="submit" isLoading={submitting} className="bg-amber-500 border-amber-500">
                {uiText('auto.components.1662')}
              </Button>
            </Form>
          )}

          {action === 'close' && (
            <Form form={opForm} layout="inline" onFinish={handleCloseAll} className="p-3 bg-muted/10 rounded flex flex-wrap gap-2">
              <Form.Item name="price" label={uiText('auto.components.1663')} rules={[{ required: true, message: '请输入清仓价格' }]}>
                <InputNumber min={0.01} precision={2} placeholder={uiText('auto.components.1659')} style={{ width: 130 }} />
              </Form.Item>
              <Button variant="danger" type="submit" isLoading={submitting}>
                {uiText('auto.components.1664')}
              </Button>
            </Form>
          )}
        </div>
      )}
    </Modal>
  );
};
