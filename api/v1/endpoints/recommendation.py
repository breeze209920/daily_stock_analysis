import logging
import threading
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Pydantic 响应模型 ──
class PickStock(BaseModel):
    code: str
    name: str
    price: float
    score: float
    pick_type: str           # "yaogu" | "steady"
    pick_reason: str
    pick_labels: List[str]
    vol_ratio: float
    # 动量
    momentum5: float = 0.0
    momentum20: float = 0.0
    momentum60: float = 0.0
    # 妖股专属
    rsi14: float = 50.0
    turnover_avg5: float = 0.0
    turnover_latest: float = 0.0
    # 稳涨股专属
    golden_crosses: int = 0
    volatility30: float = 0.0
    # 通用风险
    max_drawdown_20: float = 0.0
    consecutive_up: int = 0
    reason: str


class DailyPicksResponse(BaseModel):
    date: str
    scanned_at: str
    total_scanned: int
    total_passed: int
    yaogu: List[PickStock]
    steady: List[PickStock]
    dividend: List[PickStock] = Field(default=[], description="高股息红利防御股")
    is_cached: bool = True


class LegacyRecommendStock(BaseModel):
    code: str
    name: str
    current_price: float
    is_top_pick: bool
    predicted_3d_up_prob: float
    predicted_3d_increase: str
    predicted_5d_up_prob: float
    predicted_5d_increase: str
    confidence_interval: str
    accuracy_rate: float
    reason: str
    is_holding: bool = False          # 是否为用户当前持仓股


class LegacyRecommendationResponse(BaseModel):
    market_overview: str
    source: str
    stocks: List[LegacyRecommendStock]
    risk_warning: str
    candidate_pool_size: int = 0       # 候选池大小，便于调试


# ── 简单内存缓存（兼容旧接口，按日期失效） ──
from datetime import date as _date  # noqa: E402

_cached_legacy = None
_cached_legacy_date: Optional[str] = None   # 缓存写入日期 YYYY-MM-DD


def _run_scan_background() -> None:
    """后台线程中触发全量扫描。"""
    try:
        from src.services.market_scan_service import run_market_scan
        run_market_scan(force=True)
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.error(f"[recommendation] 后台扫描失败: {e}", exc_info=True)


