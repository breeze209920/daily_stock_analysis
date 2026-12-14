/**
 * 「四价强弱榜」口径说明帮助按钮（2026-12-14）
 *
 * 背景：原先页面常驻三段长说明（口径收敛 / 全市场覆盖 / 目标日回退），
 * 合计占两整块高度；内容逐字不变，只把展示方式收进标题栏一枚「?」帮助弹窗，
 * 页面改留一行动态摘要，减少页面占位（用户明确要求）。
 *
 * 设计：与 HoldingForecastHelpButton 同款交互——Tooltip 一句摘要 + 点击开 Modal，
 * ESC / 遮罩 / 关闭按钮三种关闭方式；纯展示，不发请求、不改变任何榜单口径。
 */
import { CircleHelp } from 'lucide-react';
import { useEffect, useState } from 'react';
import type React from 'react';
import { Modal, Tooltip } from '../common';
import { cn } from '../../utils/cn';

/** hover 摘要：一句话点明弹窗里有什么。 */
const HELP_SUMMARY = '预测口径 / 全市场覆盖 / 目标日回退 · 完整说明';

function HelpSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold text-foreground">{title}</h3>
      <div className="space-y-1.5 text-smToken leading-6 text-secondary-text">{children}</div>
    </section>
  );
}

export interface FourPriceRankHelpButtonProps {
  /** 口径收敛全文（auto.components.665）。 */
  caliberText: string;
  /** 全市场覆盖全文（scopeFull / scopePartial，已代入动态参数）。 */
  scopeText: string;
  /** 目标日回退全文（scopeFallback，已代入动态参数）；未回退时为 null。 */
  fallbackText?: string | null;
  className?: string;
}

/** 标题栏「?」帮助按钮：点击展开三段完整口径说明。 */
export const FourPriceRankHelpButton: React.FC<FourPriceRankHelpButtonProps> = ({
  caliberText,
  scopeText,
  fallbackText,
  className,
}) => {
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
            data-testid="four-price-rank-help-trigger"
            aria-label="查看四价强弱榜口径说明"
            aria-expanded={open}
            onClick={() => setOpen(true)}
            className={cn(
              'rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:border-primary/50 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30',
              className ?? '',
            )}
          >
            <CircleHelp aria-hidden="true" className="h-3 w-3" />
          </button>
        </span>
      </Tooltip>

      <Modal
        open={open}
        onCancel={() => setOpen(false)}
        title="四价强弱榜 · 口径与覆盖说明"
        width={640}
        footer={null}
        bodyClassName="sm:px-6"
      >
        <div className="space-y-5" data-testid="four-price-rank-help-content">
          <HelpSection title="1 · 预测来源口径（单选严格）">
            <p>{caliberText}</p>
          </HelpSection>
          <HelpSection title="2 · 全市场覆盖与四种排序依据">
            <p>{scopeText}</p>
          </HelpSection>
          {fallbackText ? (
            <HelpSection title="3 · 目标日回退">
              <p className="text-amber-500/90">{fallbackText}</p>
            </HelpSection>
          ) : null}
          <p className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-labelToken leading-5 text-muted-text">
            以上三段与页面摘要行同源：摘要只列动态值（目标日 / 覆盖率 / 回退进度），完整口径以本说明为准。
          </p>
        </div>
      </Modal>
    </>
  );
};

export default FourPriceRankHelpButton;
