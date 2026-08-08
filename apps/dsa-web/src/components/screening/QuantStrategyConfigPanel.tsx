import type React from 'react';
import { useState, useEffect } from 'react';
import { Plus, Trash2, BrainCircuit, Activity, LineChart, CandlestickChart, CloudUpload, Zap, Shield, TrendingUp } from 'lucide-react';
import { Checkbox, Input, Button } from '../common';
import { cn } from '../../utils/cn';
import apiClient from '../../api/index';

interface MACrossover {
  short: number;
  long: number;
}

export interface QuantStrategyPayload {
  // 1. 全局风控
  marketRiskControl: {
    enabled: boolean;
    description: string;
  };

  // 2. 趋势与形态 (Trend & Pattern)
  trend: {
    maCrossovers: MACrossover[];
    pullbackToMa: { enabled: boolean; targetMa: number; notBreak: boolean };
    volumePriceDivergence: boolean; // 量价底背离
    break20DayHigh: boolean;
    closeAboveMa20: boolean;
    ma20AboveMa60: boolean;
  };

  // 3. 资金与动能 (Volume & Momentum)
  momentum: {
    topTurnover: { enabled: boolean; limit: number };
    chipDensity: { enabled: boolean; profitRatioMin: number }; // 筹码单峰密集
    volumeShrink: { enabled: boolean; lastDays: number; prevDays: number; shrinkPercent: number; withLongLowerShadow: boolean }; // 极致缩量探底
    volRatio: { enabled: boolean; min: number };
    momentum20And60Positive: boolean;
  };

  // 4. 震荡指标 (Oscillators)
  oscillators: {
    macdGoldenCross: boolean;
    macdAboveZero: boolean;
    macdHistPositive: boolean;
    kdjGoldenCross: boolean;
    rsiRange: { enabled: boolean; min: number; max: number };
  };

  // 5. 因子权重 (Factor Weights)
  factorWeights: {
    momentum20: number;
    momentum60: number;
    macdStrength: number;
    maTrend: number;
    rsiStatus: number;
    volRatio: number;
  };

  // 6. 大模型二次研判侧重 (LLM Directives)
  llmDirectives: {
    focusMode: 'defensive' | 'catalyst' | 'momentum' | 'balanced';
  };
}

const DEFAULT_PAYLOAD: QuantStrategyPayload = {
  marketRiskControl: { enabled: true, description: '跌多涨少时提高过滤标准' },
  trend: {
    maCrossovers: [{ short: 5, long: 20 }],
    pullbackToMa: { enabled: false, targetMa: 20, notBreak: true },
    volumePriceDivergence: false,
    break20DayHigh: false,
    closeAboveMa20: true,
    ma20AboveMa60: true,
  },
  momentum: {
    topTurnover: { enabled: false, limit: 100 },
    chipDensity: { enabled: false, profitRatioMin: 70 },
    volumeShrink: { enabled: false, lastDays: 3, prevDays: 5, shrinkPercent: 20, withLongLowerShadow: false },
    volRatio: { enabled: false, min: 1.5 },
    momentum20And60Positive: false,
  },
  oscillators: {
    macdGoldenCross: false,
    macdAboveZero: false,
    macdHistPositive: false,
    kdjGoldenCross: false,
    rsiRange: { enabled: false, min: 50, max: 70 },
  },
  factorWeights: {
    momentum20: 15,
    momentum60: 15,
    macdStrength: 15,
    maTrend: 25,
    rsiStatus: 10,
    volRatio: 20,
  },
  llmDirectives: {
    focusMode: 'balanced',
  },
};

