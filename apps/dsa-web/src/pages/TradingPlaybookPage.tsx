import React, { useState } from 'react';
import { BookOpen, TrendingUp, Radio, CheckSquare, Clock, AlertTriangle, Info, CheckCircle2, XCircle, ArrowUpRight, ArrowDownRight, Activity, Wallet, Target, ShieldAlert, BarChart3, Compass } from 'lucide-react';
import { cn } from '../utils/cn';
import { useCapitalStrategy } from '../hooks/useCapitalStrategy';
import type { CapitalScale } from '../hooks/useCapitalStrategy';
import { TurnoverMonitorTab } from '../components/playbook/TurnoverMonitorTab';
import { PreMarketPlaybookConsole } from '../components/playbook/PreMarketPlaybookConsole';
import { uiText } from '../i18n/translate';

type TabId = 'premarket' | 'trend' | 'signal' | 'rules' | 't0' | 'capital' | 'turnover';

interface TabConfig {
  id: TabId;
  label: string;
  icon: React.ElementType;
}

const TrendContent = () => (
  <div className="space-y-8 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
      <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-emerald-500/50 hover:shadow-[0_8px_30px_rgb(16_185_129/0.15)] hover:-translate-y-1 transition-all duration-300">
        <div className="flex items-center gap-3 mb-3 text-[hsl(var(--primary))]">
          <div className="p-2 rounded-xl bg-emerald-500/10 text-emerald-500 group-hover:scale-110 transition-transform">
            <TrendingUp className="h-5 w-5" />
          </div>
          <h4 className="font-bold text-lg bg-clip-text text-transparent bg-gradient-to-r from-emerald-500 to-emerald-300">{uiText('auto.pages.589')}</h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] mb-4">{uiText('auto.pages.590')}</p>
        <ul className="text-sm space-y-2.5 text-[hsl(var(--secondary-foreground))] font-medium">
          <li className="flex gap-2 items-center"><CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" />短期 &gt; 中期 &gt; 长期</li>
          <li className="flex gap-2 items-center"><CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" />{uiText('auto.pages.591')}</li>
        </ul>
      </div>
      
      <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-rose-500/50 hover:shadow-[0_8px_30px_rgb(244_63_94/0.15)] hover:-translate-y-1 transition-all duration-300">
        <div className="flex items-center gap-3 mb-3 text-rose-500">
          <div className="p-2 rounded-xl bg-rose-500/10 text-rose-500 group-hover:scale-110 transition-transform">
            <ArrowDownRight className="h-5 w-5" />
          </div>
          <h4 className="font-bold text-lg bg-clip-text text-transparent bg-gradient-to-r from-rose-500 to-rose-300">{uiText('auto.pages.592')}</h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] mb-4">{uiText('auto.pages.593')}</p>
        <ul className="text-sm space-y-2.5 text-[hsl(var(--secondary-foreground))] font-medium">
          <li className="flex gap-2 items-center"><XCircle className="h-4 w-4 text-rose-500 shrink-0" />短期 &lt; 中期 &lt; 长期</li>
          <li className="flex gap-2 items-center"><XCircle className="h-4 w-4 text-rose-500 shrink-0" />{uiText('auto.pages.594')}</li>
        </ul>
      </div>

      <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-amber-500/50 hover:shadow-[0_8px_30px_rgb(245_158_11/0.15)] hover:-translate-y-1 transition-all duration-300">
        <div className="flex items-center gap-3 mb-3 text-amber-500">
          <div className="p-2 rounded-xl bg-amber-500/10 text-amber-500 group-hover:scale-110 transition-transform">
            <Activity className="h-5 w-5" />
          </div>
          <h4 className="font-bold text-lg bg-clip-text text-transparent bg-gradient-to-r from-amber-500 to-amber-300">{uiText('auto.pages.595')}</h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] mb-4">{uiText('auto.pages.596')}</p>
        <ul className="text-sm space-y-2.5 text-[hsl(var(--secondary-foreground))] font-medium">
          <li className="flex gap-2 items-center"><Info className="h-4 w-4 text-amber-500 shrink-0" />{uiText('auto.pages.597')}</li>
          <li className="flex gap-2 items-center"><Info className="h-4 w-4 text-amber-500 shrink-0" />{uiText('auto.pages.598')}</li>
        </ul>
      </div>
    </div>

    <div className="p-6 bg-gradient-to-br from-[hsl(var(--card))] to-[hsl(var(--background))] rounded-2xl border border-[hsl(var(--border))]/60 shadow-sm relative overflow-hidden">
      <div className="absolute top-0 right-0 p-8 opacity-5 text-[hsl(var(--primary))] rotate-12 scale-150 pointer-events-none">
        <Info className="w-32 h-32" />
      </div>
      <h3 className="text-lg font-bold mb-6 flex items-center gap-2 relative z-10">
        <div className="p-1.5 rounded-lg bg-[hsl(var(--primary))]/10">
          <Info className="h-5 w-5 text-[hsl(var(--primary))]" />
        </div>
        {uiText('auto.pages.599')}
      </h3>
      <div className="grid md:grid-cols-2 gap-8 relative z-10">
        <div className="space-y-2">
          <h4 className="font-bold text-sm text-foreground flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-[hsl(var(--primary))]"></span>{uiText('auto.pages.600')}
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed pl-3.5">
            {uiText('auto.pages.601')}
          </p>
        </div>
        <div className="space-y-2">
          <h4 className="font-bold text-sm text-foreground flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-[hsl(var(--primary))]"></span>{uiText('auto.pages.602')}
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed pl-3.5">
            {uiText('auto.pages.603')}
          </p>
        </div>
      </div>
    </div>
  </div>
);

