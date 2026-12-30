# -*- coding: utf-8 -*-
"""
===================================
分析相关模型
===================================

职责：
1. 定义分析请求和响应模型
2. 定义任务状态模型
3. 定义异步任务队列相关模型
"""

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from src.utils.analysis_metadata import SELECTION_SOURCE_PATTERN


class TaskStatusEnum(str, Enum):
    """任务状态枚举"""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"


AnalysisPhase = Literal["auto", "premarket", "intraday", "postmarket"]


class AnalyzeRequest(BaseModel):
    """Analysis request parameters"""

    stock_code: Optional[str] = Field(
        None,
        description="单只股票代码",
        json_schema_extra={"example": "600519"},
    )
    stock_codes: Optional[List[str]] = Field(
        None,
        description="多只股票代码（与 stock_code 二选一）",
        json_schema_extra={"example": ["600519", "000858"]},
    )
    report_type: str = Field(
        "detailed",
        description="报告类型：simple(精简) / detailed(完整) / full(完整) / brief(简洁) / market_review(大盘) / pre_market(盘前) / intraday(盘中)",
        pattern="^(simple|detailed|full|brief|market_review|pre_market|intraday)$",
    )
    force_refresh: bool = Field(
        False,
        description="是否强制刷新（忽略缓存）"
    )
    async_mode: bool = Field(
        False,
        description="是否使用异步模式"
    )
    analysis_phase: AnalysisPhase = Field(
        "auto",
        description="分析阶段覆盖：auto(自动推断) / premarket(盘前) / intraday(盘中) / postmarket(盘后)",
    )
    stock_name: Optional[str] = Field(
        None,
        description="用户选中的股票名称（自动补全时提供）",
        json_schema_extra={"example": "贵州茅台"},
    )
    original_query: Optional[str] = Field(
        None,
        description="用户原始输入（如茅台、gzmt、600519）",
        json_schema_extra={"example": "茅台"},
    )
    selection_source: Optional[str] = Field(
        None,
        description="股票选择来源：manual(手动输入) | autocomplete(自动补全) | import(导入) | image(图片识别)",
        pattern=SELECTION_SOURCE_PATTERN,
        json_schema_extra={"example": "autocomplete"},
    )
    notify: bool = Field(
        True,
        description="是否发送推送通知（Telegram/企业微信等）"
    )
    report_language: Optional[Literal["zh", "en", "ko"]] = Field(
        None,
        validation_alias=AliasChoices("report_language", "reportLanguage"),
        description="本次分析报告输出语言；未传时使用全局 REPORT_LANGUAGE",
    )
    skills: Optional[List[str]] = Field(
        None,
        validation_alias=AliasChoices("skills", "strategies"),
        description="本次分析使用的策略 skill ID 列表；兼容 legacy strategies 字段",
        json_schema_extra={"example": ["bull_trend", "growth_quality"]},
    )

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "stock_code": "600519",
            "report_type": "detailed",
            "force_refresh": False,
            "async_mode": False,
            "analysis_phase": "auto",
            "stock_name": "贵州茅台",
            "original_query": "茅台",
            "selection_source": "autocomplete",
            "notify": True,
            "report_language": "zh",
            "skills": ["bull_trend"]
        }
    })


class MarketReviewRequest(BaseModel):
    """Market review trigger parameters."""

    send_notification: bool = Field(
        True,
        description="是否在大盘复盘完成后发送推送通知",
    )
    report_language: Optional[Literal["zh", "en", "ko"]] = Field(
        None,
        validation_alias=AliasChoices("report_language", "reportLanguage"),
        description="本次大盘复盘报告输出语言；未传时使用全局 REPORT_LANGUAGE",
    )


class MarketReviewAccepted(BaseModel):
    """Market review background task accepted response."""

    status: str = Field("accepted", description="提交状态")
    message: str = Field(..., description="提示信息")
    send_notification: bool = Field(..., description="是否发送通知")
    trace_id: Optional[str] = Field(
        None,
        description="本次后台任务的诊断 trace ID",
    )
    task_id: Optional[str] = Field(
        None,
        description="任务 ID（仅当任务实际提交时返回）",
    )


