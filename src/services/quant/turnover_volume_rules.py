# -*- coding: utf-8 -*-
"""换手率×量比交叉判定标准（四条铁律）与换手率分档。

量比定方向、换手定力度：任一指标单独看都易被骗线，
交叉判定可识别主力吸筹、出货与诱多。日线分析（stock_analyzer）
与盘中执行（intraday_execution_service）共用同一套口径，保证
信号语义跨链路一致、台账可回放核验。
"""
from typing import Tuple

# 换手率分档阈值（%）
TURNOVER_PANIC = 50.0       # >50%：恐慌出逃
TURNOVER_ULTRA_HIGH = 25.0  # >25%：超高风险（出货）
TURNOVER_HIGH = 8.0         # 8-25%：高活跃（主力进场）
TURNOVER_MEDIUM = 3.0       # 3-8%：中度活跃（吸筹/试盘）
TURNOVER_LOW = 1.0          # 1-3%：低活跃

# 量比阈值（当日实时量比：现量/5日均量）
VOL_RATIO_RETREAT = 2.0     # <2：无新增资金（诱多/撤退）
VOL_RATIO_LAUNCH_LO = 2.0   # 2-3：标准启动
VOL_RATIO_ACCUM_LO = 3.0    # 3-5：资金持续加码
VOL_RATIO_ACCUM_HI = 5.0    # >5：大放量（位置定吸筹/出货）

# 交叉判定参与门槛与护栏
CROSS_MIN_TURNOVER = 5.0    # 换手率低于该值不进入交叉判定
HIGH_POSITION_GUARD = 0.8   # 高位不输出追涨型铁律一/二


def classify_turnover(turnover: float) -> str:
    """换手率分档标签（与 stock_analyzer.TurnoverStatus 对齐）。"""
    if turnover > TURNOVER_PANIC:
        return "恐慌出逃区间"
    if turnover > TURNOVER_ULTRA_HIGH:
        return "超高风险区间"
    if turnover >= TURNOVER_HIGH:
        return "高活跃度区间"
    if turnover >= TURNOVER_MEDIUM:
        return "中度活跃区间"
    if turnover >= TURNOVER_LOW:
        return "低活跃区间"
    return "死寂区间"


def is_panic_turnover(turnover: float) -> bool:
    """是否进入 >50% 恐慌出逃档。"""
    return turnover is not None and turnover > TURNOVER_PANIC


def judge_turnover_volume_cross(
    turnover: float,
    volume_ratio: float,
    price_position: float,
) -> Tuple[str, str]:
    """换手率×量比交叉判定（四条铁律），返回 (scenario, advice)。

    铁律一：换手>5% + 量比2-3 → 标准启动信号；
    铁律二：换手5-10% + 量比3-5 → 资金持续加码（主升浪酝酿）；
    铁律三：换手>10% + 量比>5 → 低位吸筹 / 高位出货（位置分流）；
    铁律四：换手>5% + 量比<2 → 无新增资金（诱多/资金撤退），最坑人。

    高位（price_position>0.8）抑制追涨型铁律一/二，交由位置场景链处理风险。
    """
    if turnover is None or volume_ratio is None:
        return "", ""
    try:
        turnover = float(turnover)
        volume_ratio = float(volume_ratio)
    except (TypeError, ValueError):
        return "", ""
    if turnover < CROSS_MIN_TURNOVER or volume_ratio <= 0:
        return "", ""

    # 铁律四：换手>5% 但量比<2 —— 无新增资金，最坑人
    if volume_ratio < VOL_RATIO_RETREAT:
        return (
            "高换手低量比（资金撤退）",
            "看似火热实则无新增资金进场，多为诱多或出货末端，果断离场，晚一秒都要拍断大腿",
        )

    # 铁律三：换手>10% 且量比>5 —— 位置定吸筹/出货
    if turnover > 10.0 and volume_ratio > VOL_RATIO_ACCUM_HI:
        if price_position < 0.5:
            return (
                "低位高换手大放量（主力吸筹）",
                "顺势跟进，跟随主力布局，可中线持有",
            )
        return (
            "高位高换手大放量（出货风险）",
            "坚决离场，不做接盘侠，宁可错过不可做错",
        )

    # 高位不适用追涨交叉规则，交由位置场景链处理风险
    if price_position > HIGH_POSITION_GUARD:
        return "", ""

    # 铁律二：换手5-10% 且量比3-5 —— 资金持续加码
    if VOL_RATIO_ACCUM_LO <= volume_ratio < VOL_RATIO_ACCUM_HI:
        return (
            "高换手持续放量（主升浪酝酿）",
            "资金持续加码、市场情绪升温，可果断进场并严守纪律",
        )

    # 铁律一：换手>5% 且量比2-3 —— 标准启动信号
    if VOL_RATIO_LAUNCH_LO <= volume_ratio < VOL_RATIO_ACCUM_LO:
        return (
            "换手量比齐升（标准启动）",
            "标准启动信号，看准就下手，不犹豫",
        )

    return "", ""
