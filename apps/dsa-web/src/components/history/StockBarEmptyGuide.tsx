import type React from 'react';
import { Clock3, LayoutDashboard, Plus, Search } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';

interface StockBarEmptyGuideProps {
  /** 展开顶部「添加」搜索框，引导用户提交第一只股票的分析。 */
  onStartAdd: () => void;
  /** 添加搜索框已展开时隐藏重复的引导按钮。 */
  addOpen?: boolean;
}

/**
 * 个股栏空态引导：新账号登录后个股栏没有任何记录时展示，
 * 用三步说明「怎么让数据出现」，避免空白页面被误读为产品未生效。
 */
export const StockBarEmptyGuide: React.FC<StockBarEmptyGuideProps> = ({ onStartAdd, addOpen = false }) => {
  const { t } = useUiLanguage();

  const steps: { Icon: React.ElementType; title: string; desc: string }[] = [
    { Icon: Search, title: t('stockBar.guideStep1Title'), desc: t('stockBar.guideStep1Desc') },
    { Icon: Clock3, title: t('stockBar.guideStep2Title'), desc: t('stockBar.guideStep2Desc') },
    { Icon: LayoutDashboard, title: t('stockBar.guideStep3Title'), desc: t('stockBar.guideStep3Desc') },
  ];

  return (
    <div
      data-testid="stock-bar-empty-guide"
      className="rounded-xl border border-dashed border-border/60 bg-surface/40 px-3 py-3.5"
    >
      <div className="text-center">
        <h3 className="text-xs font-semibold text-secondary-text">{t('stockBar.emptyTitle')}</h3>
        <p className="mt-1 text-caption text-muted-text">{t('stockBar.guideSubtitle')}</p>
      </div>

      <ol className="mt-3 space-y-2.5">
        {steps.map((step, index) => {
          const StepIcon = step.Icon;
          return (
            <li key={step.title} className="flex items-start gap-2 text-left">
              <span
                aria-hidden="true"
                className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary/15 text-caption font-bold text-primary"
              >
                {index + 1}
              </span>
              <span className="min-w-0">
                <span className="flex items-center gap-1 text-labelToken font-semibold text-foreground">
                  <StepIcon className="h-3 w-3 shrink-0 text-primary" aria-hidden="true" />
                  {step.title}
                </span>
                <span className="mt-0.5 block text-caption leading-relaxed text-muted-text">{step.desc}</span>
              </span>
            </li>
          );
        })}
      </ol>

      {!addOpen ? (
        <button
          type="button"
          onClick={onStartAdd}
          className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-lg bg-primary px-3 py-2 text-labelToken font-semibold text-primary-foreground transition-opacity hover:opacity-90 focus:outline-none"
        >
          <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {t('stockBar.guideAddFirst')}
        </button>
      ) : null}
    </div>
  );
};
