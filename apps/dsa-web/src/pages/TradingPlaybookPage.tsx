import React, { useState } from 'react';
import { BookOpen, TrendingUp, Radio, CheckSquare, Clock, AlertTriangle, Info, CheckCircle2, XCircle, ArrowUpRight, ArrowDownRight, Activity, Wallet, Target, ShieldAlert, BarChart3, Compass } from 'lucide-react';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import { cn } from '../utils/cn';
import { useCapitalStrategy } from '../hooks/useCapitalStrategy';
import type { CapitalScale } from '../hooks/useCapitalStrategy';
import { TurnoverMonitorTab } from '../components/playbook/TurnoverMonitorTab';
import { PreMarketPlaybookConsole } from '../components/playbook/PreMarketPlaybookConsole';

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
          <h4 className="font-bold text-lg bg-clip-text text-transparent bg-gradient-to-r from-emerald-500 to-emerald-300">上升趋势</h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] mb-4">多头排列，斜率向上</p>
        <ul className="text-sm space-y-2.5 text-[hsl(var(--secondary-foreground))] font-medium">
          <li className="flex gap-2 items-center"><CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" />短期 &gt; 中期 &gt; 长期</li>
          <li className="flex gap-2 items-center"><CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" />股价回调不破中期均线</li>
        </ul>
      </div>
      
      <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-rose-500/50 hover:shadow-[0_8px_30px_rgb(244_63_94/0.15)] hover:-translate-y-1 transition-all duration-300">
        <div className="flex items-center gap-3 mb-3 text-rose-500">
          <div className="p-2 rounded-xl bg-rose-500/10 text-rose-500 group-hover:scale-110 transition-transform">
            <ArrowDownRight className="h-5 w-5" />
          </div>
          <h4 className="font-bold text-lg bg-clip-text text-transparent bg-gradient-to-r from-rose-500 to-rose-300">下降趋势</h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] mb-4">空头排列，斜率向下</p>
        <ul className="text-sm space-y-2.5 text-[hsl(var(--secondary-foreground))] font-medium">
          <li className="flex gap-2 items-center"><XCircle className="h-4 w-4 text-rose-500 shrink-0" />短期 &lt; 中期 &lt; 长期</li>
          <li className="flex gap-2 items-center"><XCircle className="h-4 w-4 text-rose-500 shrink-0" />股价反弹不过中期均线</li>
        </ul>
      </div>

      <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-amber-500/50 hover:shadow-[0_8px_30px_rgb(245_158_11/0.15)] hover:-translate-y-1 transition-all duration-300">
        <div className="flex items-center gap-3 mb-3 text-amber-500">
          <div className="p-2 rounded-xl bg-amber-500/10 text-amber-500 group-hover:scale-110 transition-transform">
            <Activity className="h-5 w-5" />
          </div>
          <h4 className="font-bold text-lg bg-clip-text text-transparent bg-gradient-to-r from-amber-500 to-amber-300">震荡/横盘</h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] mb-4">无明显斜率，布林带收窄</p>
        <ul className="text-sm space-y-2.5 text-[hsl(var(--secondary-foreground))] font-medium">
          <li className="flex gap-2 items-center"><Info className="h-4 w-4 text-amber-500 shrink-0" />三线反复缠绕</li>
          <li className="flex gap-2 items-center"><Info className="h-4 w-4 text-amber-500 shrink-0" />箱体震荡，高抛低吸</li>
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
        核心参数与确认机制
      </h3>
      <div className="grid md:grid-cols-2 gap-8 relative z-10">
        <div className="space-y-2">
          <h4 className="font-bold text-sm text-foreground flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-[hsl(var(--primary))]"></span>指标参数 (三线)
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed pl-3.5">
            短期（如 MA5 / EMA8）、中期（如 MA20 / EMA21）、长期（如 MA60 / EMA55）。该系统直接与底层回测引擎配置联动对齐。
          </p>
        </div>
        <div className="space-y-2">
          <h4 className="font-bold text-sm text-foreground flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-[hsl(var(--primary))]"></span>转换与强度评估
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed pl-3.5">
            利用 MACD 的动能柱配合三线交叉判断趋势反转早期信号；根据均线乖离率 (BIAS) 动态判断趋势强度与超买超卖状态。
          </p>
        </div>
      </div>
    </div>
  </div>
);