class AnalysisResultResponse(BaseModel):
    """分析结果响应模型"""

    query_id: str = Field(..., description="分析记录唯一标识")
    trace_id: Optional[str] = Field(None, description="诊断 trace ID")
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    report: Optional[Any] = Field(None, description="分析报告")
    diagnostic_summary: Optional[Any] = Field(None, description="运行诊断摘要")
    created_at: str = Field(..., description="创建时间")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "query_id": "abc123def456",
            "stock_code": "600519",
            "stock_name": "贵州茅台",
            "report": {
                "summary": {
                    "sentiment_score": 75,
                    "operation_advice": "持有"
                }
            },
            "created_at": "2024-01-01T12:00:00"
        }
    })


class TaskAccepted(BaseModel):
    """异步任务接受响应"""

    task_id: str = Field(..., description="任务 ID，用于查询状态")
    trace_id: Optional[str] = Field(None, description="诊断 trace ID")
    status: str = Field(
        ...,
        description="任务状态",
        pattern="^(pending|processing)$"
    )
    message: Optional[str] = Field(None, description="提示信息")
    analysis_phase: AnalysisPhase = Field("auto", description="请求的分析阶段")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "task_id": "task_abc123",
            "status": "pending",
            "message": "Analysis task accepted",
            "analysis_phase": "auto"
        }
    })


class BatchTaskAcceptedItem(BaseModel):
    """批量异步任务中的单个成功提交项。"""

    task_id: str = Field(..., description="任务 ID，用于查询状态")
    trace_id: Optional[str] = Field(None, description="诊断 trace ID")
    stock_code: str = Field(..., description="股票代码")
    status: str = Field(
        ...,
        description="任务状态",
        pattern="^(pending|processing)$"
    )
    message: Optional[str] = Field(None, description="提示信息")
    analysis_phase: AnalysisPhase = Field("auto", description="请求的分析阶段")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "task_id": "task_abc123",
            "stock_code": "600519",
            "status": "pending",
            "message": "分析任务已加入队列: 600519",
            "analysis_phase": "auto"
        }
    })


class CancelTaskResponse(BaseModel):
    """取消任务响应模型"""
    task_id: str = Field(..., description="任务 ID")
    status: str = Field(..., description="状态 (cancelled 或 cancel_requested)")
    message: str = Field(..., description="提示信息")


class ForecastRequest(BaseModel):
    """K线预测请求参数"""
    stock_code: str = Field(..., description="股票代码", json_schema_extra={"example": "600519"})
    lookback: int = Field(400, ge=20, le=2048, description="历史K线输入长度（上下文），建议 200-400", json_schema_extra={"example": 400})
    pred_len: int = Field(5, ge=3, le=500, description="预测输出K线根数", json_schema_extra={"example": 5})
    model_type: str = Field("kronos-mini", description="Kronos模型类型: kronos-mini / kronos-small / kronos-base", json_schema_extra={"example": "kronos-mini"})
    temperature: float = Field(0.5, ge=0.01, le=2.0, description="采样温度（越低越保守，越高越发散）", json_schema_extra={"example": 0.5})
    top_p: float = Field(0.9, ge=0.1, le=1.0, description="核采样概率阈值", json_schema_extra={"example": 0.9})
    sample_count: int = Field(3, ge=1, le=10, description="多次采样数（>=3 时启用集成中位数与经验置信区间；越多越稳定）", json_schema_extra={"example": 3})
    apply_price_limit: bool = Field(
        True,
        description="是否对A股预测结果应用涨跌停限制（按板块自适应：主板 ±10% / 创业板·科创板 ±20% / 北交所 ±30% / 主板 ST ±5%）",
    )
    fast_only: bool = Field(
        False,
        description=(
            "只跑本系统确定性引擎（Tier 2/3），不做 Kronos 推理与模型加载。"
            "前端浏览态面板用它换秒级结果；默认 false 走完整 Kronos 链路。"
        ),
    )
    ma5_strategy: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "前端 MA5 五规则策略状态快照（entry_status: allowed/caution/forbidden，entry_reason，"
            "ma5_bias_pct，consecutive_below_ma5 等）。供 LLM 综合趋势判定注入该规则，"
            "确保『下一交易日建议』与 MA5 入场信号同一界面口径一致，不出现对立结论。"
        ),
        json_schema_extra={"example": {"entry_status": "forbidden", "entry_reason": "近期无大阳线，主力未进场，建议短线回避"}},
    )


