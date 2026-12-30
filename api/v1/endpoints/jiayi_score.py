# -*- coding: utf-8 -*-
"""甲乙综合评分 API
==================

- GET /api/v1/jiayi-score/snapshot   全量快照（含元信息、权重、评级档）
- GET /api/v1/jiayi-score/stocks     按代码批量取（供列表页/详情页）
- GET /api/v1/jiayi-score/live       固定预测四价 × 实时动态高低收（含偏差与风险提示）
- GET /api/v1/jiayi-score/decision-assist  交易决策辅助（短线 T+2 / 中长线 5-20 日，数据支撑参考）
- GET /api/v1/jiayi-score/meta       仅元信息（数据时间/覆盖情况）
- GET /api/v1/jiayi-score/four-price-rank      四价强弱榜（前 N，limit ≤ 50）
- GET /api/v1/jiayi-score/four-price-rank.csv  四价强弱榜**全量**导出（同口径）
- POST /api/v1/jiayi-score/refresh   手动触发重算（同步，供排障）

口径与算法见 ``src/services/quant/jiayi_composite_score.py``；该模块已在 docstring
中写明四维权重、评级档位与数据来源，保证「评分计算逻辑可追溯」。
"""

from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool

from src.services.next_day_live_monitor import build_live_monitor, reference_prediction
from src.services.quant.jiayi_composite_score import (
    get_composite_snapshot,
    lookup_scores,
    refresh_composite_snapshot,
    snapshot_meta,
)
from src.utils.simple_ttl_cache import TTLCache

router = APIRouter()

# 四价强弱榜是纯台账只读视图，算一次约 0.3s；面板 60s 轮询一次，缓存 45s 后绝大多数
# 打开/刷新都是毫秒级（2026-10-17）。
_FOUR_PRICE_RANK_CACHE = TTLCache(ttl_seconds=45, max_entries=32)

# 决策辅助需要取 160 日日线 + 两段预测，单次约 0.3~1s；卡片切换模式后读取，
# 缓存 60s 既避免高频刷新打爆上游，也保证盘中数据有合理新鲜度。
_DECISION_ASSIST_CACHE = TTLCache(ttl_seconds=60, max_entries=64)


@router.get("/meta")
async def get_meta():
    """快照元信息：数据时间、覆盖数量、TTL、权重与评级档。"""
    return await run_in_threadpool(_get_meta_sync)


