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

            {/* 2. 三线走势与趋势判定框架 */}
            <section>
              <h4 className="font-semibold text-dsa-text-primary mb-2.5">三线走势与趋势判定框架</h4>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="p-3 rounded-lg bg-green-500/10 border border-green-500/20">
                  <div className="font-medium text-green-500 mb-1">看涨 (多头排列)</div>
                  <div className="text-xs text-muted-text">MA5 &gt; MA10 &gt; MA20 且向上发散。上行阻力小，高胜率上涨信号。</div>
                </div>
                <div className="p-3 rounded-lg bg-red-500/10 border border-red-500/20">
                  <div className="font-medium text-red-500 mb-1">看跌 (空头排列)</div>
                  <div className="text-xs text-muted-text">MA20 &gt; MA10 &gt; MA5 且向下发散。市场抛压重，抄底风险大。</div>
                </div>
                <div className="p-3 rounded-lg bg-gray-500/10 border border-gray-500/20">
                  <div className="font-medium text-gray-400 mb-1">观望 (缠绕震荡)</div>
                  <div className="text-xs text-muted-text">三条线交织平移。多空势均力敌，面临方向选择。</div>
                </div>
              </div>
            </section>

            {/* 3. 未来预测逻辑解析 */}
            <section className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-border/50">
              <div>
                <h4 className="flex items-center gap-1.5 font-semibold text-green-500 mb-2">
                  <TrendingUp size={15} /> K线预测为何看涨？
                </h4>
                <ul className="list-disc list-inside text-muted-text text-xs space-y-1.5">
                  <li><span className="text-dsa-text-primary">技术面：</span>价格突破阻力位、均线金叉、底部形态(如W底)确立。</li>
                  <li><span className="text-dsa-text-primary">基本/资金面：</span>主力资金净流入、行业政策利好、财报超预期或市场情绪极度亢奋。</li>
                </ul>
              </div>
              <div>
                <h4 className="flex items-center gap-1.5 font-semibold text-red-500 mb-2">
                  <TrendingDown size={15} /> K线预测为何看跌？
                </h4>
                <ul className="list-disc list-inside text-muted-text text-xs space-y-1.5">
                  <li><span className="text-dsa-text-primary">技术面：</span>高位长上影线、跌破MA20中期支撑、均线死叉。</li>
                  <li><span className="text-dsa-text-primary">基本/资金面：</span>获利盘涌出(获利了结)、突发利空消息、宏观流动性收紧或主力资金持续撤离。</li>
                </ul>
              </div>
            </section>

          </div>
        )}
      </div>
    </div>
  );
};
