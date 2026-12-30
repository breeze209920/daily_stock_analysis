import React, { useState } from 'react';
import { ChevronDown, ChevronUp, BookOpen, TrendingUp, TrendingDown, Activity } from 'lucide-react';
import { uiText } from '../../i18n/translate';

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
          <div className="flex items-center gap-2 text-secondary-text">
            <BookOpen size={16} className="text-primary" />
            <span className="text-sm font-medium">{uiText('auto.components.377')}</span>
          </div>
          {isExpanded ? (
            <ChevronUp size={16} className="text-muted-text" />
          ) : (
            <ChevronDown size={16} className="text-muted-text" />
          )}
        </button>

        {/* Expanded Content */}
        {isExpanded && (
          <div className="p-4 pt-1 border-t border-border bg-background/30 text-smToken leading-relaxed text-foreground space-y-6">
            
            {/* 1. MA 均线详解 */}
            <section>
              <h4 className="flex items-center gap-1.5 font-semibold text-foreground mb-2.5">
                <Activity size={15} className="text-blue-400" />
                {uiText('auto.components.378')}
              </h4>
              <ul className="space-y-2.5 text-muted-text">
                <li className="flex items-start gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[var(--palette-orange-09)] shrink-0 mt-1"></span>
                  <div>
                    <span className="font-semibold text-foreground">{uiText('auto.components.379')}</span>
                    {uiText('auto.components.380')}
                  </div>
                </li>
                <li className="flex items-start gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[var(--palette-cyan-03)] shrink-0 mt-1"></span>
                  <div>
                    <span className="font-semibold text-foreground">{uiText('auto.components.381')}</span>
                    {uiText('auto.components.382')}
                  </div>
                </li>
                <li className="flex items-start gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[var(--palette-violet-03)] shrink-0 mt-1"></span>
                  <div>
                    <span className="font-semibold text-foreground">{uiText('auto.components.383')}</span>
                    {uiText('auto.components.384')}
                  </div>
                </li>
              </ul>
            </section>

            {/* 2. 四大交易范式与趋势判定框架 */}
            <section>
              <h4 className="font-semibold text-foreground mb-2.5">{uiText('auto.components.385')}</h4>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <div className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/20">
                  <div className="font-medium text-emerald-400 mb-1 text-xs">{uiText('auto.components.386')}</div>
                  <div className="text-labelToken text-muted-text">MA5 &gt; MA10 &gt; MA20 多头排列且站稳MA5。顺势突破通道，胜率高、回撤可控。</div>
                </div>
                <div className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/20">
                  <div className="font-medium text-amber-400 mb-1 text-xs">{uiText('auto.components.387')}</div>
                  <div className="text-labelToken text-muted-text">{uiText('auto.components.388')}</div>
                </div>
                <div className="p-2.5 rounded-lg bg-slate-500/10 border border-slate-500/20">
                  <div className="font-medium text-secondary-text mb-1 text-xs">{uiText('auto.components.389')}</div>
                  <div className="text-labelToken text-muted-text">{uiText('auto.components.390')}</div>
                </div>
                <div className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/20">
                  <div className="font-medium text-rose-400 mb-1 text-xs">{uiText('auto.components.391')}</div>
                  <div className="text-labelToken text-muted-text">{uiText('auto.components.392')}</div>
                </div>
              </div>
            </section>

            {/* 3. 量价背离与波动率锥解析 */}
            <section className="p-3 rounded-xl bg-surface/50 border border-border/60 space-y-2">
              <h4 className="font-semibold text-foreground text-xs flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-primary" />
                {uiText('auto.components.393')}
              </h4>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-labelToken text-muted-text">
                <div>
                  <span className="font-semibold text-foreground">{uiText('auto.components.394')}</span>
                  {uiText('auto.components.395')}
                </div>
                <div>
                  <span className="font-semibold text-foreground">{uiText('auto.components.396')}</span>
                  {uiText('auto.components.397')}
                </div>
                <div className="md:col-span-2 pt-1 border-t border-border/40 text-caption">
                  <span className="font-semibold text-primary">{uiText('auto.components.398')}</span>
                  {uiText('auto.components.399')}
                </div>
              </div>
            </section>

            {/* 4. 未来预测逻辑解析 */}
            <section className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-border/50">
              <div>
                <h4 className="flex items-center gap-1.5 font-semibold text-emerald-400 mb-2">
                  <TrendingUp size={15} /> {uiText('auto.components.400')}
                </h4>
                <ul className="list-disc list-inside text-muted-text text-xs space-y-1.5">
                  <li><span className="text-foreground">{uiText('auto.components.401')}</span>{uiText('auto.components.402')}</li>
                  <li><span className="text-foreground">{uiText('auto.components.403')}</span>主力资金净流入、行业板块动量配合、盈亏比 RR &gt; 1.5。</li>
                </ul>
              </div>
              <div>
                <h4 className="flex items-center gap-1.5 font-semibold text-rose-400 mb-2">
                  <TrendingDown size={15} /> {uiText('auto.components.404')}
                </h4>
                <ul className="list-disc list-inside text-muted-text text-xs space-y-1.5">
                  <li><span className="text-foreground">{uiText('auto.components.401')}</span>{uiText('auto.components.405')}</li>
                  <li><span className="text-foreground">{uiText('auto.components.403')}</span>{uiText('auto.components.406')}</li>
                </ul>
              </div>
            </section>

          </div>
        )}
      </div>
    </div>
  );
};
