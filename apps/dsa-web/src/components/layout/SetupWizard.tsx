import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Settings, Key, BarChart2 } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { Button } from '../common';
import type { SetupStatusResponse } from '../../types/systemConfig';
import { uiText } from '../../i18n/translate';
import { useFocusTrap } from '../../hooks/useFocusTrap';

interface SetupWizardProps {
  status: SetupStatusResponse | null;
  onClose: () => void;
}

export const SetupWizard: React.FC<SetupWizardProps> = ({ status, onClose }) => {
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const active = Boolean(status && !status.isComplete);
  useFocusTrap(dialogRef, active);

  // 首次配置引导：Esc 可跳过（与其它弹层一致）
  useEffect(() => {
    if (!active) return undefined;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [active, onClose]);

  if (!active || !status) return null;

  const steps = [
    {
      title: '欢迎使用智能投资助理',
      desc: '只需两步，即可开启您的AI量化投资之旅。',
      icon: <Settings className="w-12 h-12 text-primary" />,
      action: '开始配置'
    },
    {
      title: '配置 AI 大脑',
      desc: '请在设置页面填入您的 OpenAI/DeepSeek API Key。这是系统进行深度金融分析的灵魂。',
      icon: <Key className="w-12 h-12 text-blue-500" />,
      action: '去配置 API'
    },
    {
      title: '添加您的自选股',
      desc: '输入您关注的股票代码（如 600519，AAPL），系统将每天为您自动生成独家深度研报。',
      icon: <BarChart2 className="w-12 h-12 text-green-500" />,
      action: '去添加自选股'
    }
  ];

  const handleNext = () => {
    if (step === 0) setStep(1);
    else if (step === 1) {
      navigate('/settings');
      onClose();
    } else if (step === 2) {
      navigate('/settings');
      onClose();
    }
  };

  const handleSkip = () => {
    onClose();
  };

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        className="fixed inset-0 z-drawer flex items-center justify-center bg-background/80 backdrop-blur-md"
      >
        <motion.div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-label={steps[step].title}
          tabIndex={-1}
          initial={{ scale: 0.9, y: 20 }}
          animate={{ scale: 1, y: 0 }}
          exit={{ scale: 0.9, y: 20 }}
          className="relative w-full max-w-md overflow-hidden rounded-3xl border border-border/50 bg-card p-6 shadow-2xl outline-none sm:p-8"
        >
          {/* Progress dots */}
          <div className="flex justify-center gap-2 mb-8">
            {steps.map((_, i) => (
              <div
                key={i}
                className={`h-2 rounded-full transition-all duration-300 ${
                  i === step ? 'w-8 bg-primary' : 'w-2 bg-muted'
                }`}
              />
            ))}
          </div>

          <div className="flex flex-col items-center text-center">
            <motion.div
              key={step}
              initial={{ opacity: 0, x: 20 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -20 }}
              className="flex flex-col items-center"
            >
              <div className="flex items-center justify-center w-24 h-24 mb-6 rounded-full bg-muted/50">
                {steps[step].icon}
              </div>
              <h2 className="mb-2 text-2xl font-bold tracking-tight text-foreground">
                {steps[step].title}
              </h2>
              <p className="mb-8 leading-relaxed text-muted-text">
                {steps[step].desc}
              </p>
            </motion.div>

            <div className="flex flex-col w-full gap-3">
              <Button onClick={handleNext} className="w-full h-12 text-lg rounded-xl btn-primary">
                {steps[step].action}
              </Button>
              <Button variant="ghost" onClick={handleSkip} className="w-full text-muted-text hover:text-foreground">
                {uiText('auto.components.1631')}
              </Button>
            </div>
          </div>
        </motion.div>
      </motion.div>
    </AnimatePresence>
  );
};
