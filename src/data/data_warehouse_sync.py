# -*- coding: utf-8 -*-
"""
企业级数据底座重构：DuckDB 本地数据仓库同步引擎
此模块负责将零散的数据源、SQLite 数据汇聚到高性能列式数据库 DuckDB 中，
用于全市场极速扫描、因子计算和并行回测。
"""

import logging
import os
from pathlib import Path

from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

try:
    import duckdb
except ImportError:
    duckdb = None

class DataWarehouseSyncEngine:
    def __init__(self, db_path: str = "./data/warehouse.duckdb"):
        self.db_path = db_path
        
    def _connect(self, *, read_only: bool = False):
        if duckdb is None:
            raise ImportError("duckdb is not installed. Please `pip install duckdb`")
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        if read_only:
            # 只读侧统一走共享入口：锁争用时重试，放弃时打可 grep 的降级告警。
            return open_duckdb_readonly(self.db_path)
        return duckdb.connect(self.db_path, read_only=read_only)

    def _init_schema(self, conn):
        """初始化高性能列式存储表"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_bars (
                code VARCHAR,
                trade_date DATE,
                open DOUBLE,
                high DOUBLE,
                low DOUBLE,
                close DOUBLE,
                volume DOUBLE,
                amount DOUBLE,
                pct_chg DOUBLE,
                ma5 DOUBLE,
                ma10 DOUBLE,
                ma20 DOUBLE,
                volume_ratio DOUBLE,
                PRIMARY KEY (code, trade_date)
            )
        """)
        
    def sync_from_sqlite(self, sqlite_path: str = "./data/stock_analysis.db"):
        """将原有 SQLite 行存数据无缝迁移到 DuckDB 列存"""
        if not os.path.exists(sqlite_path):
            logger.warning(f"SQLite DB path {sqlite_path} does not exist, skipping sync.")
            return False

        conn = None
        try:
            conn = self._connect()
            self._init_schema(conn)
            # DuckDB 原生支持直接挂载 SQLite 数据库
            conn.execute("INSTALL sqlite;")
            conn.execute("LOAD sqlite;")
            # ATTACH 不接受绑定参数：路径必须限定在项目 data/ 内并转义单引号（C-09）。
            resolved = Path(sqlite_path).resolve()
            allowed_root = (Path(__file__).resolve().parent.parent.parent / "data").resolve()
            if resolved != allowed_root and allowed_root not in resolved.parents:
                raise ValueError("SQLite 同步路径必须位于项目 data/ 目录内")
            safe_sqlite = str(resolved).replace("'", "''")
            conn.execute(f"ATTACH '{safe_sqlite}' AS sqlite_db (TYPE SQLITE);")
            
            logger.info("开始从 SQLite 向 DuckDB 数据仓库同步日线行情...")
            # 增量插入 (简化演示，实际应使用 INSERT OR IGNORE 逻辑或增量时间戳)
            conn.execute("""
                INSERT INTO daily_bars
                SELECT code, date::DATE, open, high, low, close, volume, amount, pct_chg, ma5, ma10, ma20, volume_ratio
                FROM sqlite_db.stock_daily
                ON CONFLICT (code, trade_date) DO UPDATE SET 
                    open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close, 
                    volume=excluded.volume, amount=excluded.amount, pct_chg=excluded.pct_chg, 
                    ma5=excluded.ma5, ma10=excluded.ma10, ma20=excluded.ma20, volume_ratio=excluded.volume_ratio;
            """)
            
            conn.execute("DETACH sqlite_db;")
            logger.info("数据仓库同步完成！")
            return True
        except Exception as e:
            logger.error(f"DuckDB 同步失败: {e}", exc_info=True)
            return False
        finally:
            if conn is not None:
                conn.close()

    def query_high_momentum_stocks(self, min_vol_ratio=1.5):
        """利用 DuckDB 极速计算全市场高动量标的 (复杂策略过滤)"""
        # 企业级精细筛选因子：
        # 1. 最近一个交易日
        # 2. 量比大于 min_vol_ratio (放量)
        # 3. 价格站上 MA5, MA10, MA20 (多头排列)
        # 4. 涨幅在 2% ~ 8% 之间（剔除一字板和弱势股）
        # 5. 成交额大于 1 亿 (剔除流动性差的股票)
        # 6. 沪深京三市 A 股（含北交所 43x/83x/87x/88x/92x），与全市场精品扫描
        #    （src/services/market_scan_service.py 的 _load_a_share_codes）、换手率回测
        #    （scripts/backtest_turnover_volume_rules.py 的 A_SHARE_RE）保持同一市场口径；
        #    正向白名单同时挡掉 900xxx 沪 B 股与非 A 股代码（原为「排除北交所」写法，
        #    对任何非北交所代码一律放行，反而更松）。
        query = f"""
            WITH latest_date AS (
                SELECT MAX(trade_date) as max_date FROM daily_bars
            )
            SELECT code, close, pct_chg, volume_ratio, amount, ma5, ma20
            FROM daily_bars, latest_date
            WHERE trade_date = latest_date.max_date
              AND regexp_matches(code, '^(60|00|30|68|43|83|87|88|92)[0-9]+$')
              AND volume_ratio >= {min_vol_ratio}
              AND close > ma5 AND ma5 > ma10 AND ma10 > ma20
              AND pct_chg > 2 AND pct_chg < 8
              AND amount > 100000000
            ORDER BY volume_ratio DESC, pct_chg DESC
            LIMIT 50
        """
        conn = None
        try:
            conn = self._connect(read_only=True)
            return conn.execute(query).df()
        except Exception as e:
            logger.error(f"DuckDB Query Failed: {e}")
            return None
        finally:
            if conn is not None:
                conn.close()

dw_engine = DataWarehouseSyncEngine()