const SignalContent = () => (
  <div className="space-y-6 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
      <div className="space-y-4">
        <h3 className="text-lg font-bold flex items-center gap-2 text-emerald-500 px-1">
          <div className="p-1.5 rounded-lg bg-emerald-500/10"><ArrowUpRight className="h-5 w-5" /></div> 买入信号 (Buy)
        </h3>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-emerald-500/20 hover:border-emerald-500/60 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3">
            <span className="px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-wider bg-emerald-500 text-white">S级</span>
            强底背离突破
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">下降趋势末期，MACD 形成底背离 + 放量突破中期均线，且长期均线走平，标志着反转确立。</p>
        </div>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-[hsl(var(--border))]/60 hover:border-[hsl(var(--primary))]/50 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3">
            <span className="px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-wider bg-[hsl(var(--primary))] text-white">A级</span>
            顺势回调确认
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">上升趋势中的缩量回调至短期或中期均线附近，出现明确止跌K线组合（如锤子线、孕线）。</p>
        </div>
      </div>
      
      <div className="space-y-4">
        <h3 className="text-lg font-bold flex items-center gap-2 text-rose-500 px-1">
          <div className="p-1.5 rounded-lg bg-rose-500/10"><ArrowDownRight className="h-5 w-5" /></div> 卖出信号 (Sell)
        </h3>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-rose-500/20 hover:border-rose-500/60 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3 text-rose-600 dark:text-rose-400">
            <span className="px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-wider bg-rose-500 text-white">绝对卖出</span>
            无条件止损信号
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">跌破关键支撑位或中期均线，且趋势确认为有效跌破（如收盘价连续两日低于该线，或单日实体跌幅超 3%）。</p>
        </div>
        <div className="group p-5 bg-[hsl(var(--card))]/60 backdrop-blur-sm rounded-2xl border border-[hsl(var(--border))]/60 hover:border-amber-500/50 hover:shadow-md transition-all">
          <h4 className="font-bold text-sm flex items-center gap-2 mb-3">
            <span className="px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-wider bg-amber-500 text-white">警示</span>
            止盈/衰竭信号
          </h4>
          <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed">上升趋势中价格极度发散（乖离率过大），伴随高位放量滞涨或 MACD 顶背离，随时准备落袋为安。</p>
        </div>
      </div>
    </div>

    <div className="mt-6 p-5 bg-gradient-to-r from-amber-500/10 to-transparent rounded-2xl border border-amber-500/20 text-amber-700 dark:text-amber-400 flex gap-4 items-start shadow-sm">
      <div className="p-2 rounded-full bg-amber-500/20 text-amber-600 shrink-0">
        <AlertTriangle className="h-5 w-5" />
      </div>
      <div>
        <strong className="block mb-1 text-sm font-bold">系统级过滤机制 (Filter)</strong>
        <p className="text-sm opacity-90 leading-relaxed">利用大盘温度计环境过滤（大盘处于极度弱势时，主动屏蔽个股的 A 级买入信号）；利用成交量特征过滤（无量突破直接视为假突破，剥夺买点资格）。</p>
      </div>
    </div>
  </div>
);