@router.get("/daily-picks", response_model=DailyPicksResponse)
async def get_daily_picks(force: bool = Query(False, description="强制重新扫描（忽略缓存）")):
    """
    获取今日精选：妖股 + 稳涨股 + 高股息红利防御股三轨精选推荐。

    - 有当日缓存时立即返回（is_cached=True）
    - force=true 时，触发后台重新扫描，当前请求返回最新缓存或空结果
    """
    try:
        from src.services.market_scan_service import get_cached_picks, is_scanning

        if force:
            # 后台异步触发扫描，当前请求先返回缓存
            t = threading.Thread(target=_run_scan_background, daemon=True)
            t.start()

        cached = get_cached_picks()
        if cached:
            return DailyPicksResponse(
                date=cached.get("date", ""),
                scanned_at=cached.get("scanned_at", ""),
                total_scanned=cached.get("total_scanned", 0),
                total_passed=cached.get("total_passed", 0),
                yaogu=[PickStock(**s) for s in cached.get("yaogu", [])],
                steady=[PickStock(**s) for s in cached.get("steady", [])],
                dividend=[PickStock(**s) for s in cached.get("dividend", [])],
                is_cached=not force,
            )

        # 无缓存且未在扫描 → 触发一次扫描（同步，首次请求会较慢）
        if not is_scanning() and not force:
            t = threading.Thread(target=_run_scan_background, daemon=True)
            t.start()

        return DailyPicksResponse(
            date="",
            scanned_at="",
            total_scanned=0,
            total_passed=0,
            yaogu=[],
            steady=[],
            dividend=[],
            is_cached=False,
        )
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.error(f"[recommendation] get_daily_picks 失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"推荐服务异常: {e}")


@router.post("/refresh")
async def refresh_daily_picks():
    """
    手动触发全量市场扫描（后台异步执行，立即返回）。
    扫描约需 3-5 分钟，完成后 /daily-picks 会返回新结果。
    """
    try:
        from src.services.market_scan_service import is_scanning
        if is_scanning():
            return {"status": "already_scanning", "message": "扫描任务已在进行中，请稍后查询结果"}

        t = threading.Thread(target=_run_scan_background, daemon=True)
        t.start()
        return {"status": "started", "message": "全量扫描已启动（约3-5分钟），完成后自动更新今日精选"}
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.error(f"[recommendation] refresh 失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/daily", response_model=LegacyRecommendationResponse)
async def get_daily_recommendation(use_cache: bool = Query(True)):
    """
    旧版今日推荐接口（保持向后兼容）。
    优先从 daily-picks 聚合结果转换，若无缓存则 fallback 到原有逻辑。
    """
    global _cached_legacy, _cached_legacy_date

    today_str = _date.today().isoformat()
    if use_cache and _cached_legacy and _cached_legacy_date == today_str:
        return _cached_legacy

    try:
        from src.services.market_scan_service import get_cached_picks

        picks = get_cached_picks()
        if picks:
            # 将新格式转换为旧 API 格式
            all_picks = picks.get("yaogu", []) + picks.get("steady", [])
            all_picks_sorted = sorted(all_picks, key=lambda x: x.get("score", 0), reverse=True)

            stocks = []
            for i, p in enumerate(all_picks_sorted[:5]):
                momentum = p.get("momentum20", 0)
                inc_3d = f"{'+' if momentum > 0 else ''}{min(momentum * 0.6, 10):.1f}%"
                inc_5d = f"{'+' if momentum > 0 else ''}{min(momentum * 0.9, 15):.1f}%"
                prob = min(0.92, max(0.55, p["score"] / 100))

                stocks.append(LegacyRecommendStock(
                    code=p["code"],
                    name=p["name"],
                    current_price=p["price"],
                    is_top_pick=(i == 0),
                    predicted_3d_up_prob=prob,
                    predicted_3d_increase=inc_3d,
                    predicted_5d_up_prob=min(prob + 0.05, 0.95),
                    predicted_5d_increase=inc_5d,
                    confidence_interval="90%",
                    accuracy_rate=p["score"] / 100,
                    reason=p.get("pick_reason", p.get("reason", "")),
                    is_holding=p.get("is_holding", False),
                ))

            resp = LegacyRecommendationResponse(
                market_overview="今日精选基于全量A股量化扫描，筛选出综合得分最优的妖股与稳涨标的。",
                source="market_scan",
                stocks=stocks,
                risk_warning="股市有风险，投资需谨慎。本推荐基于量化模型，不构成投资建议。",
                candidate_pool_size=len(all_picks_sorted),
            )
            _cached_legacy = resp
            _cached_legacy_date = today_str
            return resp

        # 完全没有 market_scan 缓存时回退到重构后的推荐服务（三路动态候选池）
        from src.services.recommendation_service import RecommendationService
        svc = RecommendationService()
        result = await run_in_threadpool(svc.generate_daily_recommendation)
        stocks = [
            LegacyRecommendStock(
                code=s["code"],
                name=s["name"],
                current_price=s["current_price"],
                is_top_pick=s["is_top_pick"],
                predicted_3d_up_prob=s["predicted_3d_up_prob"],
                predicted_3d_increase=s["predicted_3d_increase"],
                predicted_5d_up_prob=s["predicted_5d_up_prob"],
                predicted_5d_increase=s["predicted_5d_increase"],
                confidence_interval=s["confidence_interval"],
                accuracy_rate=s["accuracy_rate"],
                reason=s["reason"],
                is_holding=s.get("is_holding", False),
            )
            for s in result["stocks"]
        ]
        resp = LegacyRecommendationResponse(
            market_overview=result["market_overview"],
            source=result.get("source", "dynamic"),
            stocks=stocks,
            risk_warning=result["risk_warning"],
            candidate_pool_size=result.get("candidate_pool_size", 0),
        )
        _cached_legacy = resp
        _cached_legacy_date = today_str
        return resp

    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.error(f"[recommendation] get_daily_recommendation 失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="推荐服务内部错误")
