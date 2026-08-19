# -*- coding: utf-8 -*-
"""
===================================
股票分类体系与多维判定服务 (Stock Category Service)
===================================

职责：
1. 实现多维股票分类判定算法（融合行业属性、主营业务、产品类型、概念板块、公司名称特征）
2. 提供单只股票判定、批量分类与手动分类覆盖模式
3. 提供分类规则管理、导入导出（JSON/CSV）与自动定时更新能力
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from data_provider.base import normalize_stock_code
from src.repositories.stock_category_repo import StockCategoryRepository
from src.storage import StockCategory

logger = logging.getLogger(__name__)


# 常见 A 股 / 港股 / 美股行业基础映射辅助表（离线/快速匹配兜底）
FALLBACK_INDUSTRY_CATEGORY_MAP: Dict[str, str] = {
    # 科技 / 电子
    "电子": "tech", "半导体": "tech", "集成电路": "tech", "消费电子": "tech", "光学光电子": "tech",
    "元件": "tech", "电子化学品": "tech", "其他电子": "tech", "半导体芯片": "tech", "芯片": "tech",
    "存储芯片": "tech", "先进封装": "tech", "光刻机": "tech", "传感器": "tech", "PCB": "tech",
    # 农业
    "农林牧渔": "agri", "种植业": "agri", "养殖业": "agri", "饲料": "agri", "农产品加工": "agri",
    "渔业": "agri", "林业": "agri", "动物保健": "agri", "种业": "agri", "生猪养殖": "agri",
    # 建筑 / 地产
    "建筑装饰": "construct", "房屋建设": "construct", "基础建设": "construct", "装修装饰": "construct",
    "专业工程": "construct", "工程咨询服务": "construct", "水泥": "construct", "玻璃玻纤": "construct",
    "建筑材料": "construct", "房地产": "construct", "园区开发": "construct", "物业管理": "construct",
    # 计算机
    "计算机": "computer", "软件开发": "computer", "IT服务": "computer", "计算机设备": "computer",
    "互联网服务": "computer", "游戏": "computer", "人工智能": "computer", "数据中心": "computer",
    "云计算": "computer", "网络安全": "computer", "大数据": "computer", "信创": "computer",
    # 通信
    "通信": "comm", "通信设备": "comm", "通信服务": "comm", "电信运营": "comm", "光通信": "comm",
    "5G概念": "comm", "卫星通信": "comm", "量子通信": "comm", "光模块": "comm",
    # 金融
    "银行": "finance", "证券": "finance", "保险": "finance", "多元金融": "finance", "信托": "finance",
    "券商": "finance", "期货": "finance", "资产管理": "finance",
    # 医药生物
    "医药生物": "medical", "化学制药": "medical", "中药": "medical", "生物制品": "medical",
    "医疗器械": "medical", "医疗服务": "medical", "医药商业": "medical", "CXO": "medical", "创新药": "medical",
    # 消费
    "食品饮料": "consumer", "白酒": "consumer", "啤酒": "consumer", "饮料乳品": "consumer",
    "乳品": "consumer", "休闲食品": "consumer", "调味发酵品": "consumer", "肉制品": "consumer",
    "食品加工": "consumer", "家用电器": "consumer", "小家电": "consumer", "白电": "consumer",
    "纺织服饰": "consumer", "轻工制造": "consumer", "商贸零售": "consumer", "社会服务": "consumer",
    "旅游酒店": "consumer", "美容护理": "consumer", "跨境电商": "consumer", "百货": "consumer",
    # 能源化工 / 资源大宗
    "石油石化": "energy", "煤炭": "energy", "电力": "energy", "公用事业": "energy", "光伏设备": "energy",
    "风电设备": "energy", "电池": "energy", "能源金属": "energy", "基础化工": "energy", "化学原料": "energy",
    "化学制品": "energy", "环保": "energy", "燃气": "energy", "有色金属": "energy", "贵金属": "energy",
    "黄金": "energy", "铜": "energy", "铝": "energy", "锂矿": "energy", "稀土": "energy",
    # 高端制造 / 汽车 / 装备
    "机械设备": "manufacturing", "自动化设备": "manufacturing", "通用设备": "manufacturing",
    "专用设备": "manufacturing", "轨交设备": "manufacturing", "汽车": "manufacturing",
    "汽车零部件": "manufacturing", "乘用车": "manufacturing", "商用车": "manufacturing",
    "国防军工": "manufacturing", "航空装备": "manufacturing", "航海装备": "manufacturing",
    "电力设备": "manufacturing", "电网设备": "manufacturing", "电机": "manufacturing",
    "机器人": "manufacturing", "工业母机": "manufacturing", "仪器仪表": "manufacturing",
}


class StockCategoryService:
    """股票分类体系业务服务"""

    def __init__(self, repo: Optional[StockCategoryRepository] = None):
        self.repo = repo or StockCategoryRepository()

    # ------------------------------------------------------------------
    # 1. 股票分类规则体系管理
    # ------------------------------------------------------------------
    def get_categories(self, active_only: bool = True) -> List[Dict[str, Any]]:
        """获取所有分类体系列表（附带该类别下股票数量统计）"""
        categories = self.repo.list_categories(active_only=active_only)
        counts = self.repo.count_stocks_by_category()

        result = []
        for cat in categories:
            d = cat.to_dict()
            d["stock_count"] = counts.get(cat.code, 0)
            result.append(d)
        return result

    def get_category(self, code: str) -> Optional[Dict[str, Any]]:
        """获取单个分类信息"""
        cat = self.repo.get_category_by_code(code)
        if not cat:
            return None
        counts = self.repo.count_stocks_by_category()
        d = cat.to_dict()
        d["stock_count"] = counts.get(cat.code, 0)
        return d

    def create_category(
        self,
        *,
        code: str,
        name: str,
        color: str = "#8B5CF6",
        icon: Optional[str] = None,
        description: Optional[str] = None,
        keywords: Optional[List[str]] = None,
        priority: int = 10,
        sort_order: int = 0,
        is_active: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """创建自定义分类"""
        code = code.strip().lower()
        if not re.fullmatch(r"^[a-zA-Z0-9_-]{2,32}$", code):
            raise ValueError("分类代码必须为 2-32 位的英文字母、数字、下划线或连字符")
        if not name.strip():
            raise ValueError("分类名称不能为空")

        cat = self.repo.create_category(
            code=code,
            name=name.strip(),
            color=color.strip() if color else "#8B5CF6",
            icon=icon.strip() if icon else None,
            description=description.strip() if description else None,
            keywords=keywords or [],
            priority=priority,
            sort_order=sort_order,
            is_system=False,
            is_active=is_active,
        )
        return cat.to_dict() if cat else None

    def update_category(
        self,
        code: str,
        *,
        name: Optional[str] = None,
        color: Optional[str] = None,
        icon: Optional[str] = None,
        description: Optional[str] = None,
        keywords: Optional[List[str]] = None,
        priority: Optional[int] = None,
        sort_order: Optional[int] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        """更新分类定义及关键词匹配规则"""
        cat = self.repo.update_category(
            code=code,
            name=name.strip() if name is not None else None,
            color=color.strip() if color is not None else None,
            icon=icon.strip() if icon is not None else None,
            description=description.strip() if description is not None else None,
            keywords=keywords,
            priority=priority,
            sort_order=sort_order,
            is_active=is_active,
        )
        return cat.to_dict() if cat else None

    def delete_category(self, code: str) -> bool:
        """删除或停用分类"""
        return self.repo.delete_category(code)

    # ------------------------------------------------------------------
    # 2. 多维分类判定算法核心
    # ------------------------------------------------------------------
    def classify_stock_data(
        self,
        *,
        stock_code: str,
        stock_name: Optional[str] = None,
        industry: Optional[str] = None,
        business_summary: Optional[str] = None,
        concepts: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        多维分类判定算法（纯算法计算，不持久化）

        判定维度：
        1. 行业属性匹配 (权重: 0.40)
        2. 主营业务与产品关键词匹配 (权重: 0.35)
        3. 所属概念板块命中 (权重: 0.15)
        4. 股票名称特征命中 (权重: 0.10)

        Returns:
            Dict: {
                "category_code": str,
                "category_name": str,
                "category_color": str,
                "confidence": float,
                "reason": str,
                "scores": Dict[str, float]
            }
        """
        stock_code = normalize_stock_code(stock_code)
        categories = self.repo.list_categories(active_only=True)
        if not categories:
            return {
                "category_code": "tech",
                "category_name": "科技",
                "category_color": "#8B5CF6",
                "confidence": 0.5,
                "reason": "系统暂无可用分类体系，使用默认科技分类",
                "scores": {},
            }

        industry_str = (industry or "").strip()
        biz_str = (business_summary or "").strip()
        name_str = (stock_name or "").strip()
        concepts_list = [c.strip() for c in (concepts or []) if c.strip()]
        concepts_str = " ".join(concepts_list)

        cat_scores: Dict[str, float] = {}
        cat_reasons: Dict[str, List[str]] = {}
        category_map: Dict[str, StockCategory] = {c.code: c for c in categories}

        for cat in categories:
            score = 0.0
            reasons = []
            keywords: List[str] = cat.to_dict().get("keywords", [])

            # 1. 行业匹配维度 (精确/前缀/包含)
            if industry_str:
                # 检查直接行业映射
                for ind_key, mapped_cat_code in FALLBACK_INDUSTRY_CATEGORY_MAP.items():
                    if ind_key in industry_str and mapped_cat_code == cat.code:
                        score += 45.0
                        reasons.append(f"行业【{industry_str}】匹配规则")
                        break

                # 检查行业名称是否包含分类名或关键词
                if cat.name in industry_str:
                    score += 40.0
                    reasons.append(f"行业含分类名【{cat.name}】")
                else:
                    for kw in keywords:
                        if kw in industry_str:
                            score += 25.0
                            reasons.append(f"行业命中关键词【{kw}】")
                            break

            # 2. 主营业务与核心产品关键词匹配维度
            if biz_str:
                hit_biz_kws = [kw for kw in keywords if kw in biz_str]
                if hit_biz_kws:
                    # 匹配越多，得分越高（上限 40 分）
                    biz_score = min(40.0, len(hit_biz_kws) * 12.0)
                    score += biz_score
                    top_hits = hit_biz_kws[:3]
                    reasons.append(f"主营命中关键词：{'、'.join(top_hits)}")

            # 3. 概念板块匹配维度
            if concepts_str:
                hit_concept_kws = [kw for kw in keywords if kw in concepts_str]
                if hit_concept_kws:
                    concept_score = min(20.0, len(hit_concept_kws) * 8.0)
                    score += concept_score
                    reasons.append(f"概念板块命中：{'、'.join(hit_concept_kws[:2])}")

            # 4. 股票名称特征维度
            if name_str:
                if cat.name in name_str:
                    score += 15.0
                    reasons.append(f"股票名称含【{cat.name}】")
                else:
                    hit_name_kws = [kw for kw in keywords if len(kw) >= 2 and kw in name_str]
                    if hit_name_kws:
                        score += 10.0
                        reasons.append(f"股票名称命中【{hit_name_kws[0]}】")

            # 融入分类自身的 priority 优先级微调（每 10 priority +1 分）
            if score > 0:
                score += (cat.priority / 10.0)

            cat_scores[cat.code] = score
            cat_reasons[cat.code] = reasons

        # 提取核心概念标签（过滤掉宽泛交易类概念）
        IGNORED_CONCEPTS = {
            "融资融券", "转融券标的", "深股通", "沪股通", "富时罗素", "MSCI中国", "标普道琼斯A股",
            "机构重仓", "证金持股", "预盈预增", "预降预亏", "高送转", "注册制次新股", "昨日涨停", "昨日触板",
            "央企国企改革", "地方国企改革", "深成500", "沪深300", "上证50", "中证500", "中证1000",
        }
        filtered_concepts = [c for c in concepts_list if c not in IGNORED_CONCEPTS and len(c) >= 2]
        concept_tags = filtered_concepts[:5]

        # 选出最高得分分类
        sorted_scores = sorted(cat_scores.items(), key=lambda x: x[1], reverse=True)
        best_code, best_score = sorted_scores[0]
        best_cat = category_map.get(best_code, categories[0])

        if best_score > 0:
            confidence = min(0.99, max(0.55, best_score / 70.0))
            reason_text = "；".join(cat_reasons.get(best_code, []))
            if not reason_text:
                reason_text = f"基于行业与主营特征自动归类至【{best_cat.name}】"
        else:
            # 未命中任何规则， fallback 到默认第一个分类或科技
            fallback_code = "tech" if "tech" in category_map else categories[0].code
            best_cat = category_map.get(fallback_code, categories[0])
            confidence = 0.40
            reason_text = f"未命中明确特征规则，暂分配默认【{best_cat.name}】"

        return {
            "category_code": best_cat.code,
            "category_name": best_cat.name,
            "category_color": best_cat.color,
            "confidence": round(confidence, 2),
            "reason": reason_text,
            "concept_tags": concept_tags,
            "scores": {k: round(v, 1) for k, v in cat_scores.items() if v > 0},
            "reasons": cat_reasons,
        }

    def test_rule_matching(
        self,
        *,
        stock_code: Optional[str] = None,
        stock_name: Optional[str] = None,
        industry: Optional[str] = None,
        business_summary: Optional[str] = None,
        concepts: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        规则调试测试沙盒：输入任意维度信息，即时返回算法判定结果与得分权重明细
        """
        return self.classify_stock_data(
            stock_code=stock_code or "600000",
            stock_name=stock_name,
            industry=industry,
            business_summary=business_summary,
            concepts=concepts or [],
        )

    def fetch_stock_meta(self, stock_code: str) -> Dict[str, Any]:
        """从数据源提取股票名称、所属行业、主营业务与概念板块等元信息"""
        stock_code = normalize_stock_code(stock_code)
        stock_name = ""
        industry = ""
        business_summary = ""
        concepts = []

        try:
            from data_provider.base import DataFetcherManager
            manager = DataFetcherManager()
            stock_name = manager.get_stock_name(stock_code) or ""
            boards = manager.get_belong_boards(stock_code)
            for b in boards:
                b_name = b.get("board_name") or b.get("name") or ""
                b_type = b.get("board_type") or b.get("type") or ""
                if "行业" in b_type or "行业" in str(b):
                    if not industry:
                        industry = b_name
                else:
                    concepts.append(b_name)
        except Exception as e:
            logger.debug(f"获取股票 {stock_code} 板块信息失败: {e}")

        # 尝试调用 efinance get_base_info
        if not industry or not business_summary:
            try:
                import efinance as ef
                base_info = ef.stock.get_base_info(stock_code)
                if base_info is not None:
                    if isinstance(base_info, dict):
                        industry = industry or base_info.get("所处行业", "")
                        stock_name = stock_name or base_info.get("股票名称", "")
                        business_summary = base_info.get("主营业务", "") or base_info.get("主要业务", "") or ""
            except Exception as e:
                logger.debug(f"efinance 获取基本信息失败 {stock_code}: {e}")

        return {
            "stock_code": stock_code,
            "stock_name": stock_name,
            "industry": industry,
            "business_summary": business_summary,
            "concepts": concepts,
        }

    # ------------------------------------------------------------------
    # 3. 个股分类标记、批量判定与手动设置
    # ------------------------------------------------------------------
    def classify_and_save_stock(
        self,
        stock_code: str,
        stock_name: Optional[str] = None,
        industry: Optional[str] = None,
        business_summary: Optional[str] = None,
        overwrite_manual: bool = False,
    ) -> Dict[str, Any]:
        """对单只股票进行多维判定并保存映射"""
        stock_code = normalize_stock_code(stock_code)

        # 检查是否已是 manual 且不强制覆盖
        existing = self.repo.get_mapping_by_code(stock_code)
        if existing and existing.source == "manual" and not overwrite_manual:
            cat = self.repo.get_category_by_code(existing.category_code)
            mapping_dict = existing.to_dict()
            return {
                "stock_code": stock_code,
                "stock_name": existing.stock_name or stock_name,
                "category_code": existing.category_code,
                "category_name": cat.name if cat else existing.category_code,
                "category_color": cat.color if cat else "#8B5CF6",
                "source": "manual",
                "confidence": existing.confidence,
                "reason": existing.reason or "手动指定分类",
                "industry": existing.industry or industry,
                "business_summary": existing.business_summary or business_summary,
                "concept_tags": mapping_dict.get("concept_tags", []),
                "custom_tags": mapping_dict.get("custom_tags", []),
            }

        # 如果未传入行业/主营，则尝试自动抓取元数据
        if not industry or not stock_name:
            meta = self.fetch_stock_meta(stock_code)
            stock_name = stock_name or meta.get("stock_name")
            industry = industry or meta.get("industry")
            business_summary = business_summary or meta.get("business_summary")
            concepts = meta.get("concepts", [])
        else:
            concepts = []

        result = self.classify_stock_data(
            stock_code=stock_code,
            stock_name=stock_name,
            industry=industry,
            business_summary=business_summary,
            concepts=concepts,
        )

        mapping = self.repo.save_mapping(
            stock_code=stock_code,
            category_code=result["category_code"],
            stock_name=stock_name,
            source="auto",
            confidence=result["confidence"],
            reason=result["reason"],
            industry=industry,
            business_summary=business_summary,
            concept_tags=result.get("concept_tags", []),
            overwrite_manual=overwrite_manual,
        )
        mapping_dict = mapping.to_dict() if mapping else {}

        return {
            "stock_code": stock_code,
            "stock_name": stock_name,
            "category_code": result["category_code"],
            "category_name": result["category_name"],
            "category_color": result["category_color"],
            "source": mapping.source if mapping else "auto",
            "confidence": result["confidence"],
            "reason": result["reason"],
            "industry": industry,
            "business_summary": business_summary,
            "concept_tags": mapping_dict.get("concept_tags", result.get("concept_tags", [])),
            "custom_tags": mapping_dict.get("custom_tags", []),
        }

    def set_manual_category(
        self,
        *,
        stock_code: str,
        category_code: str,
        stock_name: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """用户手动设置/修改股票分类（标记为 manual 锁定）"""
        stock_code = normalize_stock_code(stock_code)
        cat = self.repo.get_category_by_code(category_code)
        if not cat:
            raise ValueError(f"分类代码 '{category_code}' 不存在")

        if not stock_name:
            # 尝试获取已有名称
            existing = self.repo.get_mapping_by_code(stock_code)
            if existing and existing.stock_name:
                stock_name = existing.stock_name
            else:
                meta = self.fetch_stock_meta(stock_code)
                stock_name = meta.get("stock_name", "")

        mapping = self.repo.save_mapping(
            stock_code=stock_code,
            category_code=category_code,
            stock_name=stock_name,
            source="manual",
            confidence=1.0,
            reason=reason or f"用户手动指定为【{cat.name}】",
            overwrite_manual=True,
        )
        if not mapping:
            return None

        mapping_dict = mapping.to_dict()
        return {
            "stock_code": stock_code,
            "stock_name": stock_name,
            "category_code": cat.code,
            "category_name": cat.name,
            "category_color": cat.color,
            "source": "manual",
            "confidence": 1.0,
            "reason": mapping.reason,
            "concept_tags": mapping_dict.get("concept_tags", []),
            "custom_tags": mapping_dict.get("custom_tags", []),
            "updated_at": mapping.updated_at.isoformat() if mapping.updated_at else None,
        }

    def update_custom_tags(self, stock_code: str, custom_tags: List[str]) -> Optional[Dict[str, Any]]:
        """更新个股用户自定义个性化标签"""
        stock_code = normalize_stock_code(stock_code)
        # 确保存在 mapping 记录
        existing = self.repo.get_mapping_by_code(stock_code)
        if not existing:
            # 自动初始化一条映射
            self.classify_and_save_stock(stock_code)

        mapping = self.repo.update_custom_tags(stock_code, custom_tags)
        if not mapping:
            return None
        cat = self.repo.get_category_by_code(mapping.category_code)
        mapping_dict = mapping.to_dict()
        return {
            "stock_code": stock_code,
            "stock_name": mapping.stock_name,
            "category_code": mapping.category_code,
            "category_name": cat.name if cat else mapping.category_code,
            "category_color": cat.color if cat else "#8B5CF6",
            "source": mapping.source,
            "confidence": mapping.confidence,
            "reason": mapping.reason,
            "concept_tags": mapping_dict.get("concept_tags", []),
            "custom_tags": mapping_dict.get("custom_tags", []),
            "updated_at": mapping.updated_at.isoformat() if mapping.updated_at else None,
        }

    def batch_update_custom_tags(
        self,
        stock_codes: List[str],
        tags_to_add: Optional[List[str]] = None,
        tags_to_remove: Optional[List[str]] = None,
        replace_tags: Optional[List[str]] = None,
    ) -> int:
        """批量更新股票自定义标签"""
        normalized_codes = [normalize_stock_code(c) for c in stock_codes if c.strip()]
        return self.repo.batch_update_custom_tags(
            stock_codes=normalized_codes,
            tags_to_add=tags_to_add,
            tags_to_remove=tags_to_remove,
            replace_tags=replace_tags,
        )

    def batch_update_category(
        self,
        stock_codes: List[str],
        category_code: str,
        reason: Optional[str] = "用户批量手动设置",
    ) -> int:
        """批量修改主分类"""
        normalized_codes = [normalize_stock_code(c) for c in stock_codes if c.strip()]
        return self.repo.batch_update_category(
            stock_codes=normalized_codes,
            category_code=category_code,
            reason=reason,
        )

    def batch_classify_stocks(
        self,
        stock_codes: List[str],
        overwrite_manual: bool = False,
    ) -> List[Dict[str, Any]]:
        """批量对指定股票列表执行分类判定与保存"""
        results = []
        for code in stock_codes:
            clean_code = normalize_stock_code(code)
            if not clean_code:
                continue
            res = self.classify_and_save_stock(clean_code, overwrite_manual=overwrite_manual)
            results.append(res)
        return results

    def get_stock_category_tags(self, stock_codes: List[str]) -> Dict[str, Dict[str, Any]]:
        """
        批量获取股票的类别标签（包含主分类、概念标签、自定义标签）
        """
        if not stock_codes:
            return {}

        normalized_codes = [normalize_stock_code(c) for c in stock_codes if c.strip()]
        mappings = self.repo.get_mappings_by_codes(normalized_codes)
        categories = {c.code: c for c in self.repo.list_categories(active_only=False)}
        trends = self.get_category_market_trends()

        result: Dict[str, Dict[str, Any]] = {}
        missing_codes: List[str] = []

        for code in normalized_codes:
            if code in mappings:
                m = mappings[code]
                cat = categories.get(m.category_code)
                m_dict = m.to_dict()
                cat_trend = trends.get(m.category_code, {})
                result[code] = {
                    "stock_code": m.stock_code,
                    "stock_name": m.stock_name,
                    "category_code": m.category_code,
                    "category_name": cat.name if cat else m.category_code,
                    "category_color": cat.color if cat else "#8B5CF6",
                    "category_icon": cat.icon if cat else None,
                    "source": m.source,
                    "confidence": m.confidence,
                    "reason": m.reason,
                    "concept_tags": m_dict.get("concept_tags", []),
                    "custom_tags": m_dict.get("custom_tags", []),
                    "trend_status": cat_trend.get("trend_status", "neutral_divergent"),
                    "trend_label": cat_trend.get("trend_label", "⚖️ 震荡分化"),
                    "trend_direction": cat_trend.get("trend_direction", "flat"),
                    "trend_reason": cat_trend.get("trend_reason", ""),
                    "momentum_score": cat_trend.get("momentum_score", 0.0),
                }
            else:
                missing_codes.append(code)

        # 对未分类的股票进行快速判定补齐（100% 全覆盖兜底）
        if missing_codes:
            for code in missing_codes:
                try:
                    classified = self.classify_and_save_stock(code)
                    c_code = classified["category_code"]
                    cat_trend = trends.get(c_code, {})
                    result[code] = {
                        "stock_code": classified["stock_code"],
                        "stock_name": classified.get("stock_name"),
                        "category_code": c_code,
                        "category_name": classified["category_name"],
                        "category_color": classified["category_color"],
                        "category_icon": None,
                        "source": classified.get("source", "auto"),
                        "confidence": classified.get("confidence", 1.0),
                        "reason": classified.get("reason"),
                        "concept_tags": classified.get("concept_tags", []),
                        "custom_tags": classified.get("custom_tags", []),
                        "trend_status": cat_trend.get("trend_status", "neutral_divergent"),
                        "trend_label": cat_trend.get("trend_label", "⚖️ 震荡分化"),
                        "trend_direction": cat_trend.get("trend_direction", "flat"),
                        "trend_reason": cat_trend.get("trend_reason", ""),
                        "momentum_score": cat_trend.get("momentum_score", 0.0),
                    }
                except Exception as e:
                    logger.warning(f"补齐股票 {code} 分类失败: {e}")
                    # 坚固兜底，避免任何股票出现无类别
                    fallback_cat = categories.get("tech") or next(iter(categories.values()), None)
                    c_code = fallback_cat.code if fallback_cat else "tech"
                    cat_trend = trends.get(c_code, {})
                    result[code] = {
                        "stock_code": code,
                        "stock_name": code,
                        "category_code": c_code,
                        "category_name": fallback_cat.name if fallback_cat else "科技",
                        "category_color": fallback_cat.color if fallback_cat else "#8B5CF6",
                        "category_icon": None,
                        "source": "auto",
                        "confidence": 0.5,
                        "reason": "基础规则自动兜底",
                        "concept_tags": [],
                        "custom_tags": [],
                        "trend_status": cat_trend.get("trend_status", "neutral_divergent"),
                        "trend_label": cat_trend.get("trend_label", "⚖️ 震荡分化"),
                        "trend_direction": cat_trend.get("trend_direction", "flat"),
                        "trend_reason": cat_trend.get("trend_reason", ""),
                        "momentum_score": cat_trend.get("momentum_score", 0.0),
                    }

        return result

    def get_category_market_trends(self) -> Dict[str, Dict[str, Any]]:
        """
        基于 A 股大盘指数、美/日/韩主要市场、大宗汇率与各板块联动表现，
        为各板块分类计算量化共振动量分，并生成直观的市场涨跌态势标签。
        """
        global_indices: Dict[str, float] = {}
        try:
            from src.services.pre_market_service import PreMarketService
            pm = PreMarketService()
            pm_data = pm.get_latest_analysis()
            if pm_data and isinstance(pm_data, dict):
                for grp in pm_data.get("index_groups", []):
                    for it in grp.get("items", []):
                        code = it.get("code")
                        pct = it.get("change_pct")
                        if code and pct is not None:
                            global_indices[code] = float(pct)
                for it in pm_data.get("macro", {}).get("items", []):
                    code = it.get("code")
                    pct = it.get("change_pct")
                    if code and pct is not None:
                        global_indices[code] = float(pct)
        except Exception as e:
            logger.debug(f"读取盘前全球市场数据异常: {e}")

        ixic = global_indices.get("IXIC", 0.0)
        spx = global_indices.get("SPX", 0.0)
        dji = global_indices.get("DJI", 0.0)
        n225 = global_indices.get("N225", 0.0)
        kq11 = global_indices.get("KQ11", 0.0)
        hsi = global_indices.get("HSI", 0.0)
        hstech = global_indices.get("HSTECH", 0.0)
        wti = global_indices.get("WTI", 0.0)
        gold = global_indices.get("GOLD", 0.0)
        usdcnh = global_indices.get("USDCNH", 0.0)

        CATEGORY_MODELS = {
            "tech": {
                "score": 0.50 * ixic + 0.30 * hstech + 0.20 * kq11,
                "driver": f"美股纳指({ixic:+.2f}%) + 恒生科技({hstech:+.2f}%) + 韩国科斯达克({kq11:+.2f}%)共振映射",
            },
            "computer": {
                "score": 0.55 * ixic + 0.30 * hstech + 0.15 * spx,
                "driver": f"美股科技巨头({ixic:+.2f}%) + 算力/软件外围链共振",
            },
            "comm": {
                "score": 0.45 * ixic + 0.35 * hstech + 0.20 * n225,
                "driver": f"全球光通信与算力网络需求催化，纳指({ixic:+.2f}%)拉动",
            },
            "consumer": {
                "score": 0.40 * hsi + 0.35 * spx - 0.25 * usdcnh,
                "driver": f"恒指核心资产({hsi:+.2f}%)与大盘蓝筹托底，汇率({usdcnh:+.2f}%)引导",
            },
            "finance": {
                "score": 0.50 * hsi + 0.30 * spx - 0.20 * usdcnh,
                "driver": f"外资与大盘权重共振，恒指({hsi:+.2f}%)与A50托底效应",
            },
            "energy": {
                "score": 0.50 * wti + 0.50 * gold,
                "driver": f"WTI原油({wti:+.2f}%)与COMEX黄金({gold:+.2f}%)大宗周期联动",
            },
            "manufacturing": {
                "score": 0.40 * n225 + 0.35 * dji + 0.25 * spx,
                "driver": f"亚太制造链日经({n225:+.2f}%)与全球工业母机/设备周期映射",
            },
            "medical": {
                "score": 0.40 * spx + 0.35 * hsi + 0.25 * ixic,
                "driver": f"全球生物科技估值修复与高确定性防御属性",
            },
            "construct": {
                "score": 0.50 * hsi + 0.50 * dji,
                "driver": f"大盘周期蓝筹与稳增长政策预期映射",
            },
            "agri": {
                "score": 0.50 * wti + 0.50 * spx,
                "driver": f"农产品大宗商品与内需通胀预期联动",
            },
        }

        trends: Dict[str, Dict[str, Any]] = {}
        for cat_code, model in CATEGORY_MODELS.items():
            raw_score = model["score"]
            if raw_score >= 0.75:
                trend_status = "leading_bull"
                trend_label = "🔥 强势领涨"
                trend_direction = "up"
            elif raw_score >= 0.25:
                trend_status = "moderate_bull"
                trend_label = "🚀 震荡偏多"
                trend_direction = "up"
            elif raw_score >= -0.25:
                trend_status = "neutral_divergent"
                trend_label = "⚖️ 震荡分化"
                trend_direction = "flat"
            elif raw_score >= -0.75:
                trend_status = "moderate_bear"
                trend_label = "📉 承压整理"
                trend_direction = "down"
            else:
                trend_status = "defensive_bear"
                trend_label = "❄️ 弱势防守"
                trend_direction = "down"

            trends[cat_code] = {
                "category_code": cat_code,
                "momentum_score": round(raw_score, 2),
                "trend_status": trend_status,
                "trend_label": trend_label,
                "trend_direction": trend_direction,
                "trend_reason": model["driver"],
            }
        return trends

    def list_mappings(
        self,
        category_code: Optional[str] = None,
        source: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """分页获取股票分类映射列表"""
        offset = max(0, (page - 1) * page_size)
        items, total = self.repo.list_mappings(
            category_code=category_code,
            source=source,
            search=search,
            limit=page_size,
            offset=offset,
        )
        categories = {c.code: c for c in self.repo.list_categories(active_only=False)}

        data = []
        for m in items:
            cat = categories.get(m.category_code)
            m_dict = m.to_dict()
            data.append({
                "id": m.id,
                "stock_code": m.stock_code,
                "stock_name": m.stock_name,
                "category_code": m.category_code,
                "category_name": cat.name if cat else m.category_code,
                "category_color": cat.color if cat else "#8B5CF6",
                "category_icon": cat.icon if cat else None,
                "source": m.source,
                "confidence": m.confidence,
                "reason": m.reason,
                "industry": m.industry,
                "business_summary": m.business_summary,
                "concept_tags": m_dict.get("concept_tags", []),
                "custom_tags": m_dict.get("custom_tags", []),
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "updated_at": m.updated_at.isoformat() if m.updated_at else None,
            })

        return {
            "items": data,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 1,
        }

    def update_custom_tags(
        self,
        stock_code: str,
        custom_tags: Optional[List[str]] = None,
        tags_to_add: Optional[List[str]] = None,
        tags_to_remove: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        更新单只股票的个性化标签
        """
        clean_code = normalize_stock_code(stock_code)
        if not clean_code:
            return None

        # 若未指定直接替换，但指定了增删
        if custom_tags is None:
            mapping = self.repo.get_mapping_by_code(clean_code)
            current_tags = mapping.to_dict().get("custom_tags", []) if mapping else []
            tags_set = set(current_tags)
            if tags_to_add:
                tags_set.update([t.strip() for t in tags_to_add if t.strip()])
            if tags_to_remove:
                tags_set.difference_update([t.strip() for t in tags_to_remove if t.strip()])
            final_tags = list(tags_set)
        else:
            final_tags = [t.strip() for t in custom_tags if t.strip()]

        m = self.repo.update_custom_tags(clean_code, final_tags)
        if not m:
            # 若记录尚不存在，先进行分类再打标
            classified = self.classify_and_save_stock(clean_code)
            m = self.repo.update_custom_tags(clean_code, final_tags)
            if not m:
                return classified

        cat = self.repo.get_category_by_code(m.category_code)
        m_dict = m.to_dict()
        return {
            "stock_code": m.stock_code,
            "stock_name": m.stock_name,
            "category_code": m.category_code,
            "category_name": cat.name if cat else m.category_code,
            "category_color": cat.color if cat else "#8B5CF6",
            "category_icon": cat.icon if cat else None,
            "source": m.source,
            "confidence": m.confidence,
            "reason": m.reason,
            "concept_tags": m_dict.get("concept_tags", []),
            "custom_tags": m_dict.get("custom_tags", []),
        }

    def batch_update_custom_tags(
        self,
        stock_codes: List[str],
        tags_to_add: Optional[List[str]] = None,
        tags_to_remove: Optional[List[str]] = None,
        replace_tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """批量更新多只股票的个性化标签"""
        clean_codes = [normalize_stock_code(c) for c in stock_codes if c.strip()]
        count = self.repo.batch_update_custom_tags(
            stock_codes=clean_codes,
            tags_to_add=tags_to_add,
            tags_to_remove=tags_to_remove,
            replace_tags=replace_tags,
        )
        return {
            "success": True,
            "updated_count": count,
            "message": f"成功更新 {count} 只股票的个性化标签",
        }

    def batch_update_category(
        self,
        stock_codes: List[str],
        category_code: str,
        reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """批量修改多只股票的主分类"""
        clean_codes = [normalize_stock_code(c) for c in stock_codes if c.strip()]
        count = self.repo.batch_update_category(
            stock_codes=clean_codes,
            category_code=category_code,
            reason=reason,
        )
        return {
            "success": True,
            "updated_count": count,
            "message": f"成功将 {count} 只股票归类至【{category_code}】",
        }

    def get_category_market_insights(
        self,
        quotes: Optional[Dict[str, Any]] = None,
        quotes_map: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        获取各分类的行情聚合与雷达概览指标
        """
        categories = self.repo.list_categories(active_only=True)
        mappings = self.repo.get_all_mappings()
        quotes_dict = quotes_map or quotes or {}

        # 整理各分类下的股票
        cat_stocks: Dict[str, List[StockCategoryMapping]] = {c.code: [] for c in categories}
        for m in mappings:
            if m.category_code in cat_stocks:
                cat_stocks[m.category_code].append(m)

        insights = []
        for c in categories:
            stocks = cat_stocks.get(c.code, [])
            total_count = len(stocks)
            up_count = 0
            down_count = 0
            change_sum = 0.0
            quote_count = 0
            strong_stocks = []

            for s in stocks:
                q = quotes_dict.get(s.stock_code)
                if q:
                    change_pct = q.get("change_percent") or q.get("change_pct") or 0.0
                    change_sum += float(change_pct)
                    quote_count += 1
                    if change_pct > 0:
                        up_count += 1
                    elif change_pct < 0:
                        down_count += 1

                    if change_pct >= 2.0:
                        strong_stocks.append({
                            "code": s.stock_code,
                            "name": s.stock_name or s.stock_code,
                            "change_pct": round(float(change_pct), 2),
                        })

            avg_change = round(change_sum / quote_count, 2) if quote_count > 0 else 0.0
            strong_stocks.sort(key=lambda x: x["change_pct"], reverse=True)

            insights.append({
                "category_code": c.code,
                "category_name": c.name,
                "category_color": c.color,
                "category_icon": c.icon,
                "stock_count": total_count,
                "avg_change_pct": avg_change,
                "up_count": up_count,
                "down_count": down_count,
                "strong_stocks": strong_stocks[:3],
            })

        return insights

    # ------------------------------------------------------------------
    # 4. 数据导入与导出 (JSON / CSV)
    # ------------------------------------------------------------------
    def export_data(self, export_format: str = "json") -> Dict[str, Any]:
        """
        导出分类体系与股票映射数据

        Args:
            export_format: "json" | "csv"
        """
        categories = [c.to_dict() for c in self.repo.list_categories(active_only=False)]
        mappings = [m.to_dict() for m in self.repo.get_all_mappings()]

        if export_format.lower() == "csv":
            # 导出 CSV 字符串
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(["stock_code", "stock_name", "category_code", "category_name", "source", "confidence", "reason", "industry"])
            cat_name_map = {c["code"]: c["name"] for c in categories}
            for m in mappings:
                writer.writerow([
                    m.get("stock_code", ""),
                    m.get("stock_name", ""),
                    m.get("category_code", ""),
                    cat_name_map.get(m.get("category_code", ""), m.get("category_code", "")),
                    m.get("source", "auto"),
                    m.get("confidence", 1.0),
                    m.get("reason", ""),
                    m.get("industry", ""),
                ])
            return {
                "format": "csv",
                "content": output.getvalue(),
                "filename": f"stock_categories_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            }

        return {
            "format": "json",
            "version": "1.0",
            "exported_at": datetime.now().isoformat(),
            "categories": categories,
            "mappings": mappings,
            "filename": f"stock_categories_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
        }

    def import_data(
        self,
        raw_data: str,
        import_format: str = "json",
        overwrite_manual: bool = False,
    ) -> Dict[str, Any]:
        """
        导入分类规则及股票映射数据

        Args:
            raw_data: JSON 字符串或 CSV 字符串
            import_format: "json" | "csv"
            overwrite_manual: 是否覆盖手动分类标记
        """
        imported_categories_count = 0
        imported_mappings_count = 0

        if import_format.lower() == "json":
            try:
                payload = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
            except Exception as e:
                raise ValueError(f"JSON 解析失败: {e}")

            # 导入自定义类别（若有）
            cat_items = payload.get("categories", [])
            for c in cat_items:
                code = c.get("code")
                if not code:
                    continue
                existing = self.repo.get_category_by_code(code)
                if not existing:
                    self.repo.create_category(
                        code=code,
                        name=c.get("name", code),
                        color=c.get("color", "#8B5CF6"),
                        icon=c.get("icon"),
                        description=c.get("description"),
                        keywords=c.get("keywords", []),
                        priority=c.get("priority", 10),
                        sort_order=c.get("sort_order", 0),
                        is_system=c.get("is_system", False),
                        is_active=c.get("is_active", True),
                    )
                    imported_categories_count += 1
                else:
                    self.repo.update_category(
                        code=code,
                        name=c.get("name"),
                        color=c.get("color"),
                        icon=c.get("icon"),
                        description=c.get("description"),
                        keywords=c.get("keywords"),
                        priority=c.get("priority"),
                        sort_order=c.get("sort_order"),
                        is_active=c.get("is_active"),
                    )

            # 导入股票映射
            map_items = payload.get("mappings", [])
            for m in map_items:
                code = m.get("stock_code")
                cat_code = m.get("category_code")
                if not code or not cat_code:
                    continue
                saved = self.repo.save_mapping(
                    stock_code=normalize_stock_code(code),
                    category_code=cat_code,
                    stock_name=m.get("stock_name"),
                    source=m.get("source", "manual"),
                    confidence=float(m.get("confidence", 1.0)),
                    reason=m.get("reason", "导入配置"),
                    industry=m.get("industry"),
                    business_summary=m.get("business_summary"),
                    overwrite_manual=overwrite_manual,
                )
                if saved:
                    imported_mappings_count += 1

        elif import_format.lower() == "csv":
            try:
                reader = csv.DictReader(io.StringIO(raw_data))
                for row in reader:
                    code = row.get("stock_code") or row.get("代码")
                    cat_code = row.get("category_code") or row.get("类别代码")
                    if not code or not cat_code:
                        continue
                    saved = self.repo.save_mapping(
                        stock_code=normalize_stock_code(code),
                        category_code=cat_code.strip(),
                        stock_name=row.get("stock_name") or row.get("名称"),
                        source=row.get("source") or "manual",
                        confidence=float(row.get("confidence") or 1.0),
                        reason=row.get("reason") or "CSV 导入",
                        industry=row.get("industry") or row.get("行业"),
                        overwrite_manual=overwrite_manual,
                    )
                    if saved:
                        imported_mappings_count += 1
            except Exception as e:
                raise ValueError(f"CSV 解析失败: {e}")

        return {
            "success": True,
            "imported_categories": imported_categories_count,
            "imported_mappings": imported_mappings_count,
            "message": f"成功导入 {imported_categories_count} 个分类规则，{imported_mappings_count} 条个股分类映射",
        }

    # ------------------------------------------------------------------
    # 5. 定期与一键全量分类同步
    # ------------------------------------------------------------------
    def auto_sync_all_stocks(self, overwrite_manual: bool = False) -> Dict[str, Any]:
        """
        自动同步全量自选股与历史股票分类信息

        从 STOCK_LIST、持仓表和已有的分类库中聚合股票，批量执行多维判定
        """
        codes_to_sync = set()

        # 1. 从系统配置读取自选股
        try:
            from src.config import get_config
            from src.services.stock_list_parser import split_stock_list
            cfg = get_config()
            watchlist_str = getattr(cfg, "stock_list", "")
            if watchlist_str:
                for c in split_stock_list(watchlist_str):
                    codes_to_sync.add(normalize_stock_code(c))
        except Exception as e:
            logger.warning(f"读取自选股列表失败: {e}")

        # 2. 从已有映射读取股票
        try:
            existing_mappings = self.repo.get_all_mappings()
            for m in existing_mappings:
                if overwrite_manual or m.source != "manual":
                    codes_to_sync.add(m.stock_code)
        except Exception as e:
            logger.warning(f"读取已有映射股票失败: {e}")

        total_synced = 0
        success_list = []
        for code in codes_to_sync:
            try:
                res = self.classify_and_save_stock(code, overwrite_manual=overwrite_manual)
                success_list.append(res)
                total_synced += 1
            except Exception as e:
                logger.error(f"同步股票 {code} 分类失败: {e}")

        return {
            "total_synced": total_synced,
            "synced_codes": list(codes_to_sync),
            "message": f"分类信息自动同步完成，共更新 {total_synced} 只股票分类",
            "synced_at": datetime.now().isoformat(),
        }
