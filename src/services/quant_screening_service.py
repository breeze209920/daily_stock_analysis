# -*- coding: utf-8 -*-
"""
量化选股服务
实现基于技术面、基本面、情绪、风险四维度的标准化选股模型。
筛选：
1) 稳涨股票
2) 当日最佳可持仓股票
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from data_provider.base import DataFetcherManager
from src.core.kline_predictor import KLinePredictor
from src.repositories.locked_stock_repo import LockedStockRepository
from src.services.quant.quant_data_engine import QuantDataEngine

logger = logging.getLogger(__name__)

# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parent.parent.parent

# 五维综合分权重（tech 35% / fundamental 20% / sentiment 10% / risk 15% / market_env 20%）。
# 与仓内其它"综合分"不同：此处按 coverage 归一化（见 composite_score 计算），
# 缺失维度会同时退出分子与分母，不会只因"没数据"就把名次压低。
COMPOSITE_WEIGHTS: Dict[str, float] = {
    "tech": 0.35,
    "fundamental": 0.20,
    "sentiment": 0.10,
    "risk": 0.15,
    "market_env": 0.20,
}


class QuantScreeningService:
    def __init__(self):
        self.data_manager = DataFetcherManager()
        self.quant_engine = QuantDataEngine(config_payload={})  # 缺省配置走科学默认权重
        self.predictor = KLinePredictor()
        self.ls_repo = LockedStockRepository()

    def run_daily_screening(self) -> List[str]:
        """执行每日全量选股（可作为 Cron 任务调用）"""
        logger.info("Starting daily quantitative screening...")
        
        # 1. 依托 DuckDB 企业级数据仓库获取全市场高动量标的
        try:
            from src.data.data_warehouse_sync import dw_engine
            logger.info("Connecting to DuckDB Warehouse for full market scan...")
            
            # 使用 DuckDB 极速过滤出高量比的多头排列标的
            df_pool = dw_engine.query_high_momentum_stocks(min_vol_ratio=1.5)
            if df_pool is not None and not df_pool.empty:
                pool = df_pool['code'].tolist()
                logger.info(f"DuckDB Screener found {len(pool)} high-momentum candidates.")
            else:
                logger.warning("DuckDB returned empty pool. Fallback to dynamic hot stocks.")
                pool = None
        except ImportError:
            logger.warning("DuckDB not available. Fallback to dynamic hot stocks.")
            pool = None
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"Failed to fetch stock pool from DuckDB: {e}")
            pool = None
            
        if not pool:
            hot_stocks = self.data_manager.get_hot_stocks(n=20)
            if hot_stocks:
                pool = [s["code"] for s in hot_stocks]
                logger.info(f"Using {len(pool)} hot stocks as fallback pool.")
            else:
                logger.warning("Failed to fetch hot stocks. Fallback to default indices.")
                pool = ["600519", "000001", "300750", "000858"]
        
        # 2. 遍历打分
        results = []
        _threshold = float(__import__("os").getenv("QUANT_COMPOSITE_THRESHOLD", "68"))
        for code in pool:
            score_data = self._evaluate_stock_4d(code)
            if score_data and score_data['composite_score'] > _threshold:
                results.append(score_data)
        
        # 3. 按分数排序
        results.sort(key=lambda x: x['composite_score'], reverse=True)
        
        # 4. 写候选清单（不再自动锁仓：选股结果须人工确认后才进入锁定池/盯盘池）
        top = results[:20]
        candidates = []
        for res in top:
            code = res['code']
            name = res['name']
            comp_score = res['composite_score']
            value_level = 'high' if comp_score >= 80 else 'medium' if comp_score >= 70 else 'low'
            logger.info(f"Screened stock: {code} {name}, score: {comp_score}, level: {value_level}")
            candidates.append({
                "code": code, "name": name, "price": res.get("price"),
                "composite_score": round(comp_score, 1), "value_level": value_level,
                "dimensions": {k: res.get(k) for k in
                               ("tech_score", "fundamental_score", "sentiment_score", "risk_score")},
            })
        try:
            out_path = ROOT / "data" / "screening_candidates.json"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps({
                "date": datetime.now().strftime("%Y-%m-%d"),
                "count": len(candidates),
                "candidates": candidates,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.info("候选清单已写入 %s（需人工确认后锁仓）", out_path)
        except Exception as exc:  # noqa: BLE001 - 候选清单写盘失败不影响主流程
            logger.warning("候选清单写盘失败: %s", exc)
        logger.info("Daily quantitative screening completed.")
        return [res['code'] for res in top]

    def _evaluate_stock_4d(self, code: str) -> Dict[str, Any]:
        """四维度打分（真值化 v4）。

        v4 修复：技术面改为按 QuantDataEngine 的真实契约调用
        ``evaluate_stock(code, name, df) -> (是否通过, 分数, 特征, 淘汰原因)``。
        旧实现按 dict 取值（``tech_result.get('score')``）且漏传 name/df 两个必填参数，
        抛出的 TypeError 被同函数 except 吞掉，导致本方法恒返回 None，每日选股候选清单恒为空。

        权重：tech 35% / fundamental 20% / sentiment 10% / risk 15% / market_env 20%
        """
        try:
            # 日K（技术面/风险面/价格共用同一份数据，避免重复取数）
            klines, _ = self.data_manager.get_daily_data(code, days=130)
            has_bars = klines is not None and not klines.empty

            name = code
            try:
                name = self.data_manager.get_stock_name(code) or code
            except Exception:  # noqa: BLE001 - 名称缺失不影响打分
                pass

            # 技术面（真实）：契约 = (是否通过, 分数, 特征列表, 淘汰原因)
            # 引擎不通过时分数为 0，即便其它维度满分也无法达到入池阈值，硬过滤语义得以保留。
            tech_score = 50.0
            tech_features: List[str] = []
            fail_reason = ""
            tech_coverage = 0.0
            if has_bars and len(klines) >= 60:
                is_passed, engine_score, engine_features, fail_reason = self.quant_engine.evaluate_stock(
                    code, name, klines
                )
                # quant_anchor 是给下游 pipeline 解析的元信息，不作为人类可读理由
                tech_features = [
                    f for f in (engine_features or []) if not str(f).startswith("quant_anchor:")
                ]
                tech_score = float(engine_score or 0.0)
                tech_coverage = 1.0
                if not is_passed:
                    logger.debug("技术面未通过 %s: %s", code, fail_reason)
            else:
                fail_reason = "FAIL_DATA_INCOMPLETE"

            # 价格 + 短线均线修正 / 断头铡刀防守（防接飞刀）
            price = 0.0
            if has_bars:
                price = float(klines.iloc[-1]['close'])
            if has_bars and len(klines) >= 10:
                c_last = price
                ma5 = float(klines['close'].tail(5).mean())
                ma10 = float(klines['close'].tail(10).mean())
                # 短期均线破位灵敏扣分
                if c_last < ma5 and c_last < ma10:
                    tech_score = max(0.0, tech_score - 6.0)
                elif c_last > ma5 and c_last > ma10:
                    tech_score = min(100.0, tech_score + 4.0)

                # 断头铡刀 / 连续暴跌防守 (防接飞刀，v3.7新增)
                if len(klines) >= 20:
                    c_3d_ago = float(klines.iloc[-4]['close']) if len(klines) >= 4 else c_last
                    c_1d_ago = float(klines.iloc[-2]['close']) if len(klines) >= 2 else c_last
                    ma20 = float(klines['close'].tail(20).mean())
                    if (c_last / c_3d_ago < 0.86) or (c_last / c_1d_ago < 0.92 and c_last < ma20):
                        tech_score = max(0.0, tech_score - 25.0)  # 暴跌重罚
                        tech_features.insert(0, "⚠️ 破位暴跌趋势，防守规避飞刀")

            # 实时行情（基本面/情绪面数据源）
            quote = None
            try:
                quote = self.data_manager.get_realtime_quote(code, log_final_failure=False)
            except Exception:  # noqa: BLE001 - 实时行情缺失仅降级维度
                quote = None

            # 风险面（真实计算自日K）
            risk_score, risk_meta = self._compute_risk_score(klines)
            risk_coverage = 1.0 if risk_meta.get("bars", 0) >= 20 else 0.0

            # 基本面（真实估值，缺失 → 中性降级）
            if quote is not None and (quote.pe_ratio or quote.pb_ratio or quote.total_mv):
                fundamental_score = float(self._score_fundamentals(quote))
                fund_coverage = 1.0
            else:
                fundamental_score = 50.0
                fund_coverage = 0.0

            # 情绪面（真实量比/换手代理，缺失 → 中性降级）
            if quote is not None and (quote.volume_ratio is not None or quote.turnover_rate is not None):
                sentiment_score = float(self._score_sentiment(quote))
                senti_coverage = 1.0
            else:
                sentiment_score = 50.0
                senti_coverage = 0.0

            # 市场环境面（大盘情绪分→个股持有环境评分，缺失 → 中性 50）
            try:
                from src.services.stock_value_service import StockValueService
                mkt_sent = StockValueService.get_latest_market_sentiment()
                market_env_score = self._score_market_environment(mkt_sent)
                mkt_coverage = 1.0 if mkt_sent is not None else 0.5
            except Exception:  # noqa: BLE001
                market_env_score = 50.0
                mkt_coverage = 0.0

            # 权重见模块级 COMPOSITE_WEIGHTS；此处按 coverage 归一化，避免缺失维度影响排名
            # （该常量只读使用，后续计算只做取值与求和，不会写回）
            weights = COMPOSITE_WEIGHTS
            coverage = {
                "tech": tech_coverage, "fundamental": fund_coverage,
                "sentiment": senti_coverage, "risk": risk_coverage,
                "market_env": mkt_coverage,
            }
            dims = {
                "tech": tech_score, "fundamental": fundamental_score,
                "sentiment": sentiment_score, "risk": risk_score,
                "market_env": market_env_score,
            }
            total_w = sum(weights[k] * coverage[k] for k in weights)
            if total_w <= 0:
                # 全维度都没有有效数据：没有可用于排序的信息，给中性分而不是 0 分
                composite_score = 50.0
            else:
                composite_score = sum(dims[k] * weights[k] * coverage[k] for k in weights) / total_w

            if tech_features:
                reason_text = "、".join(str(f) for f in tech_features[:3])
            elif fail_reason and fail_reason != "PASS":
                reason_text = fail_reason
            else:
                reason_text = "量化综合评分优异"

            return {
                'code': code,
                'name': name,
                'tech_score': round(tech_score, 1),
                'fundamental_score': round(fundamental_score, 1),
                'sentiment_score': round(sentiment_score, 1),
                'risk_score': round(risk_score, 1),
                'market_env_score': round(market_env_score, 1),
                'composite_score': round(composite_score, 1),
                'coverage': coverage,
                'price': price,
                'reason': reason_text,
            }
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug(f"Evaluation failed for {code}: {e}")
            return None

    @staticmethod
    def _compute_risk_score(klines: Optional[Any]) -> tuple:
        """风险面（真实）：20日年化波动率 + 20日最大回撤 + 距60日高点回撤。"""
        meta = {"bars": 0, "vol20_annual": None, "dd20": None, "dist_high60": None}
        if klines is None or klines.empty or "close" not in klines:
            return 50.0, meta
        close = pd.to_numeric(klines["close"], errors="coerce").dropna()
        meta["bars"] = int(len(close))
        if len(close) < 20:
            return 50.0, meta
        ret = close.pct_change().dropna()
        vol20 = float(ret.tail(20).std() * np.sqrt(252)) if len(ret) >= 20 else 0.0
        dd20 = float((close.tail(20) / close.tail(20).rolling(20).max() - 1.0).min())
        high60 = float(close.tail(60).max()) if len(close) >= 60 else float(close.max())
        dist_high60 = float(close.iloc[-1] / high60 - 1.0) if high60 > 0 else 0.0
        meta.update({"vol20_annual": round(vol20, 3), "dd20": round(dd20, 4), "dist_high60": round(dist_high60, 4)})

        vol_score = float(np.clip(100.0 - vol20 * 50.0, 0.0, 100.0))   # 年化20%→90分、80%→60分
        dd_score = float(np.clip(100.0 + dd20 * 200.0, 0.0, 100.0))    # 回撤-5%→90分、-25%→50分
        hi_score = float(np.clip(100.0 + dist_high60 * 400.0, 0.0, 100.0))  # 离60日高点-5%→80分
        return round(0.4 * vol_score + 0.4 * dd_score + 0.2 * hi_score, 1), meta

    @staticmethod
    def _score_fundamentals(quote: Any) -> float:
        """基本面（真实估值代理）：PE/PB 分档打分；仅当数据源提供估值字段时启用。"""
        score = 50.0
        pe = getattr(quote, "pe_ratio", None)
        pb = getattr(quote, "pb_ratio", None)
        if pe and pe > 0:
            if pe <= 15:
                score += 15
            elif pe <= 30:
                score += 5
            elif pe <= 50:
                score -= 5
            else:
                score -= 15
        if pb and pb > 0:
            if pb <= 1.5:
                score += 10
            elif pb <= 3:
                score += 4
            elif pb <= 6:
                score -= 4
            else:
                score -= 10
        return float(np.clip(score, 0.0, 100.0))

    @staticmethod
    def _score_sentiment(quote: Any) -> float:
        """情绪面（真实代理）：量比/换手率分档；缺失维度返回 None 由调用方降级。"""
        score = 50.0
        vr = getattr(quote, "volume_ratio", None)
        tr = getattr(quote, "turnover_rate", None)
        if vr is not None:
            if vr >= 2.5:
                score += 12
            elif vr >= 1.5:
                score += 6
            elif vr <= 0.5:
                score -= 8
        if tr is not None:
            if tr >= 15:
                score -= 8
            elif tr >= 8:
                score += 5
            elif tr >= 3:
                score += 3
            elif tr <= 1:
                score -= 5
        return float(np.clip(score, 0.0, 100.0))

    @staticmethod
    def _score_market_environment(market_sentiment: Optional[float]) -> float:
        """大盘情绪分 → 个股持有环境评分（0-100）。

        把大盘整体情绪映射为个股所处的外部持有环境质量：
        - 情绪 >= 70（牛市）：70-90 分，适合积极持仓
        - 情绪 55-70（中性偏强）：55-70 分，正常持仓
        - 情绪 40-55（中性）：45-55 分，谨慎持仓
        - 情绪 < 40（弱势/熊市）：10-45 分，控制仓位
        - 情绪为 None（无大盘数据）：返回 50（中性，权重折减至 50%）
        """
        if market_sentiment is None:
            return 50.0
        s = float(market_sentiment)
        if s >= 70:
            return float(np.clip(60.0 + (s - 70.0) * 1.5, 60.0, 90.0))
        if s >= 60:
            return float(np.clip(55.0 + (s - 60.0) * 0.5, 55.0, 60.0))
        if s >= 45:
            return float(np.clip(45.0 + (s - 45.0) * 0.67, 45.0, 55.0))
        # 弱势/熊市区间：线性映射 0→10, 45→45
        return float(np.clip(10.0 + s * 0.78, 10.0, 45.0))
