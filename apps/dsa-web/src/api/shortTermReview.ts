/**
 * 短线复盘 API（/api/v1/short-term-review）
 *
 * 当前用于「打板个股」：连板梯队里连板数 ≥ 2 的个股（数据源为东财涨停池）。
 * 约定：请求参数按后端要求传查询串，响应经 toCamelCase 转为 camelCase。
 */
import apiClient from './index';
import { toCamelCase } from './utils';
import type { JiayiScoreInlineFields, JiayiScoreMeta } from './jiayiScore';

/**
 * 打板个股：全量涨停股（含首板 / 连板 / 炸板回封），带次日打板潜力分。
 *
 * `compositeScore` 起为后端注入的「甲乙综合评分」字段（命中评分快照才有）；
 * 后端已按综合评分降序排好（未评分按 promoteScore 兜底排在后面），前端不再重排。
 */
export interface BoardStock extends JiayiScoreInlineFields {
  code: string;
  name: string;
  /** 连板数（1 = 首板） */
  boardCount: number;
  /** 首板 / 连板 */
  boardType: string;
  industry: string;
  pctChg: number | null;
  /** 最新价；涨停封板时即为涨停价 */
  price: number | null;
  /** 封板资金（元） */
  sealAmount: number | null;
  /** 封板资金（亿元） */
  sealAmountYi: number | null;
  /** 封板资金 / 流通市值 × 100（封单强度） */
  sealStrengthPct: number | null;
  /** 首次封板时间 HH:mm:ss */
  firstSealTime: string;
  /** 最后封板时间 HH:mm:ss */
  lastSealTime: string;
  /** 炸板次数 */
  brokenCount: number;
  /** 炸板后回封（涨停→炸板→重新封板） */
  resealed: boolean;
  /** 涨停统计，如 9/9 */
  limitStat: string;
  turnoverRate: number | null;
  /** 同板块当日涨停家数（板块合力） */
  sectorZtCount: number;
  /** 次日打板潜力分 0~100（启发式、可解释） */
  promoteScore: number;
  /** 潜力分级：高 / 中 / 低 */
  promoteLevel: string;
  /** 打分依据（供展示） */
  promoteReasons: string[];
  /** 次日涨停(连板)概率百分数（如 46.9）；无数据为 null */
  limitUpProb: number | null;
  /** 概率逐因子倍率（封单强度 / 首封时间 / 板块合力…），供悬停展示 */
  limitUpProbFactors: LimitUpProbFactor[];
  /** 概率依据文字（含基准晋级率与逐因子），供悬停展示 */
  limitUpProbReasons: string[];
  /**
   * 四价（Kronos 融合口径）× 涨停概率（打板分类口径）的一致性标注。
   * 两者来自不同模型，后端只做标注、不改动任何预测值；无法对照时为 undefined。
   */
  fourPriceCheck?: FourPriceCheck | null;
}

/** 四价 × 涨停概率一致性校验结果 */
export interface FourPriceCheck {
  /** conflict = 明显矛盾（强概率却看跌 / 弱概率却已到涨停价）；weak = 概率偏强但四价够不到涨停；null = 无矛盾 */
  level: 'conflict' | 'weak' | null;
  /** 人类可读说明（含两个口径各自的数值），供悬停展示 */
  note: string;
  /** 次日涨停概率（百分数） */
  prob: number | null;
  /** 次日涨停价（= 昨收 × (1 + 板块涨跌幅）） */
  limitUpPrice: number | null;
  /** 四价预测最高是否达到涨停价 */
  reachesLimitUp: boolean | null;
  /** 四价预测收盘相对昨收的涨跌幅（%） */
  predClosePct: number | null;
}

/** 涨停概率的单个因子：名称 / 取值 / 倍率 */
export interface LimitUpProbFactor {
  name: string;
  value: string;
  multiplier: number;
  /** fitted = 采信台账拟合出的实测倍率；heuristic = 经验取值（缺样本时的默认） */
  source?: 'fitted' | 'heuristic';
}

/** 打板家数概览 */
export interface BoardStats {
  total: number;
  firstBoard: number;
  continuous: number;
  resealed: number;
}

/** 昨日 N 板 → 今日 (N+1) 板的真实晋级率（市场层面打板环境参考） */
export interface PromotionStat {
  fromBoard: number;
  total: number;
  promoted: number;
  ratePct: number;
}

/** 连板梯队数据（/limit-up-ladder 的 data 段） */
export interface LimitUpLadder {
  maxContinuousLimit: number;
  /** 各连板层级数量，如 {"1": 57, "2": 8} */
  ladder: Record<string, number>;
  /** 梯队断层层级，如 [3, 6] */
  gaps: number[];
  topStocks: Array<Record<string, unknown>>;
  /** 打板个股：全量涨停，按甲乙综合评分降序（未评分按潜力分兜底排在其后） */
  boardStocks: BoardStock[];
  boardStats: BoardStats | null;
  promotionStats: PromotionStat[];
  /** 涨停概率口径说明（含「倍率未经拟合」的免责），供页脚展示 */
  limitUpProbNote: string;
  yesterdayHighPosTracking: Array<Record<string, unknown>>;
  /** 甲乙综合评分快照元信息（数据时间 / 覆盖情况）；评分不可用时为 null */
  compositeMeta?: JiayiScoreMeta | null;
}

interface LimitUpLadderResponse {
  success: boolean;
  date: string;
  data: LimitUpLadder;
}

export const shortTermReviewApi = {
  /** 连板梯队详情；date 为交易日 YYYYMMDD，缺省为当日 */
  getLimitUpLadder: async (date?: string): Promise<LimitUpLadder> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/short-term-review/limit-up-ladder',
      { params: { date }, silent: true },
    );
    return toCamelCase<LimitUpLadderResponse>(response.data).data;
  },
};
