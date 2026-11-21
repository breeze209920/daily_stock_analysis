/**
 * 「一键多维度问股」共享模板：固定四维措辞。
 *
 * 由报告卡片标题位的按钮触发：跳转 /chat 并带上 auto=dims，问股页据此自动发送。
 */

export const MULTI_DIMENSION_ASK_FLAG = 'dims';

/** 四个分析维度（顺序即提问顺序） */
export const MULTI_DIMENSION_ASK_DIMENSIONS = [
  '1) 技术面：当前趋势结构（均线排列、关键支撑/阻力位）、量能与换手、近期K线形态，给出多空判断。',
  '2) 基本面：估值水平、最新业绩与增速、所处行业景气度与竞争格局。',
  '3) 资金与情绪面：主力资金流向、板块热度与联动、近期消息面/公告影响。',
  '4) 风险与操作建议：主要风险点、支撑位/阻力位/止损位、建议仓位与操作节奏。',
] as const;

/** 拼接可直接发送的多维度问股提示词 */
export function buildMultiDimensionAskPrompt(
  name: string | null | undefined,
  code: string | null | undefined,
): string {
  const stockName = (name || '').trim();
  const stockCode = (code || '').trim();
  const subject = stockName && stockCode ? `${stockName}（${stockCode}）` : stockName || stockCode;
  return [
    `请对 ${subject} 做一次多维度分析，按以下四个维度逐项给出结论，并在最后汇总成一句话操作建议：`,
    ...MULTI_DIMENSION_ASK_DIMENSIONS,
  ].join('\n');
}
