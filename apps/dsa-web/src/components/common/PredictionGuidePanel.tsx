import React, { useState } from 'react';
import { ChevronDown, ChevronUp, BookOpen, TrendingUp, TrendingDown, Activity } from 'lucide-react';

export const PredictionGuidePanel: React.FC = () => {
  const [isExpanded, setIsExpanded] = useState(false);

  return (
    <div className="px-5 pb-5">
      <div className="rounded-xl border border-border bg-card overflow-hidden">
        {/* Header / Toggle Button */}
        <button
          onClick={() => setIsExpanded(!isExpanded)}
          className="w-full flex items-center justify-between p-3.5 hover:bg-background/50 transition-colors text-left"
        >
          <div className="flex items-center gap-2 text-dsa-text-secondary">
            <BookOpen size={16} className="text-dsa-primary" />
            <span className="text-sm font-medium">技术指标与预测解析指南</span>
          </div>
          {isExpanded ? (
            <ChevronUp size={16} className="text-muted-text" />
          ) : (
            <ChevronDown size={16} className="text-muted-text" />
          )}
        </button>

        {/* Expanded Content */}
        {isExpanded && (
          <div className="p-4 pt-1 border-t border-border bg-background/30 text-[13px] leading-relaxed text-dsa-text-primary space-y-6">
            
            {/* 1. MA 均线详解 */}
            <section>
              <h4 className="flex items-center gap-1.5 font-semibold text-dsa-text-primary mb-2.5">
                <Activity size={15} className="text-blue-400" />
                移动平均线 (MA) 技术指标详解
              </h4>
              <ul className="space-y-2.5 text-muted-text">
                <li className="flex items-start gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[#F5A623] shrink-0 mt-1"></span>
                  <div>
                    <span className="font-semibold text-dsa-text-primary">MA5 (黄色 - 短期)：</span>
                    5日均线，代表一周的平均交易成本。对价格变化最为敏感，是极短线操作的生命线。若K线稳站MA5之上，说明短期做多意愿强烈。
                  </div>
                </li>
                <li className="flex items-start gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[#00B8D9] shrink-0 mt-1"></span>
                  <div>
                    <span className="font-semibold text-dsa-text-primary">MA10 (蓝色 - 中短期)：</span>
                    10日均线，代表两周的平均成本。主力操盘的重要洗盘参考线。当MA5上穿MA10形成“金叉”，通常视为短线买入信号；反之为“死叉”卖出信号。
                  </div>
                </li>
                <li className="flex items-start gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[#8A2BE2] shrink-0 mt-1"></span>
                  <div>
                    <span className="font-semibold text-dsa-text-primary">MA20 (紫色 - 中期)：</span>
                    20日均线（常被称为月线或布林带中轨）。决定股价中期走势的“牛熊分界线”。MA20向上倾斜表明中期趋势向好，专业交易者常以此作为波段持仓的底线。
                  </div>
                </li>
              </ul>
            </section>

            {/* 2. 四大交易范式与趋势判定框架 */}
            <section>
              <h4 className="font-semibold text-dsa-text-primary mb-2.5">四大交易范式与趋势判定框架 (Trading Regimes)</h4>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <div className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/20">
                  <div className="font-medium text-emerald-400 mb-1 text-xs">🟢 右侧顺势 (Right Trend)</div>
                  <div className="text-[11px] text-muted-text">MA5 &gt; MA10 &gt; MA20 多头排列且站稳MA5。顺势突破通道，胜率高、回撤可控。</div>
                </div>
                <div className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/20">
                  <div className="font-medium text-amber-400 mb-1 text-xs">🟡 左侧反抽 (Left Reversal)</div>
                  <div className="text-[11px] text-muted-text">跌破MA20但触及布林下轨或MACD底背离。博转折反弹，折减期望涨幅，严设止损。</div>
                </div>
                <div className="p-2.5 rounded-lg bg-slate-500/10 border border-slate-500/20">
                  <div className="font-medium text-slate-300 mb-1 text-xs">⚪ 区间震荡 (Range Bound)</div>
                  <div className="text-[11px] text-muted-text">均线纠缠走平，价格在布林通道内摆动。以均值回归（高抛低吸）为主导。</div>
                </div>
                <div className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/20">
                  <div className="font-medium text-rose-400 mb-1 text-xs">🔴 破位走熊 (Breakdown Bear)</div>
                  <div className="text-[11px] text-muted-text">大阴线击穿关键支撑或均线空头下杀。一票否决买入信号，强制离场避险。</div>
                </div>
              </div>
            </section>

            {/* 3. 量价背离与波动率锥解析 */}
            <section className="p-3 rounded-xl bg-surface/50 border border-border/60 space-y-2">
              <h4 className="font-semibold text-dsa-text-primary text-xs flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-primary" />
                量化背离与 ATR 波动率锥机制
              </h4>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[11px] text-muted-text">
                <div>
                  <span className="font-semibold text-foreground">🔥 MACD 底背离：</span>
                  股价创近20日新低，但 MACD 动能柱未创新低并率先抬升，预示抛压衰竭、反弹在即。
                </div>
                <div>
                  <span className="font-semibold text-foreground">⚠️ MACD 顶背离：</span>
                  股价冲出新高，但动能柱与量能明显萎缩，说明量价背离，极易发生冲高回落。
                </div>
                <div className="md:col-span-2 pt-1 border-t border-border/40 text-[10px]">
                  <span className="font-semibold text-primary">📐 ATR 波动率锥 (Volatility Cone)：</span>
                  系统基于真实 ATR14 波动幅度自适应生成 3 日悲观至乐观价格区间，动态约束最高/最低期望幅度，杜绝失真硬编码。
                </div>
              </div>
            </section>

            {/* 4. 未来预测逻辑解析 */}
            <section className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-border/50">
              <div>
                <h4 className="flex items-center gap-1.5 font-semibold text-emerald-400 mb-2">
                  <TrendingUp size={15} /> K线预测为何看涨？
                </h4>
                <ul className="list-disc list-inside text-muted-text text-xs space-y-1.5">
                  <li><span className="text-dsa-text-primary">技术面：</span>价格突破阻力位、均线金叉、右侧多头排列或底背离确立。</li>
                  <li><span className="text-dsa-text-primary">基本/资金面：</span>主力资金净流入、行业板块动量配合、盈亏比 RR &gt; 1.5。</li>
                </ul>
              </div>
              <div>
                <h4 className="flex items-center gap-1.5 font-semibold text-rose-400 mb-2">
                  <TrendingDown size={15} /> K线预测为何看跌？
                </h4>
                <ul className="list-disc list-inside text-muted-text text-xs space-y-1.5">
                  <li><span className="text-dsa-text-primary">技术面：</span>顶背离滞涨、跌破MA20中期支撑、出现近期大阴线破位。</li>
                  <li><span className="text-dsa-text-primary">基本/资金面：</span>获利盘集中涌出、宏观风险加剧或主力资金持续出逃。</li>
                </ul>
              </div>
            </section>

          </div>
        )}
      </div>
    </div>
  );
};