class ForecastSummary(BaseModel):
    """K线预测结果摘要统计"""
    last_close: float = Field(..., description="历史最后一根K线收盘价")
    pred_final_close: float = Field(..., description="预测最后一根K线收盘价")
    pred_change_pct: float = Field(..., description="预测区间总涨跌幅（%）")
    pred_max_close: float = Field(..., description="预测区间最高收盘价")
    pred_min_close: float = Field(..., description="预测区间最低收盘价")
    up_days: int = Field(..., description="预测区间阳线根数")
    down_days: int = Field(..., description="预测区间阴线根数")
    up_ratio: float = Field(..., description="预测区间多空比（阳线占比 %）")
    next_day_gap_pct: Optional[float] = Field(None, description="次日跳空预估（%）")
    max_intraday_amplitude_pct: Optional[float] = Field(None, description="日内最大振幅预估（%）")
    direction: Optional[str] = Field(None, description="预测方向：up/down/range")
    confidence: Optional[float] = Field(None, description="预测置信度（0-100，已按样本离散度校准）")
    dispersion_pct: Optional[float] = Field(None, description="预测区间平均样本离散度（%，越大越不可靠）")
    pred_max_idx: Optional[int] = Field(None, description="预测区间最高收盘价所在索引（0-based）")
    pred_min_idx: Optional[int] = Field(None, description="预测区间最低收盘价所在索引（0-based）")
    reliable_horizon: Optional[int] = Field(None, description="建议可信预测天数（与 quality 对齐）")
    expected_profit_ratio: Optional[float] = Field(None, description="预测期期望盈亏比（上行空间/下行空间）")
    data_source: Optional[str] = Field(None, description="历史数据源")
    next_day_open: Optional[float] = Field(None, description="下一交易日预测开盘价")
    next_day_high: Optional[float] = Field(None, description="下一交易日预测最高价")
    next_day_low: Optional[float] = Field(None, description="下一交易日预测最低价")
    next_day_close: Optional[float] = Field(None, description="下一交易日预测收盘价")
    next_day_change_pct: Optional[float] = Field(None, description="下一交易日预测涨跌幅（%）")
    next_day_prob_up: Optional[float] = Field(None, description="下一交易日上涨概率（%，已校准）")
    next_day_prob_raw: Optional[float] = Field(None, description="校准前的原始上涨概率（%）")
    next_day_prob_calibration: Optional[str] = Field(None, description="概率校准口径（identity / isotonic:<version>）")
    next_day_direction: Optional[str] = Field(None, description="下一交易日方向：up/down/range")
    next_day_confidence: Optional[float] = Field(None, description="下一交易日置信度（0-100）")
    next_day_raw_open: Optional[float] = Field(
        None, description="模型原始开盘价（未锚定，供与展示价归因对比）"
    )
    next_day_raw_high: Optional[float] = Field(
        None, description="模型原始最高价（未收缩）"
    )
    next_day_raw_low: Optional[float] = Field(
        None, description="模型原始最低价（未收缩）"
    )
    next_day_raw_close: Optional[float] = Field(
        None, description="模型原始收盘价（未收缩，供与展示价归因对比）"
    )
    next_day_model_raw_open: Optional[float] = Field(
        None, description="路径校准前的真实模型原始开盘价"
    )
    next_day_model_raw_high: Optional[float] = Field(
        None, description="路径校准前的真实模型原始最高价"
    )
    next_day_model_raw_low: Optional[float] = Field(
        None, description="路径校准前的真实模型原始最低价"
    )
    next_day_model_raw_close: Optional[float] = Field(
        None, description="路径校准前的真实模型原始收盘价"
    )
    next_day_regime: Optional[Dict[str, Any]] = Field(
        None, description="预测时的 regime 标签（板块 / 波动档 / 连板数）"
    )
    next_day_confidence_components: Optional[Dict[str, Any]] = Field(
        None,
        description="下一交易日置信度的证据分解",
    )
    next_day_action: Optional[str] = Field(None, description="下一交易日动作：buy/sell/hold")
    next_day_action_label: Optional[str] = Field(None, description="下一交易日动作中文标签")
    next_day_action_reason: Optional[str] = Field(None, description="下一交易日动作依据")
    next_day_range_low: Optional[float] = Field(None, description="下一交易日收盘区间下沿（L3，只考核覆盖率）")
    next_day_range_high: Optional[float] = Field(None, description="下一交易日收盘区间上沿（L3，只考核覆盖率）")
    next_day_range_level: Optional[float] = Field(None, description="收盘区间覆盖目标（如 0.8 表示 80%）")
    next_day_range_source: Optional[str] = Field(None, description="区间口径来源（sigma-quantile:<version>）")
    # L4 横截面相对强弱：只描述「在当日全部预测里的排名」，不承诺绝对方向。
    next_day_rel_strength_pct: Optional[float] = Field(None, description="横截面相对强弱分位（0-100）")
    next_day_rel_strength_rank: Optional[int] = Field(None, description="横截面相对强弱排名（1 为最强）")
    next_day_rel_strength_band: Optional[str] = Field(None, description="相对强弱档位：强势领涨/偏强/中性/偏弱/弱势领跌")
    next_day_rel_strength_n: Optional[int] = Field(None, description="参与排名的样本数")
    # 行业中性分位：与全市场分位并列透出，只在组内样本充足时才有值。
    next_day_rel_strength_industry_pct: Optional[float] = Field(
        None, description="行业内相对强弱分位（0-100，缺省表示未启用行业中性或组内样本不足）"
    )
    next_day_rel_strength_industry_rank: Optional[int] = Field(
        None, description="行业内相对强弱排名（1 为行业内最强）"
    )
    next_day_rel_strength_industry_band: Optional[str] = Field(
        None, description="行业内相对强弱档位：强势领涨/偏强/中性/偏弱/弱势领跌"
    )
    next_day_rel_strength_industry_n: Optional[int] = Field(
        None, description="该行业参与排名的样本数"
    )
    next_day_rel_strength_industry_name: Optional[str] = Field(
        None, description="行业名称（申万一级）"
    )
    next_day_consensus_score: Optional[float] = Field(None, description="下一交易日技术面共识评分")
    next_day_data_quality_score: Optional[float] = Field(None, description="下一交易日输入数据质量评分")
    next_day_pred_amplitude_pct: Optional[float] = Field(
        None, description="下一交易日预测盘中振幅 (高-低)/开（%）"
    )
    next_day_recent_amplitude_pct: Optional[float] = Field(
        None, description="近 20 个交易日实际盘中振幅中位数（%），取预测起点之前，无未来函数"
    )
    next_day_amplitude_ratio: Optional[float] = Field(
        None, description="近 20 日振幅中位 ÷ 预测振幅；>1 表示实际波动超出模型区间"
    )
    next_day_range_risk: Optional[str] = Field(
        None, description="次日高低点区间风险：high=实际波动显著超出模型区间（仅提示，不改预测价）"
    )
    direction_revised: Optional[bool] = Field(
        None, description="主/次日方向是否被技术面共识否决而降级为震荡观望"
    )
    direction_revise_reason: Optional[str] = Field(None, description="方向降级原因（技术面共识不足等）")
    path_calibrated: Optional[bool] = Field(None, description="是否对原始预测路径做了共识校准")
    path_calibration_factor: Optional[float] = Field(None, description="预测路径保留系数")
    bull_bear_ratio: Optional[float] = Field(None, description="实体强度与量能加权后的多空强度（0-100）")
    bull_score: Optional[float] = Field(None, description="加权多头强度分")
    bear_score: Optional[float] = Field(None, description="加权空头强度分")
    confidence_components: Optional[Dict[str, Any]] = Field(None, description="校准后置信度的证据分解")
    horizon_profile: Optional[Dict[str, Any]] = Field(None, description="当前预测周期使用的参数档位")
    horizon_forecasts: Optional[Dict[str, Any]] = Field(None, description="1/3/5/7 日标准周期预测对比")
    interval_width_pct: Optional[float] = Field(None, description="预测区间宽度占当前价格百分比")
    data_freshness: Optional[Dict[str, Any]] = Field(None, description="数据截止日、有效交易日与新鲜度")
    empirical_calibration: Optional[Dict[str, Any]] = Field(
        None,
        description="来自历史走查的逐周期置信度因子与偏差修正",
    )
    performance: Optional[Dict[str, Any]] = Field(None, description="预测链路耗时诊断")