const SignalContent = () => (
  <div className="space-y-4 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
      <div className="space-y-4">
        <h3 className="text-lg font-bold flex items-center gap-2 text-emerald-500 px-1">
          <div className="p-1.5 rounded-lg bg-emerald-500/10"><ArrowUpRight className="h-5 w-5" /></div> {uiText('auto.pages.604')}
        </h3>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-emerald-500/20 hover:border-emerald-500/60 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3">
            <span className="px-2 py-0.5 rounded text-caption font-black uppercase tracking-wider bg-emerald-500 text-white">{uiText('auto.pages.605')}</span>
            {uiText('auto.pages.606')}
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">{uiText('auto.pages.607')}</p>
        </div>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-[hsl(var(--border))]/60 hover:border-[hsl(var(--primary))]/50 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3">
            <span className="px-2 py-0.5 rounded text-caption font-black uppercase tracking-wider bg-[hsl(var(--primary))] text-white">{uiText('auto.pages.608')}</span>
            {uiText('auto.pages.609')}
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">{uiText('auto.pages.610')}</p>
        </div>
      </div>
      
      <div className="space-y-4">
        <h3 className="text-lg font-bold flex items-center gap-2 text-rose-500 px-1">
          <div className="p-1.5 rounded-lg bg-rose-500/10"><ArrowDownRight className="h-5 w-5" /></div> {uiText('auto.pages.611')}
        </h3>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-rose-500/20 hover:border-rose-500/60 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3 text-rose-600 dark:text-rose-400">
            <span className="px-2 py-0.5 rounded text-caption font-black uppercase tracking-wider bg-rose-500 text-white">{uiText('auto.pages.612')}</span>
            {uiText('auto.pages.613')}
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">{uiText('auto.pages.614')}</p>
        </div>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-[hsl(var(--border))]/60 hover:border-amber-500/50 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3">
            <span className="px-2 py-0.5 rounded text-caption font-black uppercase tracking-wider bg-amber-500 text-white">{uiText('auto.pages.615')}</span>
            {uiText('auto.pages.616')}
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">{uiText('auto.pages.617')}</p>
        </div>
      </div>
    </div>

    <div className="mt-6 p-5 bg-gradient-to-r from-amber-500/10 to-transparent rounded-2xl border border-amber-500/20 text-amber-700 dark:text-amber-400 flex gap-4 items-start shadow-sm">
      <div className="p-2 rounded-full bg-amber-500/20 text-amber-600 shrink-0">
        <AlertTriangle className="h-5 w-5" />
      </div>
      <div>
        <strong className="block mb-1 text-sm font-bold">{uiText('auto.pages.618')}</strong>
        <p className="text-sm opacity-90 leading-relaxed">{uiText('auto.pages.619')}</p>
      </div>
    </div>
  </div>
);

