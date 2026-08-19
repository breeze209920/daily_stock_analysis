import re
from pathlib import Path

file_path = Path("/Users/apple/代码仓库/daily_stock_analysis_clean/src/services/market_scan_service.py")
content = file_path.read_text()

# Extract inner scoring logic to _score_single_df
scoring_logic = """
def _score_single_df(code: str, name: str, df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    try:
        from src.services.quant.quant_data_engine import QuantDataEngine
        
        if df is None or len(df) < SCAN_MIN_KLINE_DAYS:
            return None

        latest_close = float(df["close"].iloc[-1])
        if latest_close < MIN_PRICE or latest_close > MAX_PRICE:
            return None

        engine = QuantDataEngine(config_payload={})
        passed, score, features, _ = engine.evaluate_stock(code, name, df)
        if not passed or score < MIN_QUANT_SCORE:
            return None

        close_s = df["close"]
        volume_s = df["volume"]
        latest = df.iloc[-1]

        momentum5 = float(close_s.pct_change(5).iloc[-1] * 100) if len(df) >= 6 else 0.0
        momentum20 = float(close_s.pct_change(20).iloc[-1] * 100) if len(df) >= 21 else 0.0
        momentum60 = float(close_s.pct_change(60).iloc[-1] * 100) if len(df) >= 61 else 0.0

        turnover_avg5 = 0.0
        turnover_latest = 0.0
        if "turnover_rate" in df.columns:
            tr = pd.to_numeric(df["turnover_rate"], errors="coerce")
            turnover_latest = float(tr.iloc[-1]) if not pd.isna(tr.iloc[-1]) else 0.0
            turnover_avg5 = float(tr.tail(5).mean()) if len(tr) >= 5 else turnover_latest

        prev5_vol = volume_s.iloc[-6:-1].mean() if len(df) >= 6 else volume_s.mean()
        vol_ratio = float(volume_s.iloc[-1]) / (float(prev5_vol) + 1e-8)

        volatility30 = _calc_volatility(close_s, days=30)
        golden_crosses = _count_golden_crosses(df)

        ma5 = float(close_s.rolling(5).mean().iloc[-1]) if len(df) >= 5 else latest_close
        ma10 = float(close_s.rolling(10).mean().iloc[-1]) if len(df) >= 10 else latest_close
        ma20 = float(close_s.rolling(20).mean().iloc[-1]) if len(df) >= 20 else latest_close
        ma60 = float(close_s.rolling(60).mean().iloc[-1]) if len(df) >= 60 else latest_close

        delta = close_s.diff()
        gain = delta.clip(lower=0).rolling(14).mean()
        loss = (-delta.clip(upper=0)).rolling(14).mean()
        rsi14 = float(100 - 100 / (1 + gain.iloc[-1] / (loss.iloc[-1] + 1e-8)))

        tail20 = close_s.tail(20)
        peak20 = float(tail20.max())
        trough20 = float(tail20.min())
        max_drawdown_20 = (peak20 - trough20) / (peak20 + 1e-8) * 100

        consecutive_up = 0
        for i in range(len(df) - 1, max(len(df) - 8, 0), -1):
            if df["close"].iloc[i] > df["close"].iloc[i - 1]:
                consecutive_up += 1
            else:
                break

        consecutive_above_ma5 = 0
        ma5_series = close_s.rolling(5).mean()
        for i in range(len(df) - 1, max(len(df) - 8, 0), -1):
            if close_s.iloc[i] > ma5_series.iloc[i]:
                consecutive_above_ma5 += 1
            else:
                break

        daily_chg = close_s.pct_change().tail(20)
        limit_up_count = int((daily_chg >= 0.095).sum())

        reason_parts = [f for f in features if not f.startswith("quant_anchor:")][:3]
        reason_text = "、".join(reason_parts) if reason_parts else "量化综合评分优异"

        return {
            "code": code,
            "name": name,
            "price": round(latest_close, 2),
            "score": round(score, 1),
            "vol_ratio": round(vol_ratio, 2),
            "turnover_avg5": round(turnover_avg5, 2),
            "turnover_latest": round(turnover_latest, 2),
            "momentum5": round(momentum5, 2),
            "momentum20": round(momentum20, 2),
            "momentum60": round(momentum60, 2),
            "rsi14": round(rsi14, 1),
            "golden_crosses": golden_crosses,
            "volatility30": round(volatility30, 2),
            "ma5": round(ma5, 3),
            "ma10": round(ma10, 3),
            "ma20": round(ma20, 3),
            "ma60": round(ma60, 3),
            "max_drawdown_20": round(max_drawdown_20, 2),
            "consecutive_up": consecutive_up,
            "consecutive_above_ma5": consecutive_above_ma5,
            "limit_up_count": limit_up_count,
            "reason": reason_text,
            "features": reason_parts,
        }
    except Exception as e:
        logger.debug(f"[MarketScan] {code} _score_single_df 失败: {e}")
        return None

def _fetch_and_score_single(code: str, name: str) -> Optional[Dict[str, Any]]:
    try:
        from data_provider.base import DataFetcherManager
        dm = DataFetcherManager()
        df, _ = dm.get_daily_data(code, days=130)
        return _score_single_df(code, name, df)
    except Exception as e:
        logger.debug(f"[MarketScan] {code} _fetch_and_score_single 失败: {e}")
        return None
"""