class ForecastQuality(BaseModel):
    """K线预测质量校验报告"""
    consensus_score: Optional[float] = Field(None, description="技术指标与 Kronos 方向一致度（0-100）")
    consensus_detail: Optional[str] = Field(None, description="共识校验详细说明")
    market_regime: Optional[str] = Field(None, description="市场状态：bull/bear/choppy/crash")
    regime_risk_level: Optional[str] = Field(None, description="状态风险等级：normal/elevated/high")
    data_anomalies: Optional[List[str]] = Field(None, description="检测到的数据异常项")
    data_quality_score: Optional[float] = Field(None, description="输入数据质量评分（0-100）")
    reliable_horizon: Optional[int] = Field(None, description="建议可信预测天数")
    adjusted_confidence: Optional[float] = Field(None, description="综合考虑后的调节置信度（0-100）")
    raw_adjusted_confidence: Optional[float] = Field(None, description="周期证据校准前的质量置信度")
    confidence_components: Optional[Dict[str, Any]] = Field(None, description="置信度证据分解")
    data_source: Optional[str] = Field(None, description="历史数据源")


class ForecastScenario(BaseModel):
    """K线预测多维度剧本（三情景 + 关键价位 + 操作倾向）"""
    key_levels: Optional[Dict[str, Any]] = Field(None, description="确定性支撑/压力位与预测区间上下沿")
    scenarios: Optional[List[Dict[str, Any]]] = Field(None, description="基准/乐观/悲观三情景")
    advice: Optional[Dict[str, Any]] = Field(None, description="方向偏好与操作倾向")
    reliability: Optional[Dict[str, Any]] = Field(None, description="可靠期限/共识度/市场状态")


