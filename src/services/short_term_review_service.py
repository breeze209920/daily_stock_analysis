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


#: 四价 × 涨停概率一致性校验的强弱阈值，与前端「涨停概率配色」的分界保持一致。
_FOUR_PRICE_PROB_STRONG = 60.0
_FOUR_PRICE_PROB_WEAK = 30.0


def _promotion_calibration_path() -> Path:
    raw = os.getenv("LIMIT_UP_PROMOTION_CALIBRATION_PATH", "")
    path = Path(raw) if raw else ROOT / "data" / "limit_up_promotion_calibration.json"
    return path if path.is_absolute() else ROOT / path


def compose_limit_up_prob(base_frac: float, multipliers: Sequence[float]) -> float:
    """把基准晋级率与该票的各因子倍率合成为最终概率（百分数）。

    倍率是**似然比**，故在**几率(odds)尺度**上相乘再换回概率：``p' = o'/(1+o')``。
    这样结果天然落在 (0, 100)，不会像原先 ``min(90.0, p)`` 那样被硬封顶成常数——
    线上实测 69 只梯队里曾有 3 只恰好 =90.0，看着"最强"，其实只是撞了天花板，
    而其中两只正是被判"四价与概率矛盾"的票（等于自证）。
    """
    base = max(1e-6, min(1.0 - 1e-6, float(base_frac)))
    odds = base / (1.0 - base)
    for mul in multipliers:
        try:
            value = float(mul)
        except (TypeError, ValueError):
            continue
        if value > 0:
            odds *= value
    return max(0.0, min(100.0, odds / (1.0 + odds) * 100.0))


def resolve_promotion_base(
    *,
    board_count: int,
    today_stat: Optional[Dict[str, Any]],
    borrowed: bool,
    hist_prior: Optional[Dict[str, Any]],
    pool_frac: float,
    alpha: float = 3.0,
    hist_hint: str = "",
) -> Optional[Dict[str, Any]]:
    """把「当日同高度晋级率」向先验收缩，得到打板概率的基准。

    先验优先取**历史同高度晋级率**（多日标定，样本数百）；标定表不可用时退回「全池晋级率」。
    经验贝叶斯收缩 ``base = (promoted + alpha*prior) / (total + alpha)``，避免「昨日该高度只有
    3 只、今日 0 只晋级」这类小样本把概率直接打成 0。

    返回 ``None`` 表示当日无样本且无任何先验（调用方据此不给出概率）。
    """
    total = int(today_stat["total"]) if (today_stat and today_stat.get("total")) else 0
    promoted = int(today_stat["promoted"]) if total else 0
    if not total and hist_prior is None:
        return None
    if total and today_stat is not None:
        prior_frac = hist_prior["frac"] if hist_prior else pool_frac
        base_frac = (promoted + alpha * prior_frac) / (total + alpha)
        observed = (
            f"昨日 {today_stat['from_board']} 板→今日晋级率 {today_stat['rate_pct']}%（{promoted}/{total}）"
            + ("，该高度无样本、借自低一档" if borrowed else "")
        )
    else:
        prior_frac = hist_prior["frac"]
        base_frac = prior_frac
        observed = f"昨日 {board_count} 板无当日样本"
    if hist_prior:
        prior_label = str(hist_prior.get("label") or
                          f"历史同高度晋级率 {hist_prior['rate_pct']:.1f}%（{hist_prior['n']} 样本）")
    else:
        prior_label = f"全池 {pool_frac * 100:.1f}%（{hist_hint or '历史标定表不可用'}）"
    return {
        "base_frac": base_frac,
        "observed": observed,
        "prior_label": prior_label,
        "prior": "historical" if hist_prior else "pool",
    }


_PROMOTION_CALIBRATION_CACHE: Dict[str, Any] = {"mtime": None, "data": {}}