duckdb_logic = """
def _do_scan_duckdb() -> Optional[Dict[str, Any]]:
    import duckdb
    import os
    from datetime import timedelta
    db_path = Path("data/warehouse.duckdb")
    if not db_path.exists():
        return None
        
    t0 = time.time()
    logger.info("[MarketScan] ▶ 检测到本地 warehouse.duckdb，启动全市场向量化预筛...")
    
    try:
        con = duckdb.connect(str(db_path))
        latest_row = con.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        if not latest_row or not latest_row[0]:
            return None
        latest_date = latest_row[0]
        start_date = latest_date - timedelta(days=90)
        
        query = f\"\"\"
        WITH ranked AS (
            SELECT *,
                   ROW_NUMBER() OVER (PARTITION BY code ORDER BY trade_date DESC) as rn,
                   MIN(close) OVER (PARTITION BY code ORDER BY trade_date DESC ROWS BETWEEN CURRENT ROW AND 19 FOLLOWING) as trough20,
                   MAX(close) OVER (PARTITION BY code ORDER BY trade_date DESC ROWS BETWEEN CURRENT ROW AND 19 FOLLOWING) as peak20
            FROM daily_bars
            WHERE trade_date >= '{start_date}'
        ),
        latest AS (
            SELECT * FROM ranked WHERE rn = 1
        ),
        prev_5 AS (
            SELECT code, close as close_prev5 FROM ranked WHERE rn = 6
        ),
        stats AS (
            SELECT l.code, l.close, l.ma5, l.ma10, l.ma20, l.volume_ratio,
                   (l.close - p.close_prev5) / p.close_prev5 * 100 AS momentum5,
                   (l.peak20 - l.trough20) / l.peak20 * 100 AS max_drawdown_20
            FROM latest l
            LEFT JOIN prev_5 p ON l.code = p.code
            WHERE p.close_prev5 IS NOT NULL
        )
        SELECT code FROM stats
        WHERE 
           (momentum5 >= 10 AND volume_ratio >= 1.5)
           OR
           (ma5 > ma10 AND ma10 > ma20 AND max_drawdown_20 <= 15)
        \"\"\"
        
        df_filtered = con.execute(query).df()
        candidate_codes = df_filtered["code"].tolist()
        
        if not candidate_codes:
            return None
            
        logger.info(f"[MarketScan] DuckDB 预筛完成，耗时 {time.time()-t0:.2f}s，锁定 {len(candidate_codes)} 只候选股票")
        
        # Load full 130-day history for the filtered candidates directly from duckdb
        codes_str = ",".join(f"'{c}'" for c in candidate_codes)
        hist_start = latest_date - timedelta(days=190) # ~ 130 trading days
        df_hist = con.execute(f"SELECT * FROM daily_bars WHERE code IN ({codes_str}) AND trade_date >= '{hist_start}'").df()
        
        # Convert date to standard index or column for QuantDataEngine
        df_hist = df_hist.rename(columns={"trade_date": "date"})
        df_hist = df_hist.sort_values(["code", "date"]).reset_index(drop=True)
        
        con.close()
        
        # Map code to names
        stocks = _load_a_share_codes()
        code2name = {s["code"]: s["name"] for s in stocks}
        
        passed = []
        done = 0
        total = len(candidate_codes)
        
        t1 = time.time()
        with ThreadPoolExecutor(max_workers=SCAN_MAX_WORKERS) as executor:
            futures = {}
            for code, group in df_hist.groupby("code"):
                name = code2name.get(code, "Unknown")
                fut = executor.submit(_score_single_df, code, name, group.copy())
                futures[fut] = code
                
            for fut in as_completed(futures):
                done += 1
                res = fut.result()
                if res:
                    passed.append(res)
                    
        elapsed_total = time.time() - t0
        logger.info(
            f"[MarketScan] ▶ 向量化精算完成: {len(passed)}/{total} 通过精品门槛，"
            f"总耗时 {elapsed_total:.1f}s"
        )
        
        yaogu = _yaogu_filter(passed)
        steady = _steady_filter(passed)

        logger.info(f"[MarketScan] 精品妖股: {len(yaogu)} 只，精品稳涨: {len(steady)} 只")

        return {
            "date": date.today().isoformat(),
            "scanned_at": datetime.now().isoformat(timespec="seconds"),
            "total_scanned": len(stocks),
            "total_passed": len(passed),
            "elapsed_seconds": round(elapsed_total, 1),
            "yaogu": yaogu,
            "steady": steady,
            "quality_level": "premium",
            "mode": "vectorized",
        }
    except Exception as e:
        logger.warning(f"[MarketScan] DuckDB 扫描失败，降级回常规模式: {e}")
        return None
"""

new_content = re.sub(r'def _fetch_and_score_single.*?return None\s*\n\s*\n', scoring_logic + "\n", content, flags=re.DOTALL)
new_content = new_content.replace('def run_market_scan(force: bool = False) -> Dict[str, Any]:', duckdb_logic + "\ndef run_market_scan(force: bool = False) -> Dict[str, Any]:")

do_scan_replacement = """def _do_scan() -> Dict[str, Any]:
    # 优先尝试基于 DuckDB 的向量化全市场扫描
    vec_result = _do_scan_duckdb()
    if vec_result:
        _save_picks(vec_result)
        return vec_result

    t0 = time.time()"""

new_content = new_content.replace('def _do_scan() -> Dict[str, Any]:\n    """执行实际精品扫描流程。"""\n    t0 = time.time()', do_scan_replacement)

file_path.write_text(new_content)