class ForecastResponse(BaseModel):
    """K线预测响应结果"""
    success: bool
    stock_code: Optional[str] = None
    stock_name: Optional[str] = None
    model_type: Optional[str] = None
    historical_data: Optional[List[Dict[str, Any]]] = None
    predicted_data: Optional[List[Dict[str, Any]]] = None
    summary: Optional[ForecastSummary] = None
    quality: Optional[ForecastQuality] = None
    scenario: Optional[ForecastScenario] = None
    ai_judgment: Optional[str] = Field(None, description="AI 综合趋势判定（基于预测数据生成）")
    evaluation: Optional[Dict[str, Any]] = Field(None, description="该股票最近一次自评估指标（缓存，可能为 None）")
    engine_tier: Optional[str] = Field(
        None,
        description="预测来源分层：kronos(AI大模型) / engine(本系统量化引擎) / fallback(最简兜底)",
    )
    engine_signal: Optional[Dict[str, Any]] = Field(
        None,
        description="本系统引擎 v3.x 信号快照（评分/动作/偏置/climax 旗标），Tier 1 组合研判透传",
    )
    degraded_reason: Optional[str] = Field(None, description="降级原因（仅降级预测时存在）")
    routing: Optional[Dict[str, Any]] = Field(
        None,
        description="动态路由决策快照（仅 FORECAST_AUTO_ROUTE=true 时存在）",
    )
    as_of_date: Optional[str] = Field(
        None,
        description="本次预测实际采用的历史数据截止交易日",
    )
    generated_at: Optional[str] = Field(
        None,
        description="预测生成时间（含时区）",
    )
    next_trading_date: Optional[str] = Field(
        None,
        description="下一交易日（预测区间首个交易日，跳过周末与节假日）",
    )
    data_freshness: Optional[Dict[str, Any]] = Field(
        None,
        description="历史数据新鲜度、有效交易日和收盘后切换状态",
    )
    inference_params: Optional[Dict[str, Any]] = Field(
        None,
        description="本次推理的请求参数、实际生效参数与自动质量下限调整",
    )
    today_prediction: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "本交易日（今天）的预测四价：来自上一交易日收盘后生成的全量四价 / 次日预测台账。"
            "盘中锚点未收盘时次日预测会被拦截，前端用它顶替展示，避免未分析个股一片空白。"
        ),
    )
    error: Optional[str] = None


