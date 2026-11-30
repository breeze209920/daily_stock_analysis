# -*- coding: utf-8 -*-
"""
===================================
股票分类数据访问层 (Stock Category Repository)
===================================

职责：
1. 封装 StockCategory（分类体系）与 StockCategoryMapping（股票分类映射）的数据存取操作
2. 提供高效的批量查询、映射检索与统计聚合接口
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, desc, func, or_, select

from src.storage import DatabaseManager, StockCategory, StockCategoryMapping

logger = logging.getLogger(__name__)


class StockCategoryRepository:
    """股票分类与个股标记数据访问层"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------
    # 1. 股票分类体系 (StockCategory) CRUD
    # ------------------------------------------------------------------
    def list_categories(self, active_only: bool = True) -> List[StockCategory]:
        """获取所有分类体系列表（按 sort_order 升序，priority 降序排序）"""
        try:
            with self.db.get_session() as session:
                query = select(StockCategory)
                if active_only:
                    query = query.where(StockCategory.is_active.is_(True))
                query = query.order_by(StockCategory.sort_order.asc(), StockCategory.priority.desc(), StockCategory.id.asc())
                results = session.execute(query).scalars().all()
                return list(results)
        except Exception as e:
            logger.error(f"获取股票分类列表失败: {e}", exc_info=True)
            return []

    def get_category_by_code(self, code: str) -> Optional[StockCategory]:
        """根据唯一代码获取分类"""
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(StockCategory).where(StockCategory.code == code)
                ).scalar_one_or_none()
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"获取分类 {code} 失败: {e}", exc_info=True)
            return None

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
        is_system: bool = False,
        is_active: bool = True,
    ) -> Optional[StockCategory]:
        """创建新分类"""
        try:
            with self.db.get_session() as session:
                existing = session.execute(
                    select(StockCategory).where(StockCategory.code == code)
                ).scalar_one_or_none()
                if existing:
                    logger.warning(f"分类代码 {code} 已存在，无法重复创建")
                    return None

                kw_json = json.dumps(keywords or [], ensure_ascii=False) if keywords else "[]"
                category = StockCategory(
                    code=code,
                    name=name,
                    color=color,
                    icon=icon,
                    description=description,
                    keywords=kw_json,
                    priority=priority,
                    sort_order=sort_order,
                    is_system=is_system,
                    is_active=is_active,
                    created_at=datetime.now(),
                    updated_at=datetime.now(),
                )
                session.add(category)
                session.commit()
                session.refresh(category)
                return category
        except Exception as e:
            logger.error(f"创建分类 {code} 失败: {e}", exc_info=True)
            return None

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
    ) -> Optional[StockCategory]:
        """更新分类定义"""
        try:
            with self.db.get_session() as session:
                category = session.execute(
                    select(StockCategory).where(StockCategory.code == code)
                ).scalar_one_or_none()
                if not category:
                    return None

                if name is not None:
                    category.name = name
                if color is not None:
                    category.color = color
                if icon is not None:
                    category.icon = icon
                if description is not None:
                    category.description = description
                if keywords is not None:
                    category.keywords = json.dumps(keywords, ensure_ascii=False)
                if priority is not None:
                    category.priority = priority
                if sort_order is not None:
                    category.sort_order = sort_order
                if is_active is not None:
                    category.is_active = is_active
                category.updated_at = datetime.now()

                session.commit()
                session.refresh(category)
                return category
        except Exception as e:
            logger.error(f"更新分类 {code} 失败: {e}", exc_info=True)
            return None

    def delete_category(self, code: str) -> bool:
        """删除分类（系统内置分类默认不可删除，可停用）"""
        try:
            with self.db.get_session() as session:
                category = session.execute(
                    select(StockCategory).where(StockCategory.code == code)
                ).scalar_one_or_none()
                if not category:
                    return False
                if category.is_system:
                    # 系统分类设为停用而非硬删除
                    category.is_active = False
                    session.commit()
                    return True
                session.delete(category)
                session.commit()
                return True
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"删除分类 {code} 失败: {e}", exc_info=True)
            return False

    # ------------------------------------------------------------------
    # 2. 个股分类映射 (StockCategoryMapping) CRUD
    # ------------------------------------------------------------------
    def get_mapping_by_code(self, stock_code: str) -> Optional[StockCategoryMapping]:
        """获取单个股票的分类映射记录"""
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(StockCategoryMapping).where(StockCategoryMapping.stock_code == stock_code)
                ).scalar_one_or_none()
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"获取股票分类映射 {stock_code} 失败: {e}", exc_info=True)
            return None

    def get_mappings_by_codes(self, stock_codes: List[str]) -> Dict[str, StockCategoryMapping]:
        """批量获取指定股票代码的分类映射字典"""
        if not stock_codes:
            return {}
        try:
            with self.db.get_session() as session:
                rows = session.execute(
                    select(StockCategoryMapping).where(StockCategoryMapping.stock_code.in_(stock_codes))
                ).scalars().all()
                return {row.stock_code: row for row in rows}
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"批量获取股票分类映射失败: {e}", exc_info=True)
            return {}

    def list_mappings(
        self,
        category_code: Optional[str] = None,
        source: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[StockCategoryMapping], int]:
        """分页获取股票分类映射记录列表与总数"""
        try:
            with self.db.get_session() as session:
                query = select(StockCategoryMapping)
                count_query = select(func.count(StockCategoryMapping.id))

                conditions = []
                if category_code:
                    conditions.append(StockCategoryMapping.category_code == category_code)
                if source:
                    conditions.append(StockCategoryMapping.source == source)
                if search:
                    s = f"%{search.strip()}%"
                    conditions.append(
                        or_(
                            StockCategoryMapping.stock_code.like(s),
                            StockCategoryMapping.stock_name.like(s),
                            StockCategoryMapping.industry.like(s),
                            StockCategoryMapping.reason.like(s),
                        )
                    )

                if conditions:
                    query = query.where(and_(*conditions))
                    count_query = count_query.where(and_(*conditions))

                total = session.execute(count_query).scalar() or 0
                results = session.execute(
                    query.order_by(desc(StockCategoryMapping.updated_at), StockCategoryMapping.stock_code.asc())
                    .limit(limit)
                    .offset(offset)
                ).scalars().all()

                return list(results), total
        except Exception as e:
            logger.error(f"查询股票分类映射列表失败: {e}", exc_info=True)
            return [], 0

    def save_mapping(
        self,
        *,
        stock_code: str,
        category_code: str,
        stock_name: Optional[str] = None,
        source: str = "auto",
        confidence: float = 1.0,
        reason: Optional[str] = None,
        industry: Optional[str] = None,
        business_summary: Optional[str] = None,
        concept_tags: Optional[List[str]] = None,
        custom_tags: Optional[List[str]] = None,
        overwrite_manual: bool = False,
    ) -> Optional[StockCategoryMapping]:
        """
        保存/更新单只股票的分类映射

        如果已有记录且来源为 'manual'，在 overwrite_manual=False 时不自动覆盖手动标记
        """
        try:
            with self.db.get_session() as session:
                existing = session.execute(
                    select(StockCategoryMapping).where(StockCategoryMapping.stock_code == stock_code)
                ).scalar_one_or_none()

                concept_tags_json = json.dumps(concept_tags, ensure_ascii=False) if concept_tags is not None else None
                custom_tags_json = json.dumps(custom_tags, ensure_ascii=False) if custom_tags is not None else None

                if existing:
                    # 如果原记录为手动指定且本次不是手动修改，也不强制覆盖，则跳过
                    if existing.source == "manual" and source != "manual" and not overwrite_manual:
                        # 仅更新名称、行业/主营及概念标签，不覆盖 category_code
                        if stock_name:
                            existing.stock_name = stock_name
                        if industry:
                            existing.industry = industry
                        if business_summary:
                            existing.business_summary = business_summary
                        if concept_tags_json is not None:
                            existing.concept_tags = concept_tags_json
                        session.commit()
                        session.refresh(existing)
                        return existing

                    existing.category_code = category_code
                    if stock_name:
                        existing.stock_name = stock_name
                    existing.source = source
                    existing.confidence = confidence
                    existing.reason = reason
                    if industry:
                        existing.industry = industry
                    if business_summary:
                        existing.business_summary = business_summary
                    if concept_tags_json is not None:
                        existing.concept_tags = concept_tags_json
                    if custom_tags_json is not None:
                        existing.custom_tags = custom_tags_json
                    existing.updated_at = datetime.now()
                    session.commit()
                    session.refresh(existing)
                    return existing
                else:
                    mapping = StockCategoryMapping(
                        stock_code=stock_code,
                        category_code=category_code,
                        stock_name=stock_name,
                        source=source,
                        confidence=confidence,
                        reason=reason,
                        industry=industry,
                        business_summary=business_summary,
                        concept_tags=concept_tags_json,
                        custom_tags=custom_tags_json,
                        created_at=datetime.now(),
                        updated_at=datetime.now(),
                    )
                    session.add(mapping)
                    session.commit()
                    session.refresh(mapping)
                    return mapping
        except Exception as e:
            logger.error(f"保存股票分类映射 {stock_code} -> {category_code} 失败: {e}", exc_info=True)
            return None

    def update_custom_tags(self, stock_code: str, custom_tags: List[str]) -> Optional[StockCategoryMapping]:
        """更新单只股票的自定义个性化标签"""
        try:
            with self.db.get_session() as session:
                existing = session.execute(
                    select(StockCategoryMapping).where(StockCategoryMapping.stock_code == stock_code)
                ).scalar_one_or_none()
                if not existing:
                    return None
                existing.custom_tags = json.dumps(custom_tags, ensure_ascii=False)
                existing.updated_at = datetime.now()
                session.commit()
                session.refresh(existing)
                return existing
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"更新股票自定义标签失败 {stock_code}: {e}", exc_info=True)
            return None

    def batch_update_custom_tags(
        self,
        stock_codes: List[str],
        tags_to_add: Optional[List[str]] = None,
        tags_to_remove: Optional[List[str]] = None,
        replace_tags: Optional[List[str]] = None,
    ) -> int:
        """批量为股票添加/移除或替换自定义标签"""
        if not stock_codes:
            return 0
        updated_count = 0
        try:
            with self.db.get_session() as session:
                mappings = session.execute(
                    select(StockCategoryMapping).where(StockCategoryMapping.stock_code.in_(stock_codes))
                ).scalars().all()
                for m in mappings:
                    if replace_tags is not None:
                        m.custom_tags = json.dumps(replace_tags, ensure_ascii=False)
                    else:
                        current = []
                        if m.custom_tags:
                            try:
                                current = json.loads(m.custom_tags)
                            except Exception as exc:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
                                logger.debug("custom_tags JSON 解析失败（降级为逗号切分）: %s", exc)
                                current = [x.strip() for x in str(m.custom_tags).split(",") if x.strip()]
                        cur_set = set(current)
                        if tags_to_add:
                            cur_set.update(tags_to_add)
                        if tags_to_remove:
                            cur_set.difference_update(tags_to_remove)
                        m.custom_tags = json.dumps(list(cur_set), ensure_ascii=False)
                    m.updated_at = datetime.now()
                    updated_count += 1
                session.commit()
            return updated_count
        except Exception as e:
            logger.error(f"批量更新股票自定义标签失败: {e}", exc_info=True)
            return 0

    def batch_update_category(
        self,
        stock_codes: List[str],
        category_code: str,
        reason: Optional[str] = "用户批量手动设置",
    ) -> int:
        """批量修改股票主分类"""
        if not stock_codes:
            return 0
        updated_count = 0
        try:
            with self.db.get_session() as session:
                mappings = session.execute(
                    select(StockCategoryMapping).where(StockCategoryMapping.stock_code.in_(stock_codes))
                ).scalars().all()
                for m in mappings:
                    m.category_code = category_code
                    m.source = "manual"
                    if reason:
                        m.reason = reason
                    m.updated_at = datetime.now()
                    updated_count += 1
                session.commit()
            return updated_count
        except Exception as e:
            logger.error(f"批量修改分类失败: {e}", exc_info=True)
            return 0

    def batch_save_mappings(self, mappings: List[Dict[str, Any]], overwrite_manual: bool = False) -> int:
        """批量保存股票分类映射"""
        if not mappings:
            return 0
        success_count = 0
        for m in mappings:
            res = self.save_mapping(
                stock_code=m.get("stock_code", ""),
                category_code=m.get("category_code", ""),
                stock_name=m.get("stock_name"),
                source=m.get("source", "auto"),
                confidence=float(m.get("confidence", 1.0)),
                reason=m.get("reason"),
                industry=m.get("industry"),
                business_summary=m.get("business_summary"),
                concept_tags=m.get("concept_tags"),
                custom_tags=m.get("custom_tags"),
                overwrite_manual=overwrite_manual,
            )
            if res:
                success_count += 1
        return success_count

    def count_stocks_by_category(self) -> Dict[str, int]:
        """统计各个分类下的股票数量"""
        try:
            with self.db.get_session() as session:
                rows = session.execute(
                    select(StockCategoryMapping.category_code, func.count(StockCategoryMapping.id))
                    .group_by(StockCategoryMapping.category_code)
                ).all()
                return {row[0]: row[1] for row in rows}
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"统计各分类股票数失败: {e}", exc_info=True)
            return {}

    def get_all_mappings(self) -> List[StockCategoryMapping]:
        """获取所有股票映射列表（导出用）"""
        try:
            with self.db.get_session() as session:
                return list(session.execute(select(StockCategoryMapping).order_by(StockCategoryMapping.stock_code.asc())).scalars().all())
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"获取全量股票分类映射失败: {e}", exc_info=True)
            return []