const RulesContent = () => (
  <div className="space-y-4 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="p-5 bg-gradient-to-r from-rose-500/10 to-rose-500/5 rounded-2xl border border-rose-500/20 text-rose-700 dark:text-rose-400 mb-4 flex items-center gap-4">
      <div className="p-3 bg-rose-500/20 rounded-xl text-rose-600">
        <AlertTriangle className="h-6 w-6" />
      </div>
      <div>
        <h3 className="font-bold text-lg mb-0.5">{uiText('auto.pages.620')}</h3>
        <p className="text-sm opacity-80">{uiText('auto.pages.621')}</p>
      </div>
    </div>

    <div className="grid gap-4">
      {[
        { title: '顺势而为，严禁逆势加仓', desc: '只在上升趋势或确定的震荡区间下沿操作；亏损时绝不向下摊薄成本（除既定量化网格策略外），拒绝与趋势作对。' },
        { title: '绝对风险控制', desc: '单只个股亏损绝不超过总资金的 2% 或设定固定保护止损位(如 5%-8%)；一旦触及止损，必须无条件系统性平仓，不带任何侥幸心理。' },
        { title: '动态仓位管理', desc: '依据大盘温度计和个股趋势强度动态分配资金；大盘弱势时最高仓位严控在 30% 以下；个股买入严格遵守分批建仓原则（底仓 + 确认加仓）。' },
        { title: '知行合一，按计划交易', desc: '每一笔开仓必须有明确的书面入场逻辑、目标价和防守止损位 (Price Plan)；未满足预设条件坚决不开火。' },
        { title: '盈亏同源，坦然接受止损', desc: '放弃对 100% 胜率的追求，依靠高盈亏比实现系统性复利；盈利拉开空间后，必须及时推升保护性止损位 (Trailing Stop) 保住利润。' },
      ].map((rule, idx) => (
        <div key={idx} className="group flex gap-5 p-5 bg-[hsl(var(--card))]/50 backdrop-blur-sm rounded-2xl border border-[hsl(var(--border))]/50 hover:border-[hsl(var(--primary))]/40 hover:bg-[hsl(var(--primary))]/5 hover:shadow-sm transition-all duration-300 items-start cursor-default">
          <div className="flex-none flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[hsl(var(--primary))] to-[hsl(var(--primary))]/70 text-[hsl(var(--primary-foreground))] font-black shadow-[0_4px_10px_var(--primary-shadow)] group-hover:scale-110 transition-transform">
            {idx + 1}
          </div>
          <div className="pt-0.5">
            <h4 className="font-bold text-foreground mb-1.5 text-base group-hover:text-[hsl(var(--primary))] transition-colors">{rule.title}</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">{rule.desc}</p>
          </div>
        </div>
      ))}
    </div>
  </div>
);

