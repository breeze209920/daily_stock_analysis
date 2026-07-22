import os
import logging
from typing import Optional
import polars as pl
import clickhouse_connect
from clickhouse_connect.driver.client import Client

logger = logging.getLogger(__name__)

class ClickHouseManager:
    """
    ClickHouse 数据库连接管理器
    负责创建并维护与 ClickHouse Server 的连接，并初始化系统所需的表结构。
    """
    
    _instance = None
    _client: Optional[Client] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ClickHouseManager, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        if self._client is None:
            self._init_connection()
            self._init_tables()

    def _init_connection(self):
        host = os.getenv("CLICKHOUSE_HOST", "clickhouse-server")
        port = int(os.getenv("CLICKHOUSE_PORT", "8123"))
        user = os.getenv("CLICKHOUSE_USER", "default")
        password = os.getenv("CLICKHOUSE_PASSWORD", "")
        db = os.getenv("CLICKHOUSE_DB", "quant_db")

        logger.info(f"Connecting to ClickHouse at {host}:{port}/{db}")
        
        try:
            # First connect without DB to ensure DB exists
            temp_client = clickhouse_connect.get_client(host=host, port=port, username=user, password=password)
            temp_client.command(f"CREATE DATABASE IF NOT EXISTS {db}")
            temp_client.close()
            
            # Connect to specific DB
            self._client = clickhouse_connect.get_client(
                host=host, port=port, username=user, password=password, database=db
            )
            logger.info("ClickHouse connection established.")
        except Exception as e:
            logger.error(f"Failed to connect to ClickHouse: {e}")
            raise e

    def _init_tables(self):
        """
        初始化所需的 MergeTree 表结构。
        对于高频量化数据，MergeTree 是最高效的存储引擎。
        """
        if not self._client:
            return

        create_stock_daily_sql = """
        CREATE TABLE IF NOT EXISTS stock_daily (
            code String,
            date Date,
            open Float32,
            high Float32,
            low Float32,
            close Float32,
            volume Float64,
            amount Float64,
            pct_chg Float32,
            ma5 Float32,
            ma10 Float32,
            ma20 Float32,
            volume_ratio Float32,
            data_source String,
            updated_at DateTime DEFAULT now()
        ) ENGINE = ReplacingMergeTree(updated_at)
        ORDER BY (code, date)
        """
        
        self._client.command(create_stock_daily_sql)
        logger.info("ClickHouse tables initialized successfully.")

    @property
    def client(self) -> Client:
        if self._client is None:
            self._init_connection()
        return self._client
        
    def insert_df(self, table_name: str, df: pl.DataFrame):
        """
        将 Polars DataFrame 直接插入到 ClickHouse 中
        clickhouse-connect 支持原生 Pandas/Arrow，这里我们使用 Arrow 格式零拷贝写入
        """
        if df.is_empty():
            return
            
        # clickhouse-connect supports arrow out of the box
        arrow_table = df.to_arrow()
        self.client.insert_arrow(table_name, arrow_table)
        logger.info(f"Inserted {df.height} rows into {table_name}")

    def query_df(self, query: str) -> pl.DataFrame:
        """
        执行查询并返回 Polars DataFrame
        """
        result = self.client.query_arrow(query)
        return pl.from_arrow(result)

# 单例实例
clickhouse_manager = ClickHouseManager()