class ForecastEvaluateRequest(BaseModel):
    """K线预测自评估请求参数"""
    stock_code: str = Field(..., description="股票代码", json_schema_extra={"example": "600519"})
    lookback: int = Field(120, ge=20, le=2048, description="单次预测使用的历史K线根数", json_schema_extra={"example": 120})
    pred_len: int = Field(5, ge=1, le=60, description="预测长度（根）", json_schema_extra={"example": 5})
    model_type: str = Field("kronos-mini", description="Kronos模型类型", json_schema_extra={"example": "kronos-mini"})
    temperature: float = Field(0.5, ge=0.01, le=2.0, description="采样温度", json_schema_extra={"example": 0.5})
    top_p: float = Field(0.9, ge=0.1, le=1.0, description="核采样阈值", json_schema_extra={"example": 0.9})
    sample_count: int = Field(3, ge=1, le=10, description="多次采样数", json_schema_extra={"example": 3})
    max_steps: int = Field(10, ge=1, le=60, description="最多走查步数（越多越慢）", json_schema_extra={"example": 10})
    eval_stride: int = Field(2, ge=1, le=30, description="走查步长（根）", json_schema_extra={"example": 2})


class ForecastEvaluateResponse(BaseModel):
    """K线预测自评估响应结果"""
    success: bool
    stock_code: Optional[str] = None
    model_type: Optional[str] = None
    lookback: Optional[int] = None
    pred_len: Optional[int] = None
    sample_count: Optional[int] = None
    temperature: Optional[float] = None
    max_steps: Optional[int] = None
    eval_stride: Optional[int] = None
    evaluated_steps: Optional[int] = None
    skipped_steps: Optional[int] = None
    window: Optional[Dict[str, Any]] = None
    metrics: Optional[Dict[str, Any]] = None
    horizons: Optional[List[Dict[str, Any]]] = None
    steps: Optional[List[Dict[str, Any]]] = None
    error: Optional[str] = None


class BatchDuplicateTaskItem(BaseModel):
    """批量异步任务中的重复提交项。"""

    stock_code: str = Field(..., description="股票代码")
    existing_task_id: str = Field(..., description="已存在的任务 ID")
    message: str = Field(..., description="错误信息")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "stock_code": "600519",
            "existing_task_id": "task_existing_123",
            "message": "股票 600519 正在分析中 (task_id: task_existing_123)"
        }
    })


class BatchTaskAcceptedResponse(BaseModel):
    """批量异步任务接受响应。"""

    accepted: List[BatchTaskAcceptedItem] = Field(default_factory=list, description="成功提交的任务列表")
    duplicates: List[BatchDuplicateTaskItem] = Field(default_factory=list, description="重复而跳过的任务列表")
    message: str = Field(..., description="汇总信息")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "accepted": [
                {
                    "task_id": "task_abc123",
                    "stock_code": "600519",
                    "status": "pending",
                    "message": "分析任务已加入队列: 600519",
                    "analysis_phase": "auto"
                }
            ],
            "duplicates": [
                {
                    "stock_code": "000858",
                    "existing_task_id": "task_existing_456",
                    "message": "股票 000858 正在分析中 (task_id: task_existing_456)"
                }
            ],
            "message": "已提交 1 个任务，1 个重复跳过"
        }
    })