const T0Content = () => (
  <div className="space-y-4 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="p-6 md:p-8 bg-gradient-to-br from-[hsl(var(--card))] to-[hsl(var(--background))] rounded-2xl border border-[hsl(var(--border))]/60 shadow-sm relative overflow-hidden">
      <div className="absolute top-0 right-0 p-8 opacity-[0.03] text-[hsl(var(--foreground))] pointer-events-none">
        <Clock className="w-48 h-48 -mt-10 -mr-10" />
      </div>
      <h3 className="text-xl font-bold mb-3 flex items-center gap-3">
        <div className="p-2 rounded-xl bg-[hsl(var(--primary))]/10 text-[hsl(var(--primary))]"><Clock className="h-6 w-6" /></div>
        {uiText('auto.pages.622')}
      </h3>
      <p className="text-sm text-[hsl(var(--muted-foreground))] mb-8 max-w-3xl leading-relaxed">
        {uiText('auto.pages.623')}
      </p>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-8 relative z-10">
        <div className="bg-[hsl(var(--background))]/50 p-5 rounded-xl border border-[hsl(var(--border))]/40">
          <h4 className="font-bold text-sm mb-4 flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>{uiText('auto.pages.624')}</h4>
          <ul className="text-sm space-y-3 text-[hsl(var(--muted-foreground))]">
            <li className="flex gap-2.5 items-start"><CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0 mt-0.5" /> <span>{uiText('auto.pages.625')}</span></li>
            <li className="flex gap-2.5 items-start"><XCircle className="h-4 w-4 text-rose-500 shrink-0 mt-0.5" /> <span className="text-rose-500/90 font-medium">{uiText('auto.pages.626')}</span></li>
            <li className="flex gap-2.5 items-start"><Info className="h-4 w-4 text-[hsl(var(--primary))] shrink-0 mt-0.5" /> <span>{uiText('auto.pages.627')}</span></li>
            <li className="flex gap-2.5 items-start"><AlertTriangle className="h-4 w-4 text-amber-500 shrink-0 mt-0.5" /> <span className="font-medium text-amber-600/90 dark:text-amber-400/90">{uiText('auto.pages.628')}</span></li>
          </ul>
        </div>
        
        <div className="flex flex-col justify-center">
          <h4 className="font-bold text-sm mb-3 flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full bg-rose-500"></span>{uiText('auto.pages.629')}</h4>
          <div className="p-5 bg-rose-500/10 rounded-xl border border-rose-500/30 text-sm text-rose-700 dark:text-rose-400 relative group overflow-hidden">
            <div className="absolute top-0 right-0 w-full h-full bg-gradient-to-l from-rose-500/10 to-transparent opacity-0 group-hover:opacity-100 transition-opacity"></div>
            {uiText('auto.pages.630')} <strong className="text-rose-600 dark:text-rose-300 text-base mx-1">1.5% - 2%</strong> {uiText('auto.pages.631')}<br/><br/>
            {uiText('auto.pages.632')}
          </div>
        </div>
      </div>
    </div>

    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
      <div className="group p-6 bg-[hsl(var(--card))]/80 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-emerald-500/40 hover:shadow-lg transition-all duration-300 relative overflow-hidden cursor-default">
        <div className="absolute -top-6 -right-6 p-4 opacity-[0.03] group-hover:opacity-10 text-emerald-500 group-hover:scale-110 transition-all duration-500 rotate-12"><TrendingUp className="h-40 w-40" /></div>
        <div className="flex items-center gap-3 mb-4 relative z-10">
          <div className="p-2 rounded-lg bg-emerald-500/10 text-emerald-500"><TrendingUp className="h-5 w-5" /></div>
          <h4 className="font-black text-lg text-emerald-600 dark:text-emerald-400">{uiText('auto.pages.633')} <span className="text-sm font-medium opacity-70 ml-1">{uiText('auto.pages.634')}</span></h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed relative z-10">
          {uiText('auto.pages.635')} <strong className="text-emerald-600 dark:text-emerald-400">2%</strong> {uiText('auto.pages.636')}<br/>
          {uiText('auto.pages.637')} <strong className="text-emerald-600 dark:text-emerald-400">1.5%</strong> {uiText('auto.pages.638')}
        </p>
      </div>

      <div className="group p-6 bg-[hsl(var(--card))]/80 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-rose-500/40 hover:shadow-lg transition-all duration-300 relative overflow-hidden cursor-default">
        <div className="absolute -top-6 -right-6 p-4 opacity-[0.03] group-hover:opacity-10 text-rose-500 group-hover:scale-110 transition-all duration-500 -rotate-12"><Activity className="h-40 w-40" /></div>
        <div className="flex items-center gap-3 mb-4 relative z-10">
          <div className="p-2 rounded-lg bg-rose-500/10 text-rose-500"><Activity className="h-5 w-5" /></div>
          <h4 className="font-black text-lg text-rose-600 dark:text-rose-400">{uiText('auto.pages.639')} <span className="text-sm font-medium opacity-70 ml-1">{uiText('auto.pages.640')}</span></h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed relative z-10">
          {uiText('auto.pages.641')}<br/>
          {uiText('auto.pages.642')}
        </p>
      </div>
    </div>
  </div>
);

