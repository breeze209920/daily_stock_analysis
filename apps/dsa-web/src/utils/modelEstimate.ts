/**
 * 概率/胜率类数值的统一标注口径。
 *
 * 系统内所有「概率 / 胜率 / 置信度」均为模型估计值（非实测统计），
 * 必须在展示处显式标注，避免被误读为已验证的历史胜率。
 */
export const MODEL_ESTIMATE_SUFFIX = '（模型估计）';

/** 追加统一标注：用于表头、字段标签等短文案 */
export const withModelEstimate = (label: string): string => `${label}${MODEL_ESTIMATE_SUFFIX}`;

/** 面板级脚注说明：用于概率集中展示的卡片/面板底部 */
export const MODEL_ESTIMATE_NOTE =
  '上述概率/胜率/置信度均为模型估计值，非实测统计结果，仅供研究参考，不构成投资建议。';