class TaskStatus(BaseModel):
    """Task status model"""

    task_id: str = Field(..., description="任务 ID")
    trace_id: Optional[str] = Field(None, description="诊断 trace ID")
    status: TaskStatusEnum = Field(
        ...,
        description="任务状态",
    )
    progress: Optional[int] = Field(
        None,
        description="进度百分比 (0-100)",
        ge=0,
        le=100
    )
    result: Optional[AnalysisResultResponse] = Field(
        None,
        description="分析结果（仅在 completed 时存在）"
    )
    market_review_report: Optional[str] = Field(
        None,
        description="大盘复盘任务返回的报告文本（仅大盘复盘任务）",
    )
    market_review_payload: Optional[Any] = Field(
        None,
        description="Structured market-review payload for API/Web consumers.",
    )
    error: Optional[str] = Field(
        None,
        description="错误信息（仅在 failed 时存在）"
    )
    stock_name: Optional[str] = Field(None, description="股票名称")
    original_query: Optional[str] = Field(None, description="用户原始输入")
    selection_source: Optional[str] = Field(
        None,
        description="选择来源",
        pattern=SELECTION_SOURCE_PATTERN,
    )
    analysis_phase: Optional[AnalysisPhase] = Field(
        None,
        description="请求的分析阶段；无持久化字段的历史 DB fallback 可能为空",
    )
    skills: Optional[List[str]] = Field(None, description="本次任务使用的策略 skill ID 列表")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "task_id": "task_abc123",
            "status": "completed",
            "progress": 100,
            "result": None,
            "market_review_report": None,
            "error": None,
            "stock_name": "贵州茅台",
            "original_query": "茅台",
            "selection_source": "autocomplete",
            "analysis_phase": "auto",
            "skills": ["bull_trend"]
        }
    })


class TaskInfo(BaseModel):
    """
    Task details model

    Used for task list and SSE event delivery
    """

    task_id: str = Field(..., description="任务 ID")
    trace_id: Optional[str] = Field(None, description="诊断 trace ID")
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    status: TaskStatusEnum = Field(..., description="任务状态")
    progress: int = Field(0, description="进度百分比 (0-100)", ge=0, le=100)
    message: Optional[str] = Field(None, description="状态消息")
    report_type: str = Field("detailed", description="报告类型")
    created_at: str = Field(..., description="创建时间")
    started_at: Optional[str] = Field(None, description="开始执行时间")
    completed_at: Optional[str] = Field(None, description="完成时间")
    error: Optional[str] = Field(None, description="错误信息（仅在 failed 时存在）")
    original_query: Optional[str] = Field(None, description="用户原始输入")
    selection_source: Optional[str] = Field(
        None,
        description="选择来源",
        pattern=SELECTION_SOURCE_PATTERN,
    )
    analysis_phase: AnalysisPhase = Field("auto", description="请求的分析阶段")
    skills: Optional[List[str]] = Field(None, description="本次任务使用的策略 skill ID 列表")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "task_id": "abc123def456",
            "stock_code": "600519",
            "stock_name": "贵州茅台",
            "status": "processing",
            "progress": 50,
            "message": "正在分析中...",
            "report_type": "detailed",
            "created_at": "2026-02-05T10:30:00",
            "started_at": "2026-02-05T10:30:01",
            "completed_at": None,
            "error": None,
            "original_query": "茅台",
            "selection_source": "autocomplete",
            "analysis_phase": "auto",
            "skills": ["bull_trend"]
        }
    })


class TaskListResponse(BaseModel):
    """任务列表响应模型"""

    total: int = Field(..., description="任务总数")
    pending: int = Field(..., description="等待中的任务数")
    processing: int = Field(..., description="处理中的任务数")
    tasks: List[TaskInfo] = Field(..., description="任务列表")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "total": 3,
            "pending": 1,
            "processing": 2,
            "tasks": []
        }
    })


class DuplicateTaskErrorResponse(BaseModel):
    """重复任务错误响应模型"""

    error: str = Field("duplicate_task", description="错误类型")
    message: str = Field(..., description="错误信息")
    stock_code: str = Field(..., description="股票代码")
    existing_task_id: str = Field(..., description="已存在的任务 ID")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "error": "duplicate_task",
            "message": "股票 600519 正在分析中",
            "stock_code": "600519",
            "existing_task_id": "abc123def456"
        }
    })