#: 换手率分档（基准的第二维）。阈值取自 250 日实测分布，与"缩量一字板 / 放量换手板"的打板口径一致。
#: 实测晋级率（1/2/3/4 板）：<2% → 20.2% / 58.4% / 71.2% / 69.9%；>=20% → 14.1% / 20.1% / 32.0% / 22.9%。
TURNOVER_BUCKETS = ("<2", "2~5", "5~10", "10~20", ">=20")
TURNOVER_BUCKET_RANGES: Dict[str, tuple] = {
    "<2": (float("-inf"), 2.0),
    "2~5": (2.0, 5.0),
    "5~10": (5.0, 10.0),
    "10~20": (10.0, 20.0),
    ">=20": (20.0, float("inf")),
}


def turnover_bucket(value: Any) -> Optional[str]:
    """换手率 → 档位键；缺值/NaN 返回 None（调用方回退到只按连板高度的基准）。"""
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    if rate != rate:  # NaN
        return None
    for key in TURNOVER_BUCKETS:
        low, high = TURNOVER_BUCKET_RANGES[key]
        if low <= rate < high:
            return key
    return None


def select_hist_prior(
    board_count: int,
    turnover_rate: Any,
    calibration: Optional[Dict[str, Any]],
    *,
    min_samples: int = 30,
) -> Optional[Dict[str, Any]]:
    """挑选历史先验：优先「连板高度 × 换手档」，样本不足或缺换手时回退「只按高度」。

    换手率是可从仓库直接复算的第二维，实测区分度极大（2 板缩量 <2% 晋级 58.4% vs
    高度基准 30.2%），故先验优先取细档；细档样本不足时退回高度口径，保证 fail-open。
    """
    calib = calibration or {}
    by_height = calib.get("by_height") or {}
    by_fine = calib.get("by_height_turnover") or {}

    def _entry(payload: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(payload, dict):
            return None
        try:
            count = int(payload.get("n") or 0)
            rate_pct = float(payload.get("rate_pct"))
        except (TypeError, ValueError):
            return None
        if count < min_samples:
            return None
        return {"n": count, "rate_pct": rate_pct, "frac": rate_pct / 100.0}

    key = turnover_bucket(turnover_rate)
    if key:
        fine = _entry(by_fine.get(f"{int(board_count)}|{key}"))
        if fine:
            return {
                **fine,
                "fine": True,
                "label": (
                    f"历史 {int(board_count)} 板 × 换手 {key}% 晋级率 "
                    f"{fine['rate_pct']:.1f}%（{fine['n']} 样本）"
                ),
            }
    base = _entry(by_height.get(str(int(board_count))))
    if base:
        return {
            **base,
            "fine": False,
            "label": f"历史同高度晋级率 {base['rate_pct']:.1f}%（{base['n']} 样本）",
        }
    return None


def _factor_fit_path() -> Path:
    raw = os.getenv("LIMIT_UP_FACTOR_FIT_PATH", "")
    path = Path(raw) if raw else ROOT / "data" / "limit_up_factor_fit.json"
    return path if path.is_absolute() else ROOT / path


_FACTOR_FIT_CACHE: Dict[str, Any] = {"mtime": None, "data": {}}


def load_factor_fit() -> Dict[str, Any]:
    """读取「倍率拟合表」（``limit_up_prob_ledger fit`` 产出，按 mtime 缓存）。

    拟合表缺失、损坏或超过 ``LIMIT_UP_FACTOR_FIT_MAX_AGE_DAYS``（默认 21 天）一律返回 ``{}``，
    调用方回退经验倍率；服务端只采信其中 ``applied=True``（样本达标）的档位。
    """
    max_age_days = float(os.getenv("LIMIT_UP_FACTOR_FIT_MAX_AGE_DAYS", "21") or 21)
    path = _factor_fit_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _FACTOR_FIT_CACHE.get("mtime") == mtime:
        return _FACTOR_FIT_CACHE.get("data") or {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 拟合不可用时按无拟合处理
        logger.warning("short_term_review: 倍率拟合表读取失败: %s", exc)
        return {}
    if not isinstance(payload, dict):
        payload = {}
    if payload and max_age_days > 0:
        try:
            generated = datetime.fromisoformat(str(payload.get("generated_at") or ""))
            age_days = (datetime.now() - generated).total_seconds() / 86400.0
            if age_days > max_age_days:
                logger.info(
                    "short_term_review: 倍率拟合表已过期 %.1f 天（>%.0f），回退经验倍率",
                    age_days, max_age_days,
                )
                payload = {}
        except ValueError:
            payload = {}
    _FACTOR_FIT_CACHE.update({"mtime": mtime, "data": payload})
    return payload


def load_promotion_calibration() -> Dict[str, Any]:
    """读取连板晋级率历史标定表（``scripts/calibrate_limit_up_promotion.py`` 产出）。

    按 mtime 缓存；文件缺失、损坏或过期数据一律返回 ``{}``，调用方自行回退到当日口径——
    与仓库其它标定表（区间宽度、周期校准）一致：**fail-open，不因标定缺失阻断主链路**。
    """
    path = _promotion_calibration_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _PROMOTION_CALIBRATION_CACHE.get("mtime") == mtime:
        return _PROMOTION_CALIBRATION_CACHE.get("data") or {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 标定不可用时按无标定处理
        logger.warning("short_term_review: 晋级率标定表读取失败: %s", exc)
        return {}
    data = payload if isinstance(payload, dict) else {}
    _PROMOTION_CALIBRATION_CACHE.update({"mtime": mtime, "data": data})
    return data


def evaluate_four_price_consistency(
    *,
    code: str,
    name: str = "",
    limit_up_prob: Optional[float],
    prediction: Optional[Dict[str, Any]],
    base_prob: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """交叉校验「展示四价（融合口径）」与「次日涨停概率」，供打板表显式标注。

    两者来自**不同模型**：四价是 Kronos 融合链路给出的连续价格（实测对次日幅度无
    信息量，MAPE 约等于随机游走），涨停概率是「昨日同高度晋级率 x 封板质量」的分类
    口径。并排展示时很容易被读成互相印证，故这里给出显式标注：

    - ``level="conflict"``：明显矛盾——概率 >=60 而预测收盘低于昨收（强概率却看跌），
      或概率 <=30 而预测收盘已达涨停价。
    - ``level="weak"``：概率 >=60 但预测最高够不到涨停价（四价未给出封板空间）。
    - 返回 ``None``：缺概率 / 四价 / 涨跌停口径，无法对照（宁可不标注，也不产出误导）。

    只做标注，不改动任何预测值；封板/断板的判断仍以涨停概率与连板晋级率为准。
    """
    if prediction is None or limit_up_prob is None:
        return None
    try:
        prob = float(limit_up_prob)
        prev_close = float(prediction.get("prev_close"))
    except (TypeError, ValueError):
        return None
    if prev_close <= 0:
        return None
    try:
        from src.services.kronos.service import resolve_price_limit_rate

        rate = resolve_price_limit_rate(code, name)
    except Exception:  # noqa: BLE001 - 取不到涨跌停口径时不产出标注
        rate = None
    if not rate:
        return None
    limit_up_price = prev_close * (1.0 + float(rate))

    def _price(key: str) -> Optional[float]:
        try:
            value = prediction.get(key)
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    high = _price("high")
    close = _price("close")
    reaches = high is not None and high >= limit_up_price * 0.999
    close_pct = (close / prev_close - 1.0) * 100.0 if close is not None else None

    level: Optional[str] = None
    note = ""
    base_hint = ""
    try:
        if base_prob is not None:
            base_hint = f"；基准 {float(base_prob):.1f}%"
    except (TypeError, ValueError):
        base_hint = ""
    if prob >= _FOUR_PRICE_PROB_STRONG and close is not None and close < prev_close:
        level = "conflict"
        note = (
            f"涨停概率 {prob:.1f}%（偏强{base_hint}）但四价预测收盘 {close_pct:+.2f}%（低于昨收 {prev_close:.2f}）："
            "两者矛盾。封板/断板请以涨停概率与连板晋级率为准，四价是连续价格口径、不作封板依据。"
        )
    elif prob <= _FOUR_PRICE_PROB_WEAK and close is not None and close >= limit_up_price * 0.999:
        level = "conflict"
        note = (
            f"涨停概率 {prob:.1f}%（偏弱{base_hint}）但四价预测收盘已达涨停价 {limit_up_price:.2f}（{close_pct:+.2f}%）："
            "两者矛盾。请以涨停概率为准——四价对次日幅度实测无信息量。"
        )
    elif prob >= _FOUR_PRICE_PROB_STRONG and high is not None and not reaches:
        level = "weak"
        note = (
            f"涨停概率 {prob:.1f}%（偏强{base_hint}）但四价预测最高 {high:.2f} 未达涨停价 {limit_up_price:.2f}："
            "四价未给出封板空间，封板判断以涨停概率为准。"
        )

    return {
        "level": level,
        "note": note,
        "prob": round(prob, 1),
        "limit_up_price": round(limit_up_price, 3),
        "reaches_limit_up": bool(reaches),
        "pred_close_pct": round(close_pct, 2) if close_pct is not None else None,
    }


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

        # ── 打板个股列表（全量涨停，按次日打板潜力分降序）─────────────────
        # 打板对象不限于「连板」：首板（连板数=1）与「炸板后回封」同样是有效标的，
        # 故此处收录全部涨停股，逐只给出可解释的次日潜力分与依据。
        # 数据源为东财涨停池，封板资金/首末封时间/炸板次数/流通市值均已就绪，无需新增取数。
        def _num(v: Any):
            try:
                f = float(v)
                return f if f == f else None  # NaN -> None
            except (TypeError, ValueError):
                return None

        def _seal_time(v: Any) -> str:
            """东财首/末封板时间为 HHMMSS 整数（如 92500 表示 09:25:00）。"""
            s = str(v or "").strip()
            if s.endswith(".0"):
                s = s[:-2]
            if not s.isdigit() or len(s) > 6:
                return s[:8]
            s = s.zfill(6)
            return f"{s[:2]}:{s[2:4]}:{s[4:]}"

        # 同行业当日涨停家数（板块合力）
        industry_zt: Dict[str, int] = {}
        if "所属行业" in zt_df.columns:
            for _ind in zt_df["所属行业"].dropna().astype(str):
                if _ind:
                    industry_zt[_ind] = industry_zt.get(_ind, 0) + 1

        def _score(rec: Dict[str, Any]) -> Dict[str, Any]:
            """次日打板潜力分（0~100，启发式且可解释）。

            三条主线：
              封得住 —— 封板越早、封单/流通市值越大、炸板越少 → 加分；
              有承接 —— 换手充分但不过度 → 加分；
              有合力 —— 同板块涨停家数越多、近期反复涨停 → 加分。
            高位连板（>=4）本身晋级难度上升，基准分下调，避免一味追高。
            """
            board = int(_num(rec.get("连板数")) or 1)
            broken = int(_num(rec.get("炸板次数")) or 0)
            first_t = _seal_time(rec.get("首次封板时间"))
            last_t = _seal_time(rec.get("最后封板时间"))
            resealed = bool(broken > 0 and first_t and last_t and last_t > first_t)

            # 基准分：首板与 2 板持平——早盘强封 + 厚封单 + 板块合力的首板本就是最主流的
            # 打板标的（1 进 2 的确定性不输 2 进 3），不应因「板数低」被结构性压分；
            # 3 板略高体现连板惯性；高位板（>=4）追高风险大，基准回落。
            score = float({1: 56, 2: 56, 3: 58}.get(board, 48))
            reasons: List[str] = []

            # 封板时间（越早越强）
            hhmm = first_t[:5]
            if hhmm and hhmm <= "09:35":
                score += 12
                reasons.append(f"{first_t} 早盘强封")
            elif hhmm and hhmm <= "10:00":
                score += 8
                reasons.append(f"{first_t} 开盘半小时内封板")
            elif hhmm and hhmm <= "11:30":
                score += 4
            elif hhmm and hhmm >= "14:00":
                score -= 8
                reasons.append(f"{first_t} 尾盘封板，封板质量偏弱")

            # 封单强度 = 封板资金 / 流通市值
            seal_amt = _num(rec.get("封板资金"))
            float_mv = _num(rec.get("流通市值"))
            strength = (seal_amt / float_mv * 100) if (seal_amt and float_mv) else None
            if strength is not None:
                if strength >= 5:
                    score += 12
                    reasons.append(f"封单/流通市值 {strength:.1f}%，封单极厚")
                elif strength >= 2:
                    score += 8
                    reasons.append(f"封单/流通市值 {strength:.1f}%")
                elif strength >= 1:
                    score += 4
                elif strength < 0.3:
                    score -= 6
                    reasons.append(f"封单/流通市值 仅 {strength:.2f}%，易开板")

            # 炸板与回封（今天涨停→炸板→重新封板，属可跟进的打板情形）
            if broken == 0:
                score += 4
            elif resealed:
                score -= 2
                reasons.append(f"炸板 {broken} 次后回封")
            else:
                score -= 8
                reasons.append(f"炸板 {broken} 次未回封，分歧大")

            # 换手（充分但不过度）
            turnover = _num(rec.get("换手率"))
            if turnover is not None:
                if 3 <= turnover <= 15:
                    score += 3
                elif turnover > 30:
                    score -= 5
                    reasons.append(f"换手 {turnover:.0f}%，分歧偏大")

            # 涨停统计 N/M：近期反复涨停说明有活跃资金反复运作
            stat = str(rec.get("涨停统计") or "")
            try:
                _n, _m = (int(x) for x in stat.split("/")[:2])
                if _m >= 2 and _n >= 2:
                    score += 3
                    reasons.append(f"近 {_m} 日 {_n} 次涨停，资金反复活跃")
            except (TypeError, ValueError):
                pass

            # 板块合力
            sector = str(rec.get("所属行业") or "")
            sector_n = industry_zt.get(sector, 0) if sector else 0
            if sector_n >= 5:
                score += 8
                reasons.append(f"同板块 {sector_n} 只涨停，板块合力强")
            elif sector_n >= 3:
                score += 5
                reasons.append(f"同板块 {sector_n} 只涨停")
            elif sector_n >= 2:
                score += 3

            score = max(0.0, min(100.0, score))
            if board == 1:
                reasons.append("首板，次日看承接与板块延续")
            return {
                "score": score,
                # 阈值 74：首板与 2 板同基准后，「高」需真正稀缺才具备筛选意义
                # （68 时全池 29 只入高、占 42%，区分度被稀释）。
                "level": "高" if score >= 74 else ("中" if score >= 54 else "低"),
                "reasons": reasons,
                "resealed": resealed,
                "strength": strength,
                "last_seal_time": last_t,
                "sector_zt_count": sector_n,
            }

        board_cols = ["代码", "名称", "连板数", "所属行业", "涨跌幅", "最新价",
                      "封板资金", "流通市值", "首次封板时间", "最后封板时间",
                      "炸板次数", "涨停统计", "换手率", "成交额"]
        board_cols = [c for c in board_cols if c in zt_df.columns]
        board_stocks: List[Dict[str, Any]] = []
        for rec in zt_df[board_cols].to_dict(orient="records"):
            board = int(_num(rec.get("连板数")) or 1)
            seal_amt = _num(rec.get("封板资金"))
            sc = _score(rec)
            strength = sc["strength"]
            board_stocks.append({
                "code": str(rec.get("代码", "")).zfill(6),
                "name": str(rec.get("名称", "")),
                "board_count": board,
                "board_type": "首板" if board == 1 else "连板",
                "industry": str(rec.get("所属行业") or ""),
                "pct_chg": _num(rec.get("涨跌幅")),
                "price": _num(rec.get("最新价")),
                "seal_amount": seal_amt,                                   # 元
                "seal_amount_yi": (seal_amt / 1e8) if seal_amt else None,   # 亿元
                "seal_strength_pct": round(strength, 2) if strength is not None else None,
                "first_seal_time": _seal_time(rec.get("首次封板时间")),
                "last_seal_time": sc["last_seal_time"],
                "broken_count": int(_num(rec.get("炸板次数")) or 0),
                "resealed": sc["resealed"],                                 # 炸板后回封
                "limit_stat": str(rec.get("涨停统计") or ""),
                "turnover_rate": _num(rec.get("换手率")),
                "sector_zt_count": sc["sector_zt_count"],                   # 同板块涨停家数
                "promote_score": round(sc["score"], 1),                     # 次日打板潜力分
                "promote_level": sc["level"],                               # 高/中/低
                "promote_reasons": sc["reasons"],
            })
        board_stocks.sort(
            key=lambda x: (x["promote_score"], x["board_count"]), reverse=True
        )

        board_stats = {
            "total": len(board_stocks),
            "first_board": sum(1 for x in board_stocks if x["board_count"] == 1),
            "continuous": sum(1 for x in board_stocks if x["board_count"] >= 2),
            "resealed": sum(1 for x in board_stocks if x["resealed"]),
        }

        # 真实晋级率（市场层面参考）：昨日 N 板 → 今日 (N+1) 板
        # 用「昨日涨停今日表现」与当日涨停池按代码交叉，判断打板环境好坏。
        promotion_stats: List[Dict[str, Any]] = []
        if not prev_df.empty and "昨日连板数" in prev_df.columns:
            pv = prev_df.copy()
            pv["昨日连板数"] = pd.to_numeric(pv["昨日连板数"], errors="coerce").fillna(1).astype(int)
            today_board = dict(zip(
                zt_df["代码"].astype(str).str.zfill(6),
                pd.to_numeric(zt_df["连板数"], errors="coerce").fillna(1).astype(int),
            ))
            for n in range(1, max_board + 1):
                group = pv[pv["昨日连板数"] == n]
                if group.empty:
                    continue
                total = int(len(group))
                promoted = sum(
                    1 for code in group["代码"].astype(str).str.zfill(6)
                    if today_board.get(code) == n + 1
                )
                promotion_stats.append({
                    "from_board": n,
                    "total": total,
                    "promoted": int(promoted),
                    "rate_pct": round(promoted / total * 100, 1) if total else 0.0,
                })

        # ── 次日涨停/连板概率（经验贝叶斯：真实晋级率为基准 × 封板质量因子）──────
        # 为什么不用价格模型：本次实测（全量涨停梯队 12 只样本）——Kronos 的**未收缩原始**
        # 预测收盘区间仅 -3.00%~+1.56%、原始最高最高 +7.31%，够不到 10% 涨停价；
        # 且仓库自带 640 窗口实测（kronos/service.py:40-43）已证明模型对次日「幅度」
        # 没有信息量（MAPE 2.208% ≈ 随机游走 2.211%）。故打板场景改用**分类口径**：
        # 以「昨日同高度→今日晋级」的真实比例为基准，叠加可解释的封板质量倍率。
        # 注意：倍率为经验取值、未经拟合，仅作相对排序参考，不等于校准概率。
        _base_rate = {p["from_board"]: p for p in promotion_stats}
        # 经验贝叶斯收缩：小样本的 0 命中率不能直接当 0 概率。
        # 实证反例（本会话）：昨日 2 板仅 3 只、今日 0 只晋级 → 朴素频率 0%，
        # 会把封单强度 23.02%、09:37 封板的楚环科技也判成 0%，明显失真。
        # 故按标准做法向「全池晋级率」收缩：base = (promoted + α·pool) / (total + α)，
        # α 为先验强度（默认 3，即约 3 只的样本权重）。
        _pool_total = sum(int(p.get("total") or 0) for p in promotion_stats)
        _pool_promoted = sum(int(p.get("promoted") or 0) for p in promotion_stats)
        _pool_frac = (_pool_promoted / _pool_total) if _pool_total else 0.20
        _alpha = 3.0
        # 历史标定先验（多日同高度晋级率）：单日样本常只有 3~8 只、逐日在 0%~71% 摆动，
        # 用它当收缩目标等于抽签；有标定表时改向「历史同高度晋级率」收缩。
        _calib = load_promotion_calibration()
        _calib_min_samples = int(os.getenv("LIMIT_UP_PROMOTION_MIN_SAMPLES", "30") or 30)

        def _hist_prior(n: int, turnover: Any = None) -> Optional[Dict[str, Any]]:
            return select_hist_prior(n, turnover, _calib, min_samples=_calib_min_samples)

        def _hist_hint(n: int, turnover: Any = None) -> str:
            """历史先验不可用时的原因（区分：表缺失 / 细档样本不足 / 该高度样本不足）。"""
            calib = _calib or {}
            if not calib:
                return "历史标定表缺失"
            by_fine = calib.get("by_height_turnover") or {}
            by_height = calib.get("by_height") or {}
            key = turnover_bucket(turnover)
            if key:
                fine = by_fine.get(f"{int(n)}|{key}")
                if isinstance(fine, dict):
                    try:
                        count = int(fine.get("n") or 0)
                    except (TypeError, ValueError):
                        count = 0
                    if count >= _calib_min_samples:
                        return ""
                    return f"细档（{int(n)}板×换手{key}%）样本不足（{count}<{_calib_min_samples}）"
            entry = by_height.get(str(int(n)))
            if not isinstance(entry, dict):
                return "历史标定表无该高度样本"
            try:
                count = int(entry.get("n") or 0)
            except (TypeError, ValueError):
                count = 0
            if count < _calib_min_samples:
                return f"历史该高度样本不足（{count}<{_calib_min_samples}）"
            return ""

        # 倍率来源：优先采用台账拟合出的**实测**倍率（只采信样本达标且未过期的档位），
        # 否则回退经验值。这样「证据够了才自动接管」，且每行都能追溯到用了哪一套。
        _factor_fit = load_factor_fit()

        def _factor_multiplier(name: str, stock: Dict[str, Any], heuristic: float) -> tuple:
            entry = (_factor_fit.get("factors") or {}).get(name)
            if isinstance(entry, dict) and entry:
                try:
                    from src.services.limit_up_prob_ledger import factor_bucket

                    key = factor_bucket(name, stock)
                except Exception:  # noqa: BLE001 - 台账不可用时按经验倍率
                    key = None
                bucket = entry.get(key) if key else None
                if isinstance(bucket, dict) and bucket.get("applied"):
                    value = bucket.get("multiplier")
                    if isinstance(value, (int, float)) and value > 0:
                        return float(value), "fitted"
            return float(heuristic), "heuristic"

        def _limit_up_prob(stock: Dict[str, Any]) -> Dict[str, Any]:
            n = int(stock.get("board_count") or 1)
            stat = _base_rate.get(n)
            borrowed = False
            if not (stat and stat.get("total")):
                # 该高度昨日无样本（如昨日没有 N 板）→ 借低一档作基准，并如实标注
                stat = _base_rate.get(max(1, n - 1))
                borrowed = True
            resolved = resolve_promotion_base(
                board_count=n,
                today_stat=stat,
                borrowed=borrowed,
                hist_prior=_hist_prior(n, stock.get("turnover_rate")),
                pool_frac=_pool_frac,
                alpha=_alpha,
                hist_hint=_hist_hint(n, stock.get("turnover_rate")),
            )
            if resolved is None:
                return {
                    "prob": None, "factors": [], "base_prob": None, "prior": None,
                    "reasons": ["无历史晋级率样本，无法给出概率"],
                }
            base = resolved["base_frac"] * 100.0
            head = (
                f"基准：{resolved['observed']}；向{resolved['prior_label']}收缩后取 {base:.1f}%"
                "；各因子按似然比在几率尺度相乘（不再封顶 90）"
            )

            mults: List[float] = []
            factors: List[Dict[str, Any]] = []
            reasons: List[str] = [head]

            # 封单强度 = 封板资金 / 流通市值
            s = stock.get("seal_strength_pct")
            if isinstance(s, (int, float)):
                if s >= 20:
                    mul = 1.6
                elif s >= 10:
                    mul = 1.35
                elif s >= 5:
                    mul = 1.15
                elif s >= 2:
                    mul = 1.0
                else:
                    mul = 0.8
                mul, mul_src = _factor_multiplier("封单强度", stock, mul)
                mults.append(mul)
                factors.append({"name": "封单强度", "value": f"{s:.2f}%", "multiplier": mul, "source": mul_src})
                reasons.append(f"封单强度 {s:.2f}% ×{mul}")

            # 首封时间：09:25 集合竞价秒板最强，尾盘封板最弱
            t = str(stock.get("first_seal_time") or "")
            if len(t) >= 5:
                hhmm = t[:5].replace(":", "")
                if hhmm <= "0925":
                    mul = 1.35
                elif hhmm <= "1000":
                    mul = 1.15
                elif hhmm <= "1130":
                    mul = 1.0
                elif hhmm <= "1400":
                    mul = 0.9
                else:
                    mul = 0.75
                mul, mul_src = _factor_multiplier("首封时间", stock, mul)
                mults.append(mul)
                factors.append({"name": "首封时间", "value": t, "multiplier": mul, "source": mul_src})
                reasons.append(f"首封 {t} ×{mul}")

            # 炸板次数（分歧度）
            b = int(stock.get("broken_count") or 0)
            if b > 0:
                mul = 0.75 if b == 1 else 0.55
                mul, mul_src = _factor_multiplier("炸板", stock, mul)
                mults.append(mul)
                factors.append({"name": "炸板", "value": f"{b} 次", "multiplier": mul, "source": mul_src})
                reasons.append(f"炸板 {b} 次 ×{mul}")

            # 板块合力
            sn = int(stock.get("sector_zt_count") or 0)
            mul = 1.25 if sn >= 5 else (1.1 if sn >= 3 else (0.9 if sn <= 1 else 1.0))
            if mul != 1.0:
                mul, mul_src = _factor_multiplier("板块合力", stock, mul)
                mults.append(mul)
                factors.append({"name": "板块合力", "value": f"同板块 {sn} 只", "multiplier": mul, "source": mul_src})
                reasons.append(f"同板块 {sn} 只涨停 ×{mul}")

            # 换手过热（分歧加剧）
            tr = stock.get("turnover_rate")
            if isinstance(tr, (int, float)) and tr > 30:
                mults.append(0.85)
                factors.append({"name": "换手过热", "value": f"{tr:.0f}%", "multiplier": 0.85})
                reasons.append(f"换手 {tr:.0f}% 过热 ×0.85")

            prob = compose_limit_up_prob(resolved["base_frac"], mults)
            return {
                "prob": round(prob, 1),
                "factors": factors,
                "reasons": reasons,
                "base_prob": round(base, 1),
                "prior": resolved["prior"],
            }

        for stock in board_stocks:
            pr = _limit_up_prob(stock)
            stock["limit_up_prob"] = pr["prob"]
            stock["limit_up_prob_factors"] = pr["factors"]
            stock["limit_up_prob_reasons"] = pr["reasons"]
            # 基准与先验来源单独留存：台账要靠它区分「基准的贡献」与「启发式倍率的贡献」。
            stock["limit_up_prob_base"] = pr.get("base_prob")
            stock["limit_up_prob_prior"] = pr.get("prior")

        return {
            "max_continuous_limit": max_board,
            "ladder": ladder,  # {"1": 55, "2": 18, "3": 8, ...}
            "gaps": gaps,       # 断层层级 [4, 6, ...]
            "top_stocks": top_stocks,
            "board_stocks": board_stocks,  # 打板个股（全量涨停，含类型/潜力分/回封/涨停概率）
            "board_stats": board_stats,     # 首板/连板/回封家数
            "promotion_stats": promotion_stats,  # 昨日 N 板 → 今日 N+1 板晋级率
            "limit_up_prob_note": (
                "次日涨停概率＝昨日同高度晋级率（真实统计；单日样本常只有 3~8 只，故按拉普拉斯式"
                "向**历史同高度晋级率标定表**收缩，标定表由 scripts/calibrate_limit_up_promotion.py "
                "从仓库日线按板块涨跌停口径统计；标定表缺失时回退为向全池晋级率收缩）"
                "× 封板质量/板块/换手启发式倍率；倍率按似然比在**几率尺度**相乘"
                "（p' = o'/(1+o')），结果天然落在 (0,100)，不再有 90 的硬封顶"
                "（此前实测 69 只里有 3 只恰好卡在 90.0，看似最强、实为撞上限）。"
                "倍率当前为经验取值、未经拟合，仅作相对排序参考，"
                "不等于校准概率。价格模型对次日「幅度」无信息量"
                "（仓库实测 MAPE 2.208% ≈ 随机游走 2.211%），故不用于此处。"
                "打板表的「预测四价」来自 Kronos 融合链路（连续价格、已按涨跌停裁剪），"
                "与本概率来自不同模型；两者矛盾或四价未给出封板空间时会在该行显式标注 ⚠，"
                "封板/断板判断一律以本概率与连板晋级率为准。"
            ),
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
