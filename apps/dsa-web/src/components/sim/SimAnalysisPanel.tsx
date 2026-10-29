import type React from 'react';
import { useMemo, useState } from 'react';
import { Compass, FlaskConical, Search, ShieldCheck, Target } from 'lucide-react';
import { simApi } from '../../api/sim';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Select } from '../common/Select';
import { Tag } from '../common/Tag';
import { formatNumber } from '../../utils/format';
import { withModelEstimate } from '../../utils/modelEstimate';
import type { SimAnalysis } from '../../types/sim';
import { DataTable, pnlClass, Row, Cell, SimMetricStrip, SimSection } from './shared';
import { uiText } from '../../i18n/translate';

interface SimAnalysisPanelProps {
  accountId: number | null;
  onChanged: () => Promise<void> | void;
}

export const SimAnalysisPanel: React.FC<SimAnalysisPanelProps> = ({ accountId, onChanged }) => {
  const [symbol, setSymbol] = useState('600519');
  const [analysis, setAnalysis] = useState<SimAnalysis | null>(null);
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [quantity, setQuantity] = useState('100');
  const [pendingOrder, setPendingOrder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const runAnalysis = async () => {
    if (!symbol.trim()) {
      setError('请填写标的代码');
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setAnalysis(await simApi.analyze(symbol.trim()));
    } catch (err) {
      setError(err instanceof Error ? err.message : '分析失败');
    } finally {
      setBusy(false);
    }
  };

  const placeOrder = async () => {
    if (!accountId || !analysis) return;
    const qty = Number(quantity);
    if (!Number.isFinite(qty) || qty <= 0) {
      setError('数量必须大于 0');
      setPendingOrder(false);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const order = await simApi.createOrder(accountId, {
        symbol: analysis.symbol,
        side,
        quantity: qty,
        orderType: 'market',
        reason: `依据量化分析：${analysis.bias}（评分 ${analysis.score}）`,
        note: '分析面板下单',
      });
      setNotice(
        order.status === 'filled'
          ? `已成交：${order.symbol} ${order.quantityFilled} 股 @ ${formatNumber(order.avgFillPrice)}`
          : `已提交委托（${order.status}）`,
      );
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '下单失败');
    } finally {
      setBusy(false);
      setPendingOrder(false);
    }
  };

  const indicators = useMemo(() => analysis?.indicators ?? {}, [analysis?.indicators]);
  const prediction = useMemo(() => analysis?.prediction ?? {}, [analysis?.prediction]);
  const upProbability = prediction.upProbability ?? null;
  const calibrationConfidence = prediction.confidence ?? upProbability;
  const reference = useMemo(() => {
    if (!analysis?.available) return null;
    const price = Number(analysis.price ?? analysis.lastClose ?? 0);
    if (!Number.isFinite(price) || price <= 0) return null;
    const ma5 = Number(indicators.ma5 ?? price);
    const ma20 = Number(indicators.ma20 ?? price * 0.97);
    const atr = Number(indicators.atr14 ?? price * 0.025);
    const buyLow = Math.min(ma20, price * 0.99);
    const buyHigh = Math.max(ma5, price * 1.01);
    const stopLoss = Math.max(0.01, price - Math.max(atr * 2, price * 0.04));
    const targetPrice = Number(prediction.targetPrice3d ?? (price + Math.max(price - stopLoss, price * 0.08) * 2));
    const probability = upProbability ?? 50;
    const confidence = calibrationConfidence ?? probability;
    const action = analysis.score >= 20 && probability >= 55
      ? '偏多观察'
      : analysis.score <= -20 || probability <= 40
        ? '回避等待'
        : '中性跟踪';
    const positionPct = probability >= 65 && analysis.score >= 20 && confidence >= 55
      ? 20
      : probability >= 55 && analysis.score >= 0 && confidence >= 45
        ? 12
        : 6;
    return { price, buyLow, buyHigh, stopLoss, targetPrice, action, positionPct };
  }, [analysis, indicators, prediction, upProbability, calibrationConfidence]);

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <SimSection
        title={uiText('auto.components.2117')}
        subtitle={uiText('auto.components.2118')}
        icon={FlaskConical}
        tone="primary"
      >
        <div className="flex flex-col gap-3 md:flex-row md:items-end">
          <Input label={uiText('auto.components.2119')} className="md:w-56" value={symbol} onChange={(event) => setSymbol(event.target.value.trim())} onKeyDown={(event) => { if (event.key === 'Enter') void runAnalysis(); }} />
          <Button onClick={() => void runAnalysis()} isLoading={busy}>
            <Search className="h-4 w-4" /> {uiText('auto.components.2120')}
          </Button>
          <span className="text-xs text-secondary-text md:pb-3">
            {uiText('auto.components.2121')}
          </span>
        </div>

        {analysis && analysis.available ? (
          <>
            <SimMetricStrip
              className="mt-4"
              metrics={[
                {
                  label: '最新价',
                  value: formatNumber(analysis.price ?? 0),
                  hint: analysis.changePct !== null && analysis.changePct !== undefined
                    ? `${analysis.changePct.toFixed(2)}%`
                    : '-',
                  tone: (analysis.changePct ?? 0) >= 0 ? 'danger' : 'success',
                },
                {
                  label: '综合研判',
                  value: analysis.bias,
                  hint: `评分 ${analysis.score}`,
                  tone: analysis.score > 0 ? 'danger' : analysis.score < 0 ? 'success' : 'default',
                },
                {
                  label: withModelEstimate('3 日上涨概率'),
                  value: upProbability !== null ? `${upProbability.toFixed(1)}%` : '-',
                  hint: prediction.forecastTrend
                    ? `${prediction.forecastTrend}${calibrationConfidence != null ? ` · 校准 ${calibrationConfidence.toFixed(0)}%` : ''}`
                    : '预测不可用',
                  tone: 'primary',
                },
                {
                  label: '3 日预测涨幅',
                  value: prediction.predictedChangePct3d !== null && prediction.predictedChangePct3d !== undefined
                    ? `${prediction.predictedChangePct3d.toFixed(2)}%`
                    : '-',
                  hint: prediction.targetPrice3d ? `目标价 ${formatNumber(prediction.targetPrice3d)}` : '-',
                  tone: (prediction.predictedChangePct3d ?? 0) >= 0 ? 'danger' : 'success',
                },
              ]}
            />

            {upProbability !== null ? (
              <div className="mt-4">
                <div className="mb-1 flex justify-between text-xs text-secondary-text">
                  <span>{withModelEstimate(uiText('auto.components.1103'))}</span>
                  <span>{upProbability.toFixed(1)}%</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-muted/40">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-cyan to-purple"
                    style={{ width: `${Math.max(0, Math.min(100, upProbability))}%` }}
                  />
                </div>
              </div>
            ) : null}

            {reference ? (
              <div className="mt-4 rounded-lg border border-cyan/20 bg-cyan/5 p-3">
                <div className="mb-2 flex items-center gap-2 text-sm font-medium text-foreground">
                  <Compass className="h-4 w-4 text-cyan" />
                  {uiText('auto.components.2122')}
                  <Tag color={reference.action === '偏多观察' ? 'success' : reference.action === '回避等待' ? 'warning' : 'default'}>
                    {reference.action}
                  </Tag>
                </div>
                <div className="grid grid-cols-2 gap-2 text-xs lg:grid-cols-4">
                  <div className="rounded-md bg-background/35 px-2.5 py-2">
                    <div className="flex items-center gap-1 text-muted-text"><Target className="h-3.5 w-3.5" />{uiText('auto.components.2123')}</div>
                    <div className="mt-1 font-mono text-foreground">
                      {formatNumber(reference.buyLow)} ~ {formatNumber(reference.buyHigh)}
                    </div>
                  </div>
                  <div className="rounded-md bg-background/35 px-2.5 py-2">
                    <div className="flex items-center gap-1 text-muted-text"><ShieldCheck className="h-3.5 w-3.5" />{uiText('auto.components.1957')}</div>
                    <div className="mt-1 font-mono text-success">{formatNumber(reference.stopLoss)}</div>
                  </div>
                  <div className="rounded-md bg-background/35 px-2.5 py-2">
                    <div className="flex items-center gap-1 text-muted-text"><Target className="h-3.5 w-3.5" />{uiText('auto.components.2124')}</div>
                    <div className="mt-1 font-mono text-danger">{formatNumber(reference.targetPrice)}</div>
                  </div>
                  <div className="rounded-md bg-background/35 px-2.5 py-2">
                    <div className="text-muted-text">{uiText('auto.components.2125')}</div>
                    <div className="mt-1 font-mono text-foreground">{reference.positionPct}%</div>
                  </div>
                </div>
              </div>
            ) : null}

            <div className="mt-4 grid gap-4 lg:grid-cols-2">
              <div>
                <h4 className="mb-2 text-sm font-medium text-foreground">{uiText('auto.components.2126')}</h4>
                <ul className="list-disc space-y-1 pl-5 text-sm text-secondary-text">
                  {analysis.reasons.map((reason) => <li key={reason}>{reason}</li>)}
                  {(prediction.reasons ?? []).slice(0, 4).map((reason) => <li key={reason}>{reason}</li>)}
                </ul>
              </div>
              <div>
                <h4 className="mb-2 text-sm font-medium text-foreground">{uiText('auto.components.2127')}</h4>
                <DataTable head={['指标', '数值']} className="min-w-0" minWidthClass="min-w-0">
                  <Row><Cell>MA5 / MA20</Cell><Cell>{indicators.ma5 ?? '-'} / {indicators.ma20 ?? '-'}</Cell></Row>
                  <Row><Cell>RSI(14)</Cell><Cell>{indicators.rsi14 ?? '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.2128')}</Cell><Cell className={pnlClass(indicators.macd?.hist ?? 0)}>{indicators.macd?.hist ?? '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.2129')}</Cell><Cell>{indicators.boll?.upper ?? '-'} / {indicators.boll?.mid ?? '-'} / {indicators.boll?.lower ?? '-'}</Cell></Row>
                  <Row><Cell>ATR(14)</Cell><Cell>{indicators.atr14 ?? '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.2130')}</Cell><Cell>{indicators.return5 ?? '-'}% / {indicators.return20 ?? '-'}%</Cell></Row>
                  <Row><Cell>{uiText('auto.components.136')}</Cell><Cell>{indicators.volumeRatio ?? '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.527')}</Cell><Cell>{prediction.confidence != null ? `${prediction.confidence.toFixed(0)}%` : '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.448')}</Cell><Cell>{prediction.bullBearRatio != null ? prediction.bullBearRatio.toFixed(1) : '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.451')}</Cell><Cell>{prediction.empiricalCalibration?.['3d']?.empiricalFactor != null
                    ? prediction.empiricalCalibration['3d'].empiricalFactor.toFixed(2)
                    : '-'}</Cell></Row>
                  <Row><Cell>{uiText('auto.components.2131')}</Cell><Cell>
                    {prediction.horizonForecasts?.['3d']
                      ? `${formatNumber(prediction.horizonForecasts['3d'].intervalLow)} ~ ${formatNumber(prediction.horizonForecasts['3d'].intervalHigh)}`
                      : '-'}
                  </Cell></Row>
                  <Row><Cell>{uiText('auto.components.245')}</Cell><Cell>
                    {prediction.asOfDate ?? prediction.dataFreshness?.asOfDate ?? '-'}
                    {prediction.dataFreshness?.isStale ? uiText('auto.components.2132') : ''}
                  </Cell></Row>
                </DataTable>
              </div>
            </div>

            <div className="mt-4 rounded-lg border border-border/55 bg-background/28 p-3">
              <div className="flex flex-col gap-3 md:flex-row md:items-end">
              <Select
                label={uiText('auto.components.2133')}
                className="md:w-32"
                value={side}
                onChange={(value) => setSide(value as 'buy' | 'sell')}
                options={[{ value: 'buy', label: '买入' }, { value: 'sell', label: '卖出' }]}
              />
              <Input label={uiText('auto.components.2134')} className="md:w-40" type="number" min="1" step="100" value={quantity} onChange={(event) => setQuantity(event.target.value)} />
              <Button variant={side === 'buy' ? 'primary' : 'danger'} disabled={!accountId} onClick={() => setPendingOrder(true)}>
                {uiText('auto.components.2135')}
              </Button>
              {!accountId ? <span className="text-xs text-warning md:pb-3">{uiText('auto.components.2136')}</span> : null}
              </div>
            </div>
          </>
        ) : null}

        {analysis && !analysis.available ? (
          <div className="mt-4">
            <InlineAlert variant="warning" message={analysis.error ?? '该标的暂无可用的分析数据'} />
          </div>
        ) : null}
      </SimSection>

      <ConfirmDialog
        isOpen={pendingOrder}
        title={uiText('auto.components.2137')}
        message={`${side === 'buy' ? '买入' : '卖出'} ${analysis?.symbol ?? ''} ${quantity} 股（市价）。确认提交？`}
        confirmText={busy ? uiText('auto.components.1892') : uiText('auto.components.2598')}
        cancelText={uiText('auto.components.295')}
        isDanger={side === 'sell'}
        onCancel={() => setPendingOrder(false)}
        onConfirm={() => void placeOrder()}
      />
    </div>
  );
};