export const QuantStrategyConfigPanel: React.FC = () => {
  const [payload, setPayload] = useState<QuantStrategyPayload>(DEFAULT_PAYLOAD);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  // 挂载时拉取云端配置
  useEffect(() => {
    fetchCloudConfig();
  }, []);

  const fetchCloudConfig = async () => {
    setLoading(true);
    try {
      const res = await apiClient.get('/api/v1/screening/quant-config');
      if (res.status === 200) {
        const data = res.data;
          setPayload({ ...DEFAULT_PAYLOAD, ...data });
      }
    } catch (err) {
      console.error('Failed to fetch quant config', err);
    } finally {
      setLoading(false);
    }
  };

  const saveCloudConfig = async (currentPayload: QuantStrategyPayload) => {
    setSaving(true);
    try {
      await apiClient.post('/api/v1/screening/quant-config', currentPayload);
      alert('已成功同步保存至云端！此配置将在您的桌面端和手机端生效。');
    } catch (err) {
      console.error('Failed to save quant config', err);
      alert('云端保存失败，请检查网络。');
    } finally {
      setSaving(false);
    }
  };

  const applyPreset = (presetName: 'momentum' | 'defensive' | 'trend') => {
    const newPayload = JSON.parse(JSON.stringify(DEFAULT_PAYLOAD)) as QuantStrategyPayload;
    
    if (presetName === 'momentum') {
      newPayload.trend.break20DayHigh = true;
      newPayload.momentum.topTurnover = { enabled: true, limit: 100 };
      newPayload.momentum.volRatio = { enabled: true, min: 2.0 };
      newPayload.oscillators.macdGoldenCross = true;
      newPayload.llmDirectives.focusMode = 'momentum';
    } else if (presetName === 'defensive') {
      newPayload.trend.pullbackToMa = { enabled: true, targetMa: 20, notBreak: true };
      newPayload.trend.volumePriceDivergence = true;
      newPayload.momentum.volumeShrink = { enabled: true, lastDays: 3, prevDays: 5, shrinkPercent: 30, withLongLowerShadow: true };
      newPayload.oscillators.rsiRange = { enabled: true, min: 30, max: 50 };
      newPayload.llmDirectives.focusMode = 'defensive';
    } else if (presetName === 'trend') {
      newPayload.trend.closeAboveMa20 = true;
      newPayload.trend.ma20AboveMa60 = true;
      newPayload.momentum.chipDensity = { enabled: true, profitRatioMin: 70 };
      newPayload.llmDirectives.focusMode = 'balanced';
    }
    
    setPayload(newPayload);
  };

  const updateNestedState = (category: keyof QuantStrategyPayload, field: string, value: any) => {
    setPayload((prev: any) => ({
      ...prev,
      [category]: {
        ...prev[category],
        [field]: value
      }
    }));
  };

  const updateDeepState = (category: keyof QuantStrategyPayload, subField: string, prop: string, value: any) => {
    setPayload((prev: any) => ({
      ...prev,
      [category]: {
        ...prev[category],
        [subField]: {
          ...prev[category][subField],
          [prop]: value
        }
      }
    }));
  };

  const totalWeight = Object.values(payload.factorWeights).reduce((a, b) => a + (Number(b) || 0), 0);
  const isWeightValid = totalWeight === 100;

  const handleSubmit = () => {
    if (!isWeightValid) return;
    console.log("🚀 结构化策略 Payload:", JSON.stringify(payload, null, 2));
    alert("策略已打包并在控制台输出。在后端双轨对接就绪后，此按钮将直接触发量化+大模型选股流水线。");
  };

  const InlineNumberInput = ({ value, onChange, className }: { value: number, onChange: (v: number) => void, className?: string }) => (
    <input
      type="number"
      value={value}
      onChange={(e) => onChange(Number(e.target.value) || 0)}
      className={cn("bg-base border border-border/70 rounded-md px-2 py-0.5 text-center text-sm w-16 focus:outline-none focus:border-cyan text-foreground", className)}
    />
  );

  if (loading) {
    return <div className="p-8 text-center text-sm text-secondary-text">正在从云端拉取多端配置...</div>;
  }

  return (
    <div className="flex flex-col gap-6 text-sm text-secondary-text pb-20">
      
      {/* 快捷预设区 */}
      <div className="flex flex-col sm:flex-row items-center gap-3 bg-surface/50 p-3 rounded-xl border border-border/50">
        <span className="text-xs font-semibold text-foreground px-2">王牌实战预设对齐：</span>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => applyPreset('momentum')} className="h-8 border-rose-500/30 text-rose-500 hover:bg-rose-500/10">
            <Zap className="w-4 h-4 mr-1.5" /> 游资打板接力 (激进)
          </Button>
          <Button variant="outline" size="sm" onClick={() => applyPreset('defensive')} className="h-8 border-emerald-500/30 text-emerald-500 hover:bg-emerald-500/10">
            <Shield className="w-4 h-4 mr-1.5" /> 核心资产回踩 (防守)
          </Button>
          <Button variant="outline" size="sm" onClick={() => applyPreset('trend')} className="h-8 border-blue-500/30 text-blue-500 hover:bg-blue-500/10">
            <TrendingUp className="w-4 h-4 mr-1.5" /> 均线多头共振 (波段)
          </Button>
        </div>
      </div>

      {/* 顶部：全局大盘风控与大模型偏好 (并排) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-xl border border-border/70 bg-card p-4 shadow-soft-card">
          <div className="flex items-center gap-2 mb-4">
            <Activity className="h-5 w-5 text-cyan" />
            <h3 className="font-semibold text-foreground">全局大盘风控 (Market Risk Control)</h3>
          </div>
          <div className="p-3 bg-surface/50 rounded-lg border border-border/50">
            <Checkbox 
              label="启用大盘情绪防线" 
              checked={payload.marketRiskControl.enabled} 
              onChange={(e) => updateNestedState('marketRiskControl', 'enabled', e.target.checked)} 
            />
            <p className="mt-2 text-xs text-muted-foreground ml-7">
              开启后，后端引擎将先拉取全市场涨跌家数。若处于情绪冰点（跌多涨少），量化硬过滤会自动提高换手率和均线支撑等安全垫阈值。
            </p>
          </div>
        </div>

        <div className="rounded-xl border border-border/70 bg-card p-4 shadow-soft-card border-l-4 border-l-purple-500">
          <div className="flex items-center gap-2 mb-4">
            <BrainCircuit className="h-5 w-5 text-purple-500" />
            <h3 className="font-semibold text-foreground">LLM 软研判偏好 (LLM Directives)</h3>
          </div>
          <p className="text-xs text-muted-foreground mb-3">
            决定大模型在量化选出的结果中，重点评估哪些维度：
          </p>
          <div className="flex flex-wrap gap-2">
            {[
              { id: 'balanced', label: '均衡评分' },
              { id: 'defensive', label: '防守避险 (基本面/护城河)' },
              { id: 'catalyst', label: '主线题材 (近期催化剂)' },
              { id: 'momentum', label: '情绪接力 (打板/高标)' },
            ].map(mode => (
              <button
                key={mode.id}
                onClick={() => updateNestedState('llmDirectives', 'focusMode', mode.id)}
                className={cn(
                  "px-3 py-1.5 rounded-lg border text-xs font-medium transition-colors",
                  payload.llmDirectives.focusMode === mode.id 
                    ? "bg-purple-500/20 border-purple-500/50 text-purple-400"
                    : "bg-surface border-border/50 text-secondary-text hover:text-foreground"
                )}
              >
                {mode.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* 第一类：趋势与形态 */}
      <div className="rounded-xl border border-border/70 bg-card p-4 shadow-soft-card">
        <div className="flex items-center gap-2 mb-4">
          <LineChart className="h-5 w-5 text-emerald-500" />
          <h3 className="font-semibold text-foreground">趋势与形态 (Trend & Pattern)</h3>
        </div>
        
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-x-8 gap-y-4">
          <div className="flex flex-col gap-3">
            <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">均线交汇</p>
            {payload.trend.maCrossovers.map((ma, index) => (
              <div key={index} className="flex items-center gap-3">
                <InlineNumberInput 
                  value={ma.short} 
                  onChange={(v) => {
                    const newMas = [...payload.trend.maCrossovers];
                    newMas[index].short = v;
                    updateNestedState('trend', 'maCrossovers', newMas);
                  }} 
                />
                <span>日线上穿</span>
                <InlineNumberInput 
                  value={ma.long} 
                  onChange={(v) => {
                    const newMas = [...payload.trend.maCrossovers];
                    newMas[index].long = v;
                    updateNestedState('trend', 'maCrossovers', newMas);
                  }} 
                />
                <span>日线</span>
                {payload.trend.maCrossovers.length > 1 && (
                  <Button variant="ghost" size="sm" onClick={() => {
                    const newMas = payload.trend.maCrossovers.filter((_, i) => i !== index);
                    updateNestedState('trend', 'maCrossovers', newMas);
                  }} className="text-muted-foreground hover:text-destructive h-8 px-2">
                    <Trash2 className="h-4 w-4" />
                  </Button>
                )}
              </div>
            ))}
            <Button variant="outline" size="sm" onClick={() => {
              updateNestedState('trend', 'maCrossovers', [...payload.trend.maCrossovers, { short: 5, long: 20 }]);
            }} className="w-fit mt-1">
              <Plus className="h-4 w-4 mr-1" /> 新增一组
            </Button>
          </div>

          <div className="flex flex-col gap-4">
            <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">结构支撑</p>
            <Checkbox label="收盘价 > MA20" checked={payload.trend.closeAboveMa20} onChange={(e) => updateNestedState('trend', 'closeAboveMa20', e.target.checked)} />
            <Checkbox label="MA20 > MA60" checked={payload.trend.ma20AboveMa60} onChange={(e) => updateNestedState('trend', 'ma20AboveMa60', e.target.checked)} />
            <Checkbox label="突破20日高点" checked={payload.trend.break20DayHigh} onChange={(e) => updateNestedState('trend', 'break20DayHigh', e.target.checked)} />
          </div>

          <div className="flex flex-col gap-4 lg:col-span-2 pt-2 border-t border-border/50">
            <div className="flex flex-wrap items-center gap-6">
              <div className="flex items-center gap-2">
                <Checkbox checked={payload.trend.pullbackToMa.enabled} onChange={(e) => updateDeepState('trend', 'pullbackToMa', 'enabled', e.target.checked)} />
                <span>缩量回踩 MA</span>
                <InlineNumberInput value={payload.trend.pullbackToMa.targetMa} onChange={v => updateDeepState('trend', 'pullbackToMa', 'targetMa', v)} className="w-12" />
                <Checkbox label="且未跌破" checked={payload.trend.pullbackToMa.notBreak} onChange={(e) => updateDeepState('trend', 'pullbackToMa', 'notBreak', e.target.checked)} />
              </div>
              
              <div className="flex items-center gap-2">
                <Checkbox 
                  label="发生量价底背离 (股价新低但动能未新低)" 
                  checked={payload.trend.volumePriceDivergence} 
                  onChange={(e) => updateNestedState('trend', 'volumePriceDivergence', e.target.checked)} 
                />
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 第二类：资金与动能 */}
      <div className="rounded-xl border border-border/70 bg-card p-4 shadow-soft-card">
        <div className="flex items-center gap-2 mb-4">
          <CandlestickChart className="h-5 w-5 text-blue-400" />
          <h3 className="font-semibold text-foreground">资金与筹码 (Volume & Flow)</h3>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="flex items-center gap-2">
            <Checkbox checked={payload.momentum.chipDensity.enabled} onChange={(e) => updateDeepState('momentum', 'chipDensity', 'enabled', e.target.checked)} />
            <span>筹码单峰密集，底部获利盘比例 &gt;</span>
            <InlineNumberInput value={payload.momentum.chipDensity.profitRatioMin} onChange={v => updateDeepState('momentum', 'chipDensity', 'profitRatioMin', v)} />
            <span>%</span>
          </div>
          
          <div className="flex items-center gap-2">
            <Checkbox checked={payload.momentum.topTurnover.enabled} onChange={(e) => updateDeepState('momentum', 'topTurnover', 'enabled', e.target.checked)} />
            <span>市场成交额排名前</span>
            <InlineNumberInput value={payload.momentum.topTurnover.limit} onChange={v => updateDeepState('momentum', 'topTurnover', 'limit', v)} />
            <span>名</span>
          </div>

          <div className="flex flex-col gap-2 col-span-1 md:col-span-2 mt-2">
            <div className="flex items-center gap-2">
              <Checkbox checked={payload.momentum.volumeShrink.enabled} onChange={(e) => updateDeepState('momentum', 'volumeShrink', 'enabled', e.target.checked)} />
              <span>最近</span>
              <InlineNumberInput value={payload.momentum.volumeShrink.lastDays} onChange={v => updateDeepState('momentum', 'volumeShrink', 'lastDays', v)} className="w-10" />
              <span>日较此前</span>
              <InlineNumberInput value={payload.momentum.volumeShrink.prevDays} onChange={v => updateDeepState('momentum', 'volumeShrink', 'prevDays', v)} className="w-10" />
              <span>日极致缩量≥</span>
              <InlineNumberInput value={payload.momentum.volumeShrink.shrinkPercent} onChange={v => updateDeepState('momentum', 'volumeShrink', 'shrinkPercent', v)} className="w-12" />
              <span>%</span>
            </div>
            <div className="ml-7">
              <Checkbox label="且伴随长下影线探底 (地量见地价)" checked={payload.momentum.volumeShrink.withLongLowerShadow} onChange={(e) => updateDeepState('momentum', 'volumeShrink', 'withLongLowerShadow', e.target.checked)} />
            </div>
          </div>
          
          <div className="flex items-center gap-2">
            <Checkbox checked={payload.momentum.volRatio.enabled} onChange={(e) => updateDeepState('momentum', 'volRatio', 'enabled', e.target.checked)} />
            <span>今日量比 ≥</span>
            <InlineNumberInput value={payload.momentum.volRatio.min} onChange={v => updateDeepState('momentum', 'volRatio', 'min', v)} />
          </div>

          <Checkbox className="mt-2" label="20日和60日中长线动量均为正" checked={payload.momentum.momentum20And60Positive} onChange={(e) => updateNestedState('momentum', 'momentum20And60Positive', e.target.checked)} />
        </div>
      </div>

      {/* 第三类：震荡指标 */}
      <div className="rounded-xl border border-border/70 bg-card p-4 shadow-soft-card">
        <div className="flex items-center gap-2 mb-4">
          <Activity className="h-5 w-5 text-amber-500" />
          <h3 className="font-semibold text-foreground">震荡指标 (Oscillators)</h3>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          <Checkbox label="MACD金叉" checked={payload.oscillators.macdGoldenCross} onChange={(e) => updateNestedState('oscillators', 'macdGoldenCross', e.target.checked)} />
          <Checkbox label="MACD零轴上方 (快线>慢线)" checked={payload.oscillators.macdAboveZero} onChange={(e) => updateNestedState('oscillators', 'macdAboveZero', e.target.checked)} />
          <Checkbox label="MACD柱体 > 0" checked={payload.oscillators.macdHistPositive} onChange={(e) => updateNestedState('oscillators', 'macdHistPositive', e.target.checked)} />
          <Checkbox label="KDJ金叉" checked={payload.oscillators.kdjGoldenCross} onChange={(e) => updateNestedState('oscillators', 'kdjGoldenCross', e.target.checked)} />
          
          <div className="flex items-center gap-2 lg:col-span-2">
            <Checkbox checked={payload.oscillators.rsiRange.enabled} onChange={(e) => updateDeepState('oscillators', 'rsiRange', 'enabled', e.target.checked)} />
            <span>RSI14 区间介于</span>
            <InlineNumberInput value={payload.oscillators.rsiRange.min} onChange={v => updateDeepState('oscillators', 'rsiRange', 'min', v)} />
            <span>至</span>
            <InlineNumberInput value={payload.oscillators.rsiRange.max} onChange={v => updateDeepState('oscillators', 'rsiRange', 'max', v)} />
          </div>
        </div>
      </div>

      {/* 因子权重 */}
      <div className="rounded-xl border border-border/70 bg-card p-4 shadow-soft-card">
        <h3 className="font-semibold text-foreground mb-4 flex items-center gap-2">
          打分因子权重 (Factor Weights)
          <span className={cn("text-xs font-normal", !isWeightValid ? "text-destructive" : "text-muted-foreground")}>
            (合计必须为100%，当前 {totalWeight}%)
          </span>
        </h3>
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
          <Input label="动量20日 (%)" type="number" value={payload.factorWeights.momentum20} onChange={(e) => updateNestedState('factorWeights', 'momentum20', e.target.value)} />
          <Input label="动量60日 (%)" type="number" value={payload.factorWeights.momentum60} onChange={(e) => updateNestedState('factorWeights', 'momentum60', e.target.value)} />
          <Input label="MACD强度 (%)" type="number" value={payload.factorWeights.macdStrength} onChange={(e) => updateNestedState('factorWeights', 'macdStrength', e.target.value)} />
          <Input label="均线趋势 (%)" type="number" value={payload.factorWeights.maTrend} onChange={(e) => updateNestedState('factorWeights', 'maTrend', e.target.value)} />
          <Input label="RSI状态 (%)" type="number" value={payload.factorWeights.rsiStatus} onChange={(e) => updateNestedState('factorWeights', 'rsiStatus', e.target.value)} />
          <Input label="量比 (%)" type="number" value={payload.factorWeights.volRatio} onChange={(e) => updateNestedState('factorWeights', 'volRatio', e.target.value)} />
        </div>
      </div>

      {/* 底部操作区 */}
      <div className="flex flex-wrap items-center gap-3 pt-2">
        <Button 
          className="bg-cyan hover:bg-cyan/90 text-background px-6" 
          disabled={!isWeightValid}
          onClick={handleSubmit}
        >
          拉取数据并双轨筛选 (Quant + LLM)
        </Button>
        <div className="text-muted-foreground text-sm flex-1">
          配置变更后，别忘了保存
        </div>
        
        <Button 
          variant="secondary" 
          isLoading={saving}
          loadingText="同步中..."
          onClick={() => saveCloudConfig(payload)}
        >
          <CloudUpload className="w-4 h-4 mr-2" />
          保存至云端同步
        </Button>
      </div>

    </div>
  );
};
