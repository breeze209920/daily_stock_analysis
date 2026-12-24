"""
MongoDB 管理器

负责:
- 业务数据 CRUD
- 索引管理 (ensure_indexes)
- 高性能批量写入 (BulkWrite)
- 聚合查询
"""

import asyncio
import logging
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING, IndexModel, UpdateOne
from pymongo.errors import OperationFailure

from src.agent_core.base import BaseManager

from ..settings import settings

logger = logging.getLogger(__name__)  # 审计 H3 第七批：降级留痕


class MongoManager(BaseManager):
    """
    MongoDB 资源管理器
    
    特性:
    - 连接池管理 (默认 max_pool_size=100)
    - 索引自动创建
    - 高性能批量写入
    """

    def __init__(self):
        super().__init__()
        # 每个事件循环一份客户端：motor 的 Future 绑定「创建它的事件循环」，
        # 跨循环复用会抛 got Future ... attached to a different loop。
        # 2026-10-08 事故：主循环里 initialize() 的客户端被后台调度线程
        # （经 _run_async_safe -> asyncio.run 新建循环）复用，导致个股价值评级
        # 读取/写入与资讯读取全部静默失败。按循环隔离后各上下文各自可用。
        self._clients: Dict[int, AsyncIOMotorClient] = {}
        self._config = settings.mongo

    @staticmethod
    def _loop_key() -> int:
        """当前事件循环的键；无运行中的循环时退化为 0（同步上下文）。"""
        try:
            return id(asyncio.get_running_loop())
        except RuntimeError:
            return 0

    def _client_for_current_loop(self) -> AsyncIOMotorClient:
        """取得（必要时创建）绑定到「当前事件循环」的 motor 客户端。"""
        key = self._loop_key()
        client = self._clients.get(key)
        if client is None:
            client = AsyncIOMotorClient(
                self._config.url,
                maxPoolSize=self._config.max_pool_size,
                serverSelectionTimeoutMS=self._config.server_selection_timeout_ms,
            )
            self._clients[key] = client
        return client

    def _db_for_current_loop(self) -> AsyncIOMotorDatabase:
        return self._client_for_current_loop()[self._config.database]

    async def initialize(self) -> None:
        """初始化 MongoDB 连接（在当前事件循环上）"""
        if self._initialized:
            return

        self.logger.info(
            f"Connecting to MongoDB: {self._config.host}:{self._config.port} "
            f"(pool_size={self._config.max_pool_size})"
        )

        client = self._client_for_current_loop()

        try:
            # 测试连接
            await client.admin.command("ping")

            # 创建索引
            await self._ensure_indexes()

            self._initialized = True
            self.logger.info("MongoDB connected ✓")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
            self.logger.warning(f"Failed to connect to MongoDB (it may not be required for basic API): {e}")
            self._clients.pop(self._loop_key(), None)
            self._initialized = True

    async def shutdown(self) -> None:
        """关闭连接（关闭所有事件循环上的客户端）"""
        for client in list(self._clients.values()):
            try:
                client.close()
            except Exception:  # noqa: BLE001 - 关停阶段尽力而为
                pass
        self._clients.clear()

        self._initialized = False
        self.logger.info("MongoDB disconnected")

    async def health_check(self) -> bool:
        """健康检查"""
        try:
            client = self._client_for_current_loop()
            if client:
                await client.admin.command("ping")
                return True
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
            pass
        return False

    @property
    def db(self) -> AsyncIOMotorDatabase:
        """获取数据库实例（始终绑定当前运行的事件循环）"""
        self._ensure_initialized()
        return self._db

    @property
    def _db(self) -> AsyncIOMotorDatabase:
        """内部既有用法兼容：返回绑定当前事件循环的数据库句柄。"""
        return self._db_for_current_loop()

    async def _safe_create_indexes(self, collection_name: str, indexes: List[IndexModel]) -> None:
        """安全创建索引，处理索引冲突。

        - code 86 (IndexKeySpecsConflict)：同名但键/选项不同，先删除旧索引再创建；
        - code 85 (IndexOptionsConflict)：已有相同键但用了另一个名字的索引，
          按「已有同键索引即复用」跳过，避免把启动初始化升级成连接失败
          （历史库里存在 ix_code_date_session 这类自定义命名索引）。
        """
        collection = self._db[collection_name]
        try:
            await collection.create_indexes(indexes)
        except OperationFailure as e:
            if e.code == 85:  # IndexOptionsConflict: same key spec under a different name
                existing = {
                    tuple((k, v) for k, v in idx.get("key", {}).items())
                    for idx in await collection.list_indexes().to_list(length=None)
                }
                pending = [
                    idx for idx in indexes
                    if tuple((k, v) for k, v in idx.document.get("key", {}).items()) not in existing
                ]
                if pending:
                    await collection.create_indexes(pending)
                self.logger.info(
                    f"Index options conflict in {collection_name}, reused existing key specs"
                )
            elif e.code == 86:  # IndexKeySpecsConflict
                self.logger.warning(f"Index conflict in {collection_name}, recreating...")
                for idx in indexes:
                    idx_name = idx.document.get("name")
                    if not idx_name:
                        keys = idx.document.get("key")
                        if keys:
                            idx_name = "_".join(f"{k}_{v}" for k, v in keys.items())
                    if idx_name:
                        try:
                            await collection.drop_index(idx_name)
                            self.logger.info(f"Dropped conflicting index: {idx_name}")
                        except OperationFailure:
                            pass
                await collection.create_indexes(indexes)
            else:
                raise

    async def create_index(
        self,
        collection_name: str,
        keys: List[Tuple[str, int]],
        unique: bool = False,
        **kwargs
    ) -> str:
        """
        创建单个索引
        
        Args:
            collection_name: 集合名称
            keys: 索引键列表，如 [("ts_code", 1), ("trade_date", -1)]
            unique: 是否唯一索引
            **kwargs: 其他索引选项
        
        Returns:
            索引名称
        """
        self._ensure_initialized()
        collection = self._db[collection_name]

        index_model = IndexModel(keys, unique=unique, **kwargs)
        try:
            result = await collection.create_indexes([index_model])
            return result[0] if result else ""
        except OperationFailure as e:
            if e.code == 86:  # IndexKeySpecsConflict
                idx_name = "_".join(f"{k}_{v}" for k, v in keys)
                try:
                    await collection.drop_index(idx_name)
                    self.logger.info(f"Dropped conflicting index: {idx_name}")
                except OperationFailure:
                    pass
                result = await collection.create_indexes([index_model])
                return result[0] if result else ""
            else:
                raise

    async def _ensure_indexes(self) -> None:
        """
        确保索引存在
        
        在初始化时自动调用，为所有业务表创建必要的索引。
        """
        self.logger.info("Ensuring MongoDB indexes...")

        # 用户表
        await self._safe_create_indexes("users", [
            IndexModel([("username", ASCENDING)], unique=True),
            IndexModel([("email", ASCENDING)], unique=True),
        ])

        # 任务表
        await self._safe_create_indexes("tasks", [
            IndexModel([("task_id", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("status", ASCENDING)]),
            IndexModel([("created_at", DESCENDING)]),
            IndexModel([("trace_id", ASCENDING)]),
            IndexModel([("node_id", ASCENDING)]),
        ])

        # 股票基础信息表
        await self._safe_create_indexes("stock_basic", [
            IndexModel([("ts_code", ASCENDING)], unique=True),
            IndexModel([("name", ASCENDING)]),
            IndexModel([("industry", ASCENDING)]),
            IndexModel([("list_status", ASCENDING)]),
            IndexModel([("total_mv", -1)]),
            IndexModel([("pe", 1)]),
            IndexModel([("pb", 1)]),
        ])

        # 日线数据表 (高频查询)
        await self._safe_create_indexes("stock_daily", [
            IndexModel(
                [("ts_code", ASCENDING), ("trade_date", DESCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
        ])

        # 指数基础信息表
        await self._safe_create_indexes("index_basic", [
            IndexModel([("ts_code", ASCENDING)], unique=True),
            IndexModel([("name", ASCENDING)]),
            IndexModel([("market", ASCENDING)]),
            IndexModel([("index_type", ASCENDING)]),
        ])

        # 指数日线数据表 (高频查询)
        await self._safe_create_indexes("index_daily", [
            IndexModel(
                [("ts_code", ASCENDING), ("trade_date", DESCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
        ])

        # 行业资金流向表
        await self._safe_create_indexes("moneyflow_industry", [
            IndexModel(
                [("ts_code", ASCENDING), ("trade_date", DESCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
            IndexModel([("name", ASCENDING)]),
            IndexModel([("net_amount", DESCENDING)]),
        ])

        # 概念板块资金流向表
        await self._safe_create_indexes("moneyflow_concept", [
            IndexModel(
                [("ts_code", ASCENDING), ("trade_date", DESCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
            IndexModel([("name", ASCENDING)]),
            IndexModel([("net_amount", DESCENDING)]),
        ])

        # 涨跌停数据表
        await self._safe_create_indexes("limit_list", [
            IndexModel(
                [("ts_code", ASCENDING), ("trade_date", DESCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
            IndexModel([("limit", ASCENDING)]),
            IndexModel([("industry", ASCENDING)]),
            IndexModel([("limit_times", DESCENDING)]),
        ])

        # 板块/行业排名表
        await self._safe_create_indexes("sector_ranking", [
            IndexModel(
                [("trade_date", DESCENDING), ("ranking_type", ASCENDING), ("rank", ASCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
            IndexModel([("ranking_type", ASCENDING)]),
        ])

        # 每日统计表
        await self._safe_create_indexes("daily_stats", [
            IndexModel([("trade_date", DESCENDING)], unique=True),
        ])

        # 每日指标表 (PE/PB/换手率/市值等)
        await self._safe_create_indexes("daily_basic", [
            IndexModel(
                [("ts_code", ASCENDING), ("trade_date", DESCENDING)],
                unique=True,
            ),
            IndexModel([("trade_date", DESCENDING)]),
            IndexModel([("pe_ttm", ASCENDING)]),
            IndexModel([("pb", ASCENDING)]),
            IndexModel([("total_mv", DESCENDING)]),
        ])

        # 市场分析表 (情绪周期分析结果)
        await self._safe_create_indexes("market_analysis", [
            IndexModel([("trade_date", DESCENDING)], unique=True),
            IndexModel([("cycle", ASCENDING)]),
        ])

        # 新闻表
        await self._safe_create_indexes("news", [
            IndexModel([("_key", ASCENDING)], unique=True, sparse=True),
            IndexModel([("datetime", DESCENDING)]),
            IndexModel([("content_hash", ASCENDING)], unique=True, sparse=True),
            IndexModel([("collect_time", DESCENDING)]),
            IndexModel([("event_id", ASCENDING)], sparse=True),
            IndexModel([("title", "text"), ("content", "text")]),
        ])

        # 策略表
        await self._safe_create_indexes("strategies", [
            IndexModel([("strategy_id", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
        ])

        # 数据同步记录表 (每个 sync_type 只保留一条记录)
        await self._safe_create_indexes("sync_records", [
            IndexModel([("sync_type", ASCENDING)], unique=True),
        ])

        # 价值评估表：按 code 批量取最新评估（$match code in + $sort trade_date/session_order + $group）。
        # 此前仅有 _id_ 索引，全表扫描 + 内存排序导致 /stocks/value-assessments 实测 2.4~3.7s。
        await self._safe_create_indexes("stock_value_assessments", [
            IndexModel(
                [("code", ASCENDING), ("trade_date", DESCENDING), ("session_order", DESCENDING)],
                name="ix_code_date_session",
            ),
            IndexModel([("trade_date", DESCENDING)], name="ix_trade_date"),
        ])

        self.logger.info("MongoDB indexes ensured")

    # ==================== 通用 CRUD ====================

    async def insert_one(self, collection: str, document: dict) -> str:
        """插入单条文档"""
        self._ensure_initialized()
        document["created_at"] = datetime.utcnow()
        result = await self._db[collection].insert_one(document)
        return str(result.inserted_id)

    async def insert_many(self, collection: str, documents: List[dict]) -> List[str]:
        """批量插入"""
        self._ensure_initialized()
        now = datetime.utcnow()
        for doc in documents:
            doc["created_at"] = now
        result = await self._db[collection].insert_many(documents)
        return [str(id) for id in result.inserted_ids]

    async def find_many(
        self,
        collection: str,
        filter: dict,
        projection: Optional[dict] = None,
        sort: Optional[List[tuple]] = None,
        limit: int = 0,
        skip: int = 0,
    ) -> List[dict]:
        """查询多条文档"""
        self._ensure_initialized()

        cursor = self._db[collection].find(filter, projection)

        if sort:
            cursor = cursor.sort(sort)
        if skip:
            cursor = cursor.skip(skip)
        if limit:
            cursor = cursor.limit(limit)

        return await cursor.to_list(length=limit or None)

    async def update_one(
        self,
        collection: str,
        filter: dict,
        update: dict,
        upsert: bool = False,
    ) -> int:
        """更新单条文档"""
        self._ensure_initialized()

        # 检查是否包含任何 MongoDB 更新操作符
        has_operator = any(key.startswith("$") for key in update.keys())

        if not has_operator:
            # 如果没有操作符，自动包装为 $set
            update = {"$set": update}

        # 添加 updated_at 时间戳
        if "$set" in update:
            update["$set"]["updated_at"] = datetime.utcnow()
        else:
            update["$set"] = {"updated_at": datetime.utcnow()}

        result = await self._db[collection].update_one(filter, update, upsert=upsert)
        return result.modified_count

    async def update_many(
        self,
        collection: str,
        filter: dict,
        update: dict,
    ) -> int:
        """更新多条文档"""
        self._ensure_initialized()

        # 检查是否包含任何 MongoDB 更新操作符
        has_operator = any(key.startswith("$") for key in update.keys())

        if not has_operator:
            # 如果没有操作符，自动包装为 $set
            update = {"$set": update}

        # 添加 updated_at 时间戳
        if "$set" in update:
            update["$set"]["updated_at"] = datetime.utcnow()
        else:
            update["$set"] = {"updated_at": datetime.utcnow()}

        result = await self._db[collection].update_many(filter, update)
        return result.modified_count

    async def delete_one(self, collection: str, filter: dict) -> int:
        """删除单条文档"""
        self._ensure_initialized()
        result = await self._db[collection].delete_one(filter)
        return result.deleted_count

    async def delete_many(self, collection: str, filter: dict) -> int:
        """删除多条文档"""
        self._ensure_initialized()
        result = await self._db[collection].delete_many(filter)
        return result.deleted_count

    async def count(self, collection: str, filter: dict) -> int:
        """统计数量"""
        self._ensure_initialized()
        return await self._db[collection].count_documents(filter)

    async def aggregate(
        self,
        collection: str,
        pipeline: List[dict],
    ) -> List[dict]:
        """聚合查询"""
        self._ensure_initialized()
        cursor = self._db[collection].aggregate(pipeline)
        return await cursor.to_list(length=None)

    # ==================== 高性能批量写入 ====================

    async def bulk_upsert(
        self,
        collection: str,
        documents: List[dict],
        key_fields: List[str],
        batch_size: int = 1000,
    ) -> dict:
        """
        高性能批量 upsert
        
        使用 MongoDB BulkWrite 实现高效批量写入。
        
        Args:
            collection: 集合名
            documents: 文档列表
            key_fields: 用于匹配的字段名列表 (支持复合键)
            batch_size: 每批次大小 (默认 1000)
            
        Returns:
            {
                "matched": int,     # 匹配数
                "modified": int,    # 修改数
                "upserted": int,    # 新插入数
                "total": int,       # 总处理数
            }
        """
        self._ensure_initialized()

        if not documents:
            return {"matched": 0, "modified": 0, "upserted": 0, "total": 0}

        total_matched = 0
        total_modified = 0
        total_upserted = 0

        now = datetime.utcnow()

        # 分批处理
        for i in range(0, len(documents), batch_size):
            batch = documents[i:i + batch_size]

            operations = []
            for doc in batch:
                doc["updated_at"] = now
                # 构建复合键查询条件
                filter_query = {k: doc[k] for k in key_fields}
                operations.append(
                    UpdateOne(
                        filter_query,
                        {"$set": doc},
                        upsert=True,
                    )
                )

            result = await self._db[collection].bulk_write(
                operations,
                ordered=False,  # 无序执行，提高性能
            )

            total_matched += result.matched_count
            total_modified += result.modified_count
            total_upserted += result.upserted_count

        return {
            "matched": total_matched,
            "modified": total_modified,
            "upserted": total_upserted,
            "total": len(documents),
        }

    async def bulk_insert(
        self,
        collection: str,
        documents: List[dict],
        batch_size: int = 1000,
        ordered: bool = False,
    ) -> int:
        """
        高性能批量插入
        
        Args:
            collection: 集合名
            documents: 文档列表
            batch_size: 每批次大小
            ordered: 是否有序插入
            
        Returns:
            插入的文档数
        """
        self._ensure_initialized()

        if not documents:
            return 0

        now = datetime.utcnow()
        total_inserted = 0

        for i in range(0, len(documents), batch_size):
            batch = documents[i:i + batch_size]

            for doc in batch:
                doc["created_at"] = now

            try:
                result = await self._db[collection].insert_many(
                    batch,
                    ordered=ordered,
                )
                total_inserted += len(result.inserted_ids)
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
                # 如果是 unordered 模式，可能部分成功
                self.logger.warning(f"Bulk insert partial failure: {e}")

        return total_inserted

    # ==================== 数据同步辅助 ====================

    async def record_sync(
        self,
        sync_type: str,
        sync_date: str,
        count: int = 0,
    ) -> None:
        """
        记录数据同步 (更新最后同步日期)
        
        每个 sync_type 只保留一条记录，更新 sync_date 字段。
        
        Args:
            sync_type: 同步类型 (stock_basic, stock_daily, news, etc.)
            sync_date: 最后同步日期 (YYYYMMDD)
            count: 本次同步数量 (可选，用于记录)
        """
        await self.update_one(
            "sync_records",
            {"sync_type": sync_type},
            {
                "sync_type": sync_type,
                "sync_date": sync_date,
                "last_count": count,
                "updated_at": datetime.utcnow(),
            },
            upsert=True,
        )

    async def is_synced(self, sync_type: str, sync_date: str, granularity: str = "day") -> bool:
        """
        检查指定日期是否已同步
        
        Args:
            sync_type: 同步类型
            sync_date: 同步日期 (YYYYMMDD 格式)
            granularity: 粒度 - "day" 按天检查, "month" 按月检查
        
        Returns:
            如果 sync_date <= 记录的 sync_date（按指定粒度），则认为已同步
        """
        record = await self.find_one(
            "sync_records",
            {"sync_type": sync_type},
        )
        if not record:
            return False
        last_sync = record.get("sync_date", "")

        if granularity == "month":
            # 按月比较: 只比较 YYYYMM
            return sync_date[:6] <= last_sync[:6]
        else:
            # 按天比较
            return sync_date <= last_sync

    async def get_last_sync_date(self, sync_type: str) -> Optional[str]:
        """
        获取最后同步日期
        
        Args:
            sync_type: 同步类型
            
        Returns:
            最后同步日期 (YYYYMMDD 格式)，从未同步过返回 None
        """
        record = await self.find_one(
            "sync_records",
            {"sync_type": sync_type},
        )
        return record.get("sync_date") if record else None

    async def find_one(
        self,
        collection: str,
        filter: dict,
        projection: Optional[dict] = None,
        sort: Optional[list] = None,
    ) -> Optional[dict]:
        """
        查询单条文档 (支持排序)
        
        Args:
            collection: 集合名
            filter: 过滤条件
            projection: 投影
            sort: 排序规则
        """
        self._ensure_initialized()

        if sort:
            cursor = self._db[collection].find(filter, projection).sort(sort).limit(1)
            results = await cursor.to_list(length=1)
            return results[0] if results else None

        return await self._db[collection].find_one(filter, projection)


# ==================== 全局单例 ====================
mongo_manager = MongoManager()

def get_mongo_manager() -> MongoManager:
    return mongo_manager
