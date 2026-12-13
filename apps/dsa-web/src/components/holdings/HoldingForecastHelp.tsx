/**
 * 持仓行「下一交易日 OHLC 四价预测条」的「?」帮助说明（2026-12-13）
 *
 * 背景：紫色价格标尺、置信度徽标、两个百分比经常被问「这是什么意思」。
 * 把口径写进面板自带的帮助弹窗，让新用户/隔了很久再回来的用户无需翻代码或问人。
 *
 * 设计：
 * - 复用全站 Tooltip（hover 一句摘要）+ Modal（点击看完整说明），不另造交互；
 * - 纯静态内容，不发请求、不依赖行情数据，四价预测条未出现时也能作为功能说明查阅；
 * - ESC / 遮罩 / 关闭按钮三种关闭方式，键盘可达。
 */

import { CircleHelp } from 'lucide-react';
import { useEffect, useState } from 'react';
import type React from 'react';
import { Modal, Tooltip } from '../common';

/** 帮助按钮的简短摘要（hover 时出现）。 */
const HELP_SUMMARY = '四价预测条 · 紫色标尺怎么读';

function HelpSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold text-foreground">{title}</h3>
      <div className="space-y-1.5 text-[13px] leading-6 text-secondary-text">{children}</div>
    </section>
  );
}

function Key({ children }: { children: React.ReactNode }) {
  return <strong className="font-medium text-foreground">{children}</strong>;
}

/**
 * 迷你价格标尺示意：复刻 HoldingOhlcStrip 的视觉语言（用分众传媒 002027 的真实数字），
 * 让用户把「紫带 / 粗块 / 细线 / 图例」与下面的文字条目一一对上。
 */
function RulerDemo() {
  return (
    <div className="rounded-lg border border-violet-500/25 bg-violet-500/[0.04] px-3 py-3">
      <div className="relative h-8">
        <div className="absolute inset-x-0 top-1/2 h-px bg-border/70" />
        <div
          className="absolute top-[calc(50%-4px)] h-2 rounded-full bg-violet-500/40"
          style={{ left: '68%', width: '25%' }}
          title="预测区间 5.63~5.70"
        />
        <span className="absolute top-1 h-6 w-px bg-sky-400" style={{ left: '7%' }} title="成本 5.46" />
        <span className="absolute top-1 h-6 w-px bg-foreground/60" style={{ left: '79%' }} title="现价 5.66" />
        <span
          className="absolute top-0.5 h-7 w-2 -translate-x-1/2 rounded-sm bg-secondary-text"
          style={{ left: '79%' }}
          title="预测收盘 5.66"
        />
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted-text">
        <span className="whitespace-nowrap">
          <i className="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-sky-400" />成本 5.46
        </span>
        <span className="whitespace-nowrap">
          <i className="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-foreground/60" />现价 5.66
        </span>
        <span className="ml-auto whitespace-nowrap">停板 5.09~6.23</span>
      </div>
      <p className="mt-2 text-[11px] leading-5 text-muted-text">
        示意：分众传媒 002027，预测 5.63~5.70，成本 5.46 落在区间之外 —— 坐标被拉宽，紫带因此只占右侧一段，属正常现象。
      </p>
    </div>
  );
}

