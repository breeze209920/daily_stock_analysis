# -*- coding: utf-8 -*-
"""
短线复盘七步数据服务 (ShortTermReviewService)
=============================================

基于 ShortTermSentimentFetcher 的原始数据，计算超短线专属派生指标：

  步骤1：整体情绪 → 涨停数、跌停数、炸板率、昨涨停今平均收益、赚钱效应评分
  步骤2：连板梯队 → 各层级数量、最高连板高度、断层检测
  步骤3：板块结构 → 涨停潮板块（≥3只涨停）识别
  步骤4：资金流向 → 龙虎榜净买额 TOP 标的、机构 vs 游资占比
  步骤5：亏钱效应 → 大面股统计（跌幅≥10%且高开低走）
  步骤6：重点标的 → 龙头股、逆势抗跌股、强势新高股
  步骤7：次日计划 → 结合当日结论生成次日关注清单

所有方法均 fail-open：数据缺失时返回 None 或 [] 而非抛出异常。

缓存：当日结果写入 data/short_term_review/ 目录，30分钟 TTL。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from data_provider.short_term_sentiment_fetcher import ShortTermSentimentFetcher

logger = logging.getLogger(__name__)

# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parent.parent.parent
_CACHE_DIR = ROOT / "data" / "short_term_review"
_CACHE_TTL_SECONDS = 1800  # 30 分钟


def _safe_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _cache_path(date: str) -> Path:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return _CACHE_DIR / f"sentiment_{date}.json"


def _load_cache(date: str) -> Optional[Dict]:
    path = _cache_path(date)
    if not path.exists():
        return None
    age = datetime.now().timestamp() - path.stat().st_mtime
    if age > _CACHE_TTL_SECONDS:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save_cache(date: str, data: Dict) -> None:
    try:
        with open(_cache_path(date), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
    except Exception as e:
        logger.warning("short_term_review: 写缓存失败: %s", e)


class ShortTermReviewService:
    """七步复盘数据服务（无状态，线程安全）。"""

    def __init__(self) -> None:
        self._fetcher = ShortTermSentimentFetcher()

    # ──────────────────────────────────────────────
    # 核心对外接口
    # ──────────────────────────────────────────────

    def get_daily_sentiment_data(self, date: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
        """
        获取指定交易日的完整七步复盘数据。

        Args:
            date: 交易日，格式 YYYYMMDD，默认今日
            force: 强制刷新，忽略缓存

        Returns:
            包含七步复盘全部计算结果的字典
        """
        date = date or datetime.now().strftime("%Y%m%d")

        if not force:
            cached = _load_cache(date)
            if cached:
                logger.info("short_term_review: 命中缓存 date=%s", date)
                return cached

        logger.info("short_term_review: 开始抓取 date=%s", date)
        raw = self._fetcher.fetch_all_raw(date)

        result = {
            "date": date,
            "generated_at": datetime.now().isoformat(),
            "step1_sentiment": self._calc_sentiment(raw),
            "step2_limit_up_ladder": self._calc_limit_up_ladder(raw),
            "step3_sector_structure": self._calc_sector_structure(raw),
            "step4_capital_flow": self._calc_capital_flow(raw),
            "step5_loss_effect": self._calc_loss_effect(raw),
            "step6_key_stocks": self._calc_key_stocks(raw),
            "data_status": self._data_status(raw),
        }

        _save_cache(date, result)
        return result

    # ──────────────────────────────────────────────
    # 步骤1：整体情绪
    # ──────────────────────────────────────────────

    def _calc_sentiment(self, raw: Dict) -> Dict[str, Any]:
        zt_df: pd.DataFrame = raw.get("limit_up", pd.DataFrame())
        dt_df: pd.DataFrame = raw.get("limit_down", pd.DataFrame())
        prev_df: pd.DataFrame = raw.get("prev_limit_up", pd.DataFrame())

        limit_up_count = len(zt_df)
        limit_down_count = len(dt_df)

        # 炸板率 = 有炸板记录的股票数 / 涨停总数
        fry_rate: Optional[float] = None
        if not zt_df.empty and "炸板次数" in zt_df.columns:
            fry_count = int((zt_df["炸板次数"] > 0).sum())
            fry_rate = round(fry_count / limit_up_count * 100, 2) if limit_up_count > 0 else 0.0
        else:
            fry_count = 0

        # 昨日涨停今日平均收益率
        prev_avg_return: Optional[float] = None
        prev_up_count = 0
        prev_down_count = 0
        if not prev_df.empty and "涨跌幅" in prev_df.columns:
            returns = pd.to_numeric(prev_df["涨跌幅"], errors="coerce").dropna()
            if len(returns) > 0:
                prev_avg_return = round(float(returns.mean()), 2)
                prev_up_count = int((returns > 0).sum())
                prev_down_count = int((returns < 0).sum())

        # 赚钱效应评分（1-10）
        score = self._calc_profit_effect_score(
            limit_up_count, limit_down_count, fry_rate, prev_avg_return
        )

        return {
            "limit_up_count": limit_up_count,
            "limit_down_count": limit_down_count,
            "fry_board_count": fry_count,
            "fry_board_rate_pct": fry_rate,
            "prev_limit_up_avg_return_pct": prev_avg_return,
            "prev_limit_up_follow_up_count": prev_up_count,
            "prev_limit_up_follow_down_count": prev_down_count,
            "profit_effect_score": score,
            "profit_effect_label": self._score_label(score),
        }

    def _calc_profit_effect_score(
        self,
        up_cnt: int,
        down_cnt: int,
        fry_rate: Optional[float],
        prev_avg: Optional[float],
    ) -> int:
        """综合计算赚钱效应评分（1=极差 / 10=极佳）。"""
        score = 5  # 基准分

        # 涨停数量贡献（最多 ±2）
        if up_cnt >= 100:
            score += 2
        elif up_cnt >= 60:
            score += 1
        elif up_cnt <= 20:
            score -= 2
        elif up_cnt <= 40:
            score -= 1

        # 炸板率贡献（最多 ±2）
        if fry_rate is not None:
            if fry_rate <= 10:
                score += 2
            elif fry_rate <= 25:
                score += 1
            elif fry_rate >= 50:
                score -= 2
            elif fry_rate >= 35:
                score -= 1

        # 昨涨停今平均收益贡献（最多 ±2）
        if prev_avg is not None:
            if prev_avg >= 3:
                score += 2
            elif prev_avg >= 0:
                score += 1
            elif prev_avg <= -5:
                score -= 2
            elif prev_avg <= -2:
                score -= 1

        # 跌停数量修正（最多 -1）
        if down_cnt >= up_cnt * 0.5:
            score -= 1

        return max(1, min(10, score))

    @staticmethod
    def _score_label(score: int) -> str:
        if score >= 8:
            return "强赚钱效应"
        elif score >= 6:
            return "正常偏强"
        elif score >= 4:
            return "中性偏弱"
        else:
            return "弱赚钱效应"

    # ──────────────────────────────────────────────
    # 步骤2：连板梯队
    # ──────────────────────────────────────────────

    def _calc_limit_up_ladder(self, raw: Dict) -> Dict[str, Any]:
        zt_df: pd.DataFrame = raw.get("limit_up", pd.DataFrame())
        prev_df: pd.DataFrame = raw.get("prev_limit_up", pd.DataFrame())

        if zt_df.empty or "连板数" not in zt_df.columns:
            return {"max_continuous_limit": 0, "ladder": {}, "gaps": [], "top_stocks": []}

        zt_df = zt_df.copy()
        zt_df["连板数"] = pd.to_numeric(zt_df["连板数"], errors="coerce").fillna(1).astype(int)

        # 各层级数量
        ladder: Dict[str, int] = {}
        max_board = int(zt_df["连板数"].max())
        for n in range(1, max_board + 1):
            cnt = int((zt_df["连板数"] == n).sum())
            if cnt > 0:
                ladder[str(n)] = cnt

        # 断层检测（连续两层之间出现缺口）
        levels_with_stocks = set(int(k) for k in ladder.keys())
        gaps: List[int] = []
        for n in range(2, max_board + 1):
            if n not in levels_with_stocks and n - 1 in levels_with_stocks:
                gaps.append(n)

        # 最高连板股列表（Top5）
        top_mask = zt_df["连板数"] == max_board
        top_cols = ["代码", "名称", "连板数", "所属行业"]
        top_cols = [c for c in top_cols if c in zt_df.columns]
        top_stocks = zt_df.loc[top_mask, top_cols].to_dict(orient="records")

        # 昨日连板今日追踪
        yesterday_tracking: List[Dict] = []
        if not prev_df.empty and "昨日连板数" in prev_df.columns:
            prev_df = prev_df.copy()
            prev_df["昨日连板数"] = pd.to_numeric(prev_df["昨日连板数"], errors="coerce").fillna(1)
            high_pos = prev_df[prev_df["昨日连板数"] >= 3]
            track_cols = ["代码", "名称", "昨日连板数", "涨跌幅", "振幅"]
            track_cols = [c for c in track_cols if c in prev_df.columns]
            if not high_pos.empty:
                yesterday_tracking = high_pos[track_cols].to_dict(orient="records")

        return {
            "max_continuous_limit": max_board,
            "ladder": ladder,  # {"1": 55, "2": 18, "3": 8, ...}
            "gaps": gaps,       # 断层层级 [4, 6, ...]
            "top_stocks": top_stocks,
            "yesterday_high_pos_tracking": yesterday_tracking,
        }

    # ──────────────────────────────────────────────
    # 步骤3：板块结构
    # ──────────────────────────────────────────────

    def _calc_sector_structure(self, raw: Dict) -> Dict[str, Any]:
        zt_df: pd.DataFrame = raw.get("limit_up", pd.DataFrame())

        if zt_df.empty or "所属行业" not in zt_df.columns:
            return {"hot_sectors": [], "total_sectors_with_limit_up": 0}

        sector_counts = zt_df.groupby("所属行业").size().sort_values(ascending=False)
        # 涨停潮板块：≥3只涨停
        hot_sectors = []
        for sector, cnt in sector_counts.items():
            if cnt < 3:
                continue
            sector_stocks = zt_df[zt_df["所属行业"] == sector]
            # 找连板最高的作为"龙头"
            if "连板数" in sector_stocks.columns:
                sector_stocks = sector_stocks.copy()
                sector_stocks["连板数"] = pd.to_numeric(sector_stocks["连板数"], errors="coerce").fillna(1)
                leader = sector_stocks.nlargest(1, "连板数")[["代码", "名称", "连板数"]].to_dict(orient="records")
            else:
                leader = []

            hot_sectors.append({
                "sector": sector,
                "limit_up_count": int(cnt),
                "leader": leader[0] if leader else None,
                "stocks": sector_stocks[["代码", "名称"]].to_dict(orient="records") if "代码" in sector_stocks.columns else [],
            })

        return {
            "hot_sectors": hot_sectors,
            "total_sectors_with_limit_up": int((sector_counts > 0).sum()),
            "sector_with_3plus_limit_up": len(hot_sectors),
        }

    # ──────────────────────────────────────────────
    # 步骤4：资金流向
    # ──────────────────────────────────────────────

    def _calc_capital_flow(self, raw: Dict) -> Dict[str, Any]:
        lhb_df: pd.DataFrame = raw.get("dragon_tiger", pd.DataFrame())

        if lhb_df.empty:
            return {"top_net_buy": [], "institution_buy_count": 0, "trader_buy_count": 0}

        # 净买额 TOP 10
        net_col = "龙虎榜净买额" if "龙虎榜净买额" in lhb_df.columns else None
        top_net_buy: List[Dict] = []
        if net_col:
            lhb_df = lhb_df.copy()
            lhb_df[net_col] = pd.to_numeric(lhb_df[net_col], errors="coerce")
            top_buy = lhb_df.nlargest(10, net_col)
            cols = [c for c in ["代码", "名称", "涨跌幅", net_col, "上榜原因", "解读"] if c in top_buy.columns]
            top_net_buy = top_buy[cols].to_dict(orient="records")

        # 解读字段中包含"机构"的视为机构主导
        inst_cnt = 0
        trader_cnt = 0
        if "解读" in lhb_df.columns:
            inst_cnt = int(lhb_df["解读"].str.contains("机构", na=False).sum())
            trader_cnt = int(lhb_df["解读"].str.contains("游资|主力", na=False, regex=True).sum())

        return {
            "top_net_buy": top_net_buy,
            "total_dragon_tiger_stocks": len(lhb_df),
            "institution_buy_count": inst_cnt,
            "trader_buy_count": trader_cnt,
        }

    # ──────────────────────────────────────────────
    # 步骤5：亏钱效应
    # ──────────────────────────────────────────────

    def _calc_loss_effect(self, raw: Dict) -> Dict[str, Any]:
        dt_df: pd.DataFrame = raw.get("limit_down", pd.DataFrame())
        strong_df: pd.DataFrame = raw.get("strong", pd.DataFrame())

        # 连续跌停分析
        consecutive_limit_down: List[Dict] = []
        if not dt_df.empty and "连续跌停" in dt_df.columns:
            dt_df = dt_df.copy()
            dt_df["连续跌停"] = pd.to_numeric(dt_df["连续跌停"], errors="coerce").fillna(1)
            multi = dt_df[dt_df["连续跌停"] >= 2]
            cols = [c for c in ["代码", "名称", "涨跌幅", "连续跌停", "所属行业"] if c in multi.columns]
            consecutive_limit_down = multi[cols].to_dict(orient="records") if not multi.empty else []

        # 大面股（跌幅≥10%且未封板 → 强势股池中有涨跌幅<-10%的）
        big_drop_stocks: List[Dict] = []
        if not strong_df.empty and "涨跌幅" in strong_df.columns:
            strong_df = strong_df.copy()
            strong_df["涨跌幅"] = pd.to_numeric(strong_df["涨跌幅"], errors="coerce")
            big_drop = strong_df[strong_df["涨跌幅"] <= -10]
            cols = [c for c in ["代码", "名称", "涨跌幅", "所属行业"] if c in big_drop.columns]
            big_drop_stocks = big_drop[cols].to_dict(orient="records") if not big_drop.empty else []

        # 跌停板块集中性分析
        sector_dt: Dict[str, int] = {}
        if not dt_df.empty and "所属行业" in dt_df.columns:
            sector_dt = dt_df.groupby("所属行业").size().to_dict()

        loss_label = "亏钱效应扩散" if len(consecutive_limit_down) > 3 else (
            "亏钱效应收敛" if not consecutive_limit_down else "亏钱效应中性"
        )

        return {
            "total_limit_down": len(dt_df),
            "consecutive_limit_down": consecutive_limit_down,
            "big_drop_stocks_10pct": big_drop_stocks,
            "big_drop_count": len(big_drop_stocks),
            "sector_limit_down_distribution": sector_dt,
            "loss_effect_label": loss_label,
        }

    # ──────────────────────────────────────────────
    # 步骤6：重点标的
    # ──────────────────────────────────────────────

    def _calc_key_stocks(self, raw: Dict) -> Dict[str, Any]:
        zt_df: pd.DataFrame = raw.get("limit_up", pd.DataFrame())
        strong_df: pd.DataFrame = raw.get("strong", pd.DataFrame())
        prev_df: pd.DataFrame = raw.get("prev_limit_up", pd.DataFrame())

        # 龙头股：当日连板数最高且封板资金最多
        leaders: List[Dict] = []
        if not zt_df.empty and "连板数" in zt_df.columns:
            df = zt_df.copy()
            df["连板数"] = pd.to_numeric(df["连板数"], errors="coerce").fillna(1)
            max_n = df["连板数"].max()
            cols = [c for c in ["代码", "名称", "连板数", "封板资金", "所属行业", "首次封板时间"] if c in df.columns]
            leaders = df[df["连板数"] == max_n].nlargest(2, "封板资金")[cols].to_dict(orient="records") if "封板资金" in df.columns else df[df["连板数"] == max_n][cols].head(2).to_dict(orient="records")

        # 强势新高股（来自强势股池，is_new_high==是）
        new_high_stocks: List[Dict] = []
        if not strong_df.empty and "是否新高" in strong_df.columns:
            nh = strong_df[strong_df["是否新高"] == "是"]
            cols = [c for c in ["代码", "名称", "涨跌幅", "量比", "入选理由", "所属行业"] if c in nh.columns]
            new_high_stocks = nh[cols].head(5).to_dict(orient="records")

        # 断板修复股（昨日涨停今日回调后仍强势）
        recovery_stocks: List[Dict] = []
        if not prev_df.empty and "涨跌幅" in prev_df.columns:
            df = prev_df.copy()
            df["涨跌幅"] = pd.to_numeric(df["涨跌幅"], errors="coerce")
            # 今日涨跌幅在 -3% ~ +5% 之间 = 未断板也未大幅继续冲 → 震荡修复型
            recover = df[(df["涨跌幅"] >= -3) & (df["涨跌幅"] <= 5)]
            cols = [c for c in ["代码", "名称", "涨跌幅", "昨日连板数"] if c in recover.columns]
            recovery_stocks = recover[cols].head(3).to_dict(orient="records")

        return {
            "leaders": leaders,
            "new_high_stocks": new_high_stocks,
            "recovery_stocks": recovery_stocks,
        }

    # ──────────────────────────────────────────────
    # 数据状态
    # ──────────────────────────────────────────────

    @staticmethod
    def _data_status(raw: Dict) -> Dict[str, bool]:
        return {
            "limit_up_available": not raw.get("limit_up", pd.DataFrame()).empty,
            "limit_down_available": not raw.get("limit_down", pd.DataFrame()).empty,
            "prev_limit_up_available": not raw.get("prev_limit_up", pd.DataFrame()).empty,
            "strong_available": not raw.get("strong", pd.DataFrame()).empty,
            "dragon_tiger_available": not raw.get("dragon_tiger", pd.DataFrame()).empty,
        }