const RulesContent = () => (
  <div className="space-y-6 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="p-5 bg-gradient-to-r from-rose-500/10 to-rose-500/5 rounded-2xl border border-rose-500/20 text-rose-700 dark:text-rose-400 mb-8 flex items-center gap-4">
      <div className="p-3 bg-rose-500/20 rounded-xl text-rose-600">
        <AlertTriangle className="h-6 w-6" />
      </div>
      <div>
        <h3 className="font-bold text-lg mb-0.5">核心交易纪律（不可逾越）</h3>
        <p className="text-sm opacity-80">纪律是克服人性弱点的唯一武器。以下五大规则必须被无条件刻入每一次交易决策。</p>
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
  <div className="space-y-6 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
    <div className="p-6 md:p-8 bg-gradient-to-br from-[hsl(var(--card))] to-[hsl(var(--background))] rounded-2xl border border-[hsl(var(--border))]/60 shadow-sm relative overflow-hidden">
      <div className="absolute top-0 right-0 p-8 opacity-[0.03] text-[hsl(var(--foreground))] pointer-events-none">
        <Clock className="w-48 h-48 -mt-10 -mr-10" />
      </div>
      <h3 className="text-xl font-bold mb-3 flex items-center gap-3">
        <div className="p-2 rounded-xl bg-[hsl(var(--primary))]/10 text-[hsl(var(--primary))]"><Clock className="h-6 w-6" /></div>
        T+0 盘中操作规则
      </h3>
      <p className="text-sm text-[hsl(var(--muted-foreground))] mb-8 max-w-3xl leading-relaxed">
        在绝对不增加隔夜底仓风险的前提下，利用日内的波动特征做高抛低吸，积少成多降低持仓成本。
      </p>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-8 relative z-10">
        <div className="bg-[hsl(var(--background))]/50 p-5 rounded-xl border border-[hsl(var(--border))]/40">
          <h4 className="font-bold text-sm mb-4 flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>适用场景与限制</h4>
          <ul className="text-sm space-y-3 text-[hsl(var(--muted-foreground))]">
            <li className="flex gap-2.5 items-start"><CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0 mt-0.5" /> <span>只在活跃震荡期或稳健上升期，且拥有高流动性底仓时操作。</span></li>
            <li className="flex gap-2.5 items-start"><XCircle className="h-4 w-4 text-rose-500 shrink-0 mt-0.5" /> <span className="text-rose-500/90 font-medium">单边暴跌的股票严禁做 T，切勿接飞刀。</span></li>
            <li className="flex gap-2.5 items-start"><Info className="h-4 w-4 text-[hsl(var(--primary))] shrink-0 mt-0.5" /> <span>单日 T+0 动用资金或底仓比例最高不超过总仓位的 50%。</span></li>
            <li className="flex gap-2.5 items-start"><AlertTriangle className="h-4 w-4 text-amber-500 shrink-0 mt-0.5" /> <span className="font-medium text-amber-600/90 dark:text-amber-400/90">必须在收盘前完成对等双向交易，严禁将日内浮亏熬成隔夜加仓。</span></li>
          </ul>
        </div>
        
        <div className="flex flex-col justify-center">
          <h4 className="font-bold text-sm mb-3 flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full bg-rose-500"></span>绝对红线：日内止损</h4>
          <div className="p-5 bg-rose-500/10 rounded-xl border border-rose-500/30 text-sm text-rose-700 dark:text-rose-400 relative group overflow-hidden">
            <div className="absolute top-0 right-0 w-full h-full bg-gradient-to-l from-rose-500/10 to-transparent opacity-0 group-hover:opacity-100 transition-opacity"></div>
            当做 T 的交易部分浮亏超过 <strong className="text-rose-600 dark:text-rose-300 text-base mx-1">1.5% - 2%</strong> 时，说明分时判断彻底错误。<br/><br/>
            必须在尾盘前无条件平仓认错，防止“做 T”最后演变成被动“加重套牢”。
          </div>
        </div>
      </div>
    </div>

    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
      <div className="group p-6 bg-[hsl(var(--card))]/80 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-emerald-500/40 hover:shadow-lg transition-all duration-300 relative overflow-hidden cursor-default">
        <div className="absolute -top-6 -right-6 p-4 opacity-[0.03] group-hover:opacity-10 text-emerald-500 group-hover:scale-110 transition-all duration-500 rotate-12"><TrendingUp className="h-40 w-40" /></div>
        <div className="flex items-center gap-3 mb-4 relative z-10">
          <div className="p-2 rounded-lg bg-emerald-500/10 text-emerald-500"><TrendingUp className="h-5 w-5" /></div>
          <h4 className="font-black text-lg text-emerald-600 dark:text-emerald-400">正 T <span className="text-sm font-medium opacity-70 ml-1">(先买后卖)</span></h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed relative z-10">
          当分时图发生急跌，价格大幅偏离 VWAP (成交量加权均价) <strong className="text-emerald-600 dark:text-emerald-400">2%</strong> 以上且底部出现量能放大支撑时，果断买入；<br/>
          待分时线回归均价或反弹 <strong className="text-emerald-600 dark:text-emerald-400">1.5%</strong> 左右，立即卖出相同数量筹码。
        </p>
      </div>

      <div className="group p-6 bg-[hsl(var(--card))]/80 backdrop-blur-md rounded-2xl border border-[hsl(var(--border))]/50 hover:border-rose-500/40 hover:shadow-lg transition-all duration-300 relative overflow-hidden cursor-default">
        <div className="absolute -top-6 -right-6 p-4 opacity-[0.03] group-hover:opacity-10 text-rose-500 group-hover:scale-110 transition-all duration-500 -rotate-12"><Activity className="h-40 w-40" /></div>
        <div className="flex items-center gap-3 mb-4 relative z-10">
          <div className="p-2 rounded-lg bg-rose-500/10 text-rose-500"><Activity className="h-5 w-5" /></div>
          <h4 className="font-black text-lg text-rose-600 dark:text-rose-400">反 T <span className="text-sm font-medium opacity-70 ml-1">(先卖后买)</span></h4>
        </div>
        <p className="text-sm text-[hsl(var(--muted-foreground))] leading-relaxed relative z-10">
          当股价出现直线脉冲拉升，但下方毫无量能跟随，或逼近重要阻力位时，果断卖出底仓；<br/>
          待股价自然回落至分时均线支撑或出现急跌企稳信号时，接回相同数量筹码。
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
          <h2 className="text-xl font-bold text-[hsl(var(--foreground))]">定制您的资金管理方案</h2>
          <p className="text-sm text-[hsl(var(--muted-foreground))] mt-1">系统将根据您选择的资金体量，动态调整自动盯盘与做 T 的风控参数及仓位建议。</p>
        </div>
        <div className="flex items-center gap-2 px-3 py-1.5 bg-[hsl(var(--primary))]/10 rounded-lg text-[hsl(var(--primary))] font-medium text-sm">
          <Wallet className="h-4 w-4" /> 当前生效: {strategy.label}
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
                  <span className="text-[hsl(var(--secondary-foreground))]"><span className="font-medium">单票仓位上限:</span> {config.maxPositionPct}%</span>
                </li>
                <li className="flex items-start gap-2">
                  <div className="mt-0.5 w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0" />
                  <span className="text-[hsl(var(--secondary-foreground))]"><span className="font-medium">建议做T比例:</span> 占仓位 {config.t0BatchPct}%</span>
                </li>
                <li className="flex items-start gap-2">
                  <div className="mt-0.5 w-1.5 h-1.5 rounded-full bg-rose-400 shrink-0" />
                  <span className="text-[hsl(var(--secondary-foreground))]"><span className="font-medium">动态止损乘数:</span> {config.stopLossAtrMultiplier.toFixed(1)} 倍</span>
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
          不同市场环境的适配指引
        </h3>
        <div className="grid md:grid-cols-3 gap-6">
          <div className="p-4 rounded-xl bg-emerald-500/5 border border-emerald-500/10">
            <h4 className="font-bold text-emerald-600 dark:text-emerald-400 mb-2 flex items-center gap-2"><TrendingUp className="h-4 w-4" /> 牛市环境</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))]">各类资金均可适度放宽最大仓位限制。小资金可专注核心领涨龙头满仓做T；大资金可将底仓比例由 50% 提升至 70% 减少做 T 频率以免卖飞。</p>
          </div>
          <div className="p-4 rounded-xl bg-amber-500/5 border border-amber-500/10">
            <h4 className="font-bold text-amber-600 dark:text-amber-400 mb-2 flex items-center gap-2"><Activity className="h-4 w-4" /> 震荡市环境</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))]">做 T (波段与日内) 的黄金期。中等资金可发挥最大效用，通过 3-5 只股票的动态网格反复收割；严格执行网格区间，不要追高突破。</p>
          </div>
          <div className="p-4 rounded-xl bg-rose-500/5 border border-rose-500/10">
            <h4 className="font-bold text-rose-600 dark:text-rose-400 mb-2 flex items-center gap-2"><ArrowDownRight className="h-4 w-4" /> 熊市环境</h4>
            <p className="text-sm text-[hsl(var(--muted-foreground))]">防守第一。大资金需强制降低股票类资产配置至 30% 以下，停止网格补仓；小资金只做高频超跌反弹 T，收盘必须平掉 T 仓，不过夜。</p>
          </div>
        </div>
      </div>
    </div>
  );
};

export const TradingPlaybookPage: React.FC = () => {
  const { t } = useUiLanguage();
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
              {t('layout.nav.playbook')}
            </h1>
            <p className="mt-2 text-sm text-[hsl(var(--muted-foreground))] max-w-2xl">
              开盘前 30 分钟作战指引、集合竞价真实性评估、早盘龙头量能承接监控与盘中均价线防守纪律。
            </p>
          </div>
        </header>

        <div className="w-full">
          <p className="sr-only">三线走势与趋势判定框架及规则总结，作为日常分析与量化回测的理论基础。</p>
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
