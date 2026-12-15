import logging
import os
import threading
from typing import Any, Optional

logger = logging.getLogger(__name__)

# 懒加载标志 —— polars/clickhouse_connect 均为可选依赖
# 若未安装，ClickHouseManager 会在首次调用时报错，但不阻断模块级导入
def _import_polars():
    """按需导入 polars，未安装时返回 None。"""
    try:
        import polars as _pl
        return _pl
    except ImportError:
        return None

def _import_clickhouse_connect():
    """按需导入 clickhouse_connect，未安装时抛出清晰错误。"""
    try:
        import clickhouse_connect as _cc
        return _cc
    except ImportError as exc:
        raise ImportError(
            "clickhouse-connect 未安装，ClickHouse 功能不可用。"
            "请执行 pip install clickhouse-connect 后重试。"
        ) from exc


class ClickHouseUnavailable(RuntimeError):
    """ClickHouse 未启用或不可用（调用方应按降级路径处理）。"""


def is_clickhouse_enabled() -> bool:
    """本部署是否启用 ClickHouse。

    仅当 CLICKHOUSE_ENABLED 被显式设为假值（0/false/no/off）时返回 False；
    未配置时保持启用，以兼容 docker-compose 中依赖默认主机名 clickhouse-server 的部署。
    """
    return os.getenv("CLICKHOUSE_ENABLED", "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }



class ClickHouseManager:
    """
    ClickHouse 数据库连接管理器
    负责创建并维护与 ClickHouse Server 的连接，并初始化系统所需的表结构。
    """

    _instance = None
    _lock = threading.Lock()
    _client: Optional[Any] = None  # type: ignore[assignment]  # 避免 TYPE_CHECKING 导致运行时 NameError

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super(ClickHouseManager, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        if not is_clickhouse_enabled():
            # 显式关闭时不做任何连接尝试，query_df / insert_df 会静默降级
            if not getattr(self, "_disabled_notice_logged", False):
                logger.info("ClickHouse 已禁用 (CLICKHOUSE_ENABLED=false)，跳过连接与建表")
                self._disabled_notice_logged = True
            return
        if self._client is None:
            with self._lock:
                if self._client is None:
                    self._init_connection()
                    self._init_tables()

    def _init_connection(self):
        if not is_clickhouse_enabled():
            raise ClickHouseUnavailable("ClickHouse 已通过 CLICKHOUSE_ENABLED 关闭")

        host = os.getenv("CLICKHOUSE_HOST", "clickhouse-server")
        port = int(os.getenv("CLICKHOUSE_PORT", "8123"))
        user = os.getenv("CLICKHOUSE_USER", "default")
        password = os.getenv("CLICKHOUSE_PASSWORD", "")
        db = os.getenv("CLICKHOUSE_DB", "quant_db")
        # ClickHouse 不可达时，urllib3 默认无连接超时，在 Windows 上会停在
        # SynSent 永久阻塞（曾导致全量测试挂死）。显式设置超时并保证异常能
        # 被上层 try/except 捕获，走 SQLite 降级路径。默认值与客户端一致，
        # 部署可通过环境变量收紧。
        client_timeouts = {
            "connect_timeout": int(os.getenv("CLICKHOUSE_CONNECT_TIMEOUT", "10")),
            "send_receive_timeout": int(os.getenv("CLICKHOUSE_SEND_RECEIVE_TIMEOUT", "300")),
        }

        logger.info(f"Connecting to ClickHouse at {host}:{port}/{db}")

        try:
            cc = _import_clickhouse_connect()
            # First connect without DB to ensure DB exists
            temp_client = cc.get_client(
                host=host, port=port, username=user, password=password, **client_timeouts
            )
            temp_client.command(f"CREATE DATABASE IF NOT EXISTS {db}")
            temp_client.close()

            # Connect to specific DB
            self._client = cc.get_client(
                host=host, port=port, username=user, password=password, database=db,
                **client_timeouts,
            )
            logger.info("ClickHouse connection established.")
        except Exception as e:
            logger.error(f"Failed to connect to ClickHouse: {e}")
            raise e

    def _init_tables(self):
        """
        初始化所需的 MergeTree 表结构。
        对于高频量化数据，MergeTree 是最高效的存储引擎。

        注意 ``stock_daily`` 使用 ``ReplacingMergeTree(updated_at)`` +
        ``ORDER BY (code, date)``，它**只在后台 merge 时去重**：同一 ``(code, date)``
        在未 merge 前可能同时存在新旧多版本行。因此凡是**读取列值或依赖行序**的查询
        都必须带 ``FINAL``（或改用 ``argMax(col, updated_at)``），否则可能读到被判定为
        旧版本的那一行；仅做存在性判断的 ``count()`` 不受影响。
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
    def client(self) -> Any:
        if self._client is None:
            self._init_connection()
        return self._client

    def insert_df(self, table_name: str, df) -> None:
        """
        将 Polars DataFrame 直接插入到 ClickHouse 中
        优先使用 Arrow 格式零拷贝写入；容器未安装 pyarrow 时自动降级为原生值插入。
        """
        if not is_clickhouse_enabled():
            # 显式关闭 ClickHouse 时静默跳过写入，避免每次调用都触发连接失败与错误日志
            return
        if df.is_empty():
            return

        try:
            # clickhouse-connect supports arrow out of the box
            arrow_table = df.to_arrow()
            self.client.insert_arrow(table_name, arrow_table)
            logger.info(f"Inserted {df.height} rows into {table_name}")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            # pyarrow 未安装（或 Arrow 路径异常）时，降级为原生值插入，保证数据链路可用
            logger.warning(
                "Arrow 写入 %s 失败(%s: %s)，降级为原生值插入",
                table_name, type(exc).__name__, str(exc)[:120],
            )
            self.client.insert(table_name, df.rows(), column_names=df.columns)
            logger.info(f"Inserted {df.height} rows into {table_name} (native)")

    def query_df(self, query: str):
        """
        执行查询并返回 Polars DataFrame
        """
        if not is_clickhouse_enabled():
            # 显式关闭 ClickHouse 时返回空 DataFrame；调用方已有的 is_empty() 分支会走各自降级路径
            pl_disabled = _import_polars()
            if pl_disabled is None:
                raise ImportError("polars 未安装，无法执行 ClickHouse 查询。")
            return pl_disabled.DataFrame()
        pl = _import_polars()
        if pl is None:
            raise ImportError("polars 未安装，无法执行 ClickHouse 查询。")
        try:
            result = self.client.query_arrow(query)
            return pl.from_arrow(result)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            # pyarrow 未安装（或 Arrow 查询异常）时，降级为原生查询，保证数据读取可用
            logger.warning(
                "Arrow 查询失败(%s: %s)，降级为原生查询",
                type(exc).__name__, str(exc)[:120],
            )
            result = self.client.query(query)
            return pl.DataFrame(result.result_rows, schema=list(result.column_names), orient="row")

# 懒加载单例 —— 仅在 ClickHouse 配置存在时创建
_clickhouse_manager_instance: Optional["ClickHouseManager"] = None

def _get_clickhouse_manager() -> "ClickHouseManager":
    """获取 ClickHouseManager 单例（懒加载）。"""
    global _clickhouse_manager_instance
    if _clickhouse_manager_instance is None:
        _clickhouse_manager_instance = ClickHouseManager()
    return _clickhouse_manager_instance

# 向后兼容别名 —— 惰性代理，访问时才初始化
class _ClickHouseManagerProxy:
    """模块级 clickhouse_manager 的惰性代理，避免导入时立即连接。"""
    def __getattr__(self, name):
        return getattr(_get_clickhouse_manager(), name)

clickhouse_manager = _ClickHouseManagerProxy()