const CapitalContent = () => {
  const { strategy, saveStrategy, DEFAULT_STRATEGIES } = useCapitalStrategy();

  return (
    <div className="space-y-8 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
      <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4 mb-6">
        <div>
          <h2 className="text-xl font-bold text-[hsl(var(--foreground))]">{uiText('auto.pages.643')}</h2>
          <p className="text-sm text-[hsl(var(--muted-foreground))] mt-1">{uiText('auto.pages.644')}</p>
        </div>
        <div className="flex items-center gap-2 px-3 py-1.5 bg-[hsl(var(--primary))]/10 rounded-lg text-[hsl(var(--primary))] font-medium text-sm">
          <Wallet className="h-4 w-4" /> {uiText('auto.pages.645')} {strategy.label}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-6">
        {(Object.keys(DEFAULT_STRATEGIES) as CapitalScale[]).map((scale) => {
          const config = DEFAULT_STRATEGIES[scale];
          const isActive = strategy.scale === scale;
          
          return (
            <div 
              key={scale}
              onClick={() => saveStrategy(config)}
              className={cn(
                "group relative p-6 rounded-2xl border cursor-pointer transition-all duration-300",
                isActive 
                  ? "bg-[hsl(var(--card))] border-[hsl(var(--primary))] shadow-md shadow-[hsl(var(--primary))]/10 ring-1 ring-[hsl(var(--primary))]" 
                  : "bg-[hsl(var(--card))]/60 border-[hsl(var(--border))]/50 hover:border-[hsl(var(--primary))]/50 hover:shadow-sm"
              )}
            >
              {isActive && (
                <div className="absolute top-4 right-4">
                  <CheckCircle2 className="h-5 w-5 text-[hsl(var(--primary))]" />
                </div>
              )}
              
              <div className={cn(
                "w-12 h-12 rounded-xl flex items-center justify-center mb-4 transition-colors",
                isActive ? "bg-[hsl(var(--primary))]/10 text-[hsl(var(--primary))]" : "bg-[hsl(var(--muted))] text-[hsl(var(--muted-foreground))] group-hover:text-[hsl(var(--primary))] group-hover:bg-[hsl(var(--primary))]/5"
              )}>
                {scale === 'SMALL' && <Target className="h-6 w-6" />}
                {scale === 'MEDIUM' && <Activity className="h-6 w-6" />}
                {scale === 'LARGE' && <ShieldAlert className="h-6 w-6" />}
                {scale === 'WHALE' && <BarChart3 className="h-6 w-6" />}
              </div>
              
              <h3 className={cn("text-lg font-bold mb-2", isActive ? "text-[hsl(var(--foreground))]" : "text-[hsl(var(--muted-foreground))] group-hover:text-[hsl(var(--foreground))]")}>
                {config.label.split(' ')[0]}
              </h3>
              <div className="text-sm text-[hsl(var(--muted-foreground))] mb-4 font-mono bg-[hsl(var(--muted))]/50 px-2 py-1 rounded inline-block">
                {config.label.split(' ')[1]} {config.label.split(' ')[2]} {config.label.split(' ')[3]}
              </div>
              
              <ul className="space-y-3 text-sm">
                <li className="flex items-start gap-2">
                  <div className="mt-0.5 w-1.5 h-1.5 rounded-full bg-blue-400 shrink-0" />
                  <span className="text-[hsl(var(--secondary-foreground))]"><span className="font-medium">{uiText('auto.pages.646')}</span> {config.maxPositionPct}%</span>
                </li>
                <li className="flex items-start gap-2">
                  <div className="mt-0.5 w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0" />
                  <span className="text-[hsl(var(--secondary-foreground))]"><span className="font-medium">{uiText('auto.pages.647')}</span> {uiText('auto.pages.648')} {config.t0BatchPct}%</span>
                </li>
                <li className="flex items-start gap-2">
                  <div className="mt-0.5 w-1.5 h-1.5 rounded-full bg-rose-400 shrink-0" />
                  <span className="text-[hsl(var(--secondary-foreground))]"><span className="font-medium">{uiText('auto.pages.649')}</span> {config.stopLossAtrMultiplier.toFixed(1)} {uiText('auto.pages.650')}</span>
                </li>
              </ul>
            </div>
          );
        })}
      </div>

      <div className="p-6 bg-gradient-to-br from-[hsl(var(--card))] to-[hsl(var(--background))] rounded-2xl border border-[hsl(var(--border))]/60 shadow-sm">
        <h3 className="text-lg font-bold mb-4 flex items-center gap-2">
          <div className="p-1.5 rounded-lg bg-[hsl(var(--primary))]/10">
            <Info className="h-5 w-5 text-[hsl(var(--primary))]" />
          </div>
          {uiText('auto.pages.651')}
        </h3>
        <div className="grid md:grid-cols-3 gap-6">
          <div className="p-4 rounded-xl bg-emerald-500/5 border border-emerald-500/10">
            <h4 className="font-bold text-emerald-600 dark:text-emerald-400 mb-2 flex items-center gap-2"><TrendingUp className="h-4 w-4" /> {uiText('auto.pages.652')}</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))]">{uiText('auto.pages.653')}</p>
          </div>
          <div className="p-4 rounded-xl bg-amber-500/5 border border-amber-500/10">
            <h4 className="font-bold text-amber-600 dark:text-amber-400 mb-2 flex items-center gap-2"><Activity className="h-4 w-4" /> {uiText('auto.pages.654')}</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))]">{uiText('auto.pages.655')}</p>
          </div>
          <div className="p-4 rounded-xl bg-rose-500/5 border border-rose-500/10">
            <h4 className="font-bold text-rose-600 dark:text-rose-400 mb-2 flex items-center gap-2"><ArrowDownRight className="h-4 w-4" /> {uiText('auto.pages.656')}</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))]">{uiText('auto.pages.657')}</p>
          </div>
        </div>
      </div>
    </div>
  );
};

