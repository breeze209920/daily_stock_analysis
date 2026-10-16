# -*- coding: utf-8 -*-
"""
================================================================================
首板定龙头 · 绝密三招擒龙选股 API Pydantic Schema
================================================================================
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class DragonCatchCandidateSchema(BaseModel):
    stock_code: str = Field(..., description="股票代码")
    stock_name: str = Field(..., description="股票名称")
    price: float = Field(..., description="最新价")
    circ_mv: float = Field(..., description="流通市值（亿元）")
    limit_up_count_6m: int = Field(..., description="近半年涨停次数")
    max_continuous_limit_1y: int = Field(..., description="近一年最大连板数")
    sector_name: str = Field(..., description="所属板块")
    sector_limit_count: int = Field(..., description="板块内涨停家数")
    first_limit_time: str = Field(..., description="首次涨停时间")
    is_one_word_limit: bool = Field(..., description="是否一字板")
    break_limit_count: int = Field(..., description="炸板开板次数")
    seal_amount: float = Field(..., description="封单金额（万元）")
    day_amount: float = Field(..., description="当日总成交额（万元）")
    seal_to_turnover_ratio: float = Field(..., description="封单占成交额比例(%)")
    passed_five_steps: bool = Field(..., description="是否通过五步基础筛选")
    dragon_score: float = Field(..., description="擒龙综合量化评分")
    is_dragon_top3: bool = Field(..., description="是否入选当日 Top3 最强龙头")
    rank: int = Field(..., description="排名")
    eliminated_reasons: List[str] = Field(default_factory=list, description="淘汰理由")
    next_day_auction_hint: str = Field(..., description="次日竞价与操作指引")


class DragonCatchScreenResponse(BaseModel):
    evaluated_at: str = Field(..., description="评估时间")
    total_screened: int = Field(..., description="扫描总数")
    passed_count: int = Field(..., description="通过五步筛选数")
    top3_dragons: List[DragonCatchCandidateSchema] = Field(..., description="精选 Top3 最强龙头")
    all_candidates: List[DragonCatchCandidateSchema] = Field(..., description="全量候选个股列表")


class DragonCatchCustomRequest(BaseModel):
    max_price: Optional[float] = Field(35.0, description="股价上限（元）")
    max_circ_mv: Optional[float] = Field(200.0, description="流通市值上限（亿元）")
    min_limit_count_6m: Optional[int] = Field(3, description="近半年涨停次数下限")
    max_hist_continuous_limit: Optional[int] = Field(3, description="近一年最大连板数上限")
    min_seal_ratio: Optional[float] = Field(10.0, description="封单占成交额比例下限(%)")
    pool: Optional[List[Dict[str, Any]]] = Field(None, description="自定义输入首板候选池")