def _get_meta_sync():
    try:
        return {"success": True, "data": snapshot_meta()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/snapshot")
async def get_snapshot(force: bool = Query(default=False, description="强制重算（慢）")):
    """全量综合评分快照。默认读缓存，毫秒级返回。"""
    return await run_in_threadpool(_get_snapshot_sync, force)


def _get_snapshot_sync(force: bool):
    try:
        snap = get_composite_snapshot(force=force)
        return {"success": bool(snap.get("items")), "data": snap}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/stocks")
async def get_stocks(
    codes: str = Query(..., description="股票代码，逗号分隔，如 600825,002733"),
):
    """按代码批量取综合评分；未收录的代码不会出现在返回里。

    预测四价开启 ``prefer_ledger``：命中次日预测台账（与四强榜同源）时用入库值覆盖，
    保证个股栏/中控台与四强榜显示同一组数；台账已有**更新的目标交易日**（下一交易日
    批次已入库、评分快照尚未重建）时一并推进 ``target_date``，避免 T+0 固定四价停在
    旧日期。交易链路不经此端点，口径不受影响。
    """
    wanted: List[str] = [c.strip() for c in codes.split(",") if c.strip()]
    if not wanted:
        raise HTTPException(status_code=400, detail="codes 不能为空")
    try:
        # 读池/读台账是同步 IO，放线程池执行，避免阻塞事件循环（2026-11-13 线上 8000 无响应）
        items = await run_in_threadpool(lookup_scores, wanted, prefer_ledger=True)
        meta = snapshot_meta()
        return {
            "success": True,
            "data": {"items": items, "missing": [c for c in wanted if c not in items]},
            "meta": meta,
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/live")
async def get_live_monitor(
    codes: str = Query(..., description="股票代码，逗号分隔（最多 20 只）"),
    band_warn_pct: float = Query(
        default=0.3, ge=0.0, le=5.0,
        description="实时价距预测区间上下沿不足该比例（%）时给「接近」提示"),
    ref_open: Optional[float] = Query(
        default=None, description="调用方正在展示的固定预测开盘价（四价给全则以它为准）"),
    ref_high: Optional[float] = Query(default=None, description="调用方展示的固定预测最高价"),
    ref_low: Optional[float] = Query(default=None, description="调用方展示的固定预测最低价"),
    ref_close: Optional[float] = Query(default=None, description="调用方展示的固定预测收盘价"),
    ref_prev_close: Optional[float] = Query(default=None, description="该组四价所锚定的前收盘"),
    ref_target_date: Optional[str] = Query(
        default=None, description="该组四价预测的交易日（YYYY-MM-DD）"),
):
    """固定预测四价 × 实时动态高低收：给「甲乙K线分析预测」卡片的动态行供数。

    口径（与卡片上方的固定预测严格区分）：
        · 固定预测：来自评分快照，**只读**（绝不触发构建）；目标交易日 = 下一交易日；
        · 实时动态：来自实时行情（自带 10s TTL 缓存），属于**当前交易日**；
        · 只有两者交易日相同才给「偏移 / 区间位置 / 是否突破」的对照，
          否则并列展示并提示口径不同日（见 next_day_live_monitor 的说明）。

    对照用哪一组固定预测：调用方传 ``ref_*`` 时以它为准（见 ``reference_prediction``）。
    卡片上方的固定预测可能来自详情页那一轮推理或列表页快照，若动态行仍固定读评分快照，
    同一张卡就会出现两组预测数字、偏差还算在读者看不到的那组上（2026-10-16 线上截图）。
    不传 ``ref_*`` 的老调用保持原口径（读评分快照）。

    性能：本接口不触发任何模型推理；行情走 10s 缓存，单只冷启动约 1~3s，
    故行情取数放线程池执行，不阻塞事件循环。
    """
    requested: List[str] = [c.strip().upper() for c in codes.split(",") if c.strip()]
    wanted: List[str] = requested[:20]
    if not wanted:
        raise HTTPException(status_code=400, detail="codes 不能为空")

    reference = reference_prediction(
        open_=ref_open, high=ref_high, low=ref_low, close_=ref_close,
        prev_close=ref_prev_close, target_date=ref_target_date)

    try:
        # Q-04：与 /stocks 一致放线程池，避免未来快照改为磁盘读时阻塞事件循环
        items = await run_in_threadpool(lookup_scores, wanted)

        from src.services.kline_service import fetch_realtime_quote

        def _safe_quote(code: str):
            """单票行情失败只丢这一只，不能让整批监控接口 500。"""
            try:
                return fetch_realtime_quote(code)
            except Exception:  # noqa: BLE001 - 单票降级，保留其余行情
                return None

        quotes = await run_in_threadpool(
            lambda: {c: _safe_quote(c) for c in wanted})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    # 实时动态板块迭代（v2）：批量跑「数据源→特征→预测→打分→校验→风控→信号」全链路。
    # 与行情取数一样放线程池；单票失败只丢该票增强信息，monitor 仍按原口径返回。
    # 日线与校验结论在适配层带 TTL 缓存，8 秒级热路径不产生重复 IO。
    realtimes = {}
    rejudge_inputs = {}
    try:
        from src.services import intraday_realtime_adapter as _rt

        def _realtime_batch():
            out = {}
            rj = {}
            for c in wanted:
                if c not in items:
                    continue
                quote = quotes.get(c)
                quote_dict = quote.model_dump() if hasattr(quote, "model_dump") else (quote or {})
                pred = reference if reference is not None else (
                    (items.get(c) or {}).get("prediction") or {})
                try:
                    out[c] = _rt.build_realtime_result(
                        stock_code=c, quote=quote_dict, prediction=pred, item=items.get(c))
                except Exception:  # noqa: BLE001 - 单票降级
                    out[c] = None
                try:
                    rj[c] = _rt.build_rejudge_inputs(
                        stock_code=c, quote=quote_dict, item=items.get(c))
                except Exception:  # noqa: BLE001 - 重判输入单票降级
                    rj[c] = None
            return out, rj

        realtimes, rejudge_inputs = await run_in_threadpool(_realtime_batch)
    except Exception:  # noqa: BLE001 - 增强层整体降级，静默即可（绝不影响行情返回）
        realtimes = {}
        rejudge_inputs = {}

    from datetime import datetime

    fetched_at = datetime.now().isoformat()
    payload = []
    # 超出单批 20 只上限的代码显式计入 missing，不再静默丢弃。
    missing: List[str] = [c for c in requested if c not in wanted]
    for code in wanted:
        item = items.get(code)
        if not item:
            missing.append(code)
            continue
        try:
            quote = quotes.get(code)
            quote_dict = quote.model_dump() if hasattr(quote, "model_dump") else (quote or {})
            # 有调用方给的四价就直接用（与其卡片同源），否则回落到评分快照
            prediction = reference if reference is not None else (item.get("prediction") or {})
            monitor = build_live_monitor(
                prediction, quote_dict, band_warn_pct=band_warn_pct,
                realtime=realtimes.get(code),
                rejudge_inputs=rejudge_inputs.get(code))
        except Exception:  # noqa: BLE001 - 单票数据异常不影响整批
            missing.append(code)
            continue
        payload.append({
            "stock_code": code,
            "stock_name": (item.get("name") or quote_dict.get("stock_name")),
            "prediction": prediction,
            "prediction_trade_date": (
                prediction.get("target_date") if reference is not None
                else item.get("trade_date")),
            "monitor": monitor,
        })
        # 9:25 盘面重判结果留痕（含竞价等级）：只更新既有固定预测行，不新建预测行。
        try:
            if monitor.get("rejudge") and (monitor.get("dynamic") or {}).get("quote_aligned", True):
                from src.services.kronos.next_day_ledger import record_rejudge

                record_rejudge(
                    stock_code=code,
                    target_date=prediction.get("target_date")
                    or (monitor.get("dynamic") or {}).get("trade_date"),
                    rejudge=monitor["rejudge"],
                    auction=(rejudge_inputs.get(code) or {}).get("auction"),
                    now=fetched_at,
                )
        except Exception:  # noqa: BLE001 - 留痕失败不影响行情
            pass

        # 盘中「动态四价」留痕（2026-10-16：这一组数此前从未落库 → 精度不可评估）。
        # 按 30 分钟检查点幂等写入，写失败静默（绝不影响行情返回）；抽样口径见
        # src/services/intraday_four_price_ledger.py 的 docstring。
        try:
            from src.services import intraday_four_price_ledger as _ifp

            dyn = monitor.get("dynamic") or {}
            dyn_flags = dyn.get("alignment_flags") or []
            rollover_ok = (
                monitor.get("session") == "postmarket"
                and bool(prediction.get("target_date"))
                and str(prediction.get("target_date"))[:10] > str(dyn.get("trade_date") or "")[:10]
                and "anchor_mismatch" not in dyn_flags
                and "premarket_closed_claim" not in dyn_flags
            )
            _ifp.record_snapshot(
                stock_code=code,
                trade_date=dyn.get("trade_date"),
                dynamic=dyn,
                dynamic_forecast=monitor.get("dynamic_forecast") or {},
                realtime=realtimes.get(code),
                session=monitor.get("session"),
                expected_trade_date=prediction.get("target_date"),
                allow_closed_after_rollover=rollover_ok,
            )
        except Exception:  # noqa: BLE001 - 留痕失败不影响行情
            pass

    return {
        "success": True,
        "data": {"items": payload, "missing": missing, "fetched_at": fetched_at},
    }


@router.get("/decision-assist", summary="交易决策辅助（短线 T+2 / 中长线，数据支撑参考）")
async def get_decision_assist(
    code: str = Query(..., description="股票代码"),
    mode: str = Query(default="short", pattern="^(short|long)$", description="short=短线T+2 / long=中长线"),
    horizon: int = Query(default=10, ge=5, le=20, description="中长线持有交易日（5~20），仅 long 模式生效"),
    latest_price: Optional[float] = Query(default=None, gt=0, description="最新价，缺省用最近收盘作为空间基准"),
    refresh: bool = Query(default=False, description="忽略缓存强制重算"),
):
    """为「实时动态」卡片提供数据支撑的交易决策辅助。

    口径（务必与卡片其余部分一致）：
        · 短线 short：预测**下下个交易日（T+2）**四价，用两段迭代（T+1→T+2）；
        · 中长线 long：以 T+1 预测为方向锚，评估 5~20 日持有期的情景区间；
        · 上涨概率复用经实证标定的方向信号（0.38~0.62），方向被判 abstain /
          反向校准时 feasibility 强制降级为「数据不足以支持明确决策」；
        · 本接口不承诺收益、不构成投资建议，输出恒带免责声明。

    取数复用既有 K 线日线通道；单票失败返回 available=False，不影响其它接口。
    """
    key = code.strip().upper()
    if not key:
        raise HTTPException(status_code=400, detail="code 不能为空")
    cache_key = f"{key}|{mode}|{horizon}|{latest_price or ''}"
    if not refresh:
        cached = _DECISION_ASSIST_CACHE.get(cache_key)
        if cached is not None:
            return {"success": True, "data": cached, "cached": True}

    def _compute():
        from api.v1.endpoints.dashboard import _df_to_rows
        from api.v1.endpoints.kline import _fetch_daily_bars
        from src.services.trading_decision_assist import build_decision_assist

        frame, source = _fetch_daily_bars(key, 160)
        rows = _df_to_rows(frame)
        try:
            from src.core.trading_calendar import get_effective_trading_date

            expected_latest = get_effective_trading_date("cn").isoformat()
        except Exception:  # noqa: BLE001 - 日历不可用时不启用严格断档守卫
            expected_latest = None
        assist = build_decision_assist(
            rows, key, mode, horizon=horizon, latest_price=latest_price,
            expected_latest_date=expected_latest)
        assist["source"] = source
        return assist

    try:
        assist = await run_in_threadpool(_compute)
    except Exception as exc:  # noqa: BLE001 - 单票决策辅助失败不阻断
        raise HTTPException(status_code=500, detail=f"决策辅助生成失败: {exc}") from exc

    _DECISION_ASSIST_CACHE.set(cache_key, assist)
    return {"success": True, "data": assist, "cached": False}


@router.get("/four-price-rank")
def get_four_price_rank(
    target_date: Optional[str] = Query(
        default=None,
        description="目标交易日，缺省取最近一个达到全市场覆盖的目标日（跳过盘中监控小批次）",
    ),
    limit: int = Query(default=5, ge=1, le=50),
    tier: str = Query(
        default="all",
        pattern="^(all|strict)$",
        description="all=全收（兜底档带徽标）；strict=只要引擎/面板两档",
    ),
    basis: str = Query(
        default="prev_close",
        pattern="^(prev_close|open_to_close|low_to_close|composite)$",
        description="排序口径：prev_close=前收→收盘；open_to_close=开→收；low_to_close=低→收；composite=三口径百分位等权平均",
    ),
    accuracy: str = Query(
        default="all",
        pattern="^(all|high)$",
        description="精度过滤：all=全收；high=只要近 3 期准确率≥2/3 且精准率≥1/2 的标的",
    ),
) -> dict:
    """「四价强弱榜」：从生产台账里挑出四价最优涨幅 / 最差跌幅的前 N 只（只读）。

    数据源是 `next_day_forecasts`（与「全量四价」同一份台账），口径全部收敛在
    `src/services/ledger_four_price_rank.py`：默认最近的全市场覆盖目标日（跳过盘中监控小批次）、每只票只取最新一次写入、
    剔除 `unavailable_reason` 与零价行；历史目标日会顺带返回事后偏差（`dev_*`）。
    `tier=strict` 时剔除兜底/未标档（没有全市场量化快照的那批，精度最低）。
    `basis` 决定排名依据，必须与前端展示的列一致（开→收 榜单不能按前收→收 排序）。
    `accuracy=high` 时只在近 3 期「准确率 + 精准率」都达标的票里排名，
    `stats` 仍是全市场分布（不把「全市场」悄悄换成子集）。
    排名在全量可用样本上完成，`limit` 只截取返回条数。
    """
    from src.services.ledger_four_price_rank import rank

    cache_key = (target_date, limit, tier, basis, accuracy)
    cached = _FOUR_PRICE_RANK_CACHE.get(cache_key)
    if cached is not None:
        return cached
    result = rank(target_date=target_date, limit=limit, tier=tier, basis=basis, accuracy=accuracy)
    _FOUR_PRICE_RANK_CACHE.set(cache_key, result)
    return result


@router.get("/four-price-rank.csv", summary="导出四价强弱榜全量（最近全市场覆盖目标日）")
async def export_four_price_rank_csv(
    target_date: Optional[str] = Query(
        default=None,
        description="目标交易日，缺省取最近一个达到全市场覆盖的目标日（跳过盘中监控小批次）",
    ),
    tier: str = Query(
        default="all",
        pattern="^(all|strict)$",
        description="all=全量；strict=只要引擎/面板两档",
    ),
    basis: str = Query(
        default="prev_close",
        pattern="^(prev_close|open_to_close|low_to_close|composite)$",
        description="导出行排序口径：prev_close=前收→收盘；open_to_close=开→收；low_to_close=低→收；composite=三口径百分位等权平均",
    ),
    accuracy: str = Query(
        default="all",
        pattern="^(all|high)$",
        description="精度过滤：all=全量；high=只导近 3 期准确率≥2/3 且精准率≥1/2 的标的",
    ),
) -> Response:
    """导出该目标日**全量**可用标的（每票最新一次写入）为 CSV。

    为什么单独给一个出口：列表接口的 ``limit`` 上限是 50（面板只展示前 5/后 5），
    而"想看全量 5000+ 只的预期涨跌、自己排序/过滤档位"只能靠导出。
    口径与 `/four-price-rank` 完全一致（同一段 SQL、同一个 `_row_to_item`）。
    文件同时包含前收→收、开→收、低→收三列与 ``pct_*`` / ``composite_score`` /
    ``composite_rank``，可按 ``basis`` 决定导出行顺序，也可直接按综合名次筛选。
    ``accuracy=high`` 时只导高精度票，并附 ``recent_verified`` /
    ``recent_precise_pct`` / ``recent_accurate_pct`` 便于离线复核。
    """
    from src.services.ledger_four_price_rank import export_rows, render_csv

    # 直接调用（非 FastAPI 路由）时 tier/basis/accuracy 可能是 Query 默认对象，先落地成字符串
    tier_value = tier if tier in ("all", "strict") else "all"
    basis_value = (
        basis if basis in ("prev_close", "open_to_close", "low_to_close", "composite")
        else "prev_close"
    )
    accuracy_value = accuracy if accuracy in ("all", "high") else "all"
    payload = await run_in_threadpool(
        export_rows, target_date, tier_value, basis_value, accuracy_value
    )
    text = "\ufeff" + render_csv(payload.get("rows") or [])
    stamp = payload.get("target_date") or "latest"
    suffix = "" if tier_value == "all" else f"_{tier_value}"
    if accuracy_value == "high":
        suffix += "_highacc"
    filename = f"four_price_rank_{stamp}{suffix}.csv"
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/refresh")
async def post_refresh(force: bool = Query(default=True)):
    """同步触发一次重算（批量预测较慢，仅供排障/手动补算）。"""
    return await run_in_threadpool(_post_refresh_sync)


def _post_refresh_sync():
    try:
        # 后台线程重算，立即返回；60s 级模型推理绝不放请求路径（2026-10-10 事故教训）。
        result = refresh_composite_snapshot(force=True, async_refresh=True)
        return {"success": True, **result}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