/** 弹窗正文：与 HoldingOhlcStrip / ohlc_forecast.py 的口径逐条对应。 */
export function HoldingForecastHelpContent() {
  return (
    <div className="space-y-5" data-testid="holding-forecast-help-content">
      <p className="text-[13px] leading-6 text-secondary-text">
        持仓行里的紫色条是「<Key>下一交易日 OHLC 四价预测</Key>」的可视化：把模型给出的开、高、低、收，
        翻译成「<Key>我这个仓位的盈亏位置</Key>」和「<Key>这个预测有多可信</Key>」。
        点击预测条可展开 / 收起下方的价格标尺（所有持仓行同步切换）。
        若当前面板没有出现紫色预测条，说明该入口尚未接入实时四价预测，以下口径在已接入的持仓面板同样适用。
      </p>

      <HelpSection title="1 · 一行数字怎么读">
        <p><Key>开 / 高 / 低 / 收</Key>：模型预测的下一交易日四个价格，不是当前行情；收盘价按 A 股习惯涨红跌绿。</p>
        <p><Key>0.00% / +0.84%</Key>：预测收盘相对<Key>前收</Key>的涨跌幅。</p>
        <p><Key>较成本 +3.66%</Key>：预测收盘相对<Key>你的持仓成本价</Key>的盈亏，这是持仓者最关心的结论。两个百分比基准不同，数值不同是正常的。</p>
        <p><Key>置信 低 43% / 高 77%</Key>：动量与研判一致性的代理分（≥68% 高、≥45% 中、否则低），低置信度用琥珀色警示。
          注意它<Key>不是胜率、不是「有 43% 概率上涨」</Key>，低置信度只作参考。</p>
        <p><Key>✓自洽</Key>：四价通过硬约束校验 —— 价格为正、高 ≥ max(开,收)、低 ≤ min(开,收)、不越过涨跌停；不通过会显示「⚠校验」。</p>
      </HelpSection>

      <HelpSection title="2 · 紫色标尺怎么读">
        <RulerDemo />
        <p><Key>浅紫圆角带</Key> = 预测区间 [低, 高]；<Key>粗方块</Key> = 预测收盘（涨红 / 跌绿 / 平灰）。</p>
        <p><Key>细竖线</Key> = 成本（天蓝）、现价（灰）、止损（绿）、止盈（红）；没设置的价位不会画出来。</p>
        <p><Key>左下角图例</Key>是竖线的颜色对照；<Key>右下角「停板 5.09~6.23」</Key>是前收 ±10%（创业板 / 科创板 20%、北交所 30%）的涨跌停边界，只是参考，<Key>不是预测区间</Key>。</p>
        <p>坐标由「预测低 / 预测高 / 成本 / 现价 / 止损 / 止盈」取最小最大值，再向两端各留 8% 余量得出。
          成本离预测区间越远，紫带看起来越短：华谊集团 600623 的成本 8.32 落在 8.28~8.46 内，紫带就几乎铺满整条。</p>
      </HelpSection>

      <HelpSection title="3 · 为什么这样画 / 使用提醒">
        <p>涨跌停带<Key>不纳入坐标</Key>：它是 ±10% 的边界，一旦纳入会把成本、现价、预测价全挤在中间一小段，反而看不清。</p>
        <p>置信度与自洽校验强制露出，是为了避免把「模型档」当成确定结论。</p>
        <p>预测数据前端 60s 轮询、服务端 30s 缓存；某只票取数失败时静默不显示这条，不影响持仓面板其它功能。</p>
        <p>本条<Key>只做展示，不会自动下单</Key>；交易仍需手动点击「平仓 / 做T / 增仓」并确认。</p>
      </HelpSection>

      <p className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-[11px] leading-5 text-muted-text">
        口径来源：前端 HoldingOhlcStrip.tsx / useHoldingsOhlcForecast.ts，后端 src/services/ohlc_forecast.py。
      </p>
    </div>
  );
}

export interface HoldingForecastHelpButtonProps {
  className?: string;
}

/** 「?」帮助按钮：放在持仓面板头部刷新按钮左侧。 */
export const HoldingForecastHelpButton: React.FC<HoldingForecastHelpButtonProps> = ({ className }) => {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open]);

  return (
    <>
      <Tooltip content={HELP_SUMMARY}>
        <span className="inline-flex">
          <button
            type="button"
            data-testid="holding-forecast-help-trigger"
            aria-label="查看四价预测条说明"
            aria-expanded={open}
            onClick={() => setOpen(true)}
            className={
              'inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/50 text-muted-text transition-colors ' +
              'hover:border-primary/50 hover:bg-primary/10 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30 ' +
              (className ?? '')
            }
          >
            <CircleHelp aria-hidden="true" className="h-3.5 w-3.5" />
          </button>
        </span>
      </Tooltip>

      <Modal
        open={open}
        onCancel={() => setOpen(false)}
        title="持仓行 · 四价预测条怎么读"
        width={640}
        footer={null}
        bodyClassName="sm:px-6"
      >
        <HoldingForecastHelpContent />
      </Modal>
    </>
  );
};

export default HoldingForecastHelpButton;