export const TradingPlaybookPage: React.FC = () => {
  const [activeTab, setActiveTab] = useState<TabId>('trend');

  const tabs: TabConfig[] = [
    { id: 'premarket', label: '开盘作战指引 (Playbook)', icon: Compass },
    { id: 'trend', label: '趋势框架', icon: TrendingUp },
    { id: 'signal', label: '信号系统', icon: Radio },
    { id: 'rules', label: '五大规则', icon: CheckSquare },
    { id: 't0', label: 'T0规则', icon: Clock },
    { id: 'capital', label: '资金策略', icon: Wallet },
    { id: 'turnover', label: '换手率', icon: Activity },
  ];

  return (
    <div className="w-full h-full min-h-screen bg-[hsl(var(--background))]">
      <div className="px-4 py-4 sm:px-6 lg:px-8 max-w-[1600px] mx-auto">
        <header className="mb-6 flex items-center gap-4">
          <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-primary-gradient shadow-sm text-[hsl(var(--primary-foreground))]">
            <BookOpen className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-[hsl(var(--foreground))] sm:text-3xl">
              {uiText('auto.pages.658')}
            </h1>
            <p className="mt-2 text-sm text-[hsl(var(--muted-foreground))] max-w-2xl">
              {uiText('auto.pages.659')}
            </p>
          </div>
        </header>

        <div className="w-full">
          <p className="sr-only">{uiText('auto.pages.660')}</p>
          <div className="border-b border-[hsl(var(--border))] mb-6">
            <nav className="-mb-px flex space-x-8 overflow-x-auto" aria-label="Tabs">
              {tabs.map((tab) => {
                const Icon = tab.icon;
                const isActive = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    onClick={() => setActiveTab(tab.id)}
                    className={cn(
                      'group inline-flex items-center gap-2 border-b-2 py-4 px-1 text-sm font-medium transition-colors whitespace-nowrap cursor-pointer',
                      isActive
                        ? 'border-[hsl(var(--primary))] text-[hsl(var(--primary))]'
                        : 'border-transparent text-[hsl(var(--muted-foreground))] hover:border-[hsl(var(--border))] hover:text-[hsl(var(--foreground))]'
                    )}
                  >
                    <Icon className={cn(
                      'h-4 w-4',
                      isActive ? 'text-[hsl(var(--primary))]' : 'text-[hsl(var(--muted-foreground))] group-hover:text-[hsl(var(--foreground))]'
                    )} />
                    {tab.label}
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="bg-[hsl(var(--base))] rounded-2xl border border-[hsl(var(--border))] p-6 sm:p-8 shadow-sm min-h-[500px]">
            {activeTab === 'premarket' && <PreMarketPlaybookConsole />}
            {activeTab === 'trend' && <TrendContent />}
            {activeTab === 'signal' && <SignalContent />}
            {activeTab === 'rules' && <RulesContent />}
            {activeTab === 't0' && <T0Content />}
            {activeTab === 'capital' && <CapitalContent />}
            {activeTab === 'turnover' && <TurnoverMonitorTab />}
          </div>
        </div>
      </div>
    </div>
  );
};

export default TradingPlaybookPage;
