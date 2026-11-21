export interface DragonCatchCandidate {
  stock_code: string;
  stock_name: string;
  price: number;
  circ_mv: number; // 流通市值（亿元）
  limit_up_count_6m: number; // 近半年涨停次数
  max_continuous_limit_1y: number; // 近一年最大连板数
  sector_name: string; // 所属板块
  sector_limit_count: number; // 板块内涨停家数
  first_limit_time: string; // 首次涨停时间
  is_one_word_limit: boolean; // 是否一字板
  break_limit_count: number; // 炸板开板次数
  seal_amount: number; // 封单金额（万元）
  day_amount: number; // 当日总成交额（万元）
  seal_to_turnover_ratio: number; // 封单占成交额比例(%)
  passed_five_steps: boolean; // 是否通过五步基础筛选
  dragon_score: number; // 擒龙综合量化评分 (0~100)
  is_dragon_top3: boolean; // 是否入选当日 Top3 最强龙头
  rank: number; // 排名
  eliminated_reasons: string[]; // 淘汰理由
  next_day_auction_hint: string; // 次日竞价与操作指引
}

export interface DragonCatchScreenResponse {
  evaluated_at: string;
  total_screened: number;
  passed_count: number;
  top3_dragons: DragonCatchCandidate[];
  all_candidates: DragonCatchCandidate[];
}
