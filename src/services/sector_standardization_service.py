# -*- coding: utf-8 -*-
"""
==========================================================
金融市场板块类目系统性数据融合与标准化对齐服务
(Sector Standardization & Multi-dimensional Composite Indicator Service)
==========================================================

职责：
1. 建立统一的板块分类标准（一级行业、核心概念、大类风格、产业链映射）；
2. 清洗并解决不同数据源（东财、新浪、同花顺、申万）间的类目命名差异与口径不一致；
3. 建立全球主要指数/宏观指标到 A 股标准板块的传导共振矩阵；
4. 运用多维度加权算法精确测算板块的【上涨综合指标】与【下跌综合指标】；
5. 输出量化、客观、多维度的板块市场表现分析数据，为开盘前研判决策提供支持。
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# 1. 标准行业分类体系（对齐申万 31 个一级行业与国际 GICS 标准分类）
# ----------------------------------------------------------------------
STANDARD_SECTORS: Dict[str, Dict[str, Any]] = {
    "electronics": {
        "code": "electronics",
        "name": "电子",
        "style": "growth",
        "style_name": "成长科技",
        "aliases": ["电子", "半导体", "集成电路", "芯片", "消费电子", "元件", "光学光电子", "电子化学品", "半导体及元件"],
        "global_links": ["IXIC", "KS11", "KQ11", "HSTECH", "N225"],
    },
    "computer": {
        "code": "computer",
        "name": "计算机",
        "style": "growth",
        "style_name": "成长科技",
        "aliases": ["计算机", "软件开发", "IT服务", "计算机设备", "人工智能", "云计算", "大数据", "信息安全", "信创"],
        "global_links": ["IXIC", "HSTECH"],
    },
    "telecom": {
        "code": "telecom",
        "name": "通信",
        "style": "growth",
        "style_name": "成长科技",
        "aliases": ["通信", "通信设备", "通信服务", "5G", "光通信", "CPO", "卫星互联网", "6G"],
        "global_links": ["IXIC", "KS11"],
    },
    "electrical": {
        "code": "electrical",
        "name": "电力设备",
        "style": "growth",
        "style_name": "成长制造",
        "aliases": ["电力设备", "光伏设备", "风电设备", "电池", "储能", "电网设备", "固态电池", "锂电池"],
        "global_links": ["SPX", "GDAXI"],
    },
    "machinery": {
        "code": "machinery",
        "name": "机械设备",
        "style": "cyclical",
        "style_name": "周期制造",
        "aliases": ["机械设备", "自动化设备", "通用设备", "专用设备", "轨交设备", "工业母机", "机器人", "人形机器人"],
        "global_links": ["GDAXI", "N225"],
    },
    "automotive": {
        "code": "automotive",
        "name": "汽车",
        "style": "consumption",
        "style_name": "大宗消费",
        "aliases": ["汽车", "汽车整车", "汽车零部件", "乘用车", "商用车", "新能源汽车", "智能驾驶", "无人驾驶"],
        "global_links": ["GDAXI", "KS11", "SPX"],
    },
    "pharma": {
        "code": "pharma",
        "name": "医药生物",
        "style": "defensive",
        "style_name": "防守健康",
        "aliases": ["医药生物", "化学制药", "中药", "生物制品", "医疗器械", "医药商业", "医疗服务", "创新药", "CXO"],
        "global_links": ["SPX"],
    },
    "nonferrous": {
        "code": "nonferrous",
        "name": "有色金属",
        "style": "cyclical",
        "style_name": "大宗周期",
        "aliases": ["有色金属", "工业金属", "贵金属", "小金属", "能源金属", "铜", "铝", "黄金", "稀土永磁"],
        "global_links": ["GOLD", "SPX"],
    },
    "petroleum": {
        "code": "petroleum",
        "name": "石油石化",
        "style": "cyclical",
        "style_name": "能源周期",
        "aliases": ["石油石化", "油气开采", "炼化及贸易", "油服工程", "石油行业", "天然气", "页岩气"],
        "global_links": ["WTI", "SPX"],
    },
    "chemicals": {
        "code": "chemicals",
        "name": "基础化工",
        "style": "cyclical",
        "style_name": "基础周期",
        "aliases": ["基础化工", "化学原料", "化学制品", "农化制品", "塑料", "橡胶", "化纤", "磷化工", "氟化工"],
        "global_links": ["WTI", "GDAXI"],
    },
    "food_beverage": {
        "code": "food_beverage",
        "name": "食品饮料",
        "style": "consumption",
        "style_name": "必选消费",
        "aliases": ["食品饮料", "白酒", "啤酒", "饮料乳品", "食品加工", "调味发酵品", "休闲食品"],
        "global_links": ["HSI", "SPX"],
    },
    "banking": {
        "code": "banking",
        "name": "银行",
        "style": "financial",
        "style_name": "金融稳定",
        "aliases": ["银行", "国有大型银行", "股份制银行", "城商行", "农商行"],
        "global_links": ["TNX", "DXY", "HSI"],
    },
    "brokerage": {
        "code": "brokerage",
        "name": "非银金融",
        "style": "financial",
        "style_name": "金融弹性",
        "aliases": ["非银金融", "证券", "保险", "多元金融", "券商概念", "互联网金融"],
        "global_links": ["HSI", "SPX"],
    },
    "real_estate": {
        "code": "real_estate",
        "name": "房地产",
        "style": "cyclical",
        "style_name": "地产链",
        "aliases": ["房地产", "房地产开发", "房地产服务", "物业管理", "新型城镇化"],
        "global_links": ["HSI"],
    },
    "construction": {
        "code": "construction",
        "name": "建筑装饰",
        "style": "infrastructure",
        "style_name": "基建工程",
        "aliases": ["建筑装饰", "房屋建设", "基建工程", "专业工程", "装修装饰", "工程咨询", "中字头", "一带一路"],
        "global_links": ["HSI"],
    },
    "utilities": {
        "code": "utilities",
        "name": "公用事业",
        "style": "defensive",
        "style_name": "红利公用",
        "aliases": ["公用事业", "电力行业", "火力发电", "水力发电", "核电", "燃气", "环保", "水务"],
        "global_links": ["TNX", "WTI"],
    },
    "defense": {
        "code": "defense",
        "name": "国防军工",
        "style": "growth",
        "style_name": "高端装备",
        "aliases": ["国防军工", "航天装备", "航空装备", "地面兵装", "航海装备", "低空经济", "商业航天", "军工信息化"],
        "global_links": ["SPX"],
    },
    "agriculture": {
        "code": "agriculture",
        "name": "农林牧渔",
        "style": "defensive",
        "style_name": "农业养殖",
        "aliases": ["农林牧渔", "养殖业", "种植业", "饲料", "农产品加工", "渔业", "林业", "猪肉", "种业"],
        "global_links": ["SPX"],
    },
}

# 预构建别名反向查找索引
_ALIAS_TO_STANDARD: Dict[str, str] = {}
for sec_code, meta in STANDARD_SECTORS.items():
    _ALIAS_TO_STANDARD[meta["name"]] = sec_code
    for alias in meta.get("aliases", []):
        _ALIAS_TO_STANDARD[alias] = sec_code


def normalize_sector_name(raw_name: str) -> str:
    """
    清洗异构数据源中的板块名称，并归一化为标准板块名称。
    例：
      '半导体及元件' -> '电子'
      '机器人概念' -> '机械设备'
      '白酒II' -> '食品饮料'
    """
    if not raw_name:
        return "综合"
    cleaned = re.sub(r"[I|V|X]+$", "", raw_name.strip())
    cleaned = re.sub(r"(板块|概念|行业|行业板块)$", "", cleaned).strip()

    # 精确或别名匹配
    if cleaned in _ALIAS_TO_STANDARD:
        std_code = _ALIAS_TO_STANDARD[cleaned]
        return STANDARD_SECTORS[std_code]["name"]

    # 包含子串匹配
    for alias, std_code in _ALIAS_TO_STANDARD.items():
        if alias in cleaned or cleaned in alias:
            return STANDARD_SECTORS[std_code]["name"]

    return cleaned


def get_standard_sector_meta(name_or_alias: str) -> Dict[str, Any]:
    """获取标准板块元数据（风格、代码、全球关联指数）。"""
    norm_name = normalize_sector_name(name_or_alias)
    for meta in STANDARD_SECTORS.values():
        if meta["name"] == norm_name:
            return meta
    return {
        "code": "other",
        "name": norm_name,
        "style": "neutral",
        "style_name": "通用板块",
        "global_links": ["SPX"],
    }


# ----------------------------------------------------------------------
# 2. 多维度板块加权综合指标计算引擎
# ----------------------------------------------------------------------
class SectorStandardizationService:
    """板块数据标准化与多维加权综合指标测算服务。"""

    def __init__(self):
        self.standard_sectors = STANDARD_SECTORS

    def calculate_composite_indicators(
        self,
        board: Dict[str, Any],
        global_score: float,
        global_indices_map: Optional[Dict[str, float]] = None,
        macro_map: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """
        测算单个板块的上涨综合指标与下跌综合指标。

        加权维度与口径：
        1. 价格动量维度（35%）：板块自身涨跌幅 `change_pct` 经过 S 型平滑归一化；
        2. 成交量与换手维度（25%）：量能扩张或恐慌缩放比率 `volume_ratio`；
        3. 市场情绪与广度维度（20%）：多空力量占比（如领涨占比、上涨个股比例）；
        4. 全球共振传导维度（20%）：基于板块与全球指数/宏观指标关联度的定向正向/负向传导分。

        Returns:
            {
                "standard_name": 标准板块名,
                "style_name": 风格大类,
                "bullish_composite_index": 0~100 上涨综合指标,
                "bearish_composite_index": 0~100 下跌综合指标,
                "composite_grade": 综合评级,
                "resonance_score": 全球共振传导分,
                "momentum_score": 动量分,
                "volume_expansion_ratio": 量能扩张比,
                "key_drivers": 核心驱动力解析
            }
        """
        raw_name = str(board.get("name", "") or "")
        std_meta = get_standard_sector_meta(raw_name)
        std_name = std_meta["name"]

        change_pct = float(board.get("change_pct", 0.0) or 0.0)
        volume_ratio = float(board.get("volume_ratio", 1.0) or 1.0)
        turnover_rate = float(board.get("turnover_rate", 2.5) or 2.5)

        global_indices_map = global_indices_map or {}
        macro_map = macro_map or {}

        # --------------------------------------------------------------
        # 1. 价格动量分 (0 ~ 100)
        # --------------------------------------------------------------
        # 上涨动量：正收益越高得分越高（+3% 对应 ~85分）
        bullish_momentum = round(100.0 / (1.0 + math.exp(-0.8 * (change_pct - 0.2))), 1)
        # 下跌动量：负收益越深得分越高（-3% 对应 ~85分）
        bearish_momentum = round(100.0 / (1.0 + math.exp(0.8 * (change_pct + 0.2))), 1)

        # --------------------------------------------------------------
        # 2. 成交量变化与换手活跃度分 (0 ~ 100)
        # --------------------------------------------------------------
        # 上涨放量最佳（volume_ratio >= 1.25 得高分）；下跌放量则放大恐慌分
        if volume_ratio >= 1.0:
            vol_expansion_up = min(100.0, 50.0 + (volume_ratio - 1.0) * 80.0)
            vol_panic_down = min(100.0, 50.0 + (volume_ratio - 1.0) * 90.0) if change_pct < 0 else 30.0
        else:
            vol_expansion_up = max(10.0, 50.0 - (1.0 - volume_ratio) * 60.0)
            vol_panic_down = max(15.0, 45.0 - (1.0 - volume_ratio) * 50.0)

        # --------------------------------------------------------------
        # 3. 市场情绪与多空广度分 (0 ~ 100)
        # --------------------------------------------------------------
        up_ratio = float(board.get("up_ratio", 0.5) or 0.5)
        bullish_sentiment = round(up_ratio * 100.0, 1)
        bearish_sentiment = round((1.0 - up_ratio) * 100.0, 1)

        # --------------------------------------------------------------
        # 4. 全球共振传导分 (0 ~ 100)
        # --------------------------------------------------------------
        resonance_up, resonance_down = self._calculate_global_resonance(
            std_meta=std_meta,
            global_score=global_score,
            global_indices_map=global_indices_map,
            macro_map=macro_map,
        )

        # --------------------------------------------------------------
        # 5. 加权计算最终上涨与下跌综合指标
        # --------------------------------------------------------------
        bullish_index = round(
            0.35 * bullish_momentum
            + 0.25 * vol_expansion_up
            + 0.20 * bullish_sentiment
            + 0.20 * resonance_up,
            1,
        )
        bullish_index = max(0.0, min(100.0, bullish_index))

        bearish_index = round(
            0.35 * bearish_momentum
            + 0.25 * vol_panic_down
            + 0.20 * bearish_sentiment
            + 0.20 * resonance_down,
            1,
        )
        bearish_index = max(0.0, min(100.0, bearish_index))

        # 评级定性
        grade = self._evaluate_composite_grade(bullish_index, bearish_index, change_pct)

        # 驱动因素描述
        drivers = [
            f"自身动能 {change_pct:+.2f}% (动量分 {bullish_momentum:.0f}/{bearish_momentum:.0f})",
            f"量能扩张比 {volume_ratio:.2f}x (活跃换手 {turnover_rate:.1f}%)",
            f"全球共振影响 {resonance_up:.0f} (风格: {std_meta['style_name']})",
        ]

        return {
            "standard_code": std_meta["code"],
            "standard_name": std_name,
            "style_code": std_meta["style"],
            "style_name": std_meta["style_name"],
            "change_pct": round(change_pct, 2),
            "volume_ratio": round(volume_ratio, 2),
            "turnover_rate": round(turnover_rate, 2),
            "bullish_composite_index": bullish_index,
            "bearish_composite_index": bearish_index,
            "composite_grade": grade,
            "resonance_score": round(resonance_up - resonance_down, 1),
            "drivers": drivers,
        }

    def _calculate_global_resonance(
        self,
        std_meta: Dict[str, Any],
        global_score: float,
        global_indices_map: Dict[str, float],
        macro_map: Dict[str, float],
    ) -> Tuple[float, float]:
        """
        根据板块特性与全球关联指标计算正向/负向共振传导分。
        """
        links = std_meta.get("global_links", ["SPX"])
        linked_pcts: List[float] = []

        for code in links:
            if code in global_indices_map:
                linked_pcts.append(global_indices_map[code])
            elif code in macro_map:
                linked_pcts.append(macro_map[code])

        if linked_pcts:
            avg_linked = sum(linked_pcts) / len(linked_pcts)
        else:
            avg_linked = global_score

        # 宏观资产特定偏好注入
        sec_code = std_meta.get("code")
        if sec_code == "petroleum" and "WTI" in macro_map:
            avg_linked = 0.6 * avg_linked + 0.4 * macro_map["WTI"]
        elif sec_code == "nonferrous" and "GOLD" in macro_map:
            avg_linked = 0.6 * avg_linked + 0.4 * macro_map["GOLD"]
        elif sec_code in ("banking", "utilities") and "TNX" in macro_map:
            # 利率上行或震荡有利于高股息/银行相对收益
            avg_linked = 0.7 * avg_linked + 0.3 * (1.0 if macro_map["TNX"] >= 0 else -0.5)

        # 归一化为 0~100 的共振分
        res_up = round(100.0 / (1.0 + math.exp(-0.7 * avg_linked)), 1)
        res_down = round(100.0 / (1.0 + math.exp(0.7 * avg_linked)), 1)
        return res_up, res_down

    @staticmethod
    def _evaluate_composite_grade(bullish_idx: float, bearish_idx: float, change_pct: float) -> str:
        diff = bullish_idx - bearish_idx
        if bullish_idx >= 70.0 and diff >= 20.0:
            return "强势领涨"
        if bullish_idx >= 58.0 and diff >= 10.0:
            return "偏强蓄势"
        if bearish_idx >= 70.0 and diff <= -20.0:
            return "承压调整"
        if bearish_idx >= 58.0 and diff <= -10.0:
            return "偏弱防守"
        if change_pct >= 1.5:
            return "超跌反弹"
        return "均衡震荡"

    def process_sector_rankings(
        self,
        sectors: Dict[str, Dict[str, List[Dict[str, Any]]]],
        global_score: float,
        global_indices: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        macro: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        批量处理行业、概念、地域板块，完成标准化并输出全套综合指标。
        """
        # 构建全球指数与宏观速查表
        global_map: Dict[str, float] = {}
        if global_indices:
            for region_items in global_indices.values():
                for it in region_items:
                    code = it.get("code")
                    pct = it.get("change_pct")
                    if code and pct is not None:
                        global_map[code] = float(pct)

        macro_map: Dict[str, float] = {}
        if macro and "items" in macro:
            for it in macro["items"]:
                code = it.get("code")
                pct = it.get("change_pct")
                if code and pct is not None:
                    macro_map[code] = float(pct)

        processed_groups = []
        for key in ("industry", "concept", "region"):
            meta = sectors.get(key) or {}
            top_raw = meta.get("top") or []
            bottom_raw = meta.get("bottom") or []

            def _process_list(raw_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
                results = []
                for board in raw_list:
                    indicators = self.calculate_composite_indicators(
                        board=board,
                        global_score=global_score,
                        global_indices_map=global_map,
                        macro_map=macro_map,
                    )
                    merged = {**board, **indicators}
                    results.append(merged)
                return results

            processed_groups.append({
                "key": key,
                "label": meta.get("label", key),
                "top": _process_list(top_raw),
                "bottom": _process_list(bottom_raw),
            })

        return processed_groups


_singleton_sector_service: Optional[SectorStandardizationService] = None


def get_sector_standardization_service() -> SectorStandardizationService:
    global _singleton_sector_service
    if _singleton_sector_service is None:
        _singleton_sector_service = SectorStandardizationService()
    return _singleton_sector_service
